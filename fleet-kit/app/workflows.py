"""Workflow v0.1 (workflow-spec-v0.1): ordered multi-step runs on top of the
existing single-task dispatch.

A workflow is a fixed, ordered list of steps; the verified artifacts of one
step are the input of the next, and a run is done only when every step has
passed. Built-in templates ship with the Hub; a tenant may also import its own
template JSON (validated, stored per tenant, merged into the list).
The only per-run choice is which Active agent fills each role. The only per-run choice is which Active agent of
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
import math
import re
import uuid

from app import approvals as approvals_service
from app import artifacts as artifact_service
from app import budgets as budget_service
from app import observability as audit
from app import orchestration
from app import storage as db
from app.messaging import loads_stored_json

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
    {
        "id": "comic-full-7step",
        "name": "漫剧全流程：拆文 -> 资产 -> 剧本 -> 分镜 -> 提示词 -> 审查 -> 成片",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "拆文", "analyst", "user_input",
                  "目标：{user_input}\n请拆解原文：人物、情节、冲突与可视化要点。",
                  ["拆文产物已上传到本任务", "人物与情节要点齐全"]),
            _step(2, "角色/场景/道具资产", "asset_designer", "previous_artifact",
                  "目标：{user_input}\n上一步拆文产物：\n{previous_artifacts}\n请产出角色、场景、道具资产清单与设定。",
                  ["已读取上一步拆文产物", "资产清单产物已上传到本任务"]),
            _step(3, "剧本", "writer", "previous_artifact",
                  "目标：{user_input}\n上一步资产产物：\n{previous_artifacts}\n请写出漫剧剧本。",
                  ["已读取上一步资产产物", "剧本产物已上传到本任务"]),
            _step(4, "分镜", "storyboard", "previous_artifact",
                  "目标：{user_input}\n上一步剧本产物：\n{previous_artifacts}\n请产出分镜表。",
                  ["已读取上一步剧本产物", "分镜产物已上传到本任务"]),
            _step(5, "图/视频提示词", "prompt_writer", "previous_artifact",
                  "目标：{user_input}\n上一步分镜产物：\n{previous_artifacts}\n请为每镜写图与视频生成提示词。",
                  ["已读取上一步分镜产物", "提示词产物已上传到本任务"]),
            _step(6, "审查", "editor", "previous_artifact",
                  "目标：{user_input}\n上一步提示词产物：\n{previous_artifacts}\n请审查一致性与合规，列出须改项。",
                  ["已读取上一步提示词产物", "审查结论产物已上传到本任务"]),
            _step(7, "成片", "video", "previous_artifact",
                  "目标：{user_input}\n上一步审查产物：\n{previous_artifacts}\n请按审查结论生成成片并说明文件位置。",
                  ["已读取上一步审查产物", "成片产物已上传到本任务"], paid=True),
        ],
    },
    {
        "id": "lead-parallel-3step",
        "name": "Lead 并行：拆任务 -> 多 worker 并行 -> 汇总复核",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "拆任务", "lead", "user_input",
                  "目标：{user_input}\n请拆成可并行的子任务，写明每个子任务的负责人角色与验收标准。",
                  ["拆分产物已上传到本任务", "每个子任务都有验收标准"]),
            _step(2, "多 worker 并行", "worker", "previous_artifact",
                  "目标：{user_input}\n上一步拆分产物：\n{previous_artifacts}\n请组织多 worker 并行完成子任务并汇总各子任务产物。",
                  ["已读取上一步拆分产物", "并行结果汇总产物已上传到本任务"]),
            _step(3, "汇总复核", "lead", "previous_artifact",
                  "目标：{user_input}\n上一步并行结果产物：\n{previous_artifacts}\n请汇总并逐项对照验收标准复核。",
                  ["已读取上一步并行结果产物", "汇总复核产物已上传到本任务"]),
        ],
    },
    {
        "id": "business-branch-5step",
        "name": "业务分支自动化：触发 -> 查数据 -> AI 分诊 -> 护栏 -> 分渠道通知/指派",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "触发", "trigger", "user_input",
                  "目标：{user_input}\n请确认触发条件与本次输入，整理成事件说明。",
                  ["事件说明产物已上传到本任务"]),
            _step(2, "查数据", "collector", "previous_artifact",
                  "目标：{user_input}\n上一步事件产物：\n{previous_artifacts}\n请查询相关数据并注明来源。",
                  ["已读取上一步事件产物", "数据产物已上传到本任务"]),
            _step(3, "AI 分诊", "triage", "previous_artifact",
                  "目标：{user_input}\n上一步数据产物：\n{previous_artifacts}\n请分诊：类别、紧急程度、建议分支。",
                  ["已读取上一步数据产物", "分诊产物已上传到本任务"]),
            _step(4, "护栏", "guardrail", "previous_artifact",
                  "目标：{user_input}\n上一步分诊产物：\n{previous_artifacts}\n请按护栏规则核查：付费、对外发送、删数据等动作须先审批，不得直接执行。",
                  ["已读取上一步分诊产物", "护栏核查产物已上传到本任务"]),
            _step(5, "分渠道通知/指派", "dispatcher", "previous_artifact",
                  "目标：{user_input}\n上一步护栏产物：\n{previous_artifacts}\n请按分支整理通知/指派清单，注明渠道与负责人；未经审批不直接对外发送。",
                  ["已读取上一步护栏产物", "通知/指派清单产物已上传到本任务"]),
        ],
    },
    {
        "id": "design-3step",
        "name": "设计：参考采集 -> 风格/VI -> UI 生成",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "参考采集", "collector", "user_input",
                  "目标：{user_input}\n请采集设计参考并注明来源。",
                  ["参考产物已上传到本任务", "每条参考注明来源"]),
            _step(2, "风格/VI", "designer", "previous_artifact",
                  "目标：{user_input}\n上一步参考产物：\n{previous_artifacts}\n请定风格与 VI：配色、字体、版式规则。",
                  ["已读取上一步参考产物", "风格/VI 产物已上传到本任务"]),
            _step(3, "UI 生成", "ui_generator", "previous_artifact",
                  "目标：{user_input}\n上一步风格/VI 产物：\n{previous_artifacts}\n请按 VI 生成 UI 并说明每屏用途。",
                  ["已读取上一步风格/VI 产物", "UI 产物已上传到本任务"], paid=True),
        ],
    },
    {
        "id": "research-produce-review-3step",
        "name": "3 步研究产出复核：研究 -> 产出 -> 复核",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "研究", "researcher", "user_input",
                  "目标：{user_input}\n请围绕目标完成研究，注明来源。",
                  ["研究产物已上传到本任务", "结论注明来源"]),
            _step(2, "产出", "producer", "previous_artifact",
                  "目标：{user_input}\n上一步研究产物：\n{previous_artifacts}\n请基于研究完成产出。",
                  ["已读取上一步研究产物", "产出产物已上传到本任务"]),
            _step(3, "复核", "checker", "previous_artifact",
                  "目标：{user_input}\n上一步产出产物：\n{previous_artifacts}\n请逐项复核产出与目标是否一致，列出问题。",
                  ["已读取上一步产出产物", "复核结论产物已上传到本任务"]),
        ],
    },
    {
        "id": "standard-video-5step",
        "name": "标准视频制作：定目标 -> 导演规划 -> 能力层并行 -> 审片反馈 -> 经验入记忆",
        "version": 1, "created_by": "builtin",
        "steps": [
            _step(1, "定目标/拍板", "owner_proxy", "user_input",
                  "目标：{user_input}\n请整理成明确的视频目标与拍板事项：受众、时长、风格、禁区。",
                  ["目标产物已上传到本任务", "拍板事项逐条列明"]),
            _step(2, "导演规划", "director", "previous_artifact",
                  "目标：{user_input}\n上一步目标产物：\n{previous_artifacts}\n开工先读记忆（偏好/规则/skill/账本），再拆任务、写提示词、派活；角色映射到已连接 agent，不绑死具体产品。",
                  ["已读取上一步目标产物", "规划与派活产物已上传到本任务"]),
            _step(3, "能力层并行干活", "crew", "previous_artifact",
                  "目标：{user_input}\n上一步规划产物：\n{previous_artifacts}\n画师/3D布景/演员/作曲/剪辑并行干活，汇总各工种产物。",
                  ["已读取上一步规划产物", "各工种产物汇总已上传到本任务"], paid=True),
            _step(4, "审片反馈", "editor", "previous_artifact",
                  "目标：{user_input}\n上一步能力层产物：\n{previous_artifacts}\n请审剧本/画面/声音/配乐并挑错，不合格项写明打回重做要求；最后一关是主人终审。",
                  ["已读取上一步能力层产物", "审片反馈产物已上传到本任务"]),
            _step(5, "经验写进记忆", "archivist", "previous_artifact",
                  "目标：{user_input}\n上一步审片产物：\n{previous_artifacts}\n请把可复用经验整理成记忆条目（偏好/规则/教训）。",
                  ["已读取上一步审片产物", "经验条目产物已上传到本任务"]),
        ],
    },
)

_TEMPLATES_BY_ID = {t["id"]: t for t in TEMPLATES}


def list_workflows(tenant_id=None):
    out = [_normalize_workflow(copy.deepcopy(t)) for t in TEMPLATES]
    if tenant_id:
        for row in db.list_workflow_templates(tenant_id):
            # Round 11 B3-R2: a stored template whose definition
            # snapshot is shape-poisoned is not listable/runnable;
            # skip it instead of handing consumers a crash shape.
            normalized = _normalize_workflow(_loads(row["definition"], None))
            if normalized is not None:
                out.append(normalized)
    return out


def get_workflow(workflow_id, tenant_id=None):
    template = _TEMPLATES_BY_ID.get(workflow_id)
    if template:
        return _normalize_workflow(copy.deepcopy(template))
    if tenant_id:
        row = db.get_workflow_template(tenant_id, workflow_id)
        if row:
            return _normalize_workflow(_loads(row["definition"], None))
    return None


_SLUG = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


def validate_template(payload):
    """Normalize an imported template JSON or raise ValueError (bad template
    is refused whole; nothing is stored). Paid steps keep the existing
    approval guard via _step(paid=True)."""
    if not isinstance(payload, dict):
        raise ValueError("template must be a JSON object")
    if payload.get("name") is not None and not isinstance(payload["name"], str):
        raise ValueError("template name must be a string")
    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 120:
        raise ValueError("template name required (max 120 chars)")
    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= 20:
        raise ValueError("template steps must be a list of 1-20 steps")
    steps = []
    for i, raw in enumerate(raw_steps, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"step {i} must be an object")
        for field in ("name", "role", "prompt_template", "prompt"):
            if raw.get(field) is not None and not isinstance(raw[field], str):
                raise ValueError(f"step {i} {field} must be a string")
        acceptance = raw.get("acceptance")
        if acceptance is not None and not isinstance(acceptance, dict):
            raise ValueError(f"step {i} acceptance must be an object")
        budget_guard = raw.get("budget_guard")
        if budget_guard is not None and not isinstance(budget_guard, dict):
            raise ValueError(f"step {i} budget_guard must be an object")
        step_name = str(raw.get("name") or "").strip()
        role = str(raw.get("role") or "").strip()
        prompt = str(raw.get("prompt_template") or raw.get("prompt") or "").strip()
        checklist = raw.get("checklist") or (acceptance or {}).get("checklist")
        if not step_name or len(step_name) > 80:
            raise ValueError(f"step {i} name required (max 80 chars)")
        if not _SLUG.match(role):
            raise ValueError(f"step {i} role must be a slug")
        if not prompt or len(prompt) > 4000:
            raise ValueError(f"step {i} prompt required (max 4000 chars)")
        if (not isinstance(checklist, list) or not checklist
                or not all(isinstance(c, str) and c.strip() for c in checklist)):
            raise ValueError(f"step {i} checklist must be a non-empty string list")
        # Reviewer may sit at the top level or nested in acceptance (the
        # shape this system itself exports); an explicit null either way
        # means no review and must not fall back to the default.
        if "reviewer" in raw:
            reviewer = raw["reviewer"]
        elif acceptance is not None and "reviewer" in acceptance:
            reviewer = acceptance["reviewer"]
        else:
            reviewer = REVIEWER_ROLE
        if reviewer is not None and not (
                isinstance(reviewer, str) and _SLUG.match(reviewer)):
            raise ValueError(f"step {i} reviewer must be a slug or null")
        paid = raw.get("paid", (budget_guard or {}).get("paid", False))
        if not isinstance(paid, bool):
            raise ValueError(f"step {i} paid must be boolean")
        input_from = "user_input" if i == 1 else "previous_artifact"
        if "{user_input}" not in prompt:
            prompt = "目标：{user_input}\n" + prompt
        if i > 1 and "{previous_artifacts}" not in prompt:
            prompt += "\n上一步产物：\n{previous_artifacts}"
        steps.append(_step(i, step_name, role, input_from, prompt,
                           [c.strip() for c in checklist], paid=paid,
                           reviewer=reviewer))
    if payload.get("id") is not None and not isinstance(payload["id"], str):
        raise ValueError("template id must be a string")
    template_id = str(payload.get("id") or "").strip()
    if template_id and not _SLUG.match(template_id):
        raise ValueError("template id must be a slug")
    if template_id in _TEMPLATES_BY_ID:
        raise ValueError("template id conflicts with a built-in template")
    return {"id": template_id or f"user-{uuid.uuid4().hex[:12]}",
            "name": name, "version": 1, "created_by": "user", "steps": steps}


def add_template(tenant_id, payload, created_by=""):
    template = validate_template(payload)
    now = db.now_iso()
    stored = db.insert_workflow_template({
        "template_id": template["id"], "tenant_id": tenant_id,
        "name": template["name"], "definition": json.dumps(template),
        "created_by": created_by, "created_at": now, "updated_at": now,
    })
    if not stored:
        raise WorkflowConflict(f"template {template['id']} already exists")
    return template


def delete_template(tenant_id, workflow_id):
    if workflow_id in _TEMPLATES_BY_ID:
        raise ValueError("built-in templates cannot be deleted")
    return db.delete_workflow_template(tenant_id, workflow_id)


def _run_workflow(run):
    """Template for a run: the snapshot taken at create time wins, so
    deleting a user template never breaks a running run. Round 11
    B3-R2: the snapshot is shape-validated/normalized before use
    (steps list[dict], required keys, retry_max clamped); a snapshot
    that cannot be normalized falls back to the stored/built-in
    template, and if that is gone too, callers degrade (view) or
    no-op (advance) instead of crashing on inner poison."""
    snapshot = _normalize_workflow(_loads(run.get("definition") or "", None))
    if snapshot is not None:
        return snapshot
    return get_workflow(run.get("workflow_id"), run.get("tenant_id"))


def _roles(workflow):
    """Every role a run must bind: executor roles first, then reviewer roles."""
    workflow = _normalize_workflow(workflow)
    if workflow is None:
        return []
    roles = [s["role"] for s in workflow["steps"]]
    roles += [_reviewer_role(s) for s in workflow["steps"] if _reviewer_role(s)]
    return list(dict.fromkeys(roles))


def _reviewer_role(step_def):
    """The role that reviews this step after mechanical acceptance, or None."""
    if not isinstance(step_def, dict):
        return None
    acceptance = step_def.get("acceptance")
    if not isinstance(acceptance, dict):
        return None
    reviewer = acceptance.get("reviewer")
    return reviewer if isinstance(reviewer, str) and reviewer else None


def _approval_step_ref(approval):
    """(run_id, step_order) from an engine approval's target
    "<run_id>:<order>", or (None, None)."""
    run_id, _, order_text = (approval.get("target") or "").rpartition(":")
    if not run_id or not order_text.isdigit():
        return None, None
    return run_id, int(order_text)


def _max_attempts(step_def):
    if not isinstance(step_def, dict):
        return 1
    if step_def.get("on_fail") == "stop":
        return 1
    return min(1 + _safe_int(step_def.get("retry_max"), 1, 0, MAX_ATTEMPTS),
               MAX_ATTEMPTS)


def _is_artifact(item):
    # Stored workflow artifacts are consumed as a["link"] etc.; a
    # dict missing those keys is element poison, filtered at loads.
    # Round 11 B3-R1 sibling: inner value types are checked too, not
    # just key presence (link/sha as dict/int is the same class).
    # Round 12 B1-R2: magnitude is bounded BEFORE math.isfinite --
    # isfinite(10**400) raises OverflowError converting the int to
    # float, and that escaped the loader predicate and 500ed the
    # run view. Same paradigm as dispatch_score._duration_ok: the
    # chained comparison rejects huge/negative ints and NaN first,
    # so isfinite only ever sees a bounded int or a float.
    if not isinstance(item, dict):
        return False
    size = item.get("total_size")
    return (all(isinstance(item.get(k), str) for k in
                ("artifact_id", "link", "sha256", "content_type"))
            and isinstance(size, (int, float))
            and not isinstance(size, bool)
            and 0 <= size <= 10 ** 18
            and math.isfinite(size))


def _loads(value, default, element_type=None):
    # Round 10 B1/B3 sibling: stored workflow JSON goes through the
    # one tolerant loader (surrogate-escape cleaning + element types
    # live there), not a local raw json.loads. Round 11: the loader
    # also degrades non-finite floats (B1-R1).
    return loads_stored_json(value, default, element_type)


def _safe_int(value, default, lo=None, hi=None):
    """Stored numeric -> int, clamped; poison (str/bool/NaN/dict)
    degrades to ``default`` instead of ValueError/TypeError."""
    if isinstance(value, bool):
        result = default
    elif isinstance(value, int):
        result = value
    elif isinstance(value, float) and math.isfinite(value):
        result = int(value)
    elif isinstance(value, str):
        try:
            result = int(value.strip())
        except ValueError:
            try:
                as_float = float(value.strip())
            except ValueError:
                result = default
            else:
                result = int(as_float) if math.isfinite(as_float) else default
    else:
        result = default
    if lo is not None:
        result = max(lo, result)
    if hi is not None:
        result = min(hi, result)
    return result


def _str_list(value):
    """list[str] or []: a non-list (incl. str, which would iterate
    per-character -- logic poison) and non-str elements degrade."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _loads_acceptance(value):
    """Step acceptance column, inner-shape normalized (round 11
    B3-R1): artifact_shas is list[str] (int/mixed/str/dict poison
    degraded, never sorted() TypeError in _evaluate); problems
    list[str], checklist list[dict], review dict -- the dict-inner
    siblings consumed by _public_step/_settle_review."""
    parsed = _loads(value, {})
    out = dict(parsed) if isinstance(parsed, dict) else {}
    out["artifact_shas"] = _str_list(out.get("artifact_shas"))
    if "problems" in out:
        out["problems"] = _str_list(out.get("problems"))
    if "checklist" in out:
        checklist = out.get("checklist")
        out["checklist"] = [dict(item) for item in checklist
                            if isinstance(item, dict)] \
            if isinstance(checklist, list) else []
    if "review" in out and not isinstance(out.get("review"), dict):
        out["review"] = {}
    return out


