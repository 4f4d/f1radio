# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Independent race clocks from https://github.com/TracingInsights/2026."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote

import requests

from f1radio._version import __version__
from f1radio.cache import CacheManager
from f1radio.client import _RateLimiter, stats
from f1radio.exceptions import F1RadioError
from f1radio.utils import _parse_iso_datetime

_BASE = "https://raw.githubusercontent.com/TracingInsights/2026/main"
_MAX_BYTES = 2 * 1024 * 1024
_limiter = _RateLimiter(max_rps=1, max_rpm=28)

# Race session keys only. Build paths from this calendar, never from user input.
_RACES = {
    "Australian": 11234, "Chinese": 11245, "Japanese": 11253, "Miami": 11280,
    "Canadian": 11291, "Monaco": 11299, "Barcelona": 11307, "Austrian": 11315,
    "British": 11326, "Belgian": 11334, "Hungarian": 11342, "Dutch": 11353,
    "Italian": 11361, "Spanish": 11369, "Azerbaijan": 11377, "Bahrain": 11731,
    "Singapore": 11388, "United States": 11396, "Mexico City": 11404,
    "São Paulo": 11412, "Las Vegas": 11420, "Qatar": 11428, "Abu Dhabi": 11436,
}
_ALIASES = {
    "australia": "Australian", "china": "Chinese", "japan": "Japanese",
    "canada": "Canadian", "austria": "Austrian", "britain": "British",
    "belgium": "Belgian", "hungary": "Hungarian", "netherlands": "Dutch",
    "italy": "Italian", "sao paulo": "São Paulo",
}


def resolve_race(year: int, race: str) -> tuple[str, int]:
    """Resolve an exact 2026 Grand Prix name or alias without making requests."""
    if type(year) is not int or year != 2026:
        raise ValueError("TracingInsights timing supports only 2026 races.")
    query = race.strip().casefold() if isinstance(race, str) else ""
    query = re.sub(r" (?:grand prix|gp)$", "", query)
    for name, key in _RACES.items():
        if query == name.casefold() or _ALIASES.get(query) == name:
            return f"{name} Grand Prix", key
    raise ValueError("Unknown 2026 race. Use the full Grand Prix name.")


def validate_identity(year: int, race: str, session_type: str, key: Optional[int]) -> None:
    """Check local session keys against the calendar, leaving other sessions usable."""
    if key is None:
        return
    if type(key) is not int or key <= 0:
        raise ValueError("Invalid session key")
    known = key in _RACES.values()
    if not isinstance(session_type, str) or session_type.strip().upper() not in ("R", "RACE"):
        if known:
            raise ValueError("A 2026 Race session key cannot identify another session type")
        return
    try:
        _, expected = resolve_race(year, race)
    except ValueError:
        if known:
            raise ValueError("Session key does not match this year and race") from None
        return
    if expected != key:
        raise ValueError("Session key does not match this race")


@dataclass(frozen=True)
class TimingEvent:
    """One race-control message. Its lap is the leader's lap, if known."""

    date: datetime
    lap: Optional[int]
    message: str


@dataclass(frozen=True)
class RaceTiming:
    """UTC timing references. Finish crossings are independent of radio audio."""

    year: int
    race: str
    session_key: int
    origin: datetime
    end: datetime
    utc_offset: timedelta
    finish_times: dict[str, datetime]
    events: tuple[TimingEvent, ...]
    _laps: dict[str, list[tuple[datetime, datetime, int]]] = field(repr=False)
    _numbers: dict[str, str] = field(default_factory=dict, repr=False)

    def lap_at(self, driver: str, when: datetime) -> Optional[int]:
        """Look up a confirmed lap, including the driver's exact finish instant."""
        if not isinstance(when, datetime) or when.utcoffset() is None:
            raise ValueError("Lap lookup requires a timezone-aware datetime.")
        if not isinstance(driver, str):
            raise ValueError("Lap lookup requires a driver code.")
        code = driver.strip().upper()
        code = self._numbers.get(code, code)
        for start, end, lap in reversed(self._laps.get(code, ())):
            if start <= when <= end:
                return lap
        return None


