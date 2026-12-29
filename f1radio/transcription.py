# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Transcribe verified local intervals. No provider lookups or model downloads."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

from f1radio.models import PlaybackSource
from f1radio.projects import Project, Resolution
from f1radio.replay import RadioTimeline
from f1radio.speech import WhisperEngine
from f1radio.transcripts import Transcript, TranscriptStore, entries, read_input


@dataclass(frozen=True)
class TranscriptionResult:
    """One input row, including failed or unbound selections."""

    row: int
    clip_id: str
    status: str
    transcript: Optional[Transcript] = None
    error: Optional[str] = None

    def to_dict(self) -> dict:
        """Keep local error details separate from the portable report."""
        return dict(row=self.row, clip_id=self.clip_id, status=self.status,
                    transcript=self.transcript.to_dict() if self.transcript else None)


def _resolve(source, timelines, use_cache):
    if isinstance(source, Project):
        return source.resolve(timelines, use_cache=use_cache)
    # Prefer the selected timeline's own bindings. A duplicate in a cache
    # must not make a directly playable local file ambiguous.
    rows = Project(entries=entries(source)).resolve([source], use_cache=False)
    missing = [i for i, result in enumerate(rows) if result.status == "missing"]
    if missing and (timelines or use_cache):
        fallback = Project(entries=[rows[i].entry for i in missing])
        for i, match in zip(missing, fallback.resolve(timelines, use_cache=use_cache)):
            rows[i] = match
    return rows


def _one(row: int, match: Resolution, engine, store, versions, drafts, context):
    source, media = match.source, match._media
    entry = match.entry
    if source is None or media is None:
        status = "mismatched" if match.status == "ready" else match.status
        return TranscriptionResult(row, entry.clip_id, status)
    entry = replace(entry, sha256=media.sha256, duration_seconds=media.duration_seconds,
                    trim=None, tags=(), note="", favourite=False)
    end = media.duration_seconds if source.end is None else source.end
    lap, team = context.get(entry.clip_id, (None, ""))
    candidate = Transcript(entry, source.start, end, (), model=engine.model, backend=engine.backend,
                           settings=engine.settings, language=engine.language, lap=lap, team=team)
    existing = versions.get(candidate.transcript_id)
    if existing:
        current = store._refresh(candidate)
        versions[current.transcript_id] = current
        return TranscriptionResult(row, entry.clip_id, "cached", current)
    reusable = drafts.get(candidate._audio_key)
    if reusable:
        cues, flags = reusable.draft, reusable.flags
        status = "reused"
    else:
        cues, flags = engine.recognize(PlaybackSource(source.path, source.start, end))
        status = "created"
    if not media.path:
        return TranscriptionResult(row, entry.clip_id, "mismatched")
    record = store.save(replace(candidate, draft=tuple(cues), flags=tuple(flags)))
    versions[record.transcript_id] = drafts[record._audio_key] = record
    return TranscriptionResult(row, entry.clip_id, status, record)


def iter_transcribe(
    source: Union[Project, RadioTimeline, str, Path], *, store: Optional[TranscriptStore] = None,
    model: str = "base.en", language: str = "en", model_dir=None, prompt: str = "",
    timelines: Iterable[RadioTimeline] = (), use_cache: bool = True, engine=None,
) -> Iterator[TranscriptionResult]:
    """Commit each successful draft before yielding it, so interrupted batches resume.

    A custom local engine supplies model, language, backend and settings strings
    plus recognize(PlaybackSource) returning (relative captions, review flags).
    The engine is responsible for respecting playback bounds and staying offline.
    """
    if not isinstance(source, (Project, RadioTimeline)):
        source = read_input(source)
    if engine is None:
        engine = WhisperEngine(model, language, model_dir=model_dir, prompt=prompt)
    store = store if store is not None else TranscriptStore()
    timelines = list(timelines)
    matches = _resolve(source, timelines, use_cache)
    context = {clip.clip_id: (clip.lap, clip.team or "")
               for timeline in timelines for clip in timeline.clips}
    if isinstance(source, RadioTimeline):
        context.update({clip.clip_id: (clip.lap, clip.team or "") for clip in source.clips})
    versions = {record.transcript_id: record for record in store.versions()}
    drafts = {record._audio_key: record for record in reversed(list(versions.values()))}
    for row, match in enumerate(matches, 1):
        try:
            result = _one(row, match, engine, store, versions, drafts, context)
        except (ValueError, OSError) as error:
            result = TranscriptionResult(row, match.entry.clip_id, "failed", error=str(error))
        yield result


def transcribe(source, **options) -> list[TranscriptionResult]:
    """Transcribe a local timeline or project. See iter_transcribe for options."""
    return list(iter_transcribe(source, **options))


def _cmd_transcribe(args):
    from f1radio.cli import _text

    rows = iter_transcribe(
        args.file, store=TranscriptStore(args.library), model=args.model, model_dir=args.model_dir,
        language=args.language, prompt=args.prompt, use_cache=not args.no_cache,
        timelines=[RadioTimeline.from_file(path) for path in args.timeline],
    )
    failed = count = 0
    report = []
    for result in rows:
        count += 1
        record = result.transcript
        if args.json:
            report.append(result.to_dict())
        if record is None:
            failed += 1
            detail = f"  {_text(result.error)}" if result.error else ""
            print(f"{result.row:>4}  {result.status}{detail}", file=sys.stderr)
        elif args.jsonl:
            print(json.dumps(record.to_dict(), allow_nan=False), flush=True)
        elif not args.json:
            flags = "  " + ", ".join(record.flags) if record.flags else ""
            state = "reviewed" if record.reviewed else "draft"
            print(_text(f"{result.row:>4}  {record.entry.driver}  {result.status}  "
                        f"{len(record.cues)} cues  {state}{flags}  {record.transcript_id}"), flush=True)
    if args.json:
        print(json.dumps(dict(kind="transcription", schema_version=1, results=report), allow_nan=False))
    if not count:
        raise ValueError("No timed clips or project picks to transcribe")
    if failed:
        raise ValueError(f"{failed} of {count} unavailable or failed. Completed transcripts are saved")


def register_commands(subparsers):
    parser = subparsers.add_parser("transcribe", help="Transcribe local clips or project picks offline")
    parser.add_argument("file", help="Timeline or project JSON")
    parser.add_argument("--library", help="Local transcript directory")
    parser.add_argument("--model", default="base.en", help="Prepared Whisper checkpoint (default base.en)")
    parser.add_argument("--model-dir", help="Directory of prepared checkpoints")
    parser.add_argument("--language", default="en", help="Whisper language code (default en)")
    parser.add_argument("--prompt", default="", help="Optional local vocabulary hint, included by digest in the cache key")
    parser.add_argument("--offline", action="store_true", help="Use local files only (always enabled)")
    parser.add_argument("--timeline", action="append", default=[], help="Additional trusted local timeline, repeatable")
    parser.add_argument("--no-cache", action="store_true", help="Skip local session caches when resolving audio")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--json", action="store_true", help="Versioned batch report, including unavailable rows")
    group.add_argument("--jsonl", action="store_true", help="Stream each saved transcript to stdout")
    parser.set_defaults(func=_cmd_transcribe)
