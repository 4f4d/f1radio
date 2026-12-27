"""Synthetic, network-free tests for the local replay interface."""

import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from f1radio import RadioTimeline, Session, ClipList, Clip, CacheError
from f1radio.cli import main
from f1radio import cache

STAMP = "2025-01-01T00:00:00Z"
NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)
RECORD = {"driver": "ABC", "date": STAMP}
BOOKMARK = {"driver": "XYZ", "lap": 5, "note": "Box this lap"}
AUDIO = (bytes.fromhex("fffb9000") + bytes(413)) * 2


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    monkeypatch.setattr(cache, "_cache_dir", tmp_path / "cache")
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))


def write(path, clips, **extra):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"year": 2025, "race": "Example", "session_type": "Race",
                                "clips": clips, **extra}), encoding="utf-8")
    return path


def test_timeline_seek_and_rewind(tmp_path):
    source = write(tmp_path / "markers.json", [
        dict(RECORD, date="2025-01-01T00:00:00.001Z", driver="DEF"),
        dict(RECORD, date="2024-12-31T18:30:00-05:30"),
        dict(RECORD, date="2024-12-31T23:59:59Z", driver="GHI"),
    ])
    timeline = RadioTimeline.from_file(source)
    assert [c.driver for c in timeline.visible_at(NOW)] == ["GHI", "ABC"]
    assert timeline.next_after(NOW).driver == "DEF"
    assert timeline.next_after(NOW.replace(year=2026)) is None
    assert len(timeline.visible_at(NOW.replace(year=2026))) == 3
    assert len(timeline.visible_at(NOW.replace(year=2024))) == 0
    assert len(timeline.visible_at(NOW)) == 2
    with pytest.raises(ValueError, match="timezone"):
        timeline.visible_at(datetime(2025, 1, 1))


def test_local_markers_cannot_download_or_follow_external_paths(tmp_path):
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(AUDIO)
    folder = tmp_path / "local"
    folder.mkdir()
    (folder / "link.mp3").symlink_to(outside)
    (folder / "bad.mp3").write_bytes(b"not audio")
    paths = ["../outside.mp3", str(outside), "link.mp3", "bad.mp3", "missing.mp3",
             "https://example.invalid/file.mp3", "//server/file.mp3", None]
    source = write(folder / "radio.json", [
        dict(RECORD, local_path=name, recording_url="https://example.invalid/radio")
        for name in paths
    ], bookmarks=[dict(BOOKMARK, local_path=name) for name in paths])
    timeline = RadioTimeline.from_file(source)
    clips = timeline.clips
    assert len(clips) == len(paths)
    assert all(not clip.local_path and not clip.recording_url for clip in clips)
    assert len(timeline.bookmarks) == len(paths)
    assert all(not item.local_path for item in timeline.bookmarks)
    with pytest.raises(FileNotFoundError):
        timeline.bookmarks[0].play()
    with pytest.raises(CacheError):
        clips[0].download()


def test_bookmarks_never_enter_utc_replay(tmp_path):
    path = write(tmp_path / "markers.json", [
        dict(RECORD, note="Team call", lap=5, sources=["local"]),
        dict(RECORD, driver="DEF", sources=["openf1", "f1archive"], archive_id=25,
             recording_url="https://example.invalid/file.mp3"),
    ], bookmarks=[BOOKMARK, dict(BOOKMARK, lap=1)])
    timeline = RadioTimeline.from_file(path)
    assert [item.lap for item in timeline.bookmarks] == [5, 1]
    assert timeline.bookmarks[0].note == "Box this lap"
    assert not hasattr(timeline.bookmarks[0], "date")
    a, b = timeline.clips
    assert a.note == "Team call" and a.sources == ("local",)
    assert b.note is None and b.sources == ("openf1", "f1archive")
    assert b.archive_id == 25 and not b.recording_url
    with pytest.raises(CacheError):
        b.download()
    assert timeline.visible_at(NOW) == [a, b]
    assert timeline.next_after(NOW) is None
    group, = timeline.moments()
    assert group.drivers == ("ABC", "DEF")


def test_bookmarks_only_explicit_local_playback(tmp_path, monkeypatch):
    from f1radio import PlaybackError

    play = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", play)
    audio = tmp_path / "local.mp3"
    audio.write_bytes(AUDIO)
    path = tmp_path / "bookmarks.json"
    path.write_text(json.dumps({"year": 2025, "race": "Example", "session_type": "Race",
                                "bookmarks": [dict(BOOKMARK, local_path=audio.name)]}))
    timeline = RadioTimeline.from_file(path)
    assert not timeline.clips and not timeline.visible_at(NOW)
    assert timeline.next_after(NOW) is None and not timeline.moments()
    item, = timeline.bookmarks
    assert item.audio_available and item.driver == "XYZ"
    play.assert_not_called()
    item.play(block=False)
    play.assert_called_once_with(str(audio.resolve()), block=False)
    audio.write_bytes(b"truncated")
    assert not item.audio_available
    with pytest.raises(PlaybackError, match="invalid"):
        item.play()
    audio.unlink()
    with pytest.raises(FileNotFoundError):
        item.play()
    assert play.call_count == 1


