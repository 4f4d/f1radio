# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise local cache checks with temporary, synthetic files only."""

import json
import socket

import pytest
import responses

from f1radio import archive
from f1radio.cli import main
from f1radio.replay import RadioTimeline


AUDIO = (bytes.fromhex("fffb9000") + bytes(413)) * 3
NAME = "TEST44_44_20210328_180000.mp3"
DATE = "2021-03-28T15:00:00Z"
IDENTITY = dict(year=2021, race="Bahrain Grand Prix", session_type="Race")
ROW = dict(filename=NAME, driver_number="44", driver_code="HAM", session_time_s=-7000,
           audio_path="/private/path/file.mp3", downloaded=True)
RECORD = dict(id=12, driver="44", abbreviation="HAM", utc=DATE, bytes=len(AUDIO),
              source_url=("https://livetiming.formula1.com/static/2021/"
                          "2021-03-28_Bahrain_Grand_Prix/2021-03-28_Race/TeamRadio/" + NAME),
              audio_url="/media/radio/2021/bahrain/race/12.mp3")


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("Unexpected network access"))


@pytest.fixture
def index(tmp_path):
    (tmp_path / "clips").mkdir()
    (tmp_path / "clips" / NAME).write_bytes(AUDIO)
    return write(tmp_path / "radio_index.json", dict(year=2021, event_name="Bahrain Grand Prix",
                                                     session_type="Race", clips=[ROW]))


def report(capsys, *args, status=0):
    command = [*map(str, args), "--json"]
    if status:
        with pytest.raises(SystemExit) as result:
            main(command)
        assert result.value.code == status
    else:
        main(command)
    return json.loads(capsys.readouterr().out)


def test_cache_audit_is_offline_deterministic_and_ignores_old_paths(tmp_path, index, capsys):
    original = index.read_bytes()
    one = report(capsys, "import-cache", tmp_path)
    assert one == report(capsys, "import-cache", index)
    assert one["totals"] == dict(indexed=1, valid=1, missing=0, corrupt=0, unindexed=0,
                                  negative_elapsed=1, ready=0, untimed=1)
    assert "private" not in json.dumps(one)
    out = tmp_path / "new.json"
    report(capsys, "import-cache", index, "--origin", DATE, "-o", out, status=1)
    assert not out.exists()
    assert index.read_bytes() == original
    assert (tmp_path / "clips" / NAME).read_bytes() == AUDIO


def test_cache_root_counts_orphans_corruption_and_missing_files(tmp_path, capsys):
    race = tmp_path / "2021" / "Bahrain_Grand_Prix" / "Race"
    other = tmp_path / "2020" / "Austrian_Grand_Prix" / "Race"
    for folder in (race, other):
        (folder / "clips").mkdir(parents=True)
    (race / "clips" / NAME).write_bytes(b"<html>denied</html>")
    (other / "clips" / NAME).write_bytes(AUDIO)
    write(race / "radio_index.json", dict(IDENTITY, clips=[ROW, dict(ROW, filename="missing.mp3")]))
    audit = report(capsys, "verify", tmp_path, status=1)
    assert len(audit["sessions"]) == 2
    assert all(audit["totals"][key] == 1 for key in ("valid", "unindexed", "missing", "corrupt", "no_index"))
    assert audit["sessions"][0]["path"] == "2020/Austrian_Grand_Prix/Race/radio_index.json"
    assert audit == report(capsys, "import-cache", tmp_path)
    with pytest.raises(SystemExit):
        main(["import-cache", str(tmp_path), "--f1archive"])


def test_explicit_filename_offset_and_safe_output(tmp_path, index, capsys):
    out = tmp_path / "replay.json"
    run = ["import-cache", str(index), "--utc-offset", "+03:00", "-o"]
    for bad in (index, tmp_path.parent / "outside.json", tmp_path / "name.mp3"):
        with pytest.raises(SystemExit):
            main([*run, str(bad)])
    capsys.readouterr()
    main([*run, str(out)])
    assert "Saved replay.json" in capsys.readouterr().out
    marker, = RadioTimeline.from_file(out).clips
    assert marker.timing == "filename" and marker.date == "2021-03-28T15:00:00+00:00"
    assert marker.audio_available
    original = out.read_bytes()
    with pytest.raises(SystemExit):
        main([*run, str(out)])
    assert original == out.read_bytes()
    assert b"private" not in original and b"clips/" in original


