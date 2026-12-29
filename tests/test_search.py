# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Synthetic, offline phrase search and marker-relative event joins."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import jsonschema
import pytest

from f1radio.cli import main
from f1radio.projects import Project, ProjectEntry
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline
from f1radio.schema import json_schema
from f1radio.search import search_transcripts
from f1radio.transcripts import Caption, Transcript, TranscriptStore


DATE = "2026-03-29T06:14:02+01:00"
ID = "f1r1_" + "a" * 64
ENTRY = ProjectEntry(
    ID, 2026, "Test", "Race", None, None, "AAA", 5, DATE, "published", "", (),
    False, Segment(5, 20), None, "a" * 64, 30,
)
CUES = (
    Caption(0, 1, "Unrelated remark"),
    Caption(1.5, 2, "Rain, rain!"),
    Caption(2.5, 4, "Expected near the café."),
    Caption(5, 6, "Raincoat"),
    Caption(6, 7, "Rain again."),
)


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "empty-cache")
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    library = TranscriptStore(tmp_path / "library")
    library.save(Transcript(ENTRY, 8, 16, CUES, lap=12, team="Example"))
    return library


def test_phrase_mapping_padding_and_privacy(store):
    hit, = search_transcripts("RAIN expected", store=store)
    assert (hit.start, hit.end, hit.text) == (1.5, 4, "Rain, rain! Expected near the café.")
    assert hit.pick() == replace(ENTRY, trim=Segment(9.5, 12))
    assert hit.pick(0.5, 1).trim == Segment(9, 13)
    assert hit.pick(60, 60).trim == Segment(8, 16)
    assert hit.pick().segment == ENTRY.segment
    for padding in (-1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            hit.pick(lead=padding)
        with pytest.raises(ValueError):
            hit.pick(tail=padding)
    with pytest.raises(ValueError):
        replace(hit, end=9).pick()
    data = hit.to_dict()
    assert data["event_id"] is data["event_utc"] is data["offset_seconds"] is None
    assert (data["source_start"], data["source_end"]) == (8, 16)
    assert data["marker_utc"] == "2026-03-29T05:14:02+00:00"
    for excluded in ("Unrelated", "draft", "revision", "sha256", "settings", "library", "path"):
        assert excluded not in json.dumps(data)


def test_overlapping_cues_and_decimal_endpoint(store):
    # Decimal input can round the duration slightly below 0.3 seconds.
    store.save(Transcript(ENTRY, 8.3, 8.6, (Caption(0, 0.3, "stay"), Caption(0.1, 0.2, "out"))))
    hit, = search_transcripts("stay out", store=store)
    assert hit.pick().trim == Segment(8.3, 8.6)


def test_literal_tokens_prefix_and_equivalent_fallback(store, monkeypatch):
    queries = [("rain", False), ("rain", True), ("rain exp", True), ("rain exp", False),
               ("CAFE\u0301", False), ('"rain" OR expected*', False), ("rain rain", False)]

    def results():
        return [[h.to_dict() for h in search_transcripts(q, prefix=prefix, store=store)]
                for q, prefix in queries]

    expected = results()
    assert [[h["start"] for h in row] for row in expected] == [
        [1.5, 6], [1.5, 5, 6], [1.5], [], [2.5], [], [1.5],
    ]
    try:
        import sqlite3
    except ImportError:
        pass
    else:
        with monkeypatch.context() as patch:
            connect = Mock(side_effect=sqlite3.OperationalError("no such module: fts5"))
            patch.setattr(sqlite3, "connect", connect)
            assert results() == expected
            connect.assert_called_with(":memory:")
    monkeypatch.setitem(sys.modules, "sqlite3", None)
    assert results() == expected


def test_fts5_narrows_candidates_when_available(store, monkeypatch):
    from contextlib import closing
    from f1radio import search

    sqlite3 = pytest.importorskip("sqlite3")
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(words, tokenize='ascii')")
        except sqlite3.OperationalError:
            pytest.skip("SQLite built without FTS5")
    store.save(Transcript(ENTRY, 16, 20, (Caption(1, 2, "dry track"),)))
    scan = Mock(wraps=search._matches)
    monkeypatch.setattr(search, "_matches", scan)
    hit, = search_transcripts("rain exp", store=store, prefix=True)
    assert hit.start == 1.5
    assert scan.call_count == 1


def test_filters_and_corrections_are_immediate(store):
    driver = replace(ENTRY, clip_id="f1r1_" + "b" * 64, driver="BBB", driver_number=2)
    store.save(Transcript(driver, 8, 16, CUES))
    first, second = search_transcripts("expected", store=store)
    assert first.transcript.entry == driver and first.transcript.lap is None
    assert second.transcript.entry == ENTRY
    assert search_transcripts("expected", store=store, reviewed_only=True) == []
    for code in ("AAA", " aaa ", 5, "5"):
        assert search_transcripts("expected", store=store, driver=code, year=2026, race="TEST",
                                  session="race", lap=12, team="example") == [second]
    for filters in (dict(driver="AAA"), dict(lap=12), dict(team="Example")):
        assert search_transcripts("expected", store=store, **filters) == [second]
    for filters in (dict(year=2025), dict(race="Other"), dict(session="Q"), dict(lap=0)):
        assert search_transcripts("expected", store=store, **filters) == []
    store.review(second.transcript.transcript_id, [Caption(1, 2, "Dry track")])
    assert search_transcripts("expected", store=store) == [first]
    corrected, = search_transcripts("dry track", store=store, reviewed_only=True)
    assert corrected.transcript.reviewed and corrected.text == "Dry track"
    store.restore(second.transcript.transcript_id)
    assert search_transcripts("expected", store=store) == [first, second]


def test_event_windows_are_marker_based_signed_inclusive_and_per_driver(store):
    events = [
        {"id": "pit", "utc": "2026-03-29T05:14:07Z", "driver_number": 5},
        {"id": "other car", "utc": DATE, "driver_number": 2},
        {"id": "start", "utc": datetime(2026, 3, 29, 5, 13, 47, tzinfo=timezone.utc)},
        {"id": "too early", "utc": "2026-03-29T05:13:46.999999Z"},
        {"id": "now", "utc": DATE},
    ]
    hits = search_transcripts("expected", store=store, events=events)
    assert [(hit.event_id, hit.offset_seconds) for hit in hits] == [
        ("pit", -5), ("start", 15), ("now", 0),
    ]
    assert all(h.to_dict()["timing_basis"] == "published" and h.start == 2.5 for h in hits)
    assert search_transcripts("expected", store=store, events=events, before=0, after=0) == hits[-1:]
    assert search_transcripts("expected", store=store, events=[]) == []
    for invalid in ([events[0], events[0]], [{"id": "x", "utc": "2026-01-01"}], [{}]):
        with pytest.raises(ValueError):
            search_transcripts("no matches", store=store, events=invalid)
    with pytest.raises(ValueError):
        search_transcripts("expected", store=store, events=events, before=-1)


@pytest.mark.parametrize("options", [
    dict(query=""), dict(query="*"), dict(driver=0), dict(driver=True), dict(driver=" "),
    dict(year=False), dict(lap=-1), dict(team=""), dict(race=5), dict(session=" "),
    dict(reviewed_only=1), dict(prefix="yes"),
])
def test_invalid_queries(store, options):
    with pytest.raises(ValueError):
        search_transcripts(store=store, **dict({"query": "rain"}, **options))


def test_cli_json_jsonl_events_and_new_pick(store, capsys):
    Path("events.json").write_text(json.dumps([{"id": "pit", "utc": DATE}]))
    args = ["search", "rain exp", "--prefix", "--library", "library", "--driver", "5",
            "--year", "2026", "--race", "Test", "--session", "Race", "--team", "Example",
            "--lap", "12", "--events", "events.json", "--before", "0", "--after", "0"]
    main(args + ["--json"])
    data = json.loads(capsys.readouterr().out)
    hit, = data["hits"]
    assert hit["event_id"] == "pit" and hit["offset_seconds"] == 0
    main(args + ["--jsonl"])
    line, = capsys.readouterr().out.splitlines()
    assert json.loads(line) == hit
    main(args + ["--reviewed-only", "--jsonl"])
    assert capsys.readouterr().out == ""
    save = args + ["--pick", "1", "--lead", "2", "--tail", "1", "-o", "new.json"]
    main(save)
    assert "Saved row 1" in capsys.readouterr().out
    pick, = Project.from_file("new.json").entries
    assert pick == replace(ENTRY, trim=Segment(8, 13))
    assert "Rain" not in Path("new.json").read_text()
    with pytest.raises(SystemExit):
        main(save)
    for flags in (["--play", "0"], ["--pick", "2", "-o", "other.json"], ["--pick", "1"],
                  ["-o", "new.json"], ["--timeline", "file"], ["--tail", "1"]):
        with pytest.raises(SystemExit):
            main(args + flags)
    assert not Path("other.json").exists()
    jsonschema.validate(data, json_schema("search_results"))
    jsonschema.validate(hit, json_schema("search_hit"))


def test_default_library_and_invalid_event_options(store, monkeypatch, capsys):
    monkeypatch.setenv("F1RADIO_LIBRARY", str(store.directory))
    main(["search", "expected", "--jsonl"])
    hit = json.loads(capsys.readouterr().out)
    assert hit == search_transcripts("expected")[0].to_dict()
    Path("null.json").write_text("null")
    for flags in (["--before", "1"], ["--after", "0"], ["--events", "null.json"]):
        with pytest.raises(SystemExit):
            main(["search", "expected", *flags])
    jsonschema.validate(hit, json_schema("search_hit"))


def test_cli_play_only_verified_trim(store, monkeypatch, capsys, tmp_path):
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_segment", player)
    monkeypatch.setattr("f1radio.playback.play_audio", lambda *a: pytest.fail("whole file"))
    media = Path("private.mp3")
    frame = bytes.fromhex("fffb9000") + bytes(413)
    media.write_bytes(frame * 210)
    timeline = Path("race.json")
    timeline.write_text(json.dumps(dict(year=2026, race="Test", session_type="Race", clips=[
        dict(driver="BBB", driver_number=2, date=DATE, local_path=media.name,
             clip_id="f1r1_" + "b" * 64),
    ])))
    source = RadioTimeline.from_file(timeline)
    entry = Project().add(source, source.clips[0])
    store.save(Transcript(entry, 1, 4, (Caption(0.75, 1.25, "Box"),)))
    args = ["search", "box", "--library", "library", "--play", "1", "--lead", "0.5",
            "--tail", "10", "--timeline", "race.json", "--json"]
    main(args)
    player.assert_called_once_with(str(tmp_path / media), 1.25, 4)
    output = capsys.readouterr().out
    assert "private" not in output and str(tmp_path) not in output
    media.write_bytes(frame * 209 + frame[:-1] + b"x")
    with pytest.raises(SystemExit):
        main(args)
    assert player.call_count == 1
