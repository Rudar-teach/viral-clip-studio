"""Unit tests for pipeline.learning (personal weights feed-back) and
yt.publish.flip_due (Feature 3 per-clip schedules)."""
from __future__ import annotations

from datetime import datetime

import pytest

import viralstudio.config as config
from viralstudio.pipeline import learning
from viralstudio.yt import publish as yt_publish


@pytest.fixture(autouse=True)
def _sandbox_learning(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    yield


def test_no_weights_means_zero_boost():
    w = learning.load_weights()
    assert learning.boost_score("some text here", w) == 0.0


def test_record_then_boosts_matching_text():
    learning.record([
        {"text": "iphone 17 pro battery life is amazing", "views": 5000,
         "likes": 400, "watch_time_s": 300},
    ])
    w = learning.load_weights()
    assert w["n_samples"] == 1
    assert w["strong"], "record should have written strong n-grams"
    # Text sharing the proven n-grams gets a boost; unrelated text gets 0
    hit = learning.boost_score("iphone 17 pro battery life is amazing", w)
    miss = learning.boost_score("completely different cooking pasta recipe", w)
    assert hit > 0.0
    assert miss == 0.0


def test_no_views_not_recorded():
    before = learning.load_weights()
    learning.record([{"text": "low volume clip", "views": 0,
                      "likes": 0, "watch_time_s": 0}])
    after = learning.load_weights()
    assert after["n_samples"] == before["n_samples"]


# ------------------------------------------------------------------ flip_due

def _batch(posts: dict[str, str], day: str = "2026-11-14") -> dict:
    clips = []
    for i, (cid, at) in enumerate(posts.items()):
        c = {"id": cid, "video_id": f"vid-{cid}", "status": "private"}
        if at:
            c["post_at"] = at
        clips.append(c)
    return {"batch_id": "b", "date": day, "publish_time": "17:00",
            "publish_pattern": "B", "clips": clips}


def test_flip_due_only_flips_arrived_slots(monkeypatch):
    b = _batch({"c00": "2026-11-14T08:00", "c01": "2026-11-14T20:00",
                "c02": None})  # c02 uses the global 17:00
    called: list[int] = []
    monkeypatch.setattr(yt_publish.queue, "mark_published",
                        lambda batch, i, vid, status="public": None)
    monkeypatch.setattr(yt_publish.queue, "write_results",
                        lambda day, batch: None)
    results = yt_publish.flip_due(b, now="2026-11-14T09:00", dry_run=True)
    flipped = sorted(r["index"] for r in results)
    # 09:00 -> due: c00 (08:00) and c02 (global 17:00? no: 09:00 < 17:00)
    # so only c00 (index 0) is due
    assert flipped == [0]


def test_flip_due_after_global_time_flips_fallbacks(monkeypatch):
    b = _batch({"c00": "2026-11-14T08:00", "c02": None})
    monkeypatch.setattr(yt_publish.queue, "mark_published",
                        lambda batch, i, vid, status="public": None)
    monkeypatch.setattr(yt_publish.queue, "write_results",
                        lambda day, batch: None)
    results = yt_publish.flip_due(b, now="2026-11-14T18:00", dry_run=True)
    flipped = sorted(r["index"] for r in results)
    # 18:00: c00 (08:00, due) + c02 (global 17:00, due). c01 was 20:00 -> not due
    assert flipped == [0, 1]


def test_flip_due_nothing_due(monkeypatch):
    b = _batch({"c00": "2026-11-15T08:00"})  # tomorrow
    monkeypatch.setattr(yt_publish.queue, "mark_published",
                        lambda batch, i, vid, status="public": None)
    monkeypatch.setattr(yt_publish.queue, "write_results",
                        lambda day, batch: None)
    results = yt_publish.flip_due(b, now="2026-11-14T18:00", dry_run=True)
    assert results == []
