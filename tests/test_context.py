# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Tests for f1radio.context."""

import pytest

from f1radio.context import (
    ContextEnricher,
    _extract_timestamps,
    _find_nearest,
    _find_nearby,
)
from tests.conftest import (
    MOCK_DRIVERS,
    MOCK_INTERVALS,
    MOCK_LAPS,
    MOCK_OVERTAKES,
    MOCK_PIT,
    MOCK_POSITION,
    MOCK_RACE_CONTROL,
    MOCK_STINTS,
)


class TestExtractTimestamps:
    def test_basic(self):
        data = [
            {"date": "2023-09-03T13:00:00+00:00", "value": 1},
            {"date": "2023-09-03T14:00:00+00:00", "value": 2},
        ]
        result = _extract_timestamps(data)
        assert len(result) == 2
        assert result[0][0] < result[1][0]  # Sorted by timestamp

    def test_missing_date(self):
        data = [{"value": 1}, {"date": "2023-09-03T13:00:00+00:00", "value": 2}]
        result = _extract_timestamps(data)
        assert len(result) == 1

    def test_empty(self):
        assert _extract_timestamps([]) == []


class TestFindNearest:
    def test_exact_match(self):
        data = _extract_timestamps([
            {"date": "2023-09-03T13:00:00+00:00", "v": "a"},
            {"date": "2023-09-03T14:00:00+00:00", "v": "b"},
        ])
        from f1radio.utils import _parse_iso_datetime
        target = _parse_iso_datetime("2023-09-03T13:00:00+00:00").timestamp()
        result = _find_nearest(data, target)
        assert result["v"] == "a"

    def test_nearest(self):
        data = _extract_timestamps([
            {"date": "2023-09-03T13:00:00+00:00", "v": "a"},
            {"date": "2023-09-03T14:00:00+00:00", "v": "b"},
        ])
        from f1radio.utils import _parse_iso_datetime
        # Closer to 14:00:00
        target = _parse_iso_datetime("2023-09-03T13:45:00+00:00").timestamp()
        result = _find_nearest(data, target)
        assert result["v"] == "b"

    def test_max_delta(self):
        data = _extract_timestamps([
            {"date": "2023-09-03T13:00:00+00:00", "v": "a"},
        ])
        from f1radio.utils import _parse_iso_datetime
        target = _parse_iso_datetime("2023-09-03T15:00:00+00:00").timestamp()
        # 2 hours = 7200 seconds, max_delta = 60 → should return None
        assert _find_nearest(data, target, max_delta=60) is None

    def test_empty(self):
        assert _find_nearest([], 0) is None

    def test_extract_supports_provider_date_start(self):
        result = _extract_timestamps(
            [{"date_start": "2023-09-03T13:00:00+00:00"}], "date_start"
        )
        assert len(result) == 1


