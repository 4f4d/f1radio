# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline terminal and Python round trips using synthetic MPEG frames."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from f1radio import (CueSheet, PlaybackError, RadioTimeline, RecordingCalibration,
                     Segment, attach_recording, sync_timeline)
from f1radio.cli import main

FRAME = bytes.fromhex("fffb9000") + bytes(413)
T = datetime(2026, 3, 29, 5, 14, 2, 79000, tzinfo=timezone.utc)


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("webbrowser.open", lambda *a: pytest.fail("unexpected browser"))
    monkeypatch.setattr("f1radio.playback.play_audio", lambda *a, **kw: pytest.fail("whole file"))
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_segment", player)
    data = CueSheet.builtin(2026, "Japan").timeline_dict()
    data["replay_origin"] = T.isoformat()
    data["clips"].reverse()  # CLI indices must refer to the order shown by timeline.
    save(tmp_path / "events.json", data)
    (tmp_path / "private.mp3").write_bytes(FRAME * 210)
    return player


def attach():
    return attach_recording("events.json", "private.mp3", segments={1: Segment(0, 1), 2: Segment(3, 4)})


def test_attach_share_and_rebind(tmp_path, local, capsys):
    main(["attach", "events.json", "--audio", "private.mp3",
          "--segment", "1=0:1", "--segment", "2=3:4"])
    timeline = RadioTimeline.from_file("events-attached.json")
    assert [c.segment.start_seconds for c in timeline.clips] == [0, 3]
    assert [c.reference.video_seconds for c in timeline.clips] == [564, 665]
    assert timeline.bookmarks[0].reference.video_seconds == 435
    assert not timeline.visible_at_elapsed(2048.920)
    first, = timeline.visible_at_elapsed(2048.921)
    assert first.recording_path == str(tmp_path / "private.mp3")
    assert first.audio_available and first.local_path is None and first.timing == "event"
    assert first.to_dict()["reference"]["evidence"] == "Race control"
    cmd = ["timeline", "events-attached.json", "--elapsed", "2048.921", "--details"]
    with pytest.raises(SystemExit):
        main(cmd + ["--play", "2"])
    main(cmd)
    output = capsys.readouterr().out
    assert "local segment" in output and "665s" not in output
    local.assert_not_called()
    main(cmd + ["--play", "1"])
    local.assert_called_once_with(first.recording_path, 0, 1, block=True)

    main(["share", "events-attached.json", "-o", "shared.json"])
    share = (tmp_path / "shared.json").read_text()
    assert all(k not in share for k in ("private.mp3", "local_path", "recording_url", str(tmp_path)))
    portable = RadioTimeline.from_file("shared.json")
    assert not portable.clips[0].audio_available and portable.clips[0].reference == first.reference
    with pytest.raises(PlaybackError):
        portable.clips[1].play()
    (tmp_path / "private.mp3").rename(tmp_path / "mine.mp3")
    main(["attach", "shared.json", "--audio", "mine.mp3", "-o", "bound.json"])
    rebound = RadioTimeline.from_file("bound.json")
    assert rebound.portable_dict() == portable.portable_dict()
    rebound.clips[1].play(block=False)
    local.assert_called_with(str(tmp_path / "mine.mp3"), 3, 4, block=False)


def test_single_scan_and_changed_file(tmp_path, local, monkeypatch):
    from f1radio import audio

    path = save(tmp_path / "bound.json", attach())
    scan = Mock(wraps=audio.inspect_recording)
    monkeypatch.setattr(audio, "inspect_recording", scan)
    timeline = RadioTimeline.from_file(path)
    for clip in timeline.clips:
        assert clip.audio_available
    assert scan.call_count == 1
    media = tmp_path / "private.mp3"
    # Same byte count, same duration, different edition.
    (tmp_path / "other.mp3").write_bytes(FRAME * 209 + FRAME[:-1] + b"x")
    (tmp_path / "other.mp3").replace(media)
    assert not timeline.clips[0].audio_available
    with pytest.raises(PlaybackError):
        timeline.clips[0].play()
    assert RadioTimeline.from_file(path).recording_issue == "mismatch"
    with pytest.raises(ValueError, match="mismatch"):
        attach_recording(path, media)
    with pytest.raises(SystemExit) as failed:
        main(["verify", str(path)])
    assert failed.value.code == 1
    local.assert_not_called()


@pytest.mark.parametrize("name", ["../private.mp3", "https://a.b/audio.mp3", "a:track.mp3",
                                  "//server/track.mp3", "sub\\private.mp3", "/abs.mp3", 4, "a.wav"])
def test_unsafe_recording_bindings_stay_silent(name, tmp_path):
    data = attach()
    data["recording"]["local_path"] = name
    t = RadioTimeline._from_data(data, tmp_path)
    assert t.recording_issue == "unsafe" and not any(c.audio_available for c in t.clips)


