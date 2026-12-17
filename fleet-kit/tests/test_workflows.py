"""Workflow v0.1 (workflow-spec-v0.1) -- Hub-side acceptance.

Covers spec §6 against the in-process app (TestClient):
- 2-step pilot: the research artifact (link + sha256) reaches step 2, the
  step-2 artifact is downloadable and its sha256 matches;
- 4-step comic: steps run strictly in order, paid steps wait for an
  approval, a step that fails, is retried once and fails again stops the
  run with a visible reason and dispatches nothing further;
- budget over limit: the run parks in needs_approval, no task, no cost;
- idempotency: the same create key never yields a second run, re-driving a
  step never yields a second task;
- review (spec §3): a mechanically accepted step waits for a
  workflow.step.review approval; only the designated reviewer agent (or a
  tenant admin / operator) may decide it, the step's executor and any other
  agent get 403; a denial follows G-11 like a mechanical failure.

Run:  python -m pytest tests/test_workflows.py -q
"""
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
    "key-other": {"agent_id": "other", "tenant_id": "tenant-a"},
    "key-rev": {"agent_id": "rev", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
KEYS = {"worker-a": {"X-API-Key": "key-worker"}, "other": {"X-API-Key": "key-other"},
        "rev": {"X-API-Key": "key-rev"}}

PILOT = "pilot-research-produce"
COMIC = "comic-4step"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "workflows.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("worker-a", "other", "rev"):
        r = c.post(
            "/agents",
            json={"agent_id": agent_id, "name": agent_id, "endpoint": f"http://{agent_id}"},
            headers=ADMIN,
        )
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"wf-{agent_id}")
    return c


def _start(client, workflow_id=PILOT, key="run-key-1", agents=None, headers=ADMIN):
    if agents is None:
        agents = (
            {"researcher": "worker-a", "producer": "other", "reviewer": "rev"}
            if workflow_id == PILOT
            else {"writer": "worker-a", "storyboard": "other",
                  "video": "worker-a", "voice": "other", "reviewer": "rev"}
        )
    return client.post(
        f"/workflows/{workflow_id}/runs",
        json={"goal": "做一部关于猫的短片", "agents": agents,
              "client_idempotency_key": key},
        headers=headers,
    )


