# Copyright 2026 4f4d
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Export session data to JSON and CSV formats."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from f1radio.models import Session


def _row(clip, portable):
    row = clip.to_dict()
    if portable:
        row.pop("local_path", None)
    return row


def export_json(session: "Session", path: str, *, portable=False) -> None:
    """Export session data to a JSON file.

    Output includes session metadata and all clips with full context.

    Args:
        session: Session object to export.
        path: Output file path.
    """
    data = {
        "schema_version": 1,
        "kind": "timeline",
        "year": session.year,
        "race": session.race,
        "session_type": session.session_type,
        "session_key": session.session_key,
        "total_clips": len(session.clips),
        "drivers": session.drivers,
        "driver_counts": session.driver_counts,
        "clips": [_row(clip, portable) for clip in session.clips],
    }

    if session.archive_key:
        data["archive_key"] = session.archive_key
    if session.source_report:
        data["source_report"] = session.source_report

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str, ensure_ascii=False)


def export_csv(session: "Session", path: str, *, portable=False) -> None:
    """Export session data to a CSV file.

    Creates a flat table with one row per clip, including all context fields.

    Args:
        session: Session object to export.
        path: Output file path.
    """
    if not session.clips:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["No clips available"])
        return

    # Optional provenance fields can appear first on a later clip.
    rows = [_row(clip, portable) for clip in session.clips]
    # Append the handle so existing positional CSV columns stay in place.
    fieldnames = list(dict.fromkeys(key for row in rows for key in row if key != "clip_id"))
    fieldnames.append("clip_id")

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            # Flatten lists to semicolon-separated strings for CSV
            for key, value in row.items():
                if isinstance(value, list):
                    row[key] = "; ".join(str(v) for v in value)
            writer.writerow(row)
