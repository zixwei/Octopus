"""T14 artifact chunked upload with integrity verification (acceptance tests).

Covers the 7 fixture cases of t14_artifact.json (1 positive + 6 negative)
plus the doc-only gap: complete without a final chunk never reaches
COMPLETED. Tests compute REAL sha256 hex of the chunk bytes, never the
fixture placeholder strings.

Run:  python -m pytest tests/test_t14_artifact.py -q
"""
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key, hash_key_map

OPERATOR_KEY = "op-key-t14-0123456789abcdef"
TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t14.db"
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


def _make_task(c):
    r = c.post("/tasks", json={"agent_id": "worker-a", "title": "t"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _create_artifact(c, task_id, total_size=2560, content_type="text/plain"):
    r = c.post(f"/tasks/{task_id}/artifacts",
               json={"content_type": content_type, "total_size": total_size},
               headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


def _chunk(c, task_id, artifact_id, data, index, last=False,
           sha256=None, size=None, content_type="text/plain", headers=ADMIN):
    if sha256 is None:
        sha256 = hashlib.sha256(data).hexdigest()
    if size is None:
        size = len(data)
    return c.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/chunks",
        json={"index": index, "sha256": sha256, "size": size,
              "lastChunk": last, "content_type": content_type,
              "data": base64.b64encode(data).decode()},
        headers=headers)


def _complete(c, task_id, artifact_id, headers=ADMIN):
    return c.post(f"/tasks/{task_id}/artifacts/{artifact_id}/complete",
                  headers=headers)


def _status(artifact_id):
    return storage.get_artifact(artifact_id)["status"]


def test_p1_valid_multi_chunk_completes(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id)
    assert art["status"] == "UPLOADING"
    assert _chunk(client, task_id, art["artifact_id"], b"a" * 1024, 0).status_code == 200
    assert _chunk(client, task_id, art["artifact_id"], b"b" * 1024, 1).status_code == 200
    assert _chunk(client, task_id, art["artifact_id"], b"c" * 512, 2, last=True).status_code == 200
    r = _complete(client, task_id, art["artifact_id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    assert r.json()["received_size"] == 2560
    # Task success is independent of artifact success: the task is untouched.
    assert client.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] == "submitted"


def test_p2_empty_file_upload_completes(client):
    # An empty file is one zero-byte chunk: index 0, size 0, lastChunk=true,
    # data = base64(b"") = "". It must not be rejected with 422.
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=0, content_type="text/plain")
    assert art["status"] == "UPLOADING"
    r = _chunk(client, task_id, art["artifact_id"], b"", 0, last=True)
    assert r.status_code == 200, r.text
    r = _complete(client, task_id, art["artifact_id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    r = client.get(f"/tasks/{task_id}/artifacts/{art['artifact_id']}", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["data"] == ""
    assert r.json()["sha256"] == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")


def test_n1_tampered_chunk_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=4)
    # Hash is of the original bytes, but tampered bytes are sent.
    r = _chunk(client, task_id, art["artifact_id"], b"XXXX", 0,
               sha256=hashlib.sha256(b"good").hexdigest())
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "VALIDATION_FAILED"


def test_n2_tampered_hash_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=4)
    r = _chunk(client, task_id, art["artifact_id"], b"good", 0,
               sha256=hashlib.sha256(b"other").hexdigest())
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "VALIDATION_FAILED"


def test_n3_tampered_size_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=9999)
    r = _chunk(client, task_id, art["artifact_id"], b"good", 0, size=9999)
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "VALIDATION_FAILED"


def test_n4_tampered_content_type_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=4, content_type="text/plain")
    r = _chunk(client, task_id, art["artifact_id"], b"good", 0,
               content_type="application/octet-stream")
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "VALIDATION_FAILED"


def test_n5_wrong_task_or_artifact_id_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=4)
    # Wrong task id -> 404.
    r = _chunk(client, "task-does-not-exist", art["artifact_id"], b"good", 0)
    assert r.status_code == 404, r.text
    # Wrong artifact id -> 404.
    r = _chunk(client, task_id, "artifact-does-not-exist", b"good", 0)
    assert r.status_code == 404, r.text
    # The real artifact was never completed.
    assert _status(art["artifact_id"]) == "UPLOADING"
    assert _complete(client, task_id, art["artifact_id"]).status_code == 400


def test_n6_early_last_chunk_rejected(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=8)
    assert _chunk(client, task_id, art["artifact_id"], b"good", 0, last=True).status_code == 200
    r = _chunk(client, task_id, art["artifact_id"], b"more", 1, last=True)
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "VALIDATION_FAILED"


def test_missing_last_chunk_never_completes(client):
    # Doc-only gap: the final chunk never arrives -> never COMPLETED.
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=1024)
    assert _chunk(client, task_id, art["artifact_id"], b"a" * 1024, 0).status_code == 200
    r = _complete(client, task_id, art["artifact_id"])
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "UPLOADING"


def test_out_of_sequence_chunk_transfer_failed(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=2048)
    r = _chunk(client, task_id, art["artifact_id"], b"b" * 1024, 1)
    assert r.status_code == 400, r.text
    assert _status(art["artifact_id"]) == "TRANSFER_FAILED"


def test_artifact_routes_tenant_scope(client):
    task_id = _make_task(client)
    art = _create_artifact(client, task_id, total_size=4)
    # Cross-tenant -> 404, never 403.
    assert client.post(f"/tasks/{task_id}/artifacts",
                       json={"content_type": "text/plain", "total_size": 4},
                       headers=ADMIN_B).status_code == 404
    assert _chunk(client, task_id, art["artifact_id"], b"good", 0,
                  headers=ADMIN_B).status_code == 404
    # No key -> 401.
    assert client.post(f"/tasks/{task_id}/artifacts",
                       json={"content_type": "text/plain", "total_size": 4}).status_code == 401
