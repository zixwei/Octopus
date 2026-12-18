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
import tempfile
import threading
import unicodedata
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
    """索引查新间隔: 默认 60 秒 (Skillpedia 不断收录, 要实时); env 可覆盖。"""
    raw = os.environ.get("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "").strip()
    if not raw:
        return 60
    try:
        return max(0, int(raw))
    except ValueError:
        return 60


def _skill_ttl_seconds() -> int:
    raw = os.environ.get("AI_FLEET_SKILLPEDIA_TTL_SECONDS", "").strip()
    if raw:
        return _ttl_seconds()
    return 3600


def cache_dir() -> Path:
    raw = os.environ.get("AI_FLEET_SKILLPEDIA_CACHE_DIR", "").strip()
    if raw:
        return Path(raw)
    db = config.DATABASE_PATH
    base = Path(db).expanduser().parent if db and db != ":memory:" else Path.cwd()
    return base / "skillpedia-cache"


def _fetch(url: str, timeout: float = 30.0) -> bytes:
    data, _headers, _not_modified = _fetch_full(url, timeout=timeout)
    return data


def _fetch_full(url: str, timeout: float = 30.0, etag: str | None = None,
                last_modified: str | None = None) -> tuple[bytes, dict, bool]:
    """条件请求: 带 ETag/Last-Modified 时服务端无变化回 304, 省整份索引流量。

    返回 (正文, 响应头小写 dict, 是否 304 未变化)。
    """
    headers = {"User-Agent": "octopus-hub/skillpedia",
               "Accept-Encoding": "gzip"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = urllib.request.Request(url, headers=headers)
    # 尊重系统代理设置 (部分网络出口只能走代理); 无代理环境直连。
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return b"", {}, True
        raise
    if resp_headers.get("content-encoding", "").lower() == "gzip":
        import gzip
        data = gzip.decompress(data)
    return data, resp_headers, False


def _read_cache(path: Path) -> tuple[bytes, float] | None:
    try:
        return path.read_bytes(), path.stat().st_mtime
    except OSError:
        return None


def _atomic_write(path: Path, data: bytes) -> None:
    """唯一 tmp 名原子写: 并发写同一缓存不共用 tmp, 不互相写坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent,
                                    prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _write_cache(path: Path, data: bytes) -> None:
    try:
        _atomic_write(path, data)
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


def _usable_cached_index(cache_file: Path) -> tuple[dict, tuple[bytes, float]] | None:
    """读缓存索引; 缺失或坏缓存 (写坏/截断/非 JSON) 一律视为无缓存。

    坏缓存不服务、不拿来 stale 回退, 调用方走无条件重拉自愈并覆盖。
    """
    cached = _read_cache(cache_file)
    if cached is None:
        return None
    try:
        return _parse_index(cached[0]), cached
    except SkillpediaUnavailable:
        return None


def _meta_file() -> Path:
    return cache_dir() / "index.meta.json"


def _read_meta() -> dict:
    try:
        doc = json.loads(_meta_file().read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(meta: dict) -> None:
    try:
        _atomic_write(_meta_file(), json.dumps(meta).encode("utf-8"))
    except OSError:
        pass


_refresh_lock = threading.Lock()
# 串行化整次刷新: 并发 refresh 不交错 fetch/写缓存/meta。
_refresh_exec_lock = threading.Lock()
_refresh_state: dict = {"refreshing": False, "checked_at": None,
                        "error": None, "updated": None}


def _do_refresh_with_doc() -> tuple[dict, dict]:
    """同步条件查新一次, 返回 (索引文档, 状态)。

    无变化 304 只更新 checked_at; 失败保留旧索引; 无可用缓存且失败
    抛 Unavailable。坏缓存视为无缓存: 不带 ETag 无条件重拉自愈;
    服务端仍回 304 (无缓存却 304) 时无条件重拉一次。文档直接返回
    调用方, 不靠读回缓存文件 (缓存写失败也不丢本次结果)。
    """
    with _refresh_exec_lock:
        return _do_refresh_locked()


def _do_refresh_locked() -> tuple[dict, dict]:
    url = index_url()
    cache_file = cache_dir() / "index.json"
    usable = _usable_cached_index(cache_file)
    cached_doc, cached = usable if usable is not None else (None, None)
    meta = _read_meta() if usable is not None else {}
    now = time.time()
    with _refresh_lock:
        _refresh_state.update(refreshing=True)
    try:
        data, headers, not_modified = _fetch_full(
            url, etag=meta.get("etag"), last_modified=meta.get("last_modified"))
        if not_modified and cached is None:
            # 无缓存却 304: 没有可服务的旧索引, 无条件重拉整份。
            data, headers, not_modified = _fetch_full(url)
            if not_modified:
                raise SkillpediaUnavailable(
                    "skillpedia index returned 304 with no usable cache")
        if not_modified:
            meta["checked_at"] = now
            _write_meta(meta)
            try:
                os.utime(cache_file, (now, now))
            except OSError:
                pass
            status = _status(cached_doc, fetched_at=cached[1], stale=False)
            status.update(updated=False, unchanged=True, checked_at=now)
            _refresh_state.update(checked_at=now, error=None, updated=False)
            return cached_doc, status
        doc = _parse_index(data)
    except (OSError, urllib.error.URLError, SkillpediaUnavailable) as e:
        _refresh_state.update(checked_at=now, error=str(e))
        if cached_doc is not None:
            status = _status(cached_doc, fetched_at=cached[1], stale=True,
                             error=f"refresh failed, serving cache: {e}")
            status.update(updated=False, unchanged=False, checked_at=now)
            return cached_doc, status
        raise SkillpediaUnavailable(f"cannot fetch skillpedia index {url}: {e}") from e
    finally:
        with _refresh_lock:
            _refresh_state.update(refreshing=False)
    changed = cached is None or cached[0] != data
    _write_cache(cache_file, data)
    _write_meta({"etag": headers.get("etag"),
                 "last_modified": headers.get("last-modified"),
                 "checked_at": now, "fetched_at": now})
    status = _status(doc, fetched_at=now, stale=False)
    status.update(updated=changed, unchanged=not changed, checked_at=now)
    _refresh_state.update(checked_at=now, error=None, updated=changed)
    return doc, status


def _do_refresh() -> dict:
    return _do_refresh_with_doc()[1]


def refresh_index() -> dict:
    """手动/打开页面查新 (同步, 条件请求省流量)。"""
    return _do_refresh()


def _trigger_background_refresh() -> None:
    with _refresh_lock:
        if _refresh_state["refreshing"]:
            return
        _refresh_state["refreshing"] = True

    def run() -> None:
        try:
            _do_refresh()
        except SkillpediaUnavailable:
            pass  # 已记 error; 旧索引继续服务

    threading.Thread(target=run, daemon=True,
                     name="skillpedia-refresh").start()


def load_index(force_refresh: bool = False) -> tuple[dict, dict]:
    """返回 (索引文档, 状态)。有缓存且过期时后台查新, 不打断搜索。"""
    cache_file = cache_dir() / "index.json"
    usable = _usable_cached_index(cache_file)
    now = time.time()
    if usable is not None and not force_refresh:
        doc, cached = usable
        fresh = (now - cached[1]) < _ttl_seconds()
        if not fresh:
            _trigger_background_refresh()
        status = _status(doc, fetched_at=cached[1],
                         stale=bool(_refresh_state.get("error")) and not fresh,
                         error=(f"refresh failed, serving cache: "
                                f"{_refresh_state['error']}")
                         if _refresh_state.get("error") and not fresh else None)
        return doc, status
    # 无缓存/坏缓存/强制刷新: 文档由刷新直接返回, 不读回缓存文件
    # (缓存写失败时读回为空, 旧写法在此 TypeError 冒成 500)。
    doc, status = _do_refresh_with_doc()
    return doc, status


def _status(doc: dict, fetched_at: float, stale: bool, error: str | None = None) -> dict:
    out = {
        "index_url": index_url(),
        "count": len(doc.get("skills", [])),
        "generated_at": doc.get("generatedAt"),
        "commit": doc.get("commit"),
        "fetched_at": fetched_at,
        "checked_at": _refresh_state.get("checked_at") or _read_meta().get("checked_at"),
        "refreshing": bool(_refresh_state.get("refreshing")),
        "stale": stale,
    }
    if error:
        out["error"] = error
    return out


# 星标是声誉信号, 不是安全信号: 星多只说明用的人多/受欢迎, 不代表
# 技能安全, 更不能替代风险分级与全文核对。搜索/全文/安装响应一律带
# 这句, UI 与 agent 都须原样呈现, 不许拿星标给危险技能背书。
STARS_NOTICE = ("Stars are a reputation signal, not a safety signal: "
                "a high star count never overrides the risk grade or "
                "a review of the full text. "
                "星标是声誉, 不是安全信号, 不能替代风险分级与全文核对。")

# 危险等级: 安装默认拦截, 主人显式确认 (acknowledge_risk) 才放行。
DANGEROUS_RISKS = ("high", "critical", "severe")

# 星标上限: 索引是外部数据, stars=10**30 这类畸形大数写进 SQLite
# INTEGER 直接 OverflowError 把 install 打成 500。钳到一个远超真实
# 星标量级、又稳在 int64 内的上限, 声誉展示不受影响。
MAX_STARS = 1_000_000_000


SAFE_RISKS = ("low", "medium", "moderate")


def is_dangerous_risk(risk: object) -> bool:
    """危险判定 default-deny: 只有明确分类为安全 (low/medium/
    moderate) 才非危险; 其余一律按危险处理须 acknowledge_risk。

    unreviewed/unknown/high-risk/high_risk/dangerous/高风险 及全角,
    同形字, 零宽等变体都不是明确安全分类, 归一化 (NFKC + 去
    控制/零宽 + casefold) 后不在安全表即危险, 不给变体绕过。
    非字符串 / 空 risk 同样危险。
    """
    if not isinstance(risk, str) or not risk.strip():
        return True
    norm = unicodedata.normalize("NFKC", risk)
    norm = "".join(ch for ch in norm
                   if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))
    return norm.strip().casefold() not in SAFE_RISKS


def _risk_view(entry: dict) -> str:
    """risk 透出形状: 合法字符串原样, 缺失/非字符串统一 "unknown"。

    原样透出 list/dict 会让安装记录写 SQLite 时绑定失败 (500),
    也让 UI/agent 拿到没法展示的形状; dangerous 仍按原始值判定
    (见 is_dangerous_risk), "unknown" 只是展示名, 不是安全背书。
    """
    raw = entry.get("risk")
    return raw if isinstance(raw, str) and raw.strip() else "unknown"


def _stars_of(entry: dict) -> int | None:
    """星标数归一: 索引带 stars/star_count/stargazers_count 才有值。

    现行线上索引还没有星标字段, 一律返回 None (未知), 绝不编造 0 冒充
    没人标星; 畸形值 (负数/非整数/bool) 同样按未知处理, 不让坏数据
    冒充声誉。Skillpedia 索引加上星标后这里自动透出, 无需改配置。
    """
    for key in ("stars", "star_count", "stargazers_count"):
        raw = entry.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            continue  # 首个键畸形不放弃, 后续键可能有合法值
        return min(raw, MAX_STARS)
    return None


def _tags_of(entry: dict) -> list[str]:
    """tags 归一一次, 评分与视图共用: 只认 list 里的字符串项。

    索引条目 tags 为 int/bool/float 时直接迭代会 TypeError, 一条畸形
    条目打挂全索引带关键词搜索 (500); 字符串 tags 迭代成单字同样错。
    非 list 一律按无标签, list 内非字符串项丢弃。
    """
    raw = entry.get("tags")
    if not isinstance(raw, list):
        return []
    return [t for t in raw if isinstance(t, str)]


def _entry_view(entry: dict, score: int | None = None) -> dict:
    # sha256/hash/size 一并透出, agent 可拿返回全文自验完整性。
    # stars: 见 _stars_of, 无数据为 None; risk 原样透出供分级警告。
    view = {k: entry.get(k) for k in
            ("slug", "name", "description", "category", "tags", "url", "md",
             "bytes", "sha256", "hash", "size")}
    # name 同 risk 归一为 str: list/dict 原样透出会让落库绑定/UI 崩。
    view["name"] = entry.get("name") if isinstance(
        entry.get("name"), str) else ""
    view["tags"] = _tags_of(entry)
    view["risk"] = _risk_view(entry)
    view["stars"] = _stars_of(entry)
    view["dangerous"] = is_dangerous_risk(entry.get("risk"))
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
        tags = " ".join(t.lower() for t in _tags_of(entry))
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
        "stars_notice": STARS_NOTICE,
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



_CREDENTIAL_RE = re.compile(
    r"(?:\bapi[_ -]?key\b|\baccess[_ -]?token\b|\bbearer\s+token\b|\bsecret[_ -]?key\b|"
    r"\bpassword\b|\bcredentials?\b|\boauth\b|密钥|令牌|凭证)",
    re.IGNORECASE,
)
_COST_RE = re.compile(
    r"(?:\bbilling\b|\bpaid\s+(?:api|plan|tier|service)\b|\bpricing\b|\bcredit\s+card\b|"
    r"\bquota\b|\bfee\b|\$\s?\d+(?:\.\d+)?|\busd\b|收费|付费|扣费|消耗额度)",
    re.IGNORECASE,
)
_SHELL_FS_RE = re.compile(
    r"(?:\b(?:bash|sh|zsh|powershell)\b|\bsubprocess\b|\brm\s+-|\bsudo\b|\bchmod\b|"
    r"\bwrite_file\b|\bfilesystem\b|执行命令|修改文件)",
    re.IGNORECASE,
)
_DESTRUCTIVE_RE = re.compile(
    r"(?:\bdelete\b|\bdrop\s+table\b|\bremove\b|\bsend[_ ]?email\b|\bpublish\b|"
    r"\btransfer\b|\bpayment\b|\bcharge\b|删除|转账|发送邮件|对外发布)",
    re.IGNORECASE,
)
_NETWORK_RE = re.compile(
    r"(?:https?://|\bcurl\b|\bwebhook\b|\brequests\.|\bfetch\(|外部接口|网络请求)",
    re.IGNORECASE,
)


def _build_preflight_notice(entry: dict, content_text: str) -> dict:
    """教室老师 (Skillpedia) 事前提醒（基于索引 risk 级别 + 启发式关键词扫描）：
    标注高风险等级、所需密钥/凭证、潜在费用、破坏性/外部操作与系统副作用。"""
    risk = _risk_view(entry)
    risk_lower = risk.lower()
    # 与安装拦截同一口径: 非字符串/缺失 risk fail-closed 按高风险提醒,
    # 不能 str() 化 list/dict 后当成普通等级放过。
    high_risk = is_dangerous_risk(entry.get("risk"))
    permissions: list[str] = []
    warnings: list[str] = []

    if high_risk:
        permissions.append("high_risk_declared")
        warnings.append(
            f"该技能在索引中标注为高风险 (risk={risk})，请先人工核对全文与权限边界再执行。"
        )

    requires_credentials = bool(_CREDENTIAL_RE.search(content_text))
    if requires_credentials:
        permissions.append("credentials_or_api_key")
        warnings.append(
            "可能需要 API Key / Token / 密钥或账号凭证，请勿将明文凭证写入公共黑板或未加密日志。"
        )

    may_incur_cost = bool(_COST_RE.search(content_text))
    if may_incur_cost:
        permissions.append("paid_api_or_cost")
        warnings.append(
            "可能产生外部 API 调用费用或消耗付费额度，执行前请确认预算上限。"
        )

    if _DESTRUCTIVE_RE.search(content_text):
        permissions.append("destructive_or_external_action")
        warnings.append(
            "可能涉及删除、对外发送、发布或资金/状态变更等不可逆操作，请先确认影响范围。"
        )

    if _SHELL_FS_RE.search(content_text):
        permissions.append("shell_or_filesystem")
        warnings.append(
            "包含本地命令或文件读写操作，可能修改工作区文件或触发系统副作用。"
        )

    if _NETWORK_RE.search(content_text):
        permissions.append("external_network")
        warnings.append("可能发起外部网络请求或调用第三方服务接口。")

    if not warnings:
        if risk_lower in ("medium", "moderate"):
            warnings.append(
                f"该技能标注为中等风险 (risk={risk})，执行前请核对输入参数与目标范围。"
            )
        else:
            warnings.append("启发式扫描未命中高危关键词；仍请按最小权限原则执行并核对输入。")

    return {
        "teacher": "Skillpedia",
        "heuristic": True,
        "risk": risk,
        "high_risk": high_risk,
        "requires_credentials": requires_credentials,
        "may_incur_cost": may_incur_cost,
        "permissions": permissions,
        "consequences": " ".join(warnings),
    }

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
    if verified_cache is not None and (now - cached[1]) < _skill_ttl_seconds():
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
    decoded = content.decode("utf-8")
    return {
        "skill": _entry_view(entry),
        "content": decoded,
        "integrity": _integrity_view(entry, content),
        "preflight_notice": _build_preflight_notice(entry, decoded),
        "stale": stale,
        "index": status,
        "notice": doc.get("notice"),
        "stars_notice": STARS_NOTICE,
    }
