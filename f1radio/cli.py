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


def _cmd_timeline(args):
    from f1radio.replay import RadioTimeline, _timestamp

    data = RadioTimeline.from_file(args.file)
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
    clips = data.clips if args.at is None else data.visible_at(_timestamp(args.at))
    if args.play is not None and not 1 <= args.play <= len(clips):
        raise ValueError("Choose a visible clip number starting at 1")
    print(f"{data.year} {_text(data.race)} ({_text(data.session_type)}) | {len(clips)} visible clips")
    for index, clip in enumerate(clips, start=1):
        status = "local audio" if clip.local_path else "marker"
        label = f"{clip.date}  {_text(clip.driver)}  {status}"
        if args.details:
            ctx = clip.context
            fields = [f"Lap {clip.lap}" if clip.lap is not None else None,
                      f"P{ctx.position}" if ctx.position is not None else None,
                      ctx.compound, ctx.gap_to_leader]
            label = "  ".join([f"{index:>3}", label] + [_text(x) for x in fields if x])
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
    if data.bookmarks and args.at is None:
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


def main(argv: list[str] | None = None) -> None:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="f1radio",
        description="📻 F1 team radio clips enriched with race context",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"f1radio {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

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
    for command in (info_parser, export_parser, highlights, moments):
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

    for command in (dl_parser, info_parser, export_parser, coverage, moments, highlights):
        command.add_argument("--source", choices=("openf1", "f1archive", "merged"),
                             default="openf1", help="Radio index to use (default openf1)")

    timeline = subparsers.add_parser("timeline", help="Inspect a local radio JSON file offline")
    timeline.add_argument("file")
    scope = timeline.add_mutually_exclusive_group()
    scope.add_argument("--bookmarks", action="store_true", help="List separate lap-only bookmarks")
    scope.add_argument("--at", help="Only show clips through an ISO time with UTC offset")

    timeline.add_argument("--details", action="store_true", help="Show clip numbers and saved race context")
    timeline.add_argument("--play", type=int, metavar="N", help="Play visible clip or bookmark N (1-based)")

    # cache
    cache_parser = subparsers.add_parser(
        "cache",
        help="Manage local cache",
    )
    cache_sub = cache_parser.add_subparsers(dest="cache_command")
    cache_sub.add_parser("list", help="List cached sessions")
    cache_sub.add_parser("clear", help="Clear all cached data")

    args = parser.parse_args(argv)

    if args.command in ("info", "export", "highlights", "moments"):
        if getattr(args, "file", None) is not None:
            if args.year is not None or args.session_key is not None or args.source != "openf1":
                parser.error("use --file on its own")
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

    if args.command == "download":
        _cmd_download(args)
    elif args.command == "info":
        _cmd_info(args)
    elif args.command in ("coverage", "export", "highlights", "moments", "sources"):
        commands = {"coverage": _cmd_coverage, "export": _cmd_export, "sources": _cmd_sources,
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
