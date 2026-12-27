# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Map replay frames, local recording names and uncut media positions to UTC."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator, Literal, Optional, Sequence


def _utc(when: datetime) -> datetime:
    if not isinstance(when, datetime) or when.utcoffset() is None:
        raise ValueError("Expected a timezone-aware datetime")
    try:
        return when.astimezone(timezone.utc)
    except OverflowError as error:
        raise ValueError("Timestamp outside UTC datetime range") from error


def _seconds(value: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError("Expected a finite number of seconds")


@dataclass(frozen=True)
class ReplayClock:
    """Use the actual UTC time of the first replay frame as elapsed zero."""

    origin: datetime
    end: Optional[datetime] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "origin", _utc(self.origin))
        if self.end is not None:
            object.__setattr__(self, "end", _utc(self.end))
            if self.end < self.origin:
                raise ValueError("Replay end precedes the first frame")

    def at(self, seconds: float) -> datetime:
        """Convert signed elapsed seconds to UTC, including pre/post-race times."""
        try:
            return self.origin + timedelta(seconds=_seconds(seconds))
        except OverflowError as error:
            raise ValueError("Elapsed time outside UTC datetime range") from error

    def elapsed(self, when: datetime) -> float:
        return (_utc(when) - self.origin).total_seconds()

    def phase(self, when: datetime) -> Literal["pre", "race", "post"]:
        """Both the first and final frames belong to the race."""
        when = _utc(when)
        if when < self.origin:
            return "pre"
        if self.end is not None and when > self.end:
            return "post"
        return "race"

    def frame_times(self, step: float) -> Iterator[float]:
        """Yield elapsed seconds at datetime precision, including the end once."""
        if self.end is None:
            raise ValueError("Frame generation requires a replay end")
        step = _seconds(step)
        if step < 0.000001:
            raise ValueError("Frame step must be at least one microsecond")
        duration = self.elapsed(self.end)

        def frames() -> Iterator[float]:
            # Compute from the frame index so fractional rates do not accumulate drift.
            index = 0
            while (position := round(index * step, 6)) < duration:
                yield position
                index += 1
            yield duration

        return frames()


def filename_utc(filename: str, utc_offset: timedelta) -> datetime:
    """Read a dated circuit-local MP3 basename. This is not a verified speech time."""
    if not isinstance(utc_offset, timedelta):
        raise ValueError("Expected a UTC offset as a timedelta")
    pattern = r"[A-Z][A-Z0-9]*_[0-9]+_([0-9]{8}_[0-9]{6})\.mp3"
    match = re.fullmatch(pattern, filename) if isinstance(filename, str) else None
    if not match:
        raise ValueError("Expected CODE_NUM_YYYYMMDD_HHMMSS.mp3")
    local = datetime.strptime(match[1], "%Y%m%d_%H%M%S")
    return _utc(local.replace(tzinfo=timezone(utc_offset)))


class RecordingCalibration:
    """Linear UTC mapping for one uncut recording, restricted to the anchor span.

    Fit the outer two events and check all independent interior events. The
    rate is UTC seconds per media second. Anchors cannot rule out edits between
    observations, so edited highlights need separate event references.
    """

    @classmethod
    def from_anchors(cls, anchors: Sequence[tuple[float, datetime]], *,
                     tolerance: float = 1.0) -> RecordingCalibration:
        """Allow up to 1% rate drift and at most tolerance seconds of held-out error."""
        return cls(anchors, tolerance=tolerance)

    def __init__(self, anchors: Sequence[tuple[float, datetime]], *, tolerance: float = 1.0):
        tolerance = _seconds(tolerance)
        if tolerance < 0:
            raise ValueError("Tolerance cannot be negative")
        if not isinstance(anchors, Sequence) or len(anchors) < 3:
            raise ValueError("Supply at least three independent recording anchors")

        points = []
        for anchor in anchors:
            if not isinstance(anchor, (tuple, list)) or len(anchor) != 2:
                raise ValueError("Each anchor requires media seconds and a UTC event time")
            media, when = _seconds(anchor[0]), _utc(anchor[1])
            if media < 0 or (points and (media <= points[-1][0] or when <= points[-1][1])):
                raise ValueError("Require nonnegative media positions and strictly increasing clocks")
            points.append((media, when))

        self._start, self._origin = points[0]
        self._stop, self._end = points[-1]
        # Match datetime precision so subtracting fractional positions cannot
        # move a rate exactly on the drift limit over the boundary.
        try:
            span = timedelta(seconds=self._stop - self._start)
        except OverflowError as error:
            raise ValueError("Recording span outside timedelta range") from error
        if not span:
            raise ValueError("Recording span below datetime resolution")
        self.rate = (self._end - self._origin) / span
        if not 0.99 <= self.rate <= 1.01:
            raise ValueError("Recording drift exceeds 1%. Check for edits or mismatched anchors")
        self.max_error = max(abs((self.at(media) - when).total_seconds())
                             for media, when in points[1:-1])
        if self.max_error > tolerance:
            raise ValueError("Recording anchor error exceeds tolerance. Check for cuts or mismatches")

    def at(self, seconds: float) -> datetime:
        """Interpolate the UTC time at a media position without extrapolation."""
        seconds = _seconds(seconds)
        if not self._start <= seconds <= self._stop:
            raise ValueError("Media time outside calibrated range")
        if seconds == self._stop:
            return self._end
        return self._origin + timedelta(seconds=(seconds - self._start) * self.rate)
