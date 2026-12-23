"""Subtitle translation with timing preservation.

Translates a word-level transcript into a target language (default: English)
using the LLM, while keeping captions synced to the audio:

  * The transcript is grouped into natural clauses (punctuation, short gaps,
    or ~25 words) - these are the caption-relevant units.
  * Each batch of clauses is translated in one LLM call, returned as strict
    JSON that maps 1:1 to the input.
  * The translated clause is then re-spread across the ORIGINAL clause's
    time span, splitting the translation into words weighted by character
    length. Timing stays faithful to what was actually said.

Fallbacks:
  * No ANTHROPIC_API_KEY / LLM unreachable / malformed response -> the
    transcript is returned unchanged with `translated=False` so the
    pipeline never blocks on translation.
  * A single clause whose translation is missing/malformed -> that clause
    keeps its original words (rest of the transcript is still translated).

The "custom model" idea in one line: we don't train one - we route through
the LLM with a deterministic prompt + JSON schema + timing re-spread, which
is faster, cheaper, and easier to keep in sync than a seq2seq model, and it
reuses the key you already have for scoring.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace

from .transcribe import Transcript, Word


# ----------------------------------------------------------------- grouping

CLAUSE_PUNCT = {".", "!", "?", "…", "。", "！", "？"}
MAX_CLAUSE_WORDS = 25
MAX_CLAUSE_SPAN = 30.0        # seconds
GAP_BREAK = 0.5               # seconds


@dataclass
class Clause:
    text: str
    start: float
    end: float


def group_clauses(tr: Transcript) -> list[Clause]:
    """Split word-level transcript into natural caption clauses."""
    out: list[Clause] = []
    words: list[Word] = []
    start = 0.0
    last_end = 0.0

    def flush() -> None:
        if words:
            out.append(Clause(" ".join(w.text for w in words), start, last_end))

    for i, w in enumerate(tr.words):
        if not words:
            start = w.start
        # gap break
        if words and w.start - last_end > GAP_BREAK:
            flush()
            start = w.start
            words = []
        words.append(w)
        last_end = w.end
        t = w.text.rstrip()
        nxt = tr.words[i + 1] if i + 1 < len(tr.words) else None
        # punctuation break / size break / time break
        if t.endswith(tuple(CLAUSE_PUNCT)) or len(words) >= MAX_CLAUSE_WORDS \
           or (last_end - start) > MAX_CLAUSE_SPAN:
            flush()
            start = w.end
            words = []
    flush()
    return out


# ----------------------------------------------------------------- respread

def _spread(text: str, start: float, end: float, lang: str) -> list[Word]:
    """Split `text` into words timed proportionally across [start, end]."""
    toks = text.split()
    if not toks:
        return []
    weights = [len(t) + 1 for t in toks]
    total = sum(weights)
    t = start
    span = max(0.05, end - start)
    out = []
    for tok, wt in zip(toks, weights):
        dur = span * wt / total
        out.append(Word(text=tok, start=round(t, 3), end=round(min(t + dur, end), 3), language=lang))
        t += dur
    return out


# ----------------------------------------------------------------- LLM call

_SYSTEM = (
    "You are a subtitle translator. Translate each numbered line into the "
    "target language while preserving the meaning, tone and brevity of "
    "spoken subtitles. Keep lines short. Return ONLY JSON: "
    '{"translations": ["line1", "line2", ...]} in the same order, '
    "exactly one entry per input line."
)


def _llm_translate_clauses(clauses: list[Clause], target: str) -> list[str] | None:
    """One LLM call per batch. Returns translated lines, or None on failure."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    provider = os.environ.get("LLM_PROVIDER", "anthropic")
    if not api_key or provider != "anthropic":
        return None
    try:
        import anthropic
    except ImportError:
        return None

    client = anthropic.Anthropic(api_key=api_key)
    model = os.environ.get("LLM_MODEL", "claude-sonnet-4-5")
    numbered = "\n".join(f"{i+1}. {c.text}" for i, c in enumerate(clauses))
    prompt = (
        f"Translate these subtitle lines to {target}. Keep each translation "
        f"the same order as the input.\n{numbered}\n"
        "Return JSON only."
    )
    try:
        est_chars = sum(len(c.text) for c in clauses) * 3
        resp = client.messages.create(
            model=model,
            max_tokens=min(8000, max(1000, est_chars)),
            temperature=0.2,
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        trans = data.get("translations")
        if not isinstance(trans, list) or len(trans) != len(clauses):
            return None
        return [str(t).strip() for t in trans]
    except Exception:
        return None


# ----------------------------------------------------------------- driver

def translate_transcript(tr: Transcript, target: str = "en",
                         batch_size: int = 30) -> Transcript:
    """Translate `tr` to `target`, preserving word-level timing.

    Returns a NEW Transcript whose words carry the translated text,
    `language=target`, and `original_language` set. Never raises: on any
    failure the original transcript is returned with `translated=False`.
    """
    src = (tr.language or "en").lower()
    tgt = target.lower()
    if tgt in ("source", "auto") or tgt == src:
        return replace(tr, translated=False, original_language=src,
                       note=f"no translation needed (target={target})")
    if not tr.words:
        return replace(tr, translated=False, original_language=src)

    clauses = group_clauses(tr)
    words: list[Word] = []
    any_failed = False
    for b0 in range(0, len(clauses), batch_size):
        batch = clauses[b0:b0 + batch_size]
        trans = _llm_translate_clauses(batch, tgt)
        if trans is None:
            any_failed = True
            break  # no more LLM calls; keep originals for the rest
        for clause, tl in zip(batch, trans):
            if not tl or tl == clause.text:
                words.extend(_spread(clause.text, clause.start, clause.end, src))
            else:
                words.extend(_spread(tl, clause.start, clause.end, tgt))
    if any_failed:
        return replace(tr, translated=False, original_language=src,
                       note=f"LLM translation unavailable - kept {src} source text")

    return Transcript(
        words=words,
        language=tgt,
        segments=[],            # word-level data is what downstream uses
        original_language=src,
        translated=True,
    )


def should_translate() -> str | None:
    """Return the target language from config, or None when translation is off."""
    target = os.environ.get("TRANSLATE_SUBS", "en").lower()
    if target in ("source", "auto", "off", "none"):
        return None
    return target or "en"
