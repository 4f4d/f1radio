# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Transcribe verified local intervals. No provider lookups or model downloads."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

from f1radio.models import PlaybackSource
from f1radio.projects import Project, Resolution
from f1radio.quality import _LOW_INDEX, _confidence_flags, uncertain_words
from f1radio.replay import RadioTimeline
from f1radio.speech import WhisperEngine
from f1radio.transcripts import Transcript, TranscriptStore, entries, read_input
from f1radio.vocabulary import session_id, vocabularies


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


def _one(row: int, match: Resolution, engine, store, versions, drafts, context, siblings,
         *, names=(), beam=False):
    source, media = match.source, match._media
    entry = match.entry
    if source is None or media is None:
        status = "mismatched" if match.status == "ready" else match.status
        return TranscriptionResult(row, entry.clip_id, status)
    entry = replace(entry, sha256=media.sha256, duration_seconds=media.duration_seconds,
                    trim=None, tags=(), note="", favourite=False)
    end = media.duration_seconds if source.end is None else source.end
    lap, team = context.get(entry.clip_id, (None, ""))
    settings = engine.settings
    if names:
        digest = hashlib.sha256(_prompt(names).encode()).hexdigest()
        if f"prompt_sha256={digest}" not in settings:
            settings = f"prompt_sha256={digest} {settings}"
        settings = f"context=roster {settings}"
    if beam:
        if "beam_size=5" not in settings.split():
            settings += " beam_size=5"
        settings = f"pass=second {settings}"
    candidate = Transcript(entry, source.start, end, (), model=engine.model, backend=engine.backend,
                           settings=settings, language=engine.language, lap=lap, team=team)
    existing = versions.get(candidate.transcript_id)
    if existing:
        current = store._refresh(candidate, siblings=siblings[candidate._interval])
        versions[current.transcript_id] = current
        return TranscriptionResult(row, entry.clip_id, "cached", current)
    reusable = drafts.get(candidate._audio_key)
    if reusable:
        cues, flags = reusable.draft, reusable.flags
        status = "reused"
    else:
        cues, flags = engine.recognize(PlaybackSource(source.path, source.start, end))
        cues, flags = tuple(cues), tuple(flags)
        if names:
            text = " ".join(c.text for c in cues).casefold()
            if any(re.search(r"(?<!\w)" + re.escape(n.casefold()) + r"(?!\w)", text) for n in names):
                flags += ("name",)
        flags += _confidence_flags(cues, getattr(engine, "word_confidence", ()))
        flags = tuple(dict.fromkeys(flags))
        status = "created"
    if not media.path:
        return TranscriptionResult(row, entry.clip_id, "mismatched")
    record = store.save(replace(candidate, draft=tuple(cues), flags=tuple(flags)))
    siblings.setdefault(record._interval, set()).add(record.transcript_id)
    versions[record.transcript_id] = drafts[record._audio_key] = record
    return TranscriptionResult(row, entry.clip_id, status, record)


def _prompt(names):
    return ", ".join(names) + "."


def _uncertain(plain, selected, reviewed):
    from f1radio.quality import risks

    if plain.reviewed or selected.reviewed or selected._interval in reviewed:
        return False
    if risks(selected) or (plain is not selected and risks(plain)):
        return True
    return re.findall(r"\w+", plain.text.casefold()) != re.findall(r"\w+", selected.text.casefold())


