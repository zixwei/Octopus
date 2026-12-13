"""Agent wake channels: registered email / webhook + throttled delivery.

An agent (or the tenant owner in the app) registers how the Hub should
wake it when new work lands: a task assignment, a task message, or a
group-chat message / @mention. Delivery rules:

- Webhook first: POST a small JSON body that carries NO message text,
  title or other content -- only ids, the reason and a coalesced count.
  When a secret is registered the body is signed:
  ``X-Octopus-Signature: sha256=<HMAC-SHA256(secret, "<ts>.<body>")>``
  with ``X-Octopus-Timestamp: <unix seconds>`` so receivers can verify
  and reject replays. The secret itself is never returned by the API
  (only ``has_webhook_secret``).
- Email is registration + interface only for now: this Hub has no SMTP
  or mail-sending capability (checked: no mail code/config/dependency),
  so an email-only channel records ``email_not_configured`` instead of
  pretending to send. ``send_email_wake`` is the seam a future mail
  transport plugs into; the stored address and API shape stay the same.
- Throttle + coalesce: at most one wake per agent per
  ``AI_FLEET_WAKE_MIN_INTERVAL_SECONDS`` (default 60). Wakes inside the
  window merge into one pending wake (count + reasons) flushed when the
  window ends, so a burst becomes one extra POST, never a flood.
- Failure never blocks the caller: delivery runs on a daemon thread,
  every error is swallowed into the channel's last_status/last_error,
  and ``notify`` itself never raises into the message/task path.
"""
import hashlib
import hmac
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from app import config
from app import storage as db

logger = logging.getLogger("agent_fleet_hub.wake")

REASONS = frozenset({
    "task_assigned",   # POST /tasks (single, batch, relay) named this agent
    "message",         # a task message addressed to this agent
    "group_mention",   # group chat @mentioned this agent
    "group_message",   # group chat message delivered to this agent (no @)
})

EMAIL_DELIVERY = "not_configured"

