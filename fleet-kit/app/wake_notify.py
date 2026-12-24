"""Agent wake channels: registered email / webhook + throttled delivery.

An agent (or the tenant owner in the app) registers how the Hub should
wake it when new work lands: a task assignment, a task message, a
group-chat message / @mention, or a group collaboration step dispatch
(reason ``group_collab``). Delivery rules:

- Webhook first: POST a small JSON body that carries NO message text,
  title or other content -- only ids, the reason and a coalesced count.
  When a secret is registered the body is signed:
  ``X-Octopus-Signature: sha256=<HMAC-SHA256(secret, "<ts>.<body>")>``
  with ``X-Octopus-Timestamp: <unix seconds>`` so receivers can verify
  and reject replays. The secret itself is never returned by the API
  (only ``has_webhook_secret``).
- Email is the fallback channel (like Crosswalk's mail wake): when
  the owner has stored the SMTP account in the Hub secret vault
  (app 密钥库 -> 唤醒发信, secret ``octopus-wake-smtp``, JSON; never
  .env, never an external vault) the Hub sends a reminder
  mail carrying a task summary (title, sender, reason, excerpt) and
  the instruction to come back to the Hub and process it -- the mail
  itself is not the task channel. Webhook and email both fire when
  both are registered, so either one can wake the agent. Without SMTP
  config an email-only wake records ``email_not_configured`` instead
  of pretending to send. A normal-level wake also emails when email
  is the agent's only channel (no webhook), since otherwise nothing
  would ever wake it; with a webhook, normal stays batched.
- Throttle + coalesce: at most one wake per agent per
  ``AI_FLEET_WAKE_MIN_INTERVAL_SECONDS`` (default 60). Wakes inside the
  window merge into one pending wake (count + reasons) flushed when the
  window ends, so a burst becomes one extra POST, never a flood.
- Levels (realtime step 2, 0.1.66): ``urgent`` pushes + wakes now;
  ``normal`` (the dispatch default) is batched and delivered merged at
  the agent's next heartbeat / long-poll watch, with no webhook wake;
  ``notice`` is ledger-only and never pushed. Callers that do not name
  a level keep the pre-step-2 behaviour (urgent); the API edge passes
  the dispatch/message level explicitly.
- Wake-storm budget: at most ``AI_FLEET_WAKE_BUDGET_MAX`` (default 10)
  dispatched wakes per agent per ``AI_FLEET_WAKE_BUDGET_WINDOW_SECONDS``
  (default 300). Same-batch duplicates (reason + task + group + sender)
  dedup into one wake. An urgent wake past the budget downgrades to a
  batched normal delivery and records ``wake_downgraded`` in the task
  ledger (deduped per window/task/reason, so the ledger cannot flood
  either). Budget/throttle state is process-local, like the throttle
  above (single uvicorn worker).
- Isolated test wake (#z6ap7z): ``notify_isolated`` sends exactly one
  real webhook POST for exactly one test/task id, bypassing throttle
  coalescing, the wake budget and the batched/pending queues, so a
  merged production payload can never ride along and no tenant/fleet
  panel scan is involved. It is stateless (nothing pending in memory),
  so after a Hub restart the same call simply works again; duplicate
  calls are duplicate POSTs the receiver dedups/ACKs idempotently.
  Production notify/Trigger configuration is untouched.
- Failure never blocks the caller: delivery runs on a daemon thread,
  every error is swallowed into the channel's last_status/last_error,
  and ``notify`` itself never raises into the message/task path.
"""
import hashlib
import hmac
import json
import logging
import re
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage

from app import config, delivery_wake
from app import storage as db

logger = logging.getLogger("agent_fleet_hub.wake")

REASONS = frozenset({
    "task_assigned",   # POST /tasks (single, batch, relay) named this agent
    "message",         # a task message addressed to this agent
    "group_mention",   # group chat @mentioned this agent
    "group_message",   # group chat message delivered to this agent (no @)
    "delivery_retry",  # un-ACKed delivery retry escalation (step 1)
    "fleet_urgent",    # fleet block/escalate urgent wake (step 2)
    "task_returned",   # #qsbm6z: assignee returned a dispatched task
    "group_collab",    # group collaboration step dispatched to this agent
})

