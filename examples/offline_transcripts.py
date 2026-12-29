"""A fictional radio exchange. No audio, model, database server or network needed."""

from pathlib import Path
from tempfile import TemporaryDirectory

from f1radio import (
    Caption, Project, ProjectEntry, Transcript, TranscriptStore, edit_list,
    parse_subtitles, render_subtitles, search_transcripts, subtitle_cues,
)


def main():
    entry = ProjectEntry(
        clip_id="f1r1_" + "1" * 64, year=2026, race="Example", session_type="Race",
        session_key=None, archive_key=None, driver="AAA", driver_number=42,
        date="2026-01-01T12:00:08Z", timing_basis="published", note="", tags=(),
        favourite=False, segment=None, trim=None, sha256="2" * 64, duration_seconds=8,
    )
    draft = (Caption(1, 2, "Rain"), Caption(2, 3.5, "expected in five laps."))
    event = {"id": "pit", "utc": "2026-01-01T12:00:10Z", "driver_number": 42}
    with TemporaryDirectory() as folder:
        store = TranscriptStore(Path(folder) / "library")
        record = store.save(Transcript(entry, 0, 8, draft, lap=16))
        store.review(record.transcript_id, [draft[0], Caption(2, 3.5, "expected in four laps.")])
        hit, = search_transcripts("rain expected", events=[event], before=2, after=0,
                                  store=store, reviewed_only=True)
        assert hit.offset_seconds == -2 and hit.transcript.reviewed
        print(hit.text)
        cut = hit.pick(lead=0.5, tail=1)
        project = Project("Weather", [cut, cut])
        edits = edit_list(project, gap=0.25)
        assert edits["entries"][1]["timeline_start"] == 4.25
        cues = subtitle_cues(project, store, clock="project", gap=0.25)
        assert [cue.start for cue in cues] == [0.5, 1.5, 4.75, 5.75]
        for fmt in ("srt", "vtt"):
            assert parse_subtitles(render_subtitles(cues, fmt), fmt) == cues
        print(render_subtitles(cues, "vtt"))


if __name__ == "__main__":
    main()
