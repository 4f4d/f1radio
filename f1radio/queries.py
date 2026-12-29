# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline frame queries, marker batches and user-defined event windows."""

from __future__ import annotations

import json
import sys
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby
from typing import Iterator, Mapping, Optional, Sequence, Union

from f1radio.clock import _seconds, _utc
from f1radio.models import Clip, ClipList
from f1radio.replay import RadioTimeline, _read_json, _timestamp


def between(timeline: RadioTimeline, previous_utc: datetime, current_utc: datetime, *,
            driver: Optional[Union[str, int]] = None) -> ClipList:
    """Return (previous, current] in timeline order. A rewind emits nothing."""
    start = timeline._cursor(_utc(previous_utc))
    stop = timeline._cursor(_utc(current_utc))
    clips = ClipList(timeline.clips[start:stop])
    if driver is None:
        return clips
    if type(driver) is int and driver > 0:
        return clips.filter(driver=driver)
    if isinstance(driver, str) and driver.strip():
        code = driver.strip().casefold()
        return ClipList(clip for clip in clips if clip.driver.casefold() == code)
    raise ValueError("Expected a driver code or positive driver number")


def _frame(timeline: RadioTimeline, seconds: float) -> datetime:
    clock = timeline.clock
    if clock is None:
        raise ValueError("Missing replay origin. Run f1radio sync first")
    instant = clock.at(seconds)
    return min(instant, clock.end) if clock.end else instant


def between_elapsed(timeline: RadioTimeline, previous_seconds: float, current_seconds: float, *,
                    driver: Optional[Union[str, int]] = None) -> ClipList:
    """Query signed elapsed seconds, clamping both frames to the replay end."""
    return between(timeline, _frame(timeline, previous_seconds), _frame(timeline, current_seconds),
                   driver=driver)


def _marker(clip: Clip, row: int) -> dict:
    # Keep this allowlist independent of full Clip exports and private bindings.
    return dict(row=row, clip_id=clip.clip_id, driver=clip.driver, driver_number=clip.driver_number,
                lap=clip.lap, position=clip.context.position, timing=clip.timing_basis)


def batches(timeline: RadioTimeline, *, at: Optional[datetime] = None,
            elapsed: Optional[float] = None, post_race: bool = False) -> Iterator[dict]:
    """Yield one portable marker record per UTC instant, with original 1-based rows."""
    if type(post_race) is not bool or sum((at is not None, elapsed is not None, post_race)) > 1:
        raise ValueError("Choose one of at, elapsed or post_race")
    start, stop = 0, len(timeline.clips)
    clock = timeline.clock
    if post_race:
        if clock is None or clock.end is None:
            raise ValueError("Post-race markers require a replay end time")
        start = timeline._cursor(clock.end)
    elif elapsed is not None:
        stop = timeline._cursor(_frame(timeline, elapsed))
    elif at is not None:
        stop = timeline._cursor(_utc(at))

    for instant, indices in groupby(range(start, stop), key=timeline._times.__getitem__):
        batch = dict(schema_version=1, kind="radio_batch", utc=instant.isoformat(),
                     markers=[_marker(timeline.clips[i], i + 1) for i in indices])
        if clock:
            batch["elapsed_seconds"] = clock.elapsed(instant)
            batch["phase"] = clock.phase(instant)
        yield batch


@dataclass(frozen=True)
class EventMatch:
    """One candidate in an inclusive window. Positive offsets follow the event."""

    event_id: str
    event_utc: datetime
    clip: Clip
    offset_seconds: float
    row: int

    @property
    def clip_id(self) -> str:
        return self.clip.clip_id

    @property
    def timing(self) -> str:
        return self.clip.timing_basis

    def to_dict(self) -> dict:
        """Export marker metadata and signed offset without media or notes."""
        return dict(_marker(self.clip, self.row), event_id=self.event_id,
                    event_utc=self.event_utc.isoformat(), offset_seconds=self.offset_seconds)


