"""#fnhoki (parent #wjhy08): Nexus proof registration endpoint.

A connected agent registers its proof record with its agent key
(restricted fields only, never a key/response body); GET /nexus/status
and the audit page Nexus section read the registration; same hash is
idempotent; the local proof-file path stays compatible.

Interface-level only: the accepted proof (sha256 09145316..., 356
bytes) is registered here against a throwaway DB, not the real Hub.

Run: python -m pytest tests/test_fnhoki_nexus_proof_register.py -q
"""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = {"X-API-Key": "key-a"}
PROOF_HASH = "09145316" + "a" * 56
RECORD = {
    "recorded_at": "2026-12-15T05:42:59+00:00",
    "endpoint_host": "api.fireworks.ai",
    "status_code": 200,
    "latency_ms": 812,
    "response_sha256": hashlib.sha256(b"response").hexdigest(),
    "served_model": "nexus-auto",
    "proof_sha256": PROOF_HASH,
    "proof_size_bytes": 356,
}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fnhoki.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    monkeypatch.setattr(config, "NEXUS_ENABLED", False)
    monkeypatch.setattr(config, "NEXUS_BASE_URL", "")
    monkeypatch.setattr(config, "NEXUS_API_KEY", "")
    monkeypatch.setattr(config, "NEXUS_PROOF_PATH", "")
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _connect_wuse(client):
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "wuse", "name": "wuse", "vendor": "Muse",
    }).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    return {"X-API-Key": resp.json()["agent_key"]}


def test_register_status_audit_idempotent(client):
    wuse = _connect_wuse(client)
    before = client.get("/nexus/status", headers=TENANT).json()
    assert before["proof_recorded"] is False

    r = client.post("/nexus/proof", headers=wuse, json=RECORD)
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    assert r.json()["proof_hash"] == PROOF_HASH
    assert r.json()["proof_source_agent"] == "wuse"

    status = client.get("/nexus/status", headers=TENANT).json()
    assert status["proof_recorded"] is True
    assert status["proof_hash"] == PROOF_HASH
    assert status["proof_hash"].startswith("09145316")
    assert status["proof_source"] == "registered"
    assert status["proof_source_agent"] == "wuse"
    assert status["proof_registered_at"]
    # Host/model stored but not returned by status.
    assert "api.fireworks.ai" not in json.dumps(status)

    # Same hash again: idempotent, no second audit entry.
    again = client.post("/nexus/proof", headers=wuse, json=RECORD)
    assert again.status_code == 200, again.text
    assert again.json()["stored"] is False
    audit = client.get("/audit", headers=TENANT).json()
    entries = [e for e in audit if e["action"] == "nexus.proof.registered"]
    assert len(entries) == 1
    assert entries[0]["detail"]["proof_hash"] == PROOF_HASH
    assert entries[0]["detail"]["proof_size_bytes"] == 356
    assert entries[0]["detail"]["source_agent_id"] == "wuse"


def test_audit_page_nexus_reads_registration(client):
    wuse = _connect_wuse(client)
    client.post("/nexus/proof", headers=wuse, json=RECORD)
    task = client.post("/tasks", headers=TENANT, json={
        "agent_id": "wuse", "title": "audit nexus"}).json()
    page = client.get(f"/tasks/{task['task_id']}/audit-page",
                      headers=TENANT)
    assert page.status_code == 200, page.text
    nexus = page.json()["nexus"]
    assert nexus["proof_recorded"] is True
    assert nexus["proof_hash"] == PROOF_HASH
    assert nexus["proof_source_agent"] == "wuse"
    assert "nexus_not_configured" not in page.json()["gaps"]
    assert "wuse" in page.json()["export_text"]


def test_rejects_secret_body_and_bad_shapes(client):
    wuse = _connect_wuse(client)
    for extra in ({"api_key": "sk-nope"}, {"response_body": "pong"},
                  {"authorization": "Bearer x"}, {"body": {}}):
        r = client.post("/nexus/proof", headers=wuse,
                        json={**RECORD, **extra})
        assert r.status_code == 400, (extra, r.text)
        assert "sk-nope" not in r.text and "pong" not in r.text
    for bad in ({**RECORD, "proof_sha256": "xyz"},
                {**RECORD, "endpoint_host": "https://api.fireworks.ai/x"},
                {**RECORD, "status_code": 999},
                {**RECORD, "latency_ms": -1},
                {**RECORD, "recorded_at": "not-a-time"}):
        r = client.post("/nexus/proof", headers=wuse, json=bad)
        assert r.status_code == 400, r.text
    # Tenant key cannot register as an agent.
    r = client.post("/nexus/proof", headers=TENANT, json=RECORD)
    assert r.status_code in (401, 403), r.text
    assert client.get("/nexus/status",
                      headers=TENANT).json()["proof_recorded"] is False


def test_local_file_path_still_compatible(client, monkeypatch, tmp_path):
    import app.config as config
    from app import nexus_proof

    proof_path = tmp_path / "nexus-proof.json"
    record = {"recorded_at": "2026-12-15T05:42:59+00:00",
              "endpoint_host": "nexus.example", "status_code": 200}
    nexus_proof.write_proof(record, path=str(proof_path))
    monkeypatch.setattr(config, "NEXUS_PROOF_PATH", str(proof_path))
    status = client.get("/nexus/status", headers=TENANT).json()
    assert status["proof_recorded"] is True
    assert status["proof_source"] == "file"
    assert status["proof_hash"] == hashlib.sha256(
        proof_path.read_bytes()).hexdigest()
