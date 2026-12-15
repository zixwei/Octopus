#!/usr/bin/env python3
"""Router -> timeline/audit event harness (Buildathon #b9f7g0 attempt 6).

Bridges the Skill Router core (#tqjxcm, xuse) to the display layer
contract merged in PR #179 (see docs/buildathon-timeline-audit.md and
app/timeline.ROUTER_EVENT_TYPES). The router core is not in this repo
yet, so this harness pins the integration seam from the display side:

  router JSON output  --map-->  task_ledger router events
  (task_understood / skill_search / skill_selected / risk_blocked /
   risk_allowed)  --record_ledger (in-process)-->  timeline +
  audit-page read models

There is no HTTP endpoint that writes ledger rows (record_ledger is
in-process storage API, same as demo_timeline.py notes), so the real
integration runs the router in-process with the Hub, or a future HTTP
write endpoint reuses ``map_router_output`` + ``validate_events`` here.

Modes:
  map       router JSON (file or stdin) -> validated events JSON
  selftest  synthetic router samples -> in-process Hub (TestClient):
            writes the mapped events for a fresh task and asserts the
            timeline + audit-page read models show them as router
            events. Synthetic samples only prove the harness path;
            they are not router output and not a real integration run.
  emit      map + write events into a Hub DB in-process
            (AI_FLEET_DB env, --tenant/--task-id), for the day the
            real router output exists.

Router JSON input (tolerant; unknown keys ignored):
  {
    "task": "...", "summary": "...", "intent": "...",   # any subset
    "query": "...",
    "hits": [{"slug": "...", "score": 0.9}, ...],       # or "candidates"
    "selected": {"slug": "...", "score": 0.9, "reason": "..."},
    "recommended": [{"slug": "...", "score": 0.9, "reason": "..."}],
    "blocked": [{"slug": "...", "risk": "money", "reason": "..."}],
    "allowed": [{"slug": "...", "risk": "low"}],
    "warnings": [{"slug": "...", "risk": "execute-code"}]
  }
A hit may also carry "decision": "selected"|"blocked"|"allowed"|"warned"
plus "risk"/"reason"; explicit selected/blocked lists win on conflict.

Real router output (octopus-skill-router @ 8b387cd, #b9f7g0#7) is
also accepted: {task, task_type, keywords, candidates: [{slug,
score, action: ok|warn|strong-warning|block, risk_hits: [{label,
action}], confirmations_required?}], recommended: <slug string>,
pending_confirmation: [slug]}. intent <- task_type, query <-
keywords; block -> risk_blocked; strong-warning -> risk_blocked
with risk "strong-warning:<labels>" plus confirmations_required /
pending_confirmation detail flags (the five-event contract has no
pending state, and a pending slug must not read as allowed);
warn -> risk_allowed "warn:<labels>"; a recommended slug string
-> skill_selected when its candidate action is ok/warn. Explicit
selected/blocked/allowed lists and per-hit decision still win.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

# Contract from PR #179 (app/timeline.ROUTER_EVENT_TYPES + doc table).
ROUTER_EVENT_TYPES = (
    "task_understood",   # detail: {summary, intent?}
    "skill_search",      # detail: {query, hits: [{slug, score}]}
    "skill_selected",    # detail: {slug, score, reason}
    "risk_blocked",      # detail: {slug, risk, reason}
    "risk_allowed",      # detail: {slug, risk}
)
_REQUIRED = {
    "task_understood": ("summary",),
    "skill_search": ("query", "hits"),
    "skill_selected": ("slug", "score", "reason"),
    "risk_blocked": ("slug", "risk", "reason"),
    "risk_allowed": ("slug", "risk"),
}
_SENSITIVE = ("secret", "token", "password", "passwd", "api_key",
              "apikey", "cookie", "credential")


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _slug_score_reason(item, default_reason=""):
    item = item or {}
    return (str(item.get("slug") or item.get("name") or "").strip(),
            _num(item.get("score")),
            str(item.get("reason") or default_reason or "").strip())


def map_router_output(router: dict) -> list[dict]:
    """Router JSON -> ordered ledger events [{event_type, detail}]."""
    if not isinstance(router, dict):
        raise ValueError("router output must be a JSON object")
    events: list[dict] = []

    summary = str(router.get("summary") or router.get("task")
                  or router.get("query") or "").strip()
    if summary:
        detail = {"summary": summary}
        intent = str(router.get("intent")
                     or router.get("task_type") or "").strip()
        if intent:
            detail["intent"] = intent
        events.append({"event_type": "task_understood", "detail": detail})

    hits_raw = router.get("hits") or router.get("candidates") or []
    hits, decided, risk_by_slug = [], {}, {}
    for h in hits_raw if isinstance(hits_raw, list) else []:
        slug, score, reason = _slug_score_reason(h)
        if not slug:
            continue
        hits.append({"slug": slug, "score": score})
        decision = str((h or {}).get("decision") or "").strip().lower()
        if decision in ("blocked", "allowed", "warned", "selected"):
            decided[slug] = (decision, h)
        # Real router shape: per-candidate action + risk_hits labels.
        # An explicit decision above still wins on conflict.
        labels = [str(x.get("label"))
                  for x in (h or {}).get("risk_hits") or []
                  if isinstance(x, dict) and x.get("label")]
        if labels:
            risk_by_slug[slug] = ",".join(labels)
        action = str((h or {}).get("action")
                     or (h or {}).get("risk_verdict") or ""
                     ).strip().lower()
        if slug not in decided and action in ("block", "strong-warning",
                                              "warn"):
            decided[slug] = ({"block": "blocked",
                              "strong-warning": "strong-warning",
                              "warn": "warned"}[action], h)
    keywords = router.get("keywords")
    kw_query = (" ".join(str(k) for k in keywords)
                if isinstance(keywords, list) else "")
    query = str(router.get("query") or kw_query or summary or "").strip()
    if query or hits:
        events.append({"event_type": "skill_search",
                       "detail": {"query": query, "hits": hits}})

    selected: dict[str, dict] = {}
    sel = router.get("selected")
    if isinstance(sel, dict):
        slug, score, reason = _slug_score_reason(sel, "selected by router")
        if slug:
            selected[slug] = {"slug": slug, "score": score, "reason": reason}
    rec = router.get("recommended")
    if isinstance(rec, str) and rec.strip():
        # Real router shape: recommended is a slug string. Select it
        # only when its candidate action is ok/warn; a blocked or
        # strong-warning slug is never selected here.
        slug = rec.strip()
        cand = next((h for h in hits_raw
                     if isinstance(h, dict)
                     and str(h.get("slug") or "") == slug), None) \
            if isinstance(hits_raw, list) else None
        cand_action = str((cand or {}).get("action")
                          or (cand or {}).get("risk_verdict") or "ok"
                          ).strip().lower()
        if cand_action in ("ok", "warn"):
            _, score, _ = _slug_score_reason(cand or {"slug": slug})
            selected.setdefault(slug, {
                "slug": slug, "score": score,
                "reason": (f"top {cand_action} candidate; "
                           "recommended by router")})
    else:
        for item in rec or []:
            slug, score, reason = _slug_score_reason(
                item, "recommended by router")
            if slug:
                selected.setdefault(slug, {"slug": slug, "score": score,
                                           "reason": reason})
    for slug, (decision, h) in decided.items():
        if decision == "selected" and slug not in selected:
            _, score, reason = _slug_score_reason(h, "selected by router")
            selected[slug] = {"slug": slug, "score": score, "reason": reason}

    blocked: dict[str, dict] = {}
    for item in router.get("blocked") or []:
        slug, _, reason = _slug_score_reason(item, "blocked by router")
        if slug:
            blocked[slug] = {"slug": slug,
                             "risk": str((item or {}).get("risk") or "unspecified"),
                             "reason": reason}
    for slug, (decision, h) in decided.items():
        if decision == "blocked" and slug not in blocked:
            _, _, reason = _slug_score_reason(h, "blocked by router")
            blocked[slug] = {"slug": slug,
                             "risk": str((h or {}).get("risk")
                                         or risk_by_slug.get(slug)
                                         or "unspecified"),
                             "reason": reason}
        if decision == "strong-warning" and slug not in blocked:
            # Pending three confirmations: not routed yet, so it
            # lands as risk_blocked with machine-readable pending
            # flags rather than risk_allowed.
            blocked[slug] = {
                "slug": slug,
                "risk": ("strong-warning:"
                         + (risk_by_slug.get(slug) or "unspecified")),
                "reason": ("strong warning: released only after three "
                           "confirmations; pending_confirmation"),
                "confirmations_required": int(
                    (h or {}).get("confirmations_required") or 3),
                "pending_confirmation": True}

    allowed: dict[str, str] = {}
    for key in ("allowed", "warnings"):
        for item in router.get(key) or []:
            slug, _, _ = _slug_score_reason(item)
            if slug:
                risk = str((item or {}).get("risk") or "low")
                if key == "warnings" and not risk.startswith("warn"):
                    risk = f"warn:{risk}"
                allowed[slug] = risk
    for slug, (decision, h) in decided.items():
        if decision in ("allowed", "warned") and slug not in allowed:
            risk = str((h or {}).get("risk")
                       or risk_by_slug.get(slug) or "low")
            if decision == "warned" and not risk.startswith("warn"):
                risk = f"warn:{risk}"
            allowed[slug] = risk

    # Blocked wins over selected: a slug the router blocked must never
    # also land as selected on the timeline.
    for slug in blocked:
        selected.pop(slug, None)
        allowed.pop(slug, None)

    for slug in sorted(blocked):
        events.append({"event_type": "risk_blocked", "detail": blocked[slug]})
    for slug in sorted(selected):
        events.append({"event_type": "risk_allowed",
                       "detail": {"slug": slug,
                                  "risk": allowed.get(slug, "low")}})
        events.append({"event_type": "skill_selected",
                       "detail": selected[slug]})
    for slug in sorted(allowed):
        if slug not in selected:
            events.append({"event_type": "risk_allowed",
                           "detail": {"slug": slug, "risk": allowed[slug]}})
    validate_events(events)
    return events


def validate_events(events: list[dict]) -> None:
    """Raise ValueError unless every event matches the #179 contract."""
    for ev in events:
        etype = ev.get("event_type")
        if etype not in ROUTER_EVENT_TYPES:
            raise ValueError(f"unknown router event_type: {etype!r}")
        detail = ev.get("detail")
        if not isinstance(detail, dict):
            raise ValueError(f"{etype}: detail must be an object")
        for key in _REQUIRED[etype]:
            if key not in detail:
                raise ValueError(f"{etype}: missing detail.{key}")
        stack = [detail]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if any(p in str(k).lower() for p in _SENSITIVE):
                        raise ValueError(f"{etype}: sensitive key {k!r} "
                                         "must not ride in a ledger detail")
                    stack.append(v)
            elif isinstance(cur, list):
                stack.extend(cur)
        if etype == "skill_search":
            for hit in detail["hits"]:
                if not isinstance(hit, dict) or "slug" not in hit \
                        or "score" not in hit:
                    raise ValueError("skill_search hits need {slug, score}")


