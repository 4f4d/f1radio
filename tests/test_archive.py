# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Synthetic F1Archive responses. No live requests or recordings."""

from datetime import datetime, timezone

import pytest
import requests
import responses

from f1radio import archive
from f1radio.archive import ArchiveClient, ArchiveError, resolve_archive
from f1radio.exceptions import APIError, SessionNotFoundError

BASE = "https://f1archive.org/api/v1"
SEASON = BASE + "/seasons/2021"
RADIO = BASE + "/sessions/2021/canadian/race/radio"
START = "2021-06-06T12:00:00.000Z"
META = {
    "year": 2021, "race": "Canadian Grand Prix", "event_slug": "canadian",
    "session_slug": "race", "archive_key": "2021-canadian-race",
    "date_start": START, "session_type": "Race",
}
RECORD = {
    "id": 12, "driver": "44", "utc": "2021-06-06T12:01:02.450Z",
    "source_url": "https://livetiming.formula1.com/static/2021/Montréal/Race/TeamRadio/TEST.mp3",
    "audio_url": "/media/radio/2021/canadian/race/12.mp3",
    "abbreviation": "TST", "full_name": "Test Driver", "team_name": "Team",
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(archive._limiter, "wait", lambda: None)
    with responses.RequestsMock() as mock, ArchiveClient() as api:
        yield api, mock


def session(slug="race", **updates):
    return {"slug": slug, "start_utc": START, "status": "archived", **updates}


def test_archive_only_exact_lookup(client):
    api, mock = client
    event = {
        "slug": "canadian", "name": "Canadian Grand Prix", "country": "Canada",
        "location": "Montréal", "circuit": "Gilles Villeneuve",
        "sessions": [
            session("practice-1"), session("sprint-qualifying"), session("sprint"),
            session(has_radio=False), session(status="upcoming"), session(status="live"),
            session(start_utc="2999-01-01T00:00:00Z"), session(kind="testing"),
        ],
    }
    mock.get(SEASON, json={"year": 2021, "events": [dict(event, is_testing=True), event]})
    metas = api.season(2021)
    assert [m["session_type"] for m in metas] == [
        "Practice 1", "Sprint Qualifying", "Sprint", "Race",
    ]
    for alias in ("Canada", "Canadian", "Canadian Grand Prix", "Montreal", "Gilles Villeneuve"):
        race = resolve_archive(metas, alias, "R")
        assert race["archive_key"] == "2021-canadian-race"
        assert race["date_start"] == "2021-06-06T12:00:00+00:00"
    assert resolve_archive(metas, "Canada", "Sprint")["session_slug"] == "sprint"
    assert resolve_archive(metas, "Canada", "SS")["session_slug"] == "sprint-qualifying"
    for query, kind in [("Canada", "FP2"), ("Can", "Race"), ("Canada", "Q")]:
        with pytest.raises(SessionNotFoundError, match="F1Archive"):
            resolve_archive(metas, query, kind)
    other = dict(META, race="Quebec Grand Prix", event_slug="quebec", aliases=["Canada"])
    with pytest.raises(ValueError, match="Ambiguous"):
        resolve_archive(metas + [other], "Canada", "S")
    with pytest.raises(ValueError, match="Ambiguous"):
        resolve_archive(metas + [META], "Canadian Grand Prix", "R")


@pytest.mark.parametrize("year", [2017, datetime.now(timezone.utc).year + 1, "2021", True])
def test_no_request_for_invalid_year(client, year):
    api, mock = client
    with pytest.raises(ValueError, match="2018"):
        api.season(year)
    assert not mock.calls


@pytest.mark.parametrize("change", [
    {"event_slug": "../other"}, {"session_slug": "race?live=1"},
    {"archive_key": "2021-canadian-sprint"}, {"session_type": "Sprint"},
    {"date_start": "2999-01-01T00:00:00Z"}, {"date_start": None},
])
def test_validate_cached_meta_before_request(client, change):
    api, mock = client
    with pytest.raises(ArchiveError):
        api.radio(dict(META, **change))
    assert not mock.calls


def test_radio_preserves_identifiers_ties_and_empty_result(client):
    api, mock = client
    second = dict(RECORD, id=13, audio_url=None, abbreviation=None, full_name=None,
                  team_name=None, source_url=RECORD["source_url"].replace("TEST", "OTHER"))
    mock.get(RADIO, json=[RECORD, second])
    mock.get(RADIO, json=[])
    first, other = api.radio(META)
    assert first == {
        "archive_id": 12, "driver_number": 44, "date": "2021-06-06T12:01:02.450000+00:00",
        "recording_url": RECORD["source_url"], "mirror_url": "https://f1archive.org" + RECORD["audio_url"],
        "name_acronym": "TST", "full_name": "Test Driver", "team_name": "Team",
    }
    assert other["mirror_url"] is None
    assert other["name_acronym"] == "44"
    assert other["recording_url"] == second["source_url"]
    assert api.radio(META) == []
    assert len(mock.calls) == 2


@pytest.mark.parametrize("url", [
    "//other.invalid" + RECORD["audio_url"], RECORD["audio_url"] + "?token=1",
    RECORD["audio_url"].replace("12.", "13."), RECORD["audio_url"].replace("race", "sprint"),
    RECORD["audio_url"].replace("canadian", "other"), RECORD["audio_url"].replace("2021", "2020"),
])
def test_untrusted_mirror_is_omitted(client, url):
    api, mock = client
    mock.get(RADIO, json=[dict(RECORD, audio_url=url)])
    assert api.radio(META)[0]["mirror_url"] is None


@pytest.mark.parametrize("data", [
    {}, [None], [dict(RECORD, utc="2021-01-01")], [dict(RECORD, id=True)],
    [dict(RECORD, driver="1.5")], [dict(RECORD, source_url="https://example.org/bad.mp3")],
    [dict(RECORD, source_url=RECORD["source_url"].replace("Race/", "../"))],
])
def test_malformed_radio_is_not_empty(client, data):
    api, mock = client
    mock.get(RADIO, json=data)
    with pytest.raises(ArchiveError):
        api.radio(META)


@pytest.mark.parametrize("status", [301, 401, 403, 404, 429, 500])
def test_single_anonymous_request_on_failure(client, status):
    api, mock = client
    api._session.cookies.set("login", "secret")
    mock.get(SEASON, status=status, headers={"Location": "https://other.invalid/"})
    with pytest.raises(APIError, match=f"F1Archive API error .*{status}") as caught:
        api.season(2021)
    assert caught.value.status_code == status
    assert len(mock.calls) == 1
    assert not api._session.trust_env
    assert "Authorization" not in mock.calls[0].request.headers
    assert "Cookie" not in mock.calls[0].request.headers


def test_bounded_json_and_provider_errors(client, monkeypatch):
    api, mock = client
    mock.get(SEASON, body=requests.Timeout())
    mock.get(SEASON, body="{")
    mock.get(SEASON, json={"year": 2022, "events": []})
    mock.get(SEASON, json={"year": 2021, "events": [{"name": "Test", "slug": "x",
                                                      "sessions": [session(event="other")]}]})
    mock.get(SEASON, body=" " * 100)
    for error in ["408", "Invalid JSON", "Invalid season", "does not match"]:
        with pytest.raises(ArchiveError, match=error):
            api.season(2021)
    monkeypatch.setattr(archive, "_MAX_BYTES", 64)
    with pytest.raises(ArchiveError, match="too large"):
        api.season(2021)


def test_single_practice_and_other_formats_do_not_hide_the_race_calendar(client):
    api, mock = client
    event = dict(name="Example Grand Prix", slug="example",
                 sessions=[session("practice"), session("track-test"), session("race")])
    mock.get(SEASON, json={"year": 2021, "events": [event]})
    mock.get(BASE + "/sessions/2021/example/practice/radio", json=[])
    season = api.season(2021)
    practice = resolve_archive(season, "example", "FP1")
    assert practice["session_slug"] == "practice"
    assert api.radio(practice) == []
    assert resolve_archive(season, "example", "R")["session_slug"] == "race"
