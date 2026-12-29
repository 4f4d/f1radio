# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Turn local timestamps and recording positions into a portable replay file."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from f1radio.clock import RecordingCalibration, ReplayClock, filename_utc
from f1radio.recording import Segment
from f1radio.schema import check_timeline, mark_timeline
from f1radio.replay import RadioTimeline, _read_json, _timestamp
from f1radio.timing import RaceTiming, load_timing, resolve_race
from f1radio.utils import resolve_session_type


def _race(data):
    kind = data.get("session_type")
    if not isinstance(kind, str) or resolve_session_type(kind) != "Race":
        raise ValueError("TracingInsights timing requires a Grand Prix Race, not a Sprint or practice")
    race, key = resolve_race(data.get("year"), data.get("race"))
    if data.get("session_key") is not None and data["session_key"] != key:
        raise ValueError("Session key does not match the race")
    return race, key


def _prepare(row, offset, calibration):
    """Preserve the published clock when a second, less certain clock is present."""
    if not isinstance(row, dict):
        raise ValueError("Expected a clip object")
    if "date" in row:
        _timestamp(row["date"])
    if "recording_end_seconds" in row:
        if "recording_seconds" not in row or "segment" in row:
            raise ValueError("Provide recording_seconds and recording_end_seconds together")
        row["segment"] = Segment(row["recording_seconds"], row["recording_end_seconds"]).to_dict()
    if "recording_seconds" in row:
        if calibration is None or "date" in row or "filename" in row:
            raise ValueError("recording_seconds needs anchors and no other timestamp")
        if "segment" in row and (not isinstance(row["segment"], dict)
                                 or row["segment"].get("start_seconds") != row["recording_seconds"]):
            raise ValueError("Calibrated segment start must match recording_seconds")
        row["date"] = calibration.at(row["recording_seconds"]).isoformat()
        row["timing"] = "calibrated"
    if "filename" not in row and "date" not in row and isinstance(row.get("local_path"), str):
        row["filename"] = Path(row["local_path"]).name
    if offset is not None and "date" in row and "filename" not in row:
        # Published exports contain a URL and often a hashed cache filename.
        # Parse the original basename inertly, never follow the link.
        url = row.get("recording_url")
        if isinstance(url, str) and url.startswith("https://livetiming.formula1.com/static/"):
            basename = url.rsplit("/", 1)[-1]
            try:
                row["filename_utc"] = filename_utc(basename, offset).isoformat()
            except ValueError:
                pass  # An unrecognized optional name cannot invalidate a published date.
    if "filename" in row:
        if offset is None:
            raise ValueError("A dated filename requires a circuit UTC offset")
        local = filename_utc(row["filename"], offset)
        if "date" not in row:
            row["date"] = local.isoformat()
            row["timing"] = "filename"
        else:
            row["filename_utc"] = local.isoformat()
    if "date" not in row:
        raise ValueError("Expected date, filename or recording_seconds")
    if "timing" not in row:
        sources = row.get("sources", [])
        url = row.get("recording_url")
        published = (isinstance(url, str) and url.startswith("https://livetiming.formula1.com/static/")) or (
            isinstance(sources, list) and any(name in ("openf1", "f1archive") for name in sources)
        )
        row["timing"] = "published" if published else "marker"


def _retained_path(path, directory):
    if not path:
        return None
    try:
        return str(Path(path).relative_to(directory))
    except ValueError:
        raise ValueError("Only recordings inside the manifest directory can be retained") from None


def _marker(clip, row, directory, keep_audio, clock, timing):
    when = _timestamp(clip.date)
    result = clip.to_dict()
    result.pop("recording_url")
    result.pop("local_path")
    if keep_audio and clip.local_path:
        result["local_path"] = _retained_path(clip.local_path, directory)
    result = {k: v for k, v in result.items() if v is not None and v != "" and v != []}
    result.update(elapsed_seconds=clock.elapsed(when), phase=clock.phase(when))
    if "reported_lap" in row:
        if type(row["reported_lap"]) is not int or row["reported_lap"] < 0:
            raise ValueError("Invalid reported lap")
        result["reported_lap"] = row["reported_lap"]
    if timing is not None:
        lap = timing.lap_at(clip.driver, when)
        if lap is not None:
            if clip.lap is not None and clip.lap != lap:
                result.setdefault("reported_lap", clip.lap)
            result["lap"] = lap
            result["context_lap_number"] = lap
    if "filename_utc" in row:
        other = _timestamp(row["filename_utc"])
        result["filename_utc"] = other.isoformat()
        result["date_minus_filename_seconds"] = (when - other).total_seconds()
    return result


