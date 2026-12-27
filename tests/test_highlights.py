# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

import json

import pytest

from f1radio.highlights import EVENT_TYPES, highlights
from f1radio.models import Clip, ClipContext


DATE = "2026-03-01T12:00:30Z"


def clip(number=4, date=DATE):
    return Clip("NOR" if number == 4 else str(number), number, "", "", "", date,
                12, "private-url", "private-path", ClipContext(position=2, compound="SOFT"))


def match(*clips, **kwargs):
    defaults = dict(race_control=[], pit=[], overtakes=[],
                    drivers=[dict(driver_number=4, name_acronym="NOR")])
    return highlights(clips, **{**defaults, **kwargs})


def test_participants_order_duplicates_and_export():
    pit = dict(date=DATE, driver_number="4")
    passed = dict(date=DATE, overtaking_driver_number=4, overtaken_driver_number=1)
    later = clip(4, "2026-03-01T13:00:31+01:00")
    results = match(later, clip(), clip(5), clip(1), clip(), pit=[pit, pit],
                    overtakes=[passed, passed])
    assert [item.driver for item in results] == ["1", "NOR", "NOR"]
    assert results[-1].clip is later
    assert results[-1].lap == 12
    assert [event.kind for event in results[0].events] == ["overtake"]
    assert [event.kind for event in results[1].events] == ["overtake", "pit_stop"]
    data = results[1].to_dict()
    assert "private" not in json.dumps(data)
    assert data["position"] == 2 and data["compound"] == "SOFT"
    assert data["events"][0]["description"] == "NOR overtook 1"


def test_window_signed_inclusive_and_past_only():
    rows = [dict(date="2026-03-01T12:" + t + "Z", driver_number=4)
            for t in ("01:00.000001", "01:00", "00:30", "00:00")]
    def offsets(**options):
        return [e.offset_seconds for e in match(clip(), pit=rows, **options)[0].events]
    assert offsets() == [-30, 0, 30]
    assert offsets(spoiler_free=True) == [-30, 0]
    assert offsets(window=0) == [0]
    assert offsets(window=3600)[-1] == 30.000001


def test_control_scope_and_opt_in():
    rows = [dict(date=DATE, **fields) for fields in [
        dict(message="VSC ENDING"), dict(category="SafetyCar", message="SC DEPLOYED"),
        dict(flag="YELLOW", scope="Sector"), dict(message="INCIDENT AT TURN 2"),
        dict(message="INCIDENT INVOLVING CARS 1 (VER) AND 4 (NOR)"),
        dict(message="BLUE FLAG - CAR 4"), dict(flag="BLUE", driver_number=1),
        dict(flag="BLUE"), dict(message="CAR 1 STOPPED"), dict(message="DRS ENABLED"),
    ]]
    result = match(clip(), race_control=rows)[0]
    assert sorted(e.kind for e in result.events) == [
        "flag", "flag", "incident", "incident", "safety_car", "safety_car"]
    assert result == match(clip(), race_control=reversed(rows))[0]
    assert len(match(clip(), race_control=rows, events=EVENT_TYPES)[0].events) == 7
    generic = match(clip(), race_control=rows, events="race_control")[0]
    assert [e.description for e in generic.events] == ["DRS ENABLED"]
    assert match(clip(5), race_control=rows[4:9], events=["flag", "incident"]) == []


def test_incomplete_data_is_not_a_match():
    assert match(clip(), pit=[{}, dict(date="bad", driver_number=4)],
                 overtakes=[dict(date=DATE, overtaken_driver_number=4)],
                 race_control=[{}, dict(scope="Driver", date=DATE, flag="RED")]) == []
    assert match(clip(date="bad"), pit=[dict(date=DATE, driver_number=4)]) == []


@pytest.mark.parametrize("window", [True, "30", -1, 3601, float("nan"), float("inf")])
def test_bad_window(window):
    with pytest.raises(ValueError):
        match(window=window)


@pytest.mark.parametrize("events", ["", "other", [], [None], 3, [["flag"]]])
def test_bad_events(events):
    with pytest.raises(ValueError):
        match(events=events)


def test_car_lists_and_trackwide_deployment():
    rows = [
        dict(date=DATE, message="INCIDENT AT TURN 2 - CARS 4 (NOR) & 1 (VER)"),
        dict(date=DATE, message="INCIDENT INVOLVING CARS 4 (NOR), 77 (BOT), AND 10 (GAS)"),
        dict(date=DATE, message="SAFETY CAR DEPLOYED - CAR 4 STOPPED", scope="Track"),
    ]
    matches = match(*(clip(n) for n in (1, 2, 4, 77, 10)), race_control=rows)
    assert {item.clip.driver_number: len(item.events) for item in matches} == {
        1: 2, 2: 1, 4: 3, 77: 2, 10: 2,
    }


def test_distinct_recordings_at_one_instant_are_retained():
    first, second = clip(), clip()
    second.recording_url = "other"
    assert len(match(first, first, second, pit=[dict(date=DATE, driver_number=4)])) == 2
