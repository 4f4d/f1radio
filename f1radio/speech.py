# Copyright 2026 4f4d
# Licensed under the Apache License, Version 2.0

"""Explicit Whisper checkpoint preparation and local-only speech recognition."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from copy import copy
from dataclasses import dataclass
from importlib import metadata
from numbers import Real
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from f1radio.clock import _seconds
from f1radio.models import PlaybackSource

if TYPE_CHECKING:
    from f1radio.transcripts import Caption, Word

# Official checkpoint filenames and digests in openai-whisper 20250625.
_SHA256 = {
    "tiny.en": "d3dd57d32accea0b295c96e26691aa14d8822fac7d9d27d5dc00b4ca2826dd03",
    "base.en": "25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead",
    "tiny": "65147644a518d12f04e32d6f3b26facc3f8dd46e5390956a9424a650c0ce22b9",
    "base": "ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e",
}
_MAX_BYTES = 160 * 1024 * 1024
_RATE = 16000


def _directory(model_dir):
    directory = model_dir or os.getenv("F1RADIO_MODEL_DIR")
    if directory:
        return Path(directory).expanduser()
    return Path(os.getenv("XDG_CACHE_HOME") or "~/.cache").expanduser() / "whisper"


def _version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _assets():
    names = ("gpt2.tiktoken", "multilingual.tiktoken", "mel_filters.npz")
    try:
        package = metadata.distribution("openai-whisper")
    except metadata.PackageNotFoundError:
        return dict.fromkeys(names, False)
    return {name: package.locate_file(f"whisper/assets/{name}").is_file() for name in names}


def _checkpoint(path, name):
    """Read exactly the bytes we will deserialize, never a second path lookup."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_BYTES:
        raise ValueError("Expected a regular Whisper checkpoint")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Whisper checkpoint changed while opening")
        data = stream.read(info.st_size + 1)
    if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != _SHA256[name]:
        raise ValueError(f"Incorrect SHA-256 for {name}")
    return data


def _status(directory, name):
    path = directory / f"{name}.pt"
    try:
        size = len(_checkpoint(path, name))
        status = "verified"
    except FileNotFoundError:
        status, size = "missing", None
    except (OSError, ValueError):
        status, size = "invalid", None
    return dict(model=name, status=status, bytes=size, sha256=_SHA256[name])


def _fetch(name, output):
    import requests

    url = f"https://openaipublic.azureedge.net/main/whisper/models/{_SHA256[name]}/{name}.pt"
    try:
        with requests.Session() as session:
            session.trust_env = False  # Do not send credentials from .netrc.
            with session.get(url, stream=True, allow_redirects=False, timeout=(10, 60)) as response:
                if response.status_code != 200:
                    raise ValueError(f"Whisper checkpoint download failed (HTTP {response.status_code})")
                for chunk in response.iter_content(1024 * 1024):
                    if output.tell() + len(chunk) > _MAX_BYTES:
                        raise ValueError("Whisper checkpoint exceeds size limit")
                    output.write(chunk)
    except requests.RequestException as exc:
        raise ValueError("Whisper checkpoint download failed") from exc


def _prepare(directory, name, source=None):
    path = directory / f"{name}.pt"
    status = _status(directory, name)
    if source is not None:
        data = _checkpoint(Path(source).expanduser(), name)
    if status["status"] == "verified":
        return status
    if status["status"] != "missing":
        raise ValueError(f"Refusing to replace an unverified {name}.pt")
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        temporary = Path(staging) / path.name
        if source is None:
            with temporary.open("xb") as output:
                _fetch(name, output)
            data = _checkpoint(temporary, name)
        else:
            temporary.write_bytes(data)
        # Atomic publication without overwriting a concurrently created file.
        os.link(temporary, path)
    return dict(status, status="verified", bytes=len(data))