@pytest.mark.parametrize("bookmarks", [
    None, {}, [None], [{}], [dict(BOOKMARK, driver=" ")], [dict(BOOKMARK, note=False)],
    [dict(BOOKMARK, lap=True)], [dict(BOOKMARK, lap=0)], [dict(BOOKMARK, lap="5")],
    [dict(BOOKMARK, date=STAMP)], [dict(BOOKMARK, recording_url="https://example.invalid")],
])
def test_invalid_bookmark_manifest(tmp_path, bookmarks):
    with pytest.raises(ValueError, match="[Bb]ookmark"):
        RadioTimeline.from_file(write(tmp_path / "bad.json", [], bookmarks=bookmarks))


@pytest.mark.parametrize("field,value", [
    ("note", []), ("sources", "openf1"), ("sources", [{}]), ("sources", ["other"]),
    ("archive_id", True), ("archive_id", "42"), ("archive_id", 0), ("archive_id", -1),
])
def test_invalid_marker_metadata(tmp_path, field, value):
    path = write(tmp_path / "bad.json", [{**RECORD, field: value}])
    with pytest.raises(ValueError, match=f"Clip 0.*{field}"):
        RadioTimeline.from_file(path)


def test_local_playback_is_explicit(monkeypatch, tmp_path):
    audio = tmp_path / "local.mp3"
    audio.write_bytes(AUDIO)
    play = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", play)
    timeline = RadioTimeline.from_file(write(tmp_path / "radio.json", [
        dict(RECORD, local_path="local.mp3")
    ]))
    clip = timeline.visible_at(NOW)[0]
    assert clip.audio_available
    play.assert_not_called()
    clip.play(block=False)
    play.assert_called_once_with(str(audio.resolve()), block=False)


def test_export_round_trip_and_portable_markers(tmp_path):
    target = tmp_path / "cache" / "v2_session_3" / "audio" / "test.mp3"
    target.parent.mkdir(parents=True)
    target.write_bytes(AUDIO)
    clip = Clip("ABC", 44, "A", "Test", "00:00:00", STAMP, 1, "", str(target))
    session = Session(2025, "Example", "Race", 3, 1, ClipList([clip]))
    assert RadioTimeline.from_session(session).visible_at(NOW) == [clip]
    dest = tmp_path / "radio.json"
    session.export_json(dest)
    result = RadioTimeline.from_file(dest)
    assert result.session_key == 3 and result.clips[0].audio_available
    session.export_json(dest, portable=True)
    assert not RadioTimeline.from_file(dest).clips[0].audio_available


def test_archive_export_audio_requires_matching_owned_cache(tmp_path, monkeypatch):
    key = "2025-abu-dhabi-race"
    selector = (2025, key, "Race")
    meta = {"year": 2025, "race": "Abu Dhabi", "session_type": "Race", "archive_key": key}
    manager = cache.CacheManager(offline=True)
    manager.save_metadata(*selector, meta)
    folder = manager.get_cache_path(*selector)
    target = folder / "audio" / "test.mp3"
    target.parent.mkdir()
    target.write_bytes(AUDIO)
    clip = Clip("ABC", 44, "A", "Test", "00:00:00", STAMP, 1, "", str(target),
                sources=("f1archive",), archive_id=42)
    session = Session(2025, "Abu Dhabi", "Race", None, None, ClipList([clip]), archive_key=key)
    assert RadioTimeline.from_session(session).archive_key == key
    dest = tmp_path / "radio.json"
    session.export_json(dest)
    timeline = RadioTimeline.from_file(dest)
    assert timeline.session_key is None and timeline.archive_key == key
    assert timeline.clips[0].audio_available
    with pytest.raises(CacheError):
        timeline.clips[0].download(force_refresh=True)
    for changes in ({"race": "Other"}, {"archive_key": "2025-other-race"}, {"session_key": 1}):
        manager.save_metadata(*selector, {**meta, **changes})
        assert not RadioTimeline.from_file(dest).clips[0].audio_available
    manager.save_metadata(*selector, meta)
    (folder / cache.SESSION_MARKER).unlink()
    assert not RadioTimeline.from_file(dest).clips[0].audio_available
    session.export_json(dest, portable=True)
    monkeypatch.setattr(cache.CacheManager, "load_metadata",
                        lambda *args: pytest.fail("portable timeline consulted cache"))
    assert not RadioTimeline.from_file(dest).clips[0].audio_available


