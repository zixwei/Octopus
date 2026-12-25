"""Model routing table + fallback executor: pure logic.

Task #a23igb (wuse condition D5/D6 folded in). Tree-out piece;
landing in the repo is a separate step (exact-head review).

Priority, pinned: single-task model limit > routing table > own
token last. A pinned model is never switched away from; if it fails,
the call stops and reports instead of silently using another model.

AMD three-whitelist first for every task type:
Qwen4-35B-A3B / DeepSeek-V4.1-Flash / Gemma-4-31B-IT (ids verified
against the AMD Token Lab model list; re-verify with ``models``
before relying on them, the list can change). Then other connected
APIs, then own token last.

Fallback triggers: HTTP 429 / 503, empty reply, timeout, connection
error, truncated reply (finish_reason=length), malformed reply
(unparseable / missing content where content is required). Retry-After is honoured when the
provider sends it (capped); otherwise exponential backoff. At most
3 switches per single call; exceeding the cap stops the call and
reports, it does not keep walking the chain.

AMD expiry is NOT hard-coded to an unverified date (D6: two accounts
of the expiry exist and neither is dashboard-verified here). The
whitelist entry fails over when AMD is *measured* unavailable:
auth/quota rejection, or repeated 503/empty across the whitelist in
one call, or a dashboard check recorded in the change audit. The
pending-confirmation expiry below likewise has no invented date.

Every attempt is returned as a cost-ledger-ready record (call_id /
parent_call_id / attempt_index / model / status / reason) so the
caller records exactly one ledger row per attempt through
cost_calls.CostCallLedger, whose call_id dedup makes re-recording
idempotent. Delivery notes name the actual model and, when a switch
happened, the fallback reason.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

AMD_WHITELIST = ("Qwen4-35B-A3B", "DeepSeek-V4.1-Flash", "Gemma-4-31B-IT")
OTHER_CONNECTED = "other_connected_api"   # resolved at call time
OWN_TOKEN = "own_token"                   # always last

TASK_TYPES = ("review_second_read", "summary", "code", "long_form")

# Preferred first, then fallback chain. AMD whitelist occupies the
# first three slots in every chain (order tuned per task type); own
# token is last and is only reached within the switch cap.
ROUTING_TABLE = {
    "review_second_read": (
        "DeepSeek-V4.1-Flash", "Qwen4-35B-A3B", "Gemma-4-31B-IT",
        OTHER_CONNECTED, OWN_TOKEN),
    "summary": (
        "Gemma-4-31B-IT", "Qwen4-35B-A3B", "DeepSeek-V4.1-Flash",
        OTHER_CONNECTED, OWN_TOKEN),
    "code": (
        "DeepSeek-V4.1-Flash", "Qwen4-35B-A3B", "Gemma-4-31B-IT",
        OTHER_CONNECTED, OWN_TOKEN),
    "long_form": (
        "Qwen4-35B-A3B", "DeepSeek-V4.1-Flash", "Gemma-4-31B-IT",
        OTHER_CONNECTED, OWN_TOKEN),
}

ROUTING_META = {
    "version": "1.0.0",
    "command_source": (
        "task #a23igb (定版第12条 6-8): AMD three-whitelist first, "
        "429/503/empty auto-switch, own token last, single-task model "
        "limit not bypassed; wuse pre-review conditions D5/D6"),
    "pending_confirmation_expiry": (
        "待确认: the command gave no expiry date; none is invented here. "
        "Default while pending: keep using the table, label deliveries "
        "as pending-confirmation, notify the coordinator at each "
        "review point; never silently renew"),
    "failure_condition": (
        "AMD whitelist entries fail over on measured unavailability "
        "(auth/quota rejection, repeated 503/empty across the "
        "whitelist in one call, or a dashboard check recorded in the "
        "change audit) -- not on an unverified calendar date. "
        "Whitelist-wide measured unavailability demotes the whole "
        "whitelist below other_connected_api via a table change"),
    "review_point": (
        "weekly quality sampling (below) + immediate review on "
        "whitelist-wide measured unavailability or switch-cap stops "
        "on 3 consecutive calls of one task type"),
    "storage_location": (
        "this module (model_routing.py) is the table's home; "
        "ROUTING-TABLE.md is its human-readable mirror. On repo "
        "landing both move together; a command change edits the "
        "table + mirror, not executor code"),
    "change_audit": (
        "append-only entries: version, date (ET), author, reason, "
        "old chain, new chain, evidence (sampling result / measured "
        "unavailability). No entry, no change"),
}

CHANGE_AUDIT = (
    {"version": "1.0.0", "date_et": "2026-12-25", "author": "xuse",
     "reason": "initial table for #a23igb implementation piece",
     "old_chain": None, "new_chain": "see ROUTING_TABLE",
     "evidence": "AMD models list verified 2026-12-25 ET, three ids present"},
)

MAX_SWITCHES_PER_CALL = 3
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 30.0
RETRY_AFTER_CAP_SECONDS = 60.0

TRIGGER_STATUSES = (429, 503)


class RoutingError(RuntimeError):
    """Call stopped: switch cap exceeded, chain exhausted, or pinned
    model failed. Carries the attempt records for ledger + report."""

    def __init__(self, message, attempts):
        super().__init__(message)
        self.attempts = attempts


@dataclass
class Attempt:
    call_id: str
    parent_call_id: str | None
    attempt_index: int
    model: str
    status: str               # ok | failed
    reason: str | None = None  # trigger that failed this attempt
    http_status: int | None = None
    wait_seconds: float = 0.0  # backoff waited before the next attempt
    usage: dict = field(default_factory=dict)  # tokens/points as reported


@dataclass
class RoutedResult:
    content: str
    actual_model: str
    attempts: list
    switches: int
    fallback_reason: str | None  # None when the preferred model served
    pinned: bool = False

    def delivery_note(self):
        if self.pinned:
            return f"实际模型: {self.actual_model} (单任务模型限定, 路由表未生效)"
        if self.switches == 0:
            return f"实际模型: {self.actual_model} (首选, 无替补)"
        return (f"实际模型: {self.actual_model} "
                f"(替补 {self.switches} 次, 原因: {self.fallback_reason})")


def classify_response(resp, _depth=0):
    """Return (ok, reason). ``resp`` is the provider JSON-ish dict.

    Triggers: non-200 429/503 (other non-200 also fail the attempt but
    are reported distinctly), empty content, truncated
    (finish_reason=length), malformed (no choices/message/content
    structure at all, non-string content, non-dict message/choice,
    non-integer status). Malformed shapes classify, never crash (B6).
    """
    if not isinstance(resp, dict) or _depth > 3:
        return False, "malformed_reply"
    status = resp.get("status", 200)
    if isinstance(status, bool) or not isinstance(status, int):
        return False, "malformed_reply"
    if status != 200:
        return False, f"http_{status}"
    choices = resp.get("choices")
    if not isinstance(choices, list) or not choices:
        # Some helpers wrap the payload one level deep.
        data = resp.get("data")
        if isinstance(data, dict):
            # B3: unwrap as-is; a declared inner status is honoured,
            # never overridden to 200.
            return classify_response(data, _depth + 1)
        return False, "malformed_reply"
    choice = choices[0]
    if not isinstance(choice, dict):
        return False, "malformed_reply"
    if choice.get("finish_reason") == "length":
        return False, "truncated_reply"
    message = choice.get("message")
    if not isinstance(message, dict):
        return False, "malformed_reply"
    content = message.get("content")
    if not isinstance(content, str):
        return False, "malformed_reply"
    if not content.strip():
        return False, "empty_reply"
    return True, None


def _payload(resp):
    # Only called after classify_response said ok; still fail-safe.
    data = resp.get("data") if isinstance(resp, dict) \
        and isinstance(resp.get("data"), dict) \
        and "choices" not in resp else resp
    return data if isinstance(data, dict) else {}


def _content_of(resp):
    data = _payload(resp)
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    return content if isinstance(content, str) else ""


def _usage_of(resp):
    data = _payload(resp)
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return {}
    out = {}
    for src, dst in (("prompt_tokens", "tokens_in"),
                     ("completion_tokens", "tokens_out")):
        v = usage.get(src)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            out[dst] = v
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) \
            and math.isfinite(cost) and cost >= 0:
        out["points"] = cost
    return out


def _wait_seconds(resp, switch_number):
    """Retry-After honoured (capped); else exponential backoff."""
    retry_after = None
    if isinstance(resp, dict):
        headers = resp.get("headers")
        if not isinstance(headers, dict):
            headers = {}
        retry_after = resp.get("retry_after", headers.get("Retry-After",
                                                           headers.get("retry-after")))
    if retry_after is not None and not isinstance(retry_after, bool):
        try:
            wait = float(retry_after)
        except (TypeError, ValueError):
            wait = None
        if wait is not None and math.isfinite(wait):
            return min(max(wait, 0.0), RETRY_AFTER_CAP_SECONDS)
    return min(BACKOFF_BASE_SECONDS * (2 ** (switch_number - 1)),
               BACKOFF_CAP_SECONDS)


def route_call(task_type, caller, *, pinned_model=None, sleep=lambda s: None,
               root_call_id=None):
    """Run one logical call through the routing table.

    ``caller(model) -> resp dict`` performs the provider call; it may
    raise TimeoutError (timeout trigger) or ConnectionError
    (connection-error trigger, B6: recorded as a failed attempt and
    substituted within the switch cap; pinned model stops).
    ``sleep(seconds)`` is
    injected so tests never really wait. Returns RoutedResult; raises
    RoutingError when the switch cap is exceeded, the chain is
    exhausted, or a pinned model fails.
    """
    if not callable(caller):
        raise RoutingError("caller must be callable", [])
    if not callable(sleep):
        raise RoutingError("sleep must be callable", [])
    if pinned_model is not None and not (
            isinstance(pinned_model, str) and pinned_model.strip()):
        raise RoutingError(f"invalid pinned_model {pinned_model!r}", [])
    if root_call_id is not None and not (
            isinstance(root_call_id, str) and root_call_id.strip()):
        raise RoutingError(f"invalid root_call_id {root_call_id!r}", [])
    if pinned_model:
        chain = (pinned_model,)
    else:
        if not isinstance(task_type, str) or task_type not in ROUTING_TABLE:
            raise RoutingError(f"unknown task_type {task_type!r}", [])
        chain = ROUTING_TABLE[task_type]

    root_id = root_call_id or str(uuid.uuid4())
    attempts: list[Attempt] = []
    reasons = []
    switches = 0

    for index, model in enumerate(chain, start=1):
        call_id = root_id if index == 1 else str(uuid.uuid4())
        parent = None if index == 1 else root_id
        try:
            resp = caller(model)
        except TimeoutError:
            resp, reason, http_status = None, "timeout", None
        except ConnectionError:
            resp, reason, http_status = None, "connection_error", None
        else:
            ok, reason = classify_response(resp)
            http_status = resp.get("status", 200) if isinstance(resp, dict) else None
            if ok:
                attempts.append(Attempt(call_id, parent, index, model, "ok",
                                        http_status=http_status,
                                        usage=_usage_of(resp)))
                return RoutedResult(
                    content=_content_of(resp), actual_model=model,
                    attempts=attempts, switches=switches,
                    fallback_reason="; ".join(reasons) or None,
                    pinned=bool(pinned_model))
        # Failed attempt: one ledger-ready record, usage unknown (None
        # downstream), never a fabricated zero.
        attempt = Attempt(call_id, parent, index, model, "failed",
                          reason=reason, http_status=http_status)
        attempts.append(attempt)
        reasons.append(f"{model}: {reason}")
        if pinned_model:
            raise RoutingError(
                f"pinned model {pinned_model} failed ({reason}); "
                "routing table does not override a single-task limit",
                attempts)
        if index == len(chain):
            break
        if switches >= MAX_SWITCHES_PER_CALL:
            raise RoutingError(
                f"switch cap {MAX_SWITCHES_PER_CALL} exceeded for one call; "
                f"stopped and reporting: {'; '.join(reasons)}", attempts)
        switches += 1
        wait = _wait_seconds(resp, switches)
        attempt.wait_seconds = wait
        if wait > 0:
            sleep(wait)
    raise RoutingError(
        f"routing chain exhausted for {task_type}: {'; '.join(reasons)}",
        attempts)


# ------------------------------------------------------- quality sampling
# Pinned numbers (D5): no "periodic comparison" hand-waving.

QUALITY_SAMPLING = {
    "cadence": "weekly",
    "sample_size": "max(20, ceil(10% of that task type's calls that week)) "
                   "paired tasks per (task type, model); below 20 pairs no "
                   "downgrade decision is made",
    "method": "same task run on the candidate and the current preferred "
              "model; blind judging against the task rubric "
              "(correct / complete / format), judge does not know which "
              "output came from which model",
    "pass_rule": "an output passes iff correct and complete and format-ok; "
                 "a critical error (wrong fact, broken code, missing "
                 "required section) fails the pair outright",
    "downgrade_threshold": "over >=20 pairs: pass rate < 80%, or pass rate "
                           ">10 percentage points below the preferred "
                           "model, or >=2 critical errors -> demote one "
                           "position in that task type's chain",
    "promotion": "a demoted model returns only after >=20 fresh pairs at "
                 ">=80% pass and within 10 points of the preferred model",
    "record": "every sampling round and demotion/promotion is a "
              "change-audit entry with sample size and pass rates",
}


def sampling_decision(pairs, candidate_passes, preferred_passes,
                      candidate_critical_errors):
    """Deterministic downgrade decision from one sampling round."""
    for v in (pairs, candidate_passes, preferred_passes,
              candidate_critical_errors):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            return "insufficient_sample"
    if candidate_passes > pairs or preferred_passes > pairs \
            or candidate_critical_errors > pairs:
        return "insufficient_sample"
    if pairs < 20:
        return "insufficient_sample"
    candidate_rate = candidate_passes / pairs
    preferred_rate = preferred_passes / pairs
    if (candidate_rate < 0.80
            or preferred_rate - candidate_rate > 0.10
            or candidate_critical_errors >= 2):
        return "demote_one_position"
    return "keep"


def sample_size_for_week(task_type_calls):
    """max(20, ceil(10%)) for a strict-int weekly call count >= 0.

    Malformed counts (negative, float, bool, string) raise an
    explicit ValueError -- fail-closed validation, never a bare
    arithmetic crash or a silently invented sample size (B6).
    """
    if isinstance(task_type_calls, bool) \
            or not isinstance(task_type_calls, int) \
            or task_type_calls < 0:
        raise ValueError(
            "task_type_calls must be a strict int >= 0, "
            f"got {task_type_calls!r}")
    return max(20, math.ceil(0.10 * task_type_calls))
