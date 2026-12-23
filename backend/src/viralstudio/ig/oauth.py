"""Meta "Sign in" flow for Instagram upload credentials.

The panel's "Sign in with Meta" button opens Meta's official authorize
page: you log in with your account, approve once, Meta redirects back to
the local backend with a code, and we exchange it for a long-lived token
and store it through the same discovery path as the manual paste flow.

Requires (one-time, in .env):
  IG_CLIENT_ID / IG_CLIENT_SECRET   from your developers.facebook.com app,
  and the callback URL registered as a valid redirect URI.
"""
from __future__ import annotations

import json
import time

import requests

from .. import config
from . import auth as igauth

_PENDING = config.DATA / "ig" / "pending_oauth.json"

# Scopes needed to discover pages and post Reels.
SCOPES = (
    "pages_show_list,instagram_basic,instagram_manage_comments,"
    "instagram_content_publish"
)


def _api(path: str) -> str:
    # The authorize endpoint lives at /oauth/authorize on the same host.
    return f"{config.IG_API_BASE.replace('/v23.0', '')}/v23.0/{path}"


def _creds() -> tuple[str, str]:
    """Meta app client id/secret.

    Panel-saved values (Settings page -> Meta app card, stored in
    data/settings.json) win; the .env values are the fallback.
    """
    cid, sec = config.IG_CLIENT_ID, config.IG_CLIENT_SECRET
    try:
        from ..settings import get_all
        m = get_all().get("meta_app", {})
        if m.get("client_id"):
            cid = m["client_id"]
        if m.get("client_secret"):
            sec = m["client_secret"]
    except Exception:
        pass
    return cid, sec


def oauth_url() -> str | None:
    """Meta's authorize URL, or None when no app id is configured."""
    cid, _sec = _creds()
    if not cid:
        return None
    from urllib.parse import quote
    url = (
        f"{_api('oauth/authorize')}"
        f"?client_id={cid}"
        f"&redirect_uri={quote(config.IG_OAUTH_REDIRECT, safe='')}"
        f"&scope={quote(SCOPES)}"
        f"&response_type=code&state=viralstudio"
    )
    _PENDING.parent.mkdir(parents=True, exist_ok=True)
    _PENDING.write_text(json.dumps({"requested_at": time.time()}))
    return url


def handle_callback(code: str) -> dict:
    """Exchange the redirect code for a stored, long-lived token."""
    cid, sec = _creds()
    if not cid or not sec:
        raise ValueError(
            "Meta sign-in needs your Meta app id + secret - add them on the "
            "Settings page (Meta app card).")
    resp = requests.get(
        f"{_api('oauth/access_token')}",
        params={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": cid,
            "client_secret": sec,
            "redirect_uri": config.IG_OAUTH_REDIRECT,
        },
        timeout=60,
    )
    tok = resp.json()
    user_token = tok.get("access_token")
    if not user_token:
        raise RuntimeError(f"Meta returned no token: {str(tok)[:200]}")

    # Upgrade to a long-lived user token so uploads keep working for
    # ~60 days without re-login.
    try:
        ll = requests.get(
            f"{_api('oauth/access_token')}",
            params={
                "grant_type": "fb_exchange_token",
                "fb_exchange_token": user_token,
                "client_id": cid,
                "client_secret": sec,
            },
            timeout=60,
        ).json()
        user_token = ll.get("access_token") or user_token
    except Exception:
        pass  # short-lived token still works for now

    # Same discovery + storage as the paste-token path.
    return igauth.save_token(user_token)
