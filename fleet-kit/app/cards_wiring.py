"""B1 minimal real-entry adapter for #e4rha2 / #dr55ju.

Real paths found in zixwei/Octopus main (read 2026-12-25):
- Health: fleet-kit/app/main.py GET /health -> {status, service, version,
  commit, db_pool}. No alert hook exists there yet.
- MCP write gate: fleet-kit/app/mcp_policy.py classify(tool, args,
  read_only=, known=) -> (tier, operation, target), CONFIRM tier;
  approvals.request_approval / decide_approval / list_approvals in
  fleet-kit/app/approvals.py; audit via app.observability.record.

This adapter is the seam: production passes the real callables (or lets
the lazy defaults import app.* inside the Hub process); tests inject
fakes. UNKNOWN: main.py routes do not import this module yet, and the
scheduler that calls tick() in production is not wired. Do not claim
production wiring until main.py calls health_tick/mcp_gate and a
scheduler runs confirm_tick.
"""
import hashlib
import json
import time

try:  # repo layout fleet-kit/app/*
    from app.alert_engine import AlertEngine
    from app.confirm_engine import ConfirmEngine
except ImportError:  # local skeleton layout
    from alert_engine import AlertEngine
    from confirm_engine import ConfirmEngine


def _lazy_health():
    from app import storage as db  # noqa: F401  (presence check only)
    return {"status": "ok"}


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

    def mcp_gate(self, *, tenant_id, tool, args, read_only, known,
                 requester, assignee, now=None):
        """Return (tier, req_or_None). CONFIRM creates a pending confirm
        req (D envelope from operation/target/args hash) and mirrors it
        into approvals.request_approval when available."""
        now = time.time() if now is None else now
        tier, operation, target = self._classify_fn()(tool, args, read_only, known)
        if tier != "confirm":
            return tier, None
        payload_hash = hashlib.sha256(json.dumps(
            args, sort_keys=True, default=str).encode()).hexdigest()
        envelope = {"envelope_id": f"{tenant_id}:{operation}",
                    "requester": str(requester), "action": operation,
                    "payload_hash": payload_hash}
        req_id = f"{tenant_id}:{operation}:{payload_hash[:16]}"
        req = self.engine.create(req_id, envelope, assignee, now)
        if self._request is not None and req["state"] == "pending":
            self._request(tenant_id, operation, target, requester,
                          "MCP CONFIRM tier (#dr55ju)")
        return tier, req

    def confirm_tick(self, now=None):
        now = time.time() if now is None else now
        return self.sink(self.engine.tick(now))
