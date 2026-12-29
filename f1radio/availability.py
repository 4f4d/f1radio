# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Report historical index coverage and optionally check a bounded audio sample."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from f1radio.archive import ArchiveError
from f1radio.audio import valid_audio
from f1radio.bindings import alternate_paths
from f1radio.client import _RateLimiter
from f1radio.exceptions import APIError, CacheError, PlaybackError, SessionNotFoundError
from f1radio.providers import load_sources
from f1radio.utils import _parse_iso_datetime, resolve_session_type

_MAX_SAMPLE = 10
_audio_limiter = _RateLimiter(max_rps=1)
_STOP = {401: "access denied", 403: "access denied", 429: "throttled"}
_PROVIDERS = ("openf1", "f1archive")


def _decode(path, decoder):
    if not decoder:
        return "no decoder"
    # Pass only MP3 bytes, without exposing a path or allowing network protocols.
    try:
        with open(path, "rb") as stream:
            result = subprocess.run(
                [decoder, "-nostdin", "-v", "error", "-xerror", "-abort_on", "empty_output",
                 "-protocol_whitelist", "pipe", "-f", "mp3", "-i", "pipe:0",
                 "-map", "0:a:0", "-f", "null", "-"],
                stdin=stream, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError:
        return "error"
    return "decoded" if result.returncode == 0 else "failed"


def _check(clip, offline, decoder, alternatives):
    paths = [clip.local_path or clip._cache_path, *alternatives]
    path = next((p for p in paths if p and valid_audio(p)), None)
    cached = path is not None
    row = dict(clip_id=clip.clip_id, sources=list(clip.sources), cached=cached,
               download_attempted=False, valid=cached, decode="skipped", http_status=None)
    if cached:
        row["status"] = "cached"
    elif offline:
        row["status"] = "invalid" if any(p and Path(p).exists() for p in paths) else "not cached"
    else:
        _audio_limiter.wait()
        row["download_attempted"] = True
        try:
            path = clip.download()
        except (PlaybackError, APIError) as exc:
            code = getattr(exc, "status_code", None)
            row.update(status=_STOP.get(code, "unavailable"), http_status=code)
        except (CacheError, OSError):
            row["status"] = "cache error"
        else:
            row["valid"] = valid_audio(path)
            row["status"] = "downloaded" if row["valid"] else "invalid"
    if row["valid"]:
        row["decode"] = _decode(path, decoder)
    return row


def _counts(rows):
    return dict(checked=len(rows), cached=sum(r["cached"] for r in rows),
                download_attempts=sum(r["download_attempted"] for r in rows),
                valid=sum(r["valid"] for r in rows),
                decoded=sum(r["decode"] == "decoded" for r in rows))


def _sample(clips, limit, offline, alternatives):
    rows = []
    status = "skipped"
    if limit and clips:
        decoder = shutil.which("ffmpeg")
        status = "checked"
        for clip in clips[:limit]:
            row = _check(clip, offline, decoder, alternatives.get(clip.clip_id, ()))
            rows.append(row)
            if row["http_status"] in _STOP or row["status"] == "cache error":
                status = row["status"]
                break
            if not row["valid"] or row["decode"] not in ("decoded", "no decoder"):
                status = "partial"
    return dict(status=status, requested=limit, sample=rows, **_counts(rows))


def _failed_index(exc, offline):
    # Resolution may stop before both calendars are read. Never re-query for attribution.
    providers = {name: {"status": "unknown", "clips": None} for name in _PROVIDERS}
    if isinstance(exc, APIError):
        status = _STOP.get(exc.status_code, "unavailable")
        name = "f1archive" if isinstance(exc, ArchiveError) else "openf1"
        providers[name].update(status=status, http_status=exc.status_code)
    elif isinstance(exc, OSError):
        status = "cache error"
    elif isinstance(exc, CacheError):
        status = "not cached" if offline else "cache error"
    else:
        status = "not listed"
    return dict(status=status, providers=providers, clips=None, conflicts=[])


def availability(year: int, race: str, session: str = "R", *, offline: bool = False,
                 check_audio: int = 0) -> dict:
    """Compare merged radio indexes and optionally sample up to ten recordings.

    A valid MP3 has complete frames. Only a successful local decoder run counts
    as decoded. Offline checks never download missing recordings.
    """
    if type(check_audio) is not int or not 0 <= check_audio <= _MAX_SAMPLE:
        raise ValueError(f"check_audio must be an integer from 0 to {_MAX_SAMPLE}")
    kind = resolve_session_type(session)
    alternatives = {}
    try:
        item = load_sources(year, race, kind, source="merged", offline=offline,
                            audio=False, index_only=True, max_retries=0)
    except (APIError, CacheError, OSError, SessionNotFoundError) as exc:
        index = _failed_index(exc, offline)
        clips = []
    else:
        index = item.source_report
        clips = item.clips
        race, kind = item.race, item.session_type
        if clips and check_audio:
            alternatives = alternate_paths(item, check_audio)
    audio = _sample(clips, check_audio, offline, alternatives)
    comparable = all(p["clips"] is not None for p in index["providers"].values())
    shared = index["shared"] if comparable else None
    providers = {}
    for name, info in index["providers"].items():
        unique = sum(c.sources == (name,) for c in clips) if comparable else None
        rows = [r for r in audio["sample"] if name in r["sources"]]
        providers[name] = dict(status=info["status"], http_status=info.get("http_status"),
                               listed=info["clips"], shared=shared, unique=unique,
                               audio=_counts(rows))
    start = index.get("date_start")
    return dict(kind="availability", schema_version=1, year=year,
                race=race if race.isprintable() and "/" not in race and "\\" not in race else None,
                session_type=kind, date_start=_parse_iso_datetime(start).isoformat() if start else None,
                checked_at=datetime.now(timezone.utc).isoformat(), offline=offline,
                status=index["status"], listed=index["clips"], shared=shared,
                conflicts=len(index["conflicts"]), providers=providers, audio=audio)


def _run(args):
    report = availability(args.year, args.race, args.session, offline=args.offline,
                          check_audio=args.check_audio)
    if args.json:
        print(json.dumps(report))
        return

    def count(value):
        return "?" if value is None else str(value)

    print(f"{report['year']} {report['race'] or '?'} ({report['session_type']})  "
          f"{report['date_start'] or '?'}  {report['status']}  {count(report['listed'])} listed")
    print(f"Checked {report['checked_at']}" + (" offline" if args.offline else ""))
    if report["conflicts"]:
        print(f"  {report['conflicts']} conflicting records")
    for name, data in report["providers"].items():
        code = f" HTTP {data['http_status']}" if data["http_status"] else ""
        print(f"  {name}  {data['status']}{code}  {count(data['listed'])} listed  "
              f"{count(data['shared'])} shared  {count(data['unique'])} unique")
    audio = report["audio"]
    print(f"Audio {audio['status']}  {audio['checked']} checked  {audio['cached']} cached  "
          f"{audio['download_attempts']} download attempts  {audio['valid']} valid  "
          f"{audio['decoded']} decoded")
    for row in audio["sample"]:
        code = f" HTTP {row['http_status']}" if row["http_status"] else ""
        print(f"  {row['clip_id']}  {', '.join(row['sources'])}  {row['status']}{code}  "
              f"decode {row['decode']}")


def register_commands(subparsers):
    parser = subparsers.add_parser("availability", help="Compare indexes and optionally sample audio")
    parser.add_argument("year", type=int)
    parser.add_argument("race")
    parser.add_argument("session", nargs="?", default="R")
    parser.add_argument("--offline", action="store_true", help="Read only cached indexes and MP3s")
    parser.add_argument("--check-audio", type=int, default=0, metavar="N",
                        help=f"Check the first N recordings (0–{_MAX_SAMPLE}), downloading missing ones online")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=_run)
