# Copyright 2026 4f4d
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Context enrichment engine for OpenF1 records."""

from __future__ import annotations

import bisect
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from f1radio.models import ClipContext
from f1radio.utils import _parse_iso_datetime

logger = logging.getLogger("f1radio")

EVENT_WINDOW_SECONDS = 10.0
OVERTAKE_WINDOW_SECONDS = 15.0
PIT_WINDOW_SECONDS = 15.0

TimedRecord = Tuple[float, Dict]


def _record_timestamp(record: Dict, date_key: str = "date") -> Optional[float]:
    """Parse a provider timestamp, ignoring incomplete or malformed records."""
    value = record.get(date_key)
    if not value:
        return None
    try:
        return _parse_iso_datetime(str(value)).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def _extract_timestamps(data: List[Dict], date_key: str = "date") -> List[TimedRecord]:
    """Return valid records ordered by their UTC timestamp."""
    result = []
    for record in data:
        timestamp = _record_timestamp(record, date_key)
        if timestamp is not None:
            result.append((timestamp, record))
    result.sort(key=lambda item: item[0])
    return result


def _times(records: List[TimedRecord]) -> List[float]:
    return [timestamp for timestamp, _ in records]


def _find_nearest(
    sorted_timestamps: List[TimedRecord],
    target_ts: float,
    max_delta: Optional[float] = None,
) -> Optional[Dict]:
    """Find the nearest record to a timestamp."""
    if not sorted_timestamps:
        return None
    timestamps = _times(sorted_timestamps)
    idx = bisect.bisect_left(timestamps, target_ts)
    candidates = [
        sorted_timestamps[i]
        for i in (idx - 1, idx)
        if 0 <= i < len(sorted_timestamps)
    ]
    timestamp, record = min(candidates, key=lambda item: abs(item[0] - target_ts))
    if max_delta is not None and abs(timestamp - target_ts) > max_delta:
        return None
    return record


def _find_latest(
    sorted_timestamps: List[TimedRecord],
    target_ts: float,
    max_age: Optional[float] = None,
) -> Optional[Dict]:
    """Find the newest record at or before a timestamp."""
    if not sorted_timestamps:
        return None
    timestamps = _times(sorted_timestamps)
    idx = bisect.bisect_right(timestamps, target_ts) - 1
    if idx < 0:
        return None
    timestamp, record = sorted_timestamps[idx]
    if max_age is not None and target_ts - timestamp > max_age:
        return None
    return record


def _find_nearby(
    sorted_timestamps: List[TimedRecord],
    target_ts: float,
    window_seconds: float,
    spoiler_free: bool = False,
) -> List[Dict]:
    """Find events close to a timestamp, optionally hiding future events."""
    if not sorted_timestamps:
        return []
    timestamps = _times(sorted_timestamps)
    low = bisect.bisect_left(timestamps, target_ts - window_seconds)
    high_ts = target_ts if spoiler_free else target_ts + window_seconds
    high = bisect.bisect_right(timestamps, high_ts)
    return [sorted_timestamps[i][1] for i in range(low, high)]


def _number(value: Any) -> Optional[float]:
    """Convert finite numeric provider values without exposing NaN."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


