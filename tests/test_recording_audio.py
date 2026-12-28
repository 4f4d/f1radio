"""Exercise long MP3 inspection and bounded playback without a media player."""

import hashlib
import subprocess
from threading import Event
from unittest.mock import Mock

import pytest

from f1radio import audio, playback
from f1radio.exceptions import PlaybackError


FRAME = bytes.fromhex("fffb9000") + bytes(413)  # MPEG-1 128 kbps, 44100 Hz
FAST = bytes.fromhex("fffba200") + bytes(519)  # MPEG-1 160 kbps, padded
SLOW = bytes.fromhex("ffe38000") + bytes(413)  # MPEG-2.5 64 kbps, 11025 Hz


def test_inspect_vbr_hashes_tags_and_counts_actual_frames(tmp_path):
    path = tmp_path / "race.mp3"
    # A 128 KiB ID3v2.4 tag with footer, followed by alternating bitrates.
    tag = b"ID3" + bytes([4, 0, 16, 0, 8, 0, 0]) + bytes(131072 + 10)
    data = tag + (FRAME + FAST) * 100 + b"TAG" + bytes(125)
    path.write_bytes(data)
    digest, duration = audio.inspect_recording(path)
    assert digest == hashlib.sha256(data).hexdigest()
    assert duration == pytest.approx(200 * 1152 / 44100)
    path.write_bytes(SLOW * 3)
    assert audio.inspect_recording(path)[1] == pytest.approx(3 * 576 / 11025)


@pytest.mark.parametrize("marker,encoder", [(b"Xing", b"LAME"), (b"Info", b"Lavc")])
def test_metadata_frame_delay_and_padding_do_not_add_audio(tmp_path, marker, encoder):
    path = tmp_path / "race.mp3"
    first = bytearray(FRAME)
    first[36:40] = marker
    first[40:44] = (15).to_bytes(4, "big")
    first[44:48] = (1000000).to_bytes(4, "big")  # Deliberately stale count
    first[156:160] = encoder
    first[177:180] = ((576 << 12) + 240).to_bytes(3, "big")
    path.write_bytes(first + FRAME * 20)
    assert audio.inspect_recording(path)[1] == pytest.approx((20 * 1152 - 816) / 44100)


def test_recording_limit_is_independent_of_download_limit(tmp_path, monkeypatch):
    path = tmp_path / "race.mp3"
    monkeypatch.setattr(audio, "MAX_AUDIO_BYTES", 2 * len(FRAME))
    monkeypatch.setattr(audio, "MAX_RECORDING_BYTES", 3 * len(FRAME))
    path.write_bytes(FRAME * 3)
    assert not audio.valid_audio(path)
    assert audio.inspect_recording(path)[1] > 0
    path.write_bytes(FRAME * 4)
    with pytest.raises(ValueError):
        audio.inspect_recording(path)


@pytest.mark.parametrize("data", [
    b"", FRAME, FRAME * 2 + b"x", FRAME * 2 + FAST[:-1],
    b"ID3" + bytes([4, 0, 0, 127, 127, 127, 127]) + FRAME * 2,
])
def test_invalid_recordings_rejected(tmp_path, data):
    path = tmp_path / "race.mp3"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        audio.inspect_recording(path)


def test_no_symlink_inspection_or_playback(tmp_path):
    path = tmp_path / "race.mp3"
    path.write_bytes(FRAME * 4)
    link = tmp_path / "link.mp3"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        audio.inspect_recording(link)
    with pytest.raises(FileNotFoundError):
        playback.play_segment(str(link), 0, 1)


@pytest.fixture
def player(tmp_path, monkeypatch):
    path = tmp_path / "-race; test.mp3"
    path.write_bytes(FRAME * 100)
    launch = Mock()
    launch.return_value.returncode = 0
    launch.return_value.communicate.return_value = (None, b"")
    monkeypatch.setattr(playback.shutil, "which", lambda name: "/bin/ffplay")
    monkeypatch.setattr(playback.subprocess, "Popen", launch)
    return str(path), launch


def test_segment_command_is_local_and_bounded(player):
    path, launch = player
    playback.play_segment(path, 1.125, 1.625)
    command, = launch.call_args.args
    assert command[0] == "/bin/ffplay"
    assert command[-2:] == ["-i", path]
    assert not launch.call_args.kwargs.get("shell")
    assert command[command.index("-f") + 1] == "mp3"
    assert command[command.index("-protocol_whitelist") + 1] == "file"
    assert float(command[command.index("-ss") + 1]) == 1.125
    assert float(command[command.index("-t") + 1]) == 0.5
    assert command[command.index("-af") + 1] == "atrim=duration=0.500000"
    launch.return_value.communicate.assert_called_once()


@pytest.mark.parametrize("start,end", [
    (-1, 3), (1, 1), (0, float("inf")), (float("nan"), 3), (True, 2), (0, 1e-10),
])
def test_bad_intervals_do_not_start_playback(player, start, end):
    path, launch = player
    with pytest.raises(PlaybackError):
        playback.play_segment(path, start, end)
    launch.assert_not_called()


def test_missing_ffplay_does_not_fall_back_to_whole_recording(player, monkeypatch):
    path, launch = player
    monkeypatch.setattr(playback.shutil, "which", lambda name: None)
    monkeypatch.setattr(playback, "play_audio", Mock())
    with pytest.raises(PlaybackError, match="ffplay"):
        playback.play_segment(path, 0, 1)
    launch.assert_not_called()
    playback.play_audio.assert_not_called()


def test_segment_errors_reported_even_with_zero_exit_status(player):
    path, launch = player
    launch.return_value.communicate.return_value = (None, b"Failed to open device")
    with pytest.raises(PlaybackError, match="ffplay"):
        playback.play_segment(path, 0, 1)


def test_segment_timeout_stops_and_reaps_player(player):
    path, launch = player
    process = launch.return_value
    process.communicate.side_effect = [subprocess.TimeoutExpired("ffplay", 11), (None, b"")]
    with pytest.raises(PlaybackError, match="timed out"):
        playback.play_segment(path, 0, 1)
    process.kill.assert_called_once()
    assert process.communicate.call_count == 2


def test_segment_background_wait(player):
    path, launch = player
    started, release, finished = Event(), Event(), Event()

    def wait(timeout):
        started.set()
        release.wait(timeout=3)
        finished.set()
        return None, b""

    launch.return_value.communicate.side_effect = wait
    try:
        playback.play_segment(path, 0, 1, block=False)
        assert started.wait(timeout=2)
        assert not finished.is_set()
    finally:
        release.set()
        assert finished.wait(timeout=2)
