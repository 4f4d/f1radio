# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Explainable local retrieval over active transcript revisions."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Union

from f1radio.clock import _seconds
from f1radio.search import SearchHit, _label, _near_events, _record_filter, _words
from f1radio.strategy import _matches
from f1radio.transcripts import TranscriptStore


@dataclass(frozen=True)
class RankedHit(SearchHit):
    """A verbatim quote plus evidence. Scores are only meaningful within a query."""

    score: float = 0.0
    concepts: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    highlights: tuple[str, ...] = ()
    backend: str = "rules"

    @property
    def explanation(self) -> str:
        """Summarize the matching evidence, without changing portable results."""
        parts = []
        for reason in self.reasons:
            if reason.startswith("related:"):
                wanted, _, evidence = reason[8:].partition("<-")
                parts.append(f"Related to {wanted} via {evidence}")
            elif reason.startswith("cosine "):
                parts.append("local similarity " + reason[7:])
            else:
                parts.append({"phrase": "phrase match", "words": "shared words"}.get(reason, reason))
        return " · ".join(parts).replace("_", " ")

    def to_dict(self) -> dict:
        return dict(super().to_dict(), schema_version=2, kind="ranked_hit",
                    score=self.score, concepts=list(self.concepts), reasons=list(self.reasons),
                    highlights=list(self.highlights), backend=self.backend)


_TOKEN = re.compile(r"[^\W_](?:[^\W_]|[\u0300-\u036f])*")


def _parts(text, aliases):
    """Map each replacement to its original source span. Never expand recursively."""
    tokens = list(_TOKEN.finditer(text))
    if not aliases:
        for token in tokens:
            yield token.start(), token.end(), token.group()
        return
    words = [_words(token.group())[0] for token in tokens]
    phrases = {tuple(_words(key)): value for key, value in aliases.items()}
    sizes = sorted({len(key) for key in phrases if key}, reverse=True)
    i = 0
    while i < len(tokens):
        for size in sizes:
            if i + size <= len(words) and (phrase := tuple(words[i:i + size])) in phrases:
                yield tokens[i].start(), tokens[i + size - 1].end(), phrases[phrase]
                i += size
                break
        else:
            yield tokens[i].start(), tokens[i].end(), tokens[i].group()
            i += 1


def expand_aliases(text: str, aliases: Mapping[str, str]) -> str:
    """Apply the longest whole-word local aliases for embedding input only."""
    if not aliases:
        return text
    parts = []
    previous = 0
    for start, end, value in _parts(text, aliases):
        parts.extend((text[previous:start], value))
        previous = end
    return "".join(parts) + text[previous:]


_STOP = frozenset("""a an the to of it its we they you i is are was were and or for with at by on in
    that this my our your how when what which where will can could should would did do does about
    find show me please tell told asking asked says said radio driver car call calls team engineer
    him his her them us from have has be there now lap""".split())


class _Phrase:
    def __init__(self, text, aliases):
        self.text = text
        self.words = []
        self.spans = []
        for start, end, value in _parts(text, aliases):
            for word in _words(value):
                self.words.append(word)
                self.spans.append((start, end))
        self.matches = list(_matches(self.words))
        self.labels = tuple(dict.fromkeys(label for label, _, _ in self.matches))
        self.terms = set(self.words) - _STOP

    def highlights(self, concepts, shared):
        """Return original substrings, even for multiword or accented aliases."""
        ranges = [(self.spans[i][0], self.spans[j - 1][1])
                  for label, i, j in self.matches if label in concepts]
        ranges.extend(span for word, span in zip(self.words, self.spans) if word in shared)
        merged = []
        for start, end in sorted(ranges):
            if merged and start < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        return tuple(dict.fromkeys(self.text[i:j] for i, j in merged))


