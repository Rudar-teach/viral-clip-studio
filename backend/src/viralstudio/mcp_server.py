"""Viral Studio MCP server.

Exposes the pipeline + publishers as MCP tools so an MCP client (Claude
Desktop / Claude Code / any MCP host) can drive the whole flow:

  * generate_reels      -> start the pipeline in the background, returns a job id
  * get_pipeline_status -> poll a job until it finishes
  * list_clips          -> read the day's rendered + queued clips
  * publish_youtube     -> upload/flip the batch (Data API v3)
  * publish_instagram   -> Reels flow (Meta Graph, professional accounts)
  * publish_status      -> merged view of pending + published state

Transport: stdio (`.run("stdio")`). The long pipeline never blocks the
stdio loop - it runs on the shared background JobQueue and is polled via
get_pipeline_status.

Run it directly (for debugging):
    cd backend
    .venv/Scripts/python -m viralstudio.mcp_server

Or register it with an MCP client (see .mcp.json at the repo root).
"""
from __future__ import annotations

import json
import os
from datetime import date

from mcp.server.mcpserver import MCPServer

from . import config
from .jobs import queue as jobs
from .pipeline import queue as batchq


server = MCPServer(
    name="viral-studio",
    title="Viral Clip Studio",
    description=(
        "Turn one YouTube video into 15-20 captioned vertical reels and "
        "publish them to YouTube and Instagram."
    ),
    version="0.1.0",
)


def _json(payload: dict) -> str:
    return json.dumps(payload, indent=2, default=str)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

@server.tool()
def generate_reels(url: str, limit: int | None = None) -> str:
    """Start turning a YouTube video into captioned vertical reels.

    Runs the full pipeline in the background (download, transcribe, viral
    scoring, 9:16 cut, burned-in English captions, titles/hashtags). Nothing
    is uploaded - call publish_youtube / publish_instagram when ready.

    Args:
        url: A public YouTube watch/shorts/youtu.be URL.
        limit: Optional max number of reels (default 15-20, auto-scaled to
            source length; a short video yields fewer).
    Returns:
        A job id. Poll it with get_pipeline_status until status is 'done' or
        'error' (a 15-min source takes ~20-40 min on CPU).
    """
    from .pipeline.download import _validate_url
    try:
        _validate_url(url)
    except ValueError as e:
        return _json({"ok": False, "error": str(e)})
    job = jobs.submit(url, clip_limit=limit)
    return _json({
        "ok": True,
        "job_id": job.id,
        "status": "queued",
        "next": "poll get_pipeline_status(job_id) until status is done/error",
    })


@server.tool()
def get_pipeline_status(job_id: str) -> str:
    """Poll a pipeline job started by generate_reels."""
    j = jobs.get(job_id)
    if not j:
        return _json({"ok": False, "error": f"unknown job {job_id}"})
    return _json({
        "ok": True,
        "job_id": job_id,
        "status": j["status"],
        "stage": j.get("stage", ""),
        "last_lines": (j.get("progress") or [])[-5:],
        "result": j.get("result"),
        "error": j.get("error") or None,
    })


@server.tool()
def list_clips(day: str = "today") -> str:
    """List the rendered + queued clips for a date (or 'today')."""
    batch = batchq.read_pending(day if day != "today" else None)
    if not batch:
        return _json({"ok": True, "date": day, "clips": [],
                      "note": "no batch yet - run generate_reels first"})
    return _json({
        "ok": True,
        "date": batch.get("date"),
        "source_url": batch.get("source_url"),
        "language": batch.get("language"),
        "publish_time": batch.get("publish_time"),
        "clips": [
            {
                "id": c.get("id"),
                "title": c.get("title"),
                "start": c.get("start"),
                "end": c.get("end"),
                "status": c.get("status", "pending"),
                "video_id": c.get("video_id"),
            }
            for c in batch.get("clips", [])
        ],
    })


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

@server.tool()
def publish_youtube(day: str = "today", dry_run: bool = True) -> str:
    """Publish the day's batch to YouTube (Data API v3).

    Pattern B (default): flips the private inserts to public. Pattern A:
    uploads public now. dry_run=True logs the calls without uploading.

    Requires (one-time, user-side): GCP project + YouTube Data API v3 +
    a Desktop OAuth client, `viralstudio setup-auth` run once, and a
    quota increase to 50k-100k/day. If missing, this returns the exact
    missing step instead of raising.
    """
    from .yt import publish
    d = day if day != "today" else None
    try:
        res = publish.publish_now(d, dry_run=dry_run)
        return _json(res)
    except FileNotFoundError as e:
        return _json({"ok": False, "error": str(e),
                      "hint": "Run generate_reels first, then list_clips to confirm."})
    except Exception as e:  # auth / quota / network - surface, don't crash the server
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}",
                      "hint": "Check setup: GCP quota, `viralstudio setup-auth`, and "
                               "YOUTUBE token in backend/data/youtube/."})


# ---------------------------------------------------------------------------
# Instagram
# ---------------------------------------------------------------------------

@server.tool()
def publish_instagram(day: str = "today", dry_run: bool = True,
                      base_url: str = "") -> str:
    """Publish the day's batch as Instagram Reels (Meta Graph API).

    Requires a professional (Business/Creator) account linked to a Facebook
    Page + a long-lived token (IG_ENABLED=1, IG_TOKEN=... in .env).
    Personal accounts have no posting API - for those, the pipeline writes
    a manual ig_bundle.zip instead (see list_clips -> ig_bundle).

    base_url must be an https URL an external service can fetch the
    clips from (Meta pulls the video by URL). For local use, serve the
    FastAPI app on a reachable host and pass its base here.
    """
    from .ig import publish as ig
    batch = batchq.read_pending(day if day != "today" else None)
    if not batch:
        return _json({"ok": False, "error": f"no pending batch for {day}",
                      "hint": "Run generate_reels first."})
    base = base_url or f"http://{config.HOST}:{config.PORT}"
    try:
        res = ig.publish_batch(batch, base, dry_run=dry_run)
        return _json({"ok": True, "results": res})
    except ig.InstagramNotConfigured as e:
        return _json({"ok": False, "error": str(e)})
    except Exception as e:
        return _json({"ok": False, "error": f"{type(e).__name__}: {e}",
                      "hint": "Verify IG_ENABLED=1, IG_TOKEN set, and the clips are "
                               "reachable as an https URL for Meta to fetch."})


# ---------------------------------------------------------------------------
# Merged status
# ---------------------------------------------------------------------------

@server.tool()
def publish_status(day: str = "today") -> str:
    """Merged view: pending batch + any published results for a date."""
    d = day if day != "today" else None
    batch = batchq.read_pending(d)
    results_path = config.QUEUE_DIR / "published" / f"results_{(batch or {}).get('date', date.today().isoformat())}.json"
    published = None
    if results_path.exists():
        published = json.loads(results_path.read_text(encoding="utf-8"))
    return _json({
        "ok": True,
        "date": (batch or {}).get("date", d),
        "pending": batch,
        "published": published,
    })


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    """Run the server over stdio (blocking)."""
    server.run("stdio")


if __name__ == "__main__":
    main()
