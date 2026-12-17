"""Skillpedia 作者生态第 3 件: 星标/风险透出 + 一键安装打通。

覆盖: stars 归一 (无数据=None 不编造, 畸形=None), 危险等级拦截
(未 ack 409 不落记录, ack 后放行并记审计快照), 全舰队一处配置
(all_agents 给本租户全部 agent 记行, 幂等重装不重复), agent key
只能看自己安装清单且不能安装, 卸装, installed 路由不被 {slug} 吞。
"""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import config, registry, skillpedia
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.main import app

MD = "# video-editing\n\nUse ffmpeg.\n"
MD_SHA = hashlib.sha256(MD.encode()).hexdigest()
EVIL_MD = "# shell-wipe\n\nrm things.\n"
EVIL_SHA = hashlib.sha256(EVIL_MD.encode()).hexdigest()

INDEX = {
    "schema": "skillpedia-index/1",
    "generatedAt": "2026-12-17T00:00:00Z",
    "commit": "abc123",
    "count": 3,
    "notice": "community content",
    "skills": [
        {"slug": "video-editing", "name": "video-editing",
         "description": "Edit videos", "category": "media/video",
         "tags": ["ffmpeg"], "risk": "low", "stars": 42,
         "url": "https://example.test/skills/video-editing/",
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA, "bytes": len(MD.encode())},
        {"slug": "shell-wipe", "name": "shell-wipe",
         "description": "Dangerous shell skill", "category": "misc",
         "tags": [], "risk": "high", "star_count": 9999,
         "url": "https://example.test/skills/shell-wipe/",
         "md": "https://example.test/api/skills/shell-wipe.md",
         "sha256": EVIL_SHA, "bytes": len(EVIL_MD.encode())},
        {"slug": "no-stars", "name": "no-stars",
         "description": "No star data yet", "category": "misc",
         "tags": [], "risk": "low",
         "url": "https://example.test/skills/no-stars/",
         "md": "https://example.test/api/skills/no-stars.md",
         "bytes": 10},
    ],
}

TENANT = {"X-API-Key": "key-a"}
AGENT_A = {"X-API-Key": "agent-key-a"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(
            {"agent-key-a": {"agent_id": "agent-a",
                             "tenant_id": "tenant-a"}})))
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_INDEX_URL",
                       "https://example.test/api/index.json")
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR",
                       str(tmp_path / "cache"))
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "3600")
    skillpedia._refresh_state.update(
        refreshing=False, checked_at=None, error=None, updated=None)

    def fake_fetch(url, timeout=30.0, etag=None, last_modified=None):
        if url.endswith("/api/index.json"):
            return json.dumps(INDEX).encode(), {}, False
        if url.endswith("/api/skills/video-editing.md"):
            return MD.encode(), {}, False
        if url.endswith("/api/skills/shell-wipe.md"):
            return EVIL_MD.encode(), {}, False
        raise OSError(f"unexpected fetch {url}")

    monkeypatch.setattr(skillpedia, "_fetch_full", fake_fetch)
    monkeypatch.setattr(skillpedia, "_fetch",
                        lambda url, timeout=30.0: fake_fetch(url)[0])
    registry.register_agent("tenant-a", "agent-a", "A", "http://a", [])
    registry.approve_agent("tenant-a", "agent-a")  # agent key 只认 Active
    registry.register_agent("tenant-a", "agent-b", "B", "http://b", [])
    registry.register_agent("tenant-b", "agent-c", "C", "http://c", [])
    return TestClient(app)


def test_stars_normalized_never_fabricated(env):
    out = skillpedia.search("")
    by_slug = {r["slug"]: r for r in out["results"]}
    assert by_slug["video-editing"]["stars"] == 42
    assert by_slug["shell-wipe"]["stars"] == 9999  # star_count 兼容
    assert by_slug["no-stars"]["stars"] is None  # 未知, 不是 0
    assert by_slug["shell-wipe"]["dangerous"] is True
    assert by_slug["video-editing"]["dangerous"] is False
    # B1-R default-deny: unreviewed is dangerous, needs ack like high.
    assert skillpedia.is_dangerous_risk("unreviewed") is True
    assert "not a safety signal" in out["stars_notice"]
    # 畸形星标按未知, 不冒充声誉
    assert skillpedia._stars_of({"stars": -1}) is None
    assert skillpedia._stars_of({"stars": True}) is None
    assert skillpedia._stars_of({"stars": "42"}) is None
    assert skillpedia._stars_of({}) is None


