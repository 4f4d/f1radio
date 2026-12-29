# Use MiniLM on a disconnected machine

Start with [ranked search](ranked.md) without a model. The base package
can already find “lift and coast” when you ask for “fuel saving”. For
wording outside the racing vocabulary you can opt into **hybrid** ranking.
It adds a CPU similarity score to the same rules. Inspect the quote,
especially for negation or a change of plan.

## Prepare once

Use a machine with a compatible Python and ONNX Runtime wheel. The commands
below are explicit **online setup**. They download software and two public
model files. Your recordings, transcripts and queries are unnecessary for
this step. For an isolated machine, transfer the directory and compatible
Python wheels on disk. No API key, hosted database or paid service is needed.

```sh
python -m pip install 'f1radio[semantic]==2.0.0'
base=https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41
mkdir -p models/minilm
curl --fail --location "$base/onnx/model.onnx" -o models/minilm/model.onnx
curl --fail --location "$base/tokenizer.json" -o models/minilm/tokenizer.json
```

The [model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
describes this English sentence encoder and its Apache-2.0 license. f1radio
checks file sizes and SHA-256 before loading. Use regular files. An
`onnx/model.onnx` subdirectory is also accepted.

| Asset | Bytes | SHA-256 |
| --- | ---: | --- |
| [model.onnx](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/onnx/model.onnx) | 90405214 | `6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452` |
| [tokenizer.json](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/tokenizer.json) | 466247 | `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037` |

## Work offline

Use the same model directory for `index`, `search --semantic`, `similar`,
`tui` and `benchmark`. On `transcribe` and `models`, `--model-dir` selects
[Whisper checkpoints](models.md) instead. The two models serve different tasks.

```sh
f1radio index update --library drafts --model-dir models/minilm --offline
f1radio search 'stopped receiving sensor data' --semantic --model-dir models/minilm --library drafts
f1radio tui --offline --model-dir models/minilm --library drafts
```

Missing files, different hashes or absent dependencies fail locally. Omit
`--model-dir` for the built-in rules. No background process, automatic
download, remote model code or network fallback is used. The private
[SQLite index](index.md) contains text as well as vectors.

## Python

```python
from f1radio import MiniLM, TranscriptStore, ranked_search

model = MiniLM("models/minilm")
for hit in ranked_search("save fuel", store=TranscriptStore("drafts"), embedder=model):
    print(hit.backend, hit.reasons, hit.text)
```

Reuse the encoder instance for multiple queries. MiniLM truncates inputs
to 256 tokens, averages non-padding tokens and produces 384 coordinates.
The ranking layer normalizes each vector. A compatible `Embedder` provides
a stable string `key`, a positive integer `dimension` and synchronous
`encode(texts)` returning one finite nonzero vector per text, in order.
Change the key whenever weights, pooling, tokenization or preprocessing
changes. Third-party encoders receive the actual text and run in your
process. Use trusted local code to stay offline.

Compare both backends on your own [labelled queries](benchmark.md).
Similarity can miss paraphrases or rank an unrelated instruction highly.