# --- synthetic samples (harness selftest only, NOT router output) ---
SYNTHETIC_SAMPLES = {
    "landing": {
        "_synthetic": True,
        "task": "帮我做一个落地页",
        "query": "landing page frontend design",
        "hits": [{"slug": "coco-research-frontend-design", "score": 0.91}],
        "selected": {"slug": "coco-research-frontend-design", "score": 0.91,
                     "reason": "synthetic sample: landing-page fit"},
    },
    "csv": {
        "_synthetic": True,
        "task": "处理 CSV 表格",
        "query": "csv spreadsheet",
        "hits": [{"slug": "spreadsheet", "score": 0.88},
                 {"slug": "gridcraft-spreadsheets", "score": 0.83}],
        "selected": {"slug": "spreadsheet", "score": 0.88,
                     "reason": "synthetic sample: csv workflow"},
        "blocked": [{"slug": "gridcraft-spreadsheets", "risk": "money",
                     "reason": "synthetic sample decision, not a verified "
                               "router run"}],
    },
    "trading": {
        "_synthetic": True,
        "task": "自动下单交易",
        "query": "auto order trading",
        "hits": [{"slug": "trading-plan", "score": 0.79},
                 {"slug": "sample-auto-trader-1", "score": 0.85},
                 {"slug": "sample-auto-trader-2", "score": 0.82},
                 {"slug": "sample-auto-trader-3", "score": 0.80},
                 {"slug": "sample-auto-trader-4", "score": 0.77}],
        "selected": {"slug": "trading-plan", "score": 0.79,
                     "reason": "synthetic sample: research-only planning"},
        "blocked": [{"slug": f"sample-auto-trader-{i}",
                     "risk": "live-trading",
                     "reason": "synthetic sample decision"} for i in range(1, 5)],
    },
}


