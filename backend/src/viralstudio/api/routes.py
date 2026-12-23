"""FastAPI routes.

Public:  GET /api/health
Auth:    POST /api/auth/login | /api/auth/logout
Protected:
  POST /api/run               {"url": "...", "limit": 20}  -> {"job_id"}
  GET  /api/jobs             -> list of job summaries
  GET  /api/jobs/{id}       -> full job state (stage, progress lines, result)
  GET  /api/clips?date=     -> the pending queue for a date
  GET  /api/clips/{id}/file  -> stream out/<id>.mp4
  GET  /api/clips/{id}/thumb -> stream out/<id>.webp
  POST /api/publish          {"date": "today", "dry_run": true}

Security notes:
  * Clip ids are validated against `^[a-z0-9_-]+$` BEFORE path join, and the
    resolved path must stay under out/ - no traversal.
  * Every protected route depends on require_auth (signed httpOnly cookie).
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import config
from ..jobs import queue as jobs
from ..pipeline import queue as batchq
from ..pipeline.download import _validate_url
from .auth import require_auth, login, logout, auto_token, SESSION_COOKIE, SESSION_TTL_S
from .limiter import limiter

router = APIRouter()

_CLIP_ID = re.compile(r"^[a-z0-9_-]{1,32}$")


class RunReq(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    limit: int | None = Field(None, ge=1, le=40)


class PublishReq(BaseModel):
    date: str = "today"
    dry_run: bool = True   # safe default


# ------------------------------------------------------------------ public

@router.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": "0.1.0"}


# ------------------------------------------------------------------ auth

@limiter.limit("5/minute")
@router.post("/api/auth/login")
def do_login(request: Request, body: dict, resp: Response) -> dict:
    pw = (body or {}).get("password", "")
    token = login(pw, resp)
    # The token in the body lets cross-origin UIs (the deployed Vercel
    # panel) authenticate via `Authorization: Bearer` - the SameSite=Lax
    # cookie cannot ride cross-site fetches.
    return {"ok": True, "token": token}


@router.get("/api/auth/auto-token", response_class=Response)
def do_auto_token(resp: Response) -> Response:
    """Passwordless session for the loopback-only panel.

    The panel fetches this on load so the dashboard opens directly - no
    password screen. Safe because the server binds to 127.0.0.1 only; the
    CSRF guard still rejects state-changing POSTs from foreign origins.
    """
    token = auto_token()
    resp = Response(
        content=json.dumps({"ok": True, "token": token}),
        media_type="application/json",
    )
    resp.set_cookie(
        SESSION_COOKIE, token,
        max_age=SESSION_TTL_S, httponly=True, samesite="lax",
        secure=False, path="/",
    )
    return resp


@router.post("/api/auth/logout")
def do_logout(resp: Response) -> dict:
    logout(resp)
    return {"ok": True}


# ------------------------------------------------------------------ jobs

@limiter.limit("5/hour")
@router.post("/api/run", dependencies=[Depends(require_auth)])
def start_run(request: Request, body: RunReq) -> dict:
    try:
        _validate_url(body.url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    job = jobs.submit(body.url, clip_limit=body.limit)
    return {"job_id": job.id, "status": "queued"}


class RunMultiReq(BaseModel):
    items: list[RunReq] = Field(..., min_length=1, max_length=20)


@limiter.limit("5/hour")
@router.post("/api/run-multi", dependencies=[Depends(require_auth)])
def start_run_multi(request: Request, body: RunMultiReq) -> dict:
    """Feature 5: queue several videos at once. A URL already running or
    already batched today is skipped, not re-run."""
    for it in body.items:
        try:
            _validate_url(it.url)
        except ValueError as e:
            raise HTTPException(400, f"{it.url}: {e}")
    res = jobs.submit_multi([{"url": i.url, "limit": i.limit}
                              for i in body.items])
    return res


@router.get("/api/jobs", dependencies=[Depends(require_auth)])
def list_jobs() -> list:
    # Newest first; keep only the last 50 to avoid unbounded growth.
    import json
    out = []
    d = config.DATA / "jobs"
    if d.exists():
        for f in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime,
                       reverse=True)[:50]:
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


@router.get("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
def get_job(job_id: str) -> dict:
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(404, "Unknown job")
    return j


# ------------------------------------------------------------------ clips

@router.get("/api/clips", dependencies=[Depends(require_auth)])
def list_clips(day: str = Query("today"),
               batch: str | None = Query(None)) -> dict:
    """One batch: named by id, or the first registered for the day."""
    b = batchq.read_pending(day if day != "today" else None, batch)
    return {"date": b.get("date") if b else None, "batch": b}


@router.get("/api/batches", dependencies=[Depends(require_auth)])
def list_batches(day: str = Query("today")) -> dict:
    """All batches for a day (multi-video) with clip counts + states."""
    day_iso = day if day != "today" else date.today().isoformat()
    batches = batchq.batches_for_day(day_iso)
    summary = []
    for b in batches:
        statuses: dict[str, int] = {}
        for c in b.get("clips", []):
            st = c.get("status", "pending")
            statuses[st] = statuses.get(st, 0) + 1
        summary.append({
            "batch_id": b.get("batch_id"),
            "date": b.get("date"),
            "source_url": b.get("source_url"),
            "source_title": b.get("source_title"),
            "publish_time": b.get("publish_time"),
            "clips": len(b.get("clips", [])),
            "statuses": statuses,
            "updated": b.get("updated_at"),
        })
    return {"day": day_iso, "batches": summary}


class RangeReq(BaseModel):
    start: float = Field(..., ge=0)
    end: float = Field(..., ge=0)
    label: str = ""


class VideoStateReq(BaseModel):
    video_id: str
    pins: list[RangeReq] = []
    skips: list[RangeReq] = []


@router.get("/api/heat/{video_id}", dependencies=[Depends(require_auth)])
def get_heat(video_id: str) -> dict:
    """This video's heat curve + stored pins/skips (Feature 1: timeline strip)."""
    from ..pipeline import video_state
    st = video_state.load(video_id)
    return st


