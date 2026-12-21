"""Connector tombstone pair / clearedStamp write-layer enforcement
(#342): dual records connector-tombstone.* (present iff tombstone
in force) + connector-cleared.* (waterline, present iff pair
known), server fold, monotonic waterline, one-time backfill fence.

Draft for fleet-kit/tests/, to land with secret_vault_patch.py +
storage_patch.md applied. Fixtures mirror test_secret_vault.py.
All values are fake test strings.
"""
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

# Current thin-client shape (#x892lb P7): connector sync writes
# carry version+protocol gate headers, as the Flutter client does.
TENANT = {"X-API-Key": "key-a",
          "X-Octopus-Client-Version": "0.1.90",
          "X-Octopus-Sync-Protocol": "2"}
XUSE = {"X-API-Key": "key-xuse"}
CRED = "connector.gh.acct1"
TOMB = "connector-tombstone.gh.acct1"
CLEARED = "connector-cleared.gh.acct1"
LEGACY_AT = "2020-01-01T00:00:00+00:00"
LEGACY_MS = int(datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "vault.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({
            "key-xuse": {"agent_id": "xuse", "tenant_id": "tenant-a"},
        })),
    )
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD"):
        monkeypatch.delenv(var, raising=False)
    import app.config as config

    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    from app import storage as db

    db.init_db()
    yield db_path


@pytest.fixture
def client(fresh_db):
    from conftest import admit_agent

    from app.main import app

    c = TestClient(app)
    r = c.post("/agents", headers=TENANT, json={
        "agent_id": "xuse", "name": "xuse",
        "endpoint": "http://xuse"})
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "xuse", account_ref="test-subscription-xuse")
    return c


def _put(client, name, value, **extra):
    body = {"name": name,
            "value": value if isinstance(value, str) else json.dumps(value)}
    body.update(extra)
    return client.post("/secrets", headers=TENANT, json=body)


def _cred_value(**over):
    value = {"key": "fake-connector-key", "label": "acct1",
             "stable_id": "gh-1", "identities": "email:a@example.com",
             "version": 1, "fingerprint": "fake-fingerprint"}
    value.update(over)
    return value


def _detail(client, name):
    r = client.get(f"/secrets/{name}", headers=TENANT)
    assert r.status_code == 200, r.text
    return r.json()


def _fields(client, name):
    return _detail(client, name)["fields"]


def _names(client):
    r = client.get("/secrets", headers=TENANT)
    assert r.status_code == 200, r.text
    return [s["name"] for s in r.json()]


def _plant(name, value, updated_at=LEGACY_AT):
    """Write a row directly through storage, bypassing the vault
    write layer: a pre-#342 legacy row (no backfill marker, no
    cleared sibling, old updated_at)."""
    from app import secret_vault as vault
    from app import storage as db

    if not isinstance(value, str):
        value = json.dumps(value)
    nonce, ciphertext, kid = vault._encrypt(
        vault.current_master_key(), "tenant-a", name, value)
    db.upsert_secret("tenant-a", name, nonce, ciphertext, kid,
                     updated_at, agent_ids=[])


def _iso_ms(text):
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def test_fold_delete_is_atomic_and_leaves_waterline(client):
    assert _put(client, CRED, _cred_value()).status_code == 200
    assert _put(client, TOMB, {"deleted": True, "label": "acct1",
                               "stable_id": "gh-1"}).status_code == 200
    tomb_stamp = _fields(client, TOMB)["tomb_stamp"]
    assert isinstance(tomb_stamp, int)

    r = client.delete(f"/secrets/{TOMB}", headers=TENANT)
    assert r.status_code == 200, r.text

    # Old-client view: tombstone row gone, so no tombstone judged.
    assert TOMB not in _names(client)
    # Waterline carries the folded stamp, kind real, identity kept.
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == tomb_stamp
    assert cleared["cleared_kind"] == "real"
    assert cleared["label"] == "acct1"
    assert cleared["stable_id"] == "gh-1"
    # Credential detail joins the pair in one response.
    pair = _fields(client, CRED)
    assert pair["tomb_stamp"] is None
    assert pair["cleared_stamp"] == tomb_stamp
    assert pair["cleared_kind"] == "real"
    assert pair["pair_known"] is True
    # Second delete: tombstone already gone -> current 404 contract,
    # waterline untouched.
    assert client.delete(f"/secrets/{TOMB}",
                         headers=TENANT).status_code == 404
    assert _fields(client, CLEARED)["cleared_stamp"] == tomb_stamp


