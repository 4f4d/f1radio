# Copyright 2026 4f4d
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Command-line interface for f1radio."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from textwrap import fill

from f1radio._version import __version__


def _cmd_download(args: argparse.Namespace) -> None:
    """Download and cache a session."""
    import f1radio

    print(f"Loading {args.year} {args.race} ({args.session})...")
    try:
        session = f1radio.load(
            year=args.year,
            race=args.race,
            session=args.session,
            verbose=False,
            force_refresh=args.force, source=args.source, audio=True,
        )
        print(f"\n✓ {_text(session)}")
        print(f"  {len(session.clips)} clips from {len(session.drivers)} drivers")
        if session.driver_counts:
            top = list(session.driver_counts.items())[:5]
            top_str = ", ".join(f"{d} ({n})" for d, n in top)
            print(f"  Most active: {_text(top_str)}")
    except Exception as e:
        print(f"✗ Error: {_text(e)}", file=sys.stderr)
        sys.exit(1)


def _session(args, *, enrich=False):
    import f1radio

    options = dict(audio=False, enrich=enrich, verbose=False, offline=args.offline, source=args.source,
                   spoiler_free=getattr(args, "spoiler_free", False))
    if args.session_key is not None:
        return f1radio.load_by_key(args.session_key, **options)
    return f1radio.load(args.year, args.race, args.session, **options)


def _cmd_coverage(args):
    import f1radio

    results = f1radio.coverage(args.year, args.session, offline=args.offline, source=args.source,
                               force_refresh=args.force)
    if args.json:
        print(json.dumps(results))
        return
    for item in results:
        count = "?" if item["clips"] is None else str(item["clips"])
        key = item["session_key"] or item.get("archive_key") or "-"
        print(f"{_text(key)}  {count:>3}  {_text(item['status']):<18}  {_text(item['race'])}")
    if not results:
        print("No matching sessions in cache." if args.offline else "No matching sessions.")


def _print_sources(report):
    for name, data in report["providers"].items():
        count = "?" if data["clips"] is None else str(data["clips"])
        detail = f"  HTTP {data['http_status']}" if "http_status" in data else ""
        if "mirrors_listed" in data:
            detail += f"  {data['mirrors_listed']} mirrors listed"
        print(f"  {name:<10}  {count:>3}  {data['status']}{detail}")
    if report["conflicts"]:
        print(f"  {len(report['conflicts'])} conflicting records. Inspect sources --json for details.")
    if report.get("recap"):
        print(f"  Official Radio Rewind compilation (external link)  {report['recap']}")


def _cmd_sources(args):
    import f1radio

    report = f1radio.sources(args.year, args.race, args.session, offline=args.offline,
                             force_refresh=args.force)
    if args.json:
        print(json.dumps(report, allow_nan=False))
        return
    print(f"{report['year']} {_text(report['race'])} ({_text(report['session_type'])})")
    _print_sources(report)
    count = "unknown" if report["clips"] is None else report["clips"]
    print(f"  Combined    {count} clips, {report['shared']} shared, {report['status']}")
    print("  Audio availability unchecked. Index entries only.")


def _driver(value):
    return int(value) if value and value.isdecimal() else value


def _window(value):
    from f1radio.highlights import _check_window

    try:
        seconds = float(value)
        _check_window(seconds)
    except ValueError as error:
        raise argparse.ArgumentTypeError("choose a number between 0 and 3600 seconds") from error
    return seconds


def _event_name(value):
    name = value.lower().replace("-", "_")
    return "pit_stop" if name == "pit" else name


def _cmd_export(args):
    suffix = Path(args.output).suffix.lower()
    if suffix not in (".json", ".csv"):
        raise ValueError("Choose a .json or .csv output file")
    driver = _driver(args.driver)
    source = _session(args, enrich=not args.basic)
    if source.session_key is None and (args.event is not None or args.lap is not None):
        raise ValueError("Lap and event filters require OpenF1 race context")
    session = source.select(
        driver=driver, lap=args.lap, after=args.after, before=args.before, event=args.event,
    )
    export = session.export_json if suffix == ".json" else session.export_csv
    export(args.output, portable=True)
    print(f"Exported {len(session)} clips to {args.output}")


