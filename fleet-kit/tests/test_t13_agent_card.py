"""T13: Agent Card verification (frozen spec, #r786zi).

P1 valid signature -> VERIFIED, approve succeeds.
N1 tampered card -> INVALID. N2 identity binding -> INVALID.
N3 unknown kid -> INVALID. N4 revoked kid -> INVALID.
N5 unsigned card -> UNVERIFIED. Plus the doc-only gap: expired key -> INVALID.
All keys / signatures are generated for real at test time (ES256).
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app import agent_card, jws, storage
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t13.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(
            hash_key_map({"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})
        ),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {"key-worker": {"agent_id": "worker", "tenant_id": "tenant-a"}}
            )
        ),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT_HEADERS = {"X-API-Key": "tenant-key-a"}
OTHER_TENANT_HEADERS = {"X-API-Key": "tenant-key-b"}


def _now_iso(delta=None):
    now = datetime.now(timezone.utc)
    if delta is not None:
        now = now + delta
    return now.isoformat().replace("+00:00", "Z")


def _make_key(kid="kid-es256", tenant_id="tenant-a", agent_id="worker",
              valid_from=None, valid_until=None):
    """Seed a trust-store key; returns the private key."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_jwk = jws.jwk_from_public_key(private_key.public_key())
    storage.insert_agent_card_key(
        kid=kid,
        tenant_id=tenant_id,
        agent_id=agent_id,
        alg="ES256",
        public_key_jwk=public_jwk,
        valid_from=valid_from or _now_iso(timedelta(hours=-1)),
        valid_until=valid_until or _now_iso(timedelta(hours=1)),
    )
    return private_key


def _card(**overrides):
    card = {
        "agent_id": "worker",
        "tenant_id": "tenant-a",
        "name": "w",
        "endpoint": "http://w",
        "capabilities": ["tasks"],
    }
    card.update(overrides)
    return card


def _sign(card, private_key, kid="kid-es256"):
    header = {"alg": "ES256", "kid": kid, "b64": False, "crit": ["b64"]}
    return jws.sign_detached(
        header, agent_card.canonical_json(card), private_key
    )


