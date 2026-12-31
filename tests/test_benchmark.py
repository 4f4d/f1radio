# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Fictional calls and independent labels, with no audio or model downloads."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from f1radio.benchmark import run_benchmark
from f1radio.cli import main
from f1radio.projects import ProjectEntry
from f1radio.transcripts import Caption, Transcript, TranscriptStore, Word


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "default"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))


@pytest.fixture
def inputs(tmp_path):
    def write(**rows):
        path = tmp_path / "labels.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path

    return write


@pytest.fixture
def library(tmp_path):
    store = TranscriptStore(tmp_path / "library")
    entry = ProjectEntry(
        "f1r1_" + "a" * 64, 2026, "Test", "Race", None, None, "AAA", 5,
        "2026-03-29T06:14:02+01:00", "published", "", (), False, None, None, "a" * 64, 30,
    )
    draft = store.save(Transcript(entry, 0, 8, (Caption(1, 3, "Box this lap"),)))
    record = store.review(draft.transcript_id, (Caption(1, 3, "Stay out"),))
    return store, record


def test_counts_and_independent_polarity_labels(inputs, tmp_path):
    fixture = inputs(names=["De Test", "Test", "Étoile"], speech=[
        dict(reference="De Test, box in twenty-two laps", text="de TEST, box in 22 laps!",
             phrases=["box in"], commands=["pit_in"]),
        dict(reference="Étoile, do not box, gap 1.2", text="Test, box, gap 12",
             phrases=["do not box"], commands=["stay_out"]),
        dict(reference="", text="Test Test", commands=[]),
        dict(reference="Cancel the stop", text="Cancel the stock", commands=["cancel_stop"]),
        dict(reference="Box if it rains", text="Box if it rains", commands=["conditional_pit"]),
    ])
    report = run_benchmark(fixture)
    assert not (tmp_path / "default").exists()
    assert report["storage_bytes"] == 0
    assert report["elapsed_seconds"] >= 0
    assert report["kind"] == "benchmark" and report["schema_version"] == 2
    speech = report["speech"]
    assert speech["samples"] == 5 and speech["exact"] == 2
    assert speech["edit_words"] == 7 and speech["reference_words"] == 19
    assert speech["word_error_rate"] == pytest.approx(7 / 19)
    assert speech["names"] == dict(correct=1, expected=2, insertions=3, precision=0.25, recall=0.5)
    assert speech["numbers"] == dict(correct=1, expected=2, insertions=1, precision=0.5, recall=0.5)
    assert speech["commands"] == dict(correct=3, expected=5, reversed=1)
    assert speech["phrases"] == dict(correct=1, expected=2)
    assert report["retrieval"]["recall_at_3"] is None
    assert report["timing"] == dict(transcripts=0, words=0, timed_words=0, coverage=None,
                                    recovered=0, unresolved=0)


def test_draft_even_after_review_and_silence(inputs, library, tmp_path):
    store, record = library
    fixture = inputs(speech=[dict(id=record.clip_id, reference="Box this lap"),
                             dict(text="", reference=""), dict(text="", reference="étoile lap 4")],
                     names=["E\u0301toile"])
    (store.directory / "unrelated.json").write_text("{}", encoding="utf-8")
    report = run_benchmark(fixture, store=store)
    assert report["storage_bytes"] == (store.directory / (record.transcript_id + ".json")).stat().st_size
    assert str(tmp_path) not in json.dumps(report)
    speech = report["speech"]
    assert speech["exact"] == 2 and speech["edit_words"] == 3
    assert speech["names"]["recall"] == 0 and speech["names"]["precision"] is None
    assert store.get(record.transcript_id).text == "Stay out"


def test_ranked_active_text_by_clip_transcript_quote_and_no_answer(inputs, library):
    store, record = library
    fixture = inputs(queries=[
        dict(query="Stay out", id=record.transcript_id),
        dict(query="Stay out", id=record.clip_id),
        dict(query="Stay out", text="stay OUT!", commands=["stay_out"]),
        dict(query="Stay out", text="stay outside", commands=["pit_in"]),
        dict(query="Stay out", no_answer=True),
        dict(query="zqxyunrelated", no_answer=True),
    ])
    report = run_benchmark(fixture, store=store)
    assert report["backend"] == "rules"
    assert report["retrieval"] == dict(answerable=4, top_1=3, top_3=3, recall_at_3=0.75,
                                       no_answer=2, false_positives=1, false_positive_rate=0.5,
                                       reversed_top_1=1, categories={})
    assert report["storage_bytes"] > (store.directory / (record.transcript_id + ".json")).stat().st_size
    for private in ("Stay out", "zqxyunrelated", record.clip_id, record.transcript_id):
        assert private not in json.dumps(report)


