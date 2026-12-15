"""Tests for custom Projects, per-project Agent member rosters, and scoped boards."""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"tkey-a": "tenant-a", "tkey-b": "tenant-b"}
AGENT_KEYS = {
    "guse-key": {"agent_id": "guse", "tenant_id": "tenant-a"},
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
}
ADMIN_A = {"X-API-Key": "tkey-a"}
ADMIN_B = {"X-API-Key": "tkey-b"}
GUSE_BEARER = {"Authorization": "Bearer guse-key"}
MUSE_BEARER = {"Authorization": "Bearer muse-key"}
MUSE_KEY = {"X-API-Key": "muse-key"}


@pytest.fixture()
def project_client(tmp_path, monkeypatch):
    db_path = tmp_path / "projects.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid in ("guse", "muse", "xuse", "wuse", "cue", "gemini", "antigravity"):
            r = client.post(
                "/agents",
                headers=ADMIN_A,
                json={"agent_id": aid, "name": aid, "endpoint": f"http://{aid}"},
            )
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"proj-{aid}")
        r_b = client.post(
            "/agents",
            headers=ADMIN_B,
            json={"agent_id": "other-b", "name": "other-b", "endpoint": "http://other-b"},
        )
        assert r_b.status_code == 200, r_b.text
        admit_agent(client, "tkey-b", "other-b", account_ref="proj-other-b")
        yield client


