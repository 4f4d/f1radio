# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Private local records, strict import and review state."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import replace
from pathlib import Path

import jsonschema
import pytest

from f1radio import Caption, ProjectEntry, Segment, Transcript, TranscriptStore, Word, json_schema
from f1radio.cli import main
from f1radio.speech import _captions
from f1radio.transcripts import read_json, write_new

ENTRY = ProjectEntry("f1r1_" + "a" * 64, 2026, "Test", "Race", None, None, "AAA", 1,
                     "2026-03-29T05:14:00Z", "published", "", (), False, None, None, "1" * 64, 10)
DRAFT = (Caption(0, 1, "Box now", (Word(0, 0.4, " Box"), Word(0.6, 1, " now"))),)
RECORD = Transcript(ENTRY, 0, 10, DRAFT, model="base.en", team="Test")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", "library")
    return TranscriptStore()


def test_isolated_private_library_and_immutable_draft(store):
    assert not store.all() and not store.directory.exists()
    saved = store.save(RECORD)
    path, = store.directory.glob("f1t1_*.json")
    if os.name != "nt":
        assert not stat.S_IMODE(path.stat().st_mode) & 0o077
        assert not stat.S_IMODE(store.directory.stat().st_mode) & 0o077
    jsonschema.validate(read_json(path), json_schema("transcript"))
    assert read_json(path) == saved.to_dict()
    assert store.get(saved.clip_id) == store.get(saved.transcript_id) == saved
    revised = store.review(saved.transcript_id, [Caption(0, 1, "Stay out")])
    assert store.save(saved) == revised
    assert revised.draft == saved.cues and revised.text == "Stay out"
    assert TranscriptStore().all() == [revised]
    new = store.save(replace(saved, model="tiny.en"))
    assert new.transcript_id != revised.transcript_id
    assert store.all() == [revised] and len(store.versions()) == 2
    assert store.get(new.transcript_id) == new
    assert store.restore(revised.transcript_id) == saved
    assert not list(store.directory.glob("tmp*"))


def test_inclusive_start_exclusive_end_and_corrected_words(store, capsys):
    cue = DRAFT[0]
    assert cue.word_at(0).text.strip() == "Box"
    assert cue.word_at(0.4) is None and cue.word_at(1) is None
    store.save(RECORD)
    main(["transcript", "show", RECORD.clip_id, "--at", "0.75"])
    assert "Box [now]" in capsys.readouterr().out
    main(["transcript", "edit", RECORD.clip_id, "--cue", "1", "--text", "Stay out"])
    assert not store.get(RECORD.clip_id).cues[0].words
    assert store.get(RECORD.clip_id).draft == DRAFT
    with pytest.raises(SystemExit):
        main(["transcript", "show", RECORD.clip_id, "--at", "nan"])


def test_alignment_drops_invalid_marks_per_segment():
    words = [dict(start=0.1, end=0.5, word=" Box"), dict(start=0.55, end=1, word=" now")]
    cues, flags = _captions([dict(start=0, end=1, text="Box now", words=words),
                             dict(start=1, end=2, text="other", words=words)], 2)
    assert flags == ("invalid_word_timing",)
    assert cues[0].word_at(0.6).text.strip() == "now"
    assert not cues[1].words


@pytest.mark.parametrize("options", [
    dict(start=-1), dict(end=float("nan")), dict(end=True), dict(end=11), dict(lap=True),
    dict(draft=(Caption(1, 3, "First"), Caption(0, 1, "Earlier"))),
    dict(revision=(Caption(1, 10.1, "Late"),)), dict(backend="/tmp/player"),
    dict(team="\x1b[0m"), dict(model="https://example.org/file"), dict(settings="file:///secret"),
    dict(entry=replace(ENTRY, sha256=None, duration_seconds=None)),
    dict(entry=replace(ENTRY, segment=Segment(1, 3))), dict(entry=replace(ENTRY, note="private")),
    dict(flags=["unsafe"]), dict(revision="wrong"),
])
def test_invalid_records(options):
    with pytest.raises(ValueError):
        replace(RECORD, **options)


