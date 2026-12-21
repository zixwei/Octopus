"""ChatGPT/Codex official adaptation: plugin, OAuth MCP, Codex runner.

These tests use fake OAuth clients and a fake Codex backend. They do not
prove a real ChatGPT/Codex account login; that remains UNKNOWN until the
owner verifies it on a real account/device.
"""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import codex_runner, config, storage
from app.identity.keyhash import hash_key_map
from app.storage import openai_adapter as adapter_store

REPO = Path(__file__).resolve().parents[2]
HUB = "https://hub.example"
RESOURCE = f"{HUB}/mcp"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
TENANT_KEYS = {"tkey-a": "tenant-a", "tkey-b": "tenant-b"}
AGENT_KEYS = {
    "chatgpt-key": {"agent_id": "chatgpt", "tenant_id": "tenant-a"},
    "codex-key": {"agent_id": "codex", "tenant_id": "tenant-a"},
    "worker-key": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(
    hashlib.sha256(VERIFIER.encode("ascii")).digest()
).decode("ascii").rstrip("=")


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "openai_adapter.db"
    monkeypatch.setenv("AI_FLEET_HUB_PUBLIC_URL", HUB)
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS))
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS))
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("AI_FLEET_CODEX_RUNNER_ENABLED", raising=False)
    monkeypatch.delenv("AI_FLEET_CODEX_AGENT_IDS", raising=False)
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name, product in (
            ("console", "Owner", ""),
            ("chatgpt", "ChatGPT", "ChatGPT"),
            ("codex", "Codex", "Codex"),
            ("worker-a", "Worker", "Muse"),
        ):
            if aid == "console":
                # Reserved system sender: seeded directly, never minted
                # via POST /agents (F1r).
                from app.messaging import now_iso

                storage.insert_agent(aid, "tenant-a", name, f"http://{aid}",
                                     [], "Pending", now_iso())
            else:
                r = client.post(
                    "/agents", headers=ADMIN,
                    json={"agent_id": aid, "name": name,
                          "endpoint": f"http://{aid}"},
                )
                assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"openai-{aid}")
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE agents SET product = ? WHERE tenant_id = ? AND agent_id = ?",
                    (product, "tenant-a", aid),
                )
                conn.commit()
        yield client


def _register(client, scope="octopus:read octopus:write octopus:dispatch"):
    r = client.post(
        "/oauth/register",
        json={
            "client_name": "ChatGPT",
            "redirect_uris": [REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": scope,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def _authorize(client, client_id, scope="octopus:read", agent_id="chatgpt",
               credential="tkey-a", resource=RESOURCE, redirect_uri=REDIRECT):
    return client.post(
        "/oauth/authorize",
        data={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": "state-123",
            "scope": scope,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "resource": resource,
            "agent_id": agent_id,
            "credential": credential,
            "decision": "approve",
        },
        follow_redirects=False,
    )


def _code(client, client_id, **kwargs):
    r = _authorize(client, client_id, **kwargs)
    assert r.status_code == 302, r.text
    params = parse_qs(urlparse(r.headers["location"]).query)
    assert params["iss"] == [HUB]
    assert params["state"] == ["state-123"]
    return params["code"][0]


def _token(client, client_id, code, verifier=VERIFIER, redirect_uri=REDIRECT,
           resource=RESOURCE):
    return client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "resource": resource,
        },
    )


def _tokens(client, scope="octopus:read", agent_id="chatgpt",
            credential="tkey-a"):
    client_id = _register(client)
    code = _code(client, client_id, scope=scope, agent_id=agent_id,
                 credential=credential)
    r = _token(client, client_id, code)
    assert r.status_code == 200, r.text
    return client_id, r.json()


