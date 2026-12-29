# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Reviewed references to official video segments and offline community sheets."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

from f1radio.replay import _read_json, _timestamp
from f1radio.utils import resolve_session_type


@dataclass(frozen=True)
class Cue:
    """A video segment, with separate evidence for event and transmission times."""

    driver: str
    note: str
    video_id: str
    video_seconds: int
    lap: int
    lap_end: Optional[int] = None
    event_utc: Optional[str] = None
    audio_utc: Optional[str] = None
    evidence: Optional[str] = None

    def __post_init__(self):
        if not isinstance(self.video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", self.video_id):
            raise ValueError("Expected an 11-character YouTube video ID")
        if type(self.video_seconds) is not int or not 0 <= self.video_seconds <= 86400:
            raise ValueError("video_seconds must be an integer from 0 to 86400")
        for field in ("driver", "note", "evidence"):
            value = getattr(self, field)
            if field == "evidence" and value is None:
                continue
            if not isinstance(value, str) or not value.strip() or not value.isprintable():
                raise ValueError(f"Expected printable text for {field}")
        if type(self.lap) is not int or self.lap < 1:
            raise ValueError("Expected a positive lap")
        if self.lap_end is not None and (type(self.lap_end) is not int or self.lap_end < self.lap):
            raise ValueError("lap_end must be at or after lap")
        for stamp in (self.event_utc, self.audio_utc):
            if stamp is not None:
                _timestamp(stamp)
        if self.audio_utc is not None and not self.evidence:
            raise ValueError("State the evidence for a transmission time in evidence")

    @property
    def link(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}&t={self.video_seconds}s"

    @property
    def confidence(self) -> str:
        """The author's stated timing basis. f1radio cannot verify the speech."""
        return "audio" if self.audio_utc else "event" if self.event_utc else "lap"

    @property
    def date(self) -> Optional[str]:
        return self.audio_utc or self.event_utc

    @property
    def lap_label(self) -> str:
        return f"{self.lap}-{self.lap_end}" if self.lap_end else str(self.lap)

    def to_dict(self):
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True)
class CueSheet:
    """A metadata-only set of references for one session."""

    year: int
    race: str
    session_type: str
    cues: tuple[Cue, ...]
    session_key: Optional[int] = None

    def __post_init__(self):
        from f1radio.timing import validate_identity

        if type(self.year) is not int or not 1950 <= self.year <= 9999:
            raise ValueError("Expected a season year")
        if not isinstance(self.race, str) or not self.race.strip() or not self.race.isprintable():
            raise ValueError("Expected a race name")
        if not isinstance(self.session_type, str):
            raise ValueError("Expected a session type")
        object.__setattr__(self, "session_type", resolve_session_type(self.session_type))
        if self.session_key is not None and (type(self.session_key) is not int or self.session_key <= 0):
            raise ValueError("Invalid session key")
        validate_identity(self.year, self.race, self.session_type, self.session_key)
        if not isinstance(self.cues, (tuple, list)) or not all(isinstance(c, Cue) for c in self.cues):
            raise ValueError("Expected a sequence of cues")
        object.__setattr__(self, "cues", tuple(self.cues))
        race_day = None
        if self.session_key in _RECAPS:
            rows = _RECAPS[self.session_key][1]
            race_day = _timestamp(next(row["event_utc"] for row in rows if "event_utc" in row)).date()
        for cue in self.cues:
            for stamp in (cue.event_utc, cue.audio_utc):
                if stamp is not None and _timestamp(stamp).year != self.year:
                    raise ValueError("Cue timestamp does not match the season")
                if stamp is not None and race_day and _timestamp(stamp).date() != race_day:
                    raise ValueError("Cue timestamp does not match the race date")

    @classmethod
    def from_file(cls, path):
        """Read a community sheet. Never open links or resolve media paths."""
        data = _read_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("cues"), list):
            raise ValueError("Expected a community sheet with a cues array")
        try:
            data["cues"] = tuple(Cue(**row) for row in data["cues"])
            return cls(**data)
        except TypeError as error:
            raise ValueError("Missing or unsupported community sheet fields") from error

    @classmethod
    def builtin(cls, year, race):
        from f1radio.timing import resolve_race

        name, key = resolve_race(year, race)
        if key not in _RECAPS:
            raise ValueError("Built-in cues cover the 2026 Australia, China, Japan and Miami races")
        video, rows = _RECAPS[key]
        return cls(year, name, "Race", tuple(Cue(video_id=video, **row) for row in rows), key)

    def through(self, when: datetime):
        """Exclude lap-only references and all later segments, even after a rewind."""
        if not isinstance(when, datetime) or when.utcoffset() is None:
            raise ValueError("Specify a timezone-aware cutoff")
        return CueSheet(self.year, self.race, self.session_type, tuple(
            c for c in self.cues if c.date and _timestamp(c.date) <= when
        ), self.session_key)

    def _identity(self):
        return dict(year=self.year, race=self.race, session_type=self.session_type,
                    session_key=self.session_key)

    def to_dict(self):
        """Return a self-contained community sheet for editing or review."""
        return dict(self._identity(), cues=[cue.to_dict() for cue in self.cues])

    def timeline_dict(self):
        """Convert to 1.4-compatible markers. Untimed laps stay out of replay."""
        clips, bookmarks, references = [], [], []
        for cue in self.cues:
            label = {"event": "Event time only", "audio": "Reported audio time",
                     "lap": "Lap " + cue.lap_label}[cue.confidence]
            note = f"{label} | {cue.note} | {cue.link}"
            row = dict(driver=cue.driver, lap=cue.lap, note=note)
            if cue.date:
                clips.append(dict(row, date=cue.date, sources=["local"], timing=cue.confidence,
                                  reference=cue.to_dict()))
            else:
                bookmarks.append(row)
                references.append(cue.to_dict())
        from f1radio.schema import mark_timeline
        result = mark_timeline(dict(self._identity(), clips=clips, bookmarks=bookmarks))
        if references:
            # The 1.4 bookmark reader strictly checks each row's keys.
            result["bookmark_references"] = references
        return result


