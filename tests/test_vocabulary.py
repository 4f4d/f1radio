# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise local recognition variants without Whisper, a network or real recordings."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import jsonschema
import pytest

import f1radio as radio
from f1radio import speech
from f1radio.cache import CacheManager
from f1radio.cli import main
from f1radio.quality import review_queue
from f1radio.vocabulary import session_id, vocabularies


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", "library")
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    Path("track.mp3").write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 100)


def timeline(name="AAA", *, year=2025, key=123, index=1):
    clip = dict(driver="AAA", driver_name=name, driver_number=7, local_path="track.mp3",
                clip_id="f1r1_" + str(index) * 64, date=f"{year}-03-29T05:14:01Z")
    data = dict(year=year, race="Example", session_type="Race", session_key=key, clips=[clip])
    Path("race.json").write_text(json.dumps(data), encoding="utf-8")
    return radio.RadioTimeline.from_file("race.json")


class Engine:
    model = "tiny"
    backend = "local"
    language = "en"
    settings = "test"

    def __init__(self, call, *, prompt="", beam_size=None):
        self.call = call
        self.prompt = prompt
        self.beam = beam_size

    def recognize(self, source):
        return (radio.Caption(0, 0.1, self.call(self.prompt, self.beam, source)),), ()

    def variant(self, *, prompt, beam_size):
        return Engine(self.call, prompt=prompt, beam_size=beam_size)


def test_default_and_codes_only_skip_extra_decodes(monkeypatch):
    source = timeline()
    engine = Engine(Mock(return_value="Copy"))
    monkeypatch.setattr("f1radio.vocabulary._cached", lambda *args: pytest.fail("cache read"))
    plain, = radio.transcribe(source, engine=engine)
    again, = radio.transcribe(source, engine=engine, context="auto", use_cache=False,
                              second_pass="uncertain")
    assert plain.transcript == again.transcript and plain.transcript.settings == "test"
    assert again.status == "cached" and engine.call.call_count == 1
    source.clips[0].driver_name = "Unknown"
    assert not any(vocabularies([source], [source], use_cache=False).values())


def test_session_and_owned_cache_are_scoped(monkeypatch):
    source = timeline("Ana NORTH")
    other = timeline("A. South", year=2024)
    cache = CacheManager(session_key=123)
    selector = source.year, source.race, source.session_type
    cache.save_metadata(*selector, dict(year=2025, race="Example", session_type="Race", session_key=123))
    cache.save_context(*selector, "drivers", [
        dict(last_name="North"), dict(full_name="A. WEST"), dict(full_name="WEST"),
        dict(name_acronym="XYZ", full_name="XYZ"), dict(last_name="Other", session_key=999),
    ])
    names = vocabularies([source, other], [source, other])
    assert names == {session_id(source): ("North", "West"), session_id(other): ("South",)}
    assert vocabularies([source], [source], use_cache=False)[session_id(source)] == ("North",)
    monkeypatch.setattr("f1radio.vocabulary._cached", lambda *args: pytest.fail("cache read"))
    Path("names.csv").write_text("number,code,display_name,aliases,surname,year,session_key\n"
                                 "7,ABC,A. de León,Leo|León,de León,2025,123\n"
                                 "7,ABC,B. Green,,,2024,123\n", encoding="utf-8-sig")
    selected = vocabularies([source, other], [source], roster="names.csv")
    assert selected == {session_id(source): ("de León", "Leo", "León"), session_id(other): ("Green",)}
    assert vocabularies([timeline(key=124)], [], roster="names.csv").popitem()[1] == ()


def test_archive_cache_and_bounded_prompt():
    source = timeline(key=None)
    source.archive_key = "2025-example-race"
    cache = CacheManager()
    selector = source.year, source.archive_key, source.session_type
    cache.save_metadata(*selector, dict(year=2025, race="Example", session_type="Race",
                                        archive_key=source.archive_key))
    rows = [dict(full_name="Ana North" + chr(65 + i)) for i in range(26)]
    cache.save_context(*selector, "radio", rows)
    names = vocabularies([source], [source])[session_id(source)]
    assert len(names) == 24 and names[0] == "NorthA"
    rows = [dict(full_name="N" * 79 + chr(65 + i)) for i in range(5)]
    cache.save_context(*selector, "radio", rows)
    names = vocabularies([source], [source])[session_id(source)]
    assert len(names) == 2


