# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Opaque marker identities. An ID is never permission to fetch or open a path."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Optional
from uuid import uuid4


def validate_clip_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"f1r1_[0-9a-f]{64}", value):
        raise ValueError("Invalid clip_id")
    return value


def _id(*parts) -> str:
    payload = json.dumps(["f1radio.clip.v1", *parts], sort_keys=True, separators=(",", ":"))
    return "f1r1_" + hashlib.sha256(payload.encode("ascii")).hexdigest()


def recording_id(url: str) -> str:
    """Use the same exact original URL as provider deduplication, never the mirror."""
    return _id("recording", url) if url else _id("new", uuid4().hex)


def row_id(data: dict, row: dict, index: int, *, audio_sha: Optional[str] = None) -> str:
    """Preserve supplied IDs. Upgrade legacy rows without granting download authority."""
    url = row.get("recording_url")
    if not isinstance(url, str) or not url.strip():
        url = None
    if "clip_id" in row:
        value = validate_clip_id(row["clip_id"])
        if url and recording_id(url) != value:
            raise ValueError("clip_id does not match the recording URL")
        return value
    if url:
        return recording_id(url)
    # Legacy manifests have no persistent handles. Scope marker IDs to the
    # original row, including its position to distinguish completely equal ties.
    # Never derive a usable media binding from driver and UTC alone.
    scope = [data.get(k) for k in ("year", "race", "session_type", "session_key", "archive_key")]
    # Keep unresolved filenames distinct from validated local files, including
    # when two machines have different files under the same relative path.
    if row.get("local_path"):
        if not audio_sha:
            return _id("unbound", scope, index, row)
        row = {k: v for k, v in row.items() if k != "local_path"}
        return _id("local", scope, index, row, audio_sha)
    edition = data.get("recording")
    sha = edition.get("sha256") if isinstance(edition, dict) and row.get("segment") else None
    return _id("legacy", scope, index, row, sha)
