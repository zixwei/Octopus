"""插件生态第一期: 打包格式校验 + 全生命周期。

覆盖: manifest 校验 fail-closed (路径穿越/env 带值/未知钩子事件/
连接器带凭证), 未知字段忽略加 warnings, high 风险 (钩子/MCP
command) 未 ack 403 不落记录、ack 后装完默认停用、换版本须重新
ack, 降级默认 409, 启用/停用/卸载, 更新检查 advisory, agent key
不能写、租户隔离。

Format-whitelist design v2.3: rejection only from field-format
violation, exact credential label bound to a literal, or
strong-form credential value. Semantic name judgment retired;
format-boundary matrix in test_plugins_format_matrix.py.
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


def test_update_check_readonly_agent_key_allowed_writes_still_403():
    # Unified caliber (docs/plugins.md + router docstring): writes
    # (install/enable/disable/uninstall) are tenant-admin only, while
    # listing and the advisory update-check are read-only and open to
    # any key in the tenant, including a registered Active agent key.
    with TestClient(app) as client:
        install(client, manifest(version="1.0.0"))
        client.post("/plugins/demo-plugin/enable", headers=TENANT)
        before = client.get("/plugins", headers=TENANT).json()["plugins"]
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "1.2.0"}, headers=AGENT_A)
        assert r.status_code == 200, r.text
        assert r.json()["advisory"] is True
        assert r.json()["update_available"] is True
        assert r.json()["installed_version"] == "1.0.0"
        # Read-only: install state (version/enabled/manifest) unchanged.
        after = client.get("/plugins", headers=TENANT).json()["plugins"]
        assert after == before
        # Agent key still cannot write, disable included.
        assert client.post("/plugins/demo-plugin/disable",
                           headers=AGENT_A).status_code == 403
        assert client.post("/plugins/demo-plugin/enable",
                           headers=AGENT_A).status_code == 403
        assert client.delete("/plugins/demo-plugin",
                             headers=AGENT_A).status_code == 403
        # Cross-tenant update-check is 404, no key is 401.
        assert client.post("/plugins/demo-plugin/update-check",
                           json={"latest_version": "1.2.0"},
                           headers=TENANT_B).status_code == 404
        assert client.post("/plugins/demo-plugin/update-check",
                           json={"latest_version": "1.2.0"}
                           ).status_code == 401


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
                              "credentials": {"x": "leak"}}]),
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


# ------------------------------------------------------------------
# wuse round-2 matrix (review 6397514444 B4-R/B6-R + secondary),
# sibling variants, and the legitimate zero-false-block set.
# Credential values below are synthetic test shapes, split so no
# literal key-shaped string sits in the repo.
# ------------------------------------------------------------------
_SK = "sk-" + "live1234567890abcd"
_BEARER = "abc123tokenvalue"


def _assert_all_400(client, bad, **kw):
    for m in bad:
        r = install(client, m, **kw)
        if r.status_code != 400:
            print("BAD-PASS", json.dumps(m))
        assert r.status_code == 400, (m, r.text)
    assert client.get("/plugins", headers=TENANT).json()["plugins"] == []


def test_wuse_b4r_named_credential_values_400():
    bad = [
        # (a) mcp url userinfo
        manifest(mcpServers={"x": {
            "url": "https://user:pass123@example.test/mcp"}}),
        # (b) hooks command Bearer
        manifest(hooks={"Stop": [{"command":
                 f"curl -H 'Authorization: Bearer {_BEARER}'"}]}),
        # (c) mcp args --api-key=
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["--api-key=leak12345"]}}),
        # (d) description sk- shape
        manifest(description=f"demo key {_SK} inside"),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        # nothing persisted, so an agent key reads an empty list
        assert client.get(
            "/plugins", headers=AGENT_A).json()["plugins"] == []




def test_wuse_b6r_connector_id_and_strict_types_400():
    bad = [
        manifest(connectors=[{"id": 123, "auth": "oauth"}]),
        manifest(connectors=[{"id": 1.5, "auth": "oauth"}]),
        manifest(connectors=[{"id": True, "auth": "oauth"}]),
        manifest(connectors=[{"id": None, "auth": "oauth"}]),
        manifest(connectors=[{"id": ["slack"], "auth": "oauth"}]),
        manifest(connectors=[{"id": {"x": 1}, "auth": "oauth"}]),
        manifest(connectors=[{"id": "", "auth": "oauth"}]),
        manifest(connectors=[{"auth": "oauth"}]),
        manifest(connectors=["slack"]),
        manifest(connectors=[{"id": "slack", "auth": ["oauth"]}]),
        manifest(connectors=[{"id": "slack", "auth": {"x": 1}}]),
        manifest(connectors=[{"id": "slack", "auth": 1}]),
        manifest(connectors=[{"id": "slack", "auth": None}]),
        manifest(connectors=[{"id": "slack", "auth": True}]),
        manifest(connectors=[{"id": "slack"}, {"id": "slack"}]),
        # apps alias fully validated even when connectors wins
        manifest(apps=[{"id": 123, "auth": "oauth"}]),
        manifest(apps=["slack"]),
        manifest(apps=[{"id": "slack", "auth": ["oauth"]}]),
        manifest(apps=[{"id": "slack", "token": "leak"}]),
        # empty / wrong-typed commands and text fields
        manifest(mcpServers={"x": {"command": ""}}),
        manifest(mcpServers={"x": {"command": "   "}}),
        manifest(mcpServers={"x": {"command": None}}),
        manifest(mcpServers={"x": {"command": 123}}),
        manifest(hooks={"Stop": [{"command": ""}]}),
        manifest(hooks={"Stop": [{"command": "  "}]}),
        manifest(hooks={"Stop": [{"command": None}]}),
        manifest(hooks={"Stop": [{"command": 123}]}),
        manifest(hooks={"Stop": ["echo hi"]}),
        manifest(description=None),
        manifest(description=123),
        manifest(description=["Demo"]),
        manifest(homepage=None),
        manifest(repository=None),
        manifest(license=None),
        manifest(name=None),
        manifest(name=123),
        manifest(version=None),
        manifest(version=1.0),
        manifest(version=["1.0.0"]),
        manifest(author={"name": None}),
        manifest(author={"name": 123}),
        manifest(author={"email": "not-an-email"}),
        manifest(interface={"displayName": None}),
        manifest(interface={"displayName": 123}),
        manifest(keywords=[None]),
        manifest(keywords=[123]),
        manifest(keywords=[""]),
        manifest(skills=[None]),
        manifest(skills=[123]),
        manifest(mcpServers={"x": {"command": "npx", "args": [None]}}),
        manifest(mcpServers={"x": {"command": "npx", "args": [123]}}),
        manifest(mcpServers={"x": {"command": "npx", "env": [None]}}),
        manifest(interface={"capabilities": {"x": 1}}),
        manifest(interface={"capabilities": [123]}),
        manifest(interface={"capabilities": [""]}),
        manifest(interface={"defaultPrompt": {"x": 1}}),
        manifest(interface={"defaultPrompt": [123]}),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)


def test_wuse_secondary_semver_url_skills():
    with TestClient(app) as client:
        install(client, manifest())
        for bad in ("1.0.0-01", "1.0.0-alpha..1", "1.0.0-..",
                    "v1.0.0", "01.0.0", "1.0", "1.0.0-", "1.0.0+",
                    "1.0.0-alpha.", "9" * 100 + ".0.0", "", None,
                    123, 1.5, True, ["1.0.0"], {"v": "1.0.0"}):
            r = client.post("/plugins/demo-plugin/update-check",
                            json={"latest_version": bad}, headers=TENANT)
            assert r.status_code == 400, bad
        r = client.post("/plugins/demo-plugin/update-check",
                        json={}, headers=TENANT)
        assert r.status_code == 400
        for good in ("1.0.0-alpha.1", "1.0.0+build.01", "0.0.0",
                     "2.0.0-rc.1+exp.sha.5114f85"):
            r = client.post("/plugins/demo-plugin/update-check",
                            json={"latest_version": good}, headers=TENANT)
            assert r.status_code == 200, good
    # uppercase scheme is legitimate, normalized to lowercase
    with TestClient(app) as client:
        r = install(client, manifest(mcpServers={
            "x": {"url": "HTTPS://EXAMPLE.test/mcp"}}))
        assert r.status_code == 201, r.text
        assert r.json()["manifest"]["mcpServers"]["x"]["url"] == \
            "https://example.test/mcp"
    bad = [
        manifest(skills=["https://evil.test/x"]),
        manifest(skills=["data:text/plain,hi"]),
        manifest(skills=["%2e%2e/escape"]),
        manifest(skills=["skills/%2e%2e/escape"]),
        manifest(skills=["..%2fescape"]),
        manifest(skills=["skills\\demo"]),
        manifest(skills=["~/demo"]),
        manifest(version="1.0.0-01"),
        manifest(version="1.0.0-alpha..1"),
    ]
    with TestClient(app) as client:
        client.delete("/plugins/demo-plugin", headers=TENANT)
        _assert_all_400(client, bad)


def test_wuse_legitimate_zero_false_block():
    legit = manifest(
        description=("Bearer authentication with api_key auth; "
                     "token: required, secret management in the "
                     "Hub vault. Requests include Authorization: "
                     "Bearer <token> header."),
        homepage="http://example.test/demo",
        repository="git@github.com:you/demo-plugin.git",
        author={"name": "you", "email": "you@example.test",
                "url": "https://example.test/you"},
        license="MIT",
        keywords=["api-key", "token", "auth", "demo"],
        skills=["./skills/demo", "skills/other"],
        mcpServers={
            "remote": {"url": "HTTPS://example.test/mcp"},
            "local": {"command": "npx",
                      "args": ["-y", "demo-mcp@1.0.0",
                               "--api-key", "${API_KEY}",
                               "--token", "$TOKEN",
                               "-H", "Authorization: Bearer ${TOKEN}",
                               "--verbose", "--flag=value"],
                      "env": ["DEMO_API_TOKEN", "API_KEY"]},
        },
        connectors=[{"id": "123", "auth": "api_key"},
                    {"id": "slack", "auth": "oauth"}],
        hooks={"Stop": [{"command": "echo done && ls -la"}]},
        interface={"displayName": "Demo", "category": "tools",
                   "websiteURL": "https://example.test/demo",
                   "logo": "assets/logo.png",
                   "composerIcon": "https://example.test/icon.png",
                   "capabilities": ["token-count", "search"],
                   "defaultPrompt": ["Summarize my token usage"]},
        futureField={"tokenCount": 5, "secretName": "demo"},
    )
    with TestClient(app) as client:
        r = install(client, legit, acknowledge_risk=True,
                    source="https://example.test/plugins/demo")
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["risk"] == "high" and body["enabled"] is False
        assert any("futureField" in w for w in body["warnings"])
        listed = client.get("/plugins", headers=AGENT_A).json()
        assert listed["plugins"][0]["plugin_id"] == "demo-plugin"
        # placeholder documentation prose is legitimate
        r = install(client, manifest(
            version="1.0.1",
            description=("Set api_key=<your-key> or "
                         "token=${TOKEN}; Basic authentication "
                         "supported, tokenCount=5")),
            acknowledge_risk=True)
        assert r.status_code == 201, r.text
        # ssh repository + bare homepage + build metadata version
        r = install(client, manifest(
            version="1.0.2+build.01",
            repository="ssh://git@github.com/you/demo.git",
            homepage="https://example.test/demo"), acknowledge_risk=True)
        assert r.status_code == 201, r.text


def test_wuse_poisoned_row_degrades_not_500_not_echo():
    with TestClient(app) as client:
        install(client, manifest())
        poisoned = [
            "not json {",
            b"\x00\x01blob",
            json.dumps(["a", "list"]),
            json.dumps({"name": "demo-plugin", "version": "1.0.0",
                        "description": _SK, "extra": "x"}),
        ]
        for raw in poisoned:
            with db.connect() as conn:
                conn.execute(
                    "UPDATE plugin_installs SET manifest_json=?,"
                    " source=? WHERE plugin_id='demo-plugin'",
                    (raw, _SK))
                conn.commit()
            r = client.get("/plugins", headers=AGENT_A)
            assert r.status_code == 200, r.text
            assert _SK not in r.text
            row = r.json()["plugins"][0]
            assert row["manifest"] == {}
            assert row["manifest_corrupt"] is True
            assert row["source"] == ""
        # enable still answers degraded, uninstall recovers the row
        r = client.post("/plugins/demo-plugin/enable", headers=TENANT)
        assert r.status_code == 200 and r.json()["manifest"] == {}
        assert client.delete(
            "/plugins/demo-plugin", headers=TENANT).status_code == 200
        # poisoned version: fail-closed 400, uninstall recovers
        install(client, manifest())
        with db.connect() as conn:
            conn.execute(
                "UPDATE plugin_installs SET version='not-semver'"
                " WHERE plugin_id='demo-plugin'")
            conn.commit()
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "2.0.0"}, headers=TENANT)
        assert r.status_code == 400
        assert install(client, manifest()).status_code == 400
        assert client.delete(
            "/plugins/demo-plugin", headers=TENANT).status_code == 200




# --- guse head 66283c2 matrix, kept in the merge (union) ---
def test_wuse_b4r_credential_values_rejected_not_persisted():
    # value layer: innocent fields carrying credential values must
    # 400 at normalization and never reach storage / agent echo.
    bad = [
        manifest(mcpServers={"x": {
            "url": "https://user:s3cretpass@example.test/mcp"}}),
        manifest(mcpServers={"x": {
            "url": "https://tokvalue123@example.test/mcp"}}),
        manifest(hooks={"Stop": [{"command":
            "curl -H 'Authorization: Bearer abc123def456ghi789' "
            "https://example.test"}]}),
        manifest(mcpServers={"x": {"command": "npx",
                                   "args": ["--api-key=abc123def456"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                                   "args": ["--api-key",
                                            "abc123def456"]}}),
        manifest(description="key is sk-proj-abcdefghijklmnop1234"),
        manifest(keywords=["sk-abcdefghijklmnop1234"]),
        # siblings: other fields, other shapes, same choke point
        manifest(homepage="https://user:pass1234@example.test/"),
        manifest(mcpServers={"x": {
            "url": "https://example.test/mcp?api_key=abc123def456"}}),
        manifest(hooks={"Stop": [{"command":
            "API_TOKEN=abc123def456 run.sh"}]}),
        manifest(hooks={"Stop": [{"command":
            "curl -u admin:pass1234 https://example.test"}]}),
        manifest(interface={
            "longDescription": "sk-ant-abcdefghijklmnop1234"}),
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                              "x-api-key": "leak"}]),
    ]
    with TestClient(app) as client:
        for m in bad:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 400, m
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        # source is stored/echoed too: same scan
        r = install(client, manifest(),
                    source="https://user:pass1234@example.test/x")
        assert r.status_code == 400


def test_wuse_b4r_legit_manifests_zero_false_positive():
    good = [
        manifest(description="Supports Bearer authentication and "
                             "OAuth token-based login; passwordless "
                             "secret management via the Hub vault"),
        manifest(hooks={"Stop": [{"command":
            'curl -H "Authorization: Bearer $DEMO_TOKEN" '
            "https://example.test/hook"}]}),
        manifest(mcpServers={"x": {
            "command": "npx",
            "args": ["--api-key", "${DEMO_API_KEY}", "--port", "8080"],
            "env": ["DEMO_API_KEY"]}}),
        manifest(homepage="https://example.test/@zixwei?ref=docs",
                 repository="git@github.com:you/demo-plugin.git",
                 keywords=["token", "auth", "sklearn"]),
        manifest(mcpServers={"x": {"url": "HTTPS://example.test/mcp"}}),
    ]
    with TestClient(app) as client:
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b6r_connector_id_and_auth_strict_types():
    bad = [
        manifest(connectors=[{"id": 123}]),
        manifest(connectors=[{"id": 1.5}]),
        manifest(connectors=[{"id": True}]),
        manifest(connectors=[{"id": None}]),
        manifest(connectors=[{"id": ["slack"]}]),
        manifest(connectors=[{"id": {"x": 1}}]),
        manifest(connectors=[{"auth": "oauth"}]),
        manifest(connectors=[{"id": "slack", "auth": []}]),
        manifest(connectors=[{"id": "slack", "auth": {}}]),
        manifest(connectors=[{"id": "slack", "auth": 1}]),
        manifest(connectors=[{"id": "slack", "auth": None}]),
        manifest(connectors=[], apps=[{"id": 123}]),
        manifest(connectors=["slack"]),
    ]
    with TestClient(app) as client:
        for m in bad:
            assert install(client, m).status_code == 400, m
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}


def test_wuse_minor_items():
    bad = [
        manifest(version="1.0.0-01"),
        manifest(version="1.0.0-alpha..1"),
        manifest(version="1.0.0-.."),
        manifest(mcpServers={"x": {"command": "   "}}),
        manifest(hooks={"Stop": [{"command": ""}]}),
        manifest(skills=["https://evil.test/x"]),
        manifest(homepage="javascript:alert(1)"),
        manifest(author={"name": "a", "url": "data:text/html,x"}),
        manifest(interface={"websiteURL": "javascript:alert(1)"}),
        manifest(description=None),
        manifest(author={"name": None}),
    ]
    with TestClient(app) as client:
        for m in bad:
            assert install(client, m, acknowledge_risk=True
                           ).status_code == 400, m
        for v in ("1.0.0-0.3.7", "1.0.0-alpha.1", "1.0.0+build.01"):
            r = install(client, manifest(version=v))
            assert r.status_code == 201, (v, r.text)
        # huge-digit version via update-check: 400, never 500
        r = client.post("/plugins/demo-plugin/update-check",
                        json={"latest_version": "9" * 5000 + ".0.0"},
                        headers=TENANT)
        assert r.status_code == 400


def test_wuse_poisoned_row_degrades_alone():
    with TestClient(app) as client:
        assert install(client, manifest()).status_code == 201
        with db.connect() as conn:
            conn.execute(
                "UPDATE plugin_installs SET manifest_json=? "
                "WHERE plugin_id='demo-plugin'", (b"\xff\xfe broken",))
            conn.commit()
        r = client.get("/plugins", headers=AGENT_A)
        assert r.status_code == 200, r.text
        row = r.json()["plugins"][0]
        assert row["manifest"] == {} and row["manifest_corrupt"] is True
        assert client.delete(
            "/plugins/demo-plugin", headers=TENANT).status_code == 200



def test_wuse_b4r3_query_uattached_authname_and_legit_refs():
    # B4-R3a: session-class query/fragment keys judged by the same
    # name layer as assignments, in mcp url and prose URLs alike.
    bad = []
    for key in ("session_token", "sessionid", "sid", "jwt",
                "bearer", "session", "auth"):
        bad.append(manifest(mcpServers={"x": {
            "url": f"https://example.test/mcp?{key}=abc123def456"}}))
        bad.append(manifest(
            description=f"Docs https://example.test/x?{key}="
                        "abc123def456"))
    bad.append(manifest(homepage="https://example.test/cb"
                                 "#session_token=abc123def456"))
    # B4-R3b: curl -u attached form, command string and args element.
    bad.append(manifest(hooks={"Stop": [{"command":
        "curl -uadmin:pass1234 https://example.test"}]}))
    bad.append(manifest(mcpServers={"x": {
        "command": "curl", "args": ["-uadmin:pass1234"]}}))
    # B4-R3c: auth single-segment and space-separated names.
    bad.append(manifest(description="auth: abc123def456"))
    bad.append(manifest(keywords=["api key: abc123def456"]))
    bad.append(manifest(description="session token: abc123def456"))
    # minors m1/m2: prose short/pure-alpha Bearer, bare user:pass@host.
    bad.append(manifest(description="Bearer abc12345"))
    bad.append(manifest(description="Bearer abc123"))
    bad.append(manifest(description="Bearer abcdefghijklmnopqrst"))
    bad.append(manifest(hooks={"Stop": [{"command":
        "deploy admin:pass1234@example.test"}]}))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        # B4-R3d: file/env references and prose policy lines are
        # the recommended credential-free forms, zero false block.
        good = [
            manifest(mcpServers={"x": {"command": "npx", "args": [
                "--api-key-file", "/run/secrets/key",
                "--token-file=/run/secrets/t",
                "--password-file", "/run/secrets/p",
                "--secret-file", "/run/secrets/s",
                "--api-key-env", "DEMO_KEY",
                "--token-env", "DEMO_TOKEN"]}}),
            manifest(hooks={"Stop": [{"command":
                "run --token-file /run/secrets/t"}]}),
            manifest(description="api_key_file: /path/to/key; "
                                 "token_file: /path; password: "
                                 "minimum 12 characters; token: "
                                 "rotate monthly; session: timeout "
                                 "30 minutes; pass --api-key at "
                                 "runtime; auth: oauth"),
            manifest(repository="ssh://hg@example.test/repo.git"),
            manifest(homepage="https://example.test/login?auth=login"),
            manifest(homepage="https://example.test/x?ref=docs"
                              "&page=2"),
        ]
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)









# ------------------------------------------------------------------
# Decision A matrix (owner 2026-12-18, supersedes the round-6..8
# enumeration matrices): two layers only.
#   Layer 1 strong form: known vendor shapes, JWT, private key,
#     webhook, userinfo, Bearer/header binding, card/SSN/IBAN
#     shapes, high-entropy strings -- refuse under any name.
#   Layer 2 explicit binding: a core credential subject bound to
#     a concrete value (JSON key / assignment / query / flag).
# Descriptive English ambiguity (vendor / biometric / identity /
# place / payment word + code/key/number, loanwords) passes with
# an ordinary value and is recorded as a known limitation; the
# same name with a strong-form value still refuses by layer 1.
# ------------------------------------------------------------------
def _a_strong_values():
    import random
    import string
    rng = random.Random(322)
    entropy = []
    for _ in range(12):
        chars = ([rng.choice(string.ascii_uppercase)
                  for _ in range(10)]
                 + [rng.choice(string.ascii_lowercase)
                    for _ in range(12)]
                 + [rng.choice(string.digits) for _ in range(10)])
        rng.shuffle(chars)
        entropy.append("".join(chars))
    card = "4111" + "1111" + "1111" + "1111"
    return [
        "sk-" + "live1234567890abcd",
        "sk-ant-" + "api03abcdefgh12345678",
        "gh" + "p_" + "a" * 36,
        "github" + "_pat_" + "b" * 36,
        "glpat-" + "abcdefgh12345678",
        "xox" + "b-1234567890-abcdefghij",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "AIza" + "SyA1234567890abcdefghijklmnopqrstu",
        "ya29." + "abcdefgh1234567890",
        "hf_" + "abcdefgh1234567890abcd",
        "npm_" + "abcdefgh1234567890abcd",
        "whsec_" + "abcdefgh12345678",
        "sk" + "_live_" + "abcdefgh12345678",
        "SG." + "abcdefgh12345678" + "." + "abcdefgh12345678",
        "dop_v1_" + "abcdefgh1234567890abcd",
        "pypi-" + "abcdefgh1234567890abcd",
        "shpat_" + "abcdefgh12345678",
        "xai-" + "abcdefgh1234567890abcd",
        "gsk_" + "abcdefgh1234567890abcd",
        "-----BEGIN RSA PRIVATE KEY-----",
        "eyJ" + "abcdefgh1234" + ".eyJ" + "abcdefgh1234"
        + "." + "abcdefgh1234",
        "https://hooks.slack.com/services/" + "T12345678/B12345678/abcdefghijklmnopqrstuvwx",
        "https://user:pass123@example.test/mcp",
        "Authorization: Bearer " + "abc123tokenvalue",
        "x-api-key: " + "leak12345",
        card,
        "4111 1111 1111 1111",
        "-".join(["123", "45", "6789"]),
        "GB29" + "NWBK60161331926819",
    ] + entropy


def test_decision_a_strong_form_blocks_under_any_name():
    bad = []
    for value in _a_strong_values():
        # prose field, descriptive query name, descriptive JSON
        # key: the shape alone refuses, the name is irrelevant.
        bad.append(manifest(description=f"note {value} end"))
        bad.append(manifest(
            homepage=f"https://example.test/x?viber_code={value}"))
        bad.append(manifest(futureField={"heartbeat_code": value}))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)








































