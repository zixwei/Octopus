"""Workflow v0.1 (workflow-spec-v0.1): ordered multi-step runs on top of the
existing single-task dispatch.

A workflow is a fixed, ordered list of steps; the verified artifacts of one
step are the input of the next, and a run is done only when every step has
passed. Six built-in templates ship (the two v0.1 pilot templates plus
code development, content creation, data research and support follow-up);
there are no user-defined workflows and no arbitrary step / agent
combinations (spec §4). The only per-run choice is which Active agent of
the tenant fills each role of the template.

The engine reuses, and never bypasses, the existing primitives:

- dispatch: orchestration.create_task with group_id = run_id and a
  client_idempotency_key derived from (run, step, attempt), so re-driving
  a step can never create a second task for the same attempt;
- budget: budgets.is_allowed before every dispatch; a refusal, or a step
  marked paid, creates an approval instead of a task and parks the run in
  needs_approval. Nothing is dispatched (so no paid call is made and
  nothing is metered) until a tenant admin / operator grants it through
  the existing POST /approvals/{id}/approve route;
- artifacts: T14 artifacts; acceptance recomputes the sha256 of every
  declared artifact from the stored chunks.

Acceptance is mechanical, never a judgement call (spec §3). A step passes
only when its task is completed AND its report (the task agent's own last
message, tasks.report_message_id) carries a workflow_report object in which
every declared artifact is COMPLETED on that task with a matching sha256,
at least one artifact verifies, and every checklist item of the step is
reported as passed.

Failures follow G-11 as written in the spec: at most two attempts per step.
The retry carries the previous failure reason in its task body, and a retry
whose artifacts are byte-identical to the failed attempt's is rejected as
unchanged. After that the run stops (failed, or needs_approval for
on_fail=escalate); the reason is written to the run, the step and the task
card (tasks.failure_reason). A task is never silently dropped.

Review (spec §3, "有 reviewer 时走现有 approvals 表由复核 Agent 批"): every step of
the built-in templates names a reviewer role, bound per run to an agent
that is not the step's executor. A step whose mechanical acceptance passes
does not advance on its own: the engine opens a workflow.step.review
approval in the existing approvals table that names the bound reviewer
agent (approvals.reviewer_agent_id), and the run waits in needs_approval
with the step in awaiting_review. Only that agent, the tenant admin or the
operator may decide it (POST /approvals/{id}/approve|deny); the executor
and every other agent get 403. Granted -> the step passes and the next one
is dispatched; denied -> the same G-11 path as a mechanical failure (the
retry carries the reviewer's reason, an unchanged artifact is rejected).

Secrets never pass through here: steps only name Hub agents; agents reach
external services through the Hub's existing connectors and credentials.
"""
import copy
import json
import re
import uuid

from app import approvals as approvals_service
from app import artifacts as artifact_service
from app import budgets as budget_service
from app import observability as audit
from app import orchestration
from app import storage as db

RUN_RUNNING = "running"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"
RUN_PAUSED = "paused"
RUN_NEEDS_APPROVAL = "needs_approval"
RUN_STATUSES = (RUN_RUNNING, RUN_COMPLETED, RUN_FAILED, RUN_PAUSED, RUN_NEEDS_APPROVAL)
RUN_FINAL = {RUN_COMPLETED, RUN_FAILED, RUN_PAUSED}

STEP_PENDING = "pending"
STEP_NEEDS_APPROVAL = "needs_approval"
STEP_DISPATCHED = "dispatched"
# Mechanical acceptance passed; waiting for the designated reviewer.
STEP_AWAITING_REVIEW = "awaiting_review"
STEP_PASSED = "passed"
STEP_FAILED = "failed"

INPUT_FROM = ("previous_artifact", "user_input", "fixed_text")
ON_FAIL = ("stop", "retry", "escalate")

# G-11: the same failure is tried at most twice (first attempt + one retry).
MAX_ATTEMPTS = 2

OP_DISPATCH = "workflow.step.dispatch"
OP_ESCALATE = "workflow.step.escalate"
OP_REVIEW = "workflow.step.review"
WORKFLOW_OPERATIONS = (OP_DISPATCH, OP_ESCALATE, OP_REVIEW)

# Role name of the reviewer every built-in step names (spec §3).
REVIEWER_ROLE = "reviewer"

# Audit principal for writes the engine performs on its own (it has no
# credential of its own; the run's creator is recorded on the run).
ENGINE_PRINCIPAL = {"kind": "workflow", "agent_id": None}

GOAL_MAX_LENGTH = 4000
_PLACEHOLDER = re.compile(r"\{(user_input|previous_artifacts|fixed_text)\}")


class WorkflowNotFound(LookupError):
    """Unknown workflow id or run id (or another tenant's run): HTTP 404."""


class WorkflowConflict(ValueError):
    """An idempotency key already used for a different workflow: HTTP 409."""


def _step(order, name, role, input_from, prompt_template, checklist, paid=False,
          reviewer=REVIEWER_ROLE):
    return {
        "order": order,
        "name": name,
        "role": role,
        "input_from": input_from,
        "prompt_template": prompt_template,
        "acceptance": {
            "artifact_required": True,
            "checklist": list(checklist),
            # Role whose agent reviews the step after mechanical acceptance
            # passed (a workflow.step.review approval); None = no review.
            "reviewer": reviewer,
        },
        "retry_max": 1,
        "budget_guard": {
            # NON_ESSENTIAL so that budgets.is_allowed actually applies:
            # REQUIRED work is always allowed by T10.
            "task_class": budget_service.TASK_CLASS_NON_ESSENTIAL,
            "cost_cents": 0,
            "paid": paid,
        },
        "on_fail": "retry",
    }