def test_contributor_window_keeps_ties_and_filters_pre_and_post(tmp_path, index, capsys):
    clips = []
    for name, time in (("pre", "14:59:59"), ("a", "15:00:00"), ("b", "15:00:00"),
                       ("end", "16:00:00"), ("post", "16:00:01")):
        (tmp_path / "clips" / (name + ".mp3")).write_bytes(AUDIO)
        clips.append(dict(filename=name + ".mp3", driver_number=44, driver="HAM",
                          date=f"2021-03-28T{time}Z", timing="audio", bytes=len(AUDIO)))
    source = write(tmp_path / "community.json", dict(IDENTITY, clips=clips))
    out = tmp_path / "race.json"
    counts = report(capsys, "import-cache", source, "--origin", DATE, "--end",
                    "2021-03-28T16:00:00Z", "-o", out)["totals"]
    assert counts["pre"] == counts["post"] == counts["unindexed"] == 1
    assert counts["ready"] == 3
    loaded = RadioTimeline.from_file(out)
    assert len(loaded.visible_at_elapsed(0)) == 2 and len(loaded.visible_at_elapsed(3600)) == 3
    assert all(c.audio_available and c.timing == "audio" for c in loaded.clips)


def test_offline_archive_repair(tmp_path, index, capsys):
    meta = write(tmp_path / "radio.json", [RECORD])
    out = tmp_path / "out.json"
    result = report(capsys, "import-cache", index, "--metadata", meta, "--origin", DATE, "-o", out)
    assert result["totals"]["ready"] == result["totals"]["negative_elapsed"] == 1
    clip, = RadioTimeline.from_file(out).visible_at_elapsed(0)
    assert clip.timing == "published" and clip.sources == ("local", "f1archive")
    assert clip.archive_id == 12 and clip.audio_available
    assert b"https://" not in out.read_bytes()


@pytest.mark.parametrize("records,reason", [
    ([RECORD, RECORD], "ambiguous"), ([], "unmatched"),
    ([dict(RECORD, bytes=len(AUDIO) + 1)], "size_mismatch"),
    ([dict(RECORD, driver="22")], "driver_mismatch"),
    ([dict(RECORD, abbreviation="VER")], "driver_mismatch"),
    ([dict(RECORD, utc="2021-03-28T15:00:00")], "invalid_metadata"),
    ([dict(RECORD, utc="2020-03-28T15:00:00Z")], "wrong_year"),
    ([dict(RECORD, utc="2021-04-28T15:00:00Z")], "date_mismatch"),
])
def test_never_fall_back_on_rejected_metadata(tmp_path, index, capsys, records, reason):
    meta = write(tmp_path / "radio.json", records)
    out = tmp_path / "out.json"
    result = report(capsys, "import-cache", index, "--metadata", meta, "-o", out, status=1)
    assert result["totals"][reason] == 1 and not out.exists()


def test_matches_contributor_identity_and_original_filename(tmp_path, index, capsys):
    meta = tmp_path / "meta.json"
    row = dict(ROW, utc=DATE)
    for change in (dict(year=2022), dict(race="Monaco"), dict(session_type="Sprint")):
        write(meta, dict(IDENTITY, clips=[row], **change))
        with pytest.raises(SystemExit):
            main(["import-cache", str(index), "--metadata", str(meta)])
    write(meta, [dict(RECORD, source_url=RECORD["source_url"].replace("_Race/", "_Sprint/"))])
    with pytest.raises(SystemExit):
        main(["import-cache", str(index), "--metadata", str(meta)])
    capsys.readouterr()
    write(meta, dict(IDENTITY, clips=[row]))
    assert report(capsys, "import-cache", index, "--metadata", meta)["totals"]["ready"] == 1
    write(index, dict(IDENTITY, clips=[row, row]))
    assert report(capsys, "verify", index, status=1)["totals"]["ambiguous"] == 1


def test_reject_unsafe_paths_and_symlinks(tmp_path, index, capsys):
    (tmp_path / "secret.mp3").write_bytes(AUDIO)
    (tmp_path / "clips" / "link.mp3").symlink_to(tmp_path / "secret.mp3")
    rows = [dict(ROW, filename=name, date=DATE) for name in
            ("../secret.mp3", "C:\\private.mp3", "/private.mp3", "link.mp3")]
    write(index, dict(IDENTITY, clips=rows))
    result = report(capsys, "verify", index, status=1)
    assert result["totals"]["unsafe"] == 4
    assert result["totals"]["ready"] == 0
    assert "private" not in json.dumps(result)
    (tmp_path / "clips").rename(tmp_path / "saved")
    (tmp_path / "clips").symlink_to(tmp_path / "saved", target_is_directory=True)
    write(index, dict(IDENTITY, clips=[ROW]))
    counts = report(capsys, "verify", index, status=1)["totals"]
    assert counts["valid"] == 0 and counts["unsafe"] == 1


