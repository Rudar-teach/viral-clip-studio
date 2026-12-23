"""Unit tests for pipeline.queue: batch lifecycle on disk.

Storage is one pending file per batch (+ a date index) so that multiple
videos run on the same day do not clobber each other's batches.
"""
from __future__ import annotations

from datetime import date
import json

import pytest

import viralstudio.config as config
from viralstudio.pipeline import queue

TODAY = date.today().isoformat()


def _sample_batch() -> dict:
    b = queue.new_batch(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "My great video",
        "en",
        "17:00",
    )
    queue.add_clip(b, {
        "file": "clip_00.mp4",
        "thumb": "clip_00.png",
        "title": "T1",
        "description": "D1",
        "hashtags": ["#shorts"],
        "status": "pending",
    })
    queue.add_clip(b, {
        "file": "clip_01.mp4",
        "thumb": "clip_01.png",
        "title": "T2",
        "description": "D2",
        "hashtags": ["#shorts"],
        "status": "pending",
    })
    return b


@pytest.fixture(autouse=True)
def _sandbox_queue(tmp_path, monkeypatch):
    """Point QUEUE_DIR at a temp dir so tests never touch data/queue."""
    monkeypatch.setattr(config, "QUEUE_DIR", tmp_path)
    yield
    # Clear any index side-effects between tests
    for f in tmp_path.glob("pending_*.json"):
        f.unlink()
    (tmp_path / "batches.json").unlink(missing_ok=True)


def test_new_batch_shape():
    b = queue.new_batch("https://youtu.be/abc", "Title", "en", "17:00")
    assert len(b["batch_id"]) == 12
    assert b["source_url"] == "https://youtu.be/abc"
    assert b["clips"] == []
    assert b["publish_pattern"] == "B"


def test_write_read_roundtrip_preserves_clips():
    b = _sample_batch()
    p = queue.write_pending(b)
    assert p.name == f"pending_{b['batch_id']}.json"
    assert p.exists()
    loaded = queue.read_batch(b["batch_id"])
    assert loaded is not None
    assert loaded["clips"] == b["clips"], "clips must survive the round trip"
    assert loaded["source_url"] == b["source_url"]
    assert loaded["batch_id"] == b["batch_id"]


def test_read_batch_missing_returns_none():
    assert queue.read_batch("deadbeef0000") is None


def test_two_batches_same_day_do_not_clobber():
    b1 = _sample_batch()
    b2 = _sample_batch()
    b2["source_title"] = "Second video"
    queue.write_pending(b1)
    queue.write_pending(b2)
    # Both must be readable by id
    assert queue.read_batch(b1["batch_id"])["source_title"] == "My great video"
    assert queue.read_batch(b2["batch_id"])["source_title"] == "Second video"
    # ...and both must be listed for the day, in creation order
    day_batches = queue.batches_for_day(b1["date"])
    assert [x["batch_id"] for x in day_batches] == [b1["batch_id"], b2["batch_id"]]


def test_read_pending_day_returns_first_batch_of_day():
    b1 = _sample_batch()
    b2 = _sample_batch()
    queue.write_pending(b1)
    queue.write_pending(b2)
    first = queue.read_pending(b1["date"])
    assert first is not None
    assert first["batch_id"] == b1["batch_id"]
    # Explicit batch id always wins
    assert queue.read_pending(b1["date"], b2["batch_id"])["batch_id"] == b2["batch_id"]


def test_read_pending_unknown_day_returns_none():
    assert queue.read_pending("1999-01-01") is None


def test_mark_published_sets_video_id_and_status():
    b = _sample_batch()
    queue.write_pending(b)
    queue.mark_published(b, 0, "vid-abc123")
    assert b["clips"][0]["video_id"] == "vid-abc123"
    assert b["clips"][0]["status"] == "public"
    # mark_published persists to the batch file
    loaded = queue.read_batch(b["batch_id"])
    assert loaded["clips"][0]["video_id"] == "vid-abc123"
    assert loaded["clips"][0]["status"] == "public"
    # other clip untouched
    assert "video_id" not in loaded["clips"][1]
    assert loaded["clips"][1]["status"] == "pending"


def test_legacy_pending_date_file_migrates():
    """Old one-file-per-day layout transparently upgrades to per-batch files."""
    legacy = config.QUEUE_DIR / f"pending_{TODAY}.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy_batch = queue.new_batch("https://youtu.be/old", "Old video", "en", "17:00")
    queue.add_clip(legacy_batch, {"file": "x.mp4", "status": "pending"})
    legacy.write_text(json.dumps(legacy_batch))

    # First read triggers the migration
    loaded = queue.read_pending(TODAY)
    assert loaded is not None
    assert loaded["batch_id"] == legacy_batch["batch_id"]
    # The legacy file is gone; the batch-id file is here
    assert not legacy.exists()
    assert queue.batch_path(loaded["batch_id"]).exists()
    # Index registered it under the day
    idx = json.loads((config.QUEUE_DIR / "batches.json").read_text())
    assert legacy_batch["batch_id"] in idx.get(TODAY, [])


def test_write_results(tmp_path, monkeypatch):
    b = _sample_batch()
    p = queue.write_results("2026-11-09", b)
    assert p.parent.name == "published"
    assert p.name.startswith("results_2026-11-09_")
    assert p.exists()