def test_bare_delete_of_legacy_tombstone_folds(client):
    # Legacy shape: no tomb_stamp field, version was updated_at,
    # no cleared record, backfill not yet run.
    _plant(TOMB, {"deleted": True, "label": "acct1", "version": 7})
    r = client.delete(f"/secrets/{TOMB}", headers=TENANT)
    assert r.status_code == 200, r.text
    assert TOMB not in _names(client)
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == LEGACY_MS
    assert cleared["cleared_kind"] == "real"
    assert cleared["label"] == "acct1"


def test_fold_put_deleted_false(client):
    _put(client, CRED, _cred_value())
    _put(client, TOMB, {"deleted": True, "label": "acct1"})
    tomb_stamp = _fields(client, TOMB)["tomb_stamp"]
    # A stale fold asserting a lower cleared stamp still folds to
    # max(old cleared, tomb_stamp): the waterline never lowers.
    r = _put(client, TOMB, {"deleted": False,
                            "cleared_stamp": tomb_stamp - 1000})
    assert r.status_code == 200, r.text
    assert TOMB not in _names(client)
    assert _fields(client, CLEARED)["cleared_stamp"] == tomb_stamp
    # Fold PUT with no tombstone present records the asserted stamp.
    r = _put(client, TOMB, {"deleted": False,
                            "cleared_stamp": tomb_stamp + 5000})
    assert r.status_code == 200, r.text
    assert _fields(client, CLEARED)["cleared_stamp"] == tomb_stamp + 5000


def test_cleared_monotonic_rejections(client):
    r = _put(client, CLEARED, {"cleared_stamp": 5000,
                               "cleared_kind": "real", "label": "a"})
    assert r.status_code == 200, r.text
    for bad, status in (
            ({"cleared_stamp": 4999, "cleared_kind": "real"}, 409),
            ({"cleared_stamp": None, "cleared_kind": None}, 409),
            ({"cleared_stamp": 6000,
              "cleared_kind": "migrationFence"}, 409),
            # Stamp without kind is a shape error, rejected before
            # the monotonicity check.
            ({"cleared_stamp": 6000, "cleared_kind": None}, 400)):
        r = _put(client, CLEARED, bad)
        assert r.status_code == status, (bad, r.text)
    # Same stamp/kind identity update is allowed.
    r = _put(client, CLEARED, {"cleared_stamp": 5000,
                               "cleared_kind": "real", "label": "b"})
    assert r.status_code == 200, r.text
    fields = _fields(client, CLEARED)
    assert fields["cleared_stamp"] == 5000
    assert fields["cleared_kind"] == "real"
    assert fields["label"] == "b"


def test_cleared_delete_rejected(client):
    _put(client, CRED, _cred_value())
    r = client.delete(f"/secrets/{CLEARED}", headers=TENANT)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "managed_secret_delete_protected"
    assert CLEARED in _names(client)
    assert _fields(client, CRED)["pair_known"] is True


def test_tombstone_stamp_strictly_above_eff(client):
    eff = int(time.time() * 1000) + 10 ** 9
    _put(client, CLEARED, {"cleared_stamp": eff, "cleared_kind": "real"})
    r = _put(client, TOMB, {"deleted": True, "label": "acct1"})
    assert r.status_code == 200, r.text
    detail = _detail(client, TOMB)
    assert detail["fields"]["tomb_stamp"] == eff + 1
    assert detail["fields"]["version"] == eff + 1
    # updated_at carries the same stamp: old clients comparing
    # updated_at and new clients comparing tomb_stamp agree.
    assert _iso_ms(detail["updated_at"]) == eff + 1
    # Writing the tombstone never touches the waterline.
    assert _fields(client, CLEARED)["cleared_stamp"] == eff


def test_credential_put_creates_known_null_marker(client):
    _put(client, CRED, _cred_value())
    pair = _fields(client, CRED)
    assert pair["pair_known"] is True
    assert pair["tomb_stamp"] is None
    assert pair["cleared_stamp"] is None
    assert pair["cleared_kind"] is None
    assert CLEARED in _names(client)
    # An existing waterline is never overwritten by a credential
    # re-push; only identity fields sync.
    _put(client, CLEARED, {"cleared_stamp": 4242,
                           "cleared_kind": "migrationFence"})
    _put(client, CRED, _cred_value(label="renamed"))
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == 4242
    assert cleared["cleared_kind"] == "migrationFence"
    assert cleared["label"] == "renamed"


