"""Review three-stage flow, commander dispatch template, @mention
disambiguation and the structured high-risk guard (card1 #ksaff8).

Mechanism rewrite inspired by ldjx7/multi-agent-account-manager
(Apache-2.0, ideas only; no code copied). Three differences from the
source project are deliberate:

- High-risk interception is NOT keyword heuristics over free text.
  A dispatch carries a structured ``action`` object; its ``kind`` is
  canonicalised at ONE normalization layer (fixpoint decode +
  NFKC/casefold/confusable folding) and then classified against an
  allowlist. Allowlisted kinds pass, R-01 kinds require a user
  confirmation bound to the exact action fingerprint, and anything
  unknown or malformed fails closed. Free-text wording never decides.
- Commander dispatch must land on a fleet task card carrying the six
  fields + a lease bound; a dispatch without a card is invalid.
- @mentions of same-name members never guess: a bare ambiguous name
  raises a clarification error listing candidates; only an exact
  agent id or a name(channel#id-prefix) token with a unique match
  resolves.
"""
import base64
import binascii
import hashlib
import json
import math
import re
import unicodedata
import urllib.parse

from app import mentions as mention_service

# --- structured guard -------------------------------------------------------

ALLOW_KINDS = frozenset({
    "read", "research", "draft", "writecode", "review", "test",
    "dispatch", "summarize", "translate",
})
# R-01 list, as structured kinds (spend / upgrade / subscribe / order /
# trade / transfer / sign / account-identity change / delete data /
# external publish / create-or-delete bot).
HIGH_RISK_KINDS = frozenset({
    "spend", "pay", "payment", "purchase", "upgrade", "subscribe",
    "order", "trade", "transfer", "sign", "accountchange",
    "identitychange", "delete", "deletedata", "publish",
    "externalpublish", "createbot", "deletebot", "merge", "deploy",
})
USER_CONFIRMERS = frozenset({"user", "owner"})

# Cyrillic/Greek lookalikes that NFKC does not fold to Latin.
_CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y",
    "х": "x", "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w",
}
_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})")
_B64_RE = re.compile(r"^[A-Za-z0-9+/=_-]{4,}$")


def _decode_escapes(text):
    def repl(m):
        token = m.group(0)
        try:
            return chr(int(token[2:], 16))
        except ValueError:
            return token
    return _ESCAPE_RE.sub(repl, text)


def _try_base64(text):
    """Decode only when the WHOLE token is base64 for printable text;
    anything else is left untouched (classification then fails closed
    if it is not an allowlisted kind)."""
    token = text.strip()
    if not _B64_RE.match(token) or len(token) % 4 == 1:
        return text
    # A plain word (all-lower / all-upper / Capitalized, no padding)
    # is a word, not an encoding: "User"/"Sign" are themselves valid
    # base64 for printable junk and must not canonicalize away from
    # their meaning. Encoded spellings carry padding or mixed-case
    # entropy a plain word does not.
    if token.isalpha() and (token.islower() or token.isupper()
                            or token == token.capitalize()):
        return text
    padded = token + "=" * (-len(token) % 4)
    try:
        raw = base64.b64decode(padded, altchars=b"-_", validate=False)
        decoded = raw.decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return text
    if decoded and all(ch.isprintable() for ch in decoded):
        return decoded
    return text


def canonical_kind(raw):
    """One normalization layer, run to a fixpoint (bounded): layered
    encodings (percent-of-percent, base64-of-base64, NFKC producing a
    fresh escape) cannot slip a different spelling past the guard
    than the one classified. Returns '' for empty/malformed input;
    callers fail closed on ''."""
    if not isinstance(raw, str) or len(raw) > 200:
        return ""
    text = raw
    for _ in range(6):
        before = text
        text = unicodedata.normalize("NFKC", text)
        text = _decode_escapes(text)
        text = urllib.parse.unquote(text)
        text = _try_base64(text.strip())
        # No casefold inside the loop: it would destroy the case
        # information a nested base64 layer still needs.
        text = unicodedata.normalize("NFKC", text)
        if text == before:
            break
    text = text.casefold()
    # Fold accents and confusables, drop every non-alphanumeric
    # (zero-width, bidi controls, separators, punctuation) so split
    # spellings reassemble before classification.
    decomposed = unicodedata.normalize("NFKD", text)
    out = []
    for ch in decomposed:
        if unicodedata.combining(ch):
            continue
        ch = _CONFUSABLES.get(ch, ch)
        if ch.isalnum():
            out.append(ch)
    return "".join(out)