def _cmd_info(args: argparse.Namespace) -> None:
    """Show session info (from cache if available)."""
    try:
        session = _session(args)
        print(_text(session))
        if session.source_report:
            _print_sources(session.source_report)
        print(f"  Clips: {len(session.clips)}")
        print(f"  Drivers: {_text(', '.join(session.drivers))}")
        if session.time_range:
            print(f"  Time range: {session.time_range[0]} → {session.time_range[1]}")
        if session.driver_counts:
            print("  Clip counts:")
            for driver, count in session.driver_counts.items():
                print(f"    {_text(driver)}: {count}")
    except Exception as e:
        print(f"✗ Error: {_text(e)}", file=sys.stderr)
        sys.exit(1)


def _text(value):
    """Keep untrusted labels on a single printable terminal line."""
    return "".join(c if c.isprintable() else " " for c in str(value))


def _cmd_analysis(args):
    from f1radio.replay import RadioTimeline
    from f1radio.utils import _parse_iso_datetime

    grouped = args.command == "moments"
    if grouped and args.file is not None:
        source = RadioTimeline.from_file(args.file)
    else:
        source = _session(args, enrich=not grouped)
    driver = _driver(args.driver)
    if grouped:
        results = source.moments(window=args.window)
        if driver is not None:
            # Filter whole groups so the other participants remain visible.
            results = [m for m in results if any(
                c.driver_number == driver if isinstance(driver, int)
                else c.driver.casefold() == driver.strip().casefold() for c in m.clips
            )]
    else:
        selection = source.select(driver=driver, lap=args.lap)
        results = selection.highlights(events=args.event, window=args.window)
    if args.json:
        print(json.dumps([item.to_dict() for item in results], allow_nan=False))
        return
    print(f"{source.year} {_text(source.race)} ({_text(source.session_type)})")
    if not results:
        print("No multi-driver moments found." if grouped else "No matching highlights.")
        return
    if grouped:
        print(f"UTC           CLIPS  DRIVERS   (window {args.window:g}s)")
        for item in results:
            clock = _parse_iso_datetime(item.date).strftime("%H:%M:%S.%f")[:-3]
            print(f"{clock}  {len(item.clips):>5}  {_text(', '.join(item.drivers))}")
        return

    print("UTC       LAP  DRIVER  POS  TYRE          EVENT OFFSET FROM CLIP")
    for item in results:
        clip = item.clip
        clock = _parse_iso_datetime(clip.date).strftime("%H:%M:%S")
        position = f"P{_text(clip.context.position)}" if clip.context.position is not None else "-"
        lap = str(clip.lap) if clip.lap is not None else "-"
        tyre = _text(clip.context.compound or "-")
        prefix = f"{clock}  {lap:>3}  {_text(clip.driver):<6}  {position:>3}  {tyre:<12}  "
        for event in item.events:
            offset = f"{event.offset_seconds:+.3f}s"
            print(fill(f"{offset}  {_text(event.description)}", width=96,
                       initial_indent=prefix, subsequent_indent=" " * len(prefix)))
            prefix = " " * len(prefix)


def _save_manifest(path, data, *, announce=True):
    from f1radio.cache import _atomic_json

    target = Path(path).expanduser()
    if target.suffix.lower() != ".json":
        raise ValueError("Choose a .json output file")
    if target.exists() or target.is_symlink():
        raise ValueError("Choose a new output file to preserve the existing file")
    if len(json.dumps(data, indent=2, allow_nan=False).encode()) > 8 * 1024 * 1024:
        raise ValueError("Timeline exceeds 8 MiB. Export a smaller selection")
    _atomic_json(target, data, indent=2)
    if announce:
        print(f"Saved {_text(target)}")


