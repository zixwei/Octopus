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


def test_wuse_b4r_sibling_value_variants_400():
    import base64 as _b64
    jwt = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
           "abc123signaturevalue")
    bad = [
        # url-carried credentials in every url field
        manifest(mcpServers={"x": {
            "url": "https://example.test/mcp?api_key=leak12345"}}),
        manifest(mcpServers={"x": {
            "url": "https://example.test/mcp#access_token=leak123"}}),
        manifest(mcpServers={"x": {
            "url": "https://leak12345@example.test/mcp"}}),
        manifest(homepage="https://user:pass123@example.test/"),
        manifest(repository="https://user:pass123@github.com/a/b"),
        manifest(author={"name": "a",
                         "url": "javascript:alert(1)"}),
        manifest(homepage="javascript:alert(1)"),
        manifest(interface={"websiteURL": "data:text/html,hi"}),
        manifest(interface={"privacyPolicyURL": "ftp://example.test/p"}),
        manifest(interface={"termsOfServiceURL":
                            "https://u:p123@example.test/t"}),
        manifest(interface={"logo": "javascript:alert(1)"}),
        manifest(homepage="example.test/demo"),
        manifest(author={"name": "a", "url": "example.test/you"}),
        manifest(interface={"websiteURL": "example.test/demo"}),
        manifest(interface={"logo": "../escape.png"}),
        manifest(interface={"composerIcon": "//cdn.example.test/i.png"}),
        # command-carried credentials
        manifest(hooks={"Stop": [{"command":
                 "export API_TOKEN=leak12345 && ./run"}]}),
        manifest(hooks={"Stop": [{"command":
                 "wget --header='x-api-key: leak12345' https://x.test"}]}),
        manifest(hooks={"Stop": [{"command": f"bash -c 'echo {_SK}'"}]}),
        manifest(hooks={"Stop": [{"command": "run --password=hunter2x"}]}),
        manifest(mcpServers={"x": {"command": "run --api-key=leak12345"}}),
        manifest(mcpServers={"x": {"command": "DEMO_SECRET=leak123 ./run"}}),
        # args-carried credentials, every adjacency shape
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["--api-key", "leak12345"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["--token=leak12345"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["-H", f"Authorization: Bearer {_BEARER}"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["--header", "x-api-key: leak12345"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["-u", "user:pass123"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["Bearer", _BEARER]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["API_TOKEN=leak12345"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ['{"apiKey": "leak12345"}']}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["x-api-key: leak12345"]}}),
        manifest(mcpServers={"x": {"command": "npx",
                 "args": ["--api-key"]}}),
        # prose / metadata fields carrying strong shapes
        manifest(description="password=hunter2x"),
        manifest(description="api_key: leak12345"),
        manifest(description="token=supersecret123"),
        manifest(description="gh" + "p_" + "a" * 36),
        manifest(description="github" + "_pat_" + "b" * 36),
        manifest(description="AKIA" + "IOSFODNN7EXAMPLE"),
        manifest(description=f"jwt {jwt}"),
        manifest(description="-----BEGIN RSA PRIVATE KEY-----"),
        manifest(description=f"Authorization: Bearer {_BEARER}"),
        manifest(description="x-api-key: leak12345"),
        manifest(description="see https://user:pass123@example.test/"),
        manifest(description="https://example.test/?token=leak12345"),
        manifest(keywords=[_SK]),
        manifest(interface={"capabilities": [_SK]}),
        manifest(author={"name": _SK}),
        manifest(interface={"displayName": _SK}),
        manifest(interface={"defaultPrompt": [f"use {_SK}"]}),
        manifest(license=_SK),
        # encoded variants of the same shapes
        manifest(description=_b64.b64encode(_SK.encode()).decode()),
        manifest(description=_b64.b64encode(
            b"api_key=leak12345").decode()),
        manifest(description=_SK.encode().hex()),
        manifest(description="%73%6b-live1234567890abcd"),
        manifest(description="%2573%256b-live1234567890abcd"),
        manifest(description="sk-" + "​live1234567890abcd"),
        # env values, auth values, nested credential keys
        manifest(mcpServers={"x": {"command": "npx",
                 "env": ["API_TOKEN=leak12345"]}}),
        manifest(connectors=[{"id": "slack",
                              "auth": f"Bearer {_BEARER}"}]),
        manifest(futureField={"x-api-key": "leak12345"}),
        manifest(futureField={"nested": {"token": "leak12345"}}),
        manifest(mcpServers={"x": {"url": "https://example.test/mcp",
                 "headers": {"Authorization": f"Bearer {_BEARER}"}}}),
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                 "display": {"refreshToken": "leak12345"}}]),
        manifest(interface={"displayName": "Demo",
                 "x-api-key": "leak12345"}),
        manifest(description="session_id=abc123value"),
        manifest(description="the password is hunter2x"),
        manifest(description="Basic dXNlcjpwYXNz1234"),
        manifest(hooks={"Stop": [{"command":
                 "sshpass -p pass123 ssh host"}]}),
        manifest(name=_SK),
        manifest(connectors=[{"id": _SK, "auth": "oauth"}]),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        # source is persisted and echoed too: same rule
        for source in (_SK, f"Bearer {_BEARER}",
                       "https://user:pass123@example.test/x"):
            r = install(client, manifest(), source=source)
            assert r.status_code == 400, source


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


def test_wuse_prior_round_matrix_regression():
    # B6 containers: every wrong type for every container field
    bad = []
    for field in ("skills", "mcpServers", "hooks", "author",
                  "interface", "keywords", "connectors", "apps"):
        for value in ({}, [], 0, False, "", None, 5, "x"):
            m = manifest()
            # {} is valid for dict fields, [] for list fields
            if field in ("mcpServers", "hooks", "author",
                         "interface") and value == {}:
                continue
            if field in ("skills", "keywords", "connectors",
                         "apps") and value == []:
                continue
            m[field] = value
            bad.append(m)
    # B4 field layer, incl. x-api-key key variant
    bad += [
        manifest(connectors=[{"id": "slack", "credentials": {"x": 1}}]),
        manifest(mcpServers={"x": {"url": "https://example.test/mcp",
                                   "x-api-key": "leak"}}),
        manifest(password="leak"),
        manifest(unknownField={"apiKey": "leak"}),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
    # B3: description-only change re-acks; unknown field does not churn
    hooked = manifest(hooks={"Stop": [{"command": "echo hi"}]})
    with TestClient(app) as client:
        install(client, hooked, acknowledge_risk=True)
        client.post("/plugins/demo-plugin/enable", headers=TENANT)
        r = install(client, dict(hooked, futureField={"x": 1}))
        assert r.status_code == 201 and r.json()["enabled"] is True
        changed = manifest(description="changed",
                           hooks={"Stop": [{"command": "echo hi"}]})
        assert install(client, changed).status_code == 403
    # B5 ordering via update-check
    with TestClient(app) as client:
        client.delete("/plugins/demo-plugin", headers=TENANT)
        assert install(client, manifest(
            version="1.0.0-beta.11")).status_code == 201
        for latest, available in (
                ("1.0.0-alpha", False), ("1.0.0-alpha.1", False),
                ("1.0.0-alpha.beta", False), ("1.0.0-beta.2", False),
                ("1.0.0-rc.1", True), ("1.0.0", True),
                ("1.0.0+build", True)):
            r = client.post("/plugins/demo-plugin/update-check",
                            json={"latest_version": latest},
                            headers=TENANT)
            assert r.json()["update_available"] is available, latest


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

def test_merged_guse_head_siblings_kept():
    # improvements that only existed on the guse head 66283c2 and
    # must not regress in this merge: webhook-url credentials,
    # signed-url query keys, tokenValue-style credential keys,
    # single-dash credential flags.
    bad = [
        manifest(homepage="https://hooks.slack.com/services/"
                          "T00000000/B00000000/abcdefghijklmnopqrstuvwx"),
        manifest(homepage="https://discord.com/api/webhooks/"
                          "123456789012345678/abcdefghijklmnopqrstuvwx"),
        manifest(homepage="https://example.test/x?sig=abc123def456"),
        manifest(mcpServers={"x": {
            "url": "https://example.test/mcp?key=abc123def456"}}),
        manifest(homepage="https://example.test/x"
                          "?X-Amz-Signature=abc123def456"),
        manifest(homepage="https://example.test/x"
                          "?AWSAccessKeyId=AKIAIOSFODNN7EXAMPLE"),
        manifest(connectors=[{"id": "slack", "auth": "oauth",
                              "tokenValue": "leak"}]),
        manifest(hooks={"Stop": [{"command":
                                  "run -api-key=abc123def456"}]}),
        # Nexus second read of the merged design (glm-5p3):
        manifest(homepage="https://app.example.test/cb"
                          "#access_token=abc123def456"),
        manifest(homepage="https://example.test/x"
                          "?passphrase=abc123def456"),
        manifest(description="sk\u00ad-live1234567890abcd"),
        manifest(description="sk\u2060-live1234567890abcd"),
        manifest(description="\\u0073k-live1234567890abcd"),
        manifest(description="SK-LIVE1234567890ABCD"),
        manifest(homepage="https://evil\u200b.test/x"),
        manifest(mcpServers={"x": {}}),
        manifest(interface={"composerIcon":
                            "./img.svg?token=abc123def456"}),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        # legit signed-url discussion / placeholder stays legal
        r = install(client, manifest(
            description="Docs: https://example.test/x?sig=<redacted> "
                        "and Bearer authentication"))
        assert r.status_code == 201, r.text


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


def test_wuse_b4r4_separator_and_session_id_matrix():
    # B4-R4a: session-id compound + dotted query keys, one pair
    # parser for query/fragment/path-params, mcp url + prose URL.
    v = "abc123def456"
    bad = []
    for key in ("jsessionid", "phpsessid", "sessid", "sess",
                "connect.sid", "auth.token", "JSESSIONID",
                "Connect.SID", "pass"):
        bad.append(manifest(mcpServers={"x": {
            "url": f"https://example.test/mcp?{key}={v}"}}))
        bad.append(manifest(
            description=f"Docs https://example.test/x?{key}={v}"))
        bad.append(manifest(homepage=f"https://example.test/x?{key}={v}"))
    bad.append(manifest(
        homepage=f"https://example.test/app;jsessionid={v}"))
    bad.append(manifest(
        description=f"see https://example.test/app;jsessionid:{v}"))
    bad.append(manifest(homepage=f"https://example.test/cb#sessid={v}"))
    bad.append(manifest(
        description=f'Docs https://example.test/x?api_key="{v}"'))
    # B4-R4b: assignment name separators + flag colon/quoted forms
    # + empty-user -u + pass segment, across prose/keywords/hooks.
    for name in ("api  key", "api\tkey", "api.key", "access.key",
                 "private.key", "secret.key"):
        bad.append(manifest(description=f"{name}: {v}"))
    bad.append(manifest(description=f"run --api-key:{v} now"))
    bad.append(manifest(description=f'run --api-key "{v}" now'))
    bad.append(manifest(keywords=[f"--api-key:{v}"]))
    bad.append(manifest(hooks={"Stop": [{"command":
        f"curl -u:{v} https://example.test"}]}))
    bad.append(manifest(description=f"curl -u:{v} https://example.test"))
    bad.append(manifest(description=f"run --pass={v}"))
    bad.append(manifest(description=f"pass: {v}"))
    bad.append(manifest(description=f"Note: auth: {v}"))
    # m7: prose bare user:pass@host, same as strong.
    bad.append(manifest(
        description="deploy admin:pass1234@example.test now"))
    # value-carrier session names still refuse (R4c boundary).
    for name in ("session_id", "session_token", "user_session_id"):
        bad.append(manifest(description=f"{name}: {v}"))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        # B4-R4c: auth actions + session_* metadata/references,
        # zero false block in homepage and prose alike.
        good = []
        for act in ("login", "logout", "callback", "oauth", "Login"):
            good.append(manifest(
                homepage=f"https://example.test/login?auth={act}"))
            good.append(manifest(
                description=f"Docs https://example.test/login?auth={act}"))
        for text in ("session_timeout: 30", "session_count: 5",
                     "session_file: /path", "session_name: main",
                     "max_session_count: 5",
                     "user_session_file: /path",
                     "session_timeout_seconds: 30",
                     "session_id_file: /tmp/session",
                     "api_key_id: 123", "token_id: 123",
                     "auth: login", "pass: required",
                     "api_key: env:API_KEY",
                     "api_key_file: /path/to/key",
                     "run --auth=login now",
                     "run --api-key:${API_KEY}",
                     "contact mailto:username@example.test"):
            good.append(manifest(description=text))
        good.append(manifest(
            homepage="https://example.test/x?session_timeout=30&page=2"))
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r4_list7820103563_fused_proxy_legit():
    # B4-R4 (wuse list 7820103563 + supplement 7820731172): fused
    # session query names, curl userinfo siblings, space/dot name
    # case+whitespace normalization, auth-action and session-config
    # legit forms. Matrix: name x separator x case x field.
    v = "abc123def456"
    bad = []
    # R4a: fused session names in mcp url / homepage / prose URL,
    # plus ;jsessionid= path param and the bare pass field.
    for key in ("phpsessid", "PHPSESSID", "jsessionid", "JSESSIONID",
                "sessid", "sess_id", "sess-key", "sessionkey",
                "session.key", "ASPSESSIONID", "CFID", "CFTOKEN",
                "sessionid2", "ASP.NET_SessionId", "laravel_session",
                "connect.sid", "session[id]", "pass"):
        bad.append(manifest(mcpServers={"x": {
            "url": f"https://example.test/mcp?{key}={v}"}}))
        bad.append(manifest(
            homepage=f"https://example.test/x?{key}={v}"))
        bad.append(manifest(
            description=f"Docs https://example.test/x?{key}={v}"))
    bad.append(manifest(
        homepage=f"https://example.test/x;jsessionid={v}"))
    bad.append(manifest(mcpServers={"x": {
        "url": f"https://example.test/mcp;jsessionid={v}"}}))
    bad.append(manifest(hooks={"Stop": [{"command":
                                         f"run --pass={v}"}]}))
    bad.append(manifest(description=f"pass: {v}"))
    # R4b: curl userinfo siblings (empty user, quoted attached,
    # proxy-user separated/equals/quoted, -U) in hooks and args;
    # prose flag colon and quoted forms.
    for cmd in ("curl -u:pass1234 https://example.test",
                'curl -u"admin:pass1234" https://example.test',
                "curl -u'admin:pass1234' https://example.test",
                "curl --proxy-user admin:pass1234 "
                "https://example.test",
                "curl --proxy-user=admin:pass1234 "
                "https://example.test",
                "curl --proxy-user=:pass1234 https://example.test",
                'curl --proxy-user="admin:pass1234" '
                "https://example.test",
                "curl -Uadmin:pass1234 https://example.test",
                "curl --user=:pass1234 https://example.test"):
        bad.append(manifest(hooks={"Stop": [{"command": cmd}]}))
    for args in (["-u:pass1234"], ['-u"admin:pass1234"'],
                 ["--proxy-user", "admin:pass1234"],
                 ["--proxy-user=admin:pass1234"],
                 ["-U", ":pass1234"]):
        bad.append(manifest(mcpServers={"x": {
            "command": "curl", "args": args}}))
    bad.append(manifest(description=f"run --api-key:{v}"))
    bad.append(manifest(keywords=[f'--api-key "{v}"']))
    # R4c: space/dot names, case and whitespace kinds, both fields.
    for name in ("API KEY", "Access Key", "Private Key", "Api Key",
                 "Secret Key", "Signing Key", "SESSION KEY",
                 "signing key", "api  key", "api\tkey",
                 "api.key", "access.key", "private.key",
                 "secret.key"):
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(keywords=[f"{name}: {v}"]))
    # R4d guardrails: session credential tails still refused.
    for name in ("session_id", "session_token", "session_key",
                 "session_file_token", "session_cookie"):
        bad.append(manifest(description=f"{name}={v}"))
    bad.append(manifest(homepage=f"https://example.test/x?auth={v}"))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        # R4d: auth action values and session config tails are
        # legit in every field, zero false block.
        good = []
        for action in ("login", "logout", "callback"):
            good.append(manifest(
                homepage=f"https://example.test/x?auth={action}"))
            good.append(manifest(mcpServers={"x": {
                "url": f"https://example.test/mcp?auth={action}"}}))
            good.append(manifest(
                description="Docs https://example.test/x"
                            f"?auth={action}"))
        for text in ("session_timeout=30", "session_ttl=60",
                     "session_expiry=3600",
                     "session_idle_timeout=30",
                     "session_lifetime=86400",
                     "session_name=myapp",
                     "session_cookie_path=/app",
                     "session_file: /tmp/s",
                     "session_cookie_secure: true"):
            good.append(manifest(description=text))
        good.append(manifest(mcpServers={"x": {
            "command": "run", "args": [
                "--session-timeout", "30",
                "--session-file", "/tmp/s",
                "--session-dir", "/tmp",
                "--session-ttl", "60",
                "--session-save-path", "/tmp/s"]}}))
        good.append(manifest(hooks={"Stop": [{"command":
            "run --session-timeout 30 --session-file /tmp/s"}]}))
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r5a_fused_carrier_name_matrix():
    # B4-R5a (wuse list 7825332696): fused stem x carrier names
    # refuse in every field, one normalization-layer rule.
    # Matrix: stem x carrier x separator/case/digit/encoding x
    # field (query/assign/flag/fragment/JSON key/args).
    v = "abc123def456"
    stems = ("session", "auth", "bearer", "token", "secret",
             "pass", "pwd", "key", "apikey", "credential", "otp",
             "totp", "mfa", "pin", "sess", "sid", "jwt", "cookie",
             "csrf", "signature", "password", "passwd", "private",
             "access", "refresh", "client", "signing")
    carriers = ("value", "data", "code", "payload", "blob",
                "content", "raw", "body", "text", "bytes", "str",
                "json")
    bad = []
    for stem in stems:
        for carrier in carriers:
            bad.append(manifest(mcpServers={"x": {
                "url": f"https://example.test/mcp?{stem}{carrier}={v}"}}))
    named = (
        "sessionvalue authvalue bearervalue passvalue pwdvalue "
        "keyvalue authtokenvalue sessionkeyvalue sessiondata "
        "authdata tokendata secretdata passdata apikeydata "
        "credentialdata authcode sessioncode tokencode otpcode "
        "mfacode recoverycode backupcode verificationcode "
        "verifycode authotp sessionotp sessionpayload authpayload "
        "tokenpayload sessionblob authblob sessioncontent "
        "tokencontent sessionraw authraw sessionbody tokenbody "
        "sessiontext otp totp mfa pin sessval tokvalue sessionv "
        "authv sessionvalues authcodes tokensvalue sessionbytes "
        "tokenjson pinvalue pincode signingvalue privatevalue "
        "code_auth").split()
    for name in named:
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(
            homepage=f"https://example.test/x#{name}={v}"))
        # unknown deep JSON key, same name layer
        bad.append(manifest(extra={"deep": {name: v}}))
    for name in ("SESSIONVALUE", "AuthCode", "sessionvalue2",
                 "authcode2", "otp2", "session%76alue",
                 "%73essionvalue", "session%2576alue", "auth%63ode",
                 "otp-value", "otp_code", "otp.code", "otpValue",
                 "mfa-value", "mfa_code", "mfaData",
                 "session-value", "session_value", "sessionValue",
                 "auth-code", "recovery_code", "code-auth"):
        bad.append(manifest(mcpServers={"x": {
            "url": f"https://example.test/mcp?{name}={v}"}}))
        bad.append(manifest(keywords=[f"{name}: {v}"]))
    # nested next / author url / repository / interface / args
    bad.append(manifest(homepage=(
        "https://example.test/x?next="
        f"https://example.test/y?sessionvalue={v}")))
    bad.append(manifest(author={
        "name": "zixwei",
        "url": f"https://example.test/x?authcode={v}"}))
    bad.append(manifest(
        repository=f"https://example.test/r?tokenvalue={v}"))
    bad.append(manifest(interface={
        "websiteURL": f"https://example.test/x?otp={v}"}))
    bad.append(manifest(mcpServers={"x": {
        "command": "run", "args": ["--sessionvalue", v]}}))
    bad.append(manifest(mcpServers={"x": {
        "command": "run", "args": [f"--authcode={v}"]}}))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}