class TestContextAccuracy:
    @staticmethod
    def make_enricher(**kwargs):
        data = {
            "position_data": [],
            "interval_data": [],
            "stint_data": [],
            "lap_data": [],
            "race_control_data": [],
            "overtake_data": [],
            "pit_data": [],
            "drivers_data": MOCK_DRIVERS,
        }
        data.update(kwargs)
        return ContextEnricher(**data)

    def test_context_uses_containing_lap_and_matching_real_stint_schema(self):
        enricher = self.make_enricher(
            lap_data=[
                {
                    "driver_number": 1,
                    "lap_number": 3,
                    "date_start": "2026-10-01T12:00:00+00:00",
                    "lap_duration": 90.0,
                    "is_pit_out_lap": False,
                },
                {
                    "driver_number": 1,
                    "lap_number": 4,
                    "date_start": "2026-10-01T12:01:30+00:00",
                    "lap_duration": 91.0,
                    "is_pit_out_lap": False,
                },
            ],
            stint_data=[
                {
                    "driver_number": 1,
                    "stint_number": 2,
                    "lap_start": 3,
                    "lap_end": 3,
                    "compound": "MEDIUM",
                    "tyre_age_at_start": 4,
                },
                {
                    "driver_number": 1,
                    "stint_number": 3,
                    "lap_start": 4,
                    "lap_end": 20,
                    "compound": "HARD",
                    "tyre_age_at_start": 7,
                },
            ],
        )

        ctx = enricher.enrich("2026-10-01T12:00:20+00:00", 1)

        assert ctx.lap_number == 3
        assert ctx.compound == "MEDIUM"
        assert ctx.stint_number == 2
        assert ctx.tyre_age == 4
        assert ctx.last_lap_time is None
        assert ctx.best_lap_time is None

        completed = enricher.enrich("2026-10-01T12:01:31+00:00", 1)
        assert completed.lap_number == 4
        assert completed.last_lap_time == "1:30.000"
        assert completed.best_lap_time == "1:30.000"
        assert completed.compound == "HARD"
        assert completed.tyre_age == 7

    def test_unknown_or_ambiguous_lap_does_not_guess_final_stint(self):
        enricher = self.make_enricher(
            lap_data=[
                {
                    "driver_number": 1,
                    "lap_number": 3,
                    "date_start": "2026-10-01T12:00:00+00:00",
                },
            ],
            stint_data=[
                {
                    "driver_number": 1,
                    "stint_number": 1,
                    "lap_start": 1,
                    "lap_end": 2,
                    "compound": "MEDIUM",
                    "tyre_age_at_start": 0,
                },
            ],
        )
        ctx = enricher.enrich("2026-10-01T12:00:01+00:00", 1)
        assert ctx.lap_number is None
        assert ctx.compound is None
        assert ctx.tyre_age is None

    def test_position_and_interval_never_use_future_records(self):
        enricher = self.make_enricher(
            position_data=[
                {"driver_number": 1, "position": 8, "date": "2026-10-01T12:00:10+00:00"},
                {"driver_number": 1, "position": 4, "date": "2026-10-01T12:00:12+00:00"},
            ],
            interval_data=[
                {
                    "driver_number": 1,
                    "gap_to_leader": 12.5,
                    "interval": 2.0,
                    "date": "2026-10-01T12:00:10+00:00",
                },
                {
                    "driver_number": 1,
                    "gap_to_leader": 3.0,
                    "interval": 1.0,
                    "date": "2026-10-01T12:00:12+00:00",
                },
            ],
        )
        ctx = enricher.enrich("2026-10-01T12:00:11+00:00", 1)
        assert ctx.position == 8
        assert ctx.gap_to_leader == "+12.500s"
        assert ctx.interval_ahead == "+2.000s"

    def test_only_completed_laps_contribute_to_best_lap(self):
        enricher = self.make_enricher(
            lap_data=[
                {
                    "driver_number": 1,
                    "lap_number": 1,
                    "date_start": "2026-10-01T12:00:00+00:00",
                    "lap_duration": 100,
                },
                {
                    "driver_number": 1,
                    "lap_number": 2,
                    "date_start": "2026-10-01T12:01:40+00:00",
                    "lap_duration": 80,
                    "is_pit_out_lap": True,
                },
                {
                    "driver_number": 1,
                    "lap_number": 3,
                    "date_start": "2026-10-01T12:03:00+00:00",
                    "lap_duration": 90,
                },
            ],
        )
        before = enricher.enrich("2026-10-01T12:03:10+00:00", 1)
        assert before.lap_number == 3
        assert before.last_lap_time == "1:20.000"
        assert before.best_lap_time == "1:40.000"
        after = enricher.enrich("2026-10-01T12:04:30+00:00", 1)
        assert after.last_lap_time == "1:30.000"
        assert after.best_lap_time == "1:30.000"

    def test_spoiler_free_hides_future_events_but_keeps_recent_past(self):
        event_time = "2026-10-01T12:00:05+00:00"
        before = "2026-10-01T12:00:04+00:00"
        after = "2026-10-01T12:00:06+00:00"
        data = [
            {"date": before, "message": "already happened"},
            {"date": after, "message": "future event"},
        ]
        regular = self.make_enricher(race_control_data=data).enrich(event_time, 1)
        spoiler_free = self.make_enricher(
            race_control_data=data, spoiler_free=True
        ).enrich(event_time, 1)
        assert len(regular.events) == 2
        assert spoiler_free.events == ["already happened"]

    def test_invalid_values_are_ignored(self):
        enricher = self.make_enricher(
            position_data=[
                {"driver_number": 1, "position": 3, "date": "bad"},
                {"driver_number": 1, "position": None, "date": "2026-10-01T12:00:00+00:00"},
            ],
            interval_data=[
                {
                    "driver_number": 1,
                    "gap_to_leader": float("nan"),
                    "interval": None,
                    "date": "2026-10-01T12:00:00+00:00",
                },
            ],
            lap_data=[
                {
                    "driver_number": 1,
                    "lap_number": None,
                    "date_start": "2026-10-01T12:00:00+00:00",
                },
            ],
            pit_data=[
                {"date": "2026-10-01T12:00:00+00:00", "pit_duration": "unknown"},
            ],
        )
        ctx = enricher.enrich("2026-10-01T12:00:01+00:00", 1)
        assert ctx.position is None
        assert ctx.gap_to_leader is None
        assert ctx.interval_ahead is None
        assert ctx.lap_number is None
        assert ctx.pit_stops == ["PIT — ?"]


