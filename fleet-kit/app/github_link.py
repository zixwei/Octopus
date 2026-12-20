"""P3: GitHub native linkage (docs/github-link.md).

Two pieces, both tenant-scoped and fail-closed:

1. GitHub webhook ingress -- POST /webhooks/github
   - Auth is GitHub's own HMAC: X-Hub-Signature-256 over the raw body,
     keyed by AI_FLEET_GITHUB_WEBHOOK_SECRET (env only, never stored,
     never returned). Unset secret -> 503, bad signature -> 401.
   - Events handled: pull_request, issue_comment, check_run (others are
     recorded as ignored, still 202, so GitHub does not retry-storm).
   - Idempotent on X-GitHub-Delivery: a replay returns duplicate=true
     and repeats no effect (no second group message / ledger row).
   - Effects: a timeline entry in the configured group chat
     (AI_FLEET_GITHUB_CHAT_ID; notice-level events land as a
     timeline-only group message with no deliveries, so they wake
     nobody), one task-ledger row (the linked fleet task's chain when
     a PR link exists, else a github:<repo>#<pr> chain), and:
       * check_run failure -> @ the responsible agent (urgent group
         message; responsible = PR-link agent, else the repo-lock
         holder on that branch, else AI_FLEET_GITHUB_AGENT_MAP[login]);
       * pull_request merged -> close the linked fleet task, but only
         through the normal review gate: the task must be in_review
         and the recorded reviewer/dispatcher (never the holder)
         accepts. Anything else is recorded, not forced -- G-05/G-10
         (executor never marks own work done) outrank automation.
   - Tenant: AI_FLEET_GITHUB_TENANT, default the deployment tenant.

2. Repo/branch locks -- /github/locks
   An agent registers repo + branch + path scope it is editing; the
   registry answers with any overlapping live lock held by another
   agent (same repo, and same branch or overlapping path scope) as a
   conflict warning. Locks expire (default 4 h, max 24 h) and can be
   released by their holder (or the tenant key). Registration never
   blocks: it warns, so two agents can still coordinate in chat.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

from app import config
from app import fleet as fleet_service
from app import group_chats as group_chat_service
from app import observability as audit
from app import storage as db
from app.messaging import build_envelope, loads_stored_json

logger = logging.getLogger(__name__)

SECRET_ENV = "AI_FLEET_GITHUB_WEBHOOK_SECRET"
TENANT_ENV = "AI_FLEET_GITHUB_TENANT"
CHAT_ENV = "AI_FLEET_GITHUB_CHAT_ID"
AGENT_MAP_ENV = "AI_FLEET_GITHUB_AGENT_MAP"

HANDLED_EVENTS = ("pull_request", "issue_comment", "check_run")
FAILURE_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
LOCK_DEFAULT_MINUTES = 240
LOCK_MAX_MINUTES = 24 * 60
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GithubLinkError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


# --- config (read fresh: tests and ops rotate without a restart) -----------

def webhook_secret():
    return os.environ.get(SECRET_ENV, "")


def tenant_id():
    return os.environ.get(TENANT_ENV, "").strip() or config.DEFAULT_TENANT


def chat_id():
    return os.environ.get(CHAT_ENV, "").strip() or None


def agent_map():
    raw = os.environ.get(AGENT_MAP_ENV, "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k).lower(): str(v).strip().lower()
            for k, v in parsed.items() if str(v).strip()}


def verify_signature(secret, body: bytes, header) -> bool:
    """GitHub X-Hub-Signature-256: 'sha256=' + hex HMAC-SHA256(body)."""
    if not secret or not header or not isinstance(header, str):
        return False
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip().lower())


# --- storage (tables also in storage.SCHEMA; ensure for old DBs) -----------

_TABLES = """
CREATE TABLE IF NOT EXISTS github_events (
    delivery_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    repo TEXT NOT NULL DEFAULT '',
    pr_number INTEGER,
    summary_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS github_pr_links (
    tenant_id TEXT NOT NULL,
    repo TEXT NOT NULL,
    pr_number INTEGER NOT NULL,
    fleet_task_id TEXT,
    agent_id TEXT,
    branch TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'open',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, repo, pr_number)
);
CREATE TABLE IF NOT EXISTS repo_locks (
    lock_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    repo TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    paths_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_repo_locks_tenant_repo
    ON repo_locks (tenant_id, repo, released_at);
"""


def ensure_tables(conn=None):
    if conn is not None:
        conn.executescript(_TABLES)
        return
    with db.connect() as c:
        c.executescript(_TABLES)
        c.commit()


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


# --- PR links ----------------------------------------------------------------

def link_pr(tenant, repo, pr_number, fleet_task_id=None, agent_id=None,
            branch=""):
    repo = _clean_repo(repo)
    ensure_tables()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO github_pr_links (tenant_id, repo, pr_number,"
            " fleet_task_id, agent_id, branch, state, updated_at)"
            " VALUES (?,?,?,?,?,?,'open',?)"
            " ON CONFLICT(tenant_id, repo, pr_number) DO UPDATE SET"
            " fleet_task_id=COALESCE(excluded.fleet_task_id, fleet_task_id),"
            " agent_id=COALESCE(excluded.agent_id, agent_id),"
            " branch=CASE WHEN excluded.branch='' THEN branch"
            " ELSE excluded.branch END,"
            " updated_at=excluded.updated_at",
            (tenant, repo, int(pr_number), fleet_task_id, agent_id,
             branch or "", _iso(_now())))
        conn.commit()
    return get_pr_link(tenant, repo, pr_number)


def get_pr_link(tenant, repo, pr_number):
    if not repo or not pr_number:
        return None
    ensure_tables()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM github_pr_links WHERE tenant_id=? AND repo=?"
            " AND pr_number=?", (tenant, repo, int(pr_number))).fetchone()
    return dict(row) if row else None


def _set_pr_state(tenant, repo, pr_number, state):
    ensure_tables()
    with db.connect() as conn:
        conn.execute(
            "UPDATE github_pr_links SET state=?, updated_at=?"
            " WHERE tenant_id=? AND repo=? AND pr_number=?",
            (state, _iso(_now()), tenant, repo, int(pr_number)))
        conn.commit()


def _clean_repo(repo):
    repo = (repo or "").strip()
    if not _REPO_RE.match(repo):
        raise GithubLinkError(400, "repo 格式应为 owner/name")
    return repo


# --- repo/branch locks --------------------------------------------------------

def _paths_overlap(a_paths, b_paths):
    """Empty scope = whole repo, overlaps everything. Otherwise a path
    overlaps when one is a prefix directory of the other."""
    if not a_paths or not b_paths:
        return True
    for a in a_paths:
        for b in b_paths:
            a_n, b_n = a.strip("/"), b.strip("/")
            if a_n == b_n or a_n.startswith(b_n + "/") or b_n.startswith(a_n + "/"):
                return True
    return False


def _lock_view(row, now=None):
    d = dict(row)
    d["paths"] = loads_stored_json(d.pop("paths_json"), [], str)
    now = now or _now()
    d["active"] = (d["released_at"] is None
                   and d["expires_at"] > _iso(now))
    return d


def list_locks(tenant, repo=None, include_inactive=False):
    ensure_tables()
    now = _now()
    with db.connect() as conn:
        if repo:
            rows = conn.execute(
                "SELECT * FROM repo_locks WHERE tenant_id=? AND repo=?"
                " ORDER BY created_at", (tenant, repo)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM repo_locks WHERE tenant_id=?"
                " ORDER BY created_at", (tenant,)).fetchall()
    views = [_lock_view(r, now) for r in rows]
    return views if include_inactive else [v for v in views if v["active"]]


def register_lock(tenant, agent_id, repo, branch="", paths=None, note="",
                  ttl_minutes=None):
    """Register (or refresh own) lock; returns (lock, conflicts).
    Conflicts are other agents' live locks on the same repo whose
    branch matches (or either branch is empty) and whose path scope
    overlaps. Registration always succeeds -- it warns, never blocks."""
    repo = _clean_repo(repo)
    branch = (branch or "").strip()
    paths = [str(p).strip() for p in (paths or []) if str(p).strip()][:50]
    ttl = LOCK_DEFAULT_MINUTES if ttl_minutes is None else int(ttl_minutes)
    ttl = max(1, min(ttl, LOCK_MAX_MINUTES))
    now = _now()
    ensure_tables()
    with db.connect() as conn:
        # Refresh own identical lock instead of stacking rows.
        own = conn.execute(
            "SELECT * FROM repo_locks WHERE tenant_id=? AND agent_id=?"
            " AND repo=? AND branch=? AND released_at IS NULL"
            " AND expires_at>?",
            (tenant, agent_id, repo, branch, _iso(now))).fetchone()
        if own is not None and loads_stored_json(own["paths_json"], [], str) == paths:
            conn.execute(
                "UPDATE repo_locks SET expires_at=?, note=? WHERE lock_id=?",
                (_iso(now + timedelta(minutes=ttl)), note or own["note"],
                 own["lock_id"]))
            lock_id = own["lock_id"]
        else:
            lock_id = "lock-" + uuid.uuid4().hex[:16]
            conn.execute(
                "INSERT INTO repo_locks (lock_id, tenant_id, agent_id, repo,"
                " branch, paths_json, note, created_at, expires_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (lock_id, tenant, agent_id, repo, branch,
                 json.dumps(paths), note or "", _iso(now),
                 _iso(now + timedelta(minutes=ttl))))
        conn.commit()
        row = conn.execute("SELECT * FROM repo_locks WHERE lock_id=?",
                           (lock_id,)).fetchone()
    lock = _lock_view(row, now)
    conflicts = [
        other for other in list_locks(tenant, repo=repo)
        if other["lock_id"] != lock_id
        and other["agent_id"] != agent_id
        and (not branch or not other["branch"] or other["branch"] == branch)
        and _paths_overlap(paths, other["paths"])
    ]
    audit.record(tenant, "github.lock.register", lock_id, {
        "repo": repo, "branch": branch, "paths": paths,
        "conflicts": [c["lock_id"] for c in conflicts],
        "principal": {"kind": "agent", "agent_id": agent_id},
    })
    return lock, conflicts


def release_lock(tenant, lock_id, agent_id=None):
    """Holder (agent_id) or tenant key (agent_id=None) releases.
    Returns the lock view, or None when unknown / not the holder."""
    ensure_tables()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM repo_locks WHERE tenant_id=? AND lock_id=?",
            (tenant, lock_id)).fetchone()
        if row is None:
            return None
        if agent_id is not None and row["agent_id"] != agent_id:
            return None
        if row["released_at"] is None:
            conn.execute(
                "UPDATE repo_locks SET released_at=? WHERE lock_id=?",
                (_iso(_now()), lock_id))
            conn.commit()
            row = conn.execute(
                "SELECT * FROM repo_locks WHERE lock_id=?",
                (lock_id,)).fetchone()
    audit.record(tenant, "github.lock.release", lock_id, {
        "principal": {"kind": "agent" if agent_id else "tenant",
                      "agent_id": agent_id},
    })
    return _lock_view(row)


def lock_holder(tenant, repo, branch):
    """Live lock holder for repo+branch (CI-failure routing), or None."""
    if not repo:
        return None
    for lock in list_locks(tenant, repo=repo):
        if not branch or not lock["branch"] or lock["branch"] == branch:
            return lock["agent_id"]
    return None


# --- webhook event handling ----------------------------------------------------

def summarize(event_type, payload):
    repo = ((payload.get("repository") or {}).get("full_name") or "").strip()
    action = payload.get("action") or ""
    sender = ((payload.get("sender") or {}).get("login") or "")
    s = {"event": event_type, "action": action, "repo": repo,
         "sender": sender, "pr_number": None, "branch": "",
         "title": "", "url": "", "merged": False, "conclusion": "",
         "check_name": "", "comment_excerpt": ""}
    pr = payload.get("pull_request") or {}
    if event_type == "pull_request" and pr:
        s.update(pr_number=pr.get("number"), title=pr.get("title") or "",
                 url=pr.get("html_url") or "",
                 branch=((pr.get("head") or {}).get("ref") or ""),
                 merged=bool(pr.get("merged")),
                 author=((pr.get("user") or {}).get("login") or ""))
    elif event_type == "issue_comment":
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        is_pr = "pull_request" in issue
        s.update(pr_number=issue.get("number") if is_pr else None,
                 issue_number=issue.get("number"),
                 title=issue.get("title") or "",
                 url=comment.get("html_url") or issue.get("html_url") or "",
                 comment_excerpt=(comment.get("body") or "")[:200],
                 author=((comment.get("user") or {}).get("login") or ""))
    elif event_type == "check_run":
        run = payload.get("check_run") or {}
        prs = run.get("pull_requests") or []
        s.update(check_name=run.get("name") or "",
                 conclusion=run.get("conclusion") or "",
                 branch=run.get("head_branch") or "",
                 url=run.get("html_url") or "",
                 pr_number=(prs[0].get("number") if prs else None),
                 author=sender)
    return s


def _text_for(s, responsible=None):
    repo, pr = s["repo"], s["pr_number"]
    ref = f"{repo}#{pr}" if pr else repo
    if s["event"] == "pull_request":
        verb = {"opened": "新 PR", "reopened": "PR 重新打开",
                "closed": "PR 已合入" if s["merged"] else "PR 已关闭",
                "synchronize": "PR 有新提交",
                "ready_for_review": "PR 待复核",
                "review_requested": "PR 请求复核"}.get(s["action"],
                                                        f"PR {s['action']}")
        text = f"[GitHub] {verb}: {ref} {s['title']}".strip()
    elif s["event"] == "issue_comment":
        text = f"[GitHub] {ref} 新评论 ({s.get('author') or s['sender']}): " \
               f"{s['comment_excerpt']}"
    elif s["event"] == "check_run":
        failed = s["conclusion"] in FAILURE_CONCLUSIONS
        text = (f"[GitHub] CI {'失败' if failed else s['conclusion'] or s['action']}: "
                f"{ref} {s['check_name']} (分支 {s['branch']})")
        if failed and responsible:
            text += f" @{responsible} 请处理"
    else:
        text = f"[GitHub] {s['event']} {s['action']} {ref}".strip()
    if s["url"]:
        text += f" {s['url']}"
    return text[: group_chat_service.TEXT_MAX_LENGTH]


def _responsible_agent(tenant, s, link):
    if link and link.get("agent_id"):
        return link["agent_id"]
    holder = lock_holder(tenant, s["repo"], s["branch"])
    if holder:
        return holder
    mapping = agent_map()
    for login in (s.get("author"), s.get("sender")):
        if login and login.lower() in mapping:
            return mapping[login.lower()]
    return None


def _post_timeline(tenant, text, mentions, delivery_id):
    """Group-chat timeline entry. With mentions: a real urgent group
    message to those members. Without: timeline-only row, no
    deliveries, nobody woken. Returns (chat_id, group_message_id) or
    (None, reason)."""
    cid = chat_id()
    if not cid:
        return None, "no_chat_configured"
    try:
        chat = group_chat_service.get_chat(tenant, cid)
    except Exception:  # noqa: BLE001 -- configured chat gone: record, don't 500
        return None, "chat_not_found"
    member_ids = [m["agent_id"] for m in chat.get("members") or []
                  if m.get("status", "member") == "member"]
    mention_ids = [m for m in (mentions or []) if m in member_ids]
    client_key = f"github:{delivery_id}"[:128]
    if mention_ids:
        try:
            message, _stored = group_chat_service.send_message(
                tenant, cid, text, mention_ids, client_key,
                {"tenant_id": tenant, "agent_id": None}, level="urgent")
            return cid, message["group_message_id"]
        except Exception:  # noqa: BLE001 -- fall back to timeline-only
            logger.exception("github urgent group message failed")
    row = {
        "group_message_id": "gm-" + uuid.uuid4().hex,
        "chat_id": cid, "tenant_id": tenant, "sender_agent_id": None,
        "text": text, "mentions": mention_ids or None,
        "client_idempotency_key": client_key, "deliveries": [],
        "created_at": db.now_iso(),
    }
    envelope = build_envelope(
        tenant_id=tenant, sender_agent_id="console",
        recipient_agent_id="console", task_id=cid,
        event_type="group.message",
        payload={"chat_id": cid, "group_message_id": row["group_message_id"],
                 "text": text, "sender_agent_id": None,
                 "mentions": mention_ids or None, "deliveries": [],
                 "source": "github"})
    stored_id, _stored = db.insert_group_message(row, envelope)
    return cid, stored_id


def _close_linked_task(tenant, link, s):
    """PR merged -> accept the linked fleet task through the review
    gate. Returns (closed, reason). Never forces a non-review task
    and never lets the holder accept their own work."""
    if not link or not link.get("fleet_task_id"):
        return False, "no_linked_task"
    task_id = link["fleet_task_id"]
    board = fleet_service.read_board(tenant)
    task = board.tasks.get(task_id)
    if task is None:
        return False, "linked_task_not_found"
    if task.status.value == "done":
        return True, "already_done"
    if task.status.value != "in_review":
        return False, f"task_{task.status.value}_not_in_review"
    reviewer = task.reviewer or task.dispatcher
    if not reviewer or reviewer == task.holder:
        return False, "no_independent_reviewer"
    try:
        fleet_service.review(
            tenant, {"tenant_id": tenant, "agent_id": reviewer},
            task_id, True,
            note=f"GitHub PR {s['repo']}#{s['pr_number']} 已合入, 自动验收")
    except Exception as exc:  # noqa: BLE001 -- recorded, webhook still 202
        return False, f"review_refused: {exc}"
    return True, "accepted_on_merge"


def handle_event(delivery_id, event_type, payload):
    """Apply one verified GitHub delivery. Idempotent on delivery_id."""
    tenant = tenant_id()
    ensure_tables()
    s = summarize(event_type, payload)
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO github_events (delivery_id, tenant_id,"
            " event_type, action, repo, pr_number, summary_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (delivery_id, tenant, event_type, s["action"], s["repo"],
             s["pr_number"], json.dumps(s, ensure_ascii=False),
             _iso(_now())))
        conn.commit()
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT result_json FROM github_events WHERE delivery_id=?",
                (delivery_id,)).fetchone()
            prior = loads_stored_json(row["result_json"], {}) if row else {}
            return {**prior, "duplicate": True}

    result = {"duplicate": False, "event": event_type, "action": s["action"],
              "repo": s["repo"], "pr_number": s["pr_number"],
              "handled": event_type in HANDLED_EVENTS}
    if event_type not in HANDLED_EVENTS:
        result["ignored"] = True
        _save_result(delivery_id, result)
        return result

    link = get_pr_link(tenant, s["repo"], s["pr_number"])
    # A PR event refreshes the link's branch/agent routing hints.
    if event_type == "pull_request" and s["pr_number"]:
        link = link_pr(tenant, s["repo"], s["pr_number"],
                       agent_id=(link or {}).get("agent_id"),
                       branch=s["branch"])
        if s["action"] == "closed":
            _set_pr_state(tenant, s["repo"], s["pr_number"],
                          "merged" if s["merged"] else "closed")
            link = get_pr_link(tenant, s["repo"], s["pr_number"])

    responsible = _responsible_agent(tenant, s, link)
    result["responsible_agent_id"] = responsible
    ci_failed = (event_type == "check_run"
                 and s["action"] == "completed"
                 and s["conclusion"] in FAILURE_CONCLUSIONS)
    mentions = [responsible] if (ci_failed and responsible) else []
    cid, posted = _post_timeline(tenant, _text_for(s, responsible),
                                 mentions, delivery_id)
    result["chat_id"] = cid
    result["group_message_id"] = posted if cid else None
    if not cid:
        result["chat_skipped"] = posted

    ledger_task = (link or {}).get("fleet_task_id") or (
        f"github:{s['repo']}#{s['pr_number']}" if s["pr_number"]
        else f"github:{s['repo']}")
    db.record_ledger(
        tenant_id=tenant, task_id=ledger_task, event_type="github_event",
        actor="github", recipient=responsible or "",
        detail={**s, "delivery_id": delivery_id, "ci_failed": ci_failed},
        idempotency_key=f"github:{delivery_id}")
    result["ledger_task_id"] = ledger_task

    if event_type == "pull_request" and s["action"] == "closed" and s["merged"]:
        closed, reason = _close_linked_task(tenant, link, s)
        result["task_closed"] = closed
        result["task_close_reason"] = reason
        # The merge also ends the branch lock's purpose.
        for lock in list_locks(tenant, repo=s["repo"]):
            if s["branch"] and lock["branch"] == s["branch"]:
                release_lock(tenant, lock["lock_id"],
                             agent_id=lock["agent_id"])

    audit.record(tenant, "github.webhook", delivery_id, {
        "event": event_type, "action": s["action"], "repo": s["repo"],
        "pr_number": s["pr_number"], "responsible": responsible,
        "principal": {"kind": "webhook", "agent_id": None},
    })
    _save_result(delivery_id, result)
    return result


def _save_result(delivery_id, result):
    with db.connect() as conn:
        conn.execute(
            "UPDATE github_events SET result_json=? WHERE delivery_id=?",
            (json.dumps(result, ensure_ascii=False), delivery_id))
        conn.commit()
