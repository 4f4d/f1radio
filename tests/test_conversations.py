# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Fictional, offline radio calls, race context and compilation exports."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
import pytest

from f1radio.cli import main
from f1radio.conversations import duplicate_recordings, radio_conversations
from f1radio.projects import Project, ProjectEntry
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline
from f1radio.schema import json_schema
from f1radio.subtitles import edit_list, parse_subtitles
from f1radio.transcripts import Caption, Transcript, TranscriptStore


BASE = datetime(2026, 3, 29, 5, 14, tzinfo=timezone.utc)


def call(i, seconds, text, *, number=5, start=8, end=10, **fields):
    entry = ProjectEntry(
        "f1r1_" + f"{i:064x}", 2026, "Test", "Race", None, None,
        "AAA" if number == 5 else "BBB", number, (BASE + timedelta(seconds=seconds)).isoformat(),
        "published", "", (), False, Segment(5, 20), None, f"{i:064x}", 30,
    )
    cues = (Caption(.25, 1, text),) if text else ()
    return Transcript(replace(entry, **fields), start, end, cues, lap=12, team="Example")


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "library"))
    return TranscriptStore()


def test_fixed_marker_windows_do_not_chain_or_mix_sessions_and_clocks(store):
    a = call(1, 0, "Box this lap")
    b = call(2, 30, "Stay out", number=2)
    c = call(3, 30.000001, "Lift and coast")
    q = call(4, 1, "Rain", session_type="Qualifying")
    other = call(5, 3, "Stay out", session_key=123)
    precise = call(6, 2, "Box", timing_basis="audio")
    for item in [q, b, c, a, precise, other, call(7, 4, "")]:
        store.save(item)
    groups = radio_conversations(store=store)
    assert [g.transcripts for g in groups] == [(a, b), (q,), (precise,), (other,), (c,)]
    assert groups[0].marker_utc == BASE and groups[0].timing_basis == "published"
    assert groups[0].concepts == ("pit_in", "stay_out")
    project = groups[0].project()
    assert project.entries == [replace(r.entry, trim=Segment(8, 10)) for r in (a, b)]
    assert "Box" not in json.dumps(project.to_dict())
    assert len(radio_conversations(window=0)) == 6


def test_channel_filters_topics_and_active_revision(store):
    a = store.save(call(1, 0, "Box now"))
    b = store.save(call(2, 0, "Rain expected", number=2))
    c = store.save(call(3, 1, "Cancel the stop, stay out"))
    store.save(call(4, 2, "Push", number=2))
    assert radio_conversations(strategy="PIT_IN")[0].transcripts[:3] == (b, a, c)
    assert radio_conversations(topic="pit")[0].transcripts == (a, c)
    assert radio_conversations(topic="weather")[0].transcripts == (b,)
    assert radio_conversations(driver="5", year=2026, session="race", race="TEST",
                               team="example", lap=12)[0].transcripts == (a, c)
    assert not radio_conversations(reviewed_only=True)
    reviewed = store.review(a.transcript_id, [Caption(0, 1, "Do not box")])
    assert not radio_conversations(strategy="pit_in")
    group, = radio_conversations(reviewed_only=True)
    assert group.transcripts == (reviewed,)
    assert group.to_dict()["calls"][0]["reviewed"]
    assert "stay_out" in group.concepts
    assert "Box now" not in json.dumps(group.to_dict())


@pytest.mark.parametrize("options", [
    dict(window=-1), dict(window=True), dict(window=float("inf")), dict(topic="unknown"),
    dict(strategy=" "), dict(driver=False), dict(timeline={}), dict(events=[{}]),
    dict(events=[], before=-1), dict(events=[dict(id="event", utc="2026-01-01")]),
])
def test_bad_inputs_fail_even_on_empty_library(store, options):
    with pytest.raises(ValueError):
        radio_conversations(store=store, **options)


