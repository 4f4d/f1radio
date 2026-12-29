# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Keyboard speech workflows with synthetic audio and a silent player."""

from __future__ import annotations

import asyncio
import json
from argparse import Namespace
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from textual.widgets import Input, Static

from f1radio import PlaybackError, RadioTimeline, Segment, attach_recording
from f1radio.models import PlaybackSource
from f1radio.playback import Preview
from f1radio.projects import Project
from f1radio.transcript_tui import PaddingScreen, ReviewScreen, SpeechScreen
from f1radio.transcripts import Caption, Transcript, TranscriptStore
from f1radio.tui import ProjectScreen, RadioApp


@pytest.fixture
def library(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network, download or whole-file playback")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "cache")
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "unused"))
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr("f1radio.models.Clip.download", forbidden)
    monkeypatch.setattr("f1radio.playback._get_playsound", forbidden)
    player = Mock(return_value=(Mock(), Mock()))
    monkeypatch.setattr("f1radio.playback._start_segment", player)
    Path("track.mp3").write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 210)
    row = dict(driver="ABC", driver_number=5, date="2025-03-01T12:00:00Z")
    Path("log.json").write_text(json.dumps(dict(year=2025, race="East", session_type="Race", clips=[row])))
    bound = attach_recording("log.json", "track.mp3", segments={1: Segment(1, 5)})
    Path("bound.json").write_text(json.dumps(bound))
    timeline = RadioTimeline.from_file("bound.json")
    entry = Project().add(timeline, timeline.clips[0])
    store = TranscriptStore(tmp_path / "speech")
    record = store.save(Transcript(entry, 1.5, 4.5, (
        Caption(0, 0.4, "Copy\nthat"), Caption(0.5, 1, "Rain"), Caption(1, 1.5, "expected"),
        Caption(2, 2.5, "[red] Heavy rain"),
    )))
    return store, record, player


def browser(store, file=None):
    return RadioApp(Namespace(offline=True, file=file, session_key=None, year=None, basic=False,
                              library=store.directory))


