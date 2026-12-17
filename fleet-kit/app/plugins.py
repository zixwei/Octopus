"""Octopus 插件生态第一期骨架: 打包格式 + 全生命周期。

打包格式对齐 Codex `.codex-plugin/plugin.json` 的字段习惯, Octopus
插件包在包根放 `.octopus-plugin/plugin.json`, 一份 manifest 声明
skills / MCP 服务器 / 应用连接器 / 钩子。Hub 只校验并记录 manifest
与生命周期状态 (安装/启用/停用/卸载/版本/更新检查), 不执行包内
任何内容: 钩子第一期只声明不激活, MCP command 只登记不拉起,
manifest 里的 URL 一律不抓取 (防 SSRF)。跨格式导入与市场是第三期。

风险由系统推导, 不信 manifest 自报: 声明了钩子或 MCP 本地 command
即 high, 安装须主人显式 acknowledge_risk, 且装完默认停用, 启用是
独立动作; ack 按版本+规范化 manifest sha256 双绑, 换版本或换包
重装须重新 ack 且 high 包默认停用。凭证字段与凭证值形状 (URL
userinfo、Bearer/--api-key 类赋值、已知厂商 key 形状等) 在规范化
层统一拒绝, 凭证只走 Hub 密钥库。降级默认拒绝,
显式 allow_downgrade 才放行。未知顶层字段忽略但存档并回 warnings,
为 Codex 未来字段留兼容 (只解释白名单字段)。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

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
    risk_ack_sha256 TEXT NOT NULL DEFAULT '',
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
# semver 2.0.0 strict: prerelease identifiers are non-empty, numeric
# ones carry no leading zero; build identifiers are non-empty
# [0-9A-Za-z-] (leading zeros allowed there).
_PRE_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(" + _PRE_ID + r"(?:\." + _PRE_ID + r")*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")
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


def _semver_key(version) -> tuple:
    # length cap first: a multi-thousand-digit component must be a
    # clean 400, never an int() conversion-limit 500.
    if not isinstance(version, str) or len(version) > 128:
        raise PluginError(400, "invalid semver version")
    m = _SEMVER.match(version)
    if not m:
        raise PluginError(400, "invalid semver version")
    core = tuple(int(m.group(i)) for i in (1, 2, 3))
    pre = m.group(4)
    if pre is None:
        return core + ((1, ()),)
    # semver 2.0.0 item 11: numeric identifiers compare numerically
    # and rank below alphanumeric ones; shorter list ranks lower
    # when it is a prefix of the longer.
    ids = tuple((0, int(x), "") if x.isdigit() else (1, 0, x)
                for x in pre.split("."))
    return core + ((0, ids),)


def _text(value, field: str, cap: int = 500) -> str:
    # explicit null is a wrong type (400), same as container fields;
    # absent fields pass their "" default in, never None.
    if not isinstance(value, str) or len(value) > cap:
        raise PluginError(400, f"manifest.{field} must be a string <={cap}")
    return value


def _safe_rel_path(value, field: str) -> str:
    p = _text(value, field, 300)
    if (not p or p.startswith(("/", "\\", "~")) or ".." in p.split("/")
            or "\\" in p or "\x00" in p
            # no scheme of any kind (https:, javascript:, C:) and no
            # percent-encoded traversal/separators
            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", p)
            or re.search(r"%(?:2e|2f|5c)", p, re.IGNORECASE)):
        raise PluginError(400, f"manifest.{field} path not allowed")
    return p


_CREDENTIAL_KEYS = {
    "apikey", "xapikey", "token", "secret", "password", "passwd",
    "credentials", "credential", "authkey", "accesstoken",
    "refreshtoken", "privatekey", "clientsecret", "apisecret",
    "secretkey", "accesskey", "authtoken", "bearertoken",
    "sessiontoken", "idtoken", "authorization", "cookie",
    "setcookie", "signingkey", "encryptionkey", "webhooksecret",
    "tokenvalue", "apikeyvalue", "secretvalue", "passwordvalue",
}
# sibling spellings: myApiKey / tokenValue / refresh_token_value ...
_CREDENTIAL_KEY_SUFFIXES = (
    "apikey", "token", "secret", "password", "passwd",
    "credential", "credentials", "privatekey",
)

# --- credential VALUE shapes (B4-R) ---------------------------------
# Field-name rejection alone left credential values in innocent
# fields (url userinfo, hooks Bearer, args --api-key=, description
# sk-...), persisted and echoed to any tenant agent key. One scan
# over every string that will be stored (the normalized manifest
# plus install source), high-confidence shapes only: references to
# vault/env vars ($VAR, ${VAR}, {{...}}, <placeholder>) and prose
# about auth ("Bearer authentication", "token-based") stay legal.
_PLACEHOLDER = re.compile(
    r"^(?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|\{\{.*\}\}|<[^>]*>|"
    r"x{3,}|\*{3,}|\.\.\.)$", re.IGNORECASE)
_CRED_NAME = (r"(?:api[_-]?key|access[_-]?token|auth[_-]?token|"
              r"refresh[_-]?token|id[_-]?token|client[_-]?secret|"
              r"private[_-]?key|secret|password|passwd|token)")
_VALUE_PATTERNS = [
    # Authorization: Bearer/Basic/Token <value> (not $VAR reference)
    ("authorization header", re.compile(
        r"(?i)\bauthorization\s*:\s*(?:bearer|basic|token)\s+"
        r"(?!\$|\{\{|<)(\S+)")),
    # bare Bearer <token-like value with a digit or separator>
    ("bearer token", re.compile(
        r"(?i)\bbearer\s+(?=[A-Za-z0-9._\-+/=]*[0-9._\-])"
        r"[A-Za-z0-9._\-+/=]{10,}")),
    # --api-key=<v> / --token <v> / -password=<v> flag assignments
    ("credential flag", re.compile(
        r"(?i)(?<![\w-])--?" + _CRED_NAME.replace("(?:", "(?:[a-z0-9-]*?")
        + r"\s*=\s*(?!\$|\{\{|<)(\S+)")),
    # NAME=<v> assignments (env-style, query params, curl -e ...)
    ("credential assignment", re.compile(
        r"(?i)(?<![\w-])[a-z0-9_-]*?" + _CRED_NAME + r"\s*=\s*"
        r"(?!\$|\{\{|<)([^\s&'\"]{4,})")),
    # NAME: <token-like value> (yaml/json-ish prose stays legal
    # unless the value itself looks like a credential)
    ("credential assignment", re.compile(
        r"(?i)(?<![\w-])[a-z0-9_-]*?" + _CRED_NAME + r"\s*:\s*"
        r"(?=[A-Za-z0-9._\-+/=]*[0-9])"
        r"(?!\$|\{\{|<)([A-Za-z0-9._\-+/=]{12,})")),
    # curl/wget basic-auth user:pass
    ("basic auth flag", re.compile(
        r"(?:(?<=\s)|^)(?:-u|--user)\s+(?!\$)([^\s:'\"]+:[^\s'\"]+)")),
    # known provider key shapes
    ("provider key", re.compile(
        r"\bsk-(?:proj-|ant-|live-)?[A-Za-z0-9_\-]{16,}")),
    ("provider key", re.compile(
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|"
        r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("provider key", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("provider key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("provider key", re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}")),
    ("provider key", re.compile(
        r"\b(?:glpat-|hf_|npm_|pypi-)[A-Za-z0-9_\-]{16,}")),
    ("private key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    # JWT (three base64url segments, header starts eyJ)
    ("webhook url", re.compile(
        r"hooks\.slack\.com/services/[A-Za-z0-9/]{10,}|"
        r"discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{10,}")),
    ("jwt", re.compile(
        r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\."
        r"[A-Za-z0-9_\-]{10,}")),
]
_URL_TOKEN = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*)://([^\s'\"<>]+)")
_CRED_QUERY_KEYS = {
    "key", "sig", "signature", "auth", "accesstoken", "apikey",
    "token", "secret", "password", "xamzsignature",
    "xgoogsignature", "awsaccesskeyid",
}
_FLAG_NAME = re.compile(r"(?i)^--?[a-z0-9-]*" + _CRED_NAME + r"=?$")


def _scan_string(value: str, label: str) -> None:
    for kind, pat in _VALUE_PATTERNS:
        for m in pat.finditer(value):
            captured = m.group(1) if m.groups() else m.group(0)
            if captured and _PLACEHOLDER.match(
                    captured.strip("'\",;)")):
                continue
            raise PluginError(
                400, f"{label} must not carry credential values "
                     f"({kind}); credentials belong in the Hub vault")
    for m in _URL_TOKEN.finditer(value):
        scheme, rest = m.group(1).lower(), m.group(2)
        parsed = urlparse(f"{scheme}://{rest}")
        # userinfo: any in http(s)/ws(s)/ftp urls is a credential
        # (user:pass@ or token@); other schemes only with a password
        # (ssh://git@host stays a plain username).
        if parsed.username and (
                scheme in ("http", "https", "ws", "wss", "ftp")
                or parsed.password):
            raise PluginError(
                400, f"{label} must not carry credential values "
                     "(url userinfo); credentials belong in the "
                     "Hub vault")
        for part in (parsed.query, parsed.fragment):
            for pair in part.split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    if (re.sub(r"[^a-z0-9]", "", k.lower())
                            in _CRED_QUERY_KEYS and v
                            and not _PLACEHOLDER.match(v)):
                        raise PluginError(
                            400, f"{label} must not carry credential "
                                 "values (url query); credentials "
                                 "belong in the Hub vault")


def _scan_credential_values(obj, label: str) -> None:
    """Recursive scan of everything about to be stored/echoed."""
    if isinstance(obj, str):
        _scan_string(obj, label)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_string(str(k), label)
            _scan_credential_values(v, label)
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _scan_credential_values(item, label)
            # split flag form: ["--api-key", "<value>"] -- the value
            # alone looks innocent, the pair is the credential.
            if (isinstance(item, str) and _FLAG_NAME.match(item)
                    and i + 1 < len(obj)
                    and isinstance(obj[i + 1], str)
                    and obj[i + 1] and not obj[i + 1].startswith("-")
                    and not _PLACEHOLDER.match(obj[i + 1])):
                raise PluginError(
                    400, f"{label} must not carry credential values "
                         "(credential flag); credentials belong in "
                         "the Hub vault")
_AUTHOR_FIELDS = {"name", "email", "url"}
_INTERFACE_TEXT = {
    "displayName", "shortDescription", "longDescription",
    "developerName", "category", "websiteURL", "privacyPolicyURL",
    "termsOfServiceURL", "brandColor", "composerIcon", "logo",
}
_MISSING = object()


def _field(manifest: dict, key: str, default, types, label: str):
    """Present-but-wrong-type (incl. falsy {} / [] / 0 / "") is 400,
    never silently treated as absent."""
    value = manifest.get(key, _MISSING)
    if value is _MISSING:
        return default
    if not isinstance(value, types):
        raise PluginError(400, f"manifest.{label} has wrong type")
    return value


def _reject_credentials(obj: dict, label: str) -> None:
    for k in obj:
        norm = re.sub(r"[^a-z0-9]", "", str(k).lower())
        if norm in _CREDENTIAL_KEYS or norm.endswith(
                _CREDENTIAL_KEY_SUFFIXES):
            raise PluginError(
                400, f"{label} must not carry credentials ({k})")


def _url_field(value, field: str, *, https_only: bool = False,
               allow_scp: bool = False) -> str:
    """Optional URL field: empty stays empty; anything present must
    be an http(s) URL with a host and no userinfo (javascript:/data:/
    file: and friends never get stored). Scheme case is normalized.
    Repository may also be the scp-like git@host:path form."""
    url = _text(value, field, 500)
    if not url:
        return ""
    if allow_scp and re.match(
            r"^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[A-Za-z0-9._/-]+$", url):
        return url
    if allow_scp:
        ssh = urlparse(url)
        if (ssh.scheme.lower() == "ssh" and ssh.hostname
                and ssh.username and not ssh.password):
            return url
    if any(ch.isspace() or ord(ch) < 0x20 for ch in url):
        raise PluginError(400, f"manifest.{field} must be a URL")
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    allowed = ("https",) if https_only else ("https", "http")
    if scheme not in allowed or not parsed.netloc or not parsed.hostname:
        raise PluginError(
            400, f"manifest.{field} must be an "
                 f"{'/'.join(allowed)} URL")
    if parsed.username or parsed.password:
        raise PluginError(
            400, f"manifest.{field} must not carry credential values "
                 "(url userinfo); credentials belong in the Hub vault")
    return scheme + url[len(parsed.scheme):]


def validate_manifest(manifest) -> dict:
    """校验并归一 manifest; 返回 {manifest, risk, warnings, sha256}。

    fail-closed: 类型不对 (含 falsy 非对象)、路径穿越、env 带值、
    钩子事件不在白名单、任何位置带凭证字段或凭证值形状一律 400。
    入库的是白名单
    规范化后的 manifest: 未知顶层字段与嵌套多余字段一律剥离不存
    (未知顶层字段记 warnings 兼容 Codex 新字段), 凭证无处藏身。
    sha256 按规范化结果算, ack 绑版本+sha。
    """
    if not isinstance(manifest, dict):
        raise PluginError(400, "manifest must be an object")
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    if len(raw.encode()) > MAX_MANIFEST_BYTES:
        raise PluginError(400, "manifest too large")
    warnings = [f"unknown field ignored: {k}"
                for k in sorted(manifest) if k not in _KNOWN_FIELDS]
    _reject_credentials(
        {k: v for k, v in manifest.items() if k not in _KNOWN_FIELDS},
        "manifest")

    name = _text(manifest.get("name", ""), "name", 64)
    if not _SLUG.match(name):
        raise PluginError(400, "manifest.name must be a slug")
    version = _text(manifest.get("version", ""), "version", 64)
    _semver_key(version)

    author_in = _field(manifest, "author", {}, dict, "author")
    _reject_credentials(author_in, "manifest.author")
    author = {k: _text(author_in[k], f"author.{k}", 300)
              for k in sorted(author_in) if k in _AUTHOR_FIELDS}
    if "url" in author:
        author["url"] = _url_field(author["url"], "author.url")

    keywords = _field(manifest, "keywords", [], list, "keywords")
    if len(keywords) > 50 or not all(
            isinstance(k, str) and len(k) <= 64 for k in keywords):
        raise PluginError(400, "manifest.keywords must be strings <=50")

    skills = _field(manifest, "skills", [], list, "skills")
    if len(skills) > 100:
        raise PluginError(400, "manifest.skills must be a list <=100")
    skills = [_safe_rel_path(x, "skills[]") for x in skills]

    mcp_in = _field(manifest, "mcpServers", {}, dict, "mcpServers")
    if len(mcp_in) > 20:
        raise PluginError(400, "manifest.mcpServers must be an object <=20")
    mcp = {}
    has_command = False
    for srv_name, srv in mcp_in.items():
        if not _SLUG.match(srv_name) or not isinstance(srv, dict):
            raise PluginError(400, f"mcpServers.{srv_name} invalid")
        _reject_credentials(srv, f"mcpServers.{srv_name}")
        env = _field(srv, "env", [], list, f"mcpServers.{srv_name}.env")
        if not all(isinstance(e, str) and _ENV_NAME.match(e) for e in env):
            raise PluginError(
                400, "mcpServers env: names only, never values")
        if ("command" in srv) == ("url" in srv):
            raise PluginError(
                400, f"mcpServers.{srv_name} needs exactly one of "
                     "command or url")
        if "command" in srv:
            has_command = True
            args = _field(srv, "args", [], list,
                          f"mcpServers.{srv_name}.args")
            if not all(isinstance(a, str) and len(a) <= 300
                       for a in args):
                raise PluginError(
                    400, f"mcpServers.{srv_name}.args invalid")
            command = _text(
                srv["command"], f"mcpServers.{srv_name}.command", 300)
            if not command.strip():
                raise PluginError(
                    400, f"mcpServers.{srv_name}.command must not "
                         "be empty")
            entry = {"command": command, "args": args}
        else:
            entry = {"url": _url_field(
                srv["url"], f"mcpServers.{srv_name}.url",
                https_only=True)}
        if env:
            entry["env"] = env
        mcp[srv_name] = entry

    def _connectors(raw, label: str) -> list:
        # one normalization path for connectors and its apps alias:
        # id/auth are strictly typed (int/float/bool/None/list is a
        # 400, never str()-coerced into storage).
        if not isinstance(raw, list) or len(raw) > 50:
            raise PluginError(
                400, f"manifest.{label} must be a list <=50")
        out = []
        for c in raw:
            if not isinstance(c, dict):
                raise PluginError(400, f"{label}[] must be an object")
            _reject_credentials(c, f"manifest.{label}[]")
            cid = c.get("id", _MISSING)
            if not isinstance(cid, str) or not _SLUG.match(cid):
                raise PluginError(400, "connector needs slug id")
            auth = c.get("auth", "none")
            if not isinstance(auth, str) or auth not in _AUTH_TYPES:
                raise PluginError(
                    400, "connector auth must be oauth/api_key/none")
            out.append({"id": cid, "auth": auth})
        return out

    conn_raw = manifest.get("connectors", _MISSING)
    apps_raw = manifest.get("apps", _MISSING)
    connectors = (_connectors(conn_raw, "connectors")
                  if conn_raw is not _MISSING else
                  _connectors(apps_raw, "apps")
                  if apps_raw is not _MISSING else [])
    if conn_raw is not _MISSING and apps_raw is not _MISSING:
        # the unused alias is validated the same way, then stripped
        _connectors(apps_raw, "apps")

    hooks_in = _field(manifest, "hooks", {}, dict, "hooks")
    hooks = {}
    for event, entries in hooks_in.items():
        if event not in _HOOK_EVENTS:
            raise PluginError(400, f"unknown hook event: {event}")
        if not isinstance(entries, list) or not entries or not all(
                isinstance(e, dict) and isinstance(e.get("command"), str)
                and e["command"].strip()
                and len(e["command"]) <= 500 for e in entries):
            raise PluginError(400, f"hooks.{event} entries need command")
        for e in entries:
            _reject_credentials(e, f"hooks.{event}[]")
        hooks[event] = [{"command": e["command"]} for e in entries]

    iface_in = _field(manifest, "interface", {}, dict, "interface")
    _reject_credentials(iface_in, "manifest.interface")
    interface = {k: _text(iface_in[k], f"interface.{k}", 500)
                 for k in sorted(iface_in) if k in _INTERFACE_TEXT}
    if "defaultPrompt" in iface_in:
        dp = iface_in["defaultPrompt"]
        if isinstance(dp, str):
            interface["defaultPrompt"] = _text(dp, "interface.defaultPrompt")
        elif isinstance(dp, list) and all(
                isinstance(x, str) and len(x) <= 500 for x in dp):
            interface["defaultPrompt"] = dp
        else:
            raise PluginError(400, "interface.defaultPrompt invalid")
    for url_key in ("websiteURL", "privacyPolicyURL",
                    "termsOfServiceURL"):
        if url_key in interface:
            interface[url_key] = _url_field(
                interface[url_key], f"interface.{url_key}")
    if "capabilities" in iface_in:
        caps = iface_in["capabilities"]
        if not isinstance(caps, list) or not all(
                isinstance(x, str) and len(x) <= 64 for x in caps):
            raise PluginError(400, "interface.capabilities invalid")
        interface["capabilities"] = caps

    risk = "high" if (hooks or has_command) else "low"
    normalized = {
        "name": name, "version": version,
        "description": _text(
            manifest.get("description", ""), "description"),
        "author": author,
        "homepage": _url_field(
            manifest.get("homepage", ""), "homepage"),
        "repository": _url_field(
            manifest.get("repository", ""), "repository",
            allow_scp=True),
        "license": _text(manifest.get("license", ""), "license", 100),
        "keywords": keywords, "skills": skills, "mcpServers": mcp,
        "connectors": connectors, "hooks": hooks, "interface": interface,
    }
    # B4-R choke point: every string about to be stored and echoed
    # (all fields, nested, keys included) passes the credential
    # value scan exactly once, here in the normalization layer.
    _scan_credential_values(normalized, "manifest")
    canon = json.dumps(normalized, ensure_ascii=False, sort_keys=True)
    return {"manifest": normalized, "risk": risk, "warnings": warnings,
            "sha256": hashlib.sha256(canon.encode()).hexdigest()}


def ensure_table(conn=None) -> None:
    if conn is not None:
        conn.executescript(_TABLE)
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(plugin_installs)").fetchall()]
        if "risk_ack_sha256" not in cols:
            conn.execute(
                "ALTER TABLE plugin_installs ADD COLUMN "
                "risk_ack_sha256 TEXT NOT NULL DEFAULT ''")
        return
    with db.connect() as c:
        ensure_table(c)
        c.commit()


def _view(row) -> dict:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    d["risk_acknowledged"] = bool(d.get("risk_acknowledged"))
    raw = d.pop("manifest_json")
    try:
        manifest = json.loads(raw)
        if not isinstance(manifest, dict):
            raise ValueError("manifest_json is not an object")
    except (ValueError, TypeError):
        # poisoned/corrupt row degrades alone; the list and the
        # uninstall path stay usable instead of 500ing the tenant.
        manifest = {}
        d["manifest_corrupt"] = True
    d["manifest"] = manifest
    return d


def _get(conn, tenant_id: str, plugin_id: str):
    return conn.execute(
        "SELECT * FROM plugin_installs WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id)).fetchone()


def install(tenant_id: str, manifest, *, acknowledge_risk: bool = False,
            allow_downgrade: bool = False, source: str = "") -> dict:
    """安装/升级插件记录。幂等: 同版本重装只刷新 manifest 快照。

    high 风险须 acknowledge_risk 且按版本+sha 双绑; 装完默认停用
    (已启用的同插件升级保持启用, 但 high 新版本未 ack 直接拒绝)。
    """
    checked = validate_manifest(manifest)
    if isinstance(source, str):
        # source is stored and echoed too: same value scan.
        _scan_credential_values(source, "source")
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
        same_package = old is not None and (
            old["manifest_sha256"] == checked["sha256"])
        ack = bool(acknowledge_risk) or (
            old is not None and bool(old["risk_acknowledged"])
            and old["risk_ack_version"] == m["version"]
            and old["risk_ack_sha256"] == checked["sha256"])
        if checked["risk"] == "high" and not ack:
            raise PluginError(
                403, "plugin declares hooks or local MCP command "
                     "(high risk); acknowledge_risk=true required")
        # a changed high-risk package goes back to default-disabled
        # even when re-acknowledged; only the identical package
        # keeps its enabled state across a reinstall.
        enabled = int(old["enabled"]) if (
            old is not None
            and (same_package or checked["risk"] != "high")) else 0
        conn.execute(
            "INSERT INTO plugin_installs (tenant_id, plugin_id, name,"
            " version, manifest_json, manifest_sha256, enabled, risk,"
            " risk_acknowledged, risk_ack_version, risk_ack_sha256, source, installed_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(tenant_id, plugin_id) DO UPDATE SET"
            " name=excluded.name, version=excluded.version,"
            " manifest_json=excluded.manifest_json,"
            " manifest_sha256=excluded.manifest_sha256,"
            " risk=excluded.risk,"
            " risk_acknowledged=excluded.risk_acknowledged,"
            " risk_ack_version=excluded.risk_ack_version, risk_ack_sha256=excluded.risk_ack_sha256, enabled=excluded.enabled,"
            " source=excluded.source, updated_at=excluded.updated_at",
            (tenant_id, m["name"], m["name"], m["version"],
             json.dumps(m, ensure_ascii=False, sort_keys=True),
             checked["sha256"], enabled, checked["risk"],
             1 if ack else 0, m["version"] if ack else "",
             checked["sha256"] if ack else "",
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
