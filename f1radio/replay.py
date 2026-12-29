# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline timeline for local, user-authorized recordings and JSON exports."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Optional, TYPE_CHECKING

from f1radio.audio import valid_audio
from f1radio.cache import CACHE_FORMAT_VERSION, CacheManager, get_cache_dir
from f1radio.clock import ReplayClock
from f1radio.exceptions import CacheError
from f1radio.identity import row_id
from f1radio.models import Clip, ClipContext, ClipList, PlaybackSource
from f1radio.recording import Recording, Segment, reject_whole_recording
from f1radio.schema import check_timeline, mark_timeline
from f1radio.utils import _parse_iso_datetime

if TYPE_CHECKING:
    from f1radio.cues import Cue
    from f1radio.queries import EventMatch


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


def _read_json(path):
    source = Path(path).expanduser()
    if not source.is_file() or source.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Expected a local timeline JSON file no larger than 8 MiB")
    try:
        return json.loads(source.read_text(encoding="utf-8"))
    except RecursionError as error:
        raise ValueError("Timeline JSON is nested too deeply") from error


def _archive_audio_root(year, race, kind, archive_key):
    """Trust absolute archive paths only for a matching, owned session."""
    manager = CacheManager(offline=True)
    try:
        meta = manager.load_metadata(year, archive_key, kind)
    except (CacheError, OSError, ValueError, RecursionError):
        return None
    if (not meta or meta.get("session_key") is not None or meta.get("archive_key") != archive_key
            or meta.get("year") != year or meta.get("race") != race or meta.get("session_type") != kind):
        return None
    return manager.get_cache_path(year, archive_key, kind) / "audio"


def _local_audio(value, directory, cache_audio_root):
    if not isinstance(value, str) or not value or "\x00" in value or value.startswith(("//", "\\\\")):
        return None
    if ":" in value and not Path(value).is_absolute():
        return None
    raw = Path(value)
    if raw.suffix.lower() != ".mp3" or ".." in raw.parts:
        return None
    root = directory
    if raw.is_absolute():
        root = cache_audio_root()
        if root is None or raw.parent != root or root.is_symlink() or root.parent.is_symlink():
            return None
    file = root / raw
    try:
        resolved = file.resolve()
        if file.is_symlink() or not resolved.is_relative_to(root.resolve()):
            return None
        return str(resolved) if valid_audio(resolved) else None
    except (OSError, ValueError, RuntimeError):
        return None


def _reference(value, driver, lap, when=None, timing="lap"):
    from f1radio.cues import Cue

    try:
        cue = Cue(**value)
    except TypeError as error:
        raise ValueError("Invalid video reference") from error
    if ((lap is not None and type(lap) is not int) or cue.driver != driver or cue.confidence != timing
            or (cue.date and _timestamp(cue.date) != when)
            or (lap is not None and not cue.lap <= lap <= (cue.lap_end or cue.lap))):
        raise ValueError("Video reference and marker disagree")
    return cue


@dataclass(frozen=True)
class LapBookmark:
    """A local lap reference with no known replay time."""

    driver: str
    lap: int
    note: str
    local_path: Optional[str] = None
    reference: Optional[Cue] = None

    @property
    def audio_available(self) -> bool:
        return bool(self.local_path and valid_audio(self.local_path))

    def playback_source(self) -> Optional[PlaybackSource]:
        """Return a validated local MP3 for a host player."""
        return PlaybackSource._local(self.local_path)

    def play(self, block: bool = True) -> None:
        """Play only an attached, still-valid local MP3."""
        from f1radio.exceptions import PlaybackError
        from f1radio.playback import play_audio

        if not self.local_path or not Path(self.local_path).is_file():
            raise FileNotFoundError("No local audio for this bookmark. Attach a local MP3 first.")
        if not self.audio_available:
            raise PlaybackError("The local MP3 is invalid or incomplete. Replace it before playback.")
        play_audio(self.local_path, block=block)


def _bookmark(row, index, directory, cache_audio_root, reference):
    if not isinstance(row, dict) or row.keys() - {"driver", "lap", "note", "local_path"}:
        raise ValueError(f"Bookmark {index} accepts only driver, lap, note and local_path")
    for name in ("driver", "note"):
        if not isinstance(row.get(name), str) or not row[name].strip():
            raise ValueError(f"Bookmark {index} requires a {name}")
    if type(row.get("lap")) is not int or row["lap"] <= 0:
        raise ValueError(f"Bookmark {index} requires a positive lap number")
    return LapBookmark(row["driver"], row["lap"], row["note"],
                       _local_audio(row.get("local_path"), directory, cache_audio_root),
                       _reference(reference, row["driver"], row["lap"]) if reference is not None else None)


