import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from fastapi.testclient import TestClient
from app import config, storage
from app.identity.keyhash import hash_key_map
ADMIN = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    db = tmp_path / "archive.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db))
    storage.init_db()
    yield


def _task(tid, tenant="tenant-a", status="completed"):
    with storage.connect() as c:
        c.execute(
            "INSERT INTO tasks (task_id,tenant_id,agent_id,title,status,"
            "created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
            (tid, tenant, "xuse", f"任务{tid}", status,
             "2026-12-15T07:00:00+00:00", "2026-12-15T07:00:00+00:00"))
        c.execute(
            "INSERT INTO messages (idempotency_key,message_id,event_id,"
            "task_id,tenant_id,sender_agent_id,recipient_agent_id,"
            "event_type,payload,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tid + "m", tid + "m", tid + "m", tid, tenant, "xuse",
             "console", "reply", '{"text":"hi"}',
             "2026-12-15T07:00:00+00:00"))
        c.commit()


def test_archive_unarchive_delete_and_batch():
    from app.main import app
    c = TestClient(app)
    _task("t1"); _task("t2"); _task("t3"); _task("other", tenant="tenant-b")

    r = c.post("/tasks/t1/archive", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["archived_at"]
    assert r.json()["status"] == "completed"  # 归档不改状态

    r = c.post("/tasks/t1/unarchive", headers=ADMIN)
    assert r.status_code == 200 and r.json()["archived_at"] is None

    # 跨租户 404, 不泄漏存在性
    assert c.post("/tasks/other/archive", headers=ADMIN).status_code == 404
    assert c.delete("/tasks/other", headers=ADMIN).status_code == 404

    # 批量归档: 跨租户的跳过
    r = c.post("/tasks/batch-archive",
               json={"task_ids": ["t1", "t2", "other"]}, headers=ADMIN)
    assert r.json() == {"archived": ["t1", "t2"], "skipped": ["other"]}
    r = c.post("/tasks/batch-archive?archived=false",
               json={"task_ids": ["t1"]}, headers=ADMIN)
    assert r.json()["unarchived"] == ["t1"]

    # 删除: 任务与消息一起没, 审计留痕
    r = c.delete("/tasks/t3", headers=ADMIN)
    assert r.status_code == 200 and r.json() == {"deleted": "t3"}
    assert c.get("/tasks/t3", headers=ADMIN).status_code == 404
    with storage.connect() as conn:
        left = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE task_id='t3'").fetchone()[0]
        actions = [row[0] for row in conn.execute(
            "SELECT action FROM audit_log WHERE target='t3'").fetchall()]
    assert left == 0
    assert "task.delete" in actions

    # 批量删除
    r = c.post("/tasks/batch-delete",
               json={"task_ids": ["t1", "t2", "nope"]}, headers=ADMIN)
    assert r.json() == {"deleted": ["t1", "t2"], "skipped": ["nope"]}
    assert c.get("/tasks", headers=ADMIN).json() == []
