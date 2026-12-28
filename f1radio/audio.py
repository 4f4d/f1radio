"""Dependency-free MP3 frame checks for cached clips and local recordings."""

import hashlib
import os
import stat
from pathlib import Path
from typing import Optional

MAX_AUDIO_BYTES = 16 * 1024 * 1024
MAX_RECORDING_BYTES = 1024 * 1024 * 1024


def _frame(header: int) -> tuple[int, int, int]:
    """Return frame length in bytes, sample rate and sample count."""
    version = (header >> 19) & 3
    layer = (header >> 17) & 3
    rate_idx = (header >> 12) & 15
    sample_idx = (header >> 10) & 3
    if header >> 21 != 0x7ff or version == 1 or layer != 1:
        raise ValueError("Invalid MPEG Layer III frame")
    if sample_idx == 3 or rate_idx in (0, 15):
        raise ValueError("Invalid MP3 sample rate or bitrate")
    hz = (44100, 48000, 32000)[sample_idx]
    if version == 3:
        rates = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
        samples = 1152
    else:
        rates = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
        hz //= 2 if version == 2 else 4
        samples = 576
    span = samples * 125 * rates[rate_idx] // hz
    return span + ((header >> 9) & 1), hz, samples


def _xing_trim(frame: bytes) -> Optional[int]:
    """Recognize a metadata frame and read LAME-compatible delay + padding."""
    mono = frame[3] >> 6 == 3
    if frame[1] & 0x18 == 0x18:  # MPEG-1 side information
        pos = 4 + (17 if mono else 32)
    else:
        pos = 4 + (9 if mono else 17)
    if frame[pos:pos + 4] not in (b"Xing", b"Info"):
        return None
    flags = int.from_bytes(frame[pos + 4:pos + 8], "big")
    pos += 8
    # Skip advertised frame count, file size, TOC and quality. Duration
    # always comes from the frames present, never the advertised count.
    for bit, size in ((1, 4), (2, 4), (4, 100), (8, 4)):
        if flags & bit:
            pos += size
    if len(frame) >= pos + 24 and frame[pos:pos + 4] in (b"LAME", b"Lavc", b"Lavf"):
        packed = int.from_bytes(frame[pos + 21:pos + 24], "big")
        return (packed >> 12) + (packed & 0xfff)
    return 0


def _scan(src, size: int) -> tuple[str, float]:
    digest = hashlib.sha256()

    def read(count: int) -> bytes:
        data = src.read(count)
        if len(data) != count:
            raise ValueError("Truncated MP3 recording")
        digest.update(data)
        return data

    head = read(4)
    if head.startswith(b"ID3"):
        tag = head + read(6)
        length = 0
        for byte in tag[6:10]:
            if byte > 127:
                raise ValueError("Invalid ID3v2 tag size")
            length = (length << 7) + byte
        if tag[3] == 4 and tag[5] & 16:
            length += 10
        if length > size - 10:
            raise ValueError("Truncated ID3v2 tag")
        # Embedded artwork can be much larger than a frame.
        while length:
            length -= len(read(min(length, 65536)))
        head = read(4)

    frames = 0
    samples_by_rate = {}
    remaining = size - src.tell() + 4
    while remaining:
        if remaining == 128 and head.startswith(b"TAG"):
            read(124)
            break
        span, hz, samples = _frame(int.from_bytes(head, "big"))
        if span > remaining:
            raise ValueError("Truncated MP3 frame")
        body = read(span - 4)
        if not frames:
            trim = _xing_trim(head + body)
            if trim is not None:
                samples = -trim  # The Xing/Info frame itself carries no audio.
        samples_by_rate[hz] = samples_by_rate.get(hz, 0) + samples
        frames += 1
        remaining -= span
        if remaining:
            head = read(4)
    duration = sum(count / hz for hz, count in samples_by_rate.items())
    if frames < 2 or duration <= 0 or src.read(1):
        raise ValueError("Invalid or incomplete MP3 recording")
    return digest.hexdigest(), duration


def _inspect(path, limit: int) -> tuple[str, float]:
    try:
        file = Path(path)
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError(f"Expected a nonempty regular MP3 file up to {limit} bytes")
        with file.open("rb") as src:
            if not os.path.samestat(info, os.fstat(src.fileno())):
                raise ValueError("MP3 file changed while opening")
            return _scan(src, info.st_size)
    except (OSError, TypeError) as exc:
        raise ValueError("Cannot read local MP3 file") from exc


def inspect_recording(path) -> tuple[str, float]:
    """Return exact file SHA-256 and frame-derived duration in seconds.

    Scan a regular local MP3 up to 1 GiB, including any ID3 tags in the
    digest. Validate frame boundaries without decoding the audio payload.
    """
    return _inspect(path, MAX_RECORDING_BYTES)


def valid_audio(path) -> bool:
    """Require complete Layer III frames within the cached clip size limit."""
    try:
        _inspect(path, MAX_AUDIO_BYTES)
    except ValueError:
        return False
    return True
