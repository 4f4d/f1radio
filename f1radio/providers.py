# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Combine independent historical indexes without writing a union to either cache."""

from __future__ import annotations

import warnings

from f1radio.archive import ArchiveClient, resolve_archive, valid_cached_rows
from f1radio.cache import CacheManager
from f1radio.client import OpenF1Client, stats
from f1radio.exceptions import APIError, CacheError, SessionNotFoundError
from f1radio.loader import _attach_audio, _build_clips, _manifest, _read_session
from f1radio.models import Session
from f1radio.resolver import _norm
from f1radio.utils import _parse_iso_datetime, resolve_session_type

_RECAPS = {
    "australian grand prix": ("australian", "1859195005558016323"),
    "chinese grand prix": ("chinese", "1859825292031693818"),
    "japanese grand prix": ("japanese", "1861091722727304894"),
    "miami grand prix": ("miami", "1864274414058840980"),
}


def _recap(meta):
    recap = _RECAPS.get(_norm(meta["race"]))
    if meta["year"] == 2026 and meta["session_type"] == "Race" and recap:
        return f"https://www.formula1.com/en/video/radio-rewind-2026-{recap[0]}-grand-prix.{recap[1]}"
    return None


def _validate(source, year, offline, force_refresh):
    if source not in ("merged", "f1archive"):
        raise ValueError("Choose openf1, f1archive or merged")
    if type(year) is not int or year < 2018:
        raise ValueError("F1Archive starts in 2018")
    if offline and force_refresh:
        raise ValueError("Cannot force a refresh while offline.")


def _cached_archive(client, year):
    return [m for m in CacheManager(client, offline=True).iter_metadata()
            if m.get("archive_key") and m.get("year") == year
            and all(isinstance(m.get(k), str) for k in (
                "race", "session_type", "date_start", "event_slug", "session_slug", "archive_key"))
            and isinstance(m.get("aliases"), list)]


def _archive_index(cache, client, meta, offline, refresh):
    selector = (meta["year"], meta["archive_key"], meta["session_type"])
    if not refresh:
        rows = cache.load_context(*selector, "radio")
        if rows is not None and valid_cached_rows(meta, rows):
            stats.log_cache_hit()
            return rows
        if rows is not None and offline:
            raise CacheError(f"Invalid cached F1Archive radio for {meta['archive_key']}")
    if offline:
        raise CacheError(f"No cached F1Archive radio for {meta['archive_key']}")
    rows = client.radio(meta)
    cache.save_context(*selector, "radio", rows)
    # A cached subset cannot establish whether a country name is unique.
    aliases = [a for a in meta["aliases"] if _norm(a) not in meta.get("ambiguous_aliases", [])]
    cache.save_metadata(*selector, {**meta, "aliases": aliases, "total_clips": len(rows)})
    return rows


def add_drivers(context, rows):
    # Copy rather than appending to pending OpenF1 driver data.
    by_number = {r["driver_number"]: r for r in rows}
    by_number.update({d["driver_number"]: d for d in context.get("drivers", [])
                      if d.get("driver_number") is not None})
    context["drivers"] = list(by_number.values())


def combine(primary, archive, report):
    """Match original URLs within one session. Never key by car and time alone."""
    recordings, provenance = {}, {}
    for name, rows in (("openf1", primary), ("f1archive", archive)):
        if rows is None:
            continue
        provider = {"status": "available" if rows else "empty", "clips": len(rows)}
        if name == "f1archive":
            provider["mirrors_listed"] = sum(bool(row.get("mirror_url")) for row in rows)
        report["providers"][name] = provider
        for row in rows:
            url = row.get("recording_url")
            try:
                when = _parse_iso_datetime(row.get("date"))
                if not isinstance(url, str) or not url or type(row.get("driver_number")) is not int:
                    raise ValueError
            except (ValueError, OverflowError):
                provider["status"] = "partial"
                continue
            if url in recordings:
                first = recordings[url]
                if (row["driver_number"] != first["driver_number"]
                        or when != _parse_iso_datetime(first["date"])):
                    report["conflicts"].append({
                        "archive_id": row.get("archive_id"),
                        "kept_driver": first["driver_number"], "kept_date": first["date"],
                        "other_driver": row["driver_number"], "other_date": row["date"],
                    })
                    continue
            else:
                recordings[url] = row
                provenance[url] = {"sources": ()}
            info = provenance[url]
            if name not in info["sources"]:
                info["sources"] += (name,)
            if name == "f1archive":
                info.update(archive_id=row["archive_id"], mirror_url=row.get("mirror_url"))
    report["shared"] = sum(len(info["sources"]) == 2 for info in provenance.values())
    return list(recordings.values()), provenance


