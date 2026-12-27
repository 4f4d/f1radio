# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Historical coverage discovery and exact OpenF1 session lookups."""

from __future__ import annotations

from f1radio.cache import CacheManager
from f1radio.client import OpenF1Client
from f1radio.exceptions import APIError, CacheError
from f1radio.loader import _metadata, _read_session
from f1radio.resolver import _is_cancelled
from f1radio.utils import resolve_session_type


def _by_key(client, key, offline, refresh):
    if type(key) is not int or key <= 0:
        raise ValueError("session_key must be a positive integer")
    if not refresh:
        for item in CacheManager(client, session_key=key).iter_metadata():
            if item.get("session_key") == key:
                return item
    if offline:
        raise CacheError(f"No cached session for key {key}")
    rows = [s for s in client.get_sessions(session_key=key)
            if s.get("session_key") == key and not _is_cancelled(s)]
    if len(rows) != 1:
        raise ValueError(f"Expected one active OpenF1 session for key {key}")
    row = rows[0]
    meetings = [m for m in client.get_meetings(meeting_key=row["meeting_key"])
                if m.get("meeting_key") == row["meeting_key"] and not _is_cancelled(m)]
    if len(meetings) != 1:
        raise ValueError(f"Cannot identify the meeting for session {key}")
    name = meetings[0]["meeting_name"]
    return _metadata(dict(row, _race_name=name), row["year"], row["session_name"], name.casefold())


def load_by_key(session_key: int, *, audio=False, enrich=True, offline=False,
                force_refresh=False, spoiler_free=False, verbose=False, source="openf1"):
    """Read one exact historical session. Audio transfer is opt-in."""
    if offline and force_refresh:
        raise ValueError("Cannot force a refresh while offline.")
    if source not in ("openf1", "merged"):
        raise ValueError("Numeric session keys require OpenF1. For F1Archive use year and race.")
    with OpenF1Client() as client:
        meta = _by_key(client, session_key, offline, force_refresh)
        if source == "merged":
            from f1radio.providers import load_sources
            return load_sources(meta["year"], meta["race"], meta["session_type"],
                                source=source, open_meta=meta, audio=audio, enrich=enrich,
                                offline=offline, force_refresh=force_refresh,
                                spoiler_free=spoiler_free, verbose=verbose)
        return _read_session(client, meta, audio=audio, enrich=enrich, offline=offline,
                             force_refresh=force_refresh, spoiler_free=spoiler_free, verbose=verbose)


def coverage(year: int, session: str = "R", *, offline=False, force_refresh=False, source="openf1"):
    """List session keys and radio counts. Only fetch indexes, never audio.

    Offline results are restricted to sessions in the user's cache. Unknown
    counts are None. Public API failures never become a zero clip count.
    """
    kind = resolve_session_type(session)
    if offline and force_refresh:
        raise ValueError("Cannot refresh coverage while offline")
    results = []
    with OpenF1Client() as client:
        if source != "openf1":
            from f1radio.providers import source_coverage
            return source_coverage(client, year, kind, source, offline, force_refresh)
        descriptors = _calendar(client, year, kind, offline, results)
        for meta in descriptors:
            try:
                item = _read_session(client, meta, verbose=False, enrich=False, audio=False,
                                     offline=offline, force_refresh=force_refresh, index_only=True)
                count = len(item)
                status = "available" if count else "no records"
            except APIError as error:
                if error.status_code in (401, 403, 429):
                    raise
                count, status = None, f"provider error {error.status_code}"
            except CacheError:
                if not offline:
                    raise
                count, status = None, "incomplete cache"
            results.append(_entry(meta["race"], meta["session_key"], count, status, meta.get("date_start")))
    return sorted(results, key=lambda item: item["date_start"] or "")


def _entry(race, key, count, status, start):
    return {"race": race, "session_key": key, "clips": count, "status": status, "date_start": start}


def _calendar(client, year, kind, offline, results):
    """Collect matching historical OpenF1 sessions once for a coverage scan."""
    if offline:
        descriptors = [item for item in CacheManager(client, offline=True).iter_metadata()
                       if not item.get("archive_key") and item.get("year") == year and item.get("session_type") == kind]
    else:
        meetings = {m["meeting_key"]: m["meeting_name"]
                    for m in client.get_meetings(year=year) if not _is_cancelled(m)}
        descriptors = []
        sessions = client.get_sessions(year=year)
        for row in sessions:
            name = meetings.get(row.get("meeting_key"))
            if not name or _is_cancelled(row) or row.get("year", year) != year:
                continue
            if row.get("session_name") != kind:
                if not (kind == "Sprint Shootout" and row.get("session_name") == "Sprint Qualifying"):
                    continue
            try:
                descriptors.append(_metadata(dict(row, _race_name=name), year, kind, name.casefold()))
            except ValueError:
                results.append(_entry(name, row["session_key"], None, "not historical", row.get("date_start")))
    return descriptors
