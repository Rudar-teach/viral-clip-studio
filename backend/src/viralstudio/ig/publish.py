"""Instagram Reels publishing via the Meta Graph API.

Requires a professional (Business/Creator) Instagram account linked to a
Facebook Page, plus a long-lived access token with
`instagram_business_basic` + `pages_show_list` scopes. Personal accounts
have no posting API - this module raises a clear, actionable error instead.

Two-step Reels flow:
  1. POST /{ig-user-id}/media          -> media container id (uploads video)
  2. POST /{ig-user-id}/media_publish  -> published reel id, once the
     container finishes processing (status_code == FINISHED)

The token / ids are read from config (env: IG_TOKEN, IG_ENABLED,
IG_PAGE_ID). If IG_ENABLED is not "1" the module is a no-op and the
CLI reports the manual-bundle path instead.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests

from .. import config
from ..pipeline import queue

log = logging.getLogger("viralstudio.ig")

RETRYABLE = (429, 500, 502, 503, 504)


class InstagramNotConfigured(RuntimeError):
    pass


def enabled() -> bool:
    return config.IG_ENABLED


def _require_credentials() -> str:
    from . import auth
    # Panel-saved credentials first (data/ig/auth.json), env vars as fallback.
    st = auth.status()
    if st["configured"]:
        if not st.get("ig_user_id"):
            raise InstagramNotConfigured(
                "Instagram token saved but no page selected - "
                "open the Instagram panel and pick a page.")
        return auth.token()
    if not config.IG_ENABLED:
        raise InstagramNotConfigured(
            "Instagram auto-publish is off (IG_ENABLED=0).\n"
            "  1. Switch the account to Creator or Business in the IG app.\n"
            "  2. Create a Meta developer app, link the FB page, and get a\n"
            "     long-lived token with instagram_business_basic + pages_show_list.\n"
            "  3. Set IG_ENABLED=1 and IG_TOKEN=<token> in .env.\n"
            "Until then the pipeline writes a manual ig_bundle.zip instead.")
    if not config.IG_TOKEN:
        raise InstagramNotConfigured(
            "IG_ENABLED=1 but IG_TOKEN is empty - set it in .env.")
    return config.IG_TOKEN


def _graph(path: str, token: str, max_tries: int = 4, **kwargs) -> dict:
    url = f"{config.IG_API_BASE}/{path}"
    for attempt in range(1, max_tries + 1):
        resp = requests.post(url, params={"access_token": token, **_params(kwargs)},
                             **kwargs, timeout=300)
        if resp.status_code in RETRYABLE and attempt < max_tries:
            delay = min(30, 2 ** attempt)
            log.warning("Meta %s -> %s, retry %d in %ds",
                        path, resp.status_code, attempt, delay)
            time.sleep(delay)
            continue
        break
    if resp.status_code >= 400:
        try:
            msg = resp.json().get("error", {}).get("message", resp.text[:200])
        except Exception:
            msg = resp.text[:200]
        raise RuntimeError(f"HTTP {resp.status_code}: {msg}")
    data = resp.json()
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"Meta Graph error: {data['error'].get('message')}")
    return data


def _params(kwargs: dict) -> dict:
    return {k: v for k, v in kwargs.items() if v is not None}


def find_ig_user_id(token: str) -> str:
    """Discover the instagram user id linked to the token's Facebook page.

    /me?fields=instagram_business_account returns the connected IG account.
    """
    url = f"{config.IG_API_BASE}/me"
    resp = requests.get(url, params={"access_token": token,
                                     "fields": "instagram_business_account"},
                        timeout=60)
    resp.raise_for_status()
    data = resp.json()
    ig = data.get("instagram_business_account")
    if not ig:
        raise RuntimeError(
            "Token is valid but no Instagram Business account is linked to the "
            "Facebook page. In Meta Business Manager connect the IG account to "
            "the page first.")
    return ig["id"]


def upload_container(ig_user_id: str, token: str, video: str, caption: str) -> str:
    """Step 1: create a Reels media container. Returns the container id."""
    resp = _graph(
        f"{ig_user_id}/media",
        token,
        data={
            "media_type": "REELS",
            "video_url": _public_video_url(video),
            "caption": caption[:2200],
        },
    )
    container_id = resp.get("id")
    if not container_id:
        raise RuntimeError(f"Meta did not return a container id: {resp}")
    log.info("IG container %s created for %s", container_id, video)
    return container_id


def _public_video_url(video: str) -> str:
    """Meta fetches the video by URL. For a local file we must serve it
    (e.g. via the FastAPI clip-file route) - the caller passes that URL.
    If a plain path is given, we fail loudly rather than uploading nothing.
    """
    p = Path(video)
    if p.exists() or "http" not in video:
        raise ValueError(
            f"Meta needs a public https URL, got local path '{video}'.\n"
            "Serve the clip (FastAPI /api/clips/<id>/file with a reachable host) "
            "and pass that URL, or use a hosting bucket.")
    return video


def wait_for_processing(ig_user_id: str, token: str, container_id: str,
                        poll_s: int = 8, timeout_s: int = 120) -> str:
    """Poll the container until status_code == FINISHED. Returns the code."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        url = f"{config.IG_API_BASE}/{ig_user_id}/{container_id}"
        resp = requests.get(url, params={"access_token": token,
                                          "fields": "status_code,status"},
                            timeout=30)
        resp.raise_for_status()
        st = resp.json()
        code = st.get("status_code")
        if code == "FINISHED":
            return code
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {container_id} -> {code}")
        time.sleep(poll_s)
    raise TimeoutError(f"container {container_id} not FINISHED within {timeout_s}s")


