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
import html
import hashlib
import json
import math
import re
import unicodedata
import urllib.parse

from app import mentions as mention_service
from app.unicode_fold import UNICODE_FOLD_MAP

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

# Confusable folding uses the generated UTS #39 skeleton table
# (app.unicode_fold, mirrored from the Dart closure table; Armenian,
# Cherokee, Cyrillic, Greek, ...). No hand-enumerated lookalike list:
# a hand table is exactly what sibling variants walk around (B6-R3).
def _skeleton_fold(text):
    return "".join(UNICODE_FOLD_MAP.get(ord(ch), ch) for ch in text)


_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|x[0-9a-fA-F]{2})")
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
    # Whitespace/newlines inside an encoded spelling are separators,
    # not a different token (B6-R3: base64 with newline/space).
    token = re.sub(r"\s+", "", text.strip())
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
    """One normalization layer, run to a TRUE fixpoint: layered
    encodings (percent/base64/escape/HTML-entity, nested past any
    small fixed bound) decode until a full pass changes nothing.
    Every decode step shrinks or preserves length, so the loop
    terminates; the generous bound is a safety net, and a token
    still changing at the bound is refused as unmatchable rather
    than stored half-decoded (B6-R3). Confusables fold via the
    UTS #39 skeleton table; any residual non-ASCII alphanumeric
    (a script the skeleton does not fold to ASCII) yields a
    "nonascii:"-prefixed form that can never equal an ASCII enum
    (user/owner/original/relay/kinds/outcomes), so visual
    impersonation cannot be stored as a relay source. Returns ''
    for empty/malformed input; callers fail closed on ''."""
    if not isinstance(raw, str) or len(raw) > 4096:
        return ""
    text = raw
    for _ in range(64):
        before = text
        text = unicodedata.normalize("NFKC", text)
        text = html.unescape(text)
        text = _decode_escapes(text)
        text = urllib.parse.unquote(text)
        text = _try_base64(text.strip())
        # No casefold inside the loop: it would destroy the case
        # information a nested base64 layer still needs.
        text = unicodedata.normalize("NFKC", text)
        if text == before:
            break
    else:
        return "nonascii:unresolved-encoding"
    text = _skeleton_fold(text.casefold()).casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    out = []
    for ch in decomposed:
        if unicodedata.combining(ch):
            continue
        ch = _skeleton_fold(ch).casefold()
        if ch.isalnum():
            out.append(ch)
    folded = "".join(out)
    if any(ord(ch) > 127 for ch in folded):
        return "nonascii:" + folded
    return folded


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
    if not kind or not source or source.startswith("nonascii:"):
        raise ValueError(
            "card.instruction.kind/source must canonicalize to a "
            "non-empty ASCII token (unfoldable-script spellings are "
            "refused, never stored as a visual impersonation)")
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
        ch = _skeleton_fold(ch)
        if ch.isalnum():
            out.append(ch)
    return "".join(out)


_TOKEN_SAFE = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-")


def _encode_token_part(raw):
    """Percent-encode one token part (B7-R5): every byte outside the
    safe alphabet [A-Za-z0-9._~-] becomes %XX of its UTF-8 encoding,
    '%' itself included. Generation is therefore injective and the
    emitted token never contains space/paren/@/# inside a part, so
    it always parses back -- for every legitimate name/channel/id
    shape (agent name is only min_length=1). Ordinary names are
    unchanged: @muse(hub#muse-a)."""
    out = []
    for byte in str(raw).encode("utf-8", "surrogatepass"):
        ch = chr(byte)
        out.append(ch if ch in _TOKEN_SAFE else f"%{byte:02X}")
    return "".join(out)


def _decode_token_part(raw):
    """Inverse of _encode_token_part, decoded exactly ONCE: a name
    literally containing '%20' generates '%2520' and decodes back to
    '%20', never to a space. Hand-written plain parts pass through."""
    return urllib.parse.unquote(str(raw), encoding="utf-8",
                                  errors="replace")


def _exact_str(value):
    """Snapshot a value as an exact ``str`` (type is str), B7-R8.

    ``str(x)`` is not a snapshot for a str subclass whose
    ``__str__`` returns self: the subclass survives and its hostile
    ``__eq__``/``casefold``/``startswith`` leak non-ValueError
    errors downstream. ``str.__str__`` bypasses the override and
    returns an exact str; a non-str value keeps the old ``str()``
    coercion, with its result exactified the same way (a hostile
    ``__str__`` may return a subclass instance). Anything that
    still is not exact raises, and the caller drops the member."""
    if type(value) is str:
        return value
    if isinstance(value, str):
        snapshot = str.__str__(value)
    else:
        snapshot = str(value)
        if type(snapshot) is not str:
            snapshot = str.__str__(snapshot)
    if type(snapshot) is not str:
        raise TypeError("snapshot is not an exact str")
    return snapshot


