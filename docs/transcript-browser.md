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
sessions. The radio log's **/** filter and marks stay in place. Search
only runs on submission, a review filter change or a saved correction.
No audio or model is downloaded.

| In the results | Action |
| --- | --- |
| ↑ / ↓ | Select a match. Each row covers the matching captions, which can span a phrase across two or more cues. |
| **/** | Return to the phrase field. Press **Enter** to run the new search. |
| **r** | Toggle between reviewed transcripts only and all results, including drafts. |
| **i** | Set seconds before and after the match. **Tab** moves between fields and **Enter** applies both. |
| **p** | Preview the displayed pick or stop playback. |
| **e** | Edit all captions for this transcript, starting at the match. |
| **a** | Append the displayed pick to the current project. Repeats are allowed. |
| **c** | Open the [project](projects.md) to arrange picks or save a new JSON file with **s**. |
| **Esc** | Return to the log or session library. |

**Source** and **Pick** are seconds in the original recording. Source shows
the matched captions. Pick includes the requested lead-in and tail, clipped
to the transcribed interval. Both padding values start at zero and apply to
subsequent matches until you close Speech. These times cannot establish the
race clock. An unknown lap stays unknown.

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