def test_projects_custom_members_and_scoped_boards(project_client):
    client = project_client
    fleet = ["guse", "muse", "xuse", "wuse", "cue", "gemini", "antigravity"]

    # 1. Create 3 projects matching real multi-project setup
    r_oct = client.post(
        "/projects",
        json={
            "name": "Octopus 更新维护",
            "description": "Windows 桌面端与舰队协作升级",
            "agent_ids": fleet,
        },
        headers=ADMIN_A,
    )
    assert r_oct.status_code == 200, r_oct.text
    p_oct = r_oct.json()
    assert p_oct["name"] == "Octopus 更新维护"
    assert set(p_oct["member_agent_ids"]) == set(fleet)

    r_ypp = client.post(
        "/projects",
        json={"name": "YPP 项目", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    )
    assert r_ypp.status_code == 200, r_ypp.text
    p_ypp = r_ypp.json()
    assert p_ypp["member_agent_ids"] == ["guse"]

    r_x = client.post(
        "/projects",
        json={"name": "X 项目", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    )
    assert r_x.status_code == 200, r_x.text
    p_x = r_x.json()
    assert p_x["member_agent_ids"] == ["guse"]

    # 2. List projects returns all 3; tenant B sees 0 (tenant isolation)
    assert client.get("/projects", headers=ADMIN_A).json()["count"] == 3
    assert client.get("/projects", headers=ADMIN_B).json()["count"] == 0
    assert client.get(f"/projects/{p_oct['project_id']}", headers=ADMIN_B).status_code == 404

    # Non-owner agent cannot create/modify/delete projects
    assert client.post(
        "/projects", json={"name": "unauthorized"}, headers=GUSE_BEARER
    ).status_code == 403
    assert client.patch(
        f"/projects/{p_ypp['project_id']}", json={"name": "hijack"}, headers=GUSE_BEARER
    ).status_code == 403
    assert client.delete(
        f"/projects/{p_ypp['project_id']}", headers=GUSE_BEARER
    ).status_code == 403

    # 3. Per-project blackboard isolation
    r_bb_oct = client.post(
        "/blackboard",
        json={
            "title": "Octopus 规范",
            "content": "Windows 优先，已有功能零删减",
            "kind": "rule",
            "pinned": True,
            "project_id": p_oct["project_id"],
        },
        headers=ADMIN_A,
    )
    assert r_bb_oct.status_code == 200, r_bb_oct.text
    assert r_bb_oct.json()["project_id"] == p_oct["project_id"]

    r_bb_ypp = client.post(
        "/blackboard",
        json={
            "title": "YPP 进度",
            "content": "YPP 仅由 guse 单独跟进",
            "kind": "fact",
            "project_id": p_ypp["project_id"],
        },
        headers=ADMIN_A,
    )
    assert r_bb_ypp.status_code == 200, r_bb_ypp.text

    # Querying YPP board must NOT leak Octopus post
    ypp_board = client.get(
        f"/projects/{p_ypp['project_id']}/board", headers=ADMIN_A
    )
    assert ypp_board.status_code == 200
    ypp_data = ypp_board.json()
    assert ypp_data["count"] == 1
    assert ypp_data["sections"]["consensus_progress"][0]["title"] == "YPP 进度"

    # Querying /blackboard?project_id=p_oct returns only Octopus post
    oct_bb = client.get(
        f"/blackboard?project_id={p_oct['project_id']}", headers=ADMIN_A
    )
    assert oct_bb.status_code == 200
    assert oct_bb.json()["count"] == 1
    assert oct_bb.json()["posts"][0]["title"] == "Octopus 规范"

    # Global /blackboard without project_id returns both for owner
    assert client.get("/blackboard", headers=ADMIN_A).json()["count"] == 2

    # 4. Per-project task creation & filtering
    t_oct = client.post(
        "/tasks",
        json={
            "agent_id": "muse",
            "title": "重构项目看板",
            "project_id": p_oct["project_id"],
        },
        headers=ADMIN_A,
    )
    assert t_oct.status_code == 200, t_oct.text
    assert t_oct.json()["project_id"] == p_oct["project_id"]

    t_ypp = client.post(
        "/tasks",
        json={
            "agent_id": "guse",
            "title": "YPP 每日巡检",
            "project_id": p_ypp["project_id"],
        },
        headers=ADMIN_A,
    )
    assert t_ypp.status_code == 200, t_ypp.text

    tasks_ypp = client.get(
        f"/tasks?project_id={p_ypp['project_id']}", headers=ADMIN_A
    )
    assert tasks_ypp.status_code == 200
    assert len(tasks_ypp.json()) == 1
    assert tasks_ypp.json()[0]["title"] == "YPP 每日巡检"

    # Invalid project_id rejected with 404
    assert client.post(
        "/tasks",
        json={"agent_id": "guse", "title": "bad", "project_id": "proj-missing"},
        headers=ADMIN_A,
    ).status_code == 404

    # 5. Update project members (add muse to X project)
    r_upd = client.patch(
        f"/projects/{p_x['project_id']}",
        json={"agent_ids": ["guse", "muse"], "description": "新增 muse 协作"},
        headers=ADMIN_A,
    )
    assert r_upd.status_code == 200
    assert set(r_upd.json()["member_agent_ids"]) == {"guse", "muse"}

    # 6. Deleting a project preserves tasks & posts (unlinks project_id)
    r_del = client.delete(f"/projects/{p_ypp['project_id']}", headers=ADMIN_A)
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert client.get(f"/projects/{p_ypp['project_id']}", headers=ADMIN_A).status_code == 404
    assert client.get("/blackboard", headers=ADMIN_A).json()["count"] == 2


def test_project_membership_permission_boundary(project_client):
    """Blocking 1: non-member agents cannot list, read, post, or dispatch into a project."""
    client = project_client
    p_oct = client.post(
        "/projects",
        json={"name": "Octopus", "agent_ids": ["guse", "muse"]},
        headers=ADMIN_A,
    ).json()
    p_ypp = client.post(
        "/projects",
        json={"name": "YPP", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()

    # Global post + Octopus post + YPP post
    client.post(
        "/blackboard",
        json={"title": "全局公告", "content": "全员可见", "kind": "fact"},
        headers=ADMIN_A,
    )
    client.post(
        "/blackboard",
        json={
            "title": "Octopus 内部",
            "content": "Octopus 成员可见",
            "kind": "fact",
            "project_id": p_oct["project_id"],
        },
        headers=ADMIN_A,
    )
    client.post(
        "/blackboard",
        json={
            "title": "YPP 机密",
            "content": "仅 guse 可见",
            "kind": "fact",
            "project_id": p_ypp["project_id"],
        },
        headers=ADMIN_A,
    )
    client.post(
        "/tasks",
        json={"agent_id": "guse", "title": "YPP 专属任务", "project_id": p_ypp["project_id"]},
        headers=ADMIN_A,
    )

    # muse only sees Octopus in GET /projects
    muse_projects = client.get("/projects", headers=MUSE_BEARER).json()
    assert [p["project_id"] for p in muse_projects["projects"]] == [p_oct["project_id"]]

    # muse gets 403 on YPP detail, board, scoped blackboard, post, dispatch, and scoped tasks
    assert client.get(f"/projects/{p_ypp['project_id']}", headers=MUSE_BEARER).status_code == 403
    assert client.get(f"/projects/{p_ypp['project_id']}/board", headers=MUSE_BEARER).status_code == 403
    assert client.get(
        f"/blackboard?project_id={p_ypp['project_id']}", headers=MUSE_BEARER
    ).status_code == 403
    assert client.post(
        "/blackboard",
        json={"content": "偷发帖子", "project_id": p_ypp["project_id"]},
        headers=MUSE_BEARER,
    ).status_code == 403
    assert client.post(
        "/tasks",
        json={"agent_id": "guse", "title": "偷派任务", "project_id": p_ypp["project_id"]},
        headers=MUSE_KEY,
    ).status_code == 403
    assert client.get(
        f"/tasks?project_id={p_ypp['project_id']}", headers=MUSE_KEY
    ).status_code == 403

    # muse unscoped /blackboard and /classroom/brief must NOT leak YPP posts or tasks
    muse_bb_titles = [
        p["title"] for p in client.get("/blackboard", headers=MUSE_BEARER).json()["posts"]
    ]
    assert "YPP 机密" not in muse_bb_titles
    assert "全局公告" in muse_bb_titles
    assert "Octopus 内部" in muse_bb_titles

    muse_brief = client.get("/classroom/brief", headers=MUSE_BEARER).json()
    assert all(p["title"] != "YPP 机密" for p in muse_brief["blackboard"])
    assert "YPP 机密" not in muse_brief["formatted_context"]
    assert all(t["title"] != "YPP 专属任务" for t in muse_brief["active_tasks"])

    # Owner cannot dispatch a YPP project task to non-member muse
    assert client.post(
        "/tasks",
        json={"agent_id": "muse", "title": "错派非成员", "project_id": p_ypp["project_id"]},
        headers=ADMIN_A,
    ).status_code == 403

    # guse (member of YPP) can read YPP board and post into YPP
    assert client.get(f"/projects/{p_ypp['project_id']}/board", headers=GUSE_BEARER).status_code == 200
    assert client.post(
        "/blackboard",
        json={"content": "guse 正常汇报", "project_id": p_ypp["project_id"]},
        headers=GUSE_BEARER,
    ).status_code == 200

    # MCP read_blackboard & classroom_brief must also respect visible_agent_id
    r_mcp_bb = client.post(
        "/mcp",
        headers=MUSE_BEARER,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "read_blackboard", "arguments": {"limit": 20}},
        },
    )
    assert r_mcp_bb.status_code == 200, r_mcp_bb.text
    mcp_bb_data = json.loads(r_mcp_bb.json()["result"]["content"][0]["text"])["data"]
    assert all(p["title"] != "YPP 机密" for p in mcp_bb_data["posts"])
    assert any(p["title"] == "Octopus 内部" for p in mcp_bb_data["posts"])

    r_mcp_brief = client.post(
        "/mcp",
        headers=MUSE_BEARER,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "classroom_brief", "arguments": {"limit": 12}},
        },
    )
    assert r_mcp_brief.status_code == 200, r_mcp_brief.text
    mcp_brief_data = json.loads(r_mcp_brief.json()["result"]["content"][0]["text"])["data"]
    assert all(p["title"] != "YPP 机密" for p in mcp_brief_data["blackboard"])
    assert all(t["title"] != "YPP 专属任务" for t in mcp_brief_data["active_tasks"])
    assert "YPP 机密" not in mcp_brief_data["formatted_context"]


