"""Small stdlib WAV helpers for generated narration.

The TTS worker writes PCM16 WAV files. Keeping concatenation and timing in
the standard library means the main backend does not need audio packages.
"""
from __future__ import annotations

import hashlib
import math
import os
import wave
from array import array
from pathlib import Path


def wav_info(path: Path) -> dict:
    with wave.open(str(path), "rb") as wav:
        frames = wav.getnframes()
        rate = wav.getframerate()
        return {
            "frames": frames,
            "sample_rate": rate,
            "channels": wav.getnchannels(),
            "sample_width": wav.getsampwidth(),
            "duration": frames / rate if rate else 0.0,
        }


def concatenate_wavs(inputs: list[Path], output: Path, gap_seconds: float) -> list[dict]:
    """Concatenate PCM WAVs with silence between clips.

    Returns one timing dict per input with actual start/end seconds in the
    combined narration. The gap is after each clip except the last.
    """
    if not inputs:
        raise ValueError("No page audio to combine")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.{os.getpid()}.tmp.wav")
    timings: list[dict] = []
    params = None
    cursor_frames = 0
    try:
        with wave.open(str(tmp), "wb") as combined:
            for index, path in enumerate(inputs):
                with wave.open(str(path), "rb") as wav:
                    current = (
                        wav.getnchannels(),
                        wav.getsampwidth(),
                        wav.getframerate(),
                        wav.getcomptype(),
                        wav.getcompname(),
                    )
                    if params is None:
                        params = current
                        combined.setparams(
                            (current[0], current[1], current[2], 0, current[3], current[4])
                        )
                    elif current != params:
                        raise ValueError(
                            "Page audio formats differ; regenerate the mismatched pages"
                        )
                    frames = wav.getnframes()
                    rate = wav.getframerate()
                    start = cursor_frames / rate if rate else 0.0
                    combined.writeframes(wav.readframes(frames))
                    cursor_frames += frames
                    end = cursor_frames / rate if rate else start
                    timings.append({
                        "start_seconds": start,
                        "end_seconds": end,
                        "duration_seconds": end - start,
                    })
                    if index < len(inputs) - 1 and gap_seconds > 0:
                        gap_frames = int(round(gap_seconds * rate))
                        silence = b"\x00" * gap_frames * current[0] * current[1]
                        combined.writeframes(silence)
                        cursor_frames += gap_frames
        os.replace(tmp, output)
    finally:
        tmp.unlink(missing_ok=True)
    return timings


def write_tone_wav(path: Path, text: str, sample_rate: int = 44100) -> float:
    """Write a clearly synthetic tone for isolated flow tests only.

    This is used only when VIRALSTUDIO_VOICE_FAKE=1 is set explicitly; it is
    never a fallback for real narration.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    duration = min(8.0, max(1.5, 0.8 + len(text or "") / 22.0))
    frames = int(duration * sample_rate)
    digest = hashlib.sha256((text or "").encode("utf-8")).digest()
    frequency = 180 + (digest[0] % 90)
    samples = array("h")
    fade = max(1, int(sample_rate * 0.05))
    for index in range(frames):
        envelope = min(1.0, index / fade, (frames - index) / fade)
        value = int(9000 * envelope * math.sin(2 * math.pi * frequency * index / sample_rate))
        samples.append(max(-32767, min(32767, value)))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(samples.tobytes())
    return duration