TEMPLATES = (
    {
        "id": "pilot-research-produce",
        "name": "2 步试点：研究 -> 产出",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "研究", "researcher", "user_input",
                "目标：{user_input}\n请围绕目标完成研究，整理成一份研究产物。",
                ["研究产物已上传到本任务", "研究结论覆盖目标中的每个要点"],
            ),
            _step(
                2, "产出", "producer", "previous_artifact",
                "目标：{user_input}\n上一步的研究产物：\n{previous_artifacts}\n"
                "请先读取上述产物，再基于它完成最终产出。",
                ["已读取上一步研究产物并以其为依据", "最终产物已上传到本任务"],
            ),
        ],
    },
    {
        "id": "comic-4step",
        "name": "4 步漫剧：剧本 -> 分镜 -> 视频 -> 配音",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "剧本", "writer", "user_input",
                "目标：{user_input}\n请写出漫剧剧本。",
                ["剧本产物已上传到本任务", "剧本覆盖目标中的人物与情节"],
            ),
            _step(
                2, "分镜", "storyboard", "previous_artifact",
                "目标：{user_input}\n上一步的剧本产物：\n{previous_artifacts}\n"
                "请基于剧本产出分镜。",
                ["已读取上一步剧本产物并以其为依据", "分镜产物已上传到本任务"],
            ),
            _step(
                3, "视频", "video", "previous_artifact",
                "目标：{user_input}\n上一步的分镜产物：\n{previous_artifacts}\n"
                "请基于分镜生成视频。",
                ["已读取上一步分镜产物并以其为依据", "视频产物已上传到本任务"],
                paid=True,
            ),
            _step(
                4, "配音", "voice", "previous_artifact",
                "目标：{user_input}\n上一步的视频产物：\n{previous_artifacts}\n"
                "请为视频完成配音。",
                ["已读取上一步视频产物并以其为依据", "配音产物已上传到本任务"],
                paid=True,
            ),
        ],
    },
    {
        "id": "code-dev-3step",
        "name": "3 步代码开发：需求拆解 -> 编码 -> 测试",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "需求拆解", "planner", "user_input",
                "目标：{user_input}\n请把需求拆成可执行的开发任务清单，写明验收标准。",
                ["任务清单产物已上传到本任务", "每个任务都写明验收标准"],
            ),
            _step(
                2, "编码", "coder", "previous_artifact",
                "目标：{user_input}\n上一步的任务清单产物：\n{previous_artifacts}\n"
                "请按清单完成编码，交付代码变更说明。",
                ["已读取上一步任务清单产物并以其为依据", "代码变更说明产物已上传到本任务"],
            ),
            _step(
                3, "测试", "tester", "previous_artifact",
                "目标：{user_input}\n上一步的代码变更产物：\n{previous_artifacts}\n"
                "请运行测试并整理测试报告，失败项写明原因。",
                ["已读取上一步代码变更产物并以其为依据", "测试报告产物已上传到本任务"],
            ),
        ],
    },
    {
        "id": "content-3step",
        "name": "3 步内容创作：选题大纲 -> 成稿 -> 配图",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "选题大纲", "outliner", "user_input",
                "目标：{user_input}\n请定选题并写出内容大纲。",
                ["大纲产物已上传到本任务", "大纲覆盖目标中的主题与受众"],
            ),
            _step(
                2, "成稿", "author", "previous_artifact",
                "目标：{user_input}\n上一步的大纲产物：\n{previous_artifacts}\n"
                "请按大纲写成完整稿件。",
                ["已读取上一步大纲产物并以其为依据", "成稿产物已上传到本任务"],
            ),
            _step(
                3, "配图", "illustrator", "previous_artifact",
                "目标：{user_input}\n上一步的成稿产物：\n{previous_artifacts}\n"
                "请为稿件配图并说明每张图的位置。",
                ["已读取上一步成稿产物并以其为依据", "配图产物已上传到本任务"],
            ),
        ],
    },
    {
        "id": "data-research-3step",
        "name": "3 步数据调研：采集 -> 分析 -> 报告",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "采集", "collector", "user_input",
                "目标：{user_input}\n请采集相关数据并注明来源与时间。",
                ["数据产物已上传到本任务", "每条数据都注明来源与时间"],
            ),
            _step(
                2, "分析", "analyst", "previous_artifact",
                "目标：{user_input}\n上一步的数据产物：\n{previous_artifacts}\n"
                "请分析数据，给出结论和依据。",
                ["已读取上一步数据产物并以其为依据", "分析产物已上传到本任务"],
            ),
            _step(
                3, "报告", "reporter", "previous_artifact",
                "目标：{user_input}\n上一步的分析产物：\n{previous_artifacts}\n"
                "请整理成调研报告，结论、依据、未知分开写。",
                ["已读取上一步分析产物并以其为依据", "报告产物已上传到本任务"],
            ),
        ],
    },
    {
        "id": "support-followup-3step",
        "name": "3 步客服跟进：问题归类 -> 回复草稿 -> 跟进确认",
        "version": 1,
        "created_by": "builtin",
        "steps": [
            _step(
                1, "问题归类", "triage", "user_input",
                "目标：{user_input}\n请把客户问题归类并标出紧急程度。",
                ["归类产物已上传到本任务", "每个问题都标了类别与紧急程度"],
            ),
            _step(
                2, "回复草稿", "drafter", "previous_artifact",
                "目标：{user_input}\n上一步的归类产物：\n{previous_artifacts}\n"
                "请逐条写回复草稿，只写草稿不直接发送。",
                ["已读取上一步归类产物并以其为依据", "回复草稿产物已上传到本任务"],
            ),
            _step(
                3, "跟进确认", "followup", "previous_artifact",
                "目标：{user_input}\n上一步的回复草稿产物：\n{previous_artifacts}\n"
                "请整理跟进清单：谁、跟进什么、何时确认。",
                ["已读取上一步回复草稿产物并以其为依据", "跟进清单产物已上传到本任务"],
            ),
        ],
    },
)