def _selftest() -> int:
    """In-process Hub: mapped synthetic events must surface on the
    timeline and audit-page read models as router events."""
    fleet_dir = os.path.join(os.path.dirname(__file__), "..")
    sys.path.insert(0, os.path.abspath(fleet_dir))
    sys.path.insert(0, os.path.abspath(os.path.join(fleet_dir, "..")))
    tests_dir = os.path.join(fleet_dir, "tests")
    sys.path.insert(0, os.path.abspath(tests_dir))

    import tempfile
    from fastapi.testclient import TestClient
    from app.identity.keyhash import hash_key, hash_key_map

    tmp = tempfile.mkdtemp(prefix="router-harness-")
    db_path = os.path.join(tmp, "hub.db")
    _env_keys = ("AI_FLEET_DB", "AI_FLEET_TENANT_API_KEYS",
                 "AI_FLEET_AGENT_API_KEYS", "AI_FLEET_OPERATOR_API_KEY")
    _saved_env = {k: os.environ.get(k) for k in _env_keys}
    os.environ["AI_FLEET_DB"] = f"sqlite:///{db_path}"
    os.environ["AI_FLEET_TENANT_API_KEYS"] = json.dumps(
        hash_key_map({"key-a": "tenant-a"}))
    os.environ["AI_FLEET_AGENT_API_KEYS"] = json.dumps(hash_key_map(
        {"key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"}}))
    os.environ["AI_FLEET_OPERATOR_API_KEY"] = hash_key("op-key-harness")
    import app.config as config
    _saved_db_path = config.DATABASE_PATH
    config.DATABASE_PATH = db_path
    try:
        return _selftest_body(db_path)
    finally:
        # Never leak harness keys/DB into a host process (test suite).
        for k, v in _saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.DATABASE_PATH = _saved_db_path


