# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Exercise local ASR boundaries without downloading or importing Whisper."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import responses

from f1radio import speech
from f1radio.models import PlaybackSource

WEIGHTS = b"synthetic model"
DIGEST = hashlib.sha256(WEIGHTS).hexdigest()
URL = f"https://openaipublic.azureedge.net/main/whisper/models/{DIGEST}/base.en.pt"


@pytest.fixture
def models(tmp_path, monkeypatch):
    root = tmp_path / "checkpoints"
    monkeypatch.setenv("F1RADIO_MODEL_DIR", str(root))
    monkeypatch.setitem(speech._SHA256, "base.en", DIGEST)
    return root


@pytest.fixture
def local(models, tmp_path):
    models.mkdir()
    (models / "base.en.pt").write_bytes(WEIGHTS)
    path = tmp_path / "synthetic.mp3"
    path.write_bytes((bytes.fromhex("fffb9000") + bytes(413)) * 100)
    return PlaybackSource(str(path), 1.7, 1.85)


def _command(*argv):
    parser = argparse.ArgumentParser()
    speech.register_commands(parser.add_subparsers())
    args = parser.parse_args(["models", *argv])
    args.func(args)


def test_cache_identity_is_cheap_and_private(models, monkeypatch):
    monkeypatch.setattr(speech, "_version", lambda name: "20250625")
    monkeypatch.setattr(speech, "_checkpoint", lambda *a: pytest.fail("read checkpoint"))
    monkeypatch.setattr(speech, "_load", lambda *a: pytest.fail("loaded model"))
    engine = speech.WhisperEngine(prompt="private strategy")
    assert engine.model == "base.en" and engine.language == "en"
    assert "20250625" in engine.backend and DIGEST in engine.settings
    assert "private strategy" not in engine.settings
    assert engine.settings != speech.WhisperEngine().settings
    assert not models.exists()
    with pytest.raises(ValueError, match="English"):
        speech.WhisperEngine(language="fr")
    assert speech.WhisperEngine("tiny", "fr").language == "fr"
    with pytest.raises(ValueError, match="supported"):
        speech.WhisperEngine("../../arbitrary")


@responses.activate
def test_missing_and_corrupt_fail_before_runtime_or_decoder(models, monkeypatch):
    engine = speech.WhisperEngine()
    monkeypatch.setattr(speech, "_decode", lambda *a: pytest.fail("decoded"))
    monkeypatch.setattr(speech, "_load", lambda *a: pytest.fail("loaded"))
    with pytest.raises(ValueError, match="models fetch base.en"):
        engine.recognize(PlaybackSource("missing"))
    models.mkdir()
    (models / "base.en.pt").write_bytes(b"untrusted")
    with pytest.raises(ValueError, match="SHA-256"):
        engine.recognize(PlaybackSource("missing"))
    with pytest.raises(ValueError, match="replace"):
        _command("fetch", "base.en")
    with pytest.raises(ValueError, match="verified"):
        _command("remove", "base.en", "--yes")
    assert (models / "base.en.pt").read_bytes() == b"untrusted"
    assert not responses.calls


@responses.activate
def test_fetch_verifies_and_reuses(models, capsys):
    responses.get(URL, body=WEIGHTS)
    _command("fetch", "base.en", "--json")
    report = json.loads(capsys.readouterr().out)
    assert report["models"][0]["status"] == "verified"
    assert (models / "base.en.pt").read_bytes() == WEIGHTS
    _command("fetch", "base.en")
    assert len(responses.calls) == 1


@responses.activate
def test_fetch_rejects_redirect_or_bad_digest(models):
    responses.get(URL, status=302, headers={"Location": "http://example.test/wrong"})
    responses.get(URL, body=b"bad")
    with pytest.raises(ValueError, match="302"):
        _command("fetch", "base.en")
    with pytest.raises(ValueError, match="SHA-256"):
        _command("fetch", "base.en")
    assert len(responses.calls) == 2
    assert not list(models.iterdir())


@responses.activate
def test_offline_import_inspect_and_confirmed_remove(tmp_path, models, capsys):
    file = tmp_path / "portable.pt"
    file.write_bytes(WEIGHTS)
    _command("import", "base.en", str(file), "--model-dir", str(models), "--json")
    _command("list", "--json")
    output = capsys.readouterr().out
    assert str(tmp_path) not in output and not responses.calls
    assert json.loads(output.splitlines()[-1])["models"][1]["sha256"] == DIGEST
    with pytest.raises(SystemExit):
        _command("remove", "base.en")
    assert (models / "base.en.pt").read_bytes() == WEIGHTS
    _command("remove", "base.en", "--yes")
    assert file.read_bytes() == WEIGHTS and not list(models.iterdir())