class ContextEnricher:
    """Enrich radio timestamps with race state from OpenF1.

    Race state is selected from records at or before the recording timestamp.
    Lap membership uses the interval beginning at date_start and ending at
    duration or the next lap start. Missing or ambiguous data remains unset.
    Set spoiler_free to omit nearby events recorded after the clip.
    """

    def __init__(
        self,
        position_data: List[Dict],
        interval_data: List[Dict],
        stint_data: List[Dict],
        lap_data: List[Dict],
        race_control_data: List[Dict],
        overtake_data: List[Dict],
        pit_data: List[Dict],
        drivers_data: List[Dict],
        spoiler_free: bool = False,
    ):
        self._position_by_driver = self._driver_index(position_data)
        self._interval_by_driver = self._driver_index(interval_data)
        self._race_control = _extract_timestamps(race_control_data)
        self._overtakes = _extract_timestamps(overtake_data)
        self._pit = _extract_timestamps(pit_data)
        self._laps_by_driver = self._lap_index(lap_data)
        self._completed_by_driver = self._completed_lap_index(self._laps_by_driver)
        self._stint_index = self._build_stint_index(stint_data)
        self._drivers = drivers_data
        self._spoiler_free = spoiler_free

    @staticmethod
    def _driver_index(data: List[Dict]) -> Dict[Any, List[TimedRecord]]:
        by_driver: Dict[Any, List[TimedRecord]] = {}
        for timestamp, record in _extract_timestamps(data):
            driver_number = record.get("driver_number")
            if driver_number is not None:
                by_driver.setdefault(driver_number, []).append((timestamp, record))
        return by_driver

    @staticmethod
    def _completed_lap_index(laps_by_driver: Dict[Any, List[Dict]]) -> Dict[Any, List[Dict]]:
        completed: Dict[Any, List[Dict]] = {}
        for driver_number, laps in laps_by_driver.items():
            records = [
                lap for lap in laps
                if lap.get("_end_ts") is not None
                and (_number(lap.get("lap_duration")) or 0) > 0
            ]
            records.sort(key=lambda lap: lap["_end_ts"])
            completed[driver_number] = records
        return completed

    @staticmethod
    def _lap_index(lap_data: List[Dict]) -> Dict[Any, List[Dict]]:
        by_driver: Dict[Any, List[Dict]] = {}
        for record in lap_data:
            driver_number = record.get("driver_number")
            start = _record_timestamp(record, "date_start")
            lap_number = _number(record.get("lap_number"))
            if driver_number is None or start is None or lap_number is None:
                continue
            lap = dict(record)
            lap["_start_ts"] = start
            lap["_lap_number"] = int(lap_number)
            duration = _number(record.get("lap_duration"))
            lap["_end_ts"] = (
                start + duration if duration is not None and duration > 0 else None
            )
            by_driver.setdefault(driver_number, []).append(lap)

        for laps in by_driver.values():
            laps.sort(key=lambda lap: (lap["_start_ts"], lap["_lap_number"]))
            for index, lap in enumerate(laps):
                if index + 1 < len(laps):
                    next_start = laps[index + 1]["_start_ts"]
                    if next_start > lap["_start_ts"]:
                        # Prefer the next observed boundary if durations overlap
                        # slightly due to provider rounding or timing precision.
                        if lap["_end_ts"] is None:
                            lap["_end_ts"] = next_start
                        else:
                            lap["_end_ts"] = min(lap["_end_ts"], next_start)
        return by_driver

    @staticmethod
    def _build_stint_index(stint_data: List[Dict]) -> Dict[Any, List[Dict]]:
        by_driver: Dict[Any, List[Dict]] = {}
        for stint in stint_data:
            driver_number = stint.get("driver_number")
            lap_start = _number(stint.get("lap_start"))
            if driver_number is None or lap_start is None:
                continue
            by_driver.setdefault(driver_number, []).append(stint)
        for stints in by_driver.values():
            stints.sort(key=lambda stint: (
                _number(stint.get("lap_start")) or 0,
                _number(stint.get("stint_number")) or 0,
            ))
        return by_driver

    @staticmethod
    def _lap_at(laps: List[Dict], target_ts: float) -> Optional[Dict]:
        if not laps:
            return None
        starts = [lap["_start_ts"] for lap in laps]
        index = bisect.bisect_right(starts, target_ts) - 1
        if index < 0:
            return None
        lap = laps[index]
        end = lap.get("_end_ts")
        if end is None or target_ts >= end:
            return None
        if index + 1 < len(laps) and laps[index + 1]["_start_ts"] < end:
            return None
        return lap

    def _get_stint_at_lap(
        self, driver_number: int, lap_number: Optional[int]
    ) -> Optional[Dict]:
        if lap_number is None:
            return None
        matches = []
        for stint in self._stint_index.get(driver_number, []):
            lap_start = _number(stint.get("lap_start"))
            lap_end = _number(stint.get("lap_end"))
            if lap_start is None:
                continue
            if lap_start <= lap_number and (
                lap_end is None or lap_number <= lap_end
            ):
                matches.append(stint)
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _format_lap_time(seconds: Optional[float]) -> Optional[str]:
        seconds = _number(seconds)
        if seconds is None or seconds <= 0:
            return None
        minutes = int(seconds) // 60
        remainder = seconds - minutes * 60
        return f"{minutes}:{remainder:06.3f}"

    @staticmethod
    def _format_gap(gap_value: Any) -> Optional[str]:
        numeric = _number(gap_value)
        if numeric is not None:
            return "Leader" if numeric == 0 else f"+{numeric:.3f}s"
        if isinstance(gap_value, str) and gap_value.strip():
            return gap_value.strip()
        return None

    @staticmethod
    def _format_event(event: Dict) -> str:
        parts = []
        for value in (event.get("flag"), event.get("category"), event.get("message")):
            if value is not None and str(value).strip() and str(value) not in parts:
                parts.append(str(value).strip())
        if event.get("scope") == "Sector" and event.get("sector") is not None:
            parts.append(f"Sector {event['sector']}")
        return " — ".join(parts) if parts else "Unknown event"

    def _format_overtake(self, overtake: Dict) -> str:
        overtaking = overtake.get("overtaking_driver_number", "?")
        overtaken = overtake.get("overtaken_driver_number", "?")
        position = _number(overtake.get("position"))
        result = (
            f"{self._resolve_driver_code(overtaking)} overtook "
            f"{self._resolve_driver_code(overtaken)}"
        )
        if position is not None and position > 0:
            result += f" for P{int(position)}"
        return result

    def _resolve_driver_code(self, driver_number: Any) -> str:
        for driver in self._drivers:
            if driver.get("driver_number") == driver_number:
                return str(driver.get("name_acronym") or driver_number)
        return str(driver_number)

    def _format_pit(self, pit: Dict) -> str:
        driver_number = pit.get("driver_number", "?")
        duration = _number(pit.get("pit_duration"))
        if duration is not None and duration > 0:
            return f"PIT — {self._resolve_driver_code(driver_number)} ({duration:.1f}s)"
        return f"PIT — {self._resolve_driver_code(driver_number)}"

    def enrich(self, clip_date: str, driver_number: int) -> ClipContext:
        """Return race context at an absolute UTC radio timestamp."""
        try:
            target_ts = _parse_iso_datetime(clip_date).timestamp()
        except (ValueError, TypeError, OverflowError):
            logger.warning("Cannot parse clip date: %s", clip_date)
            return ClipContext()

        ctx = ClipContext()
        # Position records are change events, not a fixed-rate sample. Keep the
        # last observed position until the provider reports a new one.
        position = _find_latest(
            self._position_by_driver.get(driver_number, []), target_ts
        )
        if position:
            ctx.position = position.get("position")

        interval = _find_latest(
            self._interval_by_driver.get(driver_number, []), target_ts, max_age=120.0
        )
        if interval:
            ctx.gap_to_leader = self._format_gap(interval.get("gap_to_leader"))
            ctx.interval_ahead = self._format_gap(interval.get("interval"))

        laps = self._laps_by_driver.get(driver_number, [])
        current_lap = self._lap_at(laps, target_ts)
        completed_all = self._completed_by_driver.get(driver_number, [])
        completed_ends = [lap["_end_ts"] for lap in completed_all]
        completed = completed_all[:bisect.bisect_right(completed_ends, target_ts)]
        if current_lap is not None:
            ctx.lap_number = current_lap["_lap_number"]

        if completed:
            previous = completed[-1]
            ctx.last_lap_time = self._format_lap_time(previous.get("lap_duration"))
            valid_times = []
            for lap in completed:
                duration = _number(lap.get("lap_duration"))
                if duration is not None and duration > 0 and lap.get("is_pit_out_lap") is not True:
                    valid_times.append(duration)
            if valid_times:
                ctx.best_lap_time = self._format_lap_time(min(valid_times))

        stint = self._get_stint_at_lap(
            driver_number,
            current_lap["_lap_number"] if current_lap is not None else None,
        )
        if stint is not None:
            ctx.compound = stint.get("compound") or None
            stint_number = _number(stint.get("stint_number"))
            if stint_number is not None:
                ctx.stint_number = int(stint_number)
            age_start = _number(stint.get("tyre_age_at_start"))
            lap_start = _number(stint.get("lap_start"))
            if age_start is not None and lap_start is not None and current_lap is not None:
                ctx.tyre_age = int(age_start + current_lap["_lap_number"] - lap_start)

        events = _find_nearby(
            self._race_control, target_ts, EVENT_WINDOW_SECONDS, self._spoiler_free
        )
        ctx.events = [self._format_event(event) for event in events]
        overtakes = _find_nearby(
            self._overtakes, target_ts, OVERTAKE_WINDOW_SECONDS, self._spoiler_free
        )
        ctx.overtakes = [self._format_overtake(event) for event in overtakes]
        pits = _find_nearby(
            self._pit, target_ts, PIT_WINDOW_SECONDS, self._spoiler_free
        )
        ctx.pit_stops = [self._format_pit(event) for event in pits]
        return ctx
