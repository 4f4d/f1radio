# Compare calls across cars and export a compilation

Start with a local [transcript library](transcription.md). These commands work
offline without a model. They use each active revision and skip silent records.
A car code identifies the channel. Either side of the radio can be speaking.

```sh
f1radio conversations --library drafts --race Australia --session Race --window 45
f1radio conversations --library drafts --topic pit --strategy cancel_stop --reviewed-only
```

Each numbered row is a candidate exchange. The first marker starts an inclusive
window of 30 seconds by default. Markers at 0, 25 and 40 seconds produce two
groups, even though the last two are only 15 seconds apart. A single call can
form a group. Set `--window 0` for exact ties. Different years, race or session
labels, session keys, archive keys and timing bases stay separate. When keys
are absent, ensure that your library uses distinctive session labels.

- Use `--driver` (code or number), `--team`, `--year`, `--race`, `--session`,
  `--lap` and `--reviewed-only` to narrow the calls before grouping.
- Use `--topic pit` to collect pit instructions, cancellations, decisions to stay
  out, conditional calls, undercuts, overcuts and double stacks. Other topics
  are `weather` for rain reports and forecasts, `flags` for flags and safety cars,
  and `fuel` for fuel saving.
- Use `--strategy pit_in` to retain **whole groups** with that label. This
  keeps replies and nearby changes of plan visible. Try `stay_out`,
  `conditional_pit`, `rain_forecast` or another label from the displayed calls.
  Labels come from English phrase rules on the current text. Verify the words
  against the recording before treating them as a decision.

## Check a pit stop or other nearby event

```sh
f1radio conversations --library drafts --timeline race.json --topic pit
f1radio conversations --library drafts --events stops.json --before 30 --after 5 --json
```

`--timeline` reads an existing local timeline. It adds saved context such as
position, tyre compound, gaps and nearby pit stops. Only a unique match on
session, clip ID, channel code and number, UTC marker and timing basis qualifies.
Unmatched calls remain visible with null context. A matched timeline may itself
lack telemetry. Its context fields describe a snapshot at the marker, with the
event summaries already supplied by the timeline.

For a timed join, provide a [JSON array of events](queries.md#match-an-editing-log)
such as the following `stops.json`.

```json
[
  {"id": "pit-5", "utc": "2026-03-29T05:14:07Z", "driver_number": 5}
]
```

An event selects markers within five seconds before and fifteen after by default.
Both endpoints count. Omit `driver_number` to include all channels. Overlapping
windows keep each call once with all matching events. A marker at 05:14:02 UTC
has offset −5 seconds in this example. A `published` marker can lag the speech.
A stop in telemetry cannot establish the wording of the call. Context and event
labels never supply strategy concepts.

## Choose the order and export

List the conversations first. Keep the same library and filters when selecting
one-based rows. Reviews and new transcripts can change the numbering.

```sh
f1radio conversations --library drafts --topic pit
f1radio conversations --library drafts --topic pit --pick 2 --pick 1 \
  -o cut.json --edit-list edit.json --captions cut.vtt --gap 0.25
```

Supply any combination of the three outputs. Choose a new path for each file.
Existing files are protected. A filesystem error partway through writing can
leave earlier outputs in place.

- `-o` writes a [project](projects.md) with one bounded pick per call in the
  chosen groups. Repeating a row repeats its picks. Each trim spans the full
  transcribed interval, including pauses. The project carries media fingerprints
  and source bounds without transcript text or media paths.
- `--edit-list` writes a JSON list of source and edit intervals for your editor.
- `--captions` writes SRT or WebVTT according to the filename. Cues include
  channel labels and use the exact revisions displayed during this selection.
  The edit list and captions share one clock starting at zero. `--gap` adds
  seconds between individual picks and defaults to zero. The project itself
  does not store this gap.

This exports editing instructions and captions. It does not render media or
check that an audio file still exists. Use [project resolution](projects.md)
before playback. For replay anchors, later project edits or CSV, see
[subtitle and edit-list export](subtitles.md). Review quotes, event IDs and
context before sharing and follow the [media notice](../NOTICE).

## Inspect duplicates

```sh
f1radio duplicates --library drafts --json
```

This read-only report groups distinct clip IDs with the same stored SHA-256 of
the complete source and exactly equal start and end seconds. It does not reopen
the audio, delete files or merge picks. Alternative decoders for one interval
count once. A re-encode, a differently trimmed excerpt or a similar phrase
can escape this check. Two markers may intentionally refer to the same audio.

## Python and JSON

```python
from f1radio import RadioTimeline, TranscriptStore, duplicate_recordings, radio_conversations

store = TranscriptStore("drafts")
groups = radio_conversations(store=store, timeline=RadioTimeline.from_file("race.json"),
                             strategy="pit_in", window=45)
for group in groups:
    print(group.marker_utc, group.timing_basis, group.concepts)
    for call in group.calls:
        print(call.transcript.entry.driver, call.transcript.text, call.context)
if groups:
    groups[0].project().save("first.json")
print(duplicate_recordings(store=store))
```

`group.transcripts` is the tuple in pick order. `group.to_dict()` is one
version 2 `conversation` with an ordered `calls` array. Each call includes
its active transcript and clip IDs, quote, review state, source bounds,
marker UTC, timing basis, concepts, event offsets and optional timeline
context. `conversations --json` returns version 2 `conversations` with all
matching groups, even when exporting selected rows. `duplicates --json`
returns version 2 `duplicates` with a `groups` array. Each group's clip and
transcript ID arrays correspond by position.