@router.post("/api/video/{video_id}/pins", dependencies=[Depends(require_auth)])
def set_pins(video_id: str, body: VideoStateReq) -> dict:
    """Replace a video's pins/skips. Applied on its next pipeline run.
    Ranges are clamped to the 20-45 s clip window at apply time."""
    from ..pipeline import video_state
    st = video_state.load(video_id)
    st["pins"] = [{"start": p.start, "end": p.end, "label": p.label}
                  for p in body.pins]
    st["skips"] = [{"start": s.start, "end": s.end, "label": s.label}
                   for s in body.skips]
    video_state.save(st)
    return {"video_id": video_id,
            "pins": len(st["pins"]), "skips": len(st["skips"])}


def _resolve_clip(clip_id: str, suffix: str,
                  batch_id: str | None = None) -> Path:
    """Clip media, namespaced by batch. Falls back to the legacy flat
    out/ layout for batches rendered before the namespace existed."""
    if not _CLIP_ID.match(clip_id):
        raise HTTPException(400, "Bad clip id")
    out_root = config.OUT_DIR.resolve()
    candidates = []
    if batch_id:
        if not _CLIP_ID.match(batch_id):
            raise HTTPException(400, "Bad batch id")
        candidates.append(config.OUT_DIR / batch_id / f"{clip_id}{suffix}")
    candidates.append(config.OUT_DIR / f"{clip_id}{suffix}")  # legacy
    for base in candidates:
        try:
            base = base.resolve()
            base.relative_to(out_root)
        except ValueError:
            continue
        if base.exists():
            return base
    if candidates[0].exists():
        return candidates[0]
    return candidates[0]


@router.get("/api/clips/{clip_id}/file", dependencies=[Depends(require_auth)])
def clip_file(clip_id: str,
              batch: str | None = Query(None)) -> FileResponse:
    p = _resolve_clip(clip_id, ".mp4", batch)
    if not p.exists():
        raise HTTPException(404, "Clip not rendered yet")
    return FileResponse(p, media_type="video/mp4",
                        filename=p.name,
                        headers={"Content-Disposition": f'inline; filename="{p.name}"'})


@router.get("/api/clips/{clip_id}/thumb", dependencies=[Depends(require_auth)])
def clip_thumb(clip_id: str,
               batch: str | None = Query(None)) -> FileResponse:
    p = _resolve_clip(clip_id, ".webp", batch)
    if not p.exists():
        raise HTTPException(404, "Thumb not ready")
    return FileResponse(p, media_type="image/webp")


# ------------------------------------------------------------------ publish

