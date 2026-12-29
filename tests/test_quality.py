# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Synthetic review, rollback, local spelling and bounded preview checks."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import jsonschema
import pytest

from f1radio.cli import main
from f1radio.projects import ProjectEntry
from f1radio.quality import aliases, remove_alias, review_queue, risks, set_alias
from f1radio.recording import Segment
from f1radio.schema import json_schema
from f1radio.transcripts import Caption, Transcript, TranscriptStore, Word

ENTRY = ProjectEntry("f1r1_" + "a" * 64, 2026, "Test", "Race", None, None, "AAA", 1,
                     "2026-03-29T05:14:00Z", "published", "", (), False, None, None, "1" * 64, 10)
ACTIVE = Transcript(ENTRY, 1, 6, (Caption(1, 4, "Gap 2.5 now", (
    Word(1, 1.5, " Gap"), Word(2, 2.5, " 2.5"), Word(3, 4, " now"))),), settings="context=roster")
BEAM = replace(ACTIVE, settings="pass=second context=roster beam_size=5", draft=(Caption(1, 4, "Gap 2.9 now"),))


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "lib"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.models.Clip.download", lambda *a: pytest.fail("unexpected download"))
    return TranscriptStore()


def _json(capsys, *args):
    main([*args, "--json"])
    result = capsys.readouterr()
    assert not result.err and str(Path.cwd()) not in result.out and "private.mp3" not in result.out
    data = json.loads(result.out)
    if isinstance(data, dict) and data.get("schema_version") == 2:
        jsonschema.validate(data, json_schema(data["kind"]))
    return data


def _fails(capsys, *args):
    with pytest.raises(SystemExit) as exc:
        main([*args, "--json"])
    result = capsys.readouterr()
    assert exc.value.code and not result.out and result.err and "\x1b" not in result.err


def test_review_focus_and_cli_accept(capsys, store):
    store.save(ACTIVE)
    store.save(BEAM)
    item, = review_queue(store)
    assert item.transcript == ACTIVE and item.alternatives == (BEAM,)
    assert set(item.reasons) == {"disagreement", "gap", "number"}
    assert (item.start, item.end, item.focus) == (2, 2.5, "2.5")
    assert item.pick().trim == Segment(2.25, 4.25)
    assert item.pick(100, 100).trim == Segment(1, 6)
    assert _json(capsys, "review", "--uncertain") == dict(
        schema_version=2, kind="review_queue", items=[item.to_dict()])
    _fails(capsys, "review", "--accept", BEAM.transcript_id)
    _fails(capsys, "review", "--id", ACTIVE.clip_id, "--accept", BEAM.transcript_id)
    _fails(capsys, "review", "--id", ACTIVE.transcript_id, "--accept", "bad\x1b")
    _fails(capsys, "review", "--id", BEAM.transcript_id, "--accept", ACTIVE.transcript_id)
    assert not store.history(ACTIVE.clip_id)
    result = _json(capsys, "review", "--id", ACTIVE.transcript_id, "--accept", BEAM.transcript_id)
    reviewed = replace(ACTIVE, revision=BEAM.draft)
    assert result == reviewed.to_dict() and store.get(BEAM.transcript_id) == BEAM
    assert not review_queue(store) and store.all() == [reviewed]
    assert review_queue(store, uncertain=False)[0].transcript == reviewed
    with pytest.raises(ValueError, match="changed"):
        item.accept(store, ACTIVE)


@pytest.mark.parametrize("other", [
    replace(BEAM, entry=replace(ENTRY, clip_id="f1r1_" + "b" * 64)),
    replace(BEAM, entry=replace(ENTRY, sha256="2" * 64)),
    replace(BEAM, start=0), replace(BEAM, end=7),
])
def test_foreign_variants_never_compared_or_accepted(store, other):
    store.save(ACTIVE)
    store.save(other)
    items = review_queue(store)
    assert len(items) == 2 and not any(item.alternatives for item in items)
    item = next(i for i in items if i.transcript == ACTIVE)
    with pytest.raises(ValueError, match="same recording"):
        replace(item, alternatives=(other,)).accept(store, other)
    assert store.get(ACTIVE.transcript_id) == ACTIVE