def _safe_type_label(value):
    """Type name for error messages, never caller-controlled (B8-R9).

    ``type(x).__name__`` reads a metaclass attribute: a raising
    ``__name__`` property, or one returning a str subclass / plain
    object with hostile ``__format__``, leaks a non-ValueError from
    the error path itself. Fetch and exactify inside one try --
    ``str.__str__`` bypasses subclass overrides and rejects non-str
    labels -- and fall back to a constant label on any failure.
    Well-formed types keep their real name (``NoneType``, ``dict``,
    ...), so legitimate messages are unchanged."""
    try:
        return str.__str__(type(value).__name__)
    except Exception:
        return "object"


def _normalize_member(member):
    """One member shape -> plain {agent_id, name, channel} snapshot,
    or None when unusable (B7-R7). Usable means a dict carrying a
    non-empty string agent_id; name/channel coerce to plain strings
    once here (missing/empty name falls back to the id, channel to
    "hub", as before). All three fields snapshot as exact str
    (B7-R8), and no truthiness test ever runs on a caller str
    subclass (hostile ``__bool__``/``__len__``): isinstance first,
    exactify, then judge emptiness on the exact value. Snapshotting
    at this single layer means no later code touches the caller's
    objects, so degraded shapes -- non-dict entries, missing/
    non-string agent_id, a dict subclass whose accessors raise,
    a str subclass with hostile methods -- can never crash
    resolution with a non-ValueError leak."""
    try:
        if not isinstance(member, dict):
            return None
        raw_id = member.get("agent_id")
        if not isinstance(raw_id, str):
            return None
        agent_id = _exact_str(raw_id)
        if not agent_id:
            return None
        raw_name = member.get("name")
        if isinstance(raw_name, str):
            name = _exact_str(raw_name) or agent_id
        elif raw_name:
            name = _exact_str(raw_name)
        else:
            name = agent_id
        raw_channel = member.get("channel")
        if isinstance(raw_channel, str):
            channel = _exact_str(raw_channel) or "hub"
        elif raw_channel:
            channel = _exact_str(raw_channel)
        else:
            channel = "hub"
        return {"agent_id": agent_id, "name": name,
                "channel": channel}
    except Exception:
        return None


def _normalize_members(members):
    """Normalize the members argument once at each public entry
    (B7-R7): a non-iterable / string / mapping members argument is
    malformed input and fails closed with ValueError; individual
    unusable entries are dropped (the filter parse_mentions already
    applied), so a mixed valid+invalid list still resolves its
    valid members and a target present only as an invalid entry
    raises the usual no-member ValueError."""
    # The container isinstance consults __class__ (B8-R9): a raising
    # __class__ property must fail closed, not leak RuntimeError.
    try:
        malformed = members is None or isinstance(
            members, (str, bytes, bytearray, dict))
    except Exception:
        malformed = True
    if malformed:
        raise ValueError(
            f"members must be an iterable of member dicts, "
            f"got {_safe_type_label(members)}")
    try:
        entries = list(members)
    except Exception:
        raise ValueError(
            f"members must be an iterable of member dicts, "
            f"got {_safe_type_label(members)}") from None
    normalized = [_normalize_member(entry) for entry in entries]
    return [entry for entry in normalized if entry is not None]


def mention_token(member, members=None):
    """The unambiguous spelling for one member: name(channel#prefix),
    each part percent-encoded (B7-R5). The id prefix lengthens past
    6 until unique among same-name + same-channel members, so a
    clarification candidate token always resolves to exactly its
    member (shared-prefix ids included). A malformed member (or a
    non-iterable members argument) fails closed with ValueError
    (B7-R7)."""
    normalized = _normalize_member(member)
    if normalized is None:
        # Safe type label only (B8-R8/B8-R9): repr-ing the caller's
        # object, or reading a caller-controlled metaclass
        # __name__, lets hostile attributes leak a non-ValueError
        # from the error path itself, breaking fail-closed where
        # it matters most.
        raise ValueError(
            f"malformed member, got {_safe_type_label(member)}")
    name = normalized["name"]
    channel = normalized["channel"]
    agent_id = normalized["agent_id"]
    prefix_len = min(6, len(agent_id))
    if members is not None:
        pool = _normalize_members(members)
        # Drop one occurrence of the member itself; further exact
        # duplicates stay peers, as identity exclusion did before.
        for index, entry in enumerate(pool):
            if entry == normalized:
                del pool[index]
                break
        peers = [m["agent_id"] for m in pool
                 if _norm_name(m["name"]) == _norm_name(name)
                 and _norm_name(m["channel"]) == _norm_name(channel)]
        # Case-SENSITIVE prefix uniqueness (B7-R3b): ids differing
        # only by case are different members, and resolution matches
        # prefixes case-sensitively, so their tokens already differ.
        while prefix_len < len(agent_id) and any(
                peer.startswith(agent_id[:prefix_len])
                for peer in peers):
            prefix_len += 1
    return (f"@{_encode_token_part(name)}"
            f"({_encode_token_part(channel)}#"
            f"{_encode_token_part(agent_id[:prefix_len])})")


