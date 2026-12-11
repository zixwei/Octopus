"""PR #66 复审 (2): set_connector_status 并发更新丢事件。

复审确认: 两个并发更新先读到 A、分别写 B 和 A 时, 后写 A 的一方按
旧值判定为 no-op 而不发事件, 事件流末条称到了 B, 库里实际是 A
(隔离 SQLite 模拟复现; 真实函数复现 45/200)。
修复: 读-改-写包在 BEGIN IMMEDIATE 事务里串行化。
本测试直接调真实函数, 用 Barrier 对齐双线程、循环多次撞交错,
断言事件链始终连续且末条 to 等于库里最终状态。
"""
import json
import threading

import pytest

from app import config
from app import storage as db


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    yield


def _reset_to_a():
    with db.connect() as conn:
        conn.execute("DELETE FROM connectors")
        conn.execute("DELETE FROM hub_events")
        conn.commit()
    db.insert_connector(
        "conn-1", "tenant-a", "acme", "REST", "v1", "1.0.0", "0.1.0",
        "api_key", "https://api.acme.example/v1", "", "", "A",
        "2026-12-10T00:00:00Z",
    )
    # insert_connector 自带 connector.registered 事件, 本测试只关心
    # connector.status.changed, 清掉以免干扰断言。
    with db.connect() as conn:
        conn.execute("DELETE FROM hub_events")
        conn.commit()


def _status_events():
    rows = db.list_hub_events_after(0, tenant_id="tenant-a")
    return [
        json.loads(r["envelope_json"])["payload"]
        for r in rows
        if r["event_type"] == "connector.status.changed"
    ]


def test_concurrent_status_updates_keep_event_chain_contiguous():
    violations = []
    for i in range(100):
        _reset_to_a()
        barrier = threading.Barrier(2)
        results = {}

        def worker(key, target):
            barrier.wait()
            results[key] = db.set_connector_status(
                "conn-1", target, tenant_id="tenant-a"
            )

        t1 = threading.Thread(target=worker, args=("t1", "B"))
        t2 = threading.Thread(target=worker, args=("t2", "A"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert results == {"t1": True, "t2": True}

        final = db.get_connector("conn-1", tenant_id="tenant-a")["status"]
        events = _status_events()
        expect_from = "A"
        chain_ok = True
        for ev in events:
            if ev["from"] != expect_from:
                chain_ok = False
                break
            expect_from = ev["to"]
        last_ok = (not events and final == "A") or (
            bool(events) and events[-1]["to"] == final
        )
        if not (chain_ok and last_ok):
            violations.append((i, final, events))
    assert violations == [], f"事件链断裂或末条与库不一致: {violations[:3]}"
