# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline Speech controls with real local indexes and silent playback."""

from __future__ import annotations

import asyncio
import json
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from textual.widgets import Static

from f1radio import RadioTimeline, Segment, attach_recording
from f1radio.projects import Project
from f1radio.transcript_tui import CompareScreen
from f1radio.transcripts import Caption, Transcript, TranscriptStore
from f1radio.tui import ProjectScreen, RadioApp


@pytest.fixture
def radio(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network, download or unbounded playback")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr("f1radio.models.Clip.download", forbidden)
    monkeypatch.setattr("f1radio.playback._get_playsound", forbidden)
    player = Mock(return_value=(Mock(), Mock()))
    monkeypatch.setattr("f1radio.playback._start_segment", player)
    Path("track.mp3").write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 510)
    clips = [
        dict(driver="ABC", driver_number=5, date="2025-03-01T12:00:00Z", context_compound="MEDIUM"),
        dict(driver="DEF", driver_number=6, date="2025-03-01T12:00:09Z"),
        dict(driver="XYZ", driver_number=7, date="2025-03-01T12:01:00Z"),
    ]
    Path("log.json").write_text(json.dumps(dict(year=2025, race="East", session_type="Race", clips=clips)))
    bound = attach_recording("log.json", "track.mp3", segments={
        1: Segment(1, 5), 2: Segment(5, 9), 3: Segment(9, 12),
    })
    Path("bound.json").write_text(json.dumps(bound))
    timeline = RadioTimeline.from_file("bound.json")
    first, second, third = [Project().add(timeline, clip) for clip in timeline.clips]
    store = TranscriptStore(tmp_path / "speech")
    record = store.save(Transcript(first, 1.5, 4.5, (Caption(0.5, 1.5, "Lift and coast"),)))
    store.save(Transcript(second, 5.5, 8.5, (Caption(0, 1, "Conserve fuel"),)))
    store.save(Transcript(third, 9, 11, (Caption(0, 1, "Copy"),)))
    app = RadioApp(Namespace(offline=True, file="bound.json", session_key=None, year=None,
                             basic=False, library=store.directory, model_dir=None))
    return app, store, record, player


