"""T10 budget limit / over-budget pause (acceptance tests).

Covers the 7 fixture cases of t10_budget.json (3 positive + 4 negative).
LIMIT is a fixture value only (100.00 USD); the production LIMIT is
owner-set via PUT /budgets/{tenant_id}/limit, never hardcoded.

Run:  python -m pytest tests/test_t10_budget.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import budgets as budget_service
from app import storage
from app.identity.keyhash import hash_key, hash_key_map

OPERATOR_KEY = "op-key-t10-0123456789abcdef"
TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
WORKER = {"X-API-Key": "key-worker"}
OP = {"X-API-Key": OPERATOR_KEY}

LIMIT = 10000  # fixture value only: 100.00 USD in cents


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t10.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    r = c.post("/agents", json={"agent_id": "worker-a", "name": "w", "endpoint": "http://w"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "worker-a")
    return c


def _set_limit(c, tenant_id="tenant-a", limit=LIMIT, headers=ADMIN):
    # Item 15: setting a limit now requires a granted approval. Request it
    # with the caller's headers, approve it with the owning tenant's key,
    # then present the approval id. (All call sites in this file use the
    # default ADMIN headers and expect 200; the direct PUT calls in the
    # access test below keep their own expectations: worker 403 via
    # require_budget_admin, operator 200, negative 422 via Pydantic.)
    r = c.post(
        "/approvals",
        json={"operation": "budget.limit.set", "target": tenant_id},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    approver = ADMIN if tenant_id == "tenant-a" else ADMIN_B
    r = c.post(f"/approvals/{approval_id}/approve", json={}, headers=approver)
    assert r.status_code == 200, r.text
    r = c.put(
        f"/budgets/{tenant_id}/limit",
        json={"limit_cents": limit, "approval_id": approval_id},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _summary(c, tenant_id="tenant-a", headers=ADMIN):
    r = c.get(f"/budgets/{tenant_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _events(c, tenant_id="tenant-a", headers=ADMIN):
    r = c.get(f"/budgets/{tenant_id}/events", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["events"]


def _create_task(c, task_class, headers=ADMIN, work_kind=None):
    body = {"agent_id": "worker-a", "title": "t", "task_class": task_class}
    if work_kind is not None:
        body["work_kind"] = work_kind
    return c.post("/tasks", json=body, headers=headers)


def test_p1_non_essential_below_limit_allowed(client):
    _set_limit(client)
    storage.record_metering("tenant-a", int(0.50 * LIMIT), task_id="seed-p1")
    r = _create_task(client, "NON_ESSENTIAL")
    assert r.status_code == 200, r.text
    assert r.json()["task_class"] == "NON_ESSENTIAL"


def test_p2_exactly_at_limit_allowed_then_later_paused(client):
    _set_limit(client)
    storage.record_metering("tenant-a", int(0.90 * LIMIT), task_id="seed-p2")
    r = _create_task(client, "NON_ESSENTIAL")
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    budget_service.record_cost("tenant-a", task_id, int(0.10 * LIMIT),
                               trace_id=r.json()["trace_id"])
    summary = _summary(client)
    assert summary["usage_cents"] == LIMIT and summary["remaining_cents"] == 0
    r2 = _create_task(client, "NON_ESSENTIAL")
    assert r2.status_code == 403 and r2.json()["detail"] == "budget_exceeded"


def test_p3_required_allowed(client):
    _set_limit(client)
    storage.record_metering("tenant-a", int(0.50 * LIMIT), task_id="seed-p3")
    r = _create_task(client, "REQUIRED")
    assert r.status_code == 200, r.text


def test_n1_non_essential_over_limit_refused_no_side_effects(client):
    _set_limit(client)
    storage.record_metering("tenant-a", LIMIT, task_id="seed-n1")
    before = _summary(client)
    tasks_before = client.get("/tasks", headers=ADMIN).json()
    r = _create_task(client, "NON_ESSENTIAL")
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "budget_exceeded"
    after = _summary(client)
    assert after["usage_cents"] == before["usage_cents"]  # no side effect: usage unchanged
    tasks_after = client.get("/tasks", headers=ADMIN).json()
    assert len(tasks_after) == len(tasks_before)  # no side effect: no task created
    # The refusal is recorded: a pause event carrying task_id, tenant_id,
    # trace_id; the trace id echoes in the 403 response header.
    trace_id = r.headers.get("X-Trace-Id")
    assert trace_id
    events = _events(client)
    pause = [e for e in events if e["event_type"] == "pause"]
    assert pause, "no pause event recorded"
    assert pause[-1]["tenant_id"] == "tenant-a"
    assert pause[-1]["task_id"]
    assert pause[-1]["trace_id"] == trace_id


def test_n2_in_flight_preserved(client):
    _set_limit(client)
    r = _create_task(client, "NON_ESSENTIAL")
    assert r.status_code == 200, r.text
    task_id, status_before = r.json()["task_id"], r.json()["status"]
    storage.record_metering("tenant-a", LIMIT, task_id="seed-n2")  # usage -> 1.00xLIMIT
    got = client.get(f"/tasks/{task_id}", headers=ADMIN)
    assert got.status_code == 200, got.text
    assert got.json()["status"] == status_before  # status unchanged


def test_n3_cancel_allowed_over_limit(client):
    _set_limit(client)
    r = _create_task(client, "NON_ESSENTIAL")
    task_id = r.json()["task_id"]
    storage.record_metering("tenant-a", LIMIT, task_id="seed-n3")
    r2 = client.post(f"/tasks/{task_id}/status", json={"status": "cancelled"}, headers=ADMIN)
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "cancelled"


def test_n4_required_audit_allowed_and_recorded_over_limit(client):
    _set_limit(client)
    storage.record_metering("tenant-a", LIMIT, task_id="seed-n4")
    r = _create_task(client, "REQUIRED", work_kind="audit")
    assert r.status_code == 200, r.text
    task_id, trace_id = r.json()["task_id"], r.json()["trace_id"]
    budget_service.record_cost("tenant-a", task_id, int(0.10 * LIMIT), trace_id=trace_id)
    events = _events(client)
    cost = [e for e in events if e["event_type"] == "cost" and e["task_id"] == task_id]
    assert cost, "no cost event recorded"
    assert cost[-1]["tenant_id"] == "tenant-a"
    assert cost[-1]["trace_id"] == trace_id


def test_budget_routes_auth_and_tenant_scope(client):
    _set_limit(client)
    # No key -> 401.
    assert client.get("/budgets/tenant-a").status_code == 401
    # Cross-tenant id -> 404, never 403.
    assert client.get("/budgets/tenant-b", headers=ADMIN).status_code == 404
    assert client.get("/budgets/tenant-a/events", headers=ADMIN_B).status_code == 404
    # Agent key cannot set the limit -> 403; operator can.
    assert client.put("/budgets/tenant-a/limit", json={"limit_cents": 1},
                      headers=WORKER).status_code == 403
    assert client.put("/budgets/tenant-a/limit", json={"limit_cents": LIMIT},
                      headers=OP).status_code == 200
    # Operator key does not pass tenant endpoints -> 401.
    assert client.get("/budgets/tenant-a", headers=OP).status_code == 401
    # Negative limit -> 422 (Pydantic Field(ge=0) validation, same as the
    # other body models in this codebase; the storage ValueError -> 400 path
    # is defense-in-depth for direct callers).
    assert client.put("/budgets/tenant-a/limit", json={"limit_cents": -1},
                      headers=ADMIN).status_code == 422
    # Unknown task class -> 400.
    r = client.post("/tasks", json={"agent_id": "worker-a", "title": "t",
                                    "task_class": "WHATEVER"}, headers=ADMIN)
    assert r.status_code == 400, r.text
