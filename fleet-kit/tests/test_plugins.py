"""插件生态第一期: 打包格式校验 + 全生命周期。

覆盖: manifest 校验 fail-closed (路径穿越/env 带值/未知钩子事件/
连接器带凭证), 未知字段忽略加 warnings, high 风险 (钩子/MCP
command) 未 ack 403 不落记录、ack 后装完默认停用、换版本须重新
ack, 降级默认 409, 启用/停用/卸载, 更新检查 advisory, agent key
不能写、租户隔离。
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import config, registry
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.main import app

TENANT = {"X-API-Key": "key-a"}
TENANT_B = {"X-API-Key": "key-b"}
AGENT_A = {"X-API-Key": "agent-key-a"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})))
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(
            {"agent-key-a": {"agent_id": "agent-a",
                             "tenant_id": "tenant-a"}})))
    registry.register_agent("tenant-a", "agent-a", "A", "http://a", [])
    registry.approve_agent("tenant-a", "agent-a")  # agent key 只认 Active


def manifest(**over):
    m = {
        "name": "demo-plugin", "version": "1.0.0",
        "description": "Demo", "author": {"name": "zixwei"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo-remote": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"},
    }
    m.update(over)
    return m


def install(client, m, headers=TENANT, **kw):
    return client.post("/plugins/install",
                       json={"manifest": m, **kw}, headers=headers)


def test_install_enable_disable_uninstall():
    with TestClient(app) as client:
        r = install(client, manifest())
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["risk"] == "low" and body["enabled"] is False
        assert body["manifest_sha256"]
        r = client.post("/plugins/demo-plugin/enable", headers=TENANT)
        assert r.json()["enabled"] is True
        r = client.post("/plugins/demo-plugin/disable", headers=TENANT)
        assert r.json()["enabled"] is False
        r = client.get("/plugins", headers=AGENT_A)
        assert [p["plugin_id"] for p in r.json()["plugins"]] == ["demo-plugin"]
        r = client.delete("/plugins/demo-plugin", headers=TENANT)
        assert r.json()["uninstalled"] is True
        assert client.get("/plugins", headers=TENANT).json()["plugins"] == []
        assert client.delete(
            "/plugins/demo-plugin", headers=TENANT).status_code == 404


def test_high_risk_needs_ack_per_version_and_defaults_disabled():
    hooked = manifest(hooks={"Stop": [{"command": "echo hi"}]})
    with TestClient(app) as client:
        assert install(client, hooked).status_code == 403
        assert client.get("/plugins", headers=TENANT).json()["plugins"] == []
        r = install(client, hooked, acknowledge_risk=True)
        assert r.status_code == 201, r.text
        assert r.json()["risk"] == "high"
        assert r.json()["enabled"] is False
        # 同版本重装 ack 延续; 换版本须重新 ack。
        assert install(client, hooked).status_code == 201
        v2 = manifest(version="1.1.0",
                      hooks={"Stop": [{"command": "echo hi"}]})
        assert install(client, v2).status_code == 403
        assert install(client, v2, acknowledge_risk=True).status_code == 201


def test_mcp_command_is_high_risk_url_is_low():
    cmd = manifest(mcpServers={"local": {"command": "npx",
                                         "args": ["-y", "srv"],
                                         "env": ["API_TOKEN"]}})
    with TestClient(app) as client:
        assert install(client, cmd).status_code == 403


def test_manifest_validation_fail_closed():
    bad = [
        manifest(name="Bad Name"),
        manifest(version="1.0"),
        manifest(skills=["../escape"]),
        manifest(skills=["/abs/path"]),
        manifest(mcpServers={"x": {"command": "run",
                                   "env": ["KEY=value"]}}),
        manifest(mcpServers={"x": {"url": "http://example.test/mcp"}}),
        manifest(hooks={"OnBoot": [{"command": "x"}]}),
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                              "token": "leak"}]),
        manifest(connectors=[{"id": "slack", "auth": "password"}]),
    ]
    with TestClient(app) as client:
        for m in bad:
            assert install(client, m).status_code == 400, m


def test_unknown_fields_ignored_with_warning():
    with TestClient(app) as client:
        r = install(client, manifest(futureCodexField={"x": 1}))
        assert r.status_code == 201, r.text
        assert any("futureCodexField" in w for w in r.json()["warnings"])


def test_downgrade_refused_unless_forced():
    with TestClient(app) as client:
        assert install(client, manifest(version="2.0.0")).status_code == 201
        assert install(client, manifest(version="1.0.0")).status_code == 409
        r = install(client, manifest(version="1.0.0"), allow_downgrade=True)
        assert r.status_code == 201
        assert r.json()["version"] == "1.0.0"


def test_update_check_advisory():
    with TestClient(app) as client:
        install(client, manifest(version="1.0.0"))
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "1.2.0"}, headers=TENANT)
        assert r.json()["update_available"] is True
        assert r.json()["advisory"] is True
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "1.0.0"}, headers=TENANT)
        assert r.json()["update_available"] is False
        r = client.post("/plugins/nope/update-check",
                        json={"latest_version": "1.0.0"}, headers=TENANT)
        assert r.status_code == 404


def test_agent_key_cannot_write_and_tenant_isolation():
    with TestClient(app) as client:
        assert install(client, manifest(), headers=AGENT_A).status_code == 403
        install(client, manifest())
        assert client.post("/plugins/demo-plugin/enable",
                           headers=AGENT_A).status_code == 403
        assert client.delete("/plugins/demo-plugin",
                             headers=AGENT_A).status_code == 403
        # 另一租户看不见, 也删不掉。
        assert client.get("/plugins", headers=TENANT_B).json()["plugins"] == []
        assert client.delete("/plugins/demo-plugin",
                             headers=TENANT_B).status_code == 404


def test_wuse_b2_update_check_int_version_400():
    with TestClient(app) as client:
        install(client, manifest())
        for bad in (123, 1.2, None, True, ["1.0.0"]):
            r = client.post("/plugins/demo-plugin/update-check",
                            json={"latest_version": bad}, headers=TENANT)
            assert r.status_code == 400, bad


def test_wuse_b3_same_version_changed_package_reack_and_disabled():
    hooked = manifest(hooks={"Stop": [{"command": "echo hi"}]})
    with TestClient(app) as client:
        assert install(client, hooked,
                       acknowledge_risk=True).status_code == 201
        client.post("/plugins/demo-plugin/enable", headers=TENANT)
        # identical reinstall keeps ack + enabled
        r = install(client, hooked)
        assert r.status_code == 201 and r.json()["enabled"] is True
        # same version, changed package: ack no longer carries
        changed = manifest(hooks={"Stop": [{"command": "echo bye"}]})
        assert install(client, changed).status_code == 403
        r = install(client, changed, acknowledge_risk=True)
        assert r.status_code == 201 and r.json()["enabled"] is False


def test_wuse_b4_credentials_never_persisted_or_echoed():
    bad = [
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                              "apiKey": "leak"}]),
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                              "credentials": {"x": 1}}]),
        manifest(mcpServers={"x": {"url": "https://example.test/mcp",
                                   "token": "leak"}}),
        manifest(apps=[{"id": "slack", "auth": "oauth",
                        "token": "leak"}], connectors=[]),
        manifest(password="leak"),
    ]
    with TestClient(app) as client:
        for m in bad:
            assert install(client, m).status_code == 400, m
        # unknown/nested extra fields are stripped, not stored
        r = install(client, manifest(
            futureField={"nested": "x"},
            connectors=[{"id": "slack", "auth": "oauth",
                         "display": "Slack"}],
            mcpServers={"x": {"url": "https://example.test/mcp",
                              "note": "hi"}}))
        assert r.status_code == 201, r.text
        stored = r.json()["manifest"]
        assert "futureField" not in stored
        assert stored["connectors"] == [{"id": "slack", "auth": "oauth"}]
        assert stored["mcpServers"] == {
            "x": {"url": "https://example.test/mcp"}}
        listed = client.get("/plugins", headers=AGENT_A).json()["plugins"]
        assert "futureField" not in listed[0]["manifest"]


def test_wuse_b5_prerelease_numeric_compare():
    with TestClient(app) as client:
        assert install(client, manifest(
            version="1.0.0-alpha.10")).status_code == 201
        # alpha.2 < alpha.10 numerically: downgrade refused
        assert install(client, manifest(
            version="1.0.0-alpha.2")).status_code == 409
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "1.0.0-alpha.2"},
                        headers=TENANT)
        assert r.json()["update_available"] is False


def test_wuse_b6_falsy_wrong_types_400():
    bad = [
        manifest(skills={}), manifest(skills="skills/demo"),
        manifest(hooks=[]), manifest(hooks="Stop"),
        manifest(mcpServers=[]), manifest(connectors={}),
        manifest(connectors="slack"), manifest(author=[]),
        manifest(interface=[]), manifest(keywords={}),
        manifest(skills=None), manifest(hooks=None),
        manifest(mcpServers={"x": {"command": "run", "args": {}}}),
        manifest(mcpServers={"x": {"command": "run", "env": {}}}),
        manifest(mcpServers={"x": {"command": "run",
                                   "url": "https://example.test/mcp"}}),
    ]
    with TestClient(app) as client:
        for m in bad:
            assert install(client, m).status_code == 400, m
