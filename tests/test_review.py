# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise the offline transcript review commands with synthetic media."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from f1radio.cli import main
from f1radio.recording import Segment, attach_recording
from f1radio.subtitles import parse_subtitles
from f1radio.transcripts import Transcript, TranscriptStore

_FRAME = bytes.fromhex("fffb9000") + bytes(413)
_CLIP = "f1r1_" + "b" * 64
_SRT = """1
00:00:00,100 --> 00:00:00,500
Check the tires

2
00:00:00,500 --> 00:00:01,000
D R S
"""
_PICK = ["--timeline", "race.json", "--pick", "1"]


def _write(name, data):
    Path(name).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "empty"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    Path("private.mp3").write_bytes(_FRAME * 210)
    Path("notes.srt").write_text(_SRT, encoding="utf-8")
    clip = dict(driver="AAA", team="Testing", lap=4, date="2026-03-29T05:14:02+00:00",
                clip_id=_CLIP, local_path="private.mp3", timing="published")
    _write("race.json", dict(year=2026, race="Test", session_type="Race", clips=[clip]))


def _run(*args, library="lib"):
    main(["transcript", *args, "--library", library])


def _json(capsys, *args, library="lib"):
    _run(*args, "--json", library=library)
    result = capsys.readouterr()
    assert not result.err
    assert all(field not in result.out for field in ("private.mp3", "notes.srt", "local_path", str(Path.cwd())))
    return json.loads(result.out)


def _fails(capsys, *args, library="lib"):
    with pytest.raises(SystemExit) as exc:
        _run(*args, library=library)
    assert exc.value.code != 0
    result = capsys.readouterr()
    assert not result.out and result.err and "\x1b" not in result.err
    return result.err


def _manual(capsys):
    return Transcript.from_dict(_json(capsys, "import", "notes.srt", *_PICK))


def test_review_draft_and_restore(capsys):
    assert _json(capsys, "list") == []
    record = _manual(capsys)
    key = record.transcript_id
    assert record.clip_id == _CLIP and record.entry.sha256 and record.start == 0
    assert record.team == "Testing" and record.lap == 4 and record.backend == "manual"
    assert not record.reviewed and _json(capsys, "list") == [record.to_dict()]
    assert _json(capsys, "show", _CLIP) == record.to_dict()
    assert _json(capsys, "suggest", key) == [
        dict(cue=1, text="tires", suggestion="tyres"), dict(cue=2, text="D R S", suggestion="DRS")]
    assert TranscriptStore("lib").get(key) == record
    _json(capsys, "edit", key, "--cue", "1", "--text", "Check the tyres")
    updated = Transcript.from_dict(_json(capsys, "edit", key, "--cue", "2", "--text", "DRS\nopen"))
    assert updated.transcript_id == key and updated.reviewed and updated.draft == record.draft
    assert [cue.text for cue in updated.cues] == ["Check the tyres", "DRS\nopen"]
    _run("show", key)
    shown = capsys.readouterr().out
    assert "DRS open" in shown and "published" in shown and "reviewed" in shown
    _run("show", key, "--draft")
    shown = capsys.readouterr().out
    assert "Check the tires" in shown and "DRS open" not in shown
    assert _json(capsys, "restore", key) == record.to_dict()
    assert TranscriptStore().all() == []


def test_exact_target_and_exclusive_subtitle_exports(capsys):
    record = _manual(capsys)
    key = record.transcript_id
    Path("fix.vtt").write_text("WEBVTT\n\n00:00.250 --> 00:00.750\nBox &amp; pit\n", encoding="utf-8")
    _fails(capsys, "import", "fix.vtt", "--id", _CLIP)
    _fails(capsys, "import", "notes.srt", *_PICK)
    assert TranscriptStore("lib").get(key) == record
    edited = Transcript.from_dict(_json(capsys, "import", "fix.vtt", "--id", key))
    assert edited.draft == record.draft and edited.cues[0].text == "Box & pit"
    for fmt in ("srt", "vtt"):
        path = Path(f"edited.{fmt}")
        assert _json(capsys, "export", key, "-o", str(path)) == edited.to_dict()
        assert parse_subtitles(path.read_text(encoding="utf-8"), fmt) == edited.cues
        _fails(capsys, "export", key, "--draft", "-o", str(path))
        assert parse_subtitles(path.read_text(encoding="utf-8"), fmt) == edited.cues
    _json(capsys, "export", key, "--draft", "-o", "draft.srt")
    assert parse_subtitles(Path("draft.srt").read_text(encoding="utf-8"), "srt") == record.draft
    _fails(capsys, "export", key, "-o", "new.txt")
    _fails(capsys, "export", key, "-o", "new.json", "--draft")
    assert not Path("new.txt").exists() and not Path("new.json").exists()


