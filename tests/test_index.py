# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Local SQLite index lifecycle with synthetic text and a deterministic encoder."""

from __future__ import annotations

import json
import os
import sys
from contextlib import closing
from dataclasses import replace

import jsonschema
import pytest

from f1radio.cli import main
from f1radio.index import indexed_windows, sync_index
from f1radio.projects import ProjectEntry
from f1radio.quality import set_alias
from f1radio.schema import json_schema
from f1radio.transcripts import Caption, Transcript, TranscriptStore

sqlite3 = pytest.importorskip("sqlite3")

ENTRY = ProjectEntry(
    "f1r1_" + "a" * 64, 2026, "Test", "Race", None, None, "AAA", 5,
    "2026-03-29T06:14:02+01:00", "published", "", (), False, None, None, "a" * 64, 50,
)
RECORD = Transcript(ENTRY, 5, 10, (Caption(0, 1, "Stay"), Caption(1, 2, "OUT!")))
OTHER = Transcript(ENTRY, 10, 15, (Caption(0, 1, "Rain"),))
RULES = ".f1radio-rules.sqlite3"
HYBRID = ".f1radio-hybrid.sqlite3"


class Encoder:
    key = "test-model-v1"
    dimension = 2

    def __init__(self):
        self.inputs = []

    def encode(self, texts):
        self.inputs.extend(texts)
        return [[3, 4] + [0] * (self.dimension - 2) for _ in texts]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    library = TranscriptStore(tmp_path / "private #20 café")
    monkeypatch.setenv("F1RADIO_LIBRARY", str(library.directory))
    return library


def test_contiguous_windows_keep_timing_and_verbatim_text(store):
    cues = (
        Caption(0.2, 2.5, "Hold,\nplease."),
        Caption(1, 1.5, "Oh"),
        Caption(2.5, 3, "café!"),
        Caption(3, 4, "now."),
        Caption(7, 8, "Reset"),
        Caption(8, 24, "Long cue."),
    )
    current = store.save(Transcript(ENTRY, 5, 30, cues))
    windows = indexed_windows(store, store.all())
    assert all(w.transcript_id == current.transcript_id and w.vector is None for w in windows)
    assert [(w.start, w.end, w.text) for w in windows] == [
        (0.2, 2.5, "Hold,\nplease."), (0.2, 2.5, "Hold,\nplease. Oh"),
        (0.2, 3, "Hold,\nplease. Oh café!"), (1, 1.5, "Oh"),
        (1, 3, "Oh café!"), (1, 4, "Oh café! now."),
        (2.5, 3, "café!"), (2.5, 4, "café! now."), (3, 4, "now."),
        (7, 8, "Reset"), (8, 24, "Long cue."),
    ]
    assert windows == indexed_windows(store, store.all())
    store.save(Transcript(ENTRY, 8.3, 8.6, (Caption(0, 0.3, "Decimal"),)))
    fractional, = [w for w in indexed_windows(store, store.all()) if w.text == "Decimal"]
    assert fractional.end == 8.6 - 8.3


