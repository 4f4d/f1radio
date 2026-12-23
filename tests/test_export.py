# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Tests for f1radio.export."""

import csv
import json
import pytest

from f1radio.export import export_json, export_csv


class TestExportJson:
    def test_basic(self, sample_session, tmp_path):
        path = str(tmp_path / "test.json")
        export_json(sample_session, path)

        with open(path) as f:
            data = json.load(f)

        assert data["year"] == 2023
        assert data["race"] == "Italian Grand Prix"
        assert data["total_clips"] == 3
        assert len(data["clips"]) == 3
        assert data["clips"][0]["driver"] == "VER"

    def test_empty_session(self, tmp_path):
        from f1radio.models import Session, ClipList
        session = Session(
            year=2023, race="Test", session_type="Race",
            session_key=1, meeting_key=1, clips=ClipList(),
        )
        path = str(tmp_path / "empty.json")
        export_json(session, path)

        with open(path) as f:
            data = json.load(f)
        assert data["total_clips"] == 0
        assert data["clips"] == []


class TestExportCsv:
    def test_basic(self, sample_session, tmp_path):
        path = str(tmp_path / "test.csv")
        export_csv(sample_session, path)

        with open(path, newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert len(rows) == 3
        assert rows[0]["driver"] == "VER"
        assert "context_position" in rows[0]

    def test_empty_session(self, tmp_path):
        from f1radio.models import Session, ClipList
        session = Session(
            year=2023, race="Test", session_type="Race",
            session_key=1, meeting_key=1, clips=ClipList(),
        )
        path = str(tmp_path / "empty.csv")
        export_csv(session, path)
        # Should not crash, file should exist
        assert (tmp_path / "empty.csv").exists()


def test_portable_exports_preserve_unicode_and_quoted_event_data(sample_session, tmp_path):
    selected = sample_session.select(driver="VER", lap=14)
    clip = selected.clips[0]
    clip.driver_name = 'Example, "Éloïse"'
    clip.team = "São Paulo 測試"
    clip.context.events = ['Sector 2, yellow', 'Message "A"\ncontinued']
    clip.local_path = str(tmp_path / "personal" / "private.mp3")

    json_file, csv_file = tmp_path / "clips.json", tmp_path / "clips.csv"
    selected.export_json(json_file, portable=True)
    selected.export_csv(csv_file, portable=True)
    exported = json.loads(json_file.read_text(encoding="utf-8"))
    with csv_file.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))

    assert exported["driver_counts"] == {"VER": 1}
    assert len(rows) == exported["total_clips"] == 1
    for row in (rows[0], exported["clips"][0]):
        assert row["driver_name"] == clip.driver_name
        assert row["team"] == clip.team
        assert row["recording_url"] == clip.recording_url
        assert "local_path" not in row
        assert "private.mp3" not in str(row)
    assert rows[0]["context_events"] == "; ".join(clip.context.events)
    assert exported["clips"][0]["context_events"] == clip.context.events
    assert selected.clips[0].local_path == clip.local_path
