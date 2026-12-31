# f1radio

[![Tests](https://github.com/4f4d/f1radio/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/4f4d/f1radio/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/f1radio?color=284f57)](https://pypi.org/project/f1radio/)
[![Python](https://img.shields.io/pypi/pyversions/f1radio?color=284f57)](https://pypi.org/project/f1radio/)

Search F1 team radio in a terminal or from Python. Find selected calls from a race, search local transcripts and export timed captions for a replay.

[Try a search](https://4f4d.github.io/f1radio/#demo) · [Install options](https://github.com/4f4d/f1radio/blob/main/docs/installation.md) · [User guide](https://github.com/4f4d/f1radio/blob/main/docs/usage.md) · [Python integration](https://github.com/4f4d/f1radio/blob/main/docs/integration.md) · [Releases](https://github.com/4f4d/f1radio/releases)

[![Watch Forecast, a 50-second f1radio walkthrough](https://raw.githubusercontent.com/4f4d/f1radio/main/site/films/banner.jpg)](https://4f4d.github.io/f1radio/films.html#forecast)

A driver asks to pit. What did the engineer say 90 seconds earlier? [Forecast (0:50)](https://4f4d.github.io/f1radio/films.html#forecast) shows how to find both calls in the terminal and export subtitles and an edit list. The walkthrough uses fictional radio and includes English captions and a transcript.

## Try it offline

Use Python 3.9 or later in a virtual environment.

```sh
python -m pip install f1radio
f1radio demo
```

The demo searches five fictional calls. A literal search for **save fuel** finds one. The built-in racing vocabulary finds a second.

```text
AAA  Save fuel into the hairpin.
BBB  Lift and coast through six.
```

After installation this runs offline, with no audio, account or model files. The demo removes its temporary library on exit.

[![Ranked search in the f1radio terminal showing both fuel-saving calls.](https://raw.githubusercontent.com/4f4d/f1radio/main/site/assets/terminal.png)](https://4f4d.github.io/f1radio/#demo)

### Open Radio Studio

Run `f1radio studio` to work with files on your computer. Open a timeline with
`f1radio studio --file race.json` or select MP3s in the browser. Keep the terminal
open while you edit. Press Ctrl+C to stop the local server.

For a historical race, start with a metadata lookup. Download recordings only
when you have permission to use them.

```sh
f1radio studio --year 2025 --race Australia --driver NOR --source merged
```

[Local Studio guide](https://github.com/4f4d/f1radio/blob/main/docs/studio.md) · [Try the six-call sample](https://4f4d.github.io/f1radio/studio.html?demo=1) · [Race Replay](https://4f4d.github.io/f1radio/replay.html)

### Which install do I need?

The base package includes the CLI, Python library, transcript search and subtitle export. Extras add dependencies to that same installation. You can add them later.

| Task | Command |
| --- | --- |
| Open the keyboard-driven browser and play local clips | `python -m pip install "f1radio[tui]"` |
| Transcribe local recordings with Whisper | `python -m pip install "f1radio[transcribe]"` |
| Do both | `python -m pip install "f1radio[tui,transcribe]"` |

With `tui` installed, run `f1radio demo --tui`. Press **F2** to compare searches, **F3** then **v** to compare drafts, or **F4** to group exchanges across cars. The [demo](https://github.com/4f4d/f1radio/blob/main/docs/demo.md) is silent.

Transcription needs FFmpeg and a local checkpoint. The `--semantic` flag works with the base package. The `semantic` extra adds optional MiniLM support. See [all extras and model setup](https://github.com/4f4d/f1radio/blob/main/docs/installation.md).

## Which calls were published in Melbourne?

```sh
f1radio availability 2025 Australia Race
f1radio info 2025 Australia Race --source merged
```

The first lookup needs a connection. Both commands fetch metadata only. On 29 December 2026, [OpenF1](https://openf1.org/docs/#team-radio) and [F1Archive](https://f1archive.org/docs) listed the same 20 recordings from the **2025 Australian Grand Prix**. The merged index counts each once.

| Driver | NOR | LEC | ANT | HAM | TSU | SAI | VER |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Published calls | 8 | 3 | 3 | 3 | 1 | 1 | 1 |
| With a lap number | 6 | 2 | 2 | 3 | 0 | 0 | 1 |

In a separate check of 15 local recordings, **rain expected** matched two draft transcripts. The earlier forecast played down the chance of rain. The later one warned it was close. [See the timestamps and reproduce the counts](https://4f4d.github.io/f1radio/#races).

Both providers publish a selection of calls. Coverage can change. [Check availability](https://github.com/4f4d/f1radio/blob/main/docs/availability.md) before planning a replay. A published time can lag the speech. Use [replay anchors](https://github.com/4f4d/f1radio/blob/main/docs/synchronization.md) for precise alignment.

## Turn a search into subtitles

Save the demo to a **new** directory. This keeps the drafts, a two-call project and `fuel.srt`.

```sh
f1radio demo --output radio-demo
f1radio search "save fuel" --semantic --library radio-demo/drafts
f1radio project inspect radio-demo/fuel.json
```

The exact match ranks first, but the other call came five seconds earlier. Inspect both publication times in Python.

```python
from f1radio import TranscriptStore, ranked_search

store = TranscriptStore("radio-demo/drafts")
hits = ranked_search("save fuel", store=store)
for hit in sorted(hits, key=lambda hit: hit.marker_utc):
    print(hit.marker_utc.time(), hit.transcript.entry.driver, hit.text)
```

```text
12:00:44 BBB Lift and coast through six.
12:00:49 AAA Save fuel into the hairpin.
```

[Run the full Python example](https://github.com/4f4d/f1radio/blob/main/docs/integration.md#how-do-i-caption-fuel-saving-calls-in-race-order) to build the project, subtitles and an edit list in race order. The two trimmed selections play back to back, so the second caption starts at **2.5 seconds**. [Preview the five-second cut](https://4f4d.github.io/f1radio/#captions).

Searching for `rain` can also surface “standing water”. The terminal explains why a call matched. A forecast search stays separate. Try [team dictionaries and multilingual phrases](https://github.com/4f4d/f1radio/blob/main/docs/ranked.md#other-languages-and-team-phrases) or [measure results on your own library](https://github.com/4f4d/f1radio/blob/main/docs/benchmark.md).

For your own material, [transcribe local audio](https://github.com/4f4d/f1radio/blob/main/docs/transcription.md) or [import captions](https://github.com/4f4d/f1radio/blob/main/docs/review.md). Check the wording against the recording before [exporting SRT or WebVTT](https://github.com/4f4d/f1radio/blob/main/docs/subtitles.md).

## Data and contributions

This unofficial project is independent of Formula 1. The [Apache 2.0 license](https://github.com/4f4d/f1radio/blob/main/LICENSE) covers the code. Recordings and source data have separate rights. See the [media notice](https://github.com/4f4d/f1radio/blob/main/NOTICE) before sharing material.

[Good first issues](https://github.com/4f4d/f1radio/labels/good%20first%20issue) · [Contribution guide](https://github.com/4f4d/f1radio/blob/main/CONTRIBUTING.md) · [Report a bug or suggest a feature](https://github.com/4f4d/f1radio/issues/new/choose)
