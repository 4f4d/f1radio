# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Build short, session-specific Whisper hints from local driver names."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from pathlib import Path

from f1radio.exceptions import CacheError

_LIMIT = 128 * 1024
_SCOPE = ("year", "race", "session_type", "session_key", "archive_key")
_HEADERS = {"driver_number": "number", "driver": "code", "full_name": "display_name",
            "name": "display_name"}


def session_id(item):
    """Use the full project or timeline session identity, even for local files."""
    return tuple(getattr(item, key) for key in _SCOPE)


def _name(value, code="", *, full=False):
    if not isinstance(value, str) or not value.isprintable():
        return ""
    text = unicodedata.normalize("NFC", " ".join(value.split()))
    if not text or len(text) > 80 or not all(c.isalpha() or c in " -'’." for c in text):
        return ""
    if full:
        text = text.split()[-1]
    if (not any(c.isalpha() for c in text) or text.casefold() in
            (str(code).casefold(), "unknown", "none", "driver", "tbd", "n.a.")):
        return ""
    return text.title() if text.isupper() else text


def _csv(path):
    if not isinstance(path, (str, Path)):
        raise ValueError("Expected a roster CSV path")
    file = Path(path).expanduser()
    if file.is_symlink() or not file.is_file() or file.stat().st_size > _LIMIT:
        raise ValueError("Expected a regular local roster CSV no larger than 128 KiB")
    with file.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("Roster exceeds 128 KiB")
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        headers = [name.strip().lower() for name in next(reader, ())]
        headers = [_HEADERS.get(name, name) for name in headers]
        required = {"number", "code", "display_name"}
        if (len(headers) != len(set(headers)) or not required.issubset(headers)
                or set(headers) - required - {"aliases", "surname", *_SCOPE}):
            raise ValueError("Expected unique roster columns number, code, display_name and optional scope, surname, aliases")
        rows = []
        for fields in reader:
            if not fields:
                continue
            if len(fields) != len(headers) or any(v and not v.isprintable() for v in fields):
                raise ValueError(f"Invalid roster fields at line {reader.line_num}")
            row = dict(zip(headers, (v.strip() for v in fields)))
            code = row["code"].upper()
            name = (_name(row["surname"], code) if row.get("surname") else
                    _name(row["display_name"], code, full=True))
            aliases = [_name(v, code) for v in row["aliases"].split("|")] if row.get("aliases") else []
            if (not re.fullmatch("[0-9]{1,3}", row["number"]) or not int(row["number"])
                    or not re.fullmatch("[A-Z]{3}", code) or not name or not all(aliases)
                    or not _name(row["display_name"]) or len(aliases) > 5
                    or (row.get("year") and not re.fullmatch("[0-9]{4}", row["year"]))
                    or (row.get("session_key") and not re.fullmatch("[1-9][0-9]*", row["session_key"]))):
                raise ValueError(f"Invalid roster driver or scope at line {reader.line_num}")
            scope = tuple(row.get(k, "").casefold() for k in _SCOPE)
            rows.append((scope, int(row["number"]), code, name, aliases))
    except (UnicodeDecodeError, csv.Error) as error:
        raise ValueError("Expected a UTF-8 roster CSV") from error
    if not rows:
        raise ValueError("Roster CSV is empty")
    return rows


def _selected(rows, session):
    keys = tuple(str(v).casefold() if v is not None else "" for v in session)
    names, aliases, numbers, codes = [], [], set(), set()
    for scope, number, code, name, other in rows:
        if any(want and want != actual for want, actual in zip(scope, keys)):
            continue
        if number in numbers or code in codes:
            raise ValueError("Duplicate car number or code in selected roster session")
        numbers.add(number)
        codes.add(code)
        names.append(name)
        aliases.extend(other)
    return names + aliases


def _cached(session):
    from f1radio.cache import CacheManager
    from f1radio.client import OpenF1Client

    year, race, kind, key, archive = session
    if not (key or archive):
        return []
    selector = (year, race if key else archive, kind)
    try:
        with OpenF1Client() as client:
            cache = CacheManager(client, offline=True, session_key=key)
            meta = cache.load_metadata(*selector)
            if not meta or tuple(meta.get(k) for k in _SCOPE) != session:
                return []
            rows = cache.load_context(*selector, "drivers" if key else "radio") or []
    except (CacheError, OSError, ValueError, RecursionError):
        return []
    return [_name(row.get("last_name"), row.get("name_acronym"))
            or _name(row.get("full_name"), row.get("name_acronym"), full=True)
            for row in rows if row.get("session_key", key) == key]


def _short(names):
    chosen = {}
    for name in names:
        if name and name.casefold() not in chosen:
            if len(chosen) >= 24 or len(", ".join((*chosen.values(), name))) > 223:
                break
            chosen[name.casefold()] = name
    return tuple(chosen.values())


def vocabularies(entries, timelines, *, roster=None, use_cache=True):
    """Map each selected session to a short, deduplicated sequence of names."""
    rows = _csv(roster) if roster is not None else None
    sessions = dict.fromkeys(session_id(entry) for entry in entries)
    result = {}
    for session in sessions:
        if rows is not None:
            names = _selected(rows, session)
        else:
            names = [_name(clip.driver_name, clip.driver, full=True)
                     for timeline in timelines if session_id(timeline) == session
                     for clip in timeline.clips]
            if use_cache:
                names.extend(_cached(session))
        result[session] = _short(names)
    return result