def test_refuse_linked_checkpoint(tmp_path, models):
    file = tmp_path / "elsewhere"
    file.write_bytes(WEIGHTS)
    models.mkdir()
    link = models / "base.en.pt"
    try:
        link.symlink_to(file)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError, match="verified"):
        _command("remove", "base.en", "--yes")
    assert link.is_symlink() and file.read_bytes() == WEIGHTS


def test_doctor_without_tools(tmp_path, models, capsys, monkeypatch):
    monkeypatch.setattr(speech.shutil, "which", lambda name: None)
    monkeypatch.setattr(speech, "_version", lambda name: None)
    library = tmp_path / "library"
    _command("doctor", "--library", str(library), "--json")
    output = capsys.readouterr().out
    info = json.loads(output)["diagnostics"]
    assert info["python_supported"] and isinstance(info["fts5"], bool)
    assert info["ffmpeg"] is None and info["packages"]["torch"] is None
    assert info["storage"]["models"]["writable"]
    assert str(tmp_path) not in output and not models.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
def test_actual_ffmpeg_bounds_and_silence(local, monkeypatch):
    monkeypatch.setattr(speech, "_load", lambda *a: pytest.fail("loaded for silence"))
    assert speech._decode(local) == bytes(2400 * 2)
    assert speech.WhisperEngine().recognize(local) == ((), ("digital_silence",))


def test_disallow_remote_and_invalid_interval(local, monkeypatch):
    monkeypatch.setattr(speech.subprocess, "run", lambda *a, **kw: pytest.fail("ran FFmpeg"))
    with pytest.raises(ValueError, match="local MP3"):
        speech._decode(PlaybackSource("https://example.test/file.mp3"))
    with pytest.raises(ValueError, match="bounds"):
        speech._decode(PlaybackSource(local.path, 2, 1))


def test_missing_assets_fail_before_import(local, monkeypatch):
    monkeypatch.setattr(speech, "_assets", lambda: {"gpt2.tiktoken": False})
    monkeypatch.setattr(speech, "_decode", lambda source: b"\x01\x00")
    with pytest.raises(ValueError, match="assets"):
        speech.WhisperEngine().recognize(local)


