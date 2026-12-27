# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Small, fictional timing records. No live service or other provider required."""

import json
from datetime import datetime, timedelta, timezone

import pytest
import requests
import responses

import f1radio
from f1radio import F1RadioError, timing
from f1radio.timing import load_timing, resolve_race, validate_identity

BASE = "https://raw.githubusercontent.com/TracingInsights/2026/main/Miami%20Grand%20Prix/Race/"
FILES = ("session_info", "session_laptimes", "rcm")
ORIGIN = datetime(2026, 5, 3, 17, 1, 0, 125000, tzinfo=timezone.utc)


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(f1radio.cache, "_cache_dir", tmp_path)
    monkeypatch.setattr(timing._limiter, "wait", lambda: None)
    with responses.RequestsMock() as mock:
        yield mock


@pytest.fixture
def documents():
    info = {
        "t0_date": "2026-05-03T17:00:00.125000",
        "session_start_time": 60.0,
        "session_info": {
            "Key": 11280, "Meeting": {"Name": "Miami Grand Prix"},
            "Name": "Race", "Type": "Race", "StartDate": "2026-05-03T13:00:00",
            "GmtOffset": "-04:00:00",
        },
    }
    laps = {
        "drv": ["AAA", "AAA", "BBB", "CCC", "DDD"],
        "lap": [1, 2, 1, 1, 1],
        "lSD": ["2026-05-03T17:01:00.125000000"] * 5,
        "lST": [60, 140, 60, 60, 60],
        "sesT": [140, 220, 225, 230, 235],
        "time": [80.0, 80.0, 165.0, "None", 175.0],
        "ff1G": [False, False, False, False, True],
    }
    laps["lSD"][1] = "2026-05-03T17:02:20.125000000"
    rcm = {
        "time": ["2026-05-03T17:00:10.000000000", "2026-05-03T17:03:40.000000000"],
        "lap": [0, 2], "msg": ["PRE-RACE", "CHEQUERED FLAG"],
    }
    return [info, laps, rcm]


def serve(api, documents):
    for filename, document in zip(FILES, documents):
        api.get(BASE + filename + ".json", json=document, headers={"Set-Cookie": "test=1"})


@pytest.mark.parametrize("race,full,key", [
    ("Australia", "Australian", 11234), ("chINa", "Chinese", 11245),
    ("Japan", "Japanese", 11253), ("Miami", "Miami", 11280),
    ("São Paulo Grand Prix", "São Paulo", 11412), ("Las Vegas GP", "Las Vegas", 11420),
    ("United States Grand Prix", "United States", 11396),
])
def test_exact_calendar_lookup(api, race, full, key):
    assert resolve_race(2026, race) == (full + " Grand Prix", key)
    assert not api.calls


@pytest.mark.parametrize("year,race", [
    (2025, "Miami"), (2026.0, "Japan"), (2026, "Aus"), (2026, "Japan/Sprint"),
    (2026, "../Miami"), (2026, "Miami?session=Race"), (2026, "Miami#"),
    (2026, "Miami Sprint"), (2026, "https://example.org"), (2026, None),
])
def test_bad_selector_never_makes_a_request(api, year, race):
    with pytest.raises(ValueError):
        load_timing(year, race)
    assert not api.calls


@pytest.mark.parametrize("year,race,kind,key", [
    (2026, "Japan", "Sprint", 11253), (2026, "Miami", "Race", 11253),
    (2025, "Japan", "Race", 11253), (2026, "Japan", "Race", 999),
    (2026, "Custom", "Race", 11253), (2026, "Japan", "Race", 11253.0),
])
def test_inconsistent_local_identity(api, year, race, kind, key):
    with pytest.raises(ValueError, match="key"):
        validate_identity(year, race, kind, key)
    assert not api.calls


def test_custom_local_sessions_and_known_races(api):
    validate_identity(2026, "Japan", "R", 11253)
    validate_identity(2026, "Japan", "Race", None)
    validate_identity(2026, "Japan", "Sprint", 999)
    validate_identity(2026, "Custom", "Race", 999)
    validate_identity(2025, "Japan", "Race", 999)
    assert not api.calls


