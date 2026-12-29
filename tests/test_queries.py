"""Offline frame, JSON Lines and event matching contracts."""

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from f1radio import ClipList, RadioTimeline, cache
from f1radio.cli import main
from f1radio.queries import EventMatch, batches, match_events


ORIGIN = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
TIE = ORIGIN + timedelta(seconds=2.5)
END = ORIGIN + timedelta(seconds=8)
EVENT = {"id": "cut", "utc": "2026-01-01T13:00:02.500+01:00"}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.Clip.play", lambda *a: pytest.fail("unexpected playback"))
    monkeypatch.setattr("f1radio.Clip.download", lambda *a: pytest.fail("unexpected download"))


@pytest.fixture
def source(tmp_path):
    data = {
        "year": 2026, "race": "Example", "session_type": "Race",
        "replay_origin": ORIGIN.isoformat(), "replay_end": END.isoformat(),
        "clips": [
            {"driver": "XYZ", "date": END.isoformat(), "driver_number": 11, "timing": "event"},
            {"driver": "ABC", "date": "2026-01-01T12:00:02.5Z", "driver_number": 44,
             "timing": "calibrated", "sources": ["openf1"], "context_position": 2,
             "local_path": "secret.mp3", "note": "secret", "context_events": ["secret"]},
            {"driver": "XYZ", "date": EVENT["utc"], "driver_number": 11, "sources": ["openf1"]},
            {"driver": "ABC", "date": "2026-01-01T12:00:02.5000009Z", "driver_number": 44,
             "lap": 4, "recording_url": "https://secret.invalid/radio"},
            {"driver": "POST", "date": "2026-01-01T12:00:08.000001Z"},
            {"driver": "PRE", "date": "2026-01-01T11:59:59Z"},
        ],
        "bookmarks": [{"driver": "ABC", "lap": 7, "note": "secret"}],
    }
    path = tmp_path / "picks.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


@pytest.fixture
def timeline(source):
    return RadioTimeline.from_file(source)


def test_frames_keep_every_tie_without_reparsing(timeline, monkeypatch):
    monkeypatch.setattr("f1radio.replay._parse_iso_datetime", lambda *a: pytest.fail("reparsed"))
    monkeypatch.setattr(timeline, "visible_at", lambda *a: pytest.fail("scanned history"))
    clips = timeline.clips
    tied = timeline.between(ORIGIN, TIE.astimezone(timezone(timedelta(hours=5))))
    assert isinstance(tied, ClipList)
    assert tied == clips[1:4]
    assert timeline.between(TIE, END) == clips[4:5]
    assert timeline.between(END, END) == timeline.between(END, TIE) == []
    assert timeline.between(ORIGIN, END) == clips[1:5]
    assert timeline.between(ORIGIN, END, driver=" abc ") == [clips[1], clips[3]]
    assert timeline.between(ORIGIN, END, driver=11) == [clips[2], clips[4]]
    assert timeline.between(ORIGIN, END, driver=99) == []
    assert timeline.between(ORIGIN, END + timedelta(seconds=1)) == clips[1:]


def test_elapsed_clamps_and_seek_restores_visible_history(timeline):
    assert timeline.between_elapsed(-2, 0) == timeline.clips[:1]
    assert timeline.between_elapsed(0, 2.5, driver=44) == [timeline.clips[1], timeline.clips[3]]
    assert timeline.between_elapsed(2.5, 90) == timeline.clips[4:5]
    assert timeline.between_elapsed(8, 90) == timeline.between_elapsed(90, 0) == []
    assert timeline.visible_at_elapsed(0) == timeline.clips[:1]
    assert timeline.between_elapsed(0, 8) == timeline.clips[1:5]


