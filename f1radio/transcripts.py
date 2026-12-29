# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Versioned, path-free transcripts and a private, resumable local library."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable, Optional, Union

from f1radio.clock import _seconds
from f1radio.projects import Project, ProjectEntry, _unique
from f1radio.replay import RadioTimeline, _timestamp

_LIMIT = 8 * 1024 * 1024
_ID = re.compile(r"f1t1_[0-9a-f]{64}")


def read_json(path):
    source = Path(path).expanduser()
    if not source.is_file() or source.stat().st_size > _LIMIT:
        raise ValueError("Expected a local JSON file no larger than 8 MiB")
    with source.open("rb") as stream:
        payload = stream.read(_LIMIT + 1)
    if len(payload) > _LIMIT:
        raise ValueError("JSON exceeds 8 MiB")
    try:
        return json.loads(payload.decode("utf-8-sig"), object_pairs_hook=_unique)
    except RecursionError as error:
        raise ValueError("JSON is nested too deeply") from error


def read_input(path) -> Union[Project, RadioTimeline]:
    data = read_json(path)
    if isinstance(data, dict) and data.get("kind") == "project":
        return Project.from_file(path)
    return RadioTimeline._from_data(data, Path(path).expanduser().resolve().parent)


def entries(timeline: RadioTimeline) -> list[ProjectEntry]:
    project = Project()
    return [project.add(timeline, clip) for clip in timeline.clips]


def write_new(path, text: str) -> None:
    """Create a private export without replacing an existing file or link."""
    target = Path(path).expanduser()
    payload = text.encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "xb", opener=_private) as stream:
        stream.write(payload)


def _private(path, flags):
    return os.open(path, flags, 0o600)


def _atomic_json(path: Path, data: dict, *, new=False, preserve_order=False):
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > _LIMIT:
        raise ValueError("Library record exceeds 8 MiB")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        if new:
            os.link(temporary.name, path)
        else:
            if preserve_order:
                original = path.stat()
                os.utime(temporary.name, ns=(original.st_atime_ns, original.st_mtime_ns))
            os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


@dataclass(frozen=True)
class Word:
    """One verified timing in interval-relative seconds, with original spacing."""

    start: float
    end: float
    text: str

    def __post_init__(self):
        if (_seconds(self.start) < 0 or _seconds(self.end) <= self.start
                or not isinstance(self.text, str) or not self.text.strip() or not self.text.isprintable()):
            raise ValueError("Invalid word timing or text")


@dataclass(frozen=True)
class Caption:
    """A cue in seconds relative to the start of the selected audio."""

    start: float
    end: float
    text: str
    words: tuple[Word, ...] = ()

    def __post_init__(self):
        if _seconds(self.start) < 0 or _seconds(self.end) <= self.start:
            raise ValueError("Caption needs a nonnegative start and a later end")
        if not isinstance(self.text, str) or any(
            not line.strip() or not line.isprintable() for line in self.text.split("\n")
        ):
            raise ValueError("Caption needs printable text without blank lines")

        if not isinstance(self.words, tuple):
            raise ValueError("Expected a tuple of word timings")
        previous = self.start
        for word in self.words:
            if not isinstance(word, Word) or not previous <= word.start < word.end <= self.end:
                raise ValueError("Word timings must be ordered and inside their caption")
            previous = word.end
        if self.words and "".join(word.text for word in self.words).strip() != self.text:
            raise ValueError("Word timings do not match the caption text")

    def word_at(self, seconds: float) -> Optional[Word]:
        """Find a timed token, returning None during gaps or without alignment."""
        at = _seconds(seconds)
        return next((word for word in self.words if word.start <= at < word.end), None)

    def to_dict(self) -> dict:
        row = dict(start=self.start, end=self.end, text=self.text)
        if self.words:
            row["words"] = [asdict(word) for word in self.words]
        return row


def _parse_cues(rows):
    if not isinstance(rows, list):
        raise ValueError("Expected a list of captions")
    cues = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected a caption object")
        if "words" in row:
            if not isinstance(row["words"], list) or not row["words"]:
                raise ValueError("Expected a nonempty list of word timings")
            row = dict(row, words=tuple(Word(**word) for word in row["words"]))
        cues.append(Caption(**row))
    return tuple(cues)