def _cmd_cues(args):
    from f1radio.cues import CueSheet
    from f1radio.replay import _timestamp

    if args.file:
        if args.year is not None or args.race is not None:
            raise ValueError("Use --file on its own instead of YEAR RACE")
        sheet = CueSheet.from_file(args.file)
    elif args.year is not None and args.race:
        sheet = CueSheet.builtin(args.year, args.race)
    else:
        raise ValueError("Supply YEAR RACE or --file SHEET.json")
    if args.at is not None:
        sheet = sheet.through(_timestamp(args.at))
    if args.output:
        _save_manifest(args.output, sheet.timeline_dict())
    elif args.json:
        print(json.dumps(sheet.to_dict(), allow_nan=False))
    elif args.open is not None:
        import webbrowser

        if not 1 <= args.open <= len(sheet.cues):
            raise ValueError("Choose a visible reference number starting at 1")
        url = sheet.cues[args.open - 1].link
        if not webbrowser.open(url):
            raise ValueError(f"No browser available. Open {url}")
    else:
        print(f"{sheet.year} {_text(sheet.race)} ({sheet.session_type}) | "
              f"{len(sheet.cues)} video references")
        print("Event times mark race events. Lap ranges have no exact UTC time.")
        for i, cue in enumerate(sheet.cues, 1):
            print(f"{i:>3}  {cue.driver:<5}  Lap {cue.lap_label:<5}  {cue.confidence:<5}  "
                  f"{cue.date or '-'}  {cue.note}\n     {cue.link}")


def _cmd_timing(args):
    from f1radio.timing import load_timing

    timing = load_timing(args.year, args.race, offline=args.offline, force=args.force)
    finishes = {driver: stamp.isoformat() for driver, stamp in
                sorted(timing.finish_times.items(), key=lambda item: item[1])}
    result = dict(year=timing.year, race=timing.race, session_key=timing.session_key,
                  session_type="Race", replay_origin=timing.origin.isoformat(),
                  replay_end=timing.end.isoformat(), utc_offset_seconds=int(timing.utc_offset.total_seconds()),
                  finish_times=finishes)
    if args.events:
        result["events"] = [dict(date=e.date.isoformat(), lap=e.lap, message=e.message)
                            for e in timing.events]
    if args.json:
        print(json.dumps(result, allow_nan=False))
        return
    print(f"{timing.year} {timing.race} | TracingInsights | Race #{timing.session_key}")
    print(f"First lap starts  {timing.origin.isoformat()}\nLast crossing     {timing.end.isoformat()}")
    print(f"{len(finishes)} finish references")
    for driver, stamp in finishes.items():
        print(f"  {driver}  {stamp}")
    for event in result.get("events", []):
        print(f"  {event['date']}  Lap {event['lap'] or '-'}  {_text(event['message'])}")


def _offset(value):
    import re
    from datetime import timedelta

    match = re.fullmatch(r"([+-])([0-9]{2}):([0-5][0-9])", value)
    if not match:
        raise ValueError("Use a circuit UTC offset such as +05:30 or --utc-offset=-04:00")
    delta = timedelta(hours=int(match[2]), minutes=int(match[3]))
    if delta > timedelta(hours=14):
        raise ValueError("Circuit UTC offset must be within 14 hours")
    return -delta if match[1] == "-" else delta