def test_invalid_frames_and_selectors(timeline):
    naive = ORIGIN.replace(tzinfo=None)
    for args in ((naive, END), (ORIGIN, naive)):
        with pytest.raises(ValueError, match="timezone"):
            timeline.between(*args)
    for driver in (True, 0, -1, "", "  ", 1.5):
        with pytest.raises(ValueError, match="driver"):
            timeline.between(ORIGIN, END, driver=driver)
    for value in (False, float("nan"), float("inf"), 1e30):
        with pytest.raises(ValueError):
            timeline.between_elapsed(0, value)
    with pytest.raises(ValueError):
        list(batches(timeline, elapsed=0, at=END))


def test_no_clock_and_untimed_bookmarks(timeline):
    timeline.clock = None
    rows = list(batches(timeline))
    assert all("elapsed_seconds" not in row and "phase" not in row for row in rows)
    assert sum(len(row["markers"]) for row in rows) == 6
    with pytest.raises(ValueError, match="origin"):
        timeline.between_elapsed(0, 1)
    with pytest.raises(ValueError, match="origin"):
        list(batches(timeline, elapsed=0))
    with pytest.raises(ValueError, match="end"):
        list(batches(timeline, post_race=True))
    empty = RadioTimeline([], year=2026, race="Example", session_type="Race",
                          bookmarks=timeline.bookmarks)
    assert not list(batches(empty)) and not empty.between(ORIGIN, END)
    assert not match_events(empty, [EVENT])


def test_jsonl_batches_export_only_selected_metadata(source, timeline, capsys):
    main(["timeline", source, "--jsonl"])
    out, err = capsys.readouterr()
    assert "Excluded 1 lap-only bookmark" in err
    assert "secret" not in out
    rows = [json.loads(line) for line in out.splitlines()]
    assert rows == list(timeline.batches())
    assert [row["phase"] for row in rows] == ["pre", "race", "race", "post"]
    assert [row["elapsed_seconds"] for row in rows] == [-1, 2.5, 8, 8.000001]
    assert [len(row["markers"]) for row in rows] == [1, 3, 1, 1]
    assert [m["row"] for row in rows for m in row["markers"]] == list(range(1, 7))
    tied = rows[1]
    assert tied["kind"] == "radio_batch" and tied["schema_version"] == 1
    assert tied["utc"] == TIE.isoformat()
    assert tied["markers"][0] == dict(row=2, driver="ABC", driver_number=44, position=2,
                                       clip_id=timeline.clips[1].clip_id, lap=None, timing="calibrated")
    assert [m["timing"] for m in tied["markers"]] == ["calibrated", "published", "marker"]


@pytest.mark.parametrize("args, indices", [
    (["--at", TIE.isoformat()], [1, 2, 3, 4]),
    (["--elapsed", "999"], [1, 2, 3, 4, 5]),
    (["--post-race"], [6]),
    (["--elapsed", "-10"], []),
])
def test_jsonl_scopes(source, args, indices, capsys):
    main(["timeline", source, "--jsonl", *args])
    out, _ = capsys.readouterr()
    assert [m["row"] for line in out.splitlines() for m in json.loads(line)["markers"]] == indices


@pytest.mark.parametrize("args", [
    ["--bookmarks"], ["--play", "1"], ["--details"], ["--at", "2026-01-01T12:00:00"],
    ["--elapsed", "nan"], ["--elapsed", "2", "--post-race"],
])
def test_jsonl_rejects_conflicts_and_bad_frames_before_output(source, args, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["timeline", source, "--jsonl", *args])
    out, err = capsys.readouterr()
    assert exc.value.code and not out and err


def test_event_windows_and_order(timeline):
    events = [dict(EVENT, id="one", driver_number=44), EVENT, dict(EVENT, id="none", driver_number=9)]
    hits = timeline.match_events(events, before=3.5, after=5.5)
    assert all(isinstance(hit, EventMatch) and hit.event_utc == TIE for hit in hits)
    assert [hit.event_id for hit in hits] == ["one"] * 2 + ["cut"] * 5
    assert [hit.row for hit in hits] == [2, 4, 1, 2, 3, 4, 5]
    assert [hit.offset_seconds for hit in hits] == [0, 0, -3.5, 0, 0, 0, 5.5]
    assert [hit.clip for hit in hits[2:]] == timeline.clips[:5]
    assert hits[0].clip_id == timeline.clips[1].clip_id
    assert hits[0].timing == "calibrated"
    assert [hit.row for hit in match_events(timeline, [EVENT], before=0, after=0)] == [2, 3, 4]
    assert [hit.row for hit in match_events(timeline, [dict(EVENT, utc=TIE)], after=0)] == [1, 2, 3, 4]
    assert match_events(timeline, []) == []


