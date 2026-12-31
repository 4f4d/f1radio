# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Score local drafts and ranked results against manually labelled JSON."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter
from typing import Optional

from f1radio.transcripts import TranscriptStore, read_json

_COMMANDS = {"pit_in", "stay_out", "cancel_stop", "conditional_pit", "conditional_stay_out"}
_SMALL = {word: str(n) for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split()
)}
_TENS = {word: str(n * 10) for n, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2
)}


def _tokens(text):
    """Keep decimal points and normalize common spoken English lap counts."""
    if not isinstance(text, str):
        raise ValueError("Expected text in benchmark fixture")
    words = re.findall(r"\d+\.\d+|[^\W_]+", unicodedata.normalize("NFC", text).casefold())
    result = []
    for word in words:
        digit = _SMALL.get(word)
        if result and result[-1] in _TENS and digit and 1 <= int(digit) <= 9:
            result[-1] = _TENS[result[-1]][0] + digit
        else:
            result.append(digit or word)
    return tuple(_TENS.get(word, word) for word in result)


def _label(text):
    tokens = _tokens(text)
    if not tokens:
        raise ValueError("Expected a label with at least one letter or digit")
    return tokens


def _list(row, key):
    value = row.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"Expected an array for {key}")
    return value


def _labels(row, key):
    labels = [_label(text) for text in _list(row, key)]
    if len(set(labels)) != len(labels):
        raise ValueError(f"Duplicate {key} label")
    return labels


def _contains(words, phrase):
    return any(words[i:i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def _mentions(words, names):
    found = Counter()
    i = 0
    while i < len(words):
        for name in names.get(words[i], ()):
            if words[i:i + len(name)] == name:
                found[name] += 1
                i += len(name)
                break
        else:
            i += 1
    return found


def _edits(left, right):
    """Minimum insertions, deletions and substitutions at word boundaries."""
    if left == right:
        return 0
    if not left or not right:
        return len(left) + len(right)
    if len(left) * len(right) > 4_000_000:
        raise ValueError("Split long benchmark speech rows into shorter calls")
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, word in enumerate(left, 1):
        current = [i]
        for j, other in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[-1] + 1,
                               previous[j - 1] + (word != other)))
        previous = current
    return previous[-1]


def _ratio(count, total):
    return count / total if total else None


def _compare(metric, expected, actual):
    metric["expected"] += sum(expected.values())
    metric["correct"] += sum((expected & actual).values())
    metric["insertions"] += sum((actual - expected).values())


def _commands(row):
    labels = _list(row, "commands")
    if any(not isinstance(label, str) or label not in _COMMANDS for label in labels):
        raise ValueError("Invalid pit command label")
    if len(set(labels)) != len(labels):
        raise ValueError("Duplicate pit command label")
    return set(labels)


def _detected(text):
    from f1radio.strategy import concepts

    return _COMMANDS.intersection(concepts(text))


def _reversed(expected, actual):
    out = {"stay_out", "cancel_stop"}
    return bool(("pit_in" in expected and not expected & out and actual & out)
                or (expected & out and "pit_in" not in expected and "pit_in" in actual))


def _record(store, identifier):
    if isinstance(identifier, str):
        try:
            return store.get(identifier)
        except KeyError:
            pass
    raise ValueError("Expected an existing transcript or unique clip ID")


def _speech(rows, names, store):
    report = dict(samples=len(rows), exact=0, edit_words=0, reference_words=0,
                  names=dict(correct=0, expected=0, insertions=0),
                  numbers=dict(correct=0, expected=0, insertions=0),
                  phrases=dict(correct=0, expected=0), commands=dict(correct=0, expected=0, reversed=0))
    for row in rows:
        if (not isinstance(row, dict) or "reference" not in row
                or row.keys() - {"id", "text", "reference", "commands", "phrases"}
                or ("id" in row) == ("text" in row)):
            raise ValueError("Each speech row needs reference and exactly one of id or text")
        if "id" in row:
            record = _record(store, row["id"])
            text = " ".join(cue.text for cue in record.draft)
        else:
            text = row["text"]
        expected, actual = _tokens(row["reference"]), _tokens(text)
        report["exact"] += expected == actual
        report["reference_words"] += len(expected)
        report["edit_words"] += _edits(expected, actual)
        _compare(report["names"], _mentions(expected, names), _mentions(actual, names))
        _compare(report["numbers"],
                 Counter(w for w in expected if re.fullmatch(r"\d+(?:\.\d+)?", w)),
                 Counter(w for w in actual if re.fullmatch(r"\d+(?:\.\d+)?", w)))
        for phrase in _labels(row, "phrases"):
            if not _contains(expected, phrase):
                raise ValueError("Expected phrase missing from reference")
            report["phrases"]["expected"] += 1
            report["phrases"]["correct"] += _contains(actual, phrase)
        if "commands" in row:
            labels, detected = _commands(row), _detected(text)
            report["commands"]["expected"] += 1
            report["commands"]["correct"] += labels == detected
            report["commands"]["reversed"] += _reversed(labels, detected)
    for key in ("names", "numbers"):
        metric = report[key]
        metric["recall"] = _ratio(metric["correct"], metric["expected"])
        metric["precision"] = _ratio(metric["correct"], metric["correct"] + metric["insertions"])
    return report