def test_verify_timeline_distinguishes_silent_and_claimed_audio(tmp_path, index, capsys):
    row = dict(driver="HAM", date=DATE)
    marker = dict(row, local_path="clips/" + NAME)
    book = dict(driver="HAM", lap=3, note="Lap only")
    path = write(tmp_path / "timeline.json", dict(IDENTITY, clips=[row, marker], bookmarks=[book]))
    counts = report(capsys, "verify", path)["totals"]
    assert counts["silent"] == 2 and counts["valid"] == 1
    (tmp_path / "clips" / NAME).write_bytes(b"bad")
    assert report(capsys, "verify", path, status=1)["totals"]["corrupt"] == 1
    (tmp_path / "clips" / NAME).unlink()
    assert report(capsys, "verify", path, status=1)["totals"]["missing"] == 1
    write(path, dict(IDENTITY, clips=[dict(marker, local_path="../private.mp3")]))
    assert report(capsys, "verify", path, status=1)["totals"]["unsafe"] == 1


def test_f1archive_only_fetches_metadata_and_checks_byte_count(monkeypatch, index, capsys):
    monkeypatch.setattr(archive._limiter, "wait", lambda: None)
    base = "https://f1archive.org/api/v1"
    race = dict(slug="race", start_utc=DATE, status="archived")
    event = dict(name=IDENTITY["race"], slug="bahrain", sessions=[race])
    with responses.RequestsMock() as mock:
        mock.get(base + "/seasons/2021", json=dict(year=2021, events=[event]))
        mock.get(base + "/sessions/2021/bahrain/race/radio", json=[dict(RECORD, bytes=1)])
        counts = report(capsys, "import-cache", index, "--f1archive")["totals"]
        assert counts["size_mismatch"] == 1 and not counts["ready"]
        assert len(mock.calls) == 2


def test_verify_timeline_with_filename_is_still_a_timeline(tmp_path, index, capsys):
    row = dict(driver="HAM", date=DATE, filename=NAME, local_path="clips/" + NAME)
    timeline = write(tmp_path / "manifest.json", dict(IDENTITY, clips=[row]))
    counts = report(capsys, "verify", timeline)["totals"]
    assert counts["valid"] == 1 and "indexed" not in counts
    for invalid in (None, [], dict(IDENTITY, clips=True), dict(IDENTITY, clips=[dict(row, date=None)])):
        write(timeline, invalid)
        with pytest.raises(SystemExit) as failed:
            main(["verify", str(timeline)])
        assert failed.value.code == 1 and "Error:" in capsys.readouterr().err


def test_verify_bound_and_unbound_recordings(tmp_path, index, capsys):
    from f1radio.audio import inspect_recording

    digest, duration = inspect_recording(tmp_path / "clips" / NAME)
    recording = dict(sha256=digest, duration_seconds=duration)
    row = dict(driver="HAM", date=DATE, segment=dict(start_seconds=0, end_seconds=0.01))
    timeline = write(tmp_path / "manifest.json", dict(IDENTITY, clips=[row], recording=recording))
    assert report(capsys, "verify", timeline)["totals"]["unbound_segments"] == 1
    recording["local_path"] = "clips/" + NAME
    write(timeline, dict(IDENTITY, clips=[row], recording=recording))
    assert report(capsys, "verify", timeline)["totals"]["bound_segments"] == 1
    recording["sha256"] = "0" * 64
    write(timeline, dict(IDENTITY, clips=[row], recording=recording))
    assert report(capsys, "verify", timeline, status=1)["totals"]["mismatch"] == 1
    (tmp_path / "clips" / NAME).unlink()
    assert report(capsys, "verify", timeline, status=1)["totals"]["missing"] == 1


@pytest.mark.parametrize("field", ["segment", "recording", "recording_seconds", "start_seconds", "end_seconds"])
def test_never_convert_segments_to_whole_clips(tmp_path, index, capsys, field):
    out = tmp_path / "output.json"
    source = tmp_path / "contributor.json"
    data = dict(IDENTITY, clips=[dict(ROW, date=DATE, **{field: 1})])
    for payload in (data, dict(IDENTITY, clips=[dict(ROW, date=DATE)], recording={})):
        write(source, payload)
        for args in ([str(source)], [str(index), "--metadata", str(source)]):
            with pytest.raises(SystemExit) as failed:
                main(["import-cache", *args, "-o", str(out)])
            assert failed.value.code == 1 and "whole clips" in capsys.readouterr().err
            assert not out.exists()
    write(source, [dict(RECORD, **{field: 1})])
    with pytest.raises(SystemExit):
        main(["import-cache", str(index), "--metadata", str(source), "-o", str(out)])
    assert "whole clips" in capsys.readouterr().err
    assert not out.exists()
