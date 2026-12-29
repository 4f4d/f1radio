# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Independent radio indexes, provenance and terminal behavior on fictional data."""

import csv
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import f1radio as f
from f1radio import cache
from f1radio.archive import ArchiveClient, ArchiveError
from f1radio.cli import main
from f1radio.client import OpenF1Client

START = "2024-01-01T12:00:00Z"
URL = "https://livetiming.formula1.com/static/2024/Test/Race/TeamRadio/"
RADIO = "sessions/2024/canadian/race/radio"
FRAMES = (bytes.fromhex("fffb9000") + bytes(413)) * 2


@pytest.fixture
def feeds(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr(OpenF1Client, "download_file", lambda *a, **kw: pytest.fail("unexpected MP3"))
    event = dict(name="Canadian Grand Prix", slug="canadian", country="Canada", sessions=[
        dict(slug="sprint", status="archived", start_utc=START),
        dict(slug="race", status="archived", start_utc=START),
    ])
    feeds = {
        "seasons/2024": dict(year=2024, events=[event]),
        RADIO: [
            dict(id=i, utc=START, driver="4", abbreviation="ABC", source_url=URL + name,
                 audio_url=f"/media/radio/2024/canadian/race/{i}.mp3")
            for i, name in enumerate(["one.mp3", "two.mp3"], 1)
        ],
        "meetings": [dict(meeting_key=22, meeting_name=event["name"], country_name="Canada")],
        "sessions": [dict(meeting_key=22, session_name=name, session_key=i, year=2024,
                          date_start=START) for name, i in [("Sprint", 1), ("Race", 2)]],
        "drivers": [dict(driver_number=4, name_acronym="ABC"), dict(driver_number=7, name_acronym="XYZ")],
        "team_radio": [
            dict(driver_number=7, recording_url=URL+"other.mp3", session_key=2, date=START),
            dict(driver_number=4, recording_url=URL+"one.mp3", session_key=2,
                 date="2024-01-01T13:00:00+01:00"),
        ],
        "position": [dict(driver_number=4, date=START, position=3)],
        "pit": [dict(driver_number=4, date=START)],
    }
    calls = []

    def get(self, endpoint, params=None):
        calls.append(endpoint)
        result = feeds.get(endpoint, [])
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(OpenF1Client, "_get", get)
    monkeypatch.setattr(ArchiveClient, "_get", get)
    return feeds, calls


def load(source="merged", **options):
    return f.load(2024, "Canada", source=source, verbose=False, **options)


def test_merge_keeps_tied_recordings_and_does_not_pollute_either_cache(feeds, tmp_path):
    _, calls = feeds
    session = load()
    assert session.session_key == 2 and session.archive_key == "2024-canadian-race"
    assert len(session) == len({c._download_target for c in session.clips}) == 3
    assert [x.sources for x in session.clips] == [("openf1",), ("openf1", "f1archive"), ("f1archive",)]
    assert [x.archive_id for x in session.clips] == [None, 1, 2]
    assert session.clips[-1].context.position == 3
    assert len(session.highlights("pit_stop")) == 2
    assert len(session.moments()[0].clips) == 3
    assert session.source_report["shared"] == 1
    assert not session.source_report["audio_checked"]
    calls.clear()
    assert len(load("openf1", offline=True)) == 2
    assert len(load("f1archive", offline=True)) == 2
    assert len(f.load_by_key(2, source="merged", offline=True)) == 3
    assert len(f.coverage(2024, offline=True)) == 1
    assert f.coverage(2024, offline=True)[0]["clips"] == 2
    assert f.coverage(2024, source="merged", offline=True)[0]["clips"] == 3
    assert not calls
    session.export_csv(tmp_path / "r.csv", portable=True)
    with (tmp_path / "r.csv").open() as stream:
        third = list(csv.DictReader(stream))[2]
    assert third["archive_id"] == "2" and third["sources"] == "f1archive"
    assert "local_path" not in third
    session.export_json(tmp_path / "r.json", portable=True)
    timeline = f.RadioTimeline.from_file(tmp_path / "r.json")
    assert timeline.archive_key == session.archive_key
    assert timeline.clips[1].sources == ("openf1", "f1archive")
    assert len(timeline.clips) == 3 and not timeline.clips[2].recording_url


def test_archive_does_not_request_openf1_and_supports_local_audio(feeds, tmp_path, monkeypatch):
    _, calls = feeds
    result = load("f1archive")
    assert calls == ["seasons/2024", RADIO] and result.session_key is None
    assert result.clips[0].lap is None and result.drivers == ["ABC"]
    with pytest.raises(ValueError, match="race events"):
        result.highlights()

    def fetch(self, url, path, *, mirror):
        assert mirror == "https://f1archive.org/media/radio/2024/canadian/race/1.mp3"
        Path(path).write_bytes(FRAMES)
        return True

    monkeypatch.setattr(OpenF1Client, "download_file", fetch)
    target = result.clips[0].download()
    result.export_json(tmp_path / "r.json")
    assert f.RadioTimeline.from_file(tmp_path / "r.json").clips[0].local_path == target
    assert load("f1archive", offline=True).clips[0].audio_available
    assert f.clear_cache(2024, "Canada", "Race") == 1
    with pytest.raises(f.CacheError):
        result.clips[1].download()


def test_pre_openf1_year_and_archive_sprint(feeds):
    data, calls = feeds
    data["seasons/2021"] = dict(data["seasons/2024"], year=2021)
    path = "sessions/2021/canadian/sprint/radio"
    data[path] = [dict(data[RADIO][0], source_url=URL.replace("2024", "2021")+"sprint.mp3",
                       audio_url=None, utc=START.replace("2024", "2021"))]
    for row in data["seasons/2021"]["events"][0]["sessions"]:
        row["start_utc"] = START.replace("2024", "2021")
    item = f.load(2021, "Canada", "S", source="merged", verbose=False)
    assert item.archive_key == "2021-canadian-sprint" and len(item) == 1
    assert item.source_report["providers"]["openf1"]["status"] == "outside coverage"
    assert calls == ["seasons/2021", path]


def test_shared_alias_does_not_resolve_or_clear_partial_cache(feeds):
    data, _ = feeds
    events = data["seasons/2024"]["events"]
    events.append(dict(events[0], name="Montreal Grand Prix", slug="montreal"))
    f.load(2024, "Canadian Grand Prix", source="f1archive", verbose=False)
    with pytest.raises(ValueError, match="Ambiguous"):
        load("f1archive")
    assert f.clear_cache(2024, "Canada", "Race") == 0
    assert f.clear_cache(2024, "Canadian Grand Prix", "Race") == 1


@pytest.mark.parametrize("change", [dict(driver="7"), dict(utc="2024-01-01T12:01:00Z")])
def test_conflicts_are_visible_and_never_replace_primary(feeds, change):
    data, _ = feeds
    data[RADIO][0].update(change)
    report = f.sources(2024, "Canada")
    assert report["conflicts"][0]["archive_id"] == 1
    assert report["status"] == "partial" and report["shared"] == 0
    with pytest.warns(UserWarning, match="Partial"):
        item = load()
    assert item.clips[1].driver_number == 4 and item.clips[1].sources == ("openf1",)


def test_reject_session_mismatch_before_fetching_radio(feeds):
    data, calls = feeds
    data["seasons/2024"]["events"][0]["sessions"][1]["start_utc"] = "2024-01-02T12:00:00Z"
    with pytest.raises(ValueError, match="disagree"):
        load()
    assert RADIO not in calls and "team_radio" not in calls


@pytest.mark.parametrize("bad", ["team_radio", "meetings", RADIO, "seasons/2024"])
def test_partial_outage_and_empty_vs_unknown(feeds, bad):
    data, _ = feeds
    other = "openf1" if bad in (RADIO, "seasons/2024") else "f1archive"
    failure = "f1archive" if other == "openf1" else "openf1"
    data[bad] = f.APIError(503)
    report = f.sources(2024, "Canada")
    assert report["providers"][failure]["http_status"] == 503
    assert report["providers"][other]["clips"] == 2
    assert report["clips"] == 2 and report["status"] == "partial"
    data["team_radio" if other == "openf1" else RADIO] = []
    report = f.sources(2024, "Canada", force_refresh=True)
    assert report["status"] == "partial" and report["clips"] is None


def test_failed_feeds_keep_both_error_codes(feeds):
    data, _ = feeds
    data["team_radio"], data[RADIO] = f.APIError(500), ArchiveError(503, "Unavailable")
    for report in [f.sources(2024, "Canada"), f.coverage(2024, source="merged")[0]]:
        assert report["status"] == "unavailable" and report["clips"] is None
        assert {p["http_status"] for p in report["providers"].values()} == {500, 503}


@pytest.mark.parametrize("code", [401, 403, 429])
def test_stop_on_denial(feeds, code):
    data, calls = feeds
    data[RADIO] = ArchiveError(code, "denied")
    with pytest.raises(ArchiveError):
        load()
    assert calls[-1] == RADIO and "team_radio" not in calls


def test_context_failure_keeps_union_and_empty_archive_keeps_primary(feeds):
    data, calls = feeds
    assert len(load(enrich=False)) == 3
    calls.clear()
    with pytest.warns(UserWarning, match="position"):
        item = load(offline=True)
    assert not calls and len(item) == 3 and "position" in item.source_report["missing_context"]
    data["drivers"] = f.APIError(503)
    data[RADIO] = []
    with pytest.warns(UserWarning, match="drivers"):
        item = load(force_refresh=True)
    assert len(item) == 2 and item.source_report["providers"]["openf1"]["clips"] == 2


def test_bad_archive_cache_is_detected_and_repaired(feeds, tmp_path):
    _, calls = feeds
    load("f1archive")
    path, = (tmp_path / "cache").glob("*/context/radio.json")
    path.write_text("[{}]")
    calls.clear()
    with pytest.raises(f.CacheError, match="Invalid cached"):
        load("f1archive", offline=True)
    assert not calls
    assert len(load("f1archive")) == 2 and calls == [RADIO]


def test_terminal_modes(feeds, capsys, tmp_path):
    _, calls = feeds
    main(["sources", "2024", "Canada", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["shared"] == 1 and not report["audio_checked"]
    assert calls == ["meetings", "sessions", "seasons/2024", RADIO, "team_radio"]
    calls.clear()
    main(["sources", "2024", "Canada", "--offline"])
    assert "3 clips, 1 shared" in capsys.readouterr().out
    main(["info", "2024", "Canada", "--source", "f1archive", "--offline"])
    assert "ABC" in capsys.readouterr().out
    main(["coverage", "2024", "--source", "merged", "--offline", "--json"])
    assert json.loads(capsys.readouterr().out)[0]["clips"] == 3
    assert not calls
    dest = tmp_path / "merged.json"
    main(["export", "--session-key", "2", "--source", "merged", "-o", str(dest)])
    assert "Exported 3" in capsys.readouterr().out
    main(["moments", "--file", str(dest), "--json"])
    assert len(json.loads(capsys.readouterr().out)[0]["clips"]) == 3
    main(["highlights", "2024", "Canada", "--source", "merged", "--offline", "--json"])
    assert len(json.loads(capsys.readouterr().out)) == 2


def test_bookmarks_are_separate_and_explicit(tmp_path, capsys, monkeypatch):
    path = tmp_path / "local.json"
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(FRAMES)
    path.write_text(json.dumps(dict(year=2024, race="Example", session_type="Race",
                                    clips=[dict(date=START, driver="AAA", note="timed")],
                                    bookmarks=[dict(driver="BBB", note="lap\nonly", lap=7,
                                                    local_path="clip.mp3")])))
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", player)
    main(["timeline", str(path)])
    text = capsys.readouterr().out
    assert "timed" in text and "BBB" not in text
    player.assert_not_called()
    main(["timeline", str(path), "--bookmarks", "--play", "1"])
    text = capsys.readouterr().out
    assert "lap only" in text and "Lap 7" in text and "AAA" not in text
    player.assert_called_once_with(str(audio), block=True)
    with pytest.raises(SystemExit):
        main(["timeline", str(path), "--bookmarks", "--at", START])


def test_cold_coverage_can_reopen_by_alias_offline(feeds):
    _, calls = feeds
    assert f.coverage(2024, source="merged")[0]["clips"] == 3
    calls.clear()
    result = f.sources(2024, "Canada", offline=True)
    assert result["clips"] == 3 and result["shared"] == 1
    assert result["status"] == "available" and not calls


@pytest.mark.parametrize("race,slug", [
    ("Australian", "australian"), ("Chinese", "chinese"),
    ("Japanese", "japanese"), ("Miami", "miami"),
])
def test_recaps_only_for_empty_races(race, slug):
    from f1radio.providers import _recap

    meta = dict(year=2026, race=race + " Grand Prix", session_type="Race")
    assert _recap(meta).startswith(f"https://www.formula1.com/en/video/radio-rewind-2026-{slug}-")
    assert _recap(dict(meta, year=2025)) is None
    assert _recap(dict(meta, session_type="Sprint")) is None


@pytest.mark.parametrize("options", [
    ["info", "--source", "f1archive", "--session-key", "2"],
    ["moments", "--file", "radio.json", "--source", "merged"],
    ["highlights", "2024", "Canada", "--source", "f1archive"],
    ["sources", "2024", "Canada", "--force", "--offline"],
])
def test_bad_cli_selectors_do_not_trigger_io(feeds, options):
    _, calls = feeds
    with pytest.raises(SystemExit) as stop:
        main(options)
    assert stop.value.code == 2 and not calls


def test_legacy_openf1_readers_only_see_numeric_session_manifests(feeds, tmp_path):
    load()
    root = tmp_path / "cache"
    old_reader = [json.loads(p.read_text())["session_key"] for p in root.glob("*/metadata.json")]
    assert old_reader == [2]
    assert len(list(root.glob("*/archive.json"))) == 1
    assert len(f.cache_info()["sessions"]) == 2
    assert len(load(offline=True)) == 3


def test_id_survives_sources_selection_and_export(feeds, tmp_path):
    merged = load()
    local = load("openf1", offline=True)
    archive = load("f1archive", offline=True)
    assert merged.clips[1].clip_id == local.clips[1].clip_id == archive.clips[0].clip_id
    assert merged.clips[2].clip_id == archive.clips[1].clip_id != archive.clips[0].clip_id
    assert len({c.clip_id for c in merged.clips}) == 3
    selected = merged.select(driver="ABC")
    selected.export_json(tmp_path / "records.json", portable=True)
    selected.export_csv(tmp_path / "records.csv", portable=True)
    t = f.RadioTimeline.from_file(tmp_path / "records.json")
    with (tmp_path / "records.csv").open() as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames[0] == "driver" and reader.fieldnames[-1] == "clip_id"
        ids = [row["clip_id"] for row in reader]
    assert ids == [c.clip_id for c in t.clips] == [c.clip_id for c in archive.clips]
    assert ids == [row["clip_id"] for row in t.portable_dict()["clips"]]


@pytest.mark.parametrize("storage", ["merged", "f1archive"])
def test_project_and_audio_check_find_both_storage_locations(feeds, tmp_path, monkeypatch, storage):
    _, calls = feeds
    merged = load()
    archive = load("f1archive")
    session = archive if storage == "merged" else merged
    timeline = f.RadioTimeline.from_session(session)
    project = f.Project("Test")
    project.add(timeline, timeline.clips[-1])
    project.add(timeline, timeline.clips[-2])
    project.save(tmp_path / "selection.json")
    project = f.Project.from_file(tmp_path / "selection.json")
    assert [r.status for r in project.resolve()] == ["missing", "missing"]
    source = merged if storage == "merged" else archive
    file = Path(source.clips[-1]._download_target)
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(FRAMES)
    calls.clear()
    monkeypatch.setattr("shutil.which", lambda _: None)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    found, missing = project.resolve()
    assert found.status == "ready" and found.source.path == str(file)
    assert missing.status == "missing" and missing.source is None
    assert project.resolve(use_cache=False)[0].source is None
    report = f.availability(2024, "Canada", check_audio=3, offline=True)
    assert report["audio"]["cached"] == 1
    assert report["audio"]["sample"][2]["status"] == "cached"
    assert not calls and before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    file.write_bytes(b"truncated")
    assert found.source is None and project.resolve()[0].status == "missing"