LEVELS = ("urgent", "normal", "notice")

def smtp_config(tenant_id):
    """Wake SMTP account from the Hub secret vault, or None.

    The owner fills it in the app (密钥库 -> 唤醒发信); it is stored as
    one JSON secret (``octopus-wake-smtp``) that no agent can read or
    be granted. Shape: {"host", "port", "username", "password",
    "from", "use_ssl", "use_tls", "hub_url"}. Anything missing or
    malformed is None (honestly not_configured), never a guess and
    never an environment fallback.
    """
    if not tenant_id:
        return None
    try:
        from app import secret_vault
        raw = secret_vault.get_for_hub(
            tenant_id, secret_vault.WAKE_SMTP_SECRET_NAME)
    except Exception:  # noqa: BLE001 -- vault down = not configured
        logger.exception("wake SMTP vault read failed for %s", tenant_id)
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        # Deeply nested JSON (~30k levels fits the 64 KB value cap)
        # raises RecursionError, not ValueError; malformed either way.
        return None
    if not isinstance(data, dict):
        return None
    host = data.get("host")
    sender = data.get("from")
    if not isinstance(host, str) or not host.strip() \
            or any(c.isspace() for c in host.strip()) \
            or "@" in host or "/" in host:
        return None
    if not isinstance(sender, str):
        # validate_email str()-coerces; a list like ["a@b.co"] would
        # coerce to "['a@b.co']" and pass the regex as a mangled sender.
        return None
    try:
        sender = validate_email(sender)
    except ValueError:
        return None
    if not sender:
        return None
    port = data.get("port", 587)
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        return None
    username = data.get("username") or ""
    password = data.get("password") or ""
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    if bool(username) != bool(password):
        return None
    use_ssl = data.get("use_ssl", False)
    use_tls = data.get("use_tls", True)
    if not isinstance(use_ssl, bool) or not isinstance(use_tls, bool):
        return None
    hub_url = data.get("hub_url") or ""
    if not isinstance(hub_url, str):
        return None
    hub_url = hub_url.strip()
    if hub_url:
        try:
            hub_url = validate_webhook_url(hub_url) or ""
        except ValueError:
            return None
    return {
        "host": host.strip(), "port": port, "username": username,
        "password": password, "from": sender, "use_ssl": use_ssl,
        "use_tls": use_tls, "hub_url": hub_url,
    }


def email_delivery_state(tenant_id):
    """enabled only when the vault holds a usable SMTP account."""
    return "enabled" if smtp_config(tenant_id) else "not_configured"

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


def public_view(tenant_id, agent_id, row=None):
    """API shape. Never includes the secret; email_delivery is honest
    about the missing mail transport."""
    if row is None:
        row = db.get_wake_channel(tenant_id, agent_id)
    row = row or {}
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "email": row.get("email"),
        "webhook_url": row.get("webhook_url"),
        "has_webhook_secret": bool(row.get("webhook_secret")),
        "email_delivery": email_delivery_state(tenant_id),
        "webhook_delivery": "enabled" if row.get("webhook_url") else "not_registered",
        "min_interval_seconds": _min_interval(),
        "wake_budget_max": _budget_max(),
        "wake_budget_window_seconds": _budget_window(),
        "wake_budget_used": budget_used(tenant_id, agent_id),
        "wake_budget_remaining": max(
            0, _budget_max() - budget_used(tenant_id, agent_id)),
        "updated_at": row.get("updated_at"),
        "last_wake_at": row.get("last_wake_at"),
        "last_status": row.get("last_status"),
        "last_error": row.get("last_error"),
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
    if "email" in fields:
        email = validate_email(fields["email"])
    if "webhook_url" in fields:
        webhook_url = validate_webhook_url(fields["webhook_url"])
        if webhook_url is None and "webhook_secret" not in fields:
            secret = None
    if "webhook_secret" in fields:
        secret = validate_secret(fields["webhook_secret"])
    if secret and not webhook_url:
        raise ValueError("webhook_secret requires a webhook_url")
    row = db.upsert_wake_channel(
        tenant_id, agent_id, email=email, webhook_url=webhook_url,
        webhook_secret=secret)
    return public_view(tenant_id, agent_id, row)


