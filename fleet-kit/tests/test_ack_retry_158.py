"""#158 delivery ACK + retry.

Pushing is not proof of arrival: GET /events/pending re-delivers every
un-ACKed event (recording attempts + a backoff hint) until
POST /events/ack confirms it. ACK is per-principal, monotonic and
idempotent; ACKing past the newest issued seq is refused.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = "demo-tenant"
TENANT_KEY = "tenant-key-plaintext"
WORKER_KEY = "worker-key-plaintext"
OTHER_KEY = "other-key-plaintext"
OPERATOR_KEY = "operator-key-plaintext"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({TENANT_KEY: TENANT})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({
            WORKER_KEY: {"agent_id": "worker", "tenant_id": TENANT},
            OTHER_KEY: {"agent_id": "other", "tenant_id": TENANT},
        })),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    # Agent credentials are live only while the agent is Active.
    with db.connect() as conn:
        for agent_id in ("worker", "other"):
            conn.execute(
                "INSERT INTO agents (agent_id, tenant_id, name, endpoint, "
                "status, created_at) VALUES (?, ?, ?, ?, 'Active', ?)",
                (agent_id, TENANT, agent_id, "http://x.invalid", db.now_iso()),
            )
        conn.commit()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _seed_task(task_id="task-1", agent_id="worker"):
    now = db.now_iso()
    db.insert_task(task_id, TENANT, agent_id, "t", "submitted", now, now)


def _pending(client, key=WORKER_KEY):
    r = client.get("/events/pending", headers={"X-API-Key": key})
    assert r.status_code == 200, r.text
    return r.json()


def _ack(client, seq, key=WORKER_KEY):
    return client.post(
        "/events/ack", json={"up_to_seq": seq}, headers={"X-API-Key": key}
    )


def test_pending_redelivers_until_acked(client):
    _seed_task()
    first = _pending(client)
    assert first["acked_seq"] == 0
    assert len(first["pending"]) == 1
    ev = first["pending"][0]
    assert ev["attempts"] == 1
    assert ev["retry_after_seconds"] == 5

    # Not ACKed -> the same event is handed out again, attempts grow,
    # backoff hint doubles. This is the retry path for a lost push.
    second = _pending(client)
    assert [e["seq"] for e in second["pending"]] == [ev["seq"]]
    assert second["pending"][0]["attempts"] == 2
    assert second["pending"][0]["retry_after_seconds"] == 10

    r = _ack(client, ev["seq"])
    assert r.status_code == 200, r.text
    assert r.json() == {"acked_seq": ev["seq"], "pending_count": 0}
    assert _pending(client)["pending"] == []


def test_ack_is_monotonic_and_idempotent(client):
    _seed_task()
    seq = _pending(client)["pending"][0]["seq"]
    assert _ack(client, seq).json()["acked_seq"] == seq
    # Retried / stale ACKs never rewind the cursor.
    assert _ack(client, seq).json()["acked_seq"] == seq
    assert _ack(client, 0).json()["acked_seq"] == seq
    assert _pending(client)["pending"] == []


def test_ack_beyond_latest_is_refused(client):
    _seed_task()
    r = _ack(client, 9999)
    assert r.status_code == 400
    # The refused ACK must not swallow the real pending event.
    assert len(_pending(client)["pending"]) == 1


def test_agent_scope_and_principal_isolation(client):
    _seed_task("task-1", agent_id="worker")
    _seed_task("task-2", agent_id="other")

    worker = _pending(client, WORKER_KEY)
    other = _pending(client, OTHER_KEY)
    assert len(worker["pending"]) == 1
    assert len(other["pending"]) == 1
    assert worker["pending"][0]["seq"] != other["pending"][0]["seq"]

    # Worker ACKing everything it saw does not confirm other's delivery.
    _ack(client, worker["pending"][0]["seq"], WORKER_KEY)
    assert _pending(client, WORKER_KEY)["pending"] == []
    assert len(_pending(client, OTHER_KEY)["pending"]) == 1

    # Tenant principal is independent and sees the whole stream.
    tenant = _pending(client, TENANT_KEY)
    assert tenant["acked_seq"] == 0
    assert len(tenant["pending"]) == 2


def test_new_event_after_ack_becomes_pending(client):
    _seed_task("task-1")
    seq = _pending(client)["pending"][0]["seq"]
    _ack(client, seq)
    _seed_task("task-2")
    pending = _pending(client)
    assert pending["acked_seq"] == seq
    assert len(pending["pending"]) == 1
    assert pending["pending"][0]["seq"] > seq
    assert pending["pending"][0]["attempts"] == 1
