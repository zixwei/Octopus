"""P3 GitHub native linkage (docs/github-link.md).

- webhook: no secret -> 503 fail-closed; bad signature -> 401;
  pull_request opened -> timeline entry + ledger row, nobody woken
  (deliveries empty); replay same delivery -> duplicate, no second
  message/ledger; issue_comment lands too; unknown event ignored 202.
- check_run failure -> urgent group message @ responsible agent
  (PR-link agent first, then branch lock holder, then login map).
- PR merged -> linked in-review fleet task accepted through the
  review gate; a not-in-review task is recorded, never forced.
- locks: register, overlapping other-agent lock -> conflict warning,
  disjoint paths/branch -> no conflict, release by holder only,
  expiry drops it from the live list.

Run:  python -m pytest tests/test_github_link.py -q
"""
import hashlib
import hmac
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
G1 = {"X-API-Key": "key-g1"}
G2 = {"X-API-Key": "key-g2"}
SECRET = "test-webhook-secret"
REPO = "zixwei/Octopus"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "github_link.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("AI_FLEET_GITHUB_TENANT", "tenant-a")
    monkeypatch.delenv("AI_FLEET_GITHUB_CHAT_ID", raising=False)
    monkeypatch.delenv("AI_FLEET_GITHUB_AGENT_MAP", raising=False)
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture
def client(monkeypatch):
    from app.main import app

    c = TestClient(app)
    for agent_id in ("g1", "g2"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"gh-{agent_id}")
    r = c.post("/group-chats", json={
        "name": "舰队群", "agent_ids": ["g1", "g2"],
        "client_idempotency_key": "gh-chat-1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    chat_id = r.json()["chat_id"]
    monkeypatch.setenv("AI_FLEET_GITHUB_CHAT_ID", chat_id)
    c.chat_id = chat_id
    return c


def _hook(c, event, payload, delivery="d-1", secret=SECRET, sign=True):
    body = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery,
               "Content-Type": "application/json"}
    if sign:
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        headers["X-Hub-Signature-256"] = f"sha256={sig}"
    return c.post("/webhooks/github", content=body, headers=headers)


def _pr_payload(action="opened", number=42, merged=False, branch="feat/x"):
    return {
        "action": action,
        "repository": {"full_name": REPO},
        "sender": {"login": "zixwei"},
        "pull_request": {
            "number": number, "title": "做 P3", "merged": merged,
            "html_url": f"https://github.com/{REPO}/pull/{number}",
            "head": {"ref": branch}, "user": {"login": "zixwei"},
        },
    }


def _timeline(c):
    r = c.get(f"/group-chats/{c.chat_id}/timeline", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["entries"]


def _ledger(task_id):
    return storage.list_task_ledger("tenant-a", task_id)


# --- webhook auth + basic flow -------------------------------------------------

def test_no_secret_fails_closed(client, monkeypatch):
    monkeypatch.delenv("AI_FLEET_GITHUB_WEBHOOK_SECRET")
    r = _hook(client, "pull_request", _pr_payload())
    assert r.status_code == 503


def test_bad_signature_401(client):
    r = _hook(client, "pull_request", _pr_payload(), secret="wrong")
    assert r.status_code == 401
    r = _hook(client, "pull_request", _pr_payload(), sign=False)
    assert r.status_code == 401
    assert _timeline(client) == []


def test_pr_opened_timeline_and_ledger_no_wake(client):
    r = _hook(client, "pull_request", _pr_payload())
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["handled"] and not body["duplicate"]
    entries = _timeline(client)
    assert len(entries) == 1
    assert "新 PR" in entries[0]["text"] and f"{REPO}#42" in entries[0]["text"]
    assert entries[0]["deliveries"] == []  # notice: nobody dispatched/woken
    rows = _ledger(f"github:{REPO}#42")
    assert len(rows) == 1 and rows[0]["event_type"] == "github_event"


def test_replay_is_duplicate_no_second_effect(client):
    assert _hook(client, "pull_request", _pr_payload()).status_code == 202
    r = _hook(client, "pull_request", _pr_payload())
    assert r.status_code == 200 and r.json()["duplicate"] is True
    assert len(_timeline(client)) == 1
    assert len(_ledger(f"github:{REPO}#42")) == 1


def test_issue_comment_and_unknown_event(client):
    payload = {
        "action": "created", "repository": {"full_name": REPO},
        "sender": {"login": "wuse"},
        "issue": {"number": 42, "title": "做 P3",
                  "pull_request": {"url": "x"},
                  "html_url": f"https://github.com/{REPO}/pull/42"},
        "comment": {"body": "复核 PASS", "html_url": "https://x/c1",
                    "user": {"login": "wuse"}},
    }
    r = _hook(client, "issue_comment", payload, delivery="d-c1")
    assert r.status_code == 202 and r.json()["pr_number"] == 42
    assert "复核 PASS" in _timeline(client)[-1]["text"]
    r = _hook(client, "star", {"action": "created",
                               "repository": {"full_name": REPO}},
              delivery="d-star")
    assert r.status_code == 202 and r.json()["ignored"] is True


# --- CI failure routing -----------------------------------------------------------

def _check_payload(conclusion="failure", branch="feat/x", number=42):
    return {
        "action": "completed", "repository": {"full_name": REPO},
        "sender": {"login": "github-actions[bot]"},
        "check_run": {"name": "pytest", "conclusion": conclusion,
                      "head_branch": branch, "html_url": "https://x/run",
                      "pull_requests": [{"number": number}]},
    }


def test_ci_failure_mentions_linked_agent(client):
    r = client.post("/github/pr-links", json={
        "repo": REPO, "pr_number": 42, "agent_id": "g1",
        "branch": "feat/x"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = _hook(client, "check_run", _check_payload(), delivery="d-ci1")
    assert r.status_code == 202, r.text
    assert r.json()["responsible_agent_id"] == "g1"
    entry = _timeline(client)[-1]
    assert "CI 失败" in entry["text"] and entry["mentions"] == ["g1"]
    assert [d["agent_id"] for d in entry["deliveries"]] == ["g1"]


def test_ci_failure_falls_back_to_lock_holder(client):
    r = client.post("/github/locks", json={
        "repo": REPO, "branch": "feat/y", "paths": ["fleet-kit/app"]},
        headers=G2)
    assert r.status_code == 200, r.text
    r = _hook(client, "check_run",
              _check_payload(branch="feat/y", number=99), delivery="d-ci2")
    assert r.json()["responsible_agent_id"] == "g2"
    assert _timeline(client)[-1]["mentions"] == ["g2"]


def test_ci_success_is_notice_only(client):
    r = _hook(client, "check_run", _check_payload(conclusion="success"),
              delivery="d-ci3")
    assert r.status_code == 202
    entry = _timeline(client)[-1]
    assert entry["deliveries"] == [] and not entry["mentions"]


# --- merged PR closes linked task --------------------------------------------------

def _fleet_task_in_review(c, task_id="T-900"):
    r = c.post("/fleet/tasks", json={
        "task_id": task_id, "title": "P3", "reviewer": "g2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c.post(f"/fleet/tasks/{task_id}/claim", json={}, headers=G1)
    assert r.status_code == 200, r.text
    attempt = r.json()["attempt_id"]
    r = c.post(f"/fleet/attempts/{attempt.replace(chr(35), chr(37)+'23')}/deliver",
               json={"output_ref": "PR #42"}, headers=G1)
    assert r.status_code == 200 and r.json()["in_review"], r.text


def test_merged_pr_closes_in_review_task(client):
    _fleet_task_in_review(client)
    r = client.post("/github/pr-links", json={
        "repo": REPO, "pr_number": 42, "fleet_task_id": "T-900",
        "agent_id": "g1", "branch": "feat/x"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = _hook(client, "pull_request",
              _pr_payload(action="closed", merged=True), delivery="d-merge")
    assert r.status_code == 202, r.text
    assert r.json()["task_closed"] is True
    board = client.get("/fleet/board", headers=ADMIN).json()
    task = [t for t in board["tasks"] if t["task_id"] == "T-900"][0]
    assert task["status"] == "done"
    assert any(row["event_type"] == "github_event"
               for row in _ledger("T-900"))


def test_merged_pr_does_not_force_open_task(client):
    r = client.post("/fleet/tasks", json={
        "task_id": "T-901", "title": "还没做", "reviewer": "g2"},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    client.post("/github/pr-links", json={
        "repo": REPO, "pr_number": 43, "fleet_task_id": "T-901"},
        headers=ADMIN)
    r = _hook(client, "pull_request",
              _pr_payload(action="closed", number=43, merged=True),
              delivery="d-merge2")
    assert r.json()["task_closed"] is False
    assert "not_in_review" in r.json()["task_close_reason"]
    board = client.get("/fleet/board", headers=ADMIN).json()
    task = [t for t in board["tasks"] if t["task_id"] == "T-901"][0]
    assert task["status"] == "open"


# --- locks ---------------------------------------------------------------------------

def test_lock_conflict_warning_and_release(client):
    r = client.post("/github/locks", json={
        "repo": REPO, "branch": "feat/x",
        "paths": ["fleet-kit/app/main.py"]}, headers=G1)
    assert r.status_code == 200 and r.json()["conflicts"] == []
    lock_id = r.json()["lock"]["lock_id"]

    r = client.post("/github/locks", json={
        "repo": REPO, "branch": "feat/x",
        "paths": ["fleet-kit/app"]}, headers=G2)
    assert r.status_code == 200, r.text
    assert [c["agent_id"] for c in r.json()["conflicts"]] == ["g1"]
    assert r.json()["conflict_warning"]

    # Disjoint branch + paths: no conflict.
    r = client.post("/github/locks", json={
        "repo": REPO, "branch": "feat/z", "paths": ["docs"]}, headers=G2)
    assert r.json()["conflicts"] == []

    # Only the holder releases; tenant key can release any.
    r = client.post(f"/github/locks/{lock_id}/release", headers=G2)
    assert r.status_code == 404
    r = client.post(f"/github/locks/{lock_id}/release", headers=G1)
    assert r.status_code == 200 and r.json()["lock"]["active"] is False
    locks = client.get(f"/github/locks?repo={REPO}", headers=ADMIN).json()
    assert all(l["lock_id"] != lock_id for l in locks["locks"])


def test_lock_refresh_and_bad_repo(client):
    body = {"repo": REPO, "branch": "feat/x", "paths": ["a.py"]}
    first = client.post("/github/locks", json=body, headers=G1).json()
    second = client.post("/github/locks", json=body, headers=G1).json()
    assert first["lock"]["lock_id"] == second["lock"]["lock_id"]
    r = client.post("/github/locks", json={"repo": "not-a-repo"},
                    headers=G1)
    assert r.status_code == 400
