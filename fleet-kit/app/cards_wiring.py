"""B1 production wiring for #e4rha2 / #dr55ju (cards_wiring in repo).

Real entry points in fleet-kit/app/main.py call this module:
- GET /health builds its payload, then HealthAlertWiring.health_tick
  (exceptions logged there, health response never blocked).
- _rest_confirm (the CONFIRM gate for agent-credential REST/MCP-parity
  writes) calls McpConfirmWiring.confirm_gate before
  policy_gate.enforce_confirm; a presented approval_id is decided
  through ConfirmEngine with the R-01 hook checking the real approvals
  row is granted for that tenant/requester, fail-closed otherwise.
- Startup registers _start_cards_confirm, an asyncio loop running
  confirm_tick every AI_FLEET_CARDS_CONFIRM_INTERVAL_SECONDS (300s
  default) for 4h reminders and 24h timeout, same restart shape as
  the fleet sweep loop. No watchdog/polling of agents is added.
"""
import asyncio
import hashlib
import json
import os
import time

try:  # repo layout fleet-kit/app/*
    from app.alert_engine import AlertEngine
    from app.confirm_engine import ConfirmEngine
except ImportError:  # local skeleton layout
    from alert_engine import AlertEngine
    from confirm_engine import ConfirmEngine


class HealthAlertWiring:
    """Feed /health-shaped payloads into AlertEngine; emit via sink(events)."""

    def __init__(self, engine=None, sink=None):
        self.engine = engine or AlertEngine()
        self.sink = sink or (lambda events: events)

    def health_tick(self, payload, now=None):
        now = time.time() if now is None else now
        payload = payload if isinstance(payload, dict) else {}
        events = []
        db_ok = payload.get("db_ok")
        if isinstance(db_ok, bool):
            events += self.engine.record_db(db_ok, now)
        status = payload.get("status")
        if status not in (None, "ok"):
            events += self.engine.ingest(
                "hub_health", "critical", "service_down", now)
        elif status == "ok":
            events += self.engine.recover("hub_health", now)
        events += self.engine.tick(now)
        return self.sink(events)


