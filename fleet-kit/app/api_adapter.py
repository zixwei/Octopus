"""API adapter + identity feeding: identity lives in the Hub, the
execution body is swappable (docs/api-adapter.md).

A web GPT/Gemini session has no process the Hub can wake, and an API
call to the same vendor is not that web agent -- it is a fresh
instance with none of its memory. So the identity (instructions,
static capability table, permissions, shared + own memories, task
context) is stored in the Hub, and at execution time the Hub starts
an API instance and feeds it that identity packet. The web session
and the API instance are two bodies of one agent.

Response tiers, honest by construction:
  process    the agent has its own process; the Hub does not invoke
             it here (push / long-poll wake it elsewhere). Invoke is
             refused, never faked.
  api        Hub calls an OpenAI-compatible chat-completions
             endpoint synchronously, identity packet as the system
             prompt. The key is a secret-vault reference granted to
             that agent; the value never enters this table, logs or
             responses.
  web_daily  web-only agent: invocations are batched, not realtime.
             The agent (or the user pasting into the web session)
             collects one daily digest and posts results back.

The capability table is static and tenant-maintained: an agent
cannot edit its own row, so capabilities are never self-reported.
Verification by track record waits for external members.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from app import secret_vault, storage

TIERS = ("process", "api", "web_daily")
MAX_PROMPT_CHARS = 20000
MAX_INSTRUCTIONS_CHARS = 8000
MAX_LIST_ITEMS = 32
MAX_ITEM_CHARS = 64
MAX_IDENTITY_MEMORIES = 50
PROVIDER_TIMEOUT_SECONDS = 120
_BATCH_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AdapterError(ValueError):
    """Refused adapter operation; ``status`` is the HTTP status and
    the message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _clean(value, field, max_chars, required=False):
    if value is not None and not isinstance(value, str):
        raise AdapterError(400, f"{field}格式不对")
    text = (value or "").strip()
    if required and not text:
        raise AdapterError(400, f"{field}不能为空")
    if len(text) > max_chars:
        raise AdapterError(400, f"{field}太长, 最多 {max_chars} 个字符")
    return text


def _clean_list(value, field):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
        raise AdapterError(400, f"{field}要是最多 {MAX_LIST_ITEMS} 项的列表")
    out = []
    for item in value:
        text = _clean(item, field, MAX_ITEM_CHARS, required=True)
        if text not in out:
            out.append(text)
    return out


def _check_base_url(url):
    if not url:
        return ""
    parts = urllib.parse.urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise AdapterError(400, "接口地址要是 https 地址")
    if parts.scheme == "http" and not local:
        raise AdapterError(400, "接口地址要用 https, 本机地址除外")
    if parts.username or parts.password:
        raise AdapterError(400, "接口地址里不要带账号密码, 密钥放密钥库")
    return url.rstrip("/")


def _agent_or_404(tenant_id, agent_id):
    agent = storage.get_agent(agent_id, tenant_id)
    if agent is None:
        raise AdapterError(404, "成员不存在或不属于当前租户")
    return agent


def _public_adapter(row):
    if row is None:
        return None
    return {
        "agent_id": row["agent_id"],
        "tier": row["tier"],
        "provider": row["provider"],
        "model": row["model"],
        "base_url": row["base_url"],
        "secret_name": row["secret_name"],
        "capabilities": json.loads(row["capabilities"] or "[]"),
        "permissions": json.loads(row["permissions"] or "[]"),
        "instructions": row["instructions"],
        "daily_batch_time": row["daily_batch_time"],
        "enabled": bool(row["enabled"]),
        "updated_at": row["updated_at"],
    }