def _cmd_sync(args):
    from f1radio.clock import RecordingCalibration
    from f1radio.replay import _timestamp
    from f1radio.sync import sync_timeline

    calibration = None
    if args.anchor:
        anchors = []
        for item in args.anchor:
            seconds, sep, utc = item.partition("=")
            if not sep:
                raise ValueError("Use --anchor MEDIA_SECONDS=ISO_TIME")
            anchors.append((float(seconds), _timestamp(utc)))
        calibration = RecordingCalibration.from_anchors(
            anchors, tolerance=1.0 if args.tolerance is None else args.tolerance)
    elif args.tolerance is not None:
        raise ValueError("--tolerance requires recording anchors")
    if args.keep_audio and (not args.output or Path(args.output).expanduser().resolve().parent
                            != Path(args.file).expanduser().resolve().parent):
        raise ValueError("--keep-audio requires a new output beside the input file")
    data = sync_timeline(
        args.file, origin=_timestamp(args.origin) if args.origin is not None else None,
        end=_timestamp(args.end) if args.end is not None else None,
        utc_offset=_offset(args.utc_offset) if args.utc_offset is not None else None,
        calibration=calibration, tracinginsights=args.tracinginsights,
        offline=args.offline, keep_audio=args.keep_audio)
    if args.json:
        print(json.dumps(data, allow_nan=False))
        return
    if args.output:
        _save_manifest(args.output, data)
    print(f"{data['year']} {_text(data['race'])} | Replay origin {data['replay_origin']}")
    if calibration:
        print(f"UTC seconds per media second {calibration.rate:.6f}  "
              f"Max check error {calibration.max_error:.6f}s")
    print("ELAPSED (s)  PHASE  DRIVER  LAP  TIMING      UTC")
    for clip in data["clips"]:
        delta = clip.get("date_minus_filename_seconds")
        difference = "" if delta is None else f"  date minus filename {delta:+.3f}s"
        print(f"{clip['elapsed_seconds']:>11.3f}  {clip['phase']:<5}  {_text(clip['driver']):<6}  "
              f"{str(clip.get('lap', '-')):>3}  {clip['timing']:<10}  {clip['date']}{difference}")
    if data["bookmarks"]:
        print(f"{len(data['bookmarks'])} separate lap bookmarks")


def _sync_commands(subparsers):
    cues = subparsers.add_parser("cues", help="Inspect official video references or a community sheet")
    cues.add_argument("year", type=int, nargs="?")
    cues.add_argument("race", nargs="?")
    cues.add_argument("--file", help="Local community sheet instead of YEAR RACE")
    cues.add_argument("--at", help="Exclude untimed and later references at this ISO cutoff")
    action = cues.add_mutually_exclusive_group()
    action.add_argument("--json", action="store_true", help="Print an editable community sheet")
    action.add_argument("-o", "--output", help="Save a new replay timeline JSON file")
    action.add_argument("--open", type=int, metavar="N", help="Open visible reference N on YouTube")

    timing = subparsers.add_parser("timing", help="Get 2026 Race timing from TracingInsights")
    timing.add_argument("year", type=int)
    timing.add_argument("race")
    timing.add_argument("--events", action="store_true", help="Include race control messages")
    timing.add_argument("--json", action="store_true")
    mode = timing.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use cached timing only")
    mode.add_argument("--force", action="store_true", help="Refresh cached timing")

    sync = subparsers.add_parser("sync", help="Align a local timeline with the replay clock")
    sync.add_argument("file")
    sync.add_argument("--origin", help="Actual first replay frame, ISO time with UTC offset")
    sync.add_argument("--end", help="Final replay frame, ISO time with UTC offset")
    sync.add_argument("--utc-offset", help="Circuit offset for filenames, e.g. --utc-offset=-04:00")
    sync.add_argument("--tracinginsights", action="store_true", help="Use independent 2026 Race timing")
    sync.add_argument("--offline", action="store_true", help="Never fetch missing timing")
    sync.add_argument("--anchor", action="append", metavar="SECONDS=ISO_TIME",
                      help="Repeat at least three times for an uncut recording")
    sync.add_argument("--tolerance", type=float, help="Maximum interior anchor error in seconds (default 1)")
    sync.add_argument("--keep-audio", action="store_true", help="Preserve valid relative MP3 paths beside input")
    result = sync.add_mutually_exclusive_group()
    result.add_argument("-o", "--output", help="Save a new replay timeline JSON file")
    result.add_argument("--json", action="store_true", help="Print the portable replay timeline")


