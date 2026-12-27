# Synchronizing a race replay

Start with a local timeline. You can use a radio export, a community sheet converted by `cues`, or your own time-coded recordings. Nothing plays during import. All commands here work with the base install.

## Hear an exchange from a race with an empty radio index

```sh
f1radio cues 2026 Japan
f1radio cues 2026 Japan --at 2026-03-29T05:48:11Z
f1radio cues 2026 Japan -o japan.json
f1radio timeline japan.json --bookmarks
```

The list contains public references to F1’s edited Radio Rewind videos. The cutoff includes the lap 22 safety car and excludes both the lap 27 call and an untimed lap 20 discussion. Use `--open 1` with that same cutoff to open its first visible reference in your browser. Only this explicit action launches a browser. Playback availability depends on the video host. A video can include later spoilers.

| Race | Example video position | Race reference |
|---|---|---|
| Australia | [08:22](https://www.youtube.com/watch?v=gYbhMrqpawI&t=502s) | Hamilton on strategy during the first VSC, laps 12–14 |
| China | [04:14](https://www.youtube.com/watch?v=FPPeChcgytU&t=254s) | Safety car due in, lap 13 |
| Japan | [09:24](https://www.youtube.com/watch?v=12zxTQJXfGw&t=564s) | Safety car deployed, lap 22 |
| Miami | [18:17](https://www.youtube.com/watch?v=rXbpZSTBefI&t=1097s) | Antonelli’s reaction after his finish |

Inevitably the edit changes the spacing. The two Japanese safety-car calls are 101 seconds apart in the video and their race-control events are 715 seconds apart. Match each segment separately. `TRACK` identifies a race-control reference. No speaker is inferred.

## Align to race time without OpenF1

```sh
f1radio timing 2026 Japan --events
f1radio sync japan.json --tracinginsights --offline -o japan-replay.json
f1radio timeline japan-replay.json --elapsed 2048.920
f1radio timeline japan-replay.json --elapsed 2048.921 --details
f1radio timeline japan-replay.json --post-race
```

The first command caches three public files from [TracingInsights](https://github.com/TracingInsights/2026/blob/main/DATA_REFERENCE.md) for a completed 2026 Grand Prix. Use the full event name for ambiguous locations. `timing --force` refreshes the cache. `--offline` fails if timing is absent. The loader checks the calendar, session key, session type, clock and lap intervals. It does not fetch recordings. Use `timing 2026 Japan --json` to inspect the UTC origin, circuit offset and per-driver finish times.

The reference origin is the session start on the telemetry clock. The default end is the last confirmed finish crossing. For Japan, elapsed zero is 05:14:02.079 UTC. The safety car appears at 05:48:11 UTC, exactly 2048.921 seconds later. When the viewer has different bounds, pass its own first and last frame times with `--origin` and `--end`. Use the actual first telemetry timestamp, including any delays. A known calendar key for a different session is rejected.

Driver laps come from individual start and end times. Missing intervals stay unknown unless the original clip supplied a lap. When the timing source disagrees, the export retains the original as `reported_lap`. Finish times describe recorded crossings. Official results can differ, as with car 55 at Silverstone in 2026.

## Build a community sheet

```sh
f1radio cues 2026 Australia --json > community.json
f1radio cues --file community.json
f1radio cues --file community.json -o replay.json
```

The editable JSON format holds one session. This example preserves a lap window.

```json
{
  "year": 2026, "race": "Australian Grand Prix", "session_type": "Race", "session_key": 11234,
  "cues": [
    {
      "driver": "HAM", "lap": 12, "lap_end": 14,
      "note": "Hamilton questions the pit decision",
      "video_id": "gYbhMrqpawI", "video_seconds": 502,
      "evidence": "F1 race report, first VSC"
    }
  ]
}
```

Use an 11-character YouTube ID and a whole-second offset. The tool builds the link itself. Keep the sheet for editing. `-o` produces a separate 1.4-compatible timeline. The start of a lap range goes in the bookmark's lap field and the range stays in the note.

| Timing label | Meaning |
|---|---|
| `lap` | Only a lap or range is known. These stay in bookmarks. |
| `event` | `event_utc` marks a race event such as a flag or finish. Speech may come later. |
| `audio` | The contributor supplied `audio_utc` with `evidence`. This time takes precedence, and the event is retained. The tool cannot authenticate the claim. |
| `published` | A provider timestamp marks publication of a recording. |
| `filename` | A dated circuit-local filename supplied the time. |
| `calibrated` | An uncut recording was aligned using independent time references. |
| `marker` | A local timestamp has no more specific basis. |

## Align a local recording

For an uncut recording you have permission to use, identify at least three events in chronological order. Save the positions of the exchanges you want as `recording_seconds`. These values are seconds into the same recording. Optionally attach an already prepared relative MP3 for each exchange.

```json
{
  "year": 2026, "race": "Example Grand Prix", "session_type": "Race",
  "clips": [
    {"driver": "ABC", "recording_seconds": 30},
    {"driver": "DEF", "recording_seconds": 95}
  ]
}
```

Save that as `local.json`. In this example, the first frame is at 13:00:00 UTC and the last frame is 90 seconds later.

```sh
f1radio sync local.json --origin 2026-06-01T13:00:00Z --end 2026-06-01T13:01:30Z \
  --anchor 0=2026-06-01T13:00:00Z --anchor 50=2026-06-01T13:00:50Z \
  --anchor 100=2026-06-01T13:01:40Z -o aligned.json
f1radio timeline aligned.json --elapsed 90
f1radio timeline aligned.json --post-race
```

The first and last anchors set the rate. Each interior anchor checks it independently. Positions must lie inside the anchor span. The default maximum error is one second, adjustable with `--tolerance`. A rate outside 0.99–1.01 is rejected. An edit between observations can still escape detection. Use one set per continuous recording. Calibration creates markers only. It does not cut audio or seek within a long recording.

For a dated MP3, replace `recording_seconds` with `"filename": "ABC_7_20260601_090030.mp3"` and replace the anchors with `--utc-offset=-04:00`. An undated row with a local recording can also use its dated `local_path` basename. Date rollover is preserved. If a provider date and a dated filename are both available, the provider date stays authoritative. Inspect `filename_utc` and `date_minus_filename_seconds` in the output.

Output is portable by default. To preserve valid relative MP3 paths, use `--keep-audio` and write a new file beside the original. Check notes before sharing. Read the [media notice](../NOTICE).

## Python and viewer integration

```python
from f1radio import RadioTimeline, ReplayClock, load_timing

timing = load_timing(2026, "Japan", offline=True)
clock = ReplayClock(timing.origin, timing.end)
timeline = RadioTimeline.from_file("japan-replay.json")
print(timing.lap_at("RUS", clock.at(1850)))
print(timeline.visible_at_elapsed(2048.921))
print(timeline.post_race())
```

Use `clock.frame_times(1 / 25)` to iterate elapsed seconds at 25 Hz and include the final instant once. For existing frames, construct the clock from the viewer’s actual bounds and call `timeline.visible_at(clock.at(frame["t"]))`. A seek backwards recomputes visibility. The elapsed-time lookup clamps overshoot at the replay end. Use `post_race()` to inspect later entries separately. An unfiltered `timeline` command lists all entries, including spoilers.

The Race Replay branch with `F1RADIO_FILE` can read these exports. It controls its own frame generation and display. Use the terminal for links and the post-race list.
