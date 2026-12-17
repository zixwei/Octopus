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
    "key-f2": {"agent_id": "f2", "tenant_id": "tenant-a"},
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


AGENT2 = {"X-API-Key": "key-f2"}


def _make_agent2(c):
    r = c.post("/agents", json={"agent_id": "f2", "name": "F2",
                                "endpoint": "http://f2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "f2", account_ref="files-f2")


def test_project_material_membership_on_every_path(client, monkeypatch):
    # f2 key registered for this test only via env already in fixture?
    _make_agent2(client)
    pid = client.post("/projects", json={"name": "A", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]
    pid_b = client.post("/projects", json={"name": "B", "agent_ids": ["f2"]},
                        headers=ADMIN).json()["project_id"]
    meta = client.post("/files", params={"name": "mat.txt", "project_id": pid},
                       content=b"secret-mat", headers=ADMIN).json()
    fid = meta["file_id"]
    plain = _upload(client, "plain.txt", b"plain").json()["file_id"]
    # Non-member f2: unfiltered list hides it, plain file stays visible.
    listed = [f["file_id"] for f in
              client.get("/files", headers=AGENT2).json()["files"]]
    assert fid not in listed and plain in listed
    for resp in (client.get(f"/files/{fid}", headers=AGENT2),
                 client.get(f"/files/{fid}/download", headers=AGENT2),
                 client.delete(f"/files/{fid}", headers=AGENT2)):
        assert resp.status_code == 404, resp.text
    # Search sibling (B1-residual): types=file and default types hide
    # project materials from non-members (no id/name/metadata/count
    # leak); member, owner and plain-file controls still hit.
    def _file_hits(headers, **params):
        r = client.get("/search", params={"q": "mat", **params},
                       headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    body = _file_hits(AGENT2, types="file")
    assert body["results"] == [] and body["counts"] == {"file": 0}
    assert body["has_more"] == {"file": False}
    default_hits = _file_hits(AGENT2)["results"]
    assert fid not in [h.get("file_id") for h in default_hits]
    assert all(h["type"] != "file" for h in default_hits)
    assert [h["file_id"] for h in
            _file_hits(AGENT, types="file")["results"]] == [fid]
    assert [h["file_id"] for h in
            _file_hits(ADMIN, types="file")["results"]] == [fid]
    plain_hits = client.get("/search", params={"q": "plain",
                                               "types": "file"},
                            headers=AGENT2).json()["results"]
    assert [h["file_id"] for h in plain_hits] == [plain]
    # Member + owner controls still work; file survived the delete try.
    assert client.get(f"/files/{fid}/download",
                      headers=AGENT).content == b"secret-mat"
    assert client.get(f"/files/{fid}", headers=ADMIN).status_code == 200
    # Ex-member loses access on every path.
    r = client.patch(f"/projects/{pid}", json={"agent_ids": []},
                     headers=ADMIN)
    assert r.status_code == 200, r.text
    assert client.get(f"/files/{fid}", headers=AGENT).status_code == 404
    assert client.get(f"/files/{fid}/download",
                      headers=AGENT).status_code == 404
    assert client.delete(f"/files/{fid}", headers=AGENT).status_code == 404
    listed = [f["file_id"] for f in
              client.get("/files", headers=AGENT).json()["files"]]
    assert fid not in listed
    # Ex-member search hides the material too.
    body = client.get("/search", params={"q": "mat", "types": "file"},
                      headers=AGENT).json()
    assert body["results"] == [] and body["counts"] == {"file": 0}
    # Archived: delete 409 for owner (member path same guard).
    client.patch(f"/projects/{pid}", json={"agent_ids": ["f1"]},
                 headers=ADMIN)
    client.patch(f"/projects/{pid}", json={"archived": True}, headers=ADMIN)
    assert client.delete(f"/files/{fid}", headers=ADMIN).status_code == 409
    assert client.delete(f"/files/{fid}", headers=AGENT).status_code == 409
    assert client.get(f"/files/{fid}/download",
                      headers=AGENT).status_code == 200
    client.patch(f"/projects/{pid}", json={"archived": False}, headers=ADMIN)
    # Orphan after project deletion: agent 404 everywhere, owner cleans up.
    assert client.delete(f"/projects/{pid}", headers=ADMIN).status_code == 200
    assert client.get(f"/files/{fid}", headers=AGENT).status_code == 404
    assert client.get(f"/files/{fid}/download",
                      headers=AGENT).status_code == 404
    assert client.delete(f"/files/{fid}", headers=AGENT).status_code == 404
    listed = [f["file_id"] for f in
              client.get("/files", headers=AGENT).json()["files"]]
    assert fid not in listed
    # Orphaned material: agent search hides it, owner search still hits.
    body = client.get("/search", params={"q": "mat", "types": "file"},
                      headers=AGENT).json()
    assert body["results"] == [] and body["counts"] == {"file": 0}
    body = client.get("/search", params={"q": "mat", "types": "file"},
                      headers=ADMIN).json()
    assert [h["file_id"] for h in body["results"]] == [fid]
    assert client.delete(f"/files/{fid}", headers=ADMIN).status_code == 200
    assert pid_b  # cross-project covered by f2 non-member above


def test_web_url_browser_literal_forms_rejected(client):
    pid = client.post("/projects", json={"name": "U", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]
    bad_hosts = [
        "2130706433", "0x7f000001", "0x7f.0.0.1", "0x7f.1", "0x7f.0.0.01",
        "0177.0.0.1", "017700000001", "127.1", "127.0.1", "127.0.0.1.",
        "localhost.", "foo.localhost", "a.b.localhost.",
        "%31%32%37.0.0.1", "127%2e0%2e0%2e1", "１２７.０.０.１",
        "167772165", "0", "2130706433:8080", "example.com:99999",
        "example.com:abc", "example.com:0", "[::ffff:127.0.0.1]",
        "10.0.0.5", "192.168.1.1",
    ]
    for host in bad_hosts:
        r = client.post("/files/url",
                        json={"url": f"http://{host}/x", "project_id": pid},
                        headers=ADMIN)
        assert r.status_code == 400, (host, r.status_code, r.text)
    for good in ("https://example.com/page", "http://8.8.8.8/x",
                 "https://sub.example.co.uk:8443/a?b=1"):
        r = client.post("/files/url",
                        json={"url": good, "project_id": pid}, headers=ADMIN)
        assert r.status_code == 201, (good, r.text)


def test_agent_usage_counts_only_visible_files(client):
    # B1-R2: usage is part of the membership boundary. A non-member's
    # file_count/total_bytes must not move when hidden project
    # materials are added or removed; member and tenant controls do.
    _make_agent2(client)
    assert _upload(client, "plain.txt", b"12345").status_code == 201
    pid = client.post("/projects", json={"name": "A", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]

    def usage(headers, **params):
        r = client.get("/files", params=params, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()["usage"]

    assert usage(AGENT2) == {"file_count": 1, "total_bytes": 5}
    meta = client.post("/files", params={"name": "mat.txt",
                                         "project_id": pid},
                       content=b"0123456789", headers=ADMIN).json()
    assert usage(AGENT2) == {"file_count": 1, "total_bytes": 5}
    assert usage(AGENT) == {"file_count": 2, "total_bytes": 15}
    assert usage(ADMIN) == {"file_count": 2, "total_bytes": 15}
    # Audit sibling: non-member sees no file.* entry for the hidden
    # material (id/name/size), member and tenant do; plain stays visible.
    def audit_file_targets(headers):
        rows = client.get("/audit", headers=headers).json()
        return [r["target"] for r in rows
                if r["action"].startswith("file.")]

    assert meta["file_id"] not in audit_file_targets(AGENT2)
    assert meta["file_id"] in audit_file_targets(AGENT)
    assert meta["file_id"] in audit_file_targets(ADMIN)
    # Project-filtered list: agent usage stays the visible set (same
    # semantics as the tenant key's tenant-wide usage), never wider.
    assert usage(AGENT, project_id=pid) == {"file_count": 2,
                                            "total_bytes": 15}
    # Ex-member drops back to plain-only; owner unchanged.
    client.patch(f"/projects/{pid}", json={"agent_ids": []}, headers=ADMIN)
    assert usage(AGENT) == {"file_count": 1, "total_bytes": 5}
    assert usage(ADMIN) == {"file_count": 2, "total_bytes": 15}
    # Orphaned material (project deleted): agents plain-only.
    client.patch(f"/projects/{pid}", json={"agent_ids": ["f1"]},
                 headers=ADMIN)
    assert client.delete(f"/projects/{pid}", headers=ADMIN).status_code == 200
    assert usage(AGENT) == {"file_count": 1, "total_bytes": 5}
    assert usage(AGENT2) == {"file_count": 1, "total_bytes": 5}
    assert usage(ADMIN) == {"file_count": 2, "total_bytes": 15}
    # Hidden delete does not move the non-member's usage either.
    assert client.delete(f"/files/{meta['file_id']}",
                         headers=ADMIN).status_code == 200
    assert usage(AGENT2) == {"file_count": 1, "total_bytes": 5}
    assert usage(ADMIN) == {"file_count": 1, "total_bytes": 5}


def test_agent_audit_no_hidden_count_oracle(client):
    # B1-R3: agent /audit must filter hidden file.* entries before
    # LIMIT and must not expose chain fields. Otherwise limit=1/5
    # slot counts and seq gaps reveal the exact count/timing of
    # hidden project-material events to a non-member.
    _make_agent2(client)
    assert _upload(client, "plain.txt", b"12345").status_code == 201
    pid = client.post("/projects", json={"name": "A", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]

    def audit(headers, **params):
        r = client.get("/audit", params=params, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    before = {n: audit(AGENT2, limit=n) for n in (1, 5, 100)}
    assert len(before[1]) == 1 and len(before[5]) == 5
    # Two hidden events become the newest entries (upload + download).
    meta = client.post("/files", params={"name": "mat.txt",
                                         "project_id": pid},
                       content=b"0123456789", headers=ADMIN).json()
    fid = meta["file_id"]
    assert client.get(f"/files/{fid}/download",
                      headers=ADMIN).status_code == 200
    # Non-member: every window is byte-identical to before the hidden
    # events -- no slot oracle, no interior gap, no chain fields.
    for n in (1, 5, 100):
        rows = audit(AGENT2, limit=n)
        assert rows == before[n], n
        assert all(not ({"seq", "entry_hash", "prev_hash"} & set(r))
                   for r in rows)
    # Member sees the hidden events but still no chain fields;
    # tenant key keeps the full chain.
    member_top = audit(AGENT, limit=1)
    assert [(r["action"], r["target"]) for r in member_top] == [
        ("file.download", fid)]
    assert not ({"seq", "entry_hash", "prev_hash"} & set(member_top[0]))
    tenant_top = audit(ADMIN, limit=1)
    assert [(r["action"], r["target"]) for r in tenant_top] == [
        ("file.download", fid)]
    assert {"seq", "entry_hash", "prev_hash"} <= set(tenant_top[0])
    # Legacy file.* entries without project_id resolve via the file
    # row (hidden for non-members); unresolvable ones fail closed
    # for agents. Neither moves the non-member windows.
    from app import observability
    observability.record("tenant-a", "file.download", fid,
                         {"name": "legacy"})
    observability.record("tenant-a", "file.download", "no-such-file",
                         {"name": "orphan-legacy"})
    for n in (1, 5, 100):
        assert audit(AGENT2, limit=n) == before[n], n
    member_targets = [r["target"] for r in audit(AGENT, limit=5)]
    assert fid in member_targets
    assert "no-such-file" not in member_targets
    tenant_targets = [r["target"] for r in audit(ADMIN, limit=5)]
    assert "no-such-file" in tenant_targets
    # Ex-member loses the material's audit entries too.
    client.patch(f"/projects/{pid}", json={"agent_ids": []},
                 headers=ADMIN)
    ex_targets = [r["target"] for r in audit(AGENT, limit=100)
                  if r["action"].startswith("file.")]
    assert fid not in ex_targets


def test_agent_audit_denial_entries_no_hidden_material_leak(client):
    # B1-R4: request.denied / request.denied.summary are sibling audit
    # paths. A member/tenant 409 deleting an archived material used
    # to broadcast the hidden file id, archived state, actor and
    # timing to every agent, and denial summaries leaked the 409
    # count/route. Non-member windows must not move; member and
    # tenant controls keep the entries.
    _make_agent2(client)
    plain = _upload(client, "plain.txt", b"12345").json()["file_id"]
    pid = client.post("/projects", json={"name": "A", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]
    meta = client.post("/files", params={"name": "mat.txt",
                                         "project_id": pid},
                       content=b"0123456789", headers=ADMIN).json()
    fid = meta["file_id"]
    assert client.patch(f"/projects/{pid}", json={"archived": True},
                        headers=ADMIN).status_code == 200

    def audit(headers, **params):
        r = client.get("/audit", params=params, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    before = {n: audit(AGENT2, limit=n) for n in (1, 5, 100)}
    member_before = audit(AGENT, limit=100)
    # Archived delete denied for member and tenant alike.
    assert client.delete(f"/files/{fid}", headers=AGENT).status_code == 409
    assert client.delete(f"/files/{fid}", headers=ADMIN).status_code == 409
    # No-fid file-route denials: archived upload / web material, and
    # a non-member filtered list (403).
    assert client.post("/files", params={"name": "x.txt",
                                         "project_id": pid},
                       content=b"x", headers=AGENT).status_code == 409
    assert client.post("/files/url",
                       json={"url": "https://example.com/a",
                             "project_id": pid},
                       headers=AGENT).status_code == 409
    assert client.get("/files", params={"project_id": pid},
                      headers=AGENT2).status_code == 403
    # Forged id probe: 404 denial must be indistinguishable (absent
    # from every agent window, like the hidden material's entries).
    assert client.get("/files/forged-id-123",
                      headers=AGENT2).status_code == 404
    for n in (1, 5, 100):
        rows = audit(AGENT2, limit=n)
        assert rows == before[n], n
        assert fid not in json.dumps(rows)
    # Member sees its material's denial entries (409, both actors);
    # tenant sees everything including the forged probe.
    member_denied = [r for r in audit(AGENT, limit=100)
                     if r["action"] == "request.denied"
                     and r["target"] == f"/files/{fid}"]
    assert len(member_denied) == 2
    assert all(r["detail"]["status"] == 409 for r in member_denied)
    assert len(audit(AGENT, limit=100)) > len(member_before)
    tenant_targets = [r["target"] for r in audit(ADMIN, limit=100)]
    assert f"/files/{fid}" in tenant_targets
    assert "/files/forged-id-123" in tenant_targets
    # Plain-file denial stays agent-visible (tenant-shared), and
    # m1 shapes (project_id ""/null on a material) resolve via the
    # file row: hidden for non-members, visible for the member.
    from app import observability
    observability.record("tenant-a", "request.denied", f"/files/{plain}",
                         {"status": 409, "method": "DELETE",
                          "path": f"/files/{plain}", "reason": "x",
                          "principal": {"kind": "tenant",
                                        "agent_id": None}})
    observability.record("tenant-a", "file.download", fid,
                         {"project_id": ""})
    observability.record("tenant-a", "file.download", fid,
                         {"project_id": None})
    rows2 = audit(AGENT2, limit=100)
    assert fid not in json.dumps(rows2)
    assert f"/files/{plain}" in [r["target"] for r in rows2]
    assert fid in [r["target"] for r in audit(AGENT, limit=100)
                   if r["action"] == "file.download"]
    # Summary path: push both principals past the individual budget
    # (5) on the archived delete, flush, and confirm the non-member
    # window still does not move while the tenant gets file-scope
    # summaries. A legacy mixed-route summary is hidden from agents
    # too; a non-file summary stays visible.
    before_summary = {n: audit(AGENT2, limit=n) for n in (1, 5, 100)}
    for _ in range(7):
        assert client.delete(f"/files/{fid}",
                             headers=AGENT).status_code == 409
        assert client.delete(f"/files/{fid}",
                             headers=ADMIN).status_code == 409
    from app import main
    main._flush_denials(force=True)
    observability.record(
        "tenant-a", "request.denied.summary", "window:legacy",
        {"suppressed": 4, "statuses": {"409": 3, "404": 1},
         "routes": {"/files/{file_id}": 3, "/tasks/{task_id}": 1},
         "principal": {"kind": "agent", "agent_id": "f1"}})
    for n in (1, 5, 100):
        assert audit(AGENT2, limit=n) == before_summary[n], n
    tenant_summaries = [r for r in audit(ADMIN, limit=100)
                        if r["action"] == "request.denied.summary"]
    # (Counts may split if the 60s denial window rolls mid-test.)
    assert any(r["detail"].get("route_scope") == "files"
               and set(r["detail"]["routes"]) == {"/files/{file_id}"}
               and r["detail"]["statuses"] == {"409": r["detail"]["suppressed"]}
               for r in tenant_summaries)
    assert any(r["target"] == "window:legacy"
               for r in tenant_summaries)
    observability.record(
        "tenant-a", "request.denied.summary", "window:other",
        {"suppressed": 2, "statuses": {"404": 2},
         "routes": {"/tasks/{task_id}": 2}, "route_scope": "other",
         "principal": {"kind": "agent", "agent_id": "f1"}})
    assert "window:other" in [r["target"]
                              for r in audit(AGENT2, limit=100)]
    # m2: hand-inserted invalid-JSON detail must not 500 tenant or
    # agent audit reads, and stays hidden from agents.
    import sqlite3
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.execute(
        "INSERT INTO audit_log (prev_hash, entry_hash, created_at,"
        " actor, action, target, detail) VALUES"
        " ('x', 'y', '2026-01-01T00:00:00+00:00', 'tenant-a',"
        " 'file.download', ?, 'not-json{')", (fid,))
    conn.commit()
    conn.close()
    tenant_rows = audit(ADMIN, limit=100)
    assert any(r["detail"] == {"_unparseable_detail": True}
               for r in tenant_rows)
    assert fid not in json.dumps(audit(AGENT2, limit=100))
    # Ex-member loses the denial entries with the material itself.
    assert client.patch(f"/projects/{pid}", json={"archived": False},
                        headers=ADMIN).status_code == 200
    assert client.patch(f"/projects/{pid}", json={"agent_ids": []},
                        headers=ADMIN).status_code == 200
    assert fid not in json.dumps(audit(AGENT, limit=100))


def test_web_url_non_unicast_and_embedded_ipv4_rejected(client):
    # B2-R: is_global alone accepts multicast and embedded-IPv4 forms.
    bad = [
        # Multicast (v4 + v6) and other non-unicast literals.
        "http://224.0.0.1/", "http://233.252.175.1/",
        "http://239.255.255.250/", "http://[ff02::1]/",
        "http://[ff05::1:3]/", "http://[::]/", "http://[5f00::1]/",
        "http://[3fff::1]/", "http://[2001:20::1]/",
        "http://[2001:30::1]/",
        # IPv4-translated ::ffff:0:0/96 embedding non-global IPv4.
        "http://[::ffff:0:127.0.0.1]/", "http://[::ffff:0:a9fe:101]/",
        "http://[::ffff:0:10.0.0.5]/", "http://[::ffff:0:e000:1]/",
        # NAT64 well-known 64:ff9b::/96 embedding non-global IPv4.
        "http://[64:ff9b::127.0.0.1]/", "http://[64:ff9b::a9fe:101]/",
        "http://[64:ff9b::a00:5]/", "http://[64:ff9b::e000:1]/",
        # NAT64 local-use 64:ff9b:1::/48 (RFC 6052 split embedding:
        # 127.0.0.1 / 169.254.1.1 / 10.0.0.5, plus nonzero u octet).
        "http://[64:ff9b:1:7f00:0:100::]/",
        "http://[64:ff9b:1:a9fe:1:100::]/",
        "http://[64:ff9b:1:a00:0:500::]/",
        "http://[64:ff9b:1:808:108:800::]/",
        # 6to4 / Teredo transition forms stay rejected outright.
        "http://[2002:7f00:1::]/", "http://[2002:808:808::]/",
        "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/",
    ]
    for url in bad:
        r = client.post("/files/url", json={"url": url}, headers=ADMIN)
        assert r.status_code == 400, (url, r.status_code, r.text)
    # Public embedded IPv4 (8.8.8.8) in mapped/translated/NAT64 forms
    # and ordinary public literals are not over-blocked.
    for good in ("http://[::ffff:808:808]/", "http://[::ffff:0:808:808]/",
                 "http://[64:ff9b::808:808]/",
                 "http://[64:ff9b:1:808:8:800::]/",
                 "http://[2606:4700:4700::1111]/", "http://8.8.8.8/x"):
        r = client.post("/files/url", json={"url": good}, headers=ADMIN)
        assert r.status_code == 201, (good, r.status_code, r.text)


def test_web_url_malformed_brackets_400_not_500(client):
    # B3-residual: urlparse raises ValueError on malformed bracketed
    # hosts; the endpoint must fail closed with 400, never 500.
    for bad in ("http://[::1", "http://[]/", "http://[::1]x/",
                "http://[[::1]/", "http://[::ffff:127.0.0.1",
                "https://[v1.fe", "http://example.com]/"):
        r = client.post("/files/url", json={"url": bad}, headers=ADMIN)
        assert r.status_code == 400, (bad, r.status_code, r.text)
    r = client.post("/files/url",
                    json={"url": "https://example.com/page"},
                    headers=ADMIN)
    assert r.status_code == 201, r.text


def test_non_finite_json_numbers_422_not_500(client):
    for raw in (b'{"url": 1e999}', b'{"url": Infinity}', b'{"url": NaN}'):
        r = client.post("/files/url", content=raw,
                        headers={**ADMIN, "Content-Type": "application/json"})
        assert r.status_code == 422, (raw, r.status_code, r.text)
    # Global handler: pre-existing endpoint too.
    r = client.post("/projects", content=b'{"name": Infinity}',
                    headers={**ADMIN, "Content-Type": "application/json"})
    assert r.status_code == 422, r.text


def test_agent_timeline_audit_page_no_hidden_material_leak(client):
    # B1-R5: task timeline/audit-page (hub + fleet) gathered audit
    # rows by target with no material-visibility filter and exposed
    # global seq/latest_seq/latest_hash to agent participants.
    # Channel 1: seq bracket counting -- hidden file.* events
    # between two task.create seqs revealed their exact count.
    # Channel 2: a fleet task id colliding with a hidden file id
    # read that material's file.* rows directly. Agent views must
    # carry no chain fields and no hidden rows; member/tenant
    # controls keep theirs.
    _make_agent2(client)
    pid = client.post("/projects", json={"name": "A", "agent_ids": ["f1"]},
                      headers=ADMIN).json()["project_id"]
    meta = client.post("/files", params={"name": "mat.txt",
                                         "project_id": pid},
                       content=b"secret-mat", headers=ADMIN).json()
    fid = meta["file_id"]
    assert client.get(f"/files/{fid}/download",
                      headers=AGENT).status_code == 200

    def hub_task(agent_id):
        r = client.post("/tasks", json={"agent_id": agent_id,
                                        "title": "job", "body": "do it"},
                        headers=ADMIN)
        assert r.status_code == 200, r.text
        return r.json()["task_id"]

    def assert_no_chain_keys(obj, path=""):
        if isinstance(obj, dict):
            for key, value in obj.items():
                assert key not in ("latest_seq", "latest_hash",
                                   "broken_at_seq", "entry_hash",
                                   "prev_hash"), (path, key)
                assert_no_chain_keys(value, f"{path}.{key}")
        elif isinstance(obj, list):
            for i, value in enumerate(obj):
                assert_no_chain_keys(value, f"{path}[{i}]")

    # Channel 1: f2 (non-member) brackets hidden events between two
    # of its own hub tasks; neither timeline nor audit-page may
    # move or expose a seq to count with.
    t1 = hub_task("f2")
    tl_before = client.get(f"/tasks/{t1}/timeline",
                           headers=AGENT2).json()
    page_before = client.get(f"/tasks/{t1}/audit-page",
                             headers=AGENT2).json()
    for body in (tl_before, page_before):
        assert_no_chain_keys(body["audit_summary"]
                             if "audit_summary" in body else body["chain"])
    assert all("seq" not in e
               for e in tl_before["audit_summary"]["entries"])
    assert all("seq" not in e for e in page_before["audit_entries"])
    assert all(e["hash_ok"] is True for e in page_before["audit_entries"])
    # Hidden file.* events: member upload + download + delete.
    meta2 = client.post("/files", params={"name": "mat2.txt",
                                          "project_id": pid},
                        content=b"more", headers=AGENT).json()
    assert client.get(f"/files/{meta2['file_id']}/download",
                      headers=AGENT).status_code == 200
    assert client.delete(f"/files/{meta2['file_id']}",
                         headers=AGENT).status_code == 200
    t2 = hub_task("f2")
    tl_after = client.get(f"/tasks/{t1}/timeline", headers=AGENT2).json()
    page_after = client.get(f"/tasks/{t1}/audit-page",
                            headers=AGENT2).json()
    assert tl_after["audit_summary"] == tl_before["audit_summary"]
    assert page_after["chain"] == page_before["chain"]
    assert page_after["audit_entries"] == page_before["audit_entries"]
    tl2 = client.get(f"/tasks/{t2}/timeline", headers=AGENT2).json()
    assert_no_chain_keys(tl2["audit_summary"])
    assert fid not in json.dumps(tl_after["audit_summary"])
    assert fid not in json.dumps(page_after["audit_entries"])
    # Non-participant agent: 404 on both hub shapes.
    assert client.get(f"/tasks/{t1}/timeline",
                      headers=AGENT).status_code == 404
    assert client.get(f"/tasks/{t1}/audit-page",
                      headers=AGENT).status_code == 404
    # Tenant control: chain fields present on hub shapes.
    tl_tenant = client.get(f"/tasks/{t1}/timeline", headers=ADMIN).json()
    assert isinstance(tl_tenant["audit_summary"]["latest_seq"], int)
    assert tl_tenant["audit_summary"]["latest_hash"]
    assert all("seq" in e for e in tl_tenant["audit_summary"]["entries"])
    page_tenant = client.get(f"/tasks/{t1}/audit-page",
                             headers=ADMIN).json()
    assert isinstance(page_tenant["chain"]["latest_seq"], int)
    assert page_tenant["chain"]["latest_hash"]

    # Channel 2: ex-member f1, fleet task id == hidden file id.
    assert client.patch(f"/projects/{pid}", json={"agent_ids": []},
                        headers=ADMIN).status_code == 200
    r = client.post("/fleet/tasks",
                    json={"task_id": fid, "title": "collision",
                          "reviewer": "f2", "assignee": "f1"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    for suffix in ("timeline", "audit-page"):
        body = client.get(f"/fleet/tasks/{fid}/{suffix}",
                          headers=AGENT).json()
        entries = (body["audit_summary"]["entries"]
                   if suffix == "timeline" else body["audit_entries"])
        assert not any(e["action"].startswith("file.")
                       for e in entries), (suffix, entries)
        assert all("seq" not in e for e in entries)
        assert_no_chain_keys(body["audit_summary"]
                             if suffix == "timeline" else body["chain"])
    # Member control: rejoining restores the material rows (the
    # filter is membership-based, not blanket agent redaction),
    # still without chain fields.
    assert client.patch(f"/projects/{pid}", json={"agent_ids": ["f1"]},
                        headers=ADMIN).status_code == 200
    body = client.get(f"/fleet/tasks/{fid}/timeline",
                      headers=AGENT).json()
    actions = [e["action"] for e in body["audit_summary"]["entries"]]
    assert "file.upload" in actions and "file.download" in actions
    assert_no_chain_keys(body["audit_summary"])
    # Tenant control on the collision task: rows + chain fields.
    body = client.get(f"/fleet/tasks/{fid}/audit-page",
                      headers=ADMIN).json()
    actions = [e["action"] for e in body["audit_entries"]]
    assert "file.upload" in actions and "file.download" in actions
    assert isinstance(body["chain"]["latest_seq"], int)
    assert body["chain"]["latest_hash"]
    assert all("seq" in e for e in body["audit_entries"])
