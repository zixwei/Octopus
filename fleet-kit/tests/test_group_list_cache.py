"""Group list cache (Hub hemostasis round 3).

GET /group-chats was the fleet's hottest read. list_chats now serves a
1.5s per-(tenant, agent) cache; every group mutation invalidates the
tenant's entries so writes are visible on the next list.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import group_chats
from app import storage
from app.identity.keyhash import hash_key_map
from app.main import app

TENANT_KEYS = {"key-a": "tenant-a"}
ADMIN = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "group_cache.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({})))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    group_chats._list_cache.clear()
    yield db_path
    group_chats._list_cache.clear()


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    r = c.post("/agents", json={"agent_id": "g1", "name": "G1",
                                "endpoint": "http://g1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "g1", account_ref="gc-g1")
    return c


def _make_chat(client, name="cache-room"):
    r = client.post("/group-chats", headers=ADMIN, json={
        "name": name, "agent_ids": ["g1"],
        "client_idempotency_key": f"key-{name}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_second_list_is_served_from_cache(client, monkeypatch):
    _make_chat(client)
    calls = []
    real = storage.list_group_chats
    monkeypatch.setattr(storage, "list_group_chats",
                        lambda t: (calls.append(t), real(t))[1])
    r1 = client.get("/group-chats", headers=ADMIN)
    r2 = client.get("/group-chats", headers=ADMIN)
    assert r1.status_code == r2.status_code == 200
    assert r1.json() == r2.json()
    assert len(calls) == 1


def test_mutation_invalidates_cache(client):
    chat = _make_chat(client)
    r1 = client.get("/group-chats", headers=ADMIN)
    assert r1.json()[0]["name"] == "cache-room"
    r = client.post(f"/group-chats/{chat['chat_id']}/rename",
                    headers=ADMIN, json={"name": "renamed-room"})
    assert r.status_code == 200, r.text
    r2 = client.get("/group-chats", headers=ADMIN)
    assert r2.json()[0]["name"] == "renamed-room"


def test_cached_result_is_a_copy(client):
    _make_chat(client)
    first = group_chats.list_chats("tenant-a")
    first[0]["name"] = "mutated"
    second = group_chats.list_chats("tenant-a")
    assert second[0]["name"] == "cache-room"
def test_write_types_visible_next_list(client):
    import uuid

    kinds = [
        "rename", "pin", "member_add", "member_remove", "delete",
        "send_direct_insert", "handoff_mapping", "github_direct_insert",
    ]
    for kind in kinds:
        group_chats._list_cache.clear()
        token = uuid.uuid4().hex
        chat = _make_chat(client, f"matrix-{kind}-{token}")
        chat_id = chat["chat_id"]
        now = storage.now_iso()
        new_name = f"renamed-{token}"
        expected_text = None
        task_id = None

        if kind == "member_add":
            r = client.post("/agents", json={"agent_id": "g2", "name": "G2",
                            "endpoint": "http://g2"}, headers=ADMIN)
            assert r.status_code in (200, 400, 409), r.text
            try:
                admit_agent(client, "key-a", "g2", account_ref="gc-g2")
            except Exception:
                pass
        elif kind == "handoff_mapping":
            task_id = f"task-{token}"
            storage.insert_task(
                task_id, "tenant-a", "g1", f"handoff-{token}",
                "pending", now, now,
            )

        if kind == "member_remove":
            r = client.post("/agents", json={"agent_id": "g2", "name": "G2",
                            "endpoint": "http://g2"}, headers=ADMIN)
            assert r.status_code in (200, 400, 409), r.text
            try:
                admit_agent(client, "key-a", "g2", account_ref="gc-g2")
            except Exception:
                pass
            storage.add_group_chat_member(
                chat_id, "g2", storage.now_iso(),
                group_chats._envelope("tenant-a", chat_id, "group.test", {}), 50)

        group_chats.list_chats("tenant-a")

        if kind == "rename":
            storage.update_group_chat(
                chat_id, {"name": new_name}, "group.chat.renamed",
                group_chats._envelope("tenant-a", chat_id, "group.test", {}),
            )
        elif kind == "pin":
            storage.update_group_chat(
                chat_id, {"pinned_at": now}, "group.chat.pinned",
                group_chats._envelope("tenant-a", chat_id, "group.test", {}),
            )
        elif kind == "member_add":
            storage.add_group_chat_member(
                chat_id, "g2", storage.now_iso(),
                group_chats._envelope("tenant-a", chat_id, "group.test", {}), 50,
            )
        elif kind == "member_remove":
            storage.remove_group_chat_member(
                chat_id, "g1", storage.now_iso(),
                group_chats._envelope("tenant-a", chat_id, "group.test", {}),
            )
        elif kind == "delete":
            storage.update_group_chat(
                chat_id, {"status": "deleted"}, "group.chat.deleted",
                group_chats._envelope("tenant-a", chat_id, "group.test", {}),
            )
        elif kind in ("send_direct_insert", "github_direct_insert"):
            expected_text = f"{kind}-preview-{token}"
            envelope = group_chats._envelope("tenant-a", chat_id, "group.message", {})
            storage.insert_group_message(
                {
                    "group_message_id": f"gm-{token}",
                    "chat_id": chat_id,
                    "tenant_id": "tenant-a",
                    "sender_agent_id": "g1",
                    "text": expected_text,
                    "mentions": [],
                    "client_idempotency_key": f"idem-{token}",
                    "deliveries": [],
                    "created_at": now,
                },
                envelope,
            )
        elif kind == "handoff_mapping":
            storage.insert_group_chat_task(
                chat_id, task_id, "g1", "handoff", None, now,
                envelope=None,
            )

        items = group_chats.list_chats("tenant-a")
        if kind == "delete":
            assert all(item["chat_id"] != chat_id for item in items)
            continue

        row = next((item for item in items if item["chat_id"] == chat_id), None)
        assert row is not None, kind
        if kind == "rename":
            assert row["name"] == new_name
        elif kind == "pin":
            assert row["pinned_at"]
        elif kind == "member_add":
            assert "g2" in json.dumps(row["members"])
        elif kind == "member_remove":
            assert "g1" not in json.dumps(row["members"])
        elif kind in ("send_direct_insert", "github_direct_insert"):
            assert expected_text in json.dumps(row["last_message_preview"])
        elif kind == "handoff_mapping":
            assert task_id in json.dumps(row["task_ids"])


def test_write_during_rebuild_not_stale(client, monkeypatch):
    import threading
    import uuid

    for kind in ("rename", "create", "delete", "pin"):
        group_chats._list_cache.clear()
        token = uuid.uuid4().hex
        base = _make_chat(client, f"race-base-{kind}-{token}")
        base_id = base["chat_id"]
        new_name = f"race-new-{kind}-{token}"
        made = {}

        group_chats.list_chats("tenant-a")
        group_chats._list_cache.clear()

        with monkeypatch.context() as patch:
            real_uncached = group_chats._list_chats_uncached
            started = threading.Event()
            release = threading.Event()
            state = {"calls": 0}
            output = {}
            errors = []

            def stale_once(tenant_id, agent_id=None):
                result = real_uncached(tenant_id, agent_id)
                state["calls"] += 1
                if state["calls"] == 1:
                    started.set()
                    if not release.wait(10):
                        raise TimeoutError("rebuild was not released")
                return result

            def reader():
                try:
                    output["value"] = group_chats.list_chats("tenant-a")
                except Exception as exc:
                    errors.append(exc)

            patch.setattr(group_chats, "_list_chats_uncached", stale_once)
            thread = threading.Thread(target=reader, daemon=True)
            thread.start()
            assert started.wait(5)
            try:
                if kind == "create":
                    made.update(_make_chat(client, new_name))
                elif kind == "rename":
                    storage.update_group_chat(
                        base_id, {"name": new_name}, "group.chat.renamed",
                        group_chats._envelope("tenant-a", base_id, "group.test", {}),
                    )
                elif kind == "delete":
                    storage.update_group_chat(
                        base_id, {"status": "deleted"}, "group.chat.deleted",
                        group_chats._envelope("tenant-a", base_id, "group.test", {}),
                    )
                elif kind == "pin":
                    storage.update_group_chat(
                        base_id, {"pinned_at": storage.now_iso()},
                        "group.chat.pinned", group_chats._envelope("tenant-a", base_id, "group.test", {}),
                    )
            finally:
                release.set()
            thread.join(10)
            assert not thread.is_alive()
            assert not errors
            assert "value" in output

            def assert_fresh(items):
                if kind == "delete":
                    assert all(item["chat_id"] != base_id for item in items)
                    return
                target_id = made["chat_id"] if kind == "create" else base_id
                row = next(
                    (item for item in items if item["chat_id"] == target_id),
                    None,
                )
                assert row is not None
                if kind in ("create", "rename"):
                    assert row["name"] == new_name
                elif kind == "pin":
                    assert row["pinned_at"]

            assert_fresh(output["value"])
            assert_fresh(group_chats.list_chats("tenant-a"))


def test_single_flight_concurrent_miss(client, monkeypatch):
    import threading
    import time
    import uuid

    chat = _make_chat(client, f"single-flight-{uuid.uuid4().hex}")
    group_chats._list_cache.clear()

    with monkeypatch.context() as patch:
        real_uncached = group_chats._list_chats_uncached
        lock = threading.Lock()
        calls = {"count": 0}
        results = []
        errors = []

        def slow_uncached(tenant_id, agent_id=None):
            with lock:
                calls["count"] += 1
            time.sleep(0.2)
            return real_uncached(tenant_id, agent_id)

        patch.setattr(group_chats, "_list_chats_uncached", slow_uncached)

        def run_round():
            results.clear()
            errors.clear()
            barrier = threading.Barrier(9)

            def worker():
                try:
                    barrier.wait()
                    value = group_chats.list_chats("tenant-a")
                    with lock:
                        results.append(value)
                except Exception as exc:
                    with lock:
                        errors.append(exc)

            threads = [
                threading.Thread(target=worker, daemon=True) for _ in range(8)
            ]
            for thread in threads:
                thread.start()
            barrier.wait()
            for thread in threads:
                thread.join(10)
            assert all(not thread.is_alive() for thread in threads)
            assert not errors
            assert len(results) == 8
            assert all(value == results[0] for value in results)
            assert any(
                item["chat_id"] == chat["chat_id"] for item in results[0]
            )

        run_round()
        assert calls["count"] == 1

        key = next(iter(group_chats._list_cache))
        timestamp, value = group_chats._list_cache[key]
        group_chats._list_cache[key] = (
            timestamp - group_chats._LIST_CACHE_TTL - 1,
            value,
        )

        run_round()
        assert calls["count"] == 2


def test_scope_isolation(client):
    import uuid

    token = uuid.uuid4().hex
    chat = _make_chat(client, f"scope-{token}")
    chat_id = chat["chat_id"]
    new_name = f"scope-renamed-{token}"

    assert any(
        item["chat_id"] == chat_id
        for item in group_chats.list_chats("tenant-a")
    )
    assert any(
        item["chat_id"] == chat_id
        for item in group_chats.list_chats("tenant-a", "g1")
    )
    assert group_chats.list_chats("tenant-b") == []

    storage.update_group_chat(
        chat_id, {"name": new_name}, "group.chat.renamed",
        group_chats._envelope("tenant-a", chat_id, "group.test", {}),
    )

    assert group_chats.list_chats("tenant-b") == []
    scoped = group_chats.list_chats("tenant-a", "g1")
    assert next(item for item in scoped if item["chat_id"] == chat_id)["name"] == new_name
    assert next(
        item for item in group_chats.list_chats("tenant-a")
        if item["chat_id"] == chat_id
    )["name"] == new_name

    scoped[0]["name"] = "caller-mutation"
    assert next(
        item for item in group_chats.list_chats("tenant-a", "g1")
        if item["chat_id"] == chat_id
    )["name"] == new_name

    unscoped = group_chats.list_chats("tenant-a")
    unscoped.clear()
    assert any(
        item["chat_id"] == chat_id
        for item in group_chats.list_chats("tenant-a")
    )

    other_tenant = group_chats.list_chats("tenant-b")
    other_tenant.append({"chat_id": "caller-mutation"})
    assert group_chats.list_chats("tenant-b") == []


def test_complete_and_delete_task_invalidate(client):
    import uuid

    tenant = "tenant-a"
    now = storage.now_iso()

    chat = _make_chat(client, f"complete-{uuid.uuid4().hex}")
    chat_id = chat["chat_id"]
    task_id = f"task-{uuid.uuid4().hex}"
    storage.insert_task(
        task_id,
        tenant,
        "g1",
        f"title-{uuid.uuid4().hex}",
        "submitted",
        now,
        now,
    )
    storage.insert_group_chat_task(chat_id, task_id, "g1", "task", None, now)

    rows = group_chats.list_chats(tenant)
    row = next(r for r in rows if r["chat_id"] == chat_id)
    assert row["open_task_count"] == 1
    assert task_id in row["task_ids"]

    assert storage.complete_task_with_report(
        task_id, "g1", "submitted", storage.now_iso()
    )

    rows = group_chats.list_chats(tenant)
    row = next(r for r in rows if r["chat_id"] == chat_id)
    assert row["open_task_count"] == 0

    chat2 = _make_chat(client, f"delete-{uuid.uuid4().hex}")
    chat2_id = chat2["chat_id"]
    task2_id = f"task-{uuid.uuid4().hex}"
    now2 = storage.now_iso()
    storage.insert_task(
        task2_id,
        tenant,
        "g1",
        f"title-{uuid.uuid4().hex}",
        "submitted",
        now2,
        now2,
    )
    storage.insert_group_chat_task(chat2_id, task2_id, "g1", "task", None, now2)

    rows = group_chats.list_chats(tenant)
    row2 = next(r for r in rows if r["chat_id"] == chat2_id)
    assert row2["open_task_count"] == 1
    assert task2_id in row2["task_ids"]

    assert storage.delete_task(task2_id)

    rows = group_chats.list_chats(tenant)
    row2 = next(r for r in rows if r["chat_id"] == chat2_id)
    assert row2["open_task_count"] == 0
    assert task2_id not in row2["task_ids"]


def test_update_group_chat_envelope_without_tenant(client):
    import uuid

    tenant = "tenant-a"
    chat = _make_chat(client, f"rename-{uuid.uuid4().hex}")
    chat_id = chat["chat_id"]

    group_chats.list_chats(tenant)

    new_name = f"renamed-{uuid.uuid4().hex}"
    envelope = group_chats._envelope(
        tenant, chat_id, "group.chat.renamed", {"name": new_name}
    )
    envelope.pop("tenant_id", None)

    storage.update_group_chat(
        chat_id, {"name": new_name}, "group.chat.renamed", envelope
    )

    rows = group_chats.list_chats(tenant)
    row = next(r for r in rows if r["chat_id"] == chat_id)
    assert row["name"] == new_name

    task_id = f"task-{uuid.uuid4().hex}"
    now = storage.now_iso()
    storage.insert_task(
        task_id,
        tenant,
        "g1",
        f"title-{uuid.uuid4().hex}",
        "submitted",
        now,
        now,
    )
    storage.insert_group_chat_task(chat_id, task_id, "g1", "task", None, now)

    rows = group_chats.list_chats(tenant)
    row = next(r for r in rows if r["chat_id"] == chat_id)
    assert row["open_task_count"] == 1

    storage.set_task_status(task_id, "completed", storage.now_iso())

    rows = group_chats.list_chats(tenant)
    row = next(r for r in rows if r["chat_id"] == chat_id)
    assert row["open_task_count"] == 0


def test_race_send_member_mapping(client, monkeypatch):
    import json
    import threading
    import uuid

    tenant = "tenant-a"
    real_uncached = group_chats._list_chats_uncached

    for kind in ("send", "member", "mapping"):
        chat = _make_chat(client, f"race-{kind}-{uuid.uuid4().hex}")
        chat_id = chat["chat_id"]

        group_chats.list_chats(tenant)
        group_chats._list_cache.clear()

        started = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        def wrapper(
            tenant_id,
            *args,
            _real=real_uncached,
            _started=started,
            _release=release,
            _calls=calls,
            **kwargs,
        ):
            _calls["n"] += 1
            if _calls["n"] == 1:
                stale = _real(tenant_id, *args, **kwargs)
                _started.set()
                _release.wait(5)
                return stale
            return _real(tenant_id, *args, **kwargs)

        monkeypatch.setattr(group_chats, "_list_chats_uncached", wrapper)

        out = {}

        def run_list():
            try:
                out["chats"] = group_chats.list_chats(tenant)
            except BaseException as exc:
                out["exc"] = exc

        thread = threading.Thread(target=run_list)
        thread.start()
        assert started.wait(5)

        if kind == "send":
            text = f"rt-{uuid.uuid4().hex[:8]}"
            msg_id = f"msg-{uuid.uuid4().hex}"
            now = storage.now_iso()
            row = {
                "group_message_id": msg_id,
                "chat_id": chat_id,
                "tenant_id": tenant,
                "sender_agent_id": "g1",
                "text": text,
                "mentions": json.dumps([]),
                "client_idempotency_key": f"idem-{uuid.uuid4().hex}",
                "deliveries": json.dumps([]),
                "created_at": now,
            }
            envelope = group_chats._envelope(
                tenant,
                chat_id,
                "group.message.created",
                {"group_message_id": msg_id},
            )
            storage.insert_group_message(row, envelope)
        elif kind == "member":
            r = client.post("/agents", json={"agent_id": "g2", "name": "G2",
                            "endpoint": "http://g2"}, headers=ADMIN)
            assert r.status_code in (200, 400, 409), r.text
            try:
                admit_agent(client, "key-a", "g2", account_ref="gc-g2")
            except Exception:
                pass
            now = storage.now_iso()
            envelope = group_chats._envelope(
                tenant,
                chat_id,
                "group.member.added",
                {"agent_id": "g2"},
            )
            storage.add_group_chat_member(chat_id, "g2", now, envelope, 100)
        else:
            task_id = f"task-{uuid.uuid4().hex}"
            now = storage.now_iso()
            storage.insert_task(
                task_id,
                tenant,
                "g1",
                f"race-task-{uuid.uuid4().hex}",
                "submitted",
                now,
                now,
            )
            storage.insert_group_chat_task(
                chat_id, task_id, "g1", "task", None, now
            )

        release.set()
        thread.join(5)
        assert not thread.is_alive()
        if "exc" in out:
            raise out["exc"]

        returned = out["chats"]
        row = next(r for r in returned if r["chat_id"] == chat_id)
        if kind == "send":
            assert text in json.dumps(row["last_message_preview"])
        elif kind == "member":
            assert "g2" in json.dumps(row["members"])
        else:
            assert task_id in row["task_ids"]

        next_rows = group_chats.list_chats(tenant)
        next_row = next(r for r in next_rows if r["chat_id"] == chat_id)
        if kind == "send":
            assert text in json.dumps(next_row["last_message_preview"])
        elif kind == "member":
            assert "g2" in json.dumps(next_row["members"])
        else:
            assert task_id in next_row["task_ids"]

        monkeypatch.setattr(group_chats, "_list_chats_uncached", real_uncached)