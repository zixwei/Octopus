"""Skillpedia 一键安装记录: 一处配置, 全舰队生效 (作者生态第 3 件).

主人 在 Octopus 内点「装到全舰队 / 装到某 agent」-> Hub 在这里记一行
(tenant, agent, slug) 安装记录 (含安装当刻的 risk/stars/sha256 快照)
-> 各 agent 本体用 agent_connect skills-sync (或 MCP
list_installed_skills) 拉自己那份清单, 走既有 skills-install 路径把
已校验全文写进自己本地 custom-skills/<slug>/SKILL.md。Hub 只记
「装了什么」, 不执行技能内容, 也不替 agent 写它本机的文件。

星标快照只是声誉记录 (见 skillpedia.STARS_NOTICE), 不是安全背书;
危险等级 (risk=high/critical/severe) 的安装在端点层默认拦截, 主人
显式 acknowledge_risk 才落到这里, 且 ack 一并记下可审计。
"""
from __future__ import annotations

from datetime import datetime, timezone

from app import storage as db

_TABLE = """
CREATE TABLE IF NOT EXISTS skill_installs (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    risk TEXT NOT NULL DEFAULT '',
    stars INTEGER,
    sha256 TEXT NOT NULL DEFAULT '',
    bytes INTEGER NOT NULL DEFAULT 0,
    risk_acknowledged INTEGER NOT NULL DEFAULT 0,
    installed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_skill_installs_tenant_agent
    ON skill_installs (tenant_id, agent_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# 与 skillpedia.MAX_STARS 同一上限 (此处不 import skillpedia, 免耦合):
# 快照落库前再钳一次, 调用方就算绕过归一传进 10**30 也不会把
# SQLite INTEGER 写爆 OverflowError 变成 install 500。
_MAX_STARS = 1_000_000_000
_SQLITE_INT_MAX = 2**63 - 1


def _clamp_stars(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return min(value, _MAX_STARS)


def _clamp_bytes(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return min(value, _SQLITE_INT_MAX)


def _text(value: object) -> str:
    """落库文本只收字符串: list/dict 绑定 SQLite 直接 InterfaceError。"""
    return value if isinstance(value, str) else ""


def ensure_table(conn=None) -> None:
    if conn is not None:
        conn.executescript(_TABLE)
        return
    with db.connect() as c:
        c.executescript(_TABLE)
        c.commit()


def _view(row) -> dict:
    d = dict(row)
    d["risk_acknowledged"] = bool(d.get("risk_acknowledged"))
    return d


def record_install(tenant_id: str, agent_ids: list[str], skill: dict,
                   integrity: dict, risk_acknowledged: bool) -> list[dict]:
    """幂等记录安装: 重装同一技能只刷新快照与 updated_at, 不重复行。

    skill 是 skillpedia._entry_view 形状 (slug/name/risk/stars),
    integrity 是 get_skill 的完整性记录 (sha256/bytes)。调用方须先
    get_skill 验过全文再进来, 这里不碰网络、不执行内容。
    """
    now = _now()
    rows = []
    with db.connect() as conn:
        ensure_table(conn)
        for agent_id in agent_ids:
            conn.execute(
                "INSERT INTO skill_installs (tenant_id, agent_id, slug, name,"
                " risk, stars, sha256, bytes, risk_acknowledged,"
                " installed_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(tenant_id, agent_id, slug) DO UPDATE SET"
                " name=excluded.name, risk=excluded.risk,"
                " stars=excluded.stars, sha256=excluded.sha256,"
                " bytes=excluded.bytes,"
                " risk_acknowledged=excluded.risk_acknowledged,"
                " updated_at=excluded.updated_at",
                (tenant_id, agent_id, _text(skill.get("slug")),
                 _text(skill.get("name")),
                 _text(skill.get("risk")) or "unknown",
                 _clamp_stars(skill.get("stars")),
                 _text(integrity.get("sha256")),
                 _clamp_bytes(integrity.get("bytes")),
                 1 if risk_acknowledged else 0, now, now))
        conn.commit()
        for agent_id in agent_ids:
            row = conn.execute(
                "SELECT * FROM skill_installs WHERE tenant_id=? AND agent_id=?"
                " AND slug=?",
                (tenant_id, agent_id, _text(skill.get("slug")))).fetchone()
            if row is not None:
                rows.append(_view(row))
    return rows


def list_installs(tenant_id: str, agent_id: str | None = None) -> list[dict]:
    """租户内安装清单; agent_id 给定时只看该 agent 自己那份。"""
    with db.connect() as conn:
        ensure_table(conn)
        if agent_id:
            rows = conn.execute(
                "SELECT * FROM skill_installs WHERE tenant_id=? AND agent_id=?"
                " ORDER BY slug", (tenant_id, agent_id)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM skill_installs WHERE tenant_id=?"
                " ORDER BY agent_id, slug", (tenant_id,)).fetchall()
    return [_view(r) for r in rows]


def remove_install(tenant_id: str, slug: str,
                   agent_id: str | None = None) -> int:
    """卸装记录 (只删 Hub 记录; agent 本地文件由 skills-sync 提示清理,
    Hub 不远程删 agent 本机文件)。返回删掉的行数。"""
    with db.connect() as conn:
        ensure_table(conn)
        if agent_id:
            cur = conn.execute(
                "DELETE FROM skill_installs WHERE tenant_id=? AND agent_id=?"
                " AND slug=?", (tenant_id, agent_id, slug))
        else:
            cur = conn.execute(
                "DELETE FROM skill_installs WHERE tenant_id=? AND slug=?",
                (tenant_id, slug))
        conn.commit()
        return cur.rowcount
