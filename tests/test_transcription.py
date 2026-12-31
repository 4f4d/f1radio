# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Batch processing with a local, deterministic recognizer and synthetic media."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import jsonschema
import pytest

import f1radio as f
from f1radio.cli import main

FRAME = bytes.fromhex("fffb9000") + bytes(413)


class Engine:
    model = "tiny"
    language = "en"
    settings = "test"
    backend = "local/1"

    def __init__(self):
        self.calls = []

    def recognize(self, source):
        self.calls.append(source)
        return (f.Caption(0, 0.1, "Box"),), ()


@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", "library")
    monkeypatch.setenv("F1RADIO_MODEL_DIR", "empty")
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr(f.Clip, "download", lambda *a: pytest.fail("unexpected download"))
    Path("private.mp3").write_bytes(FRAME * 100)
    Path("other.mp3").write_bytes(FRAME * 101)


def write(*files):
    clips = [dict(driver="AAA", local_path=file, lap=i + 1, team="Example",
                  clip_id="f1r1_" + str(i + 1) * 64, date=f"2026-03-29T05:14:0{i}Z")
             for i, file in enumerate(files)]
    data = dict(year=2026, race="Example", session_type="Race", clips=clips)
    Path("race.json").write_text(json.dumps(data))
    return f.RadioTimeline.from_file("race.json")


def test_atomic_resume_and_distinct_marker_reuse():
    source = write("private.mp3", "private.mp3", "other.mp3", None)
    engine = Engine()
    stream = f.iter_transcribe(source, engine=engine)
    first = next(stream)
    stream.close()
    assert first.status == "created" and len(engine.calls) == 1
    assert first.transcript.lap == 1 and first.transcript.team == "Example"
    store = f.TranscriptStore()
    assert store.all() == [first.transcript]
    reviewed = store.review(first.clip_id, [f.Caption(0, 0.1, "Stay out")])
    rows = f.transcribe("race.json", engine=engine)
    assert [r.status for r in rows] == ["cached", "reused", "created", "missing"]
    assert rows[0].transcript == reviewed
    assert rows[1].transcript.text == "Box" and not rows[1].transcript.reviewed
    assert len(engine.calls) == 2
    assert all("private.mp3" not in json.dumps(row.to_dict()) for row in rows)


def test_exact_bounds_reused_per_trim_and_decoding_inputs():
    write(None)
    attached = f.attach_recording("race.json", "private.mp3", segments={1: f.Segment(1, 2)})
    Path("bound.json").write_text(json.dumps(attached))
    source = f.RadioTimeline.from_file("bound.json")
    project = f.Project()
    entry = project.add(source, source.clips[0], trim=f.Segment(1.1, 1.25),
                        note="private", tags=["test"], favourite=True)
    project.entries.append(entry)
    project.save("cut.json")
    engine = Engine()
    first, repeated = f.transcribe("cut.json", timelines=[source], use_cache=False, engine=engine)
    assert first.status == "created" and repeated.status == "cached"
    assert [(s.start, s.end) for s in engine.calls] == [(1.1, 1.25)]
    assert first.transcript.entry == replace(entry, trim=None, note="", tags=(), favourite=False)
    assert (first.transcript.start, first.transcript.end) == (1.1, 1.25)
    assert f.transcribe(source, engine=engine)[0].status == "created"
    assert (engine.calls[-1].start, engine.calls[-1].end) == (1, 2)
    for key, value in (("model", "base"), ("language", "fr"), ("backend", "local/2"), ("settings", "other")):
        changed = Engine()
        setattr(changed, key, value)
        assert f.transcribe(source, engine=changed)[0].status == "created"
    assert len(f.TranscriptStore().versions()) == 6
    changed = write(None)
    assert f.transcribe(project, timelines=[changed], engine=engine)[0].status != "cached"


def test_changed_media_during_transcription_and_new_edition():
    source = write("private.mp3")
    engine = Engine()
    old = f.transcribe(source, engine=engine)[0].transcript
    Path("private.mp3").write_bytes(FRAME * 102)
    new = f.transcribe("race.json", engine=engine)[0].transcript
    assert old.clip_id == new.clip_id and old.transcript_id != new.transcript_id

    class Changing(Engine):
        def recognize(self, source):
            Path(source.path).write_bytes(FRAME * 103)
            return super().recognize(source)

    changed = Changing()
    changed.settings = "new"
    assert f.transcribe("race.json", engine=changed)[0].status == "mismatched"
    assert len(f.TranscriptStore().all()) == 2


