# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Verify UTC alignment, provider isolation, replay boundaries and local audio."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from f1radio import (CueSheet, RadioTimeline, RaceTiming, RecordingCalibration, TimingEvent,
                     sync_timeline)
from f1radio.cli import main

T = datetime(2026, 5, 24, 20, 9, 47, 755000, tzinfo=timezone.utc)
END = T + timedelta(seconds=100)
MP3 = (bytes.fromhex("fffb9000") + bytes(413)) * 2


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))


@pytest.fixture
def timing():
    return RaceTiming(2026, "Canadian Grand Prix", 11291, T, END, timedelta(hours=-4),
                      {"NOR": END}, (TimingEvent(END, 2, "CHEQUERED FLAG"),),
                      {"NOR": [(T, T + timedelta(seconds=60), 1),
                               (T + timedelta(seconds=60), END, 2)]})


def write(path, clips, **options):
    data = dict(year=2026, race="Canada", session_type="Race", clips=clips)
    data.update(options)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_sync_elapsed_pause_seek_and_post_race(tmp_path, timing, capsys):
    rows = [dict(driver="NOR", date=(T + timedelta(seconds=t)).isoformat())
            for t in [100.001, 60, -1, 100, 0]]
    src = write(tmp_path / "in.json", rows, bookmarks=[dict(driver="ABC", lap=3, note="later")])
    data = sync_timeline(src, timing=timing)
    assert [c["phase"] for c in data["clips"]] == ["pre", "race", "race", "race", "post"]
    assert [c.get("lap") for c in data["clips"]] == [None, 1, 2, 2, None]
    assert data["race"] == timing.race and data["session_key"] == 11291
    out = tmp_path / "out.json"
    out.write_text(json.dumps(data))
    timeline = RadioTimeline.from_file(out)
    assert [len(timeline.visible_at_elapsed(t)) for t in (0, 100, 100, 101, -2)] == [2, 4, 4, 4, 0]
    assert timeline.post_race() == [timeline.clips[-1]]
    main(["timeline", str(out), "--elapsed", "1000"])
    assert "4 visible clips" in capsys.readouterr().out
    main(["timeline", str(out), "--post-race", "--details"])
    result = capsys.readouterr().out
    assert "1 visible clips" in result and data["clips"][-1]["date"] in result
    with pytest.raises(SystemExit):
        main(["timeline", str(out), "--elapsed", "100", "--play", "5"])
    with pytest.raises(ValueError, match="origin"):
        RadioTimeline.from_file(src).visible_at_elapsed(1)
    with pytest.raises(ValueError, match="end"):
        RadioTimeline.from_file(src).post_race()


def test_provider_filename_is_only_a_comparison(tmp_path, capsys):
    url = "https://livetiming.formula1.com/static/2026/Race/TeamRadio/NOR_1_20260524_161435.mp3"
    src = write(tmp_path / "in.json", [dict(driver="NOR", date="2026-05-24T20:14:54.503Z",
                                            recording_url=url, local_path="/private/cache/abc.mp3")])
    main(["sync", str(src), "--origin", T.isoformat(), "--utc-offset=-04:00", "--json"])
    data = json.loads(capsys.readouterr().out)
    row, = data["clips"]
    assert row["timing"] == "published" and row["date_minus_filename_seconds"] == 19.503
    assert row["elapsed_seconds"] == 306.748 and row["filename_utc"].endswith("20:14:35+00:00")
    assert url not in str(data) and "/private" not in str(data)
    main(["sync", str(src), "--origin", T.isoformat(), "--utc-offset=-04:00"])
    assert "+19.503s" in capsys.readouterr().out


def test_calibrate_then_correct_lap_and_reopen(tmp_path, timing, capsys):
    src = write(tmp_path / "test.json", [dict(driver="NOR", recording_seconds=30, lap=31)])
    args = ["sync", str(src), "--origin", T.isoformat(), "--json"]
    for pos in (0, 50, 100):
        args.extend(["--anchor", f"{pos}={(T + timedelta(seconds=pos)).isoformat()}"])
    main(args)
    data = json.loads(capsys.readouterr().out)
    assert data["clips"][0]["timing"] == "calibrated"
    assert data["clips"][0]["elapsed_seconds"] == 30
    src.write_text(json.dumps(data))
    result = sync_timeline(src, timing=timing)
    src.write_text(json.dumps(result))
    again = sync_timeline(src, timing=timing)
    assert again == result
    assert again["clips"][0]["reported_lap"] == 31 and again["clips"][0]["lap"] == 1
    assert again["calibration"] == {"max_error": 0.0, "rate": 1.0}


