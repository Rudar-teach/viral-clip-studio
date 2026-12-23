"""Unit tests for api.auth: argon2 verify + HMAC session token sign/unsign."""
from __future__ import annotations

import base64
import json
import time

import pytest
from fastapi import HTTPException

from viralstudio.api import auth


def _make_hash(password: str) -> str:
    from argon2 import PasswordHasher
    return PasswordHasher().hash(password)


@pytest.fixture()
def admin_env(monkeypatch):
    """A real argon2 hash of a known password, injected via env at call time."""
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", _make_hash("correct horse battery"))
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret")


def test_verify_password_correct(admin_env):
    assert auth.verify_password("correct horse battery") is True


def test_verify_password_wrong(admin_env):
    assert auth.verify_password("definitely wrong") is False


def test_verify_password_no_hash_set(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    with pytest.raises(HTTPException) as ei:
        auth.verify_password("whatever")
    assert ei.value.status_code == 400


def test_sign_unsign_roundtrip(admin_env):
    payload = {"u": "admin", "exp": time.time() + 3600}
    token = auth._sign(payload)
    assert auth._unsign(token) == payload


def test_unsign_rejects_tampered_payload(admin_env):
    token = auth._sign({"u": "admin", "exp": time.time() + 3600})
    b64, mac = token.split(".")
    raw = json.loads(base64.urlsafe_b64decode(b64))
    raw["u"] = "root"  # privilege escalation attempt
    forged = base64.urlsafe_b64encode(
        json.dumps(raw, sort_keys=True).encode()
    ).decode()
    assert auth._unsign(f"{forged}.{mac}") is None


def test_unsign_rejects_tampered_mac(admin_env):
    token = auth._sign({"u": "admin", "exp": time.time() + 3600})
    b64, mac = token.split(".")
    flipped = ("0" if mac[-1] != "0" else "1") + mac[-1:]
    assert auth._unsign(f"{b64}." + mac[:-1] + flipped) is None


def test_unsign_rejects_garbage(admin_env):
    assert auth._unsign("not-a-token") is None
    assert auth._unsign("") is None
