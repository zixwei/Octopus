"""Tenant isolation matrix (#a132nv, design v2.3/v2.4).

Pins, on the surfaces that exist on main:
- scope enum exact set, out-of-enum rejected, over-scope 403;
- tenant only from auth: ?tenant_id= rejected 400 on every route,
  budgets path cross-tenant unified 404;
- cross-tenant read/list/search/export/import/files/secrets/bulk/
  cache/Blob/audit/events all refuse or filter, own tenant positive;
- import package tenant mismatch 404, same-tenant import positive
  (restore/import matrix; no top-level /import, restore, or
  signed-URL endpoint exists yet -- registry pin below keeps
  POST /import from landing without auth, P1 restore positive pin
  binds when restore lands);
- role epoch stale rejected (kernel; session wiring is P2);
- endpoint kill switch closes one endpoint, others keep serving;
- architecture pins: every route has an auth dependency or is in
  the explicit allowlist, every table has tenant_id or is in the
  explicit parent-scoped allowlist. Deleting a predicate/allowlist
  entry or adding an unscoped route/table turns these red.

Run: python -m pytest tests/test_tenant_isolation_a132nv.py -q
"""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage, tenant_isolation as ti
from app.identity.keyhash import hash_key_map

ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
MARK = "a132nv-secret-marker"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "isolation.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({
        "key-agent-a": {"agent_id": "agent-a", "tenant_id": "tenant-a"},
    })))
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD",
                ti.DISABLED_ROUTES_ENV):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(config, "FILES_DIR", str(tmp_path / "files"))
    storage.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id, key in (("agent-a", "key-a"), ("agent-b", "key-b")):
        headers = ADMIN if key == "key-a" else ADMIN_B
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=headers)
        assert r.status_code == 200, r.text
        admit_agent(c, key, agent_id, account_ref=f"iso-{agent_id}")
    return c


