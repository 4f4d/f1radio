# Review transcripts offline

Use the base installation to review a local draft or bring your own captions.
No model, media download or speech service is needed. These commands work in
the local transcript library. Set `F1RADIO_LIBRARY` or pass `--library DIR`
after any action to select a different library.

## Check the wording

Run `f1radio transcript list` and copy the full transcript ID into `ID` below.
A unique clip ID also works for viewing, editing, restoring and exporting.
The default list shows one active version per clip, recording edition and
interval. Reviewed text takes priority, followed by the most recently saved
primary draft. A second decoding pass stays available as an alternative.
Generated second passes use the `pass=second ` settings prefix. A custom
engine's `beam_size=5` setting alone has no effect on version priority.
Refreshing a cached transcript updates marker context across versions of
the same clip, fingerprint and interval without changing review priority.
See [Compare radio drafts](quality.md) for the review queue and aliases.
Use `f1radio transcript list --all-versions` to find superseded drafts and
select the exact transcript ID when several versions share a clip.

```sh
ID='paste-the-transcript-id-here'
f1radio transcript show "$ID"
f1radio transcript suggest "$ID"
f1radio transcript edit "$ID" --cue 1 --text 'Box for intermediates'
f1radio transcript show "$ID" --draft
```

Cue numbers start at 1. Times are seconds from the beginning of the
transcribed interval. For a source interval of 31–35 seconds, a cue at 0.4
starts 31.4 seconds into the original recording. The driver identifies the
radio channel. Either side can be speaking.

`suggest` looks for a small set of English spellings and phrases such as
“tires” and “D R S”. It also suggests “stop” for “cancel the stock” when the
same or an adjacent cue includes “stay out”. Listen before accepting a
suggestion. An edit retains the cue's
times, keeps other corrections and marks the transcript as reviewed. Use
printable text with no blank lines. The original draft stays available.

## Exchange captions with an editor

```sh
f1radio transcript export "$ID" -o current.srt
f1radio transcript export "$ID" --draft -o original.vtt
# Edit a copy of current.srt in your subtitle editor.
f1radio transcript import corrected.srt --id "$ID"
```

An import with `--id` **replaces the entire revision**, including cue
timings. It requires an exact transcript ID. Plain SRT and WebVTT carry no
recording fingerprint, so check the selected recording and interval yourself.
Use UTF-8, clip-relative times, cues in start order and plain text without
styling. Each cue must fit inside the transcribed interval. Exports round
times to milliseconds and require new filenames. On import, a cue ending
up to half a millisecond late is shortened to the exact interval end.

## Recover an earlier review

```sh
f1radio transcript history "$ID"
f1radio transcript restore "$ID" --history 1
f1radio transcript restore "$ID"
```

Each changed review, accepted version, correction import or restore saves
the previous state in the library's `history/` directory. History starts
when you first change a review in 2.0. The most recent previous state is
row 1 and the current state is excluded. List the rows again after saving.
Restoring a row recovers its review and timings while retaining the current
marker context. Omit `--history` to return to the original draft.
The Python equivalents are `store.history(identifier)`,
`store.restore(identifier, history=1)` and `store.restore(identifier)`.

Transcript writers take a short operating-system lock while updating the
library. If another writer is busy, reload the transcript after it finishes
and retry. The empty `.transcripts.lock` file can remain between commands.
The operating system releases the lock when the writer exits. Leave this
file in place.

## Start with handwritten subtitles

```sh
f1radio timeline race.json
f1radio transcript import notes.vtt --timeline race.json --pick 3 --language en
```

Choose a numbered clip from a trusted timeline with matching local audio.
The import fingerprints the recording and uses its duration or the row's
bounded segment. Subtitle zero is the start of that selection. A missing,
unbound or changed recording cannot supply a verified segment. The result
is a manual draft, with English as the default language. To correct an
existing record, use `--id` instead of importing another draft over it.

## Back up or transfer one transcript

```sh
f1radio transcript export "$ID" -o backup.json
f1radio transcript import backup.json --library ./copy
f1radio transcript import backup.json --timeline race.json --pick 3 --library ./verified
```

JSON includes the draft, the current revision if present, the recording fingerprint, source
interval, timing basis and model details. It omits audio and local file
bindings. Review free text before sharing and follow the [media notice](../NOTICE).

A standalone JSON import validates the record and its ID without opening any
audio. It cannot establish who created the file or verify the recording bytes.
Supply the trusted timeline and pick to compare source metadata and the audio
fingerprint. This check is required if the library already has a different
recording edition for that clip. New imports refuse to overwrite an existing
transcript. To apply another reviewer's current cues, use
`f1radio transcript import reviewed.json --id "$ID"`. The provenance and
original draft must match exactly.

History and personal aliases remain in the local library. To back them up,
copy the library while no command is writing to it. Import the original
file directly, as symbolic links are rejected. Input files are limited to 8 MiB.
Use `--json` on any action for scripts.
`list` prints an array of transcripts and `suggest` prints an array of
suggestions. `history` prints a version 2 `review_history` object with earlier
version 1 transcripts. Other actions print one complete transcript, including both
versions when reviewed. The `show --draft` switch changes the terminal view.

## Check a word at a known position

Run `f1radio transcript show "$ID" --at 1.25` to see active captions
1.25 seconds into the transcribed interval. Brackets identify the active
word if its alignment passed the timing and text checks. During a gap
there may be no active word or caption. Editing a cue discards its original
word marks in the revision. The original draft retains its own alignment.
Use `--draft` to inspect it. SRT and WebVTT carry segment times.
