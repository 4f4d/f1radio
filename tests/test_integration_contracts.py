# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline consumer contracts, including upgrades of older manifests."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import f1radio as f
from f1radio.cli import main
from f1radio.schema import V1_KINDS

UTC = "2026-05-24T20:00:00Z"
ORIGIN = datetime(2026, 5, 24, 20, tzinfo=timezone.utc)
FRAME = bytes.fromhex("fffb9000") + bytes(413)


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(f.cache, "_cache_dir", tmp_path / "empty")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr("f1radio.playback.play_audio", lambda *a: pytest.fail("unexpected playback"))


def save(name, data):
    path = Path(name)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def manifest(*rows):
    return dict(year=2026, race="Canada", session_type="Race", clips=list(rows))


def test_installed_offline_schemas_and_real_cli_output(capsys, sample_session):
    def cli(*args):
        main(list(args))
        return json.loads(capsys.readouterr().out)

    union = cli("schema")
    assert union == f.json_schema()
    Draft202012Validator.check_schema(union)
    validator = Draft202012Validator(union)
    sample_session.export_json("sample.json")
    emitted = [json.loads(Path("sample.json").read_text())]
    sheet = f.CueSheet.builtin(2026, "Japan").timeline_dict()
    emitted.append(sheet)
    origin = datetime(2026, 3, 29, 5, tzinfo=timezone.utc)
    synced = f.sync_timeline(save("cues.json", sheet), origin=origin)
    emitted.append(synced)
    save("timeline.json", synced)
    Path("private.mp3").write_bytes(FRAME * 100)
    data = f.attach_recording("timeline.json", "private.mp3", segments={1: f.Segment(0, 1)})
    emitted.append(data)
    timeline = f.RadioTimeline.from_file(save("bound.json", data))
    emitted.extend(timeline.batches())
    emitted.append(timeline.portable_dict())
    project = cli("project", "create", "--title", "Final", "--timeline", "bound.json", "--pick", "1",
                  "--tag", "edit", "--trim", "0.1:0.5", "-o", "draft.json", "--json")
    emitted.append(project)
    result = cli("project", "resolve", "draft.json", "--timeline", "bound.json", "--json")
    assert result["entries"][0]["status"] == "ready"
    emitted.append(result)
    save("events.json", [{"id": "sample", "utc": timeline.clips[0].date}])
    matches = cli("match", "timeline.json", "events.json", "--json")
    assert matches["matches"][0]["clip_id"] == project["entries"][0]["clip_id"]
    emitted.append(matches)
    emitted.append(cli("availability", "2026", "Canada", "--offline", "--json"))
    Path("speech.srt").write_text("1\n00:00:00,100 --> 00:00:00,500\nRain expected\n")
    emitted.append(cli("transcript", "import", "speech.srt", "--timeline", "bound.json",
                       "--pick", "1", "--library", "library", "--json"))
    results = cli("search", "rain expected", "--library", "library", "--json")
    emitted.extend([results, results["hits"][0]])
    emitted.append(cli("edit-list", "draft.json", "--format", "json", "-o", "edit.json", "--json"))
    emitted.append(cli("models", "list", "--model-dir", "empty", "--json"))
    with pytest.raises(SystemExit):
        main(["transcribe", "draft.json", "--no-cache", "--library", "library", "--json"])
    emitted.append(json.loads(capsys.readouterr().out))
    assert {item["kind"] for item in emitted} == set(V1_KINDS)
    for item in emitted:
        validator.validate(item)
        contract = f.json_schema(item["kind"])
        Draft202012Validator(contract).validate(item)
        assert not validator.is_valid(dict(item, schema_version=2))
    assert cli("schema", "radio_batch") == f.json_schema("radio_batch")
    with pytest.raises(ValueError):
        f.json_schema("other")


@pytest.mark.parametrize("bad", ["", None, 100, "a" * 64, "f1r1_" + "x" * 64, "f1r1_" + "0" * 64 + "\n"])
def test_reject_invalid_clip_ids(bad):
    row = dict(driver="HAM", date=UTC, clip_id=bad)
    with pytest.raises(ValueError, match="clip_id"):
        f.RadioTimeline.from_file(save("bad.json", manifest(row)))