_TEMPLATES_BY_ID = {t["id"]: t for t in TEMPLATES}


def list_workflows():
    return [copy.deepcopy(t) for t in TEMPLATES]


def get_workflow(workflow_id):
    template = _TEMPLATES_BY_ID.get(workflow_id)
    return copy.deepcopy(template) if template else None


def _roles(workflow):
    """Every role a run must bind: executor roles first, then reviewer roles."""
    roles = [s["role"] for s in workflow["steps"]]
    roles += [_reviewer_role(s) for s in workflow["steps"] if _reviewer_role(s)]
    return list(dict.fromkeys(roles))


def _reviewer_role(step_def):
    """The role that reviews this step after mechanical acceptance, or None."""
    return (step_def.get("acceptance") or {}).get("reviewer") or None


def _approval_step_ref(approval):
    """(run_id, step_order) from an engine approval's target
    "<run_id>:<order>", or (None, None)."""
    run_id, _, order_text = (approval.get("target") or "").rpartition(":")
    if not run_id or not order_text.isdigit():
        return None, None
    return run_id, int(order_text)


def _max_attempts(step_def):
    if step_def["on_fail"] == "stop":
        return 1
    return min(1 + int(step_def["retry_max"]), MAX_ATTEMPTS)


def _loads(value, default):
    try:
        loaded = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return loaded if isinstance(loaded, type(default)) else default


# --- public views -----------------------------------------------------------


def _public_step(step, step_def, bindings):
    reviewer_role = _reviewer_role(step_def)
    return {
        "order": step["step_order"],
        "name": step["name"],
        "role": step["role"],
        "agent_id": step["agent_id"],
        "reviewer_role": reviewer_role,
        "reviewer_agent_id": bindings.get(reviewer_role) if reviewer_role else None,
        "status": step["status"],
        "attempt": step["attempt"],
        "max_attempts": _max_attempts(step_def),
        "current_task_id": step["current_task_id"],
        "task_ids": _loads(step["task_ids"], []),
        "approval_id": step["approval_id"],
        "acceptance": _loads(step["acceptance"], {}),
        "artifacts": _loads(step["artifacts"], []),
        "failure_reason": step["failure_reason"],
        "updated_at": step["updated_at"],
    }


def _public_run(run, steps, workflow):
    bindings = _loads(run["bindings"], {})
    return {
        "run_id": run["run_id"],
        "workflow_id": run["workflow_id"],
        "workflow_version": run["workflow_version"],
        "workflow_name": workflow["name"] if workflow else run["workflow_id"],
        "tenant_id": run["tenant_id"],
        "goal": run["goal"],
        "status": run["status"],
        "status_reason": run["status_reason"],
        "current_step_index": run["current_step_index"],
        "step_count": len(steps),
        # Spec §2: the run's tasks share group_id = run id, so
        # GET /tasks?group_id=<run_id> lists them.
        "group_id": run["run_id"],
        "agents": bindings,
        "created_by": run["created_by"],
        "created_at": run["created_at"],
        "updated_at": run["updated_at"],
        "steps": [
            _public_step(s, workflow["steps"][s["step_order"] - 1], bindings)
            for s in steps
        ],
        "budget": budget_service.get_budget_summary(run["tenant_id"]),
    }


def get_run(run_id, tenant_id):
    """The run with its steps, or None when unknown or another tenant's
    (callers map None to 404, never 403)."""
    run = db.get_workflow_run(run_id)
    if run is None or run["tenant_id"] != tenant_id:
        return None
    return _public_run(run, db.list_workflow_steps(run_id), get_workflow(run["workflow_id"]))


def list_runs(tenant_id, limit=100):
    out = []
    for run in db.list_workflow_runs(tenant_id, limit=limit):
        out.append(_public_run(
            run, db.list_workflow_steps(run["run_id"]), get_workflow(run["workflow_id"])
        ))
    return out


# --- create -----------------------------------------------------------------