def test_stale_variant_after_new_human_review(store):
    store.save(ACTIVE)
    store.save(BEAM)
    item, = review_queue(store)
    review = store.review(BEAM.transcript_id, [Caption(0, 1, "Corrected")])
    with pytest.raises(ValueError, match="changed"):
        item.accept(store, ACTIVE)
    assert store.all() == [review]


def test_queue_priorities_agreement_and_silence(store):
    clear = store.save(replace(ACTIVE, draft=(Caption(0, 1, "Okay"),)))
    assert not review_queue(store)
    store.save(replace(clear, settings="pass=second beam_size=5", draft=(Caption(0, 1, "Okay!"),)))
    assert not review_queue(store)
    negated = store.save(replace(ACTIVE, start=0, draft=(Caption(0, 1, "Don't box"),)))
    store.save(replace(negated, settings="pass=second beam_size=5"))
    silent = store.save(replace(ACTIVE, start=2, draft=()))
    item, quiet = review_queue(store)
    assert item.reasons == ("negation", "instruction") and item.focus == "Don't"
    assert quiet.reasons == ("no_speech",) and quiet.pick().trim == Segment(2, 6)
    assert quiet.accept(store, silent).revision == ()
    assert [i.transcript for i in review_queue(store)] == [negated]
    assert risks(replace(clear, flags=("low_word_confidence",))) == ("low_word_confidence",)
    text = "Le Claire, gap two point five seconds, plan B next lap on softs"
    assert set(risks(replace(clear, draft=(Caption(0, 1, text),)))) == {
        "number", "name", "gap", "plan", "lap", "compound"}


@pytest.mark.parametrize("text,other,focus", [
    ("Box now", "Don't box now", "Box"), ("Box now", "Box right now", "Box now"),
    ("Box now", "Box now please", "now"), ("Box now", "Box", "now"),
    ("Now", "Go", "Now"),
    ("...", "Go", "..."),
    ("Gap -1.2", "Gap +1.2", "-1.2"),
])
def test_omissions_focus_neighboring_words(store, text, other, focus):
    store.save(replace(ACTIVE, draft=(Caption(1, 2, text),)))
    store.save(replace(BEAM, draft=(Caption(1, 2, other),)))
    item, = review_queue(store)
    assert (item.focus, item.start, item.end) == (focus, 1, 2)
    assert "disagreement" in item.reasons


def test_history_undo_and_current_context(store, capsys):
    key = ACTIVE.transcript_id
    store.save(ACTIVE)
    first = store.review(key, [Caption(0, 2, "Copy")])
    second = store.review(key, [Caption(0, 3, "Hold")])
    assert store.review(key, second.cues) == second
    assert store.history(key) == [first, ACTIVE]
    data = _json(capsys, "transcript", "history", key)
    assert data == dict(schema_version=2, kind="review_history", transcript_id=key,
                        history=[first.to_dict(), ACTIVE.to_dict()])
    _fails(capsys, "transcript", "restore", key, "--history", "0")
    _fails(capsys, "transcript", "restore", key, "--history", "3")
    store._refresh(replace(ACTIVE, lap=17))
    assert _json(capsys, "transcript", "restore", key, "--history", "1") == replace(first, lap=17).to_dict()
    assert store.history(key)[0] == replace(second, lap=17)
    assert store.restore(key) == replace(ACTIVE, lap=17)
    assert store.restore(key, history=1) == replace(first, lap=17)
    assert len(store.versions()) == 1


