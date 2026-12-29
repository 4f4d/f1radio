# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Inspect and correct local transcripts without running a recognizer."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from f1radio.projects import Project
from f1radio.replay import RadioTimeline
from f1radio.subtitles import parse_subtitles, render_subtitles
from f1radio.transcripts import Transcript, TranscriptStore, read_input, read_json, write_new

_LIMIT = 8 * 1024 * 1024
_GLOSSARY = {
    "tire": "tyre", "tires": "tyres", "inter meds": "intermediates",
    "d r s": "DRS", "under cut": "undercut", "over cut": "overcut",
    "le claire": "Leclerc", "ver stappen": "Verstappen",
}
_TERMS = re.compile(r"\b(?:" + "|".join(map(re.escape, _GLOSSARY)) + r")\b", re.I)
_STOCK = re.compile(r"\bcancel(?:\s+the)?\s+(stock)\b", re.I)


def _suggestions(record):
    for number, cue in enumerate(record.cues, 1):
        nearby = record.cues[max(0, number - 2):number + 1]
        if re.search(r"\bstay\s+out\b", " ".join(c.text for c in nearby), re.I):
            for match in _STOCK.finditer(cue.text):
                yield dict(cue=number, text=match[1], suggestion="stop")
        for match in _TERMS.finditer(cue.text):
            term = match.group()
            suggestion = _GLOSSARY.get(term.lower())
            if suggestion:
                yield dict(cue=number, text=term, suggestion=suggestion)


def _get(store, identifier):
    try:
        return store.get(identifier)
    except KeyError:
        raise ValueError("Unknown transcript. Use 'f1radio transcript list' to find its ID") from None


def _format(path):
    suffix = Path(path).suffix.lower()
    if suffix not in (".json", ".srt", ".vtt"):
        raise ValueError("Choose a .json, .srt or .vtt file")
    return suffix[1:]


def _read_subtitles(path, fmt):
    source = Path(path).expanduser()
    if not source.is_file() or source.stat().st_size > _LIMIT:
        raise ValueError("Expected a local subtitle file no larger than 8 MiB")
    with source.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("Input exceeds 8 MiB")
    return parse_subtitles(data.decode("utf-8-sig"), fmt)


def _fit(cues, duration):
    # SRT and VTT can round a final sample up to the next millisecond.
    return tuple(replace(cue, end=duration) if 0 < cue.end - duration <= 0.0005 + 1e-8 else cue
                 for cue in cues)


def _pick(args):
    timeline = read_input(args.timeline)
    if not isinstance(timeline, RadioTimeline) or not 1 <= args.pick <= len(timeline.clips):
        raise ValueError("Choose a timeline clip starting at 1")
    clip = timeline.clips[args.pick - 1]
    if not clip.playback_source():
        raise ValueError("Choose a clip with matching local audio")
    entry = Project().add(timeline, clip)
    return entry, clip


def _import(args, store):
    fmt = _format(args.file)
    if Path(args.file).expanduser().is_symlink():
        raise ValueError("Choose the original transcript or subtitle file without a symbolic link")
    if (args.timeline is None) != (args.pick is None):
        raise ValueError("Supply both --timeline FILE and --pick N")
    if args.language is not None and (fmt == "json" or args.timeline is None):
        raise ValueError("--language only applies to new SRT or VTT transcripts")
    if fmt != "json" and args.timeline is None and args.id is None:
        raise ValueError("Supply --id TRANSCRIPT_ID or --timeline FILE --pick N")

    record = Transcript.from_dict(read_json(args.file)) if fmt == "json" else None
    cues = record.cues if record else _read_subtitles(args.file, fmt)
    if args.id is not None:
        original = _get(store, args.id)
        if original.transcript_id != args.id:
            raise ValueError("Use the exact transcript ID to replace a revision")
        if record and replace(record, revision=None) != replace(original, revision=None):
            raise ValueError("Transcript provenance or original draft differs from the selected record")
        return store._revise(original, cues if record else _fit(cues, original.duration))

    if args.timeline is not None:
        entry, clip = _pick(args)
        if record:
            if record.entry != entry:
                raise ValueError("Imported source metadata or fingerprint differs from this timeline row")
        else:
            start = entry.segment.start_seconds if entry.segment else 0.0
            end = entry.segment.end_seconds if entry.segment else entry.duration_seconds
            record = Transcript(entry, start, end, _fit(cues, end - start), lap=clip.lap, team=clip.team,
                                language="en" if args.language is None else args.language)

    for existing in store.versions():
        if existing.transcript_id == record.transcript_id:
            raise ValueError("Transcript exists. Use --id TRANSCRIPT_ID to replace its revision")
        if (args.timeline is None and existing.clip_id == record.clip_id
                and (existing.entry.sha256, existing.entry.duration_seconds)
                != (record.entry.sha256, record.entry.duration_seconds)):
            raise ValueError("Conflicting fingerprint. Verify this edition with --timeline FILE --pick N")
    saved = store.save(record)
    if saved != record:
        raise ValueError("Another import saved this transcript first. Check the existing version")
    return saved


def _export(args, record):
    fmt = _format(args.output)
    if fmt == "json":
        if args.draft:
            raise ValueError("JSON always includes the original draft and any revision")
        text = json.dumps(record.to_dict(), ensure_ascii=False, allow_nan=False)
    else:
        text = render_subtitles(record.draft if args.draft else record.cues, fmt)
    if len(text.encode("utf-8")) > _LIMIT:
        raise ValueError("Export exceeds the 8 MiB import limit")
    write_new(args.output, text)