def _window(seconds: float) -> timedelta:
    seconds = _seconds(seconds)
    if seconds < 0:
        raise ValueError("Event windows must be nonnegative")
    try:
        return timedelta(seconds=seconds)
    except OverflowError as error:
        raise ValueError("Event window outside timedelta range") from error


def _events(events, before, after):
    """Validate events and yield inclusive UTC windows for marker and speech queries."""
    left, right = _window(before), _window(after)
    if not isinstance(events, (list, tuple)):
        raise ValueError("Expected an array of events")
    seen = set()
    for index, event in enumerate(events, 1):
        if not isinstance(event, Mapping) or event.keys() - {"id", "utc", "driver_number"}:
            raise ValueError(f"Event {index} accepts id, utc and optional driver_number")
        name = event.get("id")
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError(f"Event {index} requires a unique nonempty string id")
        seen.add(name)
        number = event.get("driver_number")
        if "driver_number" in event and (type(number) is not int or number <= 0):
            raise ValueError(f"Event {index} requires a positive driver_number")
        value = event.get("utc")
        try:
            when = _utc(value) if isinstance(value, datetime) else _timestamp(value)
            start = when - left
            stop = when + right
        except (ValueError, OverflowError) as error:
            raise ValueError(f"Event {index} requires a timezone-aware utc and valid window") from error
        yield name, when, number, start, stop


def match_events(timeline: RadioTimeline, events: Sequence[Mapping], *,
                 before: float = 5, after: float = 15) -> list[EventMatch]:
    """Return all candidates in input event order, then timeline order.

    Each event has a unique string id, an aware utc datetime or ISO timestamp,
    and optionally a positive driver_number. Set after=0 for past and present.
    """
    hits = []
    times = timeline._times
    for name, when, number, low, high in _events(events, before, after):
        start = bisect_left(times, low)
        stop = bisect_right(times, high)
        for i in range(start, stop):
            clip = timeline.clips[i]
            if number is None or clip.driver_number == number:
                hits.append(EventMatch(name, when, clip, (times[i] - when).total_seconds(), i + 1))
    return hits


def print_jsonl(timeline: RadioTimeline, args) -> None:
    """Write timed records to stdout and bookmark diagnostics to stderr."""
    if args.bookmarks or args.details or args.play is not None:
        raise ValueError("--jsonl cannot be combined with --bookmarks, --details or --play")
    at = _timestamp(args.at) if args.at is not None else None
    for batch in batches(timeline, at=at, elapsed=args.elapsed, post_race=args.post_race):
        print(json.dumps(batch, separators=(",", ":"), allow_nan=False))
    if timeline.bookmarks:
        print(f"Excluded {len(timeline.bookmarks)} lap-only bookmark(s).", file=sys.stderr)


def _cmd_match(args) -> None:
    from f1radio.cli import _text

    timeline = RadioTimeline.from_file(args.file)
    hits = match_events(timeline, _read_json(args.events), before=args.before, after=args.after)
    if args.json:
        print(json.dumps(dict(schema_version=1, kind="event_matches",
                              matches=[hit.to_dict() for hit in hits]), allow_nan=False))
        return
    print("1 match" if len(hits) == 1 else f"{len(hits)} matches")
    for hit in hits:
        print(f"{_text(hit.event_id)}  {hit.offset_seconds:+.6f}s  {_text(hit.clip.driver)}  "
              f"{hit.timing}  {hit.clip_id}")


def register_commands(subparsers) -> None:
    match = subparsers.add_parser("match", help="Match timed markers to a local JSON array of events")
    match.add_argument("file", help="Local radio timeline JSON")
    match.add_argument("events", help="JSON array of events with id, utc and optional driver_number")
    match.add_argument("--before", type=float, default=5, metavar="SECONDS",
                       help="Include this many seconds before each event (default 5)")
    match.add_argument("--after", type=float, default=15, metavar="SECONDS",
                       help="Include this many seconds after each event (default 15, 0 excludes future)")
    match.add_argument("--json", action="store_true", help="Print versioned JSON matches")
    match.set_defaults(func=_cmd_match)
