# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Synthetic calendars, recordings and decoder results. No external services."""

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator

from f1radio import APIError, cache, json_schema
from f1radio.archive import ArchiveClient, ArchiveError
from f1radio.availability import _audio_limiter, availability
from f1radio.cli import main
from f1radio.client import OpenF1Client

_START = "2024-01-01T12:00:00Z"
_ROOT = "https://livetiming.formula1.com/static/2024/Test/Race/TeamRadio/"
_RADIO = "sessions/2024/canadian/race/radio"
_FRAMES = (bytes.fromhex("fffb9000") + bytes(413)) * 2


@pytest.fixture
def indexes(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr(_audio_limiter, "wait", Mock())
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected decoder"))
    monkeypatch.setattr("requests.Session.get", lambda *a, **kw: pytest.fail("unexpected download"))
    event = dict(name="Canadian Grand Prix", slug="canadian", country="Canada",
                 sessions=[dict(slug="race", status="archived", start_utc=_START)])
    feeds = {
        "meetings": [dict(meeting_key=1, meeting_name=event["name"], country_name="Canada")],
        "sessions": [dict(meeting_key=1, session_name="Race", session_key=2, year=2024,
                          date_start=_START)],
        "team_radio": [dict(session_key=2, driver_number=7, date=_START,
                            recording_url=_ROOT + name) for name in ("both.mp3", "primary.mp3")],
        "seasons/2024": dict(year=2024, events=[event]),
        _RADIO: [dict(id=i, utc=_START, driver="7", source_url=_ROOT + name,
                      audio_url=f"/media/radio/2024/canadian/race/{i}.mp3")
                 for i, name in enumerate(("both.mp3", "archive.mp3"), 1)],
    }
    calls = []

    def get(self, endpoint, params=None):
        calls.append(endpoint)
        data = feeds[endpoint]
        if isinstance(data, Exception):
            raise data
        return data

    monkeypatch.setattr(OpenF1Client, "_get", get)
    monkeypatch.setattr(ArchiveClient, "_get", get)
    return feeds, calls


def test_index_only_single_pass_and_cached_cli(indexes, capsys, tmp_path):
    data, calls = indexes
    data["team_radio"].append(data["team_radio"][0])  # duplicate listing
    result = availability(2024, "Canada")
    assert result["kind"] == "availability" and result["schema_version"] == 1
    assert result["date_start"] == "2024-01-01T12:00:00+00:00"
    assert datetime.fromisoformat(result["checked_at"]).tzinfo is not None
    assert result["listed"] == 3 and result["shared"] == 1
    assert result["providers"]["openf1"]["listed"] == 3
    assert result["providers"]["f1archive"]["listed"] == 2
    assert all(p["unique"] == 1 for p in result["providers"].values())
    assert result["audio"]["status"] == "skipped" and not result["audio"]["sample"]
    assert sorted(calls) == sorted(data)
    calls.clear()
    main(["availability", "2024", "Canada", "--offline", "--json"])
    raw = capsys.readouterr().out
    assert json.loads(raw)["listed"] == 3 and not calls
    assert str(tmp_path) not in raw and "https:" not in raw
    main(["availability", "2024", "Canada", "R", "--offline"])
    text = capsys.readouterr().out
    assert "1 shared" in text and "1 unique" in text and "Audio skipped" in text


@pytest.mark.parametrize("limit", [-1, 11, 1.5, True, "3"])
def test_reject_invalid_sample_before_loading(indexes, limit):
    with pytest.raises(ValueError, match="check_audio"):
        availability(2024, "Canada", check_audio=limit)
    assert not indexes[1]


def _fetch(url, path, *, mirror=None):
    Path(path).write_bytes(_FRAMES)
    return True


def test_one_shared_download_then_cached_and_missing_offline(indexes, monkeypatch, tmp_path):
    download = Mock(side_effect=_fetch)
    monkeypatch.setattr(OpenF1Client, "download_file", download)
    result = availability(2024, "Canada", check_audio=1)
    Draft202012Validator(json_schema("availability")).validate(result)
    audio = result["audio"]
    assert download.call_count == audio["download_attempts"] == audio["checked"] == 1
    assert audio["cached"] == audio["decoded"] == 0 and audio["valid"] == 1
    row, = audio["sample"]
    assert row["sources"] == ["openf1", "f1archive"] and row["clip_id"]
    assert row["decode"] == "no decoder"
    assert all(p["audio"]["valid"] == 1 for p in result["providers"].values())
    assert "https:" not in json.dumps(result) and str(tmp_path) not in json.dumps(result)
    indexes[1].clear()
    offline = availability(2024, "Canada", check_audio=10, offline=True)["audio"]
    assert offline["checked"] == 3 and offline["download_attempts"] == 0
    assert offline["cached"] == offline["valid"] == 1
    assert [r["status"] for r in offline["sample"]] == ["cached", "not cached", "not cached"]
    assert len({r["clip_id"] for r in offline["sample"]}) == 3
    assert offline["sample"][0]["clip_id"] == row["clip_id"]
    assert availability(2024, "Canada", check_audio=1)["audio"]["cached"] == 1
    assert not indexes[1] and download.call_count == _audio_limiter.wait.call_count == 1
    next(tmp_path.rglob("*.mp3")).write_bytes(b"truncated")
    invalid = availability(2024, "Canada", check_audio=1, offline=True)["audio"]
    assert invalid["valid"] == 0 and invalid["sample"][0]["status"] == "invalid"


@pytest.mark.parametrize("outcome,expected", [(0, "decoded"), (1, "failed"),
                                              (subprocess.TimeoutExpired("ffmpeg", 15), "timeout"),
                                              (OSError("private/path"), "error")])
def test_local_only_decode(indexes, monkeypatch, outcome, expected):
    monkeypatch.setattr(OpenF1Client, "download_file", Mock(side_effect=_fetch))
    monkeypatch.setattr(shutil, "which", lambda name: "/private/ffmpeg")

    def run(cmd, *, stdin, stdout, stderr, timeout):
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "pipe"
        assert cmd[cmd.index("-i") + 1] == "pipe:0" and stdin.read() == _FRAMES
        assert stdout == stderr == subprocess.DEVNULL and 0 < timeout <= 15
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(cmd, outcome)

    monkeypatch.setattr(subprocess, "run", run)
    audio = availability(2024, "Canada", check_audio=1)["audio"]
    assert audio["valid"] == 1 and audio["decoded"] == int(outcome == 0)
    assert audio["sample"][0]["decode"] == expected
    assert "private" not in json.dumps(audio)


@pytest.mark.parametrize("code", [401, 403, 429])
def test_media_denial_stops_before_mirror_and_next_clip(indexes, monkeypatch, code):
    get = Mock(return_value=Mock(status_code=code))
    monkeypatch.setattr("requests.Session.get", get)
    audio = availability(2024, "Canada", check_audio=3)["audio"]
    assert get.call_count == audio["download_attempts"] == audio["checked"] == 1
    assert audio["status"] == ("throttled" if code == 429 else "access denied")
    assert audio["sample"][0]["http_status"] == code and audio["valid"] == 0


@pytest.mark.parametrize("code", [403, 429])
def test_metadata_denial_does_not_probe_audio_or_other_index(indexes, code):
    data, calls = indexes
    data[_RADIO] = ArchiveError(code, "https://private")
    result = availability(2024, "Canada", check_audio=3)
    assert result["status"] == ("throttled" if code == 429 else "access denied")
    assert result["providers"]["f1archive"]["http_status"] == code
    assert result["audio"]["status"] == "skipped" and calls[-1] == _RADIO
    assert "private" not in json.dumps(result)


def test_partial_empty_and_unavailable_are_distinct(indexes):
    data, _ = indexes
    absent = availability(2024, "Canada", offline=True, check_audio=2)
    assert absent["status"] == "not cached" and absent["listed"] is None
    data["team_radio"], data[_RADIO] = APIError(503), ArchiveError(500, "unavailable")
    result = availability(2024, "Canada")
    assert result["status"] == "unavailable" and result["listed"] is None
    assert result["providers"]["openf1"]["http_status"] == 503
    data[_RADIO] = []
    partial = availability(2024, "Canada")
    assert partial["status"] == "partial" and partial["listed"] is None
    assert partial["shared"] is None and partial["providers"]["f1archive"]["unique"] is None
    data["team_radio"] = []
    empty = availability(2024, "Canada", check_audio=1)
    assert empty["status"] == "empty" and empty["listed"] == 0
    assert empty["audio"]["status"] == "skipped"


def test_sample_cap_includes_failed_downloads(indexes, monkeypatch):
    data, _ = indexes
    data["team_radio"] = [dict(data["team_radio"][0], recording_url=_ROOT + f"{i}.mp3")
                          for i in range(15)]
    download = Mock(return_value=False)
    monkeypatch.setattr(OpenF1Client, "download_file", download)
    report = availability(2024, "Canada", check_audio=10)
    assert report["listed"] == 17
    audio = report["audio"]
    assert audio["status"] == "partial" and audio["valid"] == 0
    assert audio["checked"] == audio["download_attempts"] == download.call_count == 10
    assert _audio_limiter.wait.call_count == 10


def test_calendar_stop_hides_error_details(indexes):
    data, calls = indexes
    data["meetings"] = APIError(403, "https://secret")
    report = availability(2024, "Canada", check_audio=1)
    assert calls == ["meetings"]
    assert report["providers"]["openf1"]["status"] == "access denied"
    assert report["providers"]["f1archive"]["status"] == "unknown"
    assert "secret" not in json.dumps(report)


@pytest.mark.parametrize("code", [401, 403, 429])
def test_index_denial_does_not_retry_or_fall_through_to_archive(tmp_path, monkeypatch, code):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    get = Mock(return_value=Mock(status_code=code, text="denied", headers={"Retry-After": "1"}))
    monkeypatch.setattr("requests.Session.get", get)
    report = availability(2024, "Canada", check_audio=1)
    assert get.call_count == 1
    assert report["providers"]["openf1"]["http_status"] == code
    assert report["providers"]["f1archive"]["status"] == "unknown"
    assert report["listed"] is None and not report["audio"]["checked"]
