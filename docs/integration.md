# Use f1radio in another application

Start with a local file. These commands run offline with the base package.
The Japan sample contains event references and a lap bookmark. It works
without an audio device, sign-in or API key.

```sh
f1radio cues 2026 Japan -o japan.json
f1radio sync japan.json --origin 2026-03-29T05:14:02.079Z -o replay.json
f1radio timeline replay.json --jsonl > replay.jsonl
f1radio project create --title "Review" --timeline replay.json --pick 2 --pick 1 -o review.json
f1radio project resolve review.json --no-cache --json
```

Both picks will be `missing` until you supply matching media. To work with
your own audio, [attach authorized recordings](local-recordings.md) or
[import your Race Replay cache](cache-import.md). For historical provider
data, start with [an availability report](availability.md).

## Pick an interface

| Use case | Interface |
| --- | --- |
| Python replay | `RadioTimeline.between()` and `between_elapsed()` return every newly crossed marker in order. |
| Overlay or non-Python client | Read JSON Lines from `f1radio timeline FILE --jsonl`. See [the Node.js example](../examples/playhead.mjs). |
| Event log or telemetry | Supply your own UTC events to `f1radio match` or `timeline.match_events()`. |
| Editor or playlist | [Create a project](projects.md) with ordered picks, repeats, notes, tags and source trims. |
| Embedded player | Resolve a private playback source locally and let the host own its play, stop and seek controls. |

### How do I caption fuel-saving calls in race order?

Run [the Python example](../examples/search_to_captions.py) from the repository
root with the base package installed. Choose two new directories.

```sh
f1radio demo --output radio-demo
python examples/search_to_captions.py radio-demo/drafts fuel-cut
```

[Ranked search](ranked.md) puts AAA's “Save fuel” first. Sorting the two hits
by marker time puts BBB's “Lift and coast” first in the edit. In `fuel-cut/`,
`fuel.json` holds the picks, `fuel.srt` matches the demo captions and
`edits.json` maps each source trim to the project clock. AAA starts at 2.5 seconds.

### Host playback

```python
from f1radio import RadioTimeline

timeline = RadioTimeline.from_file("replay.json")
for clip in timeline.between_elapsed(2048.920, 2048.921):
    print(clip.driver, clip.timing_basis, clip.clip_id)
    source = clip.playback_source()
    if source is not None:
        print("Local media", source.start, source.end)
```

A `PlaybackSource` has an absolute local `path`, a `start` in seconds, and
an exclusive `end` in seconds. An end of `None` means a whole, standalone MP3.
Fetch the descriptor immediately before playing. Seek to the start and
stop at the end. If your player cannot enforce a bound, skip that segment.
Never substitute the entire recording. A missing or unusable source returns
`None`. These calls start no player and make no network requests.

Keep private paths inside the local player. The host decides whether to
queue, skip or mix simultaneous clips. A timestamp may mark publication
or an event. It does not necessarily tell you when speech started. See
[frame, seek and event semantics](queries.md).

### Identity and migration

Treat `clip_id` as opaque. Store it as a string. Filtering, sharing, syncing
and project edits preserve it. Several project rows can reference one ID.
Keep the entry order too. A driver and UTC pair can refer to several recordings.

- Provider IDs derive from the exact original recording URL used for
  merging. A shared listing keeps its ID across sources. A mirror change
  leaves it alone. A changed original URL can produce a new ID.
- Older unversioned files remain readable. For legacy markers without
  a URL or ID, the original session, row and its position distinguish ties.
  An available standalone file contributes its SHA-256. A missing file
  cannot silently resolve against a different file with the same name.
  Newly constructed anonymous Python clips receive a fresh ID.
- Save once with `f1radio share FILE -o portable.json` before editing or
  reordering a legacy file. Retain the original private timeline to resolve
  the media. Rebuilding a legacy file from scratch can change its IDs.
- IDs identify records. They grant no download access and do not verify
  user-supplied metadata. Use trusted local timelines for resolution.
  A saved recording fingerprint also checks the exact file edition.

## Schema version 1

```sh
f1radio schema --wire-version 1 > f1radio-v1.json
f1radio schema radio_batch > batch-schema.json
```

The bundled [JSON Schema](../f1radio/v1.schema.json) uses Draft 2020-12
and only local references. Python's `f1radio.json_schema(kind)` returns a
fresh dictionary. Use `json_schema(version=1)` for just version 1. Validate each JSON
Lines record separately. Always check `schema_version` and `kind` before
reading fields. Unknown timeline versions fail explicitly. Semantic checks
such as segment bounds and matching race identities also run in the reader.

| Kind | Producer |
| --- | --- |
| `timeline` | JSON session exports, `share`, `sync`, `attach`, `import-cache`, `cues -o`, terminal exports |
| `radio_batch` | Each line from `timeline --jsonl` |
| `event_matches` | `match --json` |
| `project` | Saved project files and `project inspect --json` |
| `project_resolution` | `project resolve --json` |
| `availability` | `availability --json` |
| `models` | `models list --json`, model checks and preparation reports |
| `transcription` | [`transcribe --json`](transcription.md) with each input row and its status |
| `transcript` | `transcribe --jsonl`, `transcript show --json` and explicit JSON exports |
| `search_hit` | Each [`search --jsonl`](search.md) match |
| `search_results` | `search --json` |
| `edit_list` | [`edit-list --format json`](subtitles.md) |

Existing provider reports, raw cue sheets, caches and CSV retain their
own formats. Session JSON exports may include recording URLs and Python
exports can include local paths. Use `share` for a portable timeline.
Review any text and video references before distributing a file. The
[media notice](../NOTICE) covers the distinction between code and recordings.

## Schema version 2

`f1radio schema --wire-version 2` prints the standalone [second schema](../f1radio/v2.schema.json).
`f1radio schema` and `json_schema()` return the union across versions.
Old projects and literal hits keep their wire version. See the
[upgrade guide](migration.md) and [offline example](../examples/offline_analysis.py).

| Kind | Producer |
| --- | --- |
| `ranked_hit`, `ranked_results` | [Semantic search and similar calls](ranked.md) with JSON Lines or JSON |
| `review_item`, `review_queue` | [Compare drafts](quality.md) and `review --json` |
| `review_history`, `aliases` | `transcript history ID --json` and `alias list --json` |
| `index_status` | [Index maintenance](index.md) with `--json` |
| `conversation`, `conversations`, `duplicates` | [Grouped calls](conversations.md) and duplicate reports |
| `benchmark` | [Local evaluation](benchmark.md) with `--json` |
