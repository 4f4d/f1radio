# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Local review of sensitive radio calls and competing decodes of the same audio."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from f1radio.projects import Project, ProjectEntry
from f1radio.replay import RadioTimeline
from f1radio.transcripts import Transcript, TranscriptStore, Word, _atomic_json, read_json

# Deliberately conservative English cues for human review, never automatic edits.
_PATTERNS = {
    "negation": (r"no|not|never|negative|cannot|\w+n['’]t|dont|wont|cant|"
                 r"cancel(?:l?ed|l?ing)?|abort"),
    "instruction": r"box|pit|stay\s+out|hold|push|lift|save|switch|overtake|defend|stop",
    "plan": r"plan\s+[a-z]\b",
    "gap": r"gaps?|tenths?|seconds?|delta|point",
    "lap": r"laps?",
    "number": (r"\d+(?:[.,]\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
               r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
               r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred"),
    "compound": r"softs?|mediums?|hards?|inters?|intermediates?|wets?|slicks?|c[1-6]",
    "name": (r"le\s*cl(?:erc|aire)|ver\s*stappen|norris|piastri|russell|hamilton|sainz|alonso|"
             r"albon|antonelli|bearman|bortoleto|bottas|colapinto|gasly|hadjar|h[uü]lkenberg|"
             r"lawson|lindblad|ocon|p[eé]rez|ricciardo|stroll|tsunoda|vettel|zhou"),
}
_RULES = {name: re.compile(r"\b(?:" + pattern + r")\b", re.I) for name, pattern in _PATTERNS.items()}
_TOKEN = re.compile(r"[+−-]?\d+(?:[.,]\d+)?|[^\W_]+(?:['’][^\W_]+)*")


_LOW_INDEX = "low_word_indices="


def _confidence_flags(cues, confidence):
    """Persist positions, without duplicating the wording or raw model scores."""
    uncertain = {word for word, score in confidence if 0 <= score < 0.5}
    if not uncertain:
        return ()
    words = (word for cue in cues for word in cue.words)
    indices = [str(i) for i, word in enumerate(words) if word in uncertain]
    if not indices:
        return ()
    return ("low_word_confidence", _LOW_INDEX + ",".join(indices))


def uncertain_words(record: Transcript) -> tuple[Word, ...]:
    """Return flagged words in the original draft, even after a human revision."""
    indices = {int(part) for flag in record.flags if flag.startswith(_LOW_INDEX)
               for part in flag[len(_LOW_INDEX):].split(",") if re.fullmatch(r"[0-9]{1,8}", part)}
    words = (word for cue in record.draft for word in cue.words)
    return tuple(word for i, word in enumerate(words) if i in indices)


def risks(record: Transcript) -> tuple[str, ...]:
    """Return recognizer flags and categories to double-check, even on agreement."""
    text = record.text
    labels = [flag for flag in record.flags
              if flag != "word_timing_recovered" and not flag.startswith(_LOW_INDEX)]
    if not record.cues:
        labels.append("no_speech")
    labels.extend(name for name, pattern in _RULES.items() if pattern.search(text))
    return tuple(dict.fromkeys(labels))


def _difference(text, alternatives):
    """Locate the first different token run, ignoring punctuation and cue breaks."""
    matches = list(_TOKEN.finditer(text))
    tokens = [m[0].casefold() for m in matches]
    for other in alternatives:
        words = [m[0].casefold() for m in _TOKEN.finditer(other.text)]
        if words == tokens:
            continue
        first = 0
        while first < min(len(tokens), len(words)) and tokens[first] == words[first]:
            first += 1
        end, stop = len(tokens), len(words)
        while end > first and stop > first and tokens[end - 1] == words[stop - 1]:
            end -= 1
            stop -= 1
        if not matches:
            return 0, 0
        # For a missing word, anchor playback to the neighboring active words.
        if end == first:
            first, end = max(0, first - 1), min(len(tokens), end + 1)
        return matches[first].start(), matches[end - 1].end()
    return None


def _focus(record, text, difference):
    if not record.cues:
        return 0.0, record.duration, ""
    if difference is None:
        if not record.reviewed:
            uncertain = uncertain_words(record)
            if uncertain:
                word = uncertain[0]
                if word.start < record.duration:
                    return word.start, min(record.duration, word.end), word.text.strip()
        for pattern in _RULES.values():
            match = pattern.search(text)
            if match:
                difference = match.span()
                break
    left, right = difference if difference and difference[1] else (0, len(record.cues[0].text))
    offset, spans = 0, []
    for cue in record.cues:
        if offset < right and offset + len(cue.text) > left:
            if cue.words:
                # Word strings preserve internal spaces, but may have leading padding.
                pos = offset - (len(cue.words[0].text) - len(cue.words[0].text.lstrip()))
                for word in cue.words:
                    if pos < right and pos + len(word.text) > left:
                        spans.append((word.start, word.end))
                    pos += len(word.text)
            else:
                spans.append((cue.start, cue.end))
        offset += len(cue.text) + 1
    start = min(a for a, _ in spans)
    end = min(record.duration, max(b for _, b in spans))
    if start >= end:  # Sub-sample rounding at the interval boundary.
        start, end = 0.0, record.duration
    return start, end, text[left:right]


@dataclass(frozen=True)
class ReviewItem:
    """One active interval and the alternative decodes of those exact bytes and bounds."""

    transcript: Transcript
    alternatives: tuple[Transcript, ...]
    reasons: tuple[str, ...]
    start: float
    end: float
    focus: str

    def to_dict(self) -> dict:
        return dict(schema_version=2, kind="review_item", transcript=self.transcript.to_dict(),
                    alternatives=[record.to_dict() for record in self.alternatives],
                    reasons=list(self.reasons), start=self.start, end=self.end, focus=self.focus)

    def pick(self, lead: float = 0.75, tail: float = 0.75) -> ProjectEntry:
        """Preview the focus with padding clamped to the transcribed interval."""
        from f1radio.search import SearchHit

        return SearchHit(self.transcript, self.start, self.end, self.focus).pick(lead, tail)

    def accept(self, store: TranscriptStore, candidate: Transcript) -> Transcript:
        """Copy a complete candidate into a review, leaving both drafts intact."""
        active = self.transcript
        if candidate not in (active, *self.alternatives) or (
            candidate.clip_id, candidate.entry.sha256, candidate.start, candidate.end
        ) != (active.clip_id, active.entry.sha256, active.start, active.end):
            raise ValueError("Choose a candidate from the same recording and interval")
        return store._revise(active, candidate.cues, candidate=candidate)


def review_queue(store: TranscriptStore, *, uncertain: bool = True) -> list[ReviewItem]:
    """Prioritize disputed and sensitive drafts. Set uncertain=False to see all states."""
    if type(uncertain) is not bool:
        raise ValueError("Expected boolean uncertain option")
    items = []
    for active, *others in store._groups():
        if uncertain and active.reviewed:
            continue
        text = active.text
        reasons = risks(active)
        difference = _difference(text, others) if others else None
        if difference is not None:
            reasons = tuple(dict.fromkeys(("disagreement", *reasons, *(r for o in others for r in risks(o)))))
        if uncertain and not reasons:
            continue
        items.append(ReviewItem(active, tuple(others), reasons, *_focus(active, text, difference)))
    return sorted(items, key=lambda item: ("disagreement" not in item.reasons,
                                           "negation" not in item.reasons, -len(item.reasons)))


def _phrase(value):
    if (not isinstance(value, str) or not value.isprintable() or not _TOKEN.search(value)
            or len(value) > 128 or any(c in value for c in "/\\:")):
        raise ValueError("Use a printable spelling with words, no paths and at most 128 characters")
    return unicodedata.normalize("NFC", " ".join(value.split()))


def _alias_key(value):
    from f1radio.search import _words

    return tuple(_words(value))


def _alias_path(store):
    path = store.directory / "aliases.json"
    if store.directory.is_symlink() or path.is_symlink():
        raise ValueError("Choose an alias library without symbolic links")
    if store.directory.exists() and not store.directory.is_dir():
        raise ValueError("Choose a local transcript library directory")
    return path


def _alias_document(data):
    return dict(schema_version=2, kind="aliases", aliases=data)


def aliases(store: TranscriptStore) -> dict[str, str]:
    """Read the library's spelling map. Consumers normalize terms before matching."""
    path = _alias_path(store)
    if not path.exists():
        return {}
    data = read_json(path)
    if (not isinstance(data, dict) or not isinstance(data.get("aliases"), dict)
            or data != _alias_document(data["aliases"])):
        raise ValueError("Invalid alias library")
    mapping = data["aliases"]
    seen = set()
    for spelling, canonical in mapping.items():
        if (_phrase(spelling) != spelling or _phrase(canonical) != canonical
                or _alias_key(spelling) in seen):
            raise ValueError("Invalid or duplicate spelling")
        seen.add(_alias_key(spelling))
    return mapping


def set_alias(store: TranscriptStore, spelling: str, canonical: str) -> dict[str, str]:
    """Explicitly add or replace a spelling for ranked retrieval only."""
    spelling, canonical = _phrase(spelling), _phrase(canonical)
    key = _alias_key(spelling)
    mapping = {k: v for k, v in aliases(store).items() if _alias_key(k) != key}
    mapping[spelling] = canonical
    _atomic_json(_alias_path(store), _alias_document(mapping))
    return mapping


def remove_alias(store: TranscriptStore, spelling: str) -> dict[str, str]:
    """Remove one spelling, ignoring case and repeated spaces."""
    key = _alias_key(_phrase(spelling))
    old = aliases(store)
    mapping = {k: v for k, v in old.items() if _alias_key(k) != key}
    if len(mapping) == len(old):
        raise ValueError("Unknown alias")
    _atomic_json(_alias_path(store), _alias_document(mapping))
    return mapping


def _run_alias(args):
    from f1radio.cli import _text

    store = TranscriptStore(args.library)
    if args.action == "set":
        mapping = set_alias(store, args.spelling, args.canonical)
    elif args.action == "remove":
        mapping = remove_alias(store, args.spelling)
    else:
        mapping = aliases(store)
    if args.json:
        print(json.dumps(_alias_document(mapping)))
    elif not mapping:
        print("No personal aliases.")
    else:
        for spelling, canonical in sorted(mapping.items()):
            print(_text(f"{spelling} → {canonical}"))


def _run_review(args):
    from f1radio.cli import _text
    from f1radio.review import _get

    if args.timeline is not None and args.play is None:
        raise ValueError("--timeline requires --play ROW")
    if args.accept is not None and not args.id:
        raise ValueError("Use --id ACTIVE_TRANSCRIPT_ID with --accept TRANSCRIPT_ID")
    store = TranscriptStore(args.library)
    items = review_queue(store, uncertain=args.uncertain)
    if args.id is not None:
        identifier = _get(store, args.id).transcript_id
        items = [item for item in items if item.transcript.transcript_id == identifier]
        if not items:
            raise ValueError("Choose an active transcript from this review queue")
    if args.accept is not None:
        candidate = _get(store, args.accept)
        if candidate.transcript_id != args.accept or args.id != items[0].transcript.transcript_id:
            raise ValueError("Use exact transcript IDs for --id and --accept")
        record = items[0].accept(store, candidate)
        if args.json:
            print(json.dumps(record.to_dict(), allow_nan=False))
        else:
            print(_text(f"Reviewed {record.transcript_id}  {record.text or '[no speech]'}"))
        return
    if args.play is not None:
        from f1radio.project_cli import _play

        if not 1 <= args.play <= len(items):
            raise ValueError("Choose an existing review row starting at 1")
        timelines = [RadioTimeline.from_file(args.timeline)] if args.timeline is not None else []
        pick = items[args.play - 1].pick()
        _play(Project(entries=[pick]).resolve(timelines, use_cache=not timelines)[0])
    if args.json:
        print(json.dumps(dict(schema_version=2, kind="review_queue",
                              items=[item.to_dict() for item in items]), allow_nan=False))
    elif not items:
        print("No matching transcripts to review.")
    else:
        for n, item in enumerate(items, 1):
            active = item.transcript
            entry = active.entry
            print(_text(f"{n:>3}  {entry.driver}  {entry.date}  {entry.timing_basis}  "
                        f"{item.start:g}–{item.end:g}s  [{item.focus or 'no speech'}]  "
                        f"{', '.join(item.reasons)}"))
            for record in (active, *item.alternatives):
                role = "active" if record is active else "alternative"
                state = "reviewed" if record.reviewed else "draft"
                print(_text(f"     {role}  {state}  {record.model}  {record.settings}  "
                            f"{record.transcript_id}  {record.text or '[no speech]'}"))


def register_commands(subparsers):
    def command(group, name, description, func):
        parser = group.add_parser(name, help=description)
        parser.set_defaults(func=func)
        parser.add_argument("--library", metavar="DIR", help="Local transcript library")
        parser.add_argument("--json", action="store_true", help="Write machine-readable output")
        return parser

    review = command(subparsers, "review", "Compare and verify competing radio drafts", _run_review)
    review.add_argument("--uncertain", action="store_true", help="Only flagged or disputed drafts")
    review.add_argument("--id", metavar="ID", help="Only this active transcript or unique clip")
    review.add_argument("--timeline", metavar="FILE", help="Use this local timeline for --play")
    action = review.add_mutually_exclusive_group()
    action.add_argument("--play", type=int, metavar="ROW", help="Preview the disputed span (1-based)")
    action.add_argument("--accept", metavar="TRANSCRIPT_ID", help="Review --id with this version's cues")

    alias = subparsers.add_parser("alias", help="Manage personal spellings for ranked search")
    actions = alias.add_subparsers(dest="action", required=True)
    command(actions, "list", "Show personal aliases", _run_alias)
    add = command(actions, "set", "Add or replace a spelling", _run_alias)
    add.add_argument("spelling")
    add.add_argument("canonical")
    command(actions, "remove", "Remove a spelling", _run_alias).add_argument("spelling")