def _loads_bindings(value):
    """Run bindings column as dict[str, str]; inner poison values
    (dict/int) are dropped instead of reaching approval inserts."""
    parsed = _loads(value, {})
    if not isinstance(parsed, dict):
        return {}
    return {k: v for k, v in parsed.items()
            if isinstance(k, str) and isinstance(v, str)}


def _normalize_step_def(raw, index):
    """One workflow step definition, consumer-safe or None.

    Structural poison (not a dict, missing/non-str role or prompt)
    rejects the whole definition so _run_workflow falls back to the
    template; field poison with a safe default (on_fail/input_from/
    retry_max/acceptance/budget_guard shapes) is repaired in place.
    Legitimate built-in/imported steps pass through unchanged."""
    if not isinstance(raw, dict):
        return None
    role = raw.get("role")
    prompt = raw.get("prompt_template")
    if not isinstance(prompt, str) or not prompt.strip():
        prompt = raw.get("prompt")
    if not isinstance(role, str) or not role.strip():
        return None
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    step = dict(raw)
    step["order"] = index + 1
    name = raw.get("name")
    step["name"] = name if isinstance(name, str) and name else f"step-{index + 1}"
    step["role"] = role.strip()
    step["prompt_template"] = prompt
    step["input_from"] = raw.get("input_from") if raw.get("input_from") in INPUT_FROM \
        else ("user_input" if index == 0 else "previous_artifact")
    step["on_fail"] = raw.get("on_fail") if raw.get("on_fail") in ON_FAIL else "retry"
    step["retry_max"] = _safe_int(raw.get("retry_max"), 1, 0, MAX_ATTEMPTS)
    acceptance = raw.get("acceptance")
    acceptance = dict(acceptance) if isinstance(acceptance, dict) else {}
    acceptance["checklist"] = _str_list(acceptance.get("checklist"))
    if not isinstance(acceptance.get("artifact_required"), bool):
        acceptance["artifact_required"] = True
    reviewer = acceptance.get("reviewer")
    acceptance["reviewer"] = reviewer.strip() \
        if isinstance(reviewer, str) and reviewer.strip() else None
    step["acceptance"] = acceptance
    guard = raw.get("budget_guard")
    guard = dict(guard) if isinstance(guard, dict) else {}
    guard["paid"] = bool(guard.get("paid"))
    task_class = guard.get("task_class")
    guard["task_class"] = task_class if isinstance(task_class, str) and task_class \
        else budget_service.TASK_CLASS_NON_ESSENTIAL
    guard["cost_cents"] = _safe_int(guard.get("cost_cents"), 0, 0, 10 ** 9)
    step["budget_guard"] = guard
    if "fixed_text" in raw and not isinstance(raw.get("fixed_text"), str):
        step["fixed_text"] = ""
    return step


