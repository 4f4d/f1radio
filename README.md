# f1radio

[![Tests](https://github.com/4f4d/f1radio/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/4f4d/f1radio/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/f1radio?color=284f57)](https://pypi.org/project/f1radio/)
[![Python](https://img.shields.io/pypi/pyversions/f1radio?color=284f57)](https://pypi.org/project/f1radio/)

Search F1 team radio from a terminal or Python. Find a call by its wording or meaning, check what happened on that lap and export timed captions for a replay.

[Australian GP example](https://4f4d.github.io/f1radio/) · [User guide](https://github.com/4f4d/f1radio/blob/main/docs/usage.md) · [Python integration](https://github.com/4f4d/f1radio/blob/main/docs/integration.md) · [Release notes](https://github.com/4f4d/f1radio/releases)

## Who was on the radio in Melbourne?

```sh
python -m pip install --upgrade f1radio
f1radio info 2025 Australia Race --source merged
```

At the **2025 Australian Grand Prix**, OpenF1 and F1Archive each listed 20 calls. All 20 overlapped. Merging the indexes gave seven drivers and 20 distinct recordings.

| Driver | NOR | LEC | ANT | HAM | TSU | SAI | VER |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Published calls | 8 | 3 | 3 | 3 | 1 | 1 | 1 |
| With a lap number | 6 | 2 | 2 | 3 | 0 | 0 | 1 |

In a separate check on 15 local recordings, searching the drafts for **rain expected** found two calls. The earlier forecast on Norris’s channel downplayed rain. The later one on Leclerc’s channel predicted it. Both matched the words, so it’s worth listening before using either clip.

[Reproduce the counts and see how we checked the drafts](https://4f4d.github.io/f1radio/#races). The counts are a snapshot of published radio, checked 29 December 2026. The first lookup needs a connection and fetches metadata only.

## Try search offline

```sh
f1radio demo
```

The demo uses five fictional calls. A literal search for **save fuel** finds one. The built-in racing vocabulary also finds **lift and coast through six**. You can try it without audio, model weights, an API key or an existing library.

[![Two fictional calls in the terminal. Ranked search matches both “Save fuel into the hairpin” and “Lift and coast through six”.](https://raw.githubusercontent.com/4f4d/f1radio/main/site/assets/terminal.png)](https://4f4d.github.io/f1radio/#demo)

For the keyboard-driven browser, install the optional terminal extra.

```sh
python -m pip install --upgrade 'f1radio[tui]'
f1radio demo --tui
```

Press **F2** to switch search modes, **F3** to inspect uncertain calls or **F4** to group calls across cars. See the [demo guide](https://github.com/4f4d/f1radio/blob/main/docs/demo.md).

## Three ways to use f1radio

### Find radio from a race

```sh
f1radio availability 2025 Australia Race
f1radio tui 2025 Australia Race --source merged
```

The first command compares historical indexes online without downloading audio. The second opens the terminal browser with the `tui` extra. [OpenF1](https://openf1.org/docs/#team-radio) and [F1Archive](https://f1archive.org/docs) provide selected recordings. Coverage varies by session. See [availability](https://github.com/4f4d/f1radio/blob/main/docs/availability.md) for offline cache checks.

### Build a subtitled cut

```sh
f1radio demo --output radio-demo
f1radio search "save fuel" --semantic --library radio-demo/drafts
f1radio project inspect radio-demo/fuel.json
```

Open `radio-demo/fuel.srt` to see both calls on the project clock. For your own material, [transcribe local audio](https://github.com/4f4d/f1radio/blob/main/docs/transcription.md) or [import captions](https://github.com/4f4d/f1radio/blob/main/docs/review.md). Check the draft before sharing it. [Subtitle export](https://github.com/4f4d/f1radio/blob/main/docs/subtitles.md) supports SRT and WebVTT.

### Connect a replay or analysis tool

Use the same demo folder from Python.

```python
from f1radio import TranscriptStore, ranked_search

store = TranscriptStore("radio-demo/drafts")
for hit in ranked_search("save fuel", store=store):
    print(hit.marker_utc, hit.transcript.entry.driver, hit.text)
```

[Frame queries](https://github.com/4f4d/f1radio/blob/main/docs/queries.md) preserve simultaneous markers. A published time can lag the actual speech. Use [explicit replay anchors](https://github.com/4f4d/f1radio/blob/main/docs/synchronization.md) for precise alignment.

## Data and contributions

The [Apache 2.0 license](https://github.com/4f4d/f1radio/blob/main/LICENSE) covers the code. This unofficial project is independent of Formula 1. Recordings are separate and subject to their own rights. Read the [media notice](https://github.com/4f4d/f1radio/blob/main/NOTICE) before sharing material.

[Good first issues](https://github.com/4f4d/f1radio/labels/good%20first%20issue) · [Contribution guide](https://github.com/4f4d/f1radio/blob/main/CONTRIBUTING.md) · [Report a bug or suggest a feature](https://github.com/4f4d/f1radio/issues/new/choose)
