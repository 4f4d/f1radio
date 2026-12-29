# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Versioned interchange contracts. Reading a schema never needs a network."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Optional

from f1radio.identity import row_id

V1_KINDS = ("timeline", "radio_batch", "event_matches", "project", "project_resolution", "availability",
         "transcript", "search_hit", "search_results", "edit_list", "models", "transcription")


V2_KINDS = ("ranked_hit", "ranked_results", "index_status", "review_item", "review_queue", "aliases",
            "review_history", "conversation", "conversations", "duplicates", "benchmark")
KINDS = V1_KINDS + V2_KINDS


def _schema(version):
    resource = files("f1radio").joinpath(f"v{version}.schema.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def json_schema(kind: Optional[str] = None, *, version: Optional[int] = None) -> dict:
    """Return one self-contained Draft 2020-12 schema, optionally limited to a wire version."""
    if version is not None and (type(version) is not int or version not in (1, 2)):
        raise ValueError("Unsupported f1radio schema version")
    if kind is not None:
        selected = 1 if kind in V1_KINDS else 2
        if kind not in KINDS or (version is not None and version != selected):
            raise ValueError("Unsupported f1radio schema kind or version")
        data = _schema(selected)
        data.pop("oneOf")
        data["$ref"] = "#/$defs/" + kind
        return data
    if version is not None:
        return _schema(version)
    data, extra = _schema(1), _schema(2)
    data["title"] = "f1radio interchange versions 1 and 2"
    data["oneOf"].extend(extra["oneOf"])
    data["$defs"].update(extra["$defs"])
    return data


def check_timeline(data: dict) -> None:
    """Accept traditional manifests or the supported explicit wire version."""
    if "schema_version" not in data and "kind" not in data:
        return
    version = data.get("schema_version")
    if type(version) is not int or version != 1 or data.get("kind") != "timeline":
        raise ValueError("Expected a schema version 1 timeline")
    if not isinstance(data.get("clips"), list):
        raise ValueError("Expected a clips array")
    if any(not isinstance(row, dict) or "clip_id" not in row for row in data["clips"]):
        raise ValueError("Version 1 timeline clips require clip_id")


def mark_timeline(data: dict) -> dict:
    """Upgrade a writer's newly constructed timeline before sharing it."""
    data.update(schema_version=1, kind="timeline")
    for index, row in enumerate(data.setdefault("clips", [])):
        if "clip_id" not in row:
            row["clip_id"] = row_id(data, row, index)
    return data


def register_commands(subparsers):
    schema = subparsers.add_parser("schema", help="Print offline JSON Schema for f1radio")
    schema.add_argument("kind", choices=KINDS, nargs="?", help="Select one document kind")
    schema.add_argument("--wire-version", type=int, choices=(1, 2), help="Only include this schema version")
    schema.set_defaults(func=lambda args: print(json.dumps(json_schema(args.kind, version=args.wire_version), indent=2)))
