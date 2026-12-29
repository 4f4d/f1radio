# Export captions and an edit list

Use a local transcript library and a [project](projects.md) or timeline.
These commands work offline with the base install. Export reads stored text
and timing. It does not render audio, start a player or run speech recognition.
Choose a new output file for each command. Review text and notes before sharing
and follow the [media notice](../NOTICE).

## One cut

```sh
f1radio subtitles cuts.json --clock clip --row 2 --format vtt -o second.vtt
```

Row numbers start at 1. A timeline uses UTC order, a project uses pick order.
Omit `--row` for a single row. Zero is the start of the selected audio.
A trim takes precedence over the original segment. A cue crossing either
edge keeps its full text and only the time inside the cut. Listen at both
edges to check for partial words. Cues entirely outside the cut disappear.

The library must contain a matching transcript covering the selection.
Use `--library DIR` to choose a different library. A portable clip without
a duration can use the duration of a unique matching recording in the
library on the clip and replay clocks. Missing or ambiguous matches stop
the export. Exporting stored text does not verify that audio is still playable.

## A project in edit order

```sh
f1radio subtitles cuts.json --clock project --gap 0.25 --format srt -o cuts.srt
f1radio subtitles cuts.json --clock project --gap 0.25 --reviewed-only --format vtt -o checked.vtt
f1radio edit-list cuts.json --gap 0.25 --format json -o edit.json
f1radio edit-list cuts.json --gap 0.25 --format csv -o edit.csv
```

Both commands use the same project layout. Each occurrence counts, including
repeated clips. Gaps are in seconds between picks and default to zero.
Every pick needs an explicit trim, a bounded segment or a known recording
duration in the project. This keeps later positions independent of the
transcript library. A two-second first pick with a quarter-second gap puts
the next pick at 2.25 seconds. A cue 0.5 seconds into that pick appears at 2.75.

Captions use the current revision where available, otherwise the draft.
`--reviewed-only` leaves draft picks silent while preserving the audio layout.
It still requires matching transcripts. No matching captions means no file.

The JSON edit list has `kind` set to `edit_list`, `schema_version` 1, the project
`title`, `gap_seconds` and ordered `entries`. The CSV contains one row per entry.

| Entry fields | Meaning |
| --- | --- |
| `row`, `clip_id`, `sha256` | One-based pick number, marker ID and source fingerprint when known |
| `driver`, `note` | Car channel and project note |
| `source_start`, `source_end` | Seconds from the start of the original recording |
| `timeline_start`, `timeline_end` | Seconds from the start of the edit |

Ends are exclusive. Edit lists contain no media paths or caption text.
CSV quotes every field and prefixes possible spreadsheet formulas with an
apostrophe. Use JSON for exact note text. Add `--json` to print the edit
list or a subtitle export summary to standard output.

## A replay with known playback times

```sh
f1radio subtitles cuts.json --clock replay --anchor 1=18.2 --anchor 2=18.2 --format vtt -o replay.vtt
```

For this two-pick example both cuts begin playing at replay second 18.2.
Supply one `--anchor ROW=SECONDS` per selected row, including repeated picks.
The anchor refers to the **selected in-point**, after any trim. For a trim
from 5 to 8 seconds, speech at source second 6 appears at replay second 19.2.
Use `--row 2 --anchor 2=18.2` to export one row. Playback must run at normal
speed without a cut inside the selection. Negative in-points are rejected.

The combined track labels each cue with the car channel. Either side of the
conversation can be speaking. Overlaps are retained in start-time order,
with input order breaking ties. Some players hide simultaneous SRT captions.
Try WebVTT or a separate file per row.

### When only the publication time is known

```sh
f1radio subtitles race.json --clock replay --row 1 --estimate-published 2026-03-29T05:14:00Z --format vtt -o estimate.vtt
```

Supply the replay's first-frame timestamp with its UTC offset. This option
treats publication as the start of each standalone recording, then adds any
trim offset. Publication can lag the conversation. Every cue carries an
`estimated` label and the command prints a warning to standard error.
Bounded segments and other timing bases need explicit playback anchors.

## Plain-text interchange

`f1radio.subtitles.parse_subtitles(text, format)` reads UTF-8 text already
decoded to a Python string. `render_subtitles(cues, format)` returns text.
Use `"srt"` or `"vtt"`. Both support multiline captions, overlapping cues in
start order and millisecond timestamps. Times round to the nearest millisecond
at export. If rounding would erase a cue's duration, adjust the cue or cut.

Use numbered SubRip blocks with `HH:MM:SS,mmm`, or a plain `WEBVTT` header,
a blank line and `HH:MM:SS.mmm` or `MM:SS.mmm` cues. Separate blocks with
blank lines. WebVTT identifiers are ignored. Omit styles, comments, metadata,
inline markup and positioning. Escape literal `<`, `>` and `&` as `&lt;`,
`&gt;` and `&amp;`. The renderer handles escaping automatically.
