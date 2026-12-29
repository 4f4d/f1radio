# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise the actual Textual screens with no network, sound or user cache."""

import asyncio
import json
import socket
from argparse import Namespace
from unittest.mock import Mock

import pytest

import f1radio
from f1radio._browser import Log, Lookup, open_log
from f1radio.cli import main
from f1radio.tui import Dialog, RadioApp, details
from textual.widgets import Input, Static


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(f1radio.cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("network access"))


def app_for(**kwargs):
    options = dict(offline=False, year=None, session_key=None, session="R", race=None,
                   source="openf1", file=None, basic=False)
    return RadioApp(Namespace(**{**options, **kwargs}))


async def loaded(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def test_library_references_and_compact_details():
    async def run():
        app = app_for()
        async with app.run_test(size=(80, 24)) as pilot:
            assert app.data is None
            assert app.table.row_count == 4
            await pilot.press("enter")
            await loaded(app, pilot)
            assert app.data.states == ["Reference", "Reference"]
            assert not app.inspector.display
            await pilot.press("down", "enter")
            assert app.inspector.display
            assert "Lap only" in str(app.query_one("#detail", Static).content)
            await pilot.press("escape", "p")
            assert "No local audio" in str(app.notice.content)
            await pilot.press("d")
            assert "online session" in str(app.notice.content)
            await pilot.press("b", "question_mark")
            assert isinstance(app.screen, Dialog)
            await pilot.press("escape")
            assert app.table.has_focus
    asyncio.run(run())


def test_filter_mark_and_export_across_resizes(sample_session, monkeypatch, tmp_path):
    loader = Mock(return_value=sample_session)
    monkeypatch.setattr(f1radio, "load_by_key", loader)

    async def run():
        app = app_for(session_key=9158, offline=True, source="merged")
        async with app.run_test(size=(125, 35)) as pilot:
            await loaded(app, pilot)
            loader.assert_called_once_with(9158, offline=True, source="merged",
                                           enrich=True, audio=False, verbose=False)
            await pilot.press("down", "space", "slash", "v", "e", "r", "enter")
            assert app.row_ids == [0, 2]
            assert "Find" in str(app.query_one("#shortcuts", Static).content)
            assert "ver" in str(app.query_one("#summary", Static).content)
            await pilot.press("down", "space")
            assert app.data.marked == {1, 2}
            await pilot.resize_terminal(80, 24)
            assert app._index() == 2
            assert not app.inspector.display
            await pilot.press("e")
            assert isinstance(app.screen, Dialog)
            await pilot.resize_terminal(122, 28)
            app.screen.query_one(Input).value = "mix.json"
            await pilot.press("enter")
            out = tmp_path / "mix.json"
            assert [c.driver for c in f1radio.RadioTimeline.from_file(out).clips] == ["HAM", "VER"]
            assert "local_path" not in out.read_text() and "recording_url" not in out.read_text()
            await pilot.press("u", "escape", "slash", "z", "z", "z", "enter")
            assert app.row_ids == [] and not app.table.display
            await pilot.press("escape")
            assert app.row_ids == [0, 1, 2]
            assert app.inspector.display
    asyncio.run(run())


def test_file_lock_applies_to_new_session_and_failed_load_preserves_view(tmp_path, monkeypatch):
    local = tmp_path / "local.json"
    local.write_text(json.dumps(f1radio.CueSheet.builtin(2026, "China").timeline_dict()))
    loader = Mock(side_effect=f1radio.CacheError("No cached session"))
    monkeypatch.setattr(f1radio, "load", loader)

    async def run():
        app = app_for(file=str(local), source="f1archive")
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            assert app.table.row_count == 3
            await pilot.press("n")
            app.screen.query_one("#year", Input).value = "2026"
            await pilot.press("q", "a", "t", "a", "r", "enter")
            await loaded(app, pilot)
            loader.assert_called_once_with(2026, "qatar", "R", audio=False, enrich=True, verbose=False,
                                           offline=True, source="f1archive")
            assert "No cached session" in str(app.notice.content)
            assert app.table.row_count == 3
            await pilot.press("o", "escape", "o")
            app.screen.query_one(Input).value = "missing.json"
            await pilot.press("enter")
            await loaded(app, pilot)
            assert "local timeline" in str(app.notice.content)
            assert app.table.row_count == 3
    asyncio.run(run())


def test_fetch_requires_confirmation_and_play_is_separate(tmp_path, sample_session, monkeypatch):
    from f1radio.playback import Preview

    clip = sample_session.clips[0]
    audio = tmp_path / "clip.mp3"
    audio.write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 80)

    def save():
        clip.local_path = str(audio)

    fetch = Mock(side_effect=save)
    play = Mock()
    monkeypatch.setattr(clip, "download", fetch)
    monkeypatch.setattr(Preview, "play", play)
    monkeypatch.setattr(f1radio, "load", Mock(return_value=sample_session))

    async def run():
        app = app_for(year=2023, race="Monza")
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            await pilot.press("p", "d", "n", "d", "escape")
            fetch.assert_not_called()
            play.assert_not_called()
            await pilot.press("d", "y")
            await loaded(app, pilot)
            fetch.assert_called_once_with()
            assert app.data.states[0] == "Local"
            play.assert_not_called()
            await pilot.press("p")
            await loaded(app, pilot)
            play.assert_called_once_with(clip)
    asyncio.run(run())


