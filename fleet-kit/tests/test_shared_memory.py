"""Shared memory library -- Hub-side acceptance (docs/shared-memory.md).

- three layers: shared (explicit only, whole tenant reads), private
  (the default, owner agent only -- another agent gets 404, never 403),
  ephemeral (per task, archived/destroyed at task end);
- anti-pollution: writes are signed with source + verified_at,
  every agent write touching the shared layer waits pending
  (invisible to other agents) until the tenant confirms or
  rejects it, only the author (or tenant) edits/deletes, every
  update snapshots a revision and rollback restores it, and
  effective writes undo in chain order from the write journal
  (variant matrix in test_memory_confirm_undo.py);
- anti-staleness: valid_until expiry is marked and sorted last, never
  silently deleted;
- privacy: credential-shaped content is refused (secrets belong in
  the vault); cross-tenant ids are 404.

Run:  python -m pytest tests/test_shared_memory.py -q
"""
import json
import os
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
    db_path = tmp_path / "shared_memory.db"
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
        admit_agent(c, "key-a", agent_id, account_ref=f"memory-{agent_id}")
    return c


def _add(c, headers, **body):
    body.setdefault("title", "标题")
    body.setdefault("content", "内容")
    return c.post("/memories", json=body, headers=headers)


def _confirm(c, memory_id):
    r = c.post(f"/memories/{memory_id}/confirm", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def test_default_layer_is_private_and_isolated(client):
    r = _add(client, M1, title="m1 私人笔记")
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["layer"] == "private"
    assert entry["author_agent_id"] == "m1"
    assert entry["status"] == "active"
    mid = entry["memory_id"]
    # Owner reads it; the other agent gets 404 (never 403) and an
    # empty list; the tenant (the user) manages everything.
    assert client.get(f"/memories/{mid}", headers=M1).status_code == 200
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    titles = [m["title"] for m in
              client.get("/memories", headers=M2).json()["memories"]]
    assert "m1 私人笔记" not in titles
    assert client.get(f"/memories/{mid}", headers=ADMIN).status_code == 200
    # Cross-tenant is 404 too.
    assert client.get(f"/memories/{mid}", headers=ADMIN_B).status_code == 404


def test_shared_layer_is_explicit_and_tenant_wide(client):
    r = _add(client, M1, title="分工", content="xuse 管 Octopus",
             layer="shared", category="分工", source="主人令")
    assert r.status_code == 201, r.text
    entry = r.json()
    # Agent shared writes queue as pending (not just important
    # ones); tenant-wide only after the tenant confirms.
    assert entry["layer"] == "shared" and entry["status"] == "pending"
    assert entry["source"] == "主人令" and entry["verified_at"]
    assert client.get(f"/memories/{entry['memory_id']}",
                      headers=M2).status_code == 404
    _confirm(client, entry["memory_id"])
    got = client.get(f"/memories/{entry['memory_id']}", headers=M2)
    assert got.status_code == 200
    assert got.json()["author_agent_id"] == "m1"
    assert got.json()["status"] == "active"


def test_important_shared_write_waits_for_tenant_confirm(client):
    r = _add(client, M1, title="重要决定", layer="shared", important=True)
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["status"] == "pending"
    mid = entry["memory_id"]
    # Invisible to other agents until confirmed; author + tenant see it.
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    assert client.get(f"/memories/{mid}", headers=M1).status_code == 200
    # An agent cannot confirm its own important decision.
    assert client.post(f"/memories/{mid}/confirm",
                       headers=M1).status_code == 403
    r = client.post(f"/memories/{mid}/confirm", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert r.json()["confirmed_by"] == "tenant"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    # The user's own important write needs no confirmation round.
    r = _add(client, ADMIN, title="主人决定", layer="shared", important=True)
    assert r.json()["status"] == "active"


def test_only_author_edits_and_rollback_restores(client):
    entry = _add(client, M1, title="v1 标题", content="第一版",
                 layer="shared").json()
    mid = entry["memory_id"]
    _confirm(client, mid)
    r = client.patch(f"/memories/{mid}", json={"content": "别人改的"},
                     headers=M2)
    assert r.status_code == 403
    r = client.patch(f"/memories/{mid}", json={"content": "第二版"},
                     headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    # The edit queues as pending; confirm before others can read
    # the entry or its confirmed-era revisions.
    assert r.json()["status"] == "pending"
    _confirm(client, mid)
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M2).json()["revisions"]
    assert [rev["version"] for rev in revs] == [1]
    assert revs[0]["content"] == "第一版"
    r = client.post(f"/memories/{mid}/rollback", json={"version": 1},
                    headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["content"] == "第一版"
    assert r.json()["version"] == 3
    assert r.json()["status"] == "pending"


def test_expiry_marked_and_sorted_last(client):
    _add(client, ADMIN, title="旧事实", layer="shared",
         valid_until="2020-01-01T00:00:00Z")
    _add(client, ADMIN, title="新事实", layer="shared")
    entries = client.get("/memories", headers=M2).json()["memories"]
    by_title = {m["title"]: m for m in entries}
    assert by_title["旧事实"]["expired"] is True
    assert by_title["新事实"]["expired"] is False
    assert entries[-1]["title"] == "旧事实"


def test_ephemeral_archive_and_destroy(client):
    r = _add(client, M1, title="任务上下文", layer="ephemeral")
    assert r.status_code == 400  # task_id required
    entry = _add(client, M1, title="任务上下文", layer="ephemeral",
                 task_id="T-1").json()
    mid = entry["memory_id"]
    # Another agent neither sees it nor archives it away.
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    r = client.post("/memories/archive-task", json={"task_id": "T-1"},
                    headers=M2)
    assert r.json()["archived"] == 0
    r = client.post("/memories/archive-task", json={"task_id": "T-1"},
                    headers=M1)
    assert r.json()["archived"] == 1
    entries = client.get("/memories", headers=M1).json()["memories"]
    assert all(m["memory_id"] != mid for m in entries)
    entries = client.get("/memories?include_archived=true",
                         headers=M1).json()["memories"]
    assert any(m["memory_id"] == mid and m["status"] == "archived"
               for m in entries)
    # Destroy removes it outright.
    entry2 = _add(client, M1, title="一次性", layer="ephemeral",
                  task_id="T-2").json()
    r = client.post("/memories/archive-task",
                    json={"task_id": "T-2", "destroy": True}, headers=M1)
    assert r.json()["destroyed"] == 1
    assert client.get(f"/memories/{entry2['memory_id']}",
                      headers=M1).status_code == 404


def test_secret_shaped_content_refused(client):
    r = _add(client, M1, title="别存这个",
             content="key is sk-abcdefghijklmnopqrstuvwxyz0123456789",
             layer="shared")
    assert r.status_code == 400
    assert "密钥库" in r.json()["detail"]


def test_share_is_explicit_move(client):
    entry = _add(client, M1, title="先私有").json()
    mid = entry["memory_id"]
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    r = client.patch(f"/memories/{mid}", json={"layer": "shared"},
                     headers=M1)
    assert r.status_code == 200, r.text
    # Sharing is a shared-layer write: pending until confirmed.
    assert r.json()["status"] == "pending"
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    _confirm(client, mid)
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200


def test_important_shared_edit_and_rollback_back_to_pending(client):
    entry = _add(client, M1, title="重要决定", content="无害版",
                 layer="shared", important=True).json()
    mid = entry["memory_id"]
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 200
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    # Editing after confirmation goes back to pending, confirmation
    # cleared, other agents lose sight until re-confirmed.
    r = client.patch(f"/memories/{mid}", json={"content": "换掉的内容"},
                     headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    assert r.json()["confirmed_by"] is None
    assert r.json()["confirmed_at"] is None
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 200
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    # Retract to private, then rollback to the shared version: also
    # pending again, not straight to active.
    r = client.patch(f"/memories/{mid}", json={"layer": "private"},
                     headers=M1)
    assert r.status_code == 200, r.text
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M1).json()["revisions"]
    shared_rev = [rev for rev in revs if rev["layer"] == "shared"][-1]
    r = client.post(f"/memories/{mid}/rollback",
                    json={"version": shared_rev["version"]}, headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["layer"] == "shared"
    assert r.json()["status"] == "pending"
    assert r.json()["confirmed_by"] is None
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 404
    # The tenant's own edit of an important shared entry stays active.
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 200
    r = client.patch(f"/memories/{mid}", json={"content": "主人改的"},
                     headers=ADMIN)
    assert r.json()["status"] == "active"


def test_private_era_revisions_hidden_after_sharing(client):
    entry = _add(client, M1, title="草稿", content="私有第一版").json()
    mid = entry["memory_id"]
    client.patch(f"/memories/{mid}", json={"content": "私有第二版"},
                 headers=M1)
    client.patch(f"/memories/{mid}", json={"layer": "shared"}, headers=M1)
    _confirm(client, mid)
    # Other agents see the shared current version but none of the
    # private-era revision contents.
    assert client.get(f"/memories/{mid}", headers=M2).status_code == 200
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M2).json()["revisions"]
    assert all(rev["layer"] == "shared" for rev in revs)
    assert all("私有" not in rev["content"] for rev in revs)
    # Author and tenant still see the full history.
    own = client.get(f"/memories/{mid}/revisions",
                     headers=M1).json()["revisions"]
    assert any(rev["content"] == "私有第一版" for rev in own)
    full = client.get(f"/memories/{mid}/revisions",
                      headers=ADMIN).json()["revisions"]
    assert any(rev["content"] == "私有第一版" for rev in full)


def test_pending_era_revisions_hidden_after_confirm(client):
    # v1 is written pending (important + shared by an agent), edited
    # to a harmless v2 while still pending, then confirmed. The
    # never-confirmed v1 must not leak to other agents through the
    # revision history.
    entry = _add(client, M1, title="重要决定", content="未确认的v1内容",
                 layer="shared", important=True).json()
    mid = entry["memory_id"]
    assert entry["status"] == "pending"
    r = client.patch(f"/memories/{mid}", json={"content": "无害v2"},
                     headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 200
    assert client.get(f"/memories/{mid}", headers=M2).json()["content"] \
        == "无害v2"
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M2).json()["revisions"]
    assert all("未确认" not in rev["content"] for rev in revs)
    assert all(rev["layer"] == "shared" and rev["status"] == "active"
               for rev in revs)
    # Author and tenant still see the pending-era snapshot, marked
    # with the status it held.
    own = client.get(f"/memories/{mid}/revisions",
                     headers=M1).json()["revisions"]
    pending_rev = [rev for rev in own if rev["content"] == "未确认的v1内容"]
    assert len(pending_rev) == 1
    assert pending_rev[0]["status"] == "pending"
    full = client.get(f"/memories/{mid}/revisions",
                      headers=ADMIN).json()["revisions"]
    assert any(rev["content"] == "未确认的v1内容" for rev in full)
    # A confirmed-era revision stays visible to other agents: edit
    # after confirm (back to pending), confirm again, and the
    # previously confirmed v2 snapshot is shared+active history.
    client.patch(f"/memories/{mid}", json={"content": "v3"}, headers=M1)
    assert client.post(f"/memories/{mid}/confirm",
                       headers=ADMIN).status_code == 200
    revs = client.get(f"/memories/{mid}/revisions",
                      headers=M2).json()["revisions"]
    assert any(rev["content"] == "无害v2" for rev in revs)
    assert all("未确认" not in rev["content"] for rev in revs)


def test_secret_shaped_category_and_task_id_refused(client):
    fake = "sk-abcdefghijklmnopqrstuvwxyz0123456789"
    r = _add(client, M1, title="分类藏密钥", category=fake, layer="shared")
    assert r.status_code == 400
    r = _add(client, M1, title="任务号藏密钥", layer="ephemeral",
             task_id=fake)
    assert r.status_code == 400
    entry = _add(client, M1, title="正常条目", layer="shared").json()
    r = client.patch(f"/memories/{entry['memory_id']}",
                     json={"category": fake}, headers=M1)
    assert r.status_code == 400


def test_bulk_import_markdown_idempotent_and_export(client):
    md = "# 舰队记忆\n\n总则内容\n\n## 分工\n\nxuse 管 Octopus\n\n## 决定\n\n先 Windows\n"
    r = client.post("/memories/import", headers=ADMIN, json={
        "markdown": md, "title": "舰队记忆", "layer": "shared",
        "category": "导入", "source": "GitHub AI-Fleet-memories"})
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 3, "updated": 0, "skipped": 0,
                        "errors": [], "total": 3}
    # Re-import identical: all skipped, no duplicates.
    r = client.post("/memories/import", headers=ADMIN, json={
        "markdown": md, "title": "舰队记忆", "layer": "shared"})
    assert r.json()["skipped"] == 3 and r.json()["created"] == 0
    # Changed section updates in place.
    r = client.post("/memories/import", headers=ADMIN, json={
        "items": [{"title": "分工", "content": "xuse 管 Octopus, wuse 复核"}],
        "layer": "shared"})
    assert r.json()["updated"] == 1
    listed = client.get("/memories?layer=shared", headers=M2).json()["memories"]
    assert len(listed) == 3
    # Export round-trips.
    exp = client.get("/memories/export?layer=shared", headers=ADMIN).json()
    assert exp["total"] == 3
    assert "## 分工" in exp["markdown"]
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": exp["items"], "layer": "shared"})
    assert r.json()["skipped"] == 3


def test_bulk_import_per_item_errors_not_fatal(client):
    r = client.post("/memories/import", headers=M1, json={
        "layer": "shared",
        "items": [{"title": "好条目", "content": "ok"},
                  {"title": "", "content": "no title"},
                  {"title": "坏条目", "content": ""}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 1 and len(body["errors"]) == 2
    r = client.post("/memories/import", headers=M1, json={"items": []})
    assert r.status_code == 400


def test_export_markdown_round_trips_verbatim(client):
    # F1: heading-shaped content, fenced headings, an unclosed fence,
    # the marker line itself, an already-escaped heading and a title
    # newline must survive export -> re-import byte for byte, both
    # into the same library (all skipped, nothing truncated) and
    # into an emptied one (recreated identical).
    samples = [
        {"title": "含节", "content": "开头\n\n## 内容里的节\n\n节正文",
         "category": "决定", "source": "主人令"},
        {"title": "围栏", "content": "代码:\n\n```\n## 围栏注释\n```\n\n完"},
        {"title": "未闭合", "content": "```\n## 围栏里没闭合"},
        {"title": "标记行",
         "content": "<!-- octopus-memory-entry -->\n\\## 已转义标题"},
        {"title": "# 井号标题", "content": "标题以井号开头"},
        {"title": "标题\n换行", "content": "正文",
         "valid_until": "2027-01-01T00:00:00+00:00"},
        {"title": "反斜杠空格",
         "content": "\\ ## x\n\\ <!-- octopus-memory-entry -->"},
    ]
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": samples, "layer": "shared"})
    assert r.json()["created"] == len(samples), r.text
    exp = client.get("/memories/export?layer=shared", headers=ADMIN).json()
    assert exp["total"] == len(samples)
    # Same library: every entry recognised identical, none truncated
    # or duplicated.
    r = client.post("/memories/import", headers=ADMIN,
                    json={"markdown": exp["markdown"], "layer": "shared"})
    assert r.json() == {"created": 0, "updated": 0,
                        "skipped": len(samples), "errors": [],
                        "total": len(samples)}, r.text
    # Emptied library: recreated verbatim, fields included.
    for m in exp["items"]:
        listed = client.get("/memories?layer=shared",
                            headers=ADMIN).json()["memories"]
        mid = next(x["memory_id"] for x in listed
                   if x["title"] == m["title"])
        assert client.delete(f"/memories/{mid}",
                             headers=ADMIN).status_code == 200
    r = client.post("/memories/import", headers=ADMIN,
                    json={"markdown": exp["markdown"], "layer": "shared"})
    assert r.json()["created"] == len(samples), r.text
    back = {m["title"]: m for m in client.get(
        "/memories/export?layer=shared", headers=ADMIN).json()["items"]}
    for want in samples:
        got = back[want["title"]]
        assert got["content"] == want["content"]
        assert got["category"] == want.get("category", "")
        assert got["source"] == want.get("source", "")
        assert got["valid_until"] == want.get("valid_until")


def test_import_field_only_changes_are_not_skipped(client):
    # F2: category/source/valid_until/important changes land even
    # when the content is unchanged; unmentioned fields are kept.
    base = {"title": "字段", "content": "正文", "category": "旧类",
            "source": "旧源"}
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": [base], "layer": "shared"})
    assert r.json()["created"] == 1
    changed = dict(base, category="新类", source="新源",
                   valid_until="2027-06-01T00:00:00+00:00",
                   important=True)
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": [changed], "layer": "shared"})
    assert r.json()["updated"] == 1 and r.json()["skipped"] == 0, r.text
    got = client.get("/memories/export?layer=shared",
                     headers=ADMIN).json()["items"][0]
    assert got["category"] == "新类" and got["source"] == "新源"
    assert got["valid_until"] == "2027-06-01T00:00:00+00:00"
    assert got["important"] is True
    # Identical re-import skips; content-only change keeps fields.
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": [changed], "layer": "shared"})
    assert r.json()["skipped"] == 1
    r = client.post("/memories/import", headers=ADMIN, json={
        "items": [{"title": "字段", "content": "新正文"}], "layer": "shared"})
    assert r.json()["updated"] == 1
    got = client.get("/memories/export?layer=shared",
                     headers=ADMIN).json()["items"][0]
    assert got["content"] == "新正文" and got["category"] == "新类"
    assert got["important"] is True
    assert got["valid_until"] == "2027-06-01T00:00:00+00:00"
    # A duplicate later in the same batch compares against the
    # updated row, not the stale pre-batch snapshot.
    dup = {"title": "字段", "content": "新正文", "category": "三类"}
    r = client.post("/memories/import", headers=ADMIN,
                    json={"items": [dup, dup], "layer": "shared"})
    assert r.json()["updated"] == 1 and r.json()["skipped"] == 1, r.text


def test_import_important_flip_by_agent_waits_pending(client):
    # F2 pending口径: an agent raising important on a shared entry
    # via import goes pending until the tenant confirms.
    entry = _add(client, M1, title="升重要", layer="shared").json()
    r = client.post("/memories/import", headers=M1, json={
        "items": [{"title": "升重要", "content": "内容",
                   "important": True}], "layer": "shared"})
    assert r.json()["updated"] == 1, r.text
    titles = [m["title"] for m in
              client.get("/memories", headers=M2).json()["memories"]]
    assert "升重要" not in titles
    r = client.post(f"/memories/{entry['memory_id']}/confirm",
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    got = client.get(f"/memories/{entry['memory_id']}", headers=M2).json()
    assert got["important"] is True and got["status"] == "active"


def test_duplicate_titles_round_trip_by_memory_id(client):
    # F1'': same-layer duplicate titles are allowed, so export must
    # carry memory_id (items + markdown marker) and import must
    # match by id -- otherwise re-import collapses the pair onto
    # one row (empty library) or rewrites a row every time (same
    # library, never converging to all-skipped).
    first = _add(client, ADMIN, title="重复条", content="第一版",
                 layer="shared", category="甲", source="源一").json()
    second = _add(client, ADMIN, title="重复条", content="第二版",
                  layer="shared", category="乙", source="源二").json()
    ids = {first["memory_id"], second["memory_id"]}
    assert len(ids) == 2
    want = {("重复条", "第一版", "甲", "源一"),
            ("重复条", "第二版", "乙", "源二")}

    def exported():
        return client.get("/memories/export?layer=shared",
                          headers=ADMIN).json()

    def fields(items):
        return {(m["title"], m["content"], m["category"], m["source"])
                for m in items}

    exp = exported()
    assert exp["total"] == 2 and fields(exp["items"]) == want
    assert {m["memory_id"] for m in exp["items"]} == ids
    # Same library: both forms all-skip, versions untouched.
    for payload in ({"items": exp["items"]},
                    {"markdown": exp["markdown"]}):
        r = client.post("/memories/import", headers=ADMIN,
                        json={**payload, "layer": "shared"})
        assert r.json() == {"created": 0, "updated": 0, "skipped": 2,
                            "errors": [], "total": 2}, r.text
    versions = {m["memory_id"]: m["version"] for m in client.get(
        "/memories?layer=shared", headers=ADMIN).json()["memories"]}
    assert versions == {mid: 1 for mid in ids}
    # Empty library, markdown form: both rows recreated verbatim
    # under their exported ids, and the same file then all-skips.
    for mid in ids:
        assert client.delete(f"/memories/{mid}",
                             headers=ADMIN).status_code == 200
    r = client.post("/memories/import", headers=ADMIN, json={
        "markdown": exp["markdown"], "layer": "shared"})
    assert r.json() == {"created": 2, "updated": 0, "skipped": 0,
                        "errors": [], "total": 2}, r.text
    back = exported()
    assert fields(back["items"]) == want
    assert {m["memory_id"] for m in back["items"]} == ids
    r = client.post("/memories/import", headers=ADMIN, json={
        "markdown": exp["markdown"], "layer": "shared"})
    assert r.json()["skipped"] == 2 and r.json()["created"] == 0
    # Empty library, items form: same, both rows verbatim.
    for mid in ids:
        assert client.delete(f"/memories/{mid}",
                             headers=ADMIN).status_code == 200
    r = client.post("/memories/import", headers=ADMIN, json={
        "items": exp["items"], "layer": "shared"})
    assert r.json()["created"] == 2 and r.json()["errors"] == [], r.text
    back = exported()
    assert fields(back["items"]) == want
    assert {m["memory_id"] for m in back["items"]} == ids
    r = client.post("/memories/import", headers=ADMIN, json={
        "items": exp["items"], "layer": "shared"})
    assert r.json()["skipped"] == 2 and r.json()["updated"] == 0


def test_import_memory_id_cannot_overwrite_others_or_foreign(client):
    # An id matches only this tenant's visible rows, and changing
    # someone else's entry by id is refused like PATCH; a foreign
    # tenant's id creates a fresh row there, never touches the
    # original and never 500s on the id collision.
    entry = _add(client, M1, title="别人的", content="原内容",
                 layer="shared").json()
    _confirm(client, entry["memory_id"])
    forged = {"memory_id": entry["memory_id"], "title": "别人的",
              "content": "改掉的内容", "layer": "shared"}
    r = client.post("/memories/import", headers=M2,
                    json={"items": [forged], "layer": "shared"})
    assert r.json()["updated"] == 0 and len(r.json()["errors"]) == 1
    got = client.get(f"/memories/{entry['memory_id']}", headers=M1).json()
    assert got["content"] == "原内容" and got["version"] == 1
    # Identical by id is a skip, not an error and not a rewrite.
    same = dict(forged, content="原内容")
    r = client.post("/memories/import", headers=M2,
                    json={"items": [same], "layer": "shared"})
    assert r.json()["skipped"] == 1 and r.json()["errors"] == []
    # Cross-tenant: created under a fresh id, original untouched.
    r = client.post("/memories/import", headers=ADMIN_B,
                    json={"items": [forged], "layer": "shared"})
    assert r.json()["created"] == 1 and r.json()["errors"] == [], r.text
    foreign = client.get("/memories/export?layer=shared",
                         headers=ADMIN_B).json()["items"]
    assert len(foreign) == 1
    assert foreign[0]["memory_id"] != entry["memory_id"]
    got = client.get(f"/memories/{entry['memory_id']}", headers=M1).json()
    assert got["content"] == "原内容" and got["version"] == 1


def test_foreign_export_reimport_converges(client):
    # F1 triple-prime: an id held by a row the importer cannot match (another
    # tenant's, or an invisible private row) creates a copy under a
    # fresh id, but the file-id -> fresh-id mapping is not stored,
    # so re-importing the same foreign file must converge by full
    # field tuple instead of creating fresh copies every time --
    # duplicate titles included, both items and markdown forms.
    _add(client, ADMIN, title="重复条", content="第一版",
         layer="shared", category="甲", source="源一")
    _add(client, ADMIN, title="重复条", content="第二版",
         layer="shared", category="乙", source="源二")
    _add(client, ADMIN, title="唯一条", content="唯一内容",
         layer="shared")
    exp = client.get("/memories/export?layer=shared",
                     headers=ADMIN).json()
    assert exp["total"] == 3
    r = client.post("/memories/import", headers=ADMIN_B,
                    json={"items": exp["items"], "layer": "shared"})
    assert r.json() == {"created": 3, "updated": 0, "skipped": 0,
                        "errors": [], "total": 3}, r.text
    for payload in ({"items": exp["items"]},
                    {"markdown": exp["markdown"]},
                    {"items": exp["items"]}):
        r = client.post("/memories/import", headers=ADMIN_B,
                        json={**payload, "layer": "shared"})
        assert r.json() == {"created": 0, "updated": 0, "skipped": 3,
                            "errors": [], "total": 3}, r.text
    rows = client.get("/memories/export?layer=shared",
                      headers=ADMIN_B).json()["items"]
    assert len(rows) == 3
    assert {(m["title"], m["content"]) for m in rows} == {
        ("重复条", "第一版"), ("重复条", "第二版"),
        ("唯一条", "唯一内容")}
    # Invisible id (someone else's private row), same convergence,
    # and the original private row stays untouched and unreadable.
    secret = _add(client, M1, title="私人条", content="私人内容").json()
    item = {"memory_id": secret["memory_id"], "title": "私人条",
            "content": "私人内容", "layer": "private"}
    r = client.post("/memories/import", headers=M2,
                    json={"items": [item], "layer": "private"})
    assert r.json()["created"] == 1 and r.json()["errors"] == [], r.text
    r = client.post("/memories/import", headers=M2,
                    json={"items": [item], "layer": "private"})
    assert r.json() == {"created": 0, "updated": 0, "skipped": 1,
                        "errors": [], "total": 1}, r.text
    mine = client.get("/memories/export?layer=private",
                      headers=M2).json()["items"]
    assert len(mine) == 1
    assert mine[0]["memory_id"] != secret["memory_id"]
    got = client.get(f"/memories/{secret['memory_id']}", headers=M1).json()
    assert got["content"] == "私人内容" and got["version"] == 1
    assert client.get(f"/memories/{secret['memory_id']}",
                      headers=M2).status_code == 404
