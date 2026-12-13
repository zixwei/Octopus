"""Google sign-in identity binding, Hub side (docs/google-login.md).

The desktop app binds the signed-in owner -- vendor "google" + SHA-256 of
the Google account `sub` -- to a member's effective subscription row. These
tests cover the four routes and the rules they reuse from #c98gun:

- binding needs a subscription in force (same verdict as admission), is
  metadata only (no token / email / raw id accepted or stored), and never
  changes a member's status;
- one bound identity per subscription row; a paid subscription in force is
  claimed by at most one identity Hub-wide (it is valid for one member only);
- one identity may own several members; renewal / revoke make a binding
  stale and the next bind replaces it;
- members whose owner never signed in are admitted and work as before.

Fixture shape copied from tests/test_c98gun_subscription.py (hashed key
maps via environment, fresh tmp DB per test). Nothing here talks to Google.
"""
import hashlib
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from conftest import admit_agent


TENANT = "tenant-a"
OTHER_TENANT = "tenant-b"
TENANT_KEY = "gid-tenant-key-plaintext"
OTHER_KEY = "gid-other-tenant-key-plaintext"
WORKER_KEY = "gid-worker-agent-key-plaintext"
WORKER2_KEY = "gid-worker2-agent-key-plaintext"
FUTURE = "2030-01-01T00:00:00Z"

# What the app sends: SHA-256 of the Google `sub`, never the sub itself.
GOOGLE_SUB = "109876543210987654321"
OWNER = hashlib.sha256(GOOGLE_SUB.encode()).hexdigest()
OTHER_OWNER = hashlib.sha256(b"111111111111111111111").hexdigest()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    tenant_keys = hash_key_map({TENANT_KEY: TENANT, OTHER_KEY: OTHER_TENANT})
    agent_keys = hash_key_map({
        WORKER_KEY: {"agent_id": "worker", "tenant_id": TENANT},
        WORKER2_KEY: {"agent_id": "worker2", "tenant_id": TENANT},
    })
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(tenant_keys))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(agent_keys))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("gid-operator-key-plaintext"))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS", json.dumps({TENANT: ["worker"]}))
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({TENANT: {"worker": ["worker"], "worker2": ["worker2"]}}),
    )
    monkeypatch.setattr(config, "SUBSCRIPTION_ENFORCE_UNRECORDED", False)
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _h(key):
    return {"X-API-Key": key}


def _register(client, agent_id, key=TENANT_KEY):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id,
              "endpoint": f"http://{agent_id}.invalid"},
        headers=_h(key),
    )
    assert r.status_code == 200, r.text


def _attach(client, agent_id, account_ref, key=TENANT_KEY, expires_at=FUTURE):
    r = client.post(
        f"/agents/{agent_id}/subscription",
        json={"vendor": "muse", "plan_label": "Muse Pro",
              "account_ref_hash": hashlib.sha256(account_ref.encode()).hexdigest(),
              "reference": "test-receipt-001", "expires_at": expires_at,
              "notes": "test"},
        headers=_h(key),
    )
    assert r.status_code == 200, r.text


def _verify(client, agent_id, key=TENANT_KEY):
    return client.post(
        f"/agents/{agent_id}/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers=_h(key),
    )


def _bind(client, agent_id, account_ref_hash=OWNER, vendor="google", key=TENANT_KEY):
    return client.post(
        f"/agents/{agent_id}/identity",
        json={"vendor": vendor, "account_ref_hash": account_ref_hash},
        headers=_h(key),
    )


def _get(client, agent_id, key=TENANT_KEY):
    return client.get(f"/agents/{agent_id}/identity", headers=_h(key))


def _list(client, account_ref_hash=OWNER, key=TENANT_KEY):
    return client.get(
        "/identity/bindings",
        params={"vendor": "google", "account_ref_hash": account_ref_hash},
        headers=_h(key),
    )


def _actions(tenant=TENANT):
    return [e["action"] for e in db.list_audit(limit=10000, actor=tenant)]