class TestFindNearby:
    def test_within_window(self):
        data = _extract_timestamps([
            {"date": "2023-09-03T13:00:00+00:00", "v": "a"},
            {"date": "2023-09-03T13:00:05+00:00", "v": "b"},
            {"date": "2023-09-03T13:00:20+00:00", "v": "c"},
        ])
        from f1radio.utils import _parse_iso_datetime
        target = _parse_iso_datetime("2023-09-03T13:00:03+00:00").timestamp()
        result = _find_nearby(data, target, window_seconds=10)
        assert len(result) == 2  # a and b, not c
        values = [r["v"] for r in result]
        assert "a" in values
        assert "b" in values

    def test_empty_window(self):
        data = _extract_timestamps([
            {"date": "2023-09-03T15:00:00+00:00", "v": "a"},
        ])
        from f1radio.utils import _parse_iso_datetime
        target = _parse_iso_datetime("2023-09-03T13:00:00+00:00").timestamp()
        assert _find_nearby(data, target, window_seconds=10) == []


class TestContextEnricher:
    def test_enrich_basic(self):
        enricher = ContextEnricher(
            position_data=MOCK_POSITION,
            interval_data=MOCK_INTERVALS,
            stint_data=MOCK_STINTS,
            lap_data=MOCK_LAPS,
            race_control_data=MOCK_RACE_CONTROL,
            overtake_data=MOCK_OVERTAKES,
            pit_data=MOCK_PIT,
            drivers_data=MOCK_DRIVERS,
        )

        # Enrich VER's first radio clip
        ctx = enricher.enrich("2023-09-03T13:32:15.000000+00:00", driver_number=1)

        assert ctx.position == 1
        assert ctx.compound == "MEDIUM"
        assert ctx.lap_number == 14
        assert ctx.gap_to_leader is not None

    def test_enrich_ham(self):
        enricher = ContextEnricher(
            position_data=MOCK_POSITION,
            interval_data=MOCK_INTERVALS,
            stint_data=MOCK_STINTS,
            lap_data=MOCK_LAPS,
            race_control_data=MOCK_RACE_CONTROL,
            overtake_data=MOCK_OVERTAKES,
            pit_data=MOCK_PIT,
            drivers_data=MOCK_DRIVERS,
        )

        ctx = enricher.enrich("2023-09-03T13:45:30.000000+00:00", driver_number=44)
        assert ctx.position is not None
        assert ctx.compound == "SOFT"

    def test_nearby_events(self):
        enricher = ContextEnricher(
            position_data=MOCK_POSITION,
            interval_data=MOCK_INTERVALS,
            stint_data=MOCK_STINTS,
            lap_data=MOCK_LAPS,
            race_control_data=MOCK_RACE_CONTROL,
            overtake_data=MOCK_OVERTAKES,
            pit_data=MOCK_PIT,
            drivers_data=MOCK_DRIVERS,
        )

        # VER's clip at 13:32:15 is within 10s of the yellow flag at 13:32:12
        ctx = enricher.enrich("2023-09-03T13:32:15.000000+00:00", driver_number=1)
        assert len(ctx.events) > 0
        assert any("YELLOW" in e for e in ctx.events)

    def test_nearby_overtakes(self):
        enricher = ContextEnricher(
            position_data=MOCK_POSITION,
            interval_data=MOCK_INTERVALS,
            stint_data=MOCK_STINTS,
            lap_data=MOCK_LAPS,
            race_control_data=MOCK_RACE_CONTROL,
            overtake_data=MOCK_OVERTAKES,
            pit_data=MOCK_PIT,
            drivers_data=MOCK_DRIVERS,
        )

        # VER overtook NOR at 13:32:18 — within 15s of clip at 13:32:15
        ctx = enricher.enrich("2023-09-03T13:32:15.000000+00:00", driver_number=1)
        assert len(ctx.overtakes) > 0
        assert any("VER" in o for o in ctx.overtakes)

    def test_empty_data(self):
        enricher = ContextEnricher(
            position_data=[],
            interval_data=[],
            stint_data=[],
            lap_data=[],
            race_control_data=[],
            overtake_data=[],
            pit_data=[],
            drivers_data=[],
        )

        ctx = enricher.enrich("2023-09-03T13:32:15.000000+00:00", driver_number=1)
        assert ctx.position is None
        assert ctx.compound is None
        assert ctx.events == []

    def test_invalid_date(self):
        enricher = ContextEnricher(
            position_data=MOCK_POSITION,
            interval_data=[],
            stint_data=[],
            lap_data=[],
            race_control_data=[],
            overtake_data=[],
            pit_data=[],
            drivers_data=MOCK_DRIVERS,
        )

        ctx = enricher.enrich("invalid-date", driver_number=1)
        assert ctx.position is None  # Should not crash