def test_backfill_fences_legacy_credential(client, monkeypatch):
    _plant(CRED, _cred_value())
    _plant("plain-secret", "fake-plain",
           updated_at="2021-06-01T00:00:00+00:00")
    max_ms = _iso_ms("2021-06-01T00:00:00+00:00")
    from app import secret_vault as vault

    # Clock behind every existing stamp: fence must still land
    # strictly above the tenant's max updated_at.
    monkeypatch.setattr(vault, "_now_ms", lambda: LEGACY_MS)
    names = _names(client)  # list triggers backfill, re-lists
    assert CLEARED in names
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == max_ms + 1
    assert cleared["cleared_kind"] == "migrationFence"
    assert cleared["label"] == "acct1"
    pair = _fields(client, CRED)
    assert pair["pair_known"] is True
    assert pair["cleared_kind"] == "migrationFence"
    assert pair["tomb_stamp"] is None


def test_backfill_tombstone_real_cell_fold_idempotent(client):
    _plant(CRED, _cred_value())
    _plant(TOMB, {"deleted": True, "label": "acct1", "version": 3})
    _names(client)  # backfill
    cleared = _fields(client, CLEARED)
    # eff unchanged: cleared == tomb stamp, kind real -- exactly
    # what a later fold writes, so folding is a waterline no-op.
    assert cleared["cleared_stamp"] == LEGACY_MS
    assert cleared["cleared_kind"] == "real"
    tomb = _detail(client, TOMB)
    assert tomb["fields"]["tomb_stamp"] == LEGACY_MS
    assert _iso_ms(tomb["updated_at"]) == LEGACY_MS
    assert client.delete(f"/secrets/{TOMB}",
                         headers=TENANT).status_code == 200
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == LEGACY_MS
    assert cleared["cleared_kind"] == "real"


def test_backfill_idempotent_and_fence_never_overwrites_real(
        client, fresh_db):
    _plant(CRED, _cred_value())
    _plant("connector.gh.acct2", _cred_value(label="acct2"))
    _plant("connector-cleared.gh.acct2",
           {"cleared_stamp": 12345, "cleared_kind": "real",
            "label": "acct2"})
    _names(client)  # backfill
    fence_stamp = _fields(client, CLEARED)["cleared_stamp"]
    assert _fields(client, "connector-cleared.gh.acct2")[
        "cleared_stamp"] == 12345

    from app import secret_vault as vault

    # Marker present: second run is a no-op.
    assert vault._ensure_backfill("tenant-a") is False
    # Even with the marker lost (restore/operator error), a re-run
    # re-stamps nothing: existing fence keeps its stamp, existing
    # real is never overwritten by a fence.
    conn = sqlite3.connect(str(fresh_db))
    conn.execute("DELETE FROM secret_vault_meta")
    conn.commit()
    conn.close()
    assert vault._ensure_backfill("tenant-a") is True
    assert _fields(client, CLEARED)["cleared_stamp"] == fence_stamp
    acct2 = _fields(client, "connector-cleared.gh.acct2")
    assert acct2["cleared_stamp"] == 12345
    assert acct2["cleared_kind"] == "real"


def test_backfill_not_triggered_without_connector_records(
        client, fresh_db):
    _put(client, "plain-secret", "fake-plain", agent_ids=[])
    _names(client)
    conn = sqlite3.connect(str(fresh_db))
    rows = conn.execute("SELECT key FROM secret_vault_meta").fetchall()
    conn.close()
    # No connector record -> backfill neither runs nor seals the
    # tenant, so a later legacy import is still fenced on contact.
    assert rows == []
    _put(client, CRED, _cred_value())
    conn = sqlite3.connect(str(fresh_db))
    rows = conn.execute("SELECT key FROM secret_vault_meta").fetchall()
    conn.close()
    assert len(rows) == 1