@dataclass(frozen=True)
class Transcript:
    """Draft plus an optional review. Only start and end use absolute media seconds."""

    entry: ProjectEntry
    start: float
    end: float
    draft: tuple[Caption, ...]
    model: str = "manual"
    language: str = "en"
    backend: str = "manual"
    settings: str = ""
    flags: tuple[str, ...] = ()
    lap: Optional[int] = None
    team: str = ""
    revision: Optional[tuple[Caption, ...]] = None

    def __post_init__(self):
        entry = self.entry
        if not isinstance(entry, ProjectEntry) or entry.sha256 is None:
            raise ValueError("A transcript needs a recording fingerprint and duration")
        if entry.trim or entry.tags or entry.note or entry.favourite:
            raise ValueError("Exclude project trims, tags, notes and favourites from transcripts")
        low = entry.segment.start_seconds if entry.segment else 0
        high = entry.segment.end_seconds if entry.segment else entry.duration_seconds
        if not low <= _seconds(self.start) < _seconds(self.end) <= high:
            raise ValueError("Transcript interval outside the source bounds")
        if self.lap is not None and (type(self.lap) is not int or self.lap < 0):
            raise ValueError("Expected a nonnegative lap or null")
        if not isinstance(self.flags, tuple):
            raise ValueError("Expected transcript flags")
        for label in (self.model, self.language, self.backend, *self.flags):
            if not isinstance(label, str) or not label.strip() or not label.isprintable():
                raise ValueError("Expected nonempty printable transcript labels")
        for value in (self.settings, self.team):
            if not isinstance(value, str) or (value and not value.isprintable()):
                raise ValueError("Invalid transcript metadata")
        for label in (self.model, self.language, self.backend, self.settings, self.team, *self.flags):
            if re.search(r"://|\\|(?:^|[\s=\"'(])(?:file:|data:|(?:[a-z]:|~|\.{1,2})?/)", label, re.I):
                raise ValueError("Keep paths and URLs out of transcript metadata")
        for cues in (self.draft,) if self.revision is None else (self.draft, self.revision):
            if not isinstance(cues, tuple):
                raise ValueError("Expected a tuple of captions")
            last = last_word = 0.0
            for cue in cues:
                if (not isinstance(cue, Caption) or cue.start < last
                        or cue.end > self.duration + 1e-8):
                    raise ValueError("Expected captions in start order within the transcript duration")
                last = cue.start
                if cue.words:
                    if cue.words[0].start < last_word:
                        raise ValueError("Overlapping word timings across captions")
                    last_word = cue.words[-1].end

    @property
    def clip_id(self) -> str:
        return self.entry.clip_id

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def cues(self) -> tuple[Caption, ...]:
        return self.draft if self.revision is None else self.revision

    @property
    def reviewed(self) -> bool:
        return self.revision is not None

    @property
    def text(self) -> str:
        return " ".join(cue.text for cue in self.cues)

    @property
    def _audio_key(self) -> tuple:
        return (self.entry.sha256, float(self.start), float(self.end), self.backend,
                self.model, self.language, self.settings)

    @property
    def _interval(self) -> tuple:
        return self.clip_id, self.entry.sha256, self.start, self.end

    @property
    def transcript_id(self) -> str:
        key = json.dumps([self.clip_id, *self._audio_key], separators=(",", ":"))
        return "f1t1_" + hashlib.sha256(key.encode("ascii")).hexdigest()

    def to_dict(self) -> dict:
        return dict(schema_version=1, kind="transcript", transcript_id=self.transcript_id,
                    entry=self.entry.to_dict(), start=self.start, end=self.end,
                    model=self.model, language=self.language, backend=self.backend,
                    settings=self.settings, flags=list(self.flags), lap=self.lap, team=self.team,
                    draft=[cue.to_dict() for cue in self.draft], reviewed=self.reviewed,
                    revision=[cue.to_dict() for cue in self.revision] if self.reviewed else None)

    @classmethod
    def from_dict(cls, data: dict) -> Transcript:
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] != 1 or data.get("kind") != "transcript"
                or not isinstance(data.get("flags"), list)):
            raise ValueError("Expected a schema version 1 transcript")
        try:
            record = cls(ProjectEntry._read(data["entry"]), data["start"], data["end"],
                         _parse_cues(data["draft"]), data["model"], data["language"], data["backend"],
                         data["settings"], tuple(data["flags"]), data["lap"], data["team"],
                         None if data["revision"] is None else _parse_cues(data["revision"]))
        except (TypeError, KeyError) as error:
            raise ValueError("Invalid or missing transcript fields") from error
        if data.get("reviewed") is not record.reviewed or data != record.to_dict():
            raise ValueError("Transcript ID, review state or fields do not match the record")
        return record


