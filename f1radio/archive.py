# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Anonymous historical metadata from https://f1archive.org/docs."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import requests

from f1radio._version import __version__
from f1radio.client import _RateLimiter, stats
from f1radio.exceptions import APIError, F1RadioError, SessionNotFoundError
from f1radio.resolver import _norm
from f1radio.utils import _parse_iso_datetime, resolve_session_type

_ORIGIN = "https://f1archive.org"
_MAX_BYTES = 4 * 1024 * 1024
_limiter = _RateLimiter(max_rps=1, max_rpm=28)


class ArchiveError(APIError):
    """Invalid archive metadata or an unsuccessful request."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        F1RadioError.__init__(self, f"F1Archive API error (HTTP {status_code}): {message}")


def _year(year: int) -> None:
    if type(year) is not int or not 2018 <= year <= datetime.now(timezone.utc).year:
        raise ValueError("F1Archive requires a historical season from 2018 onward.")


def _utc(value: str) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)", value
    ):
        raise ArchiveError(200, "Expected an explicit UTC timestamp")
    try:
        return _parse_iso_datetime(value)
    except (ValueError, OverflowError) as exc:
        raise ArchiveError(200, "Invalid UTC timestamp") from exc


def _slug(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise ArchiveError(200, "Invalid event or session slug")
    return value


def _rows(data) -> list[dict]:
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ArchiveError(200, "Expected a list of records")
    return data


def _session_kind(slug):
    # Two-day events (e.g. Imola 2020) can have a single unnumbered practice.
    if slug == "practice":
        return "Practice 1"
    return resolve_session_type(slug.replace("-", " "))


def _season(data, year: int) -> list[dict]:
    if not isinstance(data, dict) or data.get("year") != year:
        raise ArchiveError(200, "Invalid season response")
    result = []
    alias_events = {}
    now = datetime.now(timezone.utc)
    for event in _rows(data.get("events")):
        if event.get("is_testing") or event.get("format") == "testing":
            continue
        race = event.get("name")
        if not isinstance(race, str) or not race.strip() or event.get("year", year) != year:
            raise ArchiveError(200, "Invalid event")
        slug = _slug(event.get("slug"))
        aliases = {race, slug}
        for field in ("country", "location", "circuit", "official_name"):
            if isinstance(event.get(field), str) and event[field].strip():
                aliases.add(event[field])
        for alias in aliases:
            alias_events.setdefault(_norm(alias), set()).add(slug)
        for session in _rows(event.get("sessions")):
            if session.get("status") != "archived" or session.get("kind") == "testing":
                continue
            start = _utc(session.get("start_utc"))
            if start >= now:
                continue
            session_slug = _slug(session.get("slug"))
            key = f"{year}-{slug}-{session_slug}"
            if (session.get("year", year) != year or session.get("event", slug) != slug
                    or session.get("key", key) != key or start.year != year):
                raise ArchiveError(200, "Session does not match its event")
            try:
                name = _session_kind(session_slug)
            except ValueError:
                # Unrelated exhibition or test events should not hide an entire season.
                continue
            result.append({
                "year": year, "race": race, "session_type": name,
                "date_start": start.isoformat(), "archive_key": key,
                "event_slug": slug, "session_slug": session_slug,
                "aliases": sorted(aliases),
            })
    for meta in result:
        ambiguous = [_norm(a) for a in meta["aliases"] if len(alias_events[_norm(a)]) > 1]
        if ambiguous:
            meta["ambiguous_aliases"] = ambiguous
    return result


def resolve_archive(metas: list[dict], race: str, kind: str) -> dict:
    """Match the event before considering session type, including Sprint weekends."""
    query = _norm(race)
    kind = resolve_session_type(kind)
    events = [m for m in metas if query and any(
        query == _norm(alias) for alias in [m["race"], *m.get("aliases", [])]
    )]
    matches = [m for m in events if m["session_type"] == kind]
    if not matches and kind == "Sprint Shootout":
        matches = [m for m in events if m["session_type"] == "Sprint Qualifying"]
    if (len({m["event_slug"] for m in events}) > 1 or len(matches) > 1
            or any(query in m.get("ambiguous_aliases", []) for m in metas)):
        names = ", ".join(sorted({m["race"] for m in events})) or "use the full Grand Prix name"
        raise ValueError(f"Ambiguous F1Archive session for {race!r} ({kind}): {names}.")
    if matches:
        return matches[0]
    year = metas[0]["year"] if metas else None
    error = SessionNotFoundError(year, race, kind)
    season = f"{year} " if year else ""
    error.args = (f"No archived F1Archive session for {season}{race} ({kind}).",)
    raise error


def _require_whole_clip(data: dict) -> None:
    """Do not discard playback boundaries when matching standalone MP3s."""
    if data.keys() & {"recording", "recording_path", "recording_seconds", "recording_end_seconds",
                      "segment", "segments",
                      "start_seconds", "end_seconds"}:
        raise ValueError("Cache import requires whole clips. Use f1radio attach for recording segments")


def _record(row: dict, path: str, year: int) -> dict:
    driver = row.get("driver")
    ident = row.get("id")
    source = row.get("source_url")
    if (type(ident) is not int or ident <= 0
            or not re.fullmatch(r"[1-9][0-9]{0,2}", str(driver))):
        raise ArchiveError(200, "Invalid radio ID or driver number")
    if not isinstance(source, str) or not re.fullmatch(
        rf"https://livetiming\.formula1\.com/static/{year}/(?:[\w-]+/)+TeamRadio/[\w-]+\.mp3",
        source,
    ):
        raise ArchiveError(200, "Invalid original radio URL")
    expected = f"/media/radio/{path}/{ident}.mp3"
    mirror = _ORIGIN + expected if row.get("audio_url") in (expected, _ORIGIN + expected) else None
    result = {
        "archive_id": ident, "driver_number": int(driver),
        "date": _utc(row.get("utc")).isoformat(),
        "recording_url": source, "mirror_url": mirror,
    }
    for key, field, fallback in (("name_acronym", "abbreviation", str(driver)),
                                 ("full_name", "full_name", "Unknown"),
                                 ("team_name", "team_name", "Unknown")):
        value = row.get(field)
        result[key] = value if isinstance(value, str) and value.strip() else fallback
    return result


def valid_cached_rows(meta, rows):
    """Reapply the same type and host checks to normalized cache records."""
    path = f"{meta['year']}/{meta['event_slug']}/{meta['session_slug']}"
    for row in rows:
        try:
            checked = _record({
                "id": row.get("archive_id"), "driver": row.get("driver_number"),
                "utc": row.get("date"), "source_url": row.get("recording_url"),
                "audio_url": row.get("mirror_url"), "abbreviation": row.get("name_acronym"),
                "full_name": row.get("full_name"), "team_name": row.get("team_name"),
            }, path, meta["year"])
        except ArchiveError:
            return False
        if checked != row:
            return False
    return True


class ArchiveClient:
    """Read season and radio indexes only. Never fetch media or retry denials."""

    def __init__(self, timeout: int = 30):
        self._timeout = timeout
        self._session = requests.Session()
        self._session.trust_env = False  # Disable netrc and environment credentials.
        self._session.headers.update({
            "User-Agent": f"f1radio/{__version__} (https://github.com/4f4d/f1radio)",
            "Accept": "application/json",
        })

    def _get(self, endpoint: str):
        _limiter.wait()
        stats.log_api_call()
        self._session.cookies.clear()
        try:
            with self._session.get(f"{_ORIGIN}/api/v1/{endpoint}", timeout=self._timeout,
                                   stream=True, allow_redirects=False) as resp:
                code = resp.status_code
                if code != 200:
                    if code == 429:
                        stats.log_rate_limited()
                        raise ArchiveError(code, "Rate limited. Try again later.")
                    if code in (401, 403):
                        raise ArchiveError(code, "Anonymous access denied.")
                    raise ArchiveError(code, f"Cannot read {endpoint}")
                body = bytearray()
                for chunk in resp.iter_content(chunk_size=16384):
                    if len(body) + len(chunk) > _MAX_BYTES:
                        raise ArchiveError(code, "Response too large")
                    body.extend(chunk)
                return json.loads(body)
        except requests.RequestException as exc:
            stats.log_error()
            raise ArchiveError(408 if isinstance(exc, requests.Timeout) else 0,
                               f"Cannot read {endpoint}") from exc
        except (ValueError, RecursionError) as exc:
            stats.log_error()
            raise ArchiveError(200, "Invalid JSON response") from exc
        except ArchiveError:
            stats.log_error()
            raise

    def season(self, year: int) -> list[dict]:
        _year(year)
        return _season(self._get(f"seasons/{year}"), year)

    def radio(self, meta: dict, *, include_size: bool = False) -> list[dict]:
        # Validate cached identifiers again before using them in a request.
        year = meta.get("year")
        _year(year)
        event = _slug(meta.get("event_slug"))
        session = _slug(meta.get("session_slug"))
        start = _utc(meta.get("date_start"))
        try:
            kind = _session_kind(session)
        except ValueError as exc:
            raise ArchiveError(200, "Invalid session type") from exc
        if (meta.get("archive_key") != f"{year}-{event}-{session}"
                or kind != meta.get("session_type")
                or start.year != year or start >= datetime.now(timezone.utc)):
            raise ArchiveError(200, "Invalid or non-historical session")
        path = f"{year}/{event}/{session}"
        rows = _rows(self._get(f"sessions/{path}/radio"))
        records = [_record(row, path, year) for row in rows]
        if include_size:
            # Local cache matching needs this additional check. Keep persisted
            # provider records compatible with valid_cached_rows by default.
            for record, row in zip(records, rows):
                _require_whole_clip(row)
                record["bytes"] = row.get("bytes")
        return records

    def close(self) -> None:
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