def test_cli_missing_checkpoint_and_partial_jsonl(capsys, monkeypatch):
    write("private.mp3", None)
    with pytest.raises(SystemExit) as exc:
        main(["transcribe", "race.json", "--json", "--offline"])
    out, err = capsys.readouterr()
    assert exc.value.code == 1 and "models fetch" in err
    report = json.loads(out)
    jsonschema.validate(report, f.json_schema("transcription"))
    assert [r["status"] for r in report["results"]] == ["failed", "missing"]
    assert not Path("library").exists()
    engine = Engine()
    monkeypatch.setattr("f1radio.transcription.WhisperEngine", lambda *a, **kw: engine)
    with pytest.raises(SystemExit):
        main(["transcribe", "race.json", "--jsonl", "--offline", "--no-cache"])
    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 1 and "missing" in err
    assert f.Transcript.from_dict(json.loads(out)).text == "Box"
    write("private.mp3")
    main(["transcribe", "race.json"])
    assert "cached" in capsys.readouterr().out
    assert len(engine.calls) == 1
    write()
    with pytest.raises(SystemExit):
        main(["transcribe", "race.json"])
    assert "No timed clips" in capsys.readouterr().err


def test_rerun_refreshes_context_and_segment_but_preserves_human_review():
    source = write("private.mp3")
    engine = Engine()
    first = f.transcribe(source, engine=engine)[0].transcript
    store = f.TranscriptStore()
    reviewed = store.review(first.transcript_id, [f.Caption(0, 0.1, "Correction")])
    source.clips[0].lap = 2
    source.clips[0].team = "Corrected team"
    second = f.transcribe(source, engine=engine)[0]
    assert second.status == "cached" and second.transcript.cues == reviewed.cues
    assert f.search_transcripts("Correction", lap=2, team="Corrected team", store=store)
    assert len(engine.calls) == 1
    write(None)
    for low in (0.1, 0.2):
        data = f.attach_recording("race.json", "private.mp3", segments={1: f.Segment(low, 2)})
        Path("segment.json").write_text(json.dumps(data))
        timeline = f.RadioTimeline.from_file("segment.json")
        project = f.Project()
        project.add(timeline, timeline.clips[0], trim=f.Segment(1.1, 1.5))
        result, = f.transcribe(project, timelines=[timeline], engine=engine)
        assert result.transcript.entry.segment == f.Segment(low, 2)
        assert f.subtitle_cues(project, store, clock="project")[0].text == "Box"
    assert len(engine.calls) == 2


def test_plain_cached_rerun_updates_reviewed_second_pass_lap():
    class Variants(Engine):
        def variant(self, **kwargs):
            return self

    engine = Variants()
    source = write("private.mp3")
    result, = f.transcribe(source, engine=engine, second_pass="always")
    store = f.TranscriptStore()
    second = next(r for r in store.versions() if r.settings.startswith("pass=second "))
    assert store.all() == [result.transcript]
    review = store.review(second.transcript_id, [f.Caption(0, 0.1, "Stay out")])
    source.clips[0].lap = 17
    repeated, = f.transcribe(source, engine=engine)
    assert repeated.status == "cached" and len(engine.calls) == 2
    assert store.all() == [replace(review, lap=17)]
    assert f.search_transcripts("Stay out", lap=17, store=store)


def test_draft_quality_focus_cache_and_revision(capsys, monkeypatch):
    class Scored(Engine):
        def recognize(self, source):
            self.calls.append(source)
            words = (f.Word(0, 0.4, "Copy"), f.Word(0.5, 1, " now"))
            self.word_confidence = ((words[0], 0.5), (words[1], 0.35))
            return (f.Caption(0, 1, "Copy now", words),), ("word_timing_recovered",)

    write("private.mp3")
    engine = Scored()
    monkeypatch.setattr("f1radio.transcription.WhisperEngine", lambda *a, **kw: engine)
    main(["transcribe", "race.json"])
    output = capsys.readouterr().out
    assert "timing recovered 1" in output and "low confidence 1" in output
    assert "now (0.5s)" in output and "low_word_indices" not in output
    main(["transcribe", "race.json", "--json"])
    data = json.loads(capsys.readouterr().out)
    jsonschema.validate(data, f.json_schema("transcription"))
    assert data["results"][0]["status"] == "cached" and len(engine.calls) == 1
    store = f.TranscriptStore()
    record, = store.all()
    assert f.uncertain_words(record) == (record.draft[0].words[1],)
    item, = f.review_queue(store)
    assert item.reasons == ("low_word_confidence",)
    assert (item.start, item.end, item.focus) == (0.5, 1, "now")
    revised = store.review(record.transcript_id, [f.Caption(0, 1, "Copy that")])
    assert not f.review_queue(store)
    assert f.uncertain_words(revised) == f.uncertain_words(record)
    assert f.review_queue(store, uncertain=False)[0].focus == "Copy that"
    recovered = replace(record, flags=("word_timing_recovered",))
    assert not f.risks(recovered)
    assert not f.uncertain_words(replace(record, flags=("low_word_indices=-1,invalid,999",)))
