# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Portable ordered picks and explicit offline media resolution."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from f1radio.clock import _seconds
from f1radio.identity import validate_clip_id
from f1radio.models import Clip, PlaybackSource
from f1radio.recording import Recording, Segment
from f1radio.replay import RadioTimeline, _timestamp

_LIMIT = 8 * 1024 * 1024


def _text(value, *, empty=False):
    if (not isinstance(value, str) or (not empty and not value.strip())
            or (value and not value.isprintable())):
        raise ValueError("Expected printable project text")
    if re.search(r"://|\\|/[^/\s]+\.\w+|(?:^|[\s'\"(=])(?:file:|data:|(?:[a-z]:|~|\.{1,2})?/)", value, re.I):
        raise ValueError("Keep paths, URLs and embedded media out of project text")


def _contains(bounds: Segment, pick: Segment) -> bool:
    return bounds.start_seconds <= pick.start_seconds and pick.end_seconds <= bounds.end_seconds


@dataclass(frozen=True)
class ProjectEntry:
    """One use of a clip. Both intervals are absolute seconds in the source media."""

    clip_id: str
    year: int
    race: str
    session_type: str
    session_key: Optional[int]
    archive_key: Optional[str]
    driver: str
    driver_number: int
    date: str
    timing_basis: str
    note: str
    tags: tuple[str, ...]
    favourite: bool
    segment: Optional[Segment]
    trim: Optional[Segment]
    sha256: Optional[str]
    duration_seconds: Optional[float]

    def __post_init__(self):
        validate_clip_id(self.clip_id)
        for label in (self.race, self.session_type, self.driver):
            _text(label)
        _text(self.note, empty=True)
        if type(self.tags) is not tuple or type(self.favourite) is not bool:
            raise ValueError("Expected a list of tags and a boolean favourite")
        for tag in self.tags:
            _text(tag)
        if type(self.year) is not int or type(self.driver_number) is not int or self.driver_number < 0:
            raise ValueError("Invalid project year or driver number")
        if self.session_key is not None and (type(self.session_key) is not int or self.session_key <= 0):
            raise ValueError("Invalid project session key")
        if self.archive_key is not None and (
            not isinstance(self.archive_key, str) or len(self.archive_key) > 200
            or not re.fullmatch(r"[0-9]{4}(?:-[a-z0-9]+){2,}", self.archive_key)
            or not self.archive_key.startswith(f"{self.year}-")
        ):
            raise ValueError("Invalid project archive key")
        try:
            _timestamp(self.date)
        except OverflowError as error:
            raise ValueError("Invalid project UTC timestamp") from error
        if self.timing_basis not in ("event", "audio", "published", "marker", "filename", "calibrated"):
            raise ValueError("Invalid project timing basis")
        if self.sha256 is not None:
            if (not isinstance(self.sha256, str) or not re.fullmatch("[a-f0-9]{64}", self.sha256)
                    or _seconds(self.duration_seconds) <= 0):
                raise ValueError("Invalid project fingerprint or duration")
        elif self.duration_seconds is not None:
            raise ValueError("A duration needs a fingerprint")
        for span in (self.segment, self.trim):
            if span is not None:
                if not isinstance(span, Segment):
                    raise ValueError("Expected a Segment")
                if self.duration_seconds is not None and span.end_seconds > self.duration_seconds:
                    raise ValueError("Interval ends beyond source media")
        if self.segment and self.trim and not _contains(self.segment, self.trim):
            raise ValueError("Trim must stay inside the original segment")

    def to_dict(self) -> dict:
        return dict(asdict(self), tags=list(self.tags))

    @classmethod
    def _read(cls, row):
        if not isinstance(row, dict) or not isinstance(row.get("tags"), list):
            raise ValueError("Expected a project entry with tags")
        values = dict(row, tags=tuple(row["tags"]))
        try:
            for key in ("segment", "trim"):
                if values.get(key) is not None:
                    values[key] = Segment(**values[key])
            return cls(**values)
        except TypeError as error:
            raise ValueError("Invalid or missing project entry fields") from error


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field in project")
    return result


def _media(clip: Clip) -> Optional[Recording]:
    if clip.segment:
        return clip._recording
    source = clip.playback_source()
    return Recording.inspect(Path(source.path)) if source else None