# #163 response tiers. realtime: push now (process agents). api: the
# Hub calls the vendor API itself (adapter lands separately; wake
# delivery behaves like realtime until then). web_batch: web-only
# member with no wakeable process -- wakes accumulate in the batch
# queue and one digest per interval is the honest contract; dispatch
# must not pretend this member is realtime.
RESPONSE_TIERS = frozenset({"realtime", "api", "web_batch"})
DEFAULT_TIER = "realtime"
BATCH_INTERVAL_MIN_HOURS = 1
BATCH_INTERVAL_MAX_HOURS = 168
OPEN_TASK_STATUSES = ("submitted", "working")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email(value):
    """Normalized email or None (clear). Raises ValueError on junk."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("email must be a valid email address")
    return value


def validate_webhook_url(value):
    """Normalized webhook URL or None (clear). Raises ValueError on junk.

    http and https only, a host is required, and embedded credentials
    are refused (they would leak into logs/DB views). Loopback/private
    hosts are allowed on purpose: a local agent's wake listener is the
    main use case, and only the agent itself / the tenant owner can set
    its own URL."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    if len(value) > 2048:
        raise ValueError("webhook_url is too long")
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("webhook_url must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise ValueError("webhook_url must not contain credentials")
    return value


def validate_secret(value):
    if value is None:
        return None
    value = str(value)
    if not value:
        return None
    if len(value) < 8 or len(value) > 512:
        raise ValueError("webhook_secret must be 8-512 characters")
    return value


def validate_tier(value):
    if value is None or str(value).strip() == "":
        return DEFAULT_TIER
    tier = str(value).strip()
    if tier not in RESPONSE_TIERS:
        raise ValueError(
            f"response_tier must be one of {sorted(RESPONSE_TIERS)}")
    return tier


def validate_batch_interval(value):
    if value is None:
        return 24
    try:
        hours = int(value)
    except (TypeError, ValueError):
        raise ValueError("batch_interval_hours must be an integer")
    if not BATCH_INTERVAL_MIN_HOURS <= hours <= BATCH_INTERVAL_MAX_HOURS:
        raise ValueError(
            f"batch_interval_hours must be "
            f"{BATCH_INTERVAL_MIN_HOURS}-{BATCH_INTERVAL_MAX_HOURS}")
    return hours


def tier_of(row):
    tier = (row or {}).get("response_tier") or DEFAULT_TIER
    return tier if tier in RESPONSE_TIERS else DEFAULT_TIER


def public_view(tenant_id, agent_id, row=None):
    """API shape. Never includes the secret; email_delivery is honest
    about the missing mail transport."""
    if row is None:
        row = db.get_wake_channel(tenant_id, agent_id)
    row = row or {}
    tier = tier_of(row)
    view = {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "email": row.get("email"),
        "webhook_url": row.get("webhook_url"),
        "has_webhook_secret": bool(row.get("webhook_secret")),
        "email_delivery": EMAIL_DELIVERY,
        "webhook_delivery": "enabled" if row.get("webhook_url") else "not_registered",
        "min_interval_seconds": _min_interval(),
        "response_tier": tier,
        "batch_interval_hours": row.get("batch_interval_hours") or 24,
        "last_batch_at": row.get("last_batch_at"),
        "updated_at": row.get("updated_at"),
        "last_wake_at": row.get("last_wake_at"),
        "last_status": row.get("last_status"),
        "last_error": row.get("last_error"),
    }
    if tier == "web_batch":
        view["batch_pending"] = len(db.list_wake_batch(tenant_id, agent_id))
        view["next_batch_due_at"] = _next_batch_due(row)
    return view


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _next_batch_due(row):
    """When the next digest is due (ISO) or None if due now / never
    batched. Digest timing is pull-based: the member (or owner)
    collects via GET .../wake/batch; nothing pretends to push."""
    last = _parse_iso((row or {}).get("last_batch_at"))
    if last is None:
        return None
    from datetime import timedelta
    hours = (row or {}).get("batch_interval_hours") or 24
    due = last + timedelta(hours=int(hours))
    if due <= datetime.now(timezone.utc):
        return None
    return due.isoformat()


def batch_digest(tenant_id, agent_id, *, drain=False):
    """One-shot digest for a web_batch member: queued wake reasons
    plus its open tasks, collected in a single read when it wakes.
    drain=True clears the queue and stamps last_batch_at (the member
    has now seen it); the default peek leaves everything queued."""
    row = db.get_wake_channel(tenant_id, agent_id) or {}
    queued = (db.drain_wake_batch(tenant_id, agent_id) if drain
              else db.list_wake_batch(tenant_id, agent_id))
    reasons = {}
    for item in queued:
        reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
    open_tasks = [
        {"task_id": t["task_id"], "title": t["title"],
         "status": t["status"], "created_at": t["created_at"]}
        for t in db.list_tasks(tenant_id=tenant_id)
        if t.get("agent_id") == agent_id
        and t.get("status") in OPEN_TASK_STATUSES
    ]
    fresh = db.get_wake_channel(tenant_id, agent_id) or row
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "response_tier": tier_of(fresh),
        "batch_interval_hours": fresh.get("batch_interval_hours") or 24,
        "queued_wakes": len(queued),
        "reasons": reasons,
        "queued": [
            {"reason": q["reason"], "task_id": q.get("task_id"),
             "group_chat_id": q.get("group_chat_id"),
             "sender_agent_id": q.get("sender_agent_id"),
             "created_at": q["created_at"]}
            for q in queued
        ],
        "open_tasks": open_tasks,
        "last_batch_at": fresh.get("last_batch_at"),
        "next_batch_due_at": _next_batch_due(fresh),
        "drained": bool(drain),
    }


