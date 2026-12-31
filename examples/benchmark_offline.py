#!/usr/bin/env python3
"""Run synthetic search and timing controls without downloads or network.

These invented calls test the benchmark scorer and search categories. Their
scores are not measurements of transcription accuracy on real race radio.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from pathlib import Path

from f1radio.benchmark import run_benchmark
from f1radio.projects import ProjectEntry
from f1radio.transcripts import Caption, Transcript, TranscriptStore, Word


def main() -> None:
    calls = (
        ("rain", "It is raining now in sector two.", "weather"),
        ("rain", "Standing water on the back straight.", "wet surface"),
        ("save fuel", "Lift and coast through the last sector.", "fuel saving"),
        ("tyre degradation", "The front tyres are graining badly.", "tyre condition"),
        ("overtake", "Get a run on him down the straight.", "overtaking"),
        ("poor visibility", "I cannot see through the heavy spray.", "visibility"),
    )
    with tempfile.TemporaryDirectory(prefix="f1radio-benchmark-") as temporary:
        store = TranscriptStore(Path(temporary) / "library")
        template = ProjectEntry(
            "f1r1_" + "a" * 64, 2026, "Example", "Offline control", None, None,
            "AAA", 5, "2026-03-29T06:14:02+01:00", "published", "", (), False,
            None, None, "a" * 64, 30,
        )
        records = []
        for position, (_, text, _) in enumerate(calls):
            symbol = format(position + 1, "x")
            entry = replace(template, clip_id="f1r1_" + symbol * 64, sha256=symbol * 64)
            cues = (Caption(1, 3, text),)
            flags = ()
            if position == 0:
                words = tuple(Word(1 + i * 0.25, 1.25 + i * 0.25, " " + word)
                              for i, word in enumerate(text.split()))
                cues = (Caption(1, 3, text, words),)
                flags = ("word_timing_recovered",)
            records.append(store.save(Transcript(
                entry, 0, 8, cues, model="synthetic-control", flags=flags,
            )))

        fixture = Path(temporary) / "labels.json"
        queries = [
            {"query": query, "text": text, "category": category}
            for query, text, category in calls
        ]
        fixture.write_text(json.dumps({
            "speech": [
                {"id": records[0].transcript_id, "reference": calls[0][1]},
                {"id": records[1].transcript_id, "reference": calls[1][1]},
            ],
            "queries": queries,
        }), encoding="utf-8")
        print(json.dumps(run_benchmark(fixture, store=store), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
