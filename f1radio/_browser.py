# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Data for the terminal browser. No terminal dependencies or implicit audio fetches."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path

import f1radio
from f1radio import Clip, CueSheet, LapBookmark, RadioTimeline
from f1radio.cli import _save_manifest, _text
from f1radio.utils import _parse_iso_datetime

SOURCES = {"openf1": "OpenF1", "f1archive": "F1Archive", "merged": "Merged"}
REFERENCES = ("Australia", "China", "Japan", "Miami")


@dataclass(frozen=True)
class Lookup:
    year: int | None
    race: str | None
    session: str
    source: str
    offline: bool
    basic: bool = False
    session_key: int | None = None

    def _cached_openf1(self):
        # Coverage scans cache just team_radio. Show the available rows even
        # when there are no drivers or laps, without relaxing public load().
        from f1radio.catalog import _by_key
        from f1radio.client import OpenF1Client
        from f1radio.loader import _manifest, _read_session

        with OpenF1Client() as client:
            if self.session_key:
                meta = _by_key(client, self.session_key, offline=True, refresh=False)
            else:
                meta = _manifest(client, self.year, self.race, self.session, refresh=False, offline=True)
            return _read_session(client, meta, offline=True, audio=False, verbose=False,
                                 enrich=not self.basic, allow_missing_context=True)

    def read(self):
        options = dict(audio=False, enrich=not self.basic, verbose=False,
                       offline=self.offline, source=self.source)
        with warnings.catch_warnings(record=True) as notices:
            if self.source == "openf1" and self.offline:
                session = self._cached_openf1()
            elif self.session_key:
                session = f1radio.load_by_key(self.session_key, **options)
            else:
                session = f1radio.load(self.year, self.race, self.session, **options)
        status = session.source_report.get("status")
        if status == "unavailable":
            raise ValueError("Radio index unavailable. Check the cache or try another source.")
        warning = ""
        if self.offline and notices:
            warning = "Partial cache. Showing available data only."
        elif status == "partial" or notices:
            warning = "Partial data. Check provider coverage with f1radio sources."
        return Log(RadioTimeline.from_session(session), SOURCES[self.source],
                   allow_download=not self.offline, warning=warning)


def library(*, basic=False):
    """Each row explicitly identifies either a cached index or a built-in cue sheet."""
    rows = []
    for meta in f1radio.CacheManager(offline=True).iter_metadata():
        year, race, session = (meta.get(k) for k in ("year", "race", "session_type"))
        if type(year) is not int or not all(isinstance(s, str) and s for s in (race, session)):
            continue
        archive = bool(meta.get("archive_key"))
        key = meta.get("session_key")
        if not archive and (type(key) is not int or key <= 0):
            continue
        lookup = Lookup(year, race, session, "f1archive" if archive else "openf1",
                        offline=True, basic=basic, session_key=None if archive else key)
        rows.append((year, race, session, SOURCES[lookup.source], meta.get("total_clips"), lookup))
    rows.sort(key=lambda row: (-row[0], row[1], row[2], row[3]))
    for name in REFERENCES:
        sheet = CueSheet.builtin(2026, name)
        rows.append((sheet.year, sheet.race, sheet.session_type, "References", len(sheet.cues), sheet))
    return rows


def open_log(target):
    if isinstance(target, Lookup):
        return target.read()
    if isinstance(target, CueSheet):
        timeline = RadioTimeline._from_data(target.timeline_dict(), Path.cwd())
        return Log(timeline, "References", warning="Edited video references only. Event times are not speech times.")
    data = RadioTimeline.from_file(target)
    warning = f"Recording {data.recording_issue}. Check the file before playback." if data.recording_issue else ""
    return Log(data, "Local file", warning=warning)


def utc(item):
    if isinstance(item, LapBookmark):
        return None
    return _parse_iso_datetime(item.date)


def state(item):
    if item.audio_available:
        return "Segment" if isinstance(item, Clip) and item.segment else "Local"
    if isinstance(item, Clip):
        if item.segment:
            return "Unbound"
        if item.recording_url:
            return "Indexed"
    return "Reference" if item.reference else "Marker"


def context(item):
    if isinstance(item, Clip):
        ctx = item.context
        return [*ctx.events, *ctx.overtakes, *ctx.pit_stops]
    return []


def _keywords(item):
    fields = [item.driver, item.note, f"lap {item.lap}" if item.lap is not None else ""]
    if isinstance(item, Clip):
        fields.extend([item.driver_name, item.team, item.driver_number or "", item.context.compound,
                       *item.sources, *context(item), utc(item).strftime("%H:%M:%S")])
    return " ".join(_text(field) for field in fields if field).casefold()


class Log:
    """Keep ordinal identity across searches, even for duplicate driver and UTC pairs."""

    def __init__(self, timeline, source, *, allow_download=False, warning=""):
        self.timeline = timeline
        self.source = source
        self.allow_download = allow_download
        self.warning = warning
        self.items = [*timeline.clips, *timeline.bookmarks]
        self.states = [state(item) for item in self.items]
        self.keywords = [_keywords(item) for item in self.items]
        self.marked: set[int] = set()
        self.references = None
        if not self.items and timeline.session_type == "Race" and source in SOURCES.values():
            try:
                sheet = CueSheet.builtin(timeline.year, timeline.race)
            except ValueError:
                return
            if timeline.session_key in (None, sheet.session_key):
                self.references = sheet

    def matches(self, query):
        query = query.strip().casefold()
        if query in {"local", "indexed", "segment", "unbound", "reference", "marker"}:
            return [i for i, status in enumerate(self.states) if status.casefold() == query]
        if query.startswith("lap ") and query[4:].isdecimal():
            return [i for i, item in enumerate(self.items) if str(item.lap) == query[4:]]
        if query and any(item.driver.casefold() == query for item in self.items):
            return [i for i, item in enumerate(self.items) if item.driver.casefold() == query]
        return [i for i, words in enumerate(self.keywords)
                if query in words or query in self.states[i].casefold()]

    def export(self, path, visible):
        chosen = self.marked or set(visible)
        if not chosen:
            raise ValueError("No rows to export")
        data = self.timeline.portable_dict()
        offset = len(data["clips"])
        data["clips"] = [row for i, row in enumerate(data["clips"]) if i in chosen]
        for key in ("bookmarks", "bookmark_references"):
            if key in data:
                data[key] = [row for i, row in enumerate(data[key], offset) if i in chosen]
        if not any("segment" in row for row in data["clips"]):
            data.pop("recording", None)
        _save_manifest(path, data, announce=False)
