# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Local sentence encoders. No hub client, model discovery or remote code."""

from __future__ import annotations

import hashlib
import math
import os
import stat
from numbers import Real
from pathlib import Path
from typing import Protocol, Sequence

# sentence-transformers/all-MiniLM-L6-v2 at this exact revision. The ONNX
# graph is self-contained. Give the runtime only the bytes we verified.
_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
_ASSETS = {
    "model.onnx": (90405214, "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"),
    "tokenizer.json": (466247, "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"),
}


class Embedder(Protocol):
    """A synchronous local encoder. Change key whenever its output space changes."""

    key: str
    dimension: int

    def encode(self, texts: list[str]) -> Sequence[Sequence[float]]:
        """Return one nonzero vector per input in the same order."""
        ...


def vectors(embedder: Embedder, texts: Sequence[str]) -> list[tuple[float, ...]]:
    """Validate extension output before using it for ranking or persistent storage."""
    dimension = embedder.dimension
    if type(dimension) is not int or not 0 < dimension <= 65536:
        raise ValueError("Expected an embedding dimension between 1 and 65536")
    if isinstance(texts, (str, bytes)) or any(not isinstance(t, str) for t in texts):
        raise ValueError("Supply a sequence of texts")
    if not texts:
        return []
    rows = embedder.encode(list(texts))
    result = []
    try:
        if len(rows) != len(texts):
            raise ValueError("Encoder returned the wrong number of vectors")
        for row in rows:
            if (len(row) != dimension or isinstance(row, (str, bytes, bytearray))
                    or any(isinstance(x, bool) or not isinstance(x, Real) for x in row)):
                raise ValueError("Encoder returned invalid coordinates or dimension")
            norm = math.hypot(*row)
            if not math.isfinite(norm) or norm == 0:
                raise ValueError("Encoder must return finite nonzero vectors")
            result.append(tuple(float(x) / norm for x in row))
    except (TypeError, OverflowError) as error:
        raise ValueError("Invalid embedding vector") from error
    return result


def _asset(file: Path) -> bytes:
    size, expected = _ASSETS[file.name]
    try:
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size or file.parent.is_symlink():
            raise ValueError(f"Expected a regular {file.name} of {size} bytes")
        with file.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("Embedding file changed while opening")
            raw = stream.read(size + 1)
    except FileNotFoundError as error:
        raise ValueError(f"Missing local MiniLM {file.name}. Supply a prepared --model-dir "
                         "or omit it for racing vocabulary search") from error
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Incorrect SHA-256 for MiniLM {file.name}")
    return raw


class MiniLM:
    """English all-MiniLM-L6-v2 on CPU, loaded from a verified local directory."""

    dimension = 384
    key = f"all-MiniLM-L6-v2:{_REVISION}:onnx-f32:mean-256:v1"

    def __init__(self, model_dir):
        directory = Path(model_dir).expanduser()
        if directory.is_symlink():
            raise ValueError("Choose a regular local MiniLM model directory")
        model = directory / "model.onnx"
        if not model.exists() and not model.is_symlink() and (directory / "onnx").is_dir():
            model = directory / "onnx" / "model.onnx"
        tokenizer = _asset(directory / "tokenizer.json")
        graph = _asset(model)
        try:
            import numpy
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except (ImportError, OSError, RuntimeError) as error:
            raise ValueError("Install f1radio[semantic] for local MiniLM embeddings") from error

        self._np = numpy
        self._tokens = Tokenizer.from_str(tokenizer.decode("utf-8"))
        self._tokens.enable_truncation(max_length=256)
        self._tokens.enable_padding(pad_id=0, pad_token="[PAD]")
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self._session = ort.InferenceSession(graph, sess_options=options, providers=["CPUExecutionProvider"])

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Mean-pool non-padding tokens in bounded batches. vectors() normalizes for cosine."""
        np = self._np
        results = []
        for offset in range(0, len(texts), 32):
            batch = self._tokens.encode_batch(texts[offset:offset + 32])
            mask = np.asarray([s.attention_mask for s in batch], dtype=np.int64)
            inputs = {
                "input_ids": np.asarray([s.ids for s in batch], dtype=np.int64),
                "token_type_ids": np.asarray([s.type_ids for s in batch], dtype=np.int64),
                "attention_mask": mask,
            }
            (hidden,) = self._session.run(["last_hidden_state"], inputs)
            weights = mask[:, :, None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
            results.extend(pooled.tolist())
        return results
