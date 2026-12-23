"""Settings, caption templates, and style presets.

All persisted to data/settings.json.  A single file keeps the surface
area small and makes backup/portability trivial.
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from viralstudio import config

_SETTINGS_PATH = config.DATA / "settings.json"

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

_DEFAULTS: dict[str, Any] = {
    "reel_count": 15,
    "publish_time": "17:00",
    "resolution": "1080p",          # "1080p" | "720p"
    "style_mix": {
        "question": 25,
        "number": 20,
        "bold": 20,
        "listicle": 20,
        "hook": 15,
    },
    "templates": [],
    "style_presets": [],
    "api_keys": {
        "youtube": None,
        "instagram": None,
    },
    "ig": {
        # Caption template applied to every reel on upload. Placeholders:
        # {hook}, {takeaway}, {hashtags}. Empty = plain description+hashtags.
        "caption_template": "",
    },
    "meta_app": {
        # Meta developer app credentials for the "Sign in with your
        # Instagram ID" button (data/ig/oauth.py). Stored locally only.
        "client_id": "",
        "client_secret": "",
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load() -> dict:
    if _SETTINGS_PATH.exists():
        try:
            data = json.loads(_SETTINGS_PATH.read_text(encoding="utf-8"))
            # merge with defaults so new keys appear automatically
            out = dict(_DEFAULTS)
            out.update(data)
            # deep-merge nested dicts
            for k, v in _DEFAULTS.items():
                if isinstance(v, dict) and k in data and isinstance(data[k], dict):
                    merged = dict(v)
                    merged.update(data[k])
                    out[k] = merged
            return out
        except (json.JSONDecodeError, OSError):
            pass
    return dict(_DEFAULTS)


def _save(data: dict) -> None:
    _SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _SETTINGS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_all() -> dict:
    return _load()


def patch(partial: dict) -> dict:
    data = _load()
    for k, v in partial.items():
        if isinstance(v, dict) and isinstance(data.get(k), dict):
            merged = dict(data[k])
            merged.update(v)
            data[k] = merged
        else:
            data[k] = v
    _save(data)
    return data


# ---- templates -------------------------------------------------------------

_TMPL_FIELDS = ("id", "name", "pattern")


def list_templates() -> list[dict]:
    return _load().get("templates", [])


def add_template(name: str, pattern: str) -> dict:
    data = _load()
    tpl = {"id": secrets.token_hex(4), "name": name, "pattern": pattern}
    data.setdefault("templates", []).append(tpl)
    _save(data)
    return tpl


def delete_template(tpl_id: str) -> bool:
    data = _load()
    before = len(data.get("templates", []))
    data["templates"] = [t for t in data.get("templates", []) if t.get("id") != tpl_id]
    if len(data["templates"]) != before:
        _save(data)
        return True
    return False


# ---- style presets ---------------------------------------------------------

def list_style_presets() -> list[dict]:
    return _load().get("style_presets", [])


def add_style_preset(name: str, weights: dict[str, int]) -> dict:
    data = _load()
    preset = {"id": secrets.token_hex(4), "name": name, "weights": weights}
    data.setdefault("style_presets", []).append(preset)
    _save(data)
    return preset


def delete_style_preset(pid: str) -> bool:
    data = _load()
    before = len(data.get("style_presets", []))
    data["style_presets"] = [p for p in data.get("style_presets", []) if p.get("id") != pid]
    if len(data["style_presets"]) != before:
        _save(data)
        return True
    return False
