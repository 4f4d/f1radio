# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Read Race Replay caches without changing their indexes or fetching audio."""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from f1radio.archive import ArchiveClient, _require_whole_clip, resolve_archive
from f1radio.audio import valid_audio
from f1radio.clock import ReplayClock, filename_utc
from f1radio.replay import RadioTimeline, _read_json, _timestamp
from f1radio.identity import recording_id, validate_clip_id
from f1radio.resolver import _norm
from f1radio.schema import mark_timeline
from f1radio.utils import resolve_session_type


def _identity(index):
    if not isinstance(index, dict) or not isinstance(index.get("clips"), list):
        raise ValueError("Expected a session index with a clips array")
    _require_whole_clip(index)
    for row in index["clips"]:
        if isinstance(row, dict):
            _require_whole_clip(row)
    year, kind = index.get("year"), index.get("session_type")
    race = index.get("event_name", index.get("race"))
    if (type(year) is not int or not 1000 <= year <= 9999 or not isinstance(kind, str)
            or not isinstance(race, str) or not _norm(race)
            or _norm(index.get("race", race)) != _norm(race)):
        raise ValueError("Expected year, event_name or race, and session_type")
    return year, race, resolve_session_type(kind)


def _check_session(directory, identity):
    # Copies may be in an arbitrary folder. A recognizable cache hierarchy
    # supplies independent evidence, so reject a transplanted index there.
    year, race, kind = identity
    if re.fullmatch(r"[0-9]{4}", directory.parent.parent.name):
        if (str(year) != directory.parent.parent.name
                or _norm(race) != _norm(directory.parent.name)
                or _norm(kind) != _norm(directory.name)):
            raise ValueError("Index does not match the cache folder's year, event and session")


def _name(row):
    name = row.get("filename")
    if name is None and isinstance(row.get("local_path"), str):
        name = row["local_path"].removeprefix("clips/")
    if (not isinstance(name, str) or not re.fullmatch(r"[\w-][\w. -]*\.[mM][pP]3", name)
            or row.get("local_path", "clips/" + name) != "clips/" + name):
        return None
    return name


def _driver(row):
    number = row.get("driver_number")
    code = row.get("driver_code", row.get("driver"))
    if (not re.fullmatch(r"[1-9][0-9]{0,2}", str(number)) or row.get("driver", code) != code
            or not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9]{1,3}", code)):
        raise ValueError("Invalid driver")
    return int(number), code


def _archive_row(row, identity):
    """Check a saved /radio response using the original URL as inert data."""
    year, race, kind = identity
    _require_whole_clip(row)
    source = row.get("source_url", row.get("recording_url"))
    match = re.fullmatch(
        rf"https://livetiming\.formula1\.com/static/{year}/"
        rf"{year}-\d\d-\d\d_([\w-]+)/{year}-\d\d-\d\d_([\w-]+)/TeamRadio/([\w-]+\.mp3)",
        source if isinstance(source, str) else "",
    )
    if not match or _norm(match[1]) != _norm(race) or _norm(match[2]) != _norm(kind):
        raise ValueError("Archive metadata does not match this year, event and session")
    return dict(filename=match[3], clip_id=recording_id(source),
                driver_number=row.get("driver_number", row.get("driver")),
                driver=row.get("name_acronym", row.get("abbreviation")),
                date=row.get("date", row.get("utc")), bytes=row.get("bytes"),
                timing="published", archive_id=row.get("archive_id", row.get("id")))


def _metadata(identity, args):
    year, race, kind = identity
    if args.f1archive:
        with ArchiveClient() as api:
            session = resolve_archive(api.season(year), race, kind)
            rows = api.radio(session, include_size=True)
    elif args.metadata:
        rows = _read_json(args.metadata)
    else:
        return None, False

    archive = isinstance(rows, list)
    if not archive:
        y, event, session = _identity(rows)
        if (year, _norm(race), kind) != (y, _norm(event), session):
            raise ValueError("Metadata does not match this year, event and session")
        rows = rows["clips"]
    matches = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid metadata row")
        if archive:
            row = _archive_row(row, identity)
        name = _name(row)
        if not name:
            raise ValueError("Invalid metadata filename")
        matches[name].append(row)
    return matches, archive