def test_driver_numbers_are_lookup_aliases_only(api, documents):
    documents[1]["dNum"] = ["12", "12", "3", "4", "5"]
    serve(api, documents)
    race = load_timing(2026, "Miami")
    crossing = ORIGIN + timedelta(seconds=80)
    assert race.lap_at("12", crossing) == 2
    assert race.lap_at("3", crossing) == 1
    assert race.lap_at("99", crossing) is None
    assert set(race.finish_times) == {"AAA", "BBB"}


@pytest.mark.parametrize("numbers", [
    ["1", "1", "1", "4", "5"], ["1", "2", "3", "4", "5"],
    ["1", "1", True, "4", "5"], ["1", "1"],
])
def test_inconsistent_driver_numbers(api, documents, numbers):
    documents[1]["dNum"] = numbers
    serve(api, documents)
    with pytest.raises(F1RadioError):
        load_timing(2026, "Miami")


def test_driver_boundaries_clock_and_events(api, documents):
    serve(api, documents)
    race = load_timing(2026, "Miami")
    assert (race.year, race.race, race.session_key) == (2026, "Miami Grand Prix", 11280)
    assert race.origin == ORIGIN
    assert race.utc_offset == timedelta(hours=-4)
    assert race.end == ORIGIN + timedelta(seconds=165)
    assert race.finish_times == {"AAA": ORIGIN + timedelta(seconds=160), "BBB": race.end}
    assert race.lap_at("AAA", ORIGIN - timedelta(microseconds=1)) is None
    assert race.lap_at("AAA", ORIGIN) == 1
    crossing = ORIGIN + timedelta(seconds=80)
    assert race.lap_at("aaa", crossing.astimezone(timezone(race.utc_offset))) == 2
    assert race.lap_at("BBB", crossing) == 1
    assert race.lap_at("AAA", race.finish_times["AAA"]) == 2
    assert race.lap_at("AAA", race.end) is None
    assert race.lap_at("BBB", race.end) == 1
    for code in ("CCC", "DDD", "UNK"):
        assert race.lap_at(code, crossing) is None
    with pytest.raises(ValueError, match="timezone"):
        race.lap_at("AAA", ORIGIN.replace(tzinfo=None))
    assert isinstance(race.events, tuple)
    assert race.events[0].lap is None
    assert race.events[1].message == "CHEQUERED FLAG"
    assert race.events[1].lap == 2
    assert race.events[1].date == ORIGIN + timedelta(seconds=159.875)


def test_flag_message_can_lag_the_actual_finish(api, documents):
    documents[2]["time"][1] = "2026-05-03T17:03:59.000000000"
    serve(api, documents)
    race = load_timing(2026, "Miami")
    assert race.finish_times == {"AAA": ORIGIN + timedelta(seconds=160), "BBB": race.end}
    assert race.end < race.events[-1].date


def test_missing_first_lap_duration_keeps_origin_and_leaves_gap(api, documents):
    documents[1]["time"] = ["None", 80, "None", "None", "None"]
    serve(api, documents)
    race = load_timing(2026, "Miami")
    assert race.lap_at("AAA", ORIGIN) is None
    assert race.lap_at("AAA", ORIGIN + timedelta(seconds=80)) == 2
    assert race.finish_times == {"AAA": ORIGIN + timedelta(seconds=160)}


