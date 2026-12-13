"""Secret vault (docs/secret-vault.md): encrypted storage, per-agent
grants, audit by name only.

All values here are fake test strings. The no-plaintext assertions scan
the raw database file bytes and the audit log for the fake value.
"""
import base64
import importlib.util
import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

TENANT = {"X-API-Key": "key-a"}
TENANT_B = {"X-API-Key": "key-b"}
XUSE = {"X-API-Key": "key-xuse"}
MUSE = {"X-API-Key": "key-muse"}
FAKE = "fake-test-secret-value-0123456789"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "vault.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({
            "key-xuse": {"agent_id": "xuse", "tenant_id": "tenant-a"},
            "key-muse": {"agent_id": "muse", "tenant_id": "tenant-a"},
        })),
    )
    # Master key from the file next to the DB (the embedded-Hub path),
    # never from a developer's real environment.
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
    for agent_id in ("xuse", "muse"):
        r = c.post("/agents", headers=TENANT, json={
            "agent_id": agent_id, "name": agent_id,
            "endpoint": f"http://{agent_id}"})
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id,
                    account_ref=f"test-subscription-{agent_id}")
    return c


def _put(client, name="demo-api-key", value=FAKE, agent_ids=("xuse",),
         headers=TENANT):
    body = {"name": name, "value": value}
    if agent_ids is not None:
        body["agent_ids"] = list(agent_ids)
    return client.post("/secrets", headers=headers, json=body)


def test_granted_agent_reads_others_get_403(client):
    r = _put(client)
    assert r.status_code == 200, r.text
    assert FAKE not in r.text  # write-only: never echoed back
    assert r.json()["agent_ids"] == ["xuse"]

    got = client.get("/agent/secrets/demo-api-key", headers=XUSE)
    assert got.status_code == 200, got.text
    assert got.json() == {"name": "demo-api-key", "value": FAKE}
    assert got.headers["cache-control"] == "no-store"

    # Registered + Active but not granted: 403, no value, and the same
    # answer as a secret that does not exist (no existence oracle).
    denied = client.get("/agent/secrets/demo-api-key", headers=MUSE)
    missing = client.get("/agent/secrets/no-such-secret", headers=MUSE)
    assert denied.status_code == missing.status_code == 403
    assert denied.json() == missing.json() == {"detail": "secret_not_granted"}
    assert FAKE not in denied.text

    # The tenant (owner) key manages but can never read a value back.
    assert client.get("/agent/secrets/demo-api-key",
                      headers=TENANT).status_code == 401
    # No credential at all.
    assert client.get("/agent/secrets/demo-api-key").status_code == 401
    # Agent keys cannot manage.
    assert _put(client, headers=XUSE).status_code == 403
    assert client.get("/secrets", headers=XUSE).status_code == 403
    assert client.delete("/secrets/demo-api-key",
                         headers=XUSE).status_code == 403


def test_list_shows_names_and_grants_never_values(client):
    _put(client)
    _put(client, name="other-key", value="fake-other-value",
         agent_ids=())
    listed = client.get("/secrets", headers=TENANT)
    assert listed.status_code == 200
    assert FAKE not in listed.text and "fake-other-value" not in listed.text
    by_name = {s["name"]: s for s in listed.json()}
    assert by_name["demo-api-key"]["agent_ids"] == ["xuse"]
    assert by_name["other-key"]["agent_ids"] == []
    assert "ciphertext" not in listed.text and "nonce" not in listed.text

    mine = client.get("/agent/secrets", headers=XUSE).json()
    assert [s["name"] for s in mine] == ["demo-api-key"]
    assert client.get("/agent/secrets", headers=MUSE).json() == []


def test_no_plaintext_in_database_or_audit(client, fresh_db):
    _put(client)
    client.get("/agent/secrets/demo-api-key", headers=XUSE)
    # Raw bytes of the DB and its WAL: ciphertext only.
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(fresh_db) + suffix)
        if path.exists():
            assert FAKE.encode() not in path.read_bytes(), suffix
    conn = sqlite3.connect(str(fresh_db))
    rows = conn.execute(
        "SELECT nonce, ciphertext, key_id FROM secrets").fetchall()
    assert len(rows) == 1
    assert all(FAKE not in col for col in rows[0])
    # Audit: who/when/which name, never the value.
    audit = client.get("/audit", headers=TENANT).json()
    assert FAKE not in json.dumps(audit)
    access = [e for e in audit if e["action"] == "secret.access"]
    assert len(access) == 1
    assert access[0]["target"] == "demo-api-key"
    assert access[0]["detail"]["principal"]["agent_id"] == "xuse"
    assert access[0]["created_at"]
    creates = [e for e in audit if e["action"] == "secret.create"]
    assert len(creates) == 1 and creates[0]["target"] == "demo-api-key"


def test_master_key_file_generated_0600(client, fresh_db):
    _put(client)
    key_file = fresh_db.parent / "secret-master.key"
    assert key_file.exists()
    if os.name == "posix":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    # The key itself is not in the database.
    raw_key = key_file.read_text().strip()
    assert raw_key.encode() not in Path(fresh_db).read_bytes()