def test_emergency_stop_blocks_credential_minting_side_effects(hub, monkeypatch):
    client_id = _register(hub)  # registration works before the stop
    redeem_code = hub.post("/connect-codes", headers=ADMIN, json={
        "agent_id": "stop-new", "name": "stop-new"})
    assert redeem_code.status_code == 200, redeem_code.text
    normal_code = hub.post("/connect-codes", headers=ADMIN, json={
        "agent_id": "normal-new", "name": "normal-new"})
    assert normal_code.status_code == 200, normal_code.text
    assert hub.post("/connect/redeem", json={
        "code": normal_code.json()["code"]}).status_code == 200
    auth_code = _code(hub, client_id)  # authorization works before the stop

    with storage.connect() as conn:
        before_clients = conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_clients").fetchone()["n"]
        before_codes = conn.execute(
            "SELECT COUNT(*) AS n FROM connect_codes").fetchone()["n"]
        before_tokens = conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_tokens").fetchone()["n"]
        before_auth_codes = conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_authorization_codes"
        ).fetchone()["n"]
        before_used_auth_codes = conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_authorization_codes"
            " WHERE used_at IS NOT NULL").fetchone()["n"]
        before_agents = [tuple(row) for row in conn.execute(
            "SELECT agent_id, status, product FROM agents"
            " WHERE tenant_id='tenant-a' ORDER BY agent_id").fetchall()]
        before_issued_keys = conn.execute(
            "SELECT COUNT(*) AS n FROM issued_agent_keys"
        ).fetchone()["n"]
        before_active_issued_keys = conn.execute(
            "SELECT COUNT(*) AS n FROM issued_agent_keys"
            " WHERE revoked_at IS NULL").fetchone()["n"]

    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    redeem = hub.post("/connect/redeem", json={"code": redeem_code.json()["code"]})
    assert redeem.status_code == 403, redeem.text
    assert "agent_key" not in redeem.json()
    assert hub.post("/connect-codes", headers=ADMIN,
                    json={"agent_id": "stop-new-2"}).status_code == 403
    assert hub.post("/oauth/register", json={
        "client_name": "blocked", "redirect_uris": [REDIRECT],
        "grant_types": ["authorization_code"],
        "response_types": ["code"], "token_endpoint_auth_method": "none",
        "scope": "octopus:read",
    }).status_code == 403
    assert _authorize(hub, client_id).status_code == 403
    assert _token(hub, client_id, auth_code).status_code == 403

    # The emergency stop blocks state-changing credential routes regardless
    # of caller; reads remain available and agent REST writes stay denied.
    agents = hub.get("/agents", headers=ADMIN)
    assert agents.status_code == 200, agents.text
    assert all(a["agent_id"] != "stop-new" for a in agents.json())
    assert hub.get("/tasks", headers={"X-API-Key": "worker-key"}).status_code == 200
    assert hub.post("/tasks", headers={"X-API-Key": "worker-key"},
                    json={"agent_id": "worker-a", "title": "during stop"}
                    ).status_code == 403

    with storage.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_clients").fetchone()["n"] == before_clients
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM connect_codes").fetchone()["n"] == before_codes
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_tokens").fetchone()["n"] == before_tokens
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_authorization_codes"
        ).fetchone()["n"] == before_auth_codes
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_authorization_codes"
            " WHERE used_at IS NOT NULL").fetchone()["n"] == before_used_auth_codes
        after_agents = [tuple(row) for row in conn.execute(
            "SELECT agent_id, status, product FROM agents"
            " WHERE tenant_id='tenant-a' ORDER BY agent_id").fetchall()]
        assert after_agents == before_agents
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM issued_agent_keys"
        ).fetchone()["n"] == before_issued_keys
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM issued_agent_keys"
            " WHERE revoked_at IS NULL").fetchone()["n"] == before_active_issued_keys
        row = conn.execute(
            "SELECT used_at, revoked_at FROM connect_codes"
            " WHERE tenant_id='tenant-a' AND agent_id='stop-new'"
        ).fetchone()
        assert row["used_at"] is None and row["revoked_at"] is None