def test_project_exact_bounds_roster_and_beam_saved_once():
    source = timeline("A. North")
    project = radio.Project()
    project.add(source, source.clips[0], trim=radio.Segment(1.1, 1.3))
    call = Mock(side_effect=["Copy", "North", "North now"])
    opts = dict(engine=Engine(call), timelines=[source], use_cache=False, context="auto", second_pass="uncertain")
    result, = radio.transcribe(project, **opts)
    assert result.transcript.text == "North" and "name" in result.transcript.flags
    assert [c.args[:2] for c in call.call_args_list] == [("", None), ("North.", None), ("North.", 5)]
    assert all((c.args[2].start, c.args[2].end) == (1.1, 1.3) for c in call.call_args_list)
    store = radio.TranscriptStore()
    item, = review_queue(store)
    assert item.transcript == result.transcript
    assert {r.text for r in item.alternatives} == {"North now", "Copy"}
    assert all("North" not in r.settings for r in store.versions())
    assert radio.transcribe(project, **opts)[0].status == "cached"
    assert call.call_count == len(store.versions()) == 3


def test_review_precedes_changed_roster_and_explicit_beam():
    source = timeline("A. North")
    store = radio.TranscriptStore()
    engine = Engine(Mock(return_value="Do not box"))
    plain, = radio.transcribe(source, engine=engine)
    reviewed = store.review(plain.clip_id, [radio.Caption(0, 0.1, "Stay out")])
    for name in ("A. North", "B. South"):
        source.clips[0].driver_name = name
        radio.transcribe(source, engine=engine, context="auto", second_pass="always")
    assert store.get(plain.clip_id) == reviewed
    assert len(store.versions()) == engine.call.call_count == 5
    assert not review_queue(store)


def test_uncertain_skips_other_reviewed_version_and_honors_manual_prompt():
    source = timeline("A. North")
    call = Mock(return_value="Box now")
    engine = Engine(call, prompt="manual")
    engine.settings = "custom_primary"
    radio.transcribe(source, engine=engine, second_pass="always")
    assert [c.args[:2] for c in call.call_args_list] == [("manual", None), ("manual", 5)]
    with pytest.raises(ValueError, match="prompt"):
        radio.transcribe(source, engine=engine, context="auto")
    store = radio.TranscriptStore()
    beam = next(r for r in store.versions() if "beam_size=5" in r.settings)
    review = store.review(beam.transcript_id, [radio.Caption(0, 0.1, "Box now")])
    radio.transcribe(source, engine=Engine(call), context="auto", second_pass="uncertain")
    assert call.call_count == 4
    assert store.all() == [review]


@pytest.mark.parametrize("text,expected", [("Do not box", 2), ("Copy", 1), ("Plan B", 2)])
def test_uncertainty_without_roster(text, expected):
    engine = Engine(Mock(return_value=text))
    result, = radio.transcribe(timeline(), engine=engine, second_pass="uncertain")
    assert engine.call.call_count == expected
    assert radio.TranscriptStore().all() == [result.transcript]


def test_different_words_trigger_second_pass_and_resume_on_failure():
    source = timeline("A. North")
    call = Mock(side_effect=["Copy", "Great", ValueError("bad beam"), "Repeat"])
    opts = dict(engine=Engine(call), context="auto", second_pass="uncertain")
    first, = radio.transcribe(source, **opts)
    assert first.status == "failed" and "bad beam" in first.error
    assert len(radio.TranscriptStore().versions()) == 2
    resumed, = radio.transcribe(source, **opts)
    assert resumed.status == "cached" and resumed.transcript.text == "Great"
    assert len(radio.TranscriptStore().versions()) == 3 and call.call_count == 4


@pytest.mark.parametrize("row", [
    "number,code,display_name\n1,AAA,North\n1,BBB,South",
    "number,driver,display_name\n1,AAA,North\n2,AAA,South",
    "number,code,display_name\n",
    "number,code,display_name\n1,AA,North",
    "number,code,display_name\n1,AAA,North,extra",
    "number,code,display_name\n1,AAA,https://example.org",
    "number,code,display_name\n1,AAA,North\\South",
    "number,code,display_name\n1,AAA,North\x1b",
    "number,code,display_name,name\n1,AAA,North,West",
    "number,code,display_name,year\n1,AAA,North,202S",
    "number,code,display_name,aliases\n1,AAA,North,Oak||Leaf",
    "unexpected\n",
    "a" * (128 * 1024 + 1),
])
def test_invalid_csv_rejected_before_any_draft(row):
    Path("names.csv").write_text(row, encoding="utf-8")
    with pytest.raises(ValueError, match="roster|Roster"):
        radio.transcribe(timeline(), context="auto", roster="names.csv", engine=Engine(Mock()))
    assert not Path("library").exists()