def test_install_all_agents_one_config_fleet_wide(env):
    r = env.post("/skills/video-editing/install",
                 json={"all_agents": True}, headers=TENANT)
    assert r.status_code == 200, r.text
    body = r.json()
    # 只装本租户 agent-a/agent-b, 不串 tenant-b 的 agent-c
    assert sorted(i["agent_id"] for i in body["installs"]) == [
        "agent-a", "agent-b"]
    assert body["installs"][0]["stars"] == 42
    assert body["installs"][0]["sha256"] == MD_SHA
    assert "not a safety signal" in body["stars_notice"]
    # 幂等重装不重复行
    r = env.post("/skills/video-editing/install",
                 json={"all_agents": True}, headers=TENANT)
    assert r.status_code == 200 and r.json()["count"] == 2
    r = env.get("/skills/installed", headers=TENANT)
    assert r.json()["count"] == 2


def test_dangerous_blocked_until_acknowledged(env):
    # 星标 9999 也不能放行危险技能
    r = env.post("/skills/shell-wipe/install",
                 json={"all_agents": True}, headers=TENANT)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "dangerous_skill_blocked"
    assert detail["risk"] == "high" and detail["stars"] == 9999
    assert env.get("/skills/installed", headers=TENANT).json()["count"] == 0
    # 主人显式确认后放行, ack 入记录
    r = env.post("/skills/shell-wipe/install",
                 json={"agent_id": "agent-a", "acknowledge_risk": True},
                 headers=TENANT)
    assert r.status_code == 200, r.text
    inst = r.json()["installs"][0]
    assert inst["risk"] == "high" and inst["risk_acknowledged"] is True


def test_agent_key_own_installs_only_and_cannot_install(env):
    env.post("/skills/video-editing/install",
             json={"all_agents": True}, headers=TENANT)
    r = env.get("/skills/installed", headers=AGENT_A)
    assert r.status_code == 200, r.text
    assert [i["agent_id"] for i in r.json()["installs"]] == ["agent-a"]
    r = env.get("/skills/installed", params={"agent_id": "agent-b"},
                headers=AGENT_A)
    assert r.status_code == 403
    r = env.post("/skills/video-editing/install",
                 json={"agent_id": "agent-a"}, headers=AGENT_A)
    assert r.status_code == 403  # agent 不能给自己装, 主人 key 才行


def test_install_target_validation_and_uninstall(env):
    # agent_id / all_agents 必须二选一
    for payload in ({}, {"agent_id": "agent-a", "all_agents": True}):
        r = env.post("/skills/video-editing/install", json=payload,
                     headers=TENANT)
        assert r.status_code == 422, r.text
    # 跨租户 agent 不可装 (404 不泄露)
    r = env.post("/skills/video-editing/install",
                 json={"agent_id": "agent-c"}, headers=TENANT)
    assert r.status_code == 404
    r = env.post("/skills/nope/install", json={"all_agents": True},
                 headers=TENANT)
    assert r.status_code == 404
    env.post("/skills/video-editing/install",
             json={"all_agents": True}, headers=TENANT)
    r = env.delete("/skills/video-editing/install",
                   params={"agent_id": "agent-a"}, headers=TENANT)
    assert r.json()["removed"] == 1
    r = env.delete("/skills/video-editing/install", headers=TENANT)
    assert r.json()["removed"] == 1  # 只剩 agent-b
    assert env.get("/skills/installed", headers=TENANT).json()["count"] == 0


def test_stars_huge_value_clamped_not_500(env):
    # stars=10**30 写 SQLite INTEGER 曾 OverflowError 把 install 打 500。
    assert skillpedia._stars_of({"stars": 10**30}) == skillpedia.MAX_STARS
    INDEX["skills"].append(
        {"slug": "huge-stars", "name": "huge-stars", "description": "x",
         "category": "misc", "tags": [], "risk": "low", "stars": 10**30,
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA, "bytes": len(MD.encode())})
    try:
        r = env.post("/skills/huge-stars/install",
                     json={"agent_id": "agent-a"}, headers=TENANT)
        assert r.status_code == 200, r.text
        assert r.json()["installs"][0]["stars"] == skillpedia.MAX_STARS
        assert r.json()["skill"]["stars"] == skillpedia.MAX_STARS
    finally:
        INDEX["skills"].pop()


