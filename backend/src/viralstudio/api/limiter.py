"""Shared rate limiter (slowapi).

Expensive mutating endpoints are capped per client IP:
  /api/run, /api/publish  -> 5/hour
  /api/auth/login         -> 5/minute
The default for everything else is 100/hour (set on the limiter).
"""
from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address, default_limits=["100/hour"])
