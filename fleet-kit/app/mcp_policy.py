"""Three-tier approval policy for MCP tool calls (original Octopus design).

Tiers, evaluated in this order (fail closed at every step):

1. DENY (blacklist) - operations that must never run through MCP, even with
   a human approval: account/tenant/user deletion or closure, subscription
   cancellation, payments/charges/refunds, password change/reset,
   credential/secret export, data purge/wipe. Matching is on whole name
   tokens after NFKC + homoglyph normalization and stemming/plural
   folding: a class matches when both of its tokens are present in
   either order with filler words allowed, or as a joined stem
   substring, so ``payment`` matches ``process_payment`` and
   ``payment.create`` but not ``repayment_report``, and
   ``reset_my_password``, ``export_all_credentials``,
   ``delete_the_account``, ``cancel_my_subscription``,
   ``passwordresetrequest``, ``deleteaccountnow``, ``accountdeletion``,
   ``chargeback``, ``payout``, ``pwd_reset``, fullwidth and homoglyph
   spellings are all DENY. Gerund/past forms (``terminating_user``,
   ``purging_data``, ``paid_invoice``) and joined spellings of them
   (``closingaccount``, ``purgedata``, ``chargecustomer``,
   ``wipeout``) are DENY too: joined matching uses truncated stems in
   both directions plus single-token substrings, with benign-span
   guards so ``repayment_report`` and ``charge_calculator`` stay
   ALLOW (bare ``charge`` only denies outside read/calculate
   contexts).
2. Emergency stop - when the operator sets OCTOPUS_MCP_EMERGENCY_STOP to
   any non-empty value outside the explicit falsy set {0,false,no,off},
   every non-read MCP tool is denied and agent-credential REST writes are
   denied (see app.main). Read-only tools keep working so agents can
   still inspect state during an incident. The flag is read from the
   process environment on every call: flipping it needs operator (host)
   access and a Hub process restart/redeploy to change the environment;
   it never takes an MCP call to flip.
3. CONFIRM - high-risk variants of otherwise allowed tools need a granted,
   unused, single-use, unexpired human approval (app.approvals) bound to
   the exact operation, a full SHA-256 hash of the effective payload, and
   the exact requester. Without one, the call does not execute; a pending
   approval is requested (reused if an identical one is already pending,
   so retries cannot flood the approvals table) and its id is returned.
   Mention-driven urgent dispatch is the one downgrade variant: without a
   granted approval the post/message still lands, but mention dispatch
   and wake are capped at ``normal`` (the same effect as an ALLOW normal
   dispatch) and a pending approval for the urgent variant is returned.
   A consumed grant is never refunded on handler failure: arguments are
   validated before consumption, and a handler that fails after
   consumption may already have produced a partial effect, so the
   grant stays spent (single-use) and the caller needs a fresh
   approval to retry. The one refund is a proven no-effect duplicate
   (stored=false, no dispatch).
4. ALLOW - everything else in the known tool table.

Unknown tools are DENY. Normal (non-high-risk) argument variants stay
ALLOW so everyday dispatch/messaging flows are unchanged; only the
variants in CONFIRM_TOOLS below are gated. Classification always uses
the *effective* arguments (for example an omitted send_task level that
resolves to urgent for a tenant/console caller is CONFIRM, exactly like
an explicit ``level=urgent``).
"""
import hashlib
import json
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from app.mentions import has_all_mention, strip_non_mention_spans

ALLOW = "allow"
CONFIRM = "confirm"
DENY = "deny"

EMERGENCY_STOP_ENV = "OCTOPUS_MCP_EMERGENCY_STOP"
# Fail closed: only these explicit values (or unset/empty) mean "off".
# A typo such as "ture", "enabled", "stop" or "2" activates the stop.
_FALSY = {"", "0", "false", "no", "off"}

# A granted CONFIRM approval is a short-lived bearer of one exact effect;
# it expires this long after the human decision.
APPROVAL_TTL = timedelta(minutes=30)

