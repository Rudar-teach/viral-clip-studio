"""Undo log — a ring buffer of the last N reversible actions.

Stored in data/undo_log.json.  Each entry records:
  action   – human-readable label
  type     – machine key for the reverser
  payload  – the state needed to undo
  ts       – ISO timestamp
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from viralstudio import config

_PATH = config.DATA / "undo_log.json"
_MAX = 20


def _load() -> list[dict]:
    if _PATH.exists():
        try:
            return json.loads(_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _save(log: list[dict]) -> None:
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    _PATH.write_text(json.dumps(log[-_MAX:], indent=2), encoding="utf-8")


def push(action: str, kind: str, payload: dict) -> None:
    log = _load()
    log.append({"action": action, "type": kind, "payload": payload, "ts": time.time()})
    _save(log)


def pop() -> dict | None:
    log = _load()
    if not log:
        return None
    entry = log.pop()
    _save(log)
    return entry