def _archive_session(cache, meta, rows, report, *, verbose, audio, offline, force_refresh, index_only):
    path = cache.get_cache_path(meta["year"], meta["archive_key"], meta["session_type"])
    if path.is_symlink() or (path / "audio").is_symlink():
        raise CacheError("Unsafe audio cache path")
    records, provenance = combine(None, rows, report)
    context = {}
    add_drivers(context, records)
    clips = _build_clips(records, context, path / "audio", meta["date_start"], provenance=provenance)
    _attach_audio(clips, cache, meta, audio=audio, offline=offline, force_refresh=force_refresh,
                  verbose=verbose, index_only=index_only)
    return Session(meta["year"], meta["race"], meta["session_type"], None, None, clips)


def _failure(exc, offline):
    # Never switch sources in response to an access denial or throttle. Cache
    # ownership and write errors must surface even if another feed is healthy.
    if isinstance(exc, APIError):
        if exc.status_code in (401, 403, 429):
            raise exc
        return {"status": "unavailable", "clips": None, "http_status": exc.status_code}
    if isinstance(exc, CacheError) and not offline:
        raise exc
    return {"status": "not cached" if offline else "not listed", "clips": None}


def _identity(meta):
    return (_norm(meta["race"]), _parse_iso_datetime(meta["date_start"]).date(),
            meta["session_type"].replace("Sprint Shootout", "Sprint Qualifying"))


def _read(client, archive, primary, secondary, errors, *, offline, force_refresh,
          enrich=False, audio=False, verbose=False, index_only=False, spoiler_free=False):
    if primary and secondary and _identity(primary) != _identity(secondary):
        raise ValueError("The providers disagree on the race, date or session. Select one source.")
    cache = CacheManager(client, offline=offline)
    report = {"providers": errors, "conflicts": [], "audio_checked": False,
              "date_start": (primary or secondary or {}).get("date_start")}
    rows = None
    if secondary:
        try:
            rows = _archive_index(cache, archive, secondary, offline, force_refresh)
        except (APIError, CacheError) as error:
            errors["f1archive"] = _failure(error, offline)
            if not primary and not index_only:
                raise
    result = None
    if primary:
        try:
            result = _read_session(client, primary, offline=offline, force_refresh=force_refresh,
                                   enrich=enrich, audio=audio, verbose=False, index_only=index_only,
                                   spoiler_free=spoiler_free, archive_rows=rows, report=report)
        except (APIError, CacheError) as error:
            errors["openf1"] = _failure(error, offline)
            if rows is None and not index_only:
                raise
            report["conflicts"].clear()
    if result is None and rows is None:
        meta = primary or secondary
        report.update(status="unavailable", clips=None, shared=0, recap=_recap(meta))
        return Session(meta["year"], meta["race"], meta["session_type"], meta.get("session_key"),
                       meta.get("meeting_key"), archive_key=(secondary or {}).get("archive_key"),
                       source_report=report)
    if result is None:
        result = _archive_session(cache, secondary, rows, report, verbose=verbose, audio=audio,
                                  offline=offline, force_refresh=force_refresh, index_only=index_only)
    if secondary and rows is not None:
        result.archive_key = secondary["archive_key"]
    partial = bool(report["conflicts"] or report.get("missing_context")) or any(
        p["status"] not in ("available", "empty", "outside coverage")
        for p in report["providers"].values()
    )
    report.update(status="partial" if partial else ("available" if result else "empty"),
                  clips=None if not result and partial else len(result),
                  audio_checked=bool(audio and not offline and result))
    if not result:
        report["recap"] = _recap(primary or secondary)
    result.source_report = report
    if partial and not index_only:
        detail = ("Missing context: " + ", ".join(report["missing_context"])
                  if report.get("missing_context") else "Inspect session.source_report or run f1radio sources.")
        warnings.warn(f"Partial radio results. {detail}", stacklevel=3)
    if verbose:
        print(result)
    return result


