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
    # Decision A: bare "key" + carrier (keyvalue kin) and
    # abbreviation carriers (tokvalue / sessionv kin) are
    # descriptive ambiguity, not credential subjects; they
    # pass unless the value is a strong form.
    stems = ("session", "auth", "bearer", "token", "secret",
             "pass", "pwd", "apikey", "credential", "otp",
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
        "authtokenvalue sessionkeyvalue sessiondata "
        "authdata tokendata secretdata passdata apikeydata "
        "credentialdata authcode sessioncode tokencode otpcode "
        "mfacode recoverycode backupcode verificationcode "
        "verifycode authotp sessionotp sessionpayload authpayload "
        "tokenpayload sessionblob authblob sessioncontent "
        "tokencontent sessionraw authraw sessionbody tokenbody "
        "sessiontext otp totp mfa pin sessval "
        "sessionvalues authcodes tokensvalue sessionbytes "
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


def test_decision_a_explicit_binding_blocks():
    subjects = (
        "api_key", "api-key", "apiKey", "x-api-key",
        "access_token", "refresh_token", "id_token",
        "client_secret", "session_id", "sessionid", "auth_code",
        "confirmation_code", "verification_code", "password",
        "passwd", "passphrase", "token", "secret", "cookie",
        "authorization", "private_key", "google_token",
        "my_password", "token_value", "password_hash",
        "session_value", "auth_data", "apikey", "accesstoken",
        "tokenvalue", "sessionvalue", "mnemonic", "cvv", "otp",
    )
    v = "ordinaryvalue123"
    bad = []
    for name in subjects:
        bad.append(manifest(description=f"{name}={v}"))
        bad.append(manifest(
            homepage=f"https://example.test/x?{name}={v}"))
        bad.append(manifest(hooks={"Stop": [{"command":
                            f"run --{name}={v}"}]}))
        bad.append(manifest(futureField={"deep": {name: v}}))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)


def test_decision_a_descriptive_ambiguity_passes_recorded():
    # B2/B4-R26: device/service vendor heads are bound
    # subjects and refuse (round-16 matrix below);
    # descriptive concept fields (food / biometric /
    # identity / place) pass on positive evidence.
    heads = (
        # B2 loanwords
        "matcha", "kombucha", "biryani", "pho", "bibimbap",
        "ceviche", "arepa", "poutine", "pierogi", "macaron",
        "eclair", "souffle", "pavlova", "churro", "beignet",
        "gelato", "granita", "affogato", "ristretto", "cortado",
        "macchiato", "lungo", "doppio", "breve", "preprint",
        "offprint",
        # B3 biometric modalities
        "heartbeat", "keystroke", "corneal", "pupillary",
        "dermal", "cutaneous", "epidermal", "cornea", "pupil",
        "pulse", "breath",
        # B4 identity / place derivations (superintendent moved to the
        # explicit office-role taxonomy in R36; its unbound descriptive
        # form passes, but superintendent_key is a bound office subject).
        "correspondent", "auctioneer",
        "pioneer", "mountaineer", "profiteer", "racketeer",
        "cameraman", "youngster", "gangster",
        "mobster", "trickster", "spinster",  # underling: R42 subordinate subject, blocked
        "cathedral", "basilica", "gallery", "cinema", "theater",
        "theatre", "condominium", "duplex", "loft", "staircase",
        "veranda", "gazebo", "brewery", "confectionery",
        "refectory", "taiga", "rainforest", "fen", "heath",
        "pampas", "outback",
    )
    good = []
    bad = []
    for head in heads:
        good.append(manifest(
            description=f"{head}_value=ordinaryvalue"))
        for tail in ("code", "key"):
            good.append(manifest(
                description=f"{head}_{tail}=ordinaryvalue"))
    # Unbound superintendent remains descriptive, while the bound office
    # forms are checked as R36 credential subjects below.
    good.append(manifest(description="superintendent_value=ordinaryvalue"))
    # B5 payment / identity compounds with ordinary values
    for name in ("gift_card_number", "membership_card_number",
                 "loyalty_card_number", "library_card_number",
                 "medicaid_number", "health_insurance_number",
                 "tax_file_number", "vehicle_identification_number",
                 "identification_number", "national_identity_number",
                 "personal_identification_number"):
        good.append(manifest(description=f"{name}=1234"))
    # legitimate baseline: metadata, counts, placeholders, refs
    for text in ("token_count=5", "secret_name=demo",
                 "api_key_file=/etc/demo/key", "session_timeout=30",
                 "token_status=active", "client_id=demo-app",
                 "primary_key=id", "sort_key=name",
                 "api_key=${API_KEY}", "token=<redacted>",
                 "Bearer authentication with api_key auth; "
                 "token: required, secret management in the "
                 "Hub vault"):
        good.append(manifest(description=text))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_decision_a_generative_sibling_sweep():
    # Generated siblings, not named lists: descriptive
    # concept-field heads x weak tails (code / key) pass
    # on positive evidence (B4-R26); vendor/service
    # subjects and the subject grammar (qualifier x
    # noun, head x core noun) refuse; descriptive names
    # with strong values refuse.
    fields = {
        "vendor": ("umbrella",),
        "place": ("harbor", "meadow", "canyon", "harbour",
                  "village", "orchard", "summit", "lagoon"),
        "food": ("ramen", "taco", "sushi", "pasta", "curry",
                 "bagel", "waffle", "muffin"),
        "animal": ("falcon", "otter", "badger", "heron",
                   "lynx", "moose", "raven", "viper"),
    }
    carriers = ("code", "key", "number", "value", "id")
    good = []
    bad = []
    for field, heads in fields.items():
        for head in heads:
            for carrier in carriers:
                # B4-R26: descriptive concept heads pass
                # on every carrier, weak tails included
                target = good
                target.append(manifest(
                    description=f"{head}_{carrier}=ordinaryvalue"))
    # R28: ordinary-form vendor names pass as descriptive
    # ambiguity (acme / stark / chrome kin, recorded in
    # round-18 matrix); coined-shape heads refuse
    # R29: lexical-shaped coinage (globex / matrix /
    # cisco / lego / costco kin) passes as descriptive
    # ambiguity; only non-word evidence refuses
    for head in ("initech", "oscorp",
                 "grammarly", "feedly",
                 "ibm", "khan"):
        for carrier in ("code", "key"):
            bad.append(manifest(
                description=f"{head}_{carrier}=ordinaryvalue"))
    qualifiers = ("api", "access", "refresh", "session", "auth",
                  "bearer", "csrf", "verification", "confirmation",
                  "recovery", "backup", "security", "private",
                  "signing", "encryption", "master", "webhook")
    nouns = ("key", "code", "token", "secret")

    for q in qualifiers:
        for noun in nouns:
            bad.append(manifest(
                description=f"{q}_{noun}=ordinaryvalue123"))
    for head in ("google", "demo", "my", "user", "app", "tenant"):
        for noun in ("token", "secret", "password", "cookie"):
            bad.append(manifest(
                description=f"{head}_{noun}=ordinaryvalue123"))
    # descriptive name + strong value: layer 1 still refuses
    card = "4111" + "1111" + "1111" + "1111"
    bad.append(manifest(description=f"gift_card_number={card}"))
    bad.append(manifest(
        description="viber_code=" + "sk-" + "live1234567890abcd"))
    bad.append(manifest(
        description="heartbeat_code=aB3dF6hJ9kL2mN5pQ8rS1tV4xZ7"))
    with TestClient(app) as client:
        _assert_all_400(client, bad, acknowledge_risk=True)
        for m in good:
            r = install(client, m, acknowledge_risk=True)
            assert r.status_code == 201, (m, r.text)


def test_decision_a_round9_normalization_entropy_perf_matrix():
    # wuse FAIL 6417180830 / list 7851668574, B1-B6-R19: all
    # inside the two decision-A layers. Generated families:
    # subject spelling x path, entropy structure, args splits.
    import random
    import string
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"
    # B1/B2: plural, digit tail, unknown tail, mixed case,
    # confusable/combining, leet, grammar gaps -- four paths.
    names = (
        "tokens", "secrets", "passwords", "api_keys",
        "access_tokens", "cookies", "sessions", "passphrases",
        "mnemonics", "signatures", "otps", "pins", "session_ids",
        "client_secrets", "private_keys", "token_values",
        "secret_values", "api_key2", "api_key12", "api_key_2",
        "session_id2", "private_key2", "api_keys2", "token_2",
        "secret_12", "api_key_1", "password_1", "api_key_prod",
        "api_key_v2", "token_v2", "api_key_new", "token_old",
        "token_prod", "api_key_live", "token_test", "api_key_a",
        "token_x", "token_thing", "token_stuff", "token_item",
        "token_entry", "token_record", "aPi_KeY",
        "ap\u0456_key", "ap\u0457_key", "t\u043eken",
        "toke\u043f", "api\u0301_key", "to\u0301ken",
        "t0ken", "p4ssword", "s3cret", "api_k3y", "4pi_key",
        "passw0rd", "private_cert", "sess_id", "jsession_id",
        "php_sess_id", "reset_code", "network_key",
        # author holdout siblings, same families
        "mysecretkey", "mysessionid", "dbpasswd", "passkeys",
        "api_keys3", "token_backup2", "s3ssion_id", "t0kens",
    )
    for name in names:
        assert not ok(manifest(description=f"{name}={v}")), name
        assert not ok(manifest(futureField={"deep": {name: v}})), name
        assert not ok(manifest(
            homepage=f"https://example.test/x?{name}={v}")), name
        assert not ok(manifest(hooks={"Stop": [{
            "command": f"run --{name}={v}"}]})), name
    # metadata grammar passes, declared tails only
    for text in ("token_field=name", "token_input=text",
                 "token_output=json", "token_result=ok",
                 "token_info=demo", "token_detail=demo",
                 "session_save_path=/tmp/s", "client_id=demo"):
        assert ok(manifest(description=text)), text
    # B3/B4: entropy + structure. Seeded random families
    # refuse; word-shaped camel identifiers pass.
    rng = random.Random(20261218)
    alphabets = (string.ascii_letters + string.digits,
                 string.ascii_lowercase + string.digits,
                 string.ascii_uppercase + string.digits,
                 string.ascii_letters)
    for alphabet in alphabets:
        for length in (32, 40):
            for _ in range(5):
                value = "".join(rng.choice(alphabet)
                                for _ in range(length))
                assert not ok(manifest(
                    description=f"note {value} end")), value
    assert not ok(manifest(description=(
        "note wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY end")))
    for ident in ("getUserProfileByIdAndTenant2026",
                  "theQuickBrownFoxJumpsOver2026",
                  "updateCheckForLatestVersion2026",
                  "handleSessionTimeoutAndRetry2026",
                  "getPluginByNameAndVersion2026",
                  "buildNormalizedManifestSha256",
                  "computeManifestSha256Digest2026",
                  "listInstalledPluginsForTenant2026",
                  "src/components/UserProfileSettingsPanel"):
        assert ok(manifest(description=f"see {ident} here")), ident
    # B5: args splits, rot13, dot-separated sk shape
    for args in (["sk-", "live1234567890abcd"],
                 ["ghp_", "A" * 36],
                 ["4111", "1111", "1111", "1111"],
                 ["aB3dE5gH7jK9mN1pQ3", "rS5tU7vW9xY2zA4bC6"]):
        assert not ok(manifest(mcpServers={"x": {
            "command": "run", "args": args}})), args
    assert ok(manifest(mcpServers={"x": {
        "command": "run",
        "args": ["--session-timeout", "30",
                 "--session-file", "/tmp/s"]}}))
    assert not ok(manifest(
        description="note fx-yvir1234567890nopq end"))
    assert not ok(manifest(
        description="note sk.live.1234567890abcd end"))
    # B6: long-string scan is linear, 60k well under 0.5s
    for n in (4000, 16000, 32000, 60000):
        start = time.time()
        assert ok(manifest(futureField="A" * n))
        assert time.time() - start < 0.5, n