def register(tenant_id, agent_id, fields):
    """Merge a partial update. ``fields`` maps name -> value for the
    fields the caller actually sent; a None/empty value clears that
    field. Clearing the webhook URL also clears its secret unless a new
    secret is sent in the same call. Returns the public view."""
    current = db.get_wake_channel(tenant_id, agent_id) or {}
    email = current.get("email")
    webhook_url = current.get("webhook_url")
    secret = current.get("webhook_secret")
    tier = tier_of(current)
    interval = current.get("batch_interval_hours") or 24
    if "email" in fields:
        email = validate_email(fields["email"])
    if "webhook_url" in fields:
        webhook_url = validate_webhook_url(fields["webhook_url"])
        if webhook_url is None and "webhook_secret" not in fields:
            secret = None
    if "webhook_secret" in fields:
        secret = validate_secret(fields["webhook_secret"])
    if "response_tier" in fields:
        tier = validate_tier(fields["response_tier"])
    if "batch_interval_hours" in fields:
        interval = validate_batch_interval(fields["batch_interval_hours"])
    if secret and not webhook_url:
        raise ValueError("webhook_secret requires a webhook_url")
    row = db.upsert_wake_channel(
        tenant_id, agent_id, email=email, webhook_url=webhook_url,
        webhook_secret=secret, response_tier=tier,
        batch_interval_hours=interval)
    return public_view(tenant_id, agent_id, row)


def send_email_wake(email, payload):
    """Email seam: no mail transport exists in this Hub yet, so this
    reports not-configured instead of silently dropping. A future SMTP /
    provider transport implements exactly this signature."""
    return EMAIL_DELIVERY


# --- throttled, coalescing, non-blocking delivery -------------------------

_lock = threading.Lock()
_last_sent = {}    # (tenant_id, agent_id) -> monotonic time of last dispatch
_pending = {}      # (tenant_id, agent_id) -> merged wake dict
_timers = {}       # (tenant_id, agent_id) -> threading.Timer
_threads = []      # in-flight dispatch threads (tests join via wait_idle)

# Tests flip this to run delivery inline; production always threads so a
# slow webhook can never stall a message/task request.
SYNC_DISPATCH = False


def _min_interval():
    return max(0, int(getattr(config, "WAKE_MIN_INTERVAL_SECONDS", 60)))


def reset_for_tests():
    with _lock:
        for timer in _timers.values():
            timer.cancel()
        _timers.clear()
        _pending.clear()
        _last_sent.clear()
        del _threads[:]


def wait_idle(timeout=5.0):
    """Join in-flight dispatch threads (test/shutdown helper)."""
    deadline = time.monotonic() + timeout
    while True:
        with _lock:
            threads = [t for t in _threads if t.is_alive()]
        if not threads or time.monotonic() >= deadline:
            return not threads
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))


def notify(tenant_id, agent_id, reason, *, task_id=None, group_chat_id=None,
           sender_agent_id=None):
    """Queue a wake for one agent. Never raises, never blocks on I/O.

    Returns "queued" (dispatching now), "coalesced" (merged into the
    pending wake for this window), "batched" (#163 web_batch member:
    accumulated for the next digest, no push attempted), "no_channel"
    (nothing registered) or "ignored" (unknown reason)."""
    try:
        if reason not in REASONS or not agent_id:
            return "ignored"
        row = db.get_wake_channel(tenant_id, agent_id)
        if tier_of(row) == "web_batch":
            # No wakeable process: accumulate, never push. Works even
            # with no email/webhook registered -- the digest is pulled.
            db.enqueue_wake_batch(
                tenant_id, agent_id, reason, task_id=task_id,
                group_chat_id=group_chat_id,
                sender_agent_id=sender_agent_id)
            return "batched"
        if not row or not (row.get("webhook_url") or row.get("email")):
            return "no_channel"
        key = (tenant_id, agent_id)
        now = time.monotonic()
        with _lock:
            last = _last_sent.get(key)
            if last is not None and now - last < _min_interval():
                pending = _pending.get(key)
                if pending is None:
                    pending = {"count": 0, "reasons": []}
                    _pending[key] = pending
                    delay = _min_interval() - (now - last)
                    timer = threading.Timer(delay, _flush_one, args=(key,))
                    timer.daemon = True
                    _timers[key] = timer
                    timer.start()
                pending["count"] += 1
                if reason not in pending["reasons"]:
                    pending["reasons"].append(reason)
                pending.update(task_id=task_id, group_chat_id=group_chat_id,
                               sender_agent_id=sender_agent_id)
                return "coalesced"
            _last_sent[key] = now
        _dispatch(key, {"count": 1, "reasons": [reason], "task_id": task_id,
                        "group_chat_id": group_chat_id,
                        "sender_agent_id": sender_agent_id})
        return "queued"
    except Exception:  # wake must never break the main flow
        logger.exception("wake notify failed for %s/%s", tenant_id, agent_id)
        return "ignored"


