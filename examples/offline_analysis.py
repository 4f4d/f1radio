"""Rank and edit a fictional exchange using only the base package."""

from dataclasses import replace
from tempfile import TemporaryDirectory

from f1radio import (
    Caption, ProjectEntry, Transcript, TranscriptStore, radio_conversations,
    ranked_search, render_subtitles, review_queue, subtitle_cues, sync_index,
)


def main():
    # Replace these synthetic entries with your existing transcriptions in an application.
    car = ProjectEntry(
        clip_id="f1r1_" + "a" * 64, year=2026, race="Example", session_type="Race",
        session_key=None, archive_key=None, driver="AAA", driver_number=7,
        date="2026-01-01T12:00:08Z", timing_basis="published", note="", tags=(),
        favourite=False, segment=None, trim=None, sha256="b" * 64, duration_seconds=5,
    )
    teammate = replace(car, clip_id="f1r1_" + "c" * 64, driver="BBB", driver_number=12,
                       date="2026-01-01T12:00:10Z", sha256="d" * 64)
    with TemporaryDirectory() as directory:
        store = TranscriptStore(directory)
        first = store.save(Transcript(car, 0, 5, (Caption(1, 3, "Box this lap."),)))
        store.save(Transcript(teammate, 0, 5, (Caption(1, 3, "Do not box."),)))
        assert len(review_queue(store)) == 2
        sync_index(store)
        original, = ranked_search("come in", store=store)
        assert original.transcript == first
        # In a real library, listen before confirming or changing the draft.
        store.review(first.transcript_id, [Caption(1, 3, "Box this lap, confirmed.")])
        hit, = ranked_search("stay out", store=store)
        assert hit.transcript.entry.driver == "BBB"
        print(hit.text, hit.reasons)
        group, = radio_conversations(store=store, strategy="stay_out")
        assert len(group.calls) == 2
        cues = subtitle_cues(group.project(), store, clock="project", gap=0.25)
        assert [cue.start for cue in cues] == [1, 6.25]
        print(render_subtitles(cues, "vtt"))


if __name__ == "__main__":
    main()
