"""Octopus 插件生态第一期骨架: 打包格式 + 全生命周期。

打包格式对齐 Codex `.codex-plugin/plugin.json` 的字段习惯, Octopus
插件包在包根放 `.octopus-plugin/plugin.json`, 一份 manifest 声明
skills / MCP 服务器 / 应用连接器 / 钩子。Hub 只校验并记录 manifest
与生命周期状态 (安装/启用/停用/卸载/版本/更新检查), 不执行包内
任何内容: 钩子第一期只声明不激活, MCP command 只登记不拉起,
manifest 里的 URL 一律不抓取 (防 SSRF)。跨格式导入与市场是第三期。

风险由系统推导, 不信 manifest 自报: 声明了钩子或 MCP 本地 command
即 high, 安装须主人显式 acknowledge_risk, 且装完默认停用, 启用是
独立动作; ack 按版本绑定, 换版本重装须重新 ack。降级默认拒绝,
显式 allow_downgrade 才放行。未知顶层字段忽略但存档并回 warnings,
为 Codex 未来字段留兼容 (只解释白名单字段)。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from app import storage as db

_TABLE = """
CREATE TABLE IF NOT EXISTS plugin_installs (
    tenant_id TEXT NOT NULL,
    plugin_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    risk TEXT NOT NULL DEFAULT 'low',
    risk_acknowledged INTEGER NOT NULL DEFAULT 0,
    risk_ack_version TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    installed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, plugin_id)
);
CREATE INDEX IF NOT EXISTS idx_plugin_installs_tenant
    ON plugin_installs (tenant_id);
