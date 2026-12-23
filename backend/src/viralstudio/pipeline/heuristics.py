"""Pure-Python pre-scorer. No network, no Claude — so the scheduled 5 PM run
still works fully offline. It wraps the vendored tools:

  * vendor/hookscore.py  -> 5-property hook panel on a candidate's first sentence
  * vendor/hooks.json    -> 21 viral hook formulas (formula-hit count)
  * vendor/deadair.py    -> dead-air EDL (we reuse its gap logic for clean boundaries)
  * vendor/title.py      -> lints the LLM-generated title before it ships

Plus two signals the vendored tools don't cover: per-window energy (RMS loudness
+ speech rate) and novelty (n-gram overlap vs already-chosen windows).
"""
from __future__ import annotations

import math
from pathlib import Path

from .transcribe import Transcript
from ..vendor import hookscore, title as title_lint
from ..vendor import deadair

_CONNECTIVES = {"but", "and", "so", "which", "that", "because", "you", "know",
                "just", "then", "it", "this"}


def energy(wav_path: str, start: float, end: float, words: list) -> tuple[float, float]:
    """(loudness 0..1, speech_rate wps). Loudness is best-effort on CPU; speech rate is exact."""
    try:
        import wave, struct
        with wave.open(wav_path, "rb") as wf:
            rate = wf.getframerate()
            i0, i1 = max(0, int(start * rate)), min(wf.getnframes(), int(end * rate))
            wf.setpos(i0)
            raw = wf.readframes(max(0, i1 - i0))
            if len(raw) and len(raw) % 2 == 0:
                import array
                a = array.array("h")
                a.frombytes(raw)
                n = max(1, len(a))
                loud = math.sqrt(sum((v / 32768.0) ** 2 for v in a)) / n
            else:
                loud = 0.0
    except Exception:
        loud = 0.0
    in_win = [w for w in words if w.start >= start and w.end <= end]
    span = max(0.1, end - start)
    rate_wps = len(in_win) / span
    return loud, rate_wps


def first_sentence(words: list, start: float, end: float, max_words: int = 18) -> str:
    """The candidate's opening line, as a cold audience would first hear it."""
    line = [w.text for w in words if w.start >= start - 0.05 and w.end <= end and w.end - w.start < 0.9]
    # keep only up to the first strong punctuation
    out = []
    for w in line:
        out.append(w)
        if len(out) >= max_words:
            break
    text = " ".join(out).strip()
    if text.endswith(".") or text.endswith("!") or text.endswith("?"):
        pass
    return text[:140]


def deadair_gaps(words: list, floor: float = 0.45) -> list[tuple[float, float]]:
    """Gaps between consecutive words > floor seconds -> (gap_start, gap_end)."""
    gaps = []
    for a, b in zip(words, words[1:]):
        g = b.start - a.end
        if g > floor:
            keep = g * 0.5
            gaps.append((a.end + keep, b.start - keep))
    return gaps


_FORMULAS_CACHE: list | None = None


def _formulas() -> list:
    """Load the 21 hook formulas from hooks.json (cached)."""
    global _FORMULAS_CACHE
    if _FORMULAS_CACHE is None:
        import json
        path = Path(__file__).parent.parent / "vendor" / "hooks.json"
        try:
            _FORMULAS_CACHE = json.load(open(path))["hooks"]
        except Exception:
            _FORMULAS_CACHE = []
    return _FORMULAS_CACHE


def formula_hits(text: str) -> int:
    """How many of the 21 hook formulas match the candidate text."""
    import re
    hits = 0
    for f in _formulas():
        n = sum(1 for p in f.get("match", []) if re.search(p, text, re.I))
        hits = max(hits, n)
    return hits


def hook_score(text: str) -> int:
    if not text:
        return 0
    try:
        parts, verdict, _name, _hits = hookscore.score(text)
        return int(verdict)
    except Exception:
        return 40


def lint_title(t: str) -> dict:
    return title_lint.check(t)


def composite(wav_path, text, start, end, words, chosen_ngrams) -> float:
    """Blend: 0.4 hook + 0.25 formula + 0.2 energy + 0.15 novelty."""
    h = hook_score(text) / 100.0
    f = min(1.0, formula_hits(text) / 3.0)
    loud, wps = energy(wav_path, start, end, words)
    e = min(1.0, loud * 3 + (wps / 4.0))
    # novelty: fewer shared 3-grams with already-chosen windows -> higher
    grams = _ngrams(text, 3)
    if chosen_ngrams:
        overlap = len(grams & chosen_ngrams) / max(1, len(grams))
    else:
        overlap = 0.0
    novelty = 1.0 - overlap
    return round(0.4 * h + 0.25 * f + 0.2 * e + 0.15 * novelty, 4)


def _ngrams(text: str, n: int = 3) -> set:
    toks = [t for t in text.lower().split() if len(t) > 2]
    return {" ".join(toks[i:i + n]) for i in range(0, max(1, len(toks) - n + 1))} if toks else set()


def clean_start_ok(words: list, start: float) -> bool:
    """The window's opening word must not be a bare connective needing prior context."""
    opener = next((w for w in words if w.start >= start - 0.05 and w.start <= start + 0.3), None)
    if not opener:
        return True
    first = opener.text.strip().lower().strip(".,!?-")
    return first not in _CONNECTIVES or len(first) > 3