def _create_worker(client):
    r = client.post(
        "/agents",
        json={"agent_id": "worker", "name": "w", "endpoint": "http://w"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 200, r.text


def _submit_card(client, card, signature=None):
    body = dict(card)
    if signature is not None:
        body["signature"] = signature
    return client.post("/agents/worker/card", json=body, headers=TENANT_HEADERS)


def _audit_verified(agent_id="worker"):
    entries = storage.list_audit(limit=1000)
    return [
        e for e in entries
        if e.get("action") == "agent_card.verified"
        and (e.get("detail") or {}).get("agent_id") == agent_id
    ]


def _assert_approve_blocked(client):
    r = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert r.status_code == 403, r.text
    assert r.json().get("detail") == "card_not_verified"


def test_p1_valid_signature_verified_and_approve_succeeds(client):
    _create_worker(client)
    private_key = _make_key()
    card = _card()
    signature = _sign(card, private_key)
    r = _submit_card(client, card, signature)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "VERIFIED"
    assert r.json()["reason"] is None
    ver = client.get("/agents/worker/card/verification", headers=TENANT_HEADERS)
    assert ver.status_code == 200, ver.text
    assert ver.json()["verification_state"] == "VERIFIED"
    assert ver.json()["card"] == card
    approved = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert approved.status_code == 200, approved.text
    assert approved.json().get("status") == "Active"
    entries = _audit_verified()
    assert len(entries) == 1
    assert entries[0]["detail"]["verification_state"] == "VERIFIED"


def test_n1_tampered_card_invalid(client):
    _create_worker(client)
    private_key = _make_key()
    card = _card()
    signature = _sign(card, private_key)
    r = _submit_card(client, card, signature)
    assert r.json()["verification_state"] == "VERIFIED"
    tampered = _card(endpoint="http://evil")
    r = _submit_card(client, tampered, signature)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "INVALID"
    assert r.json()["reason"] == "bad_signature"
    ver = client.get("/agents/worker/card/verification", headers=TENANT_HEADERS)
    assert ver.json()["verification_state"] == "INVALID"
    _assert_approve_blocked(client)
    entries = _audit_verified()
    assert len(entries) == 2
    # list_audit is newest-first: entries[0] is the tampered submission.
    assert entries[0]["detail"]["verification_state"] == "INVALID"
    assert entries[-1]["detail"]["verification_state"] == "VERIFIED"


def test_n2_identity_binding_invalid(client):
    _create_worker(client)
    private_key = _make_key(kid="kid-other", tenant_id="tenant-b", agent_id="worker")
    card = _card()
    signature = _sign(card, private_key, kid="kid-other")
    r = _submit_card(client, card, signature)
    assert r.json()["verification_state"] == "INVALID"
    assert r.json()["reason"] == "identity_mismatch"
    _assert_approve_blocked(client)
    entries = _audit_verified()
    assert len(entries) == 1
    assert entries[0]["detail"]["verification_state"] == "INVALID"


def test_n3_unknown_kid_invalid(client):
    _create_worker(client)
    private_key = ec.generate_private_key(ec.SECP256R1())
    card = _card()
    signature = _sign(card, private_key, kid="kid-unknown")
    r = _submit_card(client, card, signature)
    assert r.json()["verification_state"] == "INVALID"
    assert r.json()["reason"] == "unknown_kid"
    _assert_approve_blocked(client)


def test_n4_revoked_kid_invalid(client):
    _create_worker(client)
    private_key = _make_key()
    assert storage.revoke_agent_card_key("kid-es256") is True
    card = _card()
    signature = _sign(card, private_key)
    r = _submit_card(client, card, signature)
    assert r.json()["verification_state"] == "INVALID"
    assert r.json()["reason"] == "revoked_kid"
    _assert_approve_blocked(client)


def test_n5_unsigned_card_unverified(client):
    _create_worker(client)
    card = _card()
    r = _submit_card(client, card, signature=None)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "UNVERIFIED"
    assert r.json()["reason"] == "unsigned"
    ver = client.get("/agents/worker/card/verification", headers=TENANT_HEADERS)
    assert ver.json()["verification_state"] == "UNVERIFIED"
    _assert_approve_blocked(client)
    entries = _audit_verified()
    assert len(entries) == 1
    assert entries[0]["detail"]["verification_state"] == "UNVERIFIED"


def test_expired_key_invalid(client):
    """Doc-only gap: a key whose valid_until has passed -> INVALID."""
    _create_worker(client)
    private_key = _make_key(
        valid_from=_now_iso(timedelta(hours=-2)),
        valid_until=_now_iso(timedelta(hours=-1)),
    )
    card = _card()
    signature = _sign(card, private_key)
    r = _submit_card(client, card, signature)
    assert r.json()["verification_state"] == "INVALID"
    assert r.json()["reason"] == "key_expired"
    _assert_approve_blocked(client)


def test_no_card_verification_404(client):
    _create_worker(client)
    r = client.get("/agents/worker/card/verification", headers=TENANT_HEADERS)
    assert r.status_code == 404
    assert r.json().get("detail") == "no card submitted"


def test_card_agent_id_mismatch_400(client):
    _create_worker(client)
    r = client.post(
        "/agents/worker/card",
        json={"agent_id": "other", "tenant_id": "tenant-a"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 400


def test_card_cross_tenant_404(client):
    _create_worker(client)
    card = _card(tenant_id="tenant-b")
    r = client.post("/agents/worker/card", json=card, headers=OTHER_TENANT_HEADERS)
    assert r.status_code == 404


def test_no_card_approve_still_works(client):
    """Backward compat: an agent with no card at all approves as before."""
    _create_worker(client)
    r = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json().get("status") == "Active"
