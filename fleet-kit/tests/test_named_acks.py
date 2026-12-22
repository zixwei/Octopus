"""Taskflow step 2 (#zp39yv N5+N6): named-ack ledger + presence.

Acceptance 1-15 of octopus-taskflow-step2-design-20261222.md plus the
B9 input-shape family and variant matrix. Service-level with a fake
clock; HTTP shape checks go through the real routes.

Run:  python -m pytest tests/test_named_acks.py -q
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

T0 = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
TENANT = "tenant-a"
AGENTS = ("guse", "muse", "xuse", "wuse", "yuse", "zuse", "cue")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "named.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"key-a": TENANT,
                                                "key-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({
        "key-guse": {"agent_id": "guse", "tenant_id": TENANT},
        "key-muse": {"agent_id": "muse", "tenant_id": TENANT},
        "key-wuse": {"agent_id": "wuse", "tenant_id": TENANT},
    })))
    monkeypatch.setenv("AI_FLEET_FLEET_LEAD_AGENT",
                       json.dumps({TENANT: "muse"}))
    monkeypatch.setenv("AI_FLEET_ROSTER",
                       json.dumps(["wuse", "xuse", "muse"]))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    for a in AGENTS:
        db.insert_agent(a, TENANT, a.title(), f"http://{a}", [], "Active",
                        T0.isoformat())
    yield db_path


@pytest.fixture
def na():
    from app import named_acks
    return named_acks


def book(na, ref="m1", sender="muse", named=("guse",), text="",
         structured=None, at=T0):
    return na.book_group_message(
        TENANT, message_ref=ref, sender=sender, text=text,
        structured_mentions=list(structured if structured is not None
                                 else named),
        member_ids=set(AGENTS), now=at)


def rows(na, **kw):
    return na.list_named(TENANT, is_tenant=True, **kw)


# 1. precise books; @all / broadcast / self do not
def test_01_precise_books_all_broadcast_self_do_not(na):
    assert book(na, "m1", structured=["guse"]) == ["guse"]
    assert book(na, "m2", structured=["all"]) == []
    assert book(na, "m3", text="@all hi", structured=[]) == []
    assert book(na, "m4", structured=[]) == []
    assert book(na, "m5", sender="guse", structured=["guse"]) == []
    # @all mixed with a precise mention: only the precise one books
    assert book(na, "m6", structured=["all", "wuse"]) == ["wuse"]
    assert [r["message_ref"] for r in rows(na)] == ["m1", "m6"]


# 2. ack settles; reply settles; read does not
def test_02_ack_reply_settle_read_does_not(na):
    book(na, "m1")
    book(na, "m2")
    # merely listing/reading settles nothing
    assert rows(na, state="open")
    r = na.ack(TENANT, auth_agent_id="guse", channel="hub",
               message_ref="m1", now=T0)
    assert r["state"] == "acked" and r["ack_kind"] == "ack"
    r = na.ack(TENANT, auth_agent_id="guse", channel="hub",
               message_ref="m2", kind="reply", now=T0)
    assert r["state"] == "acked" and r["ack_kind"] == "reply"


# 3. duplicate booking one row; duplicate ack idempotent
def test_03_dedupe_and_idempotent_ack(na):
    book(na, "m1")
    assert book(na, "m1") == []
    assert len(rows(na)) == 1
    na.ack(TENANT, auth_agent_id="guse", channel="hub", message_ref="m1")
    r = na.ack(TENANT, auth_agent_id="guse", channel="hub", message_ref="m1")
    assert r["state"] == "acked" and len(rows(na)) == 1


# 4 + 8. ladder order, repeat sweep no re-fire, 7d expire, reminded_at
def test_04_08_ladder_and_reminded_at(na):
    book(na, "m1")
    na.report_presence(TENANT, auth_agent_id="muse",
                       payload={"state": "idle", "source": "watch"},
                       now=T0 + timedelta(minutes=61))
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "muse"],
                   now=T0 + timedelta(minutes=31))
    assert [x["named_for"] for x in rep["reminded"]] == ["guse"]
    assert rows(na)[0]["reminded_at"] is not None
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "muse"],
                   now=T0 + timedelta(minutes=32))
    assert rep["reminded"] == []
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "muse"],
                   now=T0 + timedelta(minutes=61))
    assert rep["escalated"] == [{"channel": "hub", "message_ref": "m1",
                                 "named_for": "guse", "to": "muse"}]
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "muse"],
                   now=T0 + timedelta(minutes=62))
    assert rep["escalated"] == []
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "muse"],
                   now=T0 + timedelta(days=7, minutes=1))
    assert [x["message_ref"] for x in rep["expired"]] == ["m1"]
    assert rows(na)[0]["state"] == "expired"


# 5. delete voids; mirror parses for/@, unresolved not booked, no double
def test_05_void_and_mirror(na):
    book(na, "m1")
    assert na.void_message(TENANT, channel="hub", message_ref="m1") == 1
    assert rows(na)[0]["state"] == "void"
    out = na.mirror(TENANT, {"message_ref": "cw1", "sender": "muse",
                             "original_at": T0.isoformat(),
                             "for": "guse", "text": "@wuse 看一下 @nobody"},
                    now=T0)
    assert sorted(out["booked"]) == ["guse", "wuse"]
    assert out["unresolved"] == ["nobody"]
    out = na.mirror(TENANT, {"message_ref": "cw1", "sender": "muse",
                             "original_at": T0.isoformat(), "for": "guse"},
                    now=T0)
    assert out["booked"] == []  # replay: no double row


# 6. presence does not renew lease; lost exits candidates; not_connected
def test_06_presence_lifecycle(na):
    from app import fleet
    board_before = fleet.read_board(TENANT)
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "idle", "source": "watch"}, now=T0)
    board_after = fleet.read_board(TENANT)
    assert board_after.status_table == board_before.status_table
    view = na.presence_view(TENANT, now=T0)
    core = {e["agent_id"]: e for e in view["core"]}
    assert core["guse"]["state"] == "idle" and core["guse"]["online"]
    assert core["xuse"]["state"] == "not_connected"
    assert [e["agent_id"] for e in view["others"]] == ["cue"]
    # stale -> lost, out of candidates; fresh report back in
    later = T0 + timedelta(minutes=31)
    assert na.presence_view(TENANT, now=later)["core"][0]["state"] == "lost"
    assert na.eligible_candidates(TENANT, ["guse"], now=later) == []
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "working", "source": "watch"},
                       now=later)
    assert na.eligible_candidates(TENANT, ["guse"], now=later) == ["guse"]


# 7. board counts match table; stranger read 403
def test_07_board_summary_and_read_guard(na):
    book(na, "m1")
    book(na, "m2", structured=["wuse"])
    s = na.board_summary(TENANT, now=T0 + timedelta(minutes=10))
    assert s["named_acks_open"] == 2
    assert s["named_acks_oldest_open_seconds"] == 600
    with pytest.raises(na.NamedAckError) as e:
        na.list_named(TENANT, named_for="guse", requester="wuse",
                      lead="muse")
    assert e.value.status == 403
    assert na.list_named(TENANT, named_for="guse", requester="guse",
                         lead="muse")
    assert na.list_named(TENANT, named_for="guse", requester="muse",
                         lead="muse")


# 9. mirror missing fields 422; late mirror lands on its rung
def test_09_mirror_late_rungs(na):
    for bad in ({"message_ref": "x", "original_at": T0.isoformat()},
                {"message_ref": "x", "sender": "muse"}):
        with pytest.raises(na.NamedAckError) as e:
            na.mirror(TENANT, bad, now=T0)
        assert e.value.status == 422
    na.mirror(TENANT, {"message_ref": "late70", "sender": "muse",
                       "original_at": T0.isoformat(), "for": "guse"},
              now=T0 + timedelta(minutes=70))
    na.report_presence(TENANT, auth_agent_id="muse",
                       payload={"state": "idle", "source": "watch"},
                       now=T0 + timedelta(minutes=70))
    rep = na.sweep(TENANT, lead="muse", roster=["muse"],
                   now=T0 + timedelta(minutes=70))
    assert rep["reminded"] == []
    assert [x["message_ref"] for x in rep["escalated"]] == ["late70"]
    na.mirror(TENANT, {"message_ref": "late8d", "sender": "muse",
                       "original_at": T0.isoformat(), "for": "guse"},
              now=T0 + timedelta(days=8))
    rep = na.sweep(TENANT, lead="muse", roster=["muse"],
                   now=T0 + timedelta(days=8))
    assert [x["message_ref"] for x in rep["expired"]] == ["late70", "late8d"]


# 10. same ref across channels does not collide [B3]
def test_10_channel_in_unique_key(na):
    book(na, "same")
    na.mirror(TENANT, {"message_ref": "same", "sender": "muse",
                       "original_at": T0.isoformat(), "for": "guse"}, now=T0)
    assert len(rows(na)) == 2
    assert {r["channel"] for r in rows(na)} == {"hub", "crosswalk_mirror"}


# 11. impersonated ack / presence 403, nothing written [B4]
def test_11_identity_binding(na):
    book(na, "m1")
    with pytest.raises(na.NamedAckError) as e:
        na.ack(TENANT, auth_agent_id="wuse", channel="hub",
               message_ref="m1", claimed_agent_id="guse")
    assert e.value.status == 403
    assert rows(na)[0]["state"] == "open"
    with pytest.raises(na.NamedAckError) as e:
        na.report_presence(TENANT, auth_agent_id="wuse",
                           payload={"agent_id": "guse", "state": "idle",
                                    "source": "watch"}, now=T0)
    assert e.value.status == 403
    assert na.presence_rows(TENANT) == {}


# 12. same role two tenants do not cross [B5]
def test_12_presence_tenant_isolation(na):
    from app import storage as db
    db.insert_agent("guse-b", "tenant-b", "Guse", "http://x", [], "Active",
                    T0.isoformat())
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "idle", "source": "watch"}, now=T0)
    na.report_presence("tenant-b", auth_agent_id="guse",
                       payload={"state": "working", "source": "watch"},
                       now=T0)
    assert na.presence_rows(TENANT)["guse"]["state"] == "idle"
    assert na.presence_rows("tenant-b")["guse"]["state"] == "working"
    view_b = na.presence_view("tenant-b", now=T0)
    assert [e["agent_id"] for e in view_b["core"] + view_b["others"]] == ["guse-b"]


# 13. edit/delete/late-ack transitions [B6]
def test_13_transitions(na):
    book(na, "m1", structured=["guse"])
    # edit adds wuse from edit time, removes guse (open -> void)
    na.edit_message(TENANT, channel="hub", message_ref="m1", sender="muse",
                    new_named=["wuse"], edited_at=T0 + timedelta(minutes=5))
    by = {r["named_for"]: r for r in rows(na)}
    assert by["guse"]["state"] == "void"
    assert by["wuse"]["state"] == "open"
    assert by["wuse"]["created_at"].startswith("2026-12-22T08:05")
    # acked never rolls back on edit or delete
    na.ack(TENANT, auth_agent_id="wuse", channel="hub", message_ref="m1")
    na.edit_message(TENANT, channel="hub", message_ref="m1", sender="muse",
                    new_named=[], edited_at=T0 + timedelta(minutes=6))
    na.void_message(TENANT, channel="hub", message_ref="m1")
    by = {r["named_for"]: r for r in rows(na)}
    assert by["wuse"]["state"] == "acked"
    # expired + late ack -> acked late; void + ack -> 409
    book(na, "m2")
    na.sweep(TENANT, lead="muse", roster=[], now=T0 + timedelta(days=8))
    r = na.ack(TENANT, auth_agent_id="guse", channel="hub",
               message_ref="m2", now=T0 + timedelta(days=8))
    assert r["state"] == "acked" and r["late"] is True
    with pytest.raises(na.NamedAckError) as e:
        na.ack(TENANT, auth_agent_id="guse", channel="hub", message_ref="m1")
    assert e.value.status == 409


# 14. escalation fallback [B7]
def test_14_escalation_fallback(na):
    for a in ("wuse", "xuse", "muse"):
        na.report_presence(TENANT, auth_agent_id=a,
                           payload={"state": "idle", "source": "watch"},
                           now=T0 + timedelta(minutes=61))
    # lead named -> roster first online non-named
    book(na, "m1", sender="guse", structured=["muse"])
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "xuse", "muse"],
                   now=T0 + timedelta(minutes=61))
    assert rep["escalated"][0]["to"] == "wuse"
    # lead lost -> same fallback
    book(na, "m2", structured=["guse"])
    na.report_presence(TENANT, auth_agent_id="wuse",
                       payload={"state": "idle", "source": "watch"},
                       now=T0 + timedelta(minutes=92))
    rep = na.sweep(TENANT, lead="muse", roster=["wuse", "xuse", "muse"],
                   now=T0 + timedelta(minutes=92))
    # muse presence is stale (>30m) so the roster fallback fires
    assert rep["escalated"][0]["to"] == "wuse"
    # no fallback at all -> ledger + report, never silent
    book(na, "m3", structured=["guse"])
    rep = na.sweep(TENANT, lead="muse", roster=[],
                   now=T0 + timedelta(days=2))
    assert [x["message_ref"] for x in rep["escalation_undeliverable"]] == ["m3"]
    from app import storage as db
    events = [e["event_type"] for e in db.list_task_ledger(TENANT, "fleet")]
    assert "named_ack.escalation_undeliverable" in events


# 15. alias resolution against registry, not roster [B8]
def test_15_alias_and_registry_authority(na):
    # display name alias (name=Guse) resolves; unregistered does not;
    # roster-only name (in AI_FLEET_ROSTER, not registered) does not
    out = book(na, "m1", text="@Guse @ghost @wuse", structured=[])
    assert sorted(out) == ["guse", "wuse"]
    from app import storage as db
    events = db.list_task_ledger(TENANT, "fleet")
    assert any(e["event_type"] == "named_ack.parse_unresolved"
               and e["detail"]["token"] == "ghost" for e in events)
    # code span / email / url tokens never parse
    assert book(na, "m2", text="`@xuse` a@xuse.com https://x/@xuse",
                structured=[]) == []


# B9 shape family: four bad shapes, 422, nothing written
def test_b9_bad_shapes(na):
    with pytest.raises(na.NamedAckError) as e:
        na.book_group_message(TENANT, message_ref="m1", sender="muse",
                              text="", structured_mentions="guse")
    assert e.value.status == 422
    with pytest.raises(na.NamedAckError):
        na.record_named(TENANT, channel="hub", message_ref="m1",
                        sender="muse", named_for=[123])
    with pytest.raises(na.NamedAckError):
        na.mirror(TENANT, {"message_ref": "x", "sender": "muse",
                           "original_at": T0.isoformat(),
                           "for": {"nested": 1}}, now=T0)
    with pytest.raises(na.NamedAckError):
        na.mirror(TENANT, ["not", "an", "object"], now=T0)
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "idle", "source": "watch"}, now=T0)
    for bad in ({"state": "sleeping", "source": "watch"},
                {"state": "idle", "source": "watch", "at": "not-a-time"},
                {"state": "idle"},
                {"state": "idle", "source": "watch", "extra": {"n": 1}},
                {"state": "lost", "source": "watch"}):
        with pytest.raises(na.NamedAckError) as e:
            na.report_presence(TENANT, auth_agent_id="guse", payload=bad,
                               now=T0)
        assert e.value.status == 422
    assert na.presence_rows(TENANT)["guse"]["state"] == "idle"
    assert rows(na) == []


# variant matrix: dup/non-member mentions, ack-vs-sweep race, reply to
# missing post, empty roster, presence/heartbeat cross-report
def test_variant_matrix(na):
    assert book(na, "m1", structured=["guse", "guse", "outsider"]) == ["guse"]
    # ack at 59:59 wins; sweep at 60:00 escalates nothing
    na.ack(TENANT, auth_agent_id="guse", channel="hub", message_ref="m1",
           now=T0 + timedelta(minutes=59, seconds=59))
    rep = na.sweep(TENANT, lead="muse", roster=["muse"],
                   now=T0 + timedelta(minutes=60))
    assert rep["escalated"] == [] and rep["reminded"] == []
    with pytest.raises(na.NamedAckError) as e:
        na.ack(TENANT, auth_agent_id="guse", channel="hub",
               message_ref="no-such-post", kind="reply")
    assert e.value.status == 404
    assert na.eligible_candidates(TENANT, ["unknown-role"], now=T0) == []
    # presence and lease heartbeat do not overwrite each other
    from app import fleet
    fleet.heartbeat(TENANT, {"agent_id": "guse", "tenant_id": TENANT},
                    "idle")
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "working", "source": "watch"},
                       now=T0)
    assert na.presence_rows(TENANT)["guse"]["state"] == "working"
    assert fleet.read_board(TENANT).status_table["guse"].status.value == "idle"


# HTTP routes: ack identity, presence, mirror guard, board fields
def test_http_routes(na):
    from app.main import app
    c = TestClient(app)
    book(na, "m1")
    r = c.post("/fleet/named-acks/m1/ack", json={"agent_id": "guse"},
               headers={"X-API-Key": "key-wuse"})
    assert r.status_code == 403
    r = c.post("/fleet/named-acks/m1/ack", json={},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 200 and r.json()["state"] == "acked"
    r = c.post("/fleet/presence", json={"state": "idle", "source": "watch"},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 200
    r = c.post("/fleet/presence", json={"state": "bad", "source": "watch"},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 422
    r = c.post("/fleet/named-acks/mirror",
               json={"message_ref": "cw9", "sender": "muse",
                     "original_at": T0.isoformat(), "for": "guse"},
               headers={"X-API-Key": "key-wuse"})
    assert r.status_code == 403  # not lead, not tenant
    r = c.get("/fleet/board", headers={"X-API-Key": "key-a"})
    assert r.status_code == 200
    body = r.json()
    assert body["named_acks_open"] == 0
    # taskflow step 3 B6 v3: server_time anchor present, ISO parseable
    from datetime import datetime
    assert datetime.fromisoformat(body["server_time"]) is not None
    assert [e["agent_id"] for e in body["presence"]["core"]] == list(AGENTS[:6])
    r = c.get("/fleet/named-acks?named_for=guse",
              headers={"X-API-Key": "key-wuse"})
    assert r.status_code == 403


# review B-1/B-2/B-3 (wuse exact-head a021084b FAIL): shape matrix for
# channel/named_for/message_ref/reason + future presence at, all 422,
# nothing written, row state untouched
def test_review_b1_b2_shape_matrix(na):
    book(na, "m1")
    bad = [{"x": 1}, ["hub"], 123, True, None, ""]
    for v in bad:
        for fn in (
            lambda v=v: na.ack(TENANT, auth_agent_id="guse", channel=v,
                               message_ref="m1", now=T0),
            lambda v=v: na.void_one(TENANT, channel="hub", message_ref="m1",
                                    named_for=v, now=T0),
            lambda v=v: na.void_message(TENANT, channel=v, message_ref="m1",
                                        now=T0),
            lambda v=v: na.record_named(TENANT, channel=v, message_ref="m2",
                                        sender="muse", named_for=["guse"],
                                        now=T0),
        ):
            with pytest.raises(na.NamedAckError) as e:
                fn()
            assert e.value.status == 422
    for v in [{"x": 1}, ["m1"], 123, True]:
        with pytest.raises(na.NamedAckError) as e:
            na.ack(TENANT, auth_agent_id="guse", channel="hub",
                   message_ref=v, now=T0)
        assert e.value.status == 422
        with pytest.raises(na.NamedAckError) as e:
            na.void_one(TENANT, channel="hub", message_ref="m1",
                        named_for="guse", reason=v, now=T0)
        assert e.value.status == 422
    # unknown-but-string channel still 422; original row untouched
    with pytest.raises(na.NamedAckError):
        na.ack(TENANT, auth_agent_id="guse", channel="telegram",
               message_ref="m1", now=T0)
    assert [r["state"] for r in rows(na)] == ["open"]


def test_review_b3_future_presence_at(na):
    for delta in (timedelta(days=365), timedelta(hours=1),
                  timedelta(minutes=6)):
        with pytest.raises(na.NamedAckError) as e:
            na.report_presence(
                TENANT, auth_agent_id="guse",
                payload={"state": "idle", "source": "watch",
                         "at": (T0 + delta).isoformat()}, now=T0)
        assert e.value.status == 422
    assert na.presence_rows(TENANT) == {}
    # within skew allowance and past at both accepted; stale still lost
    na.report_presence(TENANT, auth_agent_id="guse",
                       payload={"state": "idle", "source": "watch",
                                "at": (T0 + timedelta(minutes=4)).isoformat()},
                       now=T0)
    assert na.presence_state_of(
        na.presence_rows(TENANT)["guse"], T0 + timedelta(minutes=36)) == "lost"
    for v in [{"x": 1}, ["t"], 123, True]:
        with pytest.raises(na.NamedAckError) as e:
            na.report_presence(TENANT, auth_agent_id="guse",
                               payload={"state": "idle", "source": "watch",
                                        "at": v}, now=T0)
        assert e.value.status == 422


def test_review_b1_b2_http_422_not_500(na):
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    book(na, "m1")
    r = c.post("/fleet/named-acks/m1/ack", json={"channel": {"x": 1}},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 422
    r = c.post("/fleet/named-acks/m1/ack", json={"channel": ["hub"]},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 422
    r = c.post("/fleet/named-acks/m1/void", json={"named_for": {"x": 1}},
               headers={"X-API-Key": "key-muse"})
    assert r.status_code == 422
    r = c.post("/fleet/presence",
               json={"state": "idle", "source": "watch",
                     "at": (datetime.now(timezone.utc)
                            + timedelta(days=365)).isoformat()},
               headers={"X-API-Key": "key-guse"})
    assert r.status_code == 422
    assert [row["state"] for row in rows(na)] == ["open"]
