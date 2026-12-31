# Install f1radio

Use Python 3.9 or later in a virtual environment. Pick one command below. Every option includes the CLI and Python library. You can add extras later by running another command in the same environment.

| What you want to do | Install |
| --- | --- |
| Run the demo, look up sessions, build replays or search existing transcripts | `python -m pip install f1radio` |
| Play whole MP3 clips from the CLI or Python | `python -m pip install "f1radio[playback]"` |
| Browse and review clips in the terminal, including whole-clip playback | `python -m pip install "f1radio[tui]"` |
| Transcribe local audio from the CLI | `python -m pip install "f1radio[transcribe]"` |
| Transcribe audio and browse the results in the terminal | `python -m pip install "f1radio[tui,transcribe]"` |
| Add MiniLM to ranked search | `python -m pip install "f1radio[semantic]"` |
| Install all user-facing Python extras | `python -m pip install "f1radio[all]"` |

Quote the entire package name with its brackets so shells such as zsh pass it to pip unchanged. Commas combine extras. Check the installation with `f1radio --version`.

The base package depends on `requests`, `thefuzz[speedup]` and `tqdm`. The terminal browser adds Textual and the same player used by `playback`, playsound3. The `all` extra combines `tui`, `transcribe` and `semantic`. For development tools, see [Contributing](../CONTRIBUTING.md).

## Already have transcripts?

The base package can [import SRT or WebVTT](review.md), edit captions, export subtitles and search offline. Point `--library` at your transcript directory or try the [fictional calls](demo.md) in a new directory.

```sh
f1radio demo --output radio-demo
f1radio search "save fuel" --library radio-demo/drafts
f1radio search "save fuel" --semantic --library radio-demo/drafts
```

The first search finds one call. The second finds two using built-in racing terms. Only [hybrid search](embeddings.md) needs the `semantic` extra (ONNX Runtime, tokenizers and NumPy) and separately prepared MiniLM files.

With `tui`, run `f1radio tui --offline --library radio-demo/drafts` and press **t** to search. For a temporary demo, run `f1radio demo --tui`.

## Transcribe and review local audio

The recognizer uses OpenAI Whisper and requires a compatible PyTorch build. Install FFmpeg and model files separately, including when you choose `[all]`. Put `ffmpeg` on your PATH for transcription. Add `ffplay` for transcript previews and bounded segments.

```sh
python -m pip install "f1radio[tui,transcribe]"
ffmpeg -version
ffplay -version
f1radio models doctor
f1radio models fetch base.en
```

The fetch command downloads the default English Whisper checkpoint. You can also [import a verified local checkpoint](models.md). Replace `race.json` with a timeline or project that has playable local audio.

```sh
f1radio transcribe race.json --offline --library drafts
f1radio tui --offline --library drafts
```

Press **t** to [review the drafts](transcript-browser.md). For CLI-only work, use the `transcribe` extra and run `f1radio transcript list --library drafts` after transcription.
