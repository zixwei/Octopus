"""Realtime step 4 (0.1.68): API adapter + identity feeding + web batch.

Identity lives in the Hub, the execution body is swappable
(docs/api-adapter.md). A web GPT/Gemini session has no process the Hub
can wake, and an API call to the same vendor is not that web agent --
it is a fresh instance with none of its memory. So the identity
(memory summary, static capability table, permissions, task context,
shared + own memories) is stored in the Hub, queryable and editable
by the owner, and at execution time the Hub assembles an identity
packet and feeds it to the API instance it starts. The web session
and the API instance are two bodies of one agent.

Response tiers, honest by construction (shown on the Agents page):
  realtime       实时: the agent has its own process; push / long-poll
                 wake it elsewhere. Invoke here is refused, never faked.
  near_realtime  准实时: Hub calls an OpenAI-compatible chat-completions
                 endpoint synchronously with the identity packet as the
                 system prompt. This is an API model member, not the
                 ChatGPT product and not the Codex product runner. The key
                 comes from the secret vault (granted to that agent) or an
                 environment variable named in the config -- never
                 hard-coded, never echoed. Unconfigured means the run
                 fails saying so; the Hub never impersonates the agent.
                 Usage is measured by the Hub and recorded as hub_measured
                 cost; the result lands back in the task ledger. Budget
                 caps stop the call before it spends.
  daily          日询: manual fallback only for a web-only session.
                 Invocations are batched into a digest, claimed once at
                 the daily time or manually, results posted back per run.
                 This is not official ChatGPT/Codex adaptation and must
                 never be labelled as such.
"""
import ipaddress
import json
import math
import os
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

import logging

from app import native_agents, secret_vault, storage
from app.messaging import loads_stored_json
from app.messaging.bus import bus

logger = logging.getLogger("agent_fleet_hub.adapter")

TIERS = ("realtime", "near_realtime", "daily")
TIER_ALIASES = {"process": "realtime", "api": "near_realtime",
                "web_daily": "daily", "web": "daily"}
TIER_LABELS = {"realtime": "实时", "near_realtime": "准实时",
               "daily": "日询"}
MAX_PROMPT_CHARS = 20000
MAX_TEXT_CHARS = 8000
MAX_LIST_ITEMS = 32
MAX_ITEM_CHARS = 64
MAX_IDENTITY_MEMORIES = 50
PROVIDER_TIMEOUT_SECONDS = 120
_BATCH_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
# Env-key path is operator-whitelisted by dedicated prefix: a tenant
# admin naming an arbitrary Hub variable (vault master key, database
# credentials) must never get its value sent to a provider address.
ENV_KEY_PREFIX = "OCTOPUS_AGENT_KEY_"
MAX_PROVIDER_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_TOKENS = 4096
MAX_MAX_TOKENS = 200000