def test_history_rejects_replaced_snapshot_and_symlink(store, tmp_path):
    key = ACTIVE.transcript_id
    store.save(ACTIVE)
    current = store.review(key, [Caption(0, 2, "Copy")])
    path, = (store.directory / "history" / key).glob("*.json")
    for invalid in (BEAM, replace(ACTIVE, draft=BEAM.draft)):
        path.write_text(json.dumps(invalid.to_dict()))
        with pytest.raises(ValueError, match="does not match"):
            store.restore(key, history=1)
        assert store.get(key) == current
    path.unlink()
    path.symlink_to(tmp_path / "outside.json")
    with pytest.raises(ValueError):
        store.restore(key)
    assert store.get(key) == current and not (tmp_path / "outside.json").exists()


def test_snapshot_write_failure_keeps_current(store, monkeypatch):
    store.save(ACTIVE)

    def fail(*args, **kwargs):
        raise OSError("simulated write failure")

    monkeypatch.setattr(store, "_write", fail)
    with pytest.raises(OSError):
        store.review(ACTIVE.clip_id, BEAM.cues)
    assert store.history(ACTIVE.clip_id) == [] and store.all() == [ACTIVE]


@pytest.mark.parametrize("refresh_first", [True, False])
def test_overlapping_writers_cannot_lose_reviews_or_history(store, monkeypatch, refresh_first):
    store.save(ACTIVE)
    key = ACTIVE.transcript_id
    other = TranscriptStore(store.directory)
    write = store._write
    newer = replace(ACTIVE, lap=11)

    def overlap(*args, **kwargs):
        # Hold the first writer between reading the current version and replacing it.
        with ThreadPoolExecutor(max_workers=1) as pool:
            for func, params in [(other.review, (key, BEAM.cues)), (other._refresh, (newer,)),
                                 (other.save, (BEAM,))]:
                with pytest.raises(ValueError, match="lock"):
                    pool.submit(func, *params).result(timeout=3)
        return write(*args, **kwargs)

    monkeypatch.setattr(store, "_write", overlap)
    if refresh_first:
        store._refresh(newer)
        with pytest.raises(ValueError, match="changed"):
            other._revise(ACTIVE, BEAM.cues)
        other.review(key, BEAM.cues)
    else:
        store.review(key, BEAM.cues)
        other._refresh(newer)
    assert other.versions() == [replace(newer, revision=BEAM.cues)]
    assert other.history(key) == [newer if refresh_first else ACTIVE]


def test_writer_lock_refuses_links(store, tmp_path):
    store.directory.mkdir()
    target = tmp_path / "unrelated"
    (store.directory / ".transcripts.lock").symlink_to(target)
    with pytest.raises(ValueError, match="symbolic"):
        store.save(ACTIVE)
    assert not target.exists()


def test_custom_beam_setting_is_a_normal_primary_draft(store):
    store.save(ACTIVE)
    primary = store.save(replace(BEAM, settings="beam_size=5"))
    os.utime(store._path(ACTIVE.transcript_id), (1, 1))
    store.save(BEAM)
    assert store.all() == [primary]


def test_refresh_preserves_review_priority_and_excludes_other_intervals(store):
    store.save(ACTIVE)
    store.save(BEAM)
    older = store.review(ACTIVE.transcript_id, [Caption(0, 1, "Old review")])
    chosen = store.review(BEAM.transcript_id, [Caption(0, 1, "Chosen review")])
    os.utime(store._path(older.transcript_id), (1, 1))
    outside = [store.save(replace(ACTIVE, start=0)), store.save(replace(ACTIVE, end=7)),
               store.save(replace(ACTIVE, entry=replace(ENTRY, sha256="f" * 64))),
               store.save(replace(ACTIVE, entry=replace(ENTRY, clip_id="f1r1_" + "b" * 64)))]
    before = {r.transcript_id: store._path(r.transcript_id).stat().st_mtime_ns for r in store.versions()}
    assert store._refresh(replace(ACTIVE, lap=22)) == replace(older, lap=22)
    assert replace(chosen, lap=22) in store.all()
    assert all(r in store.all() for r in outside)
    assert store.history(older.transcript_id) == [ACTIVE]
    assert store.history(chosen.transcript_id) == [BEAM]
    assert before == {r.transcript_id: store._path(r.transcript_id).stat().st_mtime_ns for r in store.versions()}


