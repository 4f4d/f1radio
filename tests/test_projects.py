# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline edits, round trips and private playback with synthetic MPEG frames."""

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from f1radio import RadioTimeline, Segment, attach_recording
from f1radio.cli import main
from f1radio.projects import Project

FRAME = bytes.fromhex("fffb9000") + bytes(413)
DATE = "2026-03-29T06:14:02.079+01:00"
ID = "f1r1_" + "a" * 64


def save(name, data):
    Path(name).write_text(json.dumps(data), encoding="utf-8")
    return name


def timeline(name="race.json", media="private.mp3", **fields):
    row = dict(driver="AAA", driver_number=5, date=DATE, local_path=media, clip_id=ID)
    row.update(fields)
    return RadioTimeline.from_file(save(name, dict(year=2026, race="Test", session_type="Race",
                                                  clips=[row])))


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("f1radio.cache._cache_dir", tmp_path / "empty-cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    monkeypatch.setattr("f1radio.playback.play_audio", lambda *a: pytest.fail("whole file"))
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_segment", player)
    Path("private.mp3").write_bytes(FRAME * 210)
    return player


def test_cli_order_repeats_multiple_sessions_and_edits(capsys):
    timeline()
    save("qualifying.json", dict(year=2025, race="Test", session_type="Q", clips=[
        dict(driver="BBB", date=DATE, timing="published")]))
    main(["project", "create", "--title", "Cut", "--timeline", "race.json", "--pick", "1",
          "--pick", "1", "--note", "first", "--tag", "start", "--favourite", "-o", "a.json"])
    main(["project", "append", "a.json", "--timeline", "qualifying.json", "--pick", "1", "-o", "b.json"])
    main(["project", "edit", "b.json", "--row", "2", "--tag", "again", "--tag", "end",
          "--no-favourite", "--trim", "1:2", "--note", "", "--title", "Final", "-o", "c.json"])
    main(["project", "reorder", "c.json", "2", "3", "1", "-o", "d.json"])
    assert len(Project.from_file("a.json").entries) == 2
    project = Project.from_file("d.json")
    reprise, quali, first = project.entries
    assert project.title == "Final" and reprise.clip_id == first.clip_id == ID
    assert reprise.trim == Segment(1, 2) and not reprise.favourite and not reprise.note
    assert reprise.tags == ("again", "end") and first.tags == ("start",) and first.favourite
    assert quali.session_type == "Q" and quali.year == 2025 and quali.timing_basis == "published"
    assert first.date == reprise.date == DATE and first.note == "first" and not first.trim
    main(["project", "edit", "d.json", "--row", "1", "--clear-tags", "--clear-trim", "-o", "e.json"])
    main(["project", "remove", "e.json", "3", "-o", "f.json"])
    capsys.readouterr()
    main(["project", "inspect", "f.json", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert len(data["entries"]) == 2 and data["entries"][0]["trim"] is None
    assert data["entries"][0]["tags"] == []
    assert not any(k in json.dumps(data) for k in ("private.mp3", "local_path", "recording_url"))


def test_private_bounded_playback_and_wrong_edition(local, capsys, tmp_path):
    timeline(media=None)
    attached = attach_recording("race.json", "private.mp3", segments={1: Segment(1, 4)})
    bound = RadioTimeline.from_file(save("bound.json", attached))
    portable = RadioTimeline.from_file(save("shared.json", bound.portable_dict()))
    project = Project("Cuts")
    pick = project.add(portable, portable.clips[0], trim=Segment(2, 3))
    assert pick.segment == Segment(1, 4) and pick.sha256 == bound.recording.sha256
    for interval in (Segment(0, 2), Segment(2, 4.1)):
        with pytest.raises(ValueError, match="inside"):
            replace(pick, trim=interval)
    project.save("cuts.json")
    assert project.resolve([portable])[0].status == "missing"
    match, = project.resolve([bound])
    assert match.source.path == str(tmp_path / "private.mp3")
    assert (match.source.start, match.source.end) == (2, 3)
    local.assert_not_called()
    cmd = ["project", "resolve", "cuts.json", "--timeline", "bound.json", "--play", "1", "--json"]
    main(cmd)
    local.assert_called_once_with(match.source.path, 2, 3)
    output = capsys.readouterr().out
    assert json.loads(output)["entries"][0]["status"] == "ready" and "private" not in output
    Path("changed.mp3").write_bytes(FRAME * 209 + FRAME[:-1] + b"x")
    Path("changed.mp3").replace("private.mp3")
    assert match.source is None
    result, = project.resolve([RadioTimeline.from_file("bound.json")])
    assert result.status == "mismatched" and result.source is None
    with pytest.raises(SystemExit):
        main(cmd)
    assert local.call_count == 1


def test_trimmed_individual_mp3_and_private_report(local, capsys, tmp_path, monkeypatch):
    timeline()
    main(["project", "create", "--title", "Repeat", "--timeline", "race.json", "--pick", "1",
          "--trim", "0.5:1.25", "-o", "trimmed.json", "--json"])
    assert json.loads(capsys.readouterr().out)["kind"] == "project"
    cmd = ["project", "resolve", "trimmed.json", "--timeline", "race.json", "--no-cache", "--json"]
    main(cmd)
    output = capsys.readouterr().out
    assert json.loads(output)["kind"] == "project_resolution"
    assert not any(value in output for value in ("private.mp3", str(tmp_path), "path", "url"))
    local.assert_not_called()
    main(cmd + ["--play", "1"])
    local.assert_called_once_with(str(tmp_path / "private.mp3"), 0.5, 1.25)
    player = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", player)
    main(["project", "edit", "trimmed.json", "--row", "1", "--clear-trim", "-o", "full.json"])
    assert "Saved full.json (1 pick)" in capsys.readouterr().out
    main(["project", "resolve", "full.json", "--timeline", "race.json", "--play", "1"])
    player.assert_called_once_with(str(tmp_path / "private.mp3"))


def test_only_exact_id_or_verified_fingerprint(monkeypatch):
    original = timeline()
    p = Project()
    pick = p.add(original, original.clips[0], trim=Segment(0, 1))
    other_id = "f1r1_" + "b" * 64
    Path("copy.mp3").write_bytes(Path("private.mp3").read_bytes())
    renamed = timeline("other.json", "copy.mp3", clip_id=other_id, driver="BBB")
    assert p.resolve([renamed])[0].status == "ready"
    assert p.resolve([original, original])[0].status == "ready"
    assert p.resolve([original, renamed])[0].source.path == str(Path("private.mp3").resolve())
    duplicate = timeline("duplicate.json", "copy.mp3")
    ambiguous, = p.resolve([original, duplicate])
    assert ambiguous.status == "ambiguous" and ambiguous.source is None
    with pytest.raises(ValueError, match="beyond"):
        replace(pick, trim=Segment(0, 20))
    Path("private.mp3").write_bytes(FRAME * 209)
    assert p.resolve([timeline()])[0].status == "mismatched"
    # Same driver, timestamp and path alone give no evidence.
    assert p.resolve([timeline(clip_id=other_id)])[0].status == "missing"
    p.entries[0] = replace(pick, sha256=None, duration_seconds=None, session_key=123)
    cached = Mock(return_value=[timeline()])
    monkeypatch.setattr("f1radio.bindings.cached_timelines", cached)
    assert p.resolve(use_cache=False)[0].status == "missing"
    cached.assert_not_called()
    assert p.resolve()[0].status == "ready"
    cached.assert_called_once_with({123}, set())
    p.entries[0] = replace(p.entries[0], trim=Segment(0, 100))
    assert p.resolve()[0].status == "mismatched"


def test_cannot_upgrade_segment_to_whole_file_or_expand_it():
    timeline(media=None)
    bound = RadioTimeline.from_file(save("bound.json", attach_recording(
        "race.json", "private.mp3", segments={1: Segment(1, 2)})))
    project = Project()
    entry = project.add(bound, bound.clips[0])
    full = timeline("individual.json")
    for segment in (None, Segment(0, 3)):
        project.entries[0] = replace(entry, segment=segment)
        result, = project.resolve([bound, full])
        assert result.status == "mismatched" and result.source is None
    project.entries[0] = entry
    assert project.resolve([full])[0].status == "mismatched"


@pytest.mark.parametrize("edit", [
    {"local_path": "/bad.mp3"}, {"recording_url": "https://invalid/"}, {"audio": "bytes"},
    {"clip_id": "fake"}, {"date": "2026-01-01"}, {"driver_number": True}, {"session_key": False},
    {"archive_key": "../file"}, {"favourite": 1}, {"tags": "one"}, {"tags": [""]},
    {"trim": {"start_seconds": 0, "end_seconds": float("inf")}}, {"segment": []},
    {"sha256": "no"}, {"duration_seconds": True}, {"timing_basis": "unknown"},
    {"note": "https://invalid/private.mp3"}, {"note": "See /tmp/private.mp3"}, {"driver": "\x1b[31m"},
    {"note": "media/private.mp3"},
])
def test_reject_untrusted_fields(edit):
    source = timeline()
    project = Project()
    project.add(source, source.clips[0])
    data = project.to_dict()
    data["entries"][0].update(edit)
    with pytest.raises(ValueError):
        Project.from_file(save("bad.json", data))


def test_schema_and_exclusive_output():
    p = Project()
    p.save("draft.json")
    for edit in (dict(schema_version=True), dict(schema_version=2), dict(kind="timeline"),
                 dict(entries={}), dict(title=""), dict(path="other.json")):
        with pytest.raises(ValueError):
            Project.from_file(save("bad.json", dict(p.to_dict(), **edit)))
    Path("duplicate.json").write_text('{"kind":"project","kind":"project"}')
    with pytest.raises(ValueError, match="Duplicate"):
        Project.from_file("duplicate.json")
    with pytest.raises(FileExistsError):
        Project("Other").save("draft.json")
    assert Project.from_file("draft.json") == p
    Path("alias.json").symlink_to("gone.json")
    with pytest.raises(FileExistsError):
        p.save("alias.json")
    assert not Path("gone.json").exists()
    for args in (["reorder", "draft.json", "1"], ["remove", "draft.json", "0"],
                 ["edit", "draft.json", "--row", "1", "--tag", "bad"]):
        with pytest.raises(SystemExit):
            main(["project", *args, "-o", "out.json"])
        assert not Path("out.json").exists()