def test_no_link_escape_or_output_overwrite(tmp_path):
    alias = tmp_path / "alias.mp3"
    alias.symlink_to(tmp_path / "private.mp3")
    with pytest.raises(ValueError):
        attach_recording("events.json", alias, segments={1: Segment(0, 1)})
    with pytest.raises(ValueError):
        attach_recording("events.json", "private.mp3", directory=tmp_path / "elsewhere",
                         segments={1: Segment(0, 1)})
    with pytest.raises(SystemExit):
        main(["attach", "events.json", "--audio", "private.mp3", "--segment", "1=0:1",
              "-o", "events.json"])
    assert "recording" not in json.loads((tmp_path / "events.json").read_text())


@pytest.mark.parametrize("args", [
    [], ["0=1:2"], ["1=-1:2"], ["1=1:1"], ["1=2:1"], ["1=0:999"],
    ["1=0:inf"], ["1=nan:1"], ["1=0:1", "1=2:3"], ["3=0:1"], ["1=1"], ["1=a:b"],
])
def test_reject_bad_segments(args, tmp_path):
    with pytest.raises(SystemExit) as exc:
        main(["attach", "events.json", "--audio", "private.mp3"] +
             [word for item in args for word in ("--segment", item)])
    assert exc.value.code == 1 and not (tmp_path / "events-attached.json").exists()


@pytest.mark.parametrize("edit", [
    {"local_path": "private.mp3"}, {"segment": None}, {"segment": {"start_seconds": 0}},
    {"segment": {"start_seconds": True, "end_seconds": 1}},
    {"segment": {"start_seconds": 1, "end_seconds": 7}}, {"reference": {}},
    {"timing": "audio"}, {"lap": 1}, {"date": T.isoformat()},
])
def test_malformed_manifest_cannot_relax_range_or_change_reference(edit, tmp_path):
    data = attach()
    data["clips"][0].update(edit)
    with pytest.raises(ValueError):
        RadioTimeline._from_data(data, tmp_path)


def test_sync_preserves_ranges_and_strips_bindings(tmp_path):
    source = save(tmp_path / "play.json", attach())
    portable = sync_timeline(source)
    assert "local_path" not in json.dumps(portable)
    t = RadioTimeline._from_data(portable, tmp_path)
    assert t.clips[0].segment == Segment(0, 1) and t.clips[0].recording_path is None
    assert t.bookmarks[0].reference.confidence == "lap"
    kept = sync_timeline(source, keep_audio=True)
    assert RadioTimeline._from_data(kept, tmp_path).clips[0].audio_available
    kept["bookmark_references"][0]["driver"] = "OTHER"
    with pytest.raises(ValueError, match="disagree"):
        RadioTimeline._from_data(kept, tmp_path)


def test_uncut_recording_with_anchors(tmp_path):
    fit = RecordingCalibration.from_anchors([(n, T + timedelta(seconds=n)) for n in (0, 2, 5)])
    src = save(tmp_path / "raw.json", dict(year=2026, race="Japan", session_type="Race", clips=[
        dict(driver="ABC", recording_seconds=1.25, recording_end_seconds=2.5)]))
    data = sync_timeline(src, origin=T, calibration=fit)
    output = save(tmp_path / "aligned.json", data)
    t = RadioTimeline._from_data(attach_recording(output, "private.mp3"), tmp_path)
    c, = t.visible_at_elapsed(1.25)
    assert c.timing == "calibrated" and c.segment == Segment(1.25, 2.5)
    assert c.audio_available


@pytest.mark.parametrize("bookmark", [True, False])
def test_recording_cannot_also_play_in_full(bookmark, tmp_path):
    data = attach()
    data["recording"]["sha256"] = "0" * 64
    if bookmark:
        data["bookmarks"][0]["local_path"] = "private.mp3"
    else:
        data["clips"].append(dict(driver="ABC", date=T.isoformat(), local_path="private.mp3",
                                  clip_id="f1r1_" + "a" * 64))
    with pytest.raises(ValueError, match="individual MP3"):
        RadioTimeline._from_data(data, tmp_path)
    del data["recording"]
    with pytest.raises(ValueError, match="individual MP3"):
        attach_recording(save(tmp_path / "new.json", data), "private.mp3")


def test_calibration_cannot_disagree_with_segment(tmp_path):
    fit = RecordingCalibration.from_anchors([(n, T + timedelta(seconds=n)) for n in (0, 2, 5)])
    src = save(tmp_path / "raw.json", dict(year=2026, race="Japan", session_type="Race", clips=[
        dict(driver="ABC", recording_seconds=1, segment=Segment(2, 3).to_dict())]))
    with pytest.raises(ValueError, match="Calibrated segment"):
        sync_timeline(src, origin=T, calibration=fit)
    assert Segment(1, 1.001).end_seconds == 1.001