class RadioTimeline:
    """UTC-ordered clips and separate lap bookmarks in manifest order."""

    def __init__(self, clips, *, year, race, session_type, session_key=None,
                 archive_key=None, bookmarks=(), clock=None, recording=None, recording_issue=None):
        self.year = year
        self.race = race
        self.session_type = session_type
        self.session_key = session_key
        self.archive_key = archive_key
        self.clock: Optional[ReplayClock] = clock
        self.recording: Optional[Recording] = recording
        self.recording_issue: Optional[str] = recording_issue
        self.bookmarks: list[LapBookmark] = list(bookmarks)
        self.clips = ClipList(sorted(clips, key=lambda c: _parse_iso_datetime(c.date)))
        self._times = [_parse_iso_datetime(c.date) for c in self.clips]

    @classmethod
    def from_session(cls, session):
        """Build a timeline from an already loaded session or selection."""
        return cls(session.clips, year=session.year, race=session.race,
                   session_type=session.session_type, session_key=session.session_key,
                   archive_key=session.archive_key)

    @classmethod
    def from_file(cls, path):
        """Read a local manifest without resolving URLs or contacting a provider."""
        source = Path(path).expanduser()
        return cls._from_data(_read_json(source), source.resolve().parent)

    @classmethod
    def _from_data(cls, data, directory, *, identity_data=None):
        if not isinstance(data, dict) or ("clips" not in data and "bookmarks" not in data):
            raise ValueError("Expected a clips or bookmarks array")
        check_timeline(data)
        original = data if identity_data is None else identity_data
        if not isinstance(data.get("clips", []), list):
            raise ValueError("Expected a clips array")
        if not isinstance(data.get("bookmarks", []), list):
            raise ValueError("Expected a bookmarks array")
        year, race, kind = data.get("year"), data.get("race"), data.get("session_type")
        key = data.get("session_key")
        if type(year) is not int or not isinstance(race, str) or not race.strip():
            raise ValueError("Expected year, race and session_type")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("Expected year, race and session_type")
        if key is not None and (type(key) is not int or key <= 0):
            raise ValueError("Invalid session key")
        archive_key = data.get("archive_key")
        if archive_key is not None and (
            not isinstance(archive_key, str) or len(archive_key) > 200
            or not re.fullmatch(r"[0-9]{4}(?:-[a-z0-9]+){2,}", archive_key)
            or not archive_key.startswith(f"{year}-")
        ):
            raise ValueError("Invalid archive key")

        @cache
        def cache_audio_root():
            # Consult the cache at most once and only for absolute paths.
            if key is not None:
                return get_cache_dir() / f"v{CACHE_FORMAT_VERSION}_session_{key}" / "audio"
            if archive_key:
                return _archive_audio_root(year, race, kind, archive_key)
            return None

        @cache
        def inspect_local(path):
            return Recording.inspect(Path(path))

        clock = None
        if "replay_origin" in data or "replay_end" in data:
            end = _timestamp(data["replay_end"]) if "replay_end" in data else None
            clock = ReplayClock(_timestamp(data.get("replay_origin")), end)
        recording = issue = None
        if "recording" in data:
            recording, issue = Recording.read(data["recording"], directory)
        clips = ClipList()
        for index, row in enumerate(data.get("clips", [])):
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
            note = row.get("note")
            if note is not None and not isinstance(note, str):
                raise ValueError(f"Clip {index} has invalid note")
            timing = row.get("timing")
            url = row.get("recording_url")
            if timing is None and isinstance(url, str) and url.startswith("https://livetiming.formula1.com/static/"):
                timing = "published"
            if timing not in (None, "event", "audio", "published", "marker", "filename", "calibrated"):
                raise ValueError(f"Clip {index} has invalid timing")
            sources = row.get("sources", [])
            if not isinstance(sources, list) or any(
                name not in ("openf1", "f1archive", "local") for name in sources
            ):
                raise ValueError(f"Clip {index} has invalid sources")
            archive_id = row.get("archive_id")
            if archive_id is not None and (type(archive_id) is not int or archive_id <= 0):
                raise ValueError(f"Clip {index} has invalid archive_id")
            reference = None
            if "reference" in row:
                reference = _reference(row["reference"], driver, row.get("reported_lap", lap),
                                       stamp, timing)
            segment = None
            if "segment" in row:
                try:
                    segment = Segment(**row["segment"])
                except TypeError as error:
                    raise ValueError(f"Clip {index} has an invalid segment") from error
                if row.get("local_path") is not None:
                    raise ValueError("Choose either a bounded segment or an individual MP3")
                if recording and segment.end_seconds > recording.duration_seconds:
                    raise ValueError("Segment ends beyond the recording duration")
            audio = _local_audio(row.get("local_path"), directory, cache_audio_root)
            # Bind legacy local identity to this exact edition, including
            # the interval between reading the manifest and pressing play.
            media = None
            if audio and "clip_id" not in row and not row.get("recording_url"):
                media = inspect_local(audio)
            clip_id = row_id(original, original["clips"][index], index,
                             audio_sha=media.sha256 if media else None)
            clips.append(Clip(driver, number, row.get("driver_name") or driver, row.get("team") or "",
                              row.get("time") or stamp.strftime("%H:%M:%S UTC"), date,
                              lap, "", audio, context, note=note, sources=tuple(sources),
                              archive_id=archive_id, timing=timing, reference=reference,
                              segment=segment, _recording=recording if segment else None,
                              clip_id=clip_id, _local_media=media))
        if recording and not any(c.segment for c in clips):
            raise ValueError("A recording needs at least one segment")
        rows = data.get("bookmarks", [])
        refs = data.get("bookmark_references", [None] * len(rows))
        if not isinstance(refs, list) or len(refs) != len(rows):
            raise ValueError("Expected one reference per bookmark")
        bookmarks = [_bookmark(row, index, directory, cache_audio_root, refs[index])
                     for index, row in enumerate(rows)]
        if recording:
            reject_whole_recording(data["recording"], directory, [*clips, *bookmarks])
        references = tuple(c.reference for c in [*clips, *bookmarks] if c.reference)
        if references:
            from f1radio.cues import CueSheet
            CueSheet(year, race, kind, references, key)
        return cls(clips, year=year, race=race, session_type=kind, session_key=key,
                   archive_key=archive_key, bookmarks=bookmarks, clock=clock,
                   recording=recording, recording_issue=issue)

    def portable_dict(self) -> dict:
        """Share only known timeline fields. Never include a local binding or download URL."""
        result = dict(year=self.year, race=self.race, session_type=self.session_type,
                      session_key=self.session_key, clips=[], bookmarks=[])
        if self.archive_key:
            result["archive_key"] = self.archive_key
        if self.clock:
            result["replay_origin"] = self.clock.origin.isoformat()
            if self.clock.end:
                result["replay_end"] = self.clock.end.isoformat()
        for clip in self.clips:
            row = clip.to_dict()
            row.pop("local_path")
            row.pop("recording_url")
            if clip.reference and clip.lap != clip.reference.lap:
                row["reported_lap"] = clip.reference.lap
            result["clips"].append({k: v for k, v in row.items() if v not in (None, "", [])})
        for item in self.bookmarks:
            result["bookmarks"].append(dict(driver=item.driver, lap=item.lap, note=item.note))
        if any(b.reference for b in self.bookmarks):
            result["bookmark_references"] = [
                b.reference.to_dict() if b.reference else None for b in self.bookmarks
            ]
        if self.recording:
            result["recording"] = self.recording.portable()
        return mark_timeline(result)

    def between(self, previous_utc: datetime, current_utc: datetime, *, driver=None) -> ClipList:
        """All markers in (previous, current], including every tied recording."""
        from f1radio.queries import between
        return between(self, previous_utc, current_utc, driver=driver)

    def between_elapsed(self, previous_seconds: float, current_seconds: float, *, driver=None) -> ClipList:
        """Frame query in seconds relative to this timeline's replay origin."""
        from f1radio.queries import between_elapsed
        return between_elapsed(self, previous_seconds, current_seconds, driver=driver)

    def match_events(self, events, *, before: float = 5, after: float = 15) -> list[EventMatch]:
        """Match local event mappings using an inclusive window in seconds."""
        from f1radio.queries import match_events
        return match_events(self, events, before=before, after=after)

    def batches(self, *, at=None, elapsed=None, post_race=False):
        """Iterate portable batches by UTC instant, preserving ties."""
        from f1radio.queries import batches
        return batches(self, at=at, elapsed=elapsed, post_race=post_race)

    def visible_at_elapsed(self, seconds: float) -> ClipList:
        """Use the stored replay clock. Stop at the last frame on overshoot."""
        if self.clock is None:
            raise ValueError("Missing replay origin. Run f1radio sync first")
        when = self.clock.at(seconds)
        return self.visible_at(min(when, self.clock.end) if self.clock.end else when)

    def post_race(self) -> ClipList:
        """Return later messages separately, without revealing them on the last lap."""
        if self.clock is None or self.clock.end is None:
            raise ValueError("Post-race markers require a replay end time")
        return ClipList(self.clips[self._cursor(self.clock.end):])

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
