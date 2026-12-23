"""Instagram credential management, callable from the web panel.

Mirrors the Meta Graph flow the user runs in their browser:
  1. They create a Meta developer app, link their IG Professional
     account, and copy a token (short or long-lived).
  2. POST /api/ig/auth/token stores it at data/ig/token.json.
  3. We call /me to find linked Facebook Pages, and /<page>/instagram_business
     to map each page to its IG account - which is what the user picks in
     "which page should the reels go to".

Storing the token + the chosen page id here means publish_batch no longer
depends on env vars: it reads what the user saved through the UI.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import requests

from .. import config

_STATE_PATH = config.DATA / "ig" / "auth.json"


def _load() -> dict[str, Any]:
    if _STATE_PATH.exists():
        try:
            return json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"token": "", "pages": [], "selected_page_id": "",
            "ig_user_id": "", "updated_at": None}


def _save(state: dict[str, Any]) -> dict[str, Any]:
    _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def _public(state: dict[str, Any]) -> dict[str, Any]:
    """The shape the UI sees: token presence only, never the token itself."""
    return {
        "configured": bool(state.get("token")),
        "pages": state.get("pages", []),
        "selected_page_id": state.get("selected_page_id", ""),
        "ig_user_id": state.get("ig_user_id", ""),
        "updated_at": state.get("updated_at"),
    }


def status() -> dict[str, Any]:
    return _public(_load())


def token() -> str:
    """The raw access token saved through the panel ('' if none)."""
    return _load().get("token", "")


def save_token(raw_token: str) -> dict[str, Any]:
    """Validate a token the user pasted and link its pages/IG accounts.

    Accepts either a plain access token or a JSON blob copied out of Meta's
    token generator ({"accessToken": "...", ...}).
    """
    import re as _re
    t = raw_token.strip()
    if t.startswith("{"):
        try:
            blob = json.loads(t)
            t = blob.get("accessToken") or blob.get("access_token") or ""
        except json.JSONDecodeError:
            t = ""
    if not t:
        raise ValueError("No token found. Paste the token itself, or the whole JSON copy from Meta.")

    state = _load()
    state["token"] = t
    state["pages"] = _discover_pages(t)

    # Pick the first page's IG account unless one was already chosen.
    if not state.get("selected_page_id"):
        state["selected_page_id"] = state["pages"][0]["page_id"] if state["pages"] else ""
        state["ig_user_id"] = _discover_ig_user_id(t, state["selected_page_id"])
    elif state.get("ig_user_id"):
        # Keep the existing IG account if the selected page still offers it.
        for p in state["pages"]:
            if p["page_id"] == state["selected_page_id"] and p.get("ig_user_id"):
                state["ig_user_id"] = p["ig_user_id"]
                break
    state["updated_at"] = time.time()
    return _save(state)


def select_page(page_id: str) -> dict[str, Any]:
    state = _load()
    t = state.get("token")
    if not t:
        raise ValueError("No Instagram token saved yet.")
    match = next((p for p in state.get("pages", []) if p["page_id"] == page_id), None)
    if not match:
        raise ValueError(f"Page {page_id} is not linked to the saved token.")
    state["selected_page_id"] = page_id
    state["ig_user_id"] = match.get("ig_user_id") or _discover_ig_user_id(t, page_id)
    if not state["ig_user_id"]:
        raise ValueError(
            "That Facebook page has no linked Instagram Professional account. "
            "Link one in Meta Business Manager, then re-save the token here.")
    state["updated_at"] = time.time()
    return _save(state)


def clear() -> dict[str, Any]:
    return _save({**_load(), "token": "", "pages": [], "selected_page_id": "",
                  "ig_user_id": "", "updated_at": time.time()})


# --- Meta discovery helpers ------------------------------------------------


def _discover_pages(token: str) -> list[dict[str, Any]]:
    """Every Facebook page the token can see + its linked IG account."""
    resp = requests.get(
        f"{config.IG_API_BASE}/me",
        params={"access_token": token,
                "fields": "id,name,instagram_business_account{id,name,username,follower_count}"},
        timeout=60,
    )
    if resp.status_code >= 400:
        raise _meta_error(resp, "check the token (it may be expired or lack pages_show_list)")
    pages = []
    for row in resp.json().get("data", []):
        ig = row.get("instagram_business_account")
        pages.append({
            "page_id": row["id"],
            "page_name": row.get("name", f"page {row['id']}"),
            "ig_user_id": ig["id"] if ig else "",
            "ig_username": ig.get("username") if ig else None,
            "ig_followers": ig.get("follower_count") if ig else None,
        })
    return pages


def _discover_ig_user_id(token: str, page_id: str) -> str:
    resp = requests.get(
        f"{config.IG_API_BASE}/{page_id}/instagram_business_account",
        params={"access_token": token, "fields": "id,username"},
        timeout=60,
    )
    if resp.status_code >= 400 or not resp.json().get("id"):
        return ""
    return resp.json()["id"]


def _meta_error(resp: requests.Response, hint: str) -> RuntimeError:
    try:
        msg = resp.json().get("error", {}).get("message", resp.text[:200])
    except Exception:
        msg = resp.text[:200]
    return RuntimeError(f"Meta rejected the request ({resp.status_code}): {msg} - {hint}")


def resolve_page(token: str | None, page_id: str | None) -> str:
    """Pick the IG user id to publish with.

    Priority: the user's saved choice > env IG_PAGE_ID (auto-discover) >
    discover from the first visible page.
    """
    if not token or not page_id:
        return ""
    state = _load()
    if state.get("selected_page_id"):
        return state.get("ig_user_id", "")
    for p in state.get("pages", []):
        if p["page_id"] == page_id and p.get("ig_user_id"):
            return p["ig_user_id"]
    return _discover_ig_user_id(token, page_id)