def _admitted(client, agent_id, account_ref):
    _register(client, agent_id)
    return admit_agent(client, TENANT_KEY, agent_id, account_ref=account_ref)


# --- binding needs a subscription in force; never changes admission -------


def test_bind_without_subscription_409_and_member_untouched(client):
    _register(client, "worker")
    r = _bind(client, "worker")
    assert r.status_code == 409
    assert r.json()["detail"] == "subscription_missing"
    assert db.get_agent("worker")["status"] == "Pending"
    assert _get(client, "worker").json()["binding_status"] == "none"


def test_bind_pending_declaration_409(client):
    _register(client, "worker")
    _attach(client, "worker", "acct-1")
    r = _bind(client, "worker")
    assert r.status_code == 409 and r.json()["detail"] == "subscription_missing"


def test_bind_expired_subscription_409(client):
    _admitted(client, "worker", "acct-1")
    with db.connect() as conn:
        conn.execute(
            "UPDATE subscriptions SET expires_at = '2020-01-01T00:00:00Z' "
            "WHERE tenant_id = ? AND agent_id = 'worker' AND status = 'valid'",
            (TENANT,),
        )
        conn.commit()
    r = _bind(client, "worker")
    assert r.status_code == 409 and r.json()["detail"] == "subscription_expired"


def test_binding_does_not_admit_or_skip_owner_confirmation(client):
    """A verified, bound member is still Pending and approve still demands
    the owner confirmation: login is not an admission path."""
    _register(client, "worker")
    _attach(client, "worker", "acct-1")
    assert _verify(client, "worker").status_code == 200
    r = _bind(client, "worker")
    assert r.status_code == 200, r.text
    assert db.get_agent("worker")["status"] == "Pending"
    r = client.post("/agents/worker/approve", json={}, headers=_h(TENANT_KEY))
    assert r.status_code == 403 and r.json()["detail"] == "admission_not_confirmed"


def test_unbound_member_is_admitted_and_works_as_before(client):
    """Owner never signed in ("skip, use locally"): admission and the
    member's agent key are exactly as before this change."""
    agent = _admitted(client, "worker", "acct-1")
    assert agent["status"] == "Active" and agent["subscription_status"] == "valid"
    r = client.post("/tasks", json={"agent_id": "worker", "title": "t"},
                    headers=_h(WORKER_KEY))
    assert r.status_code == 200, r.text
    assert _get(client, "worker").json()["binding_status"] == "none"


# --- happy path, metadata only ---------------------------------------------


def test_bind_ok_metadata_only_and_audited(client):
    _admitted(client, "worker", "acct-1")
    r = _bind(client, "worker")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True and body["binding_status"] == "bound"
    binding = body["binding"]
    assert binding["vendor"] == "google"
    assert binding["account_ref_hash"] == OWNER
    assert binding["status"] == "bound"
    sub = db.get_subscription(TENANT, "worker")
    assert binding["subscription_id"] == sub["subscription_id"]
    # Only metadata columns exist: nothing to put a token or email into.
    with db.connect() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(identity_bindings)")}
    assert cols == {"binding_id", "tenant_id", "agent_id", "subscription_id", "vendor",
                    "account_ref_hash", "status", "created_at", "released_at"}
    # The raw Google sub is nowhere in the response.
    assert GOOGLE_SUB not in r.text
    assert "identity.bound" in _actions()
    got = _get(client, "worker").json()
    assert got["binding_status"] == "bound"
    assert got["binding"]["binding_id"] == binding["binding_id"]
    # Member status unchanged by binding.
    assert db.get_agent("worker")["status"] == "Active"


def test_bind_is_idempotent_for_same_identity(client):
    _admitted(client, "worker", "acct-1")
    first = _bind(client, "worker").json()
    r = _bind(client, "worker")
    assert r.status_code == 200
    assert r.json()["created"] is False
    assert r.json()["binding"]["binding_id"] == first["binding"]["binding_id"]
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM identity_bindings").fetchone()[0]
    assert n == 1
    assert _actions().count("identity.bound") == 1


