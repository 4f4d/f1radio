# Prepare a local speech model

Use the base package to inspect checkpoints, search saved drafts, review text
or export captions. To generate new drafts, install FFmpeg on your PATH and
the optional Python dependencies in the same environment as f1radio.

```sh
python -m pip install "f1radio[transcribe]"
f1radio models doctor
f1radio models fetch base.en
f1radio models list --json
```

Package installation can require network access. Among the model and
recognition commands, only `models fetch NAME` contacts a server. It requests
one [official Whisper checkpoint](https://github.com/openai/whisper/blob/v20250625/whisper/__init__.py)
over HTTPS, refuses redirects and checks the pinned SHA-256 digest before
installing it. A verified checkpoint is reused. Audio, prompts and transcripts
stay on the machine. No hosted transcription account or API key is needed.

| Model | Language | Approximate file size |
| --- | --- | --- |
| `tiny.en` | English | 76 MB |
| `base.en` | English, default | 145 MB |
| `tiny` | Multilingual | 76 MB |
| `base` | Multilingual | 145 MB |

The default language is `en`. Choose a multilingual model for other
[Whisper language codes](https://github.com/openai/whisper/blob/v20250625/whisper/tokenizer.py)
such as `fr` or `es`. Memory use during recognition exceeds checkpoint size.
Use a short selection to compare results on your own recordings.

## Carry a model to an offline computer

Transfer the checkpoint, FFmpeg and matching Python packages separately.
A prepared computer can use a directory containing the original checkpoint
filenames directly, or copy and verify one local file.

```sh
f1radio models import base.en /media/usb/base.en.pt --model-dir ./models
f1radio models doctor --model-dir ./models --library ./library --json
f1radio transcribe race.json --model base.en --model-dir ./models --library ./library --offline
```

The model directory comes from `--model-dir`, then `F1RADIO_MODEL_DIR`, then
Whisper's shared cache at `$XDG_CACHE_HOME/whisper` or `~/.cache/whisper`.
Import and fetch use a temporary directory and a hard link within the destination
filesystem. On a filesystem without hard links, place the original
`NAME.pt` in the directory yourself and check it with `models list`.

- `models list` checks each supported file and prints the expected SHA-256.
  A missing or invalid checkpoint prevents a new recognition pass. Check the
  filename, contents and access permissions. Symbolic links are refused.
  Neither import nor fetch replaces an invalid file.
- `models doctor` also reports Python, FFmpeg, installed package versions,
  tokenizer and audio assets, SQLite FTS5, free space and write probes for
  models, session cache and transcript library. For absent directories it
  tests the nearest existing parent. The Python check covers f1radio's
  minimum version. These probes cannot guarantee compatible PyTorch binaries
  or a successful transcription. Search can scan records without FTS5.
- `f1radio models remove base.en --model-dir ./models --yes` deletes only the
  verified checkpoint. Check which directory you selected first. Other
  applications may use the same Whisper cache. Saved drafts and corrections
  remain in the transcript library.

## Recognize a selected clip in Python

```python
from f1radio.speech import WhisperEngine

engine = WhisperEngine("base.en", model_dir="./models", prompt="intermediates, pit lane")
source = clip.playback_source()  # A local clip from your timeline
if source is not None:
    captions, flags = engine.recognize(source)
    for cue in captions:
        print(cue.start, cue.end, cue.text)
    print(flags)
```

Reuse one engine across clips. The first recognition verifies the exact
checkpoint bytes before loading the optional backend. FFmpeg decodes local
MP3 audio to mono 16 kHz samples within the playback interval. Whisper runs
on CPU in FP32 with temperature zero, word timing enabled and no text carried
between windows. The prompt is optional. The settings record its SHA-256
digest, so avoid including secrets or private details. Prompts can influence
the draft itself.

For [session vocabulary and comparisons](vocabulary.md), the engine can
share one loaded model between variants. In Python,
`engine.variant(prompt="North, West.", beam_size=5)` returns another
recognizer with separate settings. Omitting `beam_size` keeps the default
decoder. A wider search can still make the same mistake.

Immediately after `engine.recognize(source)`, inspect
`engine.word_confidence` for pairs of `(Word, probability)`. These are
Whisper's estimates for validated word timings. Missing, invalid and
out-of-range values are omitted. Scores stay in memory on that engine
until the next recognition call. Saved transcript JSON keeps the original
word fields. Treat the scores as cues to listen, never as proof of accuracy.

Cue times start at zero in the chosen interval. The engine retains segment
captions and reports review flags. `digital_silence` means all PCM samples
were zero and inference was skipped. `no_speech` means no usable cue remained.
The recognizer drops punctuation-only output, which can occur on static.
`cue_clipped`, `invalid_segment_timing` and `invalid_word_timing` indicate
boundary or timing problems. `suspicious_repeat` marks repeated segments
or a short phrase repeated at least three times. Real radio calls can repeat.
Listen before accepting the wording, timing or speaker attribution.
[Whisper can invent text](https://github.com/openai/whisper/blob/main/model-card.md)
even without a flag. Only use recordings you have permission to process.
See the [media notice](../NOTICE).