def _summary(record):
    entry = record.entry
    state = "reviewed" if record.reviewed else "draft"
    return (f"{record.transcript_id}  {entry.year} {entry.race} {entry.session_type}  "
            f"{entry.driver}  {entry.date}  {record.model} ({record.language})  {state}")


def _run(args):
    from f1radio.cli import _text

    store = TranscriptStore(args.library)
    if args.action == "list":
        records = store.versions() if args.all_versions else store.all()
        if args.json:
            print(json.dumps([record.to_dict() for record in records], allow_nan=False))
        elif not records:
            print("No local transcripts.")
        else:
            for record in records:
                print(_text(_summary(record)))
        return

    if args.action == "import":
        record = _import(args, store)
    else:
        record = _get(store, args.id)
    if args.action == "edit":
        cues = list(record.cues)
        if not 1 <= args.cue <= len(cues):
            raise ValueError("Choose an existing cue starting at 1")
        cues[args.cue - 1] = replace(cues[args.cue - 1], text=args.text, words=())
        record = store._revise(record, tuple(cues))
    elif args.action == "restore":
        record = store.restore(record.transcript_id, history=args.history)
    elif args.action == "history":
        history = store.history(record.transcript_id)
        if args.json:
            print(json.dumps(dict(schema_version=2, kind="review_history",
                                  transcript_id=record.transcript_id,
                                  history=[item.to_dict() for item in history]), allow_nan=False))
        elif not history:
            print("No prior reviews.")
        else:
            for n, item in enumerate(history, 1):
                state = "reviewed" if item.reviewed else "draft"
                print(_text(f"{n:>3}  {state}  {item.text or '[no speech]'}"))
        return
    elif args.action == "export":
        _export(args, record)
    elif args.action == "suggest":
        suggestions = list(_suggestions(record))
        if args.json:
            print(json.dumps(suggestions))
        elif not suggestions:
            print("No glossary matches.")
        else:
            for item in suggestions:
                print(_text(f"Cue {item['cue']}  {item['text']} → {item['suggestion']}?"))
        return

    if args.action == "show" and args.at is not None:
        if args.json or not 0 <= args.at < record.duration:
            raise ValueError("Use --at inside the transcript interval for terminal output only")
    if args.json:
        print(json.dumps(record.to_dict(), allow_nan=False))
        return
    print(_text(_summary(record)))
    if args.action == "export":
        print(_text(f"Saved {args.output}"))
    elif args.action == "show":
        print(_text(f"Source {record.start:.3f}–{record.end:.3f}s  {record.entry.timing_basis}  "
                    f"{record.backend}  {record.clip_id}"))
        if record.flags:
            print(_text("Flags  " + ", ".join(record.flags)))
        if args.draft:
            print("Original draft")
        for number, cue in enumerate(record.draft if args.draft else record.cues, 1):
            text = cue.text
            if args.at is not None:
                if not cue.start <= args.at < cue.end:
                    continue
                current = cue.word_at(args.at)
                if current:
                    text = "".join(w.text.replace(w.text.strip(), "[" + w.text.strip() + "]")
                                   if w is current else w.text for w in cue.words).strip()
            print(_text(f"{number:>3}  {cue.start:.3f}–{cue.end:.3f}s  {text}"))


def register_commands(subparsers):
    parser = subparsers.add_parser("transcript", help="Review and exchange transcripts offline")
    actions = parser.add_subparsers(dest="action", required=True)

    def command(name, help_text):
        item = actions.add_parser(name, help=help_text)
        item.set_defaults(func=_run)
        if name not in ("import", "list"):
            item.add_argument("id", metavar="ID", help="Transcript ID or unique clip ID")
        item.add_argument("--library", metavar="DIR", help="Local transcript library")
        item.add_argument("--json", action="store_true", help="Print machine-readable results")
        return item

    listing = command("list", "List active local transcript IDs")
    listing.add_argument("--all-versions", action="store_true", help="Include superseded drafts")
    show = command("show", "Inspect cues and source details")
    show.add_argument("--at", type=float, metavar="SECONDS", help="Highlight a verified word at local time")
    show.add_argument("--draft", action="store_true", help="Show original cues in the terminal")
    command("suggest", "Show possible racing glossary corrections without changing text")
    edit = command("edit", "Correct the text of one cue")
    edit.add_argument("--cue", required=True, type=int, help="Cue number starting at 1")
    edit.add_argument("--text", required=True, help="Replacement caption text")
    command("history", "List prior states, newest first")
    restore = command("restore", "Return to the original draft or a previous review")
    restore.add_argument("--history", type=int, metavar="ROW", help="Previous state starting at 1")
    export = command("export", "Write a portable transcript or clip-relative subtitles")
    export.add_argument("-o", "--output", required=True, help="New .json, .srt or .vtt file")
    export.add_argument("--draft", action="store_true", help="Export original cues to SRT or VTT")
    ingest = command("import", "Add a transcript or replace a selected revision")
    ingest.add_argument("file", help="Portable JSON transcript or clip-relative SRT or VTT")
    source = ingest.add_mutually_exclusive_group()
    source.add_argument("--id", metavar="TRANSCRIPT_ID", help="Replace this exact transcript's revision")
    source.add_argument("--timeline", metavar="FILE", help="Trusted local timeline with matching audio")
    ingest.add_argument("--pick", metavar="N", type=int, help="Timeline clip starting at 1")
    ingest.add_argument("--language", help="Language for a new manual transcript (default en)")
