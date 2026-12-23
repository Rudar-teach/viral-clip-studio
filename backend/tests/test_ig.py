"""Unit tests for ig.publish - the Meta Graph Reels flow.

No network: we patch requests and verify request shaping, error handling,
and the dry-run path (which must not need credentials).
"""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from viralstudio import ig, config
from viralstudio.ig import publish as igp


class FakeResp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = str(self._data)
    def json(self):
        return self._data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


# ------------------------------------------------------------ credential gate

def test_require_credentials_off_by_default(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", False)
    with pytest.raises(igp.InstagramNotConfigured):
        igp._require_credentials()


def test_require_credentials_on_but_no_token(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", True)
    monkeypatch.setattr(config, "IG_TOKEN", "")
    with pytest.raises(igp.InstagramNotConfigured):
        igp._require_credentials()


def test_require_credentials_ok(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", True)
    monkeypatch.setattr(config, "IG_TOKEN", "tok-123")
    assert igp._require_credentials() == "tok-123"


# ------------------------------------------------------------ video url guard

def test_public_video_url_rejects_local_path():
    with pytest.raises(ValueError):
        igp._public_video_url("C:/Users/x/out/c00.mp4")
    with pytest.raises(ValueError):
        igp._public_video_url("/home/x/out/c00.mp4")


def test_public_video_url_accepts_http():
    assert igp._public_video_url("https://cdn.example.com/c00.mp4").endswith("c00.mp4")


# ------------------------------------------------------------ container create

def test_upload_container_posts_reels(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", True)
    monkeypatch.setattr(config, "IG_TOKEN", "tok")
    captured = {}

    def fake_post(url, params=None, data=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["data"] = data
        assert "media_type" in data and data["media_type"] == "REELS"
        assert "access_token" in params and params["access_token"] == "tok"
        return FakeResp(200, {"id": "container_42"})

    with patch("viralstudio.ig.publish.requests.post", side_effect=fake_post):
        cid = igp.upload_container("IGUSER", "tok", "https://x.com/v.mp4", "cap")
    assert cid == "container_42"
    assert "/IGUSER/media" in captured["url"]


# ------------------------------------------------------------ poll + publish

def test_wait_for_processing_returns_on_finished(monkeypatch):
    monkeypatch.setattr(config, "IG_API_BASE", "https://graph.facebook.com/v23.0")
    calls = {"n": 0}

    def fake_get(url, params=None, timeout=None):
        calls["n"] += 1
        return FakeResp(200, {"status_code": "IN_PROGRESS" if calls["n"] == 1 else "FINISHED"})

    with patch("viralstudio.ig.publish.requests.get", side_effect=fake_get), \
         patch("viralstudio.ig.publish.time.sleep", lambda *_: None):
        code = igp.wait_for_processing("IGUSER", "tok", "container_42", poll_s=0, timeout_s=5)
    assert code == "FINISHED"


def test_publish_reel_returns_reel_id(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", True)
    monkeypatch.setattr(config, "IG_TOKEN", "tok")
    with patch("viralstudio.ig.publish.upload_container", return_value="c_1") as uc, \
         patch("viralstudio.ig.publish.wait_for_processing", return_value="FINISHED"), \
         patch("viralstudio.ig.publish._graph", return_value={"id": "reel_9"}) as g:
        r = igp.publish_reel("IGUSER", "tok", "https://x.com/v.mp4", "cap")
    assert r == {"container_id": "c_1", "reel_id": "reel_9", "status": "FINISHED"}
    assert uc.called and g.called


# ------------------------------------------------------------ batch + dry-run

def test_publish_batch_dry_run_needs_no_creds(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", False)
    monkeypatch.setattr(config, "IG_TOKEN", "")
    batch = {"clips": [
        {"id": "c00", "file": "out/c00.mp4", "title": "T", "description": "D", "hashtags": ["a", "b"]},
    ]}
    res = igp.publish_batch(batch, "http://127.0.0.1:8000", dry_run=True)
    assert res[0]["status"] == "dry-run"
    # no credential error raised even though IG_ENABLED is False


def test_publish_batch_rewrites_paths_to_base_url(monkeypatch):
    monkeypatch.setattr(config, "IG_ENABLED", False)
    batch = {"clips": [
        {"id": "c05", "file": "out/c05.mp4", "title": "T", "description": "D", "hashtags": []},
    ]}
    # dry-run just logs, but we can verify the url building path by inspecting
    with patch("viralstudio.ig.publish.log") as lg:
        igp.publish_batch(batch, "http://127.0.0.1:8000", dry_run=True)
        assert any("http://127.0.0.1:8000/api/clips/c05/file" in str(c.args)
                   for c in lg.info.call_args_list)


# ------------------------------------------------------------ find_ig_user_id

def test_find_ig_user_id_parses_response(monkeypatch):
    monkeypatch.setattr(config, "IG_API_BASE", "https://graph.facebook.com/v23.0")
    def fake_get(url, params=None, timeout=None):
        return FakeResp(200, {"instagram_business_account": {"id": "12345"}})
    with patch("viralstudio.ig.publish.requests.get", side_effect=fake_get):
        assert igp.find_ig_user_id("tok") == "12345"


def test_find_ig_user_id_no_link_raises(monkeypatch):
    monkeypatch.setattr(config, "IG_API_BASE", "https://graph.facebook.com/v23.0")
    def fake_get(url, params=None, timeout=None):
        return FakeResp(200, {})
    with patch("viralstudio.ig.publish.requests.get", side_effect=fake_get):
        with pytest.raises(RuntimeError, match="no Instagram Business account"):
            igp.find_ig_user_id("tok")
