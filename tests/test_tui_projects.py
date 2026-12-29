# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Keyboard-only project editing with synthetic, offline logs."""

import asyncio
import json
import socket
from argparse import Namespace

import pytest
from textual.widgets import Input, Static

import f1radio
from f1radio.playback import Preview
from f1radio.projects import Project
from f1radio.tui import Dialog, ProjectScreen, RadioApp


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network, audio or download")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(f1radio.cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(f1radio.Clip, "download", forbidden)
    monkeypatch.setattr(Preview, "play", forbidden)
    for race in ("East", "West"):
        clips = [dict(driver=name, driver_number=i, date=f"2025-04-01T14:00:0{i}Z")
                 for i, name in enumerate(("AAA", "BBB", "CCC"), 1)]
        data = dict(year=2025, race=race, session_type="Race", clips=clips,
                    bookmarks=[dict(driver="DDD", lap=5, note="Lap only")])
        (tmp_path / (race + ".json")).write_text(json.dumps(data))


def browser(file=None):
    return RadioApp(Namespace(offline=True, file=file, session_key=None, year=None, basic=False))


async def loaded(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


async def submit(app, pilot, path):
    app.screen.query_one(Input).value = path
    await pilot.press("enter")
    await loaded(app, pilot)


def test_project_order_across_filters_sessions_and_repeated_adds(tmp_path):
    async def run():
        app = browser("East.json")
        async with app.run_test(size=(56, 18)) as pilot:
            await loaded(app, pilot)
            hints = app.query_one("#shortcuts", Static).content
            assert "a Add" in hints.plain and "c Project" in hints.plain
            assert hints.cell_len <= 55
            assert app.data.items[0].clip_id in str(app.query_one("#detail", Static).content)
            await pilot.press("down", "space", "slash", "a", "a", "a", "enter", "space", "a")
            await loaded(app, pilot)
            assert app.row_ids == [0] and app.data.marked == {0, 1}
            await pilot.press("u", "a")
            await loaded(app, pilot)
            assert [item.driver for item in app.project.entries] == ["AAA", "BBB", "AAA"]
            assert app.project.entries[0] == app.project.entries[2]
            await pilot.press("b", "o")
            await submit(app, pilot, "West.json")
            await pilot.press("down", "down", "a")
            await loaded(app, pilot)
            assert not (tmp_path / "cut.json").exists()
            await pilot.press("c")
            assert isinstance(app.screen, ProjectScreen)
            assert app.screen.table.row_count == 4
            await pilot.press("enter")
            assert app.screen.table.has_focus and not app.inspecting
            await pilot.press("down", "u")
            assert app.project.entries[0].driver == "BBB"
            await pilot.press("d", "x")
            assert [item.driver for item in app.project.entries] == ["AAA", "AAA", "CCC"]
            await pilot.resize_terminal(110, 26)
            await pilot.press("s")
            await submit(app, pilot, "cut.json")
            assert not app.project_dirty
            await pilot.press("escape")
            assert app.table.has_focus and app._index() == 2
            assert app.project == Project.from_file("cut.json")
            assert [item.race for item in app.project.entries] == ["East", "East", "West"]
    asyncio.run(run())


def test_open_copy_and_guard_unsaved_edits(tmp_path):
    log = f1radio.RadioTimeline.from_file("East.json")
    source = Project(title="[red] Original")
    source.add(log, log.clips[0], tags=["start"], note="[red] On air", favourite=True)
    source.save("original.json")
    original = (tmp_path / "original.json").read_bytes()

    async def run():
        app = browser()
        async with app.run_test() as pilot:
            await pilot.press("c", "o")
            await submit(app, pilot, "original.json")
            assert app.project == source and not app.project_dirty
            columns = list(app.screen.table.columns.values())
            assert columns[2].width >= 12 and columns[3].width >= len("2025 East / Race")
            await pilot.press("escape", "o")
            await submit(app, pilot, "West.json")
            await pilot.press("a")
            await loaded(app, pilot)
            await pilot.press("q")
            assert isinstance(app.screen, Dialog) and app.screen.mode == "confirm"
            await pilot.press("n", "c", "o", "n")
            assert len(app.project.entries) == 2 and app.project_dirty
            await pilot.press("o", "y")
            await submit(app, pilot, "West.json")
            assert len(app.project.entries) == 2 and app.project_dirty
            await pilot.press("s")
            await submit(app, pilot, "original.json")
            assert (tmp_path / "original.json").read_bytes() == original
            assert app.project_dirty
            await pilot.press("s")
            await submit(app, pilot, "copy.json")
            assert not app.project_dirty
            copy = Project.from_file("copy.json")
            assert copy == app.project and copy.entries[0] == source.entries[0]
            assert copy.title == source.title
    asyncio.run(run())


def test_lap_only_marks_and_invalid_batch_preserve_project(monkeypatch):
    async def run():
        app = browser("East.json")
        async with app.run_test() as pilot:
            await loaded(app, pilot)
            await pilot.press("down", "down", "down", "a")
            assert "Lap-only" in str(app.notice.content)
            assert not app.project_dirty
            await pilot.press("space", "up", "up", "up", "space", "a")
            await loaded(app, pilot)
            assert "Skipped 1" in str(app.notice.content)
            assert len(app.project.entries) == 1
            monkeypatch.setattr(app.data.items[1], "driver", "/invalid")
            await pilot.press("down", "space", "a")
            await loaded(app, pilot)
            assert len(app.project.entries) == 1
            assert app.data.marked == {0, 1, 3} and not app.busy
    asyncio.run(run())