def test_project_agent_ids_validation(project_client):
    """Blocking 2: reject unknown, cross-tenant, and oversized agent_ids."""
    client = project_client

    # Unknown agent id
    r_unknown = client.post(
        "/projects",
        json={"name": "Bad1", "agent_ids": ["guse", "ghost-agent"]},
        headers=ADMIN_A,
    )
    assert r_unknown.status_code == 400
    assert "ghost-agent" in r_unknown.text

    # Cross-tenant agent id (other-b belongs to tenant-b)
    r_cross = client.post(
        "/projects",
        json={"name": "Bad2", "agent_ids": ["other-b"]},
        headers=ADMIN_A,
    )
    assert r_cross.status_code == 400
    assert "other-b" in r_cross.text

    # Oversized agent_ids list
    r_huge = client.post(
        "/projects",
        json={"name": "Bad3", "agent_ids": [f"a-{i}" for i in range(105)]},
        headers=ADMIN_A,
    )
    assert r_huge.status_code == 400

    # Valid create then invalid PATCH rejected
    p = client.post(
        "/projects",
        json={"name": "Valid", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()
    assert client.patch(
        f"/projects/{p['project_id']}",
        json={"agent_ids": ["other-b"]},
        headers=ADMIN_A,
    ).status_code == 400


def test_project_task_atomic_and_idempotent_retry(project_client):
    """Blocking 3: project_id is written atomically in create_task and preserved on retry."""
    client = project_client
    p = client.post(
        "/projects",
        json={"name": "AtomicProj", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()
    payload = {
        "agent_id": "guse",
        "title": "幂等派单",
        "project_id": p["project_id"],
        "client_idempotency_key": "idem-proj-task-1",
    }
    r1 = client.post("/tasks", json=payload, headers=ADMIN_A)
    assert r1.status_code == 200, r1.text
    t1 = r1.json()
    assert t1["stored"] is True
    assert t1["project_id"] == p["project_id"]

    # Idempotent retry returns same task with stored=False and project_id intact
    r2 = client.post("/tasks", json=payload, headers=ADMIN_A)
    assert r2.status_code == 200, r2.text
    t2 = r2.json()
    assert t2["task_id"] == t1["task_id"]
    assert t2["stored"] is False
    assert t2["project_id"] == p["project_id"]


def test_archived_project_is_read_only(project_client):
    """Blocking 4: archived projects reject blackboard posts, task dispatch, and field edits."""
    client = project_client
    p = client.post(
        "/projects",
        json={"name": "OldProj", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()
    pid = p["project_id"]

    # Archive project
    r_arch = client.patch(f"/projects/{pid}", json={"archived": True}, headers=ADMIN_A)
    assert r_arch.status_code == 200
    assert r_arch.json()["archived"] is True

    # Reading archived project still works
    assert client.get(f"/projects/{pid}", headers=ADMIN_A).status_code == 200

    # Writes to archived project are rejected with 409
    assert client.post(
        "/blackboard",
        json={"content": "archived post", "project_id": pid},
        headers=ADMIN_A,
    ).status_code == 409
    assert client.post(
        "/tasks",
        json={"agent_id": "guse", "title": "archived task", "project_id": pid},
        headers=ADMIN_A,
    ).status_code == 409
    assert client.patch(
        f"/projects/{pid}",
        json={"name": "CannotRename"},
        headers=ADMIN_A,
    ).status_code == 409

    # Unarchiving restores writability
    r_unarch = client.patch(f"/projects/{pid}", json={"archived": False}, headers=ADMIN_A)
    assert r_unarch.status_code == 200
    assert r_unarch.json()["archived"] is False
    assert client.post(
        "/blackboard",
        json={"content": "resumed post", "project_id": pid},
        headers=ADMIN_A,
    ).status_code == 200
    assert client.post(
        "/tasks",
        json={"agent_id": "guse", "title": "resumed task", "project_id": pid},
        headers=ADMIN_A,
    ).status_code == 200


def test_batch_task_project_atomic_acl_and_archived(project_client):
    """Batch dispatch persists project_id and enforces Phase-1 membership & archived gates."""
    client = project_client
    p_oct = client.post(
        "/projects",
        json={"name": "BatchOct", "agent_ids": ["guse", "muse"]},
        headers=ADMIN_A,
    ).json()
    p_ypp = client.post(
        "/projects",
        json={"name": "BatchYPP", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()

    # Valid batch with mixed project_id + global task
    r_ok = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {
                    "agent_id": "guse",
                    "title": "Batch YPP 1",
                    "project_id": p_ypp["project_id"],
                    "client_idempotency_key": "batch-ypp-1",
                },
                {
                    "agent_id": "muse",
                    "title": "Batch Oct 1",
                    "project_id": p_oct["project_id"],
                },
            ]
        },
        headers=ADMIN_A,
    )
    assert r_ok.status_code == 200, r_ok.text
    created = r_ok.json()["tasks"]
    assert created[0]["project_id"] == p_ypp["project_id"]
    assert created[1]["project_id"] == p_oct["project_id"]

    # Non-member caller (muse) rejected with 403 and creates zero tasks
    before_count = len(client.get(f"/tasks?project_id={p_ypp['project_id']}", headers=ADMIN_A).json())
    r_non_member_caller = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {"agent_id": "muse", "title": "Should rollback", "project_id": p_oct["project_id"]},
                {"agent_id": "guse", "title": "Unauthorized YPP", "project_id": p_ypp["project_id"]},
            ]
        },
        headers=MUSE_KEY,
    )
    assert r_non_member_caller.status_code == 403
    assert len(client.get(f"/tasks?project_id={p_ypp['project_id']}", headers=ADMIN_A).json()) == before_count
    assert len(client.get(f"/tasks?project_id={p_oct['project_id']}", headers=ADMIN_A).json()) == 1

    # Non-member assignee rejected with 403
    r_bad_assignee = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {"agent_id": "muse", "title": "Bad assignee", "project_id": p_ypp["project_id"]},
            ]
        },
        headers=ADMIN_A,
    )
    assert r_bad_assignee.status_code == 403

    # Archived project batch rejected with 409 and creates zero tasks
    assert client.patch(
        f"/projects/{p_ypp['project_id']}", json={"archived": True}, headers=ADMIN_A
    ).status_code == 200
    r_arch = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {"agent_id": "guse", "title": "Archived batch", "project_id": p_ypp["project_id"]},
            ]
        },
        headers=ADMIN_A,
    )
    assert r_arch.status_code == 409
    assert len(client.get(f"/tasks?project_id={p_ypp['project_id']}", headers=ADMIN_A).json()) == before_count


