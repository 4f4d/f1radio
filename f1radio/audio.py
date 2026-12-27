"""Small, dependency-free integrity checks for locally cached MP3 recordings."""

from pathlib import Path

MAX_AUDIO_BYTES = 16 * 1024 * 1024


def valid_audio(path) -> bool:
    """Require complete MPEG layer III frames, allowing ID3v2 and ID3v1 tags.

    This catches error pages, empty downloads and truncated frames. Playback
    still depends on the decoder and is intentionally separate.
    """
    file = Path(path)
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_AUDIO_BYTES:
            return False
        with file.open("rb") as src:
            data = src.read(MAX_AUDIO_BYTES + 1)
    except OSError:
        return False
    end = len(data)
    if end > MAX_AUDIO_BYTES:
        return False
    pos = 0
    if data.startswith(b"ID3"):
        if end < 10 or any(byte > 127 for byte in data[6:10]):
            return False
        size = 0
        for byte in data[6:10]:
            size = (size << 7) + byte
        pos = 10 + size + (10 if data[3] == 4 and data[5] & 16 else 0)
    if data[-128:-125] == b"TAG":
        end -= 128
    frames = 0
    while pos + 4 <= end:
        header = int.from_bytes(data[pos:pos + 4], "big")
        version = (header >> 19) & 3
        layer = (header >> 17) & 3
        rate_idx = (header >> 12) & 15
        sample_idx = (header >> 10) & 3
        if header >> 21 != 0x7ff or version == 1 or layer != 1:
            return False
        if sample_idx == 3 or rate_idx in (0, 15):
            return False
        samples = (44100, 48000, 32000)[sample_idx]
        if version == 3:
            rates = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
            span = 144000 * rates[rate_idx] // samples
        else:
            rates = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
            span = 72000 * rates[rate_idx] // (samples // (2 if version == 2 else 4))
        pos += span + ((header >> 9) & 1)
        frames += 1
    return pos == end and frames >= 2
