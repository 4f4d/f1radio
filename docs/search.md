# Search local radio transcripts

Search reads your local transcript library. It does not open recordings, download a model or run a recognizer. Only a preview needs audio. Set `F1RADIO_LIBRARY` or use `--library DIR` to select the same library you used for transcription.

```sh
f1radio search "rain expected" --library drafts --driver NOR
f1radio search "rain exp" --library drafts --prefix --reviewed-only --json
f1radio search "box" --year 2025 --race Australia --session Race --lap 16 --team McLaren
```

A query matches consecutive words, including across caption boundaries. Capitalization and punctuation do not affect matching. Accents matter. Use `--prefix` to allow a partial **last** word. For example, `rain exp` can then match “rain expected”. Search treats words like “OR” literally. It does not interpret SQL or FTS operators.

- The driver filter accepts a code or car number. It identifies the radio channel. Either party may be speaking.
- Race, session and team match the complete stored label, ignoring case. A lap filter skips unknown laps, shown as `?`.
- A saved correction immediately replaces the draft in search. Use `--reviewed-only` to skip unreviewed drafts. Check uncertain wording against the audio.
- Each result covers the first through last matching captions. Repeated matches within the same caption range produce a single row. Results are ordered by marker UTC, then car number, clip ID, transcript ID and caption times.
- Each query builds a temporary in-memory SQLite FTS5 index of the selected transcripts. A scan uses the same matching rules if SQLite or FTS5 is unavailable. Literal search needs no on-disk index. [Ranked search](ranked.md) and similar calls use a separate [local index](index.md).

## Preview or save a result

Keep the same query and filters when selecting a row. Row numbers start at 1 and may change after a correction or library update.

```sh
f1radio search "rain expected" --library drafts --driver NOR --play 1 --timeline race.json --lead 1 --tail 2
f1radio search "rain expected" --library drafts --driver NOR --pick 1 --lead 1 --tail 2 -o rain.json
```

Preview uses ffplay and the supplied local timeline, or the matching offline cache if you omit `--timeline`. A missing, ambiguous or changed source cannot play. A pick needs no media. It writes a new one-entry project with the original fingerprint and an absolute source trim. Existing files are never overwritten. The project contains neither transcript text nor a media path.

The displayed times are seconds from the beginning of the **transcribed interval**. For example, if that interval runs from 8 to 16 seconds in a recording, a result at 1.5–4 seconds selects 9.5–12 seconds in the source. Adding one second of lead and two of tail selects 8.5–14 seconds. Padding cannot extend beyond 8–16 seconds. Both padding options default to zero.

## Join custom events

Save a JSON array in `events.json`. Each event needs a unique string ID and a timezone-aware timestamp. An optional positive driver number restricts that event to one car.

```json
[
  {"id": "pit-in", "utc": "2026-03-29T05:14:07Z", "driver_number": 5}
]
```

```sh
f1radio search "brake" --events events.json --before 15 --after 0 --jsonl
```

Windows include both endpoints and default to 5 seconds before and 15 seconds after an event. Results follow input event order, then the ordinary search order within each event. A hit in overlapping windows appears once per matching event.

**The event offset compares the radio marker to the event.** A marker at 05:14:02 UTC has `offset_seconds` of −5 for the example above. If `timing_basis` is `published`, that is the publication offset. The cue start cannot tell you when speech occurred on the race clock.

## Use the results in an application

```python
from f1radio import Project, TranscriptStore, search_transcripts

store = TranscriptStore("drafts")
hits = search_transcripts("rain expected", store=store, driver="NOR")
if hits:
    hit = hits[0]
    print(hit.transcript.clip_id, hit.start, hit.end, hit.text)
    project = Project("Weather", [hit.pick(lead=1, tail=2)])
    project.save("weather.json")
```

`--json` emits a versioned `search_results` document with a `hits` array. `--jsonl` emits one versioned `search_hit` per line, equivalent to `hit.to_dict()`. An empty result yields an empty array or zero lines. Use `f1radio schema search_results` and `f1radio schema search_hit` for the complete field definitions.

`source_start` and `source_end` are the transcribed interval in source seconds. `start` and `end` are the matching caption range relative to that interval. `marker_utc` and `timing_basis` describe the original marker. Without events, `event_id`, `event_utc` and `offset_seconds` are null. Outputs include matching caption text. Keep them private unless you have permission to share them.
