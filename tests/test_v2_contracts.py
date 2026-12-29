"""Exercise real CLI payloads and validate the complete offline schema registry."""

import json
from dataclasses import replace

import jsonschema
import pytest

import f1radio as f
from f1radio.cli import main
from f1radio.schema import KINDS, V1_KINDS, V2_KINDS


def test_schema_registry():
    combined = f.json_schema()
    for version, kinds in ((1, V1_KINDS), (2, V2_KINDS), (None, KINDS)):
        schema = f.json_schema(version=version)
        jsonschema.Draft202012Validator.check_schema(schema)
        assert {row["$ref"].split("/")[-1] for row in schema["oneOf"]} == set(kinds)
        for key, definition in schema["$defs"].items():
            assert combined["$defs"][key] == definition
    for version, kind in ((1, "ranked_hit"), (2, "timeline"), (True, None), (3, None), (None, "other")):
        with pytest.raises(ValueError):
            f.json_schema(kind, version=version)


def test_command_contracts(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("F1RADIO_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    entry = f.ProjectEntry("f1r1_" + "a" * 64, 2026, "Example", "Race", None, None, "AAA", 1,
                           "2026-01-01T12:00:01Z", "published", "", (), False, None, None, "b" * 64, 8)
    store = f.TranscriptStore()
    first = store.save(f.Transcript(entry, 0, 8, (f.Caption(1, 2, "Do not box this lap."),)))
    second = replace(entry, clip_id="f1r1_" + "c" * 64, driver="BBB", driver_number=2)
    store.save(replace(first, entry=second))
    store.review(first.transcript_id, [f.Caption(1, 2, "Stay out.")])
    seen = set()
    combined = jsonschema.Draft202012Validator(f.json_schema())
    only_v2 = jsonschema.Draft202012Validator(f.json_schema(version=2))

    def check(value):
        kind = value["kind"]
        seen.add(kind)
        combined.validate(value)
        only_v2.validate(value)
        jsonschema.Draft202012Validator(f.json_schema(kind)).validate(value)
        assert not combined.is_valid(dict(value, schema_version=1))

    def run(*args):
        main([*args, "--json"])
        value = json.loads(capsys.readouterr().out)
        check(value)
        return value

    main(["schema", "--wire-version", "1"])
    assert json.loads(capsys.readouterr().out) == f.json_schema(version=1)
    with pytest.raises(SystemExit) as exc:
        main(["schema", "search_hit", "--wire-version", "2"])
    assert exc.value.code and not capsys.readouterr().out
    run("alias", "set", "staye", "stay")
    run("index", "update", "--offline")
    check(run("search", "stay out", "--semantic", "--offline")["hits"][0])
    check(run("review", "--uncertain")["items"][0])
    run("transcript", "history", first.transcript_id)
    check(run("conversations", "--topic", "pit")["conversations"][0])
    assert run("duplicates")["groups"]
    fixture = tmp_path / "labels.json"
    fixture.write_text(json.dumps({"queries": [{"query": "stay out", "text": "stay out"}]}))
    run("benchmark", str(fixture))
    assert seen == set(V2_KINDS)