def test_incremental_update_edits_restore_and_pruning(store, monkeypatch):
    store.save(RECORD)
    store.save(OTHER)
    report = sync_index()
    assert (report["updated"], report["transcripts"], report["windows"]) == (2, 2, 4)
    path = store.directory / RULES
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    assert sync_index(store)["updated"] == 0
    original = store.directory / (RECORD.transcript_id + ".json")
    previous = original.stat()
    store.review(RECORD.transcript_id, [Caption(1, 2, "Box")])
    os.utime(original, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert sync_index(store)["updated"] == 1
    assert {w.text for w in indexed_windows(store, store.all())} == {"Box", "Rain"}
    store.restore(RECORD.transcript_id)
    assert sync_index(store)["updated"] == 1
    store._refresh(replace(OTHER, team="New team"))
    assert sync_index(store)["updated"] == 1
    monkeypatch.setattr("f1radio.index._MAX_CUES", 1)
    changed = sync_index(store)
    assert (changed["updated"], changed["windows"]) == (2, 3)
    original.unlink()
    pruned = sync_index(store)
    assert (pruned["removed"], pruned["windows"], pruned["updated"]) == (1, 1, 0)
    assert store.all() == [replace(OTHER, team="New team")]
    assert sync_index(store, rebuild=True)["updated"] == 1
    (store.directory / (OTHER.transcript_id + ".json")).unlink()
    assert indexed_windows(store, store.all()) == []
    assert sync_index(store)["windows"] == 0


def test_reviewed_variant_and_silence(store):
    store.save(RECORD)
    assert sync_index(store)["windows"] == 3
    other = store.save(replace(RECORD, settings="prompt-hash", revision=()))
    report = sync_index(store)
    assert (report["transcripts"], report["windows"], report["removed"]) == (1, 0, 1)
    assert indexed_windows(store, store.all()) == []
    store.review(other.transcript_id, [Caption(1, 3, "Radio check")])
    hit, = indexed_windows(store, store.all())
    assert hit.transcript_id == other.transcript_id and hit.text == "Radio check"


def test_vectors_incremental_alias_model_dimension_and_rebuild(store):
    store.save(RECORD)
    store.save(OTHER)
    model = Encoder()
    windows = indexed_windows(store, store.all(), embedder=model)
    assert len(model.inputs) == 4
    assert all(w.vector == pytest.approx((0.6, 0.8)) for w in windows)
    model.inputs.clear()
    assert sync_index(store)["backend"] == "rules"
    assert indexed_windows(store, store.all(), embedder=model) == windows
    assert not model.inputs
    store.review(OTHER.transcript_id, [Caption(1, 2, "Norriss")])
    assert sync_index(store, embedder=model)["updated"] == 1
    assert len(model.inputs) == 1
    set_alias(store, "Norriss", "Norris")
    model.inputs.clear()
    assert sync_index(store, embedder=model)["updated"] == 2
    assert len(model.inputs) == 4 and any("norris" in t.casefold() and "norriss" not in t.casefold()
                                         for t in model.inputs)
    assert "Norriss" in [w.text for w in indexed_windows(store, store.all(), embedder=model)]
    assert sync_index(store, embedder=model)["updated"] == 0
    model.key = "test-model-v2"
    assert sync_index(store, embedder=model)["updated"] == 2
    model.dimension = 3
    assert sync_index(store, embedder=model)["updated"] == 2
    assert all(len(w.vector) == 3 for w in indexed_windows(store, store.all(), embedder=model))
    assert sync_index(store, embedder=model, rebuild=True)["updated"] == 2
    assert (store.directory / HYBRID).exists() and (store.directory / RULES).exists()


def test_batched_vectors_follow_document_and_cue_order(store):
    class Increasing(Encoder):
        def encode(self, texts):
            assert len(texts) <= 32
            start = len(self.inputs)
            self.inputs.extend(texts)
            return [[1, start + i] for i in range(len(texts))]

    store.save(RECORD)
    store.save(Transcript(ENTRY, 10, 50, tuple(Caption(i, i + 1, f"Lap {i}") for i in range(40))))
    model = Increasing()
    windows = indexed_windows(store, store.all(), embedder=model)
    assert len(model.inputs) == len(windows) == 120
    for n, window in enumerate(windows):
        assert window.vector[1] / window.vector[0] == pytest.approx(n)


def test_failed_encoding_cannot_commit_config_or_pruning(store):
    store.save(RECORD)
    store.save(OTHER)
    model = Encoder()
    sync_index(store, embedder=model)
    (store.directory / (OTHER.transcript_id + ".json")).unlink()
    bad = Encoder()
    bad.key = "changed"
    bad.encode = lambda texts: [[float("nan"), 0]] * len(texts)
    with pytest.raises(ValueError, match="finite"):
        sync_index(store, embedder=bad)
    old = sync_index(store, embedder=model)
    assert (old["removed"], old["updated"]) == (1, 0)


def test_corrupt_cached_fields_recomputed_even_if_revision_matches(store):
    store.save(RECORD)
    store.save(OTHER)
    model = Encoder()
    original = indexed_windows(store, store.all(), embedder=model)
    model.inputs.clear()
    with closing(sqlite3.connect(store.directory / HYBRID)) as db, db:
        db.execute("UPDATE documents SET quotes='[]', vectors=x'00' WHERE id=?", (OTHER.transcript_id,))
    assert indexed_windows(store, store.all(), embedder=model) == original
    assert len(model.inputs) == 1


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_no_writes_through_cache_links(store, suffix):
    store.save(RECORD)
    other = store.directory / "keep.txt"
    other.write_bytes(b"unrelated")
    try:
        (store.directory / (RULES + suffix)).symlink_to(other)
    except OSError:
        pytest.skip("Creating symlinks is unavailable")
    with pytest.raises(ValueError, match="links"):
        sync_index(store, rebuild=True)
    assert other.read_bytes() == b"unrelated"


def test_refuse_unrelated_database_and_invalid_options(store, monkeypatch):
    store.save(RECORD)
    with closing(sqlite3.connect(store.directory / RULES)) as db:
        db.execute("CREATE TABLE unrelated (id TEXT)")
    original = (store.directory / RULES).read_bytes()
    with pytest.raises(ValueError, match="Unrecognized"):
        sync_index(store, rebuild=True)
    assert (store.directory / RULES).read_bytes() == original
    with pytest.raises(ValueError, match="boolean"):
        sync_index(store, rebuild=1)
    with pytest.raises(ValueError, match="stable key"):
        sync_index(store, embedder=object())
    monkeypatch.setitem(sys.modules, "sqlite3", None)
    with pytest.raises(ValueError, match="SQLite"):
        sync_index(store)


def test_cli_status_is_read_only_and_reports_no_text_or_paths(store, capsys):
    args = ["--library", str(store.directory), "--offline", "--json"]

    def cli(action):
        main(["index", action, *args])
        captured = capsys.readouterr()
        assert captured.err == "" and str(store.directory) not in captured.out
        assert "Stay" not in captured.out and "OUT!" not in captured.out
        report = json.loads(captured.out)
        jsonschema.validate(report, json_schema("index_status"))
        assert report["action"] == action
        return report

    assert cli("status") == dict(
        schema_version=2, kind="index_status", action="status", state="missing",
        backend="rules", dimension=0, transcripts=0, windows=0, updated=0, removed=0, bytes=0,
    )
    assert indexed_windows(None, []) == [] and not store.directory.exists()
    store.save(RECORD)
    assert cli("update")["updated"] == 1
    assert cli("status")["state"] == "current"
    before = (store.directory / RULES).read_bytes()
    store.review(RECORD.transcript_id, [])
    status = cli("status")
    assert (status["state"], status["windows"], status["updated"]) == ("stale", 3, 0)
    assert (store.directory / RULES).read_bytes() == before
    assert cli("rebuild")["windows"] == 0
    main(["index", "status"])
    assert "rules index current" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["index", "update", "--model-dir", str(store.directory / "absent"), *args])
    output = capsys.readouterr()
    assert not output.out and "MiniLM" in output.err
    assert not (store.directory / HYBRID).exists()


def test_cli_model_status_does_not_encode_or_refresh(store, monkeypatch, capsys):
    store.save(RECORD)
    encoder = Encoder()
    monkeypatch.setattr("f1radio.embeddings.MiniLM", lambda path: encoder)

    def cli(action):
        main(["index", action, "--model-dir", "local", "--json"])
        report = json.loads(capsys.readouterr().out)
        jsonschema.validate(report, json_schema("index_status"))
        assert report["backend"] == "hybrid" and report["dimension"] == 2
        return report

    assert cli("update")["updated"] == 1
    assert encoder.inputs == ["Stay", "Stay OUT!", "OUT!"]
    encoder.inputs.clear()
    encoder.key = "new-model"
    assert cli("status")["state"] == "stale" and not encoder.inputs
    assert cli("update")["updated"] == 1 and len(encoder.inputs) == 3
    assert not (store.directory / RULES).exists()
