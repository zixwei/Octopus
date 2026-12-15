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
}
ADMIN_A = {"X-API-Key": "tkey-a"}
ADMIN_B = {"X-API-Key": "tkey-b"}
GUSE_BEARER = {"Authorization": "Bearer guse-key"}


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

    # Global /blackboard without project_id returns both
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