def _utc(value: str) -> datetime:
    # TracingInsights stores UTC with no suffix and up to nine fractional digits.
    if not isinstance(value, str) or not re.fullmatch(
        r"2026-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|\+00:00)?", value
    ):
        raise ValueError("Invalid 2026 UTC timestamp")
    return _parse_iso_datetime(value)


def _elapsed(value: float) -> timedelta:
    if type(value) not in (float, int) or not 0 <= value <= 86400:
        raise ValueError("Invalid session time")
    return timedelta(seconds=value)


def _session(info: dict, name: str, key: int):
    session = info["session_info"]
    if (session["Meeting"]["Name"] != name or session["Name"] != "Race"
            or session["Type"] != "Race" or type(session["Key"]) is not int
            or session["Key"] != key):
        raise ValueError("Mismatched race identity")
    offset = session["GmtOffset"]
    if not re.fullmatch(r"[+-]?(?:0\d|1[0-4]):[0-5]\d:[0-5]\d", offset):
        raise ValueError("Invalid circuit offset")
    hours, minutes, seconds = map(int, offset.lstrip("+-").split(":"))
    delta = timedelta(hours=hours, minutes=minutes, seconds=seconds)
    if offset.startswith("-"):
        delta = -delta
    t0 = _utc(info["t0_date"])
    origin = t0 + _elapsed(info["session_start_time"])
    scheduled = datetime.fromisoformat(session["StartDate"])
    if (scheduled.tzinfo is not None or scheduled.year != 2026
            or abs(origin.replace(tzinfo=None) + delta - scheduled) > timedelta(hours=3)):
        raise ValueError("Mismatched race start")
    return t0, origin, delta


def _rows(data: dict, *names: str):
    columns = [data[name] for name in names]
    if not all(isinstance(c, list) and len(c) == len(columns[0]) for c in columns):
        raise ValueError("Mismatched timing columns")
    return zip(*columns)


def _events(rcm: dict, origin: datetime):
    events = []
    for stamp, lap, message in _rows(rcm, "time", "lap", "msg"):
        date = _utc(stamp)
        if (not origin - timedelta(hours=3) <= date <= origin + timedelta(hours=6)
                or not isinstance(message, str) or not message.strip() or not message.isprintable()):
            raise ValueError("Invalid race-control message")
        if lap in (None, "None"):
            lap = None
        elif type(lap) is not int or lap < 0:
            raise ValueError("Invalid race-control lap")
        events.append(TimingEvent(date, lap or None, message))
    flags = [e for e in events if e.message == "CHEQUERED FLAG"]
    if len(flags) != 1 or flags[0].date <= origin:
        raise ValueError("Expected one chequered flag for this race")
    return tuple(sorted(events, key=lambda e: e.date)), flags[0]


def _driver_numbers(data: dict) -> dict[str, str]:
    by_number, by_code = {}, {}
    if "dNum" in data:
        for code, number in _rows(data, "drv", "dNum"):
            number = str(number)
            if (not re.fullmatch("[1-9][0-9]{0,2}", number)
                    or by_number.setdefault(number, code) != code
                    or by_code.setdefault(code, number) != number):
                raise ValueError("Invalid or inconsistent driver number")
    return by_number


