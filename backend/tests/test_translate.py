"""Tests for the subtitle translation stage (pipeline/translate.py).

The LLM path is monkeypatched so these run without an API key; the
timing-preservation contract (what actually syncs captions) is tested
directly.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from viralstudio.pipeline import translate
from viralstudio.pipeline.transcribe import Transcript, Word


def _tr(words):
    return Transcript(
        words=[Word(text=t, start=s, end=e, language="fr") for t, s, e in words],
        language="fr",
    )


# ---------------------------------------------------------------- group_clauses

def test_group_clauses_splits_on_gap():
    # 0.6 s gap > GAP_BREAK (0.5) -> new clause
    tr = _tr([
        ("bonjour", 0.0, 0.5), ("le", 0.5, 0.8), ("monde", 0.8, 1.4),
        ("voila", 2.0, 2.4),
    ])
    clauses = translate.group_clauses(tr)
    assert [c.text for c in clauses] == ["bonjour le monde", "voila"]
    assert clauses[0].start == 0.0 and clauses[0].end == 1.4
    assert clauses[1].start == 2.0 and clauses[1].end == 2.4


def test_group_clauses_splits_on_punctuation():
    tr = _tr([
        ("stop.", 0.0, 0.5), ("continue", 0.5, 0.9),
    ])
    clauses = translate.group_clauses(tr)
    assert [c.text for c in clauses] == ["stop.", "continue"]


def test_group_clauses_caps_at_25_words():
    tr = _tr([(f"w{i}", float(i), float(i) + 0.4) for i in range(60)])
    clauses = translate.group_clauses(tr)
    assert all(len(c.text.split()) <= 25 for c in clauses)
    # every word is covered exactly once, in order
    rejoined = " ".join(c.text for c in clauses)
    assert len(rejoined.split()) == 60
    assert rejoined.split() == [f"w{i}" for i in range(60)]


# ---------------------------------------------------------------- _spread

def test_spread_preserves_span_and_count():
    ws = translate._spread("hello wide world", 10.0, 16.0, "en")
    assert len(ws) == 3
    assert ws[0].start == 10.0
    assert abs(ws[-1].end - 16.0) < 0.34          # last word may end early
    assert all(ws[i].end >= ws[i + 1].start - 1e-6 for i in range(2))
    assert [w.text for w in ws] == ["hello", "wide", "world"]


def test_spread_proportional_by_length():
    ws = translate._spread("x longword", 0.0, 2.0, "en")
    assert ws[0].end - ws[0].start < ws[1].end - ws[1].start


# ---------------------------------------------------------------- no-op cases

def test_target_equal_source_no_translation(monkeypatch):
    tr = _tr([("bonjour", 0.0, 1.0)])
    monkeypatch.setenv("TRANSLATE_SUBS", "fr")     # same as detected
    out = translate.translate_transcript(tr, "fr")
    assert out.translated is False
    assert out.words[0].text == "bonjour"


def test_target_source_keyword_no_translation():
    tr = _tr([("bonjour", 0.0, 1.0)])
    out = translate.translate_transcript(tr, "source")
    assert out.translated is False
    assert out.original_language == "fr"


# ---------------------------------------------------------------- LLM path

def test_llm_translation_retimes_words(monkeypatch):
    tr = _tr([("bonjour", 0.0, 0.5), ("le", 0.5, 0.8), ("monde", 0.8, 1.4)])
    monkeypatch.setattr(
        translate, "_llm_translate_clauses",
        lambda clauses, target: ["hello world"],
    )
    out = translate.translate_transcript(tr, "en")
    assert out.translated is True
    assert out.language == "en"
    assert out.original_language == "fr"
    assert " ".join(w.text for w in out.words) == "hello world"
    # timing spans the original clause range
    assert out.words[0].start == 0.0
    assert out.words[-1].end <= 1.4 + 1e-3
    # every word is marked english
    assert all(w.language == "en" for w in out.words)


def test_llm_unavailable_keeps_source(monkeypatch):
    tr = _tr([("bonjour", 0.0, 1.0)])
    monkeypatch.setattr(translate, "_llm_translate_clauses", lambda *a, **k: None)
    out = translate.translate_transcript(tr, "en")
    assert out.translated is False
    assert " ".join(w.text for w in out.words) == "bonjour"
    assert out.original_language == "fr"


def test_missing_clause_translation_falls_back_per_clause(monkeypatch):
    # two clauses: 0.6 s gap between them (> GAP_BREAK 0.5)
    tr = _tr([
        ("bonjour", 0.0, 0.5), ("le", 0.5, 0.8), ("monde", 0.8, 1.4),
        ("voila", 2.0, 2.4),
    ])
    def fake(clauses, target):
        # translate the first clause, drop the second (bad input)
        return ["hello world", ""]
    monkeypatch.setattr(translate, "_llm_translate_clauses", fake)
    out = translate.translate_transcript(tr, "en")
    joined = " ".join(w.text for w in out.words)
    assert "hello world" in joined
    # the empty translation falls back to the original clause text
    assert "voila" in joined


# ---------------------------------------------------------------- should_translate

def test_should_translate_reads_env(monkeypatch):
    monkeypatch.setenv("TRANSLATE_SUBS", "es")
    assert translate.should_translate() == "es"
    monkeypatch.setenv("TRANSLATE_SUBS", "source")
    assert translate.should_translate() is None
    monkeypatch.setenv("TRANSLATE_SUBS", "off")
    assert translate.should_translate() is None
