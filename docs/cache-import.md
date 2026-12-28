# Import a Race Replay radio cache

Use MP3s you have permission to play. These commands leave the files and the old index in place. Only `--f1archive` contacts a provider, and it requests metadata only. No command here downloads audio.

## Check what you have

```sh
cache="computed_data/radio_cache"
session="$cache/2021/Bahrain_Grand_Prix/Race"

f1radio verify "$cache"
f1radio import-cache "$session" --json
```

A cache root gives a report by session, including folders with a `clips/` directory and no index. You can also pass the path to a single `radio_index.json`. The importer expects MP3s in `clips/` beside the index. It ignores old absolute `audio_path` values, download flags and remote links.

Use `--json` for a reproducible list of issues by relative path and filename or row number. Each session has `counts` and `issues`, followed by combined `totals`. Counts can overlap. A valid MP3 may be unindexed or untimed. A clip with a negative legacy time may still be ready after matching an independent timestamp.

- `valid`, `corrupt`, `missing` and `unsafe` describe local files or path problems. Each clip MP3 must pass the package's complete-frame check, which has a 16 MiB limit. This cannot establish what the recording contains or guarantee decoder playback.
- `indexed` counts index rows. `unindexed` files stay out of the timeline. `negative_elapsed` flags suspect legacy values. The importer never derives UTC from `session_time_s`, even if it is positive.
- `ready` counts usable matches inside the chosen replay window. `pre` and `post` count earlier and later clips. Simultaneous clips remain separate.

## Repair timing and write a timeline

Without `-o`, import only reports what would be included. Choose one session and a new JSON filename beside its index to save relative paths. The importer refuses to overwrite existing files. If no clips qualify, the requested output is left absent and the command exits with status 1.

The following example uses a previously saved F1Archive radio response for Bahrain. Supply the actual first and last frame timestamps for your replay. Both endpoints are included. Omit both to keep all dated clips or give only `--origin` to leave the end open.

```sh
f1radio import-cache "$session" --metadata bahrain-radio.json \
  --origin 2021-03-28T15:07:09.980Z --end 2021-03-28T16:40:42.919Z \
  -o "$session/radio-replay.json"
f1radio verify "$session/radio-replay.json"
f1radio timeline "$session/radio-replay.json" --elapsed 137.146
```

Choose at most one timing option.

- `--metadata FILE` accepts the original JSON array from F1Archive's session radio endpoint or a contributor index as shown below.
- `--f1archive` explicitly requests the historical season and session radio indexes. The original URL supplies a filename and session identity. The command never follows that URL. Both saved and online archive matches require the same year, event, session, filename, driver number, driver code and byte count. Publication time may lag speech.
- `--utc-offset +03:00` enables a fallback for dated names such as `CODE_44_20210328_180000.mp3`. Use the offset of the filename clock on the event date, including daylight saving when applicable. Use `--utc-offset=-04:00` for negative offsets. Existing dated rows take precedence. The output labels this fallback `filename`.

Duplicate names, conflicting driver identities, timestamps outside the season and dates more than a day away from a dated filename are excluded. An unmatched metadata row never triggers a guess from the filename. An event or session mismatch rejects the supplied index.

## Contributor index

Place a JSON file and a `clips/` directory together. This is a fictional example. The file `clips/exchange.mp3` must exist for the row to qualify.

```json
{
  "year": 2021,
  "race": "Bahrain Grand Prix",
  "session_type": "Race",
  "clips": [
    {
      "filename": "exchange.mp3",
      "driver_number": 44,
      "driver": "HAM",
      "date": "2021-03-28T18:10:11+03:00",
      "timing": "published"
    }
  ]
}
```

```sh
f1radio import-cache contributor.json -o replay.json
f1radio verify replay.json --json
```

Use a plain MP3 filename or `"local_path": "clips/exchange.mp3"`. Do not use parent paths or symlinks. A contributor may also use `event_name`, `driver_code` and `utc` in place of `race`, `driver` and `date`. Timestamps require an explicit UTC offset or `Z`. Add `bytes` to require an exact file size. Use `audio` only for a confirmed audio start, `event` for an event time, or omit `timing` for a generic marker. The importer records only the fields needed for playback and timing. It rejects recording bindings and segment boundaries in both indexes and metadata. Use `f1radio attach` for excerpts from a longer recording.

## Verification results

`verify` reads a cache or an existing timeline offline. It exits with status 1 for invalid input, an unsafe, missing or damaged claimed file, an ambiguous index match, or a recording edition mismatch. Unindexed files and unavailable timing are reported as warnings. Silent markers and lap bookmarks without a local file are allowed. A shared segment sheet without a private recording path reports `unbound_segments` and can pass verification. A declared recording must match its saved fingerprint and duration.
