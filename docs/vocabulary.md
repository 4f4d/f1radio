# Compare driver names and uncertain calls

Use a short list of plausible surnames when local recognition struggles
with names. A name on the list can also appear in speech that never
mentioned it. The car channel identifies neither the speaker nor a rival.
Check the audio before accepting a correction.

```sh
f1radio transcribe race.json --library drafts --context auto --second-pass uncertain
f1radio review --library drafts --uncertain
f1radio review --library drafts --uncertain --play 1 --timeline race.json
```

The last command previews the first queued item if there is one. It needs
local media and [playback support](transcription.md). The [review guide](review.md)
covers choosing among drafts and correcting the wording.

## Where names come from

Both options default to `off`. With `--context auto`, f1radio keeps the
plain draft, then saves a candidate with a short prompt if names are
available. It reads driver names from matching supplied timelines and
looks for driver data in the local session cache. The year, race, session
type and provider keys must match. Use `--no-cache` to skip cached driver
metadata and media. The recognizer never requests a roster online.

A timeline display name contributes its last word. An explicit cached
last name can also contribute a surname. Unknown names and car codes
alone provide no hint. For compound surnames, different naming orders,
or a specific shortlist, supply your own CSV. To supply a free-form
hint for a single primary decode, use `--prompt` with context off.

## Override the roster

```csv
number,code,display_name,surname,aliases,year,session_type
7,NOR,Ana North,,Norte,2025,Race
21,LEO,Alex de León,de León,León|Leon,2025,Race
```

```sh
f1radio transcribe race.json --library drafts --context auto --roster drivers.csv --offline
```

The CSV replaces automatic names. Use a regular local UTF-8 file of at
most 128 KiB. Include the header and at least one driver.

* Required columns are `number` (1–999), `code` (three ASCII letters) and
  `display_name`. The headings `driver_number`, `driver` and `full_name`
  or `name` are also accepted. Each selected session requires unique
  numbers and codes.
* Optional `surname` overrides the final word of the display name. Optional
  `aliases` adds up to five spellings separated by vertical bars. Use letters,
  spaces, hyphens, periods and apostrophes, up to 80 characters per name.
  These hints have no effect on saved search aliases.
* Optional `year`, `race`, `session_type`, `session_key` and `archive_key`
  restrict a row to matching sessions. Text comparisons ignore case.
  Leave a field blank to apply that row across all values of that field.
  A session with no matching rows gets only the plain primary draft.
* Put important names first. Surnames come before aliases. Duplicate names
  are dropped ignoring case. The prompt stops at 24 names or before it
  would exceed 224 characters, including separators and the final period.

## Keep and compare versions

`--second-pass uncertain` checks unreviewed intervals for recognizer flags,
sensitive English wording such as negations, numbers or pit instructions,
and differences in words between the plain and roster drafts. A roster
draft also flags matching names and any valid word score below 0.5.
This threshold is a review heuristic. Missed words may have no score at all.
`--second-pass always` requests a beam alternative for every available
selection, even if reviewed. Either option works without a roster.

Each additional pass uses the exact same bytes and bounds. Beam search
uses the selected prompt and a beam size of five. A session with names
can produce three versions per interval. The library records a prompt
digest and decoding settings. It keeps existing reviews ahead of new
drafts and leaves beam alternatives for comparison. Running the same
settings again reuses saved drafts, including passes completed before a
later failure. Use `f1radio transcript list --all-versions --library drafts`
to inspect them.

The transcription report still contains one result per input. Its status
and transcript refer to the requested primary draft, which can differ
from an existing review used by search. A failed extra pass reports a
failed row. Earlier completed versions remain in the library.

```python
from f1radio import TranscriptStore, transcribe

store = TranscriptStore("drafts")
rows = transcribe("race.json", store=store, context="auto",
                  roster="drivers.csv", second_pass="uncertain")
for record in store.versions():
    print(record.transcript_id, record.settings, record.text)
```