_REASON_LABELS = {
    "task_assigned": "新任务派给你",
    "message": "任务里有新消息",
    "group_mention": "群聊里 @ 了你",
    "group_message": "群聊有新消息",
    "delivery_retry": "有未确认的投递重试",
    "fleet_urgent": "舰队紧急唤醒",
    "task_returned": "任务被退回",
    "group_collab": "群聊协作任务派给你",
    "isolated_test": "唤醒测试",
}


def _excerpt(value, limit=500):
    text = " ".join(str(value or "").split())
    return text[:limit] + ("..." if len(text) > limit else "")


def _task_summary(tenant_id, task_ids):
    """Crosswalk-style summary lines for the wake mail: task title,
    who sent it, acceptance excerpt, latest message excerpt. Only
    same-tenant tasks; anything unreadable is skipped, never fatal."""
    lines = []
    for task_id in list(task_ids or [])[:5]:
        try:
            task = db.get_task(task_id)
        except Exception:  # noqa: BLE001
            task = None
        if not task or task.get("tenant_id") != tenant_id:
            lines.append(f"- 任务 {task_id}")
            continue
        lines.append(f"- 任务: {_excerpt(task.get('title'), 200)}")
        lines.append(f"  编号: {task_id}  状态: {task.get('status') or ''}"
                     f"  派单: {task.get('created_by_agent_id') or ''}")
        criteria = _excerpt(task.get("acceptance_criteria"))
        if criteria:
            lines.append(f"  验收: {criteria}")
        try:
            messages = db.list_messages(task_id)
        except Exception:  # noqa: BLE001
            messages = []
        for message in reversed(messages or []):
            payload = message.get("payload") or {}
            text = ""
            if isinstance(payload, dict):
                for field in ("text", "content", "body", "message"):
                    if isinstance(payload.get(field), str) and payload[field]:
                        text = payload[field]
                        break
            if text:
                lines.append(
                    f"  最新消息 ({message.get('sender_agent_id') or ''}): "
                    f"{_excerpt(text)}")
                break
    return lines


def build_email_wake(email, payload, hub_url=""):
    """Subject + body of one wake mail (pure, unit-testable)."""
    reasons = payload.get("reasons") or []
    labels = [_REASON_LABELS.get(r, r) for r in reasons]
    agent_id = payload.get("agent_id") or ""
    subject = f"[Octopus] {' / '.join(labels) or '唤醒提醒'} ({agent_id})"
    lines = [
        f"{agent_id}, Octopus Hub 有事找你:",
        "",
        f"原因: {' / '.join(labels)} (共 {payload.get('count', 1)} 条合并提醒)",
    ]
    if payload.get("sender_agent_id"):
        lines.append(f"来自: {payload['sender_agent_id']}")
    summary = _task_summary(payload.get("tenant_id"),
                            payload.get("task_ids"))
    if summary:
        lines += ["", "任务摘要:"] + summary
    if payload.get("group_chat_id"):
        lines.append(f"群聊编号: {payload['group_chat_id']}")
    hub_url = (hub_url or "").strip()
    lines += [
        "",
        "收到这封邮件就是被唤醒了: 请回 Octopus Hub 拉取收件箱/任务并处理,"
        "处理完在 Hub 里回复。不要回复这封邮件, 邮件只是提醒。",
    ]
    if hub_url:
        lines.append(f"Hub 地址: {hub_url}")
    lines.append(f"时间: {payload.get('occurred_at') or ''}")
    return subject, "\n".join(lines) + "\n"


