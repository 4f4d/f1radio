# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline project editor. Every change writes a separate project file."""

from __future__ import annotations

import json
from dataclasses import replace

from f1radio.projects import Project
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline


def _index(row, items):
    if not 1 <= row <= len(items):
        raise ValueError("Choose an existing row starting at 1")
    return row - 1


def _changes(args):
    changes = {}
    if args.note is not None:
        changes["note"] = args.note
    if args.favourite is not None:
        changes["favourite"] = args.favourite
    if args.tag is not None:
        changes["tags"] = tuple(args.tag)
    if args.trim is not None:
        try:
            start, end = args.trim.split(":")
            changes["trim"] = Segment(float(start), float(end))
        except ValueError as error:
            raise ValueError("Use --trim START:END in increasing source seconds") from error
    if getattr(args, "clear_trim", False):
        changes["trim"] = None
    return changes


def _write(args, project):
    action = args.action
    if action in ("create", "append"):
        changes = _changes(args)
        if args.pick and args.timeline:
            timeline = RadioTimeline.from_file(args.timeline)
            for row in args.pick:
                clip = timeline.clips[_index(row, timeline.clips)]
                project.add(timeline, clip, **changes)
        elif args.timeline or args.pick or changes or action == "append":
            raise ValueError("Supply --timeline FILE and at least one --pick N")
    elif action == "edit":
        changes = _changes(args)
        if args.title is not None:
            project.title = args.title
        if changes and args.row is not None:
            index = _index(args.row, project.entries)
            project.entries[index] = replace(project.entries[index], **changes)
        elif changes or args.row is not None or args.title is None:
            raise ValueError("Edit --title or choose --row N and one or more changes")
    elif action == "reorder":
        if sorted(args.rows) != list(range(1, len(project.entries) + 1)):
            raise ValueError("Supply every project row exactly once")
        project.entries = [project.entries[n - 1] for n in args.rows]
    elif action == "remove":
        project.entries.pop(_index(args.row, project.entries))
    project.save(args.output)


def _play(result):
    from f1radio.playback import play_audio, play_segment

    source = result.source
    if not source:
        reason = "source changed" if result.status == "ready" else result.status
        raise ValueError(f"Cannot play this row ({reason}). Check the local source")
    if source.end is None:
        play_audio(source.path)
    else:
        play_segment(source.path, source.start, source.end)


def _pick_count(project):
    count = len(project.entries)
    return "1 pick" if count == 1 else f"{count} picks"


def _run(args):
    from f1radio.cli import _text

    project = Project(args.title) if args.action == "create" else Project.from_file(args.file)
    matches = None
    if args.action == "resolve":
        timelines = [RadioTimeline.from_file(path) for path in args.timeline]
        matches = project.resolve(timelines, use_cache=not args.no_cache)
        if args.play is not None:
            _play(matches[_index(args.play, matches)])
    elif args.action != "inspect":
        _write(args, project)
        if not args.json:
            print(f"Saved {_text(args.output)} ({_pick_count(project)})")
            return
    if args.json:
        data = project.to_dict()
        if matches is not None:
            data["kind"] = "project_resolution"
            for row, match in zip(data["entries"], matches):
                row["status"] = match.status
        print(json.dumps(data, allow_nan=False))
        return
    print(f"{project.title} | {_pick_count(project)}")
    for n, entry in enumerate(project.entries, 1):
        labels = [f"{n:>3}", entry.race, entry.session_type, entry.date, entry.driver, entry.timing_basis]
        if matches is not None:
            labels.append(matches[n - 1].status)
        span = entry.trim or entry.segment
        if span:
            labels.append(f"{span.start_seconds:g}–{span.end_seconds:g}s")
        if entry.favourite:
            labels.append("★")
        labels.extend(f"#{tag}" for tag in entry.tags)
        if entry.note:
            labels.append(entry.note)
        print("  ".join(labels))


def register_commands(subparsers):
    parser = subparsers.add_parser("project", help="Edit and resolve an ordered shortlist offline")
    actions = parser.add_subparsers(dest="action", required=True)

    def command(name, help_text):
        item = actions.add_parser(name, help=help_text)
        item.set_defaults(func=_run)
        if name != "create":
            item.add_argument("file", help="Project JSON")
        if name not in ("inspect", "resolve"):
            item.add_argument("-o", "--output", required=True, help="New project JSON")
        item.add_argument("--json", action="store_true", help="Print machine-readable results")
        return item

    for name in ("create", "append", "edit"):
        item = command(name, {"create": "Start a new project", "append": "Add timeline rows",
                              "edit": "Change the title or a pick"}[name])
        if name != "append":
            item.add_argument("--title", required=name == "create")
        if name != "edit":
            item.add_argument("--timeline", required=name == "append", help="Local timeline JSON")
            item.add_argument("--pick", action="append", type=int, required=name == "append",
                              help="Timeline row starting at 1, repeat in the desired order")
        else:
            item.add_argument("--row", type=int, help="Project row starting at 1")
        item.add_argument("--note")
        tags = item.add_mutually_exclusive_group()
        tags.add_argument("--tag", action="append", help="Set tags, repeat for multiple tags")
        fav = item.add_mutually_exclusive_group()
        fav.add_argument("--favourite", action="store_true", default=None)
        trim = item.add_mutually_exclusive_group()
        trim.add_argument("--trim", metavar="START:END", help="Seconds from the start of the source file")
        if name == "edit":
            tags.add_argument("--clear-tags", dest="tag", action="store_const", const=[])
            fav.add_argument("--no-favourite", dest="favourite", action="store_false")
            trim.add_argument("--clear-trim", action="store_true")

    reorder = command("reorder", "Specify all project rows in a new order")
    reorder.add_argument("rows", nargs="+", type=int)
    command("remove", "Delete a project row").add_argument("row", type=int)
    command("inspect", "View picks without opening any media")
    resolve = command("resolve", "Check local availability and optionally play one pick")
    resolve.add_argument("--timeline", action="append", default=[], help="Trusted local timeline, repeatable")
    resolve.add_argument("--no-cache", action="store_true", help="Use only the supplied timelines")
    resolve.add_argument("--play", type=int, metavar="N", help="Play project row N starting at 1")