def test_list_superseded_versions_and_reject_silent_reimport(capsys):
    record = _manual(capsys)
    other = replace(record, model="other", revision=record.draft)
    TranscriptStore("lib").save(other)
    assert _json(capsys, "list") == [other.to_dict()]
    versions = _json(capsys, "list", "--all-versions")
    assert {row["transcript_id"] for row in versions} == {record.transcript_id, other.transcript_id}
    _write("old.json", record.to_dict())
    assert "exists" in _fails(capsys, "import", "old.json")
    assert _json(capsys, "show", record.transcript_id) == record.to_dict()


def test_json_roundtrip_conflicts_and_explicit_corrections(capsys):
    record = _manual(capsys)
    key = record.transcript_id
    edited = _json(capsys, "edit", key, "--cue", "1", "--text", "Box now")
    _json(capsys, "export", key, "-o", "share.json")
    assert json.loads(Path("share.json").read_text(encoding="utf-8")) == edited
    assert _json(capsys, "import", "share.json", library="copy") == edited
    assert _json(capsys, "import", "share.json", *_PICK, library="verified") == edited
    _json(capsys, "restore", key)
    _fails(capsys, "import", "share.json")
    assert TranscriptStore("lib").get(key) == record
    assert _json(capsys, "import", "share.json", "--id", key) == edited
    changed = replace(record, draft=(replace(record.draft[0], text="Another draft"),))
    _write("changed.json", changed.to_dict())
    _fails(capsys, "import", "changed.json", "--id", key)
    altered = replace(record, entry=replace(record.entry, sha256="f" * 64))
    _write("altered.json", altered.to_dict())
    _fails(capsys, "import", "altered.json")
    _fails(capsys, "import", "altered.json", *_PICK, library="another")
    _fails(capsys, "import", "altered.json", "--id", key)
    assert _json(capsys, "list") == [edited]


def test_bounded_manual_import_needs_actual_local_edition(capsys):
    timeline = json.loads(Path("race.json").read_text(encoding="utf-8"))
    del timeline["clips"][0]["local_path"]
    _write("race.json", timeline)
    _fails(capsys, "import", "notes.srt", *_PICK)
    _write("race.json", attach_recording("race.json", "private.mp3", segments={1: Segment(2, 3)}))
    Path("long.srt").write_text(_SRT.replace("01,000", "01,001"), encoding="utf-8")
    _fails(capsys, "import", "long.srt", *_PICK)
    assert _json(capsys, "list") == []
    manual = Transcript.from_dict(_json(capsys, "import", "notes.srt", *_PICK, "--language", "fr"))
    assert (manual.start, manual.end, manual.language) == (2, 3, "fr")
    assert manual.cues[0].start == 0.1
    Path("private.mp3").write_bytes(_FRAME * 209)
    _fails(capsys, "import", "notes.srt", *_PICK, library="changed")
    assert _json(capsys, "list", library="changed") == []


def test_roundtrip_clamps_only_millisecond_rounding(capsys):
    # These 210 MPEG frames last 5.485714… s. SRT rounds the final cue up.
    Path("end.srt").write_text(_SRT.replace("01,000", "05,486"), encoding="utf-8")
    record = Transcript.from_dict(_json(capsys, "import", "end.srt", *_PICK))
    assert record.cues[-1].end == record.duration < 5.486
    key = record.transcript_id
    _json(capsys, "export", key, "-o", "end.vtt")
    reviewed = Transcript.from_dict(_json(capsys, "import", "end.vtt", "--id", key))
    assert reviewed.cues == record.draft
    Path("long.srt").write_text(_SRT.replace("01,000", "05,487"), encoding="utf-8")
    _fails(capsys, "import", "long.srt", "--id", key)
    assert TranscriptStore("lib").get(key) == reviewed


def test_invalid_review_inputs_leave_library_untouched(capsys):
    record = _manual(capsys)
    key = record.transcript_id
    for number, text in [("0", "Box"), ("3", "Box"), ("1", "one\n \ntwo"), ("2", "\x1b[31m")]:
        _fails(capsys, "edit", key, "--cue", number, "--text", text)
    _fails(capsys, "show", "bad\x1b[31m")
    _fails(capsys, "import", "notes.srt")
    _fails(capsys, "import", "notes.srt", "--pick", "1")
    _fails(capsys, "import", "notes.srt", "--timeline", "race.json", "--pick", "0")
    _fails(capsys, "import", "notes.srt", "--language", "fr", "--id", key)
    _fails(capsys, "import", "notes.srt", *_PICK, "--language", "/tmp/private.mp3")
    Path("bad.json").write_text('{"key":1,"key":2}', encoding="utf-8")
    assert "Duplicate" in _fails(capsys, "import", "bad.json")
    with Path("large.srt").open("wb") as stream:
        stream.truncate(8 * 1024 * 1024 + 1)
    assert "8 MiB" in _fails(capsys, "import", "large.srt", "--id", key)
    assert _json(capsys, "list") == [record.to_dict()]