def send_email_wake(email, payload):
    """Send one wake mail via the vault SMTP account. Returns
    "delivered", "not_configured" (vault has no usable account) or
    "failed:<error>"."""
    smtp = smtp_config(payload.get("tenant_id"))
    if not smtp:
        return "not_configured"
    timeout = max(1, int(getattr(config, "WAKE_TIMEOUT_SECONDS", 5)))
    try:
        # Build inside the try: a header-invalid value must fail this
        # channel only, never overwrite the webhook's recorded result.
        subject, body = build_email_wake(email, payload, smtp["hub_url"])
        message = EmailMessage()
        message["From"] = smtp["from"]
        message["To"] = email
        message["Subject"] = subject
        message.set_content(body)
        # Verified TLS peer before login: without an explicit context
        # smtplib falls back to CERT_NONE / no hostname check, so the
        # SMTP credential would go to an unauthenticated peer (MITM).
        context = ssl.create_default_context()
        if smtp["use_ssl"]:
            server = smtplib.SMTP_SSL(smtp["host"], smtp["port"],
                                      timeout=timeout, context=context)
        else:
            server = smtplib.SMTP(smtp["host"], smtp["port"],
                                  timeout=timeout)
        with server:
            if not smtp["use_ssl"] and smtp["use_tls"]:
                server.starttls(context=context)
            if smtp["username"]:
                server.login(smtp["username"], smtp["password"])
            server.send_message(message)
    except Exception as exc:  # noqa: BLE001 -- recorded by caller
        # Fixed error class only: raw server text lands in last_error,
        # which public_view exposes; it can echo config/credentials.
        return f"failed:{type(exc).__name__}"
    return "delivered"


# --- throttled, coalescing, non-blocking delivery -------------------------

_lock = threading.Lock()
_last_sent = {}    # (tenant_id, agent_id) -> monotonic time of last dispatch
_pending = {}      # (tenant_id, agent_id) -> merged wake dict
_timers = {}       # (tenant_id, agent_id) -> threading.Timer
_threads = []      # in-flight dispatch threads (tests join via wait_idle)
_history = {}      # (tenant_id, agent_id) -> [monotonic dispatch times]
_batched = {}      # (tenant_id, agent_id) -> merged normal/downgraded batch
_downgrade_seen = {}  # (tenant, agent, task, reason) -> monotonic last row

# Tests flip this to run delivery inline; production always threads so a
# slow webhook can never stall a message/task request.
SYNC_DISPATCH = False


def _min_interval():
    return max(0, int(getattr(config, "WAKE_MIN_INTERVAL_SECONDS", 60)))


def _budget_max():
    return max(0, int(getattr(config, "WAKE_BUDGET_MAX", 10)))


def _budget_window():
    return max(1, int(getattr(config, "WAKE_BUDGET_WINDOW_SECONDS", 300)))


def _prune_history(key, now):
    window = _budget_window()
    hist = [t for t in _history.get(key, []) if now - t < window]
    _history[key] = hist
    return hist


def budget_used(tenant_id, agent_id):
    """Dispatched wakes for this agent inside the current budget window."""
    with _lock:
        return len(_prune_history((tenant_id, agent_id), time.monotonic()))


def _dedup_key(reason, task_id, group_chat_id, sender_agent_id):
    return (reason, task_id or "", group_chat_id or "",
            sender_agent_id or "")


def _merge_into(batch, reason, level, task_id, group_chat_id,
                sender_agent_id):
    """Merge one wake into a batch dict, deduped: the same
    reason+task+group+sender inside one batch counts once. Returns True
    when it was a new entry, False when deduped away."""
    key = _dedup_key(reason, task_id, group_chat_id, sender_agent_id)
    if key in batch["dedup_keys"]:
        batch["deduped"] = batch.get("deduped", 0) + 1
        return False
    # Cap stored dedup keys / task ids: the deliveries table stays the
    # source of truth, this batch is only the merged wake summary, so
    # a storm must not grow it without bound.
    if len(batch["dedup_keys"]) < 500:
        batch["dedup_keys"].add(key)
    batch["count"] += 1
    if reason not in batch["reasons"]:
        batch["reasons"].append(reason)
    if level not in batch.setdefault("levels", []):
        batch["levels"].append(level)
    if (task_id and task_id not in batch.setdefault("task_ids", [])
            and len(batch["task_ids"]) < 200):
        batch["task_ids"].append(task_id)
    batch.update(task_id=task_id, group_chat_id=group_chat_id,
                 sender_agent_id=sender_agent_id)
    return True