def action_fingerprint(action, assignee):
    """Binds the canonical kind AND the raw spelling the user saw,
    plus target/amount/assignee: a confirmation for one spelling or
    target cannot be replayed onto another."""
    raw_kind = action.get("kind") if isinstance(action, dict) else None
    amount = action.get("amount")
    if isinstance(amount, float) and amount.is_integer():
        amount = int(amount)  # 100 and 100.0 are the same amount
    target = action.get("target")
    payload = {
        "kind": canonical_kind(raw_kind),
        "raw_kind_sha256": hashlib.sha256(
            str(raw_kind).encode("utf-8", "surrogatepass")).hexdigest(),
        # Exact target spelling: surrounding whitespace is a different
        # target string than the one the user confirmed.
        "target": target if isinstance(target, str) else "",
        "amount": amount,
        # Exact assignee: g1 and G1 are distinct assignees; a
        # confirmation bound to one never validates for the other.
        "assignee": assignee if isinstance(assignee, str) else "",
    }
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


class GuardRefusal(ValueError):
    """Structured-guard refusal (400 at the route)."""


AMOUNT_MAX = 10 ** 15


def _amount_ok(amount):
    # Total over JSON inputs: never float-convert a big int
    # (math.isfinite(10**400) raises OverflowError -> 500).
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return False
    if isinstance(amount, int):
        return 0 <= amount <= AMOUNT_MAX
    return math.isfinite(amount) and 0 <= amount <= AMOUNT_MAX


def guard_action(action, *, assignee, actor, actor_is_user=None):
    """Classify a structured action. Returns the canonical kind when
    the dispatch may proceed; raises GuardRefusal otherwise.

    - no action / allowlisted kind: proceed (canonical form is what
      downstream must use, never the raw spelling);
    - R-01 kind: proceed only with confirmation {confirmed_by:
      user|owner, fingerprint} matching this exact action, and the
      actor may not confirm their own dispatch;
    - unknown / malformed kind, bad amount, missing target on a
      high-risk action: fail closed.
    """
    if action is None:
        return None
    if not isinstance(action, dict):
        raise GuardRefusal("action must be an object {kind, target, amount}")
    extra = set(action) - {"kind", "target", "amount", "confirmation"}
    if extra:
        raise GuardRefusal(f"action has unknown fields {sorted(extra)}")
    kind = canonical_kind(action.get("kind"))
    amount = action.get("amount")
    if amount is not None and not _amount_ok(amount):
        raise GuardRefusal(
            "action.amount must be a finite non-negative number "
            f"no greater than {AMOUNT_MAX}")
    if kind in ALLOW_KINDS:
        return kind
    if kind not in HIGH_RISK_KINDS:
        raise GuardRefusal(
            f"unknown action kind {action.get('kind')!r}: fail closed "
            "(structured kinds only, no free-text classification)")
    target = action.get("target")
    if not isinstance(target, str) or not target.strip():
        raise GuardRefusal(f"high-risk action {kind} requires a target")
    confirmation = action.get("confirmation")
    if isinstance(confirmation, dict) and set(confirmation) - {
            "confirmed_by", "fingerprint"}:
        raise GuardRefusal("confirmation has unknown fields")
    if not isinstance(confirmation, dict):
        raise GuardRefusal(
            f"high-risk action {kind} requires R-01 user confirmation "
            "bound to this action fingerprint")
    confirmer = canonical_kind(confirmation.get("confirmed_by"))
    if confirmer not in USER_CONFIRMERS:
        raise GuardRefusal(
            "R-01 confirmation must come from the user; a member or "
            "commander cannot confirm their own high-risk dispatch")
    # Confirmation validity binds the AUTHENTICATED actor class, not
    # the claimed confirmed_by string: the fingerprint is an unkeyed
    # hash over public fields, so an agent-authenticated dispatch can
    # never assert user confirmation by computing it. Only a
    # user-authenticated (tenant-key) request may satisfy the gate.
    if actor_is_user is None:
        actor_is_user = canonical_kind(actor) in USER_CONFIRMERS
    if not actor_is_user:
        raise GuardRefusal(
            "R-01 confirmation may only be asserted by a "
            "user-authenticated request; an agent-authenticated "
            "dispatch cannot confirm a high-risk action")
    if confirmation.get("fingerprint") != action_fingerprint(action, assignee):
        raise GuardRefusal(
            "R-01 confirmation fingerprint does not match this exact "
            "action (kind/target/amount/assignee); re-confirm")
    return kind


# --- commander dispatch template (six fields + lease) -----------------------

LEASE_MIN_MINUTES = 5
LEASE_MAX_MINUTES = 240  # G-36: lease at most 4 h


