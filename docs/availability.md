# Check historical radio availability

Start with the two indexes. This requests only calendar and radio metadata as
needed, reuses the normal session caches and never plays audio. A denied
or throttled metadata request stops this check without retries. Audio
checks consider both the merged and standalone archive caches.

```sh
f1radio availability 2026 Canada
f1radio availability 2026 Canada R --offline --json
```

To check audio you are authorized to access, choose a sample size from 1 to
10. Online checks can save missing MP3s in the normal cache. Add `--offline`
to inspect only existing files. The default, `--check-audio 0`, skips file
checks and downloads.

```sh
f1radio availability 2026 Canada R --check-audio 3
f1radio availability 2026 Canada R --offline --check-audio 3 --json
```

```python
import f1radio

report = f1radio.availability(2026, "Canada", offline=True, check_audio=3)
print(report["status"], report["listed"])
for row in report["audio"]["sample"]:
    print(row["clip_id"], row["sources"], row["status"], row["decode"])
```

## Read the result

The Python and JSON reports have `kind="availability"` and `schema_version=1`.
`date_start` is the session start in UTC when available. `checked_at` records
when the report was made. Cached indexes can predate this check. `offline`
records whether the lookup was restricted to the cache. No recording URLs,
recap links or private file paths are included.

- **Index status** describes listings only. `empty` means a successful lookup
  found no recordings. `partial` warns of missing or inconsistent data,
  including provider conflicts. `unavailable`, `not cached`, `not listed`
  and `cache error` identify gaps. Access denial or throttling stops the
  lookup. If resolution stops early, another provider's result can be
  `unknown`. Unknown counts appear as `?` in text and `null` in JSON.
- **Counts** use the same merge rules as `f1radio sources`. A provider's
  `listed` counts its rows, including duplicates. The top-level `listed`
  counts distinct accepted recordings. `shared` counts recordings accepted
  from both indexes and `unique` counts recordings accepted from only that
  provider. Both comparisons require two known indexes. A mirror adds no
  recording. Use `sources --json` to inspect conflicts.
- **Audio** covers the first N distinct recordings in session order. `checked`
  includes missing files and failed checks. `cached` counts valid local files
  found before downloading. `download_attempts` counts calls to
  `Clip.download()`. A missing original may lead to one indexed mirror
  request under the existing download rules. HTTP 401, 403 or 429 stops
  the sample. Provider audio counts attribute a shared result to each listing
  provider, even though the file was checked once. These counts do not
  identify which host served the file.
- **Validation** distinguishes complete MP3 frames (`valid`) from successful
  decoding (`decoded`). If FFmpeg is on PATH, it reads the checked local
  file with a 15-second timeout and discards its output. Otherwise the row
  says `no decoder`. A skipped decode, timeout or failure contributes zero
  to `decoded`. No check confirms speech content, synchronization or access
  to other recordings.

A sample can be smaller than requested when fewer recordings are listed or
a check stops early. An empty sample with `status="skipped"` means no audio
was tested. Review the [media rights notice](../NOTICE) before using recordings.
