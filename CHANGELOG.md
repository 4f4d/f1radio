# Changelog

All notable changes to this project will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.3.0] - 2026-12-31

- Ranked search explains related matches such as standing water for rain. Added racing terms for visibility, tyres, fuel, engine trouble, damage and overtaking, with checks for negation and qualified forecasts.
- Load a local team dictionary or opt into German, Spanish, French and Italian racing phrases in search, similar calls, indexing and benchmarks.
- Whisper retries invalid word timings around pauses using the same local model. Unresolved captions keep their text and timing warnings. The terminal identifies low-confidence draft words and the review queue can focus playback on them.
- Compare word error rate, timing coverage and search recall by category with a [local benchmark](docs/benchmark.md). No new dependencies or online services are required.

## [2.2.1] - 2026-12-31

- Clip filters reject seconds of 60 or more and invalid middle minutes in three-part times. Use `2:00` for two minutes. Two-part elapsed times such as `90:00` remain valid. [#4](https://github.com/4f4d/f1radio/pull/4)
- Invalid SRT and WebVTT timestamps now identify the cue by its position in the file without including the caption text. [#5](https://github.com/4f4d/f1radio/pull/5)
- Race lookup ignores blank and punctuation-only aliases that could select an unrelated meeting or make a valid search ambiguous. [#7](https://github.com/4f4d/f1radio/pull/7)
- The bundled Studio and Replay include the updated trim handles, playback controls, keyboard navigation and mobile layouts.

## [2.2.0] - 2026-12-30

- Open [Radio Studio](docs/studio.md) on your computer with `f1radio studio`. Use a local timeline or choose a historical session and driver. Audio retrieval is opt-in.
- Inspect a waveform, trim and reorder calls, edit captions and save a project for later. Export subtitles and edit lists from the browser.
- Compare drivers in Replay and adjust timing against the race clock. Timing corrections travel separately from recordings.
- The wheel contains the local web interface. Recordings, speech models and films are excluded.

## [2.1.0] - 2026-12-29

- Run `f1radio demo` to compare literal and ranked matches, inspect a disputed word and build a two-call subtitle project from five fictional calls. The base package works offline without recordings or models.
- Use `f1radio demo --tui` for the interactive browser or `f1radio demo --output radio-demo` to keep a separate library, project and SRT file.
- Explore published radio from the 2025 Australian GP on the [project site](https://4f4d.github.io/f1radio/), with light and dark themes. The [user guide](docs/usage.md) and new issue templates cover the next steps.

## [2.0.0] - 2026-12-29

- Compare optional roster-guided and second-pass Whisper drafts. Preview disagreements, keep review history, restore revisions and save personal search spellings.
- Rank calls by racing phrases or an optional local MiniLM model. Find similar quotes, inspect evidence, filter by strategy and rebuild private SQLite indexes on demand.
- Press F2, F3 or F4 in the Speech browser to search by meaning, review uncertain calls or compare exchanges across cars.
- Join nearby events and timeline context, report exact duplicate recordings and export conversations as ordered projects with subtitles and edit lists.
- Measure speech and retrieval on local labelled examples. Add Python APIs and eleven version 2 JSON kinds.
- The default schema now covers both versions. Use `schema --wire-version 1` for the original union. The `all` extra includes optional semantic dependencies. Base dependencies, literal search and single-pass transcription are unchanged. See [migration](docs/migration.md).

## [1.9.0] - 2026-12-29

- Transcribe verified local recordings and project trims with optional CPU Whisper and FFmpeg. Prepare models explicitly, inspect local dependencies and resume interrupted batches.
- Search spoken phrases across captions, filter by race context and join results to user events. Press **t** in the terminal browser to preview, review and add padded picks.
- Keep original drafts and edited revisions separate. Inspect validated word timings, review glossary suggestions and import corrected JSON, SRT or WebVTT.
- Export captions on clip, project and replay clocks. Use explicit replay anchors or opt into labelled publication estimates. Export JSON or CSV edit lists.
- Add Python APIs, JSON Lines streams, six additional schema kinds and a synthetic offline example. Existing session caches, timelines and base dependencies are unchanged.

## [1.8.0] - 2026-12-29

- Follow frame changes with `RadioTimeline.between()` and `between_elapsed()`. Export every tied marker with `timeline --jsonl` and match your own events with `match`.
- Save ordered, repeatable picks across sessions in the terminal browser or with `project`. Add notes, tags, favourites and trims. Resolve local audio offline by ID or recording fingerprint.
- Inspect validated private MP3 paths and segment bounds with `playback_source()`. Playback remains explicit.
- Compare provider indexes with `availability`. Opt into a bounded audio sample to check cached files, downloads and local decoding.
- Preserve opaque clip IDs through filtering, synchronization and exports. Read older timelines and use `schema` for six versioned JSON formats. No new runtime dependencies or cache migration.

## [1.7.0] - 2026-12-29

- Browse cached sessions, look up historical indexes and open local timelines with the optional `f1radio tui` command. Search the log, inspect context, mark rows and export a portable selection.
- Confirm individual downloads and play or stop local MP3s and bounded segments. Keep lap-only bookmarks, video references and playable recordings distinct.
- Open coverage-only caches offline with driver numbers when names are missing. The existing Python loading defaults and cache format are unchanged.

## [1.6.0] - 2026-12-28

- Audit Race Replay caches and timelines with `verify`. Build a separate timeline with `import-cache` using local metadata, optional F1Archive matching or a declared filename offset. Retain simultaneous clips and report missing, ambiguous or corrupt files.
- Attach multiple bounded segments of one authorized MP3 with `attach`. Check the recording's SHA-256 and duration before playback. Terminal segments use optional `ffplay`.
- Export metadata with `share` and rebind the same edition locally. Preserve validated video references, separate lap bookmarks and calibrated segment positions across replay exports.
- No new Python dependencies, bundled recordings or changes to the cache format.

## [1.5.0] - 2026-12-28

- Inspect, validate and export community video references with `cues`. The four built-in 2026 races contain eight timed event references and two lap bookmarks.
- Retrieve 2026 race-control messages and driver crossings with `timing` from TracingInsights, independently of OpenF1. Reopen cached timing offline.
- Align local timelines with `sync`, using actual frame times, dated circuit-local filenames or a checked fit to an uncut recording. Preserve the timing basis and report clock differences.
- Include the exact final frame with `ReplayClock.frame_times()`. Use `timeline --elapsed` and `timeline --post-race` to separate replay and later messages.
- Keep 1.4 timeline compatibility. No new dependencies, credentials or bundled recordings.

## [1.4.0] - 2026-12-27

- Read archived sessions from 2018 onward with `--source f1archive`, independently of OpenF1. OpenF1 stays the default.
- Combine radio indexes with `--source merged`, preserve same-time recordings and export clip provenance. Keep each provider's cache separate.
- Compare availability, shared entries, conflicts and partial results using `f1radio sources`. Show official Radio Rewind links for four 2026 races with empty indexes.
- Add notes to timed markers and keep approximate laps in separate local `timeline --bookmarks` views. Playback remains explicit.
- Honor access denials and rate limits during audio downloads. Support indexed archive mirrors for missing recordings.

## [1.3.0] - 2026-12-27

- Find radio clips near pit stops, overtakes and race control events with `f1radio highlights` and `Session.highlights()`. Filter by driver, lap and event type, inspect signed offsets, or hide later events.
- Group clips from different drivers by UTC time with `f1radio moments`, `Session.moments()` and `RadioTimeline.moments()`. Local timeline files work offline.
- Print both views as terminal tables or JSON without fetching audio or including recording URLs and local paths.

## [1.2.1] - 2026-12-27

- Restore positions, gaps, tyres, lap times and nearby events when reopening an exported JSON timeline.
- Validate context fields and timestamps while keeping simple local marker files compatible.
- Inspect saved race context with `timeline --details` and play one visible local file with `--play N`. Recheck audio before playback.

## [1.2.0] - 2026-12-27

- Read local recordings and timestamp-only markers without network access.
- Build replay timelines from selections or JSON and query them across pauses and rewinds.
- Inspect markers offline with the timeline command.

## [1.1.0] - 2026-12-27

- Discover historical coverage and load exact OpenF1 session keys without downloading audio.
- Select clips by nearby event, summarize context, and export subsets without local paths.
- Check availability and request a single authorized recording on demand.

## [1.0.4] - 2026-12-27

- Resolve each exact session, including Sprint weekends and cancelled meetings.
- Align lap, tyre, timing and position context with provider fields and the clip timestamp.
- Protect unrelated files with an owned per-user cache. Old caches remain untouched. Reject incomplete clear selectors.
- Distinguish unavailable radio from failed requests. Retry empty results after five minutes.
- Validate audio transfers, preserve valid files on failure and avoid duplicate names.
- Add offline reads, metadata-only inspection and spoiler controls. Report consistent versions.

## [1.0.3] - 2026-03-21

- Corrected project links in the PyPI description.

## [1.0.2] - 2026-03-21

- Switched the optional audio backend to playsound3.

## [1.0.1] - 2026-03-21

### Improved

- README: added zsh quoting note for extras install
- README: added context enrichment table
- README: clearer install instructions and requirements
- Added Python 3.14 classifier

## [1.0.0] - 2026-03-21

### Added

- `f1radio.load()` — load any session with fuzzy race matching
- Context enrichment: position, gaps, tyres, lap times, events, overtakes, pit stops
- Smart caching with 30-day auto-cleanup
- Rate-limited API client with circuit breaker and ETag support
- Clip filtering by driver, time window, and lap number
- JSON and CSV export
- Audio playback via optional `[playback]` extra
- CLI: `download`, `info`, `cache list`, `cache clear`
- Request stats via `f1radio.stats`