class AdapterError(ValueError):
    """Refused adapter operation; ``status`` is the HTTP status and
    the message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def normalize_tier(value):
    tier = TIER_ALIASES.get((value or "").strip().lower(),
                            (value or "").strip().lower())
    return tier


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


def _clean_cents(value, field):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AdapterError(400, f"{field}必须是非负整数 (美分)")
    return value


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
    if not local:
        # SSRF guard: a public https endpoint must not resolve into
        # private/loopback/link-local space. Unresolvable names pass
        # config (the call itself then fails plainly); literal IPs
        # and resolved addresses are checked here.
        host = parts.hostname
        addrs = []
        try:
            addrs = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                addrs = [ipaddress.ip_address(info[4][0])
                         for info in socket.getaddrinfo(
                             host, parts.port or 443,
                             proto=socket.IPPROTO_TCP)]
            except (OSError, ValueError):
                addrs = []
        blocked_nets = [ipaddress.ip_network(n) for n in (
            "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
            "100.64.0.0/10", "169.254.0.0/16", "192.0.0.0/24",
            "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
            "240.0.0.0/4", "fc00::/7", "fe80::/10")]
        for addr in addrs:
            if (addr.is_loopback or addr.is_link_local
                    or addr.is_multicast or addr.is_unspecified
                    or any(addr in net for net in blocked_nets
                           if addr.version == net.version)):
                raise AdapterError(
                    400, "接口地址不能指向内网/本机地址, "
                         "本机模型请用 localhost")
    return url.rstrip("/")


def _agent_or_404(tenant_id, agent_id):
    agent = storage.get_agent(agent_id, tenant_id)
    if agent is None:
        raise AdapterError(404, "成员不存在或不属于当前租户")
    return agent


def _refuse_native_api_tier(tenant_id, agent_id, tier):
    """最高指令: a native product member (ChatGPT/Codex/Grok/
    Grok Bot/Cursor) is the agent itself, reached through its
    official plugin/connector/MCP/runner channel. It must never be
    re-tiered into a base_url/key/model chat-completions window
    (near_realtime) or a web batch (daily) that answers in its
    name. An API model is a different member: create it separately
    and label it as what it is."""
    if tier == "realtime":
        return
    agent = storage.get_agent(agent_id, tenant_id)
    product = (agent or {}).get("product") or ""
    if native_agents.is_native_product(product):
        label = native_agents.native_label(product)
        raise AdapterError(
            400,
            f"{label} 是本体产品成员, 不能改成准实时(API 模型直调)或"
            f"日询(网页攒批)冒充本体执行。{label} 走官方 "
            "plugin/connector/MCP/runner 通道; 想用 API 模型请另建"
            "一个成员并如实命名, 不要挂在本体产品名下。")


def _missing_config(row):
    """What a near_realtime adapter still needs before it can run.
    Stated plainly everywhere instead of pretending to be ready."""
    if row["response_tier"] != "near_realtime":
        return []
    missing = []
    if not row["model"]:
        missing.append("模型")
    if not row["base_url"]:
        missing.append("接口地址")
    if row["key_source"] == "env":
        if not row["env_var"]:
            missing.append("环境变量名")
    elif not row["secret_name"]:
        missing.append("密钥库密钥名")
    return missing


def _public_adapter(row):
    if row is None:
        return None
    missing = _missing_config(row)
    return {
        "agent_id": row["agent_id"],
        "response_tier": row["response_tier"],
        "response_tier_label": TIER_LABELS[row["response_tier"]],
        "provider": row["provider"],
        "model": row["model"],
        "base_url": row["base_url"],
        # References only -- a key value never enters this row, logs
        # or responses.
        "key_source": row["key_source"],
        "secret_name": row["secret_name"],
        "env_var": row["env_var"],
        # Sole source: capability_table (#171 ruling). The adapter
        # row's own column is legacy storage, never read back.
        "capabilities": storage.capability_names_map(
            row["tenant_id"]).get(row["agent_id"], []),
        "permissions": loads_stored_json(row["permissions"], [], str),
        "instructions": row["instructions"],
        "memory_summary": row["memory_summary"],
        "task_context": row["task_context"],
        "daily_batch_time": row["daily_batch_time"],
        "price_in_cents_per_1k": row["price_in_cents_per_1k"],
        "price_out_cents_per_1k": row["price_out_cents_per_1k"],
        "budget_cap_cents": row["budget_cap_cents"],
        "enabled": bool(row["enabled"]),
        "configured": not missing,
        "missing_config": missing,
        "updated_at": row["updated_at"],
    }


def put_adapter(tenant_id, agent_id, body):
    """Owner-maintained identity + adapter row. Agents never write
    this: capabilities and permissions are not self-reported."""
    _agent_or_404(tenant_id, agent_id)
    if not isinstance(body, dict):
        raise AdapterError(400, "请求格式不对")
    tier = normalize_tier(
        _clean(body.get("response_tier") or body.get("tier"),
               "响应等级", 32)) or "realtime"
    if tier not in TIERS:
        raise AdapterError(
            400, "响应等级只能是 realtime (实时) / near_realtime "
                 "(准实时) / daily (日询)")
    _refuse_native_api_tier(tenant_id, agent_id, tier)
    enabled = body.get("enabled", True)
    if enabled is None:  # bare-row tier switch passes None through
        enabled = True
    if not isinstance(enabled, bool):
        raise AdapterError(400, "enabled 要是 true 或 false")
    key_source = _clean(body.get("key_source"), "密钥来源", 16) or "vault"
    if key_source not in ("vault", "env"):
        raise AdapterError(400, "密钥来源只能是 vault (密钥库) 或 env (环境变量)")
    secret_name = _clean(body.get("secret_name"), "密钥名", 128)
    if secret_name and not secret_vault.valid_secret_name(secret_name):
        raise AdapterError(400, "密钥名格式不对, 请填密钥库里的名字")
    env_var = _clean(body.get("env_var"), "环境变量名", 128)
    if env_var and not _ENV_NAME.match(env_var):
        raise AdapterError(400, "环境变量名格式不对 (大写字母/数字/下划线)")
    if env_var and not env_var.startswith(ENV_KEY_PREFIX):
        raise AdapterError(
            400, f"环境变量密钥只认 {ENV_KEY_PREFIX} 前缀的专用变量, "
                 "其他密钥请放密钥库并授权给这个成员")
    daily = _clean(body.get("daily_batch_time"), "日询时间", 5) or "09:00"
    if not _BATCH_TIME.match(daily):
        raise AdapterError(400, "日询时间要用 HH:MM 格式")
    row = {
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "response_tier": tier,
        "provider": _clean(body.get("provider"), "服务商", 64),
        "model": _clean(body.get("model"), "模型", 128),
        "base_url": _check_base_url(
            _clean(body.get("base_url"), "接口地址", 500)),
        "key_source": key_source,
        "secret_name": secret_name,
        "env_var": env_var,
        "capabilities": _clean_list(body.get("capabilities"), "能力"),
        "permissions": _clean_list(body.get("permissions"), "权限"),
        "instructions": _clean(
            body.get("instructions"), "身份说明", MAX_TEXT_CHARS),
        "memory_summary": _clean(
            body.get("memory_summary"), "记忆摘要", MAX_TEXT_CHARS),
        "task_context": _clean(
            body.get("task_context"), "任务上下文", MAX_TEXT_CHARS),
        "daily_batch_time": daily,
        "price_in_cents_per_1k": _clean_cents(
            body.get("price_in_cents_per_1k"), "输入单价"),
        "price_out_cents_per_1k": _clean_cents(
            body.get("price_out_cents_per_1k"), "输出单价"),
        "budget_cap_cents": _clean_cents(
            body.get("budget_cap_cents"), "预算封顶"),
        "enabled": enabled,
        "updated_at": _now_iso(),
    }
    saved = storage.upsert_agent_adapter(row)
    if body.get("capabilities") is not None:
        # Write through to the sole source so /capabilities, the
        # identity packet and the dispatch summary agree; an empty
        # list really clears.
        # Preserve level/note for names that already exist; only
        # genuinely new names land as secondary.
        prior = {r["capability"]: (r["level"], r["note"])
                 for r in storage.capability_rows(tenant_id, agent_id)}
        storage.replace_capabilities(
            tenant_id, agent_id,
            [(c, *prior.get(c, ("secondary", "")))
             for c in row["capabilities"]],
            row["updated_at"])
    return _public_adapter(saved)


def validate_tier(tier_value):
    """Tier check alone, so PATCH can validate before writing
    anything (no half-landed profile edits)."""
    tier = normalize_tier(_clean(tier_value, "响应等级", 32))
    if tier not in TIERS:
        raise AdapterError(
            400, "响应等级只能是 realtime (实时) / near_realtime "
                 "(准实时) / daily (日询)")
    return tier


def validate_tier_for_agent(tenant_id, agent_id, tier_value):
    """Tier + native-product check with no writes, so PATCH can
    refuse before the profile half-lands."""
    tier = validate_tier(tier_value)
    _refuse_native_api_tier(tenant_id, agent_id, tier)
    return tier


def set_response_tier(tenant_id, agent_id, tier_value):
    """Agents-page tier switch: change only the tier, keep the rest
    of the identity row (create a bare row when none exists)."""
    _agent_or_404(tenant_id, agent_id)
    tier = normalize_tier(_clean(tier_value, "响应等级", 32))
    if tier not in TIERS:
        raise AdapterError(
            400, "响应等级只能是 realtime (实时) / near_realtime "
                 "(准实时) / daily (日询)")
    existing = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id)) or {}
    # No "capabilities" key: tier switch must not rewrite the
    # capability table (level/note/excluded rows are owner data).
    body = {k: existing.get(k) for k in (
        "provider", "model", "base_url", "key_source", "secret_name",
        "env_var", "permissions", "instructions",
        "memory_summary", "task_context", "daily_batch_time",
        "price_in_cents_per_1k", "price_out_cents_per_1k",
        "budget_cap_cents", "enabled")}
    body["response_tier"] = tier
    return put_adapter(tenant_id, agent_id, body)


def get_adapter(tenant_id, agent_id):
    _agent_or_404(tenant_id, agent_id)
    return _public_adapter(storage.get_agent_adapter(tenant_id, agent_id))


def tier_of(tenant_id, agent_id):
    row = storage.get_agent_adapter(tenant_id, agent_id)
    return row["response_tier"] if row else "realtime"


def capability_table(tenant_id):
    """Every member with its response tier and owner-maintained
    capabilities. No adapter row = realtime with no declared
    capabilities, stated plainly."""
    adapters = {r["agent_id"]: r
                for r in storage.list_agent_adapters(tenant_id)}
    caps_map = storage.capability_names_map(tenant_id)
    rows = []
    for agent in storage.list_agents(tenant_id):
        adapter = _public_adapter(adapters.get(agent["agent_id"]))
        caps = caps_map.get(agent["agent_id"], [])
        tier = adapter["response_tier"] if adapter else "realtime"
        rows.append({
            "agent_id": agent["agent_id"],
            "name": agent["name"],
            "product": agent.get("product") or "",
            "role": agent.get("role") or "",
            "status": agent["status"],
            "response_tier": tier,
            "response_tier_label": TIER_LABELS[tier],
            "enabled": adapter["enabled"] if adapter else True,
            "configured": adapter["configured"] if adapter else True,
            "missing_config": adapter["missing_config"] if adapter else [],
            "capabilities": caps,
            "permissions": adapter["permissions"] if adapter else [],
            "provider": adapter["provider"] if adapter else "",
            "model": adapter["model"] if adapter else "",
            "daily_batch_time": (
                adapter["daily_batch_time"] if adapter else None),
            "native_handshake": native_agents.handshake(
                tenant_id, agent["agent_id"], agent.get("product")),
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
    """Assemble who this agent is, from Hub records only: memory
    summary, capability table, permissions, task context, memories."""
    agent = _agent_or_404(tenant_id, agent_id)
    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    memories = _identity_memories(tenant_id, agent_id, task_id)
    caps = storage.capability_names_map(tenant_id).get(agent_id, [])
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
    if adapter and adapter["memory_summary"]:
        lines.append("记忆摘要:\n" + adapter["memory_summary"])
    if caps:
        lines.append("能力 (静态能力表, 主人维护): " + "、".join(caps))
    if adapter and adapter["permissions"]:
        lines.append("权限边界: " + "、".join(adapter["permissions"]))
    context_parts = []
    if adapter and adapter["task_context"]:
        context_parts.append(adapter["task_context"])
    if task_id:
        task = storage.get_task(task_id)
        if task and task["tenant_id"] == tenant_id:
            title = task.get("title") or ""
            desc = task.get("description") or ""
            context_parts.append(
                f"任务 {task_id}: {title}" + (f"\n{desc}" if desc else ""))
    if extra_context:
        context_parts.append(extra_context)
    if context_parts:
        lines.append("任务上下文:\n" + "\n".join(context_parts))
    if memories:
        lines.append("记忆 (共享层 + 你自己的私人层"
                     + (" + 本任务临时层" if task_id else "") + "):")
        for row in memories:
            lines.append(f"- [{row['layer']}] {row['title']}: "
                         f"{row['content']}")
    try:
        from app import blackboard as _bb
        bb_ctx = _bb.build_blackboard_context(tenant_id, visible_agent_id=agent_id)
        if bb_ctx:
            lines.append(bb_ctx)
    except Exception as exc:
        logger.warning("build_blackboard_context failed for tenant=%s: %s", tenant_id, exc)
    tier = adapter["response_tier"] if adapter else "realtime"
    return {
        "agent_id": agent_id,
        "name": agent["name"],
        "product": agent.get("product") or "",
        "role": agent.get("role") or "",
        "response_tier": tier,
        "response_tier_label": TIER_LABELS[tier],
        "capabilities": caps,
        "permissions": adapter["permissions"] if adapter else [],
        "memory_summary": adapter["memory_summary"] if adapter else "",
        "task_context": "\n".join(context_parts),
        "memory_ids": [r["memory_id"] for r in memories],
        "system_prompt": "\n\n".join(lines),
    }


def get_identity(tenant_id, agent_id):
    """Queryable identity: the stored row plus the assembled packet
    preview (what an API instance would be fed)."""
    adapter = get_adapter(tenant_id, agent_id)
    return {"adapter": adapter,
            "identity_packet": build_identity_packet(tenant_id, agent_id)}


def _public_run(row):
    return {
        "run_id": row["run_id"],
        "agent_id": row["agent_id"],
        "task_id": row["task_id"],
        "response_tier": row["response_tier"],
        "response_tier_label": TIER_LABELS.get(
            row["response_tier"], row["response_tier"]),
        "prompt": row["prompt"],
        "status": row["status"],
        "result": row["result"],
        "error": row["error"],
        "usage": loads_stored_json(row["usage"], {}),
        "cost_entry_id": row["cost_entry_id"],
        "cost_cents": row["cost_cents"],
        "identity_memory_ids": loads_stored_json(
            row["identity_memory_ids"], [], str),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "delivered_at": row["delivered_at"],
        "completed_at": row["completed_at"],
    }


def _ledger(tenant_id, task_id, event_type, agent_id, detail, run_id):
    """Result back into the task ledger chain (step 1). No task, no
    ledger row -- the run record itself is the record then."""
    if not task_id:
        return
    storage.record_ledger(
        tenant_id=tenant_id, task_id=task_id, event_type=event_type,
        actor="hub", recipient=agent_id, detail=detail,
        idempotency_key=f"adapter:{run_id}:{event_type}",
        created_at=_now_iso())


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _provider_call(base_url, model, secret, system_prompt, prompt,
                   max_tokens=DEFAULT_MAX_TOKENS):
    """One OpenAI-compatible chat completion. Split out so tests
    substitute a fake transport; the secret only ever rides the
    Authorization header of this one request."""
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = json.dumps({
        "model": model,
        "max_tokens": max_tokens,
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
        raw = resp.read(MAX_PROVIDER_RESPONSE_BYTES + 1)
        if len(raw) > MAX_PROVIDER_RESPONSE_BYTES:
            raise ValueError("provider response too large")
        return json.loads(raw.decode("utf-8"))


# Tests replace this; production uses the real provider call.
transport = _provider_call


def _resolve_key(tenant_id, agent_id, adapter):
    """Vault grant or named environment variable. Returns the value
    or None; the value is never logged or returned to callers."""
    if adapter["key_source"] == "env":
        name = adapter["env_var"] or ""
        if not name.startswith(ENV_KEY_PREFIX):
            return None  # legacy rows outside the whitelist: no read
        value = os.environ.get(name, "")
        return value or None
    try:
        return secret_vault.get_for_agent(
            tenant_id, agent_id, adapter["secret_name"], requester_tenant_id=tenant_id) or None
    except secret_vault.VaultError:
        return None


def _budget_block(tenant_id, agent_id, adapter):
    """Budget cap, checked before spending: the adapter's own cap
    (against Hub-measured burn) and the step-3 quota profile
    (measured + self-reported burn). Returns a reason or None."""
    entries = storage.list_cost_entries(
        tenant_id, agent_id=agent_id, limit=100000)
    measured = sum(e["amount_cents"] for e in entries
                   if e["tier"] in ("hub_measured", "hub_metered"))
    cap = adapter["budget_cap_cents"]
    if cap is not None and measured >= cap:
        return (f"预算封顶已达: Hub 实测已花 {measured} 分, "
                f"封顶 {cap} 分, 停调用")
    profiles = {p["agent_id"]: p
                for p in storage.list_cost_profiles(tenant_id)}
    quota = (profiles.get(agent_id) or {}).get("quota_cents")
    if quota is not None:
        burn = measured + sum(
            e["amount_cents"] for e in entries
            if e["tier"] == "self_reported")
        if burn >= quota:
            return (f"额度已用完: 已花 {burn} 分, 额度 {quota} 分, "
                    "停调用")
    return None


def _record_measured_cost(tenant_id, agent_id, task_id, adapter,
                          usage, run_id):
    """Hub-measured real numbers (step 3 tier): tokens from the
    provider response, cents from the owner-configured unit prices.
    No price configured = tokens recorded, amount 0, note says so --
    never an invented price."""
    def _tokens(value):
        # bool is an int subclass; negative usage must never offset
        # measured burn or slip past the budget cap.
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0:
            return None
        return value

    tokens_in = _tokens(usage.get("prompt_tokens"))
    tokens_out = _tokens(usage.get("completion_tokens"))
    price_in = adapter["price_in_cents_per_1k"]
    price_out = adapter["price_out_cents_per_1k"]
    missing = []
    if tokens_in is None:
        missing.append("输入 token 数")
    if tokens_out is None:
        missing.append("输出 token 数")
    if price_in is None:
        missing.append("输入单价")
    if price_out is None:
        missing.append("输出单价")
    amount = math.ceil(
        ((tokens_in or 0) * (price_in or 0)
         + (tokens_out or 0) * (price_out or 0)) / 1000)
    if missing:
        note = ("API 适配器调用 (缺" + "、".join(missing)
                + ", 缺项按 0 计, 金额不完整)")
    else:
        note = "API 适配器调用 (Hub 实测 token x 主人配的单价)"
    entry = storage.insert_cost_entry({
        "entry_id": str(uuid.uuid4()),
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "task_id": task_id,
        "tier": "hub_measured",
        "amount_cents": amount,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "model": adapter["model"],
        "note": f"{note} run={run_id}",
        "period": "",
        "reported_by_kind": "hub",
        "reported_by_agent_id": None,
        "created_at": _now_iso(),
    })
    return entry


def _fail_run(tenant_id, run, agent_id, task_id, error):
    now = _now_iso()
    updated = storage.update_adapter_run(tenant_id, run["run_id"], {
        "status": "failed", "error": error,
        "updated_at": now, "completed_at": now})
    _ledger(tenant_id, task_id, "adapter_failed", agent_id,
            {"run_id": run["run_id"], "error": error}, run["run_id"])
    return _public_run(updated)


_invoke_locks = {}
_invoke_locks_guard = threading.Lock()


def invoke(tenant_id, agent_id, body, *, idempotency_key=None):
    """Serialize per agent: budget check + provider call + cost
    record are one critical section. Durable job handlers may pass their
    stable job id so a retry can reuse an existing run instead of calling
    the provider again after an already completed side effect."""
    with _invoke_locks_guard:
        lock = _invoke_locks.setdefault(
            (tenant_id, agent_id), threading.Lock())
    with lock:
        return _invoke_locked(
            tenant_id, agent_id, body, idempotency_key=idempotency_key)


def _invoke_locked(tenant_id, agent_id, body, *, idempotency_key=None):
    """Owner-only (an API run spends the owner's money).

    near_realtime: synchronous, identity-fed, cost measured, result
    to the ledger. daily: batched for the digest, honestly not
    realtime. realtime: refused -- that agent is woken by push."""
    _agent_or_404(tenant_id, agent_id)
    if not isinstance(body, dict):
        raise AdapterError(400, "请求格式不对")
    prompt = _clean(body.get("prompt"), "任务内容", MAX_PROMPT_CHARS,
                    required=True)
    task_id = _clean(body.get("task_id"), "task_id", 128) or None
    if task_id:
        task = storage.get_task(task_id)
        if task is None or task["tenant_id"] != tenant_id:
            raise AdapterError(404, "任务不存在或不属于当前租户")
    extra = _clean(body.get("context"), "任务上下文", MAX_PROMPT_CHARS)
    max_tokens = body.get("max_tokens", DEFAULT_MAX_TOKENS)
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) \
            or not 1 <= max_tokens <= MAX_MAX_TOKENS:
        raise AdapterError(
            400, f"max_tokens 要是 1 到 {MAX_MAX_TOKENS} 的整数")

    # A durable job retry reuses one stable adapter run. Return an existing
    # run before any provider call; terminal replies/cost rows already use
    # this run_id as their idempotency key. Nonterminal rows are also not
    # re-executed: a crash in the provider-call window needs reconciliation,
    # not an unbounded risk of duplicate spend.
    if idempotency_key is not None:
        key = str(idempotency_key).strip()
        if not key or len(key) > 256:
            raise AdapterError(400, "invalid idempotency key")
        run_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"octopus-adapter-job:{tenant_id}:{key}"))
        existing_run = storage.get_adapter_run(tenant_id, run_id)
        if existing_run is not None:
            if (existing_run["agent_id"] != agent_id
                    or existing_run.get("task_id") != task_id
                    or existing_run.get("prompt") != prompt):
                raise AdapterError(409, "idempotency key reused for another run")
            return _public_run(existing_run)
    else:
        run_id = str(uuid.uuid4())

    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    if adapter is None:
        raise AdapterError(
            409, "这个成员还没配身份/响应等级, 先在 Agents 页给它定级")
    # Legacy rows written before the native guard: refuse here too,
    # so an old near_realtime/daily row can never answer in a native
    # product's name.
    _agent = storage.get_agent(agent_id, tenant_id) or {}
    if native_agents.is_native_product(_agent.get("product") or ""):
        label = native_agents.native_label(_agent.get("product"))
        raise AdapterError(
            409,
            f"{label} 是本体产品成员, API 适配器不代它执行。"
            "走官方 plugin/connector/MCP/runner 通道; "
            "API 模型请另建成员。")
    if not adapter["enabled"]:
        raise AdapterError(409, "这个成员的适配器已停用")
    if adapter["response_tier"] == "realtime":
        raise AdapterError(
            409, "这个成员是实时档, 有自己的进程, 走推送唤醒, "
                 "不走 API 适配器")
    packet = build_identity_packet(tenant_id, agent_id, task_id, extra)
    now = _now_iso()
    run = storage.insert_adapter_run({
        "run_id": run_id,
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "task_id": task_id,
        "response_tier": adapter["response_tier"],
        "prompt": prompt,
        "status": "batched" if adapter["response_tier"] == "daily"
                  else "running",
        "identity_memory_ids": packet["memory_ids"],
        "created_at": now,
        "updated_at": now,
    })
    if adapter["response_tier"] == "daily":
        _ledger(tenant_id, task_id, "adapter_batched", agent_id,
                {"run_id": run["run_id"],
                 "daily_batch_time": adapter["daily_batch_time"]},
                run["run_id"])
        out = _public_run(run)
        out["note"] = (
            f"日询档成员攒批处理, 每天 {adapter['daily_batch_time']} "
            "(UTC) 到点或手动一次性领取, 不是实时")
        out["identity_packet"] = packet
        return out
    if adapter["missing_config"]:
        return _fail_run(
            tenant_id, run, agent_id, task_id,
            "未配置: 缺" + "、".join(adapter["missing_config"])
            + ", 配好前不冒充这个成员执行")
    blocked = _budget_block(tenant_id, agent_id, adapter)
    if blocked:
        return _fail_run(tenant_id, run, agent_id, task_id, blocked)
    secret = _resolve_key(tenant_id, agent_id, adapter)
    if not secret:
        where = (f"环境变量 {adapter['env_var']}"
                 if adapter["key_source"] == "env"
                 else f"密钥库里授权给这个成员的 {adapter['secret_name']}")
        return _fail_run(
            tenant_id, run, agent_id, task_id,
            f"未配置密钥: {where} 没有值, 配好前不冒充这个成员执行")
    _ledger(tenant_id, task_id, "adapter_started", agent_id,
            {"run_id": run["run_id"], "model": adapter["model"],
             "provider": adapter["provider"]}, run["run_id"])
    try:
        reply = transport(adapter["base_url"], adapter["model"], secret,
                          packet["system_prompt"], prompt,
                          max_tokens=max_tokens)
        content = reply["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("empty content")
        usage = reply.get("usage") if isinstance(reply, dict) else None
    except Exception as exc:  # provider/network/shape: honest failure
        detail = f"{type(exc).__name__}: {exc}"
        # Redact before truncating: a secret straddling the cut
        # would otherwise leave a readable prefix behind.
        if secret:
            detail = detail.replace(secret, "***")
        detail = detail[:300]
        return _fail_run(tenant_id, run, agent_id, task_id,
                         "API 调用失败: " + detail)
    usage = usage if isinstance(usage, dict) else {}
    entry = _record_measured_cost(
        tenant_id, agent_id, task_id, adapter, usage, run["run_id"])
    now = _now_iso()
    run = storage.update_adapter_run(tenant_id, run["run_id"], {
        "status": "completed",
        "result": content,
        "usage": usage,
        "cost_entry_id": entry["entry_id"],
        "cost_cents": entry["amount_cents"],
        "updated_at": now, "completed_at": now,
    })
    _ledger(tenant_id, task_id, "adapter_completed", agent_id,
            {"run_id": run["run_id"], "model": adapter["model"],
             "cost_entry_id": entry["entry_id"],
             "cost_cents": entry["amount_cents"],
             "tokens_in": entry["tokens_in"],
             "tokens_out": entry["tokens_out"],
             "result_preview": content[:500]}, run["run_id"])
    return _public_run(run)


def list_runs(tenant_id, agent_id=None, status=None):
    return {"runs": [_public_run(r) for r in storage.list_adapter_runs(
        tenant_id, agent_id=agent_id, status=status)]}


def get_run(tenant_id, run_id):
    row = storage.get_adapter_run(tenant_id, run_id)
    if row is None:
        raise AdapterError(404, "运行记录不存在或不属于当前租户")
    return _public_run(row)


def digest(tenant_id, agent_id, now=None):
    """The batched digest for a daily-tier (web) agent: identity
    packet + one summary of every batched invocation, ready to paste
    into the web session. ``due`` says whether the daily time (UTC)
    has arrived; claiming is collect_digest, manual any time."""
    _agent_or_404(tenant_id, agent_id)
    adapter = _public_adapter(
        storage.get_agent_adapter(tenant_id, agent_id))
    runs = storage.list_adapter_runs(
        tenant_id, agent_id=agent_id, status="batched", limit=500)
    truncated = len(runs) >= 500
    runs.reverse()  # oldest first: the order they were queued
    public_runs = [_public_run(r) for r in runs]
    batch_time = adapter["daily_batch_time"] if adapter else None
    now_dt = now or datetime.now(timezone.utc)
    # Date-aware due: yesterday's batch is due this morning even
    # before today's batch time; only same-day batches wait.
    due = False
    if batch_time and public_runs:
        oldest = public_runs[0]["created_at"][:10]
        due = (oldest < now_dt.strftime("%Y-%m-%d")
               or now_dt.strftime("%H:%M") >= batch_time)
    elif batch_time:
        due = now_dt.strftime("%H:%M") >= batch_time
    summary_lines = [
        f"日询攒批摘要: {len(public_runs)} 条待处理"
        + (f", 每天 {batch_time} (UTC) 投递" if batch_time else "")
        + ("; 已到点" if due else "; 未到点, 可手动领取"),
    ]
    for i, r in enumerate(public_runs, 1):
        first = r["prompt"].strip().splitlines()[0][:120]
        summary_lines.append(
            f"{i}. [{r['created_at']}] {first} (run {r['run_id']})")
    return {
        "agent_id": agent_id,
        "response_tier": adapter["response_tier"] if adapter else "realtime",
        "response_tier_label": TIER_LABELS[
            adapter["response_tier"] if adapter else "realtime"],
        "daily_batch_time": batch_time,
        "due": due,
        "summary": "\n".join(summary_lines),
        "identity_packet": build_identity_packet(tenant_id, agent_id),
        "batched": public_runs,
        "truncated": truncated,
        "note": "日询档攒批, 不是实时; 领取后逐条回填结果",
    }


def collect_digest(tenant_id, agent_id):
    """Claim the batch once: batched -> delivered. A second claim
    returns empty, never the same batch twice."""
    _agent_or_404(tenant_id, agent_id)
    now = _now_iso()
    collected = []
    while True:  # claim until empty: no silent 100-row truncation
        rows = storage.list_adapter_runs(
            tenant_id, agent_id=agent_id, status="batched", limit=500)
        if not rows:
            break
        progressed = False
        for row in rows:
            updated = storage.claim_adapter_run(
                tenant_id, row["run_id"], now)
            if updated is not None:
                progressed = True
                collected.append(_public_run(updated))
                _ledger(tenant_id, row["task_id"], "adapter_delivered",
                        agent_id, {"run_id": row["run_id"]}, row["run_id"])
        if not progressed:
            break
    return {"agent_id": agent_id, "collected": collected,
            "claimed": len(collected)}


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
    if row["status"] == "batched":
        # Direct submit without collect still records delivery.
        _ledger(tenant_id, row["task_id"], "adapter_delivered",
                row["agent_id"], {"run_id": run_id}, run_id)
    updated = storage.complete_adapter_run(tenant_id, run_id, result, now)
    if updated is None:
        raise AdapterError(409, "这条运行已经有结果了")
    _ledger(tenant_id, row["task_id"], "adapter_completed",
            row["agent_id"],
            {"run_id": run_id, "via": "daily_batch",
             "result_preview": result[:500]}, run_id)
    return _public_run(updated)


# --- Event-driven auto-wake for near_realtime adapters ---------------------

_auto_wake_lock = threading.Lock()
_inflight_auto_wakes: set[tuple[str, str, str]] = set()


def _auto_wake_enabled() -> bool:
    raw = os.environ.get("AI_FLEET_ADAPTER_AUTO_WAKE", "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _post_adapter_reply(tenant_id, agent_id, task_id, text,
                        sender_agent_id=None, run_id=None):
    """Write a completed near_realtime adapter output back onto the task
    as a normal agent reply so single-chat and group-chat timelines show
    it immediately."""
    if not task_id or not text:
        return None
    task = storage.get_task(task_id)
    if not task or task["tenant_id"] != tenant_id:
        return None
    recipient_id = sender_agent_id if (
        sender_agent_id and sender_agent_id != agent_id
        and storage.get_agent(sender_agent_id, tenant_id=tenant_id)
    ) else None
    if not recipient_id:
        prior = sorted(bus.list_for_task(task_id), key=lambda m: m["created_at"])
        recipient_id = next(
            (m["sender_agent_id"] for m in reversed(prior)
             if m["sender_agent_id"] != agent_id
             and storage.get_agent(m["sender_agent_id"], tenant_id=tenant_id)),
            None,
        )
    if not recipient_id:
        if storage.get_agent("console", tenant_id=tenant_id):
            recipient_id = "console"
        else:
            recipient_id = agent_id
    return bus.send(
        tenant_id=tenant_id,
        sender_agent_id=agent_id,
        recipient_agent_id=recipient_id,
        task_id=task_id,
        event_type="reply",
        payload={"text": text},
        client_idempotency_key=f"adapter-reply:{run_id or uuid.uuid4().hex}",
        trace_id=task.get("trace_id"),
    )


def maybe_auto_invoke(
    tenant_id,
    agent_id,
    *,
    reason,
    prompt,
    task_id=None,
    sender_agent_id=None,
    context="",
    level="normal",
    sync=False,
):
    """Event entry point for official product runners and API auto-wake.

    An explicitly configured Codex-product agent is handled first by the
    official SDK/app-server runner (app.codex_runner); an explicitly
    configured Grok/Cursor agent by its official vendor runner
    (app.vendor_runners). Neither is also run through a chat-completions
    adapter. Otherwise this fires only for a configured near_realtime
    API model member. No path polls an inbox.
    """
    try:
        from app import codex_runner

        configured = codex_runner.is_configured_agent(tenant_id, agent_id)
    except Exception:
        # Fail closed: if Codex configuration cannot be determined, do
        # not impersonate the agent through a chat-completions adapter.
        logger.warning("codex runner configuration check failed", exc_info=True)
        return True
    if configured:
        # A configured Codex-product agent must not fall through to a
        # chat-completions adapter on duplicate events or enqueue errors.
        try:
            codex_runner.maybe_enqueue(
                tenant_id, agent_id, reason=reason, prompt=prompt,
                task_id=task_id, sender_agent_id=sender_agent_id,
                context=context, level=level,
            )
        except Exception:
            logger.warning("codex runner enqueue failed", exc_info=True)
        return True
    try:
        from app import vendor_runners

        vendor = vendor_runners.configured_vendor(tenant_id, agent_id)
    except Exception:
        # Fail closed only when a vendor runner is switched on: if its
        # configuration cannot be determined, do not impersonate the
        # agent through a chat-completions adapter.
        logger.warning("vendor runner configuration check failed",
                       exc_info=True)
        try:
            from app import vendor_runners as _vr

            if _vr.any_runner_enabled():
                return True
        except Exception:
            return True
        vendor = None
    if vendor:
        try:
            vendor_runners.maybe_enqueue(
                vendor, tenant_id, agent_id, reason=reason, prompt=prompt,
                task_id=task_id, sender_agent_id=sender_agent_id,
                context=context, level=level,
            )
        except Exception:
            logger.warning("%s runner enqueue failed", vendor,
                           exc_info=True)
        return True
    # Native product not handled by an official runner above
    # (ChatGPT/Grok Bot have no Hub wake path; Codex/Grok/Cursor
    # runners are explicit opt-in): never fall through to a
    # chat-completions adapter answering in the product's name.
    # Return True (handled) so callers do not retry another path;
    # the task stays visibly unexecuted until the product session
    # calls in or a runner is configured -- honest, not faked.
    _agent = storage.get_agent(agent_id, tenant_id) or {}
    if native_agents.is_native_product(_agent.get("product") or ""):
        logger.info(
            "native product agent %s not runner-configured; "
            "refusing API-adapter impersonation", agent_id)
        return True
    if not _auto_wake_enabled():
        return False
    if level == "notice":
        return False
    if sender_agent_id and sender_agent_id == agent_id:
        return False
    allowed_reasons = ["task_assigned", "group_mention", "message",
                       "group_collab"]
    if os.environ.get("AI_FLEET_AUTO_WAKE_UNMENTIONED", "0").strip().lower() in ("1", "true", "yes", "on"):
        allowed_reasons.append("group_message")
    if reason not in allowed_reasons:
        return False
    prompt_text = (prompt or "").strip()
    if not prompt_text:
        return False
    row = storage.get_agent_adapter(tenant_id, agent_id)
    if row is None or not row["enabled"] or row["response_tier"] != "near_realtime":
        return False
    adapter = _public_adapter(row)
    if adapter["missing_config"]:
        return False
    if not _resolve_key(tenant_id, agent_id, adapter):
        return False
    dedup_key = (tenant_id, agent_id, task_id or f"reason:{reason}")
    with _auto_wake_lock:
        if dedup_key in _inflight_auto_wakes:
            return False
        _inflight_auto_wakes.add(dedup_key)

    def _run():
        try:
            body = {
                "prompt": prompt_text[:MAX_PROMPT_CHARS],
                "task_id": task_id,
                "context": (context or "")[:MAX_TEXT_CHARS],
            }
            run = invoke(tenant_id, agent_id, body)
            if run.get("status") == "completed" and run.get("result") and task_id:
                _post_adapter_reply(
                    tenant_id, agent_id, task_id, run["result"],
                    sender_agent_id=sender_agent_id, run_id=run.get("run_id"),
                )
        except Exception as exc:  # never crash caller or background thread
            logger.warning(
                "auto_invoke failed tenant=%s agent=%s task=%s: %s",
                tenant_id, agent_id, task_id, exc,
            )
        finally:
            with _auto_wake_lock:
                _inflight_auto_wakes.discard(dedup_key)

    if sync:
        _run()
        return True
    # P2: durable queue instead of a fire-and-forget thread, so a Hub
    # restart/release does not lose the wake. The in-memory dedup set
    # above stays as the fast path; the queue's active-dedup index is
    # the durable one. Fall back to the legacy thread if the queue is
    # disabled or enqueue fails -- never drop the wake silently.
    try:
        from app import job_runner
        from app.storage import job_queue

        if job_runner.enabled():
            job_id = job_queue.enqueue(
                "adapter_auto_wake",
                {"tenant_id": tenant_id, "agent_id": agent_id,
                 "prompt": prompt_text, "task_id": task_id,
                 "sender_agent_id": sender_agent_id,
                 "context": context},
                dedup_key=f"adapter-wake:{tenant_id}:{agent_id}:"
                          f"{task_id or reason}")
            if job_id is None:
                with _auto_wake_lock:
                    _inflight_auto_wakes.discard(dedup_key)
                return False
            job_runner.start()
            with _auto_wake_lock:
                _inflight_auto_wakes.discard(dedup_key)
            return True
    except Exception as exc:
        logger.warning("job queue enqueue failed, thread fallback: %s", exc)
    t = threading.Thread(
        target=_run,
        name=f"adapter-wake-{agent_id}",
        daemon=True,
    )
    t.start()
    return True


def _auto_wake_job(payload):
    """job_runner handler for kind=adapter_auto_wake (P2). Raises on
    failure so the queue retries with backoff."""
    tenant_id = payload["tenant_id"]
    agent_id = payload["agent_id"]
    task_id = payload.get("task_id")
    body = {
        "prompt": (payload.get("prompt") or "")[:MAX_PROMPT_CHARS],
        "task_id": task_id,
        "context": (payload.get("context") or "")[:MAX_TEXT_CHARS],
    }
    run = invoke(
        tenant_id, agent_id, body,
        idempotency_key=payload.get("_octopus_job_id"),
    )
    if run.get("status") == "completed" and run.get("result") and task_id:
        _post_adapter_reply(
            tenant_id, agent_id, task_id, run["result"],
            sender_agent_id=payload.get("sender_agent_id"),
            run_id=run.get("run_id"),
        )
    elif run.get("status") not in ("completed", "batched"):
        raise RuntimeError(
            f"adapter run {run.get('run_id')} status={run.get('status')} "
            f"error={run.get('error')}")


def register_job_handlers():
    from app import job_runner

    job_runner.register("adapter_auto_wake", _auto_wake_job)
