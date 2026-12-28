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

from f1radio.audio import MAX_RECORDING_BYTES
from f1radio.exceptions import PlaybackError

logger = logging.getLogger("f1radio")


def play_segment(
    path: str, start_seconds: float, end_seconds: float, block: bool = True
) -> None:
    """Play only a local MP3 interval via ffplay. Seeking is frame-granular."""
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

    if block:
        finish()
    else:
        def background():
            try:
                finish()
            except PlaybackError as exc:
                logger.warning("Background playback failed: %s", exc)

        threading.Thread(target=background, daemon=True).start()


def play_audio(path: str, block: bool = True) -> None:
    """Play an MP3 file.

    Requires the playback extra: pip install 'f1radio[playback]'
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Audio file not found: {path}")

    try:
        from playsound3 import playsound
    except ImportError:
        raise PlaybackError(
            "Audio playback requires the 'playback' extra. "
            "Install it with: pip install 'f1radio[playback]'"
        )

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
