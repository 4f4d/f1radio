# Find a radio call by meaning

Use `search --semantic` when you remember the idea better than the wording. For example, “save fuel” can find “lift and coast”. The base install uses English racing phrases and word overlap. It runs offline and needs no model. For consecutive words, partial final words or the original version 1 output, use [literal search](search.md).

```sh
f1radio search "save fuel" --semantic --library drafts --limit 3
f1radio search "an earlier stop" --semantic --strategy undercut --library drafts --json
f1radio search "rain expected" --semantic --reviewed-only --library drafts --offline
f1radio search "come in" --semantic --driver NOR --library drafts --play 1 --timeline race.json
f1radio search "come in" --semantic --driver NOR --library drafts --pick 1 -o stop.json
```

Both ranked commands accept `--driver` (code or number), `--team`, `--race`, `--year`, `--session`, `--lap`, `--reviewed-only`, `--events`, `--before` and `--after`. Filters apply before ranking. A driver identifies the channel. Either party may be speaking. Events use inclusive windows around the radio marker, so the same quote can appear under multiple events. A published marker can lag the audio. See [event joins and preview bounds](search.md).

## Read the evidence

Each row includes the original caption text, its range in seconds from the start of the transcribed interval, the draft or review state, the timing basis, the score and reasons. Higher scores rank earlier within that query. **Scores are not probabilities.** By default, you get at most ten results. You may get none.

- The [local index](index.md) provides individual captions and short overlapping groups within the same transcript. A search refreshes changed records and uses the current review when available. A local [spelling alias](quality.md) affects matching without rewriting the displayed quote.
- The scorer combines shared racing concepts, normalized word overlap and a bonus for a consecutive phrase. It checks whole-word patterns, including “do not box”, “box if” and “cancel the stop”. It suppresses shorter fragments that drop a recognized qualifier at a nearby cue boundary. A negation or cancellation can cover several consecutive “box” calls linked by overlapping windows. A long gap breaks that link.
- When a query contains recognized concepts, candidates need a related concept. For example, a damage query can return a request to inspect a wing, marked `damage_check`. An inspection request alone cannot establish damage. Explicit pit, weather and other opposing labels must agree. For ordinary word queries, the rules require a phrase or at least half of the distinct content words. The optional vector mode can also match unrecognized wording with a cosine of at least 0.65.
- Overlapping results from the same clip, recording fingerprint and event collapse to the highest-scoring window. Ties favor reviewed text, shorter ranges and earlier markers. Disjoint quotes can still appear separately.
- The rules cannot resolve every change of mind, ASR error, pronoun or multi-speaker exchange. Listen before accepting a call or saving a selection. A result does not establish the driver's eventual action.

Use an exact concept label with `--strategy` to require its presence in a candidate window. Examples follow.

| Remembered phrase | Label |
| --- | --- |
| Box this lap | `pit_in` |
| Stay out, do not box | `stay_out`, `negative` |
| Cancel the stop | `cancel_stop` |
| If it clears, box | `conditional_pit` |
| Stay out unless instructed | `conditional_stay_out` |
| Box confirmed | `pit_in`, `confirmed` |
| Earlier stop or later stop | `undercut` or `overcut` |
| Both cars pitting together | `double_stack` |
| Lift and coast | `fuel_saving` |
| Look after the tyres | `tyre_saving` |
| Worn rubber, loss of grip | `tyre_wear` |
| Overheating brakes | `brake_heat` |
| Full power or loss of power | `power_ok` or `power_loss` |
| DRS on or off | `drs_enabled` or `drs_disabled` |
| Let a teammate through | `team_orders` |
| Switch to plan B | `backup_plan`, `plan_b` |
| Can you hear me? | `radio_check` |
| Steering wheel shaking | `vibration` |
| Porpoising | `bouncing` |
| Rain expected, raining now, rain has stopped, no rain | `rain_forecast`, `rain_now`, `rain_ended`, `no_rain` |

## Direct and related results

