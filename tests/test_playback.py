"""Check optional playback without a sound device or any real recordings."""

import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from f1radio.exceptions import PlaybackError
from f1radio.playback import play_audio


@pytest.fixture
def local_path(tmp_path):
    path = tmp_path / "sample file.mp3"
    path.touch()
    return str(path)


def test_player_is_not_invoked_for_missing_audio(monkeypatch, tmp_path):
    player = Mock()
    monkeypatch.setitem(sys.modules, "playsound3", SimpleNamespace(playsound=player))
    with pytest.raises(FileNotFoundError):
        play_audio(str(tmp_path / "missing.mp3"))
    player.assert_not_called()


def test_missing_extra_reports_install_command(monkeypatch, local_path):
    monkeypatch.setitem(sys.modules, "playsound3", None)
    with pytest.raises(PlaybackError, match=r"f1radio\[playback\]"):
        play_audio(local_path)


def test_blocking_player_reports_decoder_failure(monkeypatch, local_path):
    error = OSError("decoder unavailable")
    player = Mock(side_effect=error)
    monkeypatch.setitem(sys.modules, "playsound3", SimpleNamespace(playsound=player))
    with pytest.raises(PlaybackError, match="decoder unavailable"):
        play_audio(local_path)
    player.assert_called_once_with(local_path)


def test_background_playback_returns_before_player_exits(monkeypatch, local_path):
    started, release, finished = Event(), Event(), Event()

    def player(path):
        started.set()
        release.wait(timeout=3)
        finished.set()

    fake = Mock(side_effect=player)
    monkeypatch.setitem(sys.modules, "playsound3", SimpleNamespace(playsound=fake))
    try:
        play_audio(local_path, block=False)
        assert started.wait(timeout=2)
        assert not finished.is_set()
        fake.assert_called_once_with(local_path)
    finally:
        release.set()
        assert finished.wait(timeout=2)
