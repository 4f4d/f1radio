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


def test_coverage_and_key_lookup_reuse_index(provider):
    _, calls = provider
    result = f1radio.coverage(2024)
    assert [(x["session_key"], x["clips"]) for x in result] == [(2, 2)]
    assert calls == ["meetings", "sessions", "team_radio"]
    calls.clear()
    assert f1radio.coverage(2024, offline=True) == result
    with pytest.raises(f1radio.CacheError, match="drivers"):
        f1radio.load_by_key(2, enrich=False, offline=True)
    assert calls == []
    session = f1radio.load_by_key(2, enrich=False)
    assert calls == ["drivers"]
    assert f1radio.load_by_key(2, enrich=False, offline=True).clips == session.clips
    assert calls == ["drivers"]


def test_exact_key_rejects_bad_selection(provider):
    _, calls = provider
    for invalid in (0, -1, False, "2"):
        with pytest.raises(ValueError):
            f1radio.load_by_key(invalid)
    with pytest.raises(f1radio.CacheError):
        f1radio.load_by_key(99, offline=True)
    with pytest.raises(ValueError):
        f1radio.load_by_key(2, offline=True, force_refresh=True)
    assert not calls
    with pytest.raises(ValueError, match="active"):
        f1radio.load_by_key(99)
    assert calls == ["sessions"]


def test_coverage_distinguishes_missing_error_and_future(provider):
    data, calls = provider
    data["team_radio"] = f1radio.APIError(503)
    assert f1radio.coverage(2024)[0]["clips"] is None
    data["team_radio"] = f1radio.APIError(429)
    with pytest.raises(f1radio.APIError):
        f1radio.coverage(2024)
    data["team_radio"] = []
    assert f1radio.coverage(2024)[0]["clips"] == 0
    data["sessions"][1]["date_end"] = "2099-01-01T00:00:00Z"
    calls.clear()
    assert f1radio.coverage(2024)[0]["status"] == "not historical"
    assert calls == ["meetings", "sessions"]


def test_lazy_download_only_one_recording(provider):
    def download(self, url, dest):
        Path(dest).write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 2)
        return True

    session = f1radio.load_by_key(2)
    assert session.summary()["local_audio"] == 0
    with patch.object(OpenF1Client, "download_file", autospec=True, side_effect=download) as fetch:
        clip = session.clips[0]
        target = clip.download()
        assert target == clip.local_path == clip.download()
        assert fetch.call_count == 1
        assert session.summary()["local_audio"] == 1
    offline = f1radio.load_by_key(2, offline=True)
    assert offline.clips[0].download() == target
    with pytest.raises(f1radio.CacheError):
        offline.clips[1].download()
    f1radio.clear_cache()
    with pytest.raises(f1radio.CacheError, match="Reload"):
        session.clips[1].download()


def test_select_and_export(provider, tmp_path):
    import json
    session = f1radio.load_by_key(2)
    first, second = session.clips
    first.context.pit_stops = ["ABC stopped"]
    second.context.events = ["YELLOW FLAG"]
    second.context.overtakes = ["ABC passed DEF"]
    first.local_path = "/private/clip.mp3"
    selection = session.select(event="pit", driver=1)
    assert session.select(event="yellow").clips == session.select(event="overtake").clips == [second]
    assert selection.clips == [first] and len(session) == 2
    assert session.summary()["near_pit"] == 1
    selection.export_json(tmp_path / "test.json", portable=True)
    row = json.loads((tmp_path / "test.json").read_text())["clips"][0]
    assert "local_path" not in row and "_download_target" not in row
    selection.export_csv(tmp_path / "test.csv", portable=True)
    assert "local_path" not in (tmp_path / "test.csv").read_text()


def test_catalog_cli(provider, tmp_path, capsys):
    import json
    _, calls = provider
    main(["coverage", "2024", "--json"])
    assert json.loads(capsys.readouterr().out)[0]["clips"] == 2
    main(["info", "--session-key", "2"])
    assert "ABC" in capsys.readouterr().out
    calls.clear()
    dest = tmp_path / "test.json"
    main(["export", "--session-key", "2", "--offline", "--basic",
          "--driver", "1", "--output", str(dest)])
    assert len(json.loads(dest.read_text())["clips"]) == 2
    assert not calls
    for selection in (["info"], ["info", "2024", "Canada", "--session-key", "2"],
                      ["export", "2024", "Canada", "-o", str(dest), "--basic", "--lap", "1"]):
        with pytest.raises(SystemExit) as error:
            main(selection)
        assert error.value.code == 2