def test_exact_driver_lap_and_same_time_rows(sample_session, tmp_path):
    first, second, third = sample_session.clips
    third.date = first.date
    second.context.events = ["VER passing"]
    second.lap = 1
    data = Log(f1radio.RadioTimeline.from_session(sample_session), "Test")
    assert data.matches("ver") == [0, 1]
    assert data.matches("lap 1") == [2]
    assert data.matches("passing") == [2]
    path = tmp_path / "selected.json"
    data.export(path, [1])
    assert f1radio.RadioTimeline.from_file(path).clips[0].lap == third.lap
    with pytest.raises(ValueError, match="new output"):
        data.export(path, [0])
    with pytest.raises(ValueError, match="No rows"):
        data.export(path, [])


@pytest.mark.parametrize("source", ["openf1", "f1archive"])
def test_portable_timing_survives_removing_the_url(sample_session, tmp_path, source):
    first, second, _ = sample_session.clips
    first.sources = second.sources = (source,)
    second.timing = "calibrated"
    data = Log(f1radio.RadioTimeline.from_session(sample_session), "Test")
    path = tmp_path / "timing.json"
    data.export(path, [0, 1])
    reopened = open_log(path)
    assert reopened.states == ["Marker", "Marker"]
    assert "published" in details(reopened, 0).plain
    assert "calibrated" in details(reopened, 1).plain


def test_portable_bookmark_selection_and_clock(tmp_path):
    sheet = f1radio.CueSheet.builtin(2026, "Australia")
    timeline = open_log(sheet)
    path = tmp_path / "bookmarks.json"
    timeline.export(path, [1])
    result = open_log(path)
    assert not result.timeline.clips
    assert result.matches("local") == []
    assert result.matches("reference") == [0]
    assert result.timeline.bookmarks[0].reference == sheet.cues[1]
    manifest = sheet.timeline_dict()
    manifest.update(replay_origin="2026-03-08T04:19:10+00:00")
    path.write_text(json.dumps(manifest))
    assert "-2.000 s (pre)" in details(open_log(path), 0).plain


def test_labels_are_plain_text_and_utc(tmp_path):
    path = tmp_path / "tags.json"
    item = dict(driver="[red]DRV\n\x1b", date="2026-05-24T16:11:21.252-03:00",
                note="[/]\\[b]a\rb", recording_url="https://example.invalid/file.mp3")
    path.write_text(json.dumps(dict(year=2026, race="Test", session_type="Race", clips=[item])))
    log = open_log(path)
    assert log.states == ["Marker"] and not log.allow_download
    body = details(log, 0).plain
    assert "[red]DRV" in body and "\x1b" not in body and "\r" not in body
    assert "19:11:21.252" in body