def _marker(row, file, year, matches, archive, offset):
    """Return a marker or a reason for excluding an otherwise valid MP3."""
    try:
        number, driver = _driver(row)
        encoded = re.fullmatch(r"[A-Z0-9]+_(\d+)_\d{8}_\d{6}\.mp3", file.name)
        if encoded and int(encoded[1]) != number:
            return None, "driver_mismatch"
        original = row
        if matches is not None:
            options = matches.get(file.name)
            if not options:
                return None, "unmatched"
            if len(options) != 1:
                return None, "ambiguous"
            row = options[0]
            if _driver(row) != (number, driver):
                return None, "driver_mismatch"
        for record in (original, row) if matches is not None else (row,):
            if "bytes" in record:
                size = record["bytes"]
                if type(size) is not int or size != file.stat().st_size:
                    return None, "size_mismatch"
        if "date" in row or "utc" in row:
            when = _timestamp(row.get("date", row.get("utc")))
            if "utc" in row and _timestamp(row["utc"]) != when:
                return None, "ambiguous"
            timing = row.get("timing", "marker")
            if timing not in ("published", "event", "marker", "audio", "filename", "calibrated"):
                return None, "invalid_timing"
        elif offset is not None and matches is None:
            when = filename_utc(file.name, offset)
            timing = "filename"
        else:
            return None, "untimed"
        if when.year != year:
            return None, "wrong_year"
        if encoded and abs((filename_utc(file.name, timedelta()).date() - when.date()).days) > 1:
            return None, "date_mismatch"
    except (ValueError, OverflowError):
        return None, "invalid_metadata"
    clip = dict(driver=driver, driver_number=number, date=when.isoformat(),
                local_path="clips/" + file.name, timing=timing, sources=["local"])
    if "clip_id" in row:
        try:
            clip["clip_id"] = validate_clip_id(row["clip_id"])
        except ValueError:
            return None, "invalid_metadata"
    if archive:
        if type(row["archive_id"]) is not int or row["archive_id"] <= 0:
            return None, "invalid_metadata"
        clip["sources"].append("f1archive")
        clip["archive_id"] = row["archive_id"]
    return clip, None


def _media_status(file):
    if file.is_symlink() or file.parent.is_symlink():
        return "unsafe"
    if not file.is_file():
        return "missing"
    return "valid" if valid_audio(file) else "corrupt"