def _cmd_attach(args):
    from f1radio.recording import Segment, attach_recording

    segments = {}
    for item in args.segment or ():
        try:
            number, positions = item.split("=", 1)
            start, end = positions.split(":")
            index = int(number)
            segment = Segment(float(start), float(end))
        except ValueError as error:
            raise ValueError("Use --segment N=START:END with increasing media seconds") from error
        if index in segments:
            raise ValueError(f"Duplicate segment for clip {index}")
        segments[index] = segment
    audio = Path(args.audio).expanduser()
    target = (Path(args.output).expanduser() if args.output else
              audio.parent / (Path(args.file).stem + "-attached.json"))
    data = attach_recording(args.file, audio, segments=segments, directory=target.resolve().parent)
    _save_manifest(target, data)


def _cmd_share(args):
    from f1radio.replay import RadioTimeline

    timeline = RadioTimeline.from_file(args.file)
    _save_manifest(args.output, timeline.portable_dict())
    print("No audio paths included. Review notes and context before sharing.")


def _cmd_timeline(args):
    from f1radio.replay import RadioTimeline, _timestamp

    data = RadioTimeline.from_file(args.file)
    if args.jsonl:
        from f1radio.queries import print_jsonl
        return print_jsonl(data, args)
    if args.bookmarks:
        print(f"{data.year} {_text(data.race)} ({_text(data.session_type)}) | "
              f"{len(data.bookmarks)} lap bookmarks, unsynchronized")
        if args.play is not None and not 1 <= args.play <= len(data.bookmarks):
            raise ValueError("Choose a bookmark number starting at 1")
        for index, item in enumerate(data.bookmarks, start=1):
            status = "local audio" if item.audio_available else "note"
            print(f"{index:>3}  Lap {item.lap}  {_text(item.driver)}  {status}  {_text(item.note)}")
        if args.play is not None:
            data.bookmarks[args.play - 1].play()
        return
    if args.elapsed is not None:
        clips = data.visible_at_elapsed(args.elapsed)
    elif args.post_race:
        clips = data.post_race()
    else:
        clips = data.clips if args.at is None else data.visible_at(_timestamp(args.at))
    if args.play is not None and not 1 <= args.play <= len(clips):
        raise ValueError("Choose a visible clip number starting at 1")
    print(f"{data.year} {_text(data.race)} ({_text(data.session_type)}) | {len(clips)} visible clips")
    for index, clip in enumerate(clips, start=1):
        if clip.segment:
            status = "local segment" if clip.recording_path else "unbound segment"
        else:
            status = "local audio" if clip.local_path else "marker"
        label = f"{clip.date}  {_text(clip.driver)}  {status}"
        if args.details:
            ctx = clip.context
            fields = [f"Lap {clip.lap}" if clip.lap is not None else None,
                      f"P{ctx.position}" if ctx.position is not None else None,
                      ctx.compound, ctx.gap_to_leader]
            label = "  ".join([f"{index:>3}", label] + [_text(x) for x in fields if x])
            if clip.segment:
                label += f"  {clip.segment.start_seconds:g}–{clip.segment.end_seconds:g}s"
            if clip.timing:
                label += f"  {clip.timing}"
            if clip.sources:
                label += "  [" + ", ".join(clip.sources) + "]"
        if clip.note:
            label += "  " + _text(clip.note)
        print(label)
        if args.details:
            for event in ctx.events + ctx.overtakes + ctx.pit_stops:
                print(f"      {_text(event)}")
    if args.play is not None:
        clips[args.play - 1].play()
    if data.bookmarks and args.at is None and args.elapsed is None and not args.post_race:
        print(f"{len(data.bookmarks)} separate lap bookmarks. Use --bookmarks to view them.")


def _cmd_cache_list(args: argparse.Namespace) -> None:
    """List cached sessions."""
    import f1radio

    info = f1radio.cache_info()
    if not info["sessions"]:
        print("No cached sessions.")
        return

    print(f"Cache directory: {info['cache_dir']}")
    print(f"Total size: {info['total_size_mb']} MB")
    print()
    for name, details in info["sessions"].items():
        print(f"  {_text(name)}")
        print(f"    Size: {details['size_mb']} MB | MP3s: {details['mp3_count']}")


