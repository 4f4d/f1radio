"""Local provider boundaries. These tests need no model or optional runtime."""

import hashlib
import sys
from types import SimpleNamespace

import pytest

from f1radio import MiniLM, embeddings


def fake(rows, dimension=2):
    return SimpleNamespace(dimension=dimension, key="local", encode=lambda texts: rows)


def test_normalize():
    assert embeddings.vectors(fake([[3, -4], [0, 2]]), ["A", "B"]) == [(0.6, -0.8), (0.0, 1.0)]
    assert embeddings.vectors(fake(None), []) == []


@pytest.mark.parametrize("rows", [
    None, [], [[1, 2], [2, 3]], ["12"], [[1]], [[True, 0]], [[0, 0]], [[1, "0"]],
    [[1, None]], [[float("inf"), 2]], [[float("nan"), 1]], [[1, 10 ** 500]],
])
def test_reject_bad_vectors(rows):
    with pytest.raises(ValueError):
        embeddings.vectors(fake(rows), ["A"])


@pytest.mark.parametrize("dim", [-1, 0, False, 1.0, 65537])
def test_reject_bad_dimension(dim):
    with pytest.raises(ValueError):
        embeddings.vectors(fake(None, dim), ["A"])


@pytest.mark.parametrize("texts", ["AB", b"A", ["A", 1]])
def test_reject_bad_input(texts):
    with pytest.raises(ValueError):
        embeddings.vectors(fake(None), texts)


def test_minilm_checks_before_loading(tmp_path, monkeypatch):
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    tok = tmp_path / "tokenizer.json"
    with pytest.raises(ValueError, match="Missing local"):
        MiniLM(tmp_path)
    tok.write_bytes(b"ok")
    with pytest.raises(ValueError, match="regular"):
        MiniLM(tmp_path)
    digest = hashlib.sha256(b"ok").hexdigest()
    monkeypatch.setattr(embeddings, "_ASSETS", {n: (2, digest) for n in ("tokenizer.json", "model.onnx")})
    folder = tmp_path / "onnx"
    folder.mkdir()
    model = folder / "model.onnx"
    model.write_bytes(b"no")
    with pytest.raises(ValueError, match="SHA-256"):
        MiniLM(tmp_path)
    model.write_bytes(b"ok")
    with pytest.raises(ValueError, match="semantic"):
        MiniLM(tmp_path)
    model.unlink()
    model.symlink_to(tok)
    with pytest.raises(ValueError, match="regular"):
        MiniLM(tmp_path)