@pytest.mark.parametrize("options", [dict(context=True), dict(second_pass="yes"), dict(roster="names.csv"),
                                      dict(context="auto", prompt="manual"), dict(second_pass="always")])
def test_invalid_options_or_missing_variant(options):
    with pytest.raises(ValueError):
        radio.transcribe(timeline(), engine=object(), **options)
    assert not Path("library").exists()


def test_cli_json_path_free_and_compatible(capsys, monkeypatch):
    timeline("A. North")
    call = Mock(return_value="Copy")
    monkeypatch.setattr("f1radio.transcription.WhisperEngine", lambda *a, **kw: Engine(call))
    Path("override.csv").write_text("driver_number,code,name\n8,BBB,West\n")
    main(["transcribe", "race.json", "--offline", "--json", "--context", "auto",
          "--roster", "override.csv", "--second-pass", "always"])
    out, err = capsys.readouterr()
    assert not err and "West" not in out and "override.csv" not in out
    assert [c.args[:2] for c in call.call_args_list] == [("", None), ("West.", None), ("West.", 5)]
    report = json.loads(out)
    jsonschema.validate(report, radio.json_schema("transcription"))
    assert len(report["results"]) == 1
    assert "context=roster" in report["results"][0]["transcript"]["settings"]


def test_whisper_variants_share_model_and_only_valid_alignments_have_confidence(monkeypatch):
    monkeypatch.setattr(speech, "_checkpoint", Mock(return_value=b"test"))
    monkeypatch.setattr(speech, "_decode", Mock(return_value=b"\x01\x00" * 16000))
    model, numpy = Mock(), Mock()
    samples = Mock()
    samples.__truediv__ = Mock(return_value=[0.1] * 16000)
    numpy.frombuffer.return_value.astype.return_value = samples
    load = Mock(return_value=(model, numpy))
    monkeypatch.setattr(speech, "_load", load)
    engine = speech.WhisperEngine()
    empty = hashlib.sha256(b"").hexdigest()
    assert engine.settings == ("v1 cpu fp32 16kHz mono temperature=0 previous_text=off words=on "
                               "timing_recovery=silence_crop_v1 "
                               f"sha256={speech._SHA256['base.en']} prompt_sha256={empty}")
    beam = engine.variant(prompt="North.", beam_size=5)
    with pytest.raises(ValueError, match="beam_size"):
        engine.variant(prompt="", beam_size=True)
    model.transcribe.return_value = dict(segments=[dict(start=0, end=1, text="Copy now", words=[
        dict(start=0, end=0.4, word="Copy", probability=0.35),
        dict(start=0.5, end=1, word=" now", probability=float("nan")),
    ])])
    source = timeline().clips[0].playback_source()
    cues, flags = engine.recognize(source)
    assert not flags and engine.word_confidence == ((cues[0].words[0], 0.35),)
    assert "probability" not in json.dumps(cues[0].to_dict())
    assert "beam_size" not in model.transcribe.call_args.kwargs
    model.transcribe.return_value["segments"][0]["words"][0]["start"] = -1
    _, flags = beam.recognize(source)
    assert "invalid_word_timing" in flags and beam.word_confidence == ()
    assert model.transcribe.call_args.kwargs["beam_size"] == 5
    assert model.transcribe.call_args.kwargs["initial_prompt"] == "North."
    assert beam.settings.endswith(" beam_size=5") and load.call_count == 1
    model.transcribe.return_value["segments"][0]["words"][0]["start"] = 0
    selected, = radio.transcribe(timeline("A. North"), engine=engine, context="auto", second_pass="uncertain")
    assert selected.transcript.flags == ("low_word_confidence", "low_word_indices=0")
    versions = radio.TranscriptStore().versions()
    assert len(versions) == 3
    plain = next(v for v in versions if v.settings == engine.settings)
    assert radio.uncertain_words(plain) == (plain.draft[0].words[0],)
    assert load.call_count == 1
    monkeypatch.setattr(speech, "_decode", lambda *a: bytes(100))
    engine.recognize(source)
    assert not engine.word_confidence
