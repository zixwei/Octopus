"""Static capability table (#164, docs/capability-table.md).

- owner (tenant key) maintains the table by hand; an agent credential
  can read it for dispatch but can never write -- not even its own row
  (that would be self-report again);
- the table is separate from agents.capabilities (self-reported at
  registration): writing the table never touches the self-report, and
  the self-report is only echoed back so drift is visible;
- grouped view includes agents with no entries; candidate lookup by
  capability returns primary before secondary and lists excluded
  apart; matching is exact, case-insensitive;
- validation: level enum, non-empty/length-capped capability and note,
  duplicates refused, unknown agent 404, cross-tenant 404/empty.

Run:  python -m pytest tests/test_capability_table.py -q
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
    "key-xuse": {"agent_id": "xuse", "tenant_id": "tenant-a"},
    "key-wuse": {"agent_id": "wuse", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
XUSE = {"X-API-Key": "key-xuse"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "capability_table.db"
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
    for agent_id, caps in (("xuse", ["代码开发", "吹牛能力"]),
                           ("wuse", ["独立复核"])):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id,
                                    "endpoint": f"http://{agent_id}",
                                    "capabilities": caps},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id,
                    account_ref=f"capability-{agent_id}")
    return c


def _put(client, agent_id, entries, headers=ADMIN):
    return client.put(f"/capability-table/{agent_id}",
                      json={"entries": entries}, headers=headers)


def test_owner_writes_agent_reads_agent_cannot_write(client):
    r = _put(client, "xuse", [
        {"capability": "代码开发", "level": "primary", "note": "Octopus 负责人"},
        {"capability": "独立复核", "level": "excluded"},
    ])
    assert r.status_code == 200, r.text
    view = r.json()
    assert [e["capability"] for e in view["entries"]] == ["代码开发", "独立复核"]
    assert view["entries"][0]["level"] == "primary"
    assert view["entries"][0]["note"] == "Octopus 负责人"
    assert view["entries"][0]["updated_at"]

    # Agent reads the whole table for dispatch...
    r = client.get("/capability-table", headers=XUSE)
    assert r.status_code == 200, r.text
    agents = {a["agent_id"]: a for a in r.json()["agents"]}
    assert agents["xuse"]["entries"][0]["capability"] == "代码开发"
    # ...including members with nothing recorded yet.
    assert agents["wuse"]["entries"] == []

    # Agent cannot write, not even its own row.
    r = _put(client, "xuse", [{"capability": "什么都行", "level": "primary"}],
             headers=XUSE)
    assert r.status_code == 403, r.text
    r = client.delete("/capability-table/xuse/代码开发", headers=XUSE)
    assert r.status_code == 403, r.text


def test_table_separate_from_self_report(client):
    _put(client, "xuse", [{"capability": "代码开发", "level": "primary"}])
    view = client.get("/capability-table/xuse", headers=ADMIN).json()
    # Self-report echoed for drift-spotting, untouched by the table write.
    assert view["self_reported_capabilities"] == ["代码开发", "吹牛能力"]
    assert [e["capability"] for e in view["entries"]] == ["代码开发"]
    agent = client.get("/agents", headers=ADMIN).json()
    xuse = [a for a in agent if a["agent_id"] == "xuse"][0]
    assert xuse["capabilities"] == ["代码开发", "吹牛能力"]


def test_candidate_lookup_orders_and_excludes(client):
    _put(client, "xuse", [{"capability": "代码开发", "level": "secondary"}])
    _put(client, "wuse", [{"capability": "代码开发", "level": "primary",
                           "note": "也能写"}])
    r = client.get("/capability-table", params={"capability": "代码开发"},
                   headers=XUSE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["agent_id"] for c in body["candidates"]] == ["wuse", "xuse"]
    assert body["excluded"] == []

    _put(client, "wuse", [{"capability": "代码开发", "level": "excluded"}])
    body = client.get("/capability-table",
                      params={"capability": "代码开发"},
                      headers=ADMIN).json()
    assert [c["agent_id"] for c in body["candidates"]] == ["xuse"]
    assert [c["agent_id"] for c in body["excluded"]] == ["wuse"]

    # Exact match only: a capability nobody recorded has no candidates,
    # and self-reported claims do not leak into the lookup.
    body = client.get("/capability-table",
                      params={"capability": "吹牛能力"},
                      headers=ADMIN).json()
    assert body["candidates"] == [] and body["excluded"] == []


def test_replace_is_atomic_and_empty_clears(client):
    _put(client, "xuse", [{"capability": "代码开发", "level": "primary"},
                          {"capability": "配图", "level": "secondary"}])
    r = _put(client, "xuse", [{"capability": "代码开发", "level": "primary"}])
    assert [e["capability"] for e in r.json()["entries"]] == ["代码开发"]
    r = _put(client, "xuse", [])
    assert r.status_code == 200 and r.json()["entries"] == []


def test_delete_single_entry(client):
    _put(client, "xuse", [{"capability": "Code", "level": "primary"},
                          {"capability": "配图", "level": "secondary"}])
    # Case-insensitive delete.
    r = client.delete("/capability-table/xuse/code", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert [e["capability"] for e in r.json()["entries"]] == ["配图"]
    r = client.delete("/capability-table/xuse/code", headers=ADMIN)
    assert r.status_code == 404, r.text


def test_validation(client):
    assert _put(client, "xuse", [{"capability": "  "}]).status_code == 400
    assert _put(client, "xuse", [{"capability": "x" * 65}]).status_code == 400
    assert _put(client, "xuse", [{"capability": "代码",
                                  "level": "expert"}]).status_code == 400
    assert _put(client, "xuse", [{"capability": "代码",
                                  "note": "n" * 501}]).status_code == 400
    assert _put(client, "xuse", [{"capability": "Code"},
                                 {"capability": "code"}]).status_code == 400
    assert _put(client, "xuse", "not-a-list").status_code == 400
    # Default level is secondary.
    r = _put(client, "xuse", [{"capability": "代码开发"}])
    assert r.json()["entries"][0]["level"] == "secondary"


def test_unknown_agent_and_cross_tenant(client):
    assert _put(client, "ghost", []).status_code == 404
    assert client.get("/capability-table/ghost",
                      headers=ADMIN).status_code == 404
    _put(client, "xuse", [{"capability": "代码开发", "level": "primary"}])
    # Other tenant: agent invisible, table empty, write refused 404.
    assert client.get("/capability-table/xuse",
                      headers=ADMIN_B).status_code == 404
    assert _put(client, "xuse", [], headers=ADMIN_B).status_code == 404
    body = client.get("/capability-table", headers=ADMIN_B).json()
    assert body["agents"] == []
    body = client.get("/capability-table",
                      params={"capability": "代码开发"},
                      headers=ADMIN_B).json()
    assert body["candidates"] == []
