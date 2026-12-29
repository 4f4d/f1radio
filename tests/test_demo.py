# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise the offline demo through the same entry point as the console script."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

import pytest

from f1radio import Project, TranscriptStore, parse_subtitles, radio_conversations, review_queue
from f1radio.cli import main


def forbidden(*args, **kwargs):
    pytest.fail("Demo attempted to access the network, media, a model or the session catalog")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "private"))
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr("f1radio.cache.get_cache_dir", forbidden)
    monkeypatch.setattr("f1radio.bindings.cached_timelines", forbidden)
    monkeypatch.setattr(Project, "resolve", forbidden)
    monkeypatch.setattr("f1radio.playback.Preview.play", forbidden)
    monkeypatch.setattr("f1radio.embeddings.MiniLM", forbidden)


@pytest.mark.parametrize("tty", [False, True])
def test_demo_base_install_is_temporary_and_plain(tty, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: tty)
    for name in ("f1radio.tui", "textual", "rich", "playsound3", "whisper", "onnxruntime"):
        monkeypatch.setitem(sys.modules, name, None)
    main(["demo"])
    out, err = capsys.readouterr()
    assert not err and "\x1b" not in out
    assert "5 fictional calls" in out
    assert 'Literal search for "save fuel"  (1)' in out
    assert 'Ranked search for "save fuel"  (2, offline rules)' in out
    assert "Lift and coast through six.  [fuel_saving]" in out
    assert "Cancel the stop." in out and "Cancel the stock." in out
    assert "0.0-2.5s  BBB" in out and "2.5-5.0s  AAA" in out
    assert "f1radio demo --output" in out
    assert not list(tmp_path.iterdir())


def test_saved_demo_reopens_as_standard_library_project_and_captions(tmp_path, capsys):
    main(["demo", "--output", "sample"])
    assert "Saved drafts/, fuel.json and fuel.srt in sample" in capsys.readouterr().out
    root = Path("sample")
    assert {p.name for p in root.iterdir()} == {"drafts", "fuel.json", "fuel.srt"}
    store = TranscriptStore(root / "drafts")
    assert len(store.all()) == 5 and len(store.versions()) == 6
    assert len(radio_conversations(store=store)) == 2
    assert len(review_queue(store)[0].alternatives) == 1
    assert all(str(tmp_path) not in p.read_text() for p in root.rglob("*") if p.is_file())
    project = Project.from_file(root / "fuel.json")
    assert [entry.driver for entry in project.entries] == ["BBB", "AAA"]
    srt = (root / "fuel.srt").read_text()
    assert [(cue.start, cue.end, cue.text) for cue in parse_subtitles(srt, "srt")] == [
        (0, 2.5, "Lift and coast through six."), (2.5, 5, "Save fuel into the hairpin."),
    ]
    main(["search", "save fuel", "--semantic", "--library", "sample/drafts", "--json"])
    result = json.loads(capsys.readouterr().out)
    assert result["kind"] == "ranked_results" and len(result["hits"]) == 2
    main(["subtitles", "sample/fuel.json", "--clock", "project", "--library", "sample/drafts",
          "--format", "srt", "-o", "again.srt"])
    assert Path("again.srt").read_text() == srt


def test_failed_copy_removes_only_its_own_partial_export(monkeypatch, capsys, tmp_path):
    original = Path.read_bytes

    def fail_last_file(path):
        if path.name == "fuel.srt":
            assert Path("sample/fuel.json").is_file()
            raise OSError("copy failed")
        return original(path)

    neighbor = tmp_path / "fuel.json"
    neighbor.write_text("keep")
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", fail_last_file)
        with pytest.raises(SystemExit, match="1"):
            main(["demo", "--output", "sample"])
    out, err = capsys.readouterr()
    assert not out and "copy failed" in err
    assert list(tmp_path.iterdir()) == [neighbor] and neighbor.read_text() == "keep"
    main(["demo", "--output", "sample"])
    assert Path("sample/fuel.srt").is_file()


@pytest.mark.parametrize("kind", ["file", "directory", "empty", "symlink", "dangling"])
def test_existing_output_is_never_reused(kind, tmp_path, capsys):
    target = tmp_path / "destination"
    if kind == "file":
        target.write_text("keep")
    elif kind in ("directory", "empty"):
        target.mkdir()
        if kind == "directory":
            (target / "fuel.srt").write_text("keep")
    else:
        if kind == "symlink":
            Path("other").mkdir()
        target.symlink_to(tmp_path / "other", target_is_directory=True)
    before = list(tmp_path.rglob("*"))
    with pytest.raises(SystemExit, match="1"):
        main(["demo", "-o", str(target)])
    assert "Choose a new demo directory" in capsys.readouterr().err
    assert list(tmp_path.rglob("*")) == before
    assert all(path.read_text() == "keep" for path in before if path.is_file())


def test_demo_browser_is_optional_and_interactive(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="1"):
        main(["demo", "--tui"])
    assert "interactive terminal" in capsys.readouterr().err
    monkeypatch.delitem(sys.modules, "f1radio.tui", raising=False)
    monkeypatch.setitem(sys.modules, "textual", None)
    with pytest.raises(SystemExit, match="1"):
        main(["demo", "--tui"])
    assert "f1radio[tui]" in capsys.readouterr().err


def test_demo_browser_opens_speech_and_skips_private_catalog(monkeypatch, tmp_path):
    from textual.widgets import Static

    from f1radio.tui import ProjectScreen, RadioApp

    async def explore(app):
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert app.offline and app.screen.phrase.value == "save fuel"
            assert len(app.screen.hits) == 1
            await pilot.press("f2")
            assert len(app.screen.hits) == 2
            await pilot.press("p")
            assert "no audio" in str(app.screen.query_one("#speech-status", Static).content)
            await pilot.press("a", "c", "o", "s", "p")
            assert isinstance(app.screen, ProjectScreen) and len(app.project.entries) == 1
            assert "no audio" in str(app.screen.query_one("#project-status", Static).content)
            await pilot.press("escape", "f3")
            assert app.screen.view == "Review" and app.screen.hits[0].text == "stop"
            await pilot.press("v", "right", "p")
            assert "no audio" in str(app.screen.query_one("#speech-status", Static).content)
            await pilot.press("escape", "f4")
            assert len(app.screen.hits) == 5
            await pilot.press("escape")
            assert not app.is_running

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("f1radio.tui.library", forbidden)
    monkeypatch.setattr(RadioApp, "run", lambda app: asyncio.run(explore(app)))
    main(["demo", "--tui"])
    assert not list(tmp_path.iterdir())
