"""Trending-aware hashtag pools for clip packaging.

Builds a per-clip tag set from three sources:

  1. NICHE pools      - curated topic-specific hashtags (phone/tech, gaming,
                         finance, food, fitness, general) matched to the
                         video's keywords
  2. LIVE trending    - today's top Google Trends items for a geo (key-free
                         RSS endpoint, cached, silently degrades offline)
  3. BROAD viral      - always-on reach tags (#fyp #foryoupage #viral ...)

`build_mix(niche, n_niche=6, n_trending=3)` returns a de-duplicated,
lowercased, `#`-free list ready to hand to the metadata/IG layers. A
scheduled/offline run still gets niche + broad tags; the live tier just
collapses to whatever the cache holds.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
from pathlib import Path
from typing import Iterable

from .. import config

log = logging.getLogger(__name__)


# ------------------------------------------------------------- niche pools

# keyword (case-insensitive substrings) -> niche key.
# Order matters: first hit wins, so put specific niches before broad ones.
NICHE_KEYWORDS: dict[str, list[str]] = {
    "tech": [
        "phone", "smartphone", "smart phones", "tablet", "laptop",
        "iphone", "samsung", "android", "ios", "chip", "processor",
        "camera", "unbox", "unboxing", "review", "tech", "gadget",
        "module", "modular", "software", "app", "ai", "artificial",
        "computer", "keyboard", "headphone", "earbuds", "smartwatch",
    ],
    "gaming": [
        "game", "gaming", "playstation", "xbox", "nintendo", "pc build",
        "esports", "stream", "speedrun", "boss fight", "controller",
    ],
    "finance": [
        "invest", "stock", "crypto", "bitcoin", "money", "wealth",
        "budget", "tax", "forex", "trading", "inflation", "dividend",
    ],
    "fitness": [
        "workout", "gym", "fitness", "protein", "muscle", "marathon",
        "yoga", "crossfit", "weight", "cardio", "athlete",
    ],
    "food": [
        "recipe", "cooking", "food", "baking", "restaurant", "meal",
        "chef", "flavor", "ingredient", "kitchen",
    ],
    "travel": [
        "travel", "trip", "flight", "hotel", "vacation", "city",
        "beach", "hiking", "adventure", "wander",
    ],
}

# Curated hashtag pool per niche (no `#`, lowercase). These are the stable,
# high-signal topic tags that always fit; the live tier adds the day-specific
# reach on top.
NICHE_TAGS: dict[str, list[str]] = {
    "tech": [
        "tech", "technology", "smartphone", "phone", "techreview",
        "gadgets", "unboxing", "innovation", "futuretech", "techtok",
    ],
    "gaming": [
        "gaming", "gamer", "video games", "esports", "gamingsetup",
        "levelup", "gamerlife", "console",
    ],
    "finance": [
        "finance", "investing", "money", "wealthbuilding", "financialfreedom",
        "stockmarket", "personalfinance", "invest",
    ],
    "fitness": [
        "fitness", "gym", "workout", "health", "training", "gymtok",
        "fitnessmotivation", "strong",
    ],
    "food": [
        "food", "recipe", "cooking", "foodtok", "baking", "chef",
        "delicious", "homecooking",
    ],
    "travel": [
        "travel", "wanderlust", "adventure", "trip", "exploremore",
        "travelgram", "vacation",
    ],
    "general": [
        "life", "storytime", "learnontiktok", "didyouknow",
        "mindblown", "facts",
    ],
}

# Always-on broad reach tags, added to every clip regardless of niche.
BROAD_TAGS = ["fyp", "foryoupage", "viral", "reels", "explore", "trending", "shorts"]

# How many of each tier to mix. Total cap keeps IG lines readable (<~20 tags).
N_NICHE_DEFAULT = 6
N_TRENDING_DEFAULT = 3
TOTAL_CAP = 16


# ------------------------------------------------------------- trending feed

def _cache_path(geo: str) -> Path:
    return config.CACHE_DIR / f"trending_{geo}.json"


def _pinned_path() -> Path:
    return config.CACHE_DIR / "pinned_trends.json"


def pin_trend(title: str, geo: str = "US") -> list[str]:
    """Feature 6 one-click apply: pin a trend so it leads every future mix
    (and the current day's retag). Keeps at most 6 pinned, newest first."""
    slug = _slug_tag(title)
    if not slug:
        return []
    p = _pinned_path()
    pinned: list[str] = []
    if p.exists():
        try:
            pinned = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pinned = []
    pinned = [slug] + [x for x in pinned if x != slug][:5]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(pinned), encoding="utf-8")
    return pinned


def pinned_trends() -> list[str]:
    p = _pinned_path()
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []



def _slug_tag(s: str) -> str:
    """'PPI Report' -> 'ppireport' (one tag per trend, no spaces)."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fetch_trending_tags(geo: str = "US", limit: int = N_TRENDING_DEFAULT,
                        max_age_h: float = 6.0, offline: bool = False) -> list[str]:
    """Today's top trends for a geo as hashtags.

    Uses Google's key-free trending RSS. Cached to disk; a stale cache
    (older than max_age_h) triggers a refresh, but on ANY failure (offline,
    network, timeout) we fall back to the last good cache so the pipeline
    never stalls on a trends outage. Returns [] only when nothing is ever
    available.
    """
    if geo not in ("US", "GB", "IN", "DE", "FR", "JP", "BR", "CA", "AU"):
        geo = "US"
    cache = _cache_path(geo)
    data: dict = {}
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}

    now = time.time()
    fresh = (now - data.get("ts", 0)) < max_age_h * 3600
    if not offline and not fresh:
        try:
            req = urllib.request.Request(
                f"https://trends.google.com/trending/rss?geo={geo}",
                headers={"User-Agent": "Mozilla/5.0 (viralstudio)"},
            )
            import xml.etree.ElementTree as ET
            xml_text = urllib.request.urlopen(req, timeout=15).read()
            root = ET.fromstring(xml_text)
            # The feed is RSS (item/title); be tolerant of an Atom variant too.
            # NB: a childless Element is *falsy* (bool(Element)==len(children)),
            # so filter on el.text, never on `el` itself.
            titles = [el.text for el in root.findall(".//item/title")
                       if el is not None and el.text]
            if not titles:
                ns = {"a": "http://www.w3.org/2005/Atom"}
                titles = [el.text for el in root.findall(".//a:entry/a:title", ns)
                           if el is not None and el.text]
            new_tags = [_slug_tag(t) for t in titles[:20]]
            new_tags = [t for t in new_tags if t]
            if new_tags:
                data = {"tags": new_tags, "ts": now, "geo": geo}
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(data), encoding="utf-8")
                log.info("trending[%s] refreshed: %d tags", geo, len(new_tags))
        except Exception as e:  # noqa: BLE001 - degrade, never stall
            log.warning("trending[%s] refresh failed (%s); using cache", geo, e)

    tags = data.get("tags", [])
    if not tags:
        log.info("trending[%s]: no tags available (offline or no cache)", geo)
        return []
    # Top-of-feed items are the day's biggest surges; take the first `limit`.
    return tags[:limit]


# ------------------------------------------------------------- mix builder

def classify_niche(text: str) -> str:
    """Best-effort niche from the video title + a sample of the transcript."""
    t = (text or "").lower()
    for niche, kws in NICHE_KEYWORDS.items():
        if any(kw in t for kw in kws):
            return niche
    return "general"


def build_mix(text: str,
              n_niche: int = N_NICHE_DEFAULT,
              n_trending: int = N_TRENDING_DEFAULT,
              geo: str = "US",
              include_broad: bool = True,
              cap: int = TOTAL_CAP) -> list[str]:
    """Assemble a de-duplicated, lowercase, `#`-free tag list for one clip.

    Order: niche pool first (topic relevance), then live trending, then broad
    reach tags - breadth grows toward the end, so the front of the line reads
    on-topic even if a platform only surfaces the first few.
    """
    niche = classify_niche(text)
    niche_tags = NICHE_TAGS.get(niche, NICHE_TAGS["general"])[:n_niche]
    trending = fetch_trending_tags(geo, limit=n_trending)
    broad = BROAD_TAGS if include_broad else []

    seen: set[str] = set()
    out: list[str] = []
    for tag in [*niche_tags, *trending, *broad]:
        tag = _slug_tag(tag) if not re.fullmatch(r"[a-z0-9]+", tag) else tag
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
        if len(out) >= cap:
            break
    return out


def merge_hashtags(base_tags: list[str], text: str, cap: int = TOTAL_CAP,
                   geo: str = "US") -> list[str]:
    """Full viral mix = base tags (LLM or fallback, kept first as most
    on-topic) + niche pool + live trending (per geo) + broad reach.

    De-duplicated, lowercase, no `#`. Offline-safe: the trending tier
    collapses to cache/empty without raising.
    """
    niche = classify_niche(text)
    # Pinned trends (Feature 6 one-click apply) sit ahead of the live tier:
    # the user explicitly chose these, so they outrank whatever is trending
    # today, and they survive the live feed going stale.
    extras = [*pinned_trends(),
              *NICHE_TAGS.get(niche, NICHE_TAGS["general"]),
              *fetch_trending_tags(geo=geo),
              *BROAD_TAGS]
    seen: set[str] = set()
    out: list[str] = []
    for tag in [*base_tags, *extras]:
        t = tag if re.fullmatch(r"[a-z0-9]+", tag) else _slug_tag(tag)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= cap:
            break
    return out


def to_hashtag_line(tags: Iterable[str]) -> str:
    """['fyp','tech'] -> '#fyp #tech' (the form the IG caption wants)."""
    return " ".join(f"#{_slug_tag(t)}" for t in tags if t)