@pytest.mark.parametrize("key", ["2024-example-race", "2025-../example-race", 123, "2025-race"])
def test_invalid_archive_key(tmp_path, key):
    with pytest.raises(ValueError, match="archive key"):
        RadioTimeline.from_file(write(tmp_path / "bad.json", [RECORD], archive_key=key))


@pytest.mark.parametrize("invalid", [
    None, {}, dict(RECORD, date="2025-01-01"), dict(RECORD, date="2025-01-01T00:00:00"),
    dict(RECORD, date="2025-13-01T00:00:00Z"), dict(RECORD, driver=""),
    dict(RECORD, lap="1"), dict(RECORD, time=[]), dict(RECORD, driver_number=True),
])
def test_invalid_row_reports_error(tmp_path, invalid):
    with pytest.raises(ValueError):
        RadioTimeline.from_file(write(tmp_path / "bad.json", [invalid]))


def test_empty_timeline_and_cli(tmp_path, capsys):
    source = write(tmp_path / "test.json", [])
    assert not RadioTimeline.from_file(source).visible_at(NOW)
    write(source, [RECORD, dict(RECORD, driver="DEF", date="2025-01-01T00:00:01Z")])
    main(["timeline", str(source), "--at", STAMP])
    output = capsys.readouterr().out
    assert "ABC" in output and "DEF" not in output and "marker" in output
    with pytest.raises(SystemExit) as stopped:
        main(["timeline", str(source), "--at", "2025-01-01T00:00:00"])
    assert stopped.value.code == 1


def test_seek_matches_linear_reference_across_simultaneous_clips(tmp_path):
    from datetime import timedelta

    # A provider can list several drivers at the very same timestamp.
    stamps = [
        ("A", "2025-01-01T00:00:00.001Z", 1000),
        ("B", "2025-01-01T05:30:00+05:30", 0),
        ("C", "2024-12-31T23:59:59.999999Z", -1),
        ("D", "2025-01-01T00:00:00Z", 0),
        ("E", "2024-12-31T19:00:00-05:00", 0),
    ]
    markers = [dict(driver=code, date=stamp) for code, stamp, _ in stamps]
    timeline = RadioTimeline.from_file(write(tmp_path / "markers.json", markers))
    ordered = sorted(stamps, key=lambda item: item[2])
    for offset in (0, 1001, -5, 999, 0, -1, -1, 1, 1000, -2):
        at = NOW + timedelta(microseconds=offset)
        expected = [code for code, _, position in ordered if position <= offset]
        upcoming = [code for code, _, position in ordered if position > offset]
        assert [clip.driver for clip in timeline.visible_at(at)] == expected
        following = timeline.next_after(at)
        assert (following.driver if following else None) == (upcoming[0] if upcoming else None)


@pytest.mark.parametrize("portable", [True, False])
def test_export_restores_every_context_field(tmp_path, sample_session, portable):
    from f1radio import ClipContext

    sample_session.clips[0].sources = ("openf1", "f1archive")
    sample_session.clips[0].archive_id = 25
    sample_session.clips[0].note = "Team call"
    sample_session.clips[0].context = ClipContext(
        position=3, gap_to_leader="+2.300s", interval_ahead="+1.000s",
        compound="SOFT", stint_number=1, tyre_age=0, last_lap_time="1:14.901",
        best_lap_time="1:14.899", lap_number=14, events=["Yellow flag", "Clear"],
        overtakes=["ABC passed XYZ"], pit_stops=["PIT — ABC"],
    )
    target = tmp_path / "session.json"
    sample_session.export_json(target, portable=portable)
    timeline = RadioTimeline.from_file(target)
    assert timeline.bookmarks == []
    assert timeline.clips[0].sources == ("openf1", "f1archive")
    assert timeline.clips[0].archive_id == 25 and timeline.clips[0].note == "Team call"
    assert [clip.context for clip in timeline.clips] == [clip.context for clip in sample_session.clips]
    assert timeline.clips.filter(event="pit") == [timeline.clips[0]]
    assert not any(clip.recording_url for clip in timeline.clips)
    assert timeline.clips[0].context.tyre_age == 0


@pytest.mark.parametrize("field,value", [
    ("position", True), ("position", -1), ("compound", 7), ("lap_number", 2.5),
    ("events", "flag"), ("pit_stops", [False]), ("overtakes", [{"event": "pass"}]),
    ("gap_to_leader", {}), ("stint_number", "2"), ("tyre_age", -2),
])
def test_invalid_context_reports_clip_and_field(tmp_path, field, value):
    key = "context_" + field
    path = write(tmp_path / "broken.json", [RECORD, {**RECORD, key: value}])
    with pytest.raises(ValueError, match=f"1.*{key}"):
        RadioTimeline.from_file(path)


