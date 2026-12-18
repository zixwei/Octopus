"""Octopus 插件生态第一期骨架: 打包格式 + 全生命周期。

打包格式对齐 Codex `.codex-plugin/plugin.json` 的字段习惯, Octopus
插件包在包根放 `.octopus-plugin/plugin.json`, 一份 manifest 声明
skills / MCP 服务器 / 应用连接器 / 钩子。Hub 只校验并记录 manifest
与生命周期状态 (安装/启用/停用/卸载/版本/更新检查), 不执行包内
任何内容: 钩子第一期只声明不激活, MCP command 只登记不拉起,
manifest 里的 URL 一律不抓取 (防 SSRF)。跨格式导入与市场是第三期。

风险由系统推导, 不信 manifest 自报: 声明了钩子或 MCP 本地 command
即 high, 安装须主人显式 acknowledge_risk, 且装完默认停用, 启用是
独立动作; ack 绑版本 + 规范化 manifest sha256 双绑, 任一变化须
重新 ack。降级默认拒绝, 显式 allow_downgrade 才放行。

校验走单一规范化管线, 顺序固定: 结构与凭证键递归拒绝 -> 严格
判型 (在场错型含 falsy/None 一律 400, 不强转不吞空) -> URL scheme
白名单与 userinfo 拒绝 -> 路径与 command 校验 -> 凭证值扫描
(规范化 manifest 全字段, 路径感知强弱档) -> 白名单规范化落库。
未知顶层字段忽略但回 warnings, 不落库; 嵌套多余字段剥离不存。
凭证无论以字段名还是以值 (url userinfo / Bearer / --api-key /
sk- 形状 / 赋值 / 已知密钥前缀 / 编码变体) 出现都不进库, 也就
不会经 GET /plugins 回显给租户内 agent key。读路径对存量行复验,
坏行降级单行不回显、不 500。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse, urlunparse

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
# semver 2.0.0 strict: core/prerelease numeric identifiers carry no
# leading zero and no empty identifier anywhere (build included).
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$")
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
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
    # type + length first: a non-string or a huge digit string is a
    # 400, never a TypeError/ValueError escaping as 500. The raw
    # value is not echoed back in the error.
    if not isinstance(version, str) or len(version) > 64:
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
    """Present value must be a string; None is wrong type, not empty.
    Callers pass the default only when the field is absent."""
    if not isinstance(value, str) or len(value) > cap:
        raise PluginError(400, f"manifest.{field} must be a string <={cap}")
    return value


# ------------------------------------------------------------------
# Credential keys: recursive, iterative (deep unknown fields cannot
# blow the stack), key names folded before judging.
# ------------------------------------------------------------------
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "к": "k", "м": "m", "н": "h", "т": "t", "в": "b",
    "α": "a", "ο": "o", "ρ": "p", "τ": "t", "κ": "k", "ν": "v",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "−": "-",
})
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍﻿"), None)


def _fold(text: str) -> str:
    """Detection-only folding: NFKC, confusables, and strip of
    format/combining marks (zero width, soft hyphen, word joiner)
    so they cannot split a credential shape in two."""
    folded = unicodedata.normalize("NFKC", text).translate(
        _CONFUSABLES).translate(_ZERO_WIDTH)
    return "".join(c for c in folded
                   if unicodedata.category(c) not in ("Cf", "Mn"))


_CREDENTIAL_KEYS = {
    "apikey", "xapikey", "apisecret", "secretkey", "accesskey",
    "authkey", "masterkey", "sshkey", "signingkey", "encryptionkey",
    "token", "accesstoken", "refreshtoken", "idtoken", "sessiontoken",
    "bearertoken", "csrftoken", "secret", "clientsecret",
    "webhooksecret", "password", "passwd", "pwd", "passphrase",
    "credentials", "credential", "privatekey", "privatecert",
    "authorization", "cookie", "cookies", "setcookie", "sessioncookie",
    "sessionid", "bearer", "tokenvalue", "apikeyvalue",
    "secretvalue", "passwordvalue", "credentialvalue",
    "pass", "sess", "sessid", "jsessionid", "phpsessid",
    "sessionkey", "sesskey", "aspsessionid", "cfid", "cftoken",
    "passcode", "jwt", "sid", "csrf", "xsrf", "signature", "key",
}
_CREDENTIAL_KEY_SUFFIXES = (
    "token", "secret", "password", "passwd", "apikey", "privatekey",
    "accesskey", "authkey", "signingkey", "encryptionkey",
    "passphrase", "credential", "credentials", "sessid", "sessionid",
    "sesskey", "sessionkey",
)


# One name layer for every carrier (B4-R5, list 7825332696): a
# credential name is a credential stem fused/separated with a
# value carrier (sessionvalue / auth-code / recovery_code), a
# stem fused with another credential noun (tokenkey / authsecret),
# a carrier in front of a stem (code_auth), or a bare one-time
# code name (otp / totp / mfa / pin). Metadata tails (status /
# state / info / detail / count / type / url / uri / ...) describe
# a credential and never carry one, fused or separated alike
# (sessionstatus / session_state / token_url pass); the one
# exception is a terminal session+id, which is the value itself.
_CRED_STEMS = {
    "session", "sess", "ses", "sid", "auth", "authorization",
    "bearer", "token", "tok", "secret", "pass", "passwd",
    "password", "pwd", "passphrase", "passcode", "key", "apikey",
    "credential", "credentials", "otp", "totp", "mfa", "recovery",
    "backup", "verification", "verify", "cookie", "jwt",
    "signature", "csrf", "xsrf", "cert", "certificate", "pin",
    "private", "access", "refresh", "client", "signing",
    "encryption", "ssh", "master", "api", "nonce", "webhook",
    "saml", "sso", "oidc", "assertion",
}
# Weak prefixes only count in front of a stem/noun, never in
# front of a bare carrier: user_password refuses, user_data and
# app_data stay legit.
_CRED_WEAK_PREFIXES = {
    "user", "app", "web", "tenant", "account", "my", "x", "id",
    "connect", "laravel", "asp", "php", "j", "cf", "oauth",
}
_CRED_CARRIERS = {
    "value", "val", "v", "data", "code", "payload", "blob",
    "content", "raw", "body", "text", "bytes", "str", "string",
    "json", "otp", "hash", "digest", "material", "seed", "salt",
    "b64", "txt", "encoded", "cipher", "nonce", "assertion",
}
_CRED_NOUNS = {
    "key", "secret", "token", "password", "passwd", "pwd", "pass",
    "passphrase", "credential", "credentials", "cred", "creds",
    "cookie", "auth", "session", "bearer", "signature", "cert",
    "certificate", "apikey", "otp", "totp", "mfa", "pin",
    "ticket", "grant", "nonce",
}
_METADATA_TAILS = {
    "count", "type", "types", "name", "names", "id", "url",
    "uri", "endpoint", "header", "method", "required", "format",
    "length", "expiry", "expires", "ttl", "scope", "scopes",
    "provider", "service", "auth", "based", "support", "file",
    "path", "env", "ref", "var", "variable", "reference", "dir",
    "directory", "location", "source", "timeout", "duration",
    "limit", "rate", "mode", "policy", "rotation", "storage",
    "management", "handling", "minimum", "maximum", "min", "max",
    "size", "enabled", "seconds", "sec", "ms", "minutes", "hours",
    "days", "prefix", "suffix", "pattern", "regex", "template",
    "default", "lifetime", "secure", "httponly", "samesite",
    "domain", "age", "idle", "status", "state", "info", "detail",
    "details", "version", "versions", "active", "valid",
    "validity", "issuer", "audience", "save", "saved",
}
_BARE_CODE_NAMES = {"otp", "totp", "mfa", "pin"}
# Legit words that merely end in a short stem spelling.
_LEGIT_STEM_HEADS = {
    "compass", "monkey", "donkey", "turkey", "hockey", "keyboard",
    "publickey",
}


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") \
            and len(word) > 3:
        return word[:-1]
    return word


def _stem_at_end(text: str, stems) -> bool:
    # Short stems (key / sid / otp / pin / tok / api) must be the
    # whole head, so monkeyvalue / publickey stay legit; longer
    # stems may carry a prefix (mysessionvalue / xauthcode /
    # authtokenvalue), plural kin included (tokensvalue).
    for cand in (text, _singular(text)):
        if cand in _LEGIT_STEM_HEADS:
            continue
        for s in stems:
            if cand == s or (len(s) >= 4 and cand.endswith(s)):
                return True
    return False


def _fused_credential_name(norm: str, _depth: int = 0) -> bool:
    """Judge one fused (separator-free) name by the stem x
    carrier rule. ``norm`` is already [a-z0-9] only, %-decoded
    by the caller."""
    base = norm
    if not base or _depth > 4:
        return False
    if base in _BARE_CODE_NAMES:
        return True
    # digit-suffix kin (sessionvalue2 / otp2) judge like the
    # digit-free spelling; kept as recursion so carriers that
    # end in a digit themselves (tokenb64) still parse.
    stripped = base.rstrip("0123456789")
    if stripped != base and _fused_credential_name(
            stripped, _depth + 1):
        return True
    # digit-infix kin (session2value / auth2code) judge like the
    # digit-free spelling.
    nodigit = re.sub(r"[0-9]", "", base)
    if nodigit != base and _fused_credential_name(
            nodigit, _depth + 1):
        return True
    # metadata tail wins, fused spelling included
    # (sessionstatus / sessionstate / tokenurl pass), except the
    # terminal session+id value name (sessionid / sessid) and
    # carrier+auth (codeauth carries the code itself).
    for tail in _METADATA_TAILS:
        if base.endswith(tail) and len(base) > len(tail):
            head = base[:-len(tail)].rstrip("0123456789")
            if tail == "id" and _stem_at_end(
                    head, ("session", "sess", "sid")):
                return True
            if tail == "auth" and (
                    head in _CRED_CARRIERS or head == "basic"):
                return True
            if _stem_at_end(head, _CRED_STEMS) or \
                    _fused_credential_name(head, _depth + 1):
                return False
    # carrier in front of a stem/noun (codeauth / valuetoken /
    # rawtoken) carries the same value as the stem-first form.
    for carrier in _CRED_CARRIERS:
        if base.startswith(carrier) and len(base) > len(carrier):
            rest = base[len(carrier):].rstrip("0123456789")
            if rest in _CRED_NOUNS or _singular(rest) in _CRED_NOUNS \
                    or _stem_at_end(rest, _CRED_STEMS):
                return True
    # split stem | rest at every boundary; the stem may carry an
    # arbitrary prefix (mysessionvalue, xauthcode).
    for i in range(2, len(base)):
        head, rest = base[:i], base[i:]
        rest_base = rest.rstrip("0123456789")
        singular = _singular(rest_base)
        if not _stem_at_end(head, _CRED_STEMS):
            # weak prefix + stem/noun/carrier-code remainder
            # (userpassword / appsecret / xapikey).
            if head in _CRED_WEAK_PREFIXES and (
                    rest_base in _CRED_STEMS
                    or _fused_credential_name(rest_base, _depth + 1)):
                return True
            continue
        if rest in _CRED_CARRIERS or rest_base in _CRED_CARRIERS \
                or singular in _CRED_CARRIERS \
                or rest_base in _CRED_NOUNS \
                or singular in _CRED_NOUNS:
            return True
        # stem + stem + carrier/noun (authtokenvalue,
        # sessionkeyvalue, accesskeyvalue, clientsecretvalue):
        # the remainder itself parses as a fused credential name,
        # or is a bare stem after a stem (accesskey, clientsecret,
        # refreshtoken, signingkey).
        if _fused_credential_name(rest_base, _depth + 1):
            return True
        if rest_base in _CRED_STEMS:
            return True
    return base in ("cfid", "cftoken", "connectsid") or \
        base.endswith(("sessid", "sessionid", "sesskey",
                       "sessionkey"))


def _norm_key(key: str) -> str:
    # %-encoded spellings (session%76alue, double-encoded kin)
    # judge like the decoded name, one place for every caller.
    decoded = key
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    return re.sub(r"[^a-z0-9]", "", _fold(decoded).lower())


def _is_credential_key(key: str) -> bool:
    norm = _norm_key(key)
    return norm in _CREDENTIAL_KEYS or norm.endswith(
        _CREDENTIAL_KEY_SUFFIXES) or _fused_credential_name(norm)


def _reject_credential_keys(manifest: dict) -> None:
    """Any credential-named key anywhere in the raw manifest is 400.
    mcpServers keys are server names (judged as slugs later), not
    field names, so that one level is exempt from the key rule.
    Non-string keys anywhere are wrong type."""
    stack = [(manifest, True)]
    while stack:
        obj, is_top = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str):
                    raise PluginError(400, "manifest keys must be strings")
                if is_top and k == "mcpServers" and isinstance(v, dict):
                    for srv_name, srv in v.items():
                        if not isinstance(srv_name, str):
                            raise PluginError(
                                400, "manifest keys must be strings")
                        stack.append((srv, False))
                    continue
                if _is_credential_key(k):
                    raise PluginError(
                        400, "manifest must not carry credentials "
                             f"({k})")
                stack.append((v, False))
        elif isinstance(obj, (list, tuple)):
            stack.extend((item, False) for item in obj)


_AUTHOR_FIELDS = {"name", "email", "url"}
_INTERFACE_TEXT = {
    "displayName", "shortDescription", "longDescription",
    "developerName", "category", "websiteURL", "privacyPolicyURL",
    "termsOfServiceURL", "brandColor", "composerIcon", "logo",
}
_MISSING = object()


def _field(manifest: dict, key: str, default, types, label: str):
    """Present-but-wrong-type (incl. falsy {} / [] / 0 / "" / None)
    is 400, never silently treated as absent."""
    value = manifest.get(key, _MISSING)
    if value is _MISSING:
        return default
    if not isinstance(value, types):
        raise PluginError(400, f"manifest.{label} has wrong type")
    return value


# ------------------------------------------------------------------
# Credential values: path-aware scan of everything that would be
# persisted and echoed. Modes: "strong" (command/args/url/source),
# "prose" (description/display text: strong shapes still refused,
# English discussion of auth is not), "identifier" (slug-ish fields:
# only long, unmistakable key shapes refused).
# ------------------------------------------------------------------
_UNIVERSAL_PLACEHOLDERS = {
    "redacted", "example", "placeholder", "changeme", "your-key",
    "your_key", "your-token", "your_token", "your-api-key",
    "your_api_key", "xxxx", "xxx", "***", "none", "null", "oauth",
    "api_key", "apikey",
}
_PROSE_PLACEHOLDERS = _UNIVERSAL_PLACEHOLDERS | {
    "required", "optional", "stored", "managed", "based", "auth",
    "authentication", "token", "scheme", "via", "in", "the", "a",
    "an", "is", "not", "never", "vault", "hub", "env", "environment",
    "variable", "reference", "header", "headers", "value", "values",
    "field", "fields", "support", "supported", "supports", "only",
    "name", "names", "count", "type", "types", "management",
    "handling", "rotation", "storage", "security", "protection",
    "policy", "policies", "authorization", "session", "sessions",
    "demo", "test", "testing", "sample", "dummy", "fake", "mock",
    "flag", "flags", "option", "options", "argument", "arguments",
    "true", "false", "yes", "no", "on", "off", "enabled", "disabled",
    "minimum", "maximum", "rotate", "rotates", "monthly", "daily",
    "weekly", "yearly", "timeout", "minutes", "seconds", "hours",
    "days", "characters", "length", "expiry", "expires", "never",
    "stored", "file", "path", "env", "reference", "variable",
}
_BEARER_WORDS = {
    "authentication", "auth", "token", "tokens", "scheme", "header",
    "headers", "support", "supported", "supports", "based", "only",
}


def _is_placeholder(value: str, mode: str) -> bool:
    v = value.strip().strip("\"'`,;").strip().rstrip(".")
    low = v.lower()
    if not v:
        return True
    if v.startswith(("${", "$", "<", "{{", "%")) and (
            v.endswith(("}", ">", "}}", "%")) or v.startswith("$")):
        return True
    if re.fullmatch(r"x{3,}|\*{3,}|\.{3,}", low):
        return True
    if low.startswith(("your-", "your_", "example", "placeholder",
                       "redacted", "insert-", "replace-")):
        return True
    # reference forms name where the credential lives, never carry it
    if low.startswith(("env:", "ref:", "vault:", "file:")):
        return True
    allowed = (_PROSE_PLACEHOLDERS if mode == "prose"
               else _UNIVERSAL_PLACEHOLDERS)
    return low in allowed


# Known key prefixes. Thresholds differ by mode for sk-: a short
# sk- word can be a name, a long one in prose is a key shape.
_PREFIX_PATTERNS = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{10,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}"),
    re.compile(r"\bwhsec_[A-Za-z0-9]{10,}"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # webhook URLs carry the credential in the path itself
    re.compile(r"hooks\.slack\.com/services/[A-Za-z0-9/]{10,}|"
               r"discord(?:app)?\.com/api/webhooks/\d+/"
               r"[A-Za-z0-9_-]{10,}"),
)
_SK_PROSE = re.compile(r"(?i)\bsk\s*-\s*[A-Za-z0-9][A-Za-z0-9_-]{7,}")
_SK_IDENT = re.compile(
    r"(?i)\bsk-(?:(?:ant|proj|live|test)-?[A-Za-z0-9]{6,}"
    r"|[A-Za-z0-9_-]{20,})")
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\."
    r"[A-Za-z0-9_-]{8,}")
_USERINFO = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s/@]+@")
_USERINFO_REL = re.compile(r"(?<![\w/])//[^\s/@:]+:[^\s/@]+@")
_AUTH_SCHEME = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)?(bearer|basic)\s+"
    r"([A-Za-z0-9._~+/=-]{3,})")
_HEADER = re.compile(
    r"(?i)\b(x-api-key|api-key|cookie|set-cookie)\s*:\s*(\S+)")
# One name shape everywhere: segments joined by any of [-_. \t/+\\]
# (api key / api  key / api\tkey / api.key / api-key / api_key are
# the same name to the judge below, B4-R4b).
_NAME = r"[A-Za-z][A-Za-z0-9]*(?:[-_. \t/+\\]+[A-Za-z0-9]+){0,5}"
# Assignment, overlapping lookahead scan: "Note: auth: <v>" must not
# let the first pair swallow the credential name as its value.
_ASSIGN = re.compile(
    r"(?=(?<![A-Za-z0-9_-])[\"']?(" + _NAME + r")[\"']?"
    r"\s*[:=]\s*[\"']?([^\s\"',;\]}&?#]+))")
# Flag value: explicit separators (=, :, quoted) capture a value in
# every mode; a bare space-separated word (last group) keeps the
# prose threshold (discussion like "pass --api-key at runtime").
_FLAG = re.compile(
    r"(?<![\w-])-{1,2}([A-Za-z][A-Za-z0-9_.-]*)"
    r"(?:\s*[:=]\s*\"([^\"]+)\"|\s*[:=]\s*'([^']+)'"
    r"|[:=]([^\s\"']+)"
    r"|\s+\"([^\"]+)\"|\s+'([^']+)'"
    r"|\s+([^\s\"']+))?")
# Single pair parser for query / fragment / path parameters in any
# field (B4-R4a): one place judges ?k=v, &k=v, #k=v, ;k=v and the
# colon forms ;k:v / ?k:v, dotted keys included, quoted values
# included. The auth-action exception lives with this parser only.
_PAIR = re.compile(
    r"[?&#;]([A-Za-z][A-Za-z0-9_.\-\[\]]{0,60})\s*[:=]\s*[\"']?"
    r"([^\s&#;\"'<>]+)")
_AUTH_ACTIONS = {
    "login", "logout", "callback", "oauth", "sso", "saml", "oidc",
    "signup", "register", "signin", "signout", "sign-in", "sign-out",
}
_CRED_QUERY_KEYS = {
    "key", "sig", "signature", "auth", "accesstoken", "apikey",
    "token", "secret", "password", "xamzsignature",
    "xgoogsignature", "awsaccesskeyid", "xamzsecuritytoken",
    "xamzcredential", "xgoogcredential", "passphrase",
    "privatekey", "clientsecret", "refreshtoken", "idtoken",
    "xgoogiamusertoken", "pass", "sess", "sessid",
    "jsessionid", "phpsessid", "code",
}
_B64_CANDIDATE = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
_HEX_CANDIDATE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_KEY_SEGMENTS_CRED = {
    "token", "secret", "password", "passwd", "pwd", "credential",
    "credentials", "apikey", "authkey", "privatekey", "accesskey",
    "passphrase", "authorization", "cookie", "auth", "jwt", "sid",
    "bearer", "session", "sessionid", "signature", "sig", "pass",
    "sess", "otp", "totp", "mfa", "pin", "csrf", "xsrf",
}
# Metadata / reference tails: session_timeout, token_count,
# api_key_file, secret_name, session_status describe a credential,
# never carry one. One set, shared with the fused-name judge.
_KEY_TAIL_SAFE = _METADATA_TAILS


def _key_is_credential_name(key: str) -> bool:
    """Judge a name by segments, one rule for query keys, assignment
    names and flags (B4-R4/R5): segments split on [-_. \\t/+\\\\]
    plus camel humps, so api.key / api  key / connect.sid /
    auth.token / mfaData judge like their [-_] spellings, and
    %-encoded spellings judge decoded. Tail-safe metadata wins
    first (session_timeout / session_status / token_url pass),
    the exceptions being a terminal session+id and carrier+auth
    (code_auth), which carry the value itself."""
    decoded = key
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", _fold(decoded))
    segments = [s.lower() for s in
                re.split(r"[-_. \t/+\\[\]]+", camel) if s]
    if not segments:
        return False
    if len(segments) > 1 and segments[-1] in _KEY_TAIL_SAFE:
        if segments[-1] == "id":
            return any(s in ("session", "sess", "sid")
                       for s in segments)
        if segments[-1] == "auth" and (
                segments[-2].rstrip("0123456789") in _CRED_CARRIERS
                or segments[-2] == "basic"):
            return True
        return False
    if _is_credential_key(decoded):
        return True
    if segments == ["key"]:
        return True
    # any credential segment, or any fused stem x carrier segment
    # (sessionvalue / authcode / otpcode, digit/plural kin
    # included), carries a value (B4-R5a, list 7825332696).
    def _seg_cred(seg):
        base = seg.rstrip("0123456789")
        return (seg in _KEY_SEGMENTS_CRED
                or base in _KEY_SEGMENTS_CRED
                or _singular(base) in _KEY_SEGMENTS_CRED
                or _fused_credential_name(base))
    if any(_seg_cred(s) for s in segments):
        return True
    # separated stem x carrier / stem x noun adjacency, same rule
    # as the fused judge (recovery_code / verification-code /
    # backup key / auth otp / otp value), carrier-first kin
    # (code_auth already handled by the tail exception, value
    # token here), weak prefixes only before stems/nouns
    # (access key / client secret / user password).
    for first, second in zip(segments, segments[1:]):
        first = _singular(first.rstrip("0123456789"))
        second = second.rstrip("0123456789")
        singular = _singular(second)
        if first in _CRED_STEMS and (
                second in _CRED_CARRIERS
                or singular in _CRED_CARRIERS
                or second in _CRED_NOUNS
                or singular in _CRED_NOUNS):
            return True
        if first in _CRED_CARRIERS and (
                second in _CRED_NOUNS or singular in _CRED_NOUNS
                or second in _CRED_STEMS):
            return True
        if first in _CRED_WEAK_PREFIXES and (
                second in _CRED_STEMS
                or _fused_credential_name(second)):
            return True
    pairs = set(zip(segments, segments[1:]))
    return bool(pairs & {("x", "api")})


def _decoded_candidates(text: str):
    """Base64/hex blobs that decode to printable text, for one
    bounded re-scan. Only a credential shape in the decoded text
    refuses; an opaque blob by itself does not."""
    out = []
    for cand in _B64_CANDIDATE.findall(text):
        token = cand.strip("-_=")
        if len(token) < 20 or token.isalpha():
            continue
        padded = token + "=" * (-len(token) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder(padded)
            except (binascii.Error, ValueError):
                continue
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if decoded and all(c.isprintable() or c in "\n\t"
                               for c in decoded):
                out.append(decoded)
            break
    for cand in _HEX_CANDIDATE.findall(text):
        if len(cand) % 2:
            cand = cand[:-1]
        try:
            decoded = bytes.fromhex(cand).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if decoded and all(c.isprintable() for c in decoded):
            out.append(decoded)
    return out


def _scan_text(text: str, label: str, mode: str = "strong",
               depth: int = 0) -> None:
    if not text:
        return
    folded = _fold(text)
    variants = [folded]
    decoded = folded
    for _ in range(3):
        if not re.search(r"%[0-9a-fA-F]{2}", decoded):
            break
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
        variants.append(decoded)
    # literal \uXXXX / \xXX escapes are another encoding layer
    escaped = folded
    for _ in range(2):
        nxt = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), escaped)
        nxt = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == escaped:
            break
        escaped = nxt
        variants.append(_fold(escaped))

    def refuse():
        raise PluginError(
            400, f"{label} must not contain credential values; "
                 "credentials belong in the Hub secret vault")

    for variant in variants:
        sk = _SK_IDENT if mode == "identifier" else _SK_PROSE
        if sk.search(variant) or _JWT.search(variant):
            refuse()
        if any(p.search(variant) for p in _PREFIX_PATTERNS):
            refuse()
        for m in _USERINFO.finditer(variant):
            # ssh://git@host is a username-only clone URL, not a
            # credential; every other userinfo form refuses.
            low = m.group(0).lower()
            if not (low.startswith("ssh://")
                    and ":" not in low[6:-1]):
                refuse()
        if _USERINFO_REL.search(variant):
            refuse()
        # bare user:pass@host, every mode (m7: prose same as strong)
        for m in re.finditer(
                r"(?<![\w/@.-])([A-Za-z0-9._-]{1,64}):"
                r"([^\s/@:]{4,})@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                variant):
            if m.group(1).lower() in ("mailto", "tel", "sms"):
                continue
            if not _is_placeholder(m.group(2), mode):
                refuse()
        for m in _AUTH_SCHEME.finditer(variant):
            header_ctx, scheme, value = m.group(1), m.group(2), m.group(3)
            if _is_placeholder(value, mode):
                continue
            if value.lower() in _BEARER_WORDS:
                continue
            if header_ctx or mode == "strong":
                refuse()
            # prose: only a credential-looking value refuses, plain
            # discussion ("Bearer authentication") does not.
            if len(value) >= 16 or (len(value) >= 6
                    and any(c.isdigit() for c in value)
                    and any(c.isalpha() for c in value)) or (
                    len(value) >= 8 and (
                    any(c.isdigit() for c in value)
                    or any(c in value for c in "._-")
                    or (any(c.islower() for c in value)
                        and any(c.isupper() for c in value)))):
                refuse()
        for m in re.finditer(
                r"(?i)\bsshpass\s+-p\s*([^\s\"']+)", variant):
            if not _is_placeholder(m.group(1), mode):
                refuse()
        for m in re.finditer(
                r"(?i)\b(password|passwd|secret|token|"
                r"api[-_ ]?key)\s+is\s+([^\s\"',;]+)", variant):
            if not _is_placeholder(m.group(2), mode):
                refuse()
        for m in _HEADER.finditer(variant):
            if not _is_placeholder(m.group(2), mode):
                refuse()
        # single pair parser: query, fragment and path parameters
        # in every field share this one judgment and the one
        # auth-action exception (B4-R4a/R4c).
        for m in _PAIR.finditer(variant):
            k, v = unquote(m.group(1)), unquote(m.group(2))
            if _norm_key(k) == "auth" and \
                    v.lower().strip("\"'`,;.") in _AUTH_ACTIONS:
                continue
            if (_key_is_credential_name(k)
                    or _norm_key(k) in _CRED_QUERY_KEYS) and not \
                    _is_placeholder(v, mode):
                refuse()
        for m in _ASSIGN.finditer(variant):
            key, value = m.group(1), m.group(2)
            # Name boundary must not cross a scheme word (B4-R5b):
            # "token url is https://..." / "--token-url https://"
            # shape reaches here as name="token url is https",
            # value="//..." -- the colon is the scheme colon, not
            # an assignment colon. Judge the name in front of the
            # scheme (tail-safe url/endpoint/uri decided there);
            # the URL value itself is pair-scanned above, so a
            # credential query inside it still refuses. A bare
            # credential name in front of the scheme ("token
            # https://...", "session value is https://...") still
            # refuses.
            segs = [s for s in re.split(
                r"[-_. \t/+\\]+", key.strip().lower()) if s]
            if segs and segs[-1] in ("http", "https") \
                    and value.startswith("//"):
                segs = segs[:-1]
                while segs and segs[-1] in (
                        "is", "are", "was", "were", "at", "via",
                        "see", "the", "a", "an", "to", "for",
                        "in", "on", "docs", "doc"):
                    segs.pop()
                if not segs:
                    continue
                key = " ".join(segs)
            if re.split(r"[-_. \t/+\\]+", key.strip().lower())[-1] in (
                    "authorization", "auth") and \
                    value.lower().strip("\"'`,;.") in (
                        "bearer", "basic") + tuple(_AUTH_ACTIONS):
                continue  # scheme/action word, not a value
            if _key_is_credential_name(key) and not _is_placeholder(
                    value, mode):
                refuse()
        if mode != "identifier":
            # curl userinfo attached form: -u/-U (proxy), empty
            # user included (-u:<v>), optionally quoted
            # (-u"admin:pass" / -u'admin:pass') (B4-R4b)
            for m in re.finditer(
                    r"(?<![\w-])-[uU][\"']?([^\s\"':]{0,64})"
                    r":([^\s\"']+)",
                    variant):
                if not _is_placeholder(m.group(2), mode):
                    refuse()
            for m in _FLAG.finditer(variant):
                key = m.group(1)
                # groups 2-6: explicit separator (=, :, quoted);
                # group 7: bare space-separated word.
                explicit = next((g for g in m.groups()[1:6]
                                 if g is not None), None)
                value = explicit if explicit is not None else (
                    m.group(7) or "")
                if key.lower() in ("user", "proxy-user", "u"):
                    if ":" in value and not _is_placeholder(
                            value.split(":", 1)[1], mode):
                        refuse()
                    continue
                if key.lower() == "auth" and \
                        value.lower().strip("\"'`,;.") in _AUTH_ACTIONS:
                    continue
                if _key_is_credential_name(key):
                    if not value:
                        if mode == "prose":
                            continue
                        refuse()
                    if _is_placeholder(value, mode):
                        continue
                    if mode == "prose" and explicit is None and not (
                            len(value) >= 8 and (
                                any(c.isdigit() for c in value)
                                or any(c in value for c in "._-"))):
                        continue
                    refuse()
    if depth < 2:
        for candidate in _decoded_candidates(folded):
            if candidate != folded:
                _scan_text(candidate, label, "strong", depth + 1)


def _scan_args(args: list, label: str) -> None:
    """Args are scanned element-wise plus adjacent-element forms:
    --api-key <v>, -H 'Authorization: ...', -u user:pass,
    Bearer <v> split across two elements."""
    for i, arg in enumerate(args):
        flag = re.fullmatch(r"--?([A-Za-z][A-Za-z0-9_-]*)", arg)
        # a bare credential flag is judged by its next element
        # below, not as a valueless flag in isolation.
        if not (flag and _key_is_credential_name(flag.group(1))):
            _scan_text(arg, label, "strong")
        nxt = args[i + 1] if i + 1 < len(args) else None
        if flag and _key_is_credential_name(flag.group(1)):
            if nxt is None or not _is_placeholder(nxt, "strong"):
                raise PluginError(
                    400, f"{label} must not contain credential "
                         "values; credentials belong in the Hub "
                         "secret vault")
        if arg in ("-u", "-U", "--user", "--proxy-user") \
                and nxt and ":" in nxt:
            if not _is_placeholder(nxt.split(":", 1)[1], "strong"):
                raise PluginError(
                    400, f"{label} must not contain credential values")
        if arg.lower() in ("bearer", "basic") and nxt:
            if (not _is_placeholder(nxt, "strong")
                    and nxt.lower() not in _BEARER_WORDS):
                raise PluginError(
                    400, f"{label} must not contain credential values")
        if arg.lower() in ("authorization:", "x-api-key:") and nxt:
            if not _is_placeholder(nxt, "strong"):
                raise PluginError(
                    400, f"{label} must not contain credential values")


_PROSE_PATHS = {
    "description", "license", "keywords",
    "author.name", "interface.displayName",
    "interface.shortDescription", "interface.longDescription",
    "interface.developerName", "interface.category",
    "interface.defaultPrompt", "interface.capabilities",
}
_IDENTIFIER_PATHS = {
    "name", "version", "skills", "author.email",
    "interface.brandColor",
    "connectors.id", "connectors.auth",
}


def _scan_normalized(obj, label: str, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            child = f"{path}.{k}" if path else k
            if path == "mcpServers":
                _scan_text(k, "mcpServers name", "identifier")
                _scan_normalized(v, label, "mcpServers.*")
            elif path == "hooks":
                _scan_normalized(v, label, "hooks.*")
            else:
                _scan_normalized(v, label, child)
    elif isinstance(obj, list):
        if path == "mcpServers.*.args":
            _scan_args(obj, label)
            return
        for item in obj:
            _scan_normalized(item, label, path)
    elif isinstance(obj, str):
        if path in _PROSE_PATHS:
            mode = "prose"
        elif path in _IDENTIFIER_PATHS or path.endswith(".env"):
            mode = "identifier"
        else:
            mode = "strong"
        _scan_text(obj, label, mode)


# ------------------------------------------------------------------
# URL and path normalization.
# ------------------------------------------------------------------
def _web_url(value: str, field: str, *, https_only: bool = False,
             allow_bare: bool = False, allow_git: bool = False) -> str:
    """Web URL fields share one rule: http/https only (scheme case
    folded, host folded), no userinfo, no whitespace/control/
    backslash, valid port; a bare host/path is not a URL and is
    refused. Repository also accepts git@host:path and
    ssh://user@host/path (username only, never a password)."""
    if value == "":
        return ""
    if any(c.isspace() or ord(c) < 0x20 or c == "\\"
           or unicodedata.category(c) == "Cf" for c in value):
        raise PluginError(400, f"manifest.{field} url not allowed")
    if allow_git and re.fullmatch(
            r"git@[A-Za-z0-9.-]+:[A-Za-z0-9._~/-]+", value):
        return value
    parsed = urlparse(value)
    scheme = parsed.scheme.lower()
    if scheme:
        allowed = {"https"} if https_only else {"http", "https"}
        if allow_git and scheme == "ssh":
            if (not parsed.username or parsed.password
                    or not parsed.hostname):
                raise PluginError(
                    400, f"manifest.{field} url not allowed")
            return value
        if scheme not in allowed:
            raise PluginError(400, f"manifest.{field} url scheme "
                                   "not allowed")
        if parsed.username or parsed.password or not parsed.hostname:
            raise PluginError(400, f"manifest.{field} url must not "
                                   "carry userinfo")
        try:
            port = parsed.port
        except ValueError:
            raise PluginError(400, f"manifest.{field} url port invalid")
        host = parsed.hostname.lower()
        netloc = f"[{host}]" if ":" in host else host
        if port:
            netloc = f"{netloc}:{port}"
        return urlunparse((scheme, netloc, parsed.path,
                           parsed.params, parsed.query,
                           parsed.fragment))
    if https_only or not allow_bare:
        raise PluginError(400, f"manifest.{field} url must be https")
    first = value.split("/", 1)[0]
    if value.startswith("//") or "@" in first or ":" in first:
        raise PluginError(400, f"manifest.{field} url not allowed")
    return value


