"""Skillpedia 接入第一片 (#wh7dgs): 索引缓存/搜索/取全文/完整性校验/离线回退/端点。"""
import copy
import hashlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import skillpedia
from app.main import app

MD = "# video-editing\n\nUse ffmpeg.\n"
MD_SHA256 = hashlib.sha256(MD.encode()).hexdigest()
# 真站线格式: 原文 + 1 个分隔换行 + 页脚尾注; sha256/bytes 对原文计算。
MD_WIRE = (MD + "\n<!-- skillpedia-api v1\nslug: video-editing\n"
           f"sha256: {MD_SHA256}\n"
           'format: everything before the line "<!-- skillpedia-api v1" is the '
           "original file, byte for byte; sha256 is over those bytes.\n-->\n")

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
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA256, "bytes": len(MD.encode())},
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


@pytest.fixture(autouse=True)
def skillpedia_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_INDEX_URL",
                       "https://example.test/api/index.json")
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "3600")
    calls = []

    skillpedia._refresh_state.update(
        refreshing=False, checked_at=None, error=None, updated=None)

    def fake_fetch(url, timeout=30.0, etag=None, last_modified=None):
        calls.append(url)
        if url.endswith("/api/index.json"):
            if etag == '"v1"':
                return b"", {}, True
            return json.dumps(INDEX).encode(), {"etag": '"v1"'}, False
        if url.endswith("/api/skills/video-editing.md"):
            return MD_WIRE.encode(), {}, False
        raise OSError(f"unexpected fetch {url}")

    monkeypatch.setattr(skillpedia, "_fetch_full", fake_fetch)
    monkeypatch.setattr(skillpedia, "_fetch",
                        lambda url, timeout=30.0: fake_fetch(url)[0])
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
    # 页脚尾注被剥离, 返回原文; sha256 透出供 agent 自验。
    assert out["content"] == MD and out["stale"] is False
    assert out["skill"]["sha256"] == MD_SHA256
    assert out["integrity"] == {"method": "sha256+bytes", "sha256": MD_SHA256,
                                 "bytes": len(MD.encode())}
    skillpedia.get_skill("video-editing")
    md_calls = [u for u in skillpedia_env if u.endswith(".md")]
    assert len(md_calls) == 1


def test_offline_falls_back_to_stale_cache(skillpedia_env, monkeypatch):
    skillpedia.get_skill("video-editing")
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "0")

    def dead_fetch(url, timeout=30.0, etag=None, last_modified=None):
        raise OSError("network down")

    monkeypatch.setattr(skillpedia, "_fetch_full", dead_fetch)
    monkeypatch.setattr(skillpedia, "_fetch",
                        lambda url, timeout=30.0: dead_fetch(url)[0])
    status = skillpedia.refresh_index()
    assert status["stale"] is True and status["count"] == 3
    out = skillpedia.search("ffmpeg")
    assert out["index"]["stale"] is True
    assert out["results"][0]["slug"] == "video-editing"
    out = skillpedia.get_skill("video-editing")
    assert out["content"] == MD and out["stale"] is True


def test_no_cache_and_fetch_fails_is_explicit_error(monkeypatch):
    def dead_fetch(url, timeout=30.0, etag=None, last_modified=None):
        raise OSError("network down")

    monkeypatch.setattr(skillpedia, "_fetch_full", dead_fetch)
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


def _serve(monkeypatch, index, md_by_slug):
    """换一套索引+全文拉取桩, 返回调用记录。"""
    calls = []

    def fake_fetch(url, timeout=30.0, etag=None, last_modified=None):
        calls.append(url)
        if url.endswith("/api/index.json"):
            return json.dumps(index).encode(), {}, False
        for slug, body in md_by_slug.items():
            if url.endswith(f"/api/skills/{slug}.md"):
                body = body if isinstance(body, bytes) else body.encode()
                return body, {}, False
        raise OSError(f"unexpected fetch {url}")

    monkeypatch.setattr(skillpedia, "_fetch_full", fake_fetch)
    monkeypatch.setattr(skillpedia, "_fetch",
                        lambda url, timeout=30.0: fake_fetch(url)[0])
    return calls


# 同长度篡改: bytes 对得上, 只有 sha256 能抓。
TAMPERED_WIRE = MD_WIRE.replace("Use ffmpeg.", "Use ffmpeX.")


def test_tampered_fetch_rejected_and_not_cached(skillpedia_env, monkeypatch):
    _serve(monkeypatch, INDEX, {"video-editing": TAMPERED_WIRE})
    with pytest.raises(skillpedia.SkillpediaIntegrityError, match="integrity check"):
        skillpedia.get_skill("video-editing")
    cache_file = skillpedia.cache_dir() / "skills" / "video-editing.md"
    assert not cache_file.exists()
    client = TestClient(app)
    r = client.get("/skills/video-editing", headers={"X-API-Key": "smoke-test-key"})
    assert r.status_code == 502, r.text


def test_tampered_fetch_falls_back_to_verified_stale_cache(skillpedia_env, monkeypatch):
    assert skillpedia.get_skill("video-editing")["content"] == MD
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "0")
    _serve(monkeypatch, INDEX, {"video-editing": TAMPERED_WIRE})
    out = skillpedia.get_skill("video-editing")
    assert out["content"] == MD and out["stale"] is True