def test_event_microseconds_and_out_of_order_events(timeline):
    earlier = dict(id="before", utc=TIE - timedelta(microseconds=440000))
    later = dict(id="after", utc=TIE + timedelta(microseconds=561000))
    hits = match_events(timeline, [later, earlier], before=0.561, after=0.44)
    assert [(h.event_id, h.offset_seconds) for h in hits] == [
        ("after", -0.561), ("after", -0.561), ("after", -0.561),
        ("before", 0.44), ("before", 0.44), ("before", 0.44),
    ]
    assert not match_events(timeline, [later, earlier], before=0.560999, after=0.439999)


@pytest.mark.parametrize("events", [
    None, {}, "event", [None], [{}], [EVENT, EVENT], [dict(EVENT, id=" ")], [dict(EVENT, id=1)],
    [dict(EVENT, utc="2026-01-01T12:00:00")], [dict(EVENT, utc=ORIGIN.replace(tzinfo=None))],
    [dict(EVENT, utc="9999-12-31T23:59:59Z")], [dict(EVENT, driver_number=True)],
    [dict(EVENT, driver_number=0)], [dict(EVENT, driver_number="11")], [dict(EVENT, driver_number=None)],
    [dict(EVENT, driver=44)],
])
def test_bad_events(timeline, events):
    with pytest.raises(ValueError):
        match_events(timeline, events)


@pytest.mark.parametrize("value", [True, None, -1, float("nan"), float("inf"), 1e30])
def test_bad_windows(timeline, value):
    with pytest.raises(ValueError):
        match_events(timeline, [EVENT], after=value)
    with pytest.raises(ValueError):
        match_events(timeline, [], before=value)


def test_match_cli(source, tmp_path, capsys):
    path = tmp_path / "events.json"
    path.write_text(json.dumps([dict(EVENT, driver_number=44)]), encoding="utf-8")
    cmd = ["match", source, str(path), "--before", "0", "--after", "0"]
    main([*cmd, "--json"])
    out, err = capsys.readouterr()
    assert not err and "secret" not in out
    value = json.loads(out)
    assert value["schema_version"] == 1 and value["kind"] == "event_matches"
    assert [hit["row"] for hit in value["matches"]] == [2, 4]
    hit = value["matches"][0]
    assert hit["event_id"] == "cut" and hit["event_utc"] == TIE.isoformat()
    assert hit["offset_seconds"] == 0 and hit["timing"] == "calibrated"
    assert hit["clip_id"] and hit["lap"] is None
    main(cmd)
    assert "cut  +0.000000s  ABC" in capsys.readouterr().out
    path.write_text(json.dumps([EVENT, {}]), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main([*cmd, "--json"])
    out, err = capsys.readouterr()
    assert exc.value.code and not out and "Event 2" in err


@pytest.mark.skipif(not shutil.which("node"), reason="Optional Node.js example")
def test_node_playhead_handles_rewinds_and_forward_seeks(source, capsys):
    main(["timeline", source, "--jsonl"])
    example = Path(__file__).resolve().parents[1] / "examples" / "playhead.mjs"
    result = subprocess.run(["node", str(example)], input=capsys.readouterr().out,
                            text=True, capture_output=True, check=True, timeout=10)
    assert result.stdout.splitlines() == [
        "0s append (none)", "2.5s append ABC#2 XYZ#3 ABC#4", "2.5s append (none)",
        "8s append XYZ#5", "1s replace (none)", "8s replace ABC#2 XYZ#3 ABC#4 XYZ#5",
    ]