def _normalize_workflow(raw):
    """Workflow definition snapshot -> consumer-safe copy or None
    (round 11 B3-R2 single gate for snapshot/template consumers:
    _run_workflow, get/list_workflows, _roles, run views, advance)."""
    if not isinstance(raw, dict):
        return None
    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        return None
    steps = []
    for index, raw_step in enumerate(raw_steps):
        step = _normalize_step_def(raw_step, index)
        if step is None:
            return None
        steps.append(step)
    out = dict(raw)
    out["steps"] = steps
    workflow_id = raw.get("id")
    out["id"] = workflow_id if isinstance(workflow_id, str) else ""
    name = raw.get("name")
    out["name"] = name if isinstance(name, str) and name else (out["id"] or "workflow")
    out["version"] = _safe_int(raw.get("version"), 1, 1, 10 ** 9)
    created_by = raw.get("created_by")
    out["created_by"] = created_by if isinstance(created_by, str) else ""
    return out


def _placeholder_step_def(step):
    """Degraded step definition for a run view whose definition is
    unusable and whose template is gone: renders, never crashes."""
    role = step.get("role") if isinstance(step, dict) else None
    return {
        "order": _safe_int(step.get("step_order"), 1, 1, 10 ** 9)
        if isinstance(step, dict) else 1,
        "name": step.get("name") if isinstance(step, dict)
        and isinstance(step.get("name"), str) else "",
        "role": role if isinstance(role, str) else "",
        "input_from": "user_input",
        "prompt_template": "",
        "acceptance": {"artifact_required": True, "checklist": [],
                       "reviewer": None},
        "retry_max": 1,
        "budget_guard": {"task_class": budget_service.TASK_CLASS_NON_ESSENTIAL,
                         "cost_cents": 0, "paid": False},
        "on_fail": "retry",
        "fixed_text": "",
    }