async def loaded(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def content(app, name):
    return str(app.screen.query_one("#" + name, Static).content)


def test_semantic_toggle_and_similar_use_selected_span(radio):
    app, _, _, player = radio

    async def run():
        async with app.run_test(size=(56, 18)) as pilot:
            await loaded(app, pilot)
            await pilot.press("t")
            app.focused.value = "fuel saving"
            await pilot.press("enter")
            screen = app.screen
            assert not screen.hits
            await pilot.press("f2")
            assert "Semantic · Rules" in content(app, "speech-title")
            assert "fuel saving" in content(app, "speech-detail")
            assert {h.text for h in screen.hits} == {"Lift and coast", "Conserve fuel"}
            assert screen.table.size.height >= 3
            source = screen.hits[0]
            await pilot.press("s")
            assert "Similar" in content(app, "speech-title")
            hit, = screen.hits
            assert hit.transcript.clip_id != source.transcript.clip_id
            await pilot.press("p", "a")
            await loaded(app, pilot)
            trim = hit.pick().trim
            assert app.project.entries == [hit.pick()]
            player.assert_called_once_with(str(Path("track.mp3").resolve()), trim.start_seconds, trim.end_seconds)
            await pilot.press("r")
            assert screen.reviewed_only and not screen.hits
            await pilot.press("slash")
            assert app.focused.id == "phrase" and app.focused.value == "fuel saving"
            await pilot.press("f2")
            assert "Literal" in content(app, "speech-title")

    asyncio.run(run())


def test_missing_model_leaves_literal_search_available(radio):
    app, _, _, player = radio
    app.args.model_dir = "missing"

    async def run():
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            await pilot.press("t", "f2")
            app.focused.value = "coast"
            await pilot.press("enter")
            assert "Missing local MiniLM" in content(app, "speech-status")
            assert not app.screen.hits and "Hybrid" not in content(app, "speech-title")
            await pilot.press("f2", "enter")
            assert app.screen.hits[0].text == "Lift and coast"
            player.assert_not_called()

    asyncio.run(run())


def test_hybrid_encoder_loaded_once_and_only_for_ranked_queries(radio, monkeypatch):
    app, _, _, _ = radio
    app.args.model_dir = "prepared"
    encoder = Mock(key="test-local", dimension=2)
    encoder.encode.side_effect = lambda texts: [[1, 0] for _ in texts]
    factory = Mock(return_value=encoder)
    monkeypatch.setattr("f1radio.embeddings.MiniLM", factory)

    async def run():
        async with app.run_test(size=(40, 16)) as pilot:
            await loaded(app, pilot)
            await pilot.press("t")
            app.focused.value = "coast"
            await pilot.press("enter")
            factory.assert_not_called()
            await pilot.press("f2")
            assert "Semantic · Hybrid" in content(app, "speech-title")
            assert app.screen.table.size.height >= 3
            assert app.screen.hits[0].backend == "hybrid"
            await pilot.press("s")
            assert "Similar · Hybrid" in content(app, "speech-title")
            factory.assert_called_once_with("prepared")
            assert encoder.encode.call_count >= 2

    asyncio.run(run())


def test_queue_compare_preview_and_accept_preserves_originals(radio):
    app, store, active, player = radio
    alternate = store.save(replace(active, settings="pass=second beam_size=5",
                                   draft=(Caption(0, 2, "Lift and [red] wait"),)))

    async def run():
        async with app.run_test(size=(56, 18)) as pilot:
            await loaded(app, pilot)
            await pilot.press("t", "f3")
            screen = app.screen
            assert "disagreement" in content(app, "speech-detail")
            assert screen.hits[0].text == "coast"
            await pilot.press("v", "right")
            assert isinstance(app.screen, CompareScreen)
            body = content(app, "comparison")
            assert active.text in body and alternate.text in body
            await pilot.press("p")
            await loaded(app, pilot)
            player.assert_called_once_with(str(Path("track.mp3").resolve()), 1.5, 3.75)
            await pilot.press("escape")
            assert store.get(active.transcript_id) == active
            await pilot.press("v", "right", "ctrl+s")
            assert app.screen is screen and "Review saved" in content(app, "speech-status")
            assert store.get(active.transcript_id) == replace(active, revision=alternate.cues)
            assert store.get(alternate.transcript_id) == alternate
            assert all(hit.transcript.clip_id != active.clip_id for hit in screen.hits)

    asyncio.run(run())


def test_stale_queue_never_overwrites_review(radio):
    app, store, active, _ = radio

    async def run():
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            await pilot.press("t", "f3", "v")
            newer = store.review(active.transcript_id, [Caption(0, 1, "Copy")])
            await pilot.press("ctrl+s")
            assert "changed" in content(app, "speech-status")
            assert store.get(active.transcript_id) == newer

    asyncio.run(run())


def test_conversation_context_and_ordered_project_across_cars(radio):
    app, _, _, player = radio

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await loaded(app, pilot)
            await pilot.press("t", "f4")
            screen = app.screen
            assert screen.table.row_count == 3
            assert "ABC → DEF" in content(app, "speech-detail")
            assert "MEDIUM" in content(app, "speech-detail")
            await pilot.press("down")
            await pilot.resize_terminal(40, 16)
            assert screen.table.cursor_row == 1 and screen.table.size.height >= 3
            await pilot.press("A", "c")
            assert isinstance(app.screen, ProjectScreen) and app.project_dirty
            assert [(p.driver, p.trim) for p in app.project.entries] == [
                ("ABC", Segment(1.5, 4.5)), ("DEF", Segment(5.5, 8.5)),
            ]
            await pilot.press("escape", "slash", "tab", "6", "f4")
            hit, = screen.hits
            assert hit.transcript.entry.driver == "DEF"
            player.assert_not_called()

    asyncio.run(run())