def test_top_three_and_hybrid(inputs, library):
    store, record = library
    for char, text in (("b", "Delta"), ("c", "Bravo")):
        entry = replace(record.entry, clip_id="f1r1_" + char * 64, sha256=char * 64)
        store.save(Transcript(entry, 0, 8, (Caption(1, 3, text),)))

    class SyntheticEncoder:
        key = "two-dimensional-control"
        dimension = 2

        def encode(self, texts):
            vectors = {"pace": (1, 0), "Delta": (1, 0), "Bravo": (3, 1), "Stay out": (4, 3)}
            return [vectors[text] for text in texts]

    fixture = inputs(queries=[dict(query="pace", text="Stay out")])
    assert run_benchmark(fixture, store=store)["retrieval"]["top_3"] == 0
    report = run_benchmark(fixture, store=store, embedder=SyntheticEncoder())
    assert report["backend"] == "hybrid"
    results = report["retrieval"]
    assert results["top_1"] == 0 and results["top_3"] == 1
    assert results["false_positive_rate"] is None


def test_category_breakdown_and_recovered_timing_coverage(inputs, library):
    store, record = library
    original = store.get(record.transcript_id)
    entry = replace(original.entry, clip_id="f1r1_" + "d" * 64, sha256="d" * 64)
    timed = store.save(Transcript(
        entry, 0, 8,
        (Caption(1, 3, "Stay out", (
            Word(1.0, 1.4, "Stay "), Word(1.4, 1.6, "out"),
        )),),
        flags=("word_timing_recovered",),
    ))
    fixture = inputs(
        speech=[dict(id=timed.transcript_id, reference="Stay out")],
        queries=[
            dict(query="Stay out", id=record.transcript_id, category="pit calls"),
            dict(query="Stay out", text="phrase absent from the library", category="pit calls"),
            dict(query="box this lap", no_answer=True),
        ],
    )
    report = run_benchmark(fixture, store=store)
    assert report["retrieval"]["categories"] == {
        "pit calls": dict(answerable=2, top_1=1, top_3=1, recall_at_3=0.5)
    }
    assert report["timing"] == dict(
        transcripts=1, words=2, timed_words=2, coverage=1.0, recovered=1, unresolved=0
    )


def test_unresolved_timing_is_not_counted_as_recovered(inputs, library):
    store, record = library
    original = store.get(record.transcript_id)
    entry = replace(original.entry, clip_id="f1r1_" + "e" * 64, sha256="e" * 64)
    unresolved = store.save(replace(original, entry=entry, flags=("invalid_word_timing",)))
    report = run_benchmark(inputs(speech=[
        dict(id=unresolved.transcript_id, reference="Box this lap")
    ]), store=store)
    assert report["timing"] == dict(
        transcripts=1, words=3, timed_words=0, coverage=0.0, recovered=0, unresolved=1
    )


@pytest.mark.parametrize("rows", [
    {}, dict(speech=[]), dict(speech={}), dict(speech=[None]),
    dict(speech=[dict(reference="", id="missing")]),
    dict(speech=[dict(reference="", id="missing", text="")]),
    dict(speech=[dict(reference="", text="", commands=["unknown"])]),
    dict(speech=[dict(reference="", text="", phrases=["box"])]),
    dict(speech=[dict(reference="", text="")], names=["Test", "TEST"]),
    dict(queries=[dict(query="box", no_answer=1)]),
    dict(queries=[dict(query="box", no_answer=True, text="box")]),
    dict(queries=[dict(query="box", id="absent")]),
    dict(queries=[dict(query="box", text=" ")]),
    dict(queries=[dict(query="box", no_answer=True, commands=[])]),
])
def test_bad_annotations_are_errors(rows, inputs, library):
    with pytest.raises(ValueError):
        run_benchmark(inputs(**rows), store=library[0])


def test_unknown_or_ambiguous_targets_do_not_inflate_scores(inputs, library):
    store, record = library
    with pytest.raises(ValueError, match="populated"):
        run_benchmark(inputs(queries=[dict(query="box", no_answer=True)]))
    store.save(replace(record, start=10, end=15))
    with pytest.raises(ValueError, match="Multiple"):
        run_benchmark(inputs(queries=[dict(query="box", id=record.clip_id)]), store=store)


def test_cli_human_and_machine(inputs, library, capsys):
    store, record = library
    fixture = inputs(speech=[dict(id=record.transcript_id, reference="Box this lap")])
    options = ["benchmark", str(fixture), "--library", str(store.directory)]
    main(options)
    output = capsys.readouterr().out
    assert "Exact drafts 1/1" in output and "precision n/a" in output
    main(options + ["--json"])
    assert json.loads(capsys.readouterr().out)["speech"]["exact"] == 1


def test_cli_invalid_fixture_is_stderr_only(inputs, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["benchmark", str(inputs(speech=[])), "--json"])
    output = capsys.readouterr()
    assert exc.value.code == 1 and not output.out
    assert "at least one" in output.err
