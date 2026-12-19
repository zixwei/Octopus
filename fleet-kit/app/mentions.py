"""@all mention expansion shared by group chat and the blackboard.

``@all`` / ``@everyone`` / ``@全体`` / ``@所有人`` (structured mention or in-text token,
ASCII aliases case-insensitive) mean: every member except the sender,
woken urgently. Expansion happens server-side in one place so gate and
budget checks downstream always count the expanded headcount, never the
single ``all`` token. Code spans, URLs and emails never count as mentions
(same discipline as the blackboard mention regex).
"""
import re

ALL_MENTION_ALIASES = frozenset({"all", "everyone", "全体", "所有人"})

_ALL_TEXT_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-])@(all|everyone|全体|所有人)(?![A-Za-z0-9_.\-])",
    re.IGNORECASE,
)
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_URL_RE = re.compile(r"https?://\S+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def is_all_alias(raw) -> bool:
    """True for a structured all-mention: 'all', '@Everyone', '全体', ..."""
    return str(raw or "").strip().lstrip("@").strip().lower() in ALL_MENTION_ALIASES


def strip_non_mention_spans(text) -> str:
    """Text with code spans, URLs and emails blanked: @tokens inside
    them never count as mentions (shared by services and the policy
    gate so the two parsers cannot drift)."""
    cleaned = _FENCED_CODE_RE.sub(" ", text or "")
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    return cleaned


def has_all_mention(text: str, explicit=None) -> bool:
    """True when explicit mentions or the text itself carry an @all token."""
    if any(is_all_alias(raw) for raw in (explicit or [])):
        return True
    return bool(_ALL_TEXT_RE.search(strip_non_mention_spans(text)))


def expand_all(member_ids, sender_id, already=()) -> list[str]:
    """Every member except the sender, deduplicated, order preserved.

    ``already`` (explicitly mentioned members) keeps its head position;
    the rest follow in member order.
    """
    out: list[str] = []
    for agent_id in list(already or []) + list(member_ids or []):
        if agent_id and agent_id != sender_id and agent_id not in out:
            out.append(agent_id)
    return out