@pytest.mark.parametrize("corrupt", ["{", "null", "[1]", '{"message":"busy"}'])
def test_partial_cache_recovers_only_missing_component(provider, corrupt):
    data, calls = provider
    expected = load()
    folder = cache.CacheManager(session_key=2).get_cache_path(2024, expected.race, "Race")
    drivers = folder / "context" / "drivers.json"
    index = folder / "context" / "team_radio.json"
    original = index.read_bytes()
    drivers.write_text(corrupt, encoding="utf-8")
    calls.clear()
    with pytest.raises(f1radio.CacheError, match="drivers"):
        load(offline=True)
    assert not calls

    saved = data["drivers"]
    data["drivers"] = f1radio.APIError(429)
    with pytest.raises(f1radio.APIError):
        load()
    assert calls == ["drivers"] and index.read_bytes() == original

    data["drivers"] = saved
    assert load().clips == expected.clips
    assert load(offline=True).clips == expected.clips
    assert calls == ["drivers", "drivers"]


@pytest.fixture
def with_events(provider):
    data, calls = provider
    data["team_radio"] = data["team_radio"][:1]
    data["laps"] = [dict(driver_number=1, lap_number=9, date_start="2024-01-01T14:59:00Z",
                         lap_duration=90)]
    data["position"] = [dict(driver_number=1, position=2, date="2024-01-01T14:59:00Z")]
    data["pit"] = [dict(driver_number=1, date="2024-01-01T15:00:00Z")]
    data["race_control"] = [dict(message="VSC DEPLOYED", date="2024-01-01T14:59:59Z"),
                            dict(message="GREEN FLAG", date="2024-01-01T15:00:01Z")]
    data["overtakes"] = [dict(overtaking_driver_number=1, overtaken_driver_number=2,
                              date="2024-01-01T15:00:00Z")]
    return data, calls


def test_spoiler_free_highlights_include_only_past_context(with_events):
    session = load()
    hit, = session.select(driver="ABC", lap=9).highlights(spoiler_free=True)
    assert isinstance(hit, f1radio.Highlight)
    assert hit.clip.context.position == 2
    assert [e.offset_seconds for e in hit.events] == [-0.1]
    assert hit.clip.context.events == ["VSC DEPLOYED"]
    assert hit.clip.context.pit_stops == hit.clip.context.overtakes == []
    assert session.clips[0].context.pit_stops and session.clips[0].context.overtakes
    assert load(offline=True, spoiler_free=True).highlights() == [hit]
    with pytest.raises(ValueError, match="enrich=True"):
        load(enrich=False).highlights()


def test_highlights_cli_offline_and_filters(with_events, capsys):
    import json
    _, calls = with_events
    main(["highlights", "2024", "Canada", "--driver", "abc", "--lap", "9",
          "--event", "pit", "--event", "safety-car", "--json"])
    output = capsys.readouterr().out
    assert "recording_url" not in output and "local_path" not in output
    hit, = json.loads(output)
    assert (hit["lap"], hit["position"], hit["driver"]) == (9, 2, "ABC")
    assert [(e["kind"], e["offset_seconds"]) for e in hit["events"]] == [
        ("safety_car", -0.1), ("pit_stop", 0.9)]
    calls.clear()
    args = ["highlights", "--session-key", "2", "--driver", "1", "--offline", "--event", "pit_stop"]
    main(args + ["--window", "0.9"])
    output = capsys.readouterr().out
    assert "P2" in output and "+0.900s" in output and "Pit stop" in output
    main(args + ["--spoiler-free"])
    assert "No matching highlights" in capsys.readouterr().out
    main(args + ["--window", "0.89", "--json"])
    assert json.loads(capsys.readouterr().out) == []
    assert not calls


def test_highlight_text_is_terminal_safe(with_events, capsys):
    data, _ = with_events
    data["position"][0]["position"] = "2\nextra"
    data["race_control"][0]["message"] = "VSC DEPLOYED\x1b[2J"
    main(["highlights", "2024", "Canada"])
    output = capsys.readouterr().out
    assert "P2 extra" in output and "\x1b" not in output


def test_moments_only_needs_index_and_drivers(provider, capsys):
    import json
    data, calls = provider
    data["team_radio"][1]["driver_number"] = 2
    main(["moments", "--session-key", "2", "--driver", "ABC", "--window", "0.1", "--json"])
    group, = json.loads(capsys.readouterr().out)
    assert group["drivers"] == ["ABC", "2"]
    assert calls == ["sessions", "meetings", "team_radio", "drivers"]
    calls.clear()
    session = f1radio.load_by_key(2, enrich=False, offline=True)
    assert session.moments() == []
    assert isinstance(session.moments(0.1)[0], f1radio.RadioMoment)
    assert not calls


@pytest.mark.parametrize("args", [
    ["highlights", "--session-key", "2", "--event", "unknown"],
    ["highlights", "--session-key", "2", "--window", "nan"],
    ["highlights", "--session-key", "2", "--lap", "-1"],
    ["moments", "--session-key", "2", "--file", "local.json"],
    ["moments", "2024", "Canada", "--file", "local.json"],
    ["moments", "--session-key", "0"],
    ["moments", "2024", "Canada", "--window", "3601"],
])
def test_invalid_analysis_options_fail_before_fetch(provider, args):
    _, calls = provider
    with pytest.raises(SystemExit) as stop:
        main(args)
    assert stop.value.code == 2 and not calls