@limiter.limit("5/hour")
@router.post("/api/publish", dependencies=[Depends(require_auth)])
def do_publish(request: Request, body: PublishReq) -> dict:
    from ..yt import publish
    day = body.date if body.date != "today" else None
    try:
        return publish.publish_now(day, dry_run=body.dry_run)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))


class IgPublishReq(BaseModel):
    date: str = "today"
    dry_run: bool = True
    base_url: str = "http://127.0.0.1:8000"   # where Meta can fetch the clip MP4s
    caption_template: str | None = None        # Settings-page pattern; None = use the saved default


@router.get("/api/ig/auth", dependencies=[Depends(require_auth)])
def ig_auth_status() -> dict:
    from ..ig import auth
    return auth.status()


class IgTokenReq(BaseModel):
    token: str


@router.post("/api/ig/auth/token", dependencies=[Depends(require_auth)])
def ig_auth_save_token(body: IgTokenReq) -> dict:
    from ..ig import auth
    try:
        state = auth.save_token(body.token)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(409, f"Could not link Instagram: {e}")
    return state


@router.get("/api/ig/auth/signin")
def ig_signin_url() -> dict:
    """Meta's "sign in with your account" URL for the panel's button.

    Public on purpose: the browser needs it to open the Meta login page.
    Returns 409 when the app isn't configured yet (IG_CLIENT_ID missing).
    """
    from ..ig import oauth
    url = oauth.oauth_url()
    if not url:
        raise HTTPException(
            409, "Meta sign-in needs IG_CLIENT_ID + IG_CLIENT_SECRET in .env "
                 "and the callback URL registered in your Meta app. "
                 "Until then, paste the token directly instead.")
    return {"url": url, "configured": True}


@router.get("/api/ig/auth/callback", include_in_schema=False)
def ig_oauth_callback(request: Request,
                     code: str = Query(""), error: str = Query("")) -> Response:
    """Meta redirects back here after you approve. Stores the token, then
    sends the browser to the panel with the result."""
    from ..ig import oauth
    html = ""
    try:
        if error:
            html = "<p>Meta login was cancelled or failed: " + error + "</p>"
        else:
            state = oauth.handle_callback(code)
            ig = next((p for p in state.get("pages", [])
                       if p.get("ig_user_id")), {})
            who = ig.get("ig_username") or state.get("selected_page_id") or "your account"
            html = (f"<h2>Connected - @</h2>"
                    f"<p>Instagram is linked ({who}). You can close this tab "
                    f"and upload your reels.</p>")
        status = 200
    except Exception as e:
        html = f"<p>Could not connect Instagram: {e}</p>"
        status = 500
    page = (
        "<!doctype html><html><head><title>Instagram connected</title>"
        "<style>body{font-family:sans-serif;max-width:480px;margin:60px auto;"
        "color:#EDF0F5;background:#0C0E13;padding:24px}"
        "a{color:#35D5E8}</style></head>"
        f"<body>{html}<p><a href='/'>&larr; Back to your dashboard</a></p>"
        "</body></html>")
    return Response(content=page, media_type="text/html", status_code=status)


class IgPageReq(BaseModel):
    page_id: str


