# f1radio

Explore selected F1 team radio clips alongside positions, tyres, gaps and race events. The Python library and command-line tool use [OpenF1's historical API](https://openf1.org/docs/#team-radio) from 2023 onwards. No FastF1, F1 TV login, API key or paid service is required for this historical client.

## Install

```bash
python -m pip install f1radio
python -m pip install 'f1radio[playback]'  # optional audio player
```

Python 3.9 or later. On macOS and Linux, quote extras in the shell. See [GitHub Releases](https://github.com/4f4d/f1radio/releases) for versioned wheels and source archives. To install a downloaded wheel, run `python -m pip install path/to/file.whl`.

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

- `audio=False` skips audio downloads. The original `load()` API defaults to fetching available recordings. Only download audio you have permission to use. `clip.local_path` is `None` if audio is unavailable. Use `clip.play()` for local playback with the optional player.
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

## Local replay

A replay can use timestamps alone, including when a provider has no clips. Save this fictional example as `radio.json` and optionally put your own authorized recording beside it.

```json
{
  "year": 2026, "race": "Example Grand Prix", "session_type": "Race",
  "clips": [
    {"date": "2026-06-01T13:00:00Z", "driver": "ABC", "lap": 2},
    {"date": "2026-06-01T13:00:15Z", "driver": "XYZ", "local_path": "my-clip.mp3"}
  ]
}
```

```bash
f1radio timeline radio.json --at 2026-06-01T13:00:10Z
f1radio timeline radio.json --details
f1radio timeline radio.json --play 2  # requires my-clip.mp3 and the playback extra
```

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

A new per-user cache keeps each OpenF1 session key separate. Legacy caches inside the package are left untouched because old session labels may be incorrect. Use `f1radio.get_cache_dir()` to locate the new cache. Set a dedicated empty directory with `f1radio.set_cache_dir(path)`. Inactive sessions expire after 30 days. Empty results are rechecked after five minutes online.

OpenF1 publishes a selection of recordings and some sessions have no radio. The free historical window begins 30 minutes after a session ends. This client does not access sponsor feeds or sign into protected timing archives. The in-process limit is 2.5 requests per second and 28 per minute. Independent processes share the provider's quota. Use `f1radio.stats.summary()` to inspect request counts.

For empty results, missing cached datasets and silent markers, see [Troubleshooting historical radio](https://github.com/4f4d/f1radio/blob/main/docs/troubleshooting.md).

## Rights and contributions

This is an unofficial fan project, unaffiliated with Formula 1. The [Apache 2.0 license](https://github.com/4f4d/f1radio/blob/main/LICENSE) covers this code. [OpenF1](https://openf1.org/) describes personal, educational and non-commercial access. Audio remains on the provider's servers and is subject to separate rights. No recordings are included. Review the [NOTICE](https://github.com/4f4d/f1radio/blob/main/NOTICE) and [Formula 1 guidelines](https://www.formula1.com/en/toolbar/guidelines.html) before using or sharing data.

See [CONTRIBUTING.md](https://github.com/4f4d/f1radio/blob/main/CONTRIBUTING.md) for setup and tests. Please use synthetic fixtures in contributions.
