import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from fastapi.testclient import TestClient
from app import config, storage
from app.identity.keyhash import hash_key_map
ADMIN={"X-API-Key":"key-a"}

@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    db=tmp_path/"inbox.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map({"key-a":"tenant-a"})))
    monkeypatch.setattr(config,"DATABASE_PATH",str(db)); storage.init_db(); yield

def _msg(mid,sender="wuse",event="reply",at="2026-12-15T07:00:00+00:00"):
    with storage.connect() as c:
        c.execute("INSERT INTO messages (idempotency_key,message_id,event_id,task_id,tenant_id,sender_agent_id,recipient_agent_id,event_type,payload,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (mid,mid,mid,"t1","tenant-a",sender,"console",event,'{"text":"hi"}',at)); c.commit()

def test_unread_read_manual_unread():
    from app.main import app
    c=TestClient(app); _msg("m1"); _msg("m2",event="dispatched",at="2026-12-15T07:01:00+00:00"); _msg("m3",sender="xuse")
    r=c.get("/inbox/unread",headers=ADMIN); assert r.status_code==200,r.text
    body=r.json(); assert body["total"]==3
    w=[a for a in body["agents"] if a["agent_id"]=="wuse"][0]
    assert w["unread"]==2 and w["high_priority"]==1
    r=c.post("/inbox/read",json={"agent_id":"wuse"},headers=ADMIN)
    assert r.json()["marked_read"]==2 and r.json()["total"]==1
    # manual unread restores latest only
    r=c.post("/inbox/unread",json={"agent_id":"wuse"},headers=ADMIN)
    assert r.json()["marked_unread"]==1 and r.json()["total"]==2
    # per-message granularity
    r=c.post("/inbox/read",json={"agent_id":"wuse","message_ids":["m2"]},headers=ADMIN)
    assert r.json()["total"]==1
