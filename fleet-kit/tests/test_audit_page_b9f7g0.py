"""Result + audit page (#b9f7g0 attempt 4): GET /fleet/tasks/{id}/audit-page
and GET /tasks/{id}/audit-page aggregate result events, delivery
outcomes, the audit hash-chain status and the three-tier cost
summary for one task.

Covers the three chain states (intact / broken / no data) at the
pure-function layer, route visibility parity with the timeline
(tenant sees own, participant agent sees, non-participant and
other-tenant get 404), the tenant/agent chain-scope split (tenant:
whole-chain verdict reduced to ok/broken_at_seq; agent: per-task
entry recomputation, no full scan), self-reported costs staying
verified=false, and gaps reported instead of backfilled data.
"""
import json
import os
import sqlite3
import sys
from urllib.parse import quote

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import audit_page
from app.identity.keyhash import hash_key, hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
    "key-outsider": {"agent_id": "outsider", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
OUTSIDER = {"X-API-Key": "key-outsider"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "audit-page.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-ap"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("coder", "reviewer", "outsider"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"ap-sub-{agent_id}")
    return c


def _delivered_task(client, task_id="T-AP"):
    r = client.post("/fleet/tasks",
                    json={"task_id": task_id, "title": "job",
                          "reviewer": "reviewer", "assignee": "coder"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    claim = client.post(f"/fleet/tasks/{task_id}/claim", json={},
                        headers=CODER)
    assert claim.status_code == 200, claim.text
    attempt = claim.json()["attempt_id"]
    att = f"/fleet/attempts/{quote(attempt, safe='')}/deliver"
    r = client.post(att, json={"output_ref": "out-1", "cost_cents": 120,
                               "model": "demo-model"}, headers=CODER)
    assert r.status_code == 200, r.text
    return attempt


# -- pure-function layer: the three chain states ---------------------

def test_build_audit_page_intact_chain():
    page = audit_page.build_audit_page(
        task_id="T-1",
        ledger=[{"seq": 1, "event_type": "delivered", "actor": "coder",
                 "created_at": "2026-12-14T00:00:00Z",
                 "detail": {"output_ref": "o1", "api_key": "nope"}}],
        deliveries=[{"delivery_id": "d1", "status": "acked",
                     "acked_at": "2026-12-14T00:01:00Z"}],
        audit_entries=[{"seq": 7, "action": "task.status", "target": "T-1",
                        "created_at": "2026-12-14T00:02:00Z",
                        "entry_hash": "abc", "detail": {}}],
        cost_entries=[{"entry_id": "c1", "agent_id": "coder",
                       "tier": "self_reported", "amount_cents": 120,
                       "model": "m", "created_at": "2026-12-14T00:03:00Z",
                       "note": "must not leak"}],
        chain_result={"ok": True}, chain_scope="tenant_chain",
        nexus={"enabled": True, "configured": True,
               "proof_recorded": True})
    assert page["chain"]["ok"] is True
    assert page["chain"]["broken_at_seq"] is None
    assert page["chain"]["task_entry_count"] == 1
    assert page["chain"]["latest_hash"] == "abc"
    assert page["gaps"] == []
    assert page["results"][0]["label"] == "交付"
    assert "api_key" not in page["results"][0]["detail"]
    assert page["deliveries"]["acked"] == 1
    tiers = {t["tier"]: t for t in page["costs"]["tiers"]}
    assert tiers["self_reported"]["total_cents"] == 120
    assert tiers["self_reported"]["verified"] is False
    assert tiers["hub_measured"]["verified"] is True
    assert "note" not in page["costs"]["entries"][0]


def test_build_audit_page_broken_chain_reports_seq_only():
    page = audit_page.build_audit_page(
        task_id="T-1",
        audit_entries=[{"seq": 3, "action": "x", "target": "T-1",
                        "created_at": "2026-12-14T00:00:00Z",
                        "entry_hash": "h", "detail": {}}],
        chain_result={"ok": False, "broken_at_seq": 3,
                      "checked": 999, "head_hash": "platform-secret"},
        chain_scope="tenant_chain")
    assert page["chain"]["ok"] is False
    assert page["chain"]["broken_at_seq"] == 3
    # Platform totals never ride along on the tenant shape.
    assert "checked" not in page["chain"]
    assert "head_hash" not in page["chain"]


def test_build_audit_page_no_data_reports_gaps():
    page = audit_page.build_audit_page(
        task_id="T-empty", chain_result={"ok": True},
        chain_scope="tenant_chain")
    assert page["chain"]["task_entry_count"] == 0
    assert page["chain"]["latest_hash"] is None
    assert page["results"] == []
    assert page["costs"]["total_cents"] == 0
    assert page["gaps"] == ["no_audit_entries", "no_deliveries",
                            "no_cost_entries", "no_results",
                            "nexus_not_configured"]


def test_build_audit_page_no_verdict_is_null_not_guessed():
    page = audit_page.build_audit_page(task_id="T-1")
    assert page["chain"]["ok"] is None
    assert page["chain"]["broken_at_seq"] is None


# -- route layer ------------------------------------------------------

def test_fleet_audit_page_tenant_view(client):
    _delivered_task(client)
    r = client.get("/fleet/tasks/T-AP/audit-page", headers=ADMIN)
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["task_id"] == "T-AP"
    assert page["chain"]["scope"] == "tenant_chain"
    assert page["chain"]["ok"] is True
    assert page["chain"]["task_entry_count"] > 0
    assert page["chain"]["latest_hash"]
    assert [x["event_type"] for x in page["results"]] == ["delivered"]
    assert page["deliveries"]["total"] >= 1
    assert page["deliveries"]["acked"] >= 1
    tiers = {t["tier"]: t for t in page["costs"]["tiers"]}
    assert tiers["self_reported"]["total_cents"] == 120
    assert tiers["self_reported"]["verified"] is False
    assert "no_audit_entries" not in page["gaps"]


def test_fleet_audit_page_agent_gets_task_entry_scope(client):
    _delivered_task(client)
    r = client.get("/fleet/tasks/T-AP/audit-page", headers=CODER)
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["chain"]["scope"] == "task_entries"
    assert page["chain"]["ok"] is True


def test_fleet_audit_page_visibility_404s(client):
    _delivered_task(client)
    # Non-participant agent and the other tenant both get 404,
    # same as the timeline.
    assert client.get("/fleet/tasks/T-AP/audit-page",
                      headers=OUTSIDER).status_code == 404
    assert client.get("/fleet/tasks/T-AP/audit-page",
                      headers=ADMIN_B).status_code == 404
    assert client.get("/fleet/tasks/T-NOPE/audit-page",
                      headers=ADMIN).status_code == 404


def test_fleet_audit_page_tampered_entry_breaks_both_scopes(client,
                                                           fresh_db):
    _delivered_task(client)
    page = client.get("/fleet/tasks/T-AP/audit-page",
                      headers=ADMIN).json()
    seq = page["audit_entries"][-1]["seq"]
    conn = sqlite3.connect(str(fresh_db))
    conn.execute("UPDATE audit_log SET detail = ? WHERE seq = ?",
                 (json.dumps({"tampered": True}), seq))
    conn.commit()
    conn.close()
    tenant = client.get("/fleet/tasks/T-AP/audit-page",
                        headers=ADMIN).json()
    assert tenant["chain"]["ok"] is False
    assert tenant["chain"]["broken_at_seq"] == seq
    agent = client.get("/fleet/tasks/T-AP/audit-page",
                       headers=CODER).json()
    assert agent["chain"]["ok"] is False
    # B1-R5: global seq is tenant-only (seq gaps count hidden audit
    # entries); the agent verdict stays boolean + hash_ok flags.
    assert "broken_at_seq" not in agent["chain"]
    assert "latest_seq" not in agent["chain"]
    assert "latest_hash" not in agent["chain"]
    assert agent["chain"]["entries_hash_ok"] is False
    assert all("seq" not in e for e in agent["audit_entries"])


def test_hub_audit_page_route(client):
    r = client.post("/tasks", json={"title": "hub job",
                                    "agent_id": "coder"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    page = client.get(f"/tasks/{task_id}/audit-page", headers=ADMIN)
    assert page.status_code == 200, page.text
    assert page.json()["task_id"] == task_id
    assert page.json()["chain"]["ok"] is True
    assert client.get(f"/tasks/{task_id}/audit-page",
                      headers=ADMIN_B).status_code == 404


def test_nexus_disabled_by_default_and_call_refuses(monkeypatch):
    import app.config as config
    from app import nexus_proof
    monkeypatch.setattr(config, "NEXUS_ENABLED", False)
    monkeypatch.setattr(config, "NEXUS_BASE_URL", "")
    monkeypatch.setattr(config, "NEXUS_API_KEY", "")
    monkeypatch.setattr(config, "NEXUS_PROOF_PATH", "")
    status = nexus_proof.nexus_status()
    assert status == {"enabled": False, "configured": False,
                      "proof_recorded": False, "proof_at": None,
                      "proof_hash": None, "proof_source": None,
                      "proof_source_agent": None,
                      "proof_registered_at": None}
    plan = nexus_proof.proof_plan()
    assert plan["enabled"] is False
    assert plan["steps"] and plan["evidence"]
    with pytest.raises(nexus_proof.NexusNotConfigured):
        nexus_proof.run_minimal_call()


def test_nexus_configured_call_writes_proof_without_key(
        client, monkeypatch, tmp_path):
    import app.config as config
    from app import nexus_proof
    monkeypatch.setattr(config, "NEXUS_ENABLED", True)
    monkeypatch.setattr(config, "NEXUS_BASE_URL", "https://nexus.example")
    monkeypatch.setattr(config, "NEXUS_API_KEY", "test-key-must-not-leak")
    proof_path = tmp_path / "nexus-proof.json"
    monkeypatch.setattr(config, "NEXUS_PROOF_PATH", str(proof_path))

    class _Resp:
        def getcode(self):
            return 200

        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = {}

    def _fake_urlopen(request, timeout=None):
        seen["auth"] = request.headers.get("Authorization")
        return _Resp()

    monkeypatch.setattr(nexus_proof, "urlopen", _fake_urlopen)
    record = nexus_proof.run_minimal_call()
    assert record["ok"] is True and record["status_code"] == 200
    assert record["endpoint_host"] == "nexus.example"
    assert seen["auth"] == "Bearer test-key-must-not-leak"
    assert "test-key-must-not-leak" not in json.dumps(record)

    assert nexus_proof.write_proof(record) == str(proof_path)
    status = nexus_proof.nexus_status()
    assert status["configured"] is True
    assert status["proof_recorded"] is True
    assert status["proof_at"] == record["recorded_at"]
    assert status["proof_hash"]

    r = client.get("/nexus/status", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["proof_recorded"] is True
    assert "test-key-must-not-leak" not in r.text
    assert "nexus.example" not in r.text


def test_nexus_chat_completions_body_and_served_model(monkeypatch):
    import app.config as config
    from app import nexus_proof
    monkeypatch.setattr(config, "NEXUS_ENABLED", True)
    monkeypatch.setattr(config, "NEXUS_BASE_URL",
                        "https://api.fireworks.ai/inference/v1")
    monkeypatch.setattr(config, "NEXUS_API_KEY", "test-key-must-not-leak")
    monkeypatch.setattr(config, "NEXUS_CALL_PATH", "/chat/completions")
    monkeypatch.setattr(config, "NEXUS_CALL_METHOD", "POST")
    monkeypatch.setattr(config, "NEXUS_MODEL", "nexus-auto-test")

    class _Resp:
        def getcode(self):
            return 200

        def read(self):
            return (b'{"model": "served-model-x", "choices": '
                    b'[{"message": {"content": "pong"}}]}')

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = {}

    def _fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode("utf-8"))
        return _Resp()

    monkeypatch.setattr(nexus_proof, "urlopen", _fake_urlopen)
    record = nexus_proof.run_minimal_call()
    assert seen["url"].endswith("/inference/v1/chat/completions")
    assert seen["body"]["model"] == "nexus-auto-test"
    assert seen["body"]["messages"] == [
        {"role": "user", "content": "ping"}]
    assert seen["body"]["max_tokens"] == 8
    assert record["ok"] is True and record["status_code"] == 200
    assert record["requested_model"] == "nexus-auto-test"
    assert record["served_model"] == "served-model-x"
    assert "pong" not in json.dumps(record)
    assert "test-key-must-not-leak" not in json.dumps(record)


def test_audit_page_attempts_router_events_and_export(client):
    from app import storage as db
    _delivered_task(client)
    db.record_ledger(tenant_id="tenant-a", task_id="T-AP",
                     event_type="skill_selected", actor="router",
                     detail={"slug": "ui", "score": 0.9,
                             "reason": "best fit",
                             "api_token": "must-not-leak"})
    db.record_ledger(tenant_id="tenant-a", task_id="T-AP",
                     event_type="risk_blocked", actor="router",
                     detail={"slug": "evil", "risk": "high",
                             "reason": "shell exec"})
    r = client.get("/fleet/tasks/T-AP/audit-page", headers=ADMIN)
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["fleet_task_id"] == "T-AP"
    assert page["attempts"], page
    assert page["attempts"][0]["attempt_id"]
    router_types = [e["event_type"] for e in page["router_events"]]
    assert router_types == ["skill_selected", "risk_blocked"], router_types
    assert len(page["events"]) >= len(page["router_events"])
    assert "no_router_events" not in page["gaps"]
    assert page["chain"]["entries_hash_ok"] is True
    assert all(e["hash_ok"] for e in page["audit_entries"])
    terms = {d["terminal"] for d in page["deliveries"]["items"]}
    assert terms <= {"acked", "pending", "undelivered"}
    text = page["export_text"]
    assert "Octopus task audit summary" in text
    assert "Audit chain: OK" in text
    assert "ui" in text and "evil" in text
    assert page["nexus"]["configured"] is False
    assert "nexus_not_configured" in page["gaps"]
    assert "must-not-leak" not in json.dumps(page, ensure_ascii=False)


def test_delivery_terminal_states():
    assert audit_page.delivery_terminal({"status": "acked"}) == "acked"
    assert audit_page.delivery_terminal(
        {"status": "pending", "acked_at": "t"}) == "acked"
    assert audit_page.delivery_terminal(
        {"status": "undelivered"}) == "undelivered"
    assert audit_page.delivery_terminal({"status": "retrying"}) == "pending"