def flush_pending():
    """Dispatch every coalesced wake now (tests / shutdown)."""
    with _lock:
        keys = list(_pending.keys())
        for timer in _timers.values():
            timer.cancel()
        _timers.clear()
    for key in keys:
        _flush_one(key)


def _flush_one(key):
    with _lock:
        _timers.pop(key, None)
        pending = _pending.pop(key, None)
        if pending is None:
            return
        _last_sent[key] = time.monotonic()
    _dispatch(key, pending)


def _dispatch(key, wake):
    if SYNC_DISPATCH:
        _deliver(key, wake)
        return
    thread = threading.Thread(target=_deliver, args=(key, wake), daemon=True)
    with _lock:
        _threads[:] = [t for t in _threads if t.is_alive()]
        _threads.append(thread)
    thread.start()


def _deliver(key, wake):
    tenant_id, agent_id = key
    try:
        # Re-read at delivery time: a channel cleared/changed while the
        # wake sat in the throttle window wins over the stale copy.
        row = db.get_wake_channel(tenant_id, agent_id) or {}
        payload = {
            "type": "octopus.wake",
            "agent_id": agent_id,
            "tenant_id": tenant_id,
            "reasons": wake["reasons"],
            "count": wake["count"],
            "task_id": wake.get("task_id"),
            "group_chat_id": wake.get("group_chat_id"),
            "sender_agent_id": wake.get("sender_agent_id"),
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        if row.get("webhook_url"):
            status, error = _post_webhook(
                row["webhook_url"], row.get("webhook_secret"), payload)
            db.record_wake_result(tenant_id, agent_id, status, error)
        elif row.get("email"):
            status = send_email_wake(row["email"], payload)
            db.record_wake_result(
                tenant_id, agent_id, f"email_{status}",
                "Hub has no mail transport yet; email is registered only")
        else:
            db.record_wake_result(tenant_id, agent_id, "no_channel", None)
    except Exception as exc:  # recorded, never propagated
        logger.exception("wake delivery failed for %s/%s", tenant_id, agent_id)
        try:
            db.record_wake_result(tenant_id, agent_id, "failed", str(exc)[:300])
        except Exception:
            pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx is a delivery failure, not a silent GET


def _post_webhook(url, secret, payload):
    """POST the signed, content-free wake body. Returns (status, error)."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Octopus-Hub/wake",
        "X-Octopus-Event": "octopus.wake",
        "X-Octopus-Timestamp": timestamp,
    }
    if secret:
        signature = hmac.new(
            secret.encode(), timestamp.encode() + b"." + body,
            hashlib.sha256).hexdigest()
        headers["X-Octopus-Signature"] = f"sha256={signature}"
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect())
    timeout = max(1, int(getattr(config, "WAKE_TIMEOUT_SECONDS", 5)))
    try:
        with opener.open(request, timeout=timeout) as response:
            response.read(1024)
            code = response.status
    except urllib.error.HTTPError as exc:
        return f"http_{exc.code}", f"webhook answered HTTP {exc.code}"
    except Exception as exc:
        return "failed", str(exc)[:300]
    if 200 <= code < 300:
        return "delivered", None
    return f"http_{code}", f"webhook answered HTTP {code}"