def create_run(tenant_id, workflow_id, goal, agents, client_idempotency_key, created_by):
    """POST /workflows/{id}/runs. Returns (run, stored).

    A retry with the same key in the same tenant returns the original run
    with stored=False and dispatches nothing (spec §6 idempotency). Every
    role of the template must be bound to an Active agent of this tenant;
    extra roles are refused (no arbitrary combinations in the pilot).
    A reviewer role must be bound to an agent other than the executor of
    every step it reviews: an agent never reviews its own step.
    """
    workflow = get_workflow(workflow_id)
    if workflow is None:
        raise WorkflowNotFound(f"workflow {workflow_id} not found")
    existing = db.get_workflow_run_by_key(tenant_id, client_idempotency_key)
    if existing is not None:
        if existing["workflow_id"] != workflow_id:
            raise WorkflowConflict(
                "client_idempotency_key already used for another workflow run"
            )
        return get_run(existing["run_id"], tenant_id), False
    goal = (goal or "").strip()
    if not goal:
        raise ValueError("goal must not be empty")
    if len(goal) > GOAL_MAX_LENGTH:
        raise ValueError(f"goal longer than {GOAL_MAX_LENGTH} characters")
    if not isinstance(agents, dict):
        raise ValueError("agents must map each role to an agent_id")
    roles = _roles(workflow)
    unknown = sorted(set(agents) - set(roles))
    if unknown:
        raise ValueError(f"unknown roles for {workflow_id}: {', '.join(unknown)}")
    for role in roles:
        agent_id = agents.get(role)
        if not agent_id:
            raise ValueError(f"role {role} has no agent")
        agent = db.get_agent(agent_id, tenant_id=tenant_id)
        if not agent:
            raise ValueError(f"agent {agent_id} not found")
        if agent["status"] != "Active":
            raise ValueError(f"agent {agent_id} is {agent['status']}, not Active")
    for s in workflow["steps"]:
        reviewer_role = _reviewer_role(s)
        if reviewer_role and agents[reviewer_role] == agents[s["role"]]:
            raise ValueError(
                f"role {reviewer_role} reviews role {s['role']} and must be a different agent"
            )
    run_id = str(uuid.uuid4())
    now = db.now_iso()
    run_row = {
        "run_id": run_id,
        "tenant_id": tenant_id,
        "workflow_id": workflow_id,
        "workflow_version": workflow["version"],
        "goal": goal,
        "bindings": json.dumps({r: agents[r] for r in roles}),
        "status": RUN_RUNNING,
        "current_step_index": 0,
        "created_by": created_by or "",
        "client_idempotency_key": client_idempotency_key,
        "created_at": now,
        "updated_at": now,
    }
    step_rows = [
        {
            "run_id": run_id,
            "step_order": s["order"],
            "name": s["name"],
            "role": s["role"],
            "agent_id": agents[s["role"]],
            "status": STEP_PENDING,
            "updated_at": now,
        }
        for s in workflow["steps"]
    ]
    stored_run_id, stored = db.insert_workflow_run(run_row, step_rows)
    if not stored:
        # Lost a race with a concurrent retry of the same create.
        return get_run(stored_run_id, tenant_id), False
    advance(run_id)
    return get_run(run_id, tenant_id), True


# --- driving a run ----------------------------------------------------------


def on_task_changed(task):
    """Called after a task status change. Only a terminal task that belongs
    to a run (group_id = run id, same tenant) drives that run."""
    if not task or task.get("status") not in orchestration.TERMINAL_STATUSES:
        return
    run_id = task.get("group_id")
    if not run_id:
        return
    run = db.get_workflow_run(run_id)
    if run is None or run["tenant_id"] != task["tenant_id"]:
        return
    advance(run_id)


def on_approval_decided(approval):
    """Called after an approval decision. Only approvals the engine itself
    requested for the step's current attempt are acted on."""
    if not approval or approval.get("operation") not in WORKFLOW_OPERATIONS:
        return
    run_id, order = _approval_step_ref(approval)
    if run_id is None:
        return
    run = db.get_workflow_run(run_id)
    if run is None or run["tenant_id"] != approval["tenant_id"]:
        return
    step = db.get_workflow_step(run_id, order)
    if step is None or step["approval_id"] != approval["approval_id"]:
        return
    if approval["operation"] == OP_REVIEW:
        # The decision is applied by advance() (_settle_review), so a
        # reconcile after a lost hook applies it the same way.
        advance(run_id)
        return
    note = f"：{approval['reason']}" if approval.get("reason") else ""
    if approval["operation"] == OP_DISPATCH:
        if approval["status"] == "denied":
            reason = f"派发审批被拒绝{note}"
            if db.update_workflow_step(
                run_id, step["step_order"],
                expect={"status": STEP_NEEDS_APPROVAL, "approval_id": approval["approval_id"]},
                changes={"status": STEP_FAILED, "failure_reason": reason},
            ):
                _stop_run(run, step, RUN_FAILED, reason)
            return
        if approval["status"] == "granted":
            advance(run_id)
        return
    # OP_ESCALATE: the step already failed for good (G-11); a human now
    # either takes over (paused) or confirms the failure (failed). The Hub
    # never retries a third time.
    if run["status"] != RUN_NEEDS_APPROVAL:
        return
    if approval["status"] == "granted":
        _set_run(run, RUN_PAUSED, f"第 {step['step_order']} 步「{step['name']}」已转人工处理{note}")
    elif approval["status"] == "denied":
        _set_run(run, RUN_FAILED, f"第 {step['step_order']} 步「{step['name']}」失败：{step['failure_reason']}")


def advance(run_id):
    """Drive a run as far as it can go right now. Idempotent and safe to
    call at any time: every state change is a compare-and-set, and every
    dispatch carries a per-attempt idempotency key."""
    # Each pass either changes state or returns; a 4-step run needs at
    # most a handful of passes. The bound only guards against a bug.
    for _ in range(32):
        run = db.get_workflow_run(run_id)
        if run is None or run["status"] in RUN_FINAL:
            return
        workflow = get_workflow(run["workflow_id"])
        steps = db.list_workflow_steps(run_id)
        index = run["current_step_index"]
        if workflow is None or index >= len(steps):
            return
        step = steps[index]
        step_def = workflow["steps"][index]
        if step["status"] in (STEP_PENDING, STEP_NEEDS_APPROVAL):
            _try_dispatch(run, workflow, steps, step, step_def)
            return
        if step["status"] == STEP_AWAITING_REVIEW:
            if not _settle_review(run, workflow, step, step_def):
                return
            continue
        if step["status"] != STEP_DISPATCHED:
            return
        task = db.get_task(step["current_task_id"]) if step["current_task_id"] else None
        if task is None or task["status"] not in orchestration.TERMINAL_STATUSES:
            return
        if not _settle(run, workflow, step, step_def, task):
            return


