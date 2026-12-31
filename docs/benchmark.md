# Measure a local transcript library

Use `f1radio benchmark` to compare saved recognition drafts with your own references and test whether ranked search retrieves the expected calls. The command uses local files only. It does not decode audio or download a model. Query runs can create or refresh the same disposable index as ranked search.

Run [the offline example](../examples/benchmark_offline.py) from a checkout with `python examples/benchmark_offline.py`. It creates temporary fictional calls, scores six types of search and prints an aggregate report. It needs only the base installation.

## Try a fictional control

Save this as `checks.json` and run `f1radio benchmark checks.json`. This example runs without a library. It deliberately includes one reversed command, one changed gap and a name heard during silence.

```json
{
  "names": ["Rivera", "Chen"],
  "speech": [
    {"reference": "Rivera, do not box", "text": "Rivera, box", "commands": ["stay_out"]},
    {"reference": "Gap 1.2, lift and coast", "text": "Gap 1.3, lift and coast", "phrases": ["lift and coast"]},
    {"reference": "", "text": "Chen", "commands": []}
  ]
}
```

Expect name precision of 50%, recall of 100% and one insertion. The phrase is present. Neither the gap nor the first command is correct. Synthetic controls check the scorer and say nothing about recognition accuracy on race audio.

## Check saved drafts and search

Use a UTF-8 JSON object up to 8 MiB. Include at least one speech or query row. Replace the example IDs below with full local IDs. A transcript ID pins a specific variant. A clip ID selects its active version and must resolve to a single edition and interval.

```json
{
  "names": ["Rivera", "Chen"],
  "speech": [
    {"id": "f1t1_…", "reference": "Rivera, stay out", "phrases": ["stay out"], "commands": ["stay_out"]}
  ],
  "queries": [
    {"query": "skip the stop", "id": "f1r1_…", "commands": ["stay_out"]},
    {"query": "save fuel", "text": "lift and coast"},
    {"query": "switch to wets", "no_answer": true}
  ]
}
```

```sh
f1radio benchmark labels.json --library trial --json
f1radio benchmark labels.json --library trial --model-dir ./prepared-model --json
```

The first run uses racing rules. The second requires the optional local embedding backend and prepared files. Its results include the effect of vectors. Both commands return a version 2 aggregate report without IDs, quotes, paths or query text. The same report is available in Python.

```python
from f1radio import TranscriptStore, run_benchmark

report = run_benchmark("labels.json", store=TranscriptStore("trial"))
print(report["retrieval"]["recall_at_3"])
```

- A speech row requires `reference` and either `text` for an inline hypothesis or `id` for the original saved draft. A later correction never substitutes for that draft. Empty text represents silence.
- A query requires a populated library and exactly one target. An `id` matches any hit on that transcript. A `text` target must occur as a contiguous whole-word phrase in the returned quote. Use a distinctive phrase to check the right part of a long recording. A `no_answer` target must be `true` and asserts that no result is relevant.
- Ranked search uses current active text including reviews and aliases. A superseded transcript ID can still be scored as a speech draft but will miss in retrieval. Freeze the library and aliases for comparable runs.
- Optional `commands` are independent human labels on speech or answerable queries. Use `pit_in`, `stay_out` (including “do not box”), `cancel_stop`, `conditional_pit` or `conditional_stay_out`. Use an empty list for no pit instruction. Omit the field to skip polarity evaluation on a row.

### Compare releases

Keep the same recordings, clip IDs, reference text and query labels. Use a separate library per version. Record the model, decoding settings and search backend. Use the same `--dictionary` and `--vocab-language` options as the searches under test. Include ambiguous calls and queries with no answer. Avoid deriving references from the drafts being scored.

An answerable query can include a short `"category": "wet surface"` label (up to 64 characters and eight normalized words). Its normalized label appears in the report, so keep it free of private details. `retrieval.categories` groups top-one counts and recall at three by that label. No-answer cases count toward the overall false-positive rate.

`speech.word_error_rate` is total normalized edits divided by total reference words. It can exceed 1 with insertions and is null for zero reference words. The `timing` section counts only saved draft rows with IDs. Coverage is the proportion of normalized words in captions with validated word marks. A complete set of marks can still be acoustically inaccurate. Recovered and unresolved counts refer to transcripts and can overlap.

## Read the report

| Field | Interpretation |
| --- | --- |
| `speech.exact` | Count of equal normalized word sequences across `samples`. |
| `speech.edit_words` | Minimum word insertions, deletions and substitutions summed over calls. Compare with `reference_words` as a proxy for correction effort. Actual review time is unmeasured. |
| `speech.names` | Count occurrences in the supplied vocabulary, including decoys. The longest name wins at each position. Repetitions count. Names outside the list are invisible. |
| `speech.numbers` | Match unsigned integers and digit decimals per call, including repeats. Like names, this ignores order and which driver a value applies to. |
| `speech.phrases` | Count each listed phrase once if present in the draft. Each must occur in the reference. Phrase presence alone cannot establish direction. |
| `speech.commands` | Count exact sets of detected pit instructions on annotated rows. `reversed` counts an opposing unconditional instruction detected against an unambiguous pit-in or stay-out/cancel label. |
| `retrieval` | Count answerable queries with a match at rank one or within three. `recall_at_3` divides the latter by answerable queries. `reversed_top_1` checks the first quote against supplied command labels. Any hit on a no-answer query counts as one false positive. |
| `elapsed_seconds` | Wall time from loading the fixture through scoring, including index work. Excludes transcription and model initialization. Compare cold and warm runs separately. |
| `storage_bytes` | Transcript JSON across saved versions, plus the selected SQLite index for query runs. Excludes audio, model files and review history. Inline speech alone reports zero. |

Precision divides correct occurrences by correct occurrences plus insertions. Recall divides correct occurrences by expected occurrences. Rates with zero denominator are JSON `null` or human-readable `n/a`. Counts pool within-call matches across rows, so a name in the wrong call cannot compensate for a miss elsewhere.

Text comparisons ignore case and punctuation except decimal points, preserve accents and normalize English integer words from zero through ninety-nine. Spell decimals with digits in both inputs. Signs, spoken decimals, units, instruction order and speaker identity need separate manual checks. Split very long calls when the two word counts multiply to more than four million.

For an evaluation, reserve entire events and label them independently before running the models. Include noise, silence, absent names, cancellations, near misses and unanswered questions. Use the same cases across plain, roster and second-pass runs. Inspect invented names and reversals before interpreting aggregate gains.