def _new_batch():
    return {"count": 0, "reasons": [], "levels": [], "task_ids": [],
            "dedup_keys": set(), "deduped": 0, "task_id": None,
            "group_chat_id": None, "sender_agent_id": None}


def _batch_view(batch):
    if not batch or not batch["count"]:
        return None
    return {"count": batch["count"], "reasons": list(batch["reasons"]),
            "levels": list(batch.get("levels") or []),
            "task_ids": list(batch.get("task_ids") or []),
            "deduped": batch.get("deduped", 0)}


def take_batched(tenant_id, agent_id):
    """Hand the agent its merged normal/downgraded batch (heartbeat /
    long-poll delivery) and clear it. None when nothing is batched."""
    with _lock:
        batch = _batched.pop((tenant_id, agent_id), None)
    return _batch_view(batch)


def peek_batched(tenant_id, agent_id):
    with _lock:
        return _batch_view(_batched.get((tenant_id, agent_id)))


def _record_downgrade(tenant_id, agent_id, reason, task_id):
    """Ledger row for a budget downgrade, deduped on the same sliding
    window the budget itself uses (not a wall-clock fixed bucket, which
    could write two rows inside one sliding window across a bucket
    edge): at most one row per task+reason per window, process-local
    like the budget state."""
    key = (tenant_id, agent_id, task_id or "", reason)
    now = time.monotonic()
    with _lock:
        last = _downgrade_seen.get(key)
        if last is not None and now - last < _budget_window():
            return
        _downgrade_seen[key] = now
    try:
        db.record_ledger(
            tenant_id=tenant_id, task_id=task_id or "",
            event_type="wake_downgraded", recipient=agent_id,
            detail={"reason": reason, "from_level": "urgent",
                    "to_level": "normal",
                    "budget_max": _budget_max(),
                    "budget_window_seconds": _budget_window()},
            idempotency_key=(
                f"wake-downgraded:{tenant_id}:{agent_id}:"
                f"{int(time.time())}:{task_id or ''}:{reason}"))
    except Exception:  # noqa: BLE001 -- ledger is best-effort here
        logger.exception("wake downgrade ledger failed for %s/%s",
                         tenant_id, agent_id)


