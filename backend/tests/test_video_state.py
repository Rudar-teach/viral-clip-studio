"""Unit tests for pipeline.video_state (per-video heat + pins/skips)."""
from __future__ import annotations

import pytest

import viralstudio.config as config
from viralstudio.pipeline import video_state
from viralstudio.pipeline.scoring import Segment


@pytest.fixture(autouse=True)
def _sandbox_state(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    yield


def test_load_missing_returns_defaults():
    st = video_state.load("vid1")
    assert st["pins"] == []
    assert st["skips"] == []
    assert st["heat"] == []


def test_save_load_roundtrip():
    st = video_state.load("vid1")
    st["pins"] = [{"start": 10, "end": 30, "label": "good part"}]
    video_state.save(st)
    again = video_state.load("vid1")
    assert again["pins"] == st["pins"]


def test_skips_remove_overlapping_segments():
    st = {"video_id": "v", "skips": [{"start": 50, "end": 80, "label": "ad"}],
          "pins": []}
    segs = [Segment(id="a", start=60, end=70, text="in skip zone", score=0.9),
            Segment(id="b", start=200, end=220, text="fine", score=0.5)]
    out, rep = video_state.apply_pins_skips(segs, st, duration=300, max_n=15)
    assert [s.text for s in out] == ["fine"]
    assert rep["skipped"] == 1


def test_pins_add_missing_ranges_and_are_flagged():
    st = {"video_id": "v", "skips": [],
          "pins": [{"start": 400, "end": 420, "label": "must include"}]}
    segs = [Segment(id="a", start=200, end=220, text="x", score=0.5)]
    out, rep = video_state.apply_pins_skips(segs, st, duration=500, max_n=15)
    assert rep["pinned_in"] == 1
    pinned = [s for s in out if s.pinned]
    assert len(pinned) == 1
    assert 400 <= pinned[0].start <= 420


def test_pin_survives_cap():
    # max_n=2, but a pinned clip + two scored clips -> pinned is kept
    st = {"video_id": "v", "skips": [],
          "pins": [{"start": 400, "end": 430, "label": "pin"}]}
    segs = [Segment(id="a", start=10, end=40, text="s1", score=0.9),
            Segment(id="b", start=100, end=130, text="s2", score=0.8)]
    out, rep = video_state.apply_pins_skips(segs, st, duration=500, max_n=2)
    assert len(out) == 2
    # The pin (score 1.0) beats the 0.8 scored clip at the cap
    assert any(s.pinned for s in out)
    assert rep["dropped_for_cap"] == 1


def test_pin_already_covered_not_duplicated():
    st = {"video_id": "v", "skips": [],
          "pins": [{"start": 20, "end": 45, "label": "dup"}]}
    segs = [Segment(id="a", start=20, end=40, text="covers it", score=0.9)]
    out, rep = video_state.apply_pins_skips(segs, st, duration=300, max_n=15)
    assert rep["pinned_in"] == 0
    assert len(out) == 1


def test_record_heat_keeps_top_candidates_sorted_by_start():
    st = video_state.load("v2")
    video_state.record_heat("v2", [
        {"start": 300, "end": 330, "score": 0.9},
        {"start": 10, "end": 30, "score": 0.4},
        {"start": 150, "end": 170, "score": 0.7},
    ])
    heat = video_state.load("v2")["heat"]
    assert [h["start"] for h in heat] == [10, 150, 300]