def test_weather_topic_includes_surface_evidence_without_forecast_claim(store):
    wet = store.save(call(101, 1, "Standing water across the racing line"))
    dry = store.save(call(102, 2, "No standing water on the racing line"))
    groups = radio_conversations(store=store, topic="weather")
    records = {record for group in groups for record in group.transcripts}
    assert wet in records
    assert dry not in records
    calls = [row for group in groups for row in group.calls if row.transcript == wet]
    assert len(calls) == 1 and calls[0].concepts == ("standing_water",)


def test_context_attaches_only_to_unique_marker_in_matching_session(store):
    a = store.save(call(1, 0, "Push"))
    marker = dict(driver="AAA", driver_number=5, date=a.entry.date, timing="published",
                  clip_id=a.clip_id, context_position=2, context_compound="SOFT",
                  context_pit_stops=["AAA stop"], note="private note", local_path="hidden.mp3")
    data = dict(year=2026, race="Test", session_type="Race", clips=[marker])

    def lookup(**overrides):
        timeline = RadioTimeline._from_data(dict(data, **overrides), Path.cwd())
        group, = radio_conversations(timeline=timeline)
        assert "pit_in" not in group.concepts
        payload = group.to_dict()
        assert all(s not in json.dumps(payload) for s in ("hidden", "private", "local_path"))
        return payload["calls"][0]["context"]

    assert lookup()["position"] == 2
    assert lookup()["pit_stops"] == ["AAA stop"]
    for changes in ({"timing": "event"}, {"date": "2026-03-29T05:14:01Z"},
                    {"driver_number": 4}, {"clip_id": "f1r1_" + "c" * 64}):
        assert lookup(clips=[dict(marker, **changes)]) is None
    assert lookup(session_type="Qualifying") is None
    assert lookup(clips=[marker, marker]) is None


def test_overlapping_events_preserve_signed_offsets_and_only_one_pick(store):
    a = store.save(call(1, 0, "Push"))
    store.save(call(2, 0, "Box", number=2))
    events = [
        dict(id="pit", utc=BASE + timedelta(seconds=5), driver_number=5),
        dict(id="pass", utc=BASE - timedelta(seconds=15), driver_number=5),
        dict(id="outside", utc=BASE + timedelta(seconds=5.001)),
    ]
    group, = radio_conversations(events=events)
    assert group.transcripts == (a,)
    row, = group.to_dict()["calls"]
    assert [(e["event_id"], e["offset_seconds"]) for e in row["events"]] == [
        ("pit", -5), ("pass", 15)]
    assert row["timing_basis"] == "published" and row["marker_utc"] == BASE.isoformat()
    assert not radio_conversations(events=events, before=0, after=0)
    assert not radio_conversations(events=[])


def test_duplicate_intervals_exclude_model_variants_and_overlaps(store):
    a = store.save(call(1, 10, "Box"))
    store.save(replace(a, model="other"))
    store.save(call(2, 3, "Box", sha256=a.entry.sha256, start=8.1))
    store.save(call(3, 4, "Box"))
    assert duplicate_recordings() == []
    b = store.save(call(4, 5, "Stay out", sha256=a.entry.sha256))
    before = store.versions()
    group, = duplicate_recordings(store=store)
    assert group["clip_ids"] == [a.clip_id, b.clip_id]
    assert group["transcript_ids"][-1] == b.transcript_id
    assert (group["source_start"], group["source_end"]) == (8, 10)
    assert group["sha256"] == a.entry.sha256
    assert store.versions() == before