def _mcp(client, method, params=None, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(
        "/mcp", headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def _call(client, name, arguments, token):
    return _mcp(client, "tools/call", {"name": name, "arguments": arguments}, token)


def test_oauth_discovery_challenge_and_tool_metadata(hub):
    protected = hub.get("/.well-known/oauth-protected-resource")
    assert protected.status_code == 200
    assert protected.json()["resource"] == RESOURCE
    assert protected.json()["authorization_servers"] == [HUB]

    metadata = hub.get("/.well-known/oauth-authorization-server")
    assert metadata.status_code == 200
    body = metadata.json()
    assert body["issuer"] == HUB
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert body["token_endpoint_auth_methods_supported"] == ["none"]
    assert body["authorization_response_iss_parameter_supported"] is True
    assert body["client_id_metadata_document_supported"] is False
    assert "tkey-a" not in metadata.text
    assert "chatgpt-key" not in metadata.text

    unauthenticated = _mcp(hub, "ping")
    assert unauthenticated.status_code == 401
    challenge = unauthenticated.headers["www-authenticate"]
    assert f'resource_metadata="{HUB}/.well-known/oauth-protected-resource"' in challenge
    assert 'scope="octopus:read"' in challenge

    _, tokens = _tokens(hub)
    tools = _mcp(hub, "tools/list", token=tokens["access_token"])
    assert tools.status_code == 200, tools.text
    by_name = {tool["name"]: tool for tool in tools.json()["result"]["tools"]}
    assert by_name["get_profile"]["_meta"]["openai/profile"] is True
    for tool in by_name.values():
        assert set(tool["annotations"]) == {
            "title", "readOnlyHint", "destructiveHint",
            "idempotentHint", "openWorldHint",
        }
        assert tool["outputSchema"]["type"] == "object"

    profile = _call(hub, "get_profile", {}, tokens["access_token"])
    result = profile.json()["result"]
    assert result["structuredContent"]["agent_id"] == "chatgpt"
    assert result["structuredContent"]["id"].startswith("prf_")
    assert "tkey-a" not in profile.text
    assert "chatgpt-key" not in profile.text


def test_oauth_scope_enforcement_and_dispatch(hub):
    _, read_tokens = _tokens(hub, scope="octopus:read")
    denied = _call(
        hub, "send_task",
        {"agent_id": "worker-a", "title": "Should not dispatch"},
        read_tokens["access_token"],
    )
    assert denied.status_code == 403
    assert "insufficient_scope" in denied.headers["www-authenticate"]
    assert "octopus:dispatch" in denied.headers["www-authenticate"]

    _, dispatch_tokens = _tokens(
        hub, scope="octopus:read octopus:dispatch"
    )
    created = _call(
        hub, "send_task",
        {
            "agent_id": "worker-a",
            "title": "Review the adapter",
            "body": "Check OAuth scopes",
            "acceptance_criteria": "Report PASS or FAIL with evidence",
        },
        dispatch_tokens["access_token"],
    )
    assert created.status_code == 200, created.text
    result = created.json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["agent_id"] == "worker-a"
    assert result["structuredContent"]["created_by_agent_id"] == "chatgpt"


def test_oauth_pkce_redirect_resource_and_single_use_code(hub):
    client_id = _register(hub)

    bad_resource = _authorize(
        hub, client_id, resource="https://other.example/mcp"
    )
    assert bad_resource.status_code == 302
    params = parse_qs(urlparse(bad_resource.headers["location"]).query)
    assert params["error"] == ["invalid_target"]
    assert params["iss"] == [HUB]

    bad_redirect = _authorize(
        hub, client_id, redirect_uri="https://chatgpt.com/other"
    )
    assert bad_redirect.status_code == 400
    assert bad_redirect.json()["error"] == "invalid_request"

    code = _code(hub, client_id)
    wrong_verifier = _token(hub, client_id, code, verifier="x" * 64)
    assert wrong_verifier.status_code == 400
    assert wrong_verifier.json()["error"] == "invalid_grant"
    replay = _token(hub, client_id, code)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"

    code = _code(hub, client_id)
    wrong_redirect = _token(
        hub, client_id, code, redirect_uri="https://chatgpt.com/other"
    )
    assert wrong_redirect.status_code == 400
    assert wrong_redirect.json()["error"] == "invalid_grant"

    invalid_client = hub.post(
        "/oauth/register",
        json={
            "redirect_uris": ["http://evil.example/callback"],
            "token_endpoint_auth_method": "client_secret_basic",
        },
    )
    assert invalid_client.status_code == 400


def test_oauth_refresh_rotation_reuse_revocation_expiry_and_hashes(hub):
    client_id, tokens = _tokens(hub)
    access = tokens["access_token"]
    refresh = tokens["refresh_token"]

    with storage.connect() as conn:
        rows = conn.execute(
            "SELECT token_hash, token_type FROM oauth_tokens"
        ).fetchall()
        code_rows = conn.execute(
            "SELECT code_hash FROM oauth_authorization_codes"
        ).fetchall()
    stored = {row["token_hash"] for row in rows}
    assert access not in stored
    assert refresh not in stored
    assert hashlib.sha256(access.encode()).hexdigest() in stored
    assert hashlib.sha256(refresh.encode()).hexdigest() in stored
    assert all(len(row["code_hash"]) == 64 for row in code_rows)

    rotated = hub.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh,
            "resource": RESOURCE,
        },
    )
    assert rotated.status_code == 200, rotated.text
    new_tokens = rotated.json()
    assert new_tokens["access_token"] != access
    assert new_tokens["refresh_token"] != refresh

    reuse = hub.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh,
            "resource": RESOURCE,
        },
    )
    assert reuse.status_code == 400
    assert reuse.json()["error"] == "invalid_grant"
    # Reuse revokes the family, including the legitimately rotated token.
    assert _mcp(hub, "ping", token=new_tokens["access_token"]).status_code == 401

    client_id, tokens = _tokens(hub)
    revoked = hub.post(
        "/oauth/revoke",
        data={"token": tokens["access_token"], "client_id": client_id},
    )
    assert revoked.status_code == 200
    assert _mcp(hub, "ping", token=tokens["access_token"]).status_code == 401

    _, tokens = _tokens(hub)
    token_hash = hashlib.sha256(tokens["access_token"].encode()).hexdigest()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE oauth_tokens SET expires_at = '2000-01-01T00:00:00+00:00' "
            "WHERE token_hash = ?",
            (token_hash,),
        )
        conn.commit()
    assert _mcp(hub, "ping", token=tokens["access_token"]).status_code == 401