def iter_transcribe(
    source: Union[Project, RadioTimeline, str, Path], *, store: Optional[TranscriptStore] = None,
    model: str = "base.en", language: str = "en", model_dir=None, prompt: str = "",
    timelines: Iterable[RadioTimeline] = (), use_cache: bool = True, engine=None,
    context: str = "off", roster: Optional[Union[str, Path]] = None, second_pass: str = "off",
) -> Iterator[TranscriptionResult]:
    """Commit each successful draft before yielding it, so interrupted batches resume.

    A custom local engine supplies model, language, backend and settings strings
    plus recognize(PlaybackSource) returning (relative captions, review flags).
    The engine is responsible for respecting playback bounds and staying offline.
    Optional roster and beam decodes use engine.variant(prompt=..., beam_size=...).
    Context auto retains the plain draft. The additional beam pass is for review.
    """
    if context not in ("off", "auto"):
        raise ValueError("Expected context off or auto")
    if second_pass not in ("off", "uncertain", "always"):
        raise ValueError("Expected second_pass off, uncertain or always")
    if roster is not None and context != "auto":
        raise ValueError("--roster requires --context auto")
    if not isinstance(prompt, str):
        raise ValueError("Expected a text prompt")
    if engine is not None and (context == "auto" or second_pass != "off"):
        configured = getattr(engine, "prompt", "")
        if configured and prompt.strip() and configured != prompt.strip():
            raise ValueError("Use the same prompt on the engine and transcription")
        prompt = configured or prompt
    if prompt.strip() and context == "auto":
        raise ValueError("Use --prompt or --context auto separately")
    if not isinstance(source, (Project, RadioTimeline)):
        source = read_input(source)
    if engine is None:
        engine = WhisperEngine(model, language, model_dir=model_dir, prompt=prompt)
    store = store if store is not None else TranscriptStore()
    timelines = list(timelines)
    matches = _resolve(source, timelines, use_cache)
    if isinstance(source, RadioTimeline):
        timelines.append(source)
    metadata = {clip.clip_id: (clip.lap, clip.team or "")
                for timeline in timelines for clip in timeline.clips}
    rosters = {}
    if context == "auto":
        rosters = vocabularies((m.entry for m in matches), timelines, roster=roster, use_cache=use_cache)
    if (any(rosters.values()) or second_pass != "off") and not callable(getattr(engine, "variant", None)):
        raise ValueError("The local engine must support variant(prompt=..., beam_size=...) for extra passes")
    variants = {}

    def variant(names, beam=False):
        hint = _prompt(names) if names else prompt
        key = hint, beam
        if key not in variants:
            variants[key] = engine.variant(prompt=hint, beam_size=5 if beam else None)
        return variants[key]

    versions = {record.transcript_id: record for record in store.versions()}
    drafts = {record._audio_key: record for record in reversed(list(versions.values()))}
    reviewed = {r._interval for r in versions.values() if r.reviewed} if second_pass == "uncertain" else set()
    siblings = {}
    for record in versions.values():
        siblings.setdefault(record._interval, set()).add(record.transcript_id)
    args = store, versions, drafts, metadata, siblings
    for row, match in enumerate(matches, 1):
        try:
            result = _one(row, match, engine, *args)
            plain = result.transcript
            names = rosters.get(session_id(match.entry), ())
            if plain and names:
                result = _one(row, match, variant(names), *args, names=names)
            if result.transcript and (
                second_pass == "always"
                or (second_pass == "uncertain" and _uncertain(plain, result.transcript, reviewed))
            ):
                extra = _one(row, match, variant(names, True), *args, names=names, beam=True)
                if extra.transcript is None:
                    result = extra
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
        context=args.context, roster=args.roster, second_pass=args.second_pass,
        timelines=[RadioTimeline.from_file(path) for path in args.timeline],
    )
    failed = count = recovered = unresolved = low_confidence = 0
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
            visible = [flag for flag in record.flags if not flag.startswith(_LOW_INDEX)]
            flags = "  " + ", ".join(visible) if visible else ""
            recovered += "word_timing_recovered" in record.flags
            unresolved += "invalid_word_timing" in record.flags
            low_confidence += "low_word_confidence" in record.flags
            state = "reviewed" if record.reviewed else "draft"
            print(_text(f"{result.row:>4}  {record.entry.driver}  {result.status}  "
                        f"{len(record.cues)} cues  {state}{flags}  {record.transcript_id}"), flush=True)
            words = uncertain_words(record)
            if words:
                examples = ", ".join(f"{w.text.strip()} ({w.start:g}s)" for w in words[:5])
                more = f" and {len(words) - 5} more" if len(words) > 5 else ""
                print(_text(f"      Check draft words  {examples}{more}"), flush=True)
    if args.json:
        print(json.dumps(dict(kind="transcription", schema_version=1, results=report), allow_nan=False))
    if not count:
        raise ValueError("No timed clips or project picks to transcribe")
    if not args.json and not args.jsonl:
        print(f"Drafts {count - failed}/{count}  ·  timing recovered {recovered}  ·  "
              f"timing unresolved {unresolved}  ·  low confidence {low_confidence}")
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
    parser.add_argument("--context", choices=("off", "auto"), default="off",
                        help="Save a second draft with available session names (default off)")
    parser.add_argument("--roster", metavar="FILE", help="Use this local CSV for --context auto")
    parser.add_argument("--second-pass", choices=("off", "uncertain", "always"), default="off",
                        help="Keep a beam-search alternative for review (default off)")
    parser.add_argument("--offline", action="store_true", help="Use local files only (always enabled)")
    parser.add_argument("--timeline", action="append", default=[], help="Additional trusted local timeline, repeatable")
    parser.add_argument("--no-cache", action="store_true", help="Skip cached session audio and driver metadata")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--json", action="store_true", help="Versioned batch report, including unavailable rows")
    group.add_argument("--jsonl", action="store_true", help="Stream each saved transcript to stdout")
    parser.set_defaults(func=_cmd_transcribe)