def _category(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("Expected a nonempty category label")
    tokens = _label(value)
    if len(tokens) > 8:
        raise ValueError("Category labels may contain at most eight words")
    return " ".join(tokens)


def _retrieval(rows, store, embedder, vocab_language, dictionary):
    report = dict(answerable=0, top_1=0, top_3=0, no_answer=0, false_positives=0,
                  reversed_top_1=0, categories={})
    if rows and not store.all():
        raise ValueError("Query benchmarks require a populated local transcript library")
    for row in rows:
        if (not isinstance(row, dict) or "query" not in row
                or row.keys() - {"query", "id", "text", "no_answer", "commands", "category"}
                or len(row.keys() & {"id", "text", "no_answer"}) != 1
                or ("no_answer" in row and (row["no_answer"] is not True or "commands" in row
                                            or "category" in row))):
            raise ValueError("Each query needs exactly one of id, text or no_answer=true")
        _label(row["query"])
        labels = _commands(row)
        category = _category(row["category"]) if "category" in row else None
        if category is not None:
            report["categories"].setdefault(
                category, dict(answerable=0, top_1=0, top_3=0)
            )["answerable"] += 1
        target = _record(store, row["id"]).transcript_id if "id" in row else None
        phrase = _label(row["text"]) if "text" in row else None
        from f1radio.ranked import ranked_search

        hits = ranked_search(row["query"], store=store, embedder=embedder, limit=3,
                             vocab_language=vocab_language, dictionary=dictionary)
        if "no_answer" in row:
            report["no_answer"] += 1
            report["false_positives"] += bool(hits)
            continue
        report["answerable"] += 1
        if hits and labels:
            report["reversed_top_1"] += _reversed(labels, _detected(hits[0].text))
        for rank, hit in enumerate(hits, 1):
            if target is not None:
                match = hit.transcript.transcript_id == target
            else:
                match = _contains(_tokens(hit.text), phrase)
            if match:
                report["top_1"] += rank == 1
                report["top_3"] += 1
                if category is not None:
                    report["categories"][category]["top_1"] += rank == 1
                    report["categories"][category]["top_3"] += 1
                break
    for metric in report["categories"].values():
        metric["recall_at_3"] = _ratio(metric["top_3"], metric["answerable"])
    report["recall_at_3"] = _ratio(report["top_3"], report["answerable"])
    report["false_positive_rate"] = _ratio(report["false_positives"], report["no_answer"])
    return report


def _timing(rows, store):
    """Summarize stored draft timing coverage, without judging alignment accuracy."""
    records = [_record(store, row["id"]) for row in rows if isinstance(row, dict) and "id" in row]
    if not records:
        return dict(transcripts=0, words=0, timed_words=0, coverage=None, recovered=0, unresolved=0)
    words = timed = recovered = unresolved = 0
    for record in records:
        for cue in record.draft:
            count = len(_tokens(cue.text))
            words += count
            if cue.words:  # Validation requires the entire cue text to be aligned.
                timed += count
        recovered += "word_timing_recovered" in record.flags
        unresolved += "invalid_word_timing" in record.flags
    return dict(transcripts=len(records), words=words, timed_words=timed,
                coverage=_ratio(timed, words), recovered=recovered, unresolved=unresolved)


def _storage(store, backend, queries):
    directory = store.directory
    if directory.is_symlink():
        raise ValueError("Choose a transcript library without symbolic links")
    files = [path for path in directory.glob("f1t1_*.json")
             if re.fullmatch(r"f1t1_[0-9a-f]{64}\.json", path.name)]
    if queries:
        files.append(directory / f".f1radio-{backend}.sqlite3")
    return sum(path.stat().st_size for path in files if not path.is_symlink() and path.is_file())


def run_benchmark(fixture, *, store: Optional[TranscriptStore] = None, embedder=None,
                  vocab_language=None, dictionary=None) -> dict:
    """Measure saved drafts and ranked search locally. See docs/benchmark.md for labels."""
    started = time.perf_counter()
    data = read_json(fixture)
    if not isinstance(data, dict) or data.keys() - {"names", "speech", "queries"}:
        raise ValueError("Expected a benchmark object with speech or queries")
    speech, queries = _list(data, "speech"), _list(data, "queries")
    if not speech and not queries:
        raise ValueError("Supply at least one speech or query row")
    names = {}
    for label in sorted(_labels(data, "names"), key=len, reverse=True):
        names.setdefault(label[0], []).append(label)
    library = store if store is not None else TranscriptStore()
    backend = "hybrid" if embedder is not None else "rules"
    scores = _speech(speech, names, library)
    scores["word_error_rate"] = _ratio(scores["edit_words"], scores["reference_words"])
    results = _retrieval(queries, library, embedder, vocab_language, dictionary)
    timing = _timing(speech, library)
    used = queries or any("id" in row for row in speech)
    storage = _storage(library, backend, queries) if used else 0
    return dict(schema_version=2, kind="benchmark", backend=backend,
                elapsed_seconds=time.perf_counter() - started, storage_bytes=storage,
                speech=scores, retrieval=results, timing=timing)


def _run(args):
    from f1radio.cli import _text
    from f1radio.search import _vocabulary_args

    embedder = None
    if args.model_dir is not None:
        from f1radio.embeddings import MiniLM

        embedder = MiniLM(args.model_dir)
    report = run_benchmark(args.fixture, store=TranscriptStore(args.library), embedder=embedder,
                           **_vocabulary_args(args))
    if args.json:
        print(json.dumps(report, allow_nan=False))
        return

    def rate(value):
        return "n/a" if value is None else f"{value:.1%}"

    speech, retrieval = report["speech"], report["retrieval"]
    if speech["samples"]:
        print(_text(f"Exact drafts {speech['exact']}/{speech['samples']}, "
                    f"{speech['edit_words']} edits for {speech['reference_words']} reference words "
                    f"(WER {rate(speech['word_error_rate'])})"))
        for key in ("names", "numbers"):
            metric = speech[key]
            print(_text(f"{key.title()}  precision {rate(metric['precision'])}, "
                        f"recall {rate(metric['recall'])}, insertions {metric['insertions']}"))
        phrases, commands = speech["phrases"], speech["commands"]
        print(_text(f"Phrases {phrases['correct']}/{phrases['expected']}, "
                    f"pit commands {commands['correct']}/{commands['expected']}, "
                    f"reversed {commands['reversed']}"))
    if retrieval["categories"]:
        for category, metric in sorted(retrieval["categories"].items()):
            print(_text(f"Category {category}  top 1 {metric['top_1']}/{metric['answerable']}, "
                        f"recall at 3 {rate(metric['recall_at_3'])}"))
    if retrieval["answerable"] or retrieval["no_answer"]:
        print(_text(f"{report['backend']}  top 1 {retrieval['top_1']}/{retrieval['answerable']}, "
                    f"recall at 3 {rate(retrieval['recall_at_3'])}, "
                    f"reversed first results {retrieval['reversed_top_1']}"))
        print(_text(f"No-answer false positives {retrieval['false_positives']}/{retrieval['no_answer']} "
                    f"({rate(retrieval['false_positive_rate'])})"))
    timing = report["timing"]
    if timing["transcripts"]:
        print(_text(f"Word timing coverage {timing['timed_words']}/{timing['words']} "
                    f"({rate(timing['coverage'])}), recovered {timing['recovered']}, "
                    f"unresolved {timing['unresolved']}"))
    print(_text(f"Scoring {report['elapsed_seconds']:.3f}s, storage {report['storage_bytes']} bytes"))


def register_commands(subparsers):
    from f1radio.search import _vocabulary_options

    parser = subparsers.add_parser("benchmark", help="Score local drafts and ranked search offline")
    _vocabulary_options(parser)
    parser.add_argument("fixture", metavar="FILE", help="Manually annotated benchmark JSON")
    parser.add_argument("--library", metavar="DIR", help="Local transcript directory")
    parser.add_argument("--model-dir", metavar="DIR", help="Prepared local embedding model for retrieval")
    parser.add_argument("--json", action="store_true", help="Write a versioned benchmark report")
    parser.set_defaults(func=_run)