@pytest.mark.parametrize("format", ["srt", "vtt"])
def test_cli_compilation_respects_choice_order_repeats_and_exact_bounds(store, capsys, format):
    a = store.save(call(1, 0, "Box"))
    b = store.save(call(2, 10, "Stay out", number=2, start=9, end=12))
    c = store.save(call(3, 90, "Push", start=8.2, end=10.5))
    args = ["conversations", "--library", "library", "--pick", "2", "--pick", "1",
            "--pick", "2", "-o", "cut.json", "--captions", "cut." + format,
            "--edit-list", "edits.json", "--gap", "0.25", "--json"]
    main(args)
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == 2 and payload["kind"] == "conversations"
    assert payload["conversations"] == [g.to_dict() for g in radio_conversations()]
    jsonschema.validate(payload, json_schema("conversations"))
    project = Project.from_file("cut.json")
    assert [p.clip_id for p in project.entries] == [c.clip_id, a.clip_id, b.clip_id, c.clip_id]
    assert json.loads(Path("edits.json").read_text()) == edit_list(project, gap=.25)
    captions = parse_subtitles(Path("cut." + format).read_text(), format)
    assert [(cue.start, cue.text) for cue in captions] == [
        (.25, "[AAA] Push"), (2.8, "[AAA] Box"), (5.05, "[BBB] Stay out"), (8.3, "[AAA] Push"),
    ]
    with pytest.raises(SystemExit):
        main(args)
    assert not capsys.readouterr().out


def test_cli_export_exact_revision_even_with_covering_review(store, capsys):
    a = store.save(call(1, 0, "Box"))
    wider = store.save(replace(a, start=7, end=11))
    store.review(wider.transcript_id, [Caption(1, 2, "Stay out")])
    main(["conversations", "--pick", "1", "--captions", "chosen.srt"])
    captions = parse_subtitles(Path("chosen.srt").read_text(), "srt")
    assert [cue.text for cue in captions] == ["[AAA] Stay out", "[AAA] Box"]


def test_cli_event_and_timeline_context_and_duplicates(store, capsys):
    a = store.save(call(1, 0, "Lift and coast"))
    store.save(call(2, 5, "Box", number=2, sha256=a.entry.sha256))
    Path("log.json").write_text(json.dumps([dict(id="pit\x1b[1m", utc=a.entry.date)]))
    Path("race.json").write_text(json.dumps(dict(year=2026, race="Test", session_type="Race",
        clips=[dict(driver="AAA", driver_number=5, date=a.entry.date, timing="published",
                    clip_id=a.clip_id, context_position=2, context_pit_stops=["AAA stop"])])))
    args = ["conversations", "--events", "log.json", "--timeline", "race.json", "--topic", "fuel"]
    main(args)
    out = capsys.readouterr().out
    assert "position  2" in out and "AAA stop" in out and "\x1b" not in out
    main(args + ["--json"])
    group, = json.loads(capsys.readouterr().out)["conversations"]
    jsonschema.validate(group, json_schema("conversation"))
    row, = group["calls"]
    assert row["context"]["position"] == 2 and row["events"][0]["offset_seconds"] == 0
    main(["duplicates", "--json"])
    payload = json.loads(capsys.readouterr().out)
    jsonschema.validate(payload, json_schema("duplicates"))
    assert payload == dict(schema_version=2, kind="duplicates", groups=duplicate_recordings())


@pytest.mark.parametrize("options", [
    ["--pick", "2", "-o", "cut.json"], ["--pick", "1"], ["--captions", "bad.srt"],
    ["--pick", "1", "--captions", "bad.txt"], ["--pick", "1", "-o", "cut.json", "--edit-list", "cut.json"],
    ["--pick", "1", "-o", "cut.json", "--captions", "protected.srt"], ["--gap", "2"], ["--after", "3"],
    ["--pick", "1", "-o", "cut.json", "--captions", "cut.srt", "--gap", "-1"], ["--events", "null.json"],
])
def test_cli_invalid_options_leave_existing_files_alone(store, capsys, options):
    store.save(call(1, 0, "Box"))
    Path("protected.srt").write_text("old")
    Path("null.json").write_text("null")
    with pytest.raises(SystemExit):
        main(["conversations", "--json", *options])
    streams = capsys.readouterr()
    assert streams.err and not streams.out
    assert Path("protected.srt").read_text() == "old"
    assert not Path("cut.json").exists() and not Path("cut.srt").exists()