A broad `rain` search can find “standing water”, “wet track” or “heavy spray”. These are related observations about the track. They cannot establish that rain is falling or forecast. Use `rain now` or `rain expected` for those narrower questions. A qualified statement such as “no significant rain expected” has a separate label. The same distinction lets `visibility` find spray and `save fuel` find a target delta, even though a delta could be for another purpose.

| Search | Other wording it can find |
| --- | --- |
| Tyre degradation | Graining, blistering, tyres falling away |
| Overtake | Make the move, get a run, attack |
| Damage | Broken endplate, floor damage |
| Engine trouble | Misfire, engine overheating, loss of power |
| Visibility | Cannot see, poor visibility |

The terminal shows the reason and highlights the matched wording. In Python, use `hit.explanation` for display and `hit.reasons` and `hit.highlights` for structured evidence. For example, `related:rain<-standing_water` means a lower-priority match on a surface report. Direct concept matches rank higher. Literal search is unchanged.

## Other languages and team phrases

Use `--vocab-language` to add a small set of racing phrases in German (`de`), Spanish (`es`), French (`fr`) or Italian (`it`). This works in either direction on queries and transcripts. It does not translate full conversations or change the speech model. Check negatives and unfamiliar phrases against the original, especially where a call spans multiple captions.

Save a UTF-8 JSON object as `team.json` to use local shorthand. The file can contain up to 256 unique spellings. Use printable phrases up to 128 characters. Paths and URLs are rejected.

```json
{"code amber": "save fuel", "river bend": "turn 12"}
```

```sh
f1radio search "rain" --semantic --vocab-language it --library drafts
f1radio search "save fuel" --semantic --dictionary team.json --library drafts
```

The first command can find “acqua stagnante”. The second can find “code amber”. The original quotes, transcript files and library aliases stay unchanged. A personal alias overrides a team entry, which overrides a bundled spelling. Longer phrases take priority and replacements run once. Use dictionaries you trust, since a mapping can change the interpretation of an instruction.

Pass the same options to `similar`, `index` and `benchmark` for consistent results. Changing dictionaries can refresh the disposable index. In Python, `ranked_search`, `similar`, `sync_index` and `run_benchmark` accept `vocab_language="it"` and `dictionary={"code amber": "save fuel"}`.

## Find similar calls

Copy a `transcript_id` or unambiguous `clip_id` from a JSON result. The source clip is excluded from the results. If there are several intervals or recording editions for that clip, use the full transcript ID.

```sh
f1radio similar "$TRANSCRIPT_ID" --library drafts --limit 3 --json
f1radio similar "$TRANSCRIPT_ID" --library drafts --start 1.5 --end 4 --driver PIA --jsonl
```

The source defaults to the whole transcript. Bounds select all captions overlapping the half-open interval from `--start` up to `--end`, in seconds relative to that transcript. Include any nearby negation or qualification in your selection. The metadata and event filters apply only to the results.

## Optional local vectors

Pass `--model-dir models/minilm` to either ranked command for a prepared local MiniLM encoder. The command reports `hybrid` when using it and `rules` otherwise. Missing or incorrect model files produce an error. Omit the option to run with the base rules. No model download occurs. A custom Python embedder receives query text and library quotes, including alias substitutions. Use a trusted local encoder.

```python
from f1radio import TranscriptStore, concepts, ranked_search, similar

store = TranscriptStore("drafts")
print(concepts("Do not box"))
hits = ranked_search("save fuel", store=store, limit=3)
if hits:
    hit = hits[0]
    print(hit.text, hit.highlights, hit.concepts, hit.reasons)
    selection = hit.pick(lead=0.5, tail=1)
    related = similar(hit.transcript.transcript_id, store=store, start=hit.start, end=hit.end)
```

Both commands emit version 2 `ranked_results` with `--json`, or one `ranked_hit` per line with `--jsonl`. See `f1radio schema ranked_hit` and `f1radio schema ranked_results`. Hit objects extend the [literal result fields](search.md) with `backend`, `score`, `concepts` (labels detected in the quote), `reasons` (matching labels, word or phrase evidence and optional cosine), and `highlights` (distinct original substrings). Vector-only hits may have no highlight. Search results include private transcript text. A saved project contains only the bounded media selection and its reference metadata.
