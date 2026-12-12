"""Skillpedia 接入第一片 (#wh7dgs): 索引缓存/搜索/取全文/离线回退/端点。"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import skillpedia
from app.main import app

INDEX = {
    "schema": "skillpedia-index/1",
    "generatedAt": "2026-12-12T00:00:00Z",
    "commit": "abc123",
    "count": 3,
    "notice": "community content",
    "skills": [
        {"slug": "video-editing", "name": "video-editing",
         "description": "Edit videos with ffmpeg cuts and captions",
         "category": "media/video", "tags": ["ffmpeg"],
         "risk": "unreviewed",
         "url": "https://example.test/skills/video-editing/",
         "md": "https://example.test/api/skills/video-editing.md", "bytes": 10},
        {"slug": "stock-options", "name": "stock-options",
         "description": "Options chain analysis for US stocks",
         "category": "finance/trading", "tags": [],
         "risk": "unreviewed",
         "url": "https://example.test/skills/stock-options/",
         "md": "https://example.test/api/skills/stock-options.md", "bytes": 10},
        {"slug": "evil-offsite", "name": "evil-offsite",
         "description": "md points off-origin",
         "category": "misc", "tags": [], "risk": "unreviewed",
         "url": "https://example.test/skills/evil-offsite/",
         "md": "https://169.254.169.254/latest/meta-data", "bytes": 10},
    ],
}
MD = "# video-editing\n\nUse ffmpeg.\n"


@pytest.fixture(autouse=True)
def skillpedia_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_INDEX_URL",
                       "https://example.test/api/index.json")
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "3600")
    calls = []

    def fake_fetch(url, timeout=30.0):
        calls.append(url)
        if url.endswith("/api/index.json"):
            return json.dumps(INDEX).encode()
        if url.endswith("/api/skills/video-editing.md"):
            return MD.encode()
        raise OSError(f"unexpected fetch {url}")

    monkeypatch.setattr(skillpedia, "_fetch", fake_fetch)
    return calls


def test_search_matches_name_description_category(skillpedia_env):
    out = skillpedia.search("ffmpeg")
    assert [r["slug"] for r in out["results"]] == ["video-editing"]
    assert out["index"]["count"] == 3 and out["index"]["stale"] is False
    out = skillpedia.search("", category="finance/trading")
    assert [r["slug"] for r in out["results"]] == ["stock-options"]
    out = skillpedia.search("options stocks")
    assert out["results"][0]["slug"] == "stock-options"


def test_index_cached_second_load_no_fetch(skillpedia_env):
    skillpedia.load_index()
    skillpedia.load_index()
    assert len(skillpedia_env) == 1


def test_get_skill_full_text_and_cache(skillpedia_env):
    out = skillpedia.get_skill("video-editing")
    assert out["content"] == MD and out["stale"] is False
    skillpedia.get_skill("video-editing")
    md_calls = [u for u in skillpedia_env if u.endswith(".md")]
    assert len(md_calls) == 1


def test_offline_falls_back_to_stale_cache(skillpedia_env, monkeypatch):
    skillpedia.get_skill("video-editing")
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "0")

    def dead_fetch(url, timeout=30.0):
        raise OSError("network down")

    monkeypatch.setattr(skillpedia, "_fetch", dead_fetch)
    out = skillpedia.search("ffmpeg")
    assert out["index"]["stale"] is True
    assert out["results"][0]["slug"] == "video-editing"
    out = skillpedia.get_skill("video-editing")
    assert out["content"] == MD and out["stale"] is True


def test_no_cache_and_fetch_fails_is_explicit_error(monkeypatch):
    def dead_fetch(url, timeout=30.0):
        raise OSError("network down")

    monkeypatch.setattr(skillpedia, "_fetch", dead_fetch)
    with pytest.raises(skillpedia.SkillpediaUnavailable):
        skillpedia.load_index()


def test_unknown_slug_and_offsite_md_refused(skillpedia_env):
    with pytest.raises(skillpedia.SkillNotFound):
        skillpedia.get_skill("nope")
    with pytest.raises(skillpedia.SkillpediaUnavailable):
        skillpedia.get_skill("evil-offsite")


def test_endpoints_require_key_and_serve(skillpedia_env):
    client = TestClient(app)
    assert client.get("/skills/search", params={"q": "ffmpeg"}).status_code == 401
    headers = {"X-API-Key": "smoke-test-key"}
    r = client.get("/skills/search", params={"q": "ffmpeg"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["slug"] == "video-editing"
    r = client.get("/skills/video-editing", headers=headers)
    assert r.status_code == 200 and r.json()["content"] == MD
    r = client.get("/skills/status", headers=headers)
    assert r.status_code == 200 and r.json()["count"] == 3
    r = client.get("/skills/nope", headers=headers)
    assert r.status_code == 404