def test_oauth_agent_key_binding_and_tenant_isolation(hub):
    _, tokens = _tokens(
        hub, agent_id="", credential="chatgpt-key"
    )
    profile = _call(hub, "get_profile", {}, tokens["access_token"])
    assert profile.json()["result"]["structuredContent"]["agent_id"] == "chatgpt"

    mismatch = _authorize(
        hub, _register(hub), agent_id="codex", credential="chatgpt-key"
    )
    assert mismatch.status_code == 200
    assert "does not match" in mismatch.text

    task = hub.post(
        "/tasks", headers={"X-API-Key": "tkey-b"},
        json={"agent_id": "worker-a", "title": "cross tenant probe"},
    )
    # The worker belongs to tenant-a, so tenant-b cannot dispatch to it.
    assert task.status_code in {400, 403, 404}


class FakeCodexBackend:
    def __init__(self):
        self.calls = []

    def run_turn(self, *, prompt, thread_id, config, on_event):
        self.calls.append(
            {"prompt": prompt, "thread_id": thread_id, "config": config}
        )
        on_event({
            "method": "approval/requested",
            "params": {"approval": "requested", "api_key": "must-redact"},
        })
        on_event({
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "text": "done"}},
        })
        return {
            "thread_id": thread_id or "thread-codex-1",
            "final_response": "Codex finished with evidence.",
            "status": "completed",
        }