def _safe_rel_path(value, field: str) -> str:
    p = _text(value, field, 300)
    decoded = p
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    for candidate in (p, decoded):
        if (not candidate
                or candidate.startswith(("/", "\\", "~"))
                or ".." in candidate.split("/")
                or "\\" in candidate or "\x00" in candidate
                or ":" in candidate
                or any(ord(c) < 0x20 for c in candidate)):
            raise PluginError(
                400, f"manifest.{field} path not allowed")
    return p


def _asset_ref(value: str, field: str) -> str:
    """interface logo/composerIcon: https URL or package-relative
    path; javascript:/data:/scheme-relative/traversal refused."""
    if value == "":
        return ""
    if "://" in value or value.lower().startswith(
            ("javascript:", "data:", "vbscript:")):
        return _web_url(value, field, https_only=True,
                        allow_bare=False)
    return _safe_rel_path(value, field)


def _validate_connectors(conn_in: list, label: str) -> list:
    connectors = []
    seen = set()
    for c in conn_in:
        if not isinstance(c, dict):
            raise PluginError(400, f"{label} entries must be objects")
        cid = c.get("id", _MISSING)
        # strict type: int/float/bool/None/list ids are 400, never
        # str()-coerced into the stored manifest.
        if not isinstance(cid, str) or not _SLUG.match(cid):
            raise PluginError(400, "connector needs slug id")
        auth = c.get("auth", "none")
        if not isinstance(auth, str) or auth not in _AUTH_TYPES:
            raise PluginError(
                400, "connector auth must be oauth/api_key/none")
        if cid in seen:
            raise PluginError(400, f"duplicate connector id: {cid}")
        seen.add(cid)
        connectors.append({"id": cid, "auth": auth})
    return connectors


