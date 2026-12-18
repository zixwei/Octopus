"""Shared-memory write confirmation + undo chain -- variant matrix.

Mechanism rewritten for Octopus from the idea in
ldjx7/multi-agent-account-manager ("叠号", Apache-2.0): notes /
shared-memory writes need confirmation and can be undone. No code
was copied; this exercises Octopus's own three-layer memory store.

Matrix covered here:
- unconfirmed agent shared writes (create / edit / layer move /
  import, important or not) are invisible to other agents;
- reject: create -> rejected + invisible + idempotent + resubmit;
  edit/move/double-edit streak -> exact pre-submit state restored;
- confirm: effective + idempotent (no version bump, one journal
  confirm row, one audit row);
- undo: create / edit / delete, strict chain order (older op_id
  is 409), pending write blocks undo, nothing-to-undo is 409;
- permissions: agent confirm/reject 403, other-agent undo 403,
  agent undo of a tenant write 403, cross-tenant everything 404;
- audit + journal trace survive undo and delete; ops view carries
  no content.

Run:  python -m pytest tests/test_memory_confirm_undo.py -q
"""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-m1": {"agent_id": "m1", "tenant_id": "tenant-a"},
    "key-m2": {"agent_id": "m2", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
M1 = {"X-API-Key": "key-m1"}
M2 = {"X-API-Key": "key-m2"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "confirm_undo.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("m1", "m2"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"cu-{agent_id}")
    return c


def _add(c, headers, **body):
    body.setdefault("title", "标题")
    body.setdefault("content", "内容")
    r = c.post("/memories", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _confirm(c, mid):
    r = c.post(f"/memories/{mid}/confirm", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _ops(c, mid, headers=ADMIN):
    r = c.get(f"/memories/{mid}/ops", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["ops"]


def _audit(c, mid, headers=ADMIN):
    rows = c.get("/audit?limit=200", headers=headers).json()
    return [r for r in rows if r.get("target") == mid]


def test_unconfirmed_shared_writes_invisible(client):
    # Plain (non-important) agent shared create queues too.
    entry = _add(client, M1, title="普通共享", layer="shared")
    mid = entry["memory_id"]
    assert entry["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    titles = [m["title"] for m in
              client.get("/memories", headers=M2).json()["memories"]]
    assert "普通共享" not in titles
    # Author + tenant see the queue item.
    assert client.get(f"/memories/{mid}", headers=M1).status_code == 200
    assert client.get(f"/memories/{mid}", headers=ADMIN).status_code == 200
    _confirm(client, mid)
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    # Agent edit of the confirmed entry queues; new content and the
    # entry itself are hidden from other agents until re-confirm.
    r = client.patch(f"/memories/{mid}", json={"content": "改后"},
                     headers=M1)
    assert r.json()["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    _confirm(client, mid)
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["content"] == "改后"
    # Agent import into shared queues per item.
    r = client.post("/memories/import", headers=M1, json={
        "items": [{"title": "导入共享", "content": "导入内容"}],
        "layer": "shared"})
    assert r.json()["created"] == 1, r.text
    titles = [m["title"] for m in
              client.get("/memories", headers=M2).json()["memories"]]
    assert "导入共享" not in titles
    mine = [m for m in client.get("/memories", headers=M1).json()["memories"]
            if m["title"] == "导入共享"]
    assert mine and mine[0]["status"] == "pending"
    # Private agent writes never queue.
    priv = _add(client, M1, title="私有直达")
    assert priv["status"] == "active"
    # Tenant shared writes are effective at once.
    own = _add(client, ADMIN, title="主人共享", layer="shared")
    assert own["status"] == "active"
    assert client.get(f"/memories/{own['memory_id']}",
                      headers=M2).status_code == 200


def test_reject_create_then_resubmit(client):
    entry = _add(client, M1, title="会被拒", content="v1", layer="shared")
    mid = entry["memory_id"]
    r = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "rejected"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    # Author still sees the rejected item and can resubmit by editing.
    assert client.get(f"/memories/{mid}",
                      headers=M1).json()["status"] == "rejected"
    # Repeat reject is idempotent: same version, one reject op.
    again = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert again.status_code == 200
    assert again.json()["already_rejected"] is True
    assert again.json()["version"] == r.json()["version"]
    assert [op["kind"] for op in _ops(client, mid)].count("reject") == 1
    # Confirming a rejected entry is a conflict, not a resurrection.
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 409
    r = client.patch(f"/memories/{mid}", json={"content": "v2 改好"},
                     headers=M1)
    assert r.json()["status"] == "pending"
    _confirm(client, mid)
    got = client.get(f"/memories/{mid}", headers=M2)
    assert got.status_code == 200
    assert got.json()["content"] == "v2 改好"


def test_reject_edit_restores_confirmed_state(client):
    entry = _add(client, M1, title="定稿", content="确认版",
                 layer="shared")
    mid = entry["memory_id"]
    _confirm(client, mid)
    # Double edit while pending is one queue item; reject restores
    # the confirmed version, not an intermediate pending one.
    client.patch(f"/memories/{mid}", json={"content": "待确认一"},
                 headers=M1)
    client.patch(f"/memories/{mid}", json={"content": "待确认二"},
                 headers=M1)
    r = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert r.json()["content"] == "确认版"
    assert r.json()["confirmed_by"] == "tenant"
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["content"] == "确认版"
    # Rejecting an active entry is a conflict (undo is the tool).
    assert client.post(f"/memories/{mid}/reject",
                       headers=ADMIN).status_code == 409


def test_reject_layer_move_restores_private(client):
    entry = _add(client, M1, title="草稿", content="私有内容")
    mid = entry["memory_id"]
    r = client.patch(f"/memories/{mid}", json={"layer": "shared"},
                     headers=M1)
    assert r.json()["status"] == "pending"
    r = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert r.json()["layer"] == "private"
    assert r.json()["status"] == "active"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    assert client.get(f"/memories/{mid}",
                      headers=M1).json()["content"] == "私有内容"


def test_confirm_idempotent(client):
    entry = _add(client, M1, title="确认两次", layer="shared")
    mid = entry["memory_id"]
    first = _confirm(client, mid)
    second = client.post(f"/memories/{mid}/confirm", headers=ADMIN)
    assert second.status_code == 200
    assert second.json()["already_confirmed"] is True
    assert second.json()["version"] == first["version"]
    assert second.json()["confirmed_at"] == first["confirmed_at"]
    kinds = [op["kind"] for op in _ops(client, mid)]
    assert kinds == ["create", "confirm"]
    actions = [row["action"] for row in _audit(client, mid)]
    assert actions.count("memory.confirm") == 1


def test_undo_create_and_trace_survives(client):
    entry = _add(client, M1, title="撤销新建", content="先有后无",
                 layer="shared")
    mid = entry["memory_id"]
    _confirm(client, mid)
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    audit_before = _audit(client, mid)
    r = client.post(f"/memories/{mid}/undo", json={}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] is True
    for headers in (M1, M2, ADMIN):
        assert client.get(f"/memories/{mid}",
                          headers=headers).status_code == 404
    # Journal + audit traces survive the undo (and the delete).
    kinds = [op["kind"] for op in _ops(client, mid)]
    assert kinds == ["create", "confirm", "undo"]
    audit_after = _audit(client, mid)
    assert len(audit_after) == len(audit_before) + 1
    assert {row["action"] for row in audit_after} >= {
        "memory.create", "memory.confirm", "memory.undo"}
    # Nothing left to undo.
    assert client.post(f"/memories/{mid}/undo", json={},
                       headers=ADMIN).status_code == 409


def test_undo_edit_chain_order(client):
    entry = _add(client, M1, title="链式", content="第一版",
                 layer="shared")
    mid = entry["memory_id"]
    _confirm(client, mid)
    client.patch(f"/memories/{mid}", json={"content": "第二版"},
                 headers=M1)
    _confirm(client, mid)
    ops = _ops(client, mid)
    create_op = next(op for op in ops if op["kind"] == "create")
    # Naming an older op is out of chain order.
    r = client.post(f"/memories/{mid}/undo",
                    json={"op_id": create_op["op_id"]}, headers=M1)
    assert r.status_code == 409
    # Author undoes its own confirmed edit: back to first version,
    # still active/shared (pre-edit state, not pending).
    r = client.post(f"/memories/{mid}/undo", json={}, headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["content"] == "第一版"
    assert r.json()["status"] == "active"
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["content"] == "第一版"
    # Next undo in the chain targets the create.
    r = client.post(f"/memories/{mid}/undo", json={}, headers=M1)
    assert r.json()["deleted"] is True
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    kinds = [op["kind"] for op in _ops(client, mid)]
    assert kinds == ["create", "confirm", "update", "confirm",
                     "undo", "undo"]


def test_undo_delete_resurrects_with_revisions(client):
    entry = _add(client, M1, title="删后恢复", content="第一版",
                 layer="shared")
    mid = entry["memory_id"]
    _confirm(client, mid)
    client.patch(f"/memories/{mid}", json={"content": "第二版"},
                 headers=M1)
    _confirm(client, mid)
    # Agent deleting its own confirmed shared entry queues as a
    # pending delete -- no bypass around the confirmation gate.
    r = client.delete(f"/memories/{mid}", headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] is False and r.json()["pending"] is True
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    assert client.get(f"/memories/{mid}", headers=ADMIN).status_code == 200
    # Rejecting the pending delete restores the confirmed entry.
    r = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert r.json()["status"] == "active"
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["content"] == "第二版"
    # Delete again and confirm: now it is really gone.
    client.delete(f"/memories/{mid}", headers=M1)
    r = client.post(f"/memories/{mid}/confirm", headers=ADMIN)
    assert r.json()["deleted"] is True
    assert client.get(f"/memories/{mid}", headers=ADMIN).status_code == 404
    r = client.post(f"/memories/{mid}/undo", json={}, headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["content"] == "第二版"
    assert r.json()["status"] == "active"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M1).json()["revisions"]
    assert any(rev["content"] == "第一版" for rev in revs)


def test_undo_blocked_while_pending(client):
    entry = _add(client, M1, title="待确认挡撤销", content="v1",
                 layer="shared")
    mid = entry["memory_id"]
    # Nothing effective yet.
    assert client.post(f"/memories/{mid}/undo", json={},
                       headers=ADMIN).status_code == 409
    _confirm(client, mid)
    client.patch(f"/memories/{mid}", json={"content": "v2 待确认"},
                 headers=M1)
    assert client.post(f"/memories/{mid}/undo", json={},
                       headers=ADMIN).status_code == 409
    client.post(f"/memories/{mid}/reject", headers=ADMIN)
    r = client.post(f"/memories/{mid}/undo", json={}, headers=ADMIN)
    assert r.json()["deleted"] is True


def test_permissions(client):
    entry = _add(client, M1, title="权限", content="m1 的", layer="shared")
    mid = entry["memory_id"]
    # Agents cannot confirm or reject, not even their own write.
    assert client.post(f"/memories/{mid}/confirm",
                       headers=M1).status_code == 403
    assert client.post(f"/memories/{mid}/reject",
                       headers=M2).status_code == 403
    # Cross-tenant: 404 across the board, existence never leaks.
    for path in ("confirm", "reject", "undo"):
        assert client.post(f"/memories/{mid}/{path}", json={},
                           headers=ADMIN_B).status_code == 404
    assert client.get(f"/memories/{mid}/ops",
                      headers=ADMIN_B).status_code == 404
    _confirm(client, mid)
    # Another agent cannot undo or read the journal of m1's entry.
    assert client.post(f"/memories/{mid}/undo", json={},
                       headers=M2).status_code == 403
    assert client.get(f"/memories/{mid}/ops",
                      headers=M2).status_code == 403
    # Author reads its own journal; snapshots carry no content.
    ops = _ops(client, mid, headers=M1)
    assert ops and all("content" not in json.dumps(op) for op in ops)
    # Agent cannot undo a tenant write to its own entry.
    client.patch(f"/memories/{mid}", json={"content": "主人改的"},
                 headers=ADMIN)
    assert client.post(f"/memories/{mid}/undo", json={},
                       headers=M1).status_code == 403
    r = client.post(f"/memories/{mid}/undo", json={}, headers=ADMIN)
    assert r.json()["content"] == "m1 的"


def test_audit_records_submit_confirm_reject_undo(client):
    entry = _add(client, M1, title="审计", content="正文不进审计",
                 layer="shared", category="决定")
    mid = entry["memory_id"]
    client.patch(f"/memories/{mid}", json={"content": "改一版"},
                 headers=M1)
    client.post(f"/memories/{mid}/reject", headers=ADMIN)
    # Entry is gone after reject-of-create? No: reject restored the
    # pre-streak state (nothing) only for a create streak; here the
    # streak began at create, so it is rejected, then resubmitted.
    client.patch(f"/memories/{mid}", json={"content": "定稿版"},
                 headers=M1)
    _confirm(client, mid)
    client.post(f"/memories/{mid}/undo", json={}, headers=ADMIN)
    rows = _audit(client, mid)
    actions = [row["action"] for row in rows]
    for want in ("memory.create", "memory.update", "memory.reject",
                 "memory.confirm", "memory.undo"):
        assert want in actions, actions
    # Who/when/what-changed, never content.
    create_row = next(r for r in rows if r["action"] == "memory.create")
    detail = create_row["detail"]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["principal"]["agent_id"] == "m1"
    assert "content" in detail["changed_fields"]
    assert "正文不进审计" not in json.dumps(rows, ensure_ascii=False)
    assert all(row.get("created_at") for row in rows)


def test_old_db_status_check_migrates(tmp_path, monkeypatch):
    # A pre-card5 database: status CHECK without 'rejected', one
    # live row. init_db must rebuild in place, keep the row, and
    # accept rejected rows afterwards.
    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE memories (
            memory_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
            layer TEXT NOT NULL DEFAULT 'private',
            owner_agent_id TEXT, category TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL, content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '',
            author_kind TEXT NOT NULL DEFAULT 'tenant',
            author_agent_id TEXT, important INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'pending', 'archived')),
            task_id TEXT, verified_at TEXT NOT NULL, valid_until TEXT,
            confirmed_by TEXT, confirmed_at TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE memory_revisions (
            memory_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
            version INTEGER NOT NULL, layer TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('active', 'pending', 'archived')),
            category TEXT NOT NULL DEFAULT '', title TEXT NOT NULL,
            content TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
            editor_kind TEXT NOT NULL DEFAULT 'tenant',
            editor_agent_id TEXT, valid_until TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (memory_id, version));
        INSERT INTO memories VALUES (
            'old-1', 'tenant-a', 'shared', NULL, '', '旧条目', '旧内容',
            '', 'tenant', NULL, 0, 'active', NULL,
            '2026-12-01T00:00:00+00:00', NULL, 'tenant',
            '2026-12-01T00:00:00+00:00', 1,
            '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00');
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    row = storage.get_memory("old-1", "tenant-a")
    assert row["title"] == "旧条目" and row["status"] == "active"
    storage.update_memory_row("old-1", "tenant-a",
                              {"status": "rejected"})
    assert storage.get_memory("old-1", "tenant-a")["status"] == "rejected"
    # Journal table exists and is usable on the migrated database.
    assert storage.list_memory_ops("old-1", "tenant-a") == []


def test_retract_shared_and_import_update_queue(client):
    entry = _add(client, M1, title="撤回", content="共享版",
                 layer="shared")
    mid = entry["memory_id"]
    _confirm(client, mid)
    # Retracting shared -> private is a shared-touching write too:
    # pending until the tenant confirms the retraction.
    r = client.patch(f"/memories/{mid}", json={"layer": "private"},
                     headers=M1)
    assert r.json()["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    _confirm(client, mid)
    got = client.get(f"/memories/{mid}", headers=M1).json()
    assert got["layer"] == "private" and got["status"] == "active"
    # Agent import updating a confirmed shared entry queues the edit.
    entry2 = _add(client, M1, title="导入改", content="原版",
                  layer="shared")
    _confirm(client, entry2["memory_id"])
    r = client.post("/memories/import", headers=M1, json={
        "items": [{"memory_id": entry2["memory_id"], "title": "导入改",
                   "content": "导入新版", "layer": "shared"}],
        "layer": "shared"})
    assert r.json()["updated"] == 1, r.text
    assert client.get(f"/memories/{entry2['memory_id']}",
                      headers=M2).status_code == 404
    _confirm(client, entry2["memory_id"])
    assert client.get(f"/memories/{entry2['memory_id']}",
                      headers=M2).json()["content"] == "导入新版"


def test_undo_private_and_tenant_create_and_ops_after_delete(client):
    priv = _add(client, M1, title="私有撤销", content="自己的")
    r = client.post(f"/memories/{priv['memory_id']}/undo", json={},
                    headers=M1)
    assert r.json()["deleted"] is True
    # Author can still read the journal of the deleted entry;
    # another agent cannot (404, existence does not leak).
    kinds = [op["kind"] for op in
             _ops(client, priv["memory_id"], headers=M1)]
    assert kinds == ["create", "undo"]
    assert client.get(f"/memories/{priv['memory_id']}/ops",
                      headers=M2).status_code == 404
    own = _add(client, ADMIN, title="主人新建", layer="shared")
    r = client.post(f"/memories/{own['memory_id']}/undo", json={},
                    headers=ADMIN)
    assert r.json()["deleted"] is True
    assert client.get(f"/memories/{own['memory_id']}",
                      headers=M2).status_code == 404


# --- B1 variant matrix (wuse FAIL 6416889574) -----------------------
# verified_at is agent-writable; a verified_at-only edit on a
# confirmed shared entry must queue like any other shared write.

_BASE_VERIFIED = "2026-12-01T00:00:00+00:00"


def _confirmed_shared(c, title):
    entry = _add(c, M1, title=title, content="确认版", layer="shared",
                 verified_at=_BASE_VERIFIED)
    _confirm(c, entry["memory_id"])
    got = c.get(f"/memories/{entry['memory_id']}", headers=M2)
    assert got.status_code == 200
    assert got.json()["verified_at"] == _BASE_VERIFIED
    return entry["memory_id"]


@pytest.mark.parametrize("patch", [
    {"verified_at": "2030-01-01T00:00:00+00:00"},          # future
    {"verified_at": "1999-01-01T00:00:00+00:00"},          # backdate
    {"verified_at": None},                                  # -> now
    {"content": "确认版",                                   # noop content
     "verified_at": "2031-06-01T00:00:00+00:00"},
    {"content": "改后",                                     # sibling
     "verified_at": "2032-01-01T00:00:00+00:00"},
])
def test_verified_at_only_edit_queues(client, patch):
    mid = _confirmed_shared(client, "核实时间变体")
    r = client.patch(f"/memories/{mid}", json=patch, headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    # Journal decision for the queued edit is pending, not recorded.
    updates = [op for op in _ops(client, mid) if op["kind"] == "update"]
    assert updates and updates[-1]["decision"] == "pending"
    # Reject restores the pre-submit verified_at and confirmed state.
    r = client.post(f"/memories/{mid}/reject", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert r.json()["verified_at"] == _BASE_VERIFIED
    got = client.get(f"/memories/{mid}", headers=M2)
    assert got.status_code == 200
    assert got.json()["verified_at"] == _BASE_VERIFIED


@pytest.mark.parametrize("spelling", [
    "2026-12-01T00:00:00+00:00",
    "2026-12-01T00:00:00Z",
    "2026-12-01T08:00:00+08:00",
])
def test_verified_at_same_value_noop(client, spelling):
    mid = _confirmed_shared(client, "核实时间同值")
    r = client.patch(f"/memories/{mid}", json={"verified_at": spelling},
                     headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    got = client.get(f"/memories/{mid}", headers=M2)
    assert got.status_code == 200
    assert got.json()["verified_at"] == _BASE_VERIFIED


def test_verified_at_controls_unchanged(client):
    # Own pending entry: verified_at edit stays pending.
    entry = _add(client, M1, title="待确认条目", layer="shared",
                 verified_at=_BASE_VERIFIED)
    mid = entry["memory_id"]
    r = client.patch(f"/memories/{mid}",
                     json={"verified_at": "2030-01-01T00:00:00+00:00"},
                     headers=M1)
    assert r.json()["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    _confirm(client, mid)
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["verified_at"] == \
        "2030-01-01T00:00:00+00:00"
    # Tenant verified_at edit is effective at once.
    r = client.patch(f"/memories/{mid}",
                     json={"verified_at": "2029-05-05T00:00:00+00:00"},
                     headers=ADMIN)
    assert r.json()["status"] == "active"
    assert client.get(f"/memories/{mid}",
                      headers=M2).json()["verified_at"] == \
        "2029-05-05T00:00:00+00:00"
    # Private entry: agent verified_at edit never queues.
    priv = _add(client, M1, title="私有核实", verified_at=_BASE_VERIFIED)
    r = client.patch(f"/memories/{priv['memory_id']}",
                     json={"verified_at": "2030-01-01T00:00:00+00:00"},
                     headers=M1)
    assert r.json()["status"] == "active"
    # Import verified_at-only diff is skipped, entry untouched.
    mid2 = _confirmed_shared(client, "导入核实")
    r = client.post("/memories/import", headers=M1, json={
        "items": [{"memory_id": mid2, "title": "导入核实",
                   "content": "确认版", "layer": "shared",
                   "verified_at": "2033-01-01T00:00:00+00:00"}],
        "layer": "shared"})
    assert r.json()["skipped"] == 1, r.text
    got = client.get(f"/memories/{mid2}", headers=M2)
    assert got.status_code == 200
    assert got.json()["verified_at"] == _BASE_VERIFIED