def test_grants_replace_revoke_and_delete(client):
    _put(client, agent_ids=("xuse",))
    r = client.put("/secrets/demo-api-key/grants", headers=TENANT,
                   json={"agent_ids": ["muse"]})
    assert r.status_code == 200 and r.json()["agent_ids"] == ["muse"]
    assert client.get("/agent/secrets/demo-api-key",
                      headers=XUSE).status_code == 403
    assert client.get("/agent/secrets/demo-api-key",
                      headers=MUSE).status_code == 200
    # Granting an unknown agent is refused, grants unchanged.
    r = client.put("/secrets/demo-api-key/grants", headers=TENANT,
                   json={"agent_ids": ["ghost"]})
    assert r.status_code == 400 and r.json()["detail"] == "unknown_agent"
    assert client.get("/agent/secrets/demo-api-key",
                      headers=MUSE).status_code == 200
    # Delete removes the secret and its grants.
    assert client.delete("/secrets/demo-api-key",
                         headers=TENANT).status_code == 200
    assert client.get("/agent/secrets/demo-api-key",
                      headers=MUSE).status_code == 403
    assert client.get("/secrets", headers=TENANT).json() == []
    assert client.delete("/secrets/demo-api-key",
                         headers=TENANT).status_code == 404


def test_replace_value_keeps_grants_unless_given(client):
    _put(client)
    r = _put(client, value="fake-rotated-value", agent_ids=None)
    assert r.json()["created"] is False
    assert r.json()["agent_ids"] == ["xuse"]
    got = client.get("/agent/secrets/demo-api-key", headers=XUSE)
    assert got.json()["value"] == "fake-rotated-value"


def test_cross_tenant_isolation(client):
    _put(client)
    # Tenant B sees nothing and cannot delete or grant tenant A's secret.
    assert client.get("/secrets", headers=TENANT_B).json() == []
    assert client.delete("/secrets/demo-api-key",
                         headers=TENANT_B).status_code == 404
    assert client.put("/secrets/demo-api-key/grants", headers=TENANT_B,
                      json={"agent_ids": []}).status_code == 404
    # Same name in tenant B is a different secret (AAD binds tenant+name).
    _put(client, value="fake-tenant-b-value", agent_ids=(), headers=TENANT_B)
    got = client.get("/agent/secrets/demo-api-key", headers=XUSE)
    assert got.json()["value"] == FAKE


def test_validation_never_echoes_value(client):
    for body, detail in [
        ({"name": "bad name!", "value": FAKE}, "invalid_secret_name"),
        ({"name": "ok-name", "value": ""}, "invalid_secret_value"),
        ({"name": "ok-name", "value": 12345}, "invalid_secret_value"),
        ({"name": "ok-name", "value": "x" * (64 * 1024 + 1)},
         "secret_value_too_large"),
        ({"name": "ok-name", "value": FAKE, "agent_ids": ["ghost"]},
         "unknown_agent"),
    ]:
        r = client.post("/secrets", headers=TENANT, json=body)
        assert r.status_code in (400, 413), r.text
        assert r.json()["detail"] == detail
        assert FAKE not in r.text


def test_master_key_rotation(client, monkeypatch):
    _put(client)
    from app import secret_vault

    old_key = secret_vault.current_master_key()
    new_key = base64.urlsafe_b64encode(b"\x01" * 32).decode()
    monkeypatch.setenv("AI_FLEET_SECRET_MASTER_KEY", new_key)
    monkeypatch.setenv(
        "AI_FLEET_SECRET_MASTER_KEYS_OLD",
        base64.urlsafe_b64encode(old_key).decode())
    # Still readable via the old key before rotation.
    assert client.get("/agent/secrets/demo-api-key",
                      headers=XUSE).json()["value"] == FAKE
    r = client.post("/secrets/rotate", headers=TENANT)
    assert r.status_code == 200 and r.json() == {"rotated": 1, "failed": []}
    # After rotation the old key is no longer needed.
    monkeypatch.delenv("AI_FLEET_SECRET_MASTER_KEYS_OLD")
    assert client.get("/agent/secrets/demo-api-key",
                      headers=XUSE).json()["value"] == FAKE
    # And the old key alone can no longer decrypt it.
    monkeypatch.setenv(
        "AI_FLEET_SECRET_MASTER_KEY",
        base64.urlsafe_b64encode(old_key).decode())
    r = client.get("/agent/secrets/demo-api-key", headers=XUSE)
    assert r.status_code == 503
    assert r.json()["detail"] == "secret_decrypt_failed"
    assert FAKE not in r.text


def test_invalid_master_key_env_fails_closed(client, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SECRET_MASTER_KEY", "not-a-key")
    r = _put(client)
    assert r.status_code == 503
    assert r.json()["detail"] == "secret_vault_unavailable"
    assert FAKE not in r.text and "not-a-key" not in r.text


def _load_agent_connect():
    script = (Path(__file__).resolve().parents[1]
              / "scripts" / "agent_connect.py")
    spec = importlib.util.spec_from_file_location("agent_connect", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agent_connect_secrets_list_and_get(monkeypatch, capsys):
    mod = _load_agent_connect()
    calls = []

    def fake_request(method, path, body=None, hub=None, key=None):
        calls.append((method, path))
        if path == "/agent/secrets":
            return 200, [{"name": "demo-api-key",
                          "updated_at": "2026-12-13T00:00:00+00:00"}]
        if path == "/agent/secrets/demo-api-key":
            return 200, {"name": "demo-api-key", "value": FAKE}
        if path == "/agent/secrets/other-key":
            return 403, {"detail": "secret_not_granted"}
        raise AssertionError(path)

    monkeypatch.setattr(mod, "request", fake_request)

    class Args:
        json = False
        name = "demo-api-key"

    assert mod.cmd_secrets_list(Args()) == 0
    assert capsys.readouterr().out == "demo-api-key\n"

    assert mod.cmd_secrets_get(Args()) == 0
    out = capsys.readouterr()
    assert out.out == FAKE + "\n"  # stdout only, for the caller to capture
    assert out.err == ""

    Args.name = "other-key"
    assert mod.cmd_secrets_get(Args()) == 1
    out = capsys.readouterr()
    assert out.out == "" and "secret_not_granted" in out.err

    Args.name = "bad name!"
    assert mod.cmd_secrets_get(Args()) == 2
