"""Unit tests for pipeline.scoring.select_segments (offline fallback path).

The fake transcript is a ~60s source of 0.3s words spaced 0.5s apart, with a
sentence period every 8 words so clause boundaries fall on a predictable 4s
grid. No real audio file is needed: heuristics.energy swallows the missing
wav and falls back to a 0.0 loudness.
"""
from __future__ import annotations

import pytest

from viralstudio.pipeline import scoring
from viralstudio.pipeline.transcribe import Transcript, Word


_LIB = ["hook", "proof", "mistake", "story", "cash", "brain", "leverage", "moment"]


def make_transcript(duration: float) -> Transcript:
    """Deterministic word list: 2 words/s, '.' every 8th word (4s sentences)."""
    words: list[Word] = []
    n = 0
    t = 0.0
    while t < duration - 0.5:
        text = _LIB[n % 8]
        if n % 8 == 7:
            text += "."
        words.append(Word(text=text, start=round(t, 2), end=round(t + 0.3, 2)))
        t = round(t + 0.5, 2)
        n += 1
    return Transcript(words=words, language="en")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Force the heuristic fallback: no Claude key, default provider."""
    for key in ("ANTHROPIC_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)


def _assert_nonoverlap(segs) -> None:
    for a, b in zip(segs, segs[1:]):
        assert b.start >= a.end, f"overlap: {a.start}-{a.end} vs {b.start}-{b.end}"


def _assert_durations(segs) -> None:
    for s in segs:
        d = s.end - s.start
        assert 20.0 - 0.05 <= d <= 45.0 + 0.05, f"duration {d} out of 20..45 for {s}"


def test_offline_fallback_pool_has_at_least_three():
    tr = make_transcript(60.0)
    cands = scoring.candidates(tr, 60.0)
    pool = scoring.score(cands, "no-such-file.wav", tr.words)
    # Offline fallback (B-layer) must offer at least 3 scored candidates.
    assert len(pool) >= 3
    # Without ANTHROPIC_API_KEY, the Claude layer refuses to run.
    assert scoring.claude_select(pool, tr, "test source") is None


def test_select_segments_60s_nonoverlap_and_length():
    tr = make_transcript(60.0)
    segs = scoring.select_segments(
        tr, "no-such-file.wav", 60.0, "short source", min_n=2, max_n=4
    )
    assert len(segs) >= 2, f"expected >=2 segments from 60s source, got {len(segs)}"
    _assert_nonoverlap(segs)
    _assert_durations(segs)
    # All within source bounds
    for s in segs:
        assert 0.0 <= s.start < s.end <= 60.0 + 0.05, s


def test_select_segments_long_source_returns_at_least_three_offline():
    # 60s of source cannot hold 3 non-overlapping 20-45s clips, so this one
    # uses a 3-minute source to prove the offline fallback scales to >=3.
    tr = make_transcript(180.0)
    segs = scoring.select_segments(
        tr, "no-such-file.wav", 180.0, "long source", min_n=3, max_n=6
    )
    assert len(segs) >= 3, f"expected >=3 offline segments, got {len(segs)}"
    _assert_nonoverlap(segs)
    _assert_durations(segs)
    for s in segs:
        assert 0.0 <= s.start < s.end <= 180.0 + 0.05, s


def test_empty_transcript_yields_no_segments():
    assert scoring.select_segments(
        Transcript(words=[], language="en"), "x.wav", 60.0, "empty",
        min_n=1, max_n=2,
    ) == []
