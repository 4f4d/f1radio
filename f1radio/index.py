# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Disposable local cue windows for ranked search. JSON remains authoritative."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from f1radio.transcripts import Transcript, TranscriptStore

_MAX_CUES = 3
_MAX_GAP = 2.0
_MAX_SPAN = 15.0
_APP_ID = 0x46315249  # F1RI
_FORMAT = 1


@dataclass(frozen=True)
class Window:
    """A verbatim quote with times relative to its transcribed interval."""

    transcript_id: str
    start: float
    end: float
    text: str
    vector: Optional[tuple[float, ...]] = None


def _spans(record: Transcript):
    cues = record.cues
    for i, first in enumerate(cues):
        stop = first.end
        words = []
        for cue in cues[i:i + _MAX_CUES]:
            if words and (cue.start - stop > _MAX_GAP
                          or max(stop, cue.end) - first.start > _MAX_SPAN):
                break
            stop = max(stop, cue.end)
            words.append(cue.text)
            # Decimal source times can put the last cue just past duration.
            end = min(record.duration, stop)
            if first.start < end:
                yield (float(first.start), float(end), " ".join(words))


def _digest(data):
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _checksum(config, revision, quotes, vectors, count):
    digest = hashlib.sha256(f"{config}{revision}{count}:".encode("ascii"))
    digest.update(quotes.encode("utf-8"))
    digest.update(vectors)
    return digest.digest()


def _encode(records, embedder, aliases, dimension):
    """Batch across short transcripts and persist little-endian float32 rows."""
    spans = {key: list(_spans(record)) for key, record in records.items()}
    packed = bytearray()
    if embedder is not None:
        from f1radio.embeddings import vectors
        from f1radio.ranked import expand_aliases

        texts = [expand_aliases(text, aliases) for rows in spans.values() for _, _, text in rows]
        for i in range(0, len(texts), 32):
            for vector in vectors(embedder, texts[i:i + 32]):
                packed.extend(struct.pack(f"<{dimension}f", *vector))
    offset = 0
    for key, rows in spans.items():
        end = offset + len(rows) * dimension * 4
        yield key, json.dumps(rows, ensure_ascii=False), bytes(packed[offset:end]), len(rows)
        offset = end


def _unpack(key, quotes, packed, dimension):
    rows = json.loads(quotes)
    if dimension:
        if len(packed) != len(rows) * dimension * 4:
            raise ValueError("Invalid indexed vectors. Run f1radio index rebuild")
        vectors = struct.iter_unpack(f"<{dimension}f", packed)
        return [Window(key, *row, vector) for row, vector in zip(rows, vectors)]
    return [Window(key, *row) for row in rows]


def _check_files(path):
    # SQLite can also open or remove its own journal files.
    if path.parent.is_symlink():
        raise ValueError("Choose a transcript library without symbolic links")
    for suffix in ("", "-journal", "-wal", "-shm"):
        item = path.with_name(path.name + suffix)
        if item.is_symlink() or (item.exists() and
                                 (not item.is_file() or item.stat().st_nlink != 1)):
            raise ValueError("Choose a local index without links or special files")