def _session(directory, index, args, clock, offset, *, indexed_only=False):
    folder = directory / "clips"
    identity = _identity(index) if index is not None else None
    rows = index["clips"] if identity else []
    counts = Counter(indexed=len(rows), valid=0, missing=0, corrupt=0, unindexed=0, ready=0)
    issues = []

    def flag(label, reason):
        counts[reason] += 1
        issues.append(dict(item=label, reason=reason))

    manifest = None
    matches, archive = None, False
    if identity:
        _check_session(directory, identity)
        year, race, kind = identity
        manifest = dict(year=year, race=race, session_type=kind, clips=[])
        if clock:
            if clock.origin.year != year or (clock.end and clock.end.year != year):
                raise ValueError("Replay window does not match the session year")
            manifest["replay_origin"] = clock.origin.isoformat()
            if clock.end:
                manifest["replay_end"] = clock.end.isoformat()
        if args.command == "import-cache":
            matches, archive = _metadata(identity, args)
    else:
        flag("radio_index.json", "no_index")

    files = {}
    if folder.is_symlink():
        flag("clips", "unsafe")
    elif folder.is_dir():
        files = {f.name: f for f in folder.iterdir() if f.suffix.lower() == ".mp3"}
    by_name = defaultdict(list)
    for i, row in enumerate(rows):
        name = _name(row) if isinstance(row, dict) else None
        if not name:
            flag(f"row {i + 1}", "unsafe")
            continue
        by_name[name].append(row)
        elapsed = row.get("session_time_s")
        if type(elapsed) in (float, int) and elapsed < 0:
            flag(name, "negative_elapsed")

    for name in sorted(files.keys() | by_name.keys()):
        options = by_name.get(name, [])
        if not options:
            if indexed_only:
                continue
            flag(name, "unindexed")
        elif len(options) > 1:
            flag(name, "ambiguous")
        file = files.get(name)
        state = _media_status(file) if file else "missing"
        if state != "valid":
            flag(name, state)
            continue
        counts["valid"] += 1
        if len(options) != 1:
            continue
        clip, reason = _marker(options[0], file, manifest["year"], matches, archive, offset)
        if reason:
            flag(name, reason)
            continue
        phase = clock.phase(_timestamp(clip["date"])) if clock else "race"
        if phase != "race":
            flag(name, phase)
            continue
        manifest["clips"].append(clip)
        counts["ready"] += 1
    if manifest:
        manifest["clips"].sort(key=lambda c: _timestamp(c["date"]))
    return dict(counts=counts, issues=issues), manifest


def verify_timeline(data, directory):
    """Audit claimed files, distinguishing silent markers and unbound segments."""
    timeline = RadioTimeline._from_data(data, directory)
    counts = Counter(valid=0, missing=0, corrupt=0)
    issues = []
    if timeline.recording_issue:
        counts[timeline.recording_issue] += 1
        issues.append(dict(item="recording", reason=timeline.recording_issue))
    rows = sorted(data.get("clips", []), key=lambda row: _timestamp(row["date"]))
    for label, raw, parsed in (("clip", rows, timeline.clips),
                               ("bookmark", data.get("bookmarks", []), timeline.bookmarks)):
        for i, (row, item) in enumerate(zip(raw, parsed), 1):
            if row.get("segment") is not None:
                counts["bound_segments" if item.recording_path else "unbound_segments"] += 1
            elif row.get("local_path") is None:
                counts["silent"] += 1
            elif item.local_path:
                counts["valid"] += 1
            else:
                value = row["local_path"]
                reason = "unsafe"
                if (isinstance(value, str) and re.fullmatch(r"[\w. /-]+\.[mM][pP]3", value)
                        and not Path(value).is_absolute() and ".." not in Path(value).parts):
                    file = directory / value
                    if not file.is_symlink() and file.resolve().is_relative_to(directory):
                        reason = "corrupt" if file.is_file() else "missing"
                counts[reason] += 1
                issues.append(dict(item=f"{label} {i}", reason=reason))
    return dict(counts=counts, issues=issues)


def _sessions(path):
    if path.is_file():
        yield path
        return
    if not path.is_dir():
        raise ValueError("Choose a local JSON file or cache directory")
    for root, dirs, files in os.walk(path):
        dirs.sort()
        if "clips" in dirs or "radio_index.json" in files:
            dirs.clear()
            index = Path(root) / "radio_index.json"
            if index.is_symlink():
                raise ValueError("Refusing a symlinked radio index")
            yield index


def _write_manifest(output, manifest):
    checked = RadioTimeline._from_data(manifest, output.parent.resolve())
    if not all(c.local_path for c in checked.clips):
        raise ValueError("An audio file became unavailable during import")
    # _session already sorted these rows in stable UTC order.
    for row, clip in zip(manifest["clips"], checked.clips):
        row["clip_id"] = clip.clip_id
    mark_timeline(manifest)
    payload = (json.dumps(manifest, indent=2, allow_nan=False) + "\n").encode()
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError("Timeline exceeds 8 MiB")
    with output.open("xb") as stream:
        stream.write(payload)


