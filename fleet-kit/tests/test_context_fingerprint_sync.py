"""Context fingerprint incremental sync (card #cu57vx).

Variant matrix: cross-tenant / non-member / revoked member get 404
even with a matching fingerprint; cross-chat cache state never
leaks; stale/future version, malformed known maps, manifest
collision injection and ACL changes fall back to full sync; a clean
cache syncs only the delta; byte/token stats on a fixed multi-round
corpus show delta << baseline.

Run:  python -m pytest tests/test_context_fingerprint_sync.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import context_fingerprint as fp
from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
    "key-gx": {"agent_id": "gx", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "gx")}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fingerprint.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("console", "g1", "g2", "gx"):
        if agent_id == "console":
            from app.messaging import now_iso

            storage.insert_agent(agent_id, "tenant-a", "CONSOLE",
                                 "http://console", [], "Pending", now_iso())
        else:
            r = c.post("/agents", json={"agent_id": agent_id,
                                        "name": agent_id.upper(),
                                        "endpoint": f"http://{agent_id}"},
                       headers=ADMIN)
            assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"fp-{agent_id}")
    r = c.post("/group-chats", json={
        "name": "fp", "agent_ids": ["g1", "g2"],
        "client_idempotency_key": "chat-fp"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    c.chat_id = r.json()["chat_id"]
    return c


def _append(c, text, key, headers=None):
    r = c.post(f"/group-chats/{c.chat_id}/shared-context/ops", json={
        "op": "append", "text": text, "client_idempotency_key": key},
        headers=headers or KEYS["g1"])
    assert r.status_code == 200, r.text
    return r.json()


def _sync(c, body, headers=None, chat_id=None):
    return c.post(
        f"/group-chats/{chat_id or c.chat_id}/shared-context/sync",
        json=body, headers=headers or KEYS["g1"])


def _seed(c, n=5):
    view = None
    for i in range(n):
        view = _append(c, f"shared fact {i} " + "x" * 200, f"seed-{i}")
    return view


def test_delta_only_changed_and_stats(client):
    view = _seed(client)
    known = view["fingerprints"]
    r = _sync(client, {"known": known,
                       "known_manifest_fingerprint":
                           view["manifest_fingerprint"],
                       "known_version": view["version"],
                       "known_acl_version": view["acl_version"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["full_sync"] is False and body["entries"] == []
    assert body["stats"]["cache_hits"] == 5
    assert body["stats"]["hit_rate"] == 1.0

    _append(client, "new fact " + "y" * 200, "seed-new")
    r = _sync(client, {"known": known, "known_version": view["version"],
                       "known_acl_version": view["acl_version"]})
    body = r.json()
    assert body["full_sync"] is False
    assert [e["text"][:8] for e in body["entries"]] == ["new fact"]
    assert body["stats"]["delta_bytes"] < body["stats"]["baseline_bytes"]
    assert body["stats"]["delta_est_tokens"] < \
        body["stats"]["baseline_est_tokens"]


def test_clear_reports_removed_ids(client):
    view = _seed(client, 3)
    r = client.post(f"/group-chats/{client.chat_id}/shared-context/ops",
                    json={"op": "clear", "client_idempotency_key": "clr"},
                    headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    body = _sync(client, {"known": view["fingerprints"]}).json()
    assert body["entries"] == []
    assert sorted(body["removed_entry_ids"]) == \
        sorted(view["fingerprints"].keys())


def test_fingerprint_hit_never_grants_read(client):
    view = _seed(client, 2)
    known = {"known": view["fingerprints"],
             "known_manifest_fingerprint": view["manifest_fingerprint"]}
    # Non-member agent, even presenting the exact manifest: 404.
    assert _sync(client, known, headers=KEYS["gx"]).status_code == 404
    # Other tenant: 404, existence not leaked.
    assert _sync(client, known, headers=ADMIN_B).status_code == 404
    # Unknown chat: same 404.
    assert _sync(client, known, chat_id="gc-nope").status_code == 404


def test_revoked_member_404_and_acl_change_full_sync(client):
    view = _seed(client, 3)
    known = {"known": view["fingerprints"],
             "known_acl_version": view["acl_version"],
             "known_version": view["version"]}
    assert _sync(client, known, headers=KEYS["g2"]).status_code == 200
    r = client.post(
        f"/group-chats/{client.chat_id}/members/g2/remove", json={},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    # Revoked: hit rate is irrelevant, no text, same 404.
    assert _sync(client, known, headers=KEYS["g2"]).status_code == 404
    # Remaining member: ACL version changed -> one full resync.
    body = _sync(client, known, headers=KEYS["g1"]).json()
    assert body["full_sync"] is True and body["reason"] == "acl_changed"
    assert len(body["entries"]) == 3
    assert body["acl_version"] != view["acl_version"]


def test_cross_chat_cache_never_leaks(client):
    view = _seed(client, 2)
    r = client.post("/group-chats", json={
        "name": "other", "agent_ids": ["g1"],
        "client_idempotency_key": "chat-other"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    other = r.json()["chat_id"]
    # Present chat A's cache state to chat B: B has no entries, A's
    # ids come back only as removed, no A text anywhere.
    body = _sync(client, {"known": view["fingerprints"]},
                 chat_id=other).json()
    assert body["entries"] == []
    assert sorted(body["removed_entry_ids"]) == \
        sorted(view["fingerprints"].keys())
    assert "shared fact" not in json.dumps(body)


@pytest.mark.parametrize("known", [
    "not-a-dict",
    ["list"],
    42,
    {"ctx-1": "not-hex"},
    {"ctx-1": "A" * 64},
    {"ctx-1": 123},
    {"": "a" * 64},
    {"x" * 129: "a" * 64},
    {f"ctx-{i}": "a" * 64 for i in range(1001)},
])
def test_malformed_known_falls_back_full(client, known):
    _seed(client, 2)
    body = _sync(client, {"known": known}).json()
    assert body["full_sync"] is True
    assert body["reason"] == "malformed_known"
    assert len(body["entries"]) == 2


@pytest.mark.parametrize("known_version", [-1, 999, "3", 1.5, True])
def test_stale_or_future_version_falls_back_full(client, known_version):
    view = _seed(client, 2)
    body = _sync(client, {"known": view["fingerprints"],
                          "known_version": known_version}).json()
    assert body["full_sync"] is True
    assert body["reason"] == "stale_or_future_version"
    assert len(body["entries"]) == 2


def test_manifest_collision_injection_falls_back_full(client):
    view = _seed(client, 3)
    # Manifest claims identical state, per-entry map disagrees.
    forged = dict(view["fingerprints"])
    forged[next(iter(forged))] = "0" * 64
    body = _sync(client, {
        "known": forged,
        "known_manifest_fingerprint": view["manifest_fingerprint"]}).json()
    assert body["full_sync"] is True
    assert body["reason"] == "manifest_inconsistent"
    assert len(body["entries"]) == 3
    # Malformed manifest likewise.
    body = _sync(client, {"known": view["fingerprints"],
                          "known_manifest_fingerprint": "zz"}).json()
    assert body["full_sync"] is True
    assert body["reason"] == "malformed_manifest"


def test_fingerprint_covers_mutable_fields_and_scope():
    entry = {"entry_id": "ctx-1", "text": "fact",
             "author_agent_id": "g1", "created_at": "2026-12-18T00:00:00Z"}
    acl = fp.acl_version("tenant-a", "gc-1", ["g1", "g2"])
    base = fp.entry_fingerprint("tenant-a", "gc-1", acl, entry)
    for mutated in (
            {**entry, "text": "fact2"},
            {**entry, "author_agent_id": "g2"},
            {**entry, "created_at": "2026-12-18T00:00:01Z"},
            {**entry, "entry_id": "ctx-2"}):
        assert fp.entry_fingerprint("tenant-a", "gc-1", acl, mutated) != base
    # Scope: tenant, chat and ACL membership all bind the fingerprint.
    assert fp.entry_fingerprint("tenant-b", "gc-1", acl, entry) != base
    assert fp.entry_fingerprint("tenant-a", "gc-2", acl, entry) != base
    acl2 = fp.acl_version("tenant-a", "gc-1", ["g1"])
    assert acl2 != acl
    assert fp.entry_fingerprint("tenant-a", "gc-1", acl2, entry) != base
    # Fingerprint itself carries no entry text.
    assert "fact" not in base


def test_legacy_entry_without_id_always_in_delta():
    acl = fp.acl_version("tenant-a", "gc-1", ["g1"])
    entries = [{"text": "legacy no id", "author_agent_id": "g1"},
               {"entry_id": "ctx-1", "text": "fact",
                "author_agent_id": "g1", "created_at": "t"}]
    known = {"ctx-1": fp.entry_fingerprint("tenant-a", "gc-1", acl,
                                           entries[1])}
    body = fp.sync_delta("tenant-a", "gc-1", acl, 2, entries, known)
    assert body["full_sync"] is False
    assert [e["text"] for e in body["entries"]] == ["legacy no id"]
    assert body["stats"]["cache_hits"] == 1


def test_multi_round_corpus_delta_beats_baseline(client):
    """Fixed corpus: 20 entries, then 10 rounds each appending one
    entry and syncing with the previous cache. Raw counts are
    printed by assertion messages so they can be recomputed."""
    view = _seed(client, 20)
    known, acl, version = (view["fingerprints"], view["acl_version"],
                           view["version"])
    baseline_total = delta_total = 0
    for round_no in range(10):
        _append(client, f"round {round_no} update " + "z" * 200,
                f"round-{round_no}")
        body = _sync(client, {"known": known, "known_version": version,
                              "known_acl_version": acl}).json()
        assert body["full_sync"] is False
        assert len(body["entries"]) == 1
        baseline_total += body["stats"]["baseline_bytes"]
        delta_total += body["stats"]["delta_bytes"]
        known, version = body["fingerprints"], body["version"]
    assert delta_total < baseline_total // 2, (
        f"baseline_bytes={baseline_total} delta_bytes={delta_total}")