def publish_reel(ig_user_id: str, token: str, video: str, caption: str,
                 container_id: str | None = None) -> dict:
    """Full two-step publish. Returns {container_id, reel_id, status}."""
    token = _require_credentials() if not token else token
    if container_id is None:
        container_id = upload_container(ig_user_id, token, video, caption)
    code = wait_for_processing(ig_user_id, token, container_id)
    out = _graph(f"{ig_user_id}/media_publish", token, data={"creation_id": container_id})
    reel_id = out.get("id")
    log.info("IG reel %s published (container %s)", reel_id, container_id)
    return {"container_id": container_id, "reel_id": reel_id, "status": code}


def resolve_ig_user_id(token: str | None = None) -> str:
    """CLI helper: print the IG user id for the configured token (or one passed)."""
    tok = token or _require_credentials()
    return find_ig_user_id(tok)


def _render_caption(clip: dict, template: str | None) -> str:
    """Caption for the reel: the saved template applied to this clip, or the
    plain description + hashtags when no template is set.

    Template placeholders match the Settings page: {hook}, {takeaway},
    {hashtags} - the same fill rules the clip editor uses. When the template
    has a {hashtags} slot the tags go there; otherwise they are appended.
    """
    tags = " ".join(f"#{h.lstrip('#')}" for h in clip.get("hashtags", []))
    caption = clip.get("description", "")
    if not template:
        return f"{caption}\n{tags}".strip()
    import re
    hook = clip.get("title") or clip.get("hook") or ""
    takeaway = re.split(r"[.\n]", caption or "", maxsplit=1)[0]
    t = (template
         .replace("{hook}", hook)
         .replace("{takeaway}", takeaway)
         .replace("{hashtags}", tags))
    if t.strip() == template.strip():
        # Nothing filled - fall back to the plain caption.
        return f"{caption}\n{tags}".strip()
    if tags and "{hashtags}" not in template:
        t = f"{t}\n{tags}".strip()
    return t


def publish_batch(batch: dict, base_url: str, dry_run: bool = False,
                  caption_template: str | None = None) -> list[dict]:
    """Publish every clip's reel. `video` paths are rewritten to base_url.

    batch rows need `id`, `file` (out/c00.mp4), `description`, `hashtags`.
    `caption_template` (a Settings-page pattern with {hook}/{takeaway}/
    {hashtags}) reshapes every reel's caption before upload. Dry-run needs
    no credentials at all.
    """
    token, ig_user_id = None, None
    if not dry_run:
        token = _require_credentials()
        st = None
        try:
            from . import auth as _auth
            st = _auth.status()
        except Exception:
            pass
        if st and st.get("ig_user_id"):
            ig_user_id = st["ig_user_id"]
        else:
            ig_user_id = config.IG_PAGE_ID or find_ig_user_id(token)
    results = []
    for i, clip in enumerate(batch.get("clips", [])):
        full = _render_caption(clip, caption_template)
        results.append(publish_one(batch, clip, i, base_url, token,
                                   ig_user_id, full, dry_run))
    return results


def publish_one(batch: dict, clip: dict, index: int, base_url: str,
                token: str | None, ig_user_id: str | None,
                caption: str, dry_run: bool) -> dict:
    """One reel's Meta two-step publish. Shared by the batch loop and the
    per-clip endpoint the panel's live progress uses."""
    bid = batch.get("batch_id")
    suffix = f"?batch={bid}" if bid else ""
    video_url = f"{base_url}/api/clips/{clip['id']}/file{suffix}"
    if dry_run:
        log.info("[dry-run] IG would publish %s (%s)", clip.get("title"), video_url)
        return {"index": index, "status": "dry-run"}
    try:
        r = publish_reel(ig_user_id, token, video_url, caption)
        return {"index": index, **r, "status": "public"}
    except Exception as e:
        log.error("IG clip %d failed: %s", index, e)
        return {"index": index, "status": f"error: {e}"}
