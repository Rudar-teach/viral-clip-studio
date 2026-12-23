"""JSON batch queue - one file per batch.

Pending batches live in `data/queue/pending_<batch_id>.json`, with a small
index at `data/queue/batches.json` mapping date -> [batch_id, ...] in
insertion order. This lets multiple videos' batches coexist on the same
day without clobbering each other (the old one-file-per-day layout
overwrote the earlier batch whenever a second video ran).

The legacy single-batch files (`pending_<date>.json`) are migrated in
place on first read: the file is moved to its batch-id name and
registered in the index.

  pending_<batch_id>.json            - one batch (a video's clip set)
  batches.json                      - {"2026-11-13": ["6377...", ...]}
  published/results_<date>_<id>.json - what went out + video ids
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import date
from pathlib import Path

from .. import config

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INDEX_NAME = "batches.json"


# ------------------------------------------------------------------ paths

def batch_path(batch: dict | str) -> Path:
    """Path of a batch's pending file (accepts a batch dict or batch_id)."""
    bid = batch.get("batch_id") if isinstance(batch, dict) else batch
    return config.QUEUE_DIR / f"pending_{bid}.json"


def _index_path() -> Path:
    return config.QUEUE_DIR / _INDEX_NAME


# ------------------------------------------------------------------ index

def _load_index() -> dict:
    p = _index_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_index(idx: dict) -> None:
    p = _index_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(idx, indent=2), encoding="utf-8")


def _register(batch: dict) -> None:
    idx = _load_index()
    day = batch.get("date") or date.today().isoformat()
    bid = batch["batch_id"]
    ids = idx.setdefault(day, [])
    if bid not in ids:
        ids.append(bid)
    _save_index(idx)


def _migrate_legacy() -> None:
    """Move one-file-per-day `pending_<date>.json` files into the
    per-batch layout and register them. Idempotent: legacy-named files
    that are already in the index are skipped."""
    d = config.QUEUE_DIR
    if not d.exists():
        return
    idx = _load_index()
    for f in d.glob("pending_*.json"):
        day = f.name[len("pending_"):-len(".json")]
        if not _DATE_RE.match(day):
            continue  # per-batch file, not legacy
        try:
            batch = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        bid = batch.get("batch_id") or uuid.uuid4().hex[:12]
        batch["batch_id"] = bid
        target = d / f"pending_{bid}.json"
        if not target.exists():
            f.rename(target)
        else:
            f.unlink()
        ids = idx.setdefault(day, [])
        if bid not in ids:
            ids.append(bid)
        _save_index(idx)
        break  # index saved; re-scan is cheap, and one pass handles common case


# ------------------------------------------------------------------ batches

def new_batch(source_url: str, source_title: str, language: str,
              publish_time: str, publish_pattern: str = "B") -> dict:
    from .. import config as _cfg
    return {
        "batch_id": uuid.uuid4().hex[:12],
        "date": date.today().isoformat(),
        "source_url": source_url,
        "source_title": source_title,
        "language": language,
        "publish_time": publish_time,
        "publish_pattern": publish_pattern or _cfg.PUBLISH_PATTERN,
        "clips": [],
    }


def write_pending(batch: dict) -> Path:
    """Persist a batch and register it in the date index."""
    p = batch_path(batch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(batch, indent=2), encoding="utf-8")
    _register(batch)
    return p


def read_batch(batch_id: str) -> dict | None:
    p = batch_path(batch_id)
    if not p.exists():
        _migrate_legacy()
        p = batch_path(batch_id)
        if not p.exists():
            return None
    return json.loads(p.read_text(encoding="utf-8"))


def read_pending(day: str | date | None = None,
                 batch_id: str | None = None) -> dict | None:
    """A batch for `day`: the named one, or the first registered for that
    day (None when `day` is None -> today's first batch)."""
    _migrate_legacy()
    if batch_id:
        return read_batch(batch_id)
    day = day or date.today().isoformat()
    day = day if day != "today" else date.today().isoformat()
    idx = _load_index()
    for bid in idx.get(day, []):
        b = read_batch(bid)
        if b is not None:
            return b
    return None


def batches_for_day(day: str | date | None = None) -> list[dict]:
    """All of a day's batches in the order they were created."""
    _migrate_legacy()
    day = day or date.today().isoformat()
    if day == "today":
        day = date.today().isoformat()
    idx = _load_index()
    out = []
    for bid in idx.get(day, []):
        b = read_batch(bid)
        if b is not None:
            out.append(b)
    # Legacy safety net: index may not know every file yet
    seen = {b["batch_id"] for b in out}
    for f in config.QUEUE_DIR.glob("pending_*.json"):
        bid = f.name[len("pending_"):-len(".json")]
        if bid in seen or bid in _load_index():
            continue
        b = read_batch(bid)
        if b is not None and b.get("date") == day:
            out.append(b)
    return out


def all_batches(limit: int = 50) -> list[dict]:
    """Newest-first list of every pending batch (across all days)."""
    _migrate_legacy()
    files = sorted(config.QUEUE_DIR.glob("pending_*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files[:limit]:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            continue
    return out


def add_clip(batch: dict, clip: dict) -> None:
    batch["clips"].append(clip)


def mark_published(batch: dict, clip_index: int, video_id: str,
                   status: str = "public") -> None:
    batch["clips"][clip_index]["video_id"] = video_id
    batch["clips"][clip_index]["status"] = status
    _save(batch)


def _save(batch: dict) -> None:
    p = batch_path(batch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(batch, indent=2), encoding="utf-8")
    _register(batch)


def write_results(day: str | date, batch: dict) -> Path:
    p = config.QUEUE_DIR / "published" / f"results_{day}_{batch.get('batch_id', 'batch')}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(batch, indent=2), encoding="utf-8")
    return p