# Public caption offsets refer to edited F1 Radio Rewind segments. The UTC
# fields record flags or a driver's finish, never an estimated speech time.
_RECAPS = {
    11234: ("gYbhMrqpawI", (
        dict(driver="TRACK", lap=12, event_utc="2026-03-08T04:19:08Z", video_seconds=492,
             note="First virtual safety car", evidence="Race control, VSC deployed"),
        dict(driver="HAM", lap=12, lap_end=14, video_seconds=502,
             note="Hamilton questions the pit decision", evidence="F1 race report, first VSC"),
    )),
    11245: ("FPPeChcgytU", (
        dict(driver="TRACK", lap=10, event_utc="2026-03-15T07:20:04Z", video_seconds=205,
             note="Safety car deployed", evidence="Race control"),
        dict(driver="TRACK", lap=13, event_utc="2026-03-15T07:26:11Z", video_seconds=254,
             note="Safety car due in", evidence="Race control"),
        dict(driver="ANT", lap=56, event_utc="2026-03-15T08:37:15.664Z", video_seconds=927,
             note="Antonelli's finish and subsequent reaction", evidence="Final lap crossing"),
    )),
    11253: ("12zxTQJXfGw", (
        dict(driver="RUS", lap=20, video_seconds=435,
             note="Russell discusses extending his stint", evidence="F1 race report, lap 20"),
        dict(driver="TRACK", lap=22, event_utc="2026-03-29T05:48:11Z", video_seconds=564,
             note="Safety car after the Bearman crash", evidence="Race control"),
        dict(driver="TRACK", lap=27, event_utc="2026-03-29T06:00:06Z", video_seconds=665,
             note="Safety car due in", evidence="Race control"),
    )),
    11280: ("rXbpZSTBefI", (
        dict(driver="TRACK", lap=6, event_utc="2026-05-03T17:12:15Z", video_seconds=340,
             note="Safety car deployed", evidence="Race control"),
        dict(driver="ANT", lap=57, event_utc="2026-05-03T18:37:22.007Z", video_seconds=1097,
             note="Antonelli's finish and subsequent reaction", evidence="Final lap crossing"),
    )),
}
