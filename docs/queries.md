# Follow a replay and match your own events

Use a local timeline JSON file or build a `RadioTimeline` from a loaded session.
These queries read timed markers. They never play or download audio. Lap-only
bookmarks stay in `timeline.bookmarks` until you supply an actual timestamp.

## Advance frame by frame

```python
from datetime import datetime, timedelta, timezone
from f1radio import RadioTimeline

timeline = RadioTimeline.from_file("picks.json")
previous = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
current = previous + timedelta(seconds=2.5)
visible = timeline.visible_at(previous)
for clip in timeline.between(previous, current):
    visible.append(clip)
    print(clip.clip_id, clip.driver, clip.timing_basis)
```

`between(previous, current)` includes every row strictly after the previous
frame and through the current frame, in timeline order. Ties keep their source
order, even for the same driver. Both times must have a UTC offset. Pass
`driver="HAM"` or `driver=44` to filter by code or number.

An unchanged frame or rewind returns an empty `ClipList`. A large forward
jump still returns every crossed row. On **any seek**, replace visible
history with `timeline.visible_at(current)` and reset the previous frame
instead of queuing old clips for playback. `next_after()` remains useful for
a next-marker button, since it intentionally skips the rest of a tied group.

With a [synchronized replay](synchronization.md), use
`timeline.between_elapsed(0, 2.5)` and `timeline.visible_at_elapsed(2.5)`.
These accept signed seconds from the first frame and stop at the replay end
when known. UTC queries can include later messages. `timeline.post_race()`
returns just those later markers.

## Send marker batches to another application

```sh
f1radio timeline picks.json --jsonl > markers.jsonl
f1radio timeline picks.json --jsonl --elapsed 2.5
f1radio timeline picks.json --jsonl | node examples/playhead.mjs
```

The [Node.js example](../examples/playhead.mjs) runs from a source checkout.
It requires a replay origin, keeps only race-phase markers, and demonstrates
how an overlay can append new rows or replace its list on a seek. It reads
the whole stream first. For a spoiler-sensitive client, filter the data
**before** sending it, using one of the following options.

| Scope | Included rows |
| --- | --- |
| No scope | Every timed row, including pre- and post-race |
| `--at 2026-01-01T12:00:02.5Z` | Through this absolute time, inclusive |
| `--elapsed 2.5` | Through this replay frame, capped at the replay end |
| `--post-race` | Strictly after a known replay end |

Each stdout line contains one UTC instant. Empty selections produce no lines.
Diagnostics, including the count of excluded bookmarks, go to stderr.
`--jsonl` cannot be combined with `--details`, `--play`, or `--bookmarks`.
Python callers can iterate `timeline.batches()` with the same optional scopes
using `at=current`, `elapsed=2.5`, or `post_race=True`.

| Field | Meaning |
| --- | --- |
| `schema_version`, `kind` | Integer `1` and string `radio_batch` |
| `utc` | ISO timestamp normalized to UTC at microsecond resolution |
| `elapsed_seconds`, `phase` | Present only with a replay origin. Phase is `pre`, `race` or `post`. Both boundary frames belong to the race. |
| `markers` | Every marker at this instant, in order |

Each marker contains `row` (one-based in the full timeline, even when
filtered), `clip_id`, `driver`, `driver_number` (zero when unknown), `lap`,
`position` and `timing`. Unknown laps and positions are JSON null. Keep
every row, since a source can occur more than once. The stream excludes notes,
paths, recording URLs and audio. Driver labels are user-supplied metadata.

## Match an editing log

Save an array like this as `events.json`. Each event needs a unique nonempty
string `id` and an ISO `utc` timestamp with a UTC offset. Optionally use a
positive integer `driver_number` to restrict that event to one driver.

```json
[
  {"id": "cut-1", "utc": "2026-01-01T12:00:02.500Z"},
  {"id": "pit-44", "utc": "2026-01-01T13:00:08+01:00", "driver_number": 44}
]
```

```sh
f1radio match picks.json events.json --before 5 --after 15 --json
f1radio match picks.json events.json --before 10 --after 0
```

The window includes both endpoints. Defaults are five seconds before and
fifteen after. Use `--after 0` to exclude future markers, or set both values
to zero to match only exact ties. Windows must be finite and nonnegative.
A marker can match several events. Results follow input event order and
then timeline order. Events with no candidates contribute no rows.

```python
import json
from pathlib import Path

events = json.loads(Path("events.json").read_text(encoding="utf-8"))
for hit in timeline.match_events(events, before=10, after=0):
    print(hit.event_id, hit.clip_id, hit.offset_seconds, hit.timing, hit.clip.lap)
```

Python also accepts aware `datetime` values for `utc`. The JSON result has
`schema_version` 1, `kind` set to `event_matches`, and a `matches` array.
Each hit adds `event_id`, normalized `event_utc`, and `offset_seconds` to
the marker fields. The offset is marker time minus event time. A negative
value means the marker came first. The original timing basis is preserved.
A nearby publication timestamp alone cannot establish when the driver spoke
or whether the radio concerned that event.
