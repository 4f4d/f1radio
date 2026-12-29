# Moving from 1.9 to 2.0

There is no migration command. Install the package in a fresh environment
and try the new commands against a copy of your library first. Keep
the original directory, including hidden files, until you are ready.
Never run two versions against the same writable library.

## Existing projects

- Session caches, project files, original clip IDs, replay anchors and
  transcript JSON continue to use the existing formats. Default recognition
  is still a single plain pass. Literal `search` preserves version 1 output.
- `f1radio schema` and `json_schema()` now return the **union** of both
  versions. For a pinned version 1 contract use `schema --wire-version 1`
  or `json_schema(version=1)`. Specific kinds select their own version.
  Dispatch on both `kind` and `schema_version`. See [integration](integration.md).
- Ranked results, review reports, spelling aliases, index status, conversations,
  duplicate reports and benchmarks use version 2. A nested version 1
  transcript keeps its original identity.
- The base dependencies are unchanged. `[all]` now includes `[semantic]`.
  Choose `[tui]` and/or `[transcribe]` separately if you do not need
  the optional encoder. Downloading software or models is a separate
  preparation step. There are no bundled weights or race recordings.

## Changes you choose

- [Context and extra decoding](vocabulary.md) keep multiple drafts for
  one clip. A saved review takes precedence over primary drafts. A beam
  alternative is available for comparison. Use full transcript IDs for
  a particular edition. List variants with `transcript list --all-versions`.
- [Review history](review.md) begins with edits made under 2.0. It cannot
  reconstruct earlier overwrites. Explicit [spelling aliases](quality.md)
  apply to ranked search in this library without changing stored captions.
- [Ranked search](ranked.md) updates a private, rebuildable [index](index.md)
  in the library. Keep write access for these operations. Refresh each
  backend after removing a record. Review history and old indexes can
  contain sensitive text even when a current draft changes.
- A conversation groups markers on a shared time basis. A publication
  timestamp can lag the speech. Check [export clocks](subtitles.md)
  before placing a call on a replay.

To return to 1.9, reopen the untouched library with the old environment.
Keep any newer work separate. Export reviewed SRT or WebVTT and projects
before switching. Version 1 readers do not manage the new index, review
history, alternative selection or spelling aliases.