def put_adapter(tenant_id, agent_id, body):
    """Tenant-maintained identity row. Agents never write this:
    capabilities and permissions are not self-reported."""
    _agent_or_404(tenant_id, agent_id)
    if not isinstance(body, dict):
        raise AdapterError(400, "请求格式不对")
    tier = _clean(body.get("tier"), "响应等级", 16) or "process"
    if tier not in TIERS:
        raise AdapterError(
            400, "响应等级只能是 process / api / web_daily")
    enabled = body.get("enabled", True)
    if not isinstance(enabled, bool):
        raise AdapterError(400, "enabled 要是 true 或 false")
    secret_name = _clean(body.get("secret_name"), "密钥名", 128)
    if secret_name and not secret_vault.valid_secret_name(secret_name):
        raise AdapterError(400, "密钥名格式不对, 请填密钥库里的名字")
    daily = _clean(body.get("daily_batch_time"), "日询时间", 5) or "09:00"
    if not _BATCH_TIME.match(daily):
        raise AdapterError(400, "日询时间要用 HH:MM 格式")
    row = {
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "tier": tier,
        "provider": _clean(body.get("provider"), "服务商", 64),
        "model": _clean(body.get("model"), "模型", 128),
        "base_url": _check_base_url(
            _clean(body.get("base_url"), "接口地址", 500)),
        "secret_name": secret_name,
        "capabilities": _clean_list(body.get("capabilities"), "能力"),
        "permissions": _clean_list(body.get("permissions"), "权限"),
        "instructions": _clean(
            body.get("instructions"), "身份说明", MAX_INSTRUCTIONS_CHARS),
        "daily_batch_time": daily,
        "enabled": enabled,
        "updated_at": _now_iso(),
    }
    if tier == "api" and enabled:
        missing = [label for label, value in (
            ("模型", row["model"]), ("接口地址", row["base_url"]),
            ("密钥名", row["secret_name"])) if not value]
        if missing:
            raise AdapterError(
                400, "API 类成员启用前要填: " + "、".join(missing))
    return _public_adapter(storage.upsert_agent_adapter(row))


def get_adapter(tenant_id, agent_id):
    _agent_or_404(tenant_id, agent_id)
    return _public_adapter(storage.get_agent_adapter(tenant_id, agent_id))


def capability_table(tenant_id):
    """The static capability table: every member, its tier and what
    the tenant says it can do. No adapter row = process tier with no
    declared capabilities, stated plainly."""
    adapters = {r["agent_id"]: r
                for r in storage.list_agent_adapters(tenant_id)}
    rows = []
    for agent in storage.list_agents(tenant_id):
        adapter = _public_adapter(adapters.get(agent["agent_id"]))
        rows.append({
            "agent_id": agent["agent_id"],
            "name": agent["name"],
            "product": agent.get("product") or "",
            "role": agent.get("role") or "",
            "status": agent["status"],
            "tier": adapter["tier"] if adapter else "process",
            "enabled": adapter["enabled"] if adapter else True,
            "capabilities": adapter["capabilities"] if adapter else [],
            "permissions": adapter["permissions"] if adapter else [],
            "provider": adapter["provider"] if adapter else "",
            "model": adapter["model"] if adapter else "",
            "daily_batch_time": (
                adapter["daily_batch_time"] if adapter else None),
        })
    return {"agents": rows}


def _identity_memories(tenant_id, agent_id, task_id):
    """Shared-active + this agent's own private + this task's
    ephemeral memories. Another agent's private rows never enter
    the packet; pending (unconfirmed) shared rows do not either."""
    now = datetime.now(timezone.utc)
    picked = []
    for row in storage.list_memories(tenant_id):
        if row["status"] == "archived":
            continue
        layer = row["layer"]
        if layer == "shared" and row["status"] != "active":
            continue
        if layer == "private" and row["owner_agent_id"] != agent_id:
            continue
        if layer == "ephemeral" and (
                not task_id or row["task_id"] != task_id):
            continue
        if row.get("valid_until"):
            try:
                until = datetime.fromisoformat(row["valid_until"])
            except ValueError:
                until = None
            if until is not None and until <= now:
                continue
        picked.append(row)
        if len(picked) >= MAX_IDENTITY_MEMORIES:
            break
    return picked


