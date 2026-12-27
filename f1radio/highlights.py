# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Correlate team radio with timestamped OpenF1 records, without inferring causality."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Optional

from f1radio.models import Clip
from f1radio.utils import _parse_iso_datetime

EVENT_TYPES = ("pit_stop", "overtake", "safety_car", "flag", "incident", "race_control")


@dataclass(frozen=True)
class RaceEvent:
    kind: str
    date: str
    offset_seconds: float
    description: str


@dataclass(frozen=True)
class Highlight:
    clip: Clip
    events: tuple[RaceEvent, ...]

    @property
    def driver(self) -> str:
        return self.clip.driver

    @property
    def lap(self) -> Optional[int]:
        return self.clip.lap

    def to_dict(self) -> dict:
        return {
            "date": self.clip.date, "driver": self.driver,
            "driver_number": self.clip.driver_number, "lap": self.lap,
            "position": self.clip.context.position, "compound": self.clip.context.compound,
            "events": [asdict(event) for event in self.events],
        }


def _instant(date):
    try:
        return _parse_iso_datetime(date)
    except (ValueError, OverflowError):
        return None


def _number(value):
    text = str(value).strip()
    return text if re.fullmatch(r"[1-9][0-9]{0,2}", text) else None


_CAR = r"#?[1-9]\d{0,2}\b(?:\s*\([A-Z]{2,4}\))?"
_CAR_LIST = re.compile(rf"\bCARS?\s+({_CAR}(?:\s*(?:,(?:\s*AND)?|AND|&)\s*{_CAR})*)")


def _control(row):
    category = str(row.get("category") or "").upper()
    flag = str(row.get("flag") or "").strip()
    message = str(row.get("message") or "").strip()
    text = message.upper()
    if (category == "SAFETYCAR" or flag.upper() in {"SAFETY CAR", "VSC"}
            or re.match(r"^(?:(?:VIRTUAL )?SAFETY CAR|VSC)\b", text)):
        kind = "safety_car"
    elif category == "FLAG" or flag or re.search(r"\bFLAG\b", text):
        kind = "flag"
    elif category == "INCIDENT" or re.search(r"\b(INCIDENT|COLLISION|CRASH|STOPPED)\b", text):
        kind = "incident"
    else:
        kind = "race_control"

    # A track-wide safety car deployment can mention the stranded car.
    if kind == "safety_car" and str(row.get("scope")).upper() == "TRACK":
        return kind, message or flag, set()

    # Limit number parsing to the participant list. Other numbers in a notice
    # can describe turns, timestamps, regulations or penalties.
    cars = set()
    for group in _CAR_LIST.finditer(text):
        cars.update(re.findall(r"\b[1-9]\d{0,2}\b", group[1]))
    number = _number(row.get("driver_number"))
    if number:
        cars.add(number)
    if not cars and (str(row.get("scope")).upper() in {"DRIVER", "CAR"}
                     or row.get("driver_number") is not None
                     or flag.upper() == "BLUE" or "BLUE FLAG" in text):
        return None
    description = message or flag
    if description and str(row.get("scope")).casefold() == "sector" and row.get("sector") is not None:
        description += f" (sector {row['sector']})"
    return kind, description, cars


def _records(race_control, pit, overtakes, drivers):
    names = {_number(d.get("driver_number")): d["name_acronym"]
             for d in drivers if d.get("name_acronym")}
    for row in pit:
        car = _number(row.get("driver_number"))
        if car:
            yield row, "pit_stop", f"Pit stop — {names.get(car, car)}", {car}
    for row in overtakes:
        first = _number(row.get("overtaking_driver_number"))
        second = _number(row.get("overtaken_driver_number"))
        if first and second and first != second:
            description = f"{names.get(first, first)} overtook {names.get(second, second)}"
            yield row, "overtake", description, {first, second}
    for row in race_control:
        control = _control(row)
        if control:
            yield (row, *control)


def _check_window(window):
    if isinstance(window, bool) or not isinstance(window, (int, float)) or not 0 <= window <= 3600:
        raise ValueError("window must be a finite number between 0 and 3600 seconds")


def highlights(clips, *, race_control, pit, overtakes, drivers, events=None,
               window=30, spoiler_free=False) -> list[Highlight]:
    """Return matching clips in time order. Offsets are event time minus clip time."""
    _check_window(window)
    if not isinstance(spoiler_free, bool):
        raise ValueError("spoiler_free must be a boolean")
    if events is None:
        events = EVENT_TYPES[:-1]
    if isinstance(events, str):
        events = (events,)
    try:
        selected = set(events)
    except TypeError as exc:
        raise ValueError("events must be an event name or iterable of names") from exc
    if not selected or selected.difference(EVENT_TYPES):
        raise ValueError("Choose one or more events from " + ", ".join(EVENT_TYPES))

    records = []
    for row, kind, description, cars in _records(race_control, pit, overtakes, drivers):
        instant = _instant(row.get("date"))
        if instant and kind in selected and description:
            records.append((instant, kind, description, row["date"], cars))
    records.sort(key=lambda item: item[:4])
    times = [item[0] for item in records]
    radius = timedelta(seconds=window)
    result = []
    seen = set()
    for clip in clips:
        start = _instant(clip.date)
        identity = (start, clip.driver_number, clip.recording_url or "")
        if not start or identity in seen:
            continue
        seen.add(identity)
        left = bisect_left(times, start - radius)
        right = bisect_right(times, start if spoiler_free else start + radius)
        matches = {}
        for instant, kind, description, date, cars in records[left:right]:
            if not cars or str(clip.driver_number) in cars:
                offset = (instant - start).total_seconds()
                if abs(offset) <= window:
                    matches.setdefault((instant, kind, description),
                                       RaceEvent(kind, date, offset, description))
        if matches:
            result.append((identity, Highlight(clip, tuple(matches.values()))))
    return [item for _, item in sorted(result, key=lambda pair: pair[0])]


@dataclass(frozen=True)
class RadioMoment:
    """Clips from distinct drivers grouped by their published timestamps."""

    clips: tuple[Clip, ...]

    @property
    def date(self) -> str:
        return self.clips[0].date

    @property
    def drivers(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(clip.driver for clip in self.clips))

    def to_dict(self) -> dict:
        return {
            "date": self.date, "drivers": list(self.drivers),
            "clips": [{"date": c.date, "driver": c.driver, "driver_number": c.driver_number,
                       "lap": c.lap} for c in self.clips],
        }


def moments(clips, *, window=0) -> list[RadioMoment]:
    """Group from each first unassigned timestamp, without chaining across a window."""
    _check_window(window)
    timed = [(_parse_iso_datetime(clip.date), clip) for clip in clips]
    timed.sort(key=lambda pair: pair[0])
    # Local markers may omit a number which is present elsewhere in the file.
    numbers = {c.driver.strip().casefold(): c.driver_number
               for _, c in timed if c.driver_number}

    def driver_id(clip):
        code = clip.driver.strip().casefold()
        return clip.driver_number or numbers.get(code, code)

    result = []
    start = 0
    while start < len(timed):
        end = start + 1
        while end < len(timed) and (timed[end][0] - timed[start][0]).total_seconds() <= window:
            end += 1
        group = tuple(clip for _, clip in timed[start:end])
        if len({driver_id(c) for c in group}) >= 2:
            result.append(RadioMoment(group))
        start = end
    return result