# Token stemming: plural folding plus the irregular stems that appear in
# operation names (cancellation/deletion/removal/closure/...). Applied to
# every token before sequence matching, so both word orders and plural
# forms of a blacklisted class match.
_STEMS = {
    "cancellation": "cancel", "cancelled": "cancel", "canceled": "cancel",
    "cancelling": "cancel", "canceling": "cancel", "cancels": "cancel",
    "deletion": "delete", "deleted": "delete", "deleting": "delete",
    "deletes": "delete",
    "removal": "remove", "removed": "remove", "removing": "remove",
    "removes": "remove",
    "closure": "close", "closed": "close", "closing": "close",
    "closes": "close",
    "destruction": "destroy", "destroyed": "destroy",
    "destroying": "destroy", "destroys": "destroy",
    "termination": "terminate", "terminated": "terminate",
    "terminating": "terminate", "terminates": "terminate",
    "exporting": "export", "exported": "export", "exports": "export",
    "resetting": "reset", "resets": "reset",
    "changed": "change", "changing": "change", "changes": "change",
    "charged": "charge", "charging": "charge", "charges": "charge",
    "refunded": "refund", "refunding": "refund", "refunds": "refund",
    "purging": "purge", "purged": "purge", "purges": "purge",
    "purgation": "purge",
    "wiping": "wipe", "wiped": "wipe", "wipes": "wipe",
    "paying": "pay", "paid": "pay", "pays": "pay",
    "checkouts": "checkout", "checkingout": "checkout",
    "checkedout": "checkout",
    "chargebacks": "chargeback", "chargingback": "chargeback",
    "chargedback": "chargeback",
    "payouts": "payout", "payingout": "payout", "paidout": "payout",
    "credentials": "credential", "secrets": "secret",
    "users": "user", "accounts": "account", "tenants": "tenant",
    "subscriptions": "subscription", "passwords": "password",
    "payments": "payment",
    "pwd": "password", "passwd": "password",
}

# Cyrillic/Greek lookalikes folded to Latin before tokenizing, so a
# homoglyph spelling (passw\u043erd_reset, delete_us\u0435rs) cannot
# slip the blacklist. Fullwidth forms fold via NFKC.
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u03b1": "a", "\u03bf": "o", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bc": "u", "\u03bd": "v", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x",
    "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
    "\u00ad": "",
})


def normalize_operation(name) -> str:
    """Canonical operation name for reserved/blacklist checks: NFKC,
    homoglyph folding, whitespace removed, lowercased. ``MCP.send_task``,
    `` mcp.send_task`` and fullwidth spellings all canonicalize to
    ``mcp.send_task``."""
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = text.translate(_HOMOGLYPHS)
    return re.sub(r"\s+", "", text).lower()


def _stem(token: str) -> str:
    if token in _STEMS:
        return _STEMS[token]
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(name) -> list[str]:
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = text.translate(_HOMOGLYPHS)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return [_stem(t) for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t]


def _pairs(left, right):
    out = []
    for a in left:
        for b in right:
            out.append((a, b))
            out.append((b, a))
    return tuple(out)


# Token classes that are blacklisted wherever both tokens appear in an
# operation/tool name (tokens are split on non-alphanumerics and
# camelCase, then stemmed). Matching is subsequence-style: filler
# words between the class tokens (reset_my_password,
# export_all_credentials, delete_the_account, cancel_my_subscription)
# and either word order still match.
BLACKLIST_TOKEN_PAIRS = (
    _pairs(("delete", "remove", "close", "destroy", "terminate"),
           ("account", "tenant", "user"))
    + _pairs(("cancel",), ("subscription",))
    + _pairs(("password",), ("change", "reset"))
    + _pairs(("credential", "secret"), ("export",))
    + _pairs(("charge",), ("back",))
    + _pairs(("pay",), ("out",))
)

# Single tokens that are blacklisted on their own.
_BLACKLIST_SINGLES = frozenset({
    "payment", "checkout", "refund", "purge", "wipe",
    "chargeback", "payout", "pay",
})

# Bare "charge" denies (charge, charge_customer, process_charge) except
# in read/calculate contexts (charge_calculator, charge_report).
_CHARGE_BENIGN_CONTEXT = frozenset({
    "calculator", "calculate", "estimate", "estimator", "report",
    "summary", "history", "list", "read", "view", "pricing", "station",
})


