"""Skillpedia 接入第一片: Hub 侧技能索引核心 (#wh7dgs).

一处配置 (AI_FLEET_SKILLPEDIA_INDEX_URL, 默认官方站静态 agent API) ->
索引拉取与本地文件缓存 (过期刷新, 离线用旧缓存) -> 关键词搜索 ->
按 slug 取技能全文 (缓存) -> agent 统一接口 (main.py 的 /skills/* 端点
与 mcp_server.py 的 search_skills/get_skill 工具).

只读文本: 索引与 SKILL.md 全文只当资料返回给 agent, Hub 不执行其中
任何内容。索引拉不到且无缓存时明确报错, 不编造条目。

完整性校验 (全文拉取与缓存命中都验, 验不过不服务、不入缓存):
索引条目带 sha256/hash 就按 hash 验 (真站语义: md 页脚
`<!-- skillpedia-api v1` 行之前是原文, 原文 = 页脚前字节减 1 个分隔
换行, sha256 与 bytes 都对原文计算; 兼容 hash 对整文件计算的索引),
同时带 bytes/size 就一并验长度; 没有 hash 时退而验 bytes/size 长度
(若有) 与 markdown 文本格式 (UTF-8、非空、无二进制控制字符)。
校验元数据本身畸形 (hash 不是合法 hex、长度不是非负整数) 直接拒绝,
不降级放行。拉取内容验不过按拉取失败处理: 有已验缓存则 stale 回退,
否则报错; 缓存内容验不过视为无缓存, 重新拉取。
"""
from __future__ import annotations

import hashlib
import hmac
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
_FOOTER_MARKER = b"<!-- skillpedia-api v1"
_HASH_ALGOS = ("sha256", "sha512", "sha1", "md5")


class SkillpediaUnavailable(Exception):
    """索引/全文拉不到且无可用缓存。"""


class SkillpediaIntegrityError(SkillpediaUnavailable):
    """全文与索引条目的 hash/长度/格式对不上, 拒绝服务。"""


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
    # sha256/hash/size 一并透出, agent 可拿返回全文自验完整性。
    view = {k: entry.get(k) for k in
            ("slug", "name", "description", "category", "tags", "risk", "url", "md",
             "bytes", "sha256", "hash", "size")}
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


def _declared_hash(entry: dict) -> tuple[str, str] | None:
    """索引条目声明的 (算法, hex 摘要); 没声明返回 None, 畸形直接拒绝。"""
    for key in ("sha256", "hash", "sha-256"):
        raw = entry.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        if not isinstance(raw, str):
            raise SkillpediaIntegrityError(
                f"skill {entry.get('slug')}: index {key} is not a string")
        value = raw.strip().lower()
        algo, sep, digest = value.partition(":")
        if sep:
            algo = algo.replace("-", "")
            if algo not in _HASH_ALGOS:
                raise SkillpediaIntegrityError(
                    f"skill {entry.get('slug')}: unsupported index hash algo {algo!r}")
        else:
            digest = value
            if key in ("sha256", "sha-256"):
                algo = "sha256"
            else:  # 裸 hash 按 hex 长度推断算法
                algo = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}.get(len(digest), "")
                if not algo:
                    raise SkillpediaIntegrityError(
                        f"skill {entry.get('slug')}: index hash has unknown length {len(digest)}")
        if len(digest) != hashlib.new(algo).digest_size * 2 or not re.fullmatch(r"[0-9a-f]+", digest):
            raise SkillpediaIntegrityError(
                f"skill {entry.get('slug')}: index {key} is not a valid {algo} hex digest")
        return algo, digest
    return None


def _declared_size(entry: dict) -> int | None:
    """索引条目声明的原文长度 (bytes 优先, 其次 size); 畸形直接拒绝。"""
    for key in ("bytes", "size"):
        raw = entry.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise SkillpediaIntegrityError(
                f"skill {entry.get('slug')}: index {key} is not an integer")
        try:
            size = int(raw)
        except ValueError:
            raise SkillpediaIntegrityError(
                f"skill {entry.get('slug')}: index {key} is not an integer: {raw!r}") from None
        if size < 0:
            raise SkillpediaIntegrityError(
                f"skill {entry.get('slug')}: index {key} is negative: {size}")
        return size
    return None


