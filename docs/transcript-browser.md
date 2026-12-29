# Find and review speech in the terminal

Install the `tui` extra and open the same library you used for transcription
or [caption import](review.md). The browser can search, correct and save picks
without a speech model. Only preview needs matching local audio and `ffplay`
from FFmpeg.

```sh
f1radio tui --offline --library drafts
f1radio tui --file race.json --library drafts
```

Press **t** in the session library or radio log. Type a phrase such as
**rain expected** and press **Enter**. To narrow the search to one car,
press **Tab** before submitting and enter a driver code or car number.
The car identifies the channel. Either participant may be speaking.

Speech searches the entire local transcript library, including other
sessions. The radio log's **/** filter and marks stay in place. No audio
or model is downloaded. These shortcuts work even while typing.

| Key | View |
| --- | --- |
| **F2** | Switch between literal phrase search and semantic search. In the results, rerun the phrase in the new mode. |
| **F3** | Review uncertain drafts, starting with disagreements. |
| **F4** | Browse conversations in marker order. Leave the driver field empty to include other cars. |

The queue and conversations use the driver field and ignore the phrase.
Press **/** to return to the search fields. The previous phrase is kept.

| In the results | Action |
| --- | --- |
| ↑ / ↓ | Select a match. Each row covers the matching captions, which can span a phrase across two or more cues. |
| **/** | Return to the phrase field. Press **Enter** to run the new search. |
| **r** | Toggle between reviewed transcripts only and all results, including drafts. |
| **s** | Find similar calls from other clips using the selected span. |
| **i** | Set seconds before and after the match. **Tab** moves between fields and **Enter** applies both. |
| **p** | Preview the displayed pick or stop playback. |
| **e** | Edit all captions for this transcript, starting at the match. |
| **a** | Append the displayed pick to the current project. Repeats are allowed. |
| **c** | Open the [project](projects.md) to arrange picks or save a new JSON file with **s**. |
| **Esc** | Return to the log or session library. |

## Search by meaning

Try **F2**, type **fuel saving** and press **Enter**. A call such as
“Lift and coast” can match. **Rules** uses racing vocabulary and words
from your library. The ranked table shows up to ten candidates, their
original words and a score for ordering hits within that query. The
score is not a probability. Check the highlighted words, matching
concepts and playback before making a pick. The browser can return no
matches. A local index is built or refreshed when you search by meaning
or find similar calls.

For **Hybrid** search, install the `semantic` extra alongside `tui`
and use the same prepared MiniLM directory as the [local index](index.md).

```sh
f1radio tui --file race.json --library drafts --model-dir ./minilm
```

The model loads on the first ranked query. If loading fails, **F2** lets
you return to literal search. Omit `--model-dir` at startup for Rules.

## Preview and edit

**Source** and **Pick** are seconds in the original recording. Source shows
the matched captions. Pick includes the requested lead-in and tail, clipped
to the transcribed interval. Both padding values start at zero and apply to
subsequent matches until you close Speech. The review queue has separate
padding. The UTC line shows the marker and its timing basis. A publication
time can lag the audio. An unknown lap stays unknown.

Preview checks the open timeline and matching offline cache. If the audio
is missing or ambiguous, open the matching local timeline with **o** in
the main browser and search again. You can still add a pick without audio.
The project stores the source fingerprint and trim, omitting transcript
text and local media paths.

In the editor, use **Tab** and **Shift+Tab** to move between captions.
**Ctrl+S** saves a separate revision and marks the **whole transcript**
reviewed. Cue times and the original draft stay intact. The results
refresh immediately, so a corrected match may disappear. Press **Esc** to
cancel an edit. See [review and restore](review.md) for recovering the
draft and [speech search](search.md) for more filters.

## Compare uncertain drafts

Press **F3** to inspect disagreements and risk flags such as negation or a
number. This queue always excludes reviewed calls. The caption column shows
the words to check. Press **p** to hear the disputed span with 0.75 seconds
of context on each side, limited to the transcribed interval. **i** changes
the queue's padding.

Press **v** to compare the full versions for that recording and interval.
Use **← / →** to choose a version and **↑ / ↓** to scroll. The first
choice is the active draft. **p** repeats the same review preview.
**Ctrl+S** copies **all cues** from the chosen version into the active
transcript's review, including an empty set if you choose no speech.
Both original drafts survive. Press **Esc** to cancel, then **e** to
correct the active captions by hand. The **s** and **r** shortcuts apply
outside the queue.

## Collect an exchange

Press **F4** to group calls by session and timing basis within 30 seconds
of each group's first marker. The table shows one call per row. Check
the group number, car order, strategy labels and any context from the
matching open timeline. Nearby events and markers alone cannot establish
what was said or who answered.

Press **a** to append the current call or **Shift+A** to append the whole
group, in order, to your current project. Each call keeps its complete
transcribed interval. Press **c** to reorder or remove picks and **s**
in the project view to save.
