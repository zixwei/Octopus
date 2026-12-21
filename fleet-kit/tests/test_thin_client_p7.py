"""P7 thin client (#x892lb): version/sync gates + import manifest.

Design cloud-slimming v2-v2.5 P7: strict semver >= 0.1.90 and sync
protocol >= 2 on sync writes (426 fail-closed, health exempt),
seven-category manifest with counts/sha256, idempotent re-import,
imported agents non-Active.
"""
import hashlib
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import thin_client as tc
from app.main import app

HEADERS = {"X-API-Key": "smoke-test-key"}
GATE = {"X-Octopus-Client-Version": "0.1.90", "X-Octopus-Sync-Protocol": "2"}
IMPORT_HEADERS = {**HEADERS, **GATE}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "p7.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield db_path


def _canon(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def make_package(categories=None, agents=None, source_tenant_id=None):
    categories = categories or {c: [] for c in tc.CATEGORIES}
    agents = agents or []
    manifest = {
        "categories": {
            c: {
                "schema_version": 1,
                "count": len(categories[c]),
                "sha256": hashlib.sha256(_canon(categories[c])).hexdigest(),
            }
            for c in tc.CATEGORIES
        },
        "package_sha256": hashlib.sha256(
            _canon({"agents": agents, "categories": categories})
        ).hexdigest(),
    }
    if source_tenant_id is not None:
        manifest["source_tenant_id"] = source_tenant_id
    return {"manifest": manifest,
            "payload": {"categories": categories, "agents": agents}}


def full_categories():
    categories = {c: [] for c in tc.CATEGORIES}
    categories["tasks"] = [{"id": "task-1", "title": "hello"}]
    categories["messages"] = [{"id": "msg-1", "body_hash": "d" * 64}]
    categories["files"] = [
        {"id": "file-1", "name": "a.txt", "sha256": "a" * 64},
        {"id": "file-2", "name": "a.txt", "sha256": "b" * 64},
    ]
    categories["memory"] = [
        {"id": "mem-1", "updated_at": "2026-01-01T00:00:00Z", "body": "one"},
        {"id": "mem-1", "updated_at": "2026-01-01T00:00:00Z", "body": "two"},
    ]
    categories["audit"] = [{"id": "audit-1", "hash": "c" * 64}]
    categories["scheduled_tasks"] = [{"id": "sched-1", "enabled": True}]
    categories["connectors"] = [
        {"id": "conn-1", "provider": "notion", "reference": "ref-1"}]
    return categories


# ------------------------------------------------------------ version gate

@pytest.mark.parametrize("raw,expected", [
    ("0.1.90", (0, 1, 90)),
    ("0.1.100", (0, 1, 100)),
    ("2147483647.0.0", (2147483647, 0, 0)),
])
def test_parse_client_version_valid(raw, expected):
    assert tc.parse_client_version(raw) == expected


@pytest.mark.parametrize("raw", [
    None, "", "v0.1.90", "0.1", "0.1.90.1", "0.1.90-beta", " 0.1.90",
    "0.1.90 ", "01.1.90", "0.01.90", "0.1.2147483648", "-1.0.0",
    "a.b.c", "0.1.+90", "0.1.90\n",
])
def test_parse_client_version_rejects_malformed(raw):
    assert tc.parse_client_version(raw) is None


@pytest.mark.parametrize("raw", [None, "", "01", "+2", "2.0", " 2", "2147483648"])
def test_parse_sync_protocol_rejects_malformed(raw):
    assert tc.parse_sync_protocol(raw) is None


def test_health_exempt_for_old_client():
    client = TestClient(app)
    r = client.get("/health", headers={"X-Octopus-Client-Version": "0.1.89"})
    assert r.status_code == 200


@pytest.mark.parametrize("version", [None, "0.1.89", "v0.1.90", "0.1.90-beta"])
def test_sync_write_old_or_bad_version_426(version):
    client = TestClient(app)
    headers = dict(HEADERS)
    headers["X-Octopus-Sync-Protocol"] = "2"
    if version is not None:
        headers["X-Octopus-Client-Version"] = version
    r = client.post("/import", json={}, headers=headers)
    assert r.status_code == 426, r.text
    body = r.json()
    assert body["error"] == "upgrade_required"
    assert body["min_client_version"] == "0.1.90"
    assert body["min_sync_protocol"] == 2


@pytest.mark.parametrize("version", ["0.1.90", "0.1.100", "1.0.0"])
def test_sync_write_current_version_passes_gate(version):
    client = TestClient(app)
    r = client.post("/import", json={}, headers={
        **HEADERS,
        "X-Octopus-Client-Version": version,
        "X-Octopus-Sync-Protocol": "2",
    })
    # Gate passed; package validation is what rejects the empty body.
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("protocol", [None, "0", "1", "x", "02"])
def test_sync_write_old_or_bad_protocol_426(protocol):
    client = TestClient(app)
    headers = {**HEADERS, "X-Octopus-Client-Version": "0.1.90"}
    if protocol is not None:
        headers["X-Octopus-Sync-Protocol"] = protocol
    r = client.post("/import", json={}, headers=headers)
    assert r.status_code == 426, r.text
    assert r.json()["detail"] == "sync_protocol_too_old"


@pytest.mark.parametrize("kind", sorted(tc.SYNC_KINDS))
def test_each_legacy_sync_kind_gated_on_any_write(kind):
    client = TestClient(app)
    r = client.post("/tasks", json={}, headers={
        **HEADERS,
        "X-Octopus-Sync-Kind": kind,
        "X-Octopus-Client-Version": "0.1.89",
        "X-Octopus-Sync-Protocol": "1",
    })
    assert r.status_code == 426, r.text


def test_unknown_sync_kind_rejected_not_exempt():
    client = TestClient(app)
    r = client.post("/tasks", json={}, headers={
        **IMPORT_HEADERS, "X-Octopus-Sync-Kind": "made_up_kind"})
    assert r.status_code == 426, r.text
    assert r.json()["detail"] == "unknown_sync_kind"


def test_shared_context_sync_current_shape_not_gated():
    # B-CI-SYNC: fingerprint sync is an authenticated read-delta.
    # No gate headers = current client shape, original semantics
    # (404 unknown chat, never 426). The 200 legal baseline is the
    # fingerprint suite (test_context_fingerprint_sync).
    client = TestClient(app)
    r = client.post("/group-chats/chat-1/shared-context/sync", json={},
                    headers=HEADERS)
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("extra", [
    {"X-Octopus-Client-Version": "0.1.89"},
    {"X-Octopus-Client-Version": "0.1.90"},  # partial: no protocol
    {"X-Octopus-Sync-Protocol": "1"},
    {"X-Octopus-Client-Version": "v0.1.90",
     "X-Octopus-Sync-Protocol": "2"},
    {"X-Octopus-Sync-Kind": "local_board_dual_write"},
])
def test_shared_context_sync_present_gate_headers_must_pass(extra):
    client = TestClient(app)
    r = client.post("/group-chats/chat-1/shared-context/sync", json={},
                    headers={**HEADERS, **extra})
    assert r.status_code == 426, r.text


def test_connector_secret_sync_writes_gated_console_not():
    # B-SYNC-ROUTE: connector namespace writes are the sync class;
    # console names keep original semantics without gate headers.
    client = TestClient(app)
    for method, path, body in [
        ("POST", "/secrets",
         {"name": "connector.notion.acct1", "value": "fake"}),
        ("POST", "/secrets",
         {"name": "connector-tombstone.notion.acct1", "value": "fake"}),
        ("DELETE", "/secrets/connector.notion.acct1", None),
        ("DELETE", "/secrets/connector%2Enotion.acct1", None),
        ("PUT", "/secrets/connector.notion.acct1/grants",
         {"agent_ids": []}),
        ("PUT", "/secrets/connector.notion.acct1/expiry",
         {"validity_days": None}),
        ("POST", "/secrets/rotate", {}),
    ]:
        r = client.request(method, path, json=body, headers=HEADERS)
        assert r.status_code == 426, (method, path, r.text)
    # Console shape: ordinary name, no gate headers, original 200.
    r = client.post("/secrets", headers=HEADERS,
                    json={"name": "console-demo", "value": "fake"})
    assert r.status_code == 200, r.text
    r = client.delete("/secrets/console-demo", headers=HEADERS)
    assert r.status_code == 200, r.text
    # Current client shape: gate headers pass into business logic.
    r = client.post("/secrets", headers=IMPORT_HEADERS,
                    json={"name": "connector.notion.acct1",
                          "value": "fake"})
    assert r.status_code == 200, r.text


def test_gate_426_records_no_empty_hold_route():
    # B-CI-LABEL: gate short-circuit must not leave a '' hold key.
    from app.storage import pool

    pool._reset_for_tests()
    try:
        client = TestClient(app)
        r = client.post("/import", json={}, headers=HEADERS)
        assert r.status_code == 426, r.text
        pool._record_hold("", 1.0)
        assert "" not in pool._hold_stats
        assert "(background)" in pool._hold_stats
    finally:
        pool._reset_for_tests()


def test_normal_agent_write_not_gated():
    client = TestClient(app)
    r = client.post("/agents", json={
        "agent_id": "agent-a", "name": "A", "endpoint": "",
        "capabilities": []}, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Pending"


# ------------------------------------------------------------------ import

def test_first_import_counts_mapping_and_agent_pending(fresh_db):
    client = TestClient(app)
    agents = [{"agent_id": "imported-1", "name": "Imported",
               "status": "Active", "capabilities": ["review"]}]
    body = make_package(full_categories(), agents)
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["status"] == "imported"
    assert result["counts"] == {
        "tasks": 1, "messages": 1, "files": 2, "memory": 2, "audit": 1,
        "scheduled_tasks": 1, "connectors": 1}
    assert result["package_sha256"] == body["manifest"]["package_sha256"]
    mapping = result["id_mapping"]
    assert mapping["tasks"][0]["original_id"] == "task-1"
    assert mapping["tasks"][0]["local_id"] != "task-1"
    assert mapping["files"][1]["status"] == "new_version"
    assert [e["status"] for e in mapping["memory"]] == ["manual_conflict"] * 2
    assert mapping["audit"][0]["local_id"] == "c" * 64
    assert mapping["scheduled_tasks"][0]["status"] == "disabled"
    assert mapping["connectors"][0]["status"] == "reference_only"
    # Imported agent is non-Active even though the package said Active.
    assert result["agents"] == [{
        "agent_id": "imported-1", "status": "imported_pending",
        "agent_status": "Pending"}]
    listed = client.get("/agents", headers=HEADERS).json()
    assert [a["status"] for a in listed if a["agent_id"] == "imported-1"] \
        == ["Pending"]
    # Import event is in the cloud audit chain, linked to the package.
    assert client.get("/audit/verify", headers=HEADERS).json()["ok"] is True
    conn = sqlite3.connect(str(fresh_db))
    try:
        assert conn.execute(
            "SELECT audit_recorded FROM thin_imports").fetchone()[0] == 1
    finally:
        conn.close()


def test_second_import_idempotent(fresh_db):
    client = TestClient(app)
    agents = [{"agent_id": "imported-1", "name": "Imported"}]
    body = make_package(full_categories(), agents)
    first = client.post("/import", json=body, headers=IMPORT_HEADERS).json()
    conn = sqlite3.connect(str(fresh_db))
    try:
        items_before = conn.execute(
            "SELECT COUNT(*) FROM thin_import_items").fetchone()[0]
    finally:
        conn.close()
    second = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert second.status_code == 200, second.text
    result = second.json()
    assert result["status"] == "already_imported"
    assert result["counts"] == first["counts"]
    assert result["id_mapping"] == first["id_mapping"]
    conn = sqlite3.connect(str(fresh_db))
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM thin_import_items").fetchone()[0] \
            == items_before
        assert conn.execute(
            "SELECT COUNT(*) FROM agents WHERE agent_id = 'imported-1'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_count_mismatch_aborts_with_no_rows(fresh_db):
    client = TestClient(app)
    body = make_package(full_categories(),
                        [{"agent_id": "imported-1", "name": "Imported"}])
    body["manifest"]["categories"]["tasks"]["count"] = 99
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "count_mismatch:tasks"
    assert client.get("/agents", headers=HEADERS).json() == []


def test_sha256_mismatch_aborts():
    client = TestClient(app)
    body = make_package(full_categories())
    body["payload"]["categories"]["tasks"][0]["title"] = "tampered"
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "sha256_mismatch:tasks"


@pytest.mark.parametrize("mutate,code", [
    (lambda b: b["manifest"]["categories"].pop("memory"),
     "category_set_mismatch"),
    (lambda b: b["payload"]["categories"].update(extra=[]),
     "category_set_mismatch"),
    (lambda b: b["manifest"]["categories"]["tasks"].update(
        schema_version="1"), "bad_schema_version:tasks"),
    (lambda b: b["manifest"]["categories"]["tasks"].update(
        schema_version=True), "bad_schema_version:tasks"),
    (lambda b: b["manifest"].update(package_sha256="0" * 64),
     "package_sha256_mismatch"),
])
def test_manifest_shape_rejections(mutate, code):
    client = TestClient(app)
    body = make_package(full_categories())
    mutate(body)
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == code


def test_plaintext_connector_secret_rejected():
    client = TestClient(app)
    categories = full_categories()
    categories["connectors"] = [
        {"id": "conn-1", "provider": "notion", "client_secret": "shh"}]
    body = make_package(categories)
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "plaintext_secret_in_package"


def _secret_key_spellings(words):
    camel = words[0] + "".join(w.capitalize() for w in words[1:])
    return {
        camel, "_".join(words), "-".join(words), ".".join(words),
        " ".join(words), "_".join(words).upper(),
        camel[0].upper() + camel[1:],
    }


@pytest.mark.parametrize("words", [
    ("api", "key"), ("access", "token"), ("refresh", "token"),
    ("bearer", "token"), ("secret", "value"), ("client", "secret"),
    ("private", "key"), ("agent", "key"), ("connect", "code"),
    ("password",), ("bearer",), ("secret",), ("token",),
])
def test_secret_scan_normalization_matrix(words):
    # B-SECRET-SCAN: every spelling of a credential name, in
    # connectors items, agents, nesting and arrays, is refused.
    for spelling in _secret_key_spellings(words):
        for place in ("connectors", "agents", "nested", "array"):
            categories = full_categories()
            agents = [{"agent_id": "imported-1", "name": "Imported"}]
            if place == "connectors":
                categories["connectors"] = [
                    {"id": "conn-1", spelling: "shh"}]
            elif place == "agents":
                agents[0][spelling] = "shh"
            elif place == "nested":
                categories["connectors"] = [
                    {"id": "conn-1", "meta": {spelling: "shh"}}]
            else:
                categories["connectors"] = [
                    {"id": "conn-1", "items": [{spelling: "shh"}]}]
            with pytest.raises(tc.ThinClientError) as exc:
                tc.validate_package(
                    make_package(categories, agents), tenant_id="default")
            assert exc.value.code == "plaintext_secret_in_package", \
                (spelling, place)


@pytest.mark.parametrize("key", [
    "myApiKey", "x-api-key", "apiKey2", "oldAccessToken",
    "bearerTokenValue", "APIKey", "theClientSecret",
])
def test_secret_scan_prefixed_sibling_shapes_rejected(key):
    categories = full_categories()
    categories["connectors"] = [{"id": "conn-1", key: "shh"}]
    with pytest.raises(tc.ThinClientError) as exc:
        tc.validate_package(make_package(categories), tenant_id="default")
    assert exc.value.code == "plaintext_secret_in_package"


@pytest.mark.parametrize("key", [
    "api_key_id", "token_fingerprint", "secret_name", "token_count",
])
def test_secret_scan_reference_shapes_pass(key):
    categories = full_categories()
    categories["connectors"] = [{"id": "conn-1", key: "ref-1"}]
    tc.validate_package(make_package(categories), tenant_id="default")


def test_secret_scan_harmless_keys_and_empty_values_pass():
    categories = full_categories()
    categories["connectors"] = [{
        "id": "conn-1", "provider": "notion", "reference": "ref-1",
        "apiKey": "", "accessToken": None, "note": "rotate monthly"}]
    package = tc.validate_package(
        make_package(categories), tenant_id="default")
    assert package["counts"]["connectors"] == 1


@pytest.mark.parametrize("agents", [
    [{"agent_id": "a1", "name": "A"}, {"agent_id": "a1", "name": "B"}],
    [{"agent_id": "a1", "name": "A"}, {"agent_id": " a1 ", "name": "B"}],
])
def test_duplicate_agent_id_rejected(agents):
    # B-AGENT-DUP: no silent drop of the later entry.
    with pytest.raises(tc.ThinClientError) as exc:
        tc.validate_package(make_package(agents=agents),
                            tenant_id="default")
    assert exc.value.code == "duplicate_agent_id"


def test_case_variant_agent_ids_are_distinct():
    # agents.agent_id TEXT PRIMARY KEY (BINARY): A1 != a1.
    package = tc.validate_package(make_package(agents=[
        {"agent_id": "a1", "name": "A"},
        {"agent_id": "A1", "name": "B"}]), tenant_id="default")
    assert [a["agent_id"] for a in package["agents"]] == ["a1", "A1"]


def test_source_tenant_mismatch_rejected():
    client = TestClient(app)
    body = make_package(full_categories(), source_tenant_id="other-tenant")
    r = client.post("/import", json=body, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "tenant_mismatch"


def test_import_auth_shapes():
    # B-TEST-AUTH: invalid credential 401, valid Active agent key
    # overreach 403, tenant key passes auth into validation.
    client = TestClient(app)
    r = client.post("/import", json=make_package(),
                    headers={**GATE, "X-API-Key": "not-a-real-key"})
    assert r.status_code == 401, r.text

    code = client.post("/connect-codes", headers=HEADERS, json={
        "agent_id": "agent-a", "name": "A"}).json()["code"]
    agent_key = client.post(
        "/connect/redeem", json={"code": code}).json()["agent_key"]
    r = client.post("/import", json=make_package(),
                    headers={**GATE, "X-API-Key": agent_key})
    assert r.status_code == 403, r.text

    r = client.post("/import", json={}, headers=IMPORT_HEADERS)
    assert r.status_code == 422, r.text