def build_identity_packet(tenant_id, agent_id, task_id=None,
                          extra_context=""):
    """Assemble who this agent is, from Hub records only."""
    agent = _agent_or_404(tenant_id, agent_id)
    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    memories = _identity_memories(tenant_id, agent_id, task_id)
    lines = [
        f"你是 {agent['name']}"
        + (f" ({agent['product']})" if agent.get("product") else "")
        + ", Octopus 舰队成员。你的身份资料存在 Hub 里, "
        "这次执行是 Hub 拉起的实例, 按下面的身份干活。",
    ]
    if agent.get("role"):
        lines.append(f"职责: {agent['role']}")
    if adapter and adapter["instructions"]:
        lines.append("身份说明:\n" + adapter["instructions"])
    if adapter and adapter["capabilities"]:
        lines.append("能力 (静态能力表, 主人维护): "
                     + "、".join(adapter["capabilities"]))
    if adapter and adapter["permissions"]:
        lines.append("权限边界: " + "、".join(adapter["permissions"]))
    if memories:
        lines.append("记忆 (共享层 + 你自己的私人层"
                     + (" + 本任务临时层" if task_id else "") + "):")
        for row in memories:
            lines.append(f"- [{row['layer']}] {row['title']}: "
                         f"{row['content']}")
    if extra_context:
        lines.append("本次任务上下文:\n" + extra_context)
    return {
        "agent_id": agent_id,
        "name": agent["name"],
        "product": agent.get("product") or "",
        "role": agent.get("role") or "",
        "tier": adapter["tier"] if adapter else "process",
        "capabilities": adapter["capabilities"] if adapter else [],
        "permissions": adapter["permissions"] if adapter else [],
        "memory_ids": [r["memory_id"] for r in memories],
        "system_prompt": "\n\n".join(lines),
    }


def _public_run(row):
    return {
        "run_id": row["run_id"],
        "agent_id": row["agent_id"],
        "task_id": row["task_id"],
        "tier": row["tier"],
        "prompt": row["prompt"],
        "status": row["status"],
        "result": row["result"],
        "error": row["error"],
        "usage": json.loads(row["usage"] or "{}"),
        "identity_memory_ids": json.loads(
            row["identity_memory_ids"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "delivered_at": row["delivered_at"],
        "completed_at": row["completed_at"],
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _provider_call(base_url, model, secret, system_prompt, prompt):
    """One OpenAI-compatible chat completion. Split out so tests
    substitute a fake transport; the secret only ever rides the
    Authorization header of this one request."""
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
    }).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", "Bearer " + secret)
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=PROVIDER_TIMEOUT_SECONDS) as resp:
        return json.loads(resp.read().decode("utf-8"))


# Tests replace this; production uses the real provider call.
transport = _provider_call


