# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Resolve, cache and enrich historical OpenF1 radio sessions."""

from __future__ import annotations

import hashlib
import logging
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from f1radio.audio import valid_audio
from f1radio.cache import CacheManager
from f1radio.client import OpenF1Client, stats
from f1radio.context import ContextEnricher
from f1radio.exceptions import APIError, CacheError
from f1radio.models import Clip, ClipContext, ClipList, Session
from f1radio.resolver import resolve_session
from f1radio.utils import (
    _parse_iso_datetime, driver_number_to_info, resolve_session_type, session_relative_time,
)

logger = logging.getLogger("f1radio")
CONTEXT = ("drivers", "position", "intervals", "stints", "laps", "race_control", "overtakes", "pit")


def _manifest(client, year, race, session, refresh, offline):
    name = resolve_session_type(session)
    query = race.strip().casefold()
    if not refresh:
        matches = [item for item in CacheManager(client).iter_metadata()
                   if item.get("year") == year and item.get("session_type") == name
                   and query in item.get("aliases", [])]
        if len(matches) == 1:
            return matches[0]
    if offline:
        raise CacheError(f"No cached session for {year} {race} ({name})")
    row = resolve_session(client, year, race, session)
    return _metadata(row, year, name, query)


def _metadata(row, year, name, query):
    if row.get("date_end"):
        end = _parse_iso_datetime(row["date_end"])
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) < end + timedelta(minutes=30):
            raise ValueError("Historical access starts 30 minutes after the session ends.")
    race = row["_race_name"]
    return {
        "year": year, "race": race, "session_type": name,
        "session_key": row["session_key"], "meeting_key": row["meeting_key"],
        "date_start": row.get("date_start"), "date_end": row.get("date_end"),
        "aliases": sorted({race.casefold(), query}),
    }


def _build_clips(radio_data, context, cache_audio_dir: Path, session_start: Optional[str],
                 *, spoiler_free=False):
    drivers = context.get("drivers", [])
    enrich = ContextEnricher(
        context.get("position", []), context.get("intervals", []), context.get("stints", []),
        context.get("laps", []), context.get("race_control", []), context.get("overtakes", []),
        context.get("pit", []), drivers, spoiler_free=spoiler_free,
    ) if context else None
    clips = ClipList()
    for row in radio_data:
        number, url, date = row.get("driver_number"), row.get("recording_url"), row.get("date")
        if not isinstance(number, int) or not isinstance(url, str) or not url or not isinstance(date, str):
            logger.warning("Skipping incomplete radio record")
            continue
        try:
            _parse_iso_datetime(date)
            relative = session_relative_time(date, session_start) if session_start else "00:00:00"
        except (ValueError, TypeError, OverflowError):
            logger.warning("Skipping invalid radio timestamp")
            continue
        code, full_name, team = driver_number_to_info(number, drivers)
        if not code or code == "???":
            code = str(number)
        # Display time can be zero for several different pre-start recordings.
        identity = f"{row.get('session_key')}|{number}|{date}|{url}"
        digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
        path = cache_audio_dir / f"{number}_{digest}.mp3"
        details = enrich.enrich(date, number) if enrich else ClipContext()
        clips.append(Clip(code, number, full_name, team, relative, date,
                          details.lap_number, url, str(path), details))
    clips.sort(key=lambda clip: _parse_iso_datetime(clip.date).timestamp())
    return clips


def _read_session(client, meta, *, verbose, force_refresh=False, audio=True,
                  offline=False, enrich=True, spoiler_free=False, index_only=False):
    key = meta["session_key"]
    selector = (meta["year"], meta["race"], meta["session_type"])
    cache = CacheManager(client, session_key=key, offline=offline)
    if offline and force_refresh:
        raise ValueError("Cannot force a refresh while offline.")
    path = cache.get_cache_path(*selector)
    if path.is_symlink() or (path / "audio").is_symlink():
        raise CacheError("Unsafe audio cache path")

    pending = {}

    def rows(endpoint):
        if not force_refresh:
            cached = cache.load_context(*selector, endpoint)
            if cached is not None:
                stats.log_cache_hit()
                return cached
        if offline:
            raise CacheError(f"Session {key} is missing cached {endpoint} data")
        data = getattr(client, "get_" + endpoint)(key)
        if any(row.get("session_key", key) != key for row in data):
            raise APIError(200, f"Unexpected session in {endpoint}")
        pending[endpoint] = data
        return data

    radio = rows("team_radio")
    context = {}
    if radio and not index_only:
        for endpoint in CONTEXT if enrich else ("drivers",):
            try:
                context[endpoint] = rows(endpoint)
            except APIError as error:
                if force_refresh or error.status_code in (401, 403, 429):
                    raise
                warnings.warn(f"Partial context for {key}. {error}", stacklevel=2)
    elif verbose and not radio:
        warnings.warn(f"No published radio for session {key}", stacklevel=2)
    clips = _build_clips(radio, context, path / "audio", meta.get("date_start"),
                         spoiler_free=spoiler_free)
    if not offline:
        # Finish fetching and parsing first. A failed refresh leaves good rows intact.
        for endpoint, data in pending.items():
            cache.save_context(*selector, endpoint, data)
        previous = cache.load_metadata(*selector) or {}
        aliases = sorted(set(previous.get("aliases", [])) | set(meta["aliases"]))
        cache.save_metadata(*selector, {**meta, "aliases": aliases, "total_clips": len(clips)})
        if audio and clips:
            count = cache.download_all_mp3s(
                [(clip.recording_url, clip.local_path) for clip in clips],
                verbose=verbose, force_refresh=force_refresh,
            )
            if count < len(clips):
                warnings.warn(f"Audio available for {count} of {len(clips)} clips", stacklevel=2)
    for clip in clips:
        if not offline:
            clip._download_target = clip.local_path
            clip._session_key = key
        if index_only or not valid_audio(clip.local_path):
            clip.local_path = None
    events = sorted(context.get("race_control", []), key=lambda row: row.get("date") or "")
    # Keep the original timestamps for adjustable windows. There is no need
    # to retain large lap, position and interval tables after enrichment.
    sources = {k: context[k] for k in ("pit", "overtakes", "drivers") if k in context}
    result = Session(*selector, key, meta["meeting_key"], clips, events,
                     _highlight_data=sources if enrich else None, _spoiler_free=spoiler_free)
    if verbose:
        print(result)
    return result


def load(year: int, race: str, session: str = "R", verbose: bool = True,
         force_refresh: bool = False, *, audio: bool = True, enrich: bool = True,
         offline: bool = False, spoiler_free: bool = False) -> Session:
    """Load a historical session. Set audio=False to skip audio transfers.

    An offline load only reads the session cache. A missing required dataset
    raises CacheError. Unavailable recordings have a null local_path.
    """
    if offline and force_refresh:
        raise ValueError("Cannot force a refresh while offline.")
    with OpenF1Client() as client:
        meta = _manifest(client, year, race, session, force_refresh, offline)
        result = _read_session(client, meta, verbose=verbose, force_refresh=force_refresh,
                               audio=audio, enrich=enrich, offline=offline,
                               spoiler_free=spoiler_free)
        if not offline:
            try:
                CacheManager(client).cleanup_stale()
            except (OSError, CacheError) as error:
                logger.warning("Could not clean stale cache entries: %s", error)
        return result
