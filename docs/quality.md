# Compare radio drafts

Check a disputed call before using it in a clip or subtitle. The queue
works with existing local transcripts, including manual imports. No speech
model or network connection is needed to review them. Use `--library DIR`
on each command or set `F1RADIO_LIBRARY` to select a library.

## Listen and choose

```sh
f1radio review --uncertain
f1radio review --uncertain --play 1 --timeline race.json
```

The first command lists unreviewed calls with competing wording, recognizer
flags or details worth checking. Disagreements come first, followed by
negations and other risks. The English rules flag instructions, some common
surnames and spelling variants, compounds, gaps, numbers, laps and plans.
A flag is a reason to listen. Two decodes can agree and still be wrong.
Omit `--uncertain` to include reviewed and unflagged calls.

Each row shows the car channel, marker and timing basis, focus in brackets,
and the full current text of each version. Only versions with the same
clip ID, recording fingerprint and media bounds appear together.
A publication marker may lag speech. The driver code identifies the
channel and neither identifies the speaker nor proves who was mentioned.

The focus covers the words between the common prefix and suffix of the
active text and the first differing version. Comparison ignores case,
ordinary punctuation and cue boundaries. Missing words use adjacent active
words. With no disagreement, the focus uses the first low-confidence
word in an unreviewed draft, then a risk phrase or the first cue. For silence, listen to the whole interval. Times are relative to the
transcript start. Playback uses word timings when available, otherwise
cue bounds, with up to 0.75 seconds of surrounding audio on each side.
Playback requires ffplay and matching local media. Omit `--timeline` to
resolve from the local cache.

```sh
ACTIVE='paste-the-active-transcript-id'
CHOICE='paste-the-chosen-transcript-id'
f1radio review --id "$ACTIVE"
f1radio review --id "$ACTIVE" --accept "$CHOICE"
f1radio transcript history "$ACTIVE"
```

Use exact transcript IDs for both arguments. To confirm the active wording,
pass its ID for both. Acceptance copies **all** current cues and timings of
the chosen version into the active review. An empty choice marks the call
as reviewed silence. Both original drafts remain intact. To correct only
one cue or undo a choice, see [Review transcripts offline](review.md).

In the terminal UI, press **t**, **F3**, then **v** to compare a row. Use
the arrow keys to choose a version, **p** for playback and **Ctrl+S** to
accept the full selection. **Escape** leaves the comparison without saving.

## Remember a spelling

```sh
f1radio alias set 'Le Claire' Leclerc
f1radio alias list
f1radio search Leclerc --semantic
f1radio alias remove 'Le Claire'
```

Aliases help ranked search recognize alternate spellings. Search keeps the
actual quote. Literal search, saved captions and original recognition remain
unchanged. Use one or more words per spelling, up to 128 printable characters.
Case and separators between words are ignored when identifying an existing
alias. Setting it again replaces the mapping. Aliases apply to the entire
selected library and are stored in `aliases.json`. Avoid ambiguous names.
Edit aliases from one command at a time. The transcript writer lock covers
review, refresh and draft saves. Alias edits are separate.

## Python and JSON

```python
from f1radio import TranscriptStore, review_queue

store = TranscriptStore()
for item in review_queue(store):
    print(item.transcript.transcript_id, item.reasons, item.focus)
    print(item.start, item.end, item.pick().trim)
    for other in item.alternatives:
        print(other.transcript_id, other.text)
```

The Python queue defaults to uncertain calls. Use
`review_queue(store, uncertain=False)` to include every active interval.
After listening, call `item.accept(store, candidate)` with the active
transcript or one of its alternatives. Reload the queue if the active or
chosen version changes. Use `set_alias(store, spelling, canonical)`,
`aliases(store)` and `remove_alias(store, spelling)` to manage the map.

With `--json`, review returns a version 2 `review_queue` containing
`review_item` objects. Each includes the active version 1 transcript,
alternatives, reasons, relative start and end, and the focus text.
Acceptance returns the reviewed version 1 transcript. Alias commands
return the version 2 `aliases` object. These outputs contain local text
and should be checked before sharing.