def validate_manifest(manifest) -> dict:
    """校验并归一 manifest; 返回 {manifest, risk, warnings, sha256}。

    fail-closed 单管线: 凭证键递归拒绝 -> 严格判型 -> URL/路径 ->
    凭证值扫描 -> 白名单规范化。入库与 sha 都只基于规范化结果,
    原始串永不落库 (重复键/未知字段无处藏身)。
    """
    if not isinstance(manifest, dict):
        raise PluginError(400, "manifest must be an object")
    try:
        raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        raise PluginError(400, "manifest must be JSON-shaped")
    if len(raw.encode()) > MAX_MANIFEST_BYTES:
        raise PluginError(400, "manifest too large")
    _reject_credential_keys(manifest)
    warnings = [f"unknown field ignored: {k}"
                for k in sorted(manifest) if k not in _KNOWN_FIELDS]

    name = _text(manifest.get("name", ""), "name", 64)
    if not _SLUG.match(name):
        raise PluginError(400, "manifest.name must be a slug")
    version = _text(manifest.get("version", ""), "version", 64)
    _semver_key(version)

    author_in = _field(manifest, "author", {}, dict, "author")
    author = {k: _text(author_in[k], f"author.{k}", 300)
              for k in sorted(author_in) if k in _AUTHOR_FIELDS}
    if author.get("email") and not _EMAIL.match(author["email"]):
        raise PluginError(400, "manifest.author.email invalid")
    if "url" in author:
        author["url"] = _web_url(author["url"], "author.url")

    keywords = _field(manifest, "keywords", [], list, "keywords")
    if len(keywords) > 50 or not all(
            isinstance(k, str) and 0 < len(k) <= 64
            and k.strip() for k in keywords):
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
        if (not isinstance(srv_name, str) or not _SLUG.match(srv_name)
                or not isinstance(srv, dict)):
            raise PluginError(400, "mcpServers entry invalid")
        env = _field(srv, "env", [], list, f"mcpServers.{srv_name}.env")
        if len(env) > 50 or not all(
                isinstance(e, str) and _ENV_NAME.match(e) for e in env):
            raise PluginError(
                400, "mcpServers env: names only, never values")
        if ("command" in srv) == ("url" in srv):
            raise PluginError(
                400, f"mcpServers.{srv_name} needs exactly one of "
                     "command or url")
        if "command" in srv:
            has_command = True
            command = _text(
                srv["command"], f"mcpServers.{srv_name}.command", 300)
            if not command.strip():
                raise PluginError(
                    400, f"mcpServers.{srv_name}.command must not "
                         "be empty")
            args = _field(srv, "args", [], list,
                          f"mcpServers.{srv_name}.args")
            if len(args) > 100 or not all(
                    isinstance(a, str) and len(a) <= 300 for a in args):
                raise PluginError(
                    400, f"mcpServers.{srv_name}.args invalid")
            entry = {"command": command, "args": list(args)}
        else:
            url = _text(srv["url"], f"mcpServers.{srv_name}.url", 500)
            entry = {"url": _web_url(
                url, f"mcpServers.{srv_name}.url",
                https_only=True, allow_bare=False)}
        if env:
            entry["env"] = list(env)
        mcp[srv_name] = entry

    conn_raw = manifest.get("connectors", _MISSING)
    apps_raw = manifest.get("apps", _MISSING)
    connectors = []
    apps_checked = None
    if conn_raw is not _MISSING:
        if not isinstance(conn_raw, list) or len(conn_raw) > 50:
            raise PluginError(
                400, "manifest.connectors must be a list <=50")
        connectors = _validate_connectors(conn_raw, "manifest.connectors")
    if apps_raw is not _MISSING:
        if not isinstance(apps_raw, list) or len(apps_raw) > 50:
            raise PluginError(400, "manifest.apps must be a list <=50")
        # the alias is fully validated even when connectors wins:
        # a bad-typed apps entry is never silently swallowed.
        apps_checked = _validate_connectors(apps_raw, "manifest.apps")
    if conn_raw is _MISSING and apps_checked is not None:
        connectors = apps_checked

    hooks_in = _field(manifest, "hooks", {}, dict, "hooks")
    hooks = {}
    for event, entries in hooks_in.items():
        if not isinstance(event, str) or event not in _HOOK_EVENTS:
            raise PluginError(400, "unknown hook event")
        if (not isinstance(entries, list) or not entries
                or len(entries) > 20 or not all(
                    isinstance(e, dict)
                    and isinstance(e.get("command"), str)
                    and e["command"].strip()
                    and len(e["command"]) <= 500 for e in entries)):
            raise PluginError(
                400, f"hooks.{event} entries need non-empty command")
        hooks[event] = [{"command": e["command"]} for e in entries]

    iface_in = _field(manifest, "interface", {}, dict, "interface")
    interface = {k: _text(iface_in[k], f"interface.{k}", 500)
                 for k in sorted(iface_in) if k in _INTERFACE_TEXT}
    for url_field in ("websiteURL", "privacyPolicyURL",
                      "termsOfServiceURL"):
        if url_field in interface:
            interface[url_field] = _web_url(
                interface[url_field], f"interface.{url_field}")
    for asset_field in ("logo", "composerIcon"):
        if asset_field in interface:
            interface[asset_field] = _asset_ref(
                interface[asset_field], f"interface.{asset_field}")
    if "defaultPrompt" in iface_in:
        dp = iface_in["defaultPrompt"]
        if isinstance(dp, str):
            interface["defaultPrompt"] = _text(
                dp, "interface.defaultPrompt")
        elif (isinstance(dp, list) and len(dp) <= 10 and all(
                isinstance(x, str) and x.strip() and len(x) <= 500
                for x in dp)):
            interface["defaultPrompt"] = list(dp)
        else:
            raise PluginError(400, "interface.defaultPrompt invalid")
    if "capabilities" in iface_in:
        caps = iface_in["capabilities"]
        if (not isinstance(caps, list) or len(caps) > 50 or not all(
                isinstance(x, str) and 0 < len(x) <= 64
                and x.strip() for x in caps)):
            raise PluginError(400, "interface.capabilities invalid")
        interface["capabilities"] = list(caps)

    risk = "high" if (hooks or has_command) else "low"
    normalized = {
        "name": name, "version": version,
        "description": _text(
            manifest.get("description", ""), "description"),
        "author": author,
        "homepage": _web_url(
            _text(manifest.get("homepage", ""), "homepage"),
            "homepage"),
        "repository": _web_url(
            _text(manifest.get("repository", ""), "repository"),
            "repository", allow_git=True),
        "license": _text(manifest.get("license", ""), "license", 100),
        "keywords": list(keywords), "skills": skills,
        "mcpServers": mcp, "connectors": connectors,
        "hooks": hooks, "interface": interface,
    }
    # Value layer, last before persistence: nothing credential-shaped
    # in any normalized field survives into the stored manifest.
    _scan_normalized(normalized, "manifest")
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