# Do not let a shared word or a high vector score reverse an instruction.
_PIT = {"pit_in", "conditional_pit", "stay_out", "conditional_stay_out", "cancel_stop"}
_RAIN = {"rain_forecast", "rain_forecast_qualified", "rain_now", "rain_ended", "no_rain"}
_RELATED = {"rain": {"standing_water", "wet_surface", "spray"},
            "visibility": {"spray"}, "fuel_saving": {"target_delta"}}
_RELATION_SCORE = 0.75
_DIRECTIONS = (_PIT, _RAIN, {"drs_enabled", "drs_disabled"}, {"damage", "no_damage"},
               {"undercut", "overcut"}, {"safety_car", "virtual_safety_car"}, {"push", "no_push"},
               {"tyre_wear", "tyre_grip"}, {"brake_heat", "brakes_cool"},
               {"vibration", "no_vibration"}, {"power_loss", "power_ok"},
               {"bouncing", "no_bouncing"}, {"overtaking", "no_overtaking"},
               {"standing_water", "no_standing_water"}, {"wet_surface", "no_wet_surface"},
               {"spray", "no_spray"})
_QUALIFIERS = {"negative", "confirmed"}


def _related(query, candidate):
    """Return allowed one-step links for a broad racing concept query."""
    if len(query.labels) != 1:
        return ()
    concept = query.labels[0]
    return tuple(label for label in candidate.labels if label in _RELATED.get(concept, ()))


def _agreement(query, candidate):
    wanted, present = set(query.labels), set(candidate.labels)
    # An inspection request is relevant evidence, never proof of damage.
    if "damage" in wanted and "damage_check" in present and "no_damage" not in present:
        if "damage" not in present:
            wanted.discard("damage")
        wanted.add("damage_check")
    plans = {label for label in wanted | present if label.startswith("plan_")}
    if wanted & plans and present & plans and not wanted & present & plans:
        return set()
    for group in _DIRECTIONS:
        if wanted & group and not (wanted & present & group):
            return set()
    # A withdrawn instruction can be quoted in the same cue as its replacement.
    if "pit_in" in wanted and "pit_in" in present and present & {"stay_out", "cancel_stop"}:
        return set()
    shared = wanted & present
    if "rain" in wanted:
        shared.update(present & _RAIN)
    if "drs" in wanted:
        shared.update(present & {"drs_enabled", "drs_disabled"})
    return shared


def _score(query, candidate, vector, indexed):
    shared = query.terms & candidate.terms
    labels = _agreement(query, candidate)
    related = _related(query, candidate) if not labels else ()
    if query.labels and not labels - _QUALIFIERS and not related:
        return None
    words = len(shared) / math.sqrt(max(1, len(query.terms) * len(candidate.terms)))
    exact = f" {' '.join(query.words)} " in f" {' '.join(candidate.words)} "
    cosine = 0.0
    if vector is not None:
        if indexed is None or len(vector) != len(indexed):
            raise ValueError("Missing or incompatible local vectors. Rebuild the index")
        cosine = max(-1.0, min(1.0, sum(a * b for a, b in zip(vector, indexed))))

    # A single incidental word in a long question is insufficient. Vector-only
    # evidence requires a stronger signal than a tie-break on a known concept.
    if not labels and not related and not exact and len(shared) * 2 < max(1, len(query.terms)) and cosine < 0.65:
        return None
    reasons = [label for label in candidate.labels if label in labels]
    if related:
        reasons.extend(f"related:{query.labels[0]}<-{label}" for label in related)
    if exact:
        reasons.append("phrase")
    elif shared:
        reasons.append("words")
    if vector is not None:
        reasons.append(f"cosine {cosine:.3f}")
    score = 2 * len(labels - _QUALIFIERS) + 0.25 * len(labels & _QUALIFIERS)
    score += words + 0.5 * exact + 0.75 * cosine
    if related:
        # Even a perfect vector match cannot outrank direct concept evidence.
        score = _RELATION_SCORE + 0.25 * cosine
    return round(score, 6), tuple(reasons), candidate.highlights(labels or related, shared)