def test_project_rename_patch_validation(project_client):
    """Rename via PATCH name only: trims, keeps members/description, rejects
    blank/overlong names and non-owner callers, archived stays read-only."""
    client = project_client
    proj = client.post(
        "/projects",
        json={"name": "YPP项目", "description": "keep me", "agent_ids": ["guse"]},
        headers=ADMIN_A,
    ).json()
    pid = proj["project_id"]

    r = client.patch(f"/projects/{pid}", json={"name": "  YPP 项目  "}, headers=ADMIN_A)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "YPP 项目"
    assert r.json()["description"] == "keep me"
    assert r.json()["member_agent_ids"] == ["guse"]
    listed = client.get("/projects", headers=ADMIN_A).json()["projects"]
    assert [p["name"] for p in listed if p["project_id"] == pid] == ["YPP 项目"]

    for bad in ("", "   ", "x" * 121):
        assert client.patch(
            f"/projects/{pid}", json={"name": bad}, headers=ADMIN_A
        ).status_code in (400, 422), bad
    assert client.get(f"/projects/{pid}", headers=ADMIN_A).json()["name"] == "YPP 项目"

    assert client.patch(
        f"/projects/{pid}", json={"name": "hijack"}, headers=GUSE_BEARER
    ).status_code == 403
    assert client.patch(
        "/projects/proj-missing", json={"name": "nope"}, headers=ADMIN_A
    ).status_code == 404

    assert client.patch(
        f"/projects/{pid}", json={"archived": True}, headers=ADMIN_A
    ).status_code == 200
    assert client.patch(
        f"/projects/{pid}", json={"name": "archived rename"}, headers=ADMIN_A
    ).status_code == 409