def _create(sqlite3, path):
    """Publish a private, initialized cache without replacing a competing file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        with closing(sqlite3.connect(temporary)) as db:
            db.execute(f"PRAGMA application_id = {_APP_ID}")
            db.execute(f"PRAGMA user_version = {_FORMAT}")
            db.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, config TEXT NOT NULL)")
            db.execute("""CREATE TABLE documents (
                id TEXT PRIMARY KEY, revision TEXT NOT NULL, quotes TEXT NOT NULL,
                vectors BLOB NOT NULL, checksum BLOB NOT NULL, count INTEGER NOT NULL)""")
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _database(path, readonly):
    try:
        import sqlite3
    except ImportError as error:
        raise ValueError("Ranked search needs Python with SQLite. Literal search is available") from error

    if not readonly and not path.exists():
        _create(sqlite3, path)
    _check_files(path)
    uri = path.absolute().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            if (db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                    or db.execute("PRAGMA user_version").fetchone()[0] != _FORMAT):
                raise ValueError("Unrecognized index file. Move it aside before rebuilding")
            yield db
    except sqlite3.Error as error:
        raise ValueError(f"Cannot use the local search index ({error})") from error


def _sync(store, records, embedder, aliases, action):
    if aliases is None:
        from f1radio.quality import aliases as read_aliases

        aliases = read_aliases(store)
    backend, model, dimension = "rules", None, 0
    if embedder is not None:
        backend = "hybrid"
        model = getattr(embedder, "key", None)
        dimension = getattr(embedder, "dimension", None)
        if (not isinstance(model, str) or not model.strip()
                or type(dimension) is not int or not 0 < dimension <= 65536):
            raise ValueError("An embedder needs a stable key and a dimension between 1 and 65536")

    config = _digest([_MAX_CUES, _MAX_GAP, _MAX_SPAN, aliases, model, dimension])
    path = store.directory / f".f1radio-{backend}.sqlite3"
    active = {record.transcript_id: record for record in records}
    report = dict(schema_version=2, kind="index_status", action=action, state="missing",
                  backend=backend, dimension=dimension, transcripts=len(active),
                  windows=0, updated=0, removed=0, bytes=0)
    readonly = action == "status"
    _check_files(path)
    if not path.exists() and (readonly or (action == "search" and not active)):
        return report, []

    # The stable ID excludes edits and metadata refreshes. Hash the complete
    # active record, including source bounds, review, marker basis and context.
    revisions = {key: _digest(record.to_dict()) for key, record in active.items()}
    cached = {}
    with _database(path, readonly) as db:
        settings = db.execute("SELECT config FROM settings WHERE id=1").fetchone()
        reset = action == "rebuild" or settings != (config,)
        saved = {key for key, in db.execute("SELECT id FROM documents")}
        obsolete = saved - active.keys()
        if not reset:
            for key, revision, quotes, packed, checksum, count in db.execute("SELECT * FROM documents"):
                if (key in active and revision == revisions[key]
                        and isinstance(quotes, str) and isinstance(packed, bytes)
                        and type(count) is int and count >= 0
                        and _checksum(config, revision, quotes, packed, count) == checksum):
                    cached[key] = _unpack(key, quotes, packed, dimension) if action == "search" else ()

        changed = {key: record for key, record in active.items() if key not in cached}
        report["state"] = "stale" if reset or changed or obsolete else "current"
        if not readonly and report["state"] == "stale":
            db.executemany("DELETE FROM documents WHERE id=?", ((key,) for key in obsolete))
            if reset:
                db.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (config,))
            for key, quotes, packed, count in _encode(changed, embedder, aliases, dimension):
                revision = revisions[key]
                checksum = _checksum(config, revision, quotes, packed, count)
                if action == "search":
                    cached[key] = _unpack(key, quotes, packed, dimension)
                db.execute("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                           (key, revision, quotes, packed, checksum, count))
            report.update(state="current", updated=len(changed), removed=len(obsolete))
        report["windows"] = db.execute("SELECT coalesce(sum(count),0) FROM documents").fetchone()[0]
    report["bytes"] = path.stat().st_size
    return report, [window for key in active for window in cached.get(key, ())]


def sync_index(store: Optional[TranscriptStore] = None, *, embedder=None, rebuild=False,
               vocab_language=None, dictionary=None) -> dict:
    """Refresh the selected local index from the active transcript library."""
    if type(rebuild) is not bool:
        raise ValueError("Expected a boolean rebuild option")
    library = store if store is not None else TranscriptStore()
    action = "rebuild" if rebuild else "update"
    from f1radio.search import _replacements

    replacements = _replacements(library, vocab_language, dictionary)
    return _sync(library, library.all(), embedder, replacements, action)[0]


def indexed_windows(store, records, *, embedder=None, aliases=None) -> list[Window]:
    """Synchronize and return windows for a full snapshot of store.all()."""
    library = store if store is not None else TranscriptStore()
    return _sync(library, records, embedder, aliases, "search")[1]


def _run(args):
    from f1radio.cli import _text

    store = TranscriptStore(args.library)
    embedder = None
    if args.model_dir is not None:
        from f1radio.embeddings import MiniLM

        embedder = MiniLM(args.model_dir)
    from f1radio.search import _replacements, _vocabulary_args

    replacements = _replacements(store, **_vocabulary_args(args))
    report, _ = _sync(store, store.all(), embedder, replacements, args.action)
    if args.json:
        print(json.dumps(report, allow_nan=False))
    else:
        print(_text("{backend} index {state}  |  {transcripts} active transcripts  |  "
                    "{windows} windows  |  {updated} updated  |  {removed} removed  |  "
                    "{bytes} bytes".format(**report)))


def register_commands(subparsers):
    from f1radio.search import _vocabulary_options

    parser = subparsers.add_parser("index", help="Maintain the local ranked search index")
    _vocabulary_options(parser)
    parser.add_argument("action", choices=("status", "update", "rebuild"))
    parser.add_argument("--library", metavar="DIR", help="Local transcript directory")
    parser.add_argument("--model-dir", metavar="DIR", help="Use a prepared local MiniLM model")
    parser.add_argument("--offline", action="store_true", help="Always offline")
    parser.add_argument("--json", action="store_true", help="Print a versioned index report")
    parser.set_defaults(func=_run)
