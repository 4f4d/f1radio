"""Offline checks for UTC conversion and recording calibration."""

from datetime import datetime, timedelta, timezone

import pytest

from f1radio.clock import RecordingCalibration, ReplayClock, filename_utc


ZERO = datetime(2026, 3, 29, 5, 14, 2, 79000, tzinfo=timezone.utc)
JST = timezone(timedelta(hours=9))
NAIVE = ZERO.replace(tzinfo=None)
US = timedelta(microseconds=1)


def after(seconds):
    return ZERO + timedelta(seconds=seconds)


def test_japan_replay_uses_first_frame_and_supports_rewind():
    clock = ReplayClock(ZERO.astimezone(JST))
    safety_car = datetime(2026, 3, 29, 5, 48, 11, tzinfo=timezone.utc)
    assert clock.origin.tzinfo is timezone.utc
    assert clock.elapsed(safety_car.astimezone(JST)) == 2048.921
    assert clock.at(2048.921) == safety_car
    assert clock.phase(safety_car) == "race"
    assert clock.at(-0.000001) == ZERO - US
    assert clock.elapsed(ZERO - US) == -0.000001
    with pytest.raises(ValueError, match="end"):
        clock.frame_times(0.04)


def test_replay_phases_include_first_and_final_frame_only():
    end = after(1)
    clock = ReplayClock(ZERO, end.astimezone(JST))
    assert clock.end.tzinfo is timezone.utc
    assert clock.phase(ZERO - US) == "pre"
    assert clock.phase(ZERO) == clock.phase(end) == "race"
    assert clock.phase(end + US) == "post"
    assert clock.at(2) == after(2)


@pytest.mark.parametrize("duration,step,expected", [
    (0, 1, [0]),
    (0.039, 0.04, [0, 0.039]),
    (0.099, 0.04, [0, 0.04, 0.08, 0.099]),
    (0.3, 0.1, [0, 0.1, 0.2, 0.3]),
    (0.1, 1 / 30, [0, 0.033333, 0.066667, 0.1]),
])
def test_frame_grid_reaches_end_once(duration, step, expected):
    clock = ReplayClock(ZERO, after(duration))
    frames = list(clock.frame_times(step))
    assert frames == expected
    assert clock.at(frames[-1]) == clock.end


def test_invalid_replay_boundaries():
    for origin, end in [(NAIVE, None), (None, ZERO), (ZERO, NAIVE), (ZERO, ZERO - US)]:
        with pytest.raises(ValueError):
            ReplayClock(origin, end)
    clock = ReplayClock(ZERO, after(1))
    for method in (clock.elapsed, clock.phase):
        with pytest.raises(ValueError, match="timezone"):
            method(NAIVE)
    for step in [0, -1, 1e-9]:
        with pytest.raises(ValueError):
            clock.frame_times(step)
    with pytest.raises(ValueError):
        clock.at(1e200)


@pytest.mark.parametrize("filename,offset,utc", [
    ("LEWHAM01_44_20230915_111237.mp3", 8, "2023-09-15T03:12:37"),
    ("HAM_44_20260101_001501.mp3", 5.75, "2025-12-31T18:30:01"),
    ("NOR_1_20240229_235959.mp3", -3.5, "2024-03-01T03:29:59"),
])
def test_circuit_date_includes_rollover_and_fractional_offset(filename, offset, utc):
    stamp = filename_utc(filename, timedelta(hours=offset))
    assert stamp.tzinfo is timezone.utc
    assert stamp == datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)


@pytest.mark.parametrize("filename", [
    None, "../NOR_1_20260101_123456.mp3", "NOR_1_20260101_123456.mp3?x",
    "NOR_1_20260229_120000.mp3", "NOR_1_20260101_240000.mp3",
    "NOR_1_123456.mp3", "NOR_1_20260101_12345.mp3", "NOR_X_20260101_123456.mp3",
])
def test_invalid_filename(filename):
    with pytest.raises(ValueError):
        filename_utc(filename, timedelta(0))


@pytest.mark.parametrize("offset", [9, timedelta(days=-1), timedelta(days=1)])
def test_invalid_circuit_offset(offset):
    with pytest.raises(ValueError):
        filename_utc("NOR_1_20260101_000000.mp3", offset)


def test_outer_fit_and_worst_held_out_error():
    anchors = [(10, ZERO.astimezone(JST)), (510, after(500.75)),
               (810, after(800)), (1010, after(1001))]
    fit = RecordingCalibration.from_anchors(anchors, tolerance=0.8)
    assert fit.rate == pytest.approx(1.001)
    assert fit.max_error == 0.8
    assert fit.at(10).tzinfo is timezone.utc
    assert fit.at(10) == ZERO
    assert fit.at(510) == after(500.5)
    assert fit.at(1010) == after(1001)
    for position in [9.999999, 1010.000001]:
        with pytest.raises(ValueError, match="range"):
            fit.at(position)
    with pytest.raises(ValueError, match="tolerance"):
        RecordingCalibration.from_anchors(anchors, tolerance=0.799999)


ANCHORS = [(0, ZERO), (20, after(20)), (40, after(40))]


@pytest.mark.parametrize("rate", [0.99, 1.01])
def test_fractional_media_positions_on_drift_limit(rate):
    anchors = [(20.1 + i, after(i * rate)) for i in (0, 0.05, 0.1)]
    fit = RecordingCalibration.from_anchors(anchors, tolerance=0)
    assert fit.rate == rate
    assert fit.max_error == 0


def test_negative_tolerance():
    with pytest.raises(ValueError):
        RecordingCalibration.from_anchors(ANCHORS, tolerance=-1)


@pytest.mark.parametrize("anchors", [
    None, [], ANCHORS[:2], [None, *ANCHORS], [(0,), *ANCHORS],
    [(-1, ZERO), *ANCHORS[1:]], [(0, NAIVE), *ANCHORS[1:]],
    [ANCHORS[0], (0, after(20)), ANCHORS[2]],
    [ANCHORS[0], (20, ZERO), ANCHORS[2]],
    [ANCHORS[0], (41, after(20)), ANCHORS[2]],
    [ANCHORS[0], (20, after(41)), ANCHORS[2]],
    [ANCHORS[0], (1e-8, after(1)), (2e-8, after(2))],
    [*ANCHORS[:2], (1e200, after(40))],
    [ANCHORS[0], (20, after(23)), ANCHORS[2]],  # cut within an otherwise 1:1 fit
    [ANCHORS[0], (20, after(21)), (40, after(42))],  # consistent but too fast
    [ANCHORS[0], (20, after(19)), (40, after(38))],  # consistent but too slow
])
def test_unverified_recording_is_rejected(anchors):
    with pytest.raises(ValueError):
        RecordingCalibration.from_anchors(anchors)


@pytest.mark.parametrize("bad", [True, "1", None, float("nan"), float("inf"), 10**400])
def test_reject_invalid_numeric_inputs(bad):
    clock = ReplayClock(ZERO, after(1))
    fit = RecordingCalibration.from_anchors(ANCHORS, tolerance=0)
    for method in (clock.at, clock.frame_times, fit.at):
        with pytest.raises(ValueError):
            method(bad)
    with pytest.raises(ValueError):
        RecordingCalibration.from_anchors(ANCHORS, tolerance=bad)
    with pytest.raises(ValueError):
        RecordingCalibration.from_anchors([(bad, ZERO), *ANCHORS[1:]])
