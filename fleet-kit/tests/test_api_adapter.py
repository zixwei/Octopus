"""API adapter + identity feeding -- Hub-side acceptance
(docs/api-adapter.md).

- identity lives in the Hub: instructions / static capability table /
  permissions are tenant-maintained, an agent cannot edit its own row;
- api tier: Hub starts an instance and feeds the identity packet
  (shared + own private + task ephemeral memories; another agent's
  private memory and pending shared memory never enter);
- the provider key is a vault reference granted to that agent; no
  grant = honest failed run, never a fake success;
- web_daily: invocations batch for the daily digest, honestly not
  realtime; collect marks delivered, result posts back;
- process tier invoke is refused; cross-tenant ids are 404.

Run:  python -m pytest tests/test_api_adapter.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-gpt": {"agent_id": "gpt", "tenant_id": "tenant-a"},
    "key-web": {"agent_id": "web", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
GPT = {"X-API-Key": "key-gpt"}
WEB = {"X-API-Key": "key-web"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "api_adapter.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("gpt", "web"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"adapter-{agent_id}")
    return c


def _put_api_adapter(c, **over):
    body = {
        "tier": "api", "provider": "ExampleAI", "model": "example-1",
        "base_url": "https://api.example.com/v1",
        "secret_name": "example-api-key",
        "capabilities": ["长文", "调研"],
        "permissions": ["只读", "不花钱"],
        "instructions": "你是舰队顾问, 回答简短直接。",
    }
    body.update(over)
    return c.put("/agents/gpt/adapter", json=body, headers=ADMIN)


def test_capability_table_is_tenant_maintained(client):
    r = _put_api_adapter(client)
    assert r.status_code == 200, r.text
    assert r.json()["capabilities"] == ["长文", "调研"]
    # The agent cannot rewrite its own capability row.
    r = client.put("/agents/gpt/adapter",
                   json={"tier": "api", "capabilities": ["全能"]},
                   headers=GPT)
    assert r.status_code in (401, 403), r.text
    table = client.get("/capabilities", headers=ADMIN).json()["agents"]
    by_id = {row["agent_id"]: row for row in table}
    assert by_id["gpt"]["tier"] == "api"
    assert by_id["gpt"]["capabilities"] == ["长文", "调研"]
    # No adapter row: process tier, no declared capabilities, plainly.
    assert by_id["web"]["tier"] == "process"
    assert by_id["web"]["capabilities"] == []
    # Self reads own adapter; another agent's is 404; cross-tenant 404.
    assert client.get("/agents/gpt/adapter", headers=GPT).status_code == 200
    assert client.get("/agents/gpt/adapter", headers=WEB).status_code == 404
    assert client.get("/agents/gpt/adapter",
                      headers=ADMIN_B).status_code == 404


def test_api_tier_requires_model_url_and_secret_ref(client):
    r = _put_api_adapter(client, model="", secret_name="")
    assert r.status_code == 400, r.text
    r = _put_api_adapter(client, base_url="http://api.example.com/v1")
    assert r.status_code == 400, r.text  # https, localhost excepted


def test_invoke_feeds_identity_packet(client, monkeypatch):
    _put_api_adapter(client)
    # Memories: shared fact, gpt's private note, web's private note
    # (must not leak into gpt's packet), pending important shared.
    client.post("/memories", headers=ADMIN, json={
        "layer": "shared", "title": "项目事实", "content": "Octopus 是总机"})
    client.post("/memories", headers=GPT, json={
        "title": "我的笔记", "content": "gpt 私人记忆"})
    client.post("/memories", headers=WEB, json={
        "title": "别人笔记", "content": "web 私人记忆"})
    client.post("/memories", headers=GPT, json={
        "layer": "shared", "important": True,
        "title": "待确认", "content": "未确认内容"})
    # Vault: key granted to gpt only.
    r = client.post("/secrets", headers=ADMIN, json={
        "name": "example-api-key", "value": "test-key-value",
        "agent_ids": ["gpt"]})
    assert r.status_code == 200, r.text

    seen = {}

    def fake_transport(base_url, model, secret, system_prompt, prompt):
        seen.update(base_url=base_url, model=model, secret=secret,
                    system_prompt=system_prompt, prompt=prompt)
        return {"choices": [{"message": {"content": "顾问回复"}}],
                "usage": {"total_tokens": 42}}

    monkeypatch.setattr(api_adapter, "transport", fake_transport)
    r = client.post("/agents/gpt/invoke", headers=ADMIN,
                    json={"prompt": "给个建议"})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "completed"
    assert run["result"] == "顾问回复"
    assert run["usage"] == {"total_tokens": 42}
    assert seen["model"] == "example-1"
    assert seen["secret"] == "test-key-value"
    packet = seen["system_prompt"]
    assert "舰队顾问" in packet          # instructions
    assert "长文" in packet              # static capability table
    assert "只读" in packet              # permissions
    assert "Octopus 是总机" in packet    # shared memory
    assert "gpt 私人记忆" in packet      # own private memory
    assert "web 私人记忆" not in packet  # isolation
    assert "未确认内容" not in packet    # pending stays out
    assert "test-key-value" not in packet
    # Run record never carries the key.
    runs = client.get("/adapter-runs", headers=ADMIN).json()["runs"]
    assert "test-key-value" not in json.dumps(runs)


def test_invoke_without_vault_grant_fails_honestly(client, monkeypatch):
    _put_api_adapter(client)
    monkeypatch.setattr(
        api_adapter, "transport",
        lambda *a: pytest.fail("provider must not be called"))
    r = client.post("/agents/gpt/invoke", headers=ADMIN,
                    json={"prompt": "hi"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert "密钥库" in r.json()["error"]


def test_process_tier_invoke_refused(client):
    r = client.post("/agents/web/invoke", headers=ADMIN,
                    json={"prompt": "hi"})
    assert r.status_code == 409, r.text  # no adapter row yet
    client.put("/agents/web/adapter", headers=ADMIN,
               json={"tier": "process", "capabilities": ["执行"]})
    r = client.post("/agents/web/invoke", headers=ADMIN,
                    json={"prompt": "hi"})
    assert r.status_code == 409, r.text
    assert "推送唤醒" in r.json()["detail"]


def test_web_daily_batches_and_digest_roundtrip(client):
    r = client.put("/agents/web/adapter", headers=ADMIN, json={
        "tier": "web_daily", "provider": "WebChat",
        "capabilities": ["闲聊"], "daily_batch_time": "08:30",
        "instructions": "你是网页版顾问。"})
    assert r.status_code == 200, r.text
    for prompt in ("第一件事", "第二件事"):
        r = client.post("/agents/web/invoke", headers=ADMIN,
                        json={"prompt": prompt})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "batched"
        assert "不是实时" in r.json()["note"]
    digest = client.get("/agents/web/digest", headers=WEB).json()
    assert digest["daily_batch_time"] == "08:30"
    assert [b["prompt"] for b in digest["batched"]] == ["第一件事", "第二件事"]
    assert "网页版顾问" in digest["identity_packet"]["system_prompt"]
    collected = client.post(
        "/agents/web/digest/collect", headers=WEB).json()["collected"]
    assert len(collected) == 2
    assert all(c["status"] == "delivered" for c in collected)
    # Digest is empty after collect; results post back per run.
    assert client.get("/agents/web/digest",
                      headers=WEB).json()["batched"] == []
    run_id = collected[0]["run_id"]
    r = client.post(f"/adapter-runs/{run_id}/result", headers=WEB,
                    json={"result": "网页版回复"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"
    assert r.json()["result"] == "网页版回复"
    # Another agent cannot post results for web's runs.
    other = collected[1]["run_id"]
    r = client.post(f"/adapter-runs/{other}/result", headers=GPT,
                    json={"result": "冒充"})
    assert r.status_code == 404, r.text