def test_bounded_recognition_review_flags_and_reuse(local, monkeypatch):
    ffmpeg = Mock(return_value=SimpleNamespace(stdout=b"\x01\x00" * 3000))
    monkeypatch.setattr(speech.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(speech.subprocess, "run", ffmpeg)
    model = Mock()
    model.transcribe.return_value = dict(segments=[
        dict(start=-0.01, end=0.08, text=" box box box ", words=[dict(start=0, end=0)]),
        dict(start=0.09, end=0.2, text="now"),
        dict(start=0.2, end=0.3, text="outside"),
        dict(start=float("nan"), end=0.3, text="invalid"),
    ])
    numpy = Mock()
    numpy.frombuffer.return_value.astype.return_value = MockSamples()
    load = Mock(return_value=(model, numpy))
    monkeypatch.setattr(speech, "_load", load)
    engine = speech.WhisperEngine(prompt="tyre")
    cues, flags = engine.recognize(local)
    load.assert_called_once_with("base.en", "en", WEIGHTS)
    command = ffmpeg.call_args.args[0]
    assert command[command.index("-protocol_whitelist") + 1] == "file,pipe"
    assert float(command[command.index("-ss") + 1]) == 1.7
    assert float(command[command.index("-t") + 1]) == 0.15
    assert len(numpy.frombuffer.call_args.args[0]) == 4800
    assert model.transcribe.call_args.kwargs["initial_prompt"] == "tyre"
    assert model.transcribe.call_args.kwargs["word_timestamps"]
    assert [cue.text for cue in cues] == ["box box box", "now"]
    assert cues[0].start == 0.0 and cues[1].end == pytest.approx(0.15)
    assert set(flags) == {"cue_clipped", "invalid_segment_timing", "invalid_word_timing",
                          "suspicious_repeat"}
    model.transcribe.return_value = {"segments": [dict(start=0, end=0.12, text=".")]}
    assert engine.recognize(local) == ((), ("no_speech",))
    assert load.call_count == 1


class MockSamples:
    def __truediv__(self, value):
        assert value == 32768
        return [0.5] * 2400


def test_silence_aware_recovery_requires_exact_text_and_valid_marks():
    numpy = pytest.importorskip("numpy")
    from f1radio.transcripts import Caption, Word

    pcm = numpy.full(16000 * 4, 0.2, dtype=numpy.float32)
    pcm[16000:16000 + 5000] = 0  # 310 ms pause ending at 1.31s
    pcm[16000 + 5000:] = 0.2
    raw = [dict(start=0.0, end=2.5, text="Back. Stay on slicks", words=[
        dict(start=.1, end=.4, word="Back.", probability=.9),
        dict(start=1.5, end=1.5, word=" Stay", probability=.9),
        dict(start=1.5, end=1.7, word=" on", probability=.9),
        dict(start=1.7, end=2.0, word=" slicks", probability=.9),
    ])]
    class Model:
        calls = 0
        def transcribe(self, audio, **kwargs):
            self.calls += 1
            assert kwargs["word_timestamps"]
            return {"segments": [dict(text="Stay on slicks", words=[
                dict(start=.05, end=.2, word=" Stay", probability=.91),
                dict(start=.2, end=.4, word=" on", probability=.92),
                dict(start=.4, end=.7, word=" slicks", probability=.93),
            ])]}
    model = Model()
    assert speech._recover_word_timings(raw, pcm, model, numpy, duration=4,
                                         kwargs={"word_timestamps": True})
    caption = Caption(0, 2.5, "Back. Stay on slicks", tuple(
        Word(word["start"], word["end"], word["word"]) for word in raw[0]["words"]))
    assert [word.text for word in caption.words] == ["Back.", " Stay", " on", " slicks"]
    assert caption.words[0].start == pytest.approx(.1)
    assert caption.words[1].start == pytest.approx(1.36)
    assert model.calls == 1


def test_silence_aware_recovery_keeps_invalid_flag_when_text_changes():
    numpy = pytest.importorskip("numpy")
    pcm = numpy.full(16000 * 4, 0.2, dtype=numpy.float32)
    pcm[16000:21000] = 0
    raw = [dict(start=0.0, end=2.5, text="Stay on slicks", words=[
        dict(start=1.5, end=1.5, word=" Stay"),
        dict(start=1.5, end=1.7, word=" on"),
        dict(start=1.7, end=2.0, word=" slicks"),
    ])]
    class Model:
        def transcribe(self, audio, **kwargs):
            return {"segments": [dict(text="Stay on the slicks", words=[])]}
    assert not speech._recover_word_timings(raw, pcm, Model(), numpy, duration=4, kwargs={})
    _, flags = speech._captions(raw, 4)
    assert flags == ("invalid_word_timing",)


def test_silence_aware_recovery_settings_are_auditable():
    assert "timing_recovery=silence_crop_v1" in speech.WhisperEngine().settings


def test_leading_pause_retries_whole_cue_and_caps_model_work(monkeypatch):
    monkeypatch.setattr(speech, "_silence_ends", lambda pcm, numpy: (0.25, 3.25, 6.25))
    raw = [dict(start=t, end=t + 2, text="Copy now", words=[
        dict(start=t, end=t + 0.8, word="Copy"),
        dict(start=t + 1, end=t + 1, word=" now")]) for t in (0, 3, 6)]
    model = Mock()
    model.transcribe.return_value = dict(segments=[dict(text="Copy now", words=[
        dict(start=0, end=0.8, word="Copy"), dict(start=0.9, end=1.1, word=" now")])])
    assert speech._recover_word_timings(raw, bytes(9 * 16000), model, None, duration=9, kwargs={})
    assert model.transcribe.call_count == 2
    cues, flags = speech._captions(raw, 9)
    assert cues[0].words[0].start == pytest.approx(.1)
    assert cues[1].words[1].start == pytest.approx(4)
    assert not cues[2].words and "invalid_word_timing" in flags


def test_retry_failure_keeps_the_original_cue(monkeypatch):
    monkeypatch.setattr(speech, "_silence_ends", lambda pcm, numpy: (.8,))
    raw = [dict(start=0, end=1, text="Stay", words=[dict(start=.9, end=.9, word="Stay")])]
    model = Mock()
    model.transcribe.side_effect = RuntimeError("decoder failed")
    assert not speech._recover_word_timings(raw, bytes(16000), model, None, duration=1, kwargs={})
    cues, flags = speech._captions(raw, 1)
    assert cues[0].text == "Stay" and flags == ("invalid_word_timing",)
