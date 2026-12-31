# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Group local radio markers and export bounded, captioned project selections."""

from __future__ import annotations

import json
import os
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Optional, Sequence, Union

from f1radio.models import ClipContext
from f1radio.projects import Project
from f1radio.queries import _events, _window
from f1radio.recording import Segment
from f1radio.replay import RadioTimeline, _timestamp
from f1radio.subtitles import edit_list, render_subtitles
from f1radio.transcripts import Caption, Transcript, TranscriptStore, read_json, write_new


_TOPICS = {
    "pit": {"pit_in", "stay_out", "cancel_stop", "conditional_pit", "conditional_stay_out",
            "undercut", "overcut", "double_stack"},
    "weather": {"rain", "no_rain", "rain_forecast", "rain_forecast_qualified", "rain_now", "rain_ended",
                "standing_water", "wet_surface", "spray"},
    "flags": {"safety_car", "virtual_safety_car", "red_flag", "yellow_flag", "blue_flag"},
    "fuel": {"fuel_saving"},
}


@dataclass(frozen=True)
class ConversationCall:
    """The quoted revision and independent evidence at its marker."""

    transcript: Transcript
    concepts: tuple[str, ...]
    events: tuple[tuple[str, datetime], ...]
    context: Optional[ClipContext]

    @property
    def marker_utc(self) -> datetime:
        return _timestamp(self.transcript.entry.date)

    def to_dict(self) -> dict:
        record = self.transcript
        entry = record.entry
        marker = self.marker_utc
        return dict(
            transcript_id=record.transcript_id, clip_id=record.clip_id, year=entry.year,
            race=entry.race, session_type=entry.session_type, driver=entry.driver,
            driver_number=entry.driver_number, lap=record.lap, team=record.team,
            reviewed=record.reviewed, marker_utc=marker.isoformat(), timing_basis=entry.timing_basis,
            source_start=record.start, source_end=record.end, text=record.text,
            concepts=list(self.concepts),
            events=[dict(event_id=name, event_utc=when.isoformat(),
                         offset_seconds=(marker - when).total_seconds())
                    for name, when in self.events],
            context=self.context.to_dict() if self.context is not None else None,
        )


@dataclass(frozen=True)
class Conversation:
    """One candidate exchange in marker order, possibly across car channels."""

    calls: tuple[ConversationCall, ...]

    @property
    def transcripts(self) -> tuple[Transcript, ...]:
        return tuple(call.transcript for call in self.calls)

    @property
    def concepts(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(label for call in self.calls for label in call.concepts))

    @property
    def marker_utc(self) -> datetime:
        return self.calls[0].marker_utc

    @property
    def timing_basis(self) -> str:
        return self.calls[0].transcript.entry.timing_basis

    def project(self) -> Project:
        """Keep the entire transcribed interval, including pauses, for each pick."""
        return Project("Radio conversation", [
            replace(r.entry, trim=Segment(r.start, r.end)) for r in self.transcripts
        ])

    def to_dict(self) -> dict:
        return dict(schema_version=2, kind="conversation", marker_utc=self.marker_utc.isoformat(),
                    timing_basis=self.timing_basis, concepts=list(self.concepts),
                    calls=[call.to_dict() for call in self.calls])


def _session(source):
    return (source.year, source.race.casefold(), source.session_type.casefold(),
            source.session_key, source.archive_key)


def _marker(clip):
    return (clip.clip_id, clip.driver.casefold(), clip.driver_number,
            _timestamp(clip.date), clip.timing_basis)


def _contexts(timeline):
    """Attach context only to unambiguous markers in the same session and clock."""
    result = {}
    if timeline is not None:
        if not isinstance(timeline, RadioTimeline):
            raise ValueError("Expected a RadioTimeline")
        session = _session(timeline)
        for clip in timeline.clips:
            key = (session, _marker(clip))
            result[key] = None if key in result else clip.context
    return result