def _decode(source):
    start = _seconds(source.start)
    end = None if source.end is None else _seconds(source.end)
    if start < 0 or (end is not None and end <= start):
        raise ValueError("Invalid playback bounds")
    path = Path(source.path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a local MP3")
    decoder = shutil.which("ffmpeg")
    if not decoder:
        raise ValueError("Install FFmpeg to decode local MP3s")
    # Output-side seeking decodes from the beginning, including for VBR MP3s.
    bounds = ["-ss", f"{start:.9f}"]
    if end is not None:
        bounds.extend(["-t", f"{end - start:.9f}"])
    try:
        raw = subprocess.run(
            [decoder, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe",
             "-f", "mp3", "-i", str(path.resolve()), *bounds, "-map", "0:a:0", "-ar", str(_RATE),
             "-ac", "1", "-f", "s16le", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("FFmpeg could not decode the selected MP3 interval") from exc
    if end is not None:
        raw = raw[:2 * round((end - start) * _RATE)]
    if not raw or len(raw) % 2:
        raise ValueError("No complete samples in the selected MP3 interval")
    return raw


def _load(name, language, data):
    assets = _assets()
    tokenizer = "gpt2.tiktoken" if name.endswith(".en") else "multilingual.tiktoken"
    if not (assets[tokenizer] and assets["mel_filters.npz"]):
        raise ValueError("Missing local Whisper assets. Install f1radio[transcribe] with bundled tokenizers")
    try:
        import numpy
        import torch
        import whisper
    except (ImportError, OSError, RuntimeError) as exc:
        raise ValueError("Cannot import local speech dependencies. Check f1radio[transcribe]") from exc
    if language not in whisper.tokenizer.LANGUAGES:
        raise ValueError("Unsupported Whisper language code")
    # Whisper's named loader can download. Its path loader reopens the file
    # and omits the model-specific alignment heads used for word timestamps.
    try:
        checkpoint = torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)
        model = whisper.Whisper(whisper.model.ModelDimensions(**checkpoint["dims"]))
        model.load_state_dict(checkpoint["model_state_dict"])
        model.set_alignment_heads(whisper._ALIGNMENT_HEADS[name])
    except (AttributeError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError("Cannot load local Whisper model. Check Whisper and PyTorch versions") from exc
    return model, numpy


def _captions(segments, duration, *, confidence=None):
    from f1radio.transcripts import Caption, Word

    cues, flags, tokens = [], set(), []
    previous_word = 0
    for segment in segments:
        text = segment["text"].strip()
        # Whisper may emit an isolated period on static or a very short clip.
        if not any(char.isalnum() for char in text):
            continue
        try:
            start, end = _seconds(segment.get("start")), _seconds(segment.get("end"))
        except ValueError:
            flags.add("invalid_segment_timing")
            continue
        if start < 0 or end > duration:
            flags.add("cue_clipped")
            start, end = max(0.0, start), min(duration, end)
        if start >= end:
            flags.add("invalid_segment_timing")
            continue
        if cues and start < cues[-1].start:
            flags.add("invalid_segment_timing")
        if cues and text.casefold() == cues[-1].text.casefold():
            flags.add("suspicious_repeat")
        # Never interpolate missing words or carry bad alignment into a player.
        try:
            words = tuple(Word(w["start"], w["end"], w["word"]) for w in segment.get("words", ()))
            if words and words[0].start < previous_word:
                raise ValueError("Overlapping word marks")
            caption = Caption(start, end, text, words)
        except (KeyError, TypeError, ValueError):
            flags.add("invalid_word_timing")
            caption = Caption(start, end, text)
        if caption.words:
            previous_word = caption.words[-1].end
            if confidence is not None:
                for word, raw in zip(caption.words, segment["words"]):
                    score = raw.get("probability")
                    if isinstance(score, Real) and not isinstance(score, bool) and 0 <= score <= 1:
                        confidence.append((word, float(score)))
        cues.append(caption)
        tokens.extend(re.findall(r"\w+", text.casefold()))
    # Catch three consecutive copies of a short phrase, even across cues.
    for width in range(1, 6):
        if any(tokens[i:i + width] * 3 == tokens[i:i + 3 * width]
               for i in range(len(tokens) - 3 * width + 1)):
            flags.add("suspicious_repeat")
            break
    if not cues:
        flags.add("no_speech")
    return tuple(sorted(cues, key=lambda cue: cue.start)), tuple(sorted(flags))


def _silence_ends(pcm, numpy):
    """Find the ends of at least 200 ms of low-energy audio, in clip seconds."""
    frame = _RATE // 100
    usable = len(pcm) // frame * frame
    if usable < frame * 20:
        return ()
    try:
        levels = numpy.sqrt(numpy.mean(pcm[:usable].reshape(-1, frame) ** 2, axis=1))
        quiet = levels <= 0.01  # -40 dBFS
    except (AttributeError, TypeError, ValueError):
        return ()
    ends = []
    run = 0
    for index, is_quiet in enumerate(quiet):
        run = run + 1 if is_quiet else 0
        if run == 20:
            ends.append((index + 1) / 100)
        elif run > 20:
            ends[-1] = (index + 1) / 100
    return tuple(ends)


def _needs_word_recovery(segment, duration, previous_word):
    """Return (bad word start, index), or None when marks are valid."""
    words = segment.get("words")
    if not words:
        return None
    from f1radio.transcripts import Word

    previous = previous_word
    for index, raw in enumerate(words):
        try:
            word = Word(raw["start"], raw["end"], raw["word"])
        except (KeyError, TypeError, ValueError):
            try:
                at = _seconds(raw["start"])
            except (KeyError, TypeError, ValueError):
                return 0.0, index
            return max(0.0, min(duration, at)), index
        if word.end > duration or word.start < previous:
            return max(0.0, min(duration, word.start)), index
        previous = word.end
    return None


def _retry_words(segment, malformed, pauses, previous, pcm, model, duration, kwargs):
    """Retry the suffix after a pause, or the entire cue after leading silence."""
    from f1radio.transcripts import Caption, Word

    at, index = malformed
    text = segment["text"].strip()
    start = max(0.0, _seconds(segment["start"]))
    end = min(duration, _seconds(segment["end"]))
    if not start < end:
        return False
    cut = next((t for t in reversed(pauses) if start <= t <= at and at - t <= 0.5), None)
    if cut is None:
        # Some calls start in silence and break alignment mid-sentence.
        # Keep 150 ms of quiet context when decoding the complete cue.
        onset = next((t for t in pauses if start < t <= min(at, start + 0.5)), None)
        if onset is None:
            return False
        cut, index = max(start, onset - 0.15), 0

    prefix = segment["words"][:index]
    prefix_text = "".join(word["word"] for word in prefix).strip()
    if not text.startswith(prefix_text):
        return False
    expected = text[len(prefix_text):].strip()
    left = round(cut * _RATE)
    right = round(min(duration, end + 0.16) * _RATE)
    if not expected or left >= right:
        return False
    result = model.transcribe(pcm[left:right], **kwargs)
    retries = result["segments"]
    if len(retries) != 1 or retries[0]["text"].strip() != expected:
        return False
    shifted = []
    for raw in retries[0]["words"]:
        word = Word(raw["start"], raw["end"], raw["word"])
        if word.end > (right - left) / _RATE:
            return False
        # Map to the original sample clock. Do not stretch or invent intervals.
        shifted.append({**raw, "start": round(word.start + left / _RATE, 9),
                        "end": round(word.end + left / _RATE, 9)})
    merged = [*prefix, *shifted]
    marks = tuple(Word(w["start"], w["end"], w["word"]) for w in merged)
    Caption(start, end, text, marks)
    if not shifted or marks[0].start < previous:
        return False
    segment["words"] = merged
    return True


def _recover_word_timings(segments, pcm, model, numpy, *, duration, kwargs):
    """Limit extra model work to two malformed cues per recording."""
    pauses = None
    recovered = False
    previous = 0.0
    attempts = 0
    for segment in segments:
        words = segment.get("words")
        if not words or not any(c.isalnum() for c in segment["text"]):
            continue
        malformed = _needs_word_recovery(segment, duration, previous)
        if malformed is not None:
            if attempts >= 2:
                break
            if pauses is None:
                pauses = _silence_ends(pcm, numpy)
            if not pauses:
                break
            attempts += 1
            try:
                if not _retry_words(segment, malformed, pauses, previous, pcm, model, duration, kwargs):
                    continue
            except (KeyError, RuntimeError, TypeError, ValueError):
                # A failed retry must leave the original draft available for review.
                continue
            recovered = True
        previous = _seconds(segment["words"][-1]["end"])
    return recovered


@dataclass
class _Runtime:
    """Share one lazy CPU model between decoding variants."""

    loaded: Optional[tuple] = None


class WhisperEngine:
    """CPU Whisper recognizer. Construction reads package metadata only."""

    def __init__(self, model="base.en", language="en", *, model_dir=None, prompt=""):
        if model not in _SHA256:
            raise ValueError("Choose a supported checkpoint with 'f1radio models list'")
        if not isinstance(language, str) or not re.fullmatch("[a-z]{2,3}", language):
            raise ValueError("Expected a lower-case Whisper language code")
        if model.endswith(".en") and language != "en":
            raise ValueError("English-only models require language en. Use tiny or base for other languages")
        self.model = model
        self.language = language
        self.backend = f"openai-whisper/{_version('openai-whisper')} torch/{_version('torch')}"
        self._path = _directory(model_dir) / f"{model}.pt"
        self._runtime = _Runtime()
        self._configure(prompt, None)

    def _configure(self, prompt, beam_size):
        if not isinstance(prompt, str):
            raise ValueError("Expected a text prompt")
        if beam_size is not None and (type(beam_size) is not int or beam_size != 5):
            raise ValueError("Expected beam_size 5 or None")
        self._prompt = prompt.strip()
        self._beam_size = beam_size
        self.word_confidence: tuple[tuple[Word, float], ...] = ()
        digest = hashlib.sha256(self._prompt.encode()).hexdigest()
        self.settings = (f"v1 cpu fp32 16kHz mono temperature=0 previous_text=off words=on "
                         f"timing_recovery=silence_crop_v1 sha256={_SHA256[self.model]} "
                         f"prompt_sha256={digest}")
        if beam_size:
            self.settings += f" beam_size={beam_size}"

    def variant(self, *, prompt: str, beam_size: Optional[int] = None) -> WhisperEngine:
        """Use the same local model with a separate prompt and decoding settings."""
        engine = copy(self)
        engine._configure(prompt, beam_size)
        return engine

    @property
    def prompt(self) -> str:
        """Return the current local prompt for reuse on a second pass."""
        return self._prompt

    def recognize(self, source: PlaybackSource) -> tuple[tuple[Caption, ...], tuple[str, ...]]:
        """Return segment drafts relative to the selected interval, with review flags."""
        self.word_confidence = ()
        if self._runtime.loaded is None:
            try:
                data = _checkpoint(self._path, self.model)
            except FileNotFoundError as exc:
                raise ValueError(f"Missing {self.model}.pt. Prepare it with 'f1radio models fetch "
                                 f"{self.model}' or supply a verified local model directory") from exc
        raw = _decode(source)
        if raw.count(0) == len(raw):
            return (), ("digital_silence",)
        if self._runtime.loaded is None:
            self._runtime.loaded = _load(self.model, self.language, data)
            del data
        model, numpy = self._runtime.loaded
        pcm = numpy.frombuffer(raw, dtype="<i2").astype(numpy.float32) / 32768
        kwargs = dict(task="transcribe", language=self.language, initial_prompt=self._prompt or None,
                      fp16=False, condition_on_previous_text=False, temperature=0.0, verbose=None,
                      word_timestamps=True, **({"beam_size": self._beam_size} if self._beam_size else {}))
        try:
            result = model.transcribe(pcm, **kwargs)
        except (RuntimeError, ValueError) as exc:
            raise ValueError("Whisper could not transcribe the selected interval") from exc
        duration = len(pcm) / _RATE
        if source.end is not None:
            duration = min(duration, source.end - source.start)
        confidence = []
        segments = result["segments"]
        cues, flags = _captions(segments, duration, confidence=confidence)
        if "invalid_word_timing" in flags and _recover_word_timings(
            segments, pcm, model, numpy, duration=duration, kwargs=kwargs
        ):
            confidence.clear()
            cues, flags = _captions(segments, duration, confidence=confidence)
            flags = tuple(sorted((*flags, "word_timing_recovered")))
        self.word_confidence = tuple(confidence)
        return cues, flags


def _storage(directory):
    """Probe the nearest existing directory without creating a new cache."""
    probe = directory
    try:
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        with tempfile.TemporaryFile(dir=probe) as stream:
            stream.write(b"x")
            stream.flush()
        writable = True
    except OSError:
        writable = False
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        free = None
    return dict(exists=directory.is_dir(), writable=writable, free_bytes=free)


def _diagnostics(directory, library):
    from f1radio.cache import get_cache_dir
    from f1radio.transcripts import TranscriptStore

    ffmpeg = None
    decoder = shutil.which("ffmpeg")
    if decoder:
        try:
            version = subprocess.run([decoder, "-version"], check=True, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, timeout=5).stdout
            match = re.match(rb"ffmpeg version ([\w.+-]+)", version)
            ffmpeg = match[1].decode() if match else "present"
        except (OSError, subprocess.SubprocessError):
            pass
    sqlite_version, fts5 = None, False
    try:
        import sqlite3
    except ImportError:
        pass
    else:
        from contextlib import closing

        sqlite_version = sqlite3.sqlite_version
        try:
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE VIRTUAL TABLE test USING fts5(words, tokenize='ascii')")
                fts5 = True
        except sqlite3.Error:
            pass
    return dict(
        python=platform.python_version(), python_supported=sys.version_info >= (3, 9),
        ffmpeg=ffmpeg, sqlite=sqlite_version, fts5=fts5,
        packages={name: _version(name) for name in ("openai-whisper", "torch", "numpy", "tiktoken")},
        assets=_assets(),
        storage=dict(models=_storage(directory), cache=_storage(get_cache_dir()),
                     library=_storage(TranscriptStore(library).directory)),
    )


def _run(args):
    from f1radio.cli import _text

    directory = _directory(args.model_dir)
    action = args.models_command
    report = dict(kind="models", schema_version=1, action=action)
    if action in ("list", "doctor"):
        report["models"] = [_status(directory, name) for name in _SHA256]
        if action == "doctor":
            report["diagnostics"] = _diagnostics(directory, args.library)
    elif action == "remove":
        row = _status(directory, args.model)
        if row["status"] != "verified" or directory.is_symlink():
            raise ValueError("Only a verified local checkpoint in a regular directory can be removed")
        (directory / f"{args.model}.pt").unlink()
        report["models"] = [dict(row, status="removed")]
    else:
        report["models"] = [_prepare(directory, args.model, getattr(args, "file", None))]
    if args.json:
        print(json.dumps(report))
        return
    for row in report["models"]:
        print(f"{row['model']}  {row['status']}  SHA-256 {row['sha256']}")
    if action == "doctor":
        info = report["diagnostics"]
        print(f"Python {info['python']}  supported {info['python_supported']}")
        print(f"FFmpeg {info['ffmpeg'] or 'missing'}  SQLite {info['sqlite']}  FTS5 {info['fts5']}")
        for name, version in info["packages"].items():
            print(f"{name}  {_text(version or 'missing')}")
        for name, present in info["assets"].items():
            print(f"{name}  {'present' if present else 'missing'}")
        for name, probe in info["storage"].items():
            print(f"{name}  exists {probe['exists']}  writable {probe['writable']}  "
                  f"free bytes {probe['free_bytes']}")


def register_commands(subparsers):
    parser = subparsers.add_parser("models", help="Prepare and verify local Whisper models")
    actions = parser.add_subparsers(dest="models_command", required=True)
    for action, help_text in (
        ("list", "Check local Whisper model files and SHA-256 digests"),
        ("doctor", "Check local speech tools, storage and search support"),
        ("fetch", "Download and verify one official Whisper checkpoint"),
        ("import", "Verify and copy one local checkpoint without downloading"),
        ("remove", "Remove one verified Whisper checkpoint"),
    ):
        command = actions.add_parser(action, help=help_text)
        if action in ("fetch", "import", "remove"):
            command.add_argument("model", choices=tuple(_SHA256))
        if action == "import":
            command.add_argument("file", help="Local checkpoint file")
        if action == "remove":
            command.add_argument("--yes", action="store_true", required=True,
                                 help="Confirm removal, including from a shared Whisper cache")
        if action == "doctor":
            command.add_argument("--library", help="Transcript library directory to check")
        command.add_argument("--model-dir", help="Whisper checkpoint directory")
        command.add_argument("--json", action="store_true")
        command.set_defaults(func=_run)