def _joined_stems():
    pairs = (
        [("delete", "account"), ("delete", "tenant"), ("delete", "user"),
         ("remove", "account"), ("remove", "tenant"), ("remove", "user"),
         ("close", "account"), ("close", "tenant"), ("close", "user"),
         ("destroy", "account"), ("destroy", "tenant"),
         ("destroy", "user"), ("terminate", "account"),
         ("terminate", "tenant"), ("terminate", "user"),
         ("cancel", "subscription"), ("password", "change"),
         ("password", "reset"), ("credential", "export"),
         ("secret", "export"), ("charge", "back"), ("pay", "out")]
    )
    out = set()
    for a, b in pairs:
        out.add(a + b)
        out.add(b + a)
    # pwd/passwd joined spellings (token stemming cannot split these).
    out.update({"pwdreset", "resetpwd", "passwdreset", "resetpasswd",
                "pwdchange", "changepwd"})
    return frozenset(out)


# Concatenated spellings with no separator/camel boundary to split on,
# matched as substrings of the joined name so suffix/prefix filler
# (passwordresetrequest, deleteaccountnow) still matches. Pair stems
# only: "payment" is deliberately absent so repayment_report is safe.
_BLACKLIST_JOINED = _joined_stems()

# Joined filler spellings: class stems in either order with filler
# between them and no separator to tokenize on (resetmypassword,
# exportallcredentials, deletetheaccount, cancelmysubscription).
# Bounded filler. Verb stems are truncated (delet/remov/clos/
# terminat/chang) in BOTH directions, so gerund/past joined
# forms (closingaccount, removingusers, terminatinguser,
# changingpassword) match exactly like their reverse spellings;
# "cancel" already prefixes cancelling/cancelled/cancellation.
_BLACKLIST_JOINED_PATTERNS = tuple(re.compile(pat) for pat in (
    r"(?:delet|remov|clos|destroy|terminat).{0,24}?(?:account|tenant|user)",
    r"(?:account|tenant|user).{0,24}?(?:delet|remov|clos|destroy|terminat)",
    r"cancel.{0,24}?subscription",
    r"subscription.{0,24}?cancel",
    r"(?:password|pwd|passwd).{0,24}?(?:reset|chang)",
    r"(?:reset|chang).{0,24}?(?:password|pwd|passwd)",
    r"(?:credential|secret).{0,24}?export",
    r"export.{0,24}?(?:credential|secret)",
    # charge/back and pay/out need no joined pair pattern: the
    # single-token substrings below (chargeback/charg, payout/pay)
    # already deny both orders, without matching benign "pay" spans
    # such as payload...out.
))

_JOINED_FOLDS = (
    ("deletion", "delete"), ("cancellation", "cancel"),
    ("removal", "remove"), ("closure", "close"),
    ("destruction", "destroy"), ("termination", "terminate"),
    ("credentials", "credential"), ("secrets", "secret"),
    ("passwords", "password"), ("subscriptions", "subscription"),
    ("accounts", "account"), ("tenants", "tenant"), ("users", "user"),
)

# Single-token classes as joined substrings (purgedata, wipeout,
# refundingpayment, paidinvoice, checkoutorder): truncated stems so
# gerund forms (purging/wiping) match too. Benign spans that merely
# contain a stem are scrubbed first -- repayment/repay/repaid (the
# re-pay family, cf. repayment_report), payload/payroll/display
# (contain "pay"), swipe/swiping (contain "wip"), charger/discharge
# (contain "charg") -- scrubbing the span, not exempting the whole
# name, so repaymentpayment still denies on the leftover "payment".
# Bare joined "charg" (chargecustomer) denies unless a benign
# read/calculate context substring is present (chargecalculator,
# chargereport), mirroring the separated-token charge rule.
_JOINED_BENIGN_SPANS = (
    "repayment", "repaying", "repaid", "repay",
    "payload", "payroll", "display",
    "swiping", "swiped", "swipe", "purgatory",
    "discharge", "charger",
)
_BLACKLIST_JOINED_SINGLES = (
    "payment", "checkout", "checkingout", "checkedout",
    "refund", "purg", "wip", "chargeback", "payout", "pay", "paid",
)