def _contextual_windows(windows, aliases):
    """Suppress fragments that discard a nearby qualifier, e.g. 'do not' / 'box'."""
    neighbors = defaultdict(list)
    rows = []
    for window in windows:
        phrase = _Phrase(window.text, aliases)
        rows.append((window, phrase))
        neighbors["start", window.start].append((window, phrase))
        neighbors["end", window.end].append((window, phrase))

    unsafe_starts, unsafe_ends = defaultdict(list), defaultdict(list)
    for window, phrase in rows:
        # Aligned longer windows provide context without looking across an
        # index boundary (recording change, long gap, or maximum cue span).
        adjacent = neighbors["start", window.start] + neighbors["end", window.end]
        labels = set(phrase.labels)
        for outer, context in adjacent:
            if len(outer.text) <= len(window.text):
                continue
            if not (outer.text.startswith(window.text + " ") or outer.text.endswith(" " + window.text)):
                continue
            surrounding = set(context.labels)
            if (any(labels & group and not labels & surrounding & group for group in _DIRECTIONS)
                    or ("rain" in labels and "rain" not in surrounding and surrounding & _RAIN)
                    or ("pit_in" in labels and surrounding & {"stay_out", "cancel_stop"})):
                if outer.text.endswith(" " + window.text):
                    unsafe_starts[window.start].append(window.text)
                if outer.text.startswith(window.text + " "):
                    unsafe_ends[window.end].append(window.text)

    # A repeated "box, box, box" can span more than three cues. Link only
    # boundaries connected by indexed repetitions, so a pause ends the call.
    repeats = defaultdict(set)
    blocked = set()
    for window, phrase in rows:
        if set(phrase.words) != {"box"}:
            continue
        left, right = ("start", window.start), ("end", window.end)
        repeats[left].add(right)
        repeats[right].add(left)
        if (window.text in unsafe_starts[window.start]
                or window.text in unsafe_ends[window.end]):
            blocked.update((left, right))
    pending = list(blocked)
    while pending:
        adjacent = repeats[pending.pop()] - blocked
        pending.extend(adjacent)
        blocked.update(adjacent)

    # The three-cue ceiling might otherwise let a longer fragment escape
    # the qualifier, e.g. "do not" / "box" / "this lap" / "please".
    for window, phrase in rows:
        if "pit_in" in phrase.labels and (("start", window.start) in blocked
                                          or ("end", window.end) in blocked):
            continue
        if any(window.text.startswith(s) for s in unsafe_starts[window.start]):
            continue
        if any(window.text.endswith(s) for s in unsafe_ends[window.end]):
            continue
        yield window, phrase


def _collapse(hits, limit):
    """Keep the best nonoverlapping quotes per edition and event."""
    selected = []
    intervals = defaultdict(list)
    for hit in sorted(hits, key=lambda h: (-h.score, not h.transcript.reviewed, h.end - h.start,
                                         h.marker_utc, h.transcript.entry.driver_number,
                                         h.transcript.clip_id, h.transcript.transcript_id, h.start)):
        key = hit.transcript.clip_id, hit.transcript.entry.sha256, hit.event_id
        trim = hit.pick().trim
        if any(trim.start_seconds < right and trim.end_seconds > left for left, right in intervals[key]):
            continue
        intervals[key].append((trim.start_seconds, trim.end_seconds))
        selected.append(hit)
        if len(selected) == limit:
            break
    return selected