def test_detail_echoes_pair_never_key(client):
    _put(client, CRED, _cred_value())
    _put(client, TOMB, {"deleted": True, "label": "acct1"})
    detail = _detail(client, CRED)
    assert "fake-connector-key" not in json.dumps(detail)
    fields = detail["fields"]
    assert isinstance(fields["tomb_stamp"], int)
    assert fields["cleared_stamp"] is None
    assert fields["cleared_kind"] is None
    assert fields["pair_known"] is True
    tomb_fields = _fields(client, TOMB)
    assert tomb_fields["deleted"] is True
    assert tomb_fields["tomb_stamp"] == fields["tomb_stamp"]
    cleared_fields = _fields(client, CLEARED)
    # Known-null echoes explicit nulls, not absent keys.
    assert "cleared_stamp" in cleared_fields
    assert cleared_fields["cleared_stamp"] is None
    assert cleared_fields["pair_known"] is True


def test_pair_records_grants_expiry_and_agent_refusal(client):
    r = _put(client, TOMB, {"deleted": True}, agent_ids=["xuse"])
    assert r.status_code == 200, r.text
    assert r.json()["agent_ids"] == []  # forced, like hub-only
    assert client.get(f"/agent/secrets/{TOMB}",
                      headers=XUSE).status_code == 403
    r = client.put(f"/secrets/{TOMB}/grants", headers=TENANT,
                   json={"agent_ids": ["xuse"]})
    assert r.status_code == 400 and r.json()["detail"] == "managed_secret"
    r = client.put(f"/secrets/{CLEARED}/expiry", headers=TENANT,
                   json={"validity_days": 30})
    assert r.status_code == 400
    assert r.json()["detail"] == "managed_secret_expiry"
    r = _put(client, TOMB, {"deleted": True}, validity_days=30)
    assert r.status_code == 400
    assert r.json()["detail"] == "managed_secret_expiry"


def test_corrupt_cleared_fails_closed(client):
    _put(client, CRED, _cred_value())
    _plant(CLEARED, "not-json{{{", updated_at=LEGACY_AT)
    # Detail reads the pair as unknown, never known-null.
    pair = _fields(client, CRED)
    assert pair["pair_known"] is False
    assert pair["cleared_stamp"] is None
    # Writes that must judge the waterline refuse outright.
    r = _put(client, TOMB, {"deleted": True})
    assert r.status_code == 503, r.text
    assert TOMB not in _names(client)


