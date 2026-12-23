"""Single-user login for the web panel.

- The admin password is hashed with argon2 and stored in `.env` as
  `ADMIN_PASSWORD_HASH` (set with `viralstudio set-password`).
- On success we set a signed httpOnly session cookie (HMAC, 30-day TTL).
- Every protected route calls `require_auth(request)` which validates the
  signature + expiry and raises 401 otherwise.

Local-only threat model: one trusted operator. No user store, no roles,
no password reset flow - that's out of scope for a single-machine tool.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .. import config
from ..config import REPO

try:
    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
except ImportError:
    pass


def _secret() -> bytes:
    s = os.environ.get("SESSION_SECRET", "")
    if not s:
        # Derive a stable (but not strong) secret from the machine + user so
        # sessions survive restarts. In production, set SESSION_SECRET in .env.
        import getpass, uuid
        seed = f"{getpass.getuser()}:{uuid.getnode()}:viralstudio"
        s = hashlib.sha256(seed.encode()).hexdigest()
    return s.encode()


def _hash_path() -> str:
    return os.environ.get("ADMIN_PASSWORD_HASH", "")


def verify_password(password: str) -> bool:
    h = _hash_path()
    if not h:
        raise HTTPException(
            400, "No admin password set. Run: "
                 "backend/.venv/Scripts/python -m viralstudio.cli set-password")
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, InvalidHashError
    ph = PasswordHasher()
    try:
        return ph.verify(h, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _sign(payload: dict) -> str:
    import base64, json
    raw = json.dumps(payload, sort_keys=True).encode()
    b64 = base64.urlsafe_b64encode(raw).decode()
    mac = hmac.new(_secret(), raw, hashlib.sha256).hexdigest()
    return f"{b64}.{mac}"


def _unsign(token: str) -> Optional[dict]:
    import base64, json
    try:
        b64, mac = token.split(".")
        raw = base64.urlsafe_b64decode(b64.encode())
        expect = hmac.new(_secret(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, expect):
            return None
        return json.loads(raw)
    except Exception:
        return None


SESSION_COOKIE = "vs_session"
SESSION_TTL_S = config.SESSION_TTL_DAYS * 86400


def login(password: str, response: Response) -> str:
    """Authenticate and set the session cookie. Returns the signed token.

    The token is ALSO returned in the response body so UIs served from
    another origin (the deployed Vercel panel) can carry it as
    `Authorization: Bearer` - a SameSite=Lax cookie is not sent on
    cross-site fetches from a foreign site.
    """
    if not verify_password(password):
        raise HTTPException(401, "Wrong password")
    token = _sign({"u": "admin", "exp": time.time() + SESSION_TTL_S})
    response.set_cookie(
        SESSION_COOKIE, token,
        max_age=SESSION_TTL_S, httponly=True, samesite="lax",
        secure=False,  # localhost only; no TLS in local dev
        path="/",
    )
    return token


def auto_token() -> str:
    """Passwordless signed session token.

    The server only ever binds to 127.0.0.1 (loopback), so there is no
    remote surface to protect - the panel fetches this on load and opens
    the dashboard directly, no password step.
    """
    return _sign({"u": "admin", "exp": time.time() + SESSION_TTL_S})


def logout(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def require_auth(request: Request) -> None:
    """Session cookie first, then an `Authorization: Bearer <token>` header.

    The bearer path exists for the deployed panel (another origin): the
    cookie won't ride cross-site fetches, but the same signed token sent
    as a header authenticates identically.
    """
    tok = request.cookies.get(SESSION_COOKIE, "")
    if not tok:
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            tok = header[len("Bearer "):]
    data = _unsign(tok) if tok else None
    if not data or data.get("exp", 0) < time.time():
        raise HTTPException(401, "Not authenticated")
