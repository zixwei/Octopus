"""T12: JWS webhook — POST /webhooks/platform.

Covers the 10 fixture cases of t12_jws_webhook.json (1 positive + 9
negative) plus an EdDSA positive case. All keys are generated in the
test (ES256 / Ed25519) and all signatures are real; no fixture
placeholder vectors are used.

The request body is the JWS compact string; the event id travels in the
X-Fleet-Event-Id header and is covered by the signature (the payload
carries the same event_id, and the endpoint checks they match).

Run:  python -m pytest tests/test_t12_jws_webhook.py -q
"""
import hashlib
import hmac
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import admit_agent
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fastapi.testclient import TestClient

from app import jws as jws_lib
from app import storage
from app.identity.keyhash import hash_key, hash_key_map

OPERATOR_KEY = "op-key-t12-0123456789abcdef"
TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t12.db"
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


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _now():
    return datetime.now(timezone.utc)


def _make_task(c):
    r = c.post("/tasks", json={"agent_id": "worker-a", "title": "t"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _seed_es256_key(kid="kid-es256", tenant_id="tenant-a"):
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = jws_lib.jwk_from_public_key(private_key.public_key())
    storage.insert_webhook_key(
        kid, tenant_id, "ES256", jwk,
        _iso(_now() - timedelta(hours=1)), _iso(_now() + timedelta(hours=1)),
    )
    return private_key


def _seed_eddsa_key(kid="kid-eddsa", tenant_id="tenant-a"):
    private_key = ed25519.Ed25519PrivateKey.generate()
    jwk = jws_lib.jwk_from_public_key(private_key.public_key())
    storage.insert_webhook_key(
        kid, tenant_id, "EdDSA", jwk,
        _iso(_now() - timedelta(hours=1)), _iso(_now() + timedelta(hours=1)),
    )
    return private_key


def _payload(event_id, task_id, tenant_id="tenant-a", iat=None, **extra):
    body = {
        "event_id": event_id,
        "task_id": task_id,
        "tenant_id": tenant_id,
        "iat": int(time.time()) if iat is None else iat,
        "data": {"note": "hello"},
    }
    body.update(extra)
    return json.dumps(body).encode("utf-8")


def _post_webhook(c, jws_text, event_id):
    return c.post(
        "/webhooks/platform",
        content=jws_text.encode("utf-8") if isinstance(jws_text, str) else jws_text,
        headers={"X-Fleet-Event-Id": event_id},
    )


def _webhook_attempts(event_id):
    """webhook.attempt records for one event id, found by scanning the
    audit log (detail is already a dict). This does not depend on the
    audit actor/target routing, which varies for early failures (the
    payload is not yet verified, so the record may land under actor
    "unknown" with the event id as target)."""
    out = []
    for row in storage.list_audit(limit=1000):
        detail = row.get("detail") or {}
        if row.get("action") == "webhook.attempt" and detail.get("event_id") == event_id:
            out.append((row, detail))
    # list_audit is newest-first; return chronological (oldest first).
    out.reverse()
    return out


def _assert_attempt(event_id, outcome):
    attempts = _webhook_attempts(event_id)
    assert len(attempts) == 1, attempts
    _row, detail = attempts[0]
    assert detail["outcome"] == outcome
    assert detail["event_id"] == event_id


def _assert_no_side_effects(task_id, event_id, task_before):
    assert storage.get_delivered_event(event_id) is None
    assert storage.get_task(task_id) == task_before


def test_p1_valid_first_delivery_202(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-p1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 202, r.text
    assert r.json() == {"duplicate": False}
    assert storage.get_delivered_event(event_id) is not None
    assert storage.get_task(task_id) == task_before
    _assert_attempt(event_id, "accepted")


def test_n1_replay_200_duplicate(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    event_id = "evt-n1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    assert _post_webhook(client, token, event_id).status_code == 202
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 200, r.text
    assert r.json() == {"duplicate": True}
    # Still exactly one delivery record (no second side effect); the audit
    # holds accepted + duplicate, in that order.
    assert storage.get_delivered_event(event_id) is not None
    attempts = _webhook_attempts(event_id)
    assert [d["outcome"] for _r, d in attempts] == ["accepted", "duplicate"]


def test_eddsa_valid_first_delivery_202(client):
    task_id = _make_task(client)
    private_key = _seed_eddsa_key()
    event_id = "evt-eddsa"
    token = jws_lib.sign_compact(
        {"alg": "EdDSA", "kid": "kid-eddsa", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 202, r.text
    assert r.json() == {"duplicate": False}
    _assert_attempt(event_id, "accepted")


def test_n2_tampered_payload_401(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n2"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    h, p, s = token.split(".")
    mid = len(p) // 2
    tampered_p = p[:mid] + ("A" if p[mid] != "A" else "B") + p[mid + 1:]
    r = _post_webhook(client, f"{h}.{tampered_p}.{s}", event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n3_tampered_signature_401(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n3"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    h, p, s = token.split(".")
    mid = len(s) // 2
    tampered_s = s[:mid] + ("A" if s[mid] != "A" else "B") + s[mid + 1:]
    r = _post_webhook(client, f"{h}.{p}.{tampered_s}", event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n4_hs256_401(client):
    task_id = _make_task(client)
    _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n4"
    header_b64 = jws_lib.b64url_encode(
        json.dumps({"alg": "HS256", "kid": "kid-es256", "typ": "JWT"}).encode()
    )
    payload_b64 = jws_lib.b64url_encode(_payload(event_id, task_id))
    fake_sig = jws_lib.b64url_encode(
        hmac.new(b"secret", f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    )
    r = _post_webhook(client, f"{header_b64}.{payload_b64}.{fake_sig}", event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n5_alg_none_401(client):
    task_id = _make_task(client)
    _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n5"
    header_b64 = jws_lib.b64url_encode(
        json.dumps({"alg": "none", "kid": "kid-es256", "typ": "JWT"}).encode()
    )
    payload_b64 = jws_lib.b64url_encode(_payload(event_id, task_id))
    r = _post_webhook(client, f"{header_b64}.{payload_b64}.", event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n6_unknown_kid_401(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n6"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-unknown", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n7_revoked_kid_401(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    assert storage.revoke_webhook_key("kid-es256") is True
    task_before = storage.get_task(task_id)
    event_id = "evt-n7"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n8_expired_iat_401(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n8"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id, iat=int(time.time()) - 3600), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 401, r.text
    _assert_no_side_effects(task_id, event_id, task_before)
    _assert_attempt(event_id, "rejected")


def test_n9_wrong_task_404(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n9a"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, "task-does-not-exist"), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 404, r.text
    assert storage.get_delivered_event(event_id) is None
    assert storage.get_task(task_id) == task_before
    # The payload names a task id (that does not exist), so the audit
    # target is that task id, under the payload tenant.
    _assert_attempt(event_id, "rejected")


def test_n9_wrong_tenant_404(client):
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    task_before = storage.get_task(task_id)
    event_id = "evt-n9b"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id, tenant_id="tenant-b"), private_key,
    )
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 404, r.text
    assert storage.get_delivered_event(event_id) is None
    assert storage.get_task(task_id) == task_before
    _assert_attempt(event_id, "rejected")