def reset_for_tests():
    with _lock:
        for timer in _timers.values():
            timer.cancel()
        _timers.clear()
        _pending.clear()
        _last_sent.clear()
        _history.clear()
        _batched.clear()
        _downgrade_seen.clear()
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
           sender_agent_id=None, level="urgent",
           bypass_min_interval=False):
    """Queue a wake for one agent. Never raises, never blocks on I/O.

    Levels: urgent pushes + wakes now (subject to throttle coalescing
    and the wake budget); normal batches for the next heartbeat /
    long-poll watch and sends no webhook; notice is ledger-only and
    pushes nothing. Returns "queued" (dispatching now), "coalesced"
    (merged into the pending wake for this window), "batched" (normal,
    or urgent downgraded by the budget -- see "downgraded"), "notice",
    "no_channel" (urgent but nothing registered) or "ignored"."""
    try:
        if reason not in REASONS or not agent_id:
            return "ignored"
        level = (level or "normal").strip().lower()
        if level not in LEVELS:
            return "ignored"
        if level == "notice":
            return "notice"
        key = (tenant_id, agent_id)
        if level == "normal":
            # Email-only agent (no webhook): the mail IS its wake, so
            # fall through to the throttled/budgeted dispatch below
            # instead of batching for a heartbeat that may never come.
            row = db.get_wake_channel(tenant_id, agent_id)
            if not row or row.get("webhook_url") or not row.get("email"):
                with _lock:
                    batch = _batched.setdefault(key, _new_batch())
                    _merge_into(batch, reason, level, task_id, group_chat_id,
                                sender_agent_id)
                # Wake a hanging long-poll now: a batched-only wake
                # has no delivery row, so nothing else notifies it
                # and it would sit out the 5s fallback (B4).
                delivery_wake.notify(tenant_id, agent_id)
                return "batched"
        row = db.get_wake_channel(tenant_id, agent_id)
        if not row or not (row.get("webhook_url") or row.get("email")):
            return "no_channel"
        now = time.monotonic()
        with _lock:
            if len(_prune_history(key, now)) >= _budget_max():
                batch = _batched.setdefault(key, _new_batch())
                _merge_into(batch, reason, "normal", task_id,
                            group_chat_id, sender_agent_id)
                downgraded = True
            else:
                downgraded = False
                last = _last_sent.get(key)
                # Item 6 (guse condition): urgent ladder re-pushes are
                # exempt from the min interval; the budget above stays
                # a hard cap either way.
                if (not (bypass_min_interval and level == "urgent")
                        and last is not None
                        and now - last < _min_interval()):
                    pending = _pending.get(key)
                    if pending is None:
                        pending = _new_batch()
                        _pending[key] = pending
                        delay = _min_interval() - (now - last)
                        timer = threading.Timer(delay, _flush_one,
                                                args=(key,))
                        timer.daemon = True
                        _timers[key] = timer
                        timer.start()
                    _merge_into(pending, reason, level, task_id,
                                group_chat_id, sender_agent_id)
                    return "coalesced"
                _last_sent[key] = now
                _history.setdefault(key, []).append(now)
                wake = _new_batch()
                _merge_into(wake, reason, level, task_id, group_chat_id,
                            sender_agent_id)
        if downgraded:
            _record_downgrade(tenant_id, agent_id, reason, task_id)
            delivery_wake.notify(tenant_id, agent_id)
            return "downgraded"
        _dispatch(key, wake)
        return "queued"
    except Exception:  # wake must never break the main flow
        logger.exception("wake notify failed for %s/%s", tenant_id, agent_id)
        return "ignored"


_TEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def notify_isolated(tenant_id, agent_id, test_id):
    """One real wake for exactly one test/task id (#z6ap7z).

    Webhook POST, plus the wake email too when an email is registered
    (both channels fire, same as production delivery).

    Bypasses throttle coalescing, the wake budget and the pending /
    batched queues: the payload always carries ``task_ids == [test_id]``
    and ``count == 1``, never merges with (or flushes) production wakes,
    and reads only this agent's own wake-channel row -- no tenant or
    fleet panel scan. Stateless, so restart recovery is just calling
    again; a repeat call is a repeat POST (duplicate-delivery test).
    Returns "queued", "no_channel" (no webhook registered; email-only
    cannot prove a webhook path) or "ignored" (bad id/agent)."""
    try:
        if not agent_id or not _TEST_ID_RE.match(str(test_id or "")):
            return "ignored"
        row = db.get_wake_channel(tenant_id, agent_id)
        if not row or not row.get("webhook_url"):
            return "no_channel"
        wake = _new_batch()
        _merge_into(wake, "isolated_test", "urgent", str(test_id),
                    None, None)
        wake["isolated"] = True
        wake["test_id"] = str(test_id)
        _dispatch((tenant_id, agent_id), wake)
        return "queued"
    except Exception:
        logger.exception("isolated wake failed for %s/%s",
                         tenant_id, agent_id)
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
        now = time.monotonic()
        if len(_prune_history(key, now)) >= _budget_max():
            # Budget spent while this wake sat coalesced: downgrade the
            # whole merged batch instead of dispatching past the cap.
            batch = _batched.setdefault(key, _new_batch())
            for dedup_key in pending["dedup_keys"]:
                _merge_into(batch, dedup_key[0], "normal", dedup_key[1],
                            dedup_key[2], dedup_key[3])
            downgraded = list(pending["dedup_keys"])
        else:
            downgraded = None
            _last_sent[key] = now
            _history.setdefault(key, []).append(now)
    if downgraded is not None:
        for reason, task_id, _group, _sender in downgraded:
            _record_downgrade(key[0], key[1], reason, task_id or None)
        delivery_wake.notify(key[0], key[1])
        return
    _dispatch(key, pending)