def _run(args):
    from f1radio.cli import _offset, _text

    source = Path(args.path).expanduser()
    if source.is_symlink():
        raise ValueError("Choose a local file or directory, not a symlink")
    source = source.resolve()
    base = source if source.is_dir() else source.parent
    clock = offset = output = None
    if args.command == "import-cache":
        if args.end is not None and args.origin is None:
            raise ValueError("--end requires --origin")
        if args.origin is not None:
            clock = ReplayClock(_timestamp(args.origin), _timestamp(args.end) if args.end is not None else None)
        if args.utc_offset is not None:
            offset = _offset(args.utc_offset)
        if args.output or args.f1archive or args.metadata or clock or offset is not None:
            if source.is_dir() and not (source / "radio_index.json").is_file():
                raise ValueError("Choose a single session index first")
        if args.output:
            output = Path(args.output).expanduser()
            if output.suffix.lower() != ".json" or output.parent.resolve() != base:
                raise ValueError("Save a new .json beside the session index")
            if output.exists() or output.is_symlink() or output.name.lower() == "radio_index.json":
                raise ValueError("Choose a new output file to preserve the original")

    reports = []
    totals = Counter()
    for path in _sessions(source):
        data = None
        if path.is_file():
            data = _read_json(path)
            if not isinstance(data, dict):
                raise ValueError("Expected a session or timeline object")
        is_index = path.name == "radio_index.json" or (data and "event_name" in data and "race" not in data)
        if args.command == "verify" and not is_index:
            report = verify_timeline(data, base)
        else:
            report, manifest = _session(path.parent, data, args, clock, offset)
            if output and report["counts"]["ready"]:
                _write_manifest(output, manifest)
                report["saved"] = output.name
        report["path"] = path.relative_to(base).as_posix()
        reports.append(report)
        totals.update(report["counts"])
    if not reports:
        raise ValueError("No cache sessions found")
    if args.json:
        print(json.dumps(dict(sessions=reports, totals=totals), sort_keys=True, indent=2))
    else:
        for report in reports:
            print(_text(report["path"]), " ".join(f"{k}={v}" for k, v in sorted(report["counts"].items())))
            if "saved" in report:
                print("Saved", _text(report["saved"]))
        if len(reports) > 1:
            print("Total", " ".join(f"{k}={v}" for k, v in sorted(totals.items())))
        if totals["untimed"]:
            print("Use import-cache with --metadata, --f1archive or --utc-offset for untimed clips.")
        if output and not totals["ready"]:
            print("No eligible clips. No timeline written.")
    failures = ("missing", "corrupt", "unsafe", "mismatch", "ambiguous", "invalid_metadata",
                "invalid_timing", "wrong_year", "date_mismatch", "driver_mismatch", "size_mismatch")
    if (output and not totals["ready"]) or (args.command == "verify" and any(totals[k] for k in failures)):
        raise SystemExit(1)


def register_commands(subparsers):
    load = subparsers.add_parser("import-cache", help="Audit Race Replay caches and build a local timeline")
    check = subparsers.add_parser("verify", help="Check local timelines and MP3 caches offline")
    for parser in (load, check):
        parser.add_argument("path", help="Session JSON, session folder or cache root")
        parser.add_argument("--json", action="store_true", help="Report individual findings as JSON")
        parser.set_defaults(func=_run)
    source = load.add_mutually_exclusive_group()
    source.add_argument("--metadata", help="Local contributor index or saved F1Archive radio response")
    source.add_argument("--f1archive", action="store_true", help="Look up historical metadata online")
    source.add_argument("--utc-offset", help="Circuit offset for dated filenames, e.g. --utc-offset=-04:00")
    load.add_argument("--origin", help="First replay frame with UTC offset (inclusive)")
    load.add_argument("--end", help="Last replay frame with UTC offset (inclusive)")
    load.add_argument("-o", "--output", help="New timeline JSON beside the index (default: audit only)")