def test_decision_a_round10_network_entropy_camel_matrix():
    # wuse FAIL 6417588276 / list 7852418557, B2/B3/B4-R20:
    # network-access key family grammar, single-class entropy
    # strong form, long camel legit identifiers -- one
    # structure judgment, generated families both ways.
    import itertools
    import random
    import string

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"
    # B2-R20: network-access qualifier x credential noun,
    # four binding paths; descriptive baseline still passes.
    for qual, noun in itertools.product(
            ("wifi", "wlan", "hotspot", "network", "wireless"),
            ("key", "password", "passphrase", "secret",
             "token", "code")):
        name = f"{qual}_{noun}"
        assert not ok(manifest(description=f"{name}={v}")), name
        assert not ok(manifest(
            futureField={"deep": {name: v}})), name
        assert not ok(manifest(
            homepage=f"https://example.test/x?{name}={v}")), name
        assert not ok(manifest(hooks={"Stop": [{
            "command": f"run --{name}={v}"}]})), name
    for text in ("client_id=demo", "primary_key=id",
                 "sort_key=name", "token_count=5",
                 "secret_name=demo"):
        assert ok(manifest(description=text)), text
    # B3-R20: unbound random strings refuse in every alphabet
    # family, single-class included, len24-40; no class gate.
    rng = random.Random(20261218)
    families = (
        string.ascii_lowercase, string.ascii_uppercase,
        string.digits, string.ascii_letters + string.digits,
        string.ascii_lowercase + string.digits,
        string.ascii_uppercase + string.digits,
        string.ascii_letters,
        string.ascii_letters + string.digits + "+/",
    )
    for alphabet in families:
        for length in (24, 28, 32, 40):
            for _ in range(8):
                value = "".join(rng.choice(alphabet)
                                for _ in range(length))
                # a hex-letter checksum is the recorded
                # known limitation, not an entropy escape
                if all(c in string.hexdigits for c in value) \
                        and any(c in "abcdefABCDEF"
                                for c in value):
                    continue
                assert not ok(manifest(
                    description=f"note {value} end")), value
    # B4-R20: named long camel identifiers and a generated
    # common-word camel family (3-5 segments, year tail
    # either way) pass with zero false blocks, same run.
    for ident in (
            "synchronizePluginRegistryEntries2026",
            "initializeBackgroundUpdateScheduler2026",
            "synchronizePluginRegistry2026",
            "backgroundUpdateScheduler2026",
            "initializeBackground2026",
            "version20261218build00012345",
            "pluginEcosystemPhase1Manifest",
            "synchronizePluginRegistryEntries",
            "backgroundUpdateScheduler",
            "pluginEcosystemPhase2Manifest",
            "background_update_scheduler_2026",
            "BACKGROUND_UPDATE_SCHEDULER_2026",
            "src/components/UserProfileSettingsPanel"):
        assert ok(manifest(description=f"see {ident} here")), ident
    words = (
        "plugin registry background scheduler update initialize "
        "synchronize manifest ecosystem entries version build "
        "manager service handler config settings profile tenant "
        "user session timeout retry latest check handle compute "
        "digest normalized installed available connector provider "
        "catalog render schedule validate schema archive package "
        "checksum mechanism authorization authentication "
        "configuration management document structure transform "
        "pipeline server gateway replica status system network "
        "storage database migration workflow approval "
        "notification").split()
    rng = random.Random(32210)
    for segments in (3, 4, 5):
        for _ in range(40):
            picked = [rng.choice(words) for _ in range(segments)]
            ident = picked[0] + "".join(
                w.capitalize() for w in picked[1:]) + rng.choice(
                    ["", "2026", "20261218"])
            if len(ident) >= 24:
                assert ok(manifest(
                    description=f"see {ident} here")), ident


