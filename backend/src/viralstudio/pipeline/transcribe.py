"""Transcription with word-level timestamps + language detection.

Default engine is local faster-whisper (int8 on CPU). A paid OpenAI option is
available via WHISPER_ENGINE=openai for speed/accuracy on non-English.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Word:
    text: str
    start: float
    end: float
    language: str = "en"


@dataclass
class Transcript:
    words: list[Word] = field(default_factory=list)
    language: str = "en"
    segments: list[str] = field(default_factory=list)
    # Set when the pipeline translates captions (see pipeline/translate.py).
    original_language: str = ""   # whisper-detected language of the source
    translated: bool = False      # True when `language` != source language
    note: str = ""                # human-readable fallback explanation


def _wav_to_float32(path: str) -> "object | None":
    """Decode a 16 kHz mono s16 WAV to a float32 numpy array in [-1, 1].

    faster-whisper's file path routes through PyAV, whose recent versions
    broke this (av.open no longer accepts the `metadata_errors` kwarg
    faster-whisper 1.2.1 passes). Feeding it a pre-decoded array sidesteps
    that path entirely. Returns None on failure so callers can fall back.
    """
    try:
        import array
        import wave

        import numpy as np
    except ImportError:
        return None
    try:
        with wave.open(path, "rb") as wf:
            assert wf.getsampwidth() == 2, "expected 16-bit PCM"
            assert wf.getnchannels() == 1, "expected mono"
            assert wf.getframerate() == 16000, "expected 16 kHz"
            raw = wf.readframes(wf.getnframes())
        samples = array.array("h")
        samples.frombytes(raw)
        return np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return None


def _local(wav: str) -> Transcript:
    from faster_whisper import WhisperModel

    # Device/compute are read at call time so a running server can be
    # restarted with WHISPER_DEVICE=cuda (needs ctranslate2-cuda) without
    # code changes. int8 on CPU, float16 on GPU (both ~5-15x faster on a
    # capable GPU than int8 on a modern CPU).
    device = os.environ.get("WHISPER_DEVICE", "cpu")
    compute_type = os.environ.get(
        "WHISPER_COMPUTE", "float16" if device == "cuda" else "int8")

    model = WhisperModel(
        os.environ.get("WHISPER_MODEL", "small"),
        device=device,
        compute_type=compute_type,
    )
    # Decode the audio ourselves and hand faster-whisper an array so it never
    # touches PyAV's file-open path (broken on newer av releases). Fall back
    # to the file path if the local decode is unavailable.
    audio = _wav_to_float32(wav)
    if audio is None:
        audio = wav
    # beam_size: greedy (1) is ~2x faster than the default (5) with a
    # negligible hit to word-timestamp quality - the right trade for 2-10h
    # sources. Set WHISPER_BEAM=5 to restore the higher-accuracy default.
    beam = int(os.environ.get("WHISPER_BEAM", "1"))
    segments_iter, info = model.transcribe(
        audio,
        language=None,             # auto-detect
        vad_filter=True,
        word_timestamps=True,
        beam_size=beam,
    )
    words: list[Word] = []
    texts: list[str] = []
    for seg in segments_iter:
        texts.append(seg.text.strip())
        if seg.words:
            for w in seg.words:
                words.append(
                    Word(text=w.word.strip(), start=w.start, end=w.end, language=info.language)
                )
    return Transcript(words=words, language=info.language, segments=texts)


def _openai(wav: str) -> Transcript:
    import requests

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("WHISPER_ENGINE=openai but OPENAI_API_KEY is unset.")
    with open(wav, "rb") as fh:
        resp = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            data={"model": "whisper-1", "timestamp_granularities[]": ["word"]},
            files={"file": ("audio.wav", fh, "audio/wav")},
            timeout=600,
        )
    resp.raise_for_status()
    data = resp.json()
    words = [
        Word(text=w["text"].strip(), start=float(w["start"]), end=float(w["end"]))
        for w in data.get("words", [])
    ]
    return Transcript(words=words, segments=[data.get("text", "")])


def transcribe(wav: str) -> Transcript:
    engine = os.environ.get("WHISPER_ENGINE", "local")
    return _openai(wav) if engine == "openai" else _local(wav)