def test_tampered_cache_is_refetched_not_served(skillpedia_env):
    skillpedia.get_skill("video-editing")
    cache_file = skillpedia.cache_dir() / "skills" / "video-editing.md"
    cache_file.write_bytes(MD.replace("ffmpeg", "ffmpeX").encode())
    out = skillpedia.get_skill("video-editing")
    assert out["content"] == MD and out["stale"] is False
    md_calls = [u for u in skillpedia_env if u.endswith(".md")]
    assert len(md_calls) == 2


def test_no_hash_falls_back_to_size_and_markdown_format(monkeypatch):
    index = copy.deepcopy(INDEX)
    entry = index["skills"][1]  # stock-options: 无 sha256, 改带 size
    body = "# stock-options\n\nChain analysis.\n"
    entry.pop("bytes")
    entry["size"] = len(body.encode())

    _serve(monkeypatch, index, {"stock-options": body})
    out = skillpedia.get_skill("stock-options")
    assert out["content"] == body
    assert out["integrity"]["method"] == "bytes+markdown-format"

    # 长度对不上 (截断/篡改) 拒绝, 且不拿旧缓存充数之外的路径: 清缓存后验。
    (skillpedia.cache_dir() / "skills" / "stock-options.md").unlink()
    _serve(monkeypatch, index, {"stock-options": body + "extra\n"})
    with pytest.raises(skillpedia.SkillpediaIntegrityError):
        skillpedia.get_skill("stock-options")

    # 长度对得上但不是 markdown 文本 (二进制) 同样拒绝。
    binary = b"\x00\x01\x02" + b"x" * (len(body.encode()) - 3)
    _serve(monkeypatch, index, {"stock-options": binary})
    with pytest.raises(skillpedia.SkillpediaIntegrityError):
        skillpedia.get_skill("stock-options")


def test_hash_field_and_malformed_hash_not_downgraded():
    entry = {"slug": "x", "hash": f"sha256:{MD_SHA256}"}
    assert skillpedia._verify_skill_content(entry, MD_WIRE.encode()) == MD.encode()
    with pytest.raises(skillpedia.SkillpediaIntegrityError):
        skillpedia._verify_skill_content(entry, TAMPERED_WIRE.encode())
    # 畸形 hash 直接拒绝, 不降级成只验格式放行。
    with pytest.raises(skillpedia.SkillpediaIntegrityError):
        skillpedia._verify_skill_content({"slug": "x", "sha256": "not-hex"}, MD.encode())


def test_refresh_304_unchanged_keeps_index(skillpedia_env):
    skillpedia.load_index()
    status = skillpedia.refresh_index()
    assert status["unchanged"] is True and status["updated"] is False
    assert status["count"] == 3 and status["checked_at"]
    assert status["stale"] is False


def test_refresh_picks_up_new_skills(skillpedia_env, monkeypatch):
    skillpedia.load_index()
    bigger = copy.deepcopy(INDEX)
    bigger["skills"].append(
        {"slug": "brand-new", "name": "brand-new", "description": "new",
         "category": "misc", "tags": [], "risk": "unreviewed",
         "url": "https://example.test/skills/brand-new/",
         "md": "https://example.test/api/skills/brand-new.md", "bytes": 10})

    def fake_fetch(url, timeout=30.0, etag=None, last_modified=None):
        assert etag == '"v1"'  # 条件请求带上旧 ETag
        return json.dumps(bigger).encode(), {"etag": '"v2"'}, False

    monkeypatch.setattr(skillpedia, "_fetch_full", fake_fetch)
    status = skillpedia.refresh_index()
    assert status["updated"] is True and status["count"] == 4
    out = skillpedia.search("brand-new")
    assert [r["slug"] for r in out["results"]] == ["brand-new"]


def test_refresh_failure_keeps_old_index(skillpedia_env, monkeypatch):
    skillpedia.load_index()

    def dead_fetch(url, timeout=30.0, etag=None, last_modified=None):
        raise OSError("network down")

    monkeypatch.setattr(skillpedia, "_fetch_full", dead_fetch)
    status = skillpedia.refresh_index()
    assert status["stale"] is True and status["count"] == 3
    assert "refresh failed" in status["error"]
    out = skillpedia.search("ffmpeg")
    assert out["results"][0]["slug"] == "video-editing"


def test_search_background_refresh_does_not_block(skillpedia_env, monkeypatch):
    import threading
    import time as _time
    skillpedia.load_index()
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "0")
    gate = threading.Event()

    def slow_fetch(url, timeout=30.0, etag=None, last_modified=None):
        gate.wait(5)
        return b"", {}, True

    monkeypatch.setattr(skillpedia, "_fetch_full", slow_fetch)
    start = _time.time()
    out = skillpedia.search("ffmpeg")
    assert _time.time() - start < 2  # 不等后台刷新
    assert out["results"][0]["slug"] == "video-editing"
    gate.set()
    for _ in range(50):
        if not skillpedia._refresh_state["refreshing"]:
            break
        _time.sleep(0.1)


def test_refresh_endpoint(skillpedia_env):
    client = TestClient(app)
    assert client.post("/skills/refresh").status_code == 401
    headers = {"X-API-Key": "smoke-test-key"}
    r = client.post("/skills/refresh", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 3 and r.json()["checked_at"]
    r = client.get("/skills/status", params={"check": "true"}, headers=headers)
    assert r.status_code == 200 and r.json()["unchanged"] is True
