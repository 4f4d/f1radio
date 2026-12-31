# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Offline phrase search over the current revisions of local transcripts."""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_left, bisect_right
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Mapping, Optional, Sequence, Union

from f1radio.clock import _seconds
from f1radio.projects import Project, ProjectEntry
from f1radio.queries import _events
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline, _timestamp
from f1radio.transcripts import Transcript, TranscriptStore, read_json


@dataclass(frozen=True)
class SearchHit:
    """A matching cue range in seconds relative to the transcribed interval."""

    transcript: Transcript
    start: float
    end: float
    text: str
    event_id: Optional[str] = None
    event_utc: Optional[datetime] = None

    @property
    def marker_utc(self) -> datetime:
        return _timestamp(self.transcript.entry.date)

    @property
    def offset_seconds(self) -> Optional[float]:
        """Signed marker minus event time, independent of the speech offset."""
        if self.event_utc is not None:
            return (self.marker_utc - self.event_utc).total_seconds()
        return None

    def pick(self, lead: float = 0, tail: float = 0) -> ProjectEntry:
        """Create an absolute trim, including padding only inside this transcript."""
        lead, tail = _seconds(lead), _seconds(tail)
        if lead < 0 or tail < 0:
            raise ValueError("Lead and tail must be nonnegative")
        record = self.transcript
        if not 0 <= _seconds(self.start) < _seconds(self.end) <= record.duration:
            raise ValueError("Match outside the transcribed interval")
        # Match the subtitle clock's decimal math at adjacent cue boundaries.
        origin = Decimal(str(record.start))
        left = origin + Decimal(str(self.start)) - Decimal(str(lead))
        right = origin + Decimal(str(self.end)) + Decimal(str(tail))
        trim = Segment(max(record.start, float(left)), min(record.end, float(right)))
        return replace(record.entry, trim=trim)

    def to_dict(self) -> dict:
        """Return just the matching cues and public marker and transcript metadata."""
        record = self.transcript
        entry = record.entry
        return dict(
            schema_version=1, kind="search_hit", transcript_id=record.transcript_id,
            clip_id=record.clip_id, year=entry.year, race=entry.race,
            session_type=entry.session_type, driver=entry.driver, driver_number=entry.driver_number,
            lap=record.lap, team=record.team, reviewed=record.reviewed, model=record.model,
            language=record.language, marker_utc=self.marker_utc.isoformat(),
            timing_basis=entry.timing_basis, source_start=record.start, source_end=record.end,
            start=self.start, end=self.end, text=self.text, event_id=self.event_id,
            event_utc=self.event_utc.isoformat() if self.event_utc else None,
            offset_seconds=self.offset_seconds,
        )


def _words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())


def _candidates(records, terms, prefix):
    """Use FTS5 only to narrow the scan. Both paths use the same word boundaries."""
    try:
        import sqlite3
    except ImportError:
        return records
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            # The ASCII tokenizer keeps our pre-split Unicode words intact.
            db.execute("CREATE VIRTUAL TABLE captions USING fts5(words, tokenize='ascii')")
            db.executemany("INSERT INTO captions(words) VALUES (?)",
                           ((" ".join(_words(record.text)),) for record in records))
            phrase = '"' + " ".join(terms) + '"' + ("*" if prefix else "")
            rows = db.execute("SELECT rowid FROM captions WHERE captions MATCH ?", (phrase,))
            return [records[row - 1] for row, in rows]
    except sqlite3.OperationalError:
        # Some Python builds ship SQLite without FTS5.
        return records


def _matches(record, terms, prefix):
    cues = record.cues
    words, owners = [], []
    for i, cue in enumerate(cues):
        tokens = _words(cue.text)
        words.extend(tokens)
        owners.extend([i] * len(tokens))
    # Repeated words in one cue cannot be located more precisely.
    previous = None
    head, last = terms[:-1], terms[-1]
    for start in range(len(words) - len(terms) + 1):
        end = start + len(head)
        if not (words[end].startswith(last) if prefix else words[end] == last):
            continue
        first, final = owners[start], owners[end]
        if previous == (first, final) or words[start:end] != head:
            continue
        previous = first, final
        # Captions may overlap, and decimal cue times can round just past duration.
        span = cues[first:final + 1]
        stop = min(record.duration, max(cue.end for cue in span))
        yield SearchHit(record, span[0].start, stop, " ".join(cue.text for cue in span))


