# Transcribe local radio

Start with a local timeline and recordings you can use. A [project](projects.md)
can select just the clips or trims you need. A video link, event reference,
missing MP3 or unbound segment alone cannot produce speech. No account,
remote transcription service, background job or server is involved.

## One session

Install FFmpeg and `python -m pip install 'f1radio[transcribe]'` on a
machine with compatible PyTorch wheels. Prepare a [verified model](models.md)
once. Use `models import` to copy a checkpoint from disk. An explicit
`f1radio models fetch base.en` can download it when you have a connection.
The following steps work offline.

```sh
f1radio models doctor
f1radio transcribe race.json --model base.en --offline --library drafts
f1radio search "rain expected" --library drafts --json
f1radio tui --file race.json --library drafts
```

The [browser](transcript-browser.md) needs the optional `tui` extra.
Press **t** to find speech, **p** to listen and **e** to review the wording.
Or [review](review.md) and [search](search.md) entirely from the CLI.
The base package can import timed captions, edit text, search and export
without Whisper, PyTorch or a model file.

## Compare local drafts

The default remains a single decode. To keep the original and try a
[short driver roster](vocabulary.md), run the following commands.

```sh
f1radio transcribe race.json --context auto --second-pass uncertain --library drafts
f1radio review --uncertain --library drafts
f1radio transcript list --all-versions --library drafts
```

If the session has only car codes, supply `--context auto --roster drivers.csv`.
Without usable names, the first draft stands. The optional beam pass uses
the same media bounds and prompt as the selected decode. It costs extra CPU
time and adds an alternative for review. Even agreement across all passes
can miss a cancellation or introduce a name that was never spoken.

## Selected clips and restarts

```sh
f1radio transcribe cuts.json --timeline race.json --no-cache --library drafts --json
f1radio transcribe race.json --library drafts --jsonl > drafts.jsonl
f1radio transcript list --all-versions --library drafts
```

- The recognizer receives mono 16 kHz PCM from the selected interval.
  A trim inside a bounded recording must stay inside the original segment.
  `--timeline FILE` can be repeated for projects spanning multiple sessions.
  `--no-cache` excludes cached session media and roster metadata. It still
  permits reuse of completed transcripts. Recognition always runs offline.
- Results use input order, starting at 1. A timeline uses timed rows in UTC
  order and excludes lap-only bookmarks. `created` means a new draft,
  `cached` means an existing transcript, and `reused` means another marker
  already covered those exact bytes, bounds and settings. Only the original
  draft can be reused across markers.
- `missing`, `mismatched`, `ambiguous` and `failed` are incomplete rows.
  The command tries remaining clips, reports errors to stderr and exits
  nonzero for an incomplete or empty batch. Run it again after resolving the
  problem. Completed records survive interruptions. `--json` includes every
  result. `--jsonl` streams a transcript per successful row, including repeats.
- Default model `base.en` runs on CPU. Choose `tiny.en` for a lighter
  English model or `--model base --language fr` for French. A short
  `--prompt 'intermediates, undercut'` can bias the wording. Check it against
  the audio. The transcript records the prompt digest, and your shell may
  retain the command. No recording is copied into the library.

## What is stored

Set `F1RADIO_LIBRARY` or pass `--library DIR`. The default is
`~/.local/share/f1radio/transcripts`. Choose a private directory on a local
filesystem with hard-link support. Each version gets an individual UTF-8
JSON file. The library is separate from session cache cleanup. It contains
speech, car and session details, source timing, the recording fingerprint,
model provenance and any review. Keep backups and avoid a cloud-synced
directory if you want the data to stay on this machine.

Recognition reuse requires the same SHA-256, absolute source interval,
backend and model version, language and decoding settings. A transcript
ID also includes the marker ID. New audio or a different model leaves
previous versions available. A rerun can refresh a marker's context while
retaining the original wording and revision. Search uses the reviewed
version first, then the latest primary draft for each marker, edition
and interval. Beam alternatives stay available for comparison. For a cut,
export prefers reviewed coverage and then the
tightest covering interval. If competing editions cannot be distinguished,
supply the matching local recording or use an isolated library.

The model can invent or mishear words, especially names and numbers.
Exact digital silence produces no cues. Review flags include
`suspicious_repeat`, `invalid_segment_timing`, `cue_clipped`,
`invalid_word_timing` and `no_speech`. A flag is a prompt to listen.
An unflagged draft can still be wrong. A car code identifies a channel,
which can also carry the engineer's voice.

## Timing recovery and confidence

When Whisper returns a broken word interval, f1radio checks the local waveform for a pause of at least 200 ms. It can retry the words following that pause or decode a complete caption with a shorter silent lead-in. The same local model runs at most two extra decodes per recording interval. A replacement must reproduce the wording exactly, in order, within the original caption bounds. The replay marker and caption times stay fixed.

- `word_timing_recovered` records a successful retry. Word times are still estimates.
- `invalid_word_timing` means some word marks could not be trusted. The affected caption retains its text and times. Both flags can occur when one caption was recovered and another still needs review.
- `low_word_confidence` marks timed draft words with a model score below 0.5, including runs without a roster. The CLI shows up to five examples per row with interval-relative times. `f1radio.uncertain_words(record)` returns all flagged draft words. The `low_word_indices=` flag stores their zero-based positions among timed draft words in caption order. Reviewed text can differ.

The summary counts input rows, including cached drafts. A low score is a cue to listen. High scores do not guarantee correctness. For a second look, run `f1radio review --uncertain --library drafts`.

The new `timing_recovery=silence_crop_v1` setting gives Whisper drafts a distinct cache key. Rerunning `transcribe` on older libraries can take time and disk space on the first pass. Prior drafts and human reviews remain available. The new draft does not displace a human review.

## Python integration

```python
import f1radio as radio

store = radio.TranscriptStore("drafts")
for result in radio.iter_transcribe("race.json", store=store, model="base.en"):
    print(result.row, result.status)
    if result.transcript:
        print(result.transcript.transcript_id)

for hit in radio.search_transcripts("rain expected", store=store):
    print(hit.marker_utc, hit.transcript.entry.timing_basis, hit.text)
    cut = hit.pick(lead=0.5, tail=1)
```

`transcribe()` collects the same results in a list. Pass a `RadioTimeline`,
`Project` or JSON path. For a custom local recognizer, pass an `engine`
with string attributes `model`, `language`, `backend` and `settings`.
Its `recognize(source)` must honor the supplied `PlaybackSource` bounds
and return a sequence of `Caption` objects and a sequence of review flags.
Include every decoding input that affects reuse in the settings identifier.
To opt into extra passes, implement `variant(*, prompt, beam_size)` returning
a separate engine with those settings. The beam size is `None` for the
roster draft and `5` for a beam alternative. Supply an unprompted base engine
for automatic context. For a manual hint, expose the same `prompt` string
on the engine so the additional decode can reuse it.

Use `Transcript.from_dict()` to read the versioned JSON. Transcript start
and end are media seconds. Caption and word times are relative to that
interval. `cue.word_at(seconds)` returns a validated timed word or
`None`. Timings are estimates. A publication marker cannot establish
when the first word was spoken. See [subtitle clocks](subtitles.md),
[schemas](integration.md) and the [offline example](../examples/offline_transcripts.py).