# --- one identity per subscription; Hub-wide ---------------------------------


def test_second_identity_on_same_subscription_409(client):
    _admitted(client, "worker", "acct-1")
    assert _bind(client, "worker").status_code == 200
    r = _bind(client, "worker", account_ref_hash=OTHER_OWNER)
    assert r.status_code == 409
    assert r.json()["detail"] == "identity_bound_to_other"
    # The response does not reveal who holds it.
    assert OWNER not in r.text
    got = _get(client, "worker").json()
    assert got["binding"]["account_ref_hash"] == OWNER


def test_one_identity_owns_several_members(client):
    _admitted(client, "worker", "acct-1")
    _admitted(client, "worker2", "acct-2")
    assert _bind(client, "worker").status_code == 200
    assert _bind(client, "worker2").status_code == 200
    r = _list(client)
    assert r.status_code == 200
    assert [b["agent_id"] for b in r.json()["bindings"]] == ["worker", "worker2"]


def test_paid_subscription_claimed_once_hub_wide(client):
    """The same paid subscription cannot be in force in two tenants
    (existing #c98gun rule), so tenant-b's member cannot be bound to it."""
    _admitted(client, "worker", "acct-shared")
    assert _bind(client, "worker").status_code == 200
    _register(client, "intruder", key=OTHER_KEY)
    _attach(client, "intruder", "acct-shared", key=OTHER_KEY)
    r = _verify(client, "intruder", key=OTHER_KEY)
    assert r.status_code == 403 and r.json()["detail"] == "subscription_bound"
    r = _bind(client, "intruder", account_ref_hash=OTHER_OWNER, key=OTHER_KEY)
    assert r.status_code == 409 and r.json()["detail"] == "subscription_missing"


def test_bindings_are_tenant_isolated(client):
    _admitted(client, "worker", "acct-1")
    assert _bind(client, "worker").status_code == 200
    assert _list(client, key=OTHER_KEY).json()["bindings"] == []
    # Another tenant cannot read or bind this tenant's member (404, no leak).
    assert _get(client, "worker", key=OTHER_KEY).status_code == 404
    assert _bind(client, "worker", key=OTHER_KEY).status_code == 404


# --- stale after the subscription changes ------------------------------------


def test_renewal_makes_binding_stale_and_rebind_replaces_it(client):
    _admitted(client, "worker", "acct-1")
    old = _bind(client, "worker").json()["binding"]
    _attach(client, "worker", "acct-1-renewed")
    # Pending renewal: the old row is still the effective one.
    assert _get(client, "worker").json()["binding_status"] == "bound"
    assert _verify(client, "worker").status_code == 200
    got = _get(client, "worker").json()
    assert got["binding_status"] == "stale"
    assert _list(client).json()["bindings"] == []
    r = _bind(client, "worker")
    assert r.status_code == 200 and r.json()["created"] is True
    new = r.json()["binding"]
    assert new["subscription_id"] != old["subscription_id"]
    assert _get(client, "worker").json()["binding_status"] == "bound"
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT status FROM identity_bindings ORDER BY created_at, rowid"
        ).fetchall()
    assert [row[0] for row in rows] == ["released", "bound"]
    bound = [e for e in db.list_audit(limit=10000, actor=TENANT)
             if e["action"] == "identity.bound"]
    assert bound[0]["detail"]["released_stale"] == 1  # list_audit is newest-first


def test_revoke_makes_binding_stale_member_suspended_as_before(client):
    _admitted(client, "worker", "acct-1")
    assert _bind(client, "worker").status_code == 200
    r = client.post("/agents/worker/subscription/revoke", json={"notes": "refund"},
                    headers=_h(TENANT_KEY))
    assert r.status_code == 200
    assert r.json()["agent_suspended"] is True
    assert _get(client, "worker").json()["binding_status"] == "stale"
    r = _bind(client, "worker")
    assert r.status_code == 409 and r.json()["detail"] == "subscription_missing"


