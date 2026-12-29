# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise terminal previews with synthetic MP3 frames and silent players."""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from f1radio import Clip, LapBookmark, PlaybackError, Segment, playback
from f1radio.recording import Recording

FRAME = bytes.fromhex("fffb9000") + bytes(413)


@pytest.fixture
def players(monkeypatch):
    sound, ffplay = Mock(), Mock()
    monkeypatch.setitem(sys.modules, "playsound3", SimpleNamespace(playsound=sound))
    monkeypatch.setattr(playback.shutil, "which", lambda name: "ffplay")
    monkeypatch.setattr(playback.subprocess, "Popen", ffplay)
    return sound, ffplay


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "radio clip.mp3"
    path.write_bytes(FRAME * 100)
    return Clip("ABC", 1, "Driver", "Team", "", "", 1, "https://example.invalid", str(path))


def test_preview_stopped_before_worker_never_starts(clip, players):
    preview = playback.Preview()
    preview.stop()
    preview.play(clip)
    for player in players:
        player.assert_not_called()


def test_stop_during_start_reaps_player(clip, players):
    sound, _ = players
    preview = playback.Preview()
    handle = Mock()

    def start(path, block):
        preview.stop()
        return handle

    sound.side_effect = start
    preview.play(clip)
    preview.stop()
    handle.stop.assert_called_once()
    handle.wait.assert_called_once()


def test_bookmark_finishes_before_stop(clip, players):
    sound, ffplay = players
    preview = playback.Preview()
    preview.play(LapBookmark("ABC", 1, "Radio", clip.local_path))
    preview.stop()
    sound.assert_called_once_with(clip.local_path, block=False)
    sound.return_value.wait.assert_called_once()
    sound.return_value.stop.assert_not_called()
    ffplay.assert_not_called()


@pytest.mark.parametrize("segment", [False, True])
def test_stop_interrupts_worker_and_reaps_player(segment, clip, players, tmp_path):
    sound, ffplay = players
    started, stopped = Event(), Event()

    def wait(**kwargs):
        started.set()
        assert stopped.wait(timeout=3)
        return None, b""

    if segment:
        clip.segment = Segment(0.125, 0.625)
        clip._recording = Recording.inspect(tmp_path / "radio clip.mp3")
        clip.local_path = None
        ffplay.return_value.returncode = -9
        finish = ffplay.return_value.communicate
        stop = ffplay.return_value.kill
    else:
        finish = sound.return_value.wait
        stop = sound.return_value.stop
    finish.side_effect = wait
    stop.side_effect = stopped.set
    preview = playback.Preview()
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(preview.play, clip)
        assert started.wait(timeout=2)
        assert not worker.done()
        preview.stop()
        preview.stop()
        worker.result(timeout=2)
    stop.assert_called_once()
    finish.assert_called_once()
    if segment:
        sound.assert_not_called()
        command, = ffplay.call_args.args
        assert command[-2:] == ["-i", clip.recording_path]
        assert command[command.index("-ss") + 1] == "0.125000"
        assert command[command.index("-af") + 1] == "atrim=duration=0.500000"
        finish.assert_called_once_with(timeout=10.5)
    else:
        ffplay.assert_not_called()
        sound.assert_called_once_with(clip.local_path, block=False)


@pytest.mark.parametrize("segment", [False, True])
def test_changed_audio_cannot_fall_back_or_download(clip, players, tmp_path, segment):
    path = tmp_path / "radio clip.mp3"
    clip.download = Mock(side_effect=AssertionError("unexpected download"))
    if segment:
        clip.segment = Segment(0, 1)
        clip._recording = Recording.inspect(path)
    path.write_bytes(FRAME * 80 if segment else b"not audio")
    with pytest.raises(PlaybackError):
        playback.Preview().play(clip)
    for player in players:
        player.assert_not_called()


def test_whole_clip_error_reaches_worker(clip, players):
    sound, _ = players
    sound.return_value.wait.side_effect = OSError("device unavailable")
    with pytest.raises(PlaybackError, match="device unavailable"):
        playback.Preview().play(clip)


def test_device_failure_is_not_silent(clip, players):
    sound, _ = players
    sound.return_value.subprocess.poll.return_value = 1
    with pytest.raises(PlaybackError, match="status 1"):
        playback.Preview().play(clip)


@pytest.mark.parametrize("local_path", [None, "https://example.invalid/radio.mp3", "//host/radio.mp3"])
def test_missing_or_remote_paths_stay_silent(clip, players, local_path):
    clip.local_path = local_path
    with pytest.raises(PlaybackError):
        playback.Preview().play(clip)
    for player in players:
        player.assert_not_called()
