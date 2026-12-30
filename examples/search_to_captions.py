"""How do I put the two best fuel-saving matches in race order and caption them?"""

import argparse
import json
from pathlib import Path

from f1radio import (
    Project, TranscriptStore, edit_list, ranked_search, render_subtitles, subtitle_cues,
)
from f1radio.transcripts import write_new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path, help="transcript directory from the demo")
    parser.add_argument("output", type=Path, help="new directory for the edit")
    args = parser.parse_args()
    store = TranscriptStore(args.library)
    if not store.directory.is_dir():
        parser.error("Choose an existing transcript directory, such as radio-demo/drafts.")

    hits = ranked_search("save fuel", store=store, limit=2)
    if len(hits) < 2:
        parser.error("This edit needs two matches. Try the library from f1radio demo.")

    # Search ranks by relevance. The earlier radio marker should play first.
    picks = [hit.pick() for hit in sorted(hits, key=lambda hit: hit.marker_utc)]
    project = Project("Fuel saving", picks)
    cues = subtitle_cues(project, store, clock="project")
    edits = edit_list(project)

    output = args.output.expanduser()
    try:
        output.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        parser.error("Choose a new output directory.")
    project.save(output / "fuel.json")
    write_new(output / "fuel.srt", render_subtitles(cues, "srt"))
    write_new(output / "edits.json", json.dumps(edits, indent=2) + "\n")
    for row in edits["entries"]:
        print(f"{row['driver']}  {row['timeline_start']}–{row['timeline_end']} s")


if __name__ == "__main__":
    main()
