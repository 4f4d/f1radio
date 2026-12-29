# Copyright 2026 4f4d
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Optional audio playback for f1radio clips."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from typing import Callable, Optional, Union

from f1radio.audio import MAX_RECORDING_BYTES, valid_audio
from f1radio.exceptions import PlaybackError
from f1radio.models import Clip, PlaybackSource
from f1radio.replay import LapBookmark

logger = logging.getLogger("f1radio")


def _start_segment(
    path: str, start_seconds: float, end_seconds: float
) -> tuple[Callable[[], None], Callable[[], None]]:
    """Start bounded playback and return callbacks to stop and reap ffplay."""
    # Layer III starts at 8 kbps. Bound timestamps before passing them to
    # ffplay's microsecond parser and the platform's subprocess timeout.
    max_seconds = MAX_RECORDING_BYTES / 1000
    if not all(
        type(value) in (int, float) and 0 <= value <= max_seconds
        for value in (start_seconds, end_seconds)
    ) or end_seconds - start_seconds < 0.000001:
        raise PlaybackError("Expected a finite, positive MP3 playback interval")
    if os.path.islink(path) or not os.path.isfile(path):
        raise FileNotFoundError(f"Expected a regular local MP3 file: {path}")
    player = shutil.which("ffplay")
    if not player:
        raise PlaybackError("Segment playback requires ffplay (FFmpeg) on PATH.")

    duration = end_seconds - start_seconds
    length = f"{duration:.6f}"
    # Restrict both the demuxer and the input protocol. Also cap decoded
    # audio, since -t alone can include a frame past the requested end.
    command = [
        player, "-nodisp", "-autoexit", "-nostats", "-loglevel", "error",
        "-vn", "-sn", "-protocol_whitelist", "file", "-f", "mp3",
        "-ss", f"{start_seconds:.6f}", "-t", length, "-af", f"atrim=duration={length}",
        "-i", os.path.abspath(path),
    ]
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
    except OSError as exc:
        raise PlaybackError(f"Could not start ffplay: {exc}") from exc

    def finish():
        try:
            _, errors = process.communicate(timeout=duration + 10)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.communicate()
            raise PlaybackError("ffplay timed out during segment playback") from exc
        # ffplay can report decode or audio-device errors with exit code 0.
        if process.returncode or errors.strip():
            raise PlaybackError(
                "ffplay failed to play the MP3 segment. Check the file and audio device."
            )

    return process.kill, finish


def play_segment(
    path: str, start_seconds: float, end_seconds: float, block: bool = True
) -> None:
    """Play only a local MP3 interval via ffplay. Seeking is frame-granular."""
    _, finish = _start_segment(path, start_seconds, end_seconds)
    if block:
        finish()
    else:
        def background():
            try:
                finish()
            except PlaybackError as exc:
                logger.warning("Background playback failed: %s", exc)

        threading.Thread(target=background, daemon=True).start()


def _get_playsound():
    try:
        from playsound3 import playsound
    except ImportError:
        raise PlaybackError(
            "Audio playback requires the 'playback' extra. "
            "Install it with: pip install 'f1radio[playback]'"
        )
    return playsound


def play_audio(path: str, block: bool = True) -> None:
    """Play an MP3 file.

    Requires the playback extra: pip install 'f1radio[playback]'
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Audio file not found: {path}")

    playsound = _get_playsound()
    if block:
        try:
            playsound(path)
        except Exception as e:
            raise PlaybackError(f"Playback failed: {e}")
    else:
        def _play():
            try:
                playsound(path)
            except Exception as e:
                logger.warning(f"Background playback failed: {e}")

        thread = threading.Thread(target=_play, daemon=True)
        thread.start()


class Preview:
    """One local preview. Run play() in a worker and stop() from the UI."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stopped = False
        self._stop_player: Optional[Callable[[], None]] = None

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            stop, self._stop_player = self._stop_player, None
        if stop:
            self._cancel(stop)

    @staticmethod
    def _cancel(stop: Callable[[], None]) -> None:
        try:
            stop()
        except ProcessLookupError:
            pass  # The player exited between completion and cancellation.

    def play(self, item: Union[Clip, LapBookmark, PlaybackSource]) -> None:
        if self._stopped:
            return
        if isinstance(item, PlaybackSource):
            if (item.end is None or not os.path.isabs(item.path)
                    or item.path.startswith(("//", "\\\\"))):
                raise PlaybackError("Expected a bounded local playback source.")
            stop, finish = _start_segment(item.path, item.start, item.end)
        elif isinstance(item, Clip) and item.segment:
            path = item.recording_path
            if not path:
                raise PlaybackError("No matching recording for this segment. Use f1radio attach")
            stop, finish = _start_segment(path, item.segment.start_seconds, item.segment.end_seconds)
        else:
            # playsound3 can fetch URLs. Validate the same absolute filename
            # we pass to it, and reject network shares before inspecting it.
            path = os.path.abspath(item.local_path) if item.local_path else None
            if not path or path.startswith(("//", "\\\\")) or not valid_audio(path):
                raise PlaybackError("No valid local MP3 for this item.")
            playsound = _get_playsound()
            if self._stopped:
                return
            try:
                sound = playsound(path, block=False)
                stop = sound.stop

                def finish():
                    # Sound.wait() discards the device backend's exit status.
                    sound.wait()
                    code = sound.subprocess.poll()
                    if isinstance(code, int) and code:
                        raise PlaybackError(f"Audio device backend exited with status {code}")
            except Exception as exc:
                raise PlaybackError(f"Playback failed: {exc}") from exc

        # Stop can arrive while a backend starts. Publish its handle atomically
        # or stop it here, then always wait in the worker to reap the player.
        with self._lock:
            cancelled = self._stopped
            if not cancelled:
                self._stop_player = stop
        try:
            if cancelled:
                self._cancel(stop)
            finish()
        except Exception as exc:
            if not self._stopped:
                raise PlaybackError(f"Playback failed: {exc}") from exc
        finally:
            with self._lock:
                self._stop_player = None
