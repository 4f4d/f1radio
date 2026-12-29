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
    ])
    clips = RadioTimeline.from_file(source).clips
    assert len(clips) == len(paths)
    assert all(not clip.local_path and not clip.recording_url for clip in clips)
    with pytest.raises(CacheError):
        clips[0].download()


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