def test_partial_source_signalled(sample_session, monkeypatch):
    monkeypatch.setattr(f1radio, "load", Mock(return_value=sample_session))
    request = Lookup(2023, "Monza", "R", "merged", False)
    sample_session.source_report["status"] = "partial"
    assert "Partial" in request.read().warning
    sample_session.source_report["status"] = "unavailable"
    with pytest.raises(ValueError, match="unavailable"):
        request.read()


@pytest.mark.parametrize("args", [["2026"], ["--file", "x.json", "2026", "Canada"],
                                   ["--session-key", "42", "--source", "f1archive"],
                                   ["--session-key", "0"]])
def test_tui_cli_invalid_arguments(args):
    with pytest.raises(SystemExit) as error:
        main(["tui", *args])
    assert error.value.code == 2


def test_tui_requires_terminal(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    with pytest.raises(SystemExit) as error:
        main(["tui"])
    assert error.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err


def test_coverage_only_cache_shows_driver_number(mock_radio):
    manager = f1radio.CacheManager(session_key=9158)
    selector = (2023, "Italian Grand Prix", "Race")
    manager.save_metadata(*selector, dict(year=2023, race=selector[1], session_type="Race",
                                          session_key=9158, meeting_key=1219, aliases=["monza"],
                                          total_clips=3))
    manager.save_context(*selector, "team_radio", mock_radio)
    with pytest.raises(f1radio.CacheError, match="missing cached drivers"):
        f1radio.load_by_key(9158, offline=True)
    for key in [9158, None]:
        result = open_log(Lookup(2023, "Monza", "R", "openf1", True, session_key=key))
        assert result.warning.startswith("Partial cache")
        assert [item.driver for item in result.items] == ["1", "44", "1"]
        assert not result.allow_download


def test_basic_library_load_skips_uncached_context(mock_radio, mock_drivers):
    manager = f1radio.CacheManager(session_key=9158)
    selector = (2023, "Italian Grand Prix", "Race")
    manager.save_metadata(*selector, dict(year=2023, race=selector[1], session_type="Race",
                                          session_key=9158, meeting_key=1219,
                                          aliases=["monza"], total_clips=3))
    manager.save_context(*selector, "team_radio", mock_radio)
    manager.save_context(*selector, "drivers", mock_drivers)

    async def run():
        app = app_for(basic=True)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await loaded(app, pilot)
            assert app.data.items[0].driver == "VER"
            assert not app.data.warning and not app.data.allow_download
    asyncio.run(run())


def test_keyboard_configures_session_and_leaves_search(sample_session, monkeypatch):
    loader = Mock(return_value=sample_session)
    monkeypatch.setattr(f1radio, "load", loader)

    async def run():
        app = app_for()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("n", "tab")
            assert app.focused.id == "year"
            app.focused.value = "2023"
            await pilot.press("tab", "enter", "down", "enter", "tab", "enter", "down", "enter", "tab")
            assert app.focused.id == "race"
            await pilot.press("m", "o", "n", "z", "a", "enter")
            await loaded(app, pilot)
            loader.assert_called_once_with(2023, "monza", "Q", source="f1archive",
                                           enrich=True, audio=False, verbose=False, offline=False)
            await pilot.press("slash", "v", "e", "r", "tab")
            assert app.table.has_focus and not app.search.display
            assert app.row_ids == [0, 2]
            await pilot.press("space", "e")
            app.screen.query_one(Input).value = "export.json"
            monkeypatch.setattr(f1radio._browser, "_save_manifest", Mock(side_effect=RuntimeError("bad path")))
            await pilot.press("enter")
            assert "bad path" in str(app.notice.content)
            assert app.data.marked == {0}
    asyncio.run(run())


def test_empty_index_offers_separate_recap(monkeypatch):
    loader = Mock(return_value=f1radio.Session(2026, "Japanese Grand Prix", "Race", 11253, None))
    monkeypatch.setattr(f1radio, "load", loader)

    async def run():
        app = app_for(year=2026, race="Japan", source="merged")
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            assert not app.data.items and app.data.references
            await pilot.press("r")
            await loaded(app, pilot)
            assert app.data.states == ["Reference"] * 3
            assert not app.data.allow_download
            assert loader.call_count == 1
    asyncio.run(run())
