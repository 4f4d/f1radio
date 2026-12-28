# Play several exchanges from one recording

Use a local MP3 that you have permission to play. The base package can check the file, attach it to markers and write a shareable JSON file offline. No account or audio download is involved.

## Mark an edited recording

Save this fictional timeline as `events.json` beside `session.mp3`. The dates say when the exchange should appear in the replay. The first marker has a confirmed transmission time. The second has only the time of a race event.

```json
{
  "year": 2026,
  "race": "Example Grand Prix",
  "session_type": "Race",
  "replay_origin": "2026-06-01T13:00:00Z",
  "clips": [
    {"driver": "ABC", "date": "2026-06-01T13:02:00Z", "timing": "audio"},
    {"driver": "DEF", "date": "2026-06-01T13:07:00Z", "timing": "event"}
  ]
}
```

List the markers without a cutoff to see their full 1-based numbers in chronological order. Equal timestamps retain file order. Each `--segment N=START:END` supplies an independent pair of positions in seconds in your file. In this example the first exchange runs from 12.5 to 16 seconds and the second from 54 to 61 seconds. Substitute your own measured positions.

```sh
f1radio timeline events.json --details
f1radio attach events.json --audio session.mp3 --segment 1=12.5:16 --segment 2=54:61 -o playable.json
f1radio verify playable.json
f1radio timeline playable.json --elapsed 120 --details --play 1
```

The last command uses the free `ffplay` program from FFmpeg if installed on PATH. Individual short MP3s use the optional `f1radio[playback]` extra. The Python equivalent is `RadioTimeline.from_file("playable.json").clips[0].play()`. Playback starts only on request. MP3 timing can vary by a few frames. A missing player or an invalid range never triggers playback of the full recording.

- Supply one local MP3 up to 1 GiB per timeline. The output must be beside the MP3 or in a parent directory. Without `-o` the example creates `events-attached.json` next to the MP3. Other individual clips can have separate MP3s. Keep them under the same timeline directory.
- Select a whole MP3 or a segment for any one marker. Never assign the long recording itself as a marker's `local_path`. Never infer a recording's start or end from the next edited exchange.
- A clip's `segment` holds `start_seconds` and `end_seconds`. The separate `recording` object holds the private relative path, SHA-256 and frame-derived duration. Loading checks the whole recording once. A missing or changed edition leaves the segment silent. A later file replacement requires reopening the timeline.
- `clip.reference` retains validated public cue metadata, including the citation and timing basis. A video offset describes an edit. Only use it as an audio position after verifying your own recording. A marker tagged `event` remains an event. Lap-only bookmarks never become timed clips.

## Share positions without sharing audio

```sh
f1radio share playable.json -o positions.json
f1radio verify positions.json --json
f1radio attach positions.json --audio my-copy.mp3 -o local.json
```

The first command writes a new local file. It never uploads anything. It omits media paths and download URLs, retaining typed markers, notes, race context, public references, segment ranges and the file fingerprint. Review free text for private details. Share only metadata you have permission to share. Verification labels intentionally unbound segments separately. A recipient with a byte-identical copy can bind it even if it has a different name. A different edit, re-encode or tag change needs a fresh check against the original markers. Older timeline readers can still show the markers without starting the long recording.

## Calibrate an uncut recording

Follow the [three-anchor example](synchronization.md#align-a-local-recording). For each exchange supply `recording_seconds` and `recording_end_seconds` from the uncut MP3. For example, use this row in `local.json`.

```json
{"driver":"ABC","recording_seconds":30.5,"recording_end_seconds":34.75}
```

```sh
f1radio sync local.json --origin 2026-06-01T13:00:00Z \
  --anchor 0=2026-06-01T13:00:00Z --anchor 50=2026-06-01T13:00:50Z \
  --anchor 100=2026-06-01T13:01:40Z -o aligned.json
f1radio attach aligned.json --audio session.mp3 -o playable-uncut.json
```

The clock maps the start to UTC. Playback uses the original positions. The default `sync` export strips paths and keeps segment ranges. Use `--keep-audio` with a new output beside the input to retain validated bindings. Only a viewer with segment support can play these ranges. A viewer should use `clip.recording_path` together with both bounds and skip the entry if the path is absent.
