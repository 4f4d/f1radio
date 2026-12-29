# f1radio user guide

Explore selected F1 team radio clips alongside positions, tyres, gaps and race events. The terminal tool and Python library use [OpenF1](https://openf1.org/docs/#team-radio) by default from 2023. Choose [F1Archive](https://f1archive.org/docs) for historical radio from 2018, or compare both indexes. No FastF1 installation, F1 TV login, API key or paid service is required.

## Install

**[Choose an installation for your workflow](installation.md)**, including terminal browsing, playback, transcription and optional model setup. For a first run with Python 3.9 or later, the base package is enough.

```sh
python -m pip install f1radio
f1radio demo
```

The [offline demo](demo.md) uses fictional calls. To play whole MP3 clips, run `python -m pip install "f1radio[playback]"` or install the browser below. See [GitHub Releases](https://github.com/4f4d/f1radio/releases) for versioned wheels and source archives. To install a downloaded wheel, run `python -m pip install path/to/file.whl`.

## Browse in the terminal

Install the optional browser in a virtual environment. It includes the player for individual MP3s.

```sh
python -m pip install --upgrade "f1radio[tui]"
f1radio tui
```

You can also open a race directly, revisit a cached session by key or inspect a saved timeline.

```sh
f1radio tui 2026 Canada --source merged
f1radio tui --session-key 11291 --offline
f1radio tui --file japan-replay.json
```

The library opens without network access. Press **n** to look up a session, use **Tab** to change the year, session and provider, then enter a race name. Lookups request metadata only. Add `--basic` to skip race context. Starting with `--offline` or `--file` keeps all lookups offline until you quit. The Python library and scripting commands work without the browser dependencies.

| Key | Action |
|---|---|
| ↑ / ↓, Enter | Move through the log and inspect a row. Press Esc to return. |
| / | Filter by driver, team, event, source or audio state. Try `HAM` or `lap 44`. Enter keeps the filter. Esc clears it. |
| d, then y | Download one indexed MP3 you have permission to use, in an online session. |
| p | Play or stop local audio. Bounded segments require `ffplay`. |
| Space, u | Mark a row or clear all marks. Marks survive filtering within a session. |
| e | Write a new JSON file with marked rows or, if none are marked, all visible rows. Review notes and links before sharing. The export omits audio, local bindings and recording URLs. |
| a | Append marked timed clips or the current clip to a project. Marks stay in place. |
| t | Search local speech, review captions, preview a match and add it to the project. |
| c | Open the running order. Move a pick with u/d, remove it with x, open a project with o or save a new copy with s. |
| b, o, ?, q | Return to the library, open a local file, show help or quit. |

**Indexed** means a provider lists the recording. **Local** and **Segment** identify available local media. **Unbound** needs a matching recording. References and markers alone have no playable audio. Where a race has an empty index and a built-in recap, press **r** to inspect its references. UTC timestamps can describe publication or a race event. Check the timing label before using one as a speech cue.

## Find a radio exchange offline

Already have transcripts? Skip to `f1radio search`. The base package can [import SRT or WebVTT](review.md), search, correct and export captions.

To create new drafts from a local timeline and its audio, install FFmpeg separately. For both transcription and the terminal browser, use `python -m pip install "f1radio[tui,transcribe]"` in place of the first line below. Prepare the model once with the download command or [import a verified checkpoint from disk](models.md).

```sh
python -m pip install "f1radio[transcribe]"
f1radio models fetch base.en
f1radio transcribe race.json --offline
f1radio search "rain expected"
f1radio search "rain expected" --pick 1 --lead 0.5 --tail 1 -o rain.json
f1radio subtitles rain.json --clock project --format srt -o rain.srt
f1radio edit-list rain.json --format csv -o rain.csv
```

Only the explicit setup steps above use the network. Transcripts stay separate from audio caches and shared timelines. A model can mishear names, numbers and strategy calls. Use **t** in the [terminal browser](transcript-browser.md) to review matches, or use `f1radio transcript` at the prompt. Audio previews need matching local recordings and `ffplay` on your PATH.

See [offline transcription](https://github.com/4f4d/f1radio/blob/main/docs/transcription.md), [search and custom events](https://github.com/4f4d/f1radio/blob/main/docs/search.md), [corrections](https://github.com/4f4d/f1radio/blob/main/docs/review.md) and [subtitle clocks](https://github.com/4f4d/f1radio/blob/main/docs/subtitles.md). Try the [Python example](https://github.com/4f4d/f1radio/blob/main/examples/offline_transcripts.py) with fictional captions and no audio.

## Search by meaning and check a call

Try `save fuel` to find “lift and coast” in existing captions. The base package uses English racing terms, works offline and shows the exact quote. For less familiar wording, [add a verified local MiniLM encoder](https://github.com/4f4d/f1radio/blob/main/docs/embeddings.md). The model is optional.

```sh
f1radio search "save fuel" --semantic --limit 3
f1radio review --uncertain
f1radio conversations --topic pit
```

Press **t** in the terminal browser, then **F2** for ranked search, **F3** for uncertain drafts or **F4** for conversations. Use **v** to compare competing drafts and **p** to hear the selection. A car code identifies the channel. Verify the speaker, wording and timing before quoting a call.

- Try [a session roster and a second pass](https://github.com/4f4d/f1radio/blob/main/docs/vocabulary.md) to check names and pit instructions. Compare versions in the [review queue](https://github.com/4f4d/f1radio/blob/main/docs/quality.md). A roster can introduce words that were never spoken.
- [Find related calls](https://github.com/4f4d/f1radio/blob/main/docs/ranked.md) and [export a conversation](https://github.com/4f4d/f1radio/blob/main/docs/conversations.md) across cars as an ordered project, captions and an edit list.
- Try the [offline Python example](https://github.com/4f4d/f1radio/blob/main/examples/offline_analysis.py), [measure results against your own labels](https://github.com/4f4d/f1radio/blob/main/docs/benchmark.md) or read the [1.9 upgrade guide](https://github.com/4f4d/f1radio/blob/main/docs/migration.md).

## Build a replay or edit a shortlist

A replay can receive several clips at the same instant, including two from the same driver. Use a stable `clip_id` to track each recording. JSON Lines groups all the markers published together. Projects preserve your chosen order and repeated picks across sessions.

```sh
f1radio availability 2026 Canada
f1radio export 2026 Canada --source merged --basic -o canada.json
f1radio timeline canada.json --jsonl > canada.jsonl
f1radio project create --title "Final laps" --timeline canada.json --pick 3 --pick 1 -o cuts.json
f1radio project resolve cuts.json --json
f1radio schema radio_batch
```

These commands request metadata only. Resolution checks local media offline. A missing recording remains a marker. To check a small audio sample explicitly, see [availability](https://github.com/4f4d/f1radio/blob/main/docs/availability.md).

The [integration guide](https://github.com/4f4d/f1radio/blob/main/docs/integration.md) covers Python playback sources, versioned schemas and a fully offline example. See [frame queries and custom events](https://github.com/4f4d/f1radio/blob/main/docs/queries.md) for overlay timing and [creator projects](https://github.com/4f4d/f1radio/blob/main/docs/projects.md) for notes, tags, favourites and non-destructive trims.

## Sync a race with missing radio

```sh
f1radio cues 2026 Japan
f1radio cues 2026 Japan -o japan.json
f1radio sync japan.json --tracinginsights -o japan-replay.json
f1radio timeline japan-replay.json --elapsed 2048.921 --details
```

Try Australia, China, Japan or Miami in 2026. Ten reviewed links point into official Radio Rewind videos. Eight mark a flag or finish and two describe a lap or range. These videos are edited. An event timestamp cannot establish exactly when someone spoke. Open a segment explicitly with `f1radio cues 2026 Japan --open 2`.

The built-in list works offline. The optional [TracingInsights](https://github.com/TracingInsights/2026) timing lookup supports completed 2026 Grand Prix races independently of OpenF1. It caches race timing for later use with `--offline`. With a known first frame you can instead use `--origin` and supply your own UTC times entirely offline.

See the [synchronization guide](https://github.com/4f4d/f1radio/blob/main/docs/synchronization.md) for community sheets, recording calibration, driver laps, post-race messages and the Python replay clock.

## Play local radio without a provider

Check an existing Race Replay cache with `f1radio verify computed_data/radio_cache`. Use [import-cache](https://github.com/4f4d/f1radio/blob/main/docs/cache-import.md) to build a new timeline from validated MP3s. A saved index can repair timestamps offline. Only an explicit `--f1archive` lookup contacts the archive.

For one long MP3, mark each exchange separately. The example below assumes you already have a recording you can use and have measured the first exchange at 12.5–16 seconds in that file.

```sh
f1radio attach japan-replay.json --audio session.mp3 --segment 1=12.5:16 -o playable.json
f1radio verify playable.json
f1radio timeline playable.json --elapsed 2048.921 --details --play 1
f1radio share playable.json -o positions.json
```

Segment playback and transcript previews use the `ffplay` executable from FFmpeg. The [recording guide](https://github.com/4f4d/f1radio/blob/main/docs/local-recordings.md) covers calibration, edition checks and rebinding a shared sheet. No audio is included in the package or the shared JSON. The four built-in recap links remain references.

## Choose a radio source

```sh
f1radio info 2021 "Abu Dhabi" R --source f1archive
f1radio sources 2026 Canada
f1radio coverage 2026 --source merged --json
f1radio export 2026 Canada R --source merged -o canada.json
f1radio moments --file canada.json
```

| Source | What it reads | When to use it |
|---|---|---|
| `openf1` (default) | OpenF1 radio and optional race context | Existing scripts, exact numeric session keys and enriched highlights |
| `f1archive` | F1Archive's own calendar, drivers and radio index | Older sessions or working without OpenF1 |
| `merged` | Both radio indexes where available, with optional OpenF1 context | Find extra clips even when both providers have recordings |

The `sources` command compares indexes without fetching audio. It reports shared entries, listed mirrors and provider failures. Add `--json` for details, `--offline` to use the local cache, or `--force` to refresh. A mirror is another location for one file. The command cannot verify playback from a listing. For four 2026 races with empty indexes it also prints an official Radio Rewind link. These edited videos stay separate from the synchronized timeline.

The merged view matches sessions by meeting name, UTC date and session type, then compares original recording URLs within that session. Two different files can share a driver and UTC timestamp. Both survive. If providers disagree on the driver or time for the same URL, the OpenF1 record wins and the conflict appears in `sources --json`. A provider outage can produce a partial result. Missing counts are unknown, shown as `?` in tables or `null` in JSON. Access denials and throttling stop the lookup. Availability can change.

```python
import f1radio

archive = f1radio.load(2021, "Abu Dhabi", source="f1archive", verbose=False)
print(archive.archive_key, archive.session_key)  # archive slug and None
session = f1radio.load(2026, "Canada", source="merged", verbose=False)
print(session.source_report)
for clip in session.clips:
    print(clip.driver, clip.date, clip.sources, clip.archive_id)
```

Use a year and meeting name with F1Archive. Numeric `--session-key` values identify OpenF1 sessions and work with `openf1` or `merged`. The archive supplies UTC markers and driver names. Enriched session exports use OpenF1 for laps, positions and race events. You can also add driver laps to a local timeline with `sync --tracinginsights`. Use `--basic` for a merged export without that context. When a country hosts multiple events, use the full Grand Prix name. For an unnumbered single practice use `FP1`.

Both new source modes default to metadata only. To retrieve recordings you have permission to use, explicitly call `clip.download()`, set `audio=True` or use `f1radio download` with your chosen source. An indexed archive mirror is tried only when the original host reports the file missing (404 or 410). Imported files and offline loads never fetch media.

## Explore a session

```python
import f1radio

session = f1radio.load(2024, "Monza", "R", audio=False)
for clip in session.clips.filter(driver="VER"):
    print(clip.date, clip.lap, clip.context.position, clip.context.compound)

session.export_json("monza.json")
session.export_csv("monza.csv")
```

Select a circuit or meeting with `R`, `Q`, `S`, `SQ`, `SS`, `FP1`, `FP2` or `FP3`. Use a specific name such as Monza when a country hosts multiple races. Race and Sprint are distinct sessions.

- `audio=False` skips audio downloads. For compatibility, `load()` with the default OpenF1 source fetches available recordings unless you set `audio=False`. Only download audio you have permission to use. `clip.local_path` is `None` if audio is unavailable. Use `clip.play()` for local playback with the optional player.
- `enrich=False` requests only radio and driver information. Missing context fields are `None`. A lap is assigned only when its time interval is known. Last and best times refer to completed laps. Tyre age counts completed laps at the start of the selected lap.
- `spoiler_free=True` excludes future events from each clip's context. The complete session event log remains available separately. Default windows are ±10 seconds for race control and ±15 seconds for overtakes and pit stops.
- `offline=True` reads only cached data. Use the same selector after a successful load. Missing datasets raise `CacheError`. A failed request raises `APIError` or a partial-context warning. Missing radio is a valid empty result.

## Find available recordings

```python
print(f1radio.coverage(2026, offline=True))  # cached indexes only
session = f1radio.load_by_key(11291)  # 2026 Canadian GP, metadata by default
print(session.summary())
session.select(driver="VER", event="pit").export_json("pit.json", portable=True)
```

Online coverage uses the calendar and radio indexes. It distinguishes zero published clips from an unknown count. Authentication and quota errors stop the scan. An index alone has no driver or lap information. Load the session once online before requesting those details offline.

Use `clip.audio_available` to check the local file. With permission, call `clip.download()` on an online session for one recording. `Session.select()` accepts driver, lap, inclusive after/before times, and event text including `pit` and `overtake`. Event matches describe nearby events, not the words spoken. Portable exports omit local paths and retain source URLs.

## Command line

```bash
f1radio coverage 2026 --json
f1radio info 2024 Monza R
f1radio info --session-key 11291
f1radio export --session-key 11291 --driver VER -o radio.json
f1radio export 2024 Monza R --lap 12 --spoiler-free -o lap.csv
f1radio download 2024 Monza R
f1radio cache list
```

`info`, `coverage` and `export` skip audio downloads. Add `--offline` to use cached data. The CLI exports portable files. Use `--basic` for just radio and drivers. `download --force` refreshes existing data and validates replacement audio before saving. `f1radio cache clear` removes all owned sessions. In Python, pass the full year, race and session type to `clear_cache` to select one.

## Race highlights and multi-driver moments

```bash
f1radio highlights 2026 Canada --driver NOR --event pit_stop
f1radio highlights 2026 Canada --offline --event flag --event safety_car --spoiler-free
f1radio moments --session-key 11291 --offline
f1radio moments --file radio.json --window 15 --json
```

Both commands print text by default. Use `--json` for a JSON array without recording URLs or local paths. Neither command downloads or plays audio.

**Highlights** match each clip to events within 30 seconds on either side. In the Canadian GP example, a pit stop at `+3.609s` happened 3.609 seconds after the clip timestamp. Negative offsets indicate earlier events. Use `--spoiler-free` to exclude later events. These matches show timing alone. They cannot tell you what a driver said or why.

- Use `--driver` with a code or racing number and `--lap` to narrow the clips.
- Repeat `--event` to include multiple kinds. By default the command includes `pit_stop`, `overtake`, `flag`, `incident` and `safety_car` (including VSC). Request `race_control` for other notices.
- Pit stops match the driver who stopped. Overtakes match either participant. Race control matches use the category, flag, message and car numbers when present. Track-wide notices can match several drivers. Missing provider records can leave gaps.

**Moments** group clips from at least two drivers at the same UTC instant. A positive `--window` groups from the first unassigned clip through the end of that window. For clips at 0, 2 and 4 seconds, a two-second window groups the first two and leaves the last one separate. A driver filter keeps the entire group so you can see the other participants. This compares publication timestamps, which may differ from the time of speech.

Both commands accept an inclusive `--window` from 0 to 3600 seconds. Use `--offline` after loading the session. Moments need just radio and driver records, or a local timeline via `--file`. Highlights need the session's timestamped event records. The event text in exported timelines lacks those timestamps.

```python
import f1radio

session = f1radio.load_by_key(11291)
for hit in session.select(driver="NOR").highlights(events=["pit_stop", "overtake"], window=30):
    for event in hit.events:
        print(hit.driver, hit.lap, event.kind, event.offset_seconds, event.description)

for moment in session.moments(window=0):
    print(moment.date, moment.drivers)
```

Use `session.highlights(spoiler_free=True)` for past and simultaneous events. A session loaded with `spoiler_free=True` already applies this restriction. For local markers use `RadioTimeline.from_file("radio.json").moments(window=15)`.

## Local replay

A replay can use timestamps alone, including when a provider has no clips. Save this fictional example as `radio.json` and optionally put your own authorized recording beside it.

```json
{
  "year": 2026, "race": "Example Grand Prix", "session_type": "Race",
  "clips": [
    {"date": "2026-06-01T13:00:00Z", "driver": "ABC", "lap": 2, "note": "Restart"},
    {"date": "2026-06-01T13:00:15Z", "driver": "XYZ", "local_path": "my-clip.mp3"}
  ],
  "bookmarks": [
    {"driver": "ABC", "lap": 8, "note": "Pit stop, exact time unknown"}
  ]
}
```

```bash
f1radio timeline radio.json --at 2026-06-01T13:00:10Z
f1radio timeline radio.json --details
f1radio timeline radio.json --bookmarks
f1radio timeline radio.json --play 2  # requires my-clip.mp3 and the playback extra
```

To share community markers, include UTC dates with driver names and optional notes. Omit audio and private paths. Use a separate `bookmarks` array for entries with only a driver, positive lap number and note. Either array can appear on its own. Bookmarks remain in file order and never appear in timed playback, cutoffs or multi-driver groups. For a bookmark with your own relative MP3 path, use `timeline radio.json --bookmarks --play 1`. In Python, read `timeline.bookmarks`.

Use `--details` to see saved positions, tyres, gaps, laps and nearby events. Clip numbers start at 1 in chronological order. With `--at`, only visible rows can be played. Playback is explicit and local. The time cutoff filters clips, so export with `--spoiler-free` if each clip should exclude later events.

```python
from datetime import datetime, timezone
from f1radio import RadioTimeline

timeline = RadioTimeline.from_file("radio.json")
now = datetime(2026, 6, 1, 13, 0, 10, tzinfo=timezone.utc)
print(timeline.visible_at(now))  # ABC only
print(timeline.next_after(now))  # XYZ
```

Use a timezone-aware replay clock. Seeking backwards recalculates the visible list. Provider timestamps locate published clips and may differ from when the driver spoke. To bookmark a subset of events, use `RadioTimeline.from_session(session.select(event="pit"))` or export that selection as JSON.

Local files are limited to 8 MiB of JSON. The reader ignores remote URLs. It accepts relative MP3s under the file's directory and existing absolute paths in the matching session audio cache. Missing or invalid audio leaves a silent marker. Imported clips cannot fetch audio. No playback starts automatically. Keep exports containing local paths private.

## Storage and availability

The per-user cache separates numeric OpenF1 keys and F1Archive session slugs. The merged view is rebuilt from those independent indexes. Run the same selector online first to populate the data you need offline. Legacy caches inside the package are left untouched because old session labels may be incorrect. Use `f1radio.get_cache_dir()` to locate the new cache. Set a dedicated empty directory with `f1radio.set_cache_dir(path)`. Inactive sessions expire after 30 days. Empty results are rechecked after five minutes online.

OpenF1 publishes a selection of recordings and some sessions have no radio. The OpenF1 client waits until 30 minutes after the published end when available. F1Archive must mark a session archived and its start time must be in the past. Its season listing omits individual end times. This client does not access sponsor feeds or sign into protected timing archives. Metadata requests are limited in-process to 28 per minute per provider, with at most 2.5 per second for OpenF1 and one per second each for F1Archive and TracingInsights. Independent processes share the provider's quota. Use `f1radio.stats.summary()` to inspect request counts.

For empty results, missing cached datasets and silent markers, see [Troubleshooting historical radio](https://github.com/4f4d/f1radio/blob/main/docs/troubleshooting.md).

## Rights and contributions

This unofficial project is independent of Formula 1. The [Apache 2.0 license](../LICENSE) covers the code. The package contains no race recordings.

For a public walkthrough, run [the fictional demo](demo.md) and show your own terminal. For a bug report, include the command, sample input and expected output. Leave out recording URLs, personal paths and real transcripts.

Before sharing a real call, check the [media notice](../NOTICE) and the terms for that recording. [OpenF1](https://openf1.org/) describes personal, educational and non-commercial access. [F1Archive](https://f1archive.org/about) explains that public access does not grant redistribution rights. Credit alone does not give permission to include a recording in a new video. [Formula 1's guidelines](https://www.formula1.com/en/information/guidelines.4EOKE9RRqevL4niTK9kWyt) distinguish sharing an official link or permitted embed from copying audio or footage into your own edit.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for setup and tests.