@pytest.mark.parametrize("text", ["", " ", "a\n\nb", "bad\tlabel", "\r", "\x1b", "\x00", "\ud800"])
def test_invalid_text(text):
    with pytest.raises(ValueError):
        Caption(0, 1, text)


def test_strict_portable_record():
    data = RECORD.to_dict()
    for key, value in [
        ("transcript_id", "../path"), ("schema_version", True), ("local_path", "path.mp3"),
        ("reviewed", True), ("draft", [None]), ("model", "other"),
        ("entry", dict(data["entry"], sha256="0" * 64)),
    ]:
        with pytest.raises(ValueError):
            Transcript.from_dict(dict(data, **{key: value}))
    with pytest.raises(ValueError):
        replace(DRAFT[0], text="Will not align")
    with pytest.raises(ValueError):
        replace(DRAFT[0], words=tuple(reversed(DRAFT[0].words)))
    assert Transcript.from_dict(json.loads(json.dumps(data))) == RECORD


def test_store_links_ambiguity_and_overwrite(store):
    write_new("one.json", '{"id": 1, "id": 2}')
    with pytest.raises(ValueError, match="Duplicate"):
        read_json("one.json")
    with pytest.raises(FileExistsError):
        write_new("one.json", "overwritten")
    store.directory.mkdir()
    path = store.directory / (RECORD.transcript_id + ".json")
    path.symlink_to(Path("one.json").resolve())
    with pytest.raises(ValueError, match="symbolic"):
        store.save(RECORD)
    with pytest.raises(ValueError):
        store.all()
    path.unlink()
    path.write_text(json.dumps(replace(RECORD, model="other").to_dict()))
    with pytest.raises(ValueError, match="identity"):
        store.get(RECORD.transcript_id)
    with pytest.raises(KeyError):
        store.get("../one.json")


def test_matching_editions_and_multiple_overlapping_intervals(store):
    store.save(RECORD)
    small = store.save(replace(RECORD, start=1, end=5))
    pick = replace(ENTRY, trim=Segment(2, 3))
    assert store.for_entry(pick) == small
    assert store.for_entry(ENTRY) == RECORD
    assert store.for_entry(replace(pick, sha256="a" * 64)) is None
    assert store.for_entry(replace(pick, segment=Segment(1, 8))) is None
    with pytest.raises(ValueError):
        store.get(RECORD.clip_id)
    store.save(replace(RECORD, start=2, end=6))
    with pytest.raises(ValueError, match="Ambiguous"):
        store.for_entry(pick)
    store.save(replace(RECORD, entry=replace(ENTRY, sha256="b" * 64)))
    with pytest.raises(ValueError, match="Ambiguous"):
        store.for_entry(replace(ENTRY, sha256=None, duration_seconds=None))


def test_cross_cue_word_overlap_rejected_on_import():
    data = RECORD.to_dict()
    data["draft"].append(Caption(0.1, 0.2, "Next", (Word(0.1, 0.2, "Next"),)).to_dict())
    with pytest.raises(ValueError, match="Overlapping word"):
        Transcript.from_dict(data)


def test_reviewed_search_pick_survives_narrower_draft_and_adjacent_decimal_cue(store):
    from f1radio import Project, render_subtitles, search_transcripts, subtitle_cues

    review = (Caption(0, 0.3, "Reviewed"), Caption(0.3, 1, "Next"))
    store.save(Transcript(ENTRY, 8.3, 10, DRAFT, revision=review))
    store.save(Transcript(ENTRY, 8.3, 8.6, (Caption(0, 0.3, "Unreviewed"),)))
    hit, = search_transcripts("Reviewed", reviewed_only=True, store=store)
    entry = hit.pick()
    assert entry.trim.end_seconds == 8.6
    for stop in (8.6, 8.3 + 0.3):
        project = Project(entries=[replace(entry, trim=Segment(8.3, stop))])
        for only in (True, False):
            cues = subtitle_cues(project, store, clock="project", reviewed_only=only)
            assert cues == review[:1]
            for fmt in ("srt", "vtt"):
                assert "Reviewed" in render_subtitles(cues, fmt)
