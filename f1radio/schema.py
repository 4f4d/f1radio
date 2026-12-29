# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Version 1 interchange contracts. Reading a schema never needs a network."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Optional

from f1radio.identity import row_id

KINDS = ("timeline", "radio_batch", "event_matches", "project", "project_resolution", "availability",
         "transcript", "search_hit", "search_results", "edit_list", "models", "transcription")


def json_schema(kind: Optional[str] = None) -> dict:
    """Return a fresh Draft 2020-12 schema for one document kind or the union."""
    data = json.loads(files("f1radio").joinpath("v1.schema.json").read_text(encoding="utf-8"))
    if kind is not None:
        if kind not in KINDS:
            raise ValueError("Unsupported f1radio schema kind")
        data.pop("oneOf")
        data["$ref"] = "#/$defs/" + kind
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
    schema = subparsers.add_parser("schema", help="Print offline JSON Schema for f1radio v1")
    schema.add_argument("kind", choices=KINDS, nargs="?", help="Select one document kind")
    schema.set_defaults(func=lambda args: print(json.dumps(json_schema(args.kind), indent=2)))
