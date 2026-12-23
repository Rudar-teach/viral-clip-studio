"""Unit tests for pipeline.hashtags (trending-aware tag mixing)."""
from __future__ import annotations

import json
import time

from viralstudio import config
from viralstudio.pipeline import hashtags


def test_classify_niche_tech():
    assert hashtags.classify_niche(
        "Seven of the strangest smartphones to ever exist") == "tech"


def test_classify_niche_gaming_over_general():
    assert hashtags.classify_niche("new boss fight in the game") == "gaming"


def test_classify_niche_falls_back_general():
    assert hashtags.classify_niche("nothing relevant here at all") == "general"


def test_merge_dedupes_and_respects_cap():
    tags = hashtags.merge_hashtags(
        ["fyp", "FYP", "shorts"], "smartphone unboxing",
        geo="US")
    assert len(tags) == len(set(tags))
    assert tags.count("fyp") == 1
    assert len(tags) <= hashtags.TOTAL_CAP


def test_merge_keeps_base_first_and_appends_broad(monkeypatch):
    monkeypatch.setattr(hashtags, "fetch_trending_tags",
                        lambda geo="US", **_: ["taylorswift"])
    tags = hashtags.merge_hashtags(["shorts", "clip"], "phone tech review")
    # base tags stay at the front, broad reach tags land after trending
    assert tags[0] == "shorts" and tags[1] == "clip"
    assert "taylorswift" in tags
    assert tags.index("taylorswift") < tags.index("fyp")


def test_merge_general_niche_uses_general_pool(monkeypatch):
    monkeypatch.setattr(hashtags, "fetch_trending_tags", lambda **_: [])
    tags = hashtags.merge_hashtags(["fyp"], "totally unrelated text")
    assert "life" in tags  # from the general pool


def test_slug_tag_strips_junk():
    assert hashtags._slug_tag("PPI Report!") == "ppireport"
    assert hashtags._slug_tag("GMA Deals And Steals") == "gmadealsandsteals"


def test_fetch_trending_offline_returns_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    cache = tmp_path / "trending_US.json"
    cache.write_text(json.dumps({"tags": ["cachedtag"], "ts": time.time()}))
    assert hashtags.fetch_trending_tags(geo="US", offline=True) == ["cachedtag"]


def test_fetch_trending_network_failure_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)

    def _boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(hashtags.urllib.request, "urlopen", _boom)
    assert hashtags.fetch_trending_tags(geo="US") == []   # nothing cached yet


def test_to_hashtag_line():
    assert hashtags.to_hashtag_line(["fyp", "tech"]) == "#fyp #tech"