def radio_conversations(
    *, store: Optional[TranscriptStore] = None, window: float = 30,
    driver: Optional[Union[str, int]] = None, year: Optional[int] = None,
    race: Optional[str] = None, session: Optional[str] = None, lap: Optional[int] = None,
    team: Optional[str] = None, reviewed_only: bool = False, strategy: Optional[str] = None,
    topic: Optional[str] = None, events: Optional[Sequence[Mapping]] = None,
    before: float = 5, after: float = 15, timeline: Optional[RadioTimeline] = None,
) -> list[Conversation]:
    """Group calls within an inclusive window from the first marker of each group.

    Metadata, event and topic filters select individual calls. The strategy filter
    retains whole groups containing that exact concept, including changed orders.
    """
    from f1radio.search import _label, _record_filter
    from f1radio.strategy import concepts

    span = _window(window)
    strategy, topic = _label(strategy), _label(topic)
    if topic is not None and topic not in _TOPICS:
        raise ValueError("Unknown conversation topic")
    selected = _record_filter(driver=driver, year=year, race=race, session=session,
                              lap=lap, team=team, reviewed_only=reviewed_only)
    contexts = _contexts(timeline)
    library = store if store is not None else TranscriptStore()
    records = sorted((r for r in library.all() if r.cues and selected(r)),
                     key=lambda r: (_timestamp(r.entry.date), r.entry.driver_number,
                                    r.clip_id, r.start, r.end, r.transcript_id))
    times = [_timestamp(r.entry.date) for r in records]
    matches = defaultdict(list)
    if events is not None:
        for name, when, number, left, right in _events(events, before, after):
            for i in range(bisect_left(times, left), bisect_right(times, right)):
                if number is None or number == records[i].entry.driver_number:
                    matches[i].append((name, when))

    groups = []
    current = {}
    for i, record in enumerate(records):
        if events is not None and i not in matches:
            continue
        labels = concepts(record.text)
        if topic is not None and _TOPICS[topic].isdisjoint(labels):
            continue
        scope = _session(record.entry)
        key = (scope, record.entry.timing_basis)
        if key not in current or times[i] - current[key][0].marker_utc > span:
            current[key] = []
            groups.append(current[key])
        context = contexts.get((scope, _marker(record.entry)))
        current[key].append(ConversationCall(record, labels, tuple(matches.get(i, ())), context))
    return [Conversation(tuple(group)) for group in groups
            if strategy is None or any(strategy in call.concepts for call in group)]


def duplicate_recordings(*, store: Optional[TranscriptStore] = None) -> list[dict]:
    """Report distinct markers with identical stored media SHA-256 and exact bounds."""
    library = store if store is not None else TranscriptStore()
    groups = defaultdict(list)
    for record in library.all():
        key = (record.entry.sha256, record.start, record.end)
        groups[key].append((record.clip_id, record.transcript_id))
    result = []
    for (sha, start, end), items in sorted(groups.items()):
        if len(items) > 1:
            clip_ids, transcript_ids = zip(*sorted(items))
            result.append(dict(sha256=sha, source_start=start, source_end=end,
                               clip_ids=list(clip_ids), transcript_ids=list(transcript_ids)))
    return result


def _captions(records, layout, format):
    # Bind captions to the exact displayed revision. A wider, reviewed transcript
    # could otherwise win a new library lookup for the same project trim.
    cues = []
    for record, row in zip(records, layout["entries"]):
        origin = Decimal(str(row["timeline_start"]))
        stop = row["timeline_end"]
        for cue in record.cues:
            left = float(origin + Decimal(str(cue.start)))
            right = min(stop, float(origin + Decimal(str(cue.end))))
            cues.append(Caption(left, right, f"[{record.entry.driver}] {cue.text}"))
    return render_subtitles(cues, format)


def _export(args, groups):
    outputs = [(args.output, (".json",)), (args.edit_list, (".json",)),
               (args.captions, (".srt", ".vtt"))]
    paths = set()
    for name, suffixes in outputs:
        if name is None:
            continue
        path = Path(name).expanduser()
        if path.suffix.lower() not in suffixes:
            raise ValueError(f"Choose an output ending in {' or '.join(suffixes)}")
        if os.path.lexists(path) or path.resolve() in paths:
            raise ValueError("Choose distinct new files for every output")
        paths.add(path.resolve())
    if bool(args.pick) != bool(paths):
        raise ValueError("Supply --pick ROW with -o, --edit-list or --captions")
    if args.gap is not None and args.edit_list is None and args.captions is None:
        raise ValueError("--gap requires --edit-list or --captions")
    if not paths:
        return
    if any(not 1 <= row <= len(groups) for row in args.pick):
        raise ValueError("Choose an existing conversation row starting at 1")
    chosen = [groups[row - 1] for row in args.pick]
    project = Project("Radio compilation", [p for group in chosen for p in group.project().entries])
    layout = edit_list(project, gap=args.gap if args.gap is not None else 0)
    if args.captions is not None:
        records = [r for group in chosen for r in group.transcripts]
        captions = _captions(records, layout, Path(args.captions).suffix[1:].lower())
    if args.output is not None:
        project.save(args.output)
    if args.edit_list is not None:
        write_new(args.edit_list, json.dumps(layout, allow_nan=False, indent=2) + "\n")
    if args.captions is not None:
        write_new(args.captions, captions)