def _cmd_cache_clear(args: argparse.Namespace) -> None:
    """Clear cache."""
    import f1radio

    count = f1radio.clear_cache()
    if count > 0:
        print(f"✓ Cleared {count} cached session(s)")
    else:
        print("Cache is already empty")


def _cmd_tui(args):
    try:
        from f1radio.tui import RadioApp
    except ModuleNotFoundError as error:
        if error.name not in ("textual", "rich"):
            raise
        raise RuntimeError("Install with python -m pip install 'f1radio[tui]'") from error
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("The browser needs an interactive terminal. Use info or export for scripts.")
    RadioApp(args).run()


def _cmd_studio(args):
    """Open the local-only browser workspace."""
    from f1radio.studio import serve
    serve(args)


def main(argv: list[str] | None = None) -> None:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="f1radio",
        description="F1 team radio clips with race context",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"f1radio {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    tui = subparsers.add_parser("tui", help="Browse and play clips in the terminal (tui extra)")
    tui.add_argument("--file", help="Open a local timeline JSON file offline")
    tui.add_argument("--model-dir", help="Verified local MiniLM directory for ranked speech search")
    tui.add_argument("--library", help="Local transcript directory")
    tui.add_argument("--basic", action="store_true", help="Skip race context for session lookups")
    tui.set_defaults(func=_cmd_tui)

    studio = subparsers.add_parser(
        "studio", help="Open Radio Studio and Race Replay on this computer"
    )
    studio.add_argument("--file", help="Open a local f1radio timeline, without network access")
    studio.add_argument("--year", type=int, help="Load a race season, such as 2025")
    studio.add_argument("--race", help="Race name or location")
    studio.add_argument("--session", default="R", help="Session type: R, Q, FP1, FP2, FP3, S, SQ")
    studio.add_argument("--driver", help="Show one driver code")
    studio.add_argument("--source", choices=("openf1", "merged", "f1archive"), default="merged")
    studio.add_argument("--offline", action="store_true", help="Use existing local cache only")
    studio.add_argument("--download-audio", action="store_true",
                        help="Download recordings for the selected session")
    studio.add_argument("--no-browser", action="store_true",
                        help="Print the local URL without opening a browser")
    studio.add_argument("--cache", help="Read one Race Replay session cache without changing it")
    timing = studio.add_mutually_exclusive_group()
    timing.add_argument("--metadata", help="Use a saved radio metadata response with --cache")
    timing.add_argument("--f1archive", action="store_true",
                        help="Recover selected cache timing from F1Archive with --cache")
    timing.add_argument("--utc-offset", help="Local filename UTC offset for --cache")
    studio.add_argument("--origin", help="First replay frame UTC timestamp for --cache")
    studio.add_argument("--end", help="Last replay frame UTC timestamp for --cache")
    studio.set_defaults(func=_cmd_studio)

    # download
    dl_parser = subparsers.add_parser(
        "download",
        help="Download and cache a session",
    )
    dl_parser.add_argument("year", type=int, help="Season year (e.g., 2024)")
    dl_parser.add_argument("race", help='Race name (e.g., "Monza", "Italian")')
    dl_parser.add_argument(
        "session",
        nargs="?",
        default="R",
        help="Session type: R, Q, FP1, FP2, FP3, S, SQ (default: R)",
    )
    dl_parser.add_argument(
        "--force", "-f",
        action="store_true",
        help="Force re-download even if cached",
    )

    # info
    info_parser = subparsers.add_parser(
        "info",
        help="Show session info",
    )
    export_parser = subparsers.add_parser("export", help="Save filtered metadata without local paths")
    from f1radio.highlights import EVENT_TYPES
    highlights = subparsers.add_parser(
        "highlights", help="Match clips with nearby race events",
        description="Match clips to driver and track events. Positive offsets follow the clip.",
    )
    moments = subparsers.add_parser(
        "moments", help="Group clips from different drivers by UTC time",
        description="Group from the first clip in each window. Only groups with multiple drivers qualify.",
    )
    for command in (info_parser, export_parser, highlights, moments, tui):
        command.add_argument("year", type=int, nargs="?")
        command.add_argument("race", nargs="?")
        command.add_argument("session", nargs="?", default="R")
        command.add_argument("--session-key", type=int, help="Exact OpenF1 key instead of YEAR RACE")
        command.add_argument("--offline", action="store_true", help="Only use cached data")

    export_parser.add_argument("-o", "--output", required=True, help="Output .json or .csv file")
    for command in (export_parser, highlights, moments):
        command.add_argument("--driver", help="Driver code or racing number")
    for command in (export_parser, highlights):
        command.add_argument("--lap", type=int)
        command.add_argument("--spoiler-free", action="store_true", help="Exclude events after each clip")
    for command in (highlights, moments):
        command.add_argument("--json", action="store_true", help="Emit a JSON array instead of a table")
    highlights.add_argument("--event", action="append", type=_event_name, choices=EVENT_TYPES,
                            help="Repeat for multiple kinds. Generic race_control notices are opt-in.")
    highlights.add_argument("--window", type=_window, default=30, metavar="SECONDS",
                            help="Inclusive distance from each clip, 0 to 3600 (default 30)")
    moments.add_argument("--window", type=_window, default=0, metavar="SECONDS",
                         help="Maximum group span, 0 to 3600 (default exact timestamps)")
    moments.add_argument("--file", help="Use a local timeline JSON file instead of a session")
    export_parser.add_argument("--event", help="Race control text, pit or overtake")
    export_parser.add_argument("--after", help="Inclusive session time HH:MM:SS")
    export_parser.add_argument("--before", help="Inclusive session time HH:MM:SS")
    export_parser.add_argument("--basic", action="store_true", help="Skip race context")

    coverage = subparsers.add_parser("coverage", help="List historical radio counts by session")
    coverage.add_argument("year", type=int)
    coverage.add_argument("session", nargs="?", default="R")
    coverage.add_argument("--json", action="store_true")
    group = coverage.add_mutually_exclusive_group()
    group.add_argument("--offline", action="store_true", help="Only list cached sessions")
    group.add_argument("--force", action="store_true", help="Refresh radio indexes")

    sources = subparsers.add_parser("sources", help="Compare historical radio indexes without audio")
    sources.add_argument("year", type=int)
    sources.add_argument("race")
    sources.add_argument("session", nargs="?", default="R")
    sources.add_argument("--json", action="store_true")
    source_mode = sources.add_mutually_exclusive_group()
    source_mode.add_argument("--offline", action="store_true", help="Inspect cached indexes only")
    source_mode.add_argument("--force", action="store_true", help="Refresh both indexes")

    for command in (dl_parser, info_parser, export_parser, coverage, moments, highlights, tui):
        command.add_argument("--source", choices=("openf1", "f1archive", "merged"),
                             default="openf1", help="Radio index to use (default openf1)")

    timeline = subparsers.add_parser("timeline", help="Inspect a local radio JSON file offline")
    timeline.add_argument("file")
    timeline.add_argument("--jsonl", action="store_true", help="Emit one JSON record per UTC instant")
    scope = timeline.add_mutually_exclusive_group()
    scope.add_argument("--bookmarks", action="store_true", help="List separate lap-only bookmarks")
    scope.add_argument("--at", help="Only show clips through an ISO time with UTC offset")

    timeline.add_argument("--details", action="store_true", help="Show clip numbers and saved race context")
    timeline.add_argument("--play", type=int, metavar="N", help="Play visible clip or bookmark N (1-based)")

    scope.add_argument("--elapsed", type=float, metavar="SECONDS", help="Show through this replay frame")
    scope.add_argument("--post-race", action="store_true", help="Only show markers after the final frame")
    _sync_commands(subparsers)
    from f1radio.availability import register_commands as register_availability
    from f1radio.demo import register_commands as register_demo
    from f1radio.local_cache import register_commands as register_cache
    from f1radio.queries import register_commands as register_queries
    from f1radio.project_cli import register_commands as register_projects
    from f1radio.schema import register_commands as register_schema
    from f1radio import benchmark, conversations, index, quality, review, search, speech, subtitles, transcription
    for module in (speech, transcription, search, review, subtitles, quality, index, conversations, benchmark):
        module.register_commands(subparsers)
    register_schema(subparsers)
    register_demo(subparsers)
    register_availability(subparsers)
    register_cache(subparsers)
    register_queries(subparsers)
    register_projects(subparsers)

    attach = subparsers.add_parser("attach", help="Bind a local MP3 to independent replay segments")
    attach.add_argument("file", help="Timeline or shared segment sheet")
    attach.add_argument("--audio", required=True, help="Your local recording (MP3)")
    attach.add_argument("--segment", action="append", metavar="N=START:END",
                        help="Clip number in UTC order and media seconds, repeat for more clips")
    attach.add_argument("-o", "--output", help="New JSON beside the recording (default FILE-attached.json)")
    attach.set_defaults(func=_cmd_attach)
    share = subparsers.add_parser("share", help="Write a portable timing sheet without local audio paths")
    share.add_argument("file")
    share.add_argument("-o", "--output", required=True, help="New JSON file for review")
    share.set_defaults(func=_cmd_share)

    # cache
    cache_parser = subparsers.add_parser(
        "cache",
        help="Manage local cache",
    )
    cache_sub = cache_parser.add_subparsers(dest="cache_command")
    cache_sub.add_parser("list", help="List cached sessions")
    cache_sub.add_parser("clear", help="Clear all cached data")

    args = parser.parse_args(argv)

    if args.command in ("info", "export", "highlights", "moments", "tui"):
        if getattr(args, "file", None) is not None:
            if args.year is not None or args.session_key is not None or args.source != "openf1":
                parser.error("use --file on its own")
        elif args.command == "tui" and args.year is None:
            pass  # No selector opens the local library.
        elif args.session_key is None and (args.year is None or not args.race):
            parser.error("provide YEAR RACE [SESSION] or --session-key KEY")
        if args.source == "f1archive" and args.session_key is not None:
            parser.error("for F1Archive use YEAR RACE [SESSION] instead of an OpenF1 key")
        if args.command == "highlights" and args.source == "f1archive":
            parser.error("highlights require OpenF1 event data, use --source merged")
        if args.session_key is not None and args.session_key <= 0:
            parser.error("session key must be positive")
        if getattr(args, "lap", None) is not None and args.lap < 0:
            parser.error("lap must be non-negative")
        if args.session_key is not None and args.year is not None:
            parser.error("use --session-key on its own")
        if args.command == "export" and args.basic and (args.lap is not None or args.event is not None):
            parser.error("--lap and --event require race context")

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    if hasattr(args, "func"):
        try:
            args.func(args)
        except Exception as error:
            parser.exit(1, f"Error: {_text(error)}\n")
    elif args.command == "download":
        _cmd_download(args)
    elif args.command == "info":
        _cmd_info(args)
    elif args.command in ("coverage", "export", "highlights", "moments", "sources", "cues", "timing", "sync"):
        commands = {"cues": _cmd_cues, "timing": _cmd_timing, "sync": _cmd_sync,
                    "coverage": _cmd_coverage, "export": _cmd_export, "sources": _cmd_sources,
                    "highlights": _cmd_analysis, "moments": _cmd_analysis}
        try:
            commands[args.command](args)
        except Exception as error:
            parser.exit(1, f"Error: {_text(error)}\n")
    elif args.command == "timeline":
        from f1radio.exceptions import PlaybackError
        try:
            _cmd_timeline(args)
        except (OSError, ValueError, OverflowError, PlaybackError) as error:
            parser.exit(1, f"Error: {_text(error)}\n")
    elif args.command == "cache":
        if args.cache_command == "list":
            _cmd_cache_list(args)
        elif args.cache_command == "clear":
            _cmd_cache_clear(args)
        else:
            cache_parser.print_help()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