def test_alias_crud_and_no_rewrites(store, capsys):
    store.save(ACTIVE)
    assert _json(capsys, "alias", "list") == dict(schema_version=2, kind="aliases", aliases={})
    assert _json(capsys, "alias", "set", " Le  Claire ", "Leclerc")["aliases"] == {"Le Claire": "Leclerc"}
    assert set_alias(store, "le-claire", "Charles Leclerc") == {"le-claire": "Charles Leclerc"}
    assert aliases(TranscriptStore()) == {"le-claire": "Charles Leclerc"}
    assert _json(capsys, "alias", "remove", "LE CLAIRE")["aliases"] == {}
    assert store.all() == [ACTIVE] and not store.history(ACTIVE.clip_id)
    with pytest.raises(ValueError):
        remove_alias(store, "unknown")
    for spelling in ("", "\n", "evil\x1b", "/private", "file://foo", "x" * 129, "***"):
        with pytest.raises(ValueError):
            set_alias(store, spelling, "test")
    assert not aliases(store)


def test_alias_files_and_import_history_fail_closed(store, capsys, tmp_path):
    store.save(ACTIVE)
    Path("new.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nReview\n")
    Path("linked.srt").symlink_to("new.srt")
    _fails(capsys, "transcript", "import", "linked.srt", "--id", ACTIVE.transcript_id)
    assert store.all() == [ACTIVE]
    outside = tmp_path / "outside"
    outside.mkdir()
    (store.directory / "history").symlink_to(outside, target_is_directory=True)
    _fails(capsys, "transcript", "import", "new.srt", "--id", ACTIVE.transcript_id)
    assert store.all() == [ACTIVE] and not list(outside.iterdir())
    path = store.directory / "aliases.json"
    path.symlink_to(outside / "file")
    _fails(capsys, "alias", "set", "a", "b")
    assert not list(outside.iterdir())
    path.unlink()
    path.write_text('{"hello": "untouched"}')
    _fails(capsys, "alias", "set", "a", "b")
    assert json.loads(path.read_text()) == {"hello": "untouched"}


def test_cancel_suggestion_requires_context(store, capsys):
    draft = (Caption(0, 1, "Cancel the stock"), Caption(1, 2, "stay out"))
    record = store.save(replace(ACTIVE, draft=draft))
    assert _json(capsys, "transcript", "suggest", record.clip_id) == [
        dict(cue=1, text="stock", suggestion="stop")]
    assert store.all() == [record]
    store.review(record.clip_id, draft[:1])
    assert _json(capsys, "transcript", "suggest", record.clip_id) == []
    store.review(record.clip_id, (draft[0], Caption(1, 2, "Copy"), Caption(2, 3, "Stay out")))
    assert _json(capsys, "transcript", "suggest", record.clip_id) == []


def test_verified_bounded_local_playback(store, capsys, monkeypatch):
    frame = bytes.fromhex("fffb9000") + bytes(413)
    Path("private.mp3").write_bytes(frame * 260)
    clip = dict(driver="AAA", date=ENTRY.date, clip_id=ACTIVE.clip_id, timing="published",
                local_path="private.mp3")
    Path("race.json").write_text(json.dumps(dict(year=2026, race="Test", session_type="Race", clips=[clip])))
    Path("draft.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nBox\n")
    _json(capsys, "transcript", "import", "draft.srt", "--timeline", "race.json", "--pick", "1")
    played = []
    monkeypatch.setattr("f1radio.playback.play_segment", lambda path, start, end: played.append((start, end)))
    args = ("review", "--uncertain", "--play", "1", "--timeline", "race.json")
    _json(capsys, *args)
    assert played == [(0.25, 2.75)]
    Path("private.mp3").write_bytes(frame * 259)
    _fails(capsys, *args)
    assert len(played) == 1