# --- public views -----------------------------------------------------------


def _public_step(step, step_def, bindings):
    reviewer_role = _reviewer_role(step_def)
    if not isinstance(bindings, dict):
        bindings = {}
    return {
        "order": step.get("step_order"),
        "name": step.get("name"),
        "role": step.get("role"),
        "agent_id": step.get("agent_id"),
        "reviewer_role": reviewer_role,
        "reviewer_agent_id": bindings.get(reviewer_role) if reviewer_role else None,
        "status": step.get("status"),
        "attempt": _safe_int(step.get("attempt"), 0, 0, 10 ** 9),
        "max_attempts": _max_attempts(step_def),
        "current_task_id": step.get("current_task_id"),
        "task_ids": _loads(step.get("task_ids"), [], str),
        "approval_id": step.get("approval_id"),
        "acceptance": _loads_acceptance(step.get("acceptance")),
        "artifacts": _loads(step.get("artifacts"), [], _is_artifact),
        "failure_reason": step.get("failure_reason"),
        "updated_at": step.get("updated_at"),
    }


def _public_run(run, steps, workflow):
    bindings = _loads_bindings(run.get("bindings"))
    workflow = _normalize_workflow(workflow)
    step_defs = workflow["steps"] if workflow else []

    def step_def_for(step_row):
        # Round 11 B3-R2: step rows can outnumber/outrange the
        # definition (empty steps, poisoned step_order); degrade to
        # a placeholder definition instead of IndexError 500.
        order = _safe_int(step_row.get("step_order"), 0)
        if 1 <= order <= len(step_defs):
            return step_defs[order - 1]
        return _placeholder_step_def(step_row)

    return {
        "run_id": run.get("run_id"),
        "workflow_id": run.get("workflow_id"),
        "workflow_version": run.get("workflow_version"),
        "workflow_name": workflow["name"] if workflow else run.get("workflow_id"),
        "tenant_id": run.get("tenant_id"),
        "goal": run.get("goal"),
        "status": run.get("status"),
        "status_reason": run.get("status_reason"),
        "current_step_index": run.get("current_step_index"),
        "step_count": len(steps),
        # Spec §2: the run's tasks share group_id = run id, so
        # GET /tasks?group_id=<run_id> lists them.
        "group_id": run.get("run_id"),
        "agents": bindings,
        "created_by": run.get("created_by"),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "steps": [
            _public_step(s, step_def_for(s), bindings)
            for s in steps
        ],
        "budget": budget_service.get_budget_summary(run.get("tenant_id")),
    }


