"""Decode the source to a shared 16 kHz mono WAV.

One decode serves both transcription (faster-whisper) and the RMS-energy
signal (viral scoring), so we don't touch the source file twice.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .. import config


def _bin(name: str) -> str:
    """Locate an ffmpeg/ffprobe binary: project's backend/bin first, then PATH."""
    local = config.REPO / "backend" / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(
        f"{name} not found. Place it in backend/bin or add it to PATH."
    )


def decode_to_wav(master: str, out_path: Path | None = None) -> Path:
    out_path = out_path or (config.CACHE_DIR / Path(master).parent.name / "audio16k.wav")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # A complete 16 kHz s16 mono WAV has a predictable size; re-decoding a
    # 4-hour video wastes minutes on re-runs, so skip when it's there.
    import os
    if out_path.exists() and out_path.stat().st_size > 0:
        return out_path
    cmd = [
        _bin("ffmpeg"), "-y", "-i", master,
        "-ar", "16000", "-ac", "1", "-sample_fmt", "s16",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, text=True)
    return out_path


def duration_seconds(master: str) -> float:
    """Total duration via ffprobe."""
    probe = _bin("ffprobe")
    out = subprocess.check_output(
        [probe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", master],
        text=True,
    ).strip()
    return float(out or 0.0)