def _run(client, run_id):
    r = client.get(f"/workflow-runs/{run_id}", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _group(client, run_id):
    r = client.get("/tasks", params={"group_id": run_id}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _upload(client, task_id, data, headers):
    r = client.post(f"/tasks/{task_id}/artifacts",
                    json={"content_type": "text/plain", "total_size": len(data)},
                    headers=headers)
    assert r.status_code == 201, r.text
    artifact_id = r.json()["artifact_id"]
    r = client.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/chunks",
        json={"index": 0, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
              "lastChunk": True, "content_type": "text/plain",
              "data": base64.b64encode(data).decode()},
        headers=headers)
    assert r.status_code == 200, r.text
    r = client.post(f"/tasks/{task_id}/artifacts/{artifact_id}/complete", headers=headers)
    assert r.status_code == 200, r.text
    return artifact_id


def _deliver(client, task, data, checklist_pass=True, sha256=None, upload=True):
    """Act as the step's agent: working -> artifact -> report -> completed."""
    agent_id = task["agent_id"]
    headers = KEYS[agent_id]
    task_id = task["task_id"]
    r = client.post(f"/tasks/{task_id}/status", json={"status": "working"}, headers=headers)
    assert r.status_code == 200, r.text
    artifacts = []
    if upload:
        artifact_id = _upload(client, task_id, data, headers)
        artifacts.append({"artifact_id": artifact_id,
                          "sha256": sha256 or hashlib.sha256(data).hexdigest()})
    body = client.get(f"/tasks/{task_id}/messages", headers=ADMIN).json()
    items = [line.strip()[2:] for line in body[0]["payload"]["text"].splitlines()
             if line.startswith("   - ")]
    assert items, "task body lists the checklist"
    peer = "other" if agent_id == "worker-a" else "worker-a"
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={"sender_agent_id": agent_id, "recipient_agent_id": peer,
              "event_type": "reply",
              "payload": {"text": "done", "workflow_report": {
                  "artifacts": artifacts,
                  "checklist": [{"item": i, "pass": checklist_pass} for i in items],
              }}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/tasks/{task_id}/status", json={"status": "completed"}, headers=headers)
    assert r.status_code == 200, r.text
    return artifacts


def _current_task(client, run):
    step = run["steps"][run["current_step_index"]]
    assert step["current_task_id"], step
    r = client.get(f"/tasks/{step['current_task_id']}", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _approve(client, approval_id):
    r = client.post(f"/approvals/{approval_id}/approve", json={"reason": "ok"}, headers=ADMIN)
    assert r.status_code == 200, r.text


def _review_approval(client, run_id, order):
    """The pending workflow.step.review approval of step `order`."""
    run = _run(client, run_id)
    step = run["steps"][order - 1]
    assert step["status"] == "awaiting_review", step
    assert run["status"] == "needs_approval" and "等待" in run["status_reason"]
    approval = client.get(f"/approvals/{step['approval_id']}", headers=ADMIN).json()
    assert approval["operation"] == "workflow.step.review"
    assert approval["status"] == "pending"
    return approval


def _review(client, run_id, order, granted=True, reason="ok", headers=None):
    """Decide step `order`'s review as the designated reviewer agent."""
    approval = _review_approval(client, run_id, order)
    verb = "approve" if granted else "deny"
    r = client.post(f"/approvals/{approval['approval_id']}/{verb}", json={"reason": reason},
                    headers=headers or KEYS["rev"])
    assert r.status_code == 200, r.text
    return approval


def _pass_step(client, run_id, data):
    """Deliver the current step and have the reviewer approve it."""
    run = _run(client, run_id)
    order = run["current_step_index"] + 1
    artifacts = _deliver(client, _current_task(client, run), data)
    _review(client, run_id, order)
    return artifacts


def test_builtin_templates_listed(client):
    r = client.get("/workflows", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert [w["id"] for w in r.json()] == [PILOT, COMIC, "code-dev-3step",
        "content-3step", "data-research-3step", "support-followup-3step",
        "comic-full-7step", "lead-parallel-3step", "business-branch-5step",
        "design-3step", "research-produce-review-3step", "standard-video-5step"]
    assert [s["name"] for s in r.json()[1]["steps"]] == ["剧本", "分镜", "视频", "配音"]
    assert client.get("/workflows/nope", headers=ADMIN).status_code == 404


def test_pilot_two_steps_artifact_flows_and_sha_matches(client):
    r = _start(client)
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["stored"] is True and run["status"] == "running"
    assert run["group_id"] == run["run_id"]
    tasks = _group(client, run["run_id"])
    assert len(tasks) == 1 and tasks[0]["agent_id"] == "worker-a"

    research = _deliver(client, tasks[0], b"research findings")
    _review(client, run["run_id"], 1)
    run = _run(client, run["run_id"])
    assert run["steps"][0]["status"] == "passed"
    assert run["current_step_index"] == 1
    step2 = _current_task(client, run)
    assert step2["agent_id"] == "other" and step2["group_id"] == run["run_id"]
    body = client.get(f"/tasks/{step2['task_id']}/messages", headers=ADMIN).json()[0]
    link = f"/tasks/{tasks[0]['task_id']}/artifacts/{research[0]['artifact_id']}"
    assert link in body["payload"]["text"]
    assert research[0]["sha256"] in body["payload"]["text"]

    final = b"final product built on the research"
    produced = _deliver(client, step2, final)
    _review(client, run["run_id"], 2)
    run = _run(client, run["run_id"])
    assert run["status"] == "completed"
    assert all(s["status"] == "passed" for s in run["steps"])
    out = run["steps"][1]["artifacts"][0]
    r = client.get(out["link"], headers=ADMIN)
    assert r.status_code == 200, r.text
    assert base64.b64decode(r.json()["data"]) == final
    assert r.json()["sha256"] == produced[0]["sha256"] == out["sha256"]


def test_comic_four_steps_in_order_retry_once_then_stop(client):
    run = _start(client, COMIC).json()
    run_id = run["run_id"]
    assert len(_group(client, run_id)) == 1  # no step is skipped ahead
    _pass_step(client, run_id, b"script")
    run = _run(client, run_id)
    assert [s["status"] for s in run["steps"]] == ["passed", "dispatched", "pending", "pending"]

    # Step 2, attempt 1: artifact uploaded but a checklist item not passed.
    first = _current_task(client, run)
    _deliver(client, first, b"storyboard v1", checklist_pass=False)
    run = _run(client, run_id)
    step = run["steps"][1]
    assert step["status"] == "dispatched" and step["attempt"] == 2
    assert "已自动重试" in run["status_reason"]
    assert "checklist" in client.get(f"/tasks/{first['task_id']}", headers=ADMIN).json()["failure_reason"]
    second = _current_task(client, run)
    assert second["task_id"] != first["task_id"]
    body = client.get(f"/tasks/{second['task_id']}/messages", headers=ADMIN).json()[0]
    assert "上次未通过的原因" in body["payload"]["text"]

    # Attempt 2: identical bytes again -> rejected as unchanged; run stops.
    _deliver(client, second, b"storyboard v1")
    run = _run(client, run_id)
    assert run["status"] == "failed"
    assert "第 2 步「分镜」" in run["status_reason"] and "已试 2 次" in run["status_reason"]
    assert run["steps"][1]["status"] == "failed"
    assert "未做修改" in run["steps"][1]["failure_reason"]
    assert [s["status"] for s in run["steps"][2:]] == ["pending", "pending"]
    assert len(_group(client, run_id)) == 3  # step 1 + two attempts of step 2
    # Re-driving a failed run dispatches nothing.
    r = client.post(f"/workflow-runs/{run_id}/reconcile", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert len(_group(client, run_id)) == 3


def test_comic_paid_step_waits_for_approval(client):
    run_id = _start(client, COMIC).json()["run_id"]
    _pass_step(client, run_id, b"script")
    _pass_step(client, run_id, b"storyboard")
    run = _run(client, run_id)
    assert run["status"] == "needs_approval"
    step = run["steps"][2]
    assert step["status"] == "needs_approval" and step["current_task_id"] is None
    assert len(_group(client, run_id)) == 2  # the paid step was not dispatched
    approval = client.get(f"/approvals/{step['approval_id']}", headers=ADMIN).json()
    assert approval["operation"] == "workflow.step.dispatch"
    assert approval["status"] == "pending"

    _approve(client, step["approval_id"])
    run = _run(client, run_id)
    assert run["status"] == "running" and run["steps"][2]["status"] == "dispatched"
    assert len(_group(client, run_id)) == 3
    assert client.get(f"/approvals/{step['approval_id']}", headers=ADMIN).json()["used"]


def test_denied_dispatch_approval_stops_run(client):
    run_id = _start(client, COMIC).json()["run_id"]
    _pass_step(client, run_id, b"script")
    _pass_step(client, run_id, b"storyboard")
    approval_id = _run(client, run_id)["steps"][2]["approval_id"]
    r = client.post(f"/approvals/{approval_id}/deny", json={"reason": "太贵"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    run = _run(client, run_id)
    assert run["status"] == "failed" and "审批被拒绝" in run["status_reason"]
    assert len(_group(client, run_id)) == 2


def test_over_budget_parks_run_without_dispatch_or_cost(client):
    r = client.post("/approvals", json={"operation": "budget.limit.set", "target": "tenant-a"},
                    headers=ADMIN)
    approval_id = r.json()["approval_id"]
    _approve(client, approval_id)
    r = client.put("/budgets/tenant-a/limit",
                   json={"limit_cents": 1000, "approval_id": approval_id}, headers=ADMIN)
    assert r.status_code == 200, r.text
    storage.record_metering("tenant-a", 1000, task_id="seed")
    usage_before = client.get("/budgets/tenant-a", headers=ADMIN).json()["usage_cents"]

    run = _start(client).json()
    assert run["status"] == "needs_approval"
    assert run["steps"][0]["status"] == "needs_approval"
    assert "预算" in run["status_reason"]
    assert _group(client, run["run_id"]) == []
    assert client.get("/budgets/tenant-a", headers=ADMIN).json()["usage_cents"] == usage_before
    events = client.get("/budgets/tenant-a/events", headers=ADMIN).json()["events"]
    assert any(e["event_type"] == "pause" for e in events)


def test_idempotent_create_and_redrive(client):
    first = _start(client, key="same-key").json()
    again = _start(client, key="same-key")
    assert again.status_code == 200, again.text
    assert again.json()["run_id"] == first["run_id"] and again.json()["stored"] is False
    assert len(client.get("/workflow-runs", headers=ADMIN).json()) == 1
    for _ in range(3):
        r = client.post(f"/workflow-runs/{first['run_id']}/reconcile", headers=ADMIN)
        assert r.status_code == 200, r.text
    assert len(_group(client, first["run_id"])) == 1
    # Same key for another workflow is a conflict, not a silent reuse.
    assert _start(client, COMIC, key="same-key").status_code == 409


def test_failed_task_retries_once_with_reason_then_stops(client):
    run_id = _start(client).json()["run_id"]
    task = _current_task(client, _run(client, run_id))
    for attempt in (1, 2):
        headers = KEYS[task["agent_id"]]
        assert client.post(f"/tasks/{task['task_id']}/status", json={"status": "working"},
                           headers=headers).status_code == 200
        r = client.post(f"/tasks/{task['task_id']}/status",
                        json={"status": "failed", "reason": f"源站超时 {attempt}"},
                        headers=headers)
        assert r.status_code == 200, r.text
        run = _run(client, run_id)
        if attempt == 1:
            assert run["status"] == "running" and run["steps"][0]["attempt"] == 2
            task = _current_task(client, run)
    assert run["status"] == "failed" and "源站超时 2" in run["status_reason"]
    assert run["steps"][1]["status"] == "pending"
    assert len(_group(client, run_id)) == 2


def test_validation_and_tenant_scope(client):
    assert _start(client, agents={"researcher": "worker-a"}).status_code == 400
    assert _start(client, agents={"researcher": "worker-a", "producer": "other",
                                  "reviewer": "rev", "extra": "worker-a"}).status_code == 400
    assert _start(client, agents={"researcher": "ghost", "producer": "other",
                                  "reviewer": "rev"}).status_code == 400
    # The reviewer role must be bound, and never to a step's own executor.
    assert _start(client, agents={"researcher": "worker-a", "producer": "other"}).status_code == 400
    assert _start(client, agents={"researcher": "worker-a", "producer": "other",
                                  "reviewer": "worker-a"}).status_code == 400
    assert _start(client, "nope").status_code == 404
    # Agent keys cannot start runs (no arbitrary agent-driven pipelines).
    assert _start(client, headers=KEYS["worker-a"]).status_code == 403
    run = _start(client).json()
    assert client.get(f"/workflow-runs/{run['run_id']}", headers=ADMIN_B).status_code == 404
    assert client.get("/workflow-runs", headers=ADMIN_B).json() == []
    assert client.post(f"/workflow-runs/{run['run_id']}/reconcile",
                       headers=ADMIN_B).status_code == 404


# --- review (spec §3) -------------------------------------------------------


def _audit(client, action):
    r = client.get("/audit", params={"limit": 1000}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return [e for e in r.json() if e["action"] == action]


def test_designated_reviewer_approves_and_run_advances(client):
    run_id = _start(client).json()["run_id"]
    _deliver(client, _current_task(client, _run(client, run_id)), b"research findings")
    run = _run(client, run_id)
    step = run["steps"][0]
    # Mechanical acceptance passed, but the run does not move on by itself.
    assert step["status"] == "awaiting_review" and run["current_step_index"] == 0
    assert step["reviewer_role"] == "reviewer" and step["reviewer_agent_id"] == "rev"
    assert step["acceptance"]["mechanical_passed"] is True
    assert step["acceptance"]["review"]["status"] == "pending"
    assert run["status"] == "needs_approval" and "复核" in run["status_reason"]
    assert len(_group(client, run_id)) == 1  # step 2 not dispatched
    approval = _review_approval(client, run_id, 1)
    assert approval["target"] == f"{run_id}:1"
    assert approval["reviewer_agent_id"] == "rev"
    # Re-driving while waiting for review dispatches nothing.
    client.post(f"/workflow-runs/{run_id}/reconcile", headers=ADMIN)
    assert len(_group(client, run_id)) == 1

    _review(client, run_id, 1, reason="结论完整")
    run = _run(client, run_id)
    assert run["status"] == "running" and run["current_step_index"] == 1
    assert run["steps"][0]["status"] == "passed"
    assert run["steps"][0]["acceptance"]["passed"] is True
    assert run["steps"][0]["acceptance"]["review"]["decided_by"] == "rev"
    assert run["steps"][1]["status"] == "dispatched"
    assert client.get(f"/approvals/{approval['approval_id']}",
                      headers=ADMIN).json()["decided_by"] == "rev"
    grants = [e for e in _audit(client, "approval.grant")
              if e["target"] == approval["approval_id"]]
    assert len(grants) == 1
    assert grants[0]["detail"]["principal"] == {"kind": "agent", "agent_id": "rev"}
    assert grants[0]["detail"]["decided_by"] == "rev"
    assert grants[0]["detail"]["reviewer_agent_id"] == "rev"


def test_executor_cannot_review_its_own_step(client):
    run_id = _start(client).json()["run_id"]
    _deliver(client, _current_task(client, _run(client, run_id)), b"research findings")
    approval = _review_approval(client, run_id, 1)
    for verb in ("approve", "deny"):
        r = client.post(f"/approvals/{approval['approval_id']}/{verb}",
                        json={"reason": "self"}, headers=KEYS["worker-a"])
        assert r.status_code == 403, r.text
    assert _review_approval(client, run_id, 1)["status"] == "pending"
    assert len(_group(client, run_id)) == 1


def test_non_designated_agent_cannot_review(client):
    run_id = _start(client).json()["run_id"]
    _deliver(client, _current_task(client, _run(client, run_id)), b"research findings")
    approval = _review_approval(client, run_id, 1)
    # "other" is an Active agent of the tenant (executor of step 2) but not
    # the designated reviewer.
    for verb in ("approve", "deny"):
        r = client.post(f"/approvals/{approval['approval_id']}/{verb}",
                        json={"reason": "not mine"}, headers=KEYS["other"])
        assert r.status_code == 403, r.text
    assert _review_approval(client, run_id, 1)["status"] == "pending"
    # The reviewer's exception is bounded to its own review approvals: it
    # still cannot decide any other approval.
    r = client.post("/approvals", json={"operation": "budget.limit.set", "target": "tenant-a"},
                    headers=ADMIN)
    r = client.post(f"/approvals/{r.json()['approval_id']}/approve", json={"reason": "x"},
                    headers=KEYS["rev"])
    assert r.status_code == 403, r.text
    # An agent-requested approval that merely claims the review operation
    # names no reviewer and is not the step's approval: still 403.
    r = client.post("/approvals", json={"operation": "workflow.step.review",
                                        "target": f"{run_id}:1"}, headers=KEYS["rev"])
    assert r.status_code == 200, r.text
    assert r.json()["reviewer_agent_id"] is None
    r = client.post(f"/approvals/{r.json()['approval_id']}/approve", json={"reason": "x"},
                    headers=KEYS["rev"])
    assert r.status_code == 403, r.text
    assert len(_group(client, run_id)) == 1


def test_tenant_admin_can_still_decide_a_review(client):
    run_id = _start(client).json()["run_id"]
    _deliver(client, _current_task(client, _run(client, run_id)), b"research findings")
    _review(client, run_id, 1, headers=ADMIN)
    run = _run(client, run_id)
    assert run["steps"][0]["status"] == "passed" and run["current_step_index"] == 1


def test_review_denied_retries_once_then_stops(client):
    run_id = _start(client).json()["run_id"]
    first = _current_task(client, _run(client, run_id))
    _deliver(client, first, b"research v1")
    _review(client, run_id, 1, granted=False, reason="结论没覆盖第二个要点")
    run = _run(client, run_id)
    step = run["steps"][0]
    # G-11: same path as a mechanical failure -- one retry with the reason.
    assert run["status"] == "running" and "已自动重试" in run["status_reason"]
    assert step["status"] == "dispatched" and step["attempt"] == 2
    assert step["artifacts"] == []
    assert "复核未通过" in client.get(f"/tasks/{first['task_id']}",
                                    headers=ADMIN).json()["failure_reason"]
    second = _current_task(client, run)
    assert second["task_id"] != first["task_id"]
    body = client.get(f"/tasks/{second['task_id']}/messages", headers=ADMIN).json()[0]
    assert "上次未通过的原因" in body["payload"]["text"]
    assert "结论没覆盖第二个要点" in body["payload"]["text"]

    # Attempt 2 changed the artifact, passes mechanically, is denied again.
    _deliver(client, second, b"research v2")
    _review(client, run_id, 1, granted=False, reason="仍不完整")
    run = _run(client, run_id)
    assert run["status"] == "failed"
    assert "第 1 步「研究」" in run["status_reason"] and "已试 2 次" in run["status_reason"]
    assert "复核未通过" in run["status_reason"]
    assert run["steps"][0]["status"] == "failed"
    assert run["steps"][1]["status"] == "pending"
    assert len(_group(client, run_id)) == 2
    assert len([e for e in _audit(client, "workflow.step.rejected")
                if e["target"] == run_id]) == 2
    # Stopped for good: re-driving dispatches nothing more.
    client.post(f"/workflow-runs/{run_id}/reconcile", headers=ADMIN)
    assert len(_group(client, run_id)) == 2


def test_review_denied_then_unchanged_artifact_fails_without_new_review(client):
    run_id = _start(client).json()["run_id"]
    _deliver(client, _current_task(client, _run(client, run_id)), b"research v1")
    _review(client, run_id, 1, granted=False, reason="请补充数据来源")
    # G-11: attempt 2 must change something; identical bytes are rejected
    # mechanically and never reach the reviewer again.
    _deliver(client, _current_task(client, _run(client, run_id)), b"research v1")
    run = _run(client, run_id)
    assert run["status"] == "failed"
    assert run["steps"][0]["status"] == "failed"
    assert "未做修改" in run["steps"][0]["failure_reason"]
    reviews = [a for a in client.get("/approvals", headers=ADMIN).json()
               if a["operation"] == "workflow.step.review"]
    assert len(reviews) == 1 and reviews[0]["status"] == "denied"


def test_builtin_templates_listed_and_new_one_starts(client):
    templates = client.get("/workflows", headers=ADMIN).json()
    ids = [t["id"] for t in templates]
    assert ids == [
        "pilot-research-produce", "comic-4step", "code-dev-3step",
        "content-3step", "data-research-3step", "support-followup-3step",
        "comic-full-7step", "lead-parallel-3step", "business-branch-5step",
        "design-3step", "research-produce-review-3step", "standard-video-5step",
    ]
    for template in templates:
        steps = template["steps"]
        assert [s["order"] for s in steps] == list(range(1, len(steps) + 1))
        assert steps[0]["input_from"] == "user_input"
        for step in steps[1:]:
            assert step["input_from"] == "previous_artifact"
            assert "{previous_artifacts}" in step["prompt_template"]
        for step in steps:
            assert step["acceptance"]["checklist"]
            assert step["acceptance"]["reviewer"] == "reviewer"
    # A new template starts like the pilot ones: step 1 dispatched.
    run = _start(
        client, workflow_id="code-dev-3step", key="code-run-1",
        agents={"planner": "worker-a", "coder": "other", "tester": "other",
                "reviewer": "rev"},
    ).json()
    assert run["workflow_id"] == "code-dev-3step"
    assert run["status"] == "running"
    assert [s["name"] for s in run["steps"]] == ["需求拆解", "编码", "测试"]
    assert run["steps"][0]["status"] == "dispatched"


def test_user_template_import_delete_and_tenant_isolation(client):
    payload = {"id": "my-flow", "name": "我的流程", "steps": [
        {"name": "做", "role": "maker", "prompt": "做 {user_input}",
         "checklist": ["产物已上传"]},
        {"name": "付费步", "role": "maker", "prompt": "继续",
         "checklist": ["产物已上传"], "paid": True},
    ]}
    r = client.post("/workflows/templates", json=payload, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["created_by"] == "user"
    assert r.json()["steps"][1]["budget_guard"]["paid"] is True
    assert "my-flow" in [t["id"] for t in client.get("/workflows", headers=ADMIN).json()]
    # Tenant isolation: B neither lists nor gets it.
    assert "my-flow" not in [t["id"] for t in client.get("/workflows", headers=ADMIN_B).json()]
    assert client.get("/workflows/my-flow", headers=ADMIN_B).status_code == 404
    # Duplicate id conflicts; bad format refused whole.
    assert client.post("/workflows/templates", json=payload, headers=ADMIN).status_code == 409
    bad = {"name": "坏", "steps": [{"name": "x", "role": "Bad Role!", "prompt": "p", "checklist": []}]}
    assert client.post("/workflows/templates", json=bad, headers=ADMIN).status_code == 400
    # Built-in cannot be deleted; user template can, and a run started
    # before deletion keeps its snapshot definition.
    assert client.delete("/workflows/comic-4step", headers=ADMIN).status_code == 400
    run = _start(client, workflow_id="my-flow", key="my-flow-1",
                 agents={"maker": "worker-a", "reviewer": "rev"}).json()
    assert client.delete("/workflows/my-flow", headers=ADMIN).status_code == 200
    again = _run(client, run["run_id"])
    assert [s["name"] for s in again["steps"]] == ["做", "付费步"]


def test_user_template_bad_nested_shapes_refused_400_not_500(client):
    # #aqgh21 F1: acceptance / budget_guard as a non-object used to 500.
    base = {"name": "x", "role": "maker", "prompt": "做 {user_input}",
            "checklist": ["产物已上传"]}
    for i, bad_step in enumerate([
            {**base, "acceptance": "nope"},
            {**base, "acceptance": ["checklist"]},
            {**base, "budget_guard": 3},
            {**base, "budget_guard": "paid"},
            {**base, "name": 42},
    ]):
        r = client.post("/workflows/templates", headers=ADMIN, json={
            "id": f"bad-shape-{i}", "name": "坏形状", "steps": [bad_step]})
        assert r.status_code == 400, (i, r.status_code, r.text)
    listed = [t["id"] for t in client.get("/workflows", headers=ADMIN).json()]
    assert not [t for t in listed if t.startswith("bad-shape-")]


def test_user_template_nested_reviewer_round_trips(client):
    # #aqgh21 F2: reviewer nested in acceptance (the exported shape) must
    # survive import, including an explicit null meaning no review.
    payload = {"id": "nested-rev", "name": "嵌套复核", "steps": [
        {"name": "做", "role": "maker", "prompt": "做 {user_input}",
         "acceptance": {"checklist": ["产物已上传"], "reviewer": "rev"}},
        {"name": "不复核", "role": "maker", "prompt": "继续",
         "acceptance": {"checklist": ["产物已上传"], "reviewer": None}},
    ]}
    r = client.post("/workflows/templates", json=payload, headers=ADMIN)
    assert r.status_code == 200, r.text
    steps = r.json()["steps"]
    assert steps[0]["acceptance"]["reviewer"] == "rev"
    assert steps[1]["acceptance"]["reviewer"] is None
    # Binding the nested reviewer role starts the run (was 400 unknown role).
    run = _start(client, workflow_id="nested-rev", key="nested-rev-1",
                 agents={"maker": "worker-a", "rev": "other"})
    assert run.status_code == 200, run.text