def _codex_task(hub, title="Implement the change"):
    r = hub.post(
        "/tasks", headers=ADMIN,
        json={
            "agent_id": "codex",
            "title": title,
            "body": "Make the smallest correct change and test it.",
            "acceptance_criteria": "Tests pass",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _insert_run(task_id, run_id):
    now = "2026-12-16T00:00:00+00:00"
    adapter_store.insert_codex_run(
        {
            "run_id": run_id,
            "tenant_id": "tenant-a",
            "agent_id": "codex",
            "task_id": task_id,
            "thread_id": None,
            "reason": "task_assigned",
            "status": "queued",
            "approval_state": "none",
            "created_at": now,
            "updated_at": now,
        }
    )
    return {
        "run_id": run_id,
        "tenant_id": "tenant-a",
        "agent_id": "codex",
        "task_id": task_id,
        "reason": "task_assigned",
        "prompt": "Make the smallest correct change and test it.",
        "sender_agent_id": None,
        "context": "",
    }


def test_codex_runner_start_resume_stream_approval_and_writeback(
    hub, tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AI_FLEET_CODEX_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "codex")
    monkeypatch.setenv("AI_FLEET_CODEX_WORKSPACE", str(workspace))
    monkeypatch.setenv("AI_FLEET_CODEX_SANDBOX", "read_only")
    monkeypatch.setenv("AI_FLEET_CODEX_APPROVAL_MODE", "deny_all")

    task = _codex_task(hub)
    backend = FakeCodexBackend()
    first = codex_runner.execute_run(
        _insert_run(task["task_id"], "run-1"), backend=backend
    )
    assert first["status"] == "completed"
    assert first["thread_id"] == "thread-codex-1"
    assert first["approval_state"] == "requested"
    assert backend.calls[0]["thread_id"] is None
    assert backend.calls[0]["config"].sandbox == "read_only"

    mapping = adapter_store.get_codex_thread(
        "tenant-a", "codex", task["task_id"]
    )
    assert mapping["thread_id"] == "thread-codex-1"
    events = adapter_store.list_codex_events("tenant-a", "run-1")
    assert [event["event_type"] for event in events] == [
        "approval/requested", "item/completed"
    ]
    assert events[0]["payload"]["api_key"] == "[redacted]"
    assert storage.get_task(task["task_id"])["status"] == "completed"

    messages = hub.get(
        f"/tasks/{task['task_id']}/messages", headers=ADMIN
    )
    assert messages.status_code == 200, messages.text
    assert "Codex finished with evidence." in messages.text

    second_task = _codex_task(hub, "Continue in a new Octopus task")
    # Same task mapping is the resume contract; use the first task's mapping
    # by executing another run against it after reopening status in storage.
    with storage.connect() as conn:
        conn.execute(
            "UPDATE tasks SET status = 'submitted' WHERE task_id = ?",
            (task["task_id"],),
        )
        conn.commit()
    second = codex_runner.execute_run(
        _insert_run(task["task_id"], "run-2"), backend=backend
    )
    assert second["status"] == "completed"
    assert backend.calls[1]["thread_id"] == "thread-codex-1"
    assert second_task["agent_id"] == "codex"


def test_codex_runner_missing_sdk_and_unsafe_config_fail_closed(
    hub, tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AI_FLEET_CODEX_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "codex")
    monkeypatch.setenv("AI_FLEET_CODEX_WORKSPACE", str(workspace))
    monkeypatch.setenv("AI_FLEET_CODEX_SANDBOX", "full_access")
    with pytest.raises(codex_runner.CodexRunnerError, match="full_access"):
        codex_runner.load_config()

    monkeypatch.setenv("AI_FLEET_CODEX_SANDBOX", "read_only")
    monkeypatch.setitem(sys.modules, "openai_codex", None)
    with pytest.raises(codex_runner.CodexSdkUnavailable, match="not installed"):
        codex_runner.OfficialCodexBackend().run_turn(
            prompt="probe",
            thread_id=None,
            config=codex_runner.load_config(),
            on_event=lambda event: None,
        )

    class MissingSdkBackend:
        def run_turn(self, **kwargs):
            raise codex_runner.CodexSdkUnavailable(
                "official Python Codex SDK is not installed"
            )

    task = _codex_task(hub, "Missing SDK must fail visibly")
    failed = codex_runner.execute_run(
        _insert_run(task["task_id"], "run-missing"), backend=MissingSdkBackend()
    )
    assert failed["status"] == "failed"
    assert "not installed" in failed["error"]
    assert storage.get_task(task["task_id"])["status"] == "failed"
    messages = hub.get(f"/tasks/{task['task_id']}/messages", headers=ADMIN)
    assert "no Codex result was produced" in messages.text


def test_codex_runner_event_enqueue_is_explicit_and_deduplicated(
    hub, tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AI_FLEET_CODEX_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "codex")
    monkeypatch.setenv("AI_FLEET_CODEX_WORKSPACE", str(workspace))

    task = _codex_task(hub, "Event-triggered Codex run")
    captured = {}

    from app import job_runner
    from app.storage import job_queue

    monkeypatch.setattr(job_runner, "enabled", lambda: True)
    monkeypatch.setattr(job_runner, "start", lambda: True)

    def fake_enqueue(kind, payload, dedup_key=None):
        captured.update(kind=kind, payload=payload, dedup_key=dedup_key)
        return "job-1"

    monkeypatch.setattr(job_queue, "enqueue", fake_enqueue)
    assert codex_runner.maybe_enqueue(
        "tenant-a", "codex", reason="task_assigned", prompt="Do it",
        task_id=task["task_id"], sender_agent_id="console",
    ) is True
    assert captured["kind"] == "codex_runner"
    assert captured["payload"]["agent_id"] == "codex"
    assert captured["dedup_key"].startswith("codex-run:")
    runs = adapter_store.list_codex_runs(
        "tenant-a", agent_id="codex", task_id=task["task_id"]
    )
    assert runs[0]["status"] == "queued"

    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "someone-else")
    assert codex_runner.maybe_enqueue(
        "tenant-a", "codex", reason="task_assigned", prompt="Do it again",
        task_id=task["task_id"], sender_agent_id="console",
    ) is False


def test_openai_plugin_package_and_codex_template_have_no_secrets():
    plugin = json.loads((REPO / "plugins/octopus/plugin.json").read_text())
    mcp = json.loads((REPO / "plugins/octopus/mcp.json").read_text())
    compat = json.loads(
        (REPO / "plugins/octopus/.codex-plugin/plugin.json").read_text()
    )
    compat_mcp = json.loads((REPO / "plugins/octopus/.mcp.json").read_text())
    marketplace = json.loads(
        (REPO / ".agents/plugins/marketplace.json").read_text()
    )

    assert plugin["name"] == "octopus"
    assert plugin["extensions"]["com.openai"]["onboardingSkill"] == (
        "./skills/octopus-setup/SKILL.md"
    )
    server = mcp["mcpServers"]["octopus"]
    assert server["type"] == "streamable-http"
    auth = server["extensions"]["com.openai"]["auth"]
    assert auth["type"] == "oauth"
    assert auth["client"] == {"mode": "dcr"}
    assert auth["baseScopes"] == ["octopus:read"]
    assert auth["defaultScopes"] == ["octopus:read"]
    assert compat["skills"] == "./skills/"
    assert compat["mcpServers"] == "./.mcp.json"
    assert compat_mcp["mcpServers"]["octopus"]["url"] == server["url"]
    assert marketplace["plugins"][0]["source"]["path"] == "./plugins/octopus"

    for skill in ("octopus-fleet", "octopus-setup"):
        text = (REPO / f"plugins/octopus/skills/{skill}/SKILL.md").read_text()
        assert text.startswith("---\n")
        assert f"name: {skill}" in text
        assert "poll" in text.lower()

    package_text = "\n".join(
        path.read_text(errors="ignore")
        for path in (REPO / "plugins/octopus").rglob("*")
        if path.is_file()
    )
    for marker in ("tkey-a", "chatgpt-key", "codex-key", "oct_at_", "oct_rt_"):
        assert marker not in package_text

    template = (REPO / "fleet-kit/templates/codex-config.toml").read_text()
    assert "[mcp_servers.octopus]" in template
    assert 'auth = "oauth"' in template
    assert 'bearer_token_env_var = "OCTOPUS_CODEX_AGENT_KEY"' in template
    assert "codex-key" not in template

    docs = (REPO / "docs/chatgpt-codex-connect.md").read_text()
    assert "不是普通轮询" in docs
    assert "人工兜底" in docs
    assert "UNKNOWN" in docs


def test_mcp_get_events_and_approvals_are_agent_scoped(hub):
    # F1: a worker-only task body must not leak to a chatgpt-bound token.
    created = hub.post(
        "/tasks", headers=ADMIN,
        json={
            "agent_id": "worker-a",
            "title": "Worker private task",
            "body": "worker-only-secret-body",
        },
    )
    assert created.status_code == 200, created.text
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO approvals (approval_id, tenant_id, operation, target,"
            " requested_by, reason, status, created_at, reviewer_agent_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("appr-worker", "tenant-a", "op", "target", "worker-a", "r",
             "pending", "2026-12-16T00:00:00+00:00", None),
        )
        conn.commit()

    _, tokens = _tokens(hub, scope="octopus:read")
    events = _call(
        hub, "get_events", {"after_seq": 0, "limit": 200},
        tokens["access_token"],
    )
    assert events.status_code == 200, events.text
    assert "worker-only-secret-body" not in events.text
    approvals = _call(
        hub, "list_approvals", {"status": "pending"}, tokens["access_token"]
    )
    assert approvals.status_code == 200, approvals.text
    assert "appr-worker" not in approvals.text

    # Tenant credential keeps whole-tenant visibility.
    tenant_events = hub.post(
        "/mcp", headers=ADMIN,
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "get_events",
                "arguments": {"after_seq": 0, "limit": 200},
            },
        },
    )
    assert tenant_events.status_code == 200, tenant_events.text
    assert "worker-only-secret-body" in tenant_events.text


