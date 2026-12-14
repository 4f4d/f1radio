"""Synthetic MPEG frame and tag boundaries. No decoder or audio assets."""

import pytest

from f1radio import audio


# MPEG-1 Layer III, 128 kbps at 44100 Hz. The padding bit adds one byte.
FRAME = bytes.fromhex("fffb9000") + bytes(413)
PADDED = bytes.fromhex("fffb9200") + bytes(414)
# MPEG-2 Layer III, 64 kbps at 22050 Hz.
LOW_RATE = bytes.fromhex("fff38000") + bytes(204)
ID3V1 = b"TAG" + bytes(125)
ID3V2 = b"ID3" + bytes([3, 0, 0, 0, 0, 1, 2]) + bytes(130)


@pytest.mark.parametrize("data", [
    FRAME + PADDED, LOW_RATE * 4, ID3V2 + FRAME * 3 + ID3V1,
])
def test_accepts_complete_sequences(tmp_path, data):
    path = tmp_path / "frames.mp3"
    path.write_bytes(data)
    assert audio.valid_audio(path)


@pytest.mark.parametrize("data", [
    FRAME, FRAME + PADDED[:-1], ID3V2 + FRAME * 2 + b"garbage",
    b"ID3" + bytes([3, 0, 0, 0, 0, 0, 128]) + FRAME * 2,
    ID3V2 + ID3V1, bytes.fromhex("fffbfc00") + FRAME * 2,
])
def test_rejects_damaged_sequences(tmp_path, data):
    path = tmp_path / "frames.mp3"
    path.write_bytes(data)
    assert not audio.valid_audio(path)


def test_size_limit_is_inclusive(monkeypatch, tmp_path):
    path = tmp_path / "sample.mp3"
    path.write_bytes(FRAME * 2)
    monkeypatch.setattr(audio, "MAX_AUDIO_BYTES", len(FRAME) * 2)
    assert audio.valid_audio(path)
    path.write_bytes(FRAME * 3)
    assert not audio.valid_audio(path)