@dataclass
class Project:
    """An editable sequence. Reorder, replace or remove entries as a normal list."""

    title: str = "Untitled"
    entries: list[ProjectEntry] = field(default_factory=list)

    def __post_init__(self):
        self._validate()

    def _validate(self):
        _text(self.title)
        if not isinstance(self.entries, list) or any(not isinstance(e, ProjectEntry) for e in self.entries):
            raise ValueError("Expected a list of project entries")

    def add(self, timeline: RadioTimeline, clip: Clip, *, note: str = "", tags: Iterable[str] = (),
            favourite: bool = False, trim: Optional[Segment] = None) -> ProjectEntry:
        """Snapshot one marker without copying playback or download locations."""
        if not any(item is clip for item in timeline.clips):
            raise ValueError("Choose a clip from the supplied timeline")
        if isinstance(tags, str) or not isinstance(tags, Iterable):
            raise ValueError("Supply a sequence of tags")
        media = _media(clip)
        entry = ProjectEntry(
            clip.clip_id, timeline.year, timeline.race, timeline.session_type,
            timeline.session_key, timeline.archive_key, clip.driver, clip.driver_number,
            clip.date, clip.timing_basis, note, tuple(tags), favourite, clip.segment, trim,
            media.sha256 if media else None, media.duration_seconds if media else None,
        )
        self.entries.append(entry)
        return entry

    def to_dict(self) -> dict:
        self._validate()
        return dict(schema_version=1, kind="project", title=self.title,
                    entries=[entry.to_dict() for entry in self.entries])

    def save(self, path) -> None:
        """Save to a new file. Exclusive creation also refuses dangling symlinks."""
        target = Path(path).expanduser()
        if target.suffix.lower() != ".json":
            raise ValueError("Choose a new .json project file")
        payload = json.dumps(self.to_dict(), allow_nan=False, ensure_ascii=False, indent=2).encode()
        if len(payload) > _LIMIT:
            raise ValueError("Project exceeds 8 MiB")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(payload)

    @classmethod
    def from_file(cls, path) -> Project:
        """Read metadata only. No cache, file bindings or media are consulted."""
        file = Path(path).expanduser()
        if not file.is_file() or file.stat().st_size > _LIMIT:
            raise ValueError("Expected a local project JSON file no larger than 8 MiB")
        try:
            data = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        except RecursionError as error:
            raise ValueError("Project JSON is nested too deeply") from error
        if (not isinstance(data, dict) or data.keys() != {"schema_version", "kind", "title", "entries"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1
                or data["kind"] != "project" or not isinstance(data["entries"], list)):
            raise ValueError("Expected a schema version 1 project")
        return cls(data["title"], [ProjectEntry._read(row) for row in data["entries"]])

    def resolve(self, timelines: Iterable[RadioTimeline] = (), *, use_cache: bool = True) -> list[Resolution]:
        """Inspect only caller-supplied timelines and matching owned offline caches."""
        self._validate()
        sources = list(timelines)
        if use_cache:
            keys = {e.session_key for e in self.entries if e.session_key}
            archives = {e.archive_key for e in self.entries if e.archive_key}
            if keys or archives:
                from f1radio.bindings import cached_timelines

                sources.extend(cached_timelines(keys, archives))
        return _resolve(self.entries, sources)


@dataclass(frozen=True)
class Resolution:
    """A private local match. The path becomes unavailable if the file changes."""

    entry: ProjectEntry
    status: str
    _media: Optional[Recording] = field(default=None, repr=False)

    @property
    def source(self) -> Optional[PlaybackSource]:
        path = self._media.path if self._media else None
        if not path:
            return None
        span = self.entry.trim or self.entry.segment
        return PlaybackSource(path, span.start_seconds, span.end_seconds) if span else PlaybackSource(path)


def _resolve(entries, timelines):
    """Index each source once. A matching ID never overrides conflicting media evidence."""
    by_id, by_hash = defaultdict(list), defaultdict(list)
    bounded = {t.recording.sha256 for t in timelines if t.recording}
    ids = {e.clip_id for e in entries}
    fingerprints = {e.sha256 for e in entries if e.sha256}
    for timeline in timelines:
        for clip in timeline.clips:
            if clip.clip_id not in ids and not fingerprints:
                continue
            try:
                media = _media(clip)
            except (OSError, ValueError):
                media = None
            if clip.segment and media:
                bounded.add(media.sha256)
            candidate = (clip, media, timeline.recording_issue if clip.segment else None)
            by_id[clip.clip_id].append(candidate)
            if media and media.sha256 in fingerprints:
                by_hash[media.sha256].append(candidate)

    def match(entry, candidates):
        matches = {}
        mismatch = False
        for clip, media, issue in candidates:
            path = media.path if media else None
            if not path:
                mismatch |= issue in ("mismatch", "corrupt", "unsafe")
                continue
            if entry.sha256 and (media.sha256 != entry.sha256 or media.duration_seconds != entry.duration_seconds):
                mismatch = True
                continue
            # A recording fingerprint alone never grants access outside a trusted segment.
            if entry.segment:
                if (not clip.segment or clip.segment.end_seconds > media.duration_seconds
                        or not _contains(clip.segment, entry.segment)):
                    mismatch = True
                    continue
            elif clip.segment or media.sha256 in bounded:
                mismatch = True
                continue
            if entry.trim and entry.trim.end_seconds > media.duration_seconds:
                mismatch = True
                continue
            matches[path] = media
        if len(matches) > 1:
            return Resolution(entry, "ambiguous")
        if matches:
            return Resolution(entry, "ready", next(iter(matches.values())))
        return Resolution(entry, "mismatched" if mismatch else "missing")

    results = []
    for entry in entries:
        result = match(entry, by_id[entry.clip_id])
        if result.status in ("missing", "mismatched") and entry.sha256:
            fallback = match(entry, by_hash[entry.sha256])
            if fallback.status != "missing":
                result = fallback
        results.append(result)
    return results
