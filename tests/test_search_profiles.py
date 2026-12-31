# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise local dictionaries across the CLI, Python, index and benchmark."""
import json
from pathlib import Path

import jsonschema
import pytest

import f1radio as f
from f1radio.cli import main


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "drafts"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    store = f.TranscriptStore()
    for i, text in enumerate(("Acqua stagnante alla curva.", "Code amber.", "Lift and coast."), 1):
        entry = f.ProjectEntry(
            f"f1r1_{i:064x}", 2026, "Test", "Race", None, None, f"A{i:02d}", i,
            "2026-03-29T06:14:02+01:00", "published", "", (), False, None, None, f"{i:064x}", 20,
        )
        store.save(f.Transcript(entry, 0, 8, (f.Caption(0, 3, text),)))
    Path("team.json").write_text(json.dumps({"code amber": "save fuel"}))
    return store


def test_local_dictionaries_are_scoped_and_quotes_are_original(library, capsys):
    assert not f.ranked_search("rain")
    main(["search", "rain", "--semantic", "--vocab-language", "it"])
    output = capsys.readouterr().out
    assert "Related to rain via standing water" in output and "Matched  Acqua stagnante" in output
    hit, = f.ranked_search("rain", vocab_language="it")
    assert hit.text == "Acqua stagnante alla curva." and hit.highlights == ("Acqua stagnante",)
    assert not f.ranked_search("rain now", vocab_language="it")
    assert not f.search_transcripts("rain")
    assert not f.ranked_search("rain")
    main(["search", "save fuel", "--semantic", "--dictionary", "team.json", "--json"])
    result = json.loads(capsys.readouterr().out)
    jsonschema.validate(result, f.json_schema("ranked_results"))
    assert {h["text"] for h in result["hits"]} == {"Code amber.", "Lift and coast."}
    assert f.aliases(library) == {}
    source = f.search_transcripts("lift")[0].transcript
    main(["similar", source.clip_id, "--dictionary", "team.json", "--jsonl"])
    assert json.loads(capsys.readouterr().out)["text"] == "Code amber."
    f.set_alias(library, "Code AMBER", "box")
    assert len(f.ranked_search("save fuel", dictionary={"code amber": "save fuel"})) == 1


def test_index_and_benchmark_use_same_dictionary(library, capsys):
    opts = ["--dictionary", "team.json", "--vocab-language", "it", "--json"]
    main(["index", "update", *opts])
    assert json.loads(capsys.readouterr().out)["updated"] == 3
    Path("labels.json").write_text(json.dumps({"queries": [
        {"query": "rain", "text": "acqua stagnante", "category": "weather"},
        {"query": "save fuel", "text": "code amber", "category": "fuel"},
    ]}))
    main(["benchmark", "labels.json", *opts])
    result = json.loads(capsys.readouterr().out)
    jsonschema.validate(result, f.json_schema("benchmark"))
    assert result["retrieval"]["top_3"] == 2
    main(["index", "status", *opts])
    assert json.loads(capsys.readouterr().out)["state"] == "current"
    main(["index", "status", "--json"])
    assert json.loads(capsys.readouterr().out)["state"] == "stale"


@pytest.mark.parametrize("data", ["null", "[]", '{"x":"a","x":"b"}', '{"x":42}', '{"x":"/tmp"}'])
def test_bad_dictionary_does_not_change_library(library, data):
    Path("bad.json").write_text(data)
    with pytest.raises(SystemExit):
        main(["search", "box", "--semantic", "--dictionary", "bad.json"])
    with pytest.raises(SystemExit):
        main(["search", "box", "--dictionary", "team.json"])
    assert not list(library.directory.glob("*.sqlite3"))


@pytest.mark.parametrize(("language", "positive", "negative"), [
    ("de", "In die Box", "Nicht in die Box"),
    ("es", "Entra en boxes", "No entres en boxes"),
    ("it", "Entra ai box", "Non entrare ai box"),
    ("fr", "Rentre aux stands", "Ne rentre pas aux stands"),
])
def test_pit_direction_in_translated_results(library, language, positive, negative):
    first, second = library.all()[:2]
    for source, phrase in [(first, positive), (second, negative)]:
        library.review(source.transcript_id, [f.Caption(0, 2, phrase)])
    assert [h.text for h in f.ranked_search("box", vocab_language=language)] == [positive]
    assert [h.text for h in f.ranked_search("stay out", vocab_language=language)] == [negative]