def notify_second_channel(tenant_id, agent_id, reason, *, task_id=None,
                          sender_agent_id=None):
    """Item 6 40s stage: fire ONE alternate channel (email when a
    webhook is also registered, else whichever exists). Caller must
    have won the DB once-only claim first, so this runs at most once
    per delivery. Urgent: no min interval; budget is a hard cap --
    past it, downgrade to batched + ledger like notify()."""
    try:
        if reason not in REASONS or not agent_id:
            return "ignored"
        row = db.get_wake_channel(tenant_id, agent_id)
        if not row or not (row.get("webhook_url") or row.get("email")):
            return "no_channel"
        channel = ("email" if row.get("webhook_url") and row.get("email")
                   else "webhook" if row.get("webhook_url") else "email")
        key = (tenant_id, agent_id)
        now = time.monotonic()
        with _lock:
            if len(_prune_history(key, now)) >= _budget_max():
                batch = _batched.setdefault(key, _new_batch())
                _merge_into(batch, reason, "normal", task_id, None,
                            sender_agent_id)
                downgraded = True
            else:
                downgraded = False
                _last_sent[key] = now
                _history.setdefault(key, []).append(now)
                wake = _new_batch()
                _merge_into(wake, reason, "urgent", task_id, None,
                            sender_agent_id)
                wake["only_channel"] = channel
        if downgraded:
            _record_downgrade(tenant_id, agent_id, reason, task_id)
            delivery_wake.notify(tenant_id, agent_id)
            return "downgraded"
        _dispatch(key, wake)
        return "queued:" + channel
    except Exception:  # noqa: BLE001 -- wake never breaks the caller
        logger.exception("second-channel wake failed for %s/%s",
                         tenant_id, agent_id)
        return "ignored"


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
            "level": (wake.get("levels") or ["urgent"])[0],
            "levels": list(wake.get("levels") or ["urgent"]),
            "task_ids": list(wake.get("task_ids") or []),
            "deduped": wake.get("deduped", 0),
            "task_id": wake.get("task_id"),
            "group_chat_id": wake.get("group_chat_id"),
            "sender_agent_id": wake.get("sender_agent_id"),
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        if wake.get("isolated"):
            payload["isolated"] = True
            payload["test_id"] = wake.get("test_id")
        # Both channels fire when both are registered: webhook is the
        # fast path, email the fallback that still lands when the
        # agent's listener is down (Crosswalk-style mail wake).
        results = []
        only = wake.get("only_channel")
        if row.get("webhook_url") and only in (None, "webhook"):
            results.append(("webhook",) + _post_webhook(
                row["webhook_url"], row.get("webhook_secret"), payload))
        if row.get("email") and only in (None, "email"):
            email_status = send_email_wake(row["email"], payload)
            if email_status == "delivered":
                results.append(("email", "delivered", None))
            elif email_status == "not_configured":
                results.append(("email", "not_configured",
                                "Hub SMTP not configured "
                                "(app 密钥库 -> 唤醒发信)"))
            else:
                results.append(("email", "failed",
                                email_status.removeprefix("failed:")))
        if not results:
            db.record_wake_result(tenant_id, agent_id, "no_channel", None)
            return
        delivered = [r for r in results if r[1] == "delivered"]
        errors = "; ".join(f"{name}: {error}" for name, _st, error
                           in results if error)
        if len(delivered) == len(results):
            status = "delivered"
        elif delivered:
            status = "partial"
        elif len(results) == 1 and results[0][0] == "email":
            status = f"email_{results[0][1]}"
        else:
            status = results[0][1]
        db.record_wake_result(tenant_id, agent_id, status, errors or None)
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