def test_anonymous_requests_and_offline_cache(api, documents, monkeypatch, tmp_path):
    credentials = tmp_path.parent / (tmp_path.name + ".netrc")
    credentials.write_text("machine raw.githubusercontent.com login test password test\n")
    monkeypatch.setenv("NETRC", str(credentials))
    with pytest.raises(F1RadioError, match="offline"):
        load_timing(2026, "Miami", offline=True)
    with pytest.raises(ValueError, match="offline"):
        load_timing(2026, "Miami", offline=True, force=True)
    assert not api.calls and not list(tmp_path.iterdir())
    serve(api, documents)
    online = load_timing(2026, "Miami")
    assert online == load_timing(2026, "Miami Grand Prix", offline=True)
    assert online == load_timing(2026, "Miami")
    assert [c.request.url for c in api.calls] == [BASE + f + ".json" for f in FILES]
    for call in api.calls:
        assert "Authorization" not in call.request.headers
        assert "Cookie" not in call.request.headers
    assert f1radio.clear_cache(2026, "Miami Grand Prix", "Race") == 1
    with pytest.raises(F1RadioError, match="offline"):
        load_timing(2026, "Miami", offline=True)


@pytest.mark.parametrize("key,value", [
    ("Key", 11245), ("Key", 11280.0), ("Name", "Sprint"), ("Type", "Practice"),
    ("Meeting", {"Name": "Japanese Grand Prix"}), ("StartDate", "2025-05-03T13:00:00"),
    ("GmtOffset", "-04:63:00"), ("GmtOffset", "04:00:00"),
])
def test_mismatched_session_stops_immediately(api, documents, key, value):
    documents[0]["session_info"][key] = value
    serve(api, documents[:1])
    with pytest.raises(F1RadioError):
        load_timing(2026, "Miami")
    assert len(api.calls) == 1


@pytest.mark.parametrize("index,key,position,value", [
    (1, "lap", 1, 1), (1, "ff1G", 1, 0), (1, "sesT", 0, 150),
    (1, "time", 1, float("inf")), (1, "lSD", 0, "2026-03-08T04:03:26.366000000"),
    (1, "drv", 0, "../"), (1, "sesT", 2, 401), (1, "sesT", 0, 59),
    (2, "time", 1, "2026-03-08T05:26:33.000000000"), (2, "lap", 1, True),
    (2, "time", 1, "2026-05-03T17:04:12.000000000"),
    (2, "lap", 1, 7), (2, "msg", 1, "NO FLAG"), (2, "msg", 0, "CHEQUERED FLAG"),
    (2, "msg", 0, "\x1b[2J"),
])
def test_inconsistent_data_is_never_cached(api, documents, index, key, position, value):
    documents[index][key][position] = value
    serve(api, documents)
    with pytest.raises(F1RadioError):
        load_timing(2026, "Miami")
    with pytest.raises(F1RadioError, match="offline"):
        load_timing(2026, "Miami", offline=True)


def test_bad_refresh_and_manually_changed_cache(api, documents, tmp_path):
    serve(api, documents)
    initial = load_timing(2026, "Miami")
    documents[1]["time"].pop()
    serve(api, documents)
    with pytest.raises(F1RadioError, match="columns"):
        load_timing(2026, "Miami", force=True)
    assert load_timing(2026, "Miami", offline=True) == initial
    path, = tmp_path.rglob("timing.json")
    data = json.loads(path.read_text())
    data[0]["session_info"]["Name"] = "Sprint"
    path.write_text(json.dumps(data))
    with pytest.raises(F1RadioError, match="identity"):
        load_timing(2026, "Miami", offline=True)
    assert len(api.calls) == 6


@pytest.mark.parametrize("status", [302, 401, 403, 404, 429, 500])
def test_no_redirect_or_retry(api, status):
    api.get(BASE + "session_info.json", status=status, headers={"Location": "https://example.org"})
    with pytest.raises(F1RadioError, match=str(status)):
        load_timing(2026, "Miami")
    assert len(api.calls) == 1


@pytest.mark.parametrize("body", ["{", "x" * 20, requests.Timeout()])
def test_unreadable_or_oversize(api, monkeypatch, body):
    monkeypatch.setattr(timing, "_MAX_BYTES", 10)
    api.get(BASE + "session_info.json", body=body)
    with pytest.raises(F1RadioError):
        load_timing(2026, "Miami")
    assert len(api.calls) == 1