def _duplicates(args):
    groups = duplicate_recordings(store=TranscriptStore(args.library))
    if args.json:
        print(json.dumps(dict(schema_version=2, kind="duplicates", groups=groups), allow_nan=False))
        return
    print(f"{len(groups)} duplicate groups")
    for group in groups:
        print(f"{group['sha256']}  {group['source_start']:g}–{group['source_end']:g}s")
        for clip_id in group["clip_ids"]:
            print(f"    {clip_id}")


def _run(args):
    from f1radio.cli import _text

    if args.events is None and (args.before is not None or args.after is not None):
        raise ValueError("--before and --after require --events")
    events = None
    if args.events is not None:
        events = read_json(args.events)
        if not isinstance(events, list):
            raise ValueError("Expected an array of events")
    groups = radio_conversations(
        store=TranscriptStore(args.library), driver=args.driver, year=args.year, race=args.race,
        session=args.session, lap=args.lap, team=args.team, reviewed_only=args.reviewed_only,
        window=args.window, strategy=args.strategy, topic=args.topic, events=events,
        before=5 if args.before is None else args.before,
        after=15 if args.after is None else args.after,
        timeline=RadioTimeline.from_file(args.timeline) if args.timeline is not None else None,
    )
    _export(args, groups)
    if args.json:
        print(json.dumps(dict(schema_version=2, kind="conversations",
                              conversations=[group.to_dict() for group in groups]), allow_nan=False))
        return
    print(f"{len(groups)} conversations")
    for n, group in enumerate(groups, 1):
        entry = group.calls[0].transcript.entry
        print(_text(f"{n:>3}  {entry.year} {entry.race} {entry.session_type}  {group.timing_basis}"))
        for call in group.calls:
            record = call.transcript
            state = "reviewed" if record.reviewed else "draft"
            print(_text(f"    {call.marker_utc.isoformat()}  {record.entry.driver}  {state}  "
                        f"{', '.join(call.concepts)}  {record.text}"))
            for name, when in call.events:
                delta = (call.marker_utc - when).total_seconds()
                print(_text(f"      {name}  {when.isoformat()}  marker {delta:+g}s"))
            if call.context is not None:
                for key, value in call.context.to_dict().items():
                    if value is not None and value != []:
                        print(_text(f"      {key}  {value}"))
    if args.pick:
        print(f"Exported {len(args.pick)} conversation picks")


def register_commands(subparsers):
    parser = subparsers.add_parser("duplicates", help="Report identical stored audio intervals")
    parser.add_argument("--library", metavar="DIR")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=_duplicates)

    parser = subparsers.add_parser("conversations", help="Group nearby radio calls across channels")
    parser.add_argument("--library", metavar="DIR")
    parser.add_argument("--window", type=float, default=30, help="Seconds from first marker (default 30)")
    parser.add_argument("--driver", help="Driver code or number")
    parser.add_argument("--year", type=int)
    parser.add_argument("--race")
    parser.add_argument("--session")
    parser.add_argument("--lap", type=int)
    parser.add_argument("--team")
    parser.add_argument("--reviewed-only", action="store_true")
    parser.add_argument("--strategy", help="Keep groups containing this concept, e.g. pit_in")
    parser.add_argument("--topic", choices=sorted(_TOPICS), help="Group only calls on this topic")
    parser.add_argument("--timeline", metavar="FILE", help="Show matching local marker context")
    parser.add_argument("--events", metavar="FILE", help="Match a local JSON array of UTC events")
    parser.add_argument("--before", type=float, help="Seconds before an event (default 5)")
    parser.add_argument("--after", type=float, help="Seconds after an event (default 15)")
    parser.add_argument("--pick", type=int, action="append", metavar="ROW",
                        help="Export this group (1-based), repeat in desired order")
    parser.add_argument("-o", "--output", metavar="PROJECT", help="New .json project")
    parser.add_argument("--edit-list", metavar="FILE", help="New .json edit list")
    parser.add_argument("--captions", metavar="FILE", help="New .srt or .vtt on the edit clock")
    parser.add_argument("--gap", type=float, help="Seconds between picks in the edit (default 0)")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=_run)