def test_unknown_fields_and_missing_values_are_compatible(tmp_path):
    path = write(tmp_path / "markers.json", [
        dict(RECORD, context_lap_number=7, context_unknown=True), RECORD
    ])
    a, b = RadioTimeline.from_file(path).clips
    assert a.lap == 7 and b.lap is None
    a.context.events.append("Flag")
    assert b.context.events == []


def test_local_player_rechecks_audio_after_import(tmp_path, monkeypatch):
    from f1radio import PlaybackError

    audio = tmp_path / "local.mp3"
    audio.write_bytes(AUDIO)
    source = write(tmp_path / "radio.json", [dict(RECORD, local_path=audio.name)])
    clip = RadioTimeline.from_file(source).clips[0]
    play = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", play)
    audio.write_bytes(b"truncated")
    with pytest.raises(PlaybackError, match="invalid"):
        clip.play()
    audio.unlink()
    with pytest.raises(FileNotFoundError):
        clip.play()
    play.assert_not_called()


def test_timeline_cli_explicit_visible_selection(tmp_path, capsys, monkeypatch):
    (tmp_path / "file.mp3").write_bytes(AUDIO)
    source = write(tmp_path / "markers.json", [
        dict(RECORD, context_compound="MEDIUM", context_position=6, lap=4),
        dict(RECORD, driver="XYZ", date="2025-01-01T00:00:01Z", local_path="file.mp3"),
    ])
    play = Mock()
    monkeypatch.setattr("f1radio.playback.play_audio", play)
    main(["timeline", str(source), "--details"])
    info = capsys.readouterr().out
    assert "P6" in info and "MEDIUM" in info and "Lap 4" in info
    for args in (["--play", "0"], ["--play", "1"], ["--play", "2", "--at", STAMP]):
        with pytest.raises(SystemExit) as exc:
            main(["timeline", str(source)] + args)
        assert exc.value.code == 1
        assert "Traceback" not in capsys.readouterr().err
    play.assert_not_called()
    main(["timeline", str(source), "--play", "2"])
    play.assert_called_once_with(str((tmp_path / "file.mp3").resolve()), block=True)


def test_bad_offsets_and_invalid_audio_path(tmp_path):
    source = tmp_path / "radio.json"
    with pytest.raises(ValueError, match="offset"):
        RadioTimeline.from_file(write(source, [dict(RECORD, date="2026-01-01T00:00:00+00:60")]))
    write(source, [dict(RECORD, local_path="bad\x00.mp3")])
    assert RadioTimeline.from_file(source).clips[0].local_path is None


def test_timeline_cli_prints_metadata_as_plain_text(tmp_path, capsys):
    path = write(tmp_path / "file.json", [dict(RECORD, context_events=["\x1b[2JFlag\nGreen"])])
    main(["timeline", str(path), "--details"])
    out = capsys.readouterr().out
    assert "\x1b" not in out and "Flag Green" in out


def test_moments_use_absolute_time_and_keep_all_drivers(tmp_path, capsys):
    source = write(tmp_path / "markers.json", [
        dict(RECORD, driver="XYZ", driver_number=2, date="2024-12-31T18:30:00-05:30"),
        dict(RECORD, local_path="secret.mp3"),
        dict(RECORD, date="2025-01-02T00:00:00Z"),
    ])
    timeline = RadioTimeline.from_file(source)
    group, = timeline.moments()
    assert set(group.drivers) == {"ABC", "XYZ"}
    assert len(group.clips) == 2
    main(["moments", "--file", str(source), "--driver", "abc", "--json"])
    output = capsys.readouterr().out
    assert "secret" not in output and "local_path" not in output and "recording_url" not in output
    assert json.loads(output) == [group.to_dict()]
    main(["moments", "--file", str(source), "--driver", "2"])
    output = capsys.readouterr().out
    assert "00:00:00.000" in output and "ABC" in output and "XYZ" in output
    main(["moments", "--file", str(source), "--driver", "OTH"])
    assert "No multi-driver moments" in capsys.readouterr().out


def test_moments_are_anchored_and_ignore_repeated_drivers(tmp_path):
    source = write(tmp_path / "radio.json", [
        RECORD, dict(RECORD, driver_number=4),
        dict(RECORD, date="2025-01-01T00:00:02Z", driver="DEF"),
        dict(RECORD, date="2025-01-01T00:00:04Z", driver="GHI"),
    ])
    timeline = RadioTimeline.from_file(source)
    assert timeline.moments() == []
    assert timeline.moments(window=1.9999) == []
    group, = timeline.moments(window=2)
    assert group.drivers == ("ABC", "DEF") and len(group.clips) == 3
    with pytest.raises(ValueError, match="window"):
        timeline.moments(window=float("nan"))