class TranscriptStore:
    """One atomic JSON document per version. The audio cache is independent."""

    def __init__(self, directory=None):
        if directory is None:
            directory = os.environ.get("F1RADIO_LIBRARY") or "~/.local/share/f1radio/transcripts"
        self.directory = Path(directory).expanduser()

    def _path(self, identifier):
        if not _ID.fullmatch(identifier):
            raise ValueError("Invalid transcript ID")
        path = self.directory / (identifier + ".json")
        if self.directory.is_symlink() or path.is_symlink():
            raise ValueError("Choose a transcript library without symbolic links")
        return path

    def _read(self, identifier):
        path = self._path(identifier)
        if not path.exists():
            raise KeyError(identifier)
        record = Transcript.from_dict(read_json(path))
        if record.transcript_id != identifier:
            raise ValueError("Mismatched transcript file identity")
        return record

    def versions(self) -> list[Transcript]:
        """All models and editions, newest first, including superseded drafts."""
        if self.directory.is_symlink() or (self.directory.exists() and not self.directory.is_dir()):
            raise ValueError("Choose a local transcript library directory")
        paths = [self._path(p.stem) for p in self.directory.glob("f1t1_*.json") if _ID.fullmatch(p.stem)]
        paths.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        return [self._read(p.stem) for p in paths]

    def _groups(self) -> list[list[Transcript]]:
        """Return matching decodes with the active record first in each group."""
        groups = {}
        for record in self.versions():
            groups.setdefault(record._interval, []).append(record)

        def priority(record):
            if record.reviewed:
                return 0
            # An extra decoding pass is evidence for review, never a promotion.
            return 2 if record.settings.startswith("pass=second ") else 1

        for group in groups.values():
            group.sort(key=priority)
        return sorted(groups.values(), key=lambda g: (_timestamp(g[0].entry.date), g[0].transcript_id))

    def all(self) -> list[Transcript]:
        """Prefer reviews, then the latest primary draft of each clip, edition and interval."""
        return [group[0] for group in self._groups()]

    def get(self, identifier: str) -> Transcript:
        if _ID.fullmatch(identifier):
            return self._read(identifier)
        if not re.fullmatch(r"f1r1_[0-9a-f]{64}", identifier):
            raise KeyError(identifier)
        matches = [item for item in self.all() if item.clip_id == identifier]
        if not matches:
            raise KeyError(identifier)
        if len(matches) > 1:
            raise ValueError("Multiple intervals or editions. Choose a transcript ID")
        return matches[0]

    def for_entry(self, entry: ProjectEntry, *, records=None) -> Optional[Transcript]:
        """Prefer reviewed text, then the tightest covering interval of a unique edition."""
        matches = []
        editions = set()
        for item in self.all() if records is None else records:
            if item.clip_id != entry.clip_id:
                continue
            if entry.sha256 and (entry.sha256 != item.entry.sha256
                                 or entry.duration_seconds != item.entry.duration_seconds):
                continue
            if entry.segment != item.entry.segment:
                continue
            editions.add(item.entry.sha256)
            span = entry.trim or entry.segment
            start = span.start_seconds if span else 0
            end = span.end_seconds if span else item.entry.duration_seconds
            if item.start <= start and item.end >= end:
                matches.append(item)
        if not matches:
            return None
        if len(editions) > 1:
            raise ValueError("Ambiguous transcript edition")
        reviewed = [item for item in matches if item.reviewed]
        candidates = reviewed or matches
        best = min(candidates, key=lambda item: item.duration)
        if any(item.duration == best.duration for item in candidates if item is not best):
            raise ValueError("Ambiguous transcript edition or interval")
        return best

    @contextmanager
    def _writing(self):
        """Serialize local read-modify-write operations, including across processes."""
        path = self.directory / ".transcripts.lock"
        if self.directory.is_symlink() or path.is_symlink():
            raise ValueError("Choose a transcript library without symbolic links")
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid transcript library lock file")
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ValueError("Cannot lock the transcript library. Retry after other writers finish") from error
            yield
        finally:
            # Closing releases the lock, including on process exit. Never unlink a live lock file.
            os.close(fd)

    def _write(self, record, *, new=False, preserve_order=False):
        _atomic_json(self._path(record.transcript_id), record.to_dict(), new=new,
                     preserve_order=preserve_order)
        return record

    def save(self, transcript: Transcript) -> Transcript:
        """Save once. Reruns cannot replace an existing draft or correction."""
        with self._writing():
            try:
                return self._write(transcript, new=True)
            except FileExistsError:
                return self._read(transcript.transcript_id)

    def _refresh(self, candidate: Transcript, *, siblings=None) -> Transcript:
        """Refresh matching versions without promoting one over another."""
        with self._writing():
            current = self._read(candidate.transcript_id)
            if siblings is None:
                siblings = (r.transcript_id for r in self.versions() if r._interval == current._interval)
            for identifier in siblings:
                if identifier != current.transcript_id:
                    other = self._read(identifier)
                    if other._interval != current._interval:
                        raise ValueError("Mismatched transcript interval")
                    self._context(other, candidate)
            return self._context(current, candidate)

    def _context(self, existing, candidate):
        updated = replace(existing, entry=candidate.entry,
                          lap=existing.lap if candidate.lap is None else candidate.lap,
                          team=candidate.team or existing.team)
        return existing if existing == updated else self._write(updated, preserve_order=True)

    def _snapshots(self, record):
        root = self.directory / "history"
        directory = root / record.transcript_id
        if root.is_symlink() or directory.is_symlink():
            raise ValueError("Choose a review history without symbolic links")
        paths = sorted(directory.glob("*.json"), reverse=True)
        if any(p.is_symlink() or not re.fullmatch(r"[0-9]{16}\.json", p.name) for p in paths):
            raise ValueError("Invalid review history file")
        return directory, paths

    def history(self, identifier: str) -> list[Transcript]:
        """Prior states of one transcript, most recent first, excluding the current state."""
        record = self.get(identifier)
        _, paths = self._snapshots(record)
        history = []
        for path in paths:
            snapshot = Transcript.from_dict(read_json(path))
            if snapshot.transcript_id != record.transcript_id or snapshot.draft != record.draft:
                raise ValueError("Review history does not match the selected draft")
            history.append(snapshot)
        return history

    def _revise(self, current, revision, *, candidate=None):
        with self._writing():
            if self._read(current.transcript_id) != current:
                raise ValueError("Transcript changed. Reload before reviewing")
            if candidate is not None and not any(
                    group[0] == current and candidate in group for group in self._groups()):
                raise ValueError("Transcript changed. Reload the review queue")
            updated = replace(current, revision=revision)
            if updated == current:
                return current
            directory, paths = self._snapshots(current)
            number = int(paths[0].stem) + 1 if paths else 1
            snapshot = directory / f"{number:016d}.json"
            _atomic_json(snapshot, current.to_dict(), new=True)
            try:
                return self._write(updated)
            except (ValueError, OSError):
                snapshot.unlink(missing_ok=True)
                raise

    def review(self, identifier: str, cues: Iterable[Caption]) -> Transcript:
        return self._revise(self.get(identifier), tuple(cues))

    def restore(self, identifier: str, *, history: Optional[int] = None) -> Transcript:
        """Return to the draft or a previous review, retaining current marker context."""
        current = self.get(identifier)
        revision = None
        if history is not None:
            snapshots = self.history(current.transcript_id)
            if type(history) is not int or not 1 <= history <= len(snapshots):
                raise ValueError("Choose an existing history row starting at 1")
            revision = snapshots[history - 1].revision
        return self._revise(current, revision)