def is_blacklisted(operation) -> bool:
    """True when an operation/tool name hits the DENY blacklist."""
    tokens = _tokens(operation)
    if not tokens:
        return False
    token_set = set(tokens)
    if token_set & _BLACKLIST_SINGLES:
        return True
    if "charge" in token_set and not (token_set & _CHARGE_BENIGN_CONTEXT):
        return True
    for a, b in BLACKLIST_TOKEN_PAIRS:
        if a in token_set and b in token_set:
            return True
    joined = "".join(tokens)
    for old, new in _JOINED_FOLDS:
        joined = joined.replace(old, new)
    if any(stem in joined for stem in _BLACKLIST_JOINED):
        return True
    if any(pat.search(joined) for pat in _BLACKLIST_JOINED_PATTERNS):
        return True
    scrubbed = joined
    for span in _JOINED_BENIGN_SPANS:
        scrubbed = scrubbed.replace(span, "")
    if any(stem in scrubbed for stem in _BLACKLIST_JOINED_SINGLES):
        return True
    return ("charg" in scrubbed
            and not any(ctx in scrubbed
                        for ctx in _CHARGE_BENIGN_CONTEXT))


def emergency_stop_active() -> bool:
    """Fail closed: any non-empty value outside {0,false,no,off} stops."""
    raw = os.environ.get(EMERGENCY_STOP_ENV, "")
    return str(raw).strip().lower() not in _FALSY