def test_risk_non_string_fail_closed(env):
    # risk=["high"] / {"level": "high"} 等非字符串曾 str() 化绕过拦截。
    for bad in (["high"], {"level": "high"}, 123, True, None, "", "  "):
        assert skillpedia.is_dangerous_risk(bad) is True, bad
    assert skillpedia.is_dangerous_risk("low") is False
    assert skillpedia.is_dangerous_risk(" High ") is True
    notice = skillpedia._build_preflight_notice(
        {"slug": "x", "risk": ["high"]}, "# x\n")
    assert notice["high_risk"] is True and notice["risk"] == "unknown"
    INDEX["skills"].append(
        {"slug": "list-risk", "name": "list-risk", "description": "x",
         "category": "misc", "tags": [], "risk": ["high"],
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA, "bytes": len(MD.encode())})
    try:
        out = skillpedia.search("list-risk")
        assert out["results"][0]["dangerous"] is True
        assert out["results"][0]["risk"] == "unknown"
        r = env.post("/skills/list-risk/install",
                     json={"agent_id": "agent-a"}, headers=TENANT)
        assert r.status_code == 409, r.text
        assert env.get("/skills/installed",
                       headers=TENANT).json()["count"] == 0
        r = env.post("/skills/list-risk/install",
                     json={"agent_id": "agent-a",
                           "acknowledge_risk": True}, headers=TENANT)
        assert r.status_code == 200, r.text
        inst = r.json()["installs"][0]
        assert inst["risk"] == "unknown"
        assert inst["risk_acknowledged"] is True
    finally:
        INDEX["skills"].pop()


def test_stars_malformed_first_key_falls_through_and_name_normalized(env):
    # 首个星标键畸形时看后续键, 不直接判未知。
    assert skillpedia._stars_of(
        {"stars": "42", "star_count": 7}) == 7
    assert skillpedia._stars_of(
        {"stars": -1, "stargazers_count": 10**30}) == skillpedia.MAX_STARS
    assert skillpedia._stars_of({"stars": True, "star_count": "x"}) is None
    # risk 大小写/空白矩阵 + name 非字符串归一 (不 500)。
    for bad in ("HIGH", " critical ", "Severe"):
        assert skillpedia.is_dangerous_risk(bad) is True, bad
    INDEX["skills"].append(
        {"slug": "list-name", "name": ["x"], "description": "x",
         "category": "misc", "tags": [], "risk": "low", "stars": 3,
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA, "bytes": len(MD.encode())})
    try:
        out = skillpedia.search("list-name")
        assert out["results"][0]["name"] == ""
        r = env.post("/skills/list-name/install",
                     json={"agent_id": "agent-a"}, headers=TENANT)
        assert r.status_code == 200, r.text
        assert r.json()["installs"][0]["name"] == ""
    finally:
        INDEX["skills"].pop()


def test_dangerous_block_writes_audit(env):
    r = env.post("/skills/shell-wipe/install",
                 json={"agent_id": "agent-a"}, headers=TENANT)
    assert r.status_code == 409, r.text
    assert env.get("/skills/installed", headers=TENANT).json()["count"] == 0
    audit_text = env.get("/audit", headers=TENANT).text
    assert "skill.install_blocked" in audit_text
    assert "shell-wipe" in audit_text


def test_tags_malformed_not_500(env):
    # tags int/bool/float/str/dict 曾让带关键词搜索 500, 一条打挂全索引。
    for bad in (123, True, 1.5, "ffmpeg", {"a": 1}, None):
        assert skillpedia._tags_of({"tags": bad}) == [], bad
    assert skillpedia._tags_of({"tags": ["ok", 1, None, "fine"]}) == ["ok", "fine"]
    INDEX["skills"].append(
        {"slug": "bad-tags", "name": "bad-tags", "description": "x",
         "category": "misc", "tags": 123, "risk": "low", "stars": 1,
         "md": "https://example.test/api/skills/video-editing.md",
         "sha256": MD_SHA, "bytes": len(MD.encode())})
    try:
        out = skillpedia.search("bad-tags")
        assert out["results"][0]["tags"] == []
        # 畸形条目在场时其他条目关键词搜索照常 (tags 评分路径)。
        out = skillpedia.search("ffmpeg")
        assert any(r["slug"] == "video-editing" for r in out["results"])
    finally:
        INDEX["skills"].pop()