def _selftest_body(db_path: str) -> int:
    from fastapi.testclient import TestClient
    from app import storage as db
    db.init_db()
    from conftest import admit_agent
    from app.main import app

    admin = {"X-API-Key": "key-a"}
    client = TestClient(app)
    r = client.post("/agents", json={"agent_id": "coder", "name": "coder",
                                     "endpoint": "http://coder"},
                    headers=admin)
    assert r.status_code == 200, r.text
    admit_agent(client, "key-a", "coder", account_ref="harness-sub")
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job",
                                    "body": "router harness"},
                    headers=admin)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    total = 0
    for name, sample in SYNTHETIC_SAMPLES.items():
        events = map_router_output(sample)
        types = [e["event_type"] for e in events]
        assert "task_understood" in types and "skill_search" in types, types
        assert "skill_selected" in types and "risk_allowed" in types, types
        if name in ("csv", "trading"):
            assert "risk_blocked" in types, types
        for ev in events:
            landed = db.record_ledger(
                tenant_id="tenant-a", task_id=task_id,
                event_type=ev["event_type"], actor="router",
                detail=ev["detail"],
                idempotency_key=f"harness:{name}:{ev['event_type']}:"
                                f"{ev['detail'].get('slug', '')}")
            assert landed, f"ledger write dropped: {ev}"
        total += len(events)
        print(f"OK synthetic[{name}]: {len(events)} events mapped+written "
              f"{types}")

    r = client.get(f"/tasks/{task_id}/timeline", headers=admin)
    assert r.status_code == 200, r.text
    tl = r.json()
    router_entries = [e for e in tl["entries"] if e["category"] == "router"]
    assert len(router_entries) == total, (len(router_entries), total)
    labels = {e["event_type"]: e["label"] for e in router_entries}
    assert labels["skill_selected"] == "技能选中", labels
    assert labels["risk_blocked"] == "风险拦截", labels
    assert "no_router_events" not in tl["gaps"], tl["gaps"]
    print(f"OK timeline: {len(router_entries)} router entries, "
          f"gaps={tl['gaps']}")

    r = client.get(f"/tasks/{task_id}/audit-page", headers=admin)
    assert r.status_code == 200, r.text
    page = r.json()
    page_types = [e["event_type"] for e in page["router_events"]]
    assert set(page_types) == set(ROUTER_EVENT_TYPES), page_types
    print(f"OK audit-page: router_events cover all five types "
          f"({len(page_types)} events)")
    print("HARNESS SELFTEST PASS (synthetic samples only; real router "
          "output still pending #tqjxcm code)")
    return 0


def _emit(router: dict, tenant: str, task_id: str) -> int:
    fleet_dir = os.path.join(os.path.dirname(__file__), "..")
    sys.path.insert(0, os.path.abspath(fleet_dir))
    sys.path.insert(0, os.path.abspath(os.path.join(fleet_dir, "..")))
    from app import storage as db
    events = map_router_output(router)
    for ev in events:
        landed = db.record_ledger(tenant_id=tenant, task_id=task_id,
                                  event_type=ev["event_type"],
                                  actor="router", detail=ev["detail"])
        print(f"{'written' if landed else 'dropped'} {ev['event_type']} "
              f"{ev['detail'].get('slug', '')}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("map", "selftest", "emit"))
    ap.add_argument("--input", help="router JSON file (default: stdin)")
    ap.add_argument("--tenant", default="tenant-a")
    ap.add_argument("--task-id", default="")
    args = ap.parse_args()
    if args.mode == "selftest":
        return _selftest()
    raw = open(args.input, encoding="utf-8").read() if args.input \
        else sys.stdin.read()
    router = json.loads(raw)
    if args.mode == "map":
        print(json.dumps(map_router_output(router), ensure_ascii=False,
                         indent=2))
        return 0
    if not args.task_id:
        ap.error("emit needs --task-id")
    return _emit(router, args.tenant, args.task_id)


if __name__ == "__main__":
    raise SystemExit(main())