def _set_run(run, status, reason, expect_index=None, index=None):
    expect = {"status": run["status"]}
    changes = {"status": status, "status_reason": reason}
    if expect_index is not None:
        expect["current_step_index"] = expect_index
        changes["current_step_index"] = index
    moved = db.update_workflow_run(run["run_id"], expect=expect, changes=changes)
    if moved and status != run["status"]:
        audit.record(run["tenant_id"], "workflow.run.status", run["run_id"], {
            "run_id": run["run_id"],
            "from": run["status"],
            "to": status,
            "reason": reason,
            "principal": ENGINE_PRINCIPAL,
        })
    return moved


def _stop_run(run, step, status, reason):
    _set_run(run, status, f"第 {step['step_order']} 步「{step['name']}」{reason}")


def _guard_reason(run, step_def):
    """Why this step may not be dispatched without an approval, or None."""
    guard = step_def["budget_guard"]
    if guard.get("paid"):
        return "付费步骤，派发前需要审批", False
    if not budget_service.is_allowed(
        run["tenant_id"], guard["task_class"], cost_cents=guard.get("cost_cents", 0)
    ):
        return "预算已达或将超过限额，派发前需要审批", True
    return None, False


def _try_dispatch(run, workflow, steps, step, step_def):
    order = step["step_order"]
    attempt = step["attempt"] + 1
    reason, over_budget = _guard_reason(run, step_def)
    if reason is not None:
        approval = None
        if step["approval_id"]:
            approval = db.get_approval(step["approval_id"], tenant_id=run["tenant_id"])
        usable = (
            approval is not None
            and approval["operation"] == OP_DISPATCH
            and approval["status"] == "granted"
            and not approval["used"]
        )
        if usable:
            # Single use: the grant authorizes exactly this dispatch. A
            # concurrent caller that loses the consume does nothing.
            if not approvals_service.consume_approval(approval["approval_id"]):
                return
        elif approval is not None and approval["status"] == "pending":
            return
        elif approval is not None and approval["status"] == "denied" and not approval["used"]:
            if db.update_workflow_step(
                run["run_id"], order,
                expect={"status": step["status"], "approval_id": approval["approval_id"]},
                changes={"status": STEP_FAILED, "failure_reason": "派发审批被拒绝"},
            ):
                _stop_run(run, step, RUN_FAILED, "派发审批被拒绝")
            return
        else:
            _request_dispatch_approval(run, step, attempt, reason, over_budget)
            return
    body = _render_body(run, workflow, steps, step, step_def, attempt)
    key = f"wf:{run['run_id']}:{order}:{attempt}"
    try:
        task = orchestration.create_task(
            run["tenant_id"], step["agent_id"],
            f"[工作流] {workflow['name']} · 第 {order}/{len(steps)} 步 {step['name']}",
            created_by_agent_id=None,
            task_class=step_def["budget_guard"]["task_class"],
            group_id=run["run_id"],
            body=body,
            client_idempotency_key=key,
        )
    except ValueError as exc:
        reason = f"派发失败：{exc}"
        if db.update_workflow_step(
            run["run_id"], order,
            expect={"status": step["status"], "attempt": step["attempt"]},
            changes={"status": STEP_FAILED, "failure_reason": reason},
        ):
            _stop_run(run, step, RUN_FAILED, reason)
        return
    task_ids = _loads(step["task_ids"], [])
    if task["task_id"] not in task_ids:
        task_ids.append(task["task_id"])
    if not db.update_workflow_step(
        run["run_id"], order,
        expect={"status": step["status"], "attempt": step["attempt"]},
        changes={
            "status": STEP_DISPATCHED,
            "attempt": attempt,
            "current_task_id": task["task_id"],
            "task_ids": json.dumps(task_ids),
        },
    ):
        # A concurrent driver dispatched this attempt first; the key above
        # made both calls resolve to the same task.
        return
    stored = task.get("stored", True)
    audit.record(run["tenant_id"], "task.create" if stored else "task.create.duplicate",
                 task["task_id"], {
                     "task_id": task["task_id"],
                     "agent_id": step["agent_id"],
                     "created_by_agent_id": None,
                     "trace_id": task["trace_id"],
                     "principal": ENGINE_PRINCIPAL,
                     "stored": stored,
                     "workflow_run_id": run["run_id"],
                     "step_order": order,
                     "attempt": attempt,
                 })
    if run["status"] != RUN_RUNNING:
        _set_run(run, RUN_RUNNING, None)
    elif attempt == 1:
        db.update_workflow_run(
            run["run_id"], expect={"status": RUN_RUNNING}, changes={"status_reason": None}
        )


def _request_dispatch_approval(run, step, attempt, reason, over_budget):
    order = step["step_order"]
    tenant_id = run["tenant_id"]
    approval = approvals_service.request_approval(
        tenant_id, OP_DISPATCH, f"{run['run_id']}:{order}",
        run["created_by"] or tenant_id,
        reason=f"工作流 {run['run_id']} 第 {order} 步「{step['name']}」第 {attempt} 次派发：{reason}",
    )
    if not db.update_workflow_step(
        run["run_id"], order,
        expect={"status": step["status"], "attempt": step["attempt"],
                "approval_id": step["approval_id"]},
        changes={"status": STEP_NEEDS_APPROVAL, "approval_id": approval["approval_id"]},
    ):
        return
    if over_budget:
        summary = budget_service.get_budget_summary(tenant_id)
        budget_service.record_pause(
            tenant_id, None, budget_service.new_trace_id(),
            summary["usage_cents"], summary["limit_cents"],
            reason="workflow_step_needs_approval",
        )
    audit.record(tenant_id, "approval.request", approval["approval_id"], {
        "tenant_id": tenant_id,
        "operation": OP_DISPATCH,
        "target": approval["target"],
        "workflow_run_id": run["run_id"],
        "step_order": order,
        "principal": ENGINE_PRINCIPAL,
    })
    _set_run(run, RUN_NEEDS_APPROVAL, f"第 {order} 步「{step['name']}」等待审批：{reason}")