def get_run(run_id, tenant_id):
    """The run with its steps, or None when unknown or another tenant's
    (callers map None to 404, never 403)."""
    run = db.get_workflow_run(run_id)
    if run is None or run["tenant_id"] != tenant_id:
        return None
    return _public_run(run, db.list_workflow_steps(run_id), _run_workflow(run))


def list_runs(tenant_id, limit=100):
    out = []
    for run in db.list_workflow_runs(tenant_id, limit=limit):
        out.append(_public_run(
            run, db.list_workflow_steps(run["run_id"]), _run_workflow(run)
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
    workflow = get_workflow(workflow_id, tenant_id)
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
        "definition": json.dumps(workflow),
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
        workflow = _run_workflow(run)
        steps = db.list_workflow_steps(run_id)
        index = _safe_int(run.get("current_step_index"), -1)
        if workflow is None or not 0 <= index < len(steps) \
                or index >= len(workflow["steps"]):
            return
        step = steps[index]
        if _safe_int(step.get("step_order"), 0) != index + 1:
            return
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
    guard = step_def.get("budget_guard") if isinstance(step_def, dict) else None
    guard = guard if isinstance(guard, dict) else {}
    if guard.get("paid"):
        return "付费步骤，派发前需要审批", False
    task_class = guard.get("task_class")
    if not isinstance(task_class, str) or not task_class:
        task_class = budget_service.TASK_CLASS_NON_ESSENTIAL
    if not budget_service.is_allowed(
        run["tenant_id"], task_class,
        cost_cents=_safe_int(guard.get("cost_cents"), 0, 0, 10 ** 9)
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
            f"[工作流] {workflow.get('name')} · 第 {order}/{len(steps)} 步 {step['name']}",
            created_by_agent_id=None,
            task_class=(step_def.get("budget_guard") or {}).get("task_class")
            if isinstance(step_def.get("budget_guard"), dict)
            else budget_service.TASK_CLASS_NON_ESSENTIAL,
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
    task_ids = _loads(step["task_ids"], [], str)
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
    if step_def.get("input_from") == "previous_artifact" and order > 1:
        previous = _loads(steps[order - 2]["artifacts"], [], _is_artifact)
    previous_text = "\n".join(
        f"- {a['link']} (sha256={a['sha256']}, {a['content_type']}, {a['total_size']} 字节)"
        for a in previous
    ) or "- （无）"
    fixed_text = step_def.get("fixed_text")
    values = {
        "user_input": run["goal"],
        "previous_artifacts": previous_text,
        "fixed_text": fixed_text if isinstance(fixed_text, str) else "",
    }
    # One pass, so text inside the goal is never re-expanded.
    prompt_template = step_def.get("prompt_template")
    text = _PLACEHOLDER.sub(lambda m: values[m.group(1)],
                            prompt_template if isinstance(prompt_template, str) else "")
    lines = [
        f"[工作流「{workflow.get('name')}」· run {run['run_id']} · 第 {order}/{len(steps)} 步"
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
    acceptance = step_def.get("acceptance")
    checklist = _str_list(acceptance.get("checklist")) \
        if isinstance(acceptance, dict) else []
    lines += [f"   - {item}" for item in checklist]
    return "\n".join(lines)


def _evaluate(step, step_def, task):
    """Mechanical acceptance of a completed step task (spec §3)."""
    acceptance = step_def.get("acceptance") if isinstance(step_def, dict) else None
    acceptance = acceptance if isinstance(acceptance, dict) else {}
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
    for item in _str_list(acceptance.get("checklist")):
        entry = reported.get(item)
        passed = isinstance(entry, dict) and entry.get("pass") is True
        note = str(entry.get("note", ""))[:500] if isinstance(entry, dict) else "报告未给出该条结果"
        checklist.append({"item": item, "pass": passed, "note": note})
        if not passed:
            problems.append(f"checklist 未通过：{item}")
    # Round 11 B3-R1: inner list[str] normalization at the one
    # acceptance gate; sorted(previous) can no longer TypeError.
    previous = _loads_acceptance(step.get("acceptance"))["artifact_shas"]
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
    if retryable and isinstance(step_def, dict) and step_def.get("on_fail") == "escalate":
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
    reviewer_agent_id = _loads_bindings(run.get("bindings")).get(reviewer_role) or None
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
    result = _loads_acceptance(step.get("acceptance"))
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
            "artifacts": [a["artifact_id"] for a in _loads(step["artifacts"], [], _is_artifact)],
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
    workflow = _run_workflow(run)
    if workflow is None or not 1 <= order <= len(workflow["steps"]):
        return False
    reviewer_role = _reviewer_role(workflow["steps"][order - 1])
    return bool(reviewer_role) and _loads_bindings(run.get("bindings")).get(reviewer_role) == agent_id