def test_project_pill_drag_order_persists(project_client):
    client = project_client
    ids = []
    for name in ("YPP项目", "X创作者收益", "Skillpedia", "Octopus"):
        r = client.post("/projects", json={"name": name}, headers=ADMIN_A)
        assert r.status_code == 200, r.text
        ids.append(r.json()["project_id"])
    # Default: creation order.
    listed = client.get("/projects", headers=ADMIN_A).json()["projects"]
    assert [p["project_id"] for p in listed] == ids

    # Drag Octopus to the front; order persists in list + sort_order.
    dragged = [ids[3], ids[0], ids[1], ids[2]]
    r = client.put("/projects/order", json={"project_ids": dragged}, headers=ADMIN_A)
    assert r.status_code == 200, r.text
    assert r.json()["project_ids"] == dragged
    listed = client.get("/projects", headers=ADMIN_A).json()["projects"]
    assert [p["project_id"] for p in listed] == dragged
    assert [p["sort_order"] for p in listed] == [0, 1, 2, 3]

    # New project lands after explicitly ordered ones.
    r = client.post("/projects", json={"name": "新项目"}, headers=ADMIN_A)
    assert r.status_code == 200, r.text
    listed = client.get("/projects", headers=ADMIN_A).json()["projects"]
    assert listed[-1]["project_id"] == r.json()["project_id"]

    # Duplicate / unknown / empty rejected without half-applying.
    assert client.put(
        "/projects/order", json={"project_ids": [ids[0], ids[0]]}, headers=ADMIN_A
    ).status_code == 400
    assert client.put(
        "/projects/order", json={"project_ids": [ids[0], "proj-nope"]}, headers=ADMIN_A
    ).status_code == 404
    assert client.put(
        "/projects/order", json={"project_ids": []}, headers=ADMIN_A
    ).status_code == 400
    listed = client.get("/projects", headers=ADMIN_A).json()["projects"]
    assert [p["project_id"] for p in listed[:4]] == dragged

    # Agent key must not reshuffle the owner's pills.
    assert client.put(
        "/projects/order", json={"project_ids": ids}, headers=GUSE_BEARER
    ).status_code == 403