def _strip_footer(raw: bytes) -> bytes | None:
    """按真站页脚语义剥尾注: 原文 = 页脚行前字节减 1 个分隔换行。

    页脚标记须在行首; 正文里偶然出现的同名字符串不算页脚。无页脚返回 None。
    """
    end = len(raw)
    while True:
        idx = raw.rfind(_FOOTER_MARKER, 0, end)
        if idx < 0:
            return None
        if idx == 0 or raw[idx - 1:idx] == b"\n":
            prefix = raw[:idx]
            if prefix.endswith(b"\n"):
                prefix = prefix[:-1]
            return prefix
        end = idx


def _check_markdown(data: bytes, slug: object) -> None:
    """无 hash 时的格式关 (有 hash 时也过): 须为非空 UTF-8 markdown 文本。"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise SkillpediaIntegrityError(
            f"skill {slug}: content is not valid UTF-8 markdown text: {e}") from e
    if not text.strip():
        raise SkillpediaIntegrityError(f"skill {slug}: content is empty")
    if any(ord(c) < 0x20 and c not in "\t\n\r" or ord(c) == 0x7F for c in text):
        raise SkillpediaIntegrityError(
            f"skill {slug}: content contains binary control characters, not markdown text")


def _verify_skill_content(entry: dict, raw: bytes) -> bytes:
    """验全文完整性, 返回可服务/可入缓存的原文字节; 验不过抛 IntegrityError。

    有 hash: hash (及声明长度, 若有) 须与候选原文一致。候选先按页脚
    语义剥尾注的原文, 再整文件 (兼容 hash 对整文件计算的索引); 任一
    候选全部命中才放行, 篡改正文两候选都对不上, 必拒。
    无 hash: 验声明长度 (bytes/size, 若有) + markdown 文本格式。
    """
    slug = entry.get("slug")
    declared_hash = _declared_hash(entry)
    declared_size = _declared_size(entry)
    if declared_hash is None and declared_size is None:
        _check_markdown(raw, slug)
        return raw
    candidates: list[bytes] = []
    stripped = _strip_footer(raw)
    if stripped is not None:
        candidates.append(stripped)
    if not candidates or candidates[0] != raw:
        candidates.append(raw)
    for cand in candidates:
        if declared_size is not None and len(cand) != declared_size:
            continue
        if declared_hash is not None:
            algo, digest = declared_hash
            if not hmac.compare_digest(hashlib.new(algo, cand).hexdigest(), digest):
                continue
        _check_markdown(cand, slug)
        return cand
    expected = []
    if declared_hash is not None:
        expected.append(f"{declared_hash[0]}={declared_hash[1]}")
    if declared_size is not None:
        expected.append(f"bytes={declared_size}")
    raise SkillpediaIntegrityError(
        f"skill {slug}: content failed integrity check against index "
        f"({', '.join(expected)}); fetched {len(raw)} bytes, refusing tampered/truncated content")


def _integrity_view(entry: dict, content: bytes) -> dict:
    declared_hash = _declared_hash(entry)
    declared_size = _declared_size(entry)
    if declared_hash is not None:
        method = declared_hash[0] + ("+bytes" if declared_size is not None else "")
    elif declared_size is not None:
        method = "bytes+markdown-format"
    else:
        method = "markdown-format"
    return {"method": method, "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content)}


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
    # 缓存命中同样验: 验不过视为无缓存 (重拉, 且绝不拿它 stale 回退)。
    verified_cache: bytes | None = None
    if cached is not None:
        try:
            verified_cache = _verify_skill_content(entry, cached[0])
        except SkillpediaIntegrityError:
            verified_cache = None
    if verified_cache is not None and (now - cached[1]) < _ttl_seconds():
        content, stale = verified_cache, False
    else:
        try:
            # 先验后入缓存: 篡改/截断的拉取不写缓存、不服务。
            content = _verify_skill_content(entry, _fetch(_md_url(entry)))
        except (OSError, urllib.error.URLError, SkillpediaUnavailable) as e:
            if verified_cache is None:
                if isinstance(e, SkillpediaIntegrityError):
                    raise
                raise SkillpediaUnavailable(
                    f"cannot fetch skill {slug}: {e}") from e
            content, stale = verified_cache, True
        else:
            _write_cache(cache_file, content)
            stale = False
    return {
        "skill": _entry_view(entry),
        "content": content.decode("utf-8"),
        "integrity": _integrity_view(entry, content),
        "stale": stale,
        "index": status,
        "notice": doc.get("notice"),
    }
