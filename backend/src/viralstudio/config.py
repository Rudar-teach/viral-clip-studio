"""Runtime configuration.

All secrets come from environment variables (see .env.example). Nothing in
this module hard-codes a key. The scheduler's headless run only reads what it
needs, so it works with no GUI.
"""
from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

HERE = Path(__file__).resolve().parent          # .../viralstudio
DATA = Path(os.environ.get("VIRALSTUDIO_DATA", HERE.parent.parent / "data"))
REPO = HERE.parent.parent.parent                # project root

# Load the project .env into the environment (existing shell vars win)
# so the web panel, CLI and the scheduler all see the same settings:
# WHISPER_DEVICE, API keys, IG_TOKEN, and so on.
try:
    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
except ImportError:
    pass

# Windows: put the pip-installed CUDA DLLs (nvidia-cublas/cudnn packages,
# installed into the venv's site-packages/nvidia/*/bin) on the DLL search
# path so ctranslate2's CUDA backend can load cublas64_12.dll etc.
if os.name == "nt":
    here = Path(__file__).resolve().parent
    venv_site = here.parent.parent / ".venv" / "Lib" / "site-packages"
    for extra in sorted(venv_site.glob("nvidia/*/bin")):
        if extra.is_dir() and os.environ.get("PATH", "").find(str(extra)) < 0:
            os.environ["PATH"] = str(extra) + os.pathsep + os.environ.get("PATH", "")

# Pipeline
WHISPER_MODEL   = os.environ.get("WHISPER_MODEL", "small")
WHISPER_DEVICE  = os.environ.get("WHISPER_DEVICE", "cpu")   # "cpu" or "cuda"
WHISPER_INT8    = os.environ.get("WHISPER_INT8", "1") == "1"
LLM_PROVIDER    = os.environ.get("LLM_PROVIDER", "anthropic")
LLM_MODEL       = os.environ.get("LLM_MODEL", "claude-sonnet-4-5")
ANTHROPIC_KEY   = os.environ.get("ANTHROPIC_API_KEY", "")

# Subtitle translation
# "en"     = translate every caption to English (default - your requirement)
# "source" = keep the source language of the video
# A specific code (fr, es, hi...) also forces that language.
# If ANTHROPIC_API_KEY is unset, translation degrades to "source" with a warning.
TRANSLATE_SUBS  = os.environ.get("TRANSLATE_SUBS", "en")

# Clips
CLIP_MIN        = int(os.environ.get("CLIP_MIN", "15"))
CLIP_MAX        = int(os.environ.get("CLIP_MAX", "20"))
DUR_MIN         = int(os.environ.get("DUR_MIN", "20"))
DUR_MAX         = int(os.environ.get("DUR_MAX", "45"))
GAP_SEC         = float(os.environ.get("GAP_SEC", "2.0"))
CAPTION_WORDS   = int(os.environ.get("CAPTION_WORDS", "3"))

# Output video
OUT_W, OUT_H    = 1080, 1920
FPS             = 30
CRF             = 20
# Reel layout: fit (whole frame letterboxed into 9:16 - nothing cut off,
# any orientation), pedestal (blurred fill, sharp video centered), or
# facebias/center (crop to a 9:16 strip). Default is fit so a landscape
# video shows in full instead of a center slice.
CROP_MODE       = os.environ.get("CROP_MODE", "fit")  # fit|pedestal|facebias|center

# YouTube
PUBLISH_TIME    = os.environ.get("PUBLISH_TIME", "17:00")
PUBLISH_PATTERN = os.environ.get("PUBLISH_PATTERN", "B")    # A=burst, B=staged-flip
SPACE_S         = int(os.environ.get("PUBLISH_SPACE_S", "6"))
YOUTUBE_CID     = os.environ.get("YOUTUBE_CATEGORY_ID", "22")
CLIENT_SECRET   = DATA / "youtube" / "client_secret.json"
YOUTUBE_TOKEN   = DATA / "youtube" / "token.json"

# Instagram (Meta Graph API) - professional-account Reels flow.
# Personal IG accounts have no posting API; this path requires a
# Business/Creator account linked to a Facebook page.
#   IG_ENABLED=0 (default off) or 1 to activate
#   IG_TOKEN       long-lived access token (instagram_business_basic + pages_* scopes)
#   IG_CONTAINER_ID  / IG_PAGE_ID  optional overrides; otherwise discovered via /me
IG_ENABLED      = os.environ.get("IG_ENABLED", "0") == "1"
IG_TOKEN        = os.environ.get("IG_TOKEN", "")
IG_API_BASE     = os.environ.get("IG_API_BASE", "https://graph.facebook.com/v23.0")
IG_PAGE_ID      = os.environ.get("IG_PAGE_ID", "")

# Meta OAuth (the "Sign in with Meta" button in the panel). Set these from
# your developers.facebook.com app, and register the local callback URL
# http://127.0.0.1:8000/api/ig/auth/callback as a redirect URI.
IG_CLIENT_ID     = os.environ.get("IG_CLIENT_ID", "")
IG_CLIENT_SECRET = os.environ.get("IG_CLIENT_SECRET", "")
IG_OAUTH_REDIRECT = os.environ.get(
    "IG_OAUTH_REDIRECT",
    f"http://{os.environ.get('HOST', '127.0.0.1')}:{os.environ.get('PORT', '8000')}"
    "/api/ig/auth/callback")

# Auth (local, single-user)
ADMIN_PASSWORD  = os.environ.get("ADMIN_PASSWORD", "")
SESSION_TTL_DAYS = int(os.environ.get("SESSION_TTL_DAYS", "30"))

# Server
HOST            = os.environ.get("HOST", "127.0.0.1")
PORT            = int(os.environ.get("PORT", "8000"))


class Settings(BaseSettings):
    """Pydantic model for env-var driven config; used by FastAPI."""
    model_config = SettingsConfigDict(env_file=REPO / ".env", extra="ignore")

    whisper_model:   str = WHISPER_MODEL
    llm_provider:    str = LLM_PROVIDER
    llm_model:       str = LLM_MODEL
    anthropic_key:   str = ANTHROPIC_KEY
    clip_min:        int = CLIP_MIN
    clip_max:        int = CLIP_MAX
    dur_min:         int = DUR_MIN
    dur_max:         int = DUR_MAX
    gap_sec:         float = GAP_SEC
    caption_words:   int = CAPTION_WORDS
    crop_mode:       str = CROP_MODE
    publish_time:    str = PUBLISH_TIME
    publish_pattern: str = PUBLISH_PATTERN
    admin_password:  str = ADMIN_PASSWORD
    out_w:           int = OUT_W
    out_h:           int = OUT_H
    fps:             int = FPS
    crf:             int = CRF


settings = Settings()


# Paths that survive module import (used by CLI + pipeline)
OUT_DIR   = REPO / "out"
IG_BUNDLE = REPO / "ig_bundle"
QUEUE_DIR = DATA / "queue"
CACHE_DIR = DATA / "cache"