_TOKEN_RE = re.compile(r"^@?([^\s@()]+)(?:\(([^()#\s]+)#([^\s()]+)\))?$")


def resolve_mention(token, members):
    """Resolve one @token against members [{agent_id, name, channel}].

    One contract for generation and resolution (B7-R3a/R3b): exact
    agent id matches EXACTLY (case-only difference is a different
    member, never folded); name(channel#id-prefix) matches name and
    channel normalized but the id prefix case-sensitively, at any
    length >= 1, so every generated candidate token -- short ids
    and case-only-distinct ids included -- resolves to exactly its
    member. A full-id prefix beats longer ids it prefixes. A bare
    name resolves only when unique, otherwise AmbiguousMention.
    Malformed member shapes fail closed with ValueError (B7-R7):
    members is normalized once here, unusable entries dropped,
    a non-iterable members argument rejected.
    """
    members = _normalize_members(members)
    raw = str(token or "").strip()
    match = _TOKEN_RE.match(raw)
    if not match:
        raise ValueError(f"malformed mention token {token!r}")
    name_part, channel, prefix = match.groups()
    if channel is None:
        # A bare token that is already an exact id (including one
        # containing a literal '%') wins before any decoding.
        for member in members:
            if str(member["agent_id"]) == name_part:
                return member["agent_id"]
    # Parts are percent-encoded at generation (B7-R5); decode each
    # exactly once before comparing. The decoded text is only ever
    # compared as a string, never re-parsed as token grammar.
    name_part = _decode_token_part(name_part)
    if channel is not None:
        channel = _decode_token_part(channel)
        prefix = _decode_token_part(prefix)
    if channel is None:
        for member in members:
            if str(member["agent_id"]) == name_part:
                return member["agent_id"]
        # A case-only variant of an existing id is NOT that member:
        # refuse instead of folding onto the wrong member.
        if any(str(m["agent_id"]).casefold() == name_part.casefold()
               for m in members):
            raise ValueError(
                f"mention {token!r} differs from an agent id only by "
                "case; use the exact id or a disambiguation token")
    wanted = _norm_name(name_part)
    named = [m for m in members
             if _norm_name(m.get("name") or m["agent_id"]) == wanted]
    if channel is not None:
        hits = [m for m in named
                if _norm_name(m.get("channel") or "hub")
                == _norm_name(channel)
                and str(m["agent_id"]).startswith(prefix)]
        exact = [m for m in hits if str(m["agent_id"]) == prefix]
        if exact:
            hits = exact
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
    dispatch target. Members is normalized once here (B7-R7), so a
    non-iterable members argument fails closed with ValueError
    instead of crashing mid-parse."""
    members = _normalize_members(members)
    # Exactify the text once, before any use (B8-R10): isinstance
    # alone lets a __class__-spoofing non-str through to the regex
    # (TypeError), and a str subclass with hostile __bool__/__len__
    # leaks from the truthiness test inside strip_non_mention_spans.
    # str.__str__ snapshots a real subclass bypassing its overrides
    # and raises TypeError on a spoof; either failure is the same
    # fail-closed shape as a non-str text. Only the exact snapshot
    # is ever judged or passed on, so no caller method runs again.
    try:
        if not isinstance(text, str):
            return []
        snapshot = str.__str__(text)
    except Exception:
        return []
    if type(snapshot) is not str:
        return []
    cleaned = mention_service.strip_non_mention_spans(snapshot)
    out = []
    for match in _MENTION_TEXT_RE.finditer(cleaned):
        token = match.group(1).rstrip(".,;:!?，。；：！？")
        if not token or mention_service.is_all_alias(token):
            continue
        agent_id = resolve_mention(token, members)
        if agent_id not in out:
            out.append(agent_id)
    return out
