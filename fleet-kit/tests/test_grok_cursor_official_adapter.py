"""Grok/Grok Bot/Cursor official adaptation: templates, runners, ledger.

Fake transports only. These tests do not prove a real Grok, Grok Bot, or
Cursor account login/run; that remains UNKNOWN until the owner verifies
it on real accounts.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, storage, vendor_runners
from app.identity.keyhash import hash_key_map
from app.storage import vendor_adapter as vendor_store

REPO = Path(__file__).resolve().parents[2]
HUB = "https://hub.example"
TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {
    "grok-key": {"agent_id": "grok", "tenant_id": "tenant-a"},
    "cursor-key": {"agent_id": "cursor", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "vendor_adapter.db"
    monkeypatch.setenv("AI_FLEET_HUB_PUBLIC_URL", HUB)
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS))
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS))
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    for name in list(os.environ):
        if name.startswith(("AI_FLEET_GROK", "AI_FLEET_CURSOR")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name, product in (
            ("console", "Owner", ""),
            ("grok", "Grok", "Grok"),
            ("cursor", "Cursor", "Cursor"),
        ):
            if aid == "console":
                # Reserved system sender: seeded directly, never
                # minted via POST /agents (F1r).
                from app.messaging import now_iso

                storage.insert_agent(aid, "tenant-a", name,
                                     f"http://{aid}", [], "Pending",
                                     now_iso())
            else:
                r = client.post(
                    "/agents", headers=ADMIN,
                    json={"agent_id": aid, "name": name,
                          "endpoint": f"http://{aid}"},
                )
                assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"vendor-{aid}")
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE agents SET product = ? "
                    "WHERE tenant_id = ? AND agent_id = ?",
                    (product, "tenant-a", aid),
                )
                conn.commit()
        yield client


def _task(hub, agent_id, title="Do the work"):
    r = hub.post(
        "/tasks", headers=ADMIN,
        json={
            "agent_id": agent_id,
            "title": title,
            "body": "Make the smallest correct change and test it.",
            "acceptance_criteria": "Tests pass",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _insert_run(vendor, agent_id, task_id, run_id):
    now = "2026-12-16T00:00:00+00:00"
    vendor_store.insert_vendor_run({
        "run_id": run_id,
        "vendor": vendor,
        "tenant_id": "tenant-a",
        "agent_id": agent_id,
        "task_id": task_id,
        "external_id": None,
        "reason": "task_assigned",
        "status": "queued",
        "created_at": now,
        "updated_at": now,
    })
    return {
        "run_id": run_id,
        "vendor": vendor,
        "tenant_id": "tenant-a",
        "agent_id": agent_id,
        "task_id": task_id,
        "reason": "task_assigned",
        "prompt": "Make the smallest correct change and test it.",
        "sender_agent_id": None,
        "context": "",
    }


def _enable_grok(monkeypatch):
    monkeypatch.setenv("AI_FLEET_GROK_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_GROK_AGENT_IDS", "grok")
    monkeypatch.setenv("AI_FLEET_GROK_MODEL", "grok-test-model")
    monkeypatch.setenv("XAI_API_KEY", "xai-test-key")
    monkeypatch.setenv("AI_FLEET_GROK_MCP_BEARER", "grok-key")


def _enable_cursor(monkeypatch):
    monkeypatch.setenv("AI_FLEET_CURSOR_RUNNER_ENABLED", "1")
    monkeypatch.setenv("AI_FLEET_CURSOR_AGENT_IDS", "cursor")
    monkeypatch.setenv("CURSOR_API_KEY", "cursor-test-key")
    monkeypatch.setenv(
        "AI_FLEET_CURSOR_REPO_URL", "https://github.com/example/repo"
    )


def test_templates_and_docs_name_official_paths():
    templates = REPO / "fleet-kit" / "templates"
    remote = json.loads((templates / "cursor-mcp-remote.json").read_text())
    assert remote["mcpServers"]["octopus"]["url"].endswith("/mcp")
    local = json.loads((templates / "cursor-mcp-local.json").read_text())
    assert local["mcpServers"]["octopus"]["command"] == "python3"
    grok = json.loads((templates / "grok-connector.json").read_text())
    assert grok["server_url"].endswith("/mcp")
    assert "not an import file" in grok["_comment"]
    bot = json.loads((templates / "grok-bot-connector.json").read_text())
    assert bot["type"] == "Remote HTTPS"
    assert bot["oauth_client_secret"] == ""

    doc = (REPO / "docs" / "grok-cursor-connect.md").read_text()
    for marker in (
        "grok.com/connectors", "docs.grok.com/grok-bot/mcp",
        ".cursor/mcp.json", "Cloud Agents API v1",
        "remote MCP", "UNKNOWN", "不是官方适配",
    ):
        assert marker in doc, marker
    catalog = (
        REPO / "flutter-app" / "lib" / "core" / "connectable_agents.dart"
    ).read_text()
    assert catalog.count("不是普通轮询成员") >= 5


def test_grok_config_fail_closed_and_write_opt_in(hub, monkeypatch):
    _enable_grok(monkeypatch)
    cfg = vendor_runners.load_grok_config()
    assert cfg.mcp_url == f"{HUB}/mcp"
    assert cfg.allowed_tools == vendor_runners.READ_TOOLS
    assert "send_task" not in cfg.allowed_tools

    monkeypatch.setenv("AI_FLEET_GROK_ALLOWED_TOOLS", "get_task,reply")
    with pytest.raises(vendor_runners.VendorRunnerError,
                       match="no approval"):
        vendor_runners.load_grok_config()
    monkeypatch.setenv("AI_FLEET_GROK_ALLOW_WRITE", "1")
    assert vendor_runners.load_grok_config().allowed_tools == (
        "get_task", "reply",
    )

    monkeypatch.setenv("AI_FLEET_GROK_ALLOWED_TOOLS", "send_task")
    with pytest.raises(vendor_runners.VendorRunnerError,
                       match="never exposes"):
        vendor_runners.load_grok_config()

    monkeypatch.delenv("XAI_API_KEY")
    with pytest.raises(vendor_runners.VendorRunnerError,
                       match="XAI_API_KEY"):
        vendor_runners.load_grok_config()


def test_grok_runner_remote_mcp_payload_and_writeback(hub, monkeypatch):
    _enable_grok(monkeypatch)
    task = _task(hub, "grok")
    calls = []

    def fake_http(method, url, headers, payload, timeout):
        calls.append((method, url, headers, payload))
        return {
            "id": "resp-1",
            "status": "completed",
            "output": [
                {"type": "mcp_call", "name": "get_task",
                 "authorization": "Bearer should-not-persist"},
                {"type": "message", "content": [
                    {"type": "output_text",
                     "text": "Grok finished with evidence."},
                ]},
            ],
        }

    backend = vendor_runners.GrokBackend(http_json=fake_http)
    run = vendor_runners.execute_run(
        _insert_run("grok", "grok", task["task_id"], "grok-run-1"),
        backend=backend,
    )
    assert run["status"] == "completed"
    assert run["external_id"] == "resp-1"
    method, url, headers, payload = calls[0]
    assert (method, url) == ("POST", "https://api.x.ai/v1/responses")
    assert headers["Authorization"] == "Bearer xai-test-key"
    tool = payload["tools"][0]
    assert tool["type"] == "mcp"
    assert tool["server_url"] == f"{HUB}/mcp"
    assert tool["server_label"] == "octopus"
    assert tool["allowed_tools"] == list(vendor_runners.READ_TOOLS)
    assert tool["authorization"] == "Bearer grok-key"
    assert "require_approval" not in tool

    events = vendor_store.list_vendor_events("tenant-a", "grok-run-1")
    assert [e["event_type"] for e in events] == ["mcp_call"]
    assert events[0]["payload"]["authorization"] == "[redacted]"
    assert storage.get_task(task["task_id"])["status"] == "completed"
    messages = hub.get(f"/tasks/{task['task_id']}/messages", headers=ADMIN)
    assert "Grok finished with evidence." in messages.text

    # Terminal retry must not dispatch (or spend) twice.
    again = vendor_runners.execute_run(
        {
            "run_id": "grok-run-1", "vendor": "grok",
            "tenant_id": "tenant-a", "agent_id": "grok",
            "task_id": task["task_id"], "reason": "task_assigned",
            "prompt": "again", "sender_agent_id": None, "context": "",
        },
        backend=backend,
    )
    assert again["status"] == "completed"
    assert len(calls) == 1


def test_cursor_runner_create_stream_followup_and_pr_writeback(
    hub, monkeypatch
):
    _enable_cursor(monkeypatch)
    monkeypatch.setenv("AI_FLEET_CURSOR_MCP_BEARER", "cursor-key")
    monkeypatch.setenv("AI_FLEET_CURSOR_AUTO_CREATE_PR", "1")
    task = _task(hub, "cursor")
    calls = []

    def fake_http(method, url, headers, payload, timeout):
        calls.append((method, url, headers, payload))
        if url.endswith("/v1/agents"):
            return {
                "agent": {"id": "bc-agent-1", "status": "ACTIVE"},
                "run": {"id": "run-1", "status": "CREATING"},
            }
        if url.endswith("/v1/agents/bc-agent-1/runs"):
            return {"run": {"id": "run-2", "status": "CREATING"}}
        raise AssertionError(url)

    def fake_stream(url, headers, timeout):
        assert headers["Accept"] == "text/event-stream"
        yield "event: status"
        yield 'data: {"runId": "run-1", "status": "RUNNING"}'
        yield ""
        yield "event: tool_call"
        yield ('data: {"callId": "c1", "name": "mcp", '
               '"status": "completed", "args": {"api_key": "nope"}}')
        yield ""
        yield "event: result"
        yield ('data: {"runId": "run-1", "status": "FINISHED", '
               '"text": "Cursor finished.", "git": {"branches": '
               '[{"repoUrl": "github.com/example/repo", '
               '"branch": "cursor/fix", '
               '"prUrl": "https://github.com/example/repo/pull/7"}]}}')
        yield ""
        yield "event: done"
        yield "data: {}"
        yield ""

    backend = vendor_runners.CursorBackend(
        http_json=fake_http, http_stream_lines=fake_stream
    )
    run = vendor_runners.execute_run(
        _insert_run("cursor", "cursor", task["task_id"], "cursor-run-1"),
        backend=backend,
    )
    assert run["status"] == "completed"
    assert run["external_id"] == "bc-agent-1"
    assert "PR: https://github.com/example/repo/pull/7" in \
        run["final_response"]
    create = calls[0][3]
    assert create["repos"] == [{"url": "https://github.com/example/repo"}]
    assert create["autoCreatePR"] is True
    assert create["mcpServers"] == [{
        "name": "octopus", "type": "http", "url": f"{HUB}/mcp",
        "headers": {"Authorization": "Bearer cursor-key"},
    }]
    events = vendor_store.list_vendor_events("tenant-a", "cursor-run-1")
    assert [e["event_type"] for e in events] == [
        "cursor/run_created", "cursor/status", "cursor/tool_call",
        "cursor/result",
    ]
    assert events[2]["payload"]["args"]["api_key"] == "[redacted]"
    messages = hub.get(f"/tasks/{task['task_id']}/messages", headers=ADMIN)
    assert "Cursor finished." in messages.text

    # Follow-up on the same task reuses the durable cloud agent.
    with storage.connect() as conn:
        conn.execute(
            "UPDATE tasks SET status = 'submitted' WHERE task_id = ?",
            (task["task_id"],),
        )
        conn.commit()
    second = vendor_runners.execute_run(
        _insert_run("cursor", "cursor", task["task_id"], "cursor-run-2"),
        backend=backend,
    )
    assert second["status"] == "completed"
    assert calls[-1][1].endswith("/v1/agents/bc-agent-1/runs")


def test_cursor_stream_expired_falls_back_to_get_run(hub, monkeypatch):
    _enable_cursor(monkeypatch)
    task = _task(hub, "cursor")

    def fake_http(method, url, headers, payload, timeout):
        if method == "POST":
            return {
                "agent": {"id": "bc-agent-2"},
                "run": {"id": "run-9", "status": "CREATING"},
            }
        return {
            "id": "run-9", "status": "FINISHED",
            "result": "Recovered terminal result.", "git": {"branches": []},
        }

    def expired_stream(url, headers, timeout):
        raise vendor_runners.VendorRunnerError(
            "GET /v1/agents/bc-agent-2/runs/run-9/stream failed: "
            "HTTP 410 stream_expired"
        )
        yield  # pragma: no cover

    backend = vendor_runners.CursorBackend(
        http_json=fake_http, http_stream_lines=expired_stream
    )
    run = vendor_runners.execute_run(
        _insert_run("cursor", "cursor", task["task_id"], "cursor-run-9"),
        backend=backend,
    )
    assert run["status"] == "completed"
    assert run["final_response"] == "Recovered terminal result."


def test_vendor_enqueue_dedup_and_adapter_precedence(hub, monkeypatch):
    _enable_cursor(monkeypatch)
    task = _task(hub, "cursor")
    from app import job_runner
    from app.storage import job_queue

    enqueued = []

    def fake_enqueue(kind, payload, dedup_key=None):
        enqueued.append((kind, payload, dedup_key))
        return None if len(enqueued) > 1 else "job-1"

    monkeypatch.setattr(job_runner, "enabled", lambda: True)
    monkeypatch.setattr(job_runner, "start", lambda: True)
    monkeypatch.setattr(job_queue, "enqueue", fake_enqueue)

    assert vendor_runners.maybe_enqueue(
        "cursor", "tenant-a", "cursor", reason="task_assigned",
        prompt="Do it", task_id=task["task_id"],
    ) is True
    assert vendor_runners.maybe_enqueue(
        "cursor", "tenant-a", "cursor", reason="task_assigned",
        prompt="Do it", task_id=task["task_id"],
    ) is False
    assert enqueued[0][0] == "cursor_runner"
    assert enqueued[0][1]["vendor"] == "cursor"

    # A configured Cursor agent is handled by the official runner entry
    # point, never by the generic chat-completions adapter.
    assert api_adapter.maybe_auto_invoke(
        "tenant-a", "cursor", reason="task_assigned", prompt="Do it",
        task_id=task["task_id"],
    ) is True

    # Not enabled / wrong product: no enqueue.
    assert vendor_runners.is_configured_agent(
        "grok", "tenant-a", "cursor"
    ) is False
    assert vendor_runners.maybe_enqueue(
        "grok", "tenant-a", "grok", reason="task_assigned",
        prompt="Do it", task_id=task["task_id"],
    ) is False


def test_vendor_runner_failure_is_visible_not_faked(hub, monkeypatch):
    _enable_grok(monkeypatch)
    task = _task(hub, "grok")

    class FailingBackend:
        def run_turn(self, **kwargs):
            raise vendor_runners.VendorRunnerError("xAI HTTP 401")

    run = vendor_runners.execute_run(
        _insert_run("grok", "grok", task["task_id"], "grok-run-fail"),
        backend=FailingBackend(),
    )
    assert run["status"] == "failed"
    assert "xAI HTTP 401" in run["error"]
    messages = hub.get(f"/tasks/{task['task_id']}/messages", headers=ADMIN)
    assert "no vendor result was produced" in messages.text


def _cursor_backend_with_followup_error(error_message, calls):
    def fake_http(method, url, headers, payload, timeout):
        calls.append((method, url))
        if url.endswith("/runs") and "/v1/agents/bc-old" in url:
            raise vendor_runners.VendorRunnerError(error_message)
        if url.endswith("/v1/agents"):
            return {
                "agent": {"id": "bc-new"},
                "run": {"id": "run-new", "status": "CREATING"},
            }
        raise AssertionError(url)

    def fake_stream(url, headers, timeout):
        yield "event: result"
        yield ('data: {"status": "FINISHED", '
               '"text": "Done on fresh agent.", "git": {"branches": []}}')
        yield ""

    return vendor_runners.CursorBackend(
        http_json=fake_http, http_stream_lines=fake_stream
    )


def _seed_cursor_thread(task_id, external_id="bc-old"):
    now = "2026-12-16T00:00:00+00:00"
    vendor_store.upsert_vendor_thread({
        "vendor": "cursor",
        "tenant_id": "tenant-a",
        "agent_id": "cursor",
        "task_id": task_id,
        "external_id": external_id,
        "status": "active",
        "last_error": None,
        "created_at": now,
        "updated_at": now,
    })


def test_cursor_followup_busy_409_does_not_fork_new_agent(hub, monkeypatch):
    _enable_cursor(monkeypatch)
    task = _task(hub, "cursor")
    _seed_cursor_thread(task["task_id"])
    calls = []
    backend = _cursor_backend_with_followup_error(
        "POST /v1/agents/bc-old/runs failed: HTTP 409 "
        '{"error": {"code": "agent_busy", "message": '
        '"Only one run can be active per agent"}}',
        calls,
    )
    run = vendor_runners.execute_run(
        _insert_run("cursor", "cursor", task["task_id"], "cursor-run-busy"),
        backend=backend,
    )
    assert run["status"] == "failed"
    assert "agent_busy" in run["error"]
    # No fork: POST /v1/agents was never called.
    assert [c for c in calls if c[1].endswith("/v1/agents")] == []


def _run_stale_followup(hub, monkeypatch, label, message):
    _enable_cursor(monkeypatch)
    task = _task(hub, "cursor", title=f"Stale {label}")
    _seed_cursor_thread(task["task_id"])
    calls = []
    backend = _cursor_backend_with_followup_error(message, calls)
    run = vendor_runners.execute_run(
        _insert_run(
            "cursor", "cursor", task["task_id"], f"cursor-run-{label}"
        ),
        backend=backend,
    )
    assert run["status"] == "completed", run
    assert run["external_id"] == "bc-new"
    assert [c for c in calls if c[1].endswith("/v1/agents")]


def test_cursor_followup_archived_409_creates_fresh_agent(hub, monkeypatch):
    _run_stale_followup(
        hub, monkeypatch, "archived",
        "POST /v1/agents/bc-old/runs failed: HTTP 409 "
        '{"error": {"code": "agent_archived"}}',
    )


def test_cursor_followup_not_found_404_creates_fresh_agent(hub, monkeypatch):
    _run_stale_followup(
        hub, monkeypatch, "notfound",
        "POST /v1/agents/bc-old/runs failed: HTTP 404 "
        '{"error": {"code": "agent_not_found"}}',
    )


def test_redact_scrubs_embedded_bearer_in_string_values():
    redacted = vendor_runners._redact({
        "note": "Authorization: Bearer abc.def-123 sent",
        "plain": "api_key=xyz-secret-value",
    })
    assert "abc.def-123" not in redacted["note"]
    assert "xyz-secret-value" not in redacted["plain"]