class McpConfirmWiring:
    """mcp_policy CONFIRM tier -> ConfirmEngine; reminders/timeout via tick.

    classify_fn(tool, args, read_only, known) -> (tier, operation, target)
    request_approval_fn(tenant_id, operation, target, requested_by, reason)
    decide_fn(tenant_id, approval_id, granted, decided_by, reason)
    r01_check is mandatory for confirm (B2 fail-closed in ConfirmEngine).
    """

    def __init__(self, confirm_engine, classify_fn=None,
                 request_approval_fn=None, decide_fn=None, sink=None):
        self.engine = confirm_engine
        self._classify = classify_fn
        self._request = request_approval_fn
        self._decide = decide_fn
        self.sink = sink or (lambda events: events)

    def _classify_fn(self):
        if self._classify is None:
            from app.mcp_policy import classify
            self._classify = lambda tool, args, read_only, known: classify(
                tool, args, read_only=read_only, known=known)
        return self._classify

    def confirm_gate(self, *, tenant_id, operation, target, args,
                     requester, assignee, approval_id=None, now=None):
        """Register/track one CONFIRM request from a real entry point.
        Registration is dynamic but authenticated: envelope/assignee
        come from the caller's auth context, never client fields."""
        now = time.time() if now is None else now
        # B2: hash binds tenant/operation/target/requester + full args,
        # so distinct payloads never share a tracked req.
        payload_hash = hashlib.sha256(json.dumps(
            {"tenant_id": str(tenant_id), "operation": operation,
             "target": str(target), "requester": str(requester),
             "args": args}, sort_keys=True, default=str).encode()).hexdigest()
        envelope = {"envelope_id": f"{tenant_id}:{operation}",
                    "requester": str(requester), "action": operation,
                    "payload_hash": payload_hash,
                    "tenant_id": str(tenant_id), "target": str(target),
                    "approval_id": approval_id}
        self.engine.envelopes.add(envelope["envelope_id"])
        self.engine.assignees.add(assignee)
        base_id = f"{tenant_id}:{operation}:{payload_hash[:16]}"
        existing = self.engine.get(base_id)
        if approval_id and existing is not None and (
                existing["state"] != "pending"
                or (existing["envelope"].get("approval_id")
                    and existing["envelope"]["approval_id"] != approval_id)):
            # B1/B2: a terminal req (rejected via invalid approval, or
            # confirmed) or one bound to a different approval must never
            # be reused for a new presentation. Bind req_id to the
            # approval_id so invalid-then-valid gets a fresh req and a
            # confirmed req cannot bless a later invalid approval.
            ap_hash = hashlib.sha256(
                str(approval_id).encode()).hexdigest()[:32]
            req_id = f"{base_id}:ap{ap_hash}"
        else:
            req_id = base_id
        req = self.engine.create(req_id, envelope, assignee, now)
        if approval_id and req["state"] == "pending" \
                and req["envelope"].get("approval_id") != approval_id:
            # Pending req first seen without (or with a stale) approval:
            # bind the presented one for R-01. Terminal reqs above got
            # an approval-bound id instead of being mutated/reused.
            req["envelope"]["approval_id"] = approval_id
            self.engine._save()
        return req

    def decide_confirm(self, req_id, assignee, now=None):
        now = time.time() if now is None else now
        return self.engine.decide(req_id, assignee, "confirm", now)

    def mcp_gate(self, *, tenant_id, tool, args, read_only, known,
                 requester, assignee, now=None):
        """Classify via mcp_policy; CONFIRM tracks + mirrors approval."""
        now = time.time() if now is None else now
        tier, operation, target = self._classify_fn()(tool, args, read_only, known)
        if tier != "confirm":
            return tier, None
        req = self.confirm_gate(tenant_id=tenant_id, operation=operation,
                                target=target, args=args, requester=requester,
                                assignee=assignee, now=now)
        if self._request is not None and req["state"] == "pending":
            self._request(tenant_id, operation, target, requester,
                          "MCP CONFIRM tier (#dr55ju)")
        return tier, req

    def confirm_tick(self, now=None):
        now = time.time() if now is None else now
        return self.sink(self.engine.tick(now))


    async def confirm_loop(self, interval=None):
        """Production scheduler: reminders/timeout tick forever.
        One bad tick never kills the loop."""
        if interval is None:
            try:
                interval = float(os.environ.get(
                    "AI_FLEET_CARDS_CONFIRM_INTERVAL_SECONDS", "300"))
            except ValueError:
                interval = 300.0
        while True:
            try:
                self.confirm_tick()
            except Exception:
                pass  # sink/logger in main records; loop must survive
            await asyncio.sleep(max(1.0, interval))


def make_production(approvals_service, logger):
    """Build the singletons main.py uses. R-01 hook: the presented
    approval row must exist, belong to the envelope tenant, be
    requested by the envelope requester, and be granted. Anything
    else (missing row/hook error) is fail-closed in ConfirmEngine."""
    def r01_check(req):
        env = req.get("envelope") or {}
        approval_id = env.get("approval_id")
        if not approval_id:
            return False
        row = approvals_service.get_approval(
            approval_id, tenant_id=env.get("tenant_id"))
        return bool(row and row.get("status") == "granted"
                    and row.get("tenant_id") == env.get("tenant_id")
                    and str(row.get("requested_by")) == env.get("requester"))

    def sink(events):
        for event in events or []:
            logger.info("cards event %s", event)
        return events

    store = os.environ.get("AI_FLEET_CARDS_CONFIRM_STORE") or None
    engine = ConfirmEngine(store, set(), set(), r01_check=r01_check)
    return (HealthAlertWiring(sink=sink),
            McpConfirmWiring(engine, sink=sink))