def sync_timeline(path, *, origin: Optional[datetime] = None, end: Optional[datetime] = None,
                  utc_offset: Optional[timedelta] = None,
                  calibration: Optional[RecordingCalibration] = None,
                  timing: Optional[RaceTiming] = None, tracinginsights: bool = False,
                  offline: bool = False, keep_audio: bool = False) -> dict:
    """Create a replay manifest. Only tracinginsights=True permits a network request.

    Explicit first/last frame times take precedence over inferred timing. Relative
    audio paths are opt-in and the result must then stay beside its input.
    """
    from f1radio.timing import validate_identity

    source = Path(path).expanduser().resolve()
    data = _read_json(source)
    if not isinstance(data, dict) or not isinstance(data.get("clips"), list):
        raise ValueError("Expected a timeline with a clips array")
    check_timeline(data)
    if not isinstance(data.get("session_type"), str):
        raise ValueError("Expected a session type")
    validate_identity(data.get("year"), data.get("race"), data["session_type"], data.get("session_key"))
    # Pin legacy identities before timing enrichment can change labels or dates.
    original = data
    data = dict(data, clips=[row.copy() if isinstance(row, dict) else row for row in data["clips"]])
    if tracinginsights:
        if timing is not None:
            raise ValueError("Provide timing or request TracingInsights, choose one")
        name, _ = _race(data)
        timing = load_timing(data["year"], name, offline=offline)
    if timing is not None:
        if _race(data) != (timing.race, timing.session_key) or data["year"] != timing.year:
            raise ValueError("Timing does not match this session")
        data.update(race=timing.race, session_key=timing.session_key, session_type="Race")
        if utc_offset is None:
            utc_offset = timing.utc_offset
    if origin is None and "replay_origin" in data:
        origin = _timestamp(data["replay_origin"])
    if end is None and "replay_end" in data:
        end = _timestamp(data["replay_end"])
    if timing is not None:
        origin = origin if origin is not None else timing.origin
        end = end if end is not None else timing.end
    if origin is None:
        raise ValueError("Supply the first frame with --origin or use --tracinginsights")
    clock = ReplayClock(origin, end)
    for row in data["clips"]:
        _prepare(row, utc_offset, calibration)
    timeline = RadioTimeline._from_data(data, source.parent, identity_data=original)
    if timing is not None:
        # Allow nearby pre-grid and post-race messages, never import another day.
        first, last = timing.origin - timedelta(hours=3), timing.end + timedelta(hours=3)
        if any(not first <= stamp <= last for stamp in [clock.origin, clock.end, *timeline._times]):
            raise ValueError("Replay or marker time falls outside the selected race window")
    rows = sorted(data["clips"], key=lambda row: _timestamp(row["date"]))
    markers = [_marker(clip, row, source.parent, keep_audio, clock, timing)
               for clip, row in zip(timeline.clips, rows)]
    bookmarks = []
    for item in timeline.bookmarks:
        record = dict(driver=item.driver, lap=item.lap, note=item.note)
        if keep_audio and item.local_path:
            record["local_path"] = _retained_path(item.local_path, source.parent)
        bookmarks.append(record)
    result = dict(year=timeline.year, race=timeline.race, session_type=timeline.session_type,
                  session_key=timeline.session_key, replay_origin=clock.origin.isoformat(),
                  clips=markers, bookmarks=bookmarks)
    if "bookmark_references" in data:
        result["bookmark_references"] = data["bookmark_references"]
    if timeline.recording:
        result["recording"] = timeline.recording.portable()
        if keep_audio and timeline.recording.path:
            result["recording"]["local_path"] = Path(timeline.recording.path).relative_to(
                source.parent).as_posix()
    if timeline.archive_key:
        result["archive_key"] = timeline.archive_key
    if clock.end is not None:
        result["replay_end"] = clock.end.isoformat()
    if calibration is not None:
        result["calibration"] = dict(rate=calibration.rate, max_error=calibration.max_error)
    elif "calibration" in data:
        fit = data["calibration"]
        if (not isinstance(fit, dict) or set(fit) != {"rate", "max_error"}
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in fit.values())
                or not 0.99 <= fit["rate"] <= 1.01 or fit["max_error"] < 0):
            raise ValueError("Invalid recording calibration")
        result["calibration"] = fit
    return mark_timeline(result)