def _rank(query, store, embedder, limit, strategy, events, before, after, exclude,
          vocab_language, dictionary, **filters):
    from f1radio.index import indexed_windows
    from f1radio.search import _replacements

    if not isinstance(query, str) or not _words(query):
        raise ValueError("Search requires at least one letter or digit")
    if type(limit) is not int or limit < 1:
        raise ValueError("Expected a positive integer limit")
    strategy = _label(strategy)
    selected = _record_filter(**filters)
    records = store.all()
    # The event timestamp describes the marker, not a speech instant. Join it
    # just once per record, before scoring the selected records' cue windows.
    markers = [SearchHit(r, 0, r.duration, "") for r in records if r.clip_id != exclude and selected(r)]
    eligible = defaultdict(list)
    for marker in _near_events(markers, events, before, after):
        eligible[marker.transcript.transcript_id].append(marker)
    replacements = _replacements(store, vocab_language, dictionary)
    phrase = _Phrase(query, replacements)
    windows = indexed_windows(store, records, embedder=embedder, aliases=replacements)
    vector = None
    if embedder is not None:
        from f1radio.embeddings import vectors

        vector = vectors(embedder, [expand_aliases(query, replacements)])[0]
    grouped = defaultdict(list)
    for window in windows:
        if window.transcript_id in eligible:
            grouped[window.transcript_id].append(window)

    hits = []
    for identifier, rows in grouped.items():
        for window, candidate in _contextual_windows(rows, replacements):
            if strategy is not None and strategy not in candidate.labels:
                continue
            evidence = _score(phrase, candidate, vector, window.vector)
            if evidence is None:
                continue
            score, reasons, highlights = evidence
            for marker in eligible[identifier]:
                hits.append(RankedHit(marker.transcript, window.start, window.end, window.text,
                                      marker.event_id, marker.event_utc, score, candidate.labels,
                                      reasons, highlights, "rules" if vector is None else "hybrid"))
    return _collapse(hits, limit)


def ranked_search(
    query: str, *, store: Optional[TranscriptStore] = None, embedder=None, limit: int = 10,
    strategy: Optional[str] = None, driver: Optional[Union[str, int]] = None,
    year: Optional[int] = None, race: Optional[str] = None, session: Optional[str] = None,
    lap: Optional[int] = None, team: Optional[str] = None, reviewed_only: bool = False,
    events: Optional[Sequence[Mapping]] = None, before: float = 5, after: float = 15,
    vocab_language: Optional[str] = None, dictionary: Optional[Mapping[str, str]] = None,
) -> list[RankedHit]:
    """Rank original cue windows using racing concepts, words and optional local vectors."""
    library = store if store is not None else TranscriptStore()
    return _rank(query, library, embedder, limit, strategy, events, before, after, None,
                 vocab_language, dictionary, driver=driver, year=year, race=race, session=session,
                 lap=lap, team=team, reviewed_only=reviewed_only)


def similar(
    identifier: str, *, store: Optional[TranscriptStore] = None, embedder=None, limit: int = 10,
    start: Optional[float] = None, end: Optional[float] = None, strategy: Optional[str] = None,
    driver: Optional[Union[str, int]] = None, year: Optional[int] = None,
    race: Optional[str] = None, session: Optional[str] = None, lap: Optional[int] = None,
    team: Optional[str] = None, reviewed_only: bool = False,
    events: Optional[Sequence[Mapping]] = None, before: float = 5, after: float = 15,
    vocab_language: Optional[str] = None, dictionary: Optional[Mapping[str, str]] = None,
) -> list[RankedHit]:
    """Find related calls on other clips, using cues intersecting [start, end).

    Seconds are relative to the source transcript. Metadata and event filters
    constrain the returned candidates only, never the selected source.
    """
    library = store if store is not None else TranscriptStore()
    if not isinstance(identifier, str):
        raise ValueError("Expected a transcript or clip ID")
    try:
        source = library.get(identifier)
    except KeyError as error:
        raise ValueError("Unknown transcript or clip ID") from error
    left = 0 if start is None else _seconds(start)
    right = source.duration if end is None else _seconds(end)
    if not 0 <= left < right <= source.duration:
        raise ValueError("Choose an interval inside the source transcript")
    text = " ".join(c.text for c in source.cues if c.start < right and c.end > left)
    if not _words(text):
        raise ValueError("No speech in the selected source interval")
    return _rank(text, library, embedder, limit, strategy, events, before, after, source.clip_id,
                 vocab_language, dictionary, driver=driver, year=year, race=race, session=session,
                 lap=lap, team=team, reviewed_only=reviewed_only)