def invoke(tenant_id, agent_id, body):
    """Tenant-only (an API run spends the tenant's money).

    api tier: synchronous, identity-fed. web_daily: batched for the
    daily digest, honestly not realtime. process: refused."""
    _agent_or_404(tenant_id, agent_id)
    if not isinstance(body, dict):
        raise AdapterError(400, "请求格式不对")
    prompt = _clean(body.get("prompt"), "任务内容", MAX_PROMPT_CHARS,
                    required=True)
    task_id = _clean(body.get("task_id"), "task_id", 128) or None
    extra = _clean(body.get("context"), "任务上下文", MAX_PROMPT_CHARS)
    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    if adapter is None:
        raise AdapterError(
            409, "这个成员还没配适配器身份, 先在能力表里给它定级")
    if not adapter["enabled"]:
        raise AdapterError(409, "这个成员的适配器已停用")
    if adapter["tier"] == "process":
        raise AdapterError(
            409, "这个成员有自己的进程, 走推送唤醒, 不走 API 适配器")
    packet = build_identity_packet(tenant_id, agent_id, task_id, extra)
    now = _now_iso()
    run = storage.insert_adapter_run({
        "run_id": str(uuid.uuid4()),
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "task_id": task_id,
        "tier": adapter["tier"],
        "prompt": prompt,
        "status": "batched" if adapter["tier"] == "web_daily"
                  else "running",
        "identity_memory_ids": packet["memory_ids"],
        "created_at": now,
        "updated_at": now,
    })
    if adapter["tier"] == "web_daily":
        out = _public_run(run)
        out["note"] = (
            f"网页类成员攒批处理, 每天 {adapter['daily_batch_time']} "
            "日询投递, 不是实时")
        out["identity_packet"] = packet
        return out
    try:
        secret = secret_vault.get_for_agent(
            tenant_id, agent_id, adapter["secret_name"])
    except secret_vault.VaultError:
        run = storage.update_adapter_run(tenant_id, run["run_id"], {
            "status": "failed",
            "error": "密钥库里没有授权给这个成员的密钥, "
                     "先在密钥库把密钥授权给它",
            "updated_at": _now_iso(), "completed_at": _now_iso(),
        })
        return _public_run(run)
    try:
        reply = transport(adapter["base_url"], adapter["model"], secret,
                          packet["system_prompt"], prompt)
        content = reply["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("empty content")
        usage = reply.get("usage") if isinstance(reply, dict) else None
    except Exception as exc:  # provider/network/shape: honest failure
        detail = f"{type(exc).__name__}: {exc}"[:300]
        run = storage.update_adapter_run(tenant_id, run["run_id"], {
            "status": "failed",
            "error": "API 调用失败: " + detail,
            "updated_at": _now_iso(), "completed_at": _now_iso(),
        })
        return _public_run(run)
    run = storage.update_adapter_run(tenant_id, run["run_id"], {
        "status": "completed",
        "result": content,
        "usage": usage if isinstance(usage, dict) else {},
        "updated_at": _now_iso(), "completed_at": _now_iso(),
    })
    return _public_run(run)


def list_runs(tenant_id, agent_id=None, status=None):
    return {"runs": [_public_run(r) for r in storage.list_adapter_runs(
        tenant_id, agent_id=agent_id, status=status)]}


def get_run(tenant_id, run_id):
    row = storage.get_adapter_run(tenant_id, run_id)
    if row is None:
        raise AdapterError(404, "运行记录不存在或不属于当前租户")
    return _public_run(row)


def digest(tenant_id, agent_id):
    """The daily batch for a web agent: identity packet + every
    batched invocation, ready to paste into the web session."""
    _agent_or_404(tenant_id, agent_id)
    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    runs = storage.list_adapter_runs(
        tenant_id, agent_id=agent_id, status="batched")
    runs.reverse()  # oldest first: the order they were queued
    return {
        "agent_id": agent_id,
        "tier": adapter["tier"] if adapter else "process",
        "daily_batch_time": (
            adapter["daily_batch_time"] if adapter else None),
        "identity_packet": build_identity_packet(tenant_id, agent_id),
        "batched": [_public_run(r) for r in runs],
        "note": "网页类成员日询攒批, 不是实时; 处理完逐条回填结果",
    }


def collect_digest(tenant_id, agent_id):
    """Mark the batched runs delivered (the digest was taken)."""
    _agent_or_404(tenant_id, agent_id)
    now = _now_iso()
    collected = []
    for row in storage.list_adapter_runs(
            tenant_id, agent_id=agent_id, status="batched"):
        collected.append(_public_run(storage.update_adapter_run(
            tenant_id, row["run_id"],
            {"status": "delivered", "delivered_at": now,
             "updated_at": now})))
    return {"agent_id": agent_id, "collected": collected}


def submit_result(tenant_id, run_id, body):
    row = storage.get_adapter_run(tenant_id, run_id)
    if row is None:
        raise AdapterError(404, "运行记录不存在或不属于当前租户")
    if row["status"] not in ("batched", "delivered"):
        raise AdapterError(409, "这条运行已经有结果了")
    if not isinstance(body, dict):
        raise AdapterError(400, "请求格式不对")
    result = _clean(body.get("result"), "结果", MAX_PROMPT_CHARS * 2,
                    required=True)
    now = _now_iso()
    return _public_run(storage.update_adapter_run(tenant_id, run_id, {
        "status": "completed", "result": result,
        "updated_at": now, "completed_at": now,
        "delivered_at": row["delivered_at"] or now,
    }))