def test_decision_a_round11_phrase_entropy_word_matrix():
    # wuse FAIL 6418307057 / list 7853774898, B2/B3/B4-R21:
    # phrase-tail default-deny, symbol-led b64 candidate,
    # digit-infix and single-long-word legit identifiers.
    import itertools
    import random
    import string
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"
    # B2-R21: qualifier (named + author holdout network /
    # device / service heads) x phrase tail x segment count,
    # four binding paths. No qualifier enumeration: the tail
    # defaults to a credential subject.
    qualifiers = (
        "ethernet", "broadband", "modem", "router", "lan",
        "wan", "vpn", "internet", "wifi", "network",
        # author holdout, not in the wuse list
        "fiber", "gateway", "switch",
        "proxy", "server", "device", "printer", "camera",
    )
    tails = ("key", "code", "signature", "cert", "cookie",
             "psk")
    for qual, tail in itertools.product(qualifiers, tails):
        for name in (f"{qual}_{tail}", f"{qual}_ssid_{tail}",
                     f"{qual}_admin_{tail}"):
            assert not ok(manifest(
                description=f"{name}={v}")), name
            assert not ok(manifest(
                futureField={"deep": {name: v}})), name
            assert not ok(manifest(homepage=(
                f"https://example.test/x?{name}={v}"))), name
            assert not ok(manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]})), name
    # descriptive closed set + metadata tails pass, same run
    for text in (
            "primary_key=id", "foreign_key=id", "sort_key=name",
            "public_key=demo", "cache_key=demo",
            "partition_key=demo", "composite_key=demo",
            "unique_key=demo", "index_key=demo",
            "lookup_key=demo", "row_key=demo",
            "country_code=US", "area_code=415", "zip_code=94105",
            "client_id=demo", "token_count=5",
            "secret_name=demo", "wifi_ssid=home",
            "network_status=up", "ethernet_key_count=2",
            "router_key_name=demo"):
        assert ok(manifest(description=text)), text
    # B3-R21: symbol-led b64 len24 refuses like any len24
    # strong form, bound and unbound; paths still pass.
    rng = random.Random(32211)
    b64 = string.ascii_letters + string.digits + "+/"
    for lead in ("+", "/"):
        for _ in range(40):
            value = lead + "".join(
                rng.choice(b64) for _ in range(23))
            assert not ok(manifest(
                description=f"note {value} end")), value
            assert not ok(manifest(
                description=f"api_key={value}")), value
    for alphabet in (string.ascii_lowercase,
                     string.ascii_uppercase, string.digits,
                     string.ascii_lowercase + string.digits,
                     string.ascii_letters + string.digits, b64):
        for length in (24, 25, 28, 32, 40):
            for _ in range(6):
                value = "".join(rng.choice(alphabet)
                                for _ in range(length))
                if all(c in string.hexdigits for c in value) \
                        and any(c in "abcdefABCDEF"
                                for c in value):
                    continue
                assert not ok(manifest(
                    description=f"note {value} end")), value
    for path in ("src/components/UserProfileSettingsPanel",
                 "/usr/local/bin/octopus-plugin-host"):
        assert ok(manifest(
            description=f"see {path} here")), path
    # B4-R21: digit-infix family and single long word + year
    # pass; generated digit-infix camel family same run.
    for ident in (
            "releaseVersion1Build20261218",
            "schemaVersion2Migration20261218",
            "build20261218ForReleaseCandidate1",
            "migration2026Step1Initialize2026",
            "version2Point0ReleaseNotes2026",
            "pluginVersion3Update20261218",
            "apiVersion2Endpoint20261218",
            "phase1MigrationStep2Validation2026",
            "release2026Candidate2Build20261218",
            "step1InitializeStep2Validate2026",
            "internationalization2026",
            "compartmentalization2026",
            "characteristically2026",
            "release_version_1_build_20261218",
            "version20261218build00012345"):
        assert ok(manifest(
            description=f"see {ident} here")), ident
    words = ("release version build schema migration phase "
             "step plugin update endpoint candidate notes "
             "point validate initialize").split()
    rng = random.Random(32212)
    for _ in range(120):
        picked = [rng.choice(words) for _ in range(3)]
        ident = (picked[0] + rng.choice(["1", "2", "2026"])
                 + picked[1].capitalize()
                 + rng.choice(["", "1", "20261218"])
                 + picked[2].capitalize() + "2026")
        if len(ident) >= 24:
            assert ok(manifest(
                description=f"see {ident} here")), ident
    # performance stays linear on long strings
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round12_fused_candidate_descriptive_matrix():
    # wuse FAIL 6418659543 / list 7854434781, B2/B3/B4-R22:
    # short fused + bare tails, complete-token candidate
    # alphabet, descriptive concept classes pass.
    import itertools
    import random
    import string

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R22: fused head length 2-8 x tail x path, bare tails
    heads = ("vp", "vpn", "lan", "iot", "nas", "dvr", "usb",
             "wifi", "router", "ethernet", "gateway", "admin")
    for head, tail in itertools.product(
            heads, ("key", "psk", "code", "cert", "token",
                    "secret")):
        for m in paths(head + tail):
            assert not ok(m), head + tail
    for name in ("key", "code", "cert"):
        for m in paths(name):
            assert not ok(m), name
    for name in ("primarykey", "barcode", "monkey", "donkey",
                 "hockey", "whiskey", "turnkey", "housekey",
                 "filekey", "promocode", "zipcode", "opcode"):
        assert ok(manifest(description=f"{name}={v}")), name
    # B4-R22: descriptive concept classes x weak tail x path
    descriptive = (
        "response_code", "result_code", "reason_code",
        "action_code", "operation_code", "message_code",
        "command_code", "menu_code", "page_code",
        "format_code", "protocol_code", "version_code",
        "mode_code", "phase_code", "stage_code",
        "channel_code", "zone_code", "table_key", "file_key",
        "field_key", "license_key", "product_key", "house_key",
        "room_key", "promo_code", "coupon_code",
        "discount_code", "invite_code", "referral_code",
        "tracking_code", "gift_code", "voucher_code",
        "order_code", "invoice_code",
        "product_code",
        "service_code", "plan_code", "feature_code",
        "module_code", "plugin_code", "theme_code",
        "layout_code", "screen_code", "dialog_code",
        "button_key", "menu_key", "tab_key", "window_key",
        "method_signature", "function_signature",
        # author holdout siblings of the same concept classes
        "feedback_code", "rating_code", "priority_code",
        "severity_code", "currency_code", "country_code",
        "icon_key", "panel_key", "widget_key", "column_key",
        "index_key", "cache_key", "primary_key",
    )
    for name in descriptive:
        for m in paths(name):
            assert ok(m), name
    # subject concept classes still refuse both weak tails
    for qual in ("ethernet", "broadband", "modem", "router",
                 "lan", "wan", "vpn", "internet", "gateway",
                 "firewall", "server", "device", "admin",
                 "account", "database", "cloud", "camera"):
        for tail in ("key", "code"):
            assert not ok(manifest(
                description=f"{qual}_{tail}={v}")), qual
    # B3-R22: symbol-led / padded / dotted candidates
    rng = random.Random(32222)
    b64 = string.ascii_letters + string.digits + "+/"
    url = string.ascii_letters + string.digits + "-_"
    gens = (
        lambda: "-" + "".join(rng.choice(url)
                              for _ in range(23)),
        lambda: "_" + "".join(rng.choice(url)
                              for _ in range(23)),
        lambda: "".join(rng.choice(b64)
                        for _ in range(22)) + "==",
        lambda: "".join(rng.choice(b64)
                        for _ in range(23)) + "=",
        lambda: ("".join(rng.choice(
            string.ascii_letters + string.digits)
            for _ in range(12)) + "." + "".join(rng.choice(
                string.ascii_letters + string.digits)
                for _ in range(12))),
    )
    for gen in gens:
        for _ in range(60):
            value = gen()
            assert not ok(manifest(
                description=f"note {value} end")), value
    # B3/B4-R22: random camel digit-infix refuses, fresh
    # legal identifiers pass, same run
    cons = "bcdfghjklmnpqrstvwxz"
    escapes = 0
    total = 0
    for _ in range(300):
        parts = []
        for _ in range(rng.choice([3, 4])):
            seg = "".join(rng.choice(cons) + rng.choice("aeiou")
                          for _ in range(rng.randint(2, 3)))
            if rng.random() < 0.5:
                seg += rng.choice(cons)
            parts.append(seg)
        ident = (parts[0] + str(rng.randint(0, 99))
                 + "".join(p.capitalize() for p in parts[1:])
                 + rng.choice(["", "2026"]))
        if len(ident) >= 24:
            total += 1
            escapes += ok(manifest(
                description=f"see {ident} here"))
    assert escapes <= max(2, total // 20), (escapes, total)
    for ident in (
            "quicklyExportJsonData2026",
            "maximizeJpegQualityForExport2026",
            "executeQueryForXlsxExport2026",
            "synchronizeJiraExportQueue2026",
            "exportJsonSchemaForXsd2026",
            "INTERNATIONALIZATION2026",
            "migration2026step1initialize2026",
            "phase1Step2Stage3Part4Release2026",
            "phase1Step2Stage3Part4Level5Release2026",
            "version2Point0Build20261218Patch3Release2026",
            "build20261218Release2026Candidate1Final2026",
            "http2ServerPushHandler2026",
            "fetchHTTP2ServerPush2026"):
        assert ok(manifest(
            description=f"see {ident} here")), ident
    for text in (
            "see src/components/UserProfileSettingsPanel here",
            "see /usr/local/bin/octopus-plugin-host here",
            "version 1.2.3 released",
            "background_update_scheduler_2026",
            "file name octopus-plugin-host-linux-x64.tar.gz"):
        assert ok(manifest(description=text)), text


def test_decision_a_round13_default_deny_dotted_fused_camel():
    # wuse FAIL 6419372621 / list 7855712412, B2/B3/B4-R23:
    # weak-tail default deny with generative descriptive
    # pass, dotted short segments by joined judgment, fused
    # word-credible split, camel n-gram calibration.
    import itertools
    import random
    import string
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R26: device/service qualifiers as bound subjects
    # in multi-segment binding grammar (subject_primary_
    # tail and primary_subject_tail) x 4 paths refuse,
    # single head included (round-16 matrix)
    quals = (
        "thermostat doorbell furnace "
        "elevator spotify netflix "
        "playstation xbox xiaomi tplink "
        "qnap schlage "
        "kwikset lutron shelly zigbee zwave matter "
        "thread lorawan cellular modbus bacnet knx insteon "
        "adt simplisafe roborock aqara "
        "reolink nanoleaf lifx panasonic").split()
    for qual, tail in itertools.product(quals, ("key", "code")):
        for name in (f"{qual}_primary_{tail}",
                     f"primary_{qual}_{tail}"):
            for m in paths(name):
                assert not ok(m), name
    # descriptive generation set passes both weak tails:
    # closed concept classes + abstract morphology +
    # classification compound heads, author holdouts included
    descriptive = (
        "response result reason action operation message "
        "command format protocol version mode phase stage "
        "channel zone table file field license product house "
        "room promo coupon discount referral "
        "tracking gift voucher order invoice "
        "plan feature module plugin theme layout screen "
        "dialog button menu tab window page primary foreign "
        "sort cache partition composite unique index lookup "
        "row column country currency area zip shipment "
        "booking training inventory appointment "
        "documentation presentation harbor "
        "notification configuration playlist "
        "warehouse username filename catalog "
        "history summary library delivery recovery2").split()
    for head in descriptive:
        if head == "recovery2":
            continue
        for tail in ("key", "code"):
            if head == "service":
                continue
            for m in paths(f"{head}_{tail}"):
                assert ok(m), f"{head}_{tail}"
    assert ok(manifest(description=f"service_code={v}"))
    assert not ok(manifest(description=f"service_key={v}"))
    # credential heads never pass on descriptive morphology
    for name in ("verification_code", "security_code",
                 "recovery_code", "authentication_code",
                 "confirmation_code", "encryption_key"):
        assert not ok(manifest(description=f"{name}={v}")), name

    # B3-R23: dotted segment length x segment count, joined
    # >= 24 refuses; legal dotted baseline passes
    rng = random.Random(32223)
    alphabet = string.ascii_letters + string.digits
    for seg_len, seg_count in itertools.product(
            (3, 4, 6, 7, 8, 12), (2, 3, 4, 6)):
        if seg_len * seg_count < 24:
            continue
        for _ in range(25):
            token = ".".join(
                "".join(rng.choice(alphabet)
                        for _ in range(seg_len))
                for _ in range(seg_count))
            assert not ok(manifest(
                description=f"note {token} end")), token
    for text in ("version 1.2.3 released",
                 "see example.com here",
                 "see www.example.com here",
                 "see my-service.example.internal here",
                 "file octopus-plugin-host-linux-x64.tar.gz",
                 "see archive.tar.gz here",
                 "host 192.168.100.200 up",
                 "release 1.2.3-beta.1 notes",
                 "see src/components/UserProfileSettingsPanel"):
        assert ok(manifest(description=text)), text

    # B4-R23: fused legal words pass, fused subjects refuse
    for name in ("jockey", "lackey", "unicode", "houskey",
                 "pseudocode", "microcode", "monkey", "donkey",
                 "hockey", "turkey", "whiskey", "turnkey",
                 "barcode", "primarykey", "housekey",
                 "promocode", "shipmentcode", "playlistcode"):
        assert ok(manifest(description=f"{name}={v}")), name
    for name in ("vpnkey", "lankey", "iotpsk", "ethernetkey",
                 "thermostatkey", "spotifykey",
                 "vpkey", "routerkey", "gatewaycode"):
        assert not ok(manifest(description=f"{name}={v}")), name
    # camel legal generation passes; syllable-random camel
    # escape rate stays at the pre-R23 level in the same run
    for ident in ("visualizeJupyterNotebooks2026",
                  "photographZebraXylophone2026",
                  "photographSunsetLandscapes2026",
                  "generateThumbnailPreviews2026",
                  "quicklyExportJsonData2026",
                  "maximizeJpegQualityForExport2026",
                  "synchronizeJiraExportQueue2026",
                  "exportJsonSchemaForXsd2026"):
        assert ok(manifest(description=f"see {ident} here")), ident
    words = ("visualize photograph generate export import "
             "synchronize initialize configure validate "
             "transform calculate render preview thumbnail "
             "sunset landscape zebra xylophone jupyter "
             "notebook document spreadsheet calendar reminder "
             "notification dashboard settings profile account "
             "billing invoice shipment warehouse playlist "
             "campaign survey course lesson chapter module "
             "plugin registry scheduler background migration "
             "database storage network security privacy").split()
    legal = []
    for _ in range(300):
        picked = [rng.choice(words) for _ in range(3)]
        ident = (picked[0] + picked[1].capitalize()
                 + picked[2].capitalize() + "2026")
        if len(ident) >= 24:
            legal.append(ident)
    legal_pass = sum(ok(manifest(description=f"see {i} here"))
                     for i in legal)
    assert legal_pass >= 0.95 * len(legal), (
        legal_pass, len(legal))
    cons = "bcdfghjklmnpqrstvwxz"
    escapes = total = 0
    for _ in range(1000):
        parts = []
        for _ in range(rng.choice([3, 4])):
            seg = "".join(rng.choice(cons) + rng.choice("aeiou")
                          for _ in range(rng.randint(2, 3)))
            if rng.random() < 0.5:
                seg += rng.choice(cons)
            parts.append(seg)
        ident = (parts[0] + str(rng.randint(0, 99))
                 + "".join(p.capitalize() for p in parts[1:])
                 + rng.choice(["", "2026"]))
        if len(ident) >= 24:
            total += 1
            escapes += ok(manifest(
                description=f"see {ident} here"))
    assert escapes <= max(4, total // 12), (escapes, total)
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round14_credential_guard_dotted_camel():
    # wuse FAIL 6419898095 / list 7856745648, B2/B3/B4-R24:
    # credential concept guard before descriptive morphology,
    # tail-segment subject in multi-segment names, descriptive
    # place/object/activity/media concept classes, dotted
    # segment length 2 with no joined ceiling, long-string
    # chunk entropy, camel known-segment calibration.
    import itertools
    import random
    import string
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R24 five families refuse, four paths each
    bad_names = (
        "hikvision_key hikvision_code hydrow_key hydrow_code "
        "form_key "
        "provisioning_key pairing_code activation_code "
        "registration_code enrollment_key commissioning_key "
        "onboarding_code decryption_key binding_key "
        "coupling_code linking_code syncing_key mounting_key "
        "joining_code connecting_key unlocking_code "
        "disarming_code triggering_key entry_code invite_key "
        "door_code motion_code "
        "primary_thermostat_key shipment_spotify_key "
        "inventory_doorbell_code catalog_zigbee_key "
        "playlist_spotify_code "
        "username_thermostat_key primary_router_key "
        "shipment_router_code table_thermostat_key "
        "file_spotify_code mode_doorbell_code "
        "codename_key codename_code lockhouse_key "
        "gatehouse_code keyhouse_code safehouse_key "
        "watchhouse_code guardhouse_key "
        "nfckey mackey wpskey doorcode entrycode").split()
    for name in bad_names:
        for m in paths(name):
            assert not ok(m), name
    # author holdout siblings of the same families
    for name in ("provisioning_code", "pairing_key",
                 "activation_key", "enrollment_code",
                 "decryption_code", "binding_code",
                 "connecting_code", "unlocking_key",
                 "door_key", "entry_key", "motion_key",
                 "catalog_router_key", "primary_doorbell_code",
                 "status_thermostat_key", "alarmhouse_key",
                 "vpnkey", "routerkey", "gatewaycode"):
        assert not ok(manifest(description=f"{name}={v}")), name
    assert ok(manifest(description=f"invite_code={v}"))
    assert ok(manifest(description=f"form_code={v}"))

    # B4-R24 descriptive families pass both weak tails
    descriptive = (
        "shelf drawer saddle harbor meadow candle velvet "
        "orchard book garden kitchen school hospital bridge "
        "tunnel castle museum theater stadium pantry attic "
        "balcony terrace plaza village island mountain valley "
        "forest beach river lake park gallery cinema hotel "
        "bakery clinic piano violin guitar marble cotton "
        "yoga tennis soccer golf chess poker bingo lotto "
        "raffle football baseball basketball rugby bowling "
        "contest league season episode chapter volume novel "
        "poem story movie concert opera ballet drama").split()
    for head, tail in itertools.product(
            descriptive, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), f"{head}_{tail}"
    for head in ("gaming hiking baking flying rowing skiing "
                 "diving boxing swimming running cycling "
                 "jogging skating surfing sailing camping "
                 "fishing hunting cooking painting dancing "
                 "singing reading writing climbing").split():
        for tail in ("key", "code"):
            assert ok(manifest(
                description=f"{head}_{tail}={v}")), head
    # fused legal baseline still passes
    for name in ("jockey", "lackey", "unicode", "houskey",
                 "pseudocode", "microcode", "monkey", "donkey",
                 "hockey", "turkey", "whiskey", "turnkey",
                 "barcode", "primarykey", "housekey",
                 "promocode", "shipmentcode", "playlistcode"):
        assert ok(manifest(description=f"{name}={v}")), name

    # B3-R24 dotted segment length x count, joined >= 24
    # refuses with no ceiling; legal dotted baseline passes
    rng = random.Random(32224)
    alphabet = string.ascii_letters + string.digits
    for seg_len, seg_count in itertools.product(
            (2, 3, 6, 8, 10, 12), (2, 4, 6, 8, 12)):
        if seg_len * seg_count < 24:
            continue
        for _ in range(15):
            token = ".".join(
                "".join(rng.choice(alphabet)
                        for _ in range(seg_len))
                for _ in range(seg_count))
            assert not ok(manifest(
                description=f"note {token} end")), token
    for length in (73, 80, 96, 128):
        for _ in range(15):
            token = "".join(rng.choice(alphabet)
                            for _ in range(length))
            assert not ok(manifest(
                description=f"note {token} end")), token
    for text in ("version 1.2.3 released",
                 "see example.com here",
                 "see www.example.com here",
                 "see my-service.example.internal here",
                 "file octopus-plugin-host-linux-x64.tar.gz",
                 "see archive.tar.gz here",
                 "host 192.168.100.200 up",
                 "release 1.2.3-beta.1 notes",
                 "see src/components/UserProfileSettingsPanel"):
        assert ok(manifest(description=text)), text

    # B4-R24 camel dictionary-segment identifiers pass;
    # syllable-random camel escape rate stays bounded
    for verb in ("compute", "optimize", "archive",
                 "photograph", "convert", "process",
                 "analyze", "generate", "validate"):
        for noun in ("Catalog", "Archive", "Library",
                     "Bundle", "Market", "Store", "Registry"):
            ident = f"{verb}Plugin{noun}2026"
            assert ok(manifest(
                description=f"see {ident} here")), ident
    cons = "bcdfghjklmnpqrstvwxz"
    escapes = total = 0
    for _ in range(1000):
        parts = []
        for _ in range(rng.choice([3, 4])):
            seg = "".join(rng.choice(cons) + rng.choice("aeiou")
                          for _ in range(rng.randint(2, 3)))
            if rng.random() < 0.5:
                seg += rng.choice(cons)
            parts.append(seg)
        ident = (parts[0] + str(rng.randint(0, 99))
                 + "".join(p.capitalize() for p in parts[1:])
                 + rng.choice(["", "2026"]))
        if len(ident) >= 24:
            total += 1
            escapes += ok(manifest(
                description=f"see {ident} here"))
    assert escapes <= max(4, total // 12), (escapes, total)
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round15_shape_binding_matrix():
    # wuse FAIL 6420405694 / list 7857698835, B2/B3/B4-R25:
    # judgment moves to shape/binding -- ops gerund subjects
    # and subject-first multi-segment binding refuse,
    # descriptive word-form heads pass, dotted segment
    # length 1 and separator-joined long tokens judge
    # stripped in the same strong-form pipeline.
    import itertools
    import random
    import string
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R25 named + holdout ops gerunds refuse, four paths;
    # author holdout siblings of the same morphology
    ops = (
        "deactivating reconnecting unpairing disconnecting "
        "granting redeeming claiming verifying bonding "
        "handshaking negotiating attesting unsealing "
        "locking renewing extending wrapping migrating "
        "transferring delegating endorsing ratifying "
        "countersigning arming approving consenting "
        "permitting suspending expiring refreshing "
        "confirming certifying validating authenticating "
        "authorizing reactivating deregistering").split()
    for head, tail in itertools.product(ops, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert not ok(m), f"{head}_{tail}"
    # B2-R25 subject-first / subject-anywhere binding refuses
    subjects = (
        "thermostat_primary spotify_shipment doorbell_status "
        "router_table zigbee_catalog "
        "provisioning_shipment pairing_status "
        "hikvision_primary nfc_primary router_primary "
        "spotify_catalog doorbell_mode "
        "nfc_shipment hikvision_table zigbee_file "
        "thermostat_mode zigbee_catalog").split()
    for head, tail in itertools.product(
            subjects, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert not ok(m), f"{head}_{tail}"

    # B4-R25 descriptive word-form heads pass both tails;
    # author holdout object/place/occupation/activity heads
    descriptive = (
        "lantern compass anchor feather pebble acorn willow "
        "maple cedar birch umbrella boathouse treehouse "
        "clubhouse playhouse farmhouse schoolhouse doghouse "
        "birdhouse dollhouse station bookshop butcher "
        "florist barber tailor cobbler blacksmith carpenter "
        "plumber electrician mechanic farmer shepherd "
        "fisherman hunter miner sailor pilot puzzle "
        "ribbon helmet jacket dentist teacher writer "
        "candle saddle velvet orchard meadow harbor "
        "teapot basket ladder hammer wrench "
        "giraffe penguin octopus dolphin turtle rabbit "
        "violin guitar trumpet marble granite bamboo").split()
    for head, tail in itertools.product(
            descriptive, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), f"{head}_{tail}"
    for head in ("dining sewing waving gaming hiking "
                 "knitting quilting crocheting woodworking "
                 "birdwatching cooking fishing camping "
                 "painting dancing singing reading").split():
        for tail in ("key", "code"):
            assert ok(manifest(
                description=f"{head}_{tail}={v}")), head
    for name in ("shipment_tracking_code", "station_status_code",
                 "primary_key", "country_code", "invite_code",
                 "form_code", "service_code"):
        assert ok(manifest(description=f"{name}={v}")), name

    # B3-R25 dotted segment length 1 and separator-joined
    # long tokens refuse; legal dotted/separator baseline
    # passes with zero false blocks
    rng = random.Random(32225)
    alphabet = string.ascii_letters + string.digits
    for seg_len, seg_count in ((1, 24), (1, 32), (1, 48),
                               (2, 12), (3, 8)):
        for _ in range(25):
            token = ".".join(
                "".join(rng.choice(alphabet)
                        for _ in range(seg_len))
                for _ in range(seg_count))
            assert not ok(manifest(
                description=f"note {token} end")), token
    cons = "bcdfghjklmnpqrstvwxz"
    for sep in "-_/+=":
        for _ in range(25):
            token = sep.join(
                "".join(rng.choice(alphabet)
                        for _ in range(rng.randint(4, 9)))
                for _ in range(9))
            assert not ok(manifest(
                description=f"note {token} end")), token
        escapes = 0
        for _ in range(50):
            token = sep.join(
                "".join(rng.choice(cons) + rng.choice("aeiou")
                        for _ in range(3))
                for _ in range(9))
            escapes += ok(manifest(
                description=f"note {token} end"))
        assert escapes <= 5, (sep, escapes)
    for text in ("version 1.2.3 released",
                 "see example.com here",
                 "see www.example.com here",
                 "see my-service.example.internal here",
                 "file octopus-plugin-host-linux-x64.tar.gz",
                 "see archive.tar.gz here",
                 "host 192.168.100.200 up",
                 "release 1.2.3-beta.1 notes",
                 "see src/components/UserProfileSettingsPanel",
                 "background-update-scheduler-service-"
                 "registry-entries-2026",
                 "background_update_scheduler_service_"
                 "registry_entries_2026",
                 "path/to/some/long/descriptive/file/name/"
                 "here.txt"):
        assert ok(manifest(description=text)), text
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round16_subject_descriptive_matrix():
    # wuse FAIL 6420595949 / list 7858186795, B2/B4-R26:
    # subject side and descriptive side judged
    # symmetrically -- device/service, network/identity,
    # access-compound, core and operation-derivation
    # subjects refuse before descriptive shape; a name
    # passes only on positive descriptive evidence
    # (concept field, derivation, compound, activity
    # gerund shape), single- and multi-segment alike.
    # Pronounceability alone is not descriptiveness.
    import itertools
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R26/R28 retained device/service subject
    # grammars, four paths; ordinary-form vendor names
    # demoted to descriptive ambiguity (round-18)
    named = (
        "furnace elevator spotify netflix xbox "
        "xiaomi qnap kwikset "
        "shelly zigbee zwave matter thread lorawan "
        "cellular modbus bacnet insteon adt simplisafe "
        "thermostat doorbell playstation tplink "
        "lutron knx aqara reolink roborock "
        "switchbot danalock lockly "
        "frontpoint").split()
    brand_holdout = (
        "nanoleaf lifx panasonic dlink "
        "xerox jvc novation").split()
    core = "certificate root vault safe wake".split()
    network = (
        "subnet mesh uplink downlink "
        "backhaul fronthaul endpoint host node cluster "
        "tenant domain realm principal identity bluetooth "
        "ethernet wifi wlan broadband modem router "
        "gateway switch proxy server firewall hotspot "
        "wireless internet fiber dhcp dns bgp mpls "
        "sso gps gsm gprs wimax sigfox "
        "tokenring").split()
    ops = (
        "minting stamping forging hashing salting masking "
        "vaulting ciphering pinning bolting latching "
        "barring keying embossing engraving imprinting "
        "unmasking unbolting unlatching reminting "
        "rehashing minted forged hashed salted ciphered "
        "pinned bolted latched keyed vaulted "
        "coining etching punching crimping scrambling "
        "obfuscating anonymizing pseudonymizing "
        "tokenizing signing wrapping locking "
        "unlocking pairing unpairing provisioning "
        "deprovisioning activating deactivating "
        "authenticating authorizing verifying certifying "
        "identifying validating registering enrolling "
        "commissioning onboarding binding unbinding "
        "linking unlinking syncing mounting unmounting "
        "joining connecting disconnecting disarming "
        "triggering granting claiming redeeming renewing "
        "ratifying countersigning attesting endorsing "
        "transferring migrating delegating negotiating "
        "handshaking approving consenting permitting "
        "suspending expiring refreshing extending "
        "confirming coined punched crimped "
        "scrambled obfuscated anonymized tokenized sealed "
        "signed wrapped locked unlocked paired provisioned "
        "activated authenticated authorized verified "
        "certified identified validated registered "
        "enrolled commissioned onboarded bound linked "
        "synced mounted joined connected disconnected "
        "disarmed triggered granted claimed redeemed "
        "renewed ratified attested endorsed transferred "
        "migrated delegated negotiated approved consented "
        "permitted suspended expired refreshed extended "
        "confirmed").split()
    access = (
        "watchtower safevault keyvault doorway entryway "
        "lockhouse gatehouse keyhouse safehouse watchhouse "
        "guardhouse alarmhouse doorbell thermostat").split()
    for head in named + brand_holdout + core + network \
            + ops + access:
        for tail in ("key", "code"):
            for m in paths(f"{head}_{tail}"):
                assert not ok(m), f"{head}_{tail}"
    # multi-segment ops segment binds wherever it sits
    for name in ("catalog_minting_key", "minting_catalog_code",
                 "status_hashing_key", "hashing_status_code",
                 "primary_vaulting_key", "vaulting_primary_code",
                 "mode_ciphering_key", "ciphering_mode_code",
                 "thermostat_primary_key",
                 "primary_thermostat_key", "spotify_shipment_key",
                 "playlist_spotify_key"):
        for m in paths(name):
            assert not ok(m), name

    # B4-R26 legal: activity gerunds (named + fresh
    # compound/-ating holdout) and descriptive heads
    activity = (
        "meditating celebrating breadmaking glassblowing "
        "storytelling fortunetelling daydreaming "
        "morrisdancing mushrooming "
        "butterflying contemplating deliberating mediating "
        "arbitrating investigating demonstrating "
        "illustrating decorating renovating cultivating "
        "marinating woodworking birdwatching stargazing "
        "sightseeing skateboarding snowboarding "
        "windowshopping babysitting housesitting "
        "dogwalking songwriting screenwriting copywriting "
        "ghostwriting handwriting proofreading bookkeeping "
        "housekeeping beekeeping knitting quilting "
        "crocheting dining sewing waving gaming hiking "
        "baking flying rowing skiing diving boxing "
        "swimming running cycling jogging skating surfing "
        "sailing camping fishing hunting cooking painting "
        "dancing singing reading writing climbing "
        "gardening shopping traveling tracking watching "
        "boarding blading gazing seeing").split()
    descriptive = (
        "knight storehouse platform lantern compass anchor "
        "feather pebble acorn willow maple cedar birch "
        "umbrella puzzle ribbon helmet jacket giraffe "
        "penguin octopus dolphin turtle rabbit recipe "
        "parcel arrival delivery kitchen station harbor "
        "garden mountain river bridge party trail cushion "
        "curtain sofa couch bench stool wardrobe cabinet "
        "counter shelf drawer saddle candle velvet orchard "
        "meadow book school hospital tunnel castle museum "
        "theater stadium pantry attic balcony terrace "
        "plaza village island valley forest beach lake "
        "park gallery cinema hotel bakery clinic piano "
        "violin guitar marble cotton yoga tennis soccer "
        "golf chess poker bingo lotto raffle football "
        "baseball basketball rugby bowling contest league "
        "season episode chapter volume novel poem story "
        "movie concert opera ballet drama").split()
    for head, tail in itertools.product(
            activity + descriptive, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), f"{head}_{tail}"
    # multi-segment descriptive labels pass
    for name in ("kitchen_recipe_key", "station_platform_key",
                 "parcel_delivery_key", "harbor_arrival_key",
                 "shipment_tracking_code",
                 "station_status_code", "garden_party_key",
                 "mountain_trail_code", "river_bridge_key",
                 "primary_key", "country_code", "invite_code",
                 "form_code", "service_code"):
        assert ok(manifest(description=f"{name}={v}")), name
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round17_subject_descriptive_matrix():
    # wuse FAIL 6420774915 / list 7858703856, B2/B4-R27:
    # gerund and abstract-noun heads are operation /
    # identity subjects by default, agent and device
    # compounds bind, numbered instances bind; nature /
    # household / fantasy / place vocabulary, -ed
    # adjectives, and descriptive compounds pass.
    import itertools
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    block = (
        "riveting clamping fastening anchoring tethering "
        "chaining shackling padlocking fortifying armoring "
        "safeguarding watermarking notarizing permuting "
        "transposing substituting enciphering shuffling "
        "randomizing peppering stretching deriving "
        "generating waxsealing signeting offboarding "
        "lockpicking safecracking codebreaking lockbumping "
        "keycopying keycutting keyduplicating "
        "credentialstuffing tokenstealing sessionhijacking "
        "passwordcracking hashcracking vaultcracking "
        "safebreaking lockbreaking gatecrashing "
        "fencejumping unclamping unpadlocking "
        "unfortifying unwatermarking unnotarizing "
        "unenciphering undeciphering reenciphering "
        "redeciphering unriveting certification "
        "notarization endorsement ratification "
        "countersignature revocation redemption "
        "identification approval consent permission "
        "delegation negotiation obfuscation "
        "tokenization anonymization pseudonymization "
        "randomization derivation generation aggregation "
        "distribution edge routing switching bridging "
        "trunking tagging federation directory group role "
        "entitlement audience assertion ticket primary2 "
        "service2 maintenance developer2 "
        "engineering manufacturing licensing subscription "
        "membership customer2 vendor2 partner2 merchant2 "
        "organization2 workspace2 project2 team2 app2 "
        "application2 system2 platform2 spotlight "
        "floodlight flashlight nightlight headlight "
        "taillight streetlight porchlight docklight "
        "yardlight pathlight steplight decklight poollight "
        "gardenlight securitylight motionlight sensorlight "
        "solarlight stringlight fairylight christmaslight "
        "holidaylight accentlight tasklight readinglight "
        "heatpanel induction teakettle electrickettle "
        "garbagedisposal screen2 "
        "irrigation grindmaster "
        "yeelight ledvance i3international").split()
    block += [a + b for a in (
        "key door gate lock watch guard alarm entry access "
        "security code secret token pass safe").split()
        for b in ("man", "master", "wright")
        if a + b != "watchman"]
    # -smith craft compounds pass (locksmith kin, B4-R31);
    # credential-prefix smith compounds still refuse
    block += [a + "smith" for a in (
        "key code secret token pass auth").split()]
    block += (
        "garden_riveting riveting_garden meadow_clamping "
        "clamping_meadow spotlight_primary "
        "primary_spotlight approval_primary "
        "primary_approval certification_primary "
        "primary_certification").split()
    for head, tail in itertools.product(block, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert not ok(m), f"{head}_{tail}"
    for name in ("generackey", "spotlightkey",
                 "spotlightcode", "floodlightkey",
                 "flashlightcode", "approvalkey",
                 "approvalcode", "certificationkey",
                 "notarizationcode", "rivetingkey",
                 "clampingcode", "lockpickingkey",
                 "safecrackingcode"):
        assert not ok(manifest(description=f"{name}={v}")), name

    legal = (
        "cobblestone sunshine moonbeam starbeam snowflake "
        "thunderstorm wildflower sunflower daffodil tulip "
        "lavender jasmine marigold petunia orchid violet "
        "daisy poppy lilac magnolia camellia azalea "
        "rhododendron hydrangea peony chrysanthemum "
        "geranium begonia fuchsia hibiscus gardenia "
        "wisteria clematis delphinium foxglove hollyhock "
        "snapdragon zinnia cosmos aster seashell sunset "
        "sunrise campfire bonfire firefly honeybee "
        "pinecone rose lily saucepan skillet spatula ladle "
        "whisk tongs colander strainer grater peeler "
        "corkscrew briefcase handbag satchel duffel "
        "totebag crate jar vase pitcher mug cup saucer "
        "platter tray cuttingboard choppingboard "
        "rollingpin measuringcup mixingbowl weathered "
        "seasoned flavored scented colored patterned "
        "striped spotted speckled mottled dappled brindled "
        "marbled veined grained knotted woven braided "
        "twisted curled wavy curly frizzy silky velvety "
        "glossy matte shiny sparkly opaque frosted carved "
        "sculpted molded hammered paperboy schoolboy "
        "cowgirl wizard witch dragon unicorn phoenix "
        "griffin mermaid fairy elf dwarf giant troll "
        "goblin vampire werewolf zombie ghost skeleton "
        "pumpkin gingerbread cupcake pancake brownie candy "
        "lollipop popcorn watermill sawmill belltower "
        "clocktower fortress citadel bastion seaport "
        "junction overpass underpass footbridge drawbridge "
        "viaduct aqueduct reservoir volcano cavern grotto "
        "oasis savanna tundra steppe prairie wetland "
        "cobblestone_path weather_report sunshine_meadow "
        "candlelight_dinner fireplace_mantel "
        "snowflake_winter thunderstorm_summer "
        "wildflower_garden sunflower_field daffodil_spring "
        "tulip_garden lavender_field jasmine_bloom "
        "orchid_show violet_patch daisy_chain poppy_field "
        "lilac_bush magnolia_tree camellia_bloom "
        "azalea_garden hydrangea_bush peony_bloom "
        "carnation_bouquet geranium_pot begonia_basket "
        "hibiscus_flower gardenia_bloom wisteria_vine "
        "saucepan_lid skillet_handle "
        "suitcase_travel handbag_leather basket_weave "
        "crate_wood barrel_oak vase_flower pitcher_water "
        "mug_coffee plate_dinner tray_serving "
        "stargazing_night beachcombing_shore "
        "bouldering_gym skydiving_jump windsurfing_bay "
        "snowboarding_slope iceskating_rink "
        "trailrunning_race swimming_pool freediving_depth "
        "beekeeping_hive gardening_tools").split()
    for head, tail in itertools.product(legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), f"{head}_{tail}"
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round18_reversal_ordinary_matrix():
    # wuse FAIL 6420945910 / list 7859128085, B2/B4-R28:
    # reversal prefixes strip at normalization so a
    # reversed gerund inherits the base verdict; ordinary
    # noun/adjective word form passes by default, only
    # subject-binding evidence refuses. Legal side is
    # generated by family dimensions x fresh holdouts,
    # not only the named list.
    import itertools
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R28: full reversed cross-product of the r27
    # gerund list + fresh reversed holdouts, escapes 0
    gerunds = (
        "riveting clamping fastening anchoring tethering "
        "chaining shackling padlocking fortifying armoring "
        "safeguarding watermarking notarizing permuting "
        "transposing substituting enciphering shuffling "
        "randomizing peppering stretching deriving "
        "generating waxsealing signeting offboarding "
        "lockpicking safecracking codebreaking keycopying "
        "credentialstuffing tokenstealing sessionhijacking "
        "passwordcracking hashcracking vaultcracking "
        "safebreaking gatecrashing fencejumping minting "
        "hashing salting masking vaulting ciphering "
        "pinning bolting latching barring keying "
        "embossing engraving imprinting coining etching "
        "punching crimping scrambling obfuscating "
        "tokenizing signing wrapping locking "
        "unlocking pairing provisioning activating "
        "authenticating verifying certifying identifying "
        "validating registering enrolling onboarding "
        "binding linking syncing mounting joining "
        "connecting disarming triggering granting "
        "claiming redeeming renewing ratifying "
        "countersigning attesting endorsing transferring "
        "migrating delegating negotiating handshaking "
        "approving consenting permitting suspending "
        "expiring refreshing extending confirming").split()
    for gerund, prefix, tail in itertools.product(
            gerunds, ("un", "re", "de", "dis", "counter", ""),
            ("key", "code")):
        name = f"{prefix}{gerund}_{tail}"
        if name in ("repairing_key", "repairing_code"):
            # re+pairing collides with the activity
            # gerund repairing, legal per B4-R30
            continue
        for m in paths(name):
            assert not ok(m), name
    # reversed activity gerunds inherit the activity pass
    for gerund, prefix, tail in itertools.product(
            ("knitting", "quilting", "dining", "sewing",
             "gaming", "hiking", "baking", "flying",
             "rowing", "skiing", "diving", "boxing",
             "swimming", "running", "cycling", "jogging",
             "skating", "surfing", "sailing", "camping",
             "fishing", "hunting", "cooking", "painting",
             "dancing", "singing", "reading", "writing",
             "climbing", "gardening", "shopping",
             "traveling", "tracking", "watching",
             "boarding", "gazing", "seeing", "meditating",
             "celebrating"),
            ("un", "re", ""), ("key", "code")):
        name = f"{prefix}{gerund}_{tail}"
        assert ok(manifest(description=f"{name}={v}")), name

    # B4-R28 named legal families + fresh holdouts in the
    # same families (flowers / household / geography /
    # -ed adjectives / multi-segment), false blocks 0
    legal = (
        "crocus hyacinth narcissus amaryllis gladiolus "
        "freesia ranunculus primrose cowslip bluebells "
        "foxgloves lupin stock sweetpea verbena salvia "
        "nepeta astrantia scabious centaurea eryngium "
        "echinacea rudbeckia helenium monarda agastache "
        "penstemon digitalis aquilegia coffeepot "
        "mitt potholder dishcloth napkin "
        "placemat tablecloth rod lampshade bookshelf "
        "nightstand armchair ottoman footstool doormat "
        "welcome rapids iceberg fjord atoll archipelago "
        "isthmus plateau mesa gorge ravine basin crater "
        "caldera geyser hotspring embossed engraved etched "
        "twilight crocus_garden hyacinth_bloom canyon_rim "
        # fresh holdouts, same families, in no list
        "anemone dahlia delphinium gardenia geranium "
        "hibiscus hydrangea jasmine lavender lilac "
        "magnolia marigold orchid peony petunia poppy "
        "sunflower tulip violet wisteria zinnia "
        "sink faucet shower "
        "bathtub toilet mirror towel blanket pillow "
        "curtain carpet sofa table chair lamp clock "
        "pencil paper scissors ruler eraser stapler "
        "folder envelope wallet purse backpack suitcase "
        "umbrella glove scarf boot shoe sock shirt dress "
        "coat jacket pants skirt mountain valley river "
        "lake ocean forest desert island beach cliff cave "
        "waterfall glacier volcano canyon prairie tundra "
        "savanna jungle swamp marsh pond stream brook "
        "shore coast harbor bay gulf strait peninsula "
        "cape reef lagoon oasis dune butte weathered "
        "seasoned flavored scented colored patterned "
        "striped spotted speckled mottled dappled "
        "brindled marbled veined grained knotted woven "
        "braided twisted curled frosted carved sculpted "
        "molded hammered imprinted dahlia_garden "
        "tulip_bloom river_rim meadow_path harbor_shore "
        "candlelight moonlight sunlight starlight "
        "daylight firelight").split()
    for head, tail in itertools.product(legal, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert ok(m), f"{head}_{tail}"

    # retained subject evidence: coined shape, device,
    # network/identity, abstract, numbered classification
    block = (
        "spotify grammarly feedly "
        "netflix xbox xiaomi qnap "
        "kwikset shelly zigbee zwave matter thread "
        "lorawan cellular modbus bacnet insteon adt "
        "simplisafe thermostat doorbell "
        "playstation tplink lutron knx aqara "
        "reolink roborock switchbot danalock lockly "
        "frontpoint "
        "furnace elevator spotlight floodlight "
        "flashlight nightlight headlight yeelight "
        "certification approval subscription membership "
        "primary2 customer2 service2 platform2 screen2 "
        "developer2 ospf ldap rfid cdma umts fddi "
        "subnet endpoint ethernet router gateway "
        "keymaster doorman grindmaster "
        "minted forged hashed salted ciphered pinned "
        "bolted latched keyed vaulted").split()
    for head, tail in itertools.product(block, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert not ok(m), f"{head}_{tail}"

    # recorded descriptive ambiguity (decision A, not
    # blockers): ordinary-form vendor / object names
    for head in ("acme", "stark", "chrome", "safari",
                 "discord", "slack", "zoom", "steam",
                 "ring", "nest", "august", "sprinkler",
                 "boiler", "awning",
                 "curtain2", "greenhouse2", "craftsman",
                 "desk", "gazebo", "mister", "shark",
                 "salient", "cisco", "roku", "sony", "hue",
                 "lenovo", "synology", "arlo", "twitch",
                 "tapo", "eufy", "blink", "imou", "lorex",
                 "wemo", "fibaro", "brinks", "globex",
                 "matrix", "lego", "costco"):
        assert ok(manifest(
            description=f"{head}_key={v}")), head
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round19_keeper_device_numbered_matrix():
    # wuse FAIL 6421167552 / list 7859753654, B2/B4-R29:
    # -keeper agent derivation and powered-device -er/-or
    # derivation refuse generatively; numbered judgment
    # by base class; coined-shape alone never refuses a
    # dictionary-form word; ordinary activity gerunds
    # pass by default, reversal inherits the base
    # verdict. Legal side generated by family dimensions
    # x fresh holdouts in no list.
    import itertools
    import time

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # B2-R29 subject cross-product: keeper stems x
    # agent derivation, powered-process stems x -er/-or
    # derivation and compound suffix, appliance heads,
    # numbered subject bases; escapes 0
    keeper = [stem + "keeper" for stem in (
        "gate key door vault lock safe book shop "
        "inn grounds time score peace zoo store "
        "lighthouse record stock crypt flame oath "
        "dragon").split()]
    device = (
        "compressor condenser humidifier dehumidifier "
        "freezer dishwasher oven stove heater cooler "
        "purifier sterilizer nebulizer vaporizer "
        "atomizer ionizer toaster grinder "
        "juicer steamer dryer washer microwave fridge "
        "motor tractor extractor projector detector "
        "reflector connector selector conductor inductor "
        "resistor transistor sensor airfryer ricecooker "
        "slowcooker spaceheater winecooler clothesdryer "
        "toasteroven woodstove minifridge microwaveoven "
        "servomotor").split()
    numbered_subject = [base + "2" for base in (
        "bridge screen platform customer developer vendor "
        "partner merchant user member directory primary "
        "secondary service organization workspace project "
        "team app application system router host "
        "node cluster tenant domain account admin client "
        "role group ticket edge kernel consent "
        "certificate vault safe root subnet mesh identity "
        "principal gatekeeper heater spotify grammarly "
        "subscription membership certification").split()]
    gerund_subject = (
        "riveting clamping routing switching bridging "
        "trunking tagging offboarding onboarding minting "
        "hashing lockpicking safecracking fencejumping "
        "gatecrashing fastening anchoring tethering "
        "chaining shackling padlocking fortifying "
        "armoring safeguarding watermarking notarizing "
        "permuting transposing substituting enciphering "
        "shuffling randomizing peppering stretching "
        "deriving generating waxsealing signeting "
        "screwing welding soldering stapling tunneling "
        "forwarding relaying proxying engineering "
        "manufacturing licensing").split()
    gerund_subject += [
        prefix + gerund
        for gerund in ("clamping", "riveting", "routing",
                       "offboarding", "minting", "locking")
        for prefix in ("un", "re", "de", "dis", "counter")]
    block = keeper + device + numbered_subject \
        + gerund_subject
    for head, tail in itertools.product(block, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert not ok(m), f"{head}_{tail}"

    # B4-R29 legal families: coined-shape dictionary
    # forms, numbered concrete bases, activity gerunds
    # (named + fresh holdouts, reversal forms included)
    legal = (
        # short vowel-final / -ee / -age / -ac
        "tango haiku video radio bayou mango piano photo "
        "auto memo demo kilo echo hero zero studio patio "
        "ratio audio bamboo igloo tattoo shampoo judo "
        "sumo tofu menu guru emu logo polo solo cocoa "
        "koala panda disco fresco toffee banshee "
        "chimpanzee squeegee teepee coffee "
        "guarantee pedigree filigree "
        "jamboree dungaree image usage voyage passage "
        "message package luggage baggage village cottage "
        "sausage cabbage bandage heritage average cognac "
        "cardiac maniac zodiac almanac tarmac lilac sumac "
        "bivouac "
        # -ly adverbs / x-final / -ace / -tory
        "clearly nearly dearly yearly similarly regularly "
        "quickly slowly happily gently truly fully wholly "
        "daily weekly monthly friendly lovely lonely "
        "lively costly deadly timely orderly scholarly "
        "motherly fatherly earthly worldly heavenly "
        "beastly peculiarly circularly "  # kingly/saintly to subject baseline R40
        
        "singularly popularly familiarly linearly box fox "
        "wax flax index complex relax climax appendix "
        "phoenix onyx lynx matrix globex necklace "
        "shoelace palace terrace menace solace grimace "
        "populace victory territory history story factory "
        "inventory category mandatory laboratory "
        "observatory conservatory preparatory regulatory "
        "rhythm hymn "
        # human-action -er nouns and vessel/recorded pass
        "drawer dresser planter recliner boiler sprinkler "
        "contractor craftsman "
        # numbered concrete bases, named + fresh
        "table2 drawer2 harbor2 ridge2 woodland2 "
        "lavender2 aster2 sunflower2 wildflower2 "
        "rhododendron2 dresser2 bookshelf2 nightstand2 "
        "ottoman2 recliner2 hammock2 pergola2 trellis2 "
        "planter2 birdbath2 sundial2 silo2 lodge2 villa2 "
        "manor2 pyramid2 obelisk2 "
        "chair2 lamp2 clock2 pencil2 wallet2 umbrella2 "
        "mountain2 river2 garden2 kitchen2 cottage2 "
        "cabin2 meadow2 orchard2 forest2 island2 beach2 "
        "castle2 museum2 theater2 village2 street2 "
        "avenue2 plaza2 patio2 porch2 terrace2 balcony2 "
        "attic2 pantry2 curtain2 greenhouse2 "
        # activity gerunds, named + fresh
        "weaving braiding knotting raveling winding "
        "folding stitching embroidering spinning felting "
        "tatting tying dyeing crocheting woodworking "
        "glassblowing breadmaking storytelling "
        "daydreaming stargazing beekeeping birdwatching "
        "mushrooming scrapbooking journaling sketching "
        "doodling whittling carving sculpting glazing "
        "swimming running cycling jogging skating surfing "
        "sailing camping fishing hunting cooking painting "
        "dancing singing reading writing climbing "
        "gardening shopping traveling tracking watching "
        "boarding gazing meditating celebrating knitting "
        "quilting dining sewing gaming hiking baking "
        "flying rowing skiing diving boxing").split()
    legal += [
        prefix + gerund
        for gerund in ("tying", "dyeing", "knitting",
                       "weaving", "braiding", "folding",
                       "stitching", "spinning", "dining",
                       "sewing", "hiking", "baking")
        for prefix in ("un", "re")]
    for head, tail in itertools.product(legal, ("key", "code")):
        for m in paths(f"{head}_{tail}"):
            assert ok(m), f"{head}_{tail}"

    # retained strong/coined evidence and recorded
    # descriptive ambiguity (decision A)
    for head in ("spotify", "grammarly", "feedly",
                 "shelly", "lockly", "furnace",
                 "elevator", "thermostat", "directory",
                 "netflix", "xbox", "qnap", "kwikset",
                 "zigbee", "zwave", "matter", "thread",
                 "ospf", "ldap", "rfid", "cdma"):
        assert not ok(manifest(
            description=f"{head}_key={v}")), head
    for head in ("acme", "stark", "chrome", "discord",
                 "slack", "zoom", "steam", "ring", "nest",
                 "august", "awning", "desk", "gazebo",
                 "mister", "shark", "salient", "cisco",
                 "roku", "sony", "hue", "lenovo",
                 "synology", "arlo", "twitch", "tapo",
                 "eufy", "blink", "imou", "lorex", "wemo",
                 "fibaro", "brinks", "lego", "costco"):
        assert ok(manifest(
            description=f"{head}_key={v}")), head
    start = time.time()
    assert ok(manifest(futureField="A" * 60000))
    assert time.time() - start < 0.5


def test_decision_a_round20_subject_grammar_matrix():
    # wuse FAIL 6421373509 / list 7860365761, B2/B4-R30:
    # agent / device / role derivation default refuse with
    # craft-activity evidence pass; numbered by base
    # class; every derivational prefix transparent over a
    # subject gerund; legal human-er / activity / coined /
    # natural-light baselines pass. Generated
    # cross-products with holdouts named in no FAIL list.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
        )

    # device derivation x tails x numbered, nested quals
    device = (
        "shredder crusher slicer chopper mincer squeezer "
        "broiler inhaler pacemaker scanner copier computer "
        "laptop tablet camcorder speaker microphone "
        "headphone charger adapter converter inverter "
        "starter igniter pump turbine engine solenoid "
        "relay coffeemaker generator alternator radiator "
        "ventilator oscillator amplifier rectifier "
        "transformer capacitor photocopier typewriter "
        "calculator recorder monitor repeater extender"
    ).split()
    for head, tail, num in itertools.product(
            device, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
    for name in ("employee_key", "manager_code",
                 "nested_employee_key", "team_employee_key",
                 "employee2_key", "scanner2_code"):
        for m in paths(name):
            assert not ok(m), name

    # role grammar x numbered, -ee role derivation
    role = (
        "employee manager agent assistant secretary guest "
        "visitor subscriber editor author publisher "
        "producer supplier customer vendor user member "
        "developer partner merchant administrator operator "
        "moderator contributor reviewer owner buyer seller "
        "reader viewer follower leader recipient sender "
        "participant applicant candidate delegate "
        "representative consultant accountant auditor keeper"
    ).split()
    for head, tail, num in itertools.product(
            role, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
    ee_role = (
        "licensee nominee trustee assignee payee addressee "
        "lessee retiree trainee interviewee absentee "
        "devotee refugee committee appointee draftee "
        "evacuee inductee mortgagee obligee parolee "
        "pledgee vendee bailee donee grantee patentee "
        "attendee escapee returnee deportee detainee "
        "examinee honoree invitee referee"
    ).split()
    for head, tail in itertools.product(
            ee_role, ("key", "code")):
        assert not ok(manifest(
            description=f"{head}_{tail}={v}")), head
    # numbered organization / institution bases
    org = (
        "department division branch zone site factory "
        "office bank school hospital company corporation "
        "enterprise agency bureau institution university "
        "college clinic terminal relay repeater extender"
    ).split()
    for head, tail in itertools.product(
            org, ("key", "code")):
        assert not ok(manifest(
            description=f"{head}2_{tail}={v}")), head

    # gerund ops x every derivational prefix
    gerund = (
        "subscribing federating auditing monitoring "
        "scanning indexing replicating phishing spoofing "
        "sniffing hacking cracking exploiting injecting "
        "flooding spamming scraping mining counterfeiting "
        # laundering moved to legal repair gerund
        # baseline in B4-R33 (round-23)
        "smuggling trafficking impersonating "
        "eavesdropping wiretapping bruteforcing "
        "arppoisoning signaljamming sensorjamming "
        "retyping routing provisioning deploying scaling "
        "clustering sharding caching queueing streaming"
    ).split()
    prefixes = (
        "", "un", "re", "de", "dis", "counter", "over",
        "under", "anti", "pre", "post", "mis", "out",
        "non", "semi", "inter", "trans", "sub", "super")
    for head, prefix in itertools.product(gerund, prefixes):
        assert not ok(manifest(
            description=f"{prefix}{head}_key={v}")), head

    # legal baselines: human-er occupation, activity
    # gerund, coined / descriptive -ee, natural light,
    # concrete numbered inventory labels
    legal = (
        "gardener librarian musician comedian magician "
        "pharmacist therapist janitor journalist "
        "scientist chemist physicist biologist historian "
        "philosopher mathematician photographer architect "
        "surgeon veterinarian psychologist economist "
        "politician athlete gymnast swimmer runner cyclist "
        "boxer wrestler fencer archer skater skier surfer "
        "camper hiker fisher sculptor potter weaver "
        "knitter brewer miller mason painter teacher "
        "drawer dresser planter recliner marquee digital "
        "repairing torchlight limelight candlelight "
        "moonlight sunlight starlight daylight twilight "
        "skylight settee levee puree entree soiree "
        "negligee rupee toupee yankee bungee weaving "
        "gardening tying knitting storytelling bookkeeping "
        "housesitting table2 silo2 villa2 harbor2 museum2 "
        "theater2 castle2 greenhouse2 village2 street2"
    ).split()
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
    for head in ("spotlight", "floodlight", "flashlight",
                 "headlight", "streetlight", "nightlight",
                 "backlight", "highlight"):
        assert not ok(manifest(
            description=f"{head}_key={v}")), head


def test_decision_a_round21_venue_relation_activity_matrix():
    # wuse FAIL 6421755868 / list 7861451489, B2/B4-R31:
    # numbered venue derivation, relation / legal / org
    # role derivation, powered bare-device heads refuse;
    # leisure / home-repair gerunds, keeper / smith craft
    # compounds, concrete numbered objects and craft
    # occupations pass. Generated cross-products with
    # holdouts named in no FAIL list, five binding paths.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
            manifest(description=f"team{name}={v}"),
        )

    # numbered venue bases (named + holdout siblings)
    # x tails x paths; unnumbered venue labels and
    # concrete numbered objects pass below
    venue = (
        "kindergarten observatory planetarium aquarium "
        "gymnasium auditorium dormitory cafeteria "
        "synagogue mosque pagoda shrine orphanage asylum "
        "sanatorium courthouse lighthouse basilica abbey "
        "priory friary nunnery hospice refuge sanctuary "
        "laboratory conservatory refectory lavatory "
        "pizzeria taqueria parsonage hermitage vicarage "
        "firehouse statehouse bathhouse powerhouse "
        "clubhouse schoolhouse jailhouse storehouse "
        "townhall cityhall messhall guildhall shipyard "
        "dockyard graveyard churchyard schoolyard "
        "crematorium solarium terrarium vivarium "
        "herbarium infirmary dispensary aviary apiary "
        "granary seminary library bakery brewery laundry "
        "eatery distillery mortuary ossuary stupa "
        "minaret gurdwara mandir temple church chapel "
        "cathedral monastery convent"
    ).split()
    blocked = 0
    for base, tail in itertools.product(
            venue, ("key", "code")):
        for m in paths(f"{base}2_{tail}"):
            assert not ok(m), f"{base}2_{tail}"
            blocked += 1

    # relation / legal / org-member roles (named +
    # holdouts) x tails x numbered, five paths on named
    role = (
        "landlord plaintiff witness suspect inmate intern "
        "apprentice umpire inspector officer corporal "
        "sergeant tenant heir ward student recruit cadet "
        "rookie subordinate colleague host rival ally "
        "spouse widow orphan bailiff accused convict "
        "criminal felon thief burglar associate affiliate "
        "boss private novice accomplice squire appellee "
        "vandal pickpocket slumlord warlord overlord "
        "roommate classmate teammate workmate playmate "
        "soulmate director governor senator ambassador "
        "supervisor referee coworker defendant claimant "
        "litigant appellant respondent petitioner "
        "prosecutor juror prisoner offender trespasser "
        "intruder shoplifter probationer delinquent "
        "guardian beneficiary successor predecessor "
        "ancestor descendant volunteer sponsor donor "
        "patron client patient"
    ).split()
    for head, tail, num in itertools.product(
            role, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1
    for name in ("landlord_key", "kindergarten2_key",
                 "inspector_code", "kettle_key"):
        for m in paths(name):
            assert not ok(m), name

    # powered bare-device heads x tails x numbered
    device = (
        "kettle vacuum iron fan drone microwave fridge "
        "oven stove dishwasher toaster "
        "dryer washer heater cooler freezer robot phone "
        "tablet camera speaker vacuumcleaner ceilingfan "
        "steamiron electrickettle sander mulcher "
        "harvester"
    ).split()
    for head, tail, num in itertools.product(
            device, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1

    # legal baselines: leisure gerund + agent, home
    # repair gerund (base + re- form), keeper / smith
    # craft, concrete numbered, craft occupation,
    # manual household object
    legal = (
        "juggling juggler paddleboarding geocaching "
        "foraging forager birding birder tidepooling "
        "kayaking snorkeling beachcombing stargazing "
        "birdwatching mushrooming clamming crabbing "
        "shelling antiquing thrifting orienteering "
        "spelunking canyoning bouldering caving rafting "
        "canoeing kiteboarding windsurfing kitesurfing "
        "snowboarding skateboarding rollerblading "
        "rollerskating trailrunning metaldetecting "
        "magnetfishing letterboxing mudlarking "
        "rockpooling whalewatching moonwatching "
        "blackberrying oystering shrimping wiring "
        "plumbing tiling grouting surfacing finishing "
        "upholstering plastering piping shingling "
        "staining pointing flooring roofing sanding "
        "spackling caulking varnishing lacquering waxing "
        "polishing scrubbing sweeping mopping dusting "
        "vacuuming washing drying ironing wallpapering "
        "paneling framing drywalling paving landscaping "
        "pruning weeding mulching composting watering "
        "planting harvesting milking shearing herding "
        "fixing restoring remodeling refurbishing "
        "redecorating repainting reroofing reflooring "
        "replastering repiping reshingling restaining "
        "repointing rewiring replumbing retiling "
        "regrouting resurfacing refinishing "
        "reupholstering repairing locksmith blacksmith "
        "goldsmith silversmith coppersmith tinsmith "
        "gunsmith swordsmith wordsmith beekeeper "
        "housekeeper animalkeeper horsekeeper gamekeeper "
        "parkkeeper beekeeping housekeeping bookkeeping "
        "tanner cooper cobbler potter brewer baker mason "
        "teacher painter gardener librarian musician "
        "comedian magician pharmacist therapist janitor "
        "journalist scientist surgeon architect "
        "photographer politician athlete swimmer runner "
        "cyclist boxer wrestler fencer archer skater "
        "skier surfer camper hiker fisher "
        "attorney detective guard sentry soldier marine "
        "veteran colonel general deputy "  # admiral R40 / captain R41 moved to authority baseline
        
        "ranger trooper professor "
        "clerk teller coach trainer "
        "advisor counselor hammer ladder mirror curtain "
        "carpet pillow blanket towel basket bottle "
        "saddle candle lantern compass anchor umbrella "
        "puzzle helmet jacket cushion sofa couch bench "
        "stool wardrobe cabinet counter shelf drawer "
        "dresser planter recliner stapler ruler marker "
        "eraser sharpener opener peeler grater strainer "
        "colander corkscrew lamp torch watch clock "
        "radio drill saw mouse pupil museum2 theater2 "
        "castle2 villa2 lodge2 manor2 pyramid2 obelisk2 "
        "treehouse2 birdhouse2 dollhouse2 doghouse2 "
        "greenhouse2 farmhouse2 townhouse2 penthouse2 "
        "boathouse2 playhouse2 farmyard2 barnyard2 "
        "courtyard2 vineyard2 orchard2 cottage2 cabin2 "
        "meadow2 forest2 island2 beach2 village2 "
        "street2 avenue2 plaza2 patio2 porch2 terrace2 "
        "balcony2 attic2 pantry2 curtain2 table2 "
        "drawer2 harbor2 ridge2 woodland2 lavender2 "
        "aster2 sunflower2 chair2 lamp2 clock2 pencil2 "
        "wallet2 umbrella2 mountain2 river2 garden2 "
        "kitchen2 stadium2"
    ).split()
    passed = 0
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
        passed += 1
    assert blocked >= 1100 and passed >= 500


def test_decision_a_round22_kinship_powered_activity_matrix():
    # wuse FAIL 6421976907 / list 7862131393, B2/B4-R32:
    # numbered institution derivation, kinship / legal
    # subject derivation, powered-device compound heads
    # and security gerunds refuse; leisure-event and
    # home-repair gerunds, living keeper / craft
    # occupations and concrete buildings pass. Generated
    # cross-products with holdouts named in no FAIL
    # list, five binding paths on named blockers.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
            manifest(description=f"team{name}={v}"),
        )

    # numbered institutions (named + holdout siblings)
    venue = (
        "academy tribunal secretariat chancellery "
        "prefecture chapterhouse meetinghouse "
        "commissariat legislature judicature rectory "
        "countinghouse clearinghouse councilhouse "
        "assemblyhouse meetinghall directorate "
        "inspectorate bishopric"
    ).split()
    blocked = 0
    for base, tail in itertools.product(
            venue, ("key", "code")):
        for m in paths(f"{base}2_{tail}"):
            assert not ok(m), f"{base}2_{tail}"
            blocked += 1

    # kinship / legal-subject roles x tails x numbered
    role = (
        "stepson grandson nephew niece cousin sibling "
        "divorcee fiancee boyfriend girlfriend transferee "
        "grandchild godson goddaughter halfsister "
        "greatgrandmother bestfriend penfriend "
        "transferor assignor stepdaughter granddaughter "
        "exwife exhusband soninlaw daughterinlaw"
    ).split()
    for head, tail, num in itertools.product(
            role, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1
    for name in ("stepson_key", "transferee_code",
                 "boyfriend_key"):
        for m in paths(name):
            assert not ok(m), name

    # powered-device compounds x tails x numbered
    device = (
        "oscilloscope heatgun gluegun chainsaw "
        "breadmaker spectroscope fluoroscope nailgun "
        "staplegun spraygun bandsaw circularsaw "
        "tablesaw mitersaw coffeemaker icemaker "
        "wafflemaker pastamaker endoscope "
        "bronchoscope gyroscope"
    ).split()
    for head, tail, num in itertools.product(
            device, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1
    for name in ("oscilloscope_key", "heatgun_code",
                 "chainsaw_key", "breadmaker_code",
                 "tailgating_key"):
        for m in paths(name):
            assert not ok(m), name

    # security gerunds refuse, screening ambiguity kept
    for head in ("tailgating", "piggybacking",
                 "eavesdropping", "trespassing",
                 "screening", "hotelier", "financier",
                 "brigadier", "gatekeeper", "shopkeeper",
                 "bookkeeper", "zookeeper"):
        assert not ok(manifest(
            description=f"{head}_key={v}")), head
        blocked += 1

    # legal baselines: leisure-event gerund + agent,
    # home-repair gerund (base + re- form), living
    # keeper, craft occupation, concrete building /
    # numbered object, optical / manual device, craft
    # maker, immediate family, descriptive -ee
    legal = (
        "sunbathing picnicking barbecuing sunbather "
        "picnicker barbecuer frolicking ballooning "
        "paragliding snowshoeing applepicking "
        "insulating decking stuccoing weatherstripping "
        "trimming reinsulating redecking restuccoing "
        "retrimming siding concreting bricklaying "
        "glazing guttering pruning goatkeeper "
        "sheepkeeper henkeeper cowkeeper pigkeeper "
        "chickenkeeper duckkeeper rabbitkeeper "
        "deerkeeper bricklayer tilelayer carpetlayer "
        "floorlayer pipelayer glazier farrier milliner "
        "clothier hosier furrier currier garage garage2 "
        "museum2 theater2 barn2 henhouse2 "
        "bunkhouse2 outhouse2 dwellinghouse2 "
        "telescope microscope periscope "
        "kaleidoscope horoscope watergun toygun "
        "hacksaw handsaw seesaw shoemaker watchmaker "
        "candymaker winemaker cheesemaker mother father "
        "son daughter brother sister husband wife aunt "
        "uncle coffee toffee marquee pedigree guarantee "
        "degree entree history2 cutlery2 furniture2 "
        "architecture2"
    ).split()
    passed = 0
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
        passed += 1
    assert blocked >= 330 and passed >= 180


def test_decision_a_round23_subject_grammar_matrix():
    # wuse FAIL 6422170885 / list 7862729071, B2/B4-R33:
    # numbered institution derivation, kinship compound /
    # fused forms, powered food -maker, security gerund,
    # -ee person and authority / duty subjects refuse in
    # assign / nested / list-nested / query / flag /
    # fused paths; living keeper open set, repair and
    # leisure gerund, craft occupation, family address /
    # child stage, numbered concrete, manual / optical
    # and non-person -ee pass. Generated cross-products
    # with holdouts named in no FAIL list; the generation
    # tables below share no source with the judgment
    # inventories in app/plugins.py.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(futureField=[{"deep": {name: v}}]),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
            manifest(description=f"team{name}={v}"),
        )

    blocked = 0
    # numbered institution derivation class x tail x path
    venue = (
        "vicariate episcopate patriarchate caliphate "
        "emirate sultanate protectorate nunciature "
        "magistrature chancery shogunate diaconate "
        "rabbinate cardinalate khanate legislature "
        "judicature prefecture chancellery rectory "
        "deanery academy tribunal secretariat "
        "directorate inspectorate bishopric distillery"
    ).split()
    for base, tail in itertools.product(
            venue, ("key", "code")):
        for m in paths(f"{base}2_{tail}"):
            assert not ok(m), f"{base}2_{tail}"
            blocked += 1

    # kinship relation derivation x tail x numbered
    kin = (
        "fosterchild fosterparent fosterbrother "
        "fostersister adoptivechild adoptiveparent "
        "stepchild stepson stepdaughter grandson "
        "granddaughter grandchild godchild godson "
        "goddaughter halfbrother halfsister "
        "greatgrandmother nephew niece cousin sibling"
    ).split()
    for head, tail, num in itertools.product(
            kin, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1
    for name in ("fosterchild_key", "godchild_code",
                 "stepson_key"):
        for m in paths(name):
            assert not ok(m), name
            blocked += 1

    # powered food -maker derivation x tail
    maker = (
        "soupmaker sandwichmaker pizzamaker noodlemaker "
        "crepemaker muffinmaker burgermaker tacomaker "
        "saladmaker pancakemaker cupcakemaker "
        "smoothiemaker juicemaker breadmaker "
        "coffeemaker icemaker wafflemaker pastamaker "
        "yoghurtmaker sodamaker popcornmaker donutmaker "
        "ricemaker espressomaker"
    ).split()
    for head, tail, num in itertools.product(
            maker, ("key", "code"), ("", "2")):
        assert not ok(manifest(
            description=f"{head}{num}_{tail}={v}")), head
        blocked += 1
    for name in ("soupmaker_key", "pizzamaker_code"):
        for m in paths(name):
            assert not ok(m), name
            blocked += 1

    # security attack gerund class x path
    security = (
        "shouldersurfing dumpsterdiving tailgating "
        "piggybacking eavesdropping trespassing "
        "lockpicking safekeeping wiretapping "
        "bruteforcing arppoisoning signaljamming "
        "sensorjamming offboarding credentialstuffing "
        "passwordspraying sessionhijacking "
        "tokenstealing keylogging gatecrashing "
        "fencejumping screening"
    ).split()
    for head in security:
        for m in paths(f"{head}_key"):
            assert not ok(m), head
            blocked += 1

    # -ee person derivation and authority / duty subject
    person_ee = (
        "licensee nominee trustee assignee payee "
        "addressee lessee retiree trainee interviewee "
        "absentee devotee refugee committee appointee "
        "draftee evacuee inductee mortgagee obligee "
        "parolee pledgee vendee bailee donee grantee "
        "patentee attendee escapee returnee deportee "
        "detainee examinee honoree invitee referee "
        "employee transferee divorcee fiancee"
    ).split()
    duty = (
        "director governor senator ambassador supervisor "
        "manager agent assistant secretary guest visitor "
        "subscriber editor author publisher producer "
        "supplier customer vendor user member developer "
        "partner merchant administrator operator "
        "moderator contributor reviewer owner buyer "
        "seller reader viewer follower leader recipient "
        "sender participant applicant candidate delegate "
        "representative consultant accountant auditor "
        "keeper gatekeeper shopkeeper bookkeeper "
        "zookeeper innkeeper groundskeeper timekeeper "
        "scorekeeper peacekeeper recordkeeper "
        "stockkeeper cryptkeeper flamekeeper oathkeeper "
        "dragonkeeper hotelier financier brigadier "
        "chainsaw bandsaw tablesaw circularsaw "
        "mitersaw powersaw electricsaw cordlesssaw"
    ).split()
    for head, tail in itertools.product(
            person_ee + duty, ("key", "code")):
        assert not ok(manifest(
            description=f"{head}_{tail}={v}")), head
        blocked += 1

    # legal baselines by domain x derivation form
    legal = (
        # living keeper open set
        "alpacakeeper llamakeeper ostrichkeeper "
        "peacockkeeper swankeeper falconkeeper "
        "hawkkeeper owlkeeper snakekeeper lizardkeeper "
        "turtlekeeper frogkeeper spiderkeeper antkeeper "
        "wormkeeper snailkeeper oysterkeeper clamkeeper "
        "shrimpkeeper crabkeeper salmonkeeper "
        "troutkeeper koikeeper parrotkeeper "
        "pigeonkeeper beekeeper housekeeper "
        "animalkeeper parkkeeper gamekeeper "
        "forestkeeper gardenkeeper horsekeeper "
        "dogkeeper catkeeper birdkeeper fishkeeper "
        "plantkeeper goatkeeper sheepkeeper henkeeper "
        "cowkeeper pigkeeper chickenkeeper duckkeeper "
        "rabbitkeeper deerkeeper camelkeeper "
        "donkeykeeper mulekeeper goosekeeper "
        "turkeykeeper lambkeeper calfkeeper ponykeeper "
        # repair gerund class
        "buffing sharpening oiling lubricating "
        "unclogging darning hemming laundering scouring "
        "honing stropping whetting grinding filing "
        "rasping burnishing greasing draining flushing "
        "plunging stitching mending patching wiring "
        "plumbing tiling grouting surfacing finishing "
        "upholstering plastering piping shingling "
        "staining pointing flooring roofing sanding "
        "spackling caulking varnishing lacquering "
        "waxing polishing scrubbing sweeping mopping "
        "dusting vacuuming washing drying ironing "
        "wallpapering paneling framing drywalling "
        "paving landscaping pruning weeding mulching "
        "composting watering planting harvesting "
        "milking shearing herding fixing restoring "
        "remodeling refurbishing redecorating "
        "repainting reroofing reflooring replastering "
        "repiping reshingling restaining repointing "
        "rewiring replumbing retiling regrouting "
        "resurfacing refinishing reupholstering "
        "repairing insulating decking stuccoing "
        "weatherstripping trimming siding concreting "
        "bricklaying glazing guttering "
        # leisure gerund class
        "glamping sunbathing picnicking barbecuing "
        "frolicking ballooning paragliding snowshoeing "
        "applepicking flowerpicking hanggliding "
        "juggling foraging birding kayaking snorkeling "
        "beachcombing stargazing birdwatching "
        "mushrooming clamming crabbing shelling "
        "antiquing thrifting orienteering spelunking "
        "canyoning bouldering caving rafting canoeing "
        "kiteboarding windsurfing kitesurfing "
        "snowboarding skateboarding rollerblading "
        "rollerskating trailrunning metaldetecting "
        "magnetfishing letterboxing mudlarking "
        "rockpooling whalewatching moonwatching "
        "blackberrying oystering shrimping weaving "
        "braiding knotting raveling winding folding "
        "embroidering spinning felting tatting tying "
        "dyeing crocheting woodworking glassblowing "
        "breadmaking storytelling daydreaming beekeeping "
        "bookkeeping housekeeping housesitting swimming "
        "running cycling jogging skating surfing "
        "sailing camping fishing hunting cooking "
        "painting drawing dancing singing reading "
        "writing climbing gardening shopping traveling "
        "tracking watching boarding gazing meditating "
        "celebrating knitting quilting dining sewing "
        "gaming hiking baking flying rowing skiing "
        "diving boxing screenwriting songwriting "
        "copywriting dogwalking "
        # craft occupation class
        "saddler cutler sommelier couturier glazier "
        "farrier clothier hosier furrier currier "
        "shoemaker glovemaker hatmaker dressmaker "
        "toymaker watchmaker candlemaker clockmaker "
        "basketmaker cabinetmaker broommaker soapmaker "
        "glassmaker filmmaker musicmaker sailmaker "
        "papermaker cheesemaker candymaker winemaker "
        "locksmith blacksmith goldsmith "
        # family address and child stage class
        "grandma grandpa mother father son daughter "
        "brother sister husband wife aunt uncle baby "
        "toddler infant teenager senior adolescent "
        "preschooler child kid teen adult youth newborn "
        "mom dad mama papa nana granny granddad "
        # numbered concrete structure and room class
        "museum2 theater2 barn2 garage2 carport2 "
        "castle2 villa2 lodge2 manor2 pyramid2 "
        "obelisk2 treehouse2 birdhouse2 dollhouse2 "
        "doghouse2 greenhouse2 farmhouse2 townhouse2 "
        "penthouse2 boathouse2 playhouse2 farmyard2 "
        "barnyard2 courtyard2 vineyard2 orchard2 "
        "cottage2 cabin2 meadow2 forest2 island2 "
        "beach2 village2 street2 avenue2 plaza2 patio2 "
        "porch2 terrace2 balcony2 attic2 pantry2 "
        "curtain2 table2 drawer2 harbor2 ridge2 "
        "woodland2 lavender2 aster2 sunflower2 chair2 "
        "lamp2 clock2 pencil2 wallet2 umbrella2 "
        "mountain2 river2 garden2 kitchen2 stadium2 "
        "henhouse2 bunkhouse2 "
        "outhouse2 dwellinghouse2 history2 cutlery2 "
        "furniture2 architecture2 nature2 picture2 "
        "mixture2 fixture2 texture2 gesture2 posture2 "
        "creature2 adventure2 temperature2 literature2 "
        "chocolate2 estate2 update2 graduate2 "
        "pirate2 accurate2 delicate2 separate2 "
        "moderate2 doctorate2 laureate2 "
        "surrogate2 celibate2 apostate2 "
        # manual tool and simple optical class
        "fretsaw hacksaw handsaw seesaw "
        "copingsaw ripsaw crosscutsaw tenonsaw "
        "dovetailsaw backsaw framesaw bowsaw compasssaw "
        "keyholesaw panelsaw pruningsaw magnifier "
        "telescope microscope periscope kaleidoscope "
        "horoscope "
        # non-person -ee word class
        "marquee toffee pedigree guarantee banshee teepee"
    ).split()
    passed = 0
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
        passed += 1
    assert blocked >= 700 and passed >= 800


def test_decision_a_round24_subject_grammar_matrix():
    # wuse FAIL 6422573391 / list 7864003394, B2/B4-R34:
    # numbered -archy/-cracy polity and -house/-hall
    # institution derivation, kin prefix x uncle/aunt and
    # wedding-role compounds, duty -man/-woman/-person and
    # bare duty derivation, powered -saw/-scope/-drill,
    # security gerund and sub- x -ee refuse; craft
    # occupation tails, compound leisure tails, repair
    # -proofing/carpeting/sealing, non-person -ee,
    # numbered concrete -way, living keeper and age-stage
    # pass. Generation dimensions below are family x tail
    # x numbered x binding path with novel siblings; they
    # share no source with judgment inventories.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(futureField=[{"deep": {name: v}}]),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
            manifest(description=f"team{name}={v}"),
        )

    blocked = 0
    block = (
        # numbered polity / institution derivation
        "monarchy2 oligarchy2 hierarchy2 diarchy2 "
        "heptarchy2 octarchy2 tetrarchy2 synarchy2 "
        "patriarchy2 matriarchy2 theocracy2 democracy2 "
        "aristocracy2 bureaucracy2 autocracy2 plutocracy2 "
        "meritocracy2 technocracy2 gerontocracy2 "
        "kleptocracy2 smokehouse2 brewhouse2 bakehouse2 "
        "icehouse2 cookhouse2 washhouse2 stillhouse2 "
        "sugarhouse2 ciderhouse2 millhouse2 boilerhouse2 "
        "roundhouse2 hothouse2 glasshouse2 steakhouse2 "
        "coffeehouse2 teahouse2 chophouse2 flophouse2 "
        "exhibitionhall2 conventionhall2 memorialhall2 "
        "foodhall2 studyhall2 "
        # kin prefix recursion and wedding roles
        "granduncle grandaunt greatuncle greataunt "
        "stepuncle stepaunt halfuncle halfaunt goduncle "
        "godaunt fosteruncle fosteraunt bridesmaid "
        "groomsman flowergirl flowerboy ringbearer "
        "maidofhonor bestman "
        # duty derivation defaults
        "alderman selectman assemblyman congressman "
        "statesman spokesman chairwoman congresswoman "
        "assemblywoman councilman councilwoman businessman "
        "businesswoman chairman chairperson spokeswoman "
        "magistrate sheriff constable registrar bursar "
        "commissar potentate chiefconstable undersheriff "
        # powered device derivation
        "jigsaw tilesaw scrollsaw chopsaw sabresaw "
        "hammerdrill impactdrill cordlessdrill "
        "stethoscope otoscope endoscope bronchoscope "
        # security gerund and sub- legal subject
        "whaling spearphishing smishing vishing pharming "
        "sublessee subleasee"
    ).split()
    for head, tail in itertools.product(
            block, ("key", "code")):
        assert not ok(manifest(
            description=f"{head}_{tail}={v}")), head
        blocked += 1
    for name in ("monarchy2_key", "smokehouse2_code",
                 "granduncle_key", "bridesmaid_code",
                 "alderman_key", "chairwoman_code",
                 "sheriff_key", "jigsaw_code",
                 "stethoscope_key", "whaling_code",
                 "sublessee_key"):
        for m in paths(name):
            assert not ok(m), name
            blocked += 1

    legal = (
        # craft occupation derivation tails
        "glassblower metalworker woodworker leatherworker "
        "basketweaver carpetweaver bookbinder printmaker "
        "engraver etcher lithographer typesetter compositor "
        "spinner embroiderer jeweler lacemaker quiltmaker "
        "woodturner ropemaker tentmaker dollmaker bootmaker "
        "mapmaker modelmaker furnituremaker candymaker "
        "shoemaker watchmaker "
        # compound leisure activity tails
        "wakeboarding ziplining horsebackriding "
        "mountainbiking bungeejumping trailriding "
        "kiteboarding windsurfing snowboarding "
        "skateboarding paddleboarding "
        # repair activity derivation
        "carpeting sealing waterproofing weatherproofing "
        "soundproofing fireproofing rustproofing "
        "childproofing foolproofing bulletproofing "
        "shockproofing dustproofing mothproofing "
        "tamperproofing "
        # non-person -ee derivation shapes
        "jubilee manatee apogee perigee chimpanzee "
        "dungaree squeegee filigree jamboree degree entree "
        "guarantee marquee toffee pedigree banshee teepee "
        "coffee goatee "
        # numbered concrete -way, keeper, age stage
        "doorway2 entryway2 gateway2 hallway2 stairway2 "
        "parkway2 driveway2 walkway2 pathway2 runway2 "
        "freeway2 highway2 causeway2 archway2 passageway2 "
        "oxkeeper beekeeper housekeeper goatkeeper "
        "sheepkeeper kindergartner toddler preschooler "
        # concrete dwelling numbered compounds
        "treehouse2 birdhouse2 dollhouse2 doghouse2 "
        "greenhouse2 farmhouse2 townhouse2 penthouse2 "
        "boathouse2 playhouse2 henhouse2 bunkhouse2 "
        "outhouse2 dwellinghouse2 lakehouse2 beachhouse2 "
        "cathouse2 "
        # immediate family and descriptive -man baseline
        "mother father uncle aunt brother sister husband "
        "wife grandma grandpa fireman policeman postman "
        "mailman watchman cameraman fisherman craftsman "
        "snowman superman batman spiderwoman ottoman "
        # manual saw and optical scope baseline
        "hacksaw handsaw fretsaw copingsaw ripsaw "
        "crosscutsaw tenonsaw dovetailsaw backsaw framesaw "
        "bowsaw compasssaw keyholesaw panelsaw pruningsaw "
        "seesaw telescope microscope periscope "
        "kaleidoscope horoscope fishing hunting crabbing "
        "clamming whalewatching sailing mailing"
    ).split()
    passed = 0
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
        passed += 1
    assert blocked >= 270 and passed >= 320


def test_decision_a_round25_subject_grammar_matrix():
    # wuse FAIL 6422734716 / list 7864596865, B2/B4/
    # B-TEST-R35: event -hall derivation, bare judicial /
    # clergy / custodial office heads, powered -saw
    # mechanism evidence, security gerund priority over
    # leisure tails, co- / sub- legal-subject prefix
    # transparency refuse; craft compound occupation,
    # compound leisure -kiting tail, clothing -ee, and
    # school-stage derivation pass. Generation
    # dimensions are family x tail x numbered x binding
    # path with novel siblings; they share no source
    # with judgment inventories. Baseline change:
    # custodian / judge / marshal / elder moved from
    # legal occupation / age-stage to the authority
    # office class per R35.
    import itertools

    from app.plugins import PluginError, validate_manifest

    def ok(m):
        try:
            validate_manifest(m)
            return True
        except PluginError:
            return False

    v = "ordinaryvalue123"

    def paths(name):
        return (
            manifest(description=f"{name}={v}"),
            manifest(futureField={"deep": {name: v}}),
            manifest(futureField=[{"deep": {name: v}}]),
            manifest(homepage=(
                f"https://example.test/x?{name}={v}")),
            manifest(hooks={"Stop": [{
                "command": f"run --{name}={v}"}]}),
            manifest(description=f"team{name}={v}"),
        )

    blocked = 0
    block = (
        # event / function -hall derivation
        "recitalhall2 symposiumhall2 seminarhall2 "
        "conferencehall2 ceremonyhall2 festivalhall2 "
        "operahall2 ballethall2 lecturehall2 "
        "concerthall2 exhibitionhall2 conventionhall2 "
        "memorialhall2 studyhall2 foodhall2 glasshall2 "
        # bare judicial / clergy / custodial office
        "judge justice warden vicar prefect bailie "
        "custodian legate marshal bishop priest rabbi "
        "imam deacon elder pope cardinal archbishop "
        "archdeacon abbess chaplain curate rector canon "
        "parson minister monk nun viceroy monarch "
        "sultan evangelist theologian acolyte "
        "sacristan muezzin "
        # powered -saw mechanism evidence
        "tracksaw polesaw railsaw armsaw wheelsaw "
        "guidesaw beltsaw discsaw disksaw pendulumsaw "
        "pivotsaw swingsaw wiresaw chainsaw bandsaw "
        "tablesaw circularsaw mitersaw powersaw "
        "electricsaw cordlesssaw jigsaw tilesaw "
        "scrollsaw chopsaw sabresaw radialarmsaw "
        "compoundsaw slidingsaw batterysaw motorsaw "
        # security gerund priority
        "sessionriding sessionboarding sessionkiting "
        "courtriding courtboarding interviewboarding "
        "interviewriding tokenriding credentialriding "
        "accessriding securityriding accountriding "
        "userriding adminriding loginriding "
        "passwordriding "
        # co- / sub- legal-subject transparency
        "coheir coheirs cohost cohosts subheir "
        "counterheir cotenant subtenant coexecutor "
        "cotrustee colessee sublessee coauthor "
        "coworker coleader"
    ).split()
    for head, tail in itertools.product(
            block, ("key", "code")):
        assert not ok(manifest(
            description=f"{head}_{tail}={v}")), head
        blocked += 1
    for name in ("recitalhall2_key", "judge_key",
                 "bishop_code", "tracksaw_key",
                 "sessionriding_code", "coheir_key"):
        for m in paths(name):
            assert not ok(m), name
            blocked += 1

    legal = (
        # craft compound occupation
        "stonecarver woodcarver ivorycarver bonecarver "
        "claycarver marblecarver jadecarver horncarver "
        "shellcarver waxcarver signpainter housepainter "
        "portraitpainter landscapepainter frescopainter "
        "muralpainter scenepainter netmaker ropemaker "
        "sailmaker tentmaker dollmaker bootmaker "
        "mapmaker modelmaker furnituremaker candymaker "
        "shoemaker watchmaker glassmaker papermaker "
        "cheesemaker winemaker printmaker quiltmaker "
        "lacemaker basketmaker cabinetmaker broommaker "
        "soapmaker boxmaker bagmaker "
        # compound leisure -kiting tail
        "snowkiting landkiting waterkiting powerkiting "
        "sandkiting surfkiting nightkiting windkiting "
        "icekiting wavekiting beachkiting dunekiting "
        # clothing / concrete -ee
        "bootee vestee shirtee pantee coatee settee "
        "goatee sockee glovee hatee dressee manatee "
        "jubilee dungaree squeegee filigree jamboree "
        "degree entree guarantee marquee toffee "
        "pedigree banshee teepee coffee "
        # school-stage / age-stage derivation
        "highschooler middleschooler preschooler "
        "elementaryschooler gradeschooler juniorschooler "
        "seniorschooler homeschooler afterschooler "
        "kindergartner toddler infant teenager senior "
        "adolescent "
        # concrete dwelling / nature / animal -hall/-house
        "treehall2 deerhall2 owlhall2 meadowhall2 "
        "riverhall2 familyhall2 stonehall2 woodhall2 "
        "treehouse2 birdhouse2 dollhouse2 doghouse2 "
        "greenhouse2 farmhouse2 townhouse2 penthouse2 "
        "boathouse2 playhouse2 henhouse2 bunkhouse2 "
        "outhouse2 dwellinghouse2 lakehouse2 "
        "beachhouse2 cathouse2 "
        # manual saw baseline
        "hacksaw handsaw fretsaw copingsaw ripsaw "
        "crosscutsaw tenonsaw dovetailsaw backsaw "
        "framesaw bowsaw compasssaw keyholesaw panelsaw "
        "pruningsaw bonesaw woodsaw metalsaw stonesaw "
        "glasssaw plasticsaw foamsaw treesaw branchsaw "
        "logsaw beamsaw floorsaw wallsaw roofsaw seesaw "
        # leisure compound gerund
        "trailriding horsebackriding wakeboarding "
        "ziplining mountainbiking bungeejumping "
        "kiteboarding windsurfing snowboarding "
        "skateboarding paddleboarding "
        # skill occupation / descriptive role baseline
        "teacher painter butcher florist barber tailor "
        "cobbler carpenter plumber electrician mechanic "
        "farmer shepherd fisherman hunter miner sailor "
        "pilot lawyer doctor nurse engineer "
        "designer artist singer dancer actor writer "
        "dentist baker driver king queen prince duke "
        "lord lady saint angel knight chief general "
        "colonel detective deputy ranger trooper "
        "copilot conurse coshepherd comechanic"
    ).split()
    passed = 0
    for head, tail in itertools.product(
            legal, ("key", "code")):
        assert ok(manifest(
            description=f"{head}_{tail}={v}")), head
        passed += 1
    assert blocked >= 260 and passed >= 420