# --- release -------------------------------------------------------------------


def test_release_then_release_again(client):
    _admitted(client, "worker", "acct-1")
    assert _bind(client, "worker").status_code == 200
    r = client.post("/agents/worker/identity/release", headers=_h(TENANT_KEY))
    assert r.status_code == 200 and r.json()["released"] == 1
    got = _get(client, "worker").json()
    assert got["binding"] is None and got["binding_status"] == "none"
    assert db.get_agent("worker")["status"] == "Active"
    assert "identity.released" in _actions()
    r = client.post("/agents/worker/identity/release", headers=_h(TENANT_KEY))
    assert r.status_code == 409 and r.json()["detail"] == "identity_not_bound"
    # After release another identity may take the subscription.
    assert _bind(client, "worker", account_ref_hash=OTHER_OWNER).status_code == 200


# --- input and credential checks --------------------------------------------


@pytest.mark.parametrize("vendor,ref,detail", [
    ("github", OWNER, "vendor must be one of: google, microsoft"),
    ("google", OWNER.upper(), "account_ref_hash must be 64 lowercase hex"),
    ("google", OWNER[:63], "account_ref_hash must be 64 lowercase hex"),
    # A raw email or a raw sub is refused: only the hash is accepted.
    ("google", "owner@example.com", "account_ref_hash must be 64 lowercase hex"),
    ("google", GOOGLE_SUB, "account_ref_hash must be 64 lowercase hex"),
])
def test_bind_rejects_bad_input(client, vendor, ref, detail):
    _admitted(client, "worker", "acct-1")
    r = _bind(client, "worker", account_ref_hash=ref, vendor=vendor)
    assert r.status_code == 400
    assert r.json()["detail"] == detail


def test_microsoft_vendor_binds(client):
    # Microsoft sign-in (docs/microsoft-login.md) binds the same way:
    # vendor "microsoft" + SHA-256 of the Microsoft sub.
    _admitted(client, "worker", "acct-1")
    r = _bind(client, "worker", vendor="microsoft")
    assert r.status_code == 200
    assert _get(client, "worker").json()["binding"]["vendor"] == "microsoft"


def test_unknown_member_404(client):
    assert _bind(client, "ghost").status_code == 404
    assert _get(client, "ghost").status_code == 404
    r = client.post("/agents/ghost/identity/release", headers=_h(TENANT_KEY))
    assert r.status_code == 404


def test_agent_key_cannot_bind_or_release_but_can_read_self(client):
    _admitted(client, "worker", "acct-1")
    _admitted(client, "worker2", "acct-2")
    assert _bind(client, "worker", key=WORKER_KEY).status_code == 403
    r = client.post("/agents/worker/identity/release", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert _list(client, key=WORKER_KEY).status_code == 403
    assert _get(client, "worker", key=WORKER_KEY).status_code == 200
    assert _get(client, "worker2", key=WORKER_KEY).status_code == 403


def test_no_credential_401(client):
    _admitted(client, "worker", "acct-1")
    r = client.post("/agents/worker/identity",
                    json={"vendor": "google", "account_ref_hash": OWNER})
    assert r.status_code == 401


# --- concurrency -------------------------------------------------------------


def test_concurrent_binds_one_winner(client):
    """Several identities racing for one subscription: exactly one binds,
    the others get identity_conflict (BEGIN IMMEDIATE + partial unique
    index), and there is one bound row."""
    _admitted(client, "worker", "acct-1")
    owners = [hashlib.sha256(f"sub-{i}".encode()).hexdigest() for i in range(6)]
    outcomes = []
    lock = threading.Lock()

    def run(owner):
        outcome, _row, _rel = db.bind_login_identity(TENANT, "worker", "google", owner)
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=run, args=(o,)) for o in owners]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["identity_conflict"] * 5 + ["ok"]
    with db.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM identity_bindings WHERE status = 'bound'"
        ).fetchone()[0]
    assert n == 1