def _render_body(run, workflow, steps, step, step_def, attempt):
    order = step["step_order"]
    previous = []
    if step_def["input_from"] == "previous_artifact" and order > 1:
        previous = _loads(steps[order - 2]["artifacts"], [])
    previous_text = "\n".join(
        f"- {a['link']} (sha256={a['sha256']}, {a['content_type']}, {a['total_size']} 字节)"
        for a in previous
    ) or "- （无）"
    values = {
        "user_input": run["goal"],
        "previous_artifacts": previous_text,
        "fixed_text": step_def.get("fixed_text", ""),
    }
    # One pass, so text inside the goal is never re-expanded.
    text = _PLACEHOLDER.sub(lambda m: values[m.group(1)], step_def["prompt_template"])
    lines = [
        f"[工作流「{workflow['name']}」· run {run['run_id']} · 第 {order}/{len(steps)} 步"
        f"「{step['name']}」· 第 {attempt}/{_max_attempts(step_def)} 次]",
        "",
        text,
    ]
    if attempt > 1 and step["failure_reason"]:
        lines += [
            "",
            f"上次未通过的原因：{step['failure_reason']}",
            "本次必须针对上述原因做出修改后再交付；与上次完全相同的产物不会通过验收。",
        ]
    lines += [
        "",
        "---",
        "交付要求（Hub 按以下规则自动验收，不通过不会进入下一步）：",
        "1. 产物按 T14 分块上传到本任务，并完成到 COMPLETED。",
        "2. 结束前发送的最后一条消息，payload 里带 workflow_report：",
        '   {"artifacts": [{"artifact_id": "...", "sha256": "..."}],',
        '    "checklist": [{"item": "<下列条目原文>", "pass": true, "note": "..."}]}',
        "3. checklist 逐条给出结果：",
    ]
    lines += [f"   - {item}" for item in step_def["acceptance"]["checklist"]]
    return "\n".join(lines)


def _evaluate(step, step_def, task):
    """Mechanical acceptance of a completed step task (spec §3)."""
    acceptance = step_def["acceptance"]
    problems = []
    payload = None
    if task.get("report_message_id"):
        message = db.get_message_by_id(task["report_message_id"])
        if (
            message
            and message.get("task_id") == task["task_id"]
            and message.get("sender_agent_id") == task["agent_id"]
        ):
            payload = message.get("payload")
    report = payload.get("workflow_report") if isinstance(payload, dict) else None
    if not isinstance(report, dict):
        problems.append("执行 Agent 的报告里没有 workflow_report")
        report = {}
    completed = {
        a["artifact_id"]: a for a in artifact_service.list_artifacts(task)
        if a["status"] == "COMPLETED"
    }
    actual = {}
    for artifact_id in completed:
        try:
            actual[artifact_id] = artifact_service.read_artifact(task, artifact_id)["sha256"]
        except ValueError as exc:
            problems.append(f"产物 {artifact_id} 读取失败：{exc}")
    declared = report.get("artifacts")
    verified = []
    for entry in declared if isinstance(declared, list) else []:
        artifact_id = entry.get("artifact_id") if isinstance(entry, dict) else None
        sha256 = entry.get("sha256") if isinstance(entry, dict) else None
        if artifact_id not in completed:
            problems.append(f"报告声明的产物 {artifact_id} 不在本任务或未 COMPLETED")
        elif artifact_id not in actual:
            continue  # read failure already reported above
        elif not isinstance(sha256, str) or sha256.lower() != actual[artifact_id]:
            problems.append(f"产物 {artifact_id} 的 sha256 与 Hub 重算值不一致")
        elif all(v["artifact_id"] != artifact_id for v in verified):
            meta = completed[artifact_id]
            verified.append({
                "task_id": task["task_id"],
                "artifact_id": artifact_id,
                "sha256": actual[artifact_id],
                "content_type": meta["content_type"],
                "total_size": meta["total_size"],
                "link": f"/tasks/{task['task_id']}/artifacts/{artifact_id}",
            })
    if acceptance.get("artifact_required") and not verified:
        problems.append("没有通过 sha256 核对的产物")
    reported = {}
    entries = report.get("checklist")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("item"), str):
            reported[entry["item"]] = entry
    checklist = []
    for item in acceptance["checklist"]:
        entry = reported.get(item)
        passed = isinstance(entry, dict) and entry.get("pass") is True
        note = str(entry.get("note", ""))[:500] if isinstance(entry, dict) else "报告未给出该条结果"
        checklist.append({"item": item, "pass": passed, "note": note})
        if not passed:
            problems.append(f"checklist 未通过：{item}")
    previous = _loads(step["acceptance"], {}).get("artifact_shas") or []
    if (
        step["attempt"] > 1 and previous and verified
        and sorted(v["sha256"] for v in verified) == sorted(previous)
    ):
        problems.append("本次交付的产物与上次完全相同，未做修改（G-11）")
    return {
        "attempt": step["attempt"],
        "task_id": task["task_id"],
        "passed": not problems,
        "problems": problems,
        "checklist": checklist,
        "artifact_shas": sorted(actual.values()),
    }, verified


