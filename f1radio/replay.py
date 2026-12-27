# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline timeline for local, user-authorized recordings and JSON exports."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path

from f1radio.audio import valid_audio
from f1radio.cache import CACHE_FORMAT_VERSION, get_cache_dir
from f1radio.models import Clip, ClipContext, ClipList
from f1radio.utils import _parse_iso_datetime


def _context(row, index):
    """Restore only the typed fields emitted by Clip.to_dict()."""
    data = {}
    for definition in fields(ClipContext):
        name = definition.name
        field = "context_" + name
        if field not in row:
            continue
        value = row[field]
        if name in ("events", "overtakes", "pit_stops"):
            valid = isinstance(value, list) and all(isinstance(item, str) for item in value)
        elif name in ("position", "stint_number", "tyre_age", "lap_number"):
            valid = value is None or (type(value) is int and value >= 0)
        else:
            valid = value is None or isinstance(value, str)
        if not valid:
            raise ValueError(f"Clip {index} has invalid {field}")
        data[name] = value
    return ClipContext(**data)


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:[0-5]\d)", value
    ):
        raise ValueError("Expected an ISO timestamp with UTC offset")
    return _parse_iso_datetime(value)


def _local_audio(value, directory, session_key):
    if not isinstance(value, str) or not value or "\x00" in value or value.startswith(("//", "\\\\")):
        return None
    if ":" in value and not Path(value).is_absolute():
        return None
    raw = Path(value)
    if raw.suffix.lower() != ".mp3" or ".." in raw.parts:
        return None
    root = directory
    if raw.is_absolute():
        if not session_key:
            return None
        root = get_cache_dir() / f"v{CACHE_FORMAT_VERSION}_session_{session_key}" / "audio"
        if raw.parent != root or root.is_symlink() or root.parent.is_symlink():
            return None
    file = root / raw
    try:
        resolved = file.resolve()
        if file.is_symlink() or not resolved.is_relative_to(root.resolve()):
            return None
        return str(resolved) if valid_audio(resolved) else None
    except (OSError, ValueError, RuntimeError):
        return None


class RadioTimeline:
    """A local list ordered by UTC, safe to query repeatedly after rewinds."""

    def __init__(self, clips, *, year, race, session_type, session_key=None):
        self.year = year
        self.race = race
        self.session_type = session_type
        self.session_key = session_key
        self.clips = ClipList(sorted(clips, key=lambda c: _parse_iso_datetime(c.date)))
        self._times = [_parse_iso_datetime(c.date) for c in self.clips]

    @classmethod
    def from_session(cls, session):
        """Build a timeline from an already loaded session or selection."""
        return cls(session.clips, year=session.year, race=session.race,
                   session_type=session.session_type, session_key=session.session_key)

    @classmethod
    def from_file(cls, path):
        """Read a local manifest without resolving URLs or contacting a provider."""
        source = Path(path).expanduser()
        if not source.is_file() or source.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Expected a local timeline JSON file no larger than 8 MiB")
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except RecursionError as error:
            raise ValueError("Timeline JSON is nested too deeply") from error
        if not isinstance(data, dict) or not isinstance(data.get("clips"), list):
            raise ValueError("Expected a clips array")
        year, race, kind = data.get("year"), data.get("race"), data.get("session_type")
        key = data.get("session_key")
        if type(year) is not int or not isinstance(race, str) or not race.strip():
            raise ValueError("Expected year, race and session_type")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("Expected year, race and session_type")
        if key is not None and (type(key) is not int or key <= 0):
            raise ValueError("Invalid session key")
        directory = source.resolve().parent
        clips = ClipList()
        for index, row in enumerate(data["clips"]):
            if not isinstance(row, dict):
                raise ValueError(f"Invalid clip {index}")
            date, driver = row.get("date"), row.get("driver")
            try:
                stamp = _timestamp(date)
            except (ValueError, OverflowError) as error:
                raise ValueError(f"Clip {index} requires an ISO timestamp with UTC offset") from error
            if not isinstance(driver, str) or not driver.strip():
                raise ValueError(f"Clip {index} requires a driver")
            context = _context(row, index)
            number, lap = row.get("driver_number", 0), row.get("lap")
            if lap is None:
                lap = context.lap_number
            if type(number) is not int or number < 0 or (
                lap is not None and (type(lap) is not int or lap < 0)
            ):
                raise ValueError(f"Invalid driver number or lap at clip {index}")
            if any(row.get(k) is not None and not isinstance(row[k], str)
                   for k in ("time", "driver_name", "team")):
                raise ValueError(f"Invalid clip labels at clip {index}")
            audio = _local_audio(row.get("local_path"), directory, key)
            clips.append(Clip(driver, number, row.get("driver_name") or driver, row.get("team") or "",
                              row.get("time") or stamp.strftime("%H:%M:%S UTC"), date,
                              lap, "", audio, context))
        return cls(clips, year=year, race=race, session_type=kind, session_key=key)

    def moments(self, window=0):
        """Group simultaneous markers from different drivers without fetching data."""
        from f1radio.highlights import moments
        return moments(self.clips, window=window)

    def _cursor(self, when: datetime) -> int:
        if not isinstance(when, datetime) or when.tzinfo is None or when.utcoffset() is None:
            raise ValueError("Specify a timezone-aware replay time")
        return bisect_right(self._times, when.astimezone(timezone.utc))

    def visible_at(self, when: datetime) -> ClipList:
        """Return only clips published by this timezone-aware replay time."""
        return ClipList(self.clips[:self._cursor(when)])

    def next_after(self, when: datetime):
        """Return the next marker strictly after an aware timestamp, or None."""
        index = self._cursor(when)
        return self.clips[index] if index < len(self.clips) else None