def test_wuse_b4r5b_legit_url_reference_and_metadata_tails():
    # B4-R5b (wuse list 7825332696): space-form URL references
    # and status/state/uri metadata tails are legit, zero false
    # block; dangerous neighbours still refuse.
    v = "abc123def456"
    good = []
    for flag in ("token-url", "auth-url", "token-endpoint",
                 "auth-endpoint", "session-url", "secret-url",
                 "password-url", "credential-url", "bearer-url",
                 "api-key-url", "token-uri", "auth-uri",
                 "session-endpoint", "secret-endpoint",
                 "token-info-url", "auth-server-url",
                 "oauth-token-url", "api-url", "oauth-url",
                 "login-url", "callback-url", "webhook-url",
                 "redirect-uri", "jwks-uri"):
        good.append(manifest(hooks={"Stop": [{"command":
            f"run --{flag} https://example.test/x"}]}))
        good.append(manifest(mcpServers={"x": {
            "command": "run",
            "args": [f"--{flag}", "https://example.test/x"]}}))
    for text in ("the token url is https://example.test/token",
                 "the auth endpoint is https://example.test/a",
                 "see token-url https://example.test/token",
                 "auth-url https://example.test/a",
                 "token url https://example.test/token",
                 "the session url is https://example.test/s",
                 "the secret endpoint is https://example.test/s",
                 "the token-url is https://example.test/token",
                 "docs at token url https://example.test/token",
                 "token endpoint: https://example.test/token"):
        good.append(manifest(description=text))
        good.append(manifest(keywords=[text]))
    for name in ("session_status", "auth_status", "token_status",
                 "secret_status", "password_status",
                 "bearer_status", "credential_status",
                 "session_state", "auth_state", "token_state",
                 "session-status", "session.status", "SessionStatus",
                 "api_key_status", "session_state_status",
                 "sessionstatus", "sessionstate", "otp_status",
                 "mfa_enabled", "code_length", "recovery_url",
                 "session_timeout", "token_id", "api_key_id",
                 "client_id", "user_data", "monkeyvalue"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=ok"))
        good.append(manifest(description=f"{name}: ok"))
    bad = [
        manifest(hooks={"Stop": [{"command":
            f"run --token https://example.test/x?sessionid={v}"}]}),
        manifest(hooks={"Stop": [{"command":
            "run --api-key https://example.test/x"}]}),
        manifest(description=f"token: https://example.test/x?sid={v}"),
        manifest(hooks={"Stop": [{"command":
            "run --token-url "
            f"https://example.test/x?sessionvalue={v}"}]}),
        manifest(hooks={"Stop": [{"command":
            "run --token-url "
            f"https://example.test/x?sessionid={v}"}]}),
        manifest(description="token https://example.test/x"),
        manifest(description=(
            "session value is https://example.test/x")),
        manifest(hooks={"Stop": [{"command":
            "run --session-value https://example.test/x"}]}),
    ]
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_name_pipeline_matrix():
    # B4-R6a-e (wuse review 6406448961, lists 7833649706 +
    # 7833734699): one name pipeline, fixed decision order --
    # count定性, then metadata tail only when the head is not
    # a carrier compound, then carrier/noun compounds, then
    # bare credential segment / bare plural numeric form.
    # Matrix covers the named variants plus generated
    # stem x meta x carrier, stem x encoding carrier,
    # stem x carrier x tail, quantifier x plural stem and
    # stem x endpoint families, fused/separated/camel/digit
    # spellings, query/description/flag/JSON-key fields.
    # R5a/R5b full lists stay covered by the two tests above.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))

    # R6a: metadata segment in the middle + carrier refuses,
    # fused/separated/camel/digit alike; tail-only passes.
    for name in ("sessionstatevalue", "sessionstatusvalue",
                 "tokenstatevalue", "authstatevalue",
                 "sessioninfovalue", "tokeninfovalue",
                 "sessiondetailvalue", "authstatusdata",
                 "sessionstatecode", "tokenstatecode",
                 "sessionstate_data", "sessionstate2value",
                 "key_state_data", "key_status_value",
                 "SESSIONSTATEVALUE", "session_state_value",
                 "SessionStateValue", "session-version-value"):
        bad_name(name)
    for stem in ("session", "auth", "token", "secret", "key",
                 "otp"):
        for meta in ("state", "status", "info", "detail",
                     "server"):
            for carrier in ("value", "data", "code"):
                bad.append(manifest(homepage=(
                    "https://example.test/x?"
                    f"{stem}{meta}{carrier}={v}")))
                bad.append(manifest(homepage=(
                    "https://example.test/x?"
                    f"{stem}_{meta}_{carrier}={v}")))
            good_name(f"{stem}_{meta}")
            good_name(f"{stem}{meta}")
    for name in ("sessionstate", "sessionstatus",
                 "session_state_status", "session_state_info",
                 "token_state_info"):
        good_name(name)

    # R6b: encoding/transform carrier family refuses;
    # masked/redacted are weak states (pass alone, refuse
    # with a carrier after them).
    for name in ("tokenhex", "secrethex", "sessionhex",
                 "authhex", "tokenbase64", "secretbase64",
                 "sessionbase64", "tokenbase32", "secretbase58",
                 "sessionbase32", "tokenb64url", "authb64url",
                 "tokenurlencoded", "sessionpct", "tokenpercent",
                 "authesc", "tokenescaped", "sessionobfuscated",
                 "sessionencrypted", "tokenencrypted",
                 "authciphertext", "tokenciphertext",
                 "sessionciphertext", "authrot13",
                 "tokencompress", "sessionunicode",
                 "tokenencoded", "tokenhash"):
        bad_name(name)
    for stem in ("session", "auth", "token", "secret", "key"):
        for enc in ("hex", "base64", "base32", "base58",
                    "b64url", "urlencoded", "pct", "percent",
                    "esc", "escaped", "obfuscated", "encrypted",
                    "ciphertext", "rot13", "compress", "unicode"):
            bad.append(manifest(homepage=(
                f"https://example.test/x?{stem}{enc}={v}")))
            bad.append(manifest(homepage=(
                f"https://example.test/x?{stem}_{enc}={v}")))
    for name in ("tokenmasked", "secretmasked", "tokenredacted",
                 "token_masked", "secret_masked"):
        good_name(name)
    for name in ("token_masked_value", "tokenmaskedvalue",
                 "authcode_masked"):
        bad_name(name)

    # R6c: count names pass in query/description/flag forms;
    # a bare plural stem is a count only with a numeric
    # value, otherwise it can carry a list of values.
    for name in ("max_sessions", "min_sessions", "avg_sessions",
                 "peak_sessions", "daily_sessions", "max_tokens",
                 "total_tokens", "used_tokens",
                 "remaining_tokens", "auth_attempts",
                 "session_attempts", "password_attempts",
                 "sessions_per_user", "tokens_per_minute",
                 "tokens_per_user", "number_of_sessions",
                 "session_total", "sessions_total", "token_total",
                 "auth_total", "session_qty", "session_average",
                 "token_average", "num_sessions",
                 "concurrent_sessions", "active_sessions",
                 "total_sessions", "input_tokens",
                 "output_tokens", "tokens_used", "user_sessions",
                 "max_secrets", "token_limits", "session_counts",
                 "maxTokens", "totalTokens", "maxSessions",
                 "max-tokens", "num-sessions", "login_attempts",
                 "failed_attempts", "max_attempts",
                 "session_count", "max_session_count"):
        good_name(name, "5")
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
    for name in ("sessions", "tokens", "sessions2", "tokens_2"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        # non-numeric value: query/description/flag refuse;
        # the bare plural as a JSON field name stays a field
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
    # passcode/apikey/password are single credential-object
    # stems: a count/status tail describes the object, like
    # api_key_status in R5b.
    for name in ("passcode_count", "api_key_status",
                 "password_count", "auth_token_count",
                 "session_cookie_path"):
        good_name(name, "5")

    # R6d: server/host join the endpoint tail family;
    # a credential query inside the endpoint still refuses.
    for stem in ("auth", "token", "session", "secret",
                 "password", "credential"):
        for tail in ("server", "host", "hostname"):
            good_name(f"{stem}_{tail}",
                      "https://example.test/x")
            good.append(manifest(hooks={"Stop": [{"command":
                f"run --{stem}-{tail} https://example.test/x"}]}))
            bad.append(manifest(homepage=(
                "https://example.test/x?"
                f"{stem}_{tail}_value={v}")))
    for name in ("auth_server", "token_server", "session_server",
                 "server_name", "auth_hostname"):
        good_name(name, "https://example.test/x")
    bad.append(manifest(hooks={"Stop": [{"command":
        f"run --auth-server https://example.test/a?sid={v}"}]}))
    bad.append(manifest(homepage=(
        "https://example.test/x?auth_server="
        f"https://example.test/a?sid={v}")))

    # R6e: carrier head + metadata/count tail refuses in
    # every spelling (no install, no echo); bare stem +
    # tail passes.
    for name in ("authcodes_count", "authcode_count",
                 "sessionvalue_max", "sessionvalues_count",
                 "tokensvalue_max", "tokensvalues_max",
                 "authcodes_max", "sessiondata_count",
                 "authcodescount", "sessionvaluemax",
                 "tokensvaluemax", "authcodemax",
                 "sessiondatacount", "AuthCodesCount",
                 "sessionValueMax", "auth-code-count"):
        bad_name(name)
    for stem in ("session", "auth", "token", "secret", "key",
                 "otp"):
        for carrier in ("value", "data", "code"):
            for tail in ("count", "max", "limit", "status",
                         "url"):
                bad.append(manifest(homepage=(
                    "https://example.test/x?"
                    f"{stem}{carrier}_{tail}={v}")))
                bad.append(manifest(homepage=(
                    "https://example.test/x?"
                    f"{stem}_{carrier}_{tail}={v}")))
        for tail in ("count", "max", "limit", "status", "url",
                     "server"):
            good_name(f"{stem}_{tail}", "5")
            good_name(f"{stem}{tail}", "5")

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        # nothing persisted, nothing echoed to an agent key
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round2_sibling_matrix():
    # B4-R6 round-2 (wuse review 6407866788, list 7836166524):
    # six same-class sibling blockers, one pipeline order --
    # terminal session-id sees through metadata segments,
    # oauth is an auth-family head in the carrier step,
    # segmentation preserves stem tokens over plural-steal,
    # encoding/transform forms judge structurally
    # (digit-pattern + transform/container family), carrier
    # compounds judge on the full sequence before any tail
    # exemption, outcome-count nouns join the count定性.
    # Matrix: named variants + generated families, fused /
    # separated / camel / digit spellings, query / description
    # / flag / JSON-key fields; legit contrasts stay legit.
    # R6a-e + R5a/R5b/R7 full lists stay covered above.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))

    # R6a-R1: session stem x true descriptor segment(s) x
    # terminal id refuses; other stems + metadata + id stay
    # legit. Round-6 (list 7840659699) supersedes the
    # descriptor enumeration: only state/status describe
    # the session itself, every other segment is an object
    # segment (session_info_id / session_version_id /
    # session_server_id pass).
    for name in ("session_state_id", "session_status_id",
                 "sess_state_id",
                 "sessionstateid", "sessionstatusid",
                 "session_state_status_id", "sid_state_id",
                 "session_id", "sessid",
                 "sessionid", "jsessionid", "phpsessid",
                 "SessionStateId", "session-state-id"):
        bad_name(name)
    for stem in ("session", "sess", "sid"):
        for meta in ("state", "status"):
            bad_query(f"{stem}_{meta}_id")
            bad_query(f"{stem}{meta}id")
            bad_query(f"{stem}_{meta}_{meta}_id")
        for meta in ("info", "detail", "version", "server",
                     "host", "type"):
            good.append(manifest(homepage=(
                f"https://example.test/x?{stem}_{meta}_id=ok")))
            good.append(manifest(homepage=(
                f"https://example.test/x?{stem}{meta}id=ok")))
    for name in ("token_id", "auth_id", "user_id", "key_id",
                 "cert_id", "token_state_id", "auth_state_id",
                 "oauth_client_id", "client_id"):
        good_name(name)

    # R6a-R2: oauth x (metadata)* x carrier refuses;
    # oauth endpoint/state/provider tails stay legit.
    for name in ("oauth_code", "oauth_value", "oauth_data",
                 "oauth_state_value", "oauth_status_data",
                 "oauth_info_code", "oauth_server_value",
                 "oauth_host_value", "oauth_masked_value",
                 "oauthstatevalue", "oauthservervalue",
                 "oauth_token", "oauth_secret", "code_oauth"):
        bad_name(name)
    for meta in ("state", "status", "info", "server", "host",
                 "masked", "redacted", "version"):
        for carrier in ("value", "data", "code", "payload",
                        "blob", "raw", "hash", "hex", "pem"):
            bad_query(f"oauth_{meta}_{carrier}")
            bad_query(f"oauth{meta}{carrier}")
    for name in ("oauth_server", "oauth_host", "oauth_state",
                 "oauth_status", "oauth_provider",
                 "oauth_endpoint", "oauth_redirect_uri",
                 "oauth_url", "oauth_token_url", "user_data",
                 "app_data", "user_state"):
        good_name(name, "https://example.test/x")

    # R6a-R3: weak/stem x sid fused family refuses in every
    # path (segmentation preserves the sid stem token).
    for name in ("connectsid", "websid", "appsid",
                 "tenantsid", "usersid", "mysid", "authsid",
                 "tokensid", "secretsid", "oauthsid",
                 "connectsid2", "connect_sid", "web_sid"):
        bad_name(name)
    for pre in ("user", "app", "web", "tenant", "account",
                "my", "x", "connect", "laravel", "asp", "php",
                "oauth", "auth", "token", "secret", "session",
                "key", "api", "client", "access", "refresh",
                "private", "signing", "bearer", "cookie",
                "jwt", "csrf", "cert", "password"):
        bad_query(f"{pre}sid")
        bad_query(f"{pre}_sid")
        bad_query(f"{pre}sid2")

    # R6b-R1: encoding/transform family, digit-pattern forms
    # included, fused and separated alike; a carrier alone
    # or after a non-stem head stays legit.
    for name in ("key_pem", "key_der", "cert_pem",
                 "auth_sha384", "authsha384"):
        bad_name(name)
    for stem in ("auth", "key", "secret", "token", "session",
                 "cert", "password", "credential", "cookie",
                 "jwt", "signature", "private"):
        for enc in ("sha224", "sha384", "sha3", "sha512256",
                    "base85", "ascii85", "a85", "b85", "z85",
                    "base62", "base45", "base91", "b36",
                    "rot47", "rot99", "md4", "crc32",
                    "bech32", "crockford", "zlib", "gzip",
                    "deflate", "brotli", "zstd", "punycode",
                    "quotedprintable", "qp", "mime", "pem",
                    "der", "asn1", "xor", "uuencode",
                    "xxencode", "pkcs8", "pkcs12", "jwk",
                    "x509", "hmac", "blake2", "keccak"):
            bad_query(f"{stem}_{enc}")
            bad_query(f"{stem}{enc}")
    bad_query("auth_quoted_printable")
    for name in ("mime_type", "file_pem", "image_base64",
                 "data_base64", "code_length", "value_status",
                 "user_data_status"):
        good_name(name)

    # R6e-R1: carrier + auth/oauth + tail refuses (tail
    # stripping never eats the stem); credential-object +
    # tail stays legit.
    for name in ("code_auth_max", "codeauthmax",
                 "code_auth_count", "value_auth_max",
                 "data_auth_limit", "code_auth_status",
                 "blob_auth_url", "code_auth"):
        bad_name(name)
    for carrier in ("code", "value", "data", "blob",
                    "payload", "raw", "text", "json", "hash",
                    "hex", "pem", "content", "seed", "cipher"):
        for tail in ("count", "max", "limit", "status",
                     "url", "server", "type", "version",
                     "failures", "errors"):
            bad_query(f"{carrier}_auth_{tail}")
            bad_query(f"{carrier}auth{tail}")
            bad_query(f"{carrier}_oauth_{tail}")
    for name in ("auth_token_count", "auth_session_count",
                 "api_key_status", "session_cookie_path"):
        good_name(name, "5")

    # R6c-R1: outcome-count nouns pass with numeric values;
    # a carrier after the noun still refuses, and a
    # credential-shaped value still refuses by value scan.
    for name in ("auth_failures", "session_failures",
                 "auth_failure", "token_errors",
                 "session_errors", "auth_errors",
                 "auth_denials", "auth_lockouts",
                 "password_failures", "auth_rejects",
                 "token_failures", "auth_successes",
                 "login_failures", "auth_failure_count"):
        good_name(name, "5")
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
    for stem in ("auth", "session", "token", "password",
                 "login", "oauth", "user", "key", "secret",
                 "credential", "cookie", "jwt", "otp", "mfa"):
        for noun in ("failures", "errors", "denials",
                     "lockouts", "rejects", "successes",
                     "failure", "error", "rejections",
                     "timeouts"):
            good.append(manifest(homepage=(
                f"https://example.test/x?{stem}_{noun}=5")))
            good.append(manifest(homepage=(
                "https://example.test/x?"
                f"max_{stem}_{noun}=5")))
    for name in ("auth_failure_code", "token_error_value",
                 "session_lockout_data"):
        bad_name(name)
    bad.append(manifest(
        homepage="https://example.test/x?auth_failures="
                 "sk-abc123def456ghi789"))

    # Minors: M1 bare-plural numeric gate is path-consistent
    # (cookies/credentials like sessions/secrets); M3 spaced
    # numeric value passes; M2定性: count names accept a
    # generic value, credential-shaped values refuse above.
    for name in ("cookies", "credentials", "sessions",
                 "secrets", "tokens"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        bad_query(name)
    good.append(manifest(
        homepage="https://example.test/x?sessions=%22%205%20%22"))

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round3_sibling_matrix():
    # B4-R6 round-3 (wuse review 6408414962, list 7837094345):
    # five same-class sibling blockers, four enumerated
    # memberships replaced by structural criteria in the same
    # pipeline steps -- auth-protocol stem class, credential
    # segment + non-reference suffix representation rule,
    # numeric-value count determination unified across paths,
    # sid suffix rule independent of stem list, JSON keys
    # judged by the same token pipeline as query/description/
    # flag. Matrix: named variants + generated families,
    # fused/separated spellings, four fields; legit reference
    # / count / non-credential-head contrasts stay legit.
    # Round-2 matrix (1950 bad / 392 good) + R6a-e/R5a/R5b/R7
    # full lists stay covered above.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))

    # R6a-R1-R1: ses abbreviation family + session with a
    # carrier segment before terminal id refuse, four paths.
    for name in ("ses_id", "ses_state_id", "ses_status_id",
                 "sesid", "session_token_id", "session_key_id",
                 "session_cookie_id", "session_oauth_id",
                 "session_saml_id", "ses_token_id",
                 "sid_cookie_id", "sess_key_id",
                 "session_openid_id", "session_kerberos_id"):
        bad_name(name)

    # R6a-R2-R1: auth-protocol stem class x carriers refuse
    # separated and fused; reference tails stay legit.
    for name in ("fido_code", "fido_value", "ldap_code",
                 "ldap_value", "radius_code", "openid_key",
                 "openid_ticket", "kerberos_ticket",
                 "authenticator_code", "one_time_code",
                 "openid_code"):
        bad_name(name)
    for head in ("openid", "openidconnect", "webauthn",
                 "kerberos", "fido", "ldap", "radius", "saml",
                 "sso", "passkey", "oidc"):
        for carrier in ("code", "value", "data", "payload",
                        "state_value", "server_value"):
            bad_query(f"{head}_{carrier}")
            bad_query(f"{head}{carrier.replace('_', '')}")
    for name in ("openid_server", "openid_state",
                 "openid_provider", "openid_redirect_uri",
                 "openid_endpoint", "kerberos_realm",
                 "ldap_server", "radius_host", "oauth_server",
                 "oauth_host", "oauth_state", "oauth_provider",
                 "oauth_endpoint", "oauth_redirect_uri",
                 "fido_app", "webauthn_rp_id", "openid",
                 "kerberos", "authenticator"):
        good_name(name, "https://example.test/x")

    # R6a-R3-R1: sid suffix rule independent of stem, and
    # JSON keys judge like every other path (digit-suffixed
    # credential names and representation forms included).
    for name in ("devicesid", "browsersid", "mobilesid",
                 "desktopsid", "laptopsid", "foosid", "barsid",
                 "devicesid2", "foosid3", "foo_sid",
                 "device_sid", "browser_sid", "a_sid", "ab_sid",
                 "foo_bar_sid", "device_browser_sid", "sid2",
                 "sid3", "token2", "session2", "secret2",
                 "key2", "auth2", "token_utf8",
                 "password_bcrypt"):
        bad_name(name)

    # R6b-R1-R1: credential head x representation suffix
    # family refuses; prefix and middle forms alike; a
    # non-credential head and reference tails stay legit.
    suffixes = (
        "xz", "utf7", "utf8", "utf16", "utf32", "ascii",
        "latin1", "ebcdic", "bcrypt", "argon2", "argon2id",
        "scrypt", "pbkdf2", "aes", "aes128", "aes256", "des",
        "3des", "rc2", "rc4", "chacha20", "salsa20",
        "blowfish", "twofish", "rsa", "ecdsa", "ecdh",
        "ed25519", "x25519", "curve25519", "secp256k1",
        "shake128", "shake256", "whirlpool", "murmur",
        "murmur3", "blake2b", "uu", "7z", "zip", "tar", "gz",
        "bz", "lzo", "zpaq", "lz4frame", "cmac", "gcm", "cbc",
        "ecb", "ctr", "ofb", "cfb", "salted", "digested",
        "mac", "tag", "iv", "keystore", "keyring", "vault",
        "armor", "armored", "pgp", "gpg", "openssh", "pkcs1",
        "pkcs5", "pkcs7", "jwe", "jws", "cose", "cbor",
        "msgpack", "protobuf", "bson", "yaml", "toml", "ini")
    for head in ("key", "cert", "api", "oauth", "token",
                 "auth", "session", "secret", "password",
                 "private"):
        for suffix in suffixes:
            bad_query(f"{head}_{suffix}")
    for name in ("xz_key", "aes256_key", "rsa_key",
                 "ed25519_key", "bcrypt_key", "xz_token",
                 "rsa_password", "key_state_xz",
                 "oauth_state_bcrypt", "token_state_utf8",
                 "key_status_aes256", "auth_state_rsa",
                 "secret_status_xz", "key_xz", "key_rsa",
                 "oauth_xz"):
        bad_name(name)
    for head in ("key", "token", "auth", "secret",
                 "password"):
        for suffix in ("xz", "utf8", "bcrypt", "rsa",
                       "aes256", "ed25519", "yaml", "zip",
                       "pgp", "jwe"):
            bad_query(f"{head}{suffix}")
    for name in ("key_file", "key_type", "key_algorithm",
                 "key_format", "key_length", "key_id",
                 "key_name", "key_ref", "key_env", "key_path",
                 "key_store", "key_rotation", "key_expiry",
                 "key_version", "key_status", "key_state",
                 "key_count", "key_max", "file_xz", "text_utf8",
                 "charset_utf8", "data_yaml", "failure_code",
                 "error_value", "public_key", "monkeyvalue",
                 "passwordless"):
        good_name(name)
    for name in ("xz_auth_count", "utf8_auth_max",
                 "bcrypt_auth_count", "rsa_auth_max",
                 "auth_count", "auth_id"):
        good_name(name, "5")

    # R6c-R1-R1: numeric event counts pass in every path
    # (query / description / flag / JSON numeric alike);
    # carrier plurals numeric stay refused in every path;
    # reference tails algorithm / hash_type pass.
    events = (
        "retries", "retry", "aborts", "abort", "cancels",
        "cancelled", "cancellations", "expirations",
        "expiration", "revocations", "revocation",
        "invalidations", "blocks", "blocked", "bans",
        "strikes", "violations", "warnings", "alerts",
        "incidents", "outages", "drops", "disconnects",
        "disconnect", "logouts", "signins", "signups",
        "registrations", "resets", "reset", "changes",
        "updates", "renewals", "issues", "misses", "hits",
        "requests", "responses", "calls", "visits", "views",
        "clicks", "downloads", "uploads", "logins",
        "connections", "connects", "opens", "closes",
        "starts", "stops", "restarts")
    for event in events:
        good.append(manifest(homepage=(
            f"https://example.test/x?auth_{event}=5")))
        good.append(manifest(
            extra={"deep": {f"auth_{event}": 5}}))
    for name in ("auth_retries", "auth_grants",
                 "token_grants", "auth_tickets",
                 "token_tickets", "auth_foo", "session_retries",
                 "oauth_failures"):
        good_name(name, "5")
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))
        good.append(manifest(extra={"deep": {name: "5"}}))
    for name in ("auth_codes", "auth_values", "auth_otps",
                 "auth_credentials"):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        bad.append(manifest(description=f"{name}: 5"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}=5"}]}))
        bad.append(manifest(extra={"deep": {name: 5}}))
        bad.append(manifest(extra={"deep": {name: "5"}}))
    for name in ("token_algorithm", "auth_algorithm",
                 "password_hash_type", "key_algorithm",
                 "hash_type", "signing_algorithm",
                 "token_hash_algorithm"):
        good_name(name)

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round4_sibling_matrix():
    # B4-R6 round-4 (wuse review 6409091089, head f27f0178):
    # six same-class sibling blockers, fixed in the one
    # normalization layer -- reference class widened to
    # data-key qualifiers + reference nouns, representation
    # exemption narrowed to true representation forms
    # (encoded/mac/tag/iv/salted are value carriers),
    # auth-protocol stem class + bare-code purpose class,
    # sig in the credential-segment class and JSON keys
    # judged by the identical classify result as query /
    # description / flag, fused unknown remainders judged
    # like separated spellings at any length with unknown
    # middle segments judged before weak-tail exemption,
    # segment-aware sid rule (ssid/bssid/essid/capsid
    # legit) and plural-ids numeric counts. Matrix: named
    # variants + generated families, four fields; legit
    # baseline contrasts stay legit. Round-2 + round-3
    # matrices above stay covered (author self-run of the
    # full prior variant list before pushing).
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}={value}"}]}))
        good.append(manifest(extra={"deep": {name: value}}))

    # B4-R6b-R1-R1-R1: legitimate key compounds and
    # reference names pass in every path; credential and
    # unknown heads joined to key still refuse.
    for name in ("primary_key", "sort_key", "cache_key",
                 "foreign_key", "row_key", "partition_key",
                 "shard_key", "dedup_key", "idempotency_key",
                 "unique_key", "composite_key", "bucket_key",
                 "range_key", "index_key", "primarykey",
                 "cachekey", "openid_jwks", "saml_metadata",
                 "openid_discovery", "kerberos_principal",
                 "kerberos_keytab", "key_expiry_date",
                 "token_expiry_date", "token_purpose",
                 "key_owner", "token_tenant", "key_fingerprint",
                 "cert_fingerprint", "ssh_key_fingerprint",
                 "key_thumbprint", "cert_thumbprint",
                 "oauth_jwks_uri", "openid_jwks_uri",
                 "kerberos_kdc", "ldap_base_dn", "ldap_bind_dn",
                 "key_purpose", "cert_owner", "oauth_jwks",
                 "oauth_metadata", "token_fingerprint",
                 "key_created_at", "token_expires_at"):
        good_name(name)
    for name in ("api_key", "secret_key", "session_key",
                 "foo_key", "foobar_key", "primary_token",
                 "key_fingerprint_value"):
        bad_name(name)

    # B4-R6e-R1-R1: value carriers + auth/protocol +
    # reference tail refuse; true representation forms in
    # the same place stay legit.
    for carrier in ("encoded", "mac", "tag", "iv", "salted",
                    "digested", "base64", "code"):
        for head in ("auth", "oauth", "openid", "kerberos",
                     "saml"):
            for tail in ("count", "max", "status", "url",
                         "id"):
                bad_query(f"{carrier}_{head}_{tail}")
    for name in ("encoded_auth_count", "mac_auth_count",
                 "tag_auth_count", "iv_auth_count",
                 "salted_auth_count"):
        bad_name(name)
    for name in ("xz_auth_count", "utf8_auth_max",
                 "bcrypt_auth_count", "rsa_auth_max",
                 "zip_auth_count", "yaml_auth_count",
                 "gzip_auth_count", "auth_count", "auth_id"):
        good_name(name, "5")

    # B4-R6a-R2-R1-R1: auth-protocol kin and IdP vendors
    # joined to code/value refuse; reference tails pass.
    # Bare-code purpose heads refuse; reference code heads
    # stay legit.
    for head in ("gssapi", "krb5", "krb", "sasl", "scram",
                 "chap", "mschap", "peap", "ttls", "eapol",
                 "8021x", "digest", "basic", "srp", "opaque",
                 "sphinx", "sts", "idp", "2fa", "login",
                 "signin", "identity", "adfs", "okta",
                 "cognito", "keycloak", "digid", "bankid",
                 "eidas", "fedid", "spake", "pake", "pap",
                 "negotiate", "hotp", "auth0", "duo"):
        bad_query(f"{head}_code")
        bad_query(f"{head}_value")
        bad_query(f"{head}code")
        good.append(manifest(homepage=(
            f"https://example.test/x?{head}_server=ok")))
        good.append(manifest(homepage=(
            f"https://example.test/x?{head}_status=ok")))
    for name in ("confirmation_code", "activation_code",
                 "reset_code", "security_code", "invite_code",
                 "redeem_code", "claim_code", "login_code",
                 "signup_code", "pairing_code", "unlock_code",
                 "coupon_code", "promo_code", "gift_code",
                 "voucher_code", "license_code",
                 "registration_code", "device_code",
                 "user_code", "confirmationcode"):
        bad_name(name)
    for name in ("failure_code", "error_code", "status_code",
                 "country_code", "zip_code", "postal_code",
                 "language_code", "currency_code", "tax_code",
                 "reason_code", "result_code", "source_code",
                 "qr_code", "product_code", "gift_card",
                 "coupon_type", "reset_url",
                 "confirmation_status"):
        good_name(name)

    # B4-R6a-R1-R1-R1: sig look-through refuses; JSON keys
    # judge identically to query (opaque object ids pass,
    # digit-kin credential names refuse, both directions).
    for name in ("session_sig_id", "sess_sig_id",
                 "ses_sig_id", "sid_sig_id",
                 "session_signature_id", "sessionsigid",
                 "token2x", "oauth2"):
        bad_name(name)
    for name in ("session_foo_id", "session_device_id",
                 "session_browser_id", "session_record_id",
                 "session_plugin_id", "ses_foo_id",
                 "key_foo_file", "token_foo_type"):
        good_name(name)

    # B4-R6b-R1-R1-R2: fused unknown remainders/heads
    # refuse like separated spellings; unknown middle
    # before a weak state tail refuses; legit English
    # fused words stay legit.
    for name in ("keyfoobar", "authfoobar", "fookey",
                 "foobar_auth", "authqqqq", "keyqqqq",
                 "sidqqqq", "otpqqqq", "qqqkey", "qqqqkey",
                 "xyzkey", "keyqqqqqq", "tokenfoobar",
                 "foobartoken", "sigfoobar", "key_foobar",
                 "auth_foobar", "token_foo_state",
                 "key_foo_state", "session_foo_state",
                 "auth_foo_status"):
        bad_name(name)
    for name in ("keyboard", "author", "passenger",
                 "pineapple", "signal", "sidecar", "sesame",
                 "certain", "apiary", "tokyo", "bypass",
                 "turnkey", "monkeyvalue", "passwordless",
                 "token_device_state", "token_foo_count"):
        good_name(name)

    # B4-R6a-R3-R1-R1: network identifiers pass in every
    # path; fused/separated sid refusals unchanged;
    # plural-ids numeric count passes in every path.
    for name in ("ssid", "bssid", "essid", "capsid",
                 "ssids", "ssid_name", "wifi_ssid",
                 "mac_address"):
        good_name(name)
    for name in ("foosid", "devicesid", "serversid",
                 "foo_sid", "device_sid"):
        bad_name(name)
    for name in ("session_ids", "token_ids", "auth_ids",
                 "key_ids"):
        good.append(manifest(homepage=(
            f"https://example.test/x?{name}=5")))
        good.append(manifest(description=f"{name}: 5"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))
        good.append(manifest(extra={"deep": {name: "5"}}))
    bad.append(manifest(
        homepage=f"https://example.test/x?session_ids={v}"))
    bad.append(manifest(extra={"deep": {"session_ids": v}}))

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round5_sibling_matrix():
    # B4-R6 round-5 (wuse FAIL review 6410069850, list
    # 7839739091, head 47e383de): five same-class sibling
    # blockers, fixed structurally in the one normalization
    # layer -- carrier compound heads refuse by default
    # (reference / carrier / weak-prefix heads exempt,
    # purpose verb+noun one class across every carrier,
    # link a carrier), sign in the credential stem class,
    # reference tails serial/form/button plus data-key
    # qualifiers judged by word form, session object ids
    # judged by segment class, and credential + weak-tail
    # exemption structural (known non-object middles refuse
    # like unknown ones, bar_auth refuses). Four paths
    # (query / description / flag / JSON key) same judge.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}={value}"}]}))
        good.append(manifest(extra={"deep": {name: value}}))

    # Carrier compound head enumeration: protocol / vendor
    # heads, verb purpose codes, purpose heads across
    # value/data/hash, link carriers.
    for head in ("wpa", "wpa2", "wpa3", "wep", "google",
                 "microsoft", "apple", "github", "gitlab",
                 "facebook", "amazon", "yahoo", "keystone",
                 "biometric", "tls", "ssl"):
        for carrier in ("code", "value"):
            bad_query(f"{head}_{carrier}")
        bad_query(f"{head}code")
        bad_query(f"{head}value")
    for name in ("confirm_code", "activate_code",
                 "register_code", "enroll_code", "pair_code",
                 "emergency_code", "rescue_code",
                 "checkin_code", "vault_code", "magic_link",
                 "invite_link", "reset_link", "wpacode",
                 "googlevalue", "confirmationvalue",
                 "magiclink"):
        bad_name(name)
    for head in ("confirmation", "activation", "reset",
                 "invite", "redeem", "claim", "pairing",
                 "unlock", "coupon", "gift", "voucher",
                 "license", "registration", "security",
                 "emergency", "confirm", "register"):
        for carrier in ("value", "data", "hash"):
            bad_query(f"{head}_{carrier}")
    # sign stem class.
    for name in ("token_sign", "key_sign", "auth_sign",
                 "session_sign", "tokensign", "sign_token",
                 "sign_value", "session_sign_id"):
        bad_name(name)
    # Known-object weak-tail exemption enumeration.
    for name in ("bar_auth", "token_bar_state",
                 "key_bar_state", "auth_bar_status",
                 "session_bar_state", "token_area_state",
                 "token_reason_state", "token_source_state",
                 "token_http_state", "token_qr_state",
                 "token_exit_state", "token_return_state",
                 "token_dial_state", "token_foo_state",
                 "tokenbarstate", "barauth"):
        bad_name(name)
    for name in ("foo_key", "foobar_key", "api_key",
                 "secret_key", "security_key", "magic_key",
                 "google_key", "session_state_id",
                 "session_id", "session_token_id"):
        bad_name(name)

    # Reference class: serial/form/button tails, data-key
    # qualifiers, session object ids, reference carrier
    # heads, carrier heads, weak-prefix heads.
    for name in ("cert_serial", "cert_serial_number",
                 "key_serial", "token_serial", "login_form",
                 "login_button", "business_key",
                 "technical_key", "logical_key",
                 "physical_key", "hash_key",
                 "public_key", "businesskey", "hashkey",
                 "certserial", "loginform",
                 "session_tenant_id", "session_org_id",
                 "session_project_id", "session_group_id",
                 "session_role_id", "session_workspace_id",
                 "session_zone_id", "session_vendor_id",
                 "session_product_id", "session_platform_id",
                 "session_category_id", "session_owner_id",
                 "session_purpose_id", "session_date_id",
                 "session_fingerprint_id", "session_file_id",
                 "session_client_id", "session_foo_id",
                 "session_user_id", "session_device_id",
                 "session_account_id", "sessiontenantid",
                 "token_device_state", "failure_code",
                 "error_code", "error_value", "status_code",
                 "country_code", "zip_code", "postal_code",
                 "language_code", "currency_code", "tax_code",
                 "reason_code", "result_code", "source_code",
                 "qr_code", "product_code", "area_code",
                 "bar_code", "color_code", "http_code",
                 "exit_code", "return_code", "encoded_value",
                 "hash_value", "base64_value", "user_data",
                 "app_data", "state_value", "server_value",
                 "gift_card", "coupon_type", "reset_url",
                 "confirmation_status", "primary_key",
                 "sort_key", "cache_key", "monkeyvalue",
                 "barcode", "encode", "decode", "oauth_server",
                 "oauth_status", "login_url", "token_id",
                 "auth_id", "key_id", "cert_id",
                 "key_fingerprint", "token_purpose",
                 "signing_algorithm", "signal", "keyboard",
                 "author", "ssid", "wifi_ssid",
                 "xz_auth_count", "utf8_auth_max",
                 "bcrypt_auth_count", "rsa_auth_max",
                 "zip_auth_count", "yaml_auth_count"):
        good_name(name)
    for name in ("auth_tokens", "auth_secrets",
                 "session_tokens", "sessions", "session_ids"):
        good.append(manifest(homepage=(
            f"https://example.test/x?{name}=5")))
        good.append(manifest(description=f"{name}: 5"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round6_sibling_matrix():
    # B4-R6 round-6 (wuse FAIL review 6410592106, list
    # 7840659699, head 6594a0d2): six same-class sibling
    # blockers, fixed by semantic class in the one
    # normalization layer -- channel/security heads vs
    # classification heads, credential transport carriers
    # (phrase/word/mnemonic/ticket, bearer url), sign
    # segment boundary, data-key qualifier semantic class
    # (word-form suffixes abolished), session descriptor
    # segment class (only state/status true descriptors),
    # compound credential head + state weak tail and
    # terminal auth. Named variants + generated sibling
    # families, four paths (query / description / flag /
    # JSON key) same judge; legit baseline zero false block.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}={value}"}]}))
        good.append(manifest(extra={"deep": {name: value}}))

    def good_query(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))

    # R1 reference head: channel/security heads refuse with
    # every value carrier, fused/camel/hyphen alike;
    # classification/result/locator heads pass.
    for name in ("email_code", "email_link", "email_value",
                 "phone_code", "phone_link", "secure_code",
                 "secure_value", "secure_link", "download_code",
                 "download_link", "home_code", "emailcode",
                 "downloadcode", "securecode", "phonecode",
                 "wifi_code", "wifi_value", "wifi_link"):
        bad_name(name)
    for head in ("email", "mail", "sms", "phone", "telephone",
                 "voice", "push", "call", "secure", "download",
                 "wifi", "wireless", "bluetooth", "hotspot",
                 "home", "garage", "wallet", "signed",
                 "presigned"):
        for carrier in ("code", "value", "link", "data",
                        "hash"):
            bad_query(f"{head}_{carrier}")
        bad_query(f"{head}code")
        bad_query(f"{head.title()}Code")
        bad_query(f"{head}-code")
    for head in ("outcome", "decision", "action", "stage",
                 "phase", "level", "district", "grade", "rank",
                 "priority", "severity", "risk", "quality",
                 "unit", "style", "shape", "brand", "model",
                 "batch", "order", "invoice", "cause", "origin",
                 "destination", "patient", "student", "partner",
                 "teacher", "driver"):
        for carrier in ("code", "value"):
            good_query(f"{head}_{carrier}")
        good_query(f"{head}code")
    for name in ("dress_code", "author_code", "passage_code",
                 "sidecar_code", "cert_serial_status",
                 "event_code", "type_code", "failure_code",
                 "country_code", "qr_code", "verdict_code",
                 "finding_code", "diagnosis_code",
                 "department_code", "division_code",
                 "section_code", "chapter_code", "clause_code",
                 "score_code", "rating_code", "answer_code",
                 "question_code", "course_code", "class_code",
                 "subject_code", "school_code", "hospital_code",
                 "doctor_code", "manager_code", "parent_code",
                 "child_code", "family_code", "artist_code",
                 "player_code", "game_code", "harvest_code",
                 "festival_code", "castle_code", "freedom_code",
                 "trade_code"):
        good_name(name)

    # R2 carrier class: phrase/word/mnemonic/ticket with a
    # credential-semantic head, bearer url; classification
    # and object heads with the same carriers stay legit,
    # metadata nouns never become carriers.
    for name in ("seed_phrase", "magic_phrase", "wpa_phrase",
                 "confirm_phrase", "mnemonic_phrase",
                 "wallet_mnemonic", "magic_word", "seed_word",
                 "signed_url", "presigned_url", "signed_uri",
                 "magic_url", "invite_url", "confirm_ticket",
                 "magic_ticket", "secure_ticket", "email_ticket",
                 "session_tenantphrase_id", "recovery_phrase",
                 "backup_phrase", "secret_phrase",
                 "wallet_phrase", "crypto_mnemonic",
                 "bitcoin_mnemonic", "seed_mnemonic",
                 "mnemonic_word", "magic_words", "seed_words",
                 "code_word", "secret_word", "auth_word",
                 "login_word", "security_phrase",
                 "verification_phrase", "access_ticket",
                 "auth_ticket", "session_ticket", "sso_ticket",
                 "oauth_ticket", "reset_ticket", "invite_ticket",
                 "kerberos_ticket", "login_ticket",
                 "device_ticket", "signed_link",
                 "presigned_link", "signed_data", "magic_uri",
                 "invite_uri", "presigned_uri", "seedphrase",
                 "magicphrase", "signedurl", "inviteurl",
                 "confirmticket", "emailticket",
                 "walletmnemonic", "mnemonicphrase",
                 "magicword", "seedword", "ledger_phrase"):
        bad_name(name)
    for name in ("foo_phrase", "bar_phrase", "catch_phrase",
                 "search_phrase", "exact_phrase", "stop_word",
                 "search_word", "event_ticket",
                 "support_ticket", "help_ticket", "movie_ticket",
                 "train_ticket", "flight_ticket",
                 "concert_ticket", "season_ticket",
                 "foo_ticket", "foo_info", "blorp_record",
                 "seed_info", "google_url", "reset_url",
                 "login_url", "token_url", "oauth_url",
                 "confirmation_url", "download_url",
                 "share_url"):
        good_name(name)

    # R3 sign segment boundary: dictionary and road sign
    # pass, credential sign refuses.
    for name in ("signal_code", "design_code",
                 "assignment_code", "traffic_sign",
                 "sign_board", "signatory_id", "road_sign",
                 "street_sign", "stop_sign", "warning_sign",
                 "sign_type", "sign_id", "sign_name",
                 "sign_status", "sign_url", "sign_algorithm",
                 "designer_code", "resign_code", "ensign_code",
                 "signal_value", "assignment_value",
                 "signatory_code"):
        good_name(name)
    for name in ("token_sign", "key_sign", "auth_sign",
                 "session_sign", "sign_token", "sign_value",
                 "sign_code", "sign_data", "tokensign",
                 "signtoken"):
        bad_name(name)

    # R4 data-key qualifier semantic class, both ways,
    # fused alike; unknown non-word qualifiers refuse.
    for head in ("agent", "payment", "wireless",
                 "application", "personal", "confidential",
                 "sensitive", "management", "authority",
                 "active", "digital", "electronic",
                 "magnetic", "anonymous", "principal",
                 "permission", "exclusive", "protective",
                 "official", "authentic", "current",
                 "assistant", "email", "profile", "home",
                 "billing", "banking", "financial", "finance",
                 "money", "cash", "credit", "debit", "app",
                 "service", "system", "admin", "root", "user",
                 "account", "customer", "server", "host",
                 "device", "network", "identity", "valid",
                 "expired", "revoked", "google", "magic",
                 "security",
                 "encrypted", "verified", "foo", "foobar"):
        bad_query(f"{head}_key")
        bad_query(f"{head}key")
    for head in ("modern", "common", "major", "minor",
                 "upper", "lower", "first", "second", "third",
                 "single", "double", "simple", "empty", "null",
                 "plain", "clear", "text", "string", "data",
                 "word", "line", "fourth", "fifth", "tenth",
                 "last", "next", "previous", "triple", "top",
                 "bottom", "left", "right", "inner", "outer",
                 "main", "node", "leaf",
                 "front", "back", "start", "end", "final",
                 "initial", "original", "default", "custom",
                 "special", "general", "normal", "regular",
                 "standard", "abstract", "concrete", "formal",
                 "big", "small", "large", "short", "long",
                 "full", "partial", "complete", "number",
                 "numeric", "integer", "boolean", "char",
                 "list", "array", "set", "outcome", "decision",
                 "stage", "level", "grade", "rank", "priority",
                 "severity", "risk", "quality", "unit", "style",
                 "shape", "brand", "model", "batch", "order",
                 "invoice", "business", "technical", "logical",
                 "physical", "corporate", "commercial",
                 "virtual", "generic", "public",
                 "hash", "primary", "sort", "cache", "foreign",
                 "partition", "dedup", "idempotency", "manual",
                 "dynamic", "static", "constant", "variable",
                 "nested", "flat", "indexed"):
        good_query(f"{head}_key")
        good_query(f"{head}key")

    # R5 session descriptor segment class: object segments
    # pass, true descriptors and credential/carrier
    # segments refuse.
    for meta in ("provider", "service", "subject", "domain",
                 "server", "host", "location", "realm",
                 "store", "source", "issuer", "audience",
                 "type", "name", "env", "language", "endpoint",
                 "method", "format", "version", "info",
                 "detail", "tenant", "org", "project", "group",
                 "role", "workspace", "zone", "vendor",
                 "product", "platform", "category", "owner",
                 "purpose", "date", "fingerprint", "file",
                 "client", "user", "device", "account", "foo"):
        good_query(f"session_{meta}_id")
        good_query(f"session{meta}id")
    for name in ("session_id", "session_state_id",
                 "session_status_id",
                 "session_state_status_id",
                 "session_status_state_id",
                 "session_state_info_id",
                 "session_info_state_id", "session_token_id",
                 "session_key_id", "session_cookie_id",
                 "session_oauth_id", "session_sig_id",
                 "session_sign_id", "session_code_id",
                 "session_value_id", "session_phrase_id",
                 "session_ticket_id", "ses_state_id",
                 "sid_status_id"):
        bad_name(name)

    # R6 weak tail / terminal auth: compound credential
    # head + state weak tail refuses whatever the head
    # composition; terminal auth refuses whatever the head
    # class; single credential segment, config tail and
    # object middle stay legit.
    for name in ("token_secret_state", "token_auth_state",
                 "email_auth", "phone_auth", "token_bar_state",
                 "login_auth", "secret_token_state",
                 "auth_secret_state", "session_secret_state",
                 "token_password_state", "token_cookie_state",
                 "auth_token_state", "session_cookie_state",
                 "client_secret_status", "private_key_status",
                 "access_token_status", "token_secret_info",
                 "token_auth_status", "sms_auth", "mail_auth",
                 "wifi_auth", "home_auth", "profile_auth",
                 "device_auth", "system_auth", "mobile_auth",
                 "browser_auth", "user_auth", "bar_auth",
                 "foobar_auth", "google_auth"):
        bad_name(name)
    for name in ("token_state", "session_state", "auth_state",
                 "secret_state", "api_key_status",
                 "apikey_status", "passcode_status",
                 "session_state_status", "token_device_state",
                 "session_cookie_secure",
                 "session_cookie_httponly",
                 "session_cookie_samesite",
                 "cert_serial_status", "cert_serial_info",
                 "key_serial_status", "token_serial_state",
                 "mfa_enabled", "passwordless",
                 "token_outcome_state"):
        good_name(name)

    # Non-blocker定案 and legit baseline contrasts.
    for name in ("qr_code", "windows_code", "ethernet_code",
                 "profile_code", "meta_code", "server_code",
                 "host_code", "state_link", "failure_code",
                 "error_code", "status_code", "country_code",
                 "zip_code", "postal_code", "language_code",
                 "currency_code", "tax_code", "reason_code",
                 "result_code", "source_code", "product_code",
                 "area_code", "bar_code", "color_code",
                 "http_code", "exit_code", "return_code",
                 "error_value", "encoded_value", "hash_value",
                 "base64_value", "user_data", "app_data",
                 "state_value", "server_value", "gift_card",
                 "coupon_type", "confirmation_status",
                 "primary_key", "sort_key", "cache_key",
                 "monkeyvalue", "barcode", "encode", "decode",
                 "oauth_server", "oauth_status", "token_id",
                 "auth_id", "key_id", "cert_id",
                 "key_fingerprint", "token_purpose",
                 "signing_algorithm", "signal", "keyboard",
                 "author", "ssid", "wifi_ssid", "xz_auth_count",
                 "utf8_auth_max", "bcrypt_auth_count",
                 "rsa_auth_max", "zip_auth_count",
                 "yaml_auth_count"):
        good_name(name)
    for name in ("foo_value", "foo_code", "google_code",
                 "google_value", "wpa_code", "wpa2_value",
                 "microsoft_code", "apple_code", "github_code",
                 "biometric_code", "tls_code", "ssl_code",
                 "confirm_code", "magic_link", "invite_link",
                 "reset_link", "vault_code", "api_key",
                 "secret_key", "session_key", "foo_key",
                 "foobar_key", "security_key", "magic_key",
                 "google_key"):
        bad_name(name)
    # Plural transport carrier numeric count passes.
    for name in ("auth_tickets", "token_tickets", "sessions",
                 "tokens", "session_ids", "auth_retries"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        good.append(manifest(description=f"{name}: 5"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))
        bad_query(name)

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round7_sibling_matrix():
    # B4-R6 round-7 (wuse FAIL review 6412491673, list
    # 7843862557, head 82e38265): five same-class sibling
    # blockers, fixed by semantic / word class in the one
    # normalization layer -- dictionary-word reference heads
    # vs nonce non-words, biometric/channel security heads
    # winning classification collisions, sign dictionary
    # compounds as one token class, data-key qualifiers by
    # identity/role vs descriptor class (classification
    # table never a data-key放行依据, digit kin same judge),
    # bare credential and payment/identity stems in the
    # stem pipeline. Named variants + sibling families,
    # four paths (query / description / flag / JSON key)
    # same judge; non-blocker定案 unchanged. Round-5/6
    # tenant/parent/child_key and local/remote/external/
    # internal_key expectations superseded by this list.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}={value}"}]}))
        good.append(manifest(extra={"deep": {name: value}}))

    def good_query(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))

    # R1 reference head word class: unlisted common nouns
    # and identifier nouns pass, nonce non-words refuse.
    for head in (
            "recipe", "volcano", "glacier", "telescope",
            "violin", "guitar", "umbrella", "pencil",
            "ladder", "mirror", "candle", "carpet",
            "blanket", "helmet", "harbor", "lighthouse",
            "waterfall", "desert", "jungle", "meadow",
            "canyon", "peninsula", "orchestra", "symphony",
            "ballet", "opera", "poem", "essay", "menu",
            "cuisine", "flavor", "aroma", "texture",
            "fabric", "leather", "marble", "granite",
            "timber", "bamboo", "cotton", "silk", "wool",
            "linen", "quinoa", "fjord", "tundra", "savanna",
            "monsoon", "eclipse", "comet", "asteroid",
            "nebula", "galaxy", "planet", "orbit", "lunar",
            "stellar", "cosmic", "atomic", "quantum",
            "photon", "neutron", "electron", "proton",
            "molecule", "crystal", "emerald", "sapphire",
            "ruby", "pearl", "amber", "ivory", "bronze",
            "golden", "titanium", "carbon", "oxygen",
            "hydrogen", "nitrogen", "helium", "neon",
            "xenon", "radon", "uranium", "plutonium",
            "zebra", "giraffe", "elephant", "penguin",
            "koala", "panda", "tiger", "leopard", "cheetah",
            "rhino", "hippo", "crocodile", "octopus",
            "jellyfish", "butterfly", "dragonfly", "firefly",
            "ladybug", "grasshopper", "caterpillar",
            "turtle", "frog", "toad", "snake", "lizard",
            "gecko", "chameleon", "iguana", "python",
            "cobra", "viper", "eagle", "falcon", "hawk",
            "owl", "raven", "crow", "sparrow", "robin",
            "finch", "heron", "stork", "crane", "peacock",
            "flamingo", "ostrich", "emu", "kiwi", "puffin",
            "albatross", "isbn", "issn", "sku", "upc",
            "ean", "rgb"):
        good_name(f"{head}_code")
        good_query(f"{head}code")
        good_query(f"{head.title()}Code")
        good_query(f"{head}-code")
    for head in ("banana", "kangaroo", "xylophone",
                 "avocado", "notebook", "sandwich",
                 "cinnamon", "porcelain", "velvet",
                 "lantern", "compass", "monkey", "donkey",
                 "turkey", "hockey", "mercury", "venus",
                 "jupiter", "saturn", "neptune", "pluto",
                 "walnut", "hazelnut", "almond", "cashew",
                 "mango", "papaya", "lychee", "durian"):
        good_query(f"{head}_code")
        good_query(f"{head}_value")
    for name in ("foo_code", "foo_value", "foobar_code",
                 "blorp_code", "blorp_value", "wpa_code",
                 "google_code", "dress_code", "author_code",
                 "outcome_code"):
        (bad_name if name not in (
            "dress_code", "author_code", "outcome_code")
         else good_name)(name)

    # R2 security head class: biometric and channel names
    # refuse with carriers and the key noun, security
    # meaning wins a classification collision.
    for name in ("fingerprint_code", "fingerprint_value",
                 "faceid_code", "faceid_value", "face_code",
                 "thumbprint_code", "face_id_code",
                 "teams_code", "teams_value", "facetime_code",
                 "facetime_value", "fingerprint_key",
                 "face_key", "fingerprintkey", "facekey",
                 "teamskey", "facetimekey", "fingerprintcode",
                 "facecode", "teamscode", "facetimecode",
                 "biometric_code", "voice_code", "palm_code",
                 "iris_code", "retina_code", "voiceprint_code",
                 "touchid_code"):
        bad_name(name)
    for head in ("zoom", "slack", "discord", "skype",
                 "webex", "whatsapp", "telegram",
                 "messenger", "palmprint", "facial",
                 "captcha", "netflix", "spotify", "steam",
                 "paypal"):
        bad_query(f"{head}_code")
        bad_query(f"{head}_key")
    for name in ("team_code", "signal_code",
                 "key_fingerprint", "face_type",
                 "fingerprint_status"):
        good_name(name)

    # R3 sign dictionary compounds pass, credential sign
    # compounds refuse.
    for name in ("signpost_code", "signpost_value",
                 "signet_code", "signoff_code",
                 "signage_code", "signboard_code",
                 "designated_code", "resignation_code",
                 "consignment_code", "signpostcode",
                 "signagecode", "designatedcode",
                 "sign_post_code", "sign_board_code",
                 "signal_code", "design_code",
                 "assignment_code", "traffic_sign",
                 "sign_board", "road_sign", "sign_type",
                 "sign_id"):
        good_name(name)
    for name in ("sign_token", "token_sign", "sign_value",
                 "session_sign_id", "sign_code", "sign_data"):
        bad_name(name)

    # R4 data-key qualifier class, both ways: identity /
    # role / ownership qualifiers refuse, descriptor /
    # data-structure qualifiers pass, digit kin same judge.
    for head in (
            "tenant", "org", "team", "project", "member",
            "guest", "visitor", "username", "owner",
            "issuer", "vendor", "partner", "customer",
            "client", "holder", "bearer", "signer",
            "operator", "employee", "staff", "worker",
            "manager", "leader", "chief", "officer",
            "captain", "driver", "pilot", "farmer",
            "doctor", "nurse", "teacher", "student",
            "patient", "author", "artist", "writer",
            "singer", "actor", "player", "parent",
            "child", "family", "person", "human",
            "friend", "boss", "user", "account", "admin",
            "agent"):
        bad_name(f"{head}_key")
        bad_query(f"{head}key")
    for head in ("cousin", "uncle", "aunt", "husband",
                 "wife", "spouse", "sibling", "brother",
                 "sister", "mother", "father", "son",
                 "daughter", "landlord", "resident",
                 "citizen", "voter", "merchant", "seller",
                 "buyer", "supplier", "contractor",
                 "consultant", "intern", "volunteer",
                 "donor", "subscriber", "developer",
                 "designer", "engineer", "lawyer", "company",
                 "department", "division", "branch",
                 "group", "role", "organization",
                 "workspace", "house", "apartment",
                 "building", "gate", "locker", "vehicle",
                 "truck", "machine", "computer", "laptop",
                 "phone", "camera", "router"):
        bad_query(f"{head}_key")
    for head in (
            "spatial", "temporal", "textual", "sorting",
            "entity", "entry", "edge", "vertex", "route",
            "setting", "flag", "toggle", "experiment",
            "variant", "segment", "cohort", "campaign",
            "zip", "postal", "slug", "handle", "ordinal",
            "cardinal", "nominal", "categorical", "deep",
            "shallow", "wide", "narrow", "tiny", "huge",
            "mini", "micro", "macro", "global", "local",
            "remote", "specific", "structural",
            "functional", "semantic", "syntactic",
            "lexical", "readonly", "hidden", "visible",
            "optional"):
        good_name(f"{head}_key")
        good_query(f"{head}key")
    for name in ("readonly2_key", "hidden2_key",
                 "visible2_key", "optional2_key",
                 "readonly2key", "spatial2_key",
                 "external_key", "internal_key",
                 "public_key", "business_key",
                 "primary_key", "sort_key", "cache_key",
                 "kangaroo_key", "avocado_key",
                 "notebook_key", "velvet_key"):
        good_name(name)
    for name in ("foo_key", "foobar_key", "payment_key",
                 "billing_key", "personal_key",
                 "confidential_key", "email_key",
                 "google_key", "agent_key", "key_teacher",
                 "key_boss"):
        bad_name(name)

    # R5 bare credential and payment/identity stems refuse
    # in every path, fused and digit kin alike; metadata
    # remainders and ambiguous bare nouns pass.
    for name in ("mnemonic", "cvv", "cvc", "ssn",
                 "credit_card", "card_number", "cardnumber",
                 "bank_card", "debit_card", "bank_account",
                 "routing_number", "account_number", "iban",
                 "social_security_number", "tax_id",
                 "passport_number", "driver_license",
                 "license_number", "mnemonic2", "cvv2",
                 "ssn2", "iban2", "creditcard", "debitcard",
                 "bankaccount", "accountnumber",
                 "routingnumber", "passportnumber",
                 "licensenumber", "socialsecuritynumber",
                 "driverlicense", "taxid", "prepaid_card",
                 "charge_card", "atm_card", "card_cvv",
                 "card_pin", "card_expiry",
                 "credit_card_number", "credit_card_expiry",
                 "bank_account_number", "routing_code",
                 "sort_code", "swift_code", "iban_number",
                 "tax_number", "passport_id", "license_id",
                 "national_insurance_number",
                 "social_insurance_number", "bank_details",
                 "passphrase", "privatekey", "seedphrase",
                 "pin_number"):
        bad_name(name)
    for name in ("foo_info", "blorp_record", "seed_info",
                 "google_url", "foo_phrase", "qr_code",
                 "windows_code", "ethernet_code",
                 "profile_code", "meta_code", "server_code",
                 "host_code", "state_link", "token_state",
                 "api_key_status", "session_cookie_secure",
                 "token_device_state", "cert_serial_status",
                 "seed", "wallet", "keystore", "gift_card",
                 "credit_card_type", "debit_card_type",
                 "bank_account_type", "bank_account_balance",
                 "card_type", "card_status", "cvv_status",
                 "mnemonic_status", "passport_type",
                 "passport_status", "passport_expiry",
                 "license_type", "license_expiry",
                 "tax_code", "account_code", "sort_key"):
        good_name(name)
    # Plural payment noun with a numeric value is a count.
    for name in ("credit_cards", "bank_accounts",
                 "sessions", "session_ids"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        good.append(manifest(description=f"{name}: 5"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))
        bad_query(name)

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_wuse_b4r6_round8_sibling_matrix():
    # B4-R6 round-8 (wuse FAIL review 6414170466, list
    # 7846751288, head 41d1eb61): round-7 named variants
    # all closed, four same-class sibling blockers -- the
    # word-class judge was vowel morphology + a nonce
    # blacklist + vendor/identity/security enumeration, so
    # unlisted same-class words passed. Fixed at the root
    # in the one normalization layer: real lexicon
    # membership (app/_word_lexicon.py, corpus-attested
    # common words) + derivation, biometric stem
    # derivation, identity semantic field + agentive
    # derivation, payment/identity stem pairs in either
    # word order. Nonce blacklist deleted; vendor/channel
    # lists keep only protocol class and dictionary-word
    # proper-name collisions (monday / teams kin), a
    # non-dictionary proper name refuses by lexicon
    # membership alone. Named variants + unlisted sibling
    # families + legit baseline, four paths (query /
    # description / flag / JSON key) same judge,
    # fused/camel/hyphen/digit-kin alike; non-blocker
    #定案 unchanged.
    v = "abc123def456"
    bad, good = [], []

    def bad_name(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(description=f"{name}: {v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                                             f"run --{name}={v}"}]}))
        bad.append(manifest(extra={"deep": {name: v}}))

    def bad_query(name):
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))

    def good_name(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))
        good.append(manifest(description=f"{name}: {value}"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}={value}"}]}))
        good.append(manifest(extra={"deep": {name: value}}))

    def good_query(name, value="ok"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}={value}"))

    # R1 reference-head word class is lexicon membership:
    # unlisted nonce and unlisted vendor proper names
    # refuse, unlisted common nouns pass. Three-way
    # proof: nonce set + vendor set + noun set, none of
    # them listed in a field table.
    for head in ("glorp", "snarp", "quib", "florp",
                 "mavix", "zorblax", "snizzle", "quizzle",
                 "krelp", "wumbo", "blorple", "snorple",
                 "zorple", "flibber", "quibber"):
        bad_name(f"{head}_code")
        bad_query(f"{head}_value")
        bad_query(f"{head}code")
        bad_query(f"{head.title()}Code")
        bad_query(f"{head}-code")
    for head in ("shopify", "airtable", "hubspot",
                 "zendesk", "asana", "trello", "jira",
                 "monday", "clickup", "basecamp",
                 "salesforce", "servicenow", "datadog",
                 "splunk", "atlassian", "confluence",
                 "outlook", "workday", "notion", "stripe",
                 "microsoft", "github", "gitlab",
                 "instagram", "tiktok", "snapchat",
                 "pinterest", "linkedin", "dropbox",
                 "figma", "canva", "nvidia", "samsung",
                 "huawei", "xiaomi", "alibaba", "tencent",
                 "baidu", "bytedance", "uber", "lyft",
                 "airbnb", "expedia", "paypal", "amex",
                 "openai", "chatgpt", "perplexity",
                 "deepseek", "qwen", "docusign", "netflix",
                 "spotify", "steam", "playstation",
                 "nintendo", "disney", "twitch", "twitter",
                 "oracle", "adobe", "intel", "mastercard",
                 "anthropic", "copilot", "mistral",
                 "claude", "google", "apple", "facebook",
                 "amazon", "yahoo", "ledger"):
        bad_name(f"{head}_code")
        bad_query(f"{head}_key")
        bad_query(f"{head}code")
        bad_query(f"{head}key")
    for head in ("avalanche", "blizzard", "orchard",
                 "vineyard", "prairie", "iceberg",
                 "earthquake", "tsunami", "hurricane",
                 "tornado", "cyclone", "drought", "flood",
                 "wildfire", "rainbow", "thunder",
                 "lightning", "snowflake", "icicle",
                 "puddle", "stream", "seashore",
                 "coastline", "cliff", "cave", "cavern",
                 "grotto", "dune", "oasis", "mirage",
                 "horizon", "sunset", "sunrise",
                 "twilight", "midnight", "dawn", "dusk",
                 "autumn", "spring", "summer", "winter",
                 "harvest", "festival", "carnival",
                 "parade", "circus", "theater", "museum",
                 "library", "bakery", "brewery",
                 "distillery", "pasture", "meadow",
                 "forest", "jungle", "desert", "island",
                 "beach", "coast", "harbor", "airport",
                 "station", "terminal", "depot",
                 "cottage", "villa", "mansion", "palace",
                 "castle", "fortress", "tower",
                 "lighthouse", "windmill", "factory",
                 "workshop", "studio", "market", "mall",
                 "bazaar", "butchery", "grocery",
                 "pharmacy", "hospital", "clinic",
                 "school", "college", "university",
                 "cinema", "restaurant", "cafe", "bistro",
                 "diner", "bar", "pub", "tavern", "inn",
                 "hotel", "motel", "hostel", "resort",
                 "casino", "gym", "stadium", "arena",
                 "church", "temple", "mosque",
                 "synagogue", "chapel", "monastery",
                 "convent", "prison", "jail",
                 "courthouse", "laboratory",
                 "observatory", "dormitory",
                 "auditorium", "gymnasium", "aquarium",
                 "planetarium", "cemetery", "graveyard",
                 "pantry", "laundry", "nursery",
                 "classroom", "bedroom", "bathroom",
                 "greenhouse", "treehouse", "blueprint",
                 "imprint", "newsprint", "screenprint",
                 "recipe", "volcano", "zebra", "kangaroo",
                 "dragonfly", "quinoa", "isbn", "sku",
                 "rgb"):
        good_query(f"{head}_code")
        good_query(f"{head}_value")

    # R2 security head class by stem derivation:
    # body/voice/speaker + print compounds and -al
    # adjectives from a biometric stem refuse; channel
    # proper names refuse by lexicon membership, listed
    # or not. Non-body print compounds pass.
    for head in ("retinal", "handprint", "knuckleprint",
                 "speakerprint", "palmprint",
                 "voiceprint", "fingerprint",
                 "thumbprint", "face", "faceid",
                 "touchid", "palm", "iris", "retina",
                 "facial", "ocular", "auditory", "vocal",
                 "nasal", "oral", "dental", "visual",
                 "olfactory", "gustatory", "tactile",
                 "gait", "vein", "liveness", "captcha",
                 "toeprint", "heelprint", "lipprint",
                 "earprint", "noseprint", "footprint"):
        bad_name(f"{head}_code")
        bad_query(f"{head}_key")
        bad_query(f"{head}code")
    for head in ("mattermost", "zulip", "threema",
                 "kakaotalk", "teams", "zoom", "slack",
                 "discord", "skype", "telegram",
                 "messenger", "hangouts", "facetime",
                 "whatsapp", "webex"):
        bad_name(f"{head}_code")
        bad_query(f"{head}_key")
        bad_query(f"{head}code")
        bad_query(f"{head}key")
    for name in ("team_code", "signal_code",
                 "key_fingerprint", "face_type",
                 "fingerprint_status", "blueprint_code",
                 "imprint_code", "newsprint_code",
                 "screenprint_code"):
        good_name(name)

    # R3 sign dictionary compounds still pass (round-7
    # PASS, named), credential sign still refuses.
    for name in ("signpost_code", "signage_code",
                 "signboard_code", "signoff_code",
                 "designated_code", "resignation_code",
                 "consignment_code", "sign_code",
                 "sign_token"):
        (good_name if name not in ("sign_code",
                                   "sign_token")
         else bad_name)(name)

    # R4 data-key identity class by semantic field +
    # agentive derivation, both orders, fused and digit
    # kin alike; descriptor class passes by lexicon
    # membership, data-structure -er nouns included.
    for head in ("director", "supervisor", "executive",
                 "broker", "teller", "clerk", "cashier",
                 "janitor", "receptionist", "lifeguard",
                 "paramedic", "trader", "dealer",
                 "coordinator", "stakeholder", "barista",
                 "grandma", "grandpa", "stepmother",
                 "stepfather", "pharmacy", "warehouse",
                 "cafe", "attic", "basement", "cellar",
                 "inspector", "auditor", "advisor",
                 "instructor", "chancellor", "treasurer",
                 "solicitor", "barrister", "magistrate",
                 "constable", "sheriff", "detective",
                 "investigator", "examiner", "appraiser",
                 "assessor", "collector", "hunter",
                 "fisher", "miner", "tailor", "butcher",
                 "mason", "potter", "weaver", "brewer",
                 "grocer", "florist", "smith", "porter",
                 "usher", "valet", "butler", "maid",
                 "housekeeper", "nanny", "babysitter",
                 "caretaker", "custodian",
                 "groundskeeper", "medic", "midwife",
                 "orderly", "optician", "dietitian",
                 "fireman", "policeman", "postman",
                 "salesman", "businessman", "spokesman",
                 "chairman", "foreman", "craftsman",
                 "fisherman", "guardian", "warden",
                 "keeper", "attendant", "assistant",
                 "accountant", "bookkeeper", "banker",
                 "realtor", "borrower", "lender",
                 "creditor", "debtor", "payer",
                 "beneficiary", "stepbrother",
                 "stepsister", "stepson", "stepdaughter",
                 "godmother", "godfather", "motherinlaw",
                 "fatherinlaw", "ancestor", "descendant",
                 "heir", "heiress", "successor",
                 "relative", "twin", "newborn",
                 "adolescent", "senior", "junior",
                 "freshman", "graduate", "pupil",
                 "scholar", "apprentice", "mentor",
                 "king", "queen", "prince", "princess",
                 "duke", "duchess", "lord", "lady",
                 "knight", "baron", "earl", "sultan",
                 "emperor", "monarch", "priest", "monk",
                 "nun", "rabbi", "imam", "bishop", "pope",
                 "pastor", "chaplain", "missionary",
                 "preacher", "saint", "prophet",
                 "admiral", "commander", "marshal",
                 "sailor", "veteran", "warrior",
                 "champion", "hero", "villain", "thief",
                 "robber", "burglar", "murderer",
                 "killer", "prisoner", "captive",
                 "master", "servant", "syndicate",
                 "consortium", "cooperative",
                 "partnership", "conglomerate", "guild",
                 "federation", "alliance", "coalition",
                 "assembly", "parliament", "congress",
                 "senate", "cabinet", "commission",
                 "panel", "jury", "tribunal", "academy",
                 "institute", "regiment", "battalion",
                 "brigade", "platoon", "squadron",
                 "fleet", "crew", "army", "navy",
                 "kitchen", "bathroom", "bedroom",
                 "hallway", "corridor", "balcony",
                 "terrace", "patio", "porch", "garden",
                 "orchard", "vineyard", "pasture",
                 "meadow", "forest", "jungle", "desert",
                 "island", "beach", "coast", "harbor",
                 "airport", "station", "terminal",
                 "cottage", "villa", "mansion", "palace",
                 "castle", "fortress", "tower",
                 "lighthouse", "factory", "workshop",
                 "studio", "market", "mall", "bakery",
                 "grocery", "restaurant", "bistro",
                 "diner", "tavern", "hostel", "resort",
                 "casino", "stadium", "arena", "church",
                 "temple", "mosque", "synagogue",
                 "chapel", "monastery", "convent",
                 "prison", "jail", "courthouse",
                 "laboratory", "dormitory", "auditorium",
                 "gymnasium", "aquarium", "cemetery",
                 "pantry", "laundry", "nursery",
                 "classroom", "greenhouse", "treehouse",
                 "tutor", "waiter", "waitress", "actress",
                 "hostess", "entrepreneur", "chauffeur",
                 "barber", "hairdresser", "witness",
                 "victim", "suspect", "culprit",
                 "offender", "criminal", "convict",
                 "inmate", "hostage", "exile", "nomad",
                 "pilgrim", "tourist", "traveler",
                 "applicant", "defendant", "occupant",
                 "inhabitant", "participant",
                 "contestant", "immigrant", "migrant",
                 "opponent", "pedestrian", "vegetarian",
                 "comedian", "technician", "civilian",
                 "employer", "consumer", "provider",
                 "founder", "inventor", "investor",
                 "trainer", "winner", "stranger",
                 "foreigner", "passenger", "ruler",
                 "speaker", "sponsor", "traitor",
                 "victor", "winery", "distillery",
                 "refinery", "eatery", "creamery",
                 "fishery", "hatchery", "pottery",
                 "rectory", "territory", "atrium",
                 "emporium", "podium", "township",
                 "village", "town", "city", "county",
                 "district", "province", "country",
                 "nation", "kingdom", "empire",
                 "republic", "colony", "lake", "pond",
                 "stream", "ocean", "sea", "mountain",
                 "valley", "hill", "cliff", "cave",
                 "canyon", "gorge", "plateau", "prairie",
                 "tundra", "glacier", "volcano",
                 "waterfall", "iceberg", "dune", "oasis",
                 "reef", "bay", "gulf", "cape", "shore",
                 "peninsula", "delta", "lagoon",
                 "marsh", "swamp", "farm", "ranch",
                 "estate", "manor", "hut", "lodge",
                 "chalet", "bungalow", "hall", "chamber",
                 "dungeon", "stable", "kennel", "hive",
                 "nest", "burrow", "den", "lair",
                 "border", "frontier", "barrier",
                 "carrier", "elevator", "escalator",
                 "radiator", "refrigerator",
                 "calculator", "projector", "detector",
                 "connector", "adapter", "sensor",
                 "monitor", "scanner", "trailer",
                 "washer", "dryer", "freezer", "cooker",
                 "toaster", "blender", "mixer",
                 "grinder", "shredder", "printer",
                 "copier", "teacher", "boss", "tenant",
                 "parent", "child", "house", "gate",
                 "user", "account", "admin", "agent"):
        bad_query(f"{head}_key")
        bad_query(f"{head}key")
        # Reverse order refuses alike, except a metadata
        # tail segment (key_provider / key_city /
        # key_country / key_tenant describe the key,
        #定案 like key_owner / key_fingerprint).
        if head not in ("provider", "city", "country",
                        "tenant"):
            bad_query(f"key_{head}")
    for name in ("key_director", "key_barista",
                 "directorkey", "director2_key",
                 "director2key", "key_pharmacy",
                 "key_grandma"):
        bad_name(name)
    for head in ("spatial", "temporal", "textual",
                 "sorting", "entity", "entry", "edge",
                 "vertex", "route", "setting", "flag",
                 "toggle", "experiment", "variant",
                 "segment", "cohort", "campaign", "slug",
                 "handle", "ordinal", "cardinal",
                 "nominal", "categorical", "deep",
                 "shallow", "wide", "narrow", "tiny",
                 "huge", "mini", "micro", "macro",
                 "global", "local", "remote", "specific",
                 "structural", "functional", "semantic",
                 "syntactic", "lexical", "readonly",
                 "hidden", "visible", "optional",
                 "modern", "common", "major", "minor",
                 "upper", "lower", "first", "second",
                 "third", "single", "double", "simple",
                 "empty", "null", "plain", "clear",
                 "text", "string", "data", "word",
                 "line", "fourth", "fifth", "tenth",
                 "last", "next", "previous", "triple",
                 "top", "bottom", "left", "right",
                 "inner", "outer", "main", "node",
                 "leaf", "front", "back", "start",
                 "end", "final", "initial", "original",
                 "default", "custom", "special",
                 "general", "normal", "regular",
                 "standard", "abstract", "concrete",
                 "formal", "big", "small", "large",
                 "short", "long", "full", "partial",
                 "complete", "number", "numeric",
                 "integer", "boolean", "char", "list",
                 "array", "set", "outcome", "decision",
                 "stage", "level", "grade", "rank",
                 "priority", "severity", "risk",
                 "quality", "unit", "style", "shape",
                 "brand", "model", "batch", "order",
                 "invoice", "business", "technical",
                 "logical", "physical", "corporate",
                 "commercial", "virtual", "generic",
                 "public", "hash", "primary", "sort",
                 "cache", "foreign", "partition",
                 "dedup", "idempotency", "manual",
                 "dynamic", "static", "constant",
                 "variable", "nested", "flat", "indexed",
                 "filter", "buffer", "trigger",
                 "header", "footer", "counter",
                 "cursor", "anchor", "banner",
                 "wrapper", "divider", "separator",
                 "delimiter", "formatter", "parser",
                 "compiler", "interpreter",
                 "scheduler", "loader", "builder",
                 "helper", "validator", "generator",
                 "iterator", "comparator", "serializer",
                 "encoder", "decoder", "converter",
                 "transformer", "getter", "setter",
                 "parameter", "character", "chapter",
                 "letter", "matter", "butter", "hammer",
                 "pepper", "copper", "ladder",
                 "guarantee", "other", "proper",
                 "super", "hyper", "former", "latter",
                 "directory", "inventory", "category",
                 "history", "memory", "victory",
                 "story", "theory", "delivery",
                 "discovery", "machinery", "scenery",
                 "passage", "storage", "message",
                 "package", "luggage", "baggage",
                 "heritage", "marriage", "carriage",
                 "beverage", "component", "element",
                 "moment", "document", "instrument",
                 "equipment", "environment",
                 "development", "agreement",
                 "statement", "movement", "treatment",
                 "employment", "investment",
                 "important", "different", "recent",
                 "frequent", "permanent", "relevant",
                 "significant", "efficient",
                 "sufficient", "independent",
                 "dependent", "consistent",
                 "persistent", "resistant", "tolerant",
                 "pleasant", "present", "absent",
                 "silent", "violent", "urgent",
                 "evident", "confident", "passive",
                 "massive", "expensive", "extensive",
                 "intensive", "effective", "creative",
                 "alternative", "initiative",
                 "narrative", "ordinary", "necessary",
                 "contrary", "contemporary", "literary",
                 "military", "solitary", "hereditary",
                 "honorary", "budgetary", "monetary",
                 "planetary", "elementary",
                 "supplementary", "complementary",
                 "rudimentary", "parliamentary",
                 "disciplinary", "extraordinary",
                 "imaginary", "preliminary", "culinary",
                 "veterinary", "sanitary", "mandatory",
                 "voluntary", "darkness", "kindness",
                 "happiness", "sadness", "weakness",
                 "fitness", "wellness", "illness",
                 "sickness", "madness", "gladness",
                 "boldness", "coldness", "hardness",
                 "softness", "roughness", "smoothness",
                 "sharpness", "brightness", "lightness",
                 "heaviness", "emptiness", "fullness",
                 "loneliness", "readiness",
                 "steadiness", "cleanliness",
                 "dirtiness", "messiness", "tidiness",
                 "coffee", "degree", "mirror",
                 "container", "corner", "dinner",
                 "error", "factor", "flower", "folder",
                 "gender", "ginger", "horror", "hunger",
                 "manner", "paper", "power", "prayer",
                 "quarter", "sector", "shower",
                 "sticker", "sugar", "summer", "supper",
                 "winter", "center", "centre",
                 "behavior", "calendar", "cancer",
                 "cluster", "color", "danger",
                 "disaster", "dollar", "feather",
                 "fiber", "finger", "leather",
                 "lobster", "lumber", "monster",
                 "motor", "oyster", "powder", "silver",
                 "soccer", "spider", "thunder", "tiger",
                 "timber", "together", "vapor", "water",
                 "weather", "whatever", "whisper",
                 "wonder", "younger", "fewer", "bother",
                 "gather", "remember", "render",
                 "wander", "hamster", "caterpillar",
                 "grasshopper", "albatross", "ostrich",
                 "flamingo", "kangaroo", "avocado",
                 "notebook", "velvet", "banana", "zebra",
                 "snowman", "bookshelf", "sunflower",
                 "rainbow", "football", "basketball",
                 "external", "internal"):
        good_query(f"{head}_key")
        good_query(f"{head}key")
    for name in ("readonly2_key", "hidden2_key",
                 "visible2_key", "optional2_key",
                 "spatial2_key", "public_key",
                 "business_key", "primary_key",
                 "sort_key", "cache_key"):
        good_name(name)
    for name in ("foo_key", "foobar_key", "payment_key",
                 "personal_key", "confidential_key",
                 "email_key", "google_key", "agent_key",
                 "glorp_key", "shopify_key", "zulip_key"):
        bad_name(name)

    # R5 payment / identity stem pairs, word order
    # irrelevant; taxpayer derives to the tax stem,
    # license + plate is the plate identifier. Metadata
    # remainders pass, word-order permutation set
    # included.
    for name in ("taxpayer_id", "taxpayer_number",
                 "taxpayer_code", "taxpayer_value",
                 "taxpayer_key", "payer_id",
                 "payer_number", "tax_payer_id",
                 "id_taxpayer", "number_taxpayer",
                 "license_plate", "license_plate_number",
                 "plate_license", "plate_number",
                 "number_plate", "plate_id", "plate_code",
                 "vehicle_plate", "registration_plate",
                 "vehicle_registration",
                 "registration_vehicle",
                 "vehicle_registration_number",
                 "registration_number",
                 "number_registration",
                 "account_routing_number",
                 "routing_account_number",
                 "account_routing", "routing_account",
                 "account_routing_id",
                 "routing_account_id",
                 "bank_routing_number",
                 "routing_bank_number",
                 "bank_account_routing_number",
                 "social_security", "security_social",
                 "social_security_number",
                 "number_social_security",
                 "national_insurance",
                 "insurance_national", "driver_license",
                 "license_driver", "driver_license_number",
                 "passport_id", "id_passport",
                 "passport_number", "number_passport",
                 "license_id", "id_license",
                 "license_number", "number_license",
                 "tax_id", "id_tax", "tax_number",
                 "number_tax", "account_number",
                 "number_account", "routing_number",
                 "number_routing", "card_number",
                 "number_card", "insurance_number",
                 "number_insurance", "medicare_number",
                 "iban_number", "swift_code", "bic_code",
                 "taxpayerid", "licenseplate",
                 "accountroutingnumber",
                 "routingaccountnumber", "tax_id",
                 "credit_card", "bank_account",
                 "mnemonic", "cvv", "ssn", "iban"):
        bad_name(name)
    for name in ("credit_card_type", "cvv_status",
                 "passport_status", "license_plate_type",
                 "account_routing_type", "taxpayer_status",
                 "passport_number_status", "license_expiry",
                 "bank_account_type", "card_type",
                 "gift_card", "social_media",
                 "national_park", "insurance_policy",
                 "driver_name", "vehicle_type",
                 "plate_type", "registration_status",
                 "tax_rate", "account_balance",
                 "routing_table", "account_type",
                 "bank_name", "card_holder",
                 "license_holder", "passport_holder",
                 "account_holder", "taxpayer_name",
                 "tax_code", "account_code", "bank_code",
                 "foo_info", "blorp_record", "seed_info",
                 "google_url", "foo_phrase", "qr_code",
                 "windows_code", "ethernet_code",
                 "profile_code", "meta_code",
                 "server_code", "host_code", "state_link",
                 "token_state", "api_key_status",
                 "session_cookie_secure",
                 "token_device_state",
                 "cert_serial_status", "public_key",
                 "seed", "wallet", "keystore"):
        good_name(name)
    for name in ("credit_cards", "bank_accounts",
                 "sessions", "session_ids"):
        good.append(manifest(
            homepage=f"https://example.test/x?{name}=5"))
        good.append(manifest(description=f"{name}: 5"))
        good.append(manifest(hooks={"Stop": [{"command":
                                              f"run --{name}=5"}]}))
        good.append(manifest(extra={"deep": {name: 5}}))
        bad_query(name)

    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        assert client.get("/plugins", headers=TENANT).json() == {
            "plugins": []}
        assert client.get("/plugins", headers=AGENT_A).json() == {
            "plugins": []}
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)