"""

MAX_MANIFEST_BYTES = 64 * 1024
_KNOWN_FIELDS = {
    "name", "version", "description", "author", "homepage",
    "repository", "license", "keywords", "skills", "mcpServers",
    "apps", "connectors", "hooks", "interface",
}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_HOOK_EVENTS = {
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "Stop", "SubagentStop",
}
_AUTH_TYPES = {"oauth", "api_key", "none"}


class PluginError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _semver_key(version: str) -> tuple:
    m = _SEMVER.match(version or "")
    if not m:
        raise PluginError(400, f"invalid semver version: {version!r}")
    core = tuple(int(m.group(i)) for i in (1, 2, 3))
    pre = m.group(4)
    return core + ((1, ()) if pre is None else (0, tuple(pre.split("."))))


def _text(value, field: str, cap: int = 500) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > cap:
        raise PluginError(400, f"manifest.{field} must be a string <={cap}")
    return value


def _safe_rel_path(value, field: str) -> str:
    p = _text(value, field, 300)
    if (not p or p.startswith(("/", "\\", "~")) or ".." in p.split("/")
            or "\\" in p or "\x00" in p or re.match(r"^[A-Za-z]:", p)):
        raise PluginError(400, f"manifest.{field} path not allowed: {p!r}")
    return p


def validate_manifest(manifest) -> dict:
    """校验并归一 manifest; 返回 {manifest, risk, warnings, sha256}。

    fail-closed: 类型不对、路径穿越、env 带值、钩子事件不在白名单
    一律 400。未知顶层字段不拒绝 (兼容 Codex 新字段), 记 warnings。
    """
    if not isinstance(manifest, dict):
        raise PluginError(400, "manifest must be an object")
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    if len(raw.encode()) > MAX_MANIFEST_BYTES:
        raise PluginError(400, "manifest too large")
    warnings = [f"unknown field ignored: {k}"
                for k in sorted(manifest) if k not in _KNOWN_FIELDS]

    name = _text(manifest.get("name"), "name", 64)
    if not _SLUG.match(name):
        raise PluginError(400, "manifest.name must be a slug")
    version = _text(manifest.get("version"), "version", 64)
    _semver_key(version)

    author = manifest.get("author") or {}
    if not isinstance(author, dict):
        raise PluginError(400, "manifest.author must be an object")
    skills = manifest.get("skills") or []
    if not isinstance(skills, list) or len(skills) > 100:
        raise PluginError(400, "manifest.skills must be a list <=100")
    skills = [_safe_rel_path(s, "skills[]") for s in skills]

    mcp = manifest.get("mcpServers") or {}
    if not isinstance(mcp, dict) or len(mcp) > 20:
        raise PluginError(400, "manifest.mcpServers must be an object <=20")
    has_command = False
    for srv_name, srv in mcp.items():
        if not _SLUG.match(str(srv_name)) or not isinstance(srv, dict):
            raise PluginError(400, f"mcpServers.{srv_name} invalid")
        if "command" in srv:
            has_command = True
            _text(srv.get("command"), f"mcpServers.{srv_name}.command", 300)
            args = srv.get("args") or []
            if not isinstance(args, list) or not all(
                    isinstance(a, str) and len(a) <= 300 for a in args):
                raise PluginError(400, f"mcpServers.{srv_name}.args invalid")
        elif "url" in srv:
            url = _text(srv.get("url"), f"mcpServers.{srv_name}.url", 500)
            if not url.startswith("https://"):
                raise PluginError(400, "mcpServers url must be https")
        else:
            raise PluginError(
                400, f"mcpServers.{srv_name} needs command or url")
        env = srv.get("env") or []
        if not isinstance(env, list) or not all(
                isinstance(e, str) and _ENV_NAME.match(e) for e in env):
            raise PluginError(
                400, "mcpServers env: names only, never values")

    connectors = manifest.get("connectors", manifest.get("apps")) or []
    if not isinstance(connectors, list) or len(connectors) > 50:
        raise PluginError(400, "manifest.connectors must be a list <=50")
    for c in connectors:
        if not isinstance(c, dict) or not _SLUG.match(str(c.get("id", ""))):
            raise PluginError(400, "connector needs slug id")
        if c.get("auth", "none") not in _AUTH_TYPES:
            raise PluginError(400, "connector auth must be oauth/api_key/none")
        if any(k in c for k in ("api_key", "token", "secret", "password")):
            raise PluginError(400, "connector must not carry credentials")

    hooks = manifest.get("hooks") or {}
    if not isinstance(hooks, dict):
        raise PluginError(400, "manifest.hooks must be an object")
    for event, entries in hooks.items():
        if event not in _HOOK_EVENTS:
            raise PluginError(400, f"unknown hook event: {event}")
        if not isinstance(entries, list) or not all(
                isinstance(e, dict) and isinstance(e.get("command"), str)
                for e in entries):
            raise PluginError(400, f"hooks.{event} entries need command")

    interface = manifest.get("interface") or {}
    if not isinstance(interface, dict):
        raise PluginError(400, "manifest.interface must be an object")

    risk = "high" if (hooks or has_command) else "low"
    normalized = dict(manifest)
    normalized["skills"] = skills
    return {"manifest": normalized, "risk": risk, "warnings": warnings,
            "sha256": hashlib.sha256(raw.encode()).hexdigest()}


def ensure_table(conn=None) -> None:
    if conn is not None:
        conn.executescript(_TABLE)
        return
    with db.connect() as c:
        c.executescript(_TABLE)
        c.commit()


def _view(row) -> dict:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    d["risk_acknowledged"] = bool(d.get("risk_acknowledged"))
    d["manifest"] = json.loads(d.pop("manifest_json"))
    return d


def _get(conn, tenant_id: str, plugin_id: str):
    return conn.execute(
        "SELECT * FROM plugin_installs WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id)).fetchone()


def install(tenant_id: str, manifest, *, acknowledge_risk: bool = False,
            allow_downgrade: bool = False, source: str = "") -> dict:
    """安装/升级插件记录。幂等: 同版本重装只刷新 manifest 快照。

    high 风险须 acknowledge_risk 且按版本绑定; 装完默认停用
    (已启用的同插件升级保持启用, 但 high 新版本未 ack 直接拒绝)。
    """
    checked = validate_manifest(manifest)
    m = checked["manifest"]
    now = _now()
    with db.connect() as conn:
        ensure_table(conn)
        old = _get(conn, tenant_id, m["name"])
        if old is not None and not allow_downgrade and (
                _semver_key(m["version"]) < _semver_key(old["version"])):
            raise PluginError(
                409, f"downgrade {old['version']} -> {m['version']} "
                     "refused; pass allow_downgrade=true to force")
        ack = bool(acknowledge_risk) or (
            old is not None and bool(old["risk_acknowledged"])
            and old["risk_ack_version"] == m["version"])
        if checked["risk"] == "high" and not ack:
            raise PluginError(
                403, "plugin declares hooks or local MCP command "
                     "(high risk); acknowledge_risk=true required")
        enabled = int(old["enabled"]) if old is not None else 0
        conn.execute(
            "INSERT INTO plugin_installs (tenant_id, plugin_id, name,"
            " version, manifest_json, manifest_sha256, enabled, risk,"
            " risk_acknowledged, risk_ack_version, source, installed_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(tenant_id, plugin_id) DO UPDATE SET"
            " name=excluded.name, version=excluded.version,"
            " manifest_json=excluded.manifest_json,"
            " manifest_sha256=excluded.manifest_sha256,"
            " risk=excluded.risk,"
            " risk_acknowledged=excluded.risk_acknowledged,"
            " risk_ack_version=excluded.risk_ack_version,"
            " source=excluded.source, updated_at=excluded.updated_at",
            (tenant_id, m["name"], m["name"], m["version"],
             json.dumps(m, ensure_ascii=False, sort_keys=True),
             checked["sha256"], enabled, checked["risk"],
             1 if ack else 0, m["version"] if ack else "",
             source[:200] if isinstance(source, str) else "", now, now))
        conn.commit()
        row = _get(conn, tenant_id, m["name"])
    view = _view(row)
    view["warnings"] = checked["warnings"]
    return view


def list_plugins(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        ensure_table(conn)
        rows = conn.execute(
            "SELECT * FROM plugin_installs WHERE tenant_id=?"
            " ORDER BY plugin_id", (tenant_id,)).fetchall()
    return [_view(r) for r in rows]


def set_enabled(tenant_id: str, plugin_id: str, enabled: bool) -> dict:
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "UPDATE plugin_installs SET enabled=?, updated_at=?"
            " WHERE tenant_id=? AND plugin_id=?",
            (1 if enabled else 0, _now(), tenant_id, plugin_id))
        conn.commit()
        if cur.rowcount == 0:
            raise PluginError(404, f"plugin not installed: {plugin_id}")
        return _view(_get(conn, tenant_id, plugin_id))


def uninstall(tenant_id: str, plugin_id: str) -> dict:
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "DELETE FROM plugin_installs WHERE tenant_id=? AND plugin_id=?",
            (tenant_id, plugin_id))
        conn.commit()
        if cur.rowcount == 0:
            raise PluginError(404, f"plugin not installed: {plugin_id}")
    return {"plugin_id": plugin_id, "uninstalled": True}


def update_check(tenant_id: str, plugin_id: str,
                 latest_version: str) -> dict:
    """更新检查 (advisory): 第一期无市场数据源, latest_version 由
    调用方提供, 结果只作提示不驱动自动更新; 市场三层在第三期。"""
    _semver_key(latest_version)
    with db.connect() as conn:
        ensure_table(conn)
        row = _get(conn, tenant_id, plugin_id)
    if row is None:
        raise PluginError(404, f"plugin not installed: {plugin_id}")
    return {
        "plugin_id": plugin_id,
        "installed_version": row["version"],
        "latest_version": latest_version,
        "update_available": _semver_key(latest_version)
        > _semver_key(row["version"]),
        "advisory": True,
    }