def _settle(run, workflow, step, step_def, task):
    """A step's current task reached a terminal state. Returns True when
    the run changed and should be driven again."""
    order = step["step_order"]
    expect = {"status": STEP_DISPATCHED, "current_task_id": task["task_id"]}
    if task["status"] == "completed":
        result, verified = _evaluate(step, step_def, task)
        if result["passed"] and _reviewer_role(step_def):
            # Mechanical acceptance is necessary, not sufficient: the
            # designated reviewer agent decides before the run moves on.
            return _request_review(run, step, step_def, task, result, verified)
        if result["passed"]:
            if not db.update_workflow_step(
                run["run_id"], order, expect=expect,
                changes={"status": STEP_PASSED, "acceptance": json.dumps(result),
                         "artifacts": json.dumps(verified), "failure_reason": None},
            ):
                return False
            audit.record(run["tenant_id"], "workflow.step.accepted", run["run_id"], {
                "run_id": run["run_id"], "step_order": order, "task_id": task["task_id"],
                "artifacts": [v["artifact_id"] for v in verified],
                "principal": ENGINE_PRINCIPAL,
            })
            return _advance_past(run, workflow, order)
        reason = "验收未通过：" + "；".join(result["problems"])
        # The task itself stays completed; the reason goes on its card.
        db.set_task_failure_reason(task["task_id"], reason)
        retryable = True
    elif task["status"] == "failed":
        reason = task.get("failure_reason") or "任务失败（执行 Agent 未给出原因）"
        if not task.get("failure_reason"):
            db.set_task_failure_reason(task["task_id"], reason)
        result = {"attempt": step["attempt"], "task_id": task["task_id"], "passed": False,
                  "problems": [reason], "checklist": [], "artifact_shas": []}
        retryable = True
    else:
        reason = "任务被取消"
        result = {"attempt": step["attempt"], "task_id": task["task_id"], "passed": False,
                  "problems": [reason], "checklist": [], "artifact_shas": []}
        retryable = False
    return _reject(run, step, step_def, expect, task["task_id"], reason, result, retryable)


def _advance_past(run, workflow, order):
    """Step `order` passed: complete the run or move to the next step."""
    if order == len(workflow["steps"]):
        _set_run(run, RUN_COMPLETED, None)
        return False
    return _set_run(run, RUN_RUNNING, None,
                    expect_index=run["current_step_index"], index=order)


def _reject(run, step, step_def, expect, task_id, reason, result, retryable,
            extra_changes=None):
    """G-11 for a step attempt that did not pass (mechanical failure, failed
    or cancelled task, or reviewer denial). Returns True when the run
    changed and should be driven again."""
    order = step["step_order"]
    extra = dict(extra_changes or {})
    audit.record(run["tenant_id"], "workflow.step.rejected", run["run_id"], {
        "run_id": run["run_id"], "step_order": order, "task_id": task_id,
        "attempt": step["attempt"], "reason": reason, "principal": ENGINE_PRINCIPAL,
    })
    if retryable and step["attempt"] < _max_attempts(step_def):
        # G-11 retry: back to pending with the reason; the next dispatch
        # carries it in the body, under a new idempotency key (attempt 2).
        if not db.update_workflow_step(
            run["run_id"], order, expect=expect,
            changes={"status": STEP_PENDING, "failure_reason": reason,
                     "acceptance": json.dumps(result), "approval_id": None, **extra},
        ):
            return False
        retry_reason = f"第 {order} 步「{step['name']}」第 {step['attempt']} 次未通过，已自动重试：{reason}"
        if run["status"] != RUN_RUNNING:
            # Parked for review: back to running, keeping the reason visible.
            _set_run(run, RUN_RUNNING, retry_reason)
        else:
            db.update_workflow_run(
                run["run_id"], expect={"status": run["status"]},
                changes={"status_reason": retry_reason},
            )
        return True
    if not db.update_workflow_step(
        run["run_id"], order, expect=expect,
        changes={"status": STEP_FAILED, "failure_reason": reason,
                 "acceptance": json.dumps(result), **extra},
    ):
        return False
    stopped = f"失败（已试 {step['attempt']} 次）：{reason}"
    if retryable and step_def["on_fail"] == "escalate":
        approval = approvals_service.request_approval(
            run["tenant_id"], OP_ESCALATE, f"{run['run_id']}:{order}",
            run["created_by"] or run["tenant_id"],
            reason=f"工作流 {run['run_id']} 第 {order} 步「{step['name']}」{stopped}",
        )
        db.update_workflow_step(
            run["run_id"], order, expect={"status": STEP_FAILED},
            changes={"approval_id": approval["approval_id"]},
        )
        _stop_run(run, step, RUN_NEEDS_APPROVAL, stopped + "，等待人工处理")
        return False
    _stop_run(run, step, RUN_FAILED, stopped)
    return False


# --- review (spec §3: reviewer approves via the approvals table) ----------


