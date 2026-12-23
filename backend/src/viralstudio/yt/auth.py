"""YouTube Data API v3 auth — desktop (installed-app) OAuth.

Two paths:

  * `setup_auth()`           - one-time interactive browser flow. You run it in
                               a terminal, click the link, grant access, and a
                               `token.json` with a refresh_token is written.
  * `load_credentials()`    - headless. Loads token.json and auto-refreshes the
                               access token from the refresh token. This is what
                               the 5 PM Task Scheduler run uses - no browser, no
                               prompt, no GUI.

Scopes: `youtube.upload` (insert/update/thumbnails for your own videos).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Where the files live. Override with env if you keep them elsewhere.
_DATA = Path(os.environ.get("VIRALSTUDIO_DATA", Path(__file__).resolve().parents[2] / "data"))
SECRET_PATH = Path(os.environ.get(
    "YOUTUBE_CLIENT_SECRET", _DATA / "youtube" / "client_secret.json"))
TOKEN_PATH = Path(os.environ.get(
    "YOUTUBE_TOKEN", _DATA / "youtube" / "token.json"))

SCOPE = "https://www.googleapis.com/auth/youtube.upload"


def _creds_from_file(path: Path, scopes: str | list[str]) -> Credentials | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if "token" in raw:
        # We saved a full google auth token response (access+refresh+expiry).
        return Credentials.from_authorized_user_info(raw, scopes)
    if "refresh_token" in raw or "client_id" in raw:
        # Bare refresh_token we captured ourselves.
        return Credentials(
            token=None, refresh_token=raw.get("refresh_token"),
            token_uri=raw.get("token_uri",
                              "https://oauth2.googleapis.com/token"),
            client_id=raw.get("client_id"), client_secret=raw.get("client_secret"),
            scopes=scopes,
        )
    return None


def load_credentials(scopes: str | list[str] = SCOPE) -> Credentials:
    """Headless: load the saved token and refresh the access token.

    Raises a clear error when the token file is missing (run setup_auth first).
    """
    creds = _creds_from_file(TOKEN_PATH, scopes)
    if creds is None or creds.expired:
        if creds is not None and creds.expired and creds.refresh_token:
            import google.auth.transport.requests
            creds.refresh(google.auth.transport.requests.Request())
        else:
            raise RuntimeError(
                f"No usable YouTube token at {TOKEN_PATH}. "
                "Run `viralstudio setup-auth` once (interactive browser) "
                "and download your OAuth client_secret.json to "
                f"{SECRET_PATH}."
            )
    return creds


def setup_auth(port: int = 8080, scopes: str | list[str] = SCOPE) -> None:
    """One-time interactive flow. Opens a browser; saves token.json when done."""
    if not SECRET_PATH.exists():
        raise FileNotFoundError(
            f"OAuth client secret not found at {SECRET_PATH}.\n"
            "1. Go to console.cloud.google.com -> Credentials -> "
            "OAuth client ID -> Desktop app -> download the JSON.\n"
            f"2. Save it as {SECRET_PATH}"
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(SECRET_PATH), scopes)
    creds = flow.run_local_server(port=port)
    # Persist in the exact shape `from_authorized_user_info` accepts.
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes,
        "expiry": getattr(creds, "expiry", None) and str(creds.expiry),
    }
    TOKEN_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Saved YouTube token to {TOKEN_PATH}")


def client() -> object:
    """Ready-to-use YouTube API v3 client (refreshes automatically).

    A 60 s per-request socket timeout is attached so a hung Google call
    (the 5 PM scheduled task is unattended) can never stall the publish
    forever. Falls back to a plain build if AuthorizedHttp is unavailable.
    """
    creds = load_credentials()
    try:
        from google.auth.transport.requests import AuthorizedHttp
        http = AuthorizedHttp(creds, timeout=60)
        return build("youtube", "v3", http=http, cache_discovery=False)
    except Exception:
        return build("youtube", "v3", credentials=creds, cache_discovery=False)
