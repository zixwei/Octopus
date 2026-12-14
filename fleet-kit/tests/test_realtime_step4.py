"""Realtime step 4 (0.1.68): API adapter + identity feeding + web batch.

- identity (memory summary / capabilities / permissions / task
  context / response tier) lives in the Hub, owner-editable, agent
  reads only its own;
- near_realtime: Hub calls the OpenAI-compatible API with the
  identity packet fed in; key from vault grant or named env var,
  never echoed; unconfigured fails plainly, no impersonation;
  usage recorded as hub_measured real numbers, result back in the
  task ledger; budget cap / quota stops before spending;
- daily (web): batched digest summary, due flag, claim once,
  result posted back per run;
- realtime: invoke refused (push wakes it), tier shown on /agents
  and settable via PATCH profile without wiping identity fields.

Run:  python -m pytest tests/test_realtime_step4.py -q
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
    "key-api1": {"agent_id": "api1", "tenant_id": "tenant-a"},
    "key-web1": {"agent_id": "web1", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
API1 = {"X-API-Key": "key-api1"}
WEB1 = {"X-API-Key": "key-web1"}
FAKE_KEY = "sk-test-fake-value-123"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "step4.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("OCTOPUS_AGENT_KEY_TEST_PROVIDER", raising=False)
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("api1", "web1"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"step4-{agent_id}")
    return c


def put_api_adapter(client, **over):
    body = {
        "response_tier": "near_realtime",
        "provider": "fake-vendor",
        "model": "fake-model-1",
        "base_url": "https://api.example.test/v1",
        "key_source": "env",
        "env_var": "OCTOPUS_AGENT_KEY_TEST_PROVIDER",
        "capabilities": ["code", "review"],
        "permissions": ["只读仓库"],
        "instructions": "你是审查员",
        "memory_summary": "记得上次的结论",
        "task_context": "本批实时通讯",
        "price_in_cents_per_1k": 100,
        "price_out_cents_per_1k": 200,
    }
    body.update(over)
    r = client.put("/agents/api1/adapter", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def fake_transport(calls, usage=None):
    def _call(base_url, model, secret, system_prompt, prompt,
              max_tokens=None):
        calls.append({"base_url": base_url, "model": model,
                      "secret": secret, "system": system_prompt,
                      "prompt": prompt, "max_tokens": max_tokens})
        return {"choices": [{"message": {"content": "做完了: 结果在此"}}],
                "usage": usage or {"prompt_tokens": 1000,
                                   "completion_tokens": 500}}
    return _call


def test_identity_stored_queryable_and_tier_on_agents(client):
    adapter = put_api_adapter(client)
    assert adapter["configured"] is True
    assert adapter["response_tier_label"] == "准实时"
    assert FAKE_KEY not in json.dumps(adapter)

    r = client.get("/agents/api1/hub-identity", headers=ADMIN)
    assert r.status_code == 200, r.text
    packet = r.json()["identity_packet"]
    for text in ("记忆摘要", "记得上次的结论", "code", "只读仓库",
                 "本批实时通讯", "你是审查员"):
        assert text in packet["system_prompt"], text

    # Agent reads its own identity, not another member's.
    assert client.get("/agents/api1/hub-identity",
                      headers=API1).status_code == 200
    assert client.get("/agents/web1/hub-identity",
                      headers=API1).status_code == 403
    # Agents never write identity/capabilities (not self-reported).
    r = client.put("/agents/api1/adapter",
                   json={"response_tier": "daily"}, headers=API1)
    assert r.status_code in (401, 403), r.text
    # Cross-tenant: invisible.
    assert client.get("/agents/api1/hub-identity",
                      headers=ADMIN_B).status_code == 404

    agents = {a["agent_id"]: a
              for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["api1"]["response_tier"] == "near_realtime"
    assert agents["api1"]["response_tier_label"] == "准实时"
    assert agents["web1"]["response_tier"] == "realtime"
    assert agents["web1"]["response_tier_label"] == "实时"

    table = client.get("/capabilities", headers=ADMIN).json()["agents"]
    row = next(a for a in table if a["agent_id"] == "api1")
    assert row["capabilities"] == ["code", "review"]
    assert row["response_tier_label"] == "准实时"


def test_near_realtime_invoke_feeds_identity_costs_and_ledger(
        client, monkeypatch):
    put_api_adapter(client)
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_TEST_PROVIDER", FAKE_KEY)
    calls = []
    monkeypatch.setattr(api_adapter, "transport", fake_transport(calls))

    task = client.post("/tasks", json={"agent_id": "api1",
                                       "title": "审一遍",
                                       "body": "看 diff"},
                       headers=ADMIN).json()
    r = client.post("/agents/api1/invoke",
                    json={"prompt": "开始审查",
                          "task_id": task["task_id"],
                          "context": "只看后端"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "completed"
    assert run["result"] == "做完了: 结果在此"
    # 1000 in x 100c/1k + 500 out x 200c/1k = 200c, Hub-measured.
    assert run["cost_cents"] == 200
    assert FAKE_KEY not in r.text

    assert len(calls) == 1
    assert calls[0]["secret"] == FAKE_KEY
    assert calls[0]["model"] == "fake-model-1"
    for text in ("记得上次的结论", "只看后端", "审一遍"):
        assert text in calls[0]["system"], text

    costs = client.get("/costs?agent_id=api1&tier=hub_measured",
                       headers=ADMIN).json()["entries"]
    assert len(costs) == 1
    assert costs[0]["verified"] is True
    assert costs[0]["amount_cents"] == 200
    assert costs[0]["tokens_in"] == 1000
    assert costs[0]["tokens_out"] == 500
    assert costs[0]["task_id"] == task["task_id"]

    ledger = client.get(f"/tasks/{task['task_id']}/ledger",
                        headers=ADMIN).json()["ledger"]
    types = [e["event_type"] for e in ledger]
    assert "adapter_started" in types
    done = next(e for e in ledger
                if e["event_type"] == "adapter_completed")
    assert done["detail"]["run_id"] == run["run_id"]
    assert done["detail"]["cost_cents"] == 200


def test_unconfigured_key_fails_plainly_no_impersonation(
        client, monkeypatch):
    put_api_adapter(client)  # env var named but not set
    calls = []
    monkeypatch.setattr(api_adapter, "transport", fake_transport(calls))
    r = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                    headers=ADMIN)
    run = r.json()
    assert run["status"] == "failed"
    assert "未配置密钥" in run["error"]
    assert "不冒充" in run["error"]
    assert calls == []  # provider never called

    # Missing model/base_url: configured=false, invoke says what is missing.
    adapter = put_api_adapter(client, model="", base_url="")
    assert adapter["configured"] is False
    assert set(adapter["missing_config"]) == {"模型", "接口地址"}
    run = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                      headers=ADMIN).json()
    assert run["status"] == "failed" and "未配置" in run["error"]


def test_vault_key_source(client, monkeypatch):
    r = client.post("/secrets", json={
        "name": "provider-key", "value": FAKE_KEY,
        "agent_ids": ["api1"]}, headers=ADMIN)
    assert r.status_code in (200, 201), r.text
    put_api_adapter(client, key_source="vault",
                    secret_name="provider-key", env_var="")
    calls = []
    monkeypatch.setattr(api_adapter, "transport", fake_transport(calls))
    run = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                      headers=ADMIN).json()
    assert run["status"] == "completed", run
    assert calls[0]["secret"] == FAKE_KEY
    assert FAKE_KEY not in json.dumps(run)


def test_budget_cap_and_quota_stop_before_spending(client, monkeypatch):
    put_api_adapter(client, budget_cap_cents=150)
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_TEST_PROVIDER", FAKE_KEY)
    calls = []
    monkeypatch.setattr(api_adapter, "transport", fake_transport(calls))
    run1 = client.post("/agents/api1/invoke", json={"prompt": "一"},
                       headers=ADMIN).json()
    assert run1["status"] == "completed" and run1["cost_cents"] == 200
    run2 = client.post("/agents/api1/invoke", json={"prompt": "二"},
                       headers=ADMIN).json()
    assert run2["status"] == "failed"
    assert "预算封顶" in run2["error"]
    assert len(calls) == 1  # second call never spent

    # Step-3 quota profile also stops it.
    put_api_adapter(client, budget_cap_cents=None)
    r = client.put("/costs/agents/api1/profile",
                   json={"quota_cents": 200}, headers=ADMIN)
    assert r.status_code == 200, r.text
    run3 = client.post("/agents/api1/invoke", json={"prompt": "三"},
                       headers=ADMIN).json()
    assert run3["status"] == "failed" and "额度已用完" in run3["error"]
    assert len(calls) == 1


def test_daily_batch_digest_claim_once_and_result(client):
    r = client.put("/agents/web1/adapter", json={
        "response_tier": "daily", "daily_batch_time": "00:00",
        "memory_summary": "网页版的记忆", "capabilities": ["写作"]},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["response_tier_label"] == "日询"

    task = client.post("/tasks", json={"agent_id": "web1",
                                       "title": "写稿"},
                       headers=ADMIN).json()
    for prompt in ("第一条: 写提纲", "第二条: 写正文"):
        run = client.post("/agents/web1/invoke",
                          json={"prompt": prompt,
                                "task_id": task["task_id"]},
                          headers=ADMIN).json()
        assert run["status"] == "batched"
        assert "不是实时" in run["note"]

    digest = client.get("/agents/web1/digest", headers=WEB1).json()
    assert digest["due"] is True  # 00:00 UTC has always arrived
    assert len(digest["batched"]) == 2
    assert "2 条待处理" in digest["summary"]
    assert "第一条" in digest["summary"]
    assert "网页版的记忆" in digest["identity_packet"]["system_prompt"]

    claimed = client.post("/agents/web1/digest/collect",
                          headers=WEB1).json()
    assert claimed["claimed"] == 2
    assert all(c["status"] == "delivered" for c in claimed["collected"])
    again = client.post("/agents/web1/digest/collect",
                        headers=WEB1).json()
    assert again["claimed"] == 0  # claimed once, never twice

    run_id = claimed["collected"][0]["run_id"]
    done = client.post(f"/adapter/runs/{run_id}/result",
                       json={"result": "提纲好了"}, headers=WEB1).json()
    assert done["status"] == "completed"
    assert done["result"] == "提纲好了"
    r = client.post(f"/adapter/runs/{run_id}/result",
                    json={"result": "重复"}, headers=WEB1)
    assert r.status_code == 409

    ledger = client.get(f"/tasks/{task['task_id']}/ledger",
                        headers=ADMIN).json()["ledger"]
    types = [e["event_type"] for e in ledger]
    assert types.count("adapter_batched") == 2
    assert "adapter_delivered" in types
    assert "adapter_completed" in types


def test_realtime_refused_and_tier_switch_keeps_identity(client):
    # No adapter row = realtime; invoke refused, never faked.
    r = client.post("/agents/web1/invoke", json={"prompt": "干活"},
                    headers=ADMIN)
    assert r.status_code == 409 and "还没配" in r.json()["detail"]

    put_api_adapter(client)
    # Agents-page tier switch via PATCH keeps the identity fields.
    r = client.patch("/agents/api1", json={
        "name": "API1", "role": "", "response_tier": "daily"},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["response_tier"] == "daily"
    adapter = client.get("/agents/api1/adapter",
                         headers=ADMIN).json()["adapter"]
    assert adapter["memory_summary"] == "记得上次的结论"
    assert adapter["model"] == "fake-model-1"

    r = client.patch("/agents/api1", json={
        "name": "API1", "role": "", "response_tier": "realtime"},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    r = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                    headers=ADMIN)
    assert r.status_code == 409 and "实时档" in r.json()["detail"]

    r = client.patch("/agents/api1", json={
        "name": "API1", "role": "", "response_tier": "bogus"},
        headers=ADMIN)
    assert r.status_code == 400


def _memory(mid, layer, owner, status, content):
    storage.insert_memory({
        "memory_id": mid, "tenant_id": "tenant-a", "layer": layer,
        "owner_agent_id": owner, "category": "fact", "title": mid,
        "content": content, "source": "test", "author_kind": "agent",
        "author_agent_id": owner, "important": 0, "status": status,
        "task_id": None, "verified_at": "2026-12-14T00:00:00+00:00",
        "valid_until": None, "confirmed_by": None, "confirmed_at": None,
        "version": 1, "created_at": "2026-12-14T00:00:00+00:00",
        "updated_at": "2026-12-14T00:00:00+00:00"})


def test_identity_memory_isolation(client):
    put_api_adapter(client)
    _memory("m-shared", "shared", "web1", "active", "共享事实")
    _memory("m-pending", "shared", "web1", "pending", "未确认共享")
    _memory("m-own", "private", "api1", "active", "自己的私人层")
    _memory("m-other", "private", "web1", "active", "别人的私人层")
    packet = client.get("/agents/api1/hub-identity",
                        headers=ADMIN).json()["identity_packet"]
    prompt = packet["system_prompt"]
    assert "共享事实" in prompt and "自己的私人层" in prompt
    assert "未确认共享" not in prompt and "别人的私人层" not in prompt


def test_agent_key_cannot_invoke(client, monkeypatch):
    put_api_adapter(client)
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_TEST_PROVIDER", FAKE_KEY)
    calls = []
    monkeypatch.setattr(api_adapter, "transport", fake_transport(calls))
    r = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                    headers=API1)
    assert r.status_code in (401, 403), r.text
    assert calls == []


def test_tier_patch_without_adapter_row(client):
    # Default member, no adapter row: PATCH tier + name lands whole.
    r = client.patch("/agents/web1", json={
        "name": "WEB1改", "response_tier": "daily"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["response_tier"] == "daily"
    assert r.json()["name"] == "WEB1改"
    # Bad tier: nothing lands, name unchanged.
    r = client.patch("/agents/web1", json={
        "name": "不该落盘", "response_tier": "bogus"}, headers=ADMIN)
    assert r.status_code == 400
    agents = {a["agent_id"]: a
              for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["web1"]["name"] == "WEB1改"


def test_concurrent_budget_cap_serialized(client, monkeypatch):
    import threading
    import time

    # Cap 150, one call costs 200: parallel invokes must not all
    # pass the check before any records spend.
    put_api_adapter(client, budget_cap_cents=150)
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_TEST_PROVIDER", FAKE_KEY)
    calls = []

    def slow(base_url, model, secret, system_prompt, prompt,
             max_tokens=None):
        calls.append(prompt)
        time.sleep(0.2)
        return {"choices": [{"message": {"content": "done"}}],
                "usage": {"prompt_tokens": 1000,
                          "completion_tokens": 500}}

    monkeypatch.setattr(api_adapter, "transport", slow)
    results = []

    def run():
        r = client.post("/agents/api1/invoke", json={"prompt": "干活"},
                        headers=ADMIN)
        results.append(r.json()["status"])

    threads = [threading.Thread(target=run) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("completed") == 1, results
    assert len(calls) == 1


def test_env_whitelist_and_ssrf_and_capability_sole_source(client):
    # Arbitrary env var names are refused at config time.
    body = {"response_tier": "near_realtime", "model": "m",
            "base_url": "https://api.example.test/v1",
            "key_source": "env", "env_var": "AI_FLEET_VAULT_MASTER_KEY"}
    r = client.put("/agents/api1/adapter", json=body, headers=ADMIN)
    assert r.status_code == 400
    # Private literal base_url refused.
    body["env_var"] = "OCTOPUS_AGENT_KEY_X"
    body["base_url"] = "https://169.254.169.254/latest"
    r = client.put("/agents/api1/adapter", json=body, headers=ADMIN)
    assert r.status_code == 400
    # Capabilities: adapter PUT writes through to the sole source,
    # empty list clears everywhere.
    put_api_adapter(client, capabilities=["code"])
    table = client.get("/capabilities", headers=ADMIN).json()["agents"]
    row = next(a for a in table if a["agent_id"] == "api1")
    assert row["capabilities"] == ["code"]
    put_api_adapter(client, capabilities=[])
    table = client.get("/capabilities", headers=ADMIN).json()["agents"]
    row = next(a for a in table if a["agent_id"] == "api1")
    assert row["capabilities"] == []
    packet = client.get("/agents/api1/hub-identity",
                        headers=ADMIN).json()["identity_packet"]
    assert packet["capabilities"] == []


def test_tier_switch_preserves_capability_metadata(client):
    put_api_adapter(client, capabilities=["code", "review"])
    storage.replace_capabilities(
        "tenant-a", "api1",
        [("code", "primary", "主力"), ("review", "secondary", ""),
         ("deploy", "excluded", "不派")],
        "2026-12-14T00:00:00+00:00")
    r = client.patch("/agents/api1", json={"response_tier": "daily"},
                     headers=ADMIN)
    assert r.status_code == 200, r.text
    rows = {r["capability"]: (r["level"], r["note"])
            for r in storage.capability_rows("tenant-a", "api1")}
    assert rows == {"code": ("primary", "主力"),
                    "review": ("secondary", ""),
                    "deploy": ("excluded", "不派")}


def test_dialog_payload_preserves_capability_metadata(client):
    # Edit-dialog shape: name change + visible capability names +
    # response_tier in one PATCH must not wipe level/note/excluded.
    put_api_adapter(client, capabilities=["code", "review"])
    storage.replace_capabilities(
        "tenant-a", "api1",
        [("code", "primary", "主力"), ("review", "secondary", "复核"),
         ("deploy", "excluded", "不派")],
        "2026-12-14T00:00:00+00:00")
    r = client.patch("/agents/api1", json={
        "name": "API1改名", "role": "",
        "capabilities": ["code", "review", "docs"],
        "response_tier": "daily"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    rows = {r["capability"]: (r["level"], r["note"])
            for r in storage.capability_rows("tenant-a", "api1")}
    assert rows == {"code": ("primary", "主力"),
                    "review": ("secondary", "复核"),
                    "docs": ("secondary", ""),
                    "deploy": ("excluded", "不派")}