def load_sources(year, race, session, *, source, offline=False, force_refresh=False,
                 open_meta=None, max_retries=3, **options):
    _validate(source, year, offline, force_refresh)
    kind = resolve_session_type(session)
    errors = {}
    with OpenF1Client(max_retries=max_retries) as client, ArchiveClient() as archive:
        if source == "merged" and not open_meta:
            if year < 2023:
                errors["openf1"] = {"status": "outside coverage", "clips": None}
            else:
                try:
                    open_meta = _manifest(client, year, race, kind, force_refresh, offline)
                except (APIError, CacheError, SessionNotFoundError) as exc:
                    errors["openf1"] = _failure(exc, offline)
        name = open_meta["race"] if open_meta else race
        secondary = None
        try:
            cached = _cached_archive(client, year)
            try:
                if force_refresh or not cached:
                    raise SessionNotFoundError(year, name, kind)
                secondary = resolve_archive(cached, name, kind)
            except SessionNotFoundError:
                if offline:
                    raise CacheError(f"No cached F1Archive session for {year} {race} ({kind})")
                secondary = resolve_archive(archive.season(year), name, kind)
        except (APIError, CacheError, SessionNotFoundError) as exc:
            if not open_meta:
                raise
            errors["f1archive"] = _failure(exc, offline)
        # Coverage caches the full OpenF1 meeting name. Reuse it when an
        # unambiguous archive alias resolves an otherwise missing offline selector.
        if (offline and source == "merged" and year >= 2023 and not open_meta
                and secondary and name != secondary["race"]):
            try:
                open_meta = _manifest(client, year, secondary["race"], kind, False, True)
            except CacheError:
                pass
            else:
                errors.pop("openf1", None)
        return _read(client, archive, open_meta, secondary, errors, offline=offline,
                     force_refresh=force_refresh, **options)


def sources(year: int, race: str, session: str = "R", *, offline=False, force_refresh=False):
    """Compare both radio indexes without downloading recordings or timing data."""
    item = load_sources(year, race, session, source="merged", offline=offline,
                        force_refresh=force_refresh, index_only=True)
    return {"year": year, "race": item.race, "session_type": item.session_type,
            "session_key": item.session_key, "archive_key": item.archive_key, **item.source_report}


def source_coverage(client, year, kind, source, offline, force_refresh):
    """Fetch each calendar once and compare only sessions that match on both sides."""
    from f1radio.catalog import _calendar, _entry

    _validate(source, year, offline, force_refresh)
    results, errors = [], {}
    primary, secondary = [], []
    if source == "merged":
        if year < 2023:
            errors["openf1"] = {"status": "outside coverage", "clips": None}
        else:
            try:
                primary = _calendar(client, year, kind, offline, results)
            except APIError as exc:
                errors["openf1"] = _failure(exc, offline)
    with ArchiveClient() as archive:
        try:
            season = _cached_archive(client, year) if offline else archive.season(year)
            secondary = [m for m in season if m["session_type"] == kind or
                         (kind == "Sprint Shootout" and m["session_type"] == "Sprint Qualifying")]
        except APIError as exc:
            if not primary:
                raise
            errors["f1archive"] = _failure(exc, offline)
        if not primary and not secondary and errors.get("openf1", {}).get("status") == "unavailable":
            raise APIError(errors["openf1"]["http_status"], "Unable to obtain the session calendar")
        first = {_identity(m): m for m in primary}
        second = {_identity(m): m for m in secondary}
        if len(first) != len(primary) or len(second) != len(secondary):
            raise ValueError("Ambiguous sessions in provider calendar")
        for key in sorted(first.keys() | second.keys(), key=lambda k: k[1]):
            left, right = first.get(key), second.get(key)
            meta = left or right
            missing = dict(errors)
            for name, record in (("openf1", left), ("f1archive", right)):
                if source == "merged" and not record:
                    missing.setdefault(name, {"status": "not cached" if offline else "not listed",
                                              "clips": None})
            item = _read(client, archive, left, right, missing, offline=offline,
                         force_refresh=force_refresh, index_only=True)
            report = item.source_report
            entry = _entry(meta["race"], meta.get("session_key"), report["clips"],
                           report["status"], meta["date_start"])
            results.append({**entry, "archive_key": right["archive_key"] if right else None, **report})
    return sorted(results, key=lambda m: m["date_start"] or "")