def _nonblank(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-blank string")
    return value.strip()


def _criteria(value, what, key):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{what} must be a non-empty list")
    out = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError(f"each {what} entry must be an object")
        if set(item) - {"text", key}:
            raise ValueError(f"each {what} entry has unknown fields")
        out.append({"text": _nonblank(item.get("text"), f"{what}.text"),
                    key: _nonblank(item.get(key), f"{what}.{key}")})
    return out


def validate_commander_card(card):
    """Validate the six-field card template + lease bound. Returns the
    normalized card; raises ValueError naming the missing field. A
    commander assignment without this card is not a valid dispatch."""
    if not isinstance(card, dict):
        raise ValueError(
            "commander assignment requires a six-field task card "
            "(no-card dispatch is invalid)")
    extra = set(card) - {"instruction", "deliverables",
                         "acceptance_criteria", "non_goals",
                         "change_record", "conclusion_binding",
                         "lease_minutes"}
    if extra:
        raise ValueError(f"card has unknown fields {sorted(extra)}")
    instruction = card.get("instruction")
    if not isinstance(instruction, dict):
        raise ValueError("card.instruction must be {text, kind, source}")
    if set(instruction) - {"text", "kind", "source"}:
        raise ValueError("card.instruction has unknown fields")
    # Guard-grade canonicalization for kind/source (same layer as
    # action kinds): fullwidth/Cyrillic/zero-width/NBSP/accented/
    # percent/base64/separated spellings of "user" are still the
    # user, and legit variants normalize instead of false-blocking.
    # The canonical form is what gets stored.
    kind = canonical_kind(_nonblank(instruction.get("kind"),
                                    "card.instruction.kind"))
    source = canonical_kind(_nonblank(instruction.get("source"),
                                      "card.instruction.source"))
    if not kind or not source:
        raise ValueError(
            "card.instruction.kind/source must canonicalize to a "
            "non-empty token")
    if kind not in ("original", "relay"):
        raise ValueError("card.instruction.kind must be original or relay")
    if kind == "original" and source not in ("user", "owner"):
        raise ValueError(
            "original instruction must come from the user; a member "
            "paraphrase is kind=relay with its source")
    if kind == "relay" and source in ("user", "owner"):
        raise ValueError("relay instruction must name the member it came from")
    deliverables = card.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        raise ValueError("card.deliverables must be a non-empty list")
    change = card.get("change_record")
    if not isinstance(change, dict):
        raise ValueError("card.change_record must be {change, impact}")
    if set(change) - {"change", "impact"}:
        raise ValueError("card.change_record has unknown fields")
    binding = card.get("conclusion_binding")
    if not isinstance(binding, dict):
        raise ValueError(
            "card.conclusion_binding must be "
            "{instruction_version, head, invalidation}")
    if set(binding) - {"instruction_version", "head", "invalidation"}:
        raise ValueError("card.conclusion_binding has unknown fields")
    version = binding.get("instruction_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError(
            "card.conclusion_binding.instruction_version must be a "
            "positive integer")
    lease = card.get("lease_minutes", 60)
    if isinstance(lease, bool) or not isinstance(lease, int) or not (
            LEASE_MIN_MINUTES <= lease <= LEASE_MAX_MINUTES):
        raise ValueError(
            f"card.lease_minutes must be an int in "
            f"[{LEASE_MIN_MINUTES}, {LEASE_MAX_MINUTES}]")
    return {
        "instruction": {
            "text": _nonblank(instruction.get("text"),
                              "card.instruction.text"),
            "kind": kind, "source": source},
        "deliverables": [_nonblank(d, "card.deliverables[]")
                         for d in deliverables],
        "acceptance_criteria": _criteria(
            card.get("acceptance_criteria"), "card.acceptance_criteria",
            "check"),
        "non_goals": _criteria(card.get("non_goals"), "card.non_goals",
                               "judge"),
        "change_record": {
            "change": _nonblank(change.get("change"),
                                "card.change_record.change"),
            "impact": _nonblank(change.get("impact"),
                                "card.change_record.impact")},
        "conclusion_binding": {
            "instruction_version": version,
            "head": _nonblank(binding.get("head"),
                              "card.conclusion_binding.head"),
            "invalidation": _nonblank(
                binding.get("invalidation"),
                "card.conclusion_binding.invalidation")},
        "lease_minutes": lease,
    }


# --- review three-stage state machine ---------------------------------------

STAGES = ("draft", "review", "finalize")
# (stage, outcome) -> next stage. Review may send work back to draft
# (rollback); finalize is reachable ONLY from a completed review.
_TRANSITIONS = {
    ("draft", "completed"): "review",
    ("draft", "failed"): "failed",
    ("draft", "cancelled"): "failed",
    ("review", "completed"): "finalize",
    ("review", "returned"): "draft",
    ("review", "failed"): "failed",
    ("review", "cancelled"): "failed",
    ("finalize", "completed"): "done",
    ("finalize", "failed"): "failed",
    ("finalize", "cancelled"): "failed",
}


def next_stage(stage, outcome):
    try:
        return _TRANSITIONS[(stage, outcome)]
    except KeyError:
        raise ValueError(
            f"illegal review-flow transition {stage!r} + {outcome!r}; "
            "finalize requires a completed review") from None


# --- @mention disambiguation -------------------------------------------------

class AmbiguousMention(ValueError):
    """Bare @name matches several members: clarify, never guess."""

    def __init__(self, token, candidates):
        self.token = token
        self.candidates = candidates
        listing = ", ".join(c["token"] for c in candidates)
        super().__init__(
            f"ambiguous mention @{token}: several members share this "
            f"name; clarify with one of: {listing}")


def _norm_name(raw):
    text = unicodedata.normalize("NFKC", str(raw or "")).casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    out = []
    for ch in decomposed:
        if unicodedata.combining(ch):
            continue
        ch = _CONFUSABLES.get(ch, ch)
        if ch.isalnum():
            out.append(ch)
    return "".join(out)


def mention_token(member, members=None):
    """The unambiguous spelling for one member: name(channel#prefix).
    The id prefix lengthens past 6 until unique among same-name +
    same-channel members, so a clarification candidate token always
    resolves to exactly its member (shared-prefix ids included)."""
    name = str(member.get("name") or member["agent_id"])
    channel = str(member.get("channel") or "hub")
    agent_id = str(member["agent_id"])
    prefix_len = min(6, len(agent_id))
    if members:
        peers = [str(m["agent_id"]) for m in members
                 if m is not member
                 and _norm_name(m.get("name") or m["agent_id"])
                 == _norm_name(name)
                 and _norm_name(m.get("channel") or "hub")
                 == _norm_name(channel)]
        while prefix_len < len(agent_id) and any(
                peer.casefold().startswith(
                    agent_id[:prefix_len].casefold())
                for peer in peers):
            prefix_len += 1
    return f"@{name}({channel}#{agent_id[:prefix_len]})"


_TOKEN_RE = re.compile(r"^@?([^\s@()]+)(?:\(([^()#\s]+)#([^\s()]+)\))?$")


def resolve_mention(token, members):
    """Resolve one @token against members [{agent_id, name, channel}].

    Exact agent id wins; name(channel#id-prefix) must match name,
    channel AND an id prefix of at least 4 chars, uniquely; a bare
    name resolves only when unique, otherwise AmbiguousMention.
    """
    raw = str(token or "").strip()
    match = _TOKEN_RE.match(raw)
    if not match:
        raise ValueError(f"malformed mention token {token!r}")
    name_part, channel, prefix = match.groups()
    # Exact agent-id mention (ids are unique by construction).
    for member in members:
        if str(member["agent_id"]).casefold() == name_part.casefold() \
                and channel is None:
            return member["agent_id"]
    wanted = _norm_name(name_part)
    named = [m for m in members
             if _norm_name(m.get("name") or m["agent_id"]) == wanted]
    if channel is not None:
        if len(prefix) < 4:
            raise ValueError(
                "disambiguation id prefix must be at least 4 characters")
        hits = [m for m in named
                if _norm_name(m.get("channel") or "hub")
                == _norm_name(channel)
                and str(m["agent_id"]).casefold().startswith(
                    prefix.casefold())]
        if len(hits) == 1:
            return hits[0]["agent_id"]
        if not hits:
            raise ValueError(f"no member matches mention {token!r}")
        raise AmbiguousMention(raw.lstrip("@"), [
            {"agent_id": m["agent_id"], "token": mention_token(m, members)}
            for m in hits])
    if len(named) == 1:
        return named[0]["agent_id"]
    if not named:
        raise ValueError(f"no member matches mention {token!r}")
    raise AmbiguousMention(name_part, [
        {"agent_id": m["agent_id"], "token": mention_token(m, members)}
        for m in named])


_MENTION_TEXT_RE = re.compile(r"@([^\s@()]+(?:\([^()\s]*\))?)")


def parse_mentions(text, members):
    """Resolve every @token in text (code spans / URLs / emails never
    count). Ambiguity raises AmbiguousMention instead of guessing a
    dispatch target."""
    if not isinstance(text, str):
        return []
    members = [m for m in (members or [])
               if isinstance(m, dict) and m.get("agent_id")]
    cleaned = mention_service.strip_non_mention_spans(text)
    out = []
    for match in _MENTION_TEXT_RE.finditer(cleaned):
        token = match.group(1).rstrip(".,;:!?，。；：！？")
        if not token or mention_service.is_all_alias(token):
            continue
        agent_id = resolve_mention(token, members)
        if agent_id not in out:
            out.append(agent_id)
    return out
