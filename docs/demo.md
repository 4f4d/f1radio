# Try five fictional radio calls offline

For real session data, start with `f1radio info 2025 Australia Race --source merged`.
The first lookup needs a connection. See the [Australian GP example](https://4f4d.github.io/f1radio/#races)
for the driver breakdown, missing laps and a search across 15 local recordings.

Run the demo with the base package in any terminal.

```sh
python -m pip install f1radio
f1radio demo
```

Once installed, the demo runs offline. It creates five fictional calls in a
temporary library, skips your cache and transcript library, and removes the
temporary files on exit. It needs no recordings, API keys or speech models.
Redirecting the output gives the same plain text.

## Why two results?

A [literal search](search.md) for `save fuel` finds “Save fuel into the
hairpin.” [Ranked search](ranked.md) also finds “Lift and coast through
six.” The built-in racing vocabulary connects both phrases to `fuel_saving`.

The [review queue](quality.md) puts two versions of one call first. One
says “Cancel the stop” and the other says “Cancel the stock”. Both remain
drafts. With real calls, listen to the recording before accepting a version.

The demo puts the two fuel calls in race order. BBB's “Lift and coast”
comes first, even though AAA's exact match ranked higher. Each selection
lasts 2.5 seconds, so the second caption starts at 2.5 seconds on the
[project clock](subtitles.md).

## Keep a copy

Choose a new directory. The command refuses existing files, directories
and symbolic links, including empty directories and dangling links.

```sh
f1radio demo --output radio-demo
f1radio search "save fuel" --semantic --library radio-demo/drafts
f1radio review --uncertain --library radio-demo/drafts
f1radio conversations --library radio-demo/drafts
f1radio project inspect radio-demo/fuel.json
```

The `drafts/` library contains six versions across five calls. The
[project](projects.md) in `fuel.json` holds the two ordered selections.
Open `fuel.srt` in a text editor to see the timings. To try a different
format and add a quarter-second gap, export a new WebVTT file.

```sh
f1radio subtitles radio-demo/fuel.json --library radio-demo/drafts \
  --clock project --gap 0.25 --format vtt -o radio-demo/spaced.vtt
```

To rebuild the cut from the two search results in Python, follow the
[integration example](integration.md#how-do-i-caption-fuel-saving-calls-in-race-order).
Reuse the saved library and skip the first command if you already created it.

## Explore in the terminal browser

```sh
python -m pip install 'f1radio[tui]'
f1radio demo --tui
```

[Speech](transcript-browser.md) opens with the literal result selected.
Press **F2** to find both fuel calls. Press **F3**, then **v**, to compare
the disputed word. Use the left and right arrows to switch versions and
**Esc** to return. **F4** shows both conversations. Press **Esc** from
Speech to quit.

This mode starts a fresh temporary library each time. Project file access
is disabled and there is no audio to play. Edits disappear when you quit.
Use `--output` in a separate run to keep the original example.