def _crossings(data: dict, t0: datetime, origin: datetime, flag: TimingEvent):
    laps = {}
    matched_start = False
    rows = _rows(data, "drv", "lap", "lSD", "lST", "sesT", "time", "ff1G")
    for driver, lap, date, start, end, duration, generated in rows:
        if (not re.fullmatch("[A-Z]{3}", driver) or type(lap) is not int or lap < 1
                or type(generated) is not bool):
            raise ValueError("Invalid driver lap")
        if generated:
            continue
        start = t0 + _elapsed(start)
        end = t0 + _elapsed(end)
        if _utc(date) != start or not origin <= start < end:
            raise ValueError("Mismatched lap clock")
        if lap == 1 and start == origin:
            matched_start = True
        # An aborted start can supply the first timestamp without a completed lap.
        if duration in ("None", None):
            continue
        if _elapsed(duration) <= timedelta(0):
            raise ValueError("Invalid lap duration")
        history = laps.setdefault(driver, [])
        if history and (history[-1][1] > start or history[-1][2] >= lap):
            raise ValueError("Overlapping or repeated driver lap")
        history.append((start, end, lap))
    if not matched_start:
        raise ValueError("No first lap matches the race start")
    if not laps or max(history[-1][2] for history in laps.values()) != flag.lap:
        raise ValueError("Finish crossings do not match the chequered flag")
    # The flag announcement can be late (19 s in Bahrain). Start with the
    # leader's actual final crossing and include lapped drivers after that.
    winner = min(h[-1][1] for h in laps.values() if h[-1][2] == flag.lap)
    if abs(winner - flag.date) > timedelta(seconds=30):
        raise ValueError("Finish clock does not match the chequered flag")
    finishes = {}
    for driver, history in laps.items():
        end = history[-1][1]
        if end < winner:
            continue
        if end - winner >= timedelta(minutes=3) or (len(history) > 1 and history[-2][1] >= winner):
            raise ValueError("Ambiguous finish crossing")
        finishes[driver] = end
    return laps, finishes


def _check_response(response: requests.Response, **kwargs) -> None:
    # Reject before requests reads a redirect body to prepare its optional next request.
    if response.status_code != 200:
        response.close()
        if response.status_code == 429:
            stats.log_rate_limited()
        raise F1RadioError(f"TracingInsights returned HTTP {response.status_code}.")


def _get(http: requests.Session, name: str, filename: str) -> dict:
    _limiter.wait()
    stats.log_api_call()
    http.cookies.clear()
    url = f"{_BASE}/{quote(name, safe='')}/Race/{filename}.json"
    with http.get(url, timeout=20, stream=True, allow_redirects=False) as response:
        body = bytearray()
        for chunk in response.iter_content(chunk_size=16384):
            if len(body) + len(chunk) > _MAX_BYTES:
                raise ValueError("Response too large")
            body.extend(chunk)
        return json.loads(body)


def load_timing(year: int, race: str, *, offline: bool = False, force: bool = False) -> RaceTiming:
    """Load a completed 2026 race from the owned cache or three public JSON files.

    Cached data is revalidated on every read. Use force=True to replace it only
    after all three new files agree. Offline mode never requests missing files.
    """
    name, key = resolve_race(year, race)
    if offline and force:
        raise ValueError("Cannot refresh timing while offline.")
    cache = CacheManager(offline=offline)
    selector = (year, name, "Race", "timing")
    try:
        cached = None if force else cache.load_context(*selector)
        if cached is not None:
            info, lap_data, rcm = cached
            t0, origin, offset = _session(info, name, key)
            stats.log_cache_hit()
        elif offline:
            raise F1RadioError(f"No cached timing for {year} {name} in offline mode.")
        else:
            with requests.Session() as http:
                http.trust_env = False  # No netrc, credentials or environment proxies.
                http.hooks["response"].append(_check_response)
                http.headers.update({
                    "User-Agent": f"f1radio/{__version__} (https://github.com/4f4d/f1radio)",
                    "Accept": "application/json",
                })
                info = _get(http, name, "session_info")
                t0, origin, offset = _session(info, name, key)
                lap_data = _get(http, name, "session_laptimes")
                rcm = _get(http, name, "rcm")
        events, flag = _events(rcm, origin)
        laps, finishes = _crossings(lap_data, t0, origin, flag)
        numbers = _driver_numbers(lap_data)
        if cached is None:
            cache.save_context(*selector, [info, lap_data, rcm])
        return RaceTiming(year, name, key, origin, max(finishes.values()), offset,
                          finishes, events, laps, numbers)
    except requests.RequestException as exc:
        raise F1RadioError(f"Could not fetch TracingInsights timing for {name}.") from exc
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, OSError) as exc:
        raise F1RadioError(f"Invalid or inaccessible TracingInsights timing for {name}: {exc}") from exc