def test_concurrent_fold_vs_tombstone_put(client):
    """Fold and a fresh disconnect racing: whichever transaction
    commits second re-reads the first's result, so the final pair
    is always consistent and the waterline never decreases."""
    from app import secret_vault as vault

    for i in range(10):
        suffix = f"gh.race{i}"
        cred = f"connector.{suffix}"
        tomb = f"connector-tombstone.{suffix}"
        cleared = f"connector-cleared.{suffix}"
        vault.put_secret("tenant-a", cred, json.dumps(_cred_value()))
        vault.put_secret("tenant-a", tomb,
                         json.dumps({"deleted": True, "label": "r"}))
        first_stamp = _fields(client, tomb)["tomb_stamp"]
        barrier = threading.Barrier(2)
        errors = []

        def fold():
            barrier.wait()
            try:
                vault.delete_secret("tenant-a", tomb)
            except Exception as exc:  # noqa: BLE001 - asserted below
                errors.append(exc)

        def disconnect():
            barrier.wait()
            try:
                vault.put_secret(
                    "tenant-a", tomb,
                    json.dumps({"deleted": True, "label": "r"}))
            except Exception as exc:  # noqa: BLE001 - asserted below
                errors.append(exc)

        threads = [threading.Thread(target=fold),
                   threading.Thread(target=disconnect)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert not errors
        cleared_fields = _fields(client, cleared)
        assert cleared_fields["cleared_stamp"] >= first_stamp
        assert cleared_fields["cleared_kind"] == "real"
        if tomb in _names(client):
            # Disconnect committed after the fold: its stamp is
            # strictly above the folded waterline.
            assert _fields(client, tomb)["tomb_stamp"] > \
                cleared_fields["cleared_stamp"]


def test_fence_rescue_delete_tombstone_converts_to_real(client):
    # Cell 9 end-to-end (server half): legacy credential fenced by
    # backfill, explicit re-save pushes credential stamp at/above
    # the fence, pipeline ClearTombstone = DELETE tombstone with
    # no tombstone row. Fold must convert fence -> real at the
    # same stamp (eff unchanged), not 404 forever.
    _plant(CRED, _cred_value())
    _names(client)  # backfill fences the legacy credential
    fence = _fields(client, CLEARED)
    assert fence["cleared_kind"] == "migrationFence"
    fence_stamp = fence["cleared_stamp"]
    # Explicit re-save (A2 Push): credential updated_at >= fence.
    assert _put(client, CRED, _cred_value()).status_code == 200
    pair = _fields(client, CRED)
    assert pair["cred_stamp"] >= fence_stamp
    assert pair["cleared_kind"] == "migrationFence"
    # ClearTombstone with tombstone absent: rescue fold succeeds.
    r = client.delete(f"/secrets/{TOMB}", headers=TENANT)
    assert r.status_code == 200, r.text
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == fence_stamp
    assert cleared["cleared_kind"] == "real"
    pair = _fields(client, CRED)
    assert pair["cleared_kind"] == "real"
    assert pair["pair_known"] is True
    # Converged: repeat Clear keeps the 404 contract, real stays.
    assert client.delete(f"/secrets/{TOMB}",
                         headers=TENANT).status_code == 404
    assert _fields(client, CLEARED)["cleared_kind"] == "real"


def test_fence_rescue_at_exact_credential_stamp(client):
    # B-TEST-3 boundary: design "at/above" -- cred_stamp ==
    # fence stamp must rescue (>=, not >). Plant the fence
    # exactly at cred_stamp; DELETE tombstone (absent) folds
    # fence -> real at the same stamp. Mutation >= -> > must
    # turn this red (404, fence preserved).
    _put(client, CRED, _cred_value())
    cred_stamp = _fields(client, CRED)["cred_stamp"]
    assert cred_stamp is not None
    r = _put(client, CLEARED, {"cleared_stamp": cred_stamp,
                               "cleared_kind": "migrationFence"})
    assert r.status_code == 200, r.text
    assert _fields(client, CLEARED)["cleared_kind"] == "migrationFence"
    r = client.delete(f"/secrets/{TOMB}", headers=TENANT)
    assert r.status_code == 200, r.text
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_kind"] == "real"
    assert cleared["cleared_stamp"] == cred_stamp


def test_fence_not_rescued_when_credential_older_than_fence(client):
    # Fence stamp ahead of the credential: no rescue, DELETE keeps
    # 404 and the fence is preserved (auto-sync stays fail-closed
    # until an explicit re-save actually lands above the fence).
    _put(client, CRED, _cred_value())
    future = int(time.time() * 1000) + 10 ** 9
    _put(client, CLEARED, {"cleared_stamp": future,
                           "cleared_kind": "migrationFence"})
    assert client.delete(f"/secrets/{TOMB}",
                         headers=TENANT).status_code == 404
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == future
    assert cleared["cleared_kind"] == "migrationFence"
    # PUT deleted=false with no asserted stamp also must not
    # upgrade a fence the credential has not caught up to.
    r = _put(client, TOMB, {"deleted": False})
    assert r.status_code == 200, r.text
    assert _fields(client, CLEARED)["cleared_kind"] == "migrationFence"


def test_fence_rescue_put_deleted_false_and_real_never_regresses(client):
    _put(client, CRED, _cred_value())
    _put(client, CLEARED, {"cleared_stamp": 4242,
                           "cleared_kind": "migrationFence",
                           "label": "acct1"})
    # Fold PUT (deleted=false, no incoming stamp) rescues too:
    # credential stamp (now) >= fence stamp.
    r = _put(client, TOMB, {"deleted": False})
    assert r.status_code == 200, r.text
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == 4242
    assert cleared["cleared_kind"] == "real"
    # Real never regresses to fence, even at a higher stamp.
    r = _put(client, CLEARED, {"cleared_stamp": 9999,
                               "cleared_kind": "migrationFence"})
    assert r.status_code == 409, r.text
    assert _fields(client, CLEARED)["cleared_kind"] == "real"


def test_fence_with_tombstone_present_folds_to_real(client):
    # L4: fence + tombstone coexist; DELETE hits the present
    # tombstone and folds to real at the tombstone stamp.
    _put(client, CRED, _cred_value())
    _put(client, CLEARED, {"cleared_stamp": 4242,
                           "cleared_kind": "migrationFence"})
    _put(client, TOMB, {"deleted": True, "label": "acct1"})
    tomb_stamp = _fields(client, TOMB)["tomb_stamp"]
    assert tomb_stamp > 4242
    r = client.delete(f"/secrets/{TOMB}", headers=TENANT)
    assert r.status_code == 200, r.text
    cleared = _fields(client, CLEARED)
    assert cleared["cleared_stamp"] == tomb_stamp
    assert cleared["cleared_kind"] == "real"