def _seed(client):
    """One object per surface in tenant-a. Returns ids."""
    r = client.post("/tasks", json={"agent_id": "agent-a",
                                    "title": f"task {MARK}"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    r = client.post("/memories", json={"title": f"mem {MARK}",
                                       "content": "body",
                                       "layer": "shared",
                                       "source": "test"}, headers=ADMIN)
    assert r.status_code in (200, 201), r.text
    memory_id = r.json()["memory_id"]
    client.post(f"/memories/{memory_id}/confirm", headers=ADMIN)
    r = client.post("/files", params={"name": f"{MARK}.txt"},
                    content=b"blob-bytes",
                    headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 201, r.text
    file_id = r.json()["file_id"]
    r = client.post("/secrets", json={"name": "iso-secret",
                                      "value": "fake-iso-value",
                                      "agent_ids": ["agent-a"]},
                    headers=ADMIN)
    assert r.status_code in (200, 201), r.text
    r = client.post("/group-chats", json={
        "name": f"chat {MARK}", "agent_ids": ["agent-a"],
        "client_idempotency_key": "iso-chat-1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    chat_id = r.json()["chat_id"]
    return {"task_id": task_id, "memory_id": memory_id,
            "file_id": file_id, "chat_id": chat_id}


# --- kernel: scope enum / context / epoch / package tenant -----------

def test_scope_enum_exact_and_out_of_enum_rejected():
    assert ti.SCOPES == {
        "read", "write", "delete", "list", "search", "export",
        "import", "sse.subscribe", "audit.read", "files.read",
        "files.write", "secrets.read", "secrets.write", "oauth.bind",
        "oauth.unbind", "admin"}
    assert ti.validate_scopes(["read", "files.read"]) == {
        "read", "files.read"}
    with pytest.raises(ValueError):
        ti.validate_scopes(["read", "root"])
    with pytest.raises(ValueError):
        ti.TenantContext("tenant-a", scopes=["everything"])


def test_context_required_and_scope_and_epoch():
    with pytest.raises(ti.TenantIsolationError):
        ti.require_context(None)
    ctx = ti.TenantContext("tenant-a", agent_id="agent-a",
                           scopes=["read"], role_epoch=3)
    ti.require_scope(ctx, "read")
    with pytest.raises(ti.TenantIsolationError) as exc:
        ti.require_scope(ctx, "secrets.read")
    assert exc.value.status == 403
    ti.check_epoch(ctx, 3)
    with pytest.raises(ti.TenantIsolationError) as exc:
        ti.check_epoch(ctx, 4)  # demoted since issuance
    assert exc.value.status == 401


def test_slug_or_uuid_whitelist():
    assert ti.valid_slug_or_uuid("tenant-a")
    assert ti.valid_slug_or_uuid("123e4567-e89b-12d3-a456-426614174000")
    for bad in ("", "Tenant_A", "-a", "a--b", "a" * 33, "a/b", None, 7):
        assert not ti.valid_slug_or_uuid(bad), bad


def test_package_tenant_mismatch_is_404():
    ctx = ti.TenantContext("tenant-a")
    ti.check_package_tenant(ctx, "tenant-a")
    ti.check_package_tenant(ctx, None)
    with pytest.raises(ti.TenantIsolationError) as exc:
        ti.check_package_tenant(ctx, "tenant-b")
    assert exc.value.status == 404


# --- HTTP matrix ------------------------------------------------------

def test_tenant_id_query_param_rejected_everywhere(client):
    _seed(client)
    for path in ("/tasks", "/memories", "/files", "/secrets",
                 "/search?q=x", "/group-chats", "/audit", "/events"):
        sep = "&" if "?" in path else "?"
        r = client.get(f"{path}{sep}tenant_id=tenant-b", headers=ADMIN)
        assert r.status_code == 400, (path, r.text)
        assert r.json()["detail"] == "tenant_id_not_allowed"
    # Own tenant named in the parameter is still rejected (no trust).
    r = client.get("/tasks?tenant_id=tenant-a", headers=ADMIN)
    assert r.status_code == 400


def test_cross_tenant_read_list_search_export(client):
    ids = _seed(client)
    # Read: unified 404, never 403.
    for path in (f"/tasks/{ids['task_id']}",
                 f"/memories/{ids['memory_id']}",
                 f"/files/{ids['file_id']}",
                 f"/files/{ids['file_id']}/download",
                 f"/group-chats/{ids['chat_id']}",
                 "/secrets/iso-secret",
                 "/agents/agent-a",
                 "/budgets/tenant-a",
                 "/budgets/tenant-a/events"):
        r = client.get(path, headers=ADMIN_B)
        assert r.status_code == 404, (path, r.status_code, r.text)
    # List/search/export/audit/events: filtered, marker never leaks.
    for path in ("/tasks", "/memories", "/files", "/secrets",
                 "/group-chats", "/agents", "/audit", "/events",
                 "/memories/export", f"/search?q={MARK}"):
        r = client.get(path, headers=ADMIN_B)
        assert r.status_code == 200, (path, r.text)
        if path.startswith("/search"):
            # Query is echoed back (caller's own input); results empty.
            assert r.json()["results"] == []
            assert all(v == 0 for v in r.json()["counts"].values())
            continue
        assert MARK not in r.text, path
        if path == "/audit":
            # Tenant-b's own denial entries may name the target it
            # itself supplied; no entry may belong to tenant-a.
            assert all(e.get("actor") != "tenant-a" for e in r.json())
        else:
            assert "iso-secret" not in r.text, path
    # Positive: own tenant sees its objects.
    assert client.get(f"/tasks/{ids['task_id']}",
                      headers=ADMIN).status_code == 200
    assert MARK in client.get("/memories/export", headers=ADMIN).text
    assert client.get("/budgets/tenant-a", headers=ADMIN).status_code == 200


def test_cross_tenant_write_delete_bulk(client):
    ids = _seed(client)
    # Write/delete attempts from tenant-b: 404 and no mutation.
    assert client.delete(f"/tasks/{ids['task_id']}",
                         headers=ADMIN_B).status_code == 404
    assert client.delete(f"/memories/{ids['memory_id']}",
                         headers=ADMIN_B).status_code == 404
    assert client.delete(f"/files/{ids['file_id']}",
                         headers=ADMIN_B).status_code == 404
    assert client.delete("/secrets/iso-secret",
                         headers=ADMIN_B).status_code == 404
    assert client.patch(f"/memories/{ids['memory_id']}",
                        json={"title": "hijack"},
                        headers=ADMIN_B).status_code == 404
    # Bulk only acts on the caller's tenant, item by item.
    r = client.post("/tasks/batch-delete",
                    json={"task_ids": [ids["task_id"]]}, headers=ADMIN_B)
    assert r.status_code == 200, r.text
    r = client.post("/tasks/batch-archive",
                    json={"task_ids": [ids["task_id"]]}, headers=ADMIN_B)
    assert r.status_code == 200, r.text
    # Tenant-a data unchanged after every attempt.
    assert client.get(f"/tasks/{ids['task_id']}",
                      headers=ADMIN).status_code == 200
    assert client.get(f"/files/{ids['file_id']}/download",
                      headers=ADMIN).content == b"blob-bytes"
    assert client.get("/secrets/iso-secret",
                      headers=ADMIN).status_code == 200


def test_import_package_tenant_mismatch_and_positive(client):
    _seed(client)
    exported = client.get("/memories/export", headers=ADMIN).json()
    # Tenant-b importing tenant-a's package (named tenant) -> 404,
    # and nothing lands in tenant-b.
    r = client.post("/memories/import",
                    json={**exported, "tenant_id": "tenant-a"},
                    headers=ADMIN_B)
    assert r.status_code == 404, r.text
    assert MARK not in client.get("/memories/export",
                                  headers=ADMIN_B).text
    # Same-tenant import is the positive pin (idempotent re-import).
    r = client.post("/memories/import",
                    json={**exported, "tenant_id": "tenant-a"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text


def test_cache_and_blob_bound_to_tenant(client):
    ids = _seed(client)
    # Warm tenant-a's group-list cache, then tenant-b must not hit it.
    assert MARK in client.get("/group-chats", headers=ADMIN).text
    assert MARK not in client.get("/group-chats", headers=ADMIN_B).text
    assert MARK in client.get("/group-chats", headers=ADMIN).text
    # Blob bytes resolve only under the owning tenant.
    assert client.get(f"/files/{ids['file_id']}/download",
                      headers=ADMIN_B).status_code == 404


def test_kill_switch_closes_one_endpoint(client, monkeypatch):
    _seed(client)
    monkeypatch.setenv(ti.DISABLED_ROUTES_ENV, "GET /tasks")
    assert client.get("/tasks", headers=ADMIN).status_code == 503
    assert client.get("/memories", headers=ADMIN).status_code == 200
    monkeypatch.delenv(ti.DISABLED_ROUTES_ENV)
    assert client.get("/tasks", headers=ADMIN).status_code == 200


# --- architecture pins ------------------------------------------------

def test_route_registry_every_route_authenticated_or_allowlisted(client):
    from app.main import app

    seen = set()
    offenders = []
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        for method in methods - {"HEAD", "OPTIONS"}:
            seen.add((method, path))
            dependant = getattr(route, "dependant", None)
            deps = getattr(dependant, "dependencies", []) if dependant else []
            if deps:
                continue
            if (method, path) not in ti.ROUTES_WITHOUT_AUTH_DEPENDENCY:
                offenders.append((method, path))
    assert offenders == [], (
        "routes without auth dependency or allowlist entry: "
        f"{offenders}")
    # Cross-card reference: POST /import (P2 registry enumeration)
    # must never exist without auth; absent today is recorded, not
    # silently assumed.
    for required in ti.REQUIRED_FUTURE_TENANT_ROUTES:
        if required in seen:
            assert required not in ti.ROUTES_WITHOUT_AUTH_DEPENDENCY


def test_csp_report_public_with_cookie_other_writes_still_csrf(
        client, monkeypatch):
    # P1 (#szsi4m) x isolation registry, B-TEST discriminating pins:
    # a REAL logged-in session (invalid cookie already 204'd before
    # the exemption, so it cannot pin it). Deleting the exact
    # exemption turns (a)/(b)/(c) red; widening it to a prefix
    # turns the sibling pins red (403 -> 404).
    from app.main import _csp_report_store, app

    assert ("POST", "/csp-report") in ti.ROUTES_WITHOUT_AUTH_DEPENDENCY
    monkeypatch.setenv("OCTOPUS_ALLOWED_HOSTS", "hub.example")
    origin = {"Origin": "https://hub.example", "Host": "hub.example"}
    login_client = TestClient(app, base_url="https://hub.example")
    r = login_client.post("/auth/session", headers={
        "X-API-Key": "key-a", "X-Octopus-CSRF": "bootstrap", **origin})
    assert r.status_code == 200, r.text
    token = r.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    cookie = {"Cookie": f"__Host-octopus_session={token}"}
    bare = TestClient(app, base_url="https://hub.example")
    legacy = {"csp-report": {
        "document-uri": "https://hub.example/app",
        "violated-directive": "script-src",
        "disposition": "report", "status-code": 200}}
    # (a) valid session, no CSRF headers: 204 + accepted increments.
    before = _csp_report_store.accepted
    r = bare.post("/csp-report", headers=cookie, json=legacy)
    assert r.status_code == 204, r.text
    assert _csp_report_store.accepted == before + 1
    # Query string does not defeat the exact path match.
    r = bare.post("/csp-report?x=1", headers=cookie, json=legacy)
    assert r.status_code == 204, r.text
    # (b) Reporting-API array shape, same valid session.
    r = bare.post("/csp-report", headers=cookie, json=[{
        "type": "csp-violation", "body": {
            "document-uri": "https://hub.example/",
            "effective-directive": "img-src",
            "disposition": "enforce", "status-code": 200}}])
    assert r.status_code == 204, r.text
    # (c) duplicate session-cookie entries (ambiguous shape).
    dup = {"Cookie": f"__Host-octopus_session={token}; "
                     f"__Host-octopus_session={token}"}
    r = bare.post("/csp-report", headers=dup, json=legacy)
    assert r.status_code == 204, r.text
    # Endpoint honors no credentials: valid session + API key 204.
    r = bare.post("/csp-report", json=legacy,
                  headers={**cookie, "X-API-Key": "key-a"})
    assert r.status_code == 204, r.text
    # Siblings / real writes: exact refusal, never via exemption.
    for path, body in (("/csp-report2", legacy),
                       ("/csp-report/extra", legacy),
                       ("/tasks", {"title": "x",
                                   "assignee": "agent-a"})):
        r = bare.post(path, headers=cookie, json=body)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["detail"] == "csrf_check_failed", (path, r.text)


def test_table_registry_every_table_tenant_scoped_or_allowlisted(fresh_db):
    conn = sqlite3.connect(str(fresh_db))
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")]
        offenders = []
        for table in tables:
            cols = {row[1] for row in conn.execute(
                f"PRAGMA table_info({table})")}
            if "tenant_id" not in cols \
                    and table not in ti.TABLES_WITHOUT_TENANT_ID:
                offenders.append(table)
    finally:
        conn.close()
    assert offenders == [], (
        "tables without tenant_id or allowlist entry: "
        f"{offenders}")


def test_agent_key_scope_issuance_and_enforcement(client):
    # Out-of-enum scope at key creation is refused.
    r = client.post("/connect-codes", json={
        "agent_id": "scoped-agent", "scopes": ["read", "root"]},
        headers=ADMIN)
    assert r.status_code == 400, r.text
    # Read-only scoped key: read passes, write and secrets are 403.
    r = client.post("/connect-codes", json={
        "agent_id": "scoped-agent", "name": "Scoped",
        "scopes": ["read", "list"]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = client.post("/connect/redeem", json={"code": r.json()["code"]})
    assert r.status_code == 200, r.text
    scoped = {"X-API-Key": r.json()["agent_key"]}
    assert client.get("/tasks", headers=scoped).status_code == 200
    assert client.post("/tasks", json={"agent_id": "agent-a",
                                       "title": "nope"},
                       headers=scoped).status_code == 403
    assert client.get("/agent/secrets", headers=scoped).status_code == 403
    assert client.get("/search?q=x", headers=scoped).status_code == 403
    assert client.delete("/tasks/whatever",
                         headers=scoped).status_code == 403


def test_composite_tenant_index_and_orphan_fail_closed(fresh_db):
    conn = sqlite3.connect(str(fresh_db))
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            info = conn.execute(f"PRAGMA table_info({table})").fetchall()
            cols = {row[1] for row in info}
            pk = [row[1] for row in info if row[5]]
            if "tenant_id" not in cols or not pk \
                    or "tenant_id" in pk:
                continue
            indexes = [row[1] for row in conn.execute(
                f"PRAGMA index_list({table})")]
            assert f"idx_tenant_pk_{table}" in indexes, table
        # Orphan row: boot must fail closed, not serve tenant-less data.
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, "
            "status, created_at, updated_at) VALUES "
            "('orphan-1', '', 'agent-a', 'x', 'pending', 't', 't')")
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(RuntimeError, match="orphan"):
        storage.init_db()


def test_operator_system_scope_is_audited(client, monkeypatch):
    from app.identity.keyhash import hash_key

    _seed(client)
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY",
                       hash_key("operator-test-key-0123456789"))
    r = client.put("/budgets/tenant-a/limit",
                   json={"limit_cents": 100000},
                   headers={"X-API-Key": "operator-test-key-0123456789"})
    assert r.status_code == 200, r.text
    entries = client.get("/audit", headers=ADMIN).json()
    assert any(e.get("action") == "system_scope.access"
               for e in entries), entries[:3]
    with pytest.raises(ti.TenantIsolationError):
        ti.SystemScope("")


# --- wuse FAIL round: B-IMPORT / B-SCOPE-LIST / B-SCOPE-LEGACY /
# --- B-KILL-TEMPLATE + L-PARAM / L-ORPHAN ---------------------------

def _scoped_key(client, agent_id, scopes):
    r = client.post("/connect-codes", json={
        "agent_id": agent_id, "name": agent_id, "scopes": scopes},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    r = client.post("/connect/redeem", json={"code": r.json()["code"]})
    assert r.status_code == 200, r.text
    return {"X-API-Key": r.json()["agent_key"]}


def test_import_real_export_shape_cross_tenant_404(client):
    ids = _seed(client)
    exported = client.get("/memories/export", headers=ADMIN).json()
    # Real export shape is stamped, top level and per item.
    assert exported["tenant_id"] == "tenant-a"
    assert exported["items"]
    assert all(i["tenant_id"] == "tenant-a" for i in exported["items"])

    def b_import(payload):
        r = client.post("/memories/import", json=payload, headers=ADMIN_B)
        assert r.status_code == 404, r.text
        assert MARK not in client.get(
            "/memories/export", headers=ADMIN_B).text

    b_import(exported)  # as exported, no hand-added stamp
    b_import({k: v for k, v in exported.items() if k != "tenant_id"})
    b_import({"items": exported["items"], "layer": "shared"})
    b_import({"markdown": exported["markdown"], "layer": "shared"})
    # Stamps stripped everywhere: memory_id ownership still refuses.
    stripped = [{k: v for k, v in i.items() if k != "tenant_id"}
                for i in exported["items"]]
    b_import({"items": stripped, "layer": "shared"})
    b_import({"items": [{"memory_id": ids["memory_id"], "title": "x",
                         "content": "y"}], "layer": "shared"})
    # Nested / per-item / malformed stamps all 404.
    b_import({"package": {"tenant_id": "tenant-a"},
              "items": [{"title": "x", "content": "y"}]})
    b_import({"items": [{"title": "x", "content": "y",
                         "meta": {"tenant_id": "tenant-a"}}]})
    for stamp in (7, ["tenant-a"], {"t": "tenant-a"}, "", "  ", None):
        b_import({"tenant_id": stamp,
                  "items": [{"title": "x", "content": "y"}]})
    # Same-tenant restore of the real export: positive.
    r = client.post("/memories/import", json=exported, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = client.post("/memories/import",
                    json={"markdown": exported["markdown"],
                          "layer": "shared"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    # Legacy authored shapes (no stamp, no memory_id / plain
    # markdown) still import into the caller's own tenant.
    r = client.post("/memories/import", headers=ADMIN_B, json={
        "items": [{"title": "handwritten", "content": "mine"}],
        "layer": "shared"})
    assert r.status_code == 200 and r.json()["created"] == 1, r.text
    r = client.post("/memories/import", headers=ADMIN_B, json={
        "markdown": "# Notes\n\nplain body\n", "layer": "shared"})
    assert r.status_code == 200 and r.json()["created"] == 1, r.text


def test_scope_list_vs_read_split(client):
    ids = _seed(client)
    read_only = _scoped_key(client, "read-only-agent", ["read"])
    list_only = _scoped_key(client, "list-only-agent", ["list"])
    for path in ("/tasks", "/memories", "/group-chats", "/agents",
                 "/tasks/counts", "/approvals/counts"):
        assert client.get(path, headers=read_only).status_code == 403, path
        assert client.get(path, headers=list_only).status_code == 200, path
    # Sub-resource collections classify list too (scope 403 fires
    # before any participant/visibility check in the handler).
    for path in (f"/tasks/{ids['task_id']}/messages",
                 f"/tasks/{ids['task_id']}/timeline",
                 f"/memories/{ids['memory_id']}/revisions",
                 f"/group-chats/{ids['chat_id']}/collab-runs"):
        assert client.get(path, headers=read_only).status_code == 403, path
    # Single-object reads: read passes the scope gate (handler
    # visibility may still 404 a non-participant agent), list-only
    # is scope-403.
    for path in (f"/tasks/{ids['task_id']}",
                 f"/memories/{ids['memory_id']}",
                 f"/group-chats/{ids['chat_id']}", "/agents/agent-a"):
        r = client.get(path, headers=read_only)
        assert r.status_code != 403, (path, r.text)
        assert client.get(path, headers=list_only).status_code == 403, path
    assert client.get(f"/memories/{ids['memory_id']}",
                      headers=read_only).status_code == 200
    assert client.get("/agents/agent-a",
                      headers=read_only).status_code == 200
    # A parameter value cannot impersonate a special surface: the
    # template, not the raw path, classifies.
    assert ti.required_scope(
        "GET", "/memories/export", "/memories/{memory_id}") == "read"
    assert ti.required_scope("GET", "/tasks", "/tasks") == "list"
    assert ti.required_scope(
        "GET", "/tasks/counts", "/tasks/counts") == "list"
    assert ti.required_scope(
        "POST", "/tasks/batch-delete", "/tasks/batch-delete") == "delete"


def test_scope_classification_registry_pin(client):
    from app.main import app

    get_templates = set()
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        if "GET" in methods:
            get_templates.add(getattr(route, "path", ""))
    # Every static-ending GET template is either list-classified or
    # in the explicit read-exception table -- a new collection
    # surface cannot silently inherit read.
    for template in get_templates:
        scope = ti.required_scope("GET", template, template)
        assert scope in ti.SCOPES, template
        last = template.rsplit("/", 1)[-1]
        if not last.startswith("{") \
                and template not in ti.READ_STATIC_GET_TEMPLATES \
                and scope == "read":
            raise AssertionError(
                f"static GET template classified read: {template}")
    # The exception table names only real routes (no stale entries
    # masking a renamed collection).
    stale = ti.READ_STATIC_GET_TEMPLATES - get_templates - {
        "/app", "/app/", "/app/icon.svg", "/manifest.json", "/sw.js"}
    assert stale == set(), stale


def test_legacy_agent_key_bound_to_default_scopes(client):
    _seed(client)
    legacy = {"X-API-Key": "key-agent-a"}  # env key, scopes=None
    # Default-set surfaces keep working exactly as before.
    assert client.get("/agent/secrets", headers=legacy).status_code == 200
    assert client.get("/tasks", headers=legacy).status_code == 200
    r = client.post("/tasks", json={"agent_id": "agent-a",
                                    "title": "legacy write"},
                    headers=legacy)
    assert r.status_code == 200, r.text
    # Admin surface: refused, as before.
    assert client.post("/connect-codes", json={"agent_id": "x"},
                       headers=legacy).status_code == 403
    # The None hole itself is closed at the scope layer: legacy is
    # checked against the default set (admin out, secrets.read in),
    # and an explicit empty set grants nothing.
    auth = {"tenant_id": "tenant-a", "agent_id": "agent-a",
            "auth_kind": "agent", "scopes": None}
    ti.check_agent_scope(auth, "GET", "/agent/secrets", "/agent/secrets")
    with pytest.raises(ti.TenantIsolationError) as exc:
        ti.check_agent_scope(
            auth, "POST", "/connect-codes", "/connect-codes")
    assert exc.value.status == 403
    auth["scopes"] = []
    with pytest.raises(ti.TenantIsolationError):
        ti.check_agent_scope(auth, "GET", "/tasks", "/tasks")


def test_kill_switch_template_and_lowercase_method(client, monkeypatch):
    ids = _seed(client)
    monkeypatch.setenv(ti.DISABLED_ROUTES_ENV, "GET /tasks/{task_id}")
    assert client.get(f"/tasks/{ids['task_id']}",
                      headers=ADMIN).status_code == 503
    assert client.get("/tasks", headers=ADMIN).status_code == 200
    assert client.get("/memories", headers=ADMIN).status_code == 200
    monkeypatch.setenv(ti.DISABLED_ROUTES_ENV, "get /tasks")
    assert client.get("/tasks", headers=ADMIN).status_code == 503
    # Raw-path and trailing-slash forms keep working; several
    # entries coexist; a malformed entry never 500s or matches.
    monkeypatch.setenv(
        ti.DISABLED_ROUTES_ENV,
        f"GET /tasks/{ids['task_id']}, GET /memories/, nonsense")
    assert client.get(f"/tasks/{ids['task_id']}",
                      headers=ADMIN).status_code == 503
    assert client.get("/memories", headers=ADMIN).status_code == 503
    assert client.get("/agents", headers=ADMIN).status_code == 200
    monkeypatch.delenv(ti.DISABLED_ROUTES_ENV)
    assert client.get("/tasks", headers=ADMIN).status_code == 200


def test_tenant_id_param_case_and_blank_forms_rejected(client):
    _seed(client)
    for query in ("TENANT_ID=tenant-b", "Tenant_Id=tenant-a",
                  "tenant_id", "tenant_id=", "tenant%5Fid=tenant-b"):
        r = client.get(f"/tasks?{query}", headers=ADMIN)
        assert r.status_code == 400, query
    # Legal baseline: the word as a value, or a different key.
    assert client.get("/tasks?q=tenant_id",
                      headers=ADMIN).status_code == 200
    assert client.get("/search?q=tenant_id",
                      headers=ADMIN).status_code == 200
    assert client.get("/tasks?tenant_ids=tenant-b",
                      headers=ADMIN).status_code == 200


def test_orphan_whitespace_tenant_refuses_boot(fresh_db):
    conn = sqlite3.connect(str(fresh_db))
    try:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, "
            "status, created_at, updated_at) VALUES "
            "('orphan-ws', '  ', 'agent-a', 'x', 'pending', 't', 't')")
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(RuntimeError, match="orphan"):
        storage.init_db()