def test_oauth_grant_types_and_default_registration_scope(hub):
    # F3/P4: omitted registration scope defaults to read only.
    r = hub.post(
        "/oauth/register",
        json={
            "client_name": "ChatGPT",
            "redirect_uris": [REDIRECT],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["scope"] == "octopus:read"
    client_id = r.json()["client_id"]

    # Consent discloses the unverified self-registered client.
    page = hub.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "scope": "octopus:read",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "resource": RESOURCE,
        },
    )
    assert page.status_code == 200, page.text
    assert "unverified" in page.text

    # F3/P3: no refresh grant registered -> no refresh token issued,
    # and the refresh grant is refused.
    code = _code(hub, client_id, scope="octopus:read")
    token = _token(hub, client_id, code)
    assert token.status_code == 200, token.text
    assert "refresh_token" not in token.json()
    refresh = hub.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": "oct_rt_forged",
            "resource": RESOURCE,
        },
    )
    assert refresh.status_code == 400
    assert refresh.json()["error"] == "unauthorized_client"


def test_codex_sdk_stream_consumed_once_and_resume_fallback(tmp_path, monkeypatch):
    # F2: SDK-faithful fake: run() after stream() raises, like
    # openai-codex 0.178.0 TurnHandle. Result must come from the stream.
    import types

    calls = {"resume": 0, "start": 0, "run": 0}

    class TransportClosedError(RuntimeError):
        pass

    class Handle:
        def stream(self):
            yield {
                "method": "item/completed",
                "params": {
                    "item": {
                        "type": "agentMessage",
                        "phase": "final_answer",
                        "text": "Streamed final answer.",
                    }
                },
            }
            yield {
                "method": "turn/completed",
                "params": {"turn": {"status": "completed", "error": None}},
            }

        def run(self):
            calls["run"] += 1
            raise TransportClosedError("Turn subscription closed")

    class Thread:
        id = "thread-new"

        def turn(self, message, **kwargs):
            assert message.tool_name == "octopus"
            return Handle()

    class Codex:
        def __init__(self, config=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def thread_resume(self, thread_id, **kwargs):
            calls["resume"] += 1
            raise RuntimeError("thread gone")

        def thread_start(self, **kwargs):
            calls["start"] += 1
            return Thread()

    fake = types.ModuleType("openai_codex")
    fake.Codex = Codex
    fake.CodexConfig = lambda cwd=None: object()
    fake.ExternalMessage = lambda tool_name, namespace, content: types.SimpleNamespace(
        tool_name=tool_name, namespace=namespace, content=content
    )
    fake.Sandbox = types.SimpleNamespace(read_only="read_only")
    fake.ApprovalMode = types.SimpleNamespace(deny_all="deny_all")
    monkeypatch.setitem(sys.modules, "openai_codex", fake)

    seen = []
    result = codex_runner.OfficialCodexBackend().run_turn(
        prompt="Do it",
        thread_id="thread-stale",
        config=codex_runner.CodexRunnerConfig(workspace_path=str(tmp_path)),
        on_event=seen.append,
    )
    assert result["final_response"] == "Streamed final answer."
    assert result["thread_id"] == "thread-new"
    assert calls == {"resume": 1, "start": 1, "run": 0}
    assert len(seen) == 2


def test_codex_fail_closed_and_terminal_run_not_reexecuted(hub, tmp_path, monkeypatch):
    # F4: configured Codex agent + enqueue failure must not fall through
    # to the API-model adapter path.
    from app import api_adapter

    monkeypatch.setattr(
        codex_runner, "is_configured_agent", lambda tenant, agent: True
    )

    def boom(*args, **kwargs):
        raise RuntimeError("enqueue exploded")

    monkeypatch.setattr(codex_runner, "maybe_enqueue", boom)
    monkeypatch.setattr(api_adapter, "_auto_wake_enabled", lambda: True)

    def forbidden(*args, **kwargs):
        raise AssertionError("API adapter path must not be reached")

    monkeypatch.setattr(api_adapter.storage, "get_agent_adapter", forbidden)
    assert api_adapter.maybe_auto_invoke(
        "tenant-a", "codex", reason="task_assigned", prompt="Do it",
        task_id="task-x", sender_agent_id="console",
    ) is True

    # F5: retrying a terminal run returns it without calling the backend.
    monkeypatch.setenv("AI_FLEET_CODEX_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "codex")
    monkeypatch.setenv("AI_FLEET_CODEX_WORKSPACE", str(tmp_path))
    task = _codex_task(hub)
    payload = _insert_run(task["task_id"], "run-terminal")
    adapter_store.update_codex_run(
        "tenant-a", "run-terminal",
        {"status": "failed", "error": "earlier failure",
         "updated_at": "2026-12-16T00:00:00+00:00"},
    )
    backend = FakeCodexBackend()
    again = codex_runner.execute_run(payload, backend=backend)
    assert again["status"] == "failed"
    assert backend.calls == []


def test_agent_key_get_events_scoped_and_scope_challenge(hub):
    # F1 also binds plain agent keys, not only OAuth tokens.
    created = hub.post(
        "/tasks", headers=ADMIN,
        json={"agent_id": "worker-a", "title": "Worker only",
              "body": "agent-key-probe-body"},
    )
    assert created.status_code == 200, created.text
    r = hub.post(
        "/mcp", headers={"X-API-Key": "chatgpt-key"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "get_events",
                         "arguments": {"after_seq": 0, "limit": 200}}},
    )
    assert r.status_code == 200, r.text
    assert "agent-key-probe-body" not in r.text

    # N3: insufficient scope challenge carries exactly one error param.
    _, tokens = _tokens(hub, scope="octopus:read")
    denied = _call(hub, "send_task", {}, tokens["access_token"])
    assert denied.status_code == 403, denied.text
    challenge = denied.headers["www-authenticate"]
    assert challenge.count("error=") == 1, challenge
    assert 'error="insufficient_scope"' in challenge


def test_oauth_grant_order_and_authorize_scope_ceiling(hub):
    # F3: DCR grant order is not significant; refresh still enforced by set.
    r = hub.post(
        "/oauth/register",
        json={"client_name": "Codex", "redirect_uris": [REDIRECT],
              "grant_types": ["refresh_token", "authorization_code"],
              "response_types": ["code"],
              "token_endpoint_auth_method": "none"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["grant_types"] == ["authorization_code", "refresh_token"]
    assert r.json()["scope"] == "octopus:read"
    client_id = r.json()["client_id"]
    # Default-registered read scope cannot authorize write.
    page = hub.get(
        "/oauth/authorize",
        params={"response_type": "code", "client_id": client_id,
                "redirect_uri": REDIRECT, "scope": "octopus:write",
                "code_challenge": CHALLENGE,
                "code_challenge_method": "S256", "resource": RESOURCE},
        follow_redirects=False,
    )
    assert page.status_code == 302, page.text
    assert "error=invalid_scope" in page.headers["location"]


def test_chatgpt_member_activation_via_owner_connect_code(hub):
    # N4: owner-prefilled connect code + owner redeem activates the
    # ChatGPT-product member; OAuth then binds to it. No SQL shortcut.
    code_r = hub.post(
        "/connect-codes", headers=ADMIN,
        json={"agent_id": "chatgpt-live", "name": "ChatGPT",
              "vendor": "ChatGPT"},
    )
    assert code_r.status_code == 200, code_r.text
    redeem = hub.post(
        "/connect/redeem",
        json={"code": code_r.json()["code"], "display_name": "ChatGPT",
              "product": "ChatGPT"},
    )
    assert redeem.status_code == 200, redeem.text
    assert redeem.json()["status"] == "Active"
    assert redeem.json()["product"] == "ChatGPT"
    _, tokens = _tokens(hub, scope="octopus:read", agent_id="chatgpt-live")
    profile = _call(hub, "get_profile", {}, tokens["access_token"])
    assert profile.status_code == 200, profile.text
    assert "chatgpt-live" in profile.text


def test_codex_running_and_error_retry_never_reexecute(hub, tmp_path, monkeypatch):
    # F5: running claim and non-CodexRunnerError failure both stop retries.
    monkeypatch.setenv("AI_FLEET_CODEX_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CODEX_AGENT_IDS", "codex")
    monkeypatch.setenv("AI_FLEET_CODEX_WORKSPACE", str(tmp_path))
    task = _codex_task(hub)

    payload = _insert_run(task["task_id"], "run-running")
    adapter_store.update_codex_run(
        "tenant-a", "run-running",
        {"status": "running", "updated_at": "2026-12-16T00:00:00+00:00"},
    )
    backend = FakeCodexBackend()
    assert codex_runner.execute_run(payload, backend=backend)["status"] == "running"
    assert backend.calls == []

    class ExplodingBackend:
        def __init__(self):
            self.calls = 0

        def run_turn(self, **kwargs):
            self.calls += 1
            raise ValueError("backend exploded")

    payload2 = _insert_run(task["task_id"], "run-explodes")
    exploding = ExplodingBackend()
    first = codex_runner.execute_run(payload2, backend=exploding)
    assert first["status"] == "failed"
    second = codex_runner.execute_run(payload2, backend=exploding)
    assert second["status"] == "failed"
    assert exploding.calls == 1


def test_codex_stream_status_object_and_content_text(tmp_path, monkeypatch):
    # F2: tagged-object turn status and content-list text are collected
    # from the single stream; a failed turn raises.
    import types

    def make_fake(events):
        class Handle:
            def stream(self):
                yield from events

            def run(self):
                raise RuntimeError("Turn subscription closed")

        class Thread:
            id = "thread-x"

            def turn(self, message, **kwargs):
                return Handle()

        class Codex:
            def __init__(self, config=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def thread_start(self, **kwargs):
                return Thread()

        fake = types.ModuleType("openai_codex")
        fake.Codex = Codex
        fake.CodexConfig = lambda cwd=None: object()
        fake.ExternalMessage = lambda **kw: types.SimpleNamespace(**kw)
        fake.Sandbox = types.SimpleNamespace(read_only="read_only")
        fake.ApprovalMode = types.SimpleNamespace(deny_all="deny_all")
        return fake

    cfg = codex_runner.CodexRunnerConfig(workspace_path=str(tmp_path))
    monkeypatch.setitem(sys.modules, "openai_codex", make_fake([
        {"method": "item/completed", "params": {"item": {
            "type": "agentMessage", "phase": "final_answer",
            "content": [{"type": "output_text", "text": "Content answer."}],
        }}},
        {"method": "turn/completed",
         "params": {"turn": {"status": {"type": "completed"}, "error": None}}},
    ]))
    result = codex_runner.OfficialCodexBackend().run_turn(
        prompt="x", thread_id=None, config=cfg, on_event=lambda e: None)
    assert result["final_response"] == "Content answer."
    assert result["status"] == "completed"

    monkeypatch.setitem(sys.modules, "openai_codex", make_fake([
        {"method": "turn/completed",
         "params": {"turn": {"status": {"type": "failed"}, "error": None}}},
    ]))
    with pytest.raises(codex_runner.CodexRunnerError):
        codex_runner.OfficialCodexBackend().run_turn(
            prompt="x", thread_id=None, config=cfg, on_event=lambda e: None)