def _request_review(run, step, step_def, task, result, verified):
    """Mechanical acceptance passed on a step with a reviewer: open a
    workflow.step.review approval that names the bound reviewer agent, and
    park the run until it is decided. The run never moves past the step
    here (returns False)."""
    order = step["step_order"]
    tenant_id = run["tenant_id"]
    reviewer_role = _reviewer_role(step_def)
    # A run created before reviewers existed has no binding for the role:
    # fail closed, the approval then names no agent and only a human
    # authority (tenant admin / operator) can decide it.
    reviewer_agent_id = _loads(run["bindings"], {}).get(reviewer_role) or None
    who = f"复核 Agent {reviewer_agent_id}" if reviewer_agent_id else "未绑定复核 Agent，仅限人工"
    links = "；".join(f"{v['link']} (sha256={v['sha256']})" for v in verified)
    approval = approvals_service.request_approval(
        tenant_id, OP_REVIEW, f"{run['run_id']}:{order}",
        run["created_by"] or tenant_id,
        reason=(f"工作流 {run['run_id']} 第 {order} 步「{step['name']}」第 {step['attempt']} 次"
                f"交付已通过机械验收，等待复核（{who}）：{links}"),
        reviewer_agent_id=reviewer_agent_id,
    )
    pending = dict(result, passed=None, mechanical_passed=True, review={
        "status": "pending",
        "approval_id": approval["approval_id"],
        "reviewer_role": reviewer_role,
        "reviewer_agent_id": reviewer_agent_id,
    })
    if not db.update_workflow_step(
        run["run_id"], order,
        expect={"status": STEP_DISPATCHED, "current_task_id": task["task_id"]},
        changes={"status": STEP_AWAITING_REVIEW, "approval_id": approval["approval_id"],
                 "acceptance": json.dumps(pending), "artifacts": json.dumps(verified),
                 "failure_reason": None},
    ):
        # A concurrent driver settled this attempt first; this approval is
        # never the step's approval_id, so nobody can act on it.
        return False
    audit.record(tenant_id, "approval.request", approval["approval_id"], {
        "tenant_id": tenant_id,
        "operation": OP_REVIEW,
        "target": approval["target"],
        "workflow_run_id": run["run_id"],
        "step_order": order,
        "task_id": task["task_id"],
        "reviewer_agent_id": reviewer_agent_id,
        "principal": ENGINE_PRINCIPAL,
    })
    _set_run(run, RUN_NEEDS_APPROVAL,
             f"第 {order} 步「{step['name']}」机械验收通过，等待复核（{who}）")
    return False


def _settle_review(run, workflow, step, step_def):
    """Apply the decision on the step's review approval, if any yet.
    Returns True when the run changed and should be driven again."""
    approval = None
    if step["approval_id"]:
        approval = db.get_approval(step["approval_id"], tenant_id=run["tenant_id"])
    if (
        approval is None
        or approval["operation"] != OP_REVIEW
        or approval["status"] not in ("granted", "denied")
    ):
        return False
    order = step["step_order"]
    expect = {"status": STEP_AWAITING_REVIEW, "approval_id": approval["approval_id"]}
    note = (approval.get("reason") or "")[:500]
    result = _loads(step["acceptance"], {})
    result["review"] = dict(result.get("review") or {}, status=approval["status"],
                            decided_by=approval["decided_by"], note=note)
    if approval["status"] == "granted":
        result["passed"] = True
        if not db.update_workflow_step(
            run["run_id"], order, expect=expect,
            changes={"status": STEP_PASSED, "acceptance": json.dumps(result),
                     "failure_reason": None},
        ):
            return False
        audit.record(run["tenant_id"], "workflow.step.accepted", run["run_id"], {
            "run_id": run["run_id"], "step_order": order,
            "task_id": step["current_task_id"],
            "artifacts": [a["artifact_id"] for a in _loads(step["artifacts"], [])],
            "review_approval_id": approval["approval_id"],
            "reviewed_by": approval["decided_by"],
            "principal": ENGINE_PRINCIPAL,
        })
        return _advance_past(run, workflow, order)
    reason = f"复核未通过（{approval['decided_by'] or '复核方'}）：{note or '未给出原因'}"
    result["passed"] = False
    result["problems"] = list(result.get("problems") or []) + [reason]
    if step["current_task_id"]:
        # The task itself stays completed; the reason goes on its card.
        db.set_task_failure_reason(step["current_task_id"], reason)
    # Same G-11 path as a mechanical failure. result keeps artifact_shas,
    # so a retry that re-delivers the rejected bytes fails as unchanged.
    # The rejected artifacts no longer count as the step's output.
    return _reject(run, step, step_def, expect, step["current_task_id"], reason,
                   result, True, extra_changes={"artifacts": "[]"})


def is_designated_reviewer(approval, auth):
    """The one bounded exception to "only a human authority decides an
    approval" (spec §3): True only when `auth` is an agent key of the
    approval's tenant, the approval is the pending workflow.step.review of a
    step that is awaiting review right now, the approval names exactly this
    agent as reviewer, the agent is the one bound to the step's reviewer
    role, and it is not the step's executor. Anything else is False, and
    the route answers 403 as before."""
    if not approval or approval.get("operation") != OP_REVIEW:
        return False
    if approval.get("status") != "pending":
        return False
    agent_id = auth.get("agent_id")
    if auth.get("auth_kind") != "agent" or not agent_id:
        return False
    if auth.get("tenant_id") != approval.get("tenant_id"):
        return False
    if approval.get("reviewer_agent_id") != agent_id:
        return False
    run_id, order = _approval_step_ref(approval)
    if run_id is None:
        return False
    run = db.get_workflow_run(run_id)
    if run is None or run["tenant_id"] != approval["tenant_id"] or run["status"] in RUN_FINAL:
        return False
    step = db.get_workflow_step(run_id, order)
    if (
        step is None
        or step["status"] != STEP_AWAITING_REVIEW
        or step["approval_id"] != approval["approval_id"]
    ):
        return False
    # Never self-approval: the executor of the step cannot review it, even
    # if it were somehow also named as the reviewer.
    if step["agent_id"] == agent_id:
        return False
    task = db.get_task(step["current_task_id"]) if step["current_task_id"] else None
    if task is not None and task.get("agent_id") == agent_id:
        return False
    workflow = get_workflow(run["workflow_id"])
    if workflow is None or not 1 <= order <= len(workflow["steps"]):
        return False
    reviewer_role = _reviewer_role(workflow["steps"][order - 1])
    return bool(reviewer_role) and _loads(run["bindings"], {}).get(reviewer_role) == agent_id