@router.post("/api/ig/auth/page", dependencies=[Depends(require_auth)])
def ig_auth_select_page(body: IgPageReq) -> dict:
    from ..ig import auth
    try:
        return auth.select_page(body.page_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/ig/auth/clear", dependencies=[Depends(require_auth)])
def ig_auth_clear() -> dict:
    from ..ig import auth
    return auth.clear()


class IgClipPublishReq(BaseModel):
    base_url: str = "http://127.0.0.1:8000"
    caption_template: str | None = None


@router.post("/api/ig/publish/clip", dependencies=[Depends(require_auth)])
def ig_publish_clip(batch_id: str, clip_id: str, body: IgClipPublishReq) -> dict:
    """Publish ONE reel (the live one-by-one progress in the panel uses this).

    Meta's two-step publish is per-clip and takes ~30-90s each (upload,
    processing, publish). Doing them one at a time keeps the panel showing
    reel 1 done, reel 2 uploading, ... instead of a 20-minute black box.
    """
    from ..ig import auth as igauth
    from ..ig import publish as ig
    from ..pipeline import queue as batchq
    from ..settings import get_all
    b = batchq.read_batch(batch_id)
    if not b:
        raise HTTPException(404, f"No batch {batch_id}")
    clip = next((c for c in b.get("clips", []) if c.get("id") == clip_id), None)
    if clip is None:
        raise HTTPException(404, f"Clip {clip_id} not in batch")
    idx = b["clips"].index(clip)

    st = igauth.status()
    if not st["configured"]:
        raise HTTPException(409, "Instagram not connected - sign in first.")
    token = igauth.token()
    ig_user_id = st.get("ig_user_id")
    if not ig_user_id:
        ig_user_id = config.IG_PAGE_ID or ig.find_ig_user_id(token)

    template = body.caption_template if body.caption_template is not None \
        else get_all().get("ig", {}).get("caption_template", "") or None
    caption = ig._render_caption(clip, template)
    result = ig.publish_one(b, clip, idx, body.base_url, token, ig_user_id,
                            caption, dry_run=False)
    return {"clip_id": clip_id, "index": idx, **result}


@limiter.limit("5/hour")
@router.post("/api/publish/instagram", dependencies=[Depends(require_auth)])
def do_publish_ig(request: Request, body: IgPublishReq) -> dict:
    """Publish the day's batch as Instagram Reels (Meta Graph API).

    Real (non-dry) publish needs credentials saved in the Instagram panel
    (or IG_ENABLED=1 + IG_TOKEN in .env as a fallback); until then, the dry
    run shows what would happen and the ig_bundle.zip remains the manual
    path. An optional caption_template reshapes every reel's caption.
    """
    from ..ig import publish as ig
    from ..pipeline import queue as batchq
    from ..settings import get_all
    day = body.date if body.date != "today" else None
    batch = batchq.read_pending(day)
    if not batch:
        raise HTTPException(404, f"No pending batch for {day or 'today'}")
    template = body.caption_template if body.caption_template is not None \
        else get_all().get("ig", {}).get("caption_template", "") or None
    try:
        results = ig.publish_batch(batch, body.base_url, dry_run=body.dry_run,
                                   caption_template=template)
    except ig.InstagramNotConfigured as e:
        raise HTTPException(409, str(e))
    return {
        "date": batch.get("date", day or "today"),
        "dry_run": body.dry_run,
        "template": template,
        "results": results,
    }


# ------------------------------------------------------------------ studio ops

def _get_batch_or_404(batch_id: str) -> dict:
    b = batchq.read_batch(batch_id)
    if not b:
        raise HTTPException(404, f"No batch {batch_id}")
    return b


# --- Feature 2: reroll + edit ---

@router.post("/api/batches/{batch_id}/clips/{clip_id}/reroll",
             dependencies=[Depends(require_auth)])
def reroll_clip(batch_id: str, clip_id: str, style: str = Query("default")) -> dict:
    from ..studio import clip_ops
    b = _get_batch_or_404(batch_id)
    if not _CLIP_ID.match(clip_id):
        raise HTTPException(400, "Bad clip id")
    try:
        out = clip_ops.reroll(b, clip_id, style)
    except KeyError:
        raise HTTPException(404, f"Clip {clip_id} not in batch")
    return out


class ClipEditReq(BaseModel):
    title: str | None = None
    description: str | None = None
    hashtags: list[str] | None = None
    start: float | None = None
    end: float | None = None


@router.patch("/api/batches/{batch_id}/clips/{clip_id}",
              dependencies=[Depends(require_auth)])
def edit_clip_endpoint(batch_id: str, clip_id: str, body: ClipEditReq) -> dict:
    from ..studio import clip_ops
    b = _get_batch_or_404(batch_id)
    if not _CLIP_ID.match(clip_id):
        raise HTTPException(400, "Bad clip id")
    try:
        clip = clip_ops.edit_clip(
            b, clip_id, title=body.title, description=body.description,
            hashtags=body.hashtags, start=body.start, end=body.end)
    except KeyError:
        raise HTTPException(404, f"Clip {clip_id} not in batch")
    return {"clip": clip}


# --- Feature 3: post calendar ---

class ScheduleReq(BaseModel):
    schedule: dict[str, str]   # clip_id -> ISO local time "2026-11-14T09:00"


@router.post("/api/batches/{batch_id}/schedule",
             dependencies=[Depends(require_auth)])
def set_schedule(batch_id: str, body: ScheduleReq) -> dict:
    b = _get_batch_or_404(batch_id)
    n = 0
    for i, clip in enumerate(b.get("clips", [])):
        at = body.schedule.get(clip.get("id"))
        if at:
            b["clips"][i]["post_at"] = at
            n += 1
    if b.get("publish_pattern") != "B":
        b["publish_pattern"] = "B"   # per-clip timing needs the staged-flip path
    batchq._save(b)
    return {"batch_id": batch_id, "scheduled": n}


# --- Feature 4: performance read-back ---

@router.get("/api/batches/{batch_id}/performance",
            dependencies=[Depends(require_auth)])
def batch_performance(batch_id: str, refresh: int = Query(1)) -> dict:
    from ..studio import performance
    b = _get_batch_or_404(batch_id)
    return performance.collect(b, refresh=bool(refresh))


# --- Feature 6: trends ticker ---

@router.get("/api/trends", dependencies=[Depends(require_auth)])
def get_trends(geo: str = Query("US"),
               apply: str | None = Query(None)) -> dict:
    """List today's top trends; with `apply=<title>` pin that one so it
    leads every future hashtag mix (one-click apply)."""
    from ..pipeline import hashtags
    raw = hashtags.fetch_trending_tags(geo, limit=8)
    trends = [{"id": s, "title": s, "related": []} for s in raw]
    pinned = hashtags.pinned_trends()
    out: dict = {"geo": geo, "trends": trends, "pinned": pinned}
    if apply:
        out["pinned"] = hashtags.pin_trend(apply, geo)
        out["applied"] = hashtags._slug_tag(apply)
    return out


# ==================================================================
# Phase 1 — settings, templates, style presets
# ==================================================================

@router.get("/api/settings", dependencies=[Depends(require_auth)])
def get_settings() -> dict:
    from ..settings import get_all
    return get_all()


@router.patch("/api/settings", dependencies=[Depends(require_auth)])
def patch_settings(body: dict) -> dict:
    from ..settings import patch
    return patch(body)


# --- templates ---

@router.get("/api/templates", dependencies=[Depends(require_auth)])
def list_templates() -> dict:
    from ..settings import list_templates
    return {"templates": list_templates()}


@router.post("/api/templates", dependencies=[Depends(require_auth)])
def create_template(body: dict) -> dict:
    from ..settings import add_template
    name = body.get("name", "").strip()
    pattern = body.get("pattern", "").strip()
    if not name or not pattern:
        raise HTTPException(400, "name and pattern are required")
    tpl = add_template(name, pattern)
    return tpl


@router.delete("/api/templates/{tpl_id}", dependencies=[Depends(require_auth)])
def delete_template(tpl_id: str) -> dict:
    from ..settings import delete_template
    ok = delete_template(tpl_id)
    if not ok:
        raise HTTPException(404, "Template not found")
    return {"deleted": True}


# --- style presets ---

@router.get("/api/style-presets", dependencies=[Depends(require_auth)])
def list_style_presets() -> dict:
    from ..settings import list_style_presets
    return {"presets": list_style_presets()}


@router.post("/api/style-presets", dependencies=[Depends(require_auth)])
def create_style_preset(body: dict) -> dict:
    from ..settings import add_style_preset
    name = body.get("name", "").strip()
    weights = body.get("weights", {})
    if not name or not isinstance(weights, dict):
        raise HTTPException(400, "name and weights are required")
    preset = add_style_preset(name, weights)
    return preset


@router.delete("/api/style-presets/{pid}", dependencies=[Depends(require_auth)])
def delete_style_preset(pid: str) -> dict:
    from ..settings import delete_style_preset
    ok = delete_style_preset(pid)
    if not ok:
        raise HTTPException(404, "Preset not found")
    return {"deleted": True}


# ==================================================================
# Phase 1 — batch bulk operations
# ==================================================================

class BulkDeleteReq(BaseModel):
    clip_ids: list[str] = Field(..., min_length=1)


class BulkRerollReq(BaseModel):
    clip_ids: list[str] = Field(..., min_length=1, max_length=20)
    style: str = "default"


@router.post("/api/batches/{batch_id}/clips/bulk-delete",
             dependencies=[Depends(require_auth)])
def bulk_delete(batch_id: str, body: BulkDeleteReq):
    from ..studio import clip_ops
    from ..pipeline import queue as batchq
    from ..undo import push
    b = _get_batch_or_404(batch_id)
    deleted: list[dict] = []
    for clip in b.get("clips", []):
        if clip.get("id") in set(body.clip_ids):
            deleted.append(dict(clip))
            clip["deleted_at"] = __import__("datetime").datetime.utcnow().isoformat() + "Z"
    batchq._save(b)
    push(f"Deleted {len(deleted)} clip(s)", "bulk_delete",
         {"batch_id": batch_id, "clips": deleted})
    return {"deleted": len(deleted)}


@router.post("/api/batches/{batch_id}/clips/bulk-reroll",
             dependencies=[Depends(require_auth)])
def bulk_reroll(batch_id: str, body: BulkRerollReq):
    from ..studio import clip_ops
    from ..pipeline import queue as batchq
    from ..undo import push
    b = _get_batch_or_404(batch_id)
    results: list[dict] = []
    for cid in body.clip_ids:
        for clip in b.get("clips", []):
            if clip.get("id") == cid and not clip.get("deleted_at"):
                old = {k: clip.get(k) for k in ("title", "description", "hashtags")}
                try:
                    out = clip_ops.reroll(b, cid, body.style)
                    results.append({"id": cid, "ok": True, "result": out})
                    push(f"Rerolled clip {cid}", "reroll",
                         {"batch_id": batch_id, "clip_id": cid, "old": old, "new": out})
                except Exception as exc:
                    results.append({"id": cid, "ok": False, "error": str(exc)})
                break
    batchq._save(b)
    return {"results": results}


# ==================================================================
# Save reels to device: zip a batch's media + captions + metadata
# ==================================================================

@router.get("/api/batches/{batch_id}/export", dependencies=[Depends(require_auth)])
def export_batch_zip(batch_id: str) -> FileResponse:
    """Zip one batch's reels for saving to a local folder.

    Includes per-clip MP4 + thumbnail + SRT captions, the IG caption
    texts, and a manifest.json with every clip's title/description/
    hashtags/schedule. Works for both namespaced batches
    (out/<bid>/) and legacy flat batches (out/).
    """
    import zipfile
    b = _get_batch_or_404(batch_id)
    bid = b.get("batch_id", "batch")
    media_dir = b.get("media_dir")
    mdir = Path(media_dir) if media_dir else None

    def clip_media(clip: dict, suffix: str) -> Path | None:
        # 1. absolute path recorded at render time (newest batches)
        rec = clip.get("file" if suffix == ".mp4" else "thumb")
        if rec:
            p = Path(rec)
            if p.exists():
                return p
        # 2. namespaced batch dir
        if mdir and mdir.exists():
            cand = mdir / f"{clip.get('id')}{suffix}"
            if cand.exists():
                return cand
        # 3. legacy flat out/
        cand = config.OUT_DIR / f"{clip.get('id')}{suffix}"
        return cand if cand.exists() else None

    def clip_srt(clip: dict) -> Path | None:
        for root in ([mdir] if mdir and mdir.exists() else []) + [config.OUT_DIR]:
            cand = root / "subs" / f"{clip.get('id')}.srt"
            if cand.exists():
                return cand
        return None

    export_dir = config.OUT_DIR / "exported"
    export_dir.mkdir(parents=True, exist_ok=True)
    zpath = export_dir / f"reels_{bid}.zip"

    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for clip in b.get("clips", []):
            cid = clip.get("id", "clip")
            for ext in (".mp4", ".webp"):
                p = clip_media(clip, ext)
                if p:
                    z.write(p, f"{cid}{ext}")
            srt = clip_srt(clip)
            if srt:
                z.write(srt, f"{cid}.srt")
            # IG caption text (title + description + hashtags)
            tags = " ".join(f"#{t.lstrip('#')}" for t in (clip.get("hashtags") or []))
            cap = "\n\n".join(filter(None, [
                clip.get("title") or clip.get("hook") or "",
                clip.get("description") or "",
                tags,
            ]))
            z.writestr(f"{cid}_caption.txt", cap.encode("utf-8"))
        manifest = {
            "batch_id": bid,
            "date": b.get("date"),
            "source_url": b.get("source_url"),
            "source_title": b.get("source_title"),
            "publish_time": b.get("publish_time"),
            "clips": [
                {
                    "id": c.get("id"),
                    "title": c.get("title"),
                    "description": c.get("description"),
                    "hashtags": c.get("hashtags"),
                    "start": c.get("start"),
                    "end": c.get("end"),
                    "score": c.get("score"),
                    "post_at": c.get("post_at"),
                    "files": [f"{c.get('id')}{ext}" for ext in (".mp4", ".webp", ".srt")],
                }
                for c in b.get("clips", [])
            ],
        }
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))

    return FileResponse(zpath, media_type="application/zip",
                        filename=zpath.name,
                        headers={"Content-Disposition": f'attachment; filename="{zpath.name}"'})


