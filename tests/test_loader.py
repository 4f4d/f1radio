"""End-to-end tests use synthetic OpenF1-shaped messages and no live traffic."""

from pathlib import Path
from unittest.mock import patch

import pytest
import f1radio
from f1radio import cache
from f1radio.cli import main
from f1radio.client import OpenF1Client


@pytest.fixture
def provider(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    data = {
        "meetings": [{"meeting_key": 22, "meeting_name": "Canadian Grand Prix",
                      "country_name": "Canada", "year": 2024}],
        "sessions": [
            {"session_key": n, "meeting_key": 22, "session_type": "Race",
             "session_name": name, "date_start": "2024-01-01T15:00:00Z", "year": 2024}
            for n, name in [(1, "Sprint"), (2, "Race")]
        ],
        "team_radio": [
            {"session_key": 2, "driver_number": 1, "date": f"2024-01-01T14:59:59.{i}Z",
             "recording_url": f"https://livetiming.formula1.com/static/s/TeamRadio/clip{i}.mp3"}
            for i in [1, 2]
        ],
        "drivers": [{"driver_number": 1, "name_acronym": "ABC", "session_key": 2}],
    }
    calls = []

    def get(self, endpoint, params=None):
        calls.append(endpoint)
        result = data.get(endpoint, [])
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(OpenF1Client, "_get", get)
    monkeypatch.setattr(OpenF1Client, "download_file", lambda *args: pytest.fail("unexpected audio"))
    return data, calls


def load(**kwargs):
    return f1radio.load(2024, "Canada", "R", verbose=False, audio=False, **kwargs)


def test_session_reload_is_offline_and_keyed(provider):
    _, calls = provider
    result = load()
    assert result.session_key == 2
    assert result.clips[0].driver == "ABC"
    assert result.clips[0].local_path is None
    calls.clear()
    assert load().session_key == load(offline=True).session_key == 2
    assert calls == []
    assert f1radio.clear_cache(2024, "Canadian Grand Prix", "Race") == 1
    with pytest.raises(f1radio.CacheError):
        load(offline=True)
    assert not calls


def test_two_prestart_clips_have_distinct_files(provider):
    def download(self, url, dest):
        Path(dest).write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 2)
        return True

    with patch.object(OpenF1Client, "download_file", download):
        clips = f1radio.load(2024, "Canada", verbose=False).clips
        assert clips[0].time == clips[1].time == "00:00:00"
        assert clips[0].local_path != clips[1].local_path
        assert all(Path(c.local_path).is_file() for c in clips)


def test_failed_refresh_keeps_cache(provider):
    data, calls = provider
    load()
    data["team_radio"] = f1radio.APIError(503, "Unavailable")
    with pytest.raises(f1radio.APIError):
        load(force_refresh=True)
    calls.clear()
    assert len(load(offline=True)) == 2
    assert not calls


def test_no_radio_avoids_context(provider):
    data, calls = provider
    data["team_radio"] = []
    assert not load().clips
    assert calls == ["meetings", "sessions", "team_radio"]


def test_no_paid_window(provider):
    data, calls = provider
    data["sessions"][1]["date_end"] = "2099-01-01T00:00:00Z"
    with pytest.raises(ValueError, match="Historical"):
        load()
    assert "team_radio" not in calls


def test_throttle_stops_all_remaining_requests(provider):
    data, calls = provider
    data["position"] = f1radio.APIError(429)
    with pytest.raises(f1radio.APIError):
        load()
    assert calls[-1] == "position"


def test_info_uses_metadata_only(provider, capsys):
    _, calls = provider
    main(["info", "2024", "Canada"])
    assert "ABC" in capsys.readouterr().out
    assert calls == ["meetings", "sessions", "team_radio", "drivers"]
    with pytest.raises(f1radio.CacheError, match="position"):
        load(offline=True)


def test_version_is_consistent(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    assert f1radio.__version__ in capsys.readouterr().out
    with OpenF1Client() as client:
        assert f1radio.__version__ in client._session.headers["User-Agent"]


def test_late_failure_during_refresh_keeps_previous_index_and_driver_list(provider):
    data, calls = provider
    old_clips = load().clips
    data["team_radio"] = [dict(data["team_radio"][0], driver_number=99)]
    data["drivers"] = f1radio.APIError(429)
    with pytest.raises(f1radio.APIError):
        load(force_refresh=True)
    calls.clear()
    assert load(offline=True).clips == old_clips
    assert not calls


def test_cleanup_is_best_effort(provider, caplog):
    with patch.object(cache.CacheManager, "cleanup_stale", side_effect=PermissionError("read only")):
        assert len(load()) == 2
    assert "Could not clean" in caplog.text
