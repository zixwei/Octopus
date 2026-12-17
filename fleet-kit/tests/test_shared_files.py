"""Shared file library -- Hub-side acceptance.

- tenant key and agent key both upload/list/download/delete in their
  own tenant; another tenant sees an empty list and 404 (never 403)
  for get/download/delete of a foreign file id;
- limits enforced at the API with Chinese errors: single file size
  (413, refused mid-stream, no partial row or temp bytes), tenant
  total bytes (413), tenant file count (409), extension allowlist
  (400, executables / extensionless / .env refused, README allowed);
- path traversal: directory parts in the display name are stripped,
  bytes land at <files dir>/<tenant>/<file_id> only, downloads resolve
  by id and always serve attachment + nosniff;
- delete removes metadata and bytes; writes are audited and the audit
  chain still verifies.

Run:  python -m pytest tests/test_shared_files.py -q
"""
import hashlib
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
    "key-f1": {"agent_id": "f1", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
AGENT = {"X-API-Key": "key-f1"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "shared_files.db"
    files_dir = tmp_path / "hub-data" / "shared-files"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(config, "FILES_DIR", str(files_dir))
    storage.init_db()
    yield files_dir


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    r = c.post("/agents", json={"agent_id": "f1", "name": "F1",
                                "endpoint": "http://f1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "f1", account_ref="files-f1")
    return c


def _upload(c, name, data, headers=ADMIN, content_type="text/plain"):
    return c.post("/files", params={"name": name}, content=data,
                  headers={**headers, "Content-Type": content_type})


def test_tenant_roundtrip_and_disk_layout(client, fresh_db):
    payload = "共享文件内容\n".encode("utf-8")
    r = _upload(client, "报告.txt", payload)
    assert r.status_code == 201, r.text
    meta = r.json()
    assert meta["name"] == "报告.txt"
    assert meta["size"] == len(payload)
    assert meta["sha256"] == hashlib.sha256(payload).hexdigest()
    assert meta["uploaded_by_kind"] == "tenant"
    assert meta["uploaded_by_agent_id"] is None

    # Bytes live under the Hub data dir by id only -- never by name.
    on_disk = fresh_db / "tenant-a" / meta["file_id"]
    assert on_disk.read_bytes() == payload
    assert not (fresh_db / "tenant-a" / "报告.txt").exists()

    r = client.get("/files", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["file_id"] for f in body["files"]] == [meta["file_id"]]
    assert body["usage"] == {"file_count": 1, "total_bytes": len(payload)}
    assert body["limits"]["max_file_bytes"] == 25 * 1024 * 1024
    assert body["limits"]["max_tenant_bytes"] == 500 * 1024 * 1024
    assert body["limits"]["max_tenant_files"] == 1000
    assert "txt" in body["limits"]["allowed_extensions"]
    assert "exe" not in body["limits"]["allowed_extensions"]

    r = client.get(f"/files/{meta['file_id']}", headers=ADMIN)
    assert r.status_code == 200 and r.json()["name"] == "报告.txt"

    r = client.get(f"/files/{meta['file_id']}/download", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.content == payload
    assert r.headers["content-type"].startswith("application/octet-stream")
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["etag"] == f'"{meta["sha256"]}"'

    r = client.delete(f"/files/{meta['file_id']}", headers=ADMIN)
    assert r.status_code == 200 and r.json()["deleted"] is True
    assert not on_disk.exists()
    assert client.get("/files", headers=ADMIN).json()["files"] == []
    assert client.get(
        f"/files/{meta['file_id']}/download", headers=ADMIN).status_code == 404
    assert client.delete(
        f"/files/{meta['file_id']}", headers=ADMIN).status_code == 404


def test_agent_key_shares_the_tenant_library(client):
    r = _upload(client, "agent-notes.md", b"# from agent\n", headers=AGENT,
                content_type="text/markdown")
    assert r.status_code == 201, r.text
    meta = r.json()
    assert meta["uploaded_by_kind"] == "agent"
    assert meta["uploaded_by_agent_id"] == "f1"

    # The app (tenant key) sees and downloads the agent's file...
    listed = client.get("/files", headers=ADMIN).json()["files"]
    assert [f["file_id"] for f in listed] == [meta["file_id"]]
    r = client.get(f"/files/{meta['file_id']}/download", headers=ADMIN)
    assert r.content == b"# from agent\n"

    # ...and the agent downloads + deletes a tenant-uploaded file.
    r = _upload(client, "owner.txt", b"from owner")
    owner_file = r.json()["file_id"]
    r = client.get(f"/files/{owner_file}/download", headers=AGENT)
    assert r.status_code == 200 and r.content == b"from owner"
    r = client.delete(f"/files/{owner_file}", headers=AGENT)
    assert r.status_code == 200


def test_cross_tenant_is_404_and_unauthenticated_401(client):
    meta = _upload(client, "private.txt", b"tenant-a only").json()
    fid = meta["file_id"]
    assert client.get("/files", headers=ADMIN_B).json()["files"] == []
    assert client.get(f"/files/{fid}", headers=ADMIN_B).status_code == 404
    assert client.get(f"/files/{fid}/download", headers=ADMIN_B).status_code == 404
    assert client.delete(f"/files/{fid}", headers=ADMIN_B).status_code == 404
    # Still there for the owner after the foreign delete attempt.
    assert client.get(f"/files/{fid}", headers=ADMIN).status_code == 200
    assert client.get("/files").status_code == 401
    assert client.get("/files/does-not-exist", headers=ADMIN).status_code == 404
    detail = client.get(f"/files/{fid}", headers=ADMIN_B).json()["detail"]
    assert "不属于当前租户" in detail


def test_type_allowlist_and_name_sanitizing(client, fresh_db):
    for name in ("setup.exe", "lib.dll", "run.bat", "noext", ".env",
                 ".env.local", "CON.txt"):
        r = _upload(client, name, b"x")
        assert r.status_code == 400, (name, r.text)
        assert r.json()["detail"]  # Chinese refusal, never a bare code
    assert "不支持的文件类型" in _upload(client, "a.exe", b"x").json()["detail"]
    assert "密钥" in _upload(client, ".env", b"x").json()["detail"]

    # Extensionless convention names pass.
    assert _upload(client, "README", b"hi").status_code == 201

    # Traversal in the display name is stripped; nothing escapes the
    # tenant directory and the stored name is the bare file name.
    r = _upload(client, "../../etc/evil.txt", b"payload")
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "evil.txt"
    r = _upload(client, "..\\..\\win.txt", b"payload")
    assert r.status_code == 201 and r.json()["name"] == "win.txt"
    escaped = [p for p in fresh_db.rglob("*") if p.is_file()
               and p.parent.name != "tenant-a"]
    assert escaped == []
    assert not (fresh_db.parent / "evil.txt").exists()


def test_single_file_size_limit(client, fresh_db, monkeypatch):
    monkeypatch.setattr(config, "FILE_MAX_BYTES", 10)
    r = _upload(client, "big.txt", b"x" * 11)
    assert r.status_code == 413, r.text
    assert "文件太大" in r.json()["detail"]
    # Nothing partial landed: no row, no temp bytes.
    assert client.get("/files", headers=ADMIN).json()["files"] == []
    leftovers = [p for p in fresh_db.rglob("*") if p.is_file()]
    assert leftovers == []
    # Exactly at the limit passes.
    assert _upload(client, "ok.txt", b"x" * 10).status_code == 201


def test_tenant_quota_bytes_and_count(client, monkeypatch):
    monkeypatch.setattr(config, "FILE_TENANT_MAX_BYTES", 10)
    assert _upload(client, "a.txt", b"x" * 8).status_code == 201
    r = _upload(client, "b.txt", b"x" * 3)
    assert r.status_code == 413, r.text
    assert "空间不足" in r.json()["detail"]
    # Deleting frees quota.
    fid = client.get("/files", headers=ADMIN).json()["files"][0]["file_id"]
    assert client.delete(f"/files/{fid}", headers=ADMIN).status_code == 200
    assert _upload(client, "b.txt", b"x" * 3).status_code == 201

    monkeypatch.setattr(config, "FILE_TENANT_MAX_BYTES", 500 * 1024 * 1024)
    monkeypatch.setattr(config, "FILE_TENANT_MAX_COUNT", 1)
    r = _upload(client, "c.txt", b"x")
    assert r.status_code == 409, r.text
    assert "数量已达上限" in r.json()["detail"]


def test_writes_are_audited(client):
    meta = _upload(client, "audit.txt", b"audited").json()
    fid = meta["file_id"]
    client.get(f"/files/{fid}/download", headers=AGENT)
    client.delete(f"/files/{fid}", headers=ADMIN)
    rows = client.get("/audit", headers=ADMIN).json()
    actions = [row["action"] for row in rows
               if row["action"].startswith("file.")]
    # /audit lists newest first.
    assert actions == ["file.delete", "file.download", "file.upload"]
    assert client.get("/audit/verify", headers=ADMIN).json() == {"ok": True}


def test_project_materials_and_web_url(client):
    r = client.post("/projects", json={"name": "YPP", "agent_ids": ["f1"]},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    pid = r.json()["project_id"]
    r = client.post("/files", params={"name": "clip.mp4", "project_id": pid},
                    content=b"video", headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["project_id"] == pid
    r = client.post("/files/url", json={
        "url": "https://example.com/page", "title": "参考页",
        "project_id": pid}, headers=AGENT)
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "web"
    assert r.json()["source_url"] == "https://example.com/page"
    files = client.get("/files", params={"project_id": pid},
                       headers=ADMIN).json()["files"]
    assert len(files) == 2
    # 非成员/不存在项目/危险链接拒绝
    assert client.get("/files", params={"project_id": "proj-nope"},
                      headers=ADMIN).status_code == 404
    for bad in ("javascript:alert(1)", "file:///etc/passwd",
                "https://user:pass@example.com/",
                "http://127.0.0.1/admin", "http://localhost/admin"):
        r = client.post("/files/url", json={"url": bad, "project_id": pid},
                        headers=ADMIN)
        assert r.status_code == 400, (bad, r.text)
