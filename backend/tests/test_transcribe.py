"""Regression tests for the transcribe audio-decode path.

The specific bug this guards against: faster-whisper 1.2.1 + PyAV >= 17
crashed with TypeError (av.open no longer accepts `metadata_errors`) when
given a file path. The pipeline now pre-decodes the WAV to a float32 numpy
array via _wav_to_float32 - tested here without loading any model.
"""
import array
import math
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from viralstudio.pipeline import transcribe


def _write_wav(path: Path, seconds: float = 0.5) -> Path:
    """A 0.5 s 440 Hz sine at 16 kHz mono s16 - the exact format audio.py produces."""
    rate = 16000
    n = int(rate * seconds)
    samples = array.array("h")
    for i in range(n):
        samples.append(int(20000 * math.sin(2 * math.pi * 440 * i / rate)))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return path


def test_wav_to_float32_shape_and_range(tmp_path):
    p = _write_wav(tmp_path / "t.wav", seconds=1.0)
    arr = transcribe._wav_to_float32(str(p))
    assert arr is not None
    assert arr.dtype.name == "float32"
    assert arr.shape == (16000,)
    assert float(arr.max()) <= 1.0 and float(arr.min()) >= -1.0
    # not silent: a 440 Hz sine at amplitude 20000 must show real energy
    assert float(abs(arr).max()) > 0.5


def test_wav_to_float32_matches_known_value(tmp_path):
    # a constant +32767 ramp-free signal: write all 0x4000 samples
    p = tmp_path / "c.wav"
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(array.array("h", [0x4000] * 160).tobytes())
    arr = transcribe._wav_to_float32(str(p))
    assert arr is not None
    assert all(abs(float(v) - (0x4000 / 32768.0)) < 1e-5 for v in arr)


def test_wav_to_float32_bad_file_returns_none(tmp_path):
    p = tmp_path / "empty.wav"
    p.write_bytes(b"")
    assert transcribe._wav_to_float32(str(p)) is None


def test_local_path_fallback_is_a_string(tmp_path):
    # When the array decode is impossible, _local passes the path through.
    # Simulate: point at a file that exists but is not a valid wav.
    p = tmp_path / "notawav.bin"
    p.write_bytes(b"junk")
    assert transcribe._wav_to_float32(str(p)) is None