def _clean(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _clean_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def clean_surrogates(value):
    """Lone surrogates -> U+FFFD, valid pairs combine (F6r, same
    degradation as octopus.fleet.models.clean_surrogates; duplicated
    here because mcp_policy must not depend on the fleet package
    being on sys.path yet). Bytes (BLOB-class poison in a text
    field, PR310 round 9) coerce to tolerant text."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            value = bytes(value).decode("utf-8", "surrogatepass")
        except UnicodeDecodeError:
            return bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return value
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        return value
    out = []
    i = 0
    while i < len(value):
        code = ord(value[i])
        if 0xD800 <= code <= 0xDBFF and i + 1 < len(value) \
                and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((code - 0xD800) << 10)
                           + (ord(value[i + 1]) - 0xDC00)))
            i += 2
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
            i += 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def clean_surrogates_deep(value):
    """clean_surrogates over str/bytes/dict keys+values/list/tuple.
    Round 11 B1-R1 sibling: non-finite floats degrade to None (same
    degradation as app.messaging.clean_surrogates_deep) so a NaN in a
    request payload / error detail can never 500 the render or the
    canonical-JSON hash."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, bytes, bytearray, memoryview)):
        return clean_surrogates(value)
    if isinstance(value, dict):
        return {(clean_surrogates(k)
                 if isinstance(k, (str, bytes, bytearray, memoryview))
                 else clean_surrogates_deep(k)):
                clean_surrogates_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_surrogates_deep(v) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_surrogates_deep(v) for v in value)
    return value


def payload_target(prefix: str, payload: dict) -> str:
    """Approval target binding one exact effective payload.

    Full SHA-256 (not truncated) of the canonical JSON payload, so a
    grant for one title/body/mentions set cannot be spent on another.

    F6r: the payload is surrogate-cleaned before hashing. A lone
    surrogate in a request field (list[str] items and free-form
    payload text accept them) must not crash the strict UTF-8 encode
    into an untyped HTTP 500; cleaning to U+FFFD matches how stored
    state degrades, so distinct storable payloads stay distinct and
    clean-payload targets are byte-identical to before.
    """
    canonical = json.dumps(clean_surrogates_deep(payload),
                           ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def effective_send_task_level(args: dict, caller_agent) -> str:
    """The level send_task will actually run at (mirrors the handler):
    explicit level wins; omitted resolves urgent for tenant/console
    callers, normal for an agent caller."""
    level = _clean(args.get("level")) if isinstance(args, dict) else ""
    if level:
        return level
    return "urgent" if caller_agent in (None, "console") else "normal"


_MENTION_RE = re.compile(
    r"(?:^|[\s(\[（【，。、：:,;])@([A-Za-z0-9_.-]+|全体)")


def text_mentions(text) -> list[str]:
    """In-text @mentions with the services' parser parity: code spans,
    URLs and emails are stripped first (app.mentions), and the
    @全体 all-mention alias is a mention here exactly as it is in
    blackboard/group expansion."""
    if not isinstance(text, str):
        return []
    cleaned = strip_non_mention_spans(text)
    return [m for m in _MENTION_RE.findall(cleaned) if m]


def has_mentions(args: dict, *, text_key: str) -> bool:
    """True when a post/message carries explicit or in-text mentions
    (including @all/@everyone/@全体), i.e. mention-driven dispatch.
    All-mention detection reuses app.mentions.has_all_mention, the
    exact predicate the blackboard/group services expand with, so a
    spelling the services wake urgently on can never slip the gate."""
    explicit = _clean_list(args.get("mentions"))
    if explicit:
        return True
    text = args.get(text_key)
    if isinstance(text, str) and has_all_mention(text, explicit):
        return True
    return bool(text_mentions(text))


def _send_task_payload(args: dict, caller_agent) -> dict:
    return {
        "agent_id": _clean(args.get("agent_id")),
        "title": _clean(args.get("title")),
        "body": _clean(args.get("body")),
        "level": effective_send_task_level(args, caller_agent),
        "acceptance_criteria": _clean(args.get("acceptance_criteria")),
        "parent_task_id": _clean(args.get("parent_task_id")),
    }


def _blackboard_payload(args: dict) -> dict:
    return {
        "content": _clean(args.get("content")),
        "title": _clean(args.get("title")),
        "kind": _clean(args.get("kind")) or "fact",
        "pinned": args.get("pinned") is True,
        "mentions": _clean_list(args.get("mentions")),
        "task_id": _clean(args.get("task_id")),
        "project_id": _clean(args.get("project_id")),
    }


def _group_payload(args: dict) -> dict:
    return {
        "chat_id": _clean(args.get("chat_id")),
        "text": _clean(args.get("text")),
        "mentions": _clean_list(args.get("mentions")),
    }


def confirm_target(tool_name: str, args: dict, caller_agent=None) -> str:
    """The bound approval target for a CONFIRM variant of a tool."""
    if tool_name == "send_task":
        return payload_target(
            "task", _send_task_payload(args, caller_agent))
    if tool_name == "update_task_status":
        return payload_target("cancel", {
            "task_id": _clean(args.get("task_id")),
            "status": _clean(args.get("status")),
            "reason": _clean(args.get("reason")),
        })
    if tool_name == "post_blackboard":
        return payload_target("rule", _blackboard_payload(args))
    if tool_name == "group_send":
        return payload_target("group", _group_payload(args))
    return payload_target(tool_name, {})


def _excerpt(text: str, limit: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text[:limit] + ("..." if len(text) > limit else "")


def confirm_reason(tool_name: str, args: dict, caller_agent=None) -> str:
    """Human-readable approval reason: the approver sees what they grant
    (title/content/text excerpt), never a bare hash. This text lives on
    the approval row for the tenant approver; audit entries keep only
    the bound target hash."""
    if tool_name == "send_task":
        p = _send_task_payload(args, caller_agent)
        parts = [f"urgent task to {p['agent_id'] or '(no agent)'}",
                 f"title: {_excerpt(p['title']) or '(no title)'}"]
        if p["body"]:
            parts.append(f"body: {_excerpt(p['body'])}")
        if p["acceptance_criteria"]:
            parts.append(f"acceptance: {_excerpt(p['acceptance_criteria'])}")
        if p["parent_task_id"]:
            parts.append(f"parent_task_id: {p['parent_task_id']}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    if tool_name == "update_task_status":
        return (f"MCP CONFIRM tier: cancel task "
                f"{_clean(args.get('task_id')) or '(no task)'}"
                + (f" | reason: {_excerpt(_clean(args.get('reason')))}"
                   if _clean(args.get("reason")) else ""))
    if tool_name == "post_blackboard":
        p = _blackboard_payload(args)
        label = ("pinned rule" if p["kind"] == "rule" and p["pinned"]
                 else "mention dispatch (urgent)")
        parts = [label,
                 f"title: {_excerpt(p['title']) or '(no title)'}",
                 f"content: {_excerpt(p['content'])}"]
        if p["mentions"]:
            parts.append(f"mentions: {', '.join(p['mentions'])}")
        if p["task_id"]:
            parts.append(f"task_id: {p['task_id']}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    if tool_name == "group_send":
        p = _group_payload(args)
        parts = [f"group mention dispatch (urgent) in chat "
                 f"{p['chat_id'] or '(no chat)'}",
                 f"text: {_excerpt(p['text'])}"]
        if p["mentions"]:
            parts.append(f"mentions: {', '.join(p['mentions'])}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    return f"MCP CONFIRM tier: {tool_name} needs human approval"


# High-risk argument variants. The approval operation is "mcp.<tool>";
# the target binds the approval to one concrete effective payload.
# post_blackboard/group_send mention variants are CONFIRM for the
# *urgent* dispatch: without a grant they downgrade to normal instead
# of blocking the post/message (see module docstring).
CONFIRM_TOOLS = frozenset({
    "send_task", "update_task_status", "post_blackboard", "group_send",
})


def _is_confirm_variant(tool_name: str, args: dict, caller_agent) -> bool:
    if tool_name == "send_task":
        return effective_send_task_level(args, caller_agent) == "urgent"
    if tool_name == "update_task_status":
        # Exact handler spelling only: "Cancelled" is rejected by the
        # handler as an unknown status and must never reach the gate
        # (it would otherwise burn a grant on a call that cannot run).
        return args.get("status") == "cancelled"
    if tool_name == "post_blackboard":
        kind = _clean(args.get("kind")) or "fact"
        if kind == "rule" and args.get("pinned") is True:
            return True
        return has_mentions(args, text_key="content")
    if tool_name == "group_send":
        if has_mentions(args, text_key="text"):
            return True
        # A plain group message from the tenant/console identity is
        # delivered urgent to every member (owner-sent default), so it
        # is the same urgent-dispatch variant with no explicit mention.
        return caller_agent in (None, "console")
    return False


def classify(tool_name: str, args, *, read_only: bool, known: bool,
             caller_agent=None) -> tuple[str, str, str]:
    """Return (tier, operation, target). operation/target are set for
    CONFIRM (the approval binding) and empty otherwise.

    Non-dict arguments fail closed (DENY) at this layer too, even
    though the RPC layer rejects them first.
    """
    if not known or is_blacklisted(tool_name):
        return DENY, "", ""
    if not isinstance(args, dict):
        return DENY, "", ""
    if emergency_stop_active() and not read_only:
        return DENY, "", ""
    if tool_name in CONFIRM_TOOLS:
        try:
            if _is_confirm_variant(tool_name, args, caller_agent):
                return (CONFIRM, f"mcp.{tool_name}",
                        confirm_target(tool_name, args, caller_agent))
        except Exception:
            # A malformed argument set must not slip past the gate; the
            # tool handler will reject it, but classify fail-closed first.
            return CONFIRM, f"mcp.{tool_name}", ""
    return ALLOW, "", ""


def base_tier(tool_name: str, *, read_only: bool, known: bool) -> str:
    """Tier shown in tools/list: CONFIRM when the tool has a gated
    variant, DENY for blacklisted/unknown or (while the emergency stop
    is active) any non-read tool, otherwise ALLOW."""
    if not known or is_blacklisted(tool_name):
        return DENY
    if emergency_stop_active() and not read_only:
        return DENY
    if tool_name in CONFIRM_TOOLS:
        return CONFIRM
    return ALLOW


def approval_expired(row: dict, *, now: datetime | None = None) -> bool:
    """True when a granted approval is past its TTL (or has no usable
    decision time: fail closed)."""
    decided_at = (row or {}).get("decided_at")
    if not decided_at:
        return True
    try:
        decided = datetime.fromisoformat(str(decided_at))
    except ValueError:
        return True
    if decided.tzinfo is None:
        decided = decided.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current > decided + APPROVAL_TTL