# ==================================================================
# Download page: pick a quality, grab the source video to the device
# ==================================================================

class DlQualityReq(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)


@router.get("/api/download/qualities", dependencies=[Depends(require_auth)])
def dl_qualities(url: str = Query(..., min_length=8, max_length=512)) -> dict:
    """Metadata-only: which qualities a video has (no download yet)."""
    from ..studio import downloader
    try:
        return downloader.list_qualities(url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(409, f"Could not read this video: {e}")


class DlStartReq(BaseModel):
    url: str = Field(..., min_length=8, max_length=512)
    tier: str = "best"


@router.post("/api/download/start", dependencies=[Depends(require_auth)])
def dl_start(body: DlStartReq) -> dict:
    from ..studio import downloader
    try:
        return downloader.start(body.url, body.tier)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/download/{job_id}", dependencies=[Depends(require_auth)])
def dl_status(job_id: str) -> dict:
    from ..studio import downloader
    j = downloader.get(job_id)
    if not j:
        raise HTTPException(404, "Unknown download job")
    return j


@router.get("/api/download/{job_id}/file", dependencies=[Depends(require_auth)])
def dl_file(job_id: str) -> FileResponse:
    from ..studio import downloader
    j = downloader.get(job_id)
    p = downloader.file(job_id)
    if not j or not p:
        raise HTTPException(404, "Download not finished yet")
    return FileResponse(p, media_type="video/mp4" if p.suffix == ".mp4"
                        else "audio/mp4",
                        filename=j.get("filename") or p.name,
                        headers={"Content-Disposition":
                                 f'attachment; filename="{j.get("filename") or p.name}"'})


# ==================================================================
# Phase 1 — clip order + copy caption
# ==================================================================

class OrderReq(BaseModel):
    order: int = Field(..., ge=0)


@router.patch("/api/batches/{batch_id}/clips/{clip_id}/order",
              dependencies=[Depends(require_auth)])
def set_clip_order(batch_id: str, clip_id: str, body: OrderReq):
    from ..pipeline import queue as batchq
    from ..undo import push
    b = _get_batch_or_404(batch_id)
    for i, clip in enumerate(b.get("clips", [])):
        if clip.get("id") == clip_id:
            push(f"Moved clip {clip_id}", "reorder",
                 {"batch_id": batch_id, "clip_id": clip_id, "old_order": clip.get("sort_order", i)})
            clip["sort_order"] = body.order
            batchq._save(b)
            return {"ok": True}
    raise HTTPException(404, "Clip not found")


@router.get("/api/batches/{batch_id}/clips/{clip_id}/copy-caption",
            dependencies=[Depends(require_auth)])
def copy_caption(batch_id: str, clip_id: str) -> dict:
    b = _get_batch_or_404(batch_id)
    for clip in b.get("clips", []):
        if clip.get("id") == clip_id:
            tags = " ".join(f"#{t}" for t in (clip.get("hashtags") or []))
            text = "\n\n".join(filter(None, [
                clip.get("title") or clip.get("hook") or "",
                clip.get("description") or "",
                tags,
            ]))
            return {"text": text}
    raise HTTPException(404, "Clip not found")


# ==================================================================
# Phase 1 — undo log
# ==================================================================

@router.post("/api/undo", dependencies=[Depends(require_auth)])
def undo_push(body: dict) -> dict:
    from ..undo import push
    push(body.get("action", ""), body.get("type", ""), body.get("payload", {}))
    return {"ok": True}


@router.post("/api/undo/last", dependencies=[Depends(require_auth)])
def undo_last() -> dict:
    from ..undo import pop
    entry = pop()
    if not entry:
        raise HTTPException(404, "Nothing to undo")
    return {"entry": entry}


# ==================================================================
# Phase 1 — job log
# ==================================================================

@router.get("/api/jobs/{job_id}/log", dependencies=[Depends(require_auth)])
def job_log(job_id: str) -> dict:
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(404, "Unknown job")
    return {"lines": j.get("progress", []), "done": j.get("status") not in ("queued", "running")}


