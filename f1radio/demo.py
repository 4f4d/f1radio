# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Run a self-contained tour of search, review and project captions."""

from __future__ import annotations

from argparse import Namespace
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from f1radio.projects import Project, ProjectEntry
from f1radio.quality import review_queue
from f1radio.ranked import ranked_search
from f1radio.search import search_transcripts
from f1radio.subtitles import render_subtitles, subtitle_cues
from f1radio.transcripts import Caption, Transcript, TranscriptStore, _private, write_new

_QUERY = "save fuel"
_CALLS = (
    (1, "Box this lap."),
    (6, "Do not box, stay out."),
    (12, "Cancel the stop. Stay out."),
    (44, "Lift and coast through six."),
    (49, "Save fuel into the hairpin."),
)


def _seed(store):
    for i, (second, text) in enumerate(_CALLS):
        entry = ProjectEntry(
            clip_id=f"f1r1_{100 + i:064x}", year=2026, race="Example GP", session_type="Race",
            session_key=None, archive_key=None, driver=("AAA", "BBB")[i % 2], driver_number=7 + i % 2,
            date=f"2026-01-01T12:00:{second:02d}Z", timing_basis="published", note="", tags=(),
            favourite=False, segment=None, trim=None, sha256=f"{200 + i:064x}", duration_seconds=5,
        )
        draft = store.save(Transcript(entry, 0, 5, (Caption(0.5, 3, text),), lap=5 + i // 3))
        if second == 12:
            store.save(replace(draft, settings="pass=second demo beam_size=5",
                               draft=(Caption(0.5, 3, "Cancel the stock. Stay out."),)))


def _export(root, output):
    # Reserve a new directory. On failure remove only files this invocation created.
    with ExitStack() as rollback:
        try:
            output.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            raise ValueError(f"Choose a new demo directory. {output} already exists.") from None
        rollback.callback(output.rmdir)
        drafts = output / "drafts"
        drafts.mkdir(mode=0o700)
        rollback.callback(drafts.rmdir)
        for source in [*(root / "drafts").glob("f1t1_*.json"), root / "fuel.json", root / "fuel.srt"]:
            target = output / source.relative_to(root)
            with open(target, "xb", opener=_private) as stream:
                rollback.callback(target.unlink)
                stream.write(source.read_bytes())
        rollback.pop_all()


def _tour(root, store, output):
    from f1radio.cli import _text

    literal = search_transcripts(_QUERY, store=store)
    ranked = ranked_search(_QUERY, store=store)
    queue = review_queue(store)
    dispute = queue[0]
    picks = [hit.pick() for hit in sorted(ranked, key=lambda hit: hit.marker_utc)]
    project = Project("Fuel saving", picks)
    project.save(root / "fuel.json")
    cues = subtitle_cues(project, store, clock="project")
    write_new(root / "fuel.srt", render_subtitles(cues, "srt"))

    if output is not None:
        _export(root, output)

    print(f"f1radio offline demo  |  {len(_CALLS)} fictional calls  |  no audio")
    print(f'\nLiteral search for "{_QUERY}"  ({len(literal)})')
    for hit in literal:
        print(f"  {hit.transcript.entry.driver}  {hit.text}")
    print(f'Ranked search for "{_QUERY}"  ({len(ranked)}, offline rules)')
    for hit in ranked:
        print(f"  {hit.transcript.entry.driver}  {hit.text}  [{', '.join(hit.concepts)}]")
    print(f"\nReview queue  ({len(queue)} flagged calls)")
    print(f"  Draft        {dispute.transcript.text}")
    print(f"  Alternative  {dispute.alternatives[0].text}")
    print(f"\nFuel project  ({len(cues)} captions in race order)")
    for pick, cue in zip(picks, cues):
        print(f"  {cue.start:.1f}-{cue.end:.1f}s  {pick.driver}  {cue.text}")
    if output is None:
        print("\nKeep a copy with  f1radio demo --output radio-demo")
    else:
        print(f"\nSaved drafts/, fuel.json and fuel.srt in {_text(output)}")


def _run(args):
    with TemporaryDirectory(prefix="f1radio-demo-") as directory:
        root = Path(directory)
        store = TranscriptStore(root / "drafts")
        _seed(store)
        if args.tui:
            from f1radio.cli import _cmd_tui

            _cmd_tui(Namespace(offline=True, file=None, library=store.directory, demo_query=_QUERY))
        else:
            _tour(root, store, args.output.expanduser() if args.output is not None else None)


def register_commands(subparsers):
    parser = subparsers.add_parser("demo", help="Try offline search and captions on five fictional calls")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("-o", "--output", type=Path, metavar="DIR", help="Keep drafts, project and SRT in a new directory")
    options.add_argument("--tui", action="store_true", help="Explore the temporary library in Speech (tui extra)")
    parser.set_defaults(func=_run)