def _label(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty text filter")
    return value.strip().casefold()


def _record_filter(*, driver=None, year=None, race=None, session=None, lap=None,
                   team=None, reviewed_only=False):
    """Shared metadata predicates for local transcript queries."""
    if type(reviewed_only) is not bool:
        raise ValueError("Expected a boolean reviewed_only option")
    if year is not None and (type(year) is not int or year <= 0):
        raise ValueError("Expected a positive year")
    if lap is not None and (type(lap) is not int or lap < 0):
        raise ValueError("Expected a nonnegative lap")
    if isinstance(driver, str):
        driver = _label(driver)
        if driver.isdecimal():
            driver = int(driver)
    if driver is not None and not isinstance(driver, str) and (type(driver) is not int or driver <= 0):
        raise ValueError("Expected a driver code or positive driver number")
    race, session, team = _label(race), _label(session), _label(team)

    def selected(record):
        entry = record.entry
        return (
            (not reviewed_only or record.reviewed)
            and (driver is None or driver in (entry.driver.casefold(), entry.driver_number))
            and (year is None or year == entry.year)
            and (race is None or race == entry.race.casefold())
            and (session is None or session == entry.session_type.casefold())
            and (lap is None or lap == record.lap)
            and (team is None or team == record.team.casefold())
        )

    return selected


def search_transcripts(
    query: str, *, store: Optional[TranscriptStore] = None,
    driver: Optional[Union[str, int]] = None, year: Optional[int] = None,
    race: Optional[str] = None, session: Optional[str] = None, lap: Optional[int] = None,
    team: Optional[str] = None, reviewed_only: bool = False,
    events: Optional[Sequence[Mapping]] = None, before: float = 5, after: float = 15,
    prefix: bool = False,
) -> list[SearchHit]:
    """Find a literal word sequence across cue breaks, optionally near event markers.

    With prefix=True only the final query word may be incomplete. Event windows
    are inclusive and apply to marker UTC, never to an inferred speech time.
    """
    if not isinstance(query, str) or not (terms := _words(query)):
        raise ValueError("Search requires at least one letter or digit")
    if type(reviewed_only) is not bool or type(prefix) is not bool:
        raise ValueError("Expected boolean reviewed_only and prefix options")
    selected = _record_filter(driver=driver, year=year, race=race, session=session,
                              lap=lap, team=team, reviewed_only=reviewed_only)
    library = store if store is not None else TranscriptStore()
    records = [record for record in library.all() if selected(record)]
    hits = [hit for record in _candidates(records, terms, prefix)
            for hit in _matches(record, terms, prefix)]
    hits.sort(key=lambda hit: (hit.marker_utc, hit.transcript.entry.driver_number,
                               hit.transcript.clip_id, hit.transcript.transcript_id,
                               hit.start, hit.end))
    return _near_events(hits, events, before, after)


def _near_events(hits, events, before, after):
    """Join hits in marker order to all matching event windows."""
    if events is None:
        return hits

    times = [hit.marker_utc for hit in hits]
    matches = []
    for name, when, number, start, stop in _events(events, before, after):
        for i in range(bisect_left(times, start), bisect_right(times, stop)):
            hit = hits[i]
            if number is None or number == hit.transcript.entry.driver_number:
                matches.append(replace(hit, event_id=name, event_utc=when))
    return matches


def _replacements(store, vocab_language, dictionary):
    from f1radio.quality import aliases
    from f1radio.racing_vocabulary import racing_aliases

    # Explicit team spellings override built-ins. Personal corrections win last.
    combined = racing_aliases(vocab_language, dictionary)
    personal = aliases(store)
    if not combined:
        return personal
    keys = {tuple(_words(key)) for key in personal}
    return {k: v for k, v in combined.items() if tuple(_words(k)) not in keys} | personal


def _vocabulary_options(parser):
    parser.add_argument("--vocab-language", choices=("de", "es", "fr", "it"),
                        help="Add racing phrases in German, Spanish, French or Italian to ranked search")
    parser.add_argument("--dictionary", metavar="FILE", help="Local JSON map of team phrases to search terms")


def _vocabulary_args(args):
    dictionary = None
    if args.dictionary is not None:
        dictionary = read_json(args.dictionary)
        if not isinstance(dictionary, dict):
            raise ValueError("Expected a JSON object mapping local phrases to search terms")
    return dict(vocab_language=args.vocab_language, dictionary=dictionary)


def _run(args):
    from f1radio.cli import _text

    row = args.pick if args.pick is not None else args.play
    if (args.pick is None) != (args.output is None):
        raise ValueError("Supply --pick ROW and -o PROJECT together")
    if args.timeline is not None and args.play is None:
        raise ValueError("--timeline requires --play ROW")
    if row is None and (args.lead is not None or args.tail is not None):
        raise ValueError("--lead and --tail require --pick or --play")
    if args.events is None and (args.before is not None or args.after is not None):
        raise ValueError("--before and --after require --events")
    events = None
    if args.events is not None:
        events = read_json(args.events)
        if not isinstance(events, list):
            raise ValueError("Expected an array of events")
    filters = dict(
        store=TranscriptStore(args.library), driver=args.driver,
        year=args.year, race=args.race, session=args.session, lap=args.lap, team=args.team,
        reviewed_only=args.reviewed_only, events=events,
        before=5 if args.before is None else args.before,
        after=15 if args.after is None else args.after,
    )
    if args.semantic:
        from f1radio.ranked import ranked_search, similar

        embedder = None
        if args.model_dir is not None:
            from f1radio.embeddings import MiniLM

            embedder = MiniLM(args.model_dir)
        backend = "hybrid" if embedder is not None else "rules"
        filters.update(strategy=args.strategy, embedder=embedder, **_vocabulary_args(args),
                       limit=10 if args.limit is None else args.limit)
        if args.similar:
            hits = similar(args.identifier, start=args.start, end=args.end, **filters)
        else:
            hits = ranked_search(args.query, **filters)
    else:
        if args.vocab_language is not None or args.dictionary is not None:
            raise ValueError("--vocab-language and --dictionary require --semantic")
        if args.model_dir is not None or args.limit is not None or args.strategy is not None:
            raise ValueError("--model-dir, --strategy and --limit require --semantic")
        hits = search_transcripts(args.query, prefix=args.prefix, **filters)

    if row is not None:
        if not 1 <= row <= len(hits):
            raise ValueError("Choose an existing result row starting at 1")
        project = Project("Search selection", [hits[row - 1].pick(args.lead or 0, args.tail or 0)])
        if args.pick is not None:
            project.save(args.output)
        else:
            from f1radio.project_cli import _play

            timelines = [RadioTimeline.from_file(args.timeline)] if args.timeline is not None else []
            _play(project.resolve(timelines, use_cache=not timelines)[0])

    if args.json:
        result = dict(schema_version=1, kind="search_results", hits=[hit.to_dict() for hit in hits])
        if args.semantic:
            result.update(schema_version=2, kind="ranked_results", backend=backend)
        print(json.dumps(result, allow_nan=False))
    elif args.jsonl:
        for hit in hits:
            print(json.dumps(hit.to_dict(), allow_nan=False))
    else:
        if args.semantic:
            print(f"Ranking with {backend} (scores are not probabilities)")
        print("1 match" if len(hits) == 1 else f"{len(hits)} matches")
        for n, hit in enumerate(hits, 1):
            record = hit.transcript
            entry = record.entry
            event = f"  {hit.event_id} {hit.offset_seconds:+g}s" if hit.event_id else ""
            lap = record.lap if record.lap is not None else "?"
            state = "reviewed" if record.reviewed else "draft"
            print(_text(f"{n:>3}  {entry.year} {entry.race} {entry.session_type}  {entry.driver}  "
                        f"lap {lap}  {state}  {entry.timing_basis}{event}  "
                        f"{hit.start:g}–{hit.end:g}s  {hit.text}"))
            if args.semantic:
                print(_text(f"     {hit.score:.3f}  {hit.explanation}"))
                if hit.highlights:
                    print(_text("     Matched  " + ", ".join(hit.highlights)))
        if args.pick is not None:
            print(f"Saved row {args.pick} to a new project")


def register_commands(subparsers):
    parser = subparsers.add_parser("search", help="Search local transcripts offline")
    parser.add_argument("query", help="Literal phrase or a ranked query with --semantic")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prefix", action="store_true", help="Match a prefix of the last word")
    mode.add_argument("--semantic", action="store_true", help="Rank words and racing concepts")
    parser.set_defaults(similar=False)
    _options(parser)

    parser = subparsers.add_parser("similar", help="Find related calls in other clips offline")
    parser.add_argument("identifier", help="Transcript ID or unambiguous clip ID")
    parser.add_argument("--start", type=float, help="Source interval start, relative to transcript")
    parser.add_argument("--end", type=float, help="Source interval end, relative to transcript")
    parser.set_defaults(semantic=True, similar=True)
    _options(parser)


def _options(parser):
    _vocabulary_options(parser)
    parser.add_argument("--library", metavar="DIR", help="Local transcript directory")
    parser.add_argument("--offline", action="store_true", help="Local files only (always active)")
    parser.add_argument("--model-dir", metavar="DIR", help="Add local MiniLM vectors to ranking")
    parser.add_argument("--limit", type=int, help="Maximum ranked hits (default 10)")
    parser.add_argument("--strategy", metavar="LABEL", help="Require a ranked concept, e.g. pit_in")
    parser.add_argument("--reviewed-only", action="store_true", help="Exclude drafts")
    parser.add_argument("--driver", help="Driver code or number")
    parser.add_argument("--year", type=int)
    parser.add_argument("--race")
    parser.add_argument("--session")
    parser.add_argument("--lap", type=int)
    parser.add_argument("--team")
    parser.add_argument("--events", metavar="FILE",
                        help="Local JSON array of events (id, utc, optional driver_number)")
    parser.add_argument("--before", type=float, help="Seconds before an event (default 5)")
    parser.add_argument("--after", type=float, help="Seconds after an event (default 15)")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--pick", type=int, metavar="ROW", help="Save a result to a new project (1-based)")
    actions.add_argument("--play", type=int, metavar="ROW", help="Preview a result with ffplay (1-based)")
    parser.add_argument("-o", "--output", metavar="PROJECT", help="New .json file for --pick")
    parser.add_argument("--timeline", metavar="FILE",
                        help="Use this local timeline for --play instead of the cache")
    parser.add_argument("--lead", type=float, help="Pad pick or preview start in seconds")
    parser.add_argument("--tail", type=float, help="Pad pick or preview end in seconds")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Write a versioned search result")
    output.add_argument("--jsonl", action="store_true", help="Write one versioned hit per line")
    parser.set_defaults(func=_run)