@pytest.mark.parametrize("version", [None, 0, 2, "1", True, 1.0])
def test_version_and_kind_must_be_explicit_and_supported(version):
    data = dict(manifest(), schema_version=version, kind="timeline")
    with pytest.raises(ValueError, match="schema"):
        f.RadioTimeline.from_file(save("bad.json", data))
    with pytest.raises(ValueError, match="schema"):
        f.sync_timeline("bad.json", tracinginsights=True)


def test_versioned_reader_rejects_missing_or_inconsistent_ids():
    row = dict(driver="HAM", date=UTC, recording_url="https://example.invalid/clip")
    for kind in ["project", "timeline"]:
        data = dict(manifest(row), schema_version=1, kind=kind)
        with pytest.raises(ValueError):
            f.RadioTimeline.from_file(save("bad.json", data))
    row["clip_id"] = "f1r1_" + "0" * 64
    with pytest.raises(ValueError, match="recording URL"):
        f.RadioTimeline.from_file(save("bad.json", data))


def test_upgrade_preserves_legacy_ties_and_ids_before_enrichment():
    repeated = dict(driver="HAM", date=UTC)
    url = "https://livetiming.formula1.com/static/2026/Test/TeamRadio/first.mp3"
    data = manifest(repeated, repeated, dict(repeated, recording_url=url))
    t = f.RadioTimeline.from_file(save("old.json", data))
    ids = [c.clip_id for c in t.clips]
    assert len(set(ids)) == 3
    assert t.clips[2].timing_basis == "published" and not t.clips[2].recording_url
    assert [c.clip_id for c in f.RadioTimeline.from_file("old.json").clips] == ids
    synced = f.sync_timeline("old.json", origin=ORIGIN)
    assert [row["clip_id"] for row in synced["clips"]] == ids
    portable = t.portable_dict()
    assert url not in json.dumps(portable)
    portable["clips"].reverse()
    assert [c.clip_id for c in f.RadioTimeline.from_file(save("cut.json", portable)).clips] == ids[::-1]


def test_private_file_fingerprint_and_bounded_playback_source(tmp_path):
    row = dict(driver="HAM", date=UTC, local_path="voice.mp3")
    original = save("old.json", manifest(row))
    missing, = f.RadioTimeline.from_file(original).clips
    assert missing.playback_source() is None
    file = tmp_path / "voice.mp3"
    file.write_bytes(FRAME * 100)
    first = f.RadioTimeline.from_file(original)
    clip, = first.clips
    assert clip.clip_id != missing.clip_id
    source = clip.playback_source()
    assert source == f.PlaybackSource(str(file)) and str(file) not in repr(source)
    assert f.LapBookmark("HAM", 5, "Check", str(file)).playback_source() == source
    assert f.sync_timeline(original, origin=ORIGIN)["clips"][0]["clip_id"] == clip.clip_id
    portable = f.RadioTimeline.from_file(save("cut.json", first.portable_dict()))
    project = f.Project()
    assert project.add(portable, portable.clips[0]).sha256 is None
    assert project.resolve([first])[0].status == "ready"
    file.write_bytes(FRAME * 110)
    assert clip.playback_source() is None and not clip.audio_available
    assert project.resolve([first])[0].status == "missing"
    other = f.RadioTimeline.from_file(original)
    assert other.clips[0].clip_id != clip.clip_id
    assert project.resolve([other])[0].status == "missing"
    attached = f.attach_recording("cut.json", file, segments={1: f.Segment(0.2, 1.5)})
    bounded, = f.RadioTimeline.from_file(save("local.json", attached)).clips
    assert bounded.playback_source() == f.PlaybackSource(str(file), 0.2, 1.5)
    bounded.local_path = str(file)
    file.write_bytes(FRAME * 120)
    assert bounded.playback_source() is None
