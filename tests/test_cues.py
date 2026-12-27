# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Public references never fetch a video, read user files or infer speech times."""

import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from f1radio import Cue, CueSheet, RadioTimeline
from f1radio.cli import main


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected socket"))
    browser = Mock(return_value=True)
    monkeypatch.setattr("webbrowser.open", browser)
    return browser


@pytest.mark.parametrize("name,key,count,bookmarks", [
    ("Australia", 11234, 1, 1), ("Chinese Grand Prix", 11245, 3, 0),
    ("Japanese", 11253, 2, 1), ("Miami", 11280, 2, 0),
])
def test_builtin_round_trip(tmp_path, name, key, count, bookmarks, no_network, capsys):
    main(["cues", "2026", name, "--json"])
    community = tmp_path / "community.json"
    community.write_text(capsys.readouterr().out, encoding="utf-8")
    sheet = CueSheet.from_file(community)
    assert sheet == CueSheet.builtin(2026, name)
    assert sheet.session_key == key
    assert all(c.confidence in ("event", "lap") for c in sheet.cues)
    export = tmp_path / "replay.json"
    main(["cues", "--file", str(community), "-o", str(export)])
    timeline = RadioTimeline.from_file(export)
    assert len(timeline.clips) == count
    assert len(timeline.bookmarks) == bookmarks
    assert all(c.timing == "event" and "https://www.youtube.com/" in c.note
               and not c.recording_url and not c.local_path for c in timeline.clips)
    assert all(not c.local_path for c in timeline.bookmarks)
    no_network.assert_not_called()


def test_open_is_explicit_and_cutoff_cannot_expose_later_cues(no_network, capsys):
    args = ["cues", "2026", "Japan", "--at", "2026-03-29T05:48:11Z"]
    main(args)
    result = capsys.readouterr().out
    assert "564s" in result and "665s" not in result and "435s" not in result
    with pytest.raises(SystemExit):
        main(args + ["--open", "2"])
    no_network.assert_not_called()
    main(args + ["--open", "1"])
    no_network.assert_called_once_with("https://www.youtube.com/watch?v=12zxTQJXfGw&t=564s")


def test_keep_reported_audio_and_event_separate():
    cue = Cue("ABC", "Reply", "a1234567890", 5, 6, event_utc="2025-01-01T00:00:00Z",
              audio_utc="2025-01-01T00:00:30Z", evidence="Timecode on authorized recording")
    sheet = CueSheet(2025, "Example", "R", [cue])
    assert not sheet.through(datetime(2025, 1, 1, tzinfo=timezone.utc)).cues
    row, = sheet.timeline_dict()["clips"]
    assert row["date"] == cue.audio_utc and row["timing"] == "audio"
    assert row["reference"]["event_utc"] == cue.event_utc
    with pytest.raises(ValueError):
        sheet.through(datetime(2025, 1, 1))


@pytest.mark.parametrize("edit", [
    {"video_id": "../example/"}, {"video_id": "https://example.com"},
    {"video_seconds": -1}, {"video_seconds": True}, {"lap": 0}, {"lap_end": 4},
    {"note": "bad\x1b[31m"}, {"driver": None}, {"evidence": []}, {"local_path": "x.mp3"},
    {"event_utc": "2026-03-08T01:02:03"}, {"event_utc": "2026-03-15T01:02:03Z"},
    {"audio_utc": "2026-03-08T04:19:12Z", "evidence": None},
])
def test_bad_community_cue(tmp_path, edit):
    data = CueSheet.builtin(2026, "Australia").to_dict()
    data["cues"][0].update(edit)
    src = tmp_path / "local.json"
    src.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        CueSheet.from_file(src)


@pytest.mark.parametrize("options", [
    {"race": "Chinese Grand Prix"}, {"session_key": 11280}, {"session_type": "Sprint"},
    {"year": 2025}, {"cues": None}, {"urls": ["https://example.com"]},
])
def test_invalid_sheet(tmp_path, options):
    sheet = CueSheet.builtin(2026, "Japan").to_dict()
    sheet.update(options)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet))
    with pytest.raises(ValueError):
        CueSheet.from_file(path)


def test_cues_do_not_overwrite_input_or_guess_unknown_races(tmp_path):
    export = tmp_path / "example.json"
    export.write_text("keep")
    for args in ([], ["2026", "Monaco"], ["2026", "Japan", "-o", str(export)],
                 ["2026", "Japan", "--file", str(export)], ["2026", "Miami", "-o", "not.csv"]):
        with pytest.raises(SystemExit):
            main(["cues", *args])
    assert export.read_text() == "keep"