async def loaded(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def status(app):
    return str(app.screen.query_one("#speech-status", Static).content)


def test_review_from_library_refreshes_results_and_preserves_draft(library):
    store, original, player = library

    async def run():
        app = browser(store)
        async with app.run_test(size=(56, 18)) as pilot:
            await pilot.press("t")
            screen = app.screen
            assert isinstance(screen, SpeechScreen) and app.focused.id == "phrase"
            await pilot.press("r", "a", "i", "n", "tab", "a", "b", "c", "enter")
            assert screen.table.has_focus and screen.table.row_count == 2
            assert "Lap unknown" in str(screen.query_one("#speech-detail", Static).content)
            assert "Draft" in str(screen.table.get_row_at(0))
            await pilot.press("down")
            assert "[red]" in str(screen.query_one("#speech-detail", Static).content)
            await pilot.resize_terminal(108, 26)
            assert screen.table.cursor_row == 1
            await pilot.press("r")
            assert screen.reviewed_only and not screen.hits and "No matches" in status(app)
            await pilot.press("r", "e")
            assert isinstance(app.screen, ReviewScreen) and app.focused.id == "caption-1"
            await pilot.press("p", "a", "c", "e", "escape")
            assert screen.table.has_focus and store.get(original.transcript_id) == original
            await pilot.press("e")
            app.focused.text = "Showers"
            await pilot.press("tab")
            assert app.focused.id == "caption-2"
            await pilot.press("ctrl+s")
            assert app.screen is screen and screen.table.has_focus
            assert screen.table.row_count == 1 and "Reviewed" in str(screen.table.get_row_at(0))
            changed = store.get(original.transcript_id)
            assert changed.reviewed and changed.draft == original.draft
            assert changed.cues[0].text == "Copy\nthat"
            assert changed.cues[1] == Caption(0.5, 1, "Showers")
            await pilot.press("r", "slash")
            assert screen.reviewed_only and app.focused.id == "phrase"
            app.focused.value = "showers expected"
            await pilot.press("enter")
            assert screen.table.row_count == 1 and screen.hits[0].text == "Showers expected"
            await pilot.press("escape")
            assert app.table.has_focus and not app.project_dirty
            player.assert_not_called()

    asyncio.run(run())


def test_preview_and_pick_share_bounded_trim_and_preserve_log(library):
    store, _, player = library

    async def run():
        app = browser(store, "bound.json")
        async with app.run_test(size=(56, 18)) as pilot:
            await loaded(app, pilot)
            await pilot.press("space", "a")
            await loaded(app, pilot)
            await pilot.press("t")
            app.focused.value = "rain expected"
            await pilot.press("enter", "i")
            assert isinstance(app.screen, PaddingScreen) and app.focused.id == "lead"
            app.focused.value = "nan"
            await pilot.press("enter")
            assert isinstance(app.screen, PaddingScreen)
            app.focused.value = "99"
            await pilot.press("tab")
            assert app.focused.id == "tail"
            app.focused.value = "0.25"
            await pilot.press("enter")
            assert app.screen.table.has_focus
            detail = str(app.screen.query_one("#speech-detail", Static).content)
            assert "2.000–3.000 s" in detail and "1.500–3.250 s" in detail
            player.assert_not_called()
            await pilot.press("p")
            await loaded(app, pilot)
            player.assert_called_once_with(str(Path("track.mp3").resolve()), 1.5, 3.25)
            await pilot.press("a", "a", "c")
            assert isinstance(app.screen, ProjectScreen)
            first, second, third = app.project.entries
            assert first.trim is None and second == third and second.trim == Segment(1.5, 3.25)
            assert second.segment == Segment(1, 5) and app.project_dirty
            await pilot.press("s")
            app.screen.query_one(Input).value = "cut.json"
            await pilot.press("enter", "escape")
            assert app.screen.table.has_focus and app.project == Project.from_file("cut.json")
            assert "Rain" not in Path("cut.json").read_text()
            await pilot.press("escape")
            assert app.table.has_focus and app.data.marked == {0}

    asyncio.run(run())


def test_invalid_input_and_stale_review_preserve_newer_revision(library):
    store, original, player = library

    async def run():
        app = browser(store)
        async with app.run_test(size=(40, 16)) as pilot:
            await pilot.press("t", "enter")
            assert app.focused.id == "phrase" and "letter or digit" in status(app)
            await pilot.press("r", "a", "i", "n", "enter", "e")
            app.focused.text = ""
            await pilot.press("ctrl+s")
            assert isinstance(app.screen, ReviewScreen) and not store.get(original.transcript_id).reviewed
            app.focused.text = "Dry"
            newer = store.review(original.transcript_id, [Caption(0, 1, "Drizzle")])
            await pilot.press("ctrl+s")
            assert "changed" in str(app.screen.query_one("#review-status", Static).content)
            assert store.get(original.transcript_id) == newer
            await pilot.press("escape")
            assert app.screen.table.has_focus
            player.assert_not_called()

    asyncio.run(run())


def test_missing_audio_and_pending_query_never_play_stale_hits(library):
    store, _, player = library

    async def run():
        app = browser(store)
        async with app.run_test() as pilot:
            await pilot.press("t", "r", "a", "i", "n", "enter", "p")
            await loaded(app, pilot)
            assert "missing" in status(app)
            await pilot.press("slash", "a", "tab", "tab", "a", "p")
            assert app.screen.table.has_focus and not app.screen.hits
            assert not app.project.entries
            player.assert_not_called()

    asyncio.run(run())


def test_leaving_speech_stops_and_reaps_player(library):
    store, _, player = library
    stopped = Event()
    started = Event()

    def finish():
        started.set()
        assert stopped.wait(timeout=3)

    player.return_value = stopped.set, finish

    async def run():
        app = browser(store, "bound.json")
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            await pilot.press("t", "r", "a", "i", "n", "enter", "p")
            assert await asyncio.to_thread(started.wait, 2)
            await pilot.press("escape")
            await loaded(app, pilot)
            assert stopped.is_set() and app.table.has_focus

    asyncio.run(run())


@pytest.mark.parametrize("source", [PlaybackSource("/example.mp3"), PlaybackSource("//server/share.mp3", 0, 1),
                                    PlaybackSource("https://example.invalid/audio.mp3", 1, 2)])
def test_preview_rejects_unbounded_or_remote_sources(library, source):
    with pytest.raises(PlaybackError):
        Preview().play(source)
    library[2].assert_not_called()
