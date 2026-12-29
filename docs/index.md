# Maintain the local search index

[Ranked search](ranked.md) and `similar` update their SQLite index on demand. You can prepare it ahead of a session or check whether a review has changed it. [Literal search](search.md) works independently.

```sh
f1radio index status --library drafts --offline
f1radio index update --library drafts --offline --json
f1radio index rebuild --library drafts --offline
```

- `status` compares the selected index with the active transcripts and settings. It does not create an index, write changes or encode text.
- `update` adds new transcripts, refreshes changed ones and removes entries no longer active.
- `rebuild` recomputes every active transcript in the selected index. Changes commit together. An encoding error leaves previously committed rows intact.

These commands always work offline. Omit `--library` to use `F1RADIO_LIBRARY` or the default library. For the optional hybrid index, pass the same prepared local MiniLM directory to both commands.

```sh
f1radio index update --library drafts --model-dir models/minilm --offline
f1radio search "save fuel" --semantic --library drafts --model-dir models/minilm
```

A missing or incorrect model produces an error. Omit `--model-dir` to use the built-in racing rules. Python applications can call the same maintenance operation.

```python
from f1radio import TranscriptStore, sync_index

store = TranscriptStore("drafts")
report = sync_index(store)
print(report["updated"], report["windows"])
```

Use `sync_index(store, embedder=encoder, rebuild=True)` to regenerate the optional vectors. A custom encoder receives transcript text. Choose a trusted local implementation and change its `key` whenever its output changes.

## What the index contains

Each active transcript contributes its individual captions and overlapping groups of two or three consecutive captions. A group stops at a gap over two seconds or a span over 15 seconds. A long single caption stays intact. Groups never cross transcript boundaries. A silent interval contributes zero windows.

Quotes preserve the source text, with one space between captions. Bounds are measured from the start of the transcribed interval. A window retains the transcript ID, which links to the source clip, recording fingerprint, absolute media interval and timing basis. A digest of the complete record detects corrections and marker changes even when the transcript ID and file timestamp stay the same. Changed aliases or window settings invalidate the selected index. Aliases apply to embedding input while the displayed quote stays verbatim.

The library can contain two **private, derived files**.

- `.f1radio-rules.sqlite3` stores the built-in mode's windows.
- `.f1radio-hybrid.sqlite3` also stores normalized float32 vectors. Changing the model key or vector dimension replaces the previous model's entries on the next update.

Each file refreshes independently, so an unused index may still contain earlier quotes. Keep both files private. They are separate from audio and transcript JSON and are excluded from normal exports. To recover from an unreadable or unrecognized index, close clients, move the affected file aside and rebuild it. Leave the library's transcript, alias and history files in place.

## Read a report

`--json` and `sync_index` return a version 2 `index_status` object. Run `f1radio schema index_status` for the full contract. The state is `missing`, `stale` or `current` for the selected backend. `transcripts` counts active source records. `windows` and `bytes` describe the stored index, so a stale index may reflect an older library. `updated` and `removed` count transcript entries changed by this operation. The rules backend reports dimension zero.
