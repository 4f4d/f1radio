# f1radio

F1 team radio clips with full race context. Built on top of the [OpenF1](https://openf1.org) API.

Load any session from 2023 onwards, get every team radio clip automatically enriched with position, tyre data, gaps, events, and more — all cached locally so you only hit the API once.

## Install

```bash
pip install f1radio
```

Optional extras:

```bash
pip install f1radio[playback]     # audio playback support
pip install f1radio[transcribe]   # whisper transcription (planned)
```

## Quick Start

```python
import f1radio

session = f1radio.load(2024, "Monza", "R")

# filter by driver, lap, or time window
for clip in session.clips.filter(driver="VER"):
    print(f"Lap {clip.lap} | P{clip.context.position} | {clip.context.compound}")
    clip.play()  # requires [playback] extra

# export
session.export_json("monza_radio.json")
session.export_csv("monza_radio.csv")
```

Fuzzy matching on race names — `"Monza"`, `"Italian"`, `"Italy"` all work.

## Context Enrichment

Every clip is enriched with the race state at that exact moment:

- **Position** and gap to leader
- **Tyre** compound and age
- **Lap** number and lap time
- **Events** — flags, safety cars, VSC within ±30s
- **Overtakes** and **pit stops** nearby

```python
clip = session.clips[0]
ctx = clip.context

print(ctx.position)       # 1
print(ctx.gap_to_leader)  # "+0.000"
print(ctx.compound)       # "SOFT"
print(ctx.tyre_age)       # 12
print(ctx.events)         # ["YELLOW FLAG - Turn 4"]
```

## CLI

```bash
f1radio download 2024 Monza R    # download and cache a session
f1radio info 2024 Monza R        # show session metadata
f1radio cache list               # see what's cached
f1radio cache clear               # clear everything
```

## Caching

Everything is cached locally after first load — subsequent calls make zero API calls. Sessions untouched for 30+ days are automatically cleaned up.

```python
f1radio.cache_info()       # inspect cached sessions
f1radio.clear_cache()      # wipe the cache
```

## API Responsibility

This package is built to be a good citizen of the OpenF1 API:

- Rate limited to 2.5 req/sec (API limit is 3)
- Circuit breaker aborts after repeated 429s
- Conditional requests via ETag headers
- Request stats available via `f1radio.stats`

## Supported Sessions

| Code | Session |
| ---- | ------- |
| R | Race |
| Q | Qualifying |
| S | Sprint |
| SQ | Sprint Qualifying |
| FP1 | Free Practice 1 |
| FP2 | Free Practice 2 |
| FP3 | Free Practice 3 |

Data available from the **2023 season** onwards (OpenF1 limitation).

## Data Source

All data is sourced from [OpenF1](https://openf1.org), licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Audio files are hosted by Formula One Management.

**This package is for personal and non-commercial use.** See the [NOTICE](NOTICE) file for full details.

## License

Apache 2.0 — see [LICENSE](LICENSE).
