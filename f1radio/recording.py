# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Private, edition-checked local audio for portable replay segments."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from f1radio.clock import _seconds


@dataclass(frozen=True)
class Segment:
    """A half-open range in one media file, independent of UTC and replay time."""

    start_seconds: float
    end_seconds: float

    def __post_init__(self):
        start, end = _seconds(self.start_seconds), _seconds(self.end_seconds)
        if start < 0 or end <= start or end < start + 0.001:
            raise ValueError("A segment needs nonnegative start and a later end (at least 1 ms)")

    def to_dict(self):
        return dict(start_seconds=self.start_seconds, end_seconds=self.end_seconds)


def _file_id(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _resolve(directory, name):
    if (not isinstance(name, str) or not name or not name.isprintable()
            or ":" in name or "\\" in name or name.startswith("/")
            or ".." in Path(name).parts or Path(name).suffix.lower() != ".mp3"):
        raise ValueError("Expected a relative MP3 path inside the timeline directory")
    root = Path(directory).resolve()
    path = root / name
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("Recording paths cannot use symbolic links")
    return path


@dataclass(frozen=True)
class Recording:
    """A file is inspected once for the entire timeline, never once per frame."""

    sha256: str
    duration_seconds: float
    _file: Optional[Path] = field(default=None, repr=False, compare=False)
    _identity: Optional[tuple] = field(default=None, repr=False, compare=False)

    @property
    def path(self) -> Optional[str]:
        try:
            if self._file and not self._file.is_symlink() and _file_id(self._file) == self._identity:
                return str(self._file)
        except OSError:
            pass
        return None

    def portable(self):
        return dict(sha256=self.sha256, duration_seconds=self.duration_seconds)

    @classmethod
    def inspect(cls, path):
        from f1radio.audio import inspect_recording

        identity = _file_id(path)
        sha, duration = inspect_recording(path)
        if identity != _file_id(path):
            raise ValueError("Recording changed while being checked")
        return cls(sha, duration, path, identity)

    @classmethod
    def read(cls, data, directory):
        if (not isinstance(data, dict) or data.keys() - {"sha256", "duration_seconds", "local_path"}
                or not isinstance(data.get("sha256"), str)
                or not re.fullmatch("[a-f0-9]{64}", data["sha256"])
                or _seconds(data.get("duration_seconds")) <= 0):
            raise ValueError("Invalid recording fingerprint or duration")
        expected = cls(data["sha256"], data["duration_seconds"])
        if "local_path" not in data:
            return expected, None
        try:
            path = _resolve(directory, data["local_path"])
        except (ValueError, OSError, RuntimeError):
            return expected, "unsafe"
        try:
            actual = cls.inspect(path)
        except FileNotFoundError:
            return expected, "missing"
        except (OSError, ValueError):
            return expected, "corrupt"
        if actual != expected:
            return expected, "mismatch"
        return actual, None


def reject_whole_recording(data, directory, items):
    """A separate clip or bookmark must never open the bounded file in full."""
    if "local_path" not in data:
        return
    try:
        path = _resolve(directory, data["local_path"])
    except (ValueError, OSError, RuntimeError):
        return  # The private binding was rejected by Recording.read().
    for item in items:
        if item.local_path and path.exists() and path.samefile(item.local_path):
            raise ValueError("A segmented recording cannot also be an individual MP3")


def attach_recording(path, audio, *, segments: Optional[Mapping[int, Segment]] = None,
                     directory=None) -> dict:
    """Bind the file to numbered markers in stable UTC order, never to lap-only notes.

    The returned manifest must be saved in directory (the input folder by default).
    Rebinding a shared timeline requires the exact same edition of the MP3.
    """
    from f1radio.replay import RadioTimeline, _read_json, _timestamp
    from f1radio.timing import validate_identity
    from f1radio.schema import mark_timeline

    source = Path(path).expanduser().resolve()
    directory = Path(directory).expanduser().resolve() if directory else source.parent
    data = _read_json(source)
    timeline = RadioTimeline._from_data(data, source.parent)
    validate_identity(timeline.year, timeline.race, timeline.session_type, timeline.session_key)
    rows = sorted(data.get("clips", []), key=lambda row: _timestamp(row["date"]))
    if source.parent != directory and any(
        row.get("local_path") for row in rows + data.get("bookmarks", [])
    ):
        raise ValueError("Keep existing clip and bookmark paths beside the input timeline")
    for row, clip in zip(rows, timeline.clips):
        row["clip_id"] = clip.clip_id
    for n, segment in (segments or {}).items():
        if type(n) is not int or not 1 <= n <= len(rows) or not isinstance(segment, Segment):
            raise ValueError("Choose a numbered timeline clip and a valid segment")
        if rows[n - 1].get("local_path"):
            raise ValueError("This marker already has an individual MP3")
        item = rows[n - 1]
        if (item.get("timing") == "calibrated" and "segment" in item
                and item["segment"]["start_seconds"] != segment.start_seconds):
            raise ValueError("Align a new calibrated start with sync and recording anchors")
        item["segment"] = segment.to_dict()
    if not any("segment" in row for row in rows):
        raise ValueError("Supply --segment N=START:END for at least one timeline clip")
    file = Path(audio).expanduser().absolute()
    try:
        name = file.relative_to(directory).as_posix()
    except ValueError:
        raise ValueError("Save the output beside the MP3 or in a parent directory") from None
    recording = Recording.inspect(_resolve(directory, name))
    if timeline.recording and timeline.recording != recording:
        raise ValueError("Recording fingerprint or duration mismatch. Choose the matching edition")
    for row in rows:
        if "segment" in row and row["segment"]["end_seconds"] > recording.duration_seconds:
            raise ValueError("Segment ends beyond the recording duration")
    data["recording"] = dict(recording.portable(), local_path=name)
    reject_whole_recording(data["recording"], directory, [*timeline.clips, *timeline.bookmarks])
    return mark_timeline(data)