def test_local_audio_stays_inside_manifest_directory(tmp_path):
    name = "NOR_1_20260524_161435.mp3"
    (tmp_path / name).write_bytes(MP3)
    src = write(tmp_path / "input.json", [dict(driver="NOR", local_path=name)])
    out = tmp_path / "playable.json"
    args = ["sync", str(src), "--origin", T.isoformat(), "--utc-offset=-04:00", "--keep-audio"]
    main(args + ["-o", str(out)])
    row, = json.loads(out.read_text())["clips"]
    assert row["timing"] == "filename" and row["elapsed_seconds"] == 287.245
    assert row["local_path"] == name and RadioTimeline.from_file(out).clips[0].audio_available
    assert name not in str(sync_timeline(src, origin=T, utc_offset=timedelta(hours=-4)))
    with pytest.raises(SystemExit):
        main(args + ["-o", str(tmp_path / "other" / "playable.json")])


def test_timing_cli_and_offline_request(tmp_path, timing, capsys, monkeypatch):
    api = Mock(return_value=timing)
    monkeypatch.setattr("f1radio.timing.load_timing", api)
    main(["timing", "2026", "Canada", "--json", "--events", "--offline"])
    info = json.loads(capsys.readouterr().out)
    assert info["finish_times"]["NOR"] == END.isoformat() and info["events"][0]["lap"] == 2
    main(["timing", "2026", "Canada", "--events"])
    assert "CHEQUERED FLAG" in capsys.readouterr().out
    monkeypatch.setattr("f1radio.sync.load_timing", api)
    src = write(tmp_path / "timeline.json", [dict(driver="NOR", date=T.isoformat())])
    main(["sync", str(src), "--tracinginsights", "--offline"])
    api.assert_called_with(2026, "Canadian Grand Prix", offline=True)
    assert "NOR" in capsys.readouterr().out


def test_cue_reference_kept_and_verified(tmp_path):
    data = CueSheet.builtin(2026, "Japan").timeline_dict()
    src = tmp_path / "cues.json"
    src.write_text(json.dumps(data))
    adjusted = sync_timeline(src, origin=datetime(2026, 3, 29, 5, 14, tzinfo=timezone.utc))
    assert adjusted["clips"][0]["reference"]["video_seconds"] == 564
    assert len(adjusted["bookmarks"]) == 1
    data["clips"][0]["reference"]["driver"] = "RUS"
    src.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="disagree"):
        sync_timeline(src, origin=T)


@pytest.mark.parametrize("change", [
    {"year": 2025}, {"race": "Japan"}, {"session_type": "Sprint"}, {"session_key": 11280},
    {"replay_origin": "2026-03-29T05:00:00Z"}, {"replay_end": "2026-07-04T14:40:00Z"},
    {"clips": [dict(driver="NOR", date="2026-03-29T05:48:11Z")]},
])
def test_mismatch_rejected(tmp_path, timing, change):
    options = dict(clips=[])
    options.update(change)
    path = write(tmp_path / "in.json", **options)
    with pytest.raises(ValueError):
        sync_timeline(path, timing=timing)


@pytest.mark.parametrize("row", [
    dict(driver="NOR"), dict(driver="NOR", recording_seconds=3),
    dict(driver="NOR", date="2026-03-08"), dict(driver="NOR", filename="invalid.mp3"),
    dict(driver="NOR", date=T.isoformat(), timing="verified"), None,
])
def test_bad_times_rejected(tmp_path, row):
    path = write(tmp_path / "in.json", [row])
    with pytest.raises(ValueError):
        sync_timeline(path, origin=T)


@pytest.mark.parametrize("option", [
    [], ["--origin", "no-offset"], ["--tolerance", "30"], ["--anchor", "5"],
    ["--utc-offset=+25:00"], ["--utc-offset=+00:91"], ["--keep-audio"],
])
def test_bad_cli_options_fail_closed(tmp_path, option):
    src = write(tmp_path / "in.json", [])
    with pytest.raises(SystemExit) as exc:
        main(["sync", str(src), *option])
    assert exc.value.code == 1