def _col_str(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "ignore")
    if value is None:
        return ""
    return str(value)


def _view(row) -> dict:
    """Read path re-validates the stored manifest: a poisoned or
    pre-fix row degrades to manifest={} + manifest_corrupt instead
    of echoing credential values or 500ing the whole list. The row
    stays uninstallable so an admin can recover it."""
    d = dict(row)
    d["enabled"] = d.get("enabled") in (1, True, "1")
    d["risk_acknowledged"] = d.get("risk_acknowledged") in (1, True, "1")
    corrupt = False
    raw = d.pop("manifest_json", "")
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "ignore")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        d["manifest"] = validate_manifest(parsed)["manifest"]
    except Exception:
        d["manifest"] = {}
        corrupt = True
    for col in ("tenant_id", "plugin_id", "name", "version",
                "manifest_sha256", "risk_ack_version",
                "risk_ack_sha256", "installed_at", "updated_at"):
        if col in d:
            d[col] = _col_str(d[col])
    if d.get("risk") not in ("low", "high"):
        d["risk"] = "high"
        corrupt = True
    source = _col_str(d.get("source", ""))
    try:
        _scan_text(source, "source", "strong")
    except PluginError:
        source = ""
        corrupt = True
    d["source"] = source
    for col in ("name", "version"):
        try:
            _scan_text(d.get(col, ""), col, "identifier")
        except PluginError:
            d[col] = ""
            corrupt = True
    if corrupt:
        d["manifest_corrupt"] = True
    return d


def _get(conn, tenant_id: str, plugin_id: str):
    return conn.execute(
        "SELECT * FROM plugin_installs WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id)).fetchone()


def install(tenant_id: str, manifest, *, acknowledge_risk: bool = False,
            allow_downgrade: bool = False, source: str = "") -> dict:
    """安装/升级插件记录。幂等: 同版本重装只刷新 manifest 快照。

    high 风险须 acknowledge_risk, ack 绑版本+sha 双绑; 装完默认
    停用 (已启用的完全相同包重装保持启用, 换包 high 回到停用)。
    source 非字符串归一为空, 字符串带凭证形状 400 不落库。
    """
    checked = validate_manifest(manifest)
    if isinstance(source, str) and source:
        _scan_text(source, "source", "strong")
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
    调用方提供, 结果只作提示不驱动自动更新; 市场三层在第三期。
    非字符串/坏 semver 一律 400, 不 500。"""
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
