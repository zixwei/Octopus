"""Skillpedia 接入第一片: Hub 侧技能索引核心 (#wh7dgs).

一处配置 (AI_FLEET_SKILLPEDIA_INDEX_URL, 默认官方站静态 agent API) ->
索引拉取与本地文件缓存 (过期刷新, 离线用旧缓存) -> 关键词搜索 ->
按 slug 取技能全文 (缓存) -> agent 统一接口 (main.py 的 /skills/* 端点
与 mcp_server.py 的 search_skills/get_skill 工具).

只读文本: 索引与 SKILL.md 全文只当资料返回给 agent, Hub 不执行其中
任何内容。索引拉不到且无缓存时明确报错, 不编造条目。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config

DEFAULT_INDEX_URL = "https://zixwei.github.io/Skillpedia/api/index.json"
INDEX_SCHEMA = "skillpedia-index/1"
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class SkillpediaUnavailable(Exception):
    """索引/全文拉不到且无可用缓存。"""


class SkillNotFound(Exception):
    """索引里没有这个 slug。"""


def index_url() -> str:
    return os.environ.get("AI_FLEET_SKILLPEDIA_INDEX_URL", "").strip() or DEFAULT_INDEX_URL


def _ttl_seconds() -> int:
    raw = os.environ.get("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "").strip()
    if not raw:
        return 3600
    try:
        return max(0, int(raw))
    except ValueError:
        return 3600


def cache_dir() -> Path:
    raw = os.environ.get("AI_FLEET_SKILLPEDIA_CACHE_DIR", "").strip()
    if raw:
        return Path(raw)
    db = config.DATABASE_PATH
    base = Path(db).expanduser().parent if db and db != ":memory:" else Path.cwd()
    return base / "skillpedia-cache"


def _fetch(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "octopus-hub/skillpedia"})
    # 尊重系统代理设置 (部分网络出口只能走代理); 无代理环境直连。
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _read_cache(path: Path) -> tuple[bytes, float] | None:
    try:
        return path.read_bytes(), path.stat().st_mtime
    except OSError:
        return None


def _write_cache(path: Path, data: bytes) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        pass  # 缓存写失败不阻塞本次返回


def _parse_index(data: bytes) -> dict:
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise SkillpediaUnavailable(f"skillpedia index is not valid JSON: {e}") from e
    if not isinstance(doc, dict) or doc.get("schema") != INDEX_SCHEMA:
        raise SkillpediaUnavailable(
            f"skillpedia index schema mismatch: {doc.get('schema') if isinstance(doc, dict) else type(doc).__name__!r}")
    skills = doc.get("skills")
    if not isinstance(skills, list):
        raise SkillpediaUnavailable("skillpedia index has no skills list")
    return doc


def load_index(force_refresh: bool = False) -> tuple[dict, dict]:
    """返回 (索引文档, 状态)。状态含 stale/count/generated_at/fetched_at。"""
    url = index_url()
    cache_file = cache_dir() / "index.json"
    cached = _read_cache(cache_file)
    now = time.time()
    fresh = cached is not None and (now - cached[1]) < _ttl_seconds()
    if cached is not None and fresh and not force_refresh:
        doc = _parse_index(cached[0])
        return doc, _status(doc, fetched_at=cached[1], stale=False)
    try:
        data = _fetch(url)
        doc = _parse_index(data)
    except (OSError, urllib.error.URLError, SkillpediaUnavailable) as e:
        if cached is not None:
            doc = _parse_index(cached[0])
            return doc, _status(doc, fetched_at=cached[1], stale=True,
                                error=f"refresh failed, serving cache: {e}")
        raise SkillpediaUnavailable(f"cannot fetch skillpedia index {url}: {e}") from e
    _write_cache(cache_file, data)
    return doc, _status(doc, fetched_at=now, stale=False)


def _status(doc: dict, fetched_at: float, stale: bool, error: str | None = None) -> dict:
    out = {
        "index_url": index_url(),
        "count": len(doc.get("skills", [])),
        "generated_at": doc.get("generatedAt"),
        "commit": doc.get("commit"),
        "fetched_at": fetched_at,
        "stale": stale,
    }
    if error:
        out["error"] = error
    return out


def _entry_view(entry: dict, score: int | None = None) -> dict:
    view = {k: entry.get(k) for k in
            ("slug", "name", "description", "category", "tags", "risk", "url", "md", "bytes")}
    if score is not None:
        view["score"] = score
    return view


def search(query: str = "", category: str | None = None, limit: int = 20) -> dict:
    doc, status = load_index()
    limit = max(1, min(int(limit), 100))
    terms = [t for t in re.split(r"\s+", query.strip().lower()) if t]
    scored: list[tuple[int, dict]] = []
    for entry in doc["skills"]:
        if not isinstance(entry, dict):
            continue
        cat = str(entry.get("category") or "")
        if category and cat.lower() != category.strip().lower():
            continue
        if not terms:
            scored.append((0, entry))
            continue
        slug = str(entry.get("slug") or "").lower()
        name = str(entry.get("name") or "").lower()
        desc = str(entry.get("description") or "").lower()
        tags = " ".join(str(t).lower() for t in entry.get("tags") or [])
        score = 0
        for term in terms:
            if term == slug or term == name:
                score += 100
            elif term in slug or term in name:
                score += 40
            if term in cat.lower():
                score += 15
            if term in tags:
                score += 10
            if term in desc:
                score += 5
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda p: (-p[0], str(p[1].get("slug") or "")))
    return {
        "query": query,
        "category": category,
        "total": len(scored),
        "results": [_entry_view(e, s) for s, e in scored[:limit]],
        "index": status,
    }


def _md_url(entry: dict) -> str:
    """全文地址: 优先索引给的 md, 但只允许与索引同源, 防 SSRF 跳转。"""
    base = urllib.parse.urlparse(index_url())
    md = str(entry.get("md") or "").strip()
    if md:
        parsed = urllib.parse.urlparse(md)
        if parsed.scheme in ("http", "https") and parsed.netloc == base.netloc:
            return md
        raise SkillpediaUnavailable(f"skill md url off-origin, refused: {md}")
    slug = str(entry.get("slug") or "")
    root = index_url().rsplit("/api/index.json", 1)[0]
    return f"{root}/api/skills/{urllib.parse.quote(slug)}.md"


def get_skill(slug: str) -> dict:
    if not _SLUG_RE.match(slug or ""):
        raise SkillNotFound(f"invalid skill slug: {slug!r}")
    doc, status = load_index()
    entry = next((e for e in doc["skills"]
                  if isinstance(e, dict) and e.get("slug") == slug), None)
    if entry is None:
        raise SkillNotFound(f"skill not in index: {slug}")
    cache_file = cache_dir() / "skills" / f"{slug}.md"
    cached = _read_cache(cache_file)
    now = time.time()
    if cached is not None and (now - cached[1]) < _ttl_seconds():
        content, stale = cached[0], False
    else:
        try:
            content = _fetch(_md_url(entry))
            _write_cache(cache_file, content)
            stale = False
        except (OSError, urllib.error.URLError, SkillpediaUnavailable) as e:
            if cached is None:
                raise SkillpediaUnavailable(
                    f"cannot fetch skill {slug}: {e}") from e
            content, stale = cached[0], True
    return {
        "skill": _entry_view(entry),
        "content": content.decode("utf-8", errors="replace"),
        "stale": stale,
        "index": status,
        "notice": doc.get("notice"),
    }
