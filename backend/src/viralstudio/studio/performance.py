"""Read back the live stats for a batch's published reels and fold the
best performers into the learning weights.

YouTube clips are read via the Data API `videos` statistics endpoint
(best-effort: works when the video has stats; 0s otherwise). Instagram
Reels have no cheap read-back without the full Graph polling chain, so
they show up as published-but-unmeasured.
"""
from __future__ import annotations

import time

from .. import config
from ..pipeline import learning


def collect(batch: dict, refresh: bool = True) -> dict:
    """Return {clips:[PerformanceRow...], updated_at, note} for a batch.

    A PerformanceRow is a clip dict extended with views/likes/comments/
    watch_time_s + a `learned` flag (True when it fed the weights file).
    """
    rows: list[dict] = []
    for c in batch.get("clips", []):
        row = {
            "clip_id": c.get("id"),
            "title": c.get("title", ""),
            "status": c.get("status", "pending"),
            "video_id": c.get("video_id", ""),
            "platform": "youtube",
        }
        rows.append(row)

    vids = [c.get("video_id") for c in batch.get("clips", [])
            if c.get("video_id")]
    stats: dict[str, dict] = {}
    note = ""
    if refresh and vids:
        stats, err = _fetch_yt_stats(vids)
        if err:
            note = err
    for row in rows:
        st = stats.get(row["video_id"], {})
        row["views"] = st.get("views", 0)
        row["likes"] = st.get("likes", 0)
        row["comments"] = st.get("comments", 0)
        row["watch_time_s"] = st.get("watch_time_s", 0)
        row["learned"] = bool(st.get("views") or st.get("watch_time_s"))

    # Feed the learner: only clips with real volume and a hook to learn from.
    feedable = [r for r in rows if r.get("views", 0) > 0]
    if feedable:
        learning.record([{
            "text": _row_text(batch, r["clip_id"]),
            "views": r.get("views", 0),
            "likes": r.get("likes", 0),
            "watch_time_s": r.get("watch_time_s", 0),
        } for r in feedable])

    return {"clips": rows, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "note": note}


def _row_text(batch: dict, clip_id: str) -> str:
    c = next((x for x in batch.get("clips", []) if x.get("id") == clip_id), {})
    return f"{c.get('title', '')} {c.get('hook', '')} {c.get('text', '')}"


def _fetch_yt_stats(vids: list[str]) -> tuple[dict, str]:
    """Best-effort YouTube statistics. Returns ({vid: stats}, error_note)."""
    try:
        from ..yt import auth
        yt = auth.client()
    except Exception as e:
        return {}, f"YouTube stats unavailable: {type(e).__name__} (run setup-auth)"
    out: dict[str, dict] = {}
    err = ""
    try:
        req = yt.videos().list(
            part="statistics",
            id=",".join(vids),
            maxResults=50,
        )
        resp = req.execute()
        for v in resp.get("items", []):
            st = v.get("statistics", {})
            out[v["id"]] = {
                "views": int(st.get("viewCount", 0)),
                "likes": int(st.get("likeCount", 0)),
                "comments": int(st.get("commentCount", 0)),
                # watch-time isn't in `statistics`; keep 0 (views is enough
                # to rank; the learner treats a missing watch time as 0).
                "watch_time_s": 0,
            }
    except Exception as e:
        err = f"YouTube stats read failed: {e}"
    return out, err
