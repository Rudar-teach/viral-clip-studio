"""YouTube publishing with quota-aware backoff.

Two patterns:
  A - burst-public:  insert all clips as `public` at the scheduled moment.
  B - staged-flip:   insert all clips as `private` during the day; at the
                    scheduled moment, flip every clip `private -> public`
                    with `videos.update` (50 units each, vs 1600 for insert).
                    This is the default and keeps the 17:00 moment under the
                    daily quota pool.

Quota math: 15-20 clips x 1600 units/insert = 24k-32k units, which exceeds
the default 10k/day. The user must request a 50k-100k/day increase in GCP
Quotas before a full run. `--dry-run` logs intended calls without hitting
the API so you can verify the batch before the first live run.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date
from pathlib import Path

from google.api_core import retry
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from .. import config
from ..pipeline import queue
from . import auth

log = logging.getLogger("viralstudio.publish")

_RETRYABLE = ("quotaExceeded", "rateLimitExceeded", "503")


def _retryable(e: HttpError) -> bool:
    msg = str(e)
    return any(k in msg for k in _RETRYABLE) or (500 <= e.resp.status < 600)


def _execute_with_backoff(req, max_tries: int = 5, base: float = 2.0):
    """Exponential backoff on quota / rate-limit / 5xx responses."""
    for attempt in range(1, max_tries + 1):
        try:
            return req.execute()
        except HttpError as e:
            if _retryable(e) and attempt < max_tries:
                delay = base * (2 ** (attempt - 1))
                log.warning("retryable error on attempt %d (%s) - sleeping %.1fs",
                            attempt, e, delay)
                time.sleep(delay)
                continue
            raise
    raise RuntimeError("unreachable")


def _insert_one(clip: dict, yt, pattern: str, dry_run: bool) -> dict:
    privacy = "public" if (pattern == "A") else "private"
    media = MediaFileUpload(clip["file"], chunksize=8 * 1024 * 1024, resumable=True)
    body = {
        "snippet": {
            "title": clip.get("title", "")[:90],
            "description": clip.get("description", "")[:5000],
            "tags": clip.get("hashtags", []),
            "categoryId": config.YOUTUBE_CID,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
        },
    }
    if dry_run:
        log.info("[dry-run] would insert %s as %s: %r",
                 clip.get("file"), privacy, clip.get("title"))
        return {"id": "dry-run", "dry_run": True}

    req = yt.videos().insert(part="snippet,status,recordingDetails",
                             body=body, media_body=media)
    resp = _execute_with_backoff(req)
    video_id = resp["id"]

    # Custom thumbnail (50 units) if we have a cover frame.
    thumb = clip.get("thumb")
    if thumb and Path(thumb).exists():
        try:
            yt.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumb, mimetype="image/webp"))
        except HttpError:
            log.warning("thumbnail upload failed for %s - continuing", video_id)
    return {"id": video_id}


def insert_batch(batch: dict, private: bool = False, dry_run: bool = False) -> None:
    """Insert all clips in the batch. `private=True` is Pattern B staging.

    In `A` we go straight to public at the scheduled moment; in `B` the
    pipeline calls this during the day (private=True), and `flip_public()`
    is what runs at the fixed time.
    """
    if not batch.get("clips"):
        log.warning("insert_batch: no clips in batch %s", batch.get("batch_id"))
        return
    # Lazy-load credentials: a dry-run must work with no token/OAuth at all.
    yt = None if dry_run else auth.client()
    for i, clip in enumerate(batch["clips"]):
        if clip.get("video_id") and not dry_run:
            log.info("clip %d already has video_id %s - skipping", i, clip["video_id"])
            continue
        if dry_run:
            _insert_one(clip, yt, pattern="A", dry_run=True)
            continue
        pattern = "A" if not private else "B"
        r = _insert_one(clip, yt, pattern=pattern, dry_run=False)
        queue.mark_published(batch, i, r["id"],
                             status="public" if pattern == "A" else "private")
        if i < len(batch["clips"]) - 1:
            time.sleep(config.SPACE_S)


def flip_due(batch: dict, now: str | None = None, dry_run: bool = False) -> list[dict]:
    """Feature 3: flip only the clips whose per-clip `post_at` time has come.

    `post_at` is an ISO local time ("2026-11-14T09:00") the UI sets via the
    calendar. Clips without a `post_at` fall back to the batch's global
    `publish_time`. A clip is due when its scheduled moment <= now.
    """
    from datetime import datetime
    now_dt = (datetime.fromisoformat(now) if now
              else datetime.now())
    clips = batch.get("clips", [])
    global_time = batch.get("publish_time", "17:00")
    due: list[int] = []
    for i, c in enumerate(clips):
        if not c.get("video_id") or c.get("status") != "private":
            continue
        post_at = c.get("post_at")
        if post_at:
            target = datetime.fromisoformat(post_at)
        else:
            target = now_dt.replace(hour=int(global_time[:2]),
                                    minute=int(global_time[3:5]),
                                    second=0, microsecond=0)
        if now_dt >= target:
            due.append(i)
    return flip_indices(batch, due, dry_run=dry_run)


def flip_indices(batch: dict, indices: list[int], dry_run: bool = False) -> list[dict]:
    """Flip the given clip indices private -> public (shared by the two modes)."""
    clips = batch.get("clips", [])
    if not indices:
        log.info("flip: nothing due (dry_run=%s)", dry_run)
        return []
    # Dry-run needs no credentials.
    yt = None if dry_run else auth.client()
    results = []
    for i in indices:
        vid = clips[i]["video_id"]
        if dry_run:
            log.info("[dry-run] would flip %s to public", vid)
            results.append({"index": i, "video_id": vid, "status": "dry-run"})
            continue
        req = yt.videos().update(part="status", id=vid,
                                 body={"status": {"privacyStatus": "public"}})
        _execute_with_backoff(req)
        queue.mark_published(batch, i, vid, status="public")
        results.append({"index": i, "video_id": vid, "status": "public"})
    # Persist the results for the day
    queue.write_results(batch.get("date") or date.today().isoformat(), batch)
    return results


def flip_public(batch: dict, dry_run: bool = False) -> list[dict]:
    """Pattern B: at the fixed time, flip every clip private -> public."""
    clips = batch.get("clips", [])
    pending = [i for i, c in enumerate(clips) if c.get("video_id")
               and c.get("status") == "private"]
    return flip_indices(batch, pending, dry_run=dry_run)
    if not pending:
        log.info("flip_public: no pending private clips to flip (dry_run=%s)", dry_run)
        return []
    # Dry-run needs no credentials.
    yt = None if dry_run else auth.client()
    results = []
    for i in pending:
        vid = clips[i]["video_id"]
        if dry_run:
            log.info("[dry-run] would flip %s to public", vid)
            results.append({"index": i, "video_id": vid, "status": "dry-run"})
            continue
        req = yt.videos().update(part="status", id=vid,
                                 body={"status": {"privacyStatus": "public"}})
        _execute_with_backoff(req)
        queue.mark_published(batch, i, vid, status="public")
        results.append({"index": i, "video_id": vid, "status": "public"})
    # Persist the results for the day
    queue.write_results(batch.get("date") or date.today().isoformat(), batch)
    return results


def publish_now(date_str: str | None = None, dry_run: bool = False) -> dict:
    """One-call entry point for `viralstudio publish`.

    Reads `data/queue/pending_<date>.json`; if Pattern B, flips the private
    clips; if Pattern A, uploads everything as public right now.
    """
    day = date_str or date.today().isoformat()
    batch = queue.read_pending(day)
    if not batch:
        raise FileNotFoundError(f"No pending batch for {day} - "
                                f"run the pipeline first (`viralstudio run <url>`)")
    pattern = batch.get("publish_pattern", config.PUBLISH_PATTERN)
    log.info("publish_now date=%s pattern=%s dry_run=%s (%d clips)",
             day, pattern, dry_run, len(batch.get("clips", [])))
    if pattern == "B":
        # If any clip carries a per-clip post time (Feature 3 calendar),
        # flip only the ones due now - the rest wait for their slot.
        if any(c.get("post_at") for c in batch.get("clips", [])):
            results = flip_due(batch, dry_run=dry_run)
        else:
            results = flip_public(batch, dry_run=dry_run)
    else:
        insert_batch(batch, private=False, dry_run=dry_run)
        results = []
        for i, c in enumerate(batch.get("clips", [])):
            results.append({"index": i, "video_id": c.get("video_id"),
                            "status": c.get("status")})
    return {"date": day, "pattern": pattern, "dry_run": dry_run,
            "results": results}
