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

校验判据 (格式白名单根修, 设计 v1-v2.3 定版): 拒绝只来自
(i) 字段格式违规, (ii) 精确凭据标签绑定字面值, (iii) 强形凭据
值。名字本身不是凭据值, 不识别英文语义变形。管线五步顺序固定:
原始层 (精确键 + 强形, 含剥离字段) -> 逐字段格式白名单 ->
白名单规范化 -> 结构复扫 (强形 + 精确标签绑定, 强/prose 两档)
-> 落库与回显 (sha 只基于规范化结果, 原始串永不落库)。未知
顶层字段忽略回 warnings (只回显合形字段名), 嵌套多余字段剥离。
描述性名字绑普通值、精确标签变形 (复数/leet/近义) 放行记已知
限制。读路径逐列格式复检, 坏行降级清空不回显、不 500, 行保留
可卸载。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import shlex
import unicodedata
from decimal import Decimal, InvalidOperation
from functools import lru_cache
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
# One depth discipline for every manifest traversal (raw
# scan, bound judgment, placeholder scan, structural
# precheck): nesting past this is a format refusal,
# never a RecursionError (gate3 Q3).
_MAX_DEPTH = 32
_KNOWN_FIELDS = {
    "name", "version", "description", "author", "homepage",
    "repository", "license", "keywords", "skills", "mcpServers",
    "apps", "connectors", "hooks", "interface",
}
_SLUG = re.compile(r"^[a-z0-9]+([-_][a-z0-9]+)*$")
_TAG = _SLUG
# semver 2.0.0 strict: core/prerelease numeric identifiers carry no
# leading zero and no empty identifier anywhere (build included).
_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$")
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HOOK_EVENTS = {
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "Stop", "SubagentStop",
}
_AUTH_TYPES = {"oauth", "api_key", "none"}
_AUTHOR_FIELDS = {"name", "email", "url"}
_INTERFACE_TEXT = {
    "displayName", "shortDescription", "longDescription",
    "developerName", "category", "websiteURL", "privacyPolicyURL",
    "termsOfServiceURL", "brandColor", "composerIcon", "logo",
}
_MISSING = object()
_BRAND_COLOR = re.compile(r"^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|"
                          r"[0-9A-Fa-f]{8})$")
_LICENSE_WORD = re.compile(r"^[A-Za-z0-9.+-]+$")
_WARN_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TIMESTAMP = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(\.\d{1,6})?(Z|[+-]\d{2}:\d{2}|[+-]\d{4}|[+-]\d{2})$")


class PluginError(Exception):
    """Rejection with a distinguishable source (design v1 s0):
    (i) "format" field-format violation, (ii) "exact-label"
    exact credential label bound to a literal, (iii)
    "strong-form" strong-form credential value. The source is
    carried on the exception and appended to the message as
    [source=...]; the rejected value/key is never echoed.
    Lifecycle errors (403/404/409) carry source=None."""

    def __init__(self, status: int, message: str, source=None):
        if source is None and status == 400:
            source = "format"
        if source is not None:
            message = f"{message} [source={source}]"
        super().__init__(message)
        self.status = status
        self.message = message
        self.source = source


class _RawInt(int):
    """JSON integer preserving its source token text (K1b raw
    counting). A token past the int<->str digit limit keeps a
    sentinel magnitude; the raw text still judges."""

    def __new__(cls, raw: str):
        try:
            value = int(raw)
        except ValueError:
            value = -(10 ** 30) if raw.startswith("-") else 10 ** 30
        obj = super().__new__(cls, value)
        obj.raw = raw
        return obj


class _RawFloat(float):
    """JSON float preserving its source token text (K1b: 12.30
    and 1e-999 judge on the source token, not the float)."""

    def __new__(cls, raw: str):
        obj = super().__new__(cls, float(raw))
        obj.raw = raw
        return obj


def loads_preserving_number_tokens(text):
    """json.loads keeping numeric source tokens (K1b plumbing
    for the install route and stored-manifest re-check)."""
    return json.loads(text, parse_int=_RawInt, parse_float=_RawFloat)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _semver_key(version) -> tuple:
    # type + length first: a non-string or a huge digit string is a
    # 400, never a TypeError/ValueError escaping as 500. The raw
    # value is not echoed back in the error.
    if not isinstance(version, str) or len(version) > 64:
        raise PluginError(400, "manifest.version must be semver (e.g. 1.0.0)")
    m = _SEMVER.match(version)
    if not m:
        raise PluginError(400, "manifest.version must be semver (e.g. 1.0.0)")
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
        raise PluginError(400, f"manifest.{field} must be a string <={cap} (e.g. demo)")
    return value


# ------------------------------------------------------------------
# Credential keys: recursive, iterative (deep unknown fields cannot
# blow the stack), key names folded before judging.
# ------------------------------------------------------------------
_CONFUSABLES = str.maketrans({
    # Cyrillic / Ukrainian / Greek homoglyphs of Latin letters
    # (skeleton folding, one fixed table for every name).
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "к": "k", "м": "m", "н": "h", "т": "t", "в": "b",
    "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
    "п": "n", "г": "r", "П": "N",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X", "І": "I",
    "Ї": "I", "Ј": "J", "Ѕ": "S",
    "α": "a", "ο": "o", "ρ": "p", "τ": "t", "κ": "k", "ν": "v",
    "ε": "e", "ι": "i", "υ": "u", "χ": "x", "Α": "A", "Β": "B",
    "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
    "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X", "Ζ": "Z",
    "ı": "i", "ℓ": "l",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "−": "-",
})
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍﻿"), None)
# PEM header, one structural grammar (gate3 Q2): dash run
# (>=3), BEGIN, label words, PRIVATE KEY, optional BLOCK,
# optional closing dash run; case-insensitive, whitespace
# runs (incl. literal \n/\r/\t spellings) tolerated between
# every token. Covers RSA/EC/OPENSSH/PGP/ENCRYPTED and
# bare PRIVATE KEY with no per-variant literals.
# Linear-time form (split-scope B-PERF-SPLIT): every run
# that can be long (dash runs, separator runs, label
# words and their hyphen segments) is possessive, and a
# match may only start at the head of a dash run
# ((?<!-)), so a long dash/separator/label string is
# scanned once, never re-scanned from each position or
# re-partitioned by backtracking. The label-word loop
# itself stays lazy so a label word spelled PRIVATE
# still lets the following PRIVATE KEY terminate the
# header; its backtracking is over word count only,
# each step consuming one whole word. KEY/BLOCK carry
# a word boundary so PRIVATE KEYY is prose, not a header.
_PEM_SEP = r"(?:\s|\\[nrt])"
_PEM_RE = (r"(?<!-)-{3,}+" + _PEM_SEP + r"*+BEGIN"
           r"(?:" + _PEM_SEP + r"++[A-Z0-9]++"
           r"(?:-[A-Z0-9]++)*+)*?"
           + _PEM_SEP + r"++PRIVATE" + _PEM_SEP + r"++KEY\b"
           r"(?:" + _PEM_SEP + r"++BLOCK\b)?+"
           r"(?:" + _PEM_SEP + r"*+-{3,}+)?+")
_PEM_PATTERN = re.compile(_PEM_RE, re.I)
_BEGIN_PATTERN = re.compile(r"begin", re.I)


def _contains_pem_header(text: str) -> bool:
    """The one PEM gate for every scan (strong-form,
    placeholder-inner, rot13 re-scan), equivalent to the
    PEM regex itself (B-GATE-SPLIT): the BEGIN precheck
    must accept every spelling the re.I grammar accepts.
    "begin" in text.lower() alone misses BEG\u0130N /
    BEG\u0131N (re.I matches \u0130/\u0131 for I, lower()
    maps neither to i), so a lower() miss on non-ASCII
    text falls through to the same re.I begin search;
    on ASCII text lower() is already exact. No BEGIN
    spelling, no PEM regex run at all."""
    if "begin" not in text.lower() and (
            text.isascii()
            or not _BEGIN_PATTERN.search(text)):
        return False
    return bool(_PEM_PATTERN.search(text))


def _fold(text: str) -> str:
    """Detection-only folding, one fixed order: NFKD decompose
    first (so a combining mark cannot hide inside a composed
    letter), strip format/combining marks (zero width, soft
    hyphen, word joiner, accents), fold confusable skeletons,
    then recompose. A credential shape cannot be split in two
    by any of those spellings."""
    if text.isascii():
        return text
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(
        c for c in decomposed.translate(_ZERO_WIDTH)
        if unicodedata.category(c) not in ("Cf", "Mn"))
    return unicodedata.normalize(
        "NFKC", stripped.translate(_CONFUSABLES))



# ------------------------------------------------------------------
# Credential judgment, owner decision A (2026-12-18): two layers

_EXACT_LABELS = frozenset((
    'accessapikey', 'accessauth', 'accessauthorization', 'accesscert',
    'accesscode', 'accesscookie', 'accesscredential', 'accesscredentials',
    'accesskey', 'accesskeyid', 'accessmnemonic', 'accessotp', 'accesspasscode',
    'accesspassphrase', 'accesspasswd', 'accesspassword', 'accesspsk',
    'accesssecret', 'accesssession', 'accesssignature', 'accesstoken',
    'accesstotp', 'accountapikey', 'accountauth', 'accountauthorization',
    'accountcert', 'accountcode', 'accountcookie', 'accountcredential',
    'accountcredentials', 'accountkey', 'accountmnemonic', 'accountotp',
    'accountpasscode', 'accountpassphrase', 'accountpasswd', 'accountpassword',
    'accountpsk', 'accountsecret', 'accountsession', 'accountsignature',
    'accounttoken', 'accounttotp', 'adminapikey', 'adminauth',
    'adminauthorization', 'admincert', 'admincode', 'admincookie',
    'admincredential', 'admincredentials', 'adminkey', 'adminmnemonic',
    'adminotp', 'adminpasscode', 'adminpassphrase', 'adminpasswd',
    'adminpassword', 'adminpsk', 'adminsecret', 'adminsession',
    'adminsignature', 'admintoken', 'admintotp', 'alarmkey', 'apiapikey',
    'apiauth', 'apiauthorization', 'apicert', 'apicode', 'apicookie',
    'apicredential', 'apicredentials', 'apikey', 'apimnemonic', 'apiotp',
    'apipasscode', 'apipassphrase', 'apipasswd', 'apipassword', 'apipsk',
    'apisecret', 'apisession', 'apisignature', 'apitoken', 'apitotp', 'appkey',
    'applicationkey', 'appsecret', 'aspsessionid', 'authapikey', 'authauth',
    'authauthorization', 'authcert', 'authcode', 'authcookie', 'authcredential',
    'authcredentials', 'authenticationapikey', 'authenticationauth',
    'authenticationauthorization', 'authenticationcert', 'authenticationcode',
    'authenticationcookie', 'authenticationcredential',
    'authenticationcredentials', 'authenticationkey', 'authenticationmnemonic',
    'authenticationotp', 'authenticationpasscode', 'authenticationpassphrase',
    'authenticationpasswd', 'authenticationpassword', 'authenticationpsk',
    'authenticationsecret', 'authenticationsession', 'authenticationsignature',
    'authenticationtoken', 'authenticationtotp', 'authkey', 'authmnemonic',
    'authorization', 'authotp', 'authpasscode', 'authpassphrase', 'authpasswd',
    'authpassword', 'authpsk', 'authsecret', 'authsession', 'authsignature',
    'authtoken', 'authtotp', 'awsaccesskeyid', 'awssecretaccesskey',
    'backupapikey', 'backupauth', 'backupauthorization', 'backupcert',
    'backupcode', 'backupcookie', 'backupcredential', 'backupcredentials',
    'backupkey', 'backupmnemonic', 'backupotp', 'backuppasscode',
    'backuppassphrase', 'backuppasswd', 'backuppassword', 'backuppsk',
    'backupsecret', 'backupsession', 'backupsignature', 'backuptoken',
    'backuptotp', 'bacnetapikey', 'bacnetauth', 'bacnetauthorization',
    'bacnetcert', 'bacnetcode', 'bacnetcookie', 'bacnetcredential',
    'bacnetcredentials', 'bacnetkey', 'bacnetmnemonic', 'bacnetotp',
    'bacnetpasscode', 'bacnetpassphrase', 'bacnetpasswd', 'bacnetpassword',
    'bacnetpsk', 'bacnetsecret', 'bacnetsession', 'bacnetsignature',
    'bacnettoken', 'bacnettotp', 'bearer', 'bearerapikey', 'bearerauth',
    'bearerauthorization', 'bearercert', 'bearercode', 'bearercookie',
    'bearercredential', 'bearercredentials', 'bearerkey', 'bearermnemonic',
    'bearerotp', 'bearerpasscode', 'bearerpassphrase', 'bearerpasswd',
    'bearerpassword', 'bearerpsk', 'bearersecret', 'bearersession',
    'bearersignature', 'bearertoken', 'bearertotp', 'bluetoothapikey',
    'bluetoothauth', 'bluetoothauthorization', 'bluetoothcert', 'bluetoothcode',
    'bluetoothcookie', 'bluetoothcredential', 'bluetoothcredentials',
    'bluetoothkey', 'bluetoothmnemonic', 'bluetoothotp', 'bluetoothpasscode',
    'bluetoothpassphrase', 'bluetoothpasswd', 'bluetoothpassword',
    'bluetoothpsk', 'bluetoothsecret', 'bluetoothsession', 'bluetoothsignature',
    'bluetoothtoken', 'bluetoothtotp', 'broadbandapikey', 'broadbandauth',
    'broadbandauthorization', 'broadbandcert', 'broadbandcode',
    'broadbandcookie', 'broadbandcredential', 'broadbandcredentials',
    'broadbandkey', 'broadbandmnemonic', 'broadbandotp', 'broadbandpasscode',
    'broadbandpassphrase', 'broadbandpasswd', 'broadbandpassword',
    'broadbandpsk', 'broadbandsecret', 'broadbandsession', 'broadbandsignature',
    'broadbandtoken', 'broadbandtotp', 'cameraapikey', 'cameraauth',
    'cameraauthorization', 'cameracert', 'cameracode', 'cameracookie',
    'cameracredential', 'cameracredentials', 'camerakey', 'cameramnemonic',
    'cameraotp', 'camerapasscode', 'camerapassphrase', 'camerapasswd',
    'camerapassword', 'camerapsk', 'camerasecret', 'camerasession',
    'camerasignature', 'cameratoken', 'cameratotp', 'cellularapikey',
    'cellularauth', 'cellularauthorization', 'cellularcert', 'cellularcode',
    'cellularcookie', 'cellularcredential', 'cellularcredentials',
    'cellularkey', 'cellularmnemonic', 'cellularotp', 'cellularpasscode',
    'cellularpassphrase', 'cellularpasswd', 'cellularpassword', 'cellularpsk',
    'cellularsecret', 'cellularsession', 'cellularsignature', 'cellulartoken',
    'cellulartotp', 'certificateapikey', 'certificateauth',
    'certificateauthorization', 'certificatecert', 'certificatecode',
    'certificatecookie', 'certificatecredential', 'certificatecredentials',
    'certificatekey', 'certificatemnemonic', 'certificateotp',
    'certificatepasscode', 'certificatepassphrase', 'certificatepasswd',
    'certificatepassword', 'certificatepsk', 'certificatesecret',
    'certificatesession', 'certificatesignature', 'certificatetoken',
    'certificatetotp', 'clientapikey', 'clientauth', 'clientauthorization',
    'clientcert', 'clientcode', 'clientcookie', 'clientcredential',
    'clientcredentials', 'clientkey', 'clientmnemonic', 'clientotp',
    'clientpasscode', 'clientpassphrase', 'clientpasswd', 'clientpassword',
    'clientpsk', 'clientsecret', 'clientsession', 'clientsignature',
    'clienttoken', 'clienttotp', 'cloudapikey', 'cloudauth',
    'cloudauthorization', 'cloudcert', 'cloudcode', 'cloudcookie',
    'cloudcredential', 'cloudcredentials', 'cloudkey', 'cloudmnemonic',
    'cloudotp', 'cloudpasscode', 'cloudpassphrase', 'cloudpasswd',
    'cloudpassword', 'cloudpsk', 'cloudsecret', 'cloudsession',
    'cloudsignature', 'cloudtoken', 'cloudtotp', 'clusterapikey', 'clusterauth',
    'clusterauthorization', 'clustercert', 'clustercode', 'clustercookie',
    'clustercredential', 'clustercredentials', 'clusterkey', 'clustermnemonic',
    'clusterotp', 'clusterpasscode', 'clusterpassphrase', 'clusterpasswd',
    'clusterpassword', 'clusterpsk', 'clustersecret', 'clustersession',
    'clustersignature', 'clustertoken', 'clustertotp', 'confirmationapikey',
    'confirmationauth', 'confirmationauthorization', 'confirmationcert',
    'confirmationcode', 'confirmationcookie', 'confirmationcredential',
    'confirmationcredentials', 'confirmationkey', 'confirmationmnemonic',
    'confirmationotp', 'confirmationpasscode', 'confirmationpassphrase',
    'confirmationpasswd', 'confirmationpassword', 'confirmationpsk',
    'confirmationsecret', 'confirmationsession', 'confirmationsignature',
    'confirmationtoken', 'confirmationtotp', 'consentapikey', 'consentauth',
    'consentauthorization', 'consentcert', 'consentcode', 'consentcookie',
    'consentcredential', 'consentcredentials', 'consentkey', 'consentmnemonic',
    'consentotp', 'consentpasscode', 'consentpassphrase', 'consentpasswd',
    'consentpassword', 'consentpsk', 'consentsecret', 'consentsession',
    'consentsignature', 'consenttoken', 'consenttotp', 'consumersecret',
    'cookie', 'credential', 'credentials', 'csrfapikey', 'csrfauth',
    'csrfauthorization', 'csrfcert', 'csrfcode', 'csrfcookie', 'csrfcredential',
    'csrfcredentials', 'csrfkey', 'csrfmnemonic', 'csrfotp', 'csrfpasscode',
    'csrfpassphrase', 'csrfpasswd', 'csrfpassword', 'csrfpsk', 'csrfsecret',
    'csrfsession', 'csrfsignature', 'csrftoken', 'csrftotp', 'cvc', 'cvv',
    'databaseapikey', 'databaseauth', 'databaseauthorization', 'databasecert',
    'databasecode', 'databasecookie', 'databasecredential',
    'databasecredentials', 'databasekey', 'databasemnemonic', 'databaseotp',
    'databasepasscode', 'databasepassphrase', 'databasepasswd',
    'databasepassword', 'databasepsk', 'databasesecret', 'databasesession',
    'databasesignature', 'databasetoken', 'databasetotp', 'deadboltkey',
    'deviceapikey', 'deviceauth', 'deviceauthorization', 'devicecert',
    'devicecode', 'devicecookie', 'devicecredential', 'devicecredentials',
    'devicekey', 'devicemnemonic', 'deviceotp', 'devicepasscode',
    'devicepassphrase', 'devicepasswd', 'devicepassword', 'devicepsk',
    'devicesecret', 'devicesession', 'devicesignature', 'devicetoken',
    'devicetotp', 'domainapikey', 'domainauth', 'domainauthorization',
    'domaincert', 'domaincode', 'domaincookie', 'domaincredential',
    'domaincredentials', 'domainkey', 'domainmnemonic', 'domainotp',
    'domainpasscode', 'domainpassphrase', 'domainpasswd', 'domainpassword',
    'domainpsk', 'domainsecret', 'domainsession', 'domainsignature',
    'domaintoken', 'domaintotp', 'doorkey', 'edgeapikey', 'edgeauth',
    'edgeauthorization', 'edgecert', 'edgecode', 'edgecookie', 'edgecredential',
    'edgecredentials', 'edgekey', 'edgemnemonic', 'edgeotp', 'edgepasscode',
    'edgepassphrase', 'edgepasswd', 'edgepassword', 'edgepsk', 'edgesecret',
    'edgesession', 'edgesignature', 'edgetoken', 'edgetotp', 'encryptionapikey',
    'encryptionauth', 'encryptionauthorization', 'encryptioncert',
    'encryptioncode', 'encryptioncookie', 'encryptioncredential',
    'encryptioncredentials', 'encryptionkey', 'encryptionmnemonic',
    'encryptionotp', 'encryptionpasscode', 'encryptionpassphrase',
    'encryptionpasswd', 'encryptionpassword', 'encryptionpsk',
    'encryptionsecret', 'encryptionsession', 'encryptionsignature',
    'encryptiontoken', 'encryptiontotp', 'entrykey', 'ethernetapikey',
    'ethernetauth', 'ethernetauthorization', 'ethernetcert', 'ethernetcode',
    'ethernetcookie', 'ethernetcredential', 'ethernetcredentials',
    'ethernetkey', 'ethernetmnemonic', 'ethernetotp', 'ethernetpasscode',
    'ethernetpassphrase', 'ethernetpasswd', 'ethernetpassword', 'ethernetpsk',
    'ethernetsecret', 'ethernetsession', 'ethernetsignature', 'ethernettoken',
    'ethernettotp', 'fiberapikey', 'fiberauth', 'fiberauthorization',
    'fibercert', 'fibercode', 'fibercookie', 'fibercredential',
    'fibercredentials', 'fiberkey', 'fibermnemonic', 'fiberotp',
    'fiberpasscode', 'fiberpassphrase', 'fiberpasswd', 'fiberpassword',
    'fiberpsk', 'fibersecret', 'fibersession', 'fibersignature', 'fibertoken',
    'fibertotp', 'firewallapikey', 'firewallauth', 'firewallauthorization',
    'firewallcert', 'firewallcode', 'firewallcookie', 'firewallcredential',
    'firewallcredentials', 'firewallkey', 'firewallmnemonic', 'firewallotp',
    'firewallpasscode', 'firewallpassphrase', 'firewallpasswd',
    'firewallpassword', 'firewallpsk', 'firewallsecret', 'firewallsession',
    'firewallsignature', 'firewalltoken', 'firewalltotp', 'formkey', 'gatekey',
    'gatewayapikey', 'gatewayauth', 'gatewayauthorization', 'gatewaycert',
    'gatewaycode', 'gatewaycookie', 'gatewaycredential', 'gatewaycredentials',
    'gatewaykey', 'gatewaymnemonic', 'gatewayotp', 'gatewaypasscode',
    'gatewaypassphrase', 'gatewaypasswd', 'gatewaypassword', 'gatewaypsk',
    'gatewaysecret', 'gatewaysession', 'gatewaysignature', 'gatewaytoken',
    'gatewaytotp', 'gpgapikey', 'gpgauth', 'gpgauthorization', 'gpgcert',
    'gpgcode', 'gpgcookie', 'gpgcredential', 'gpgcredentials', 'gpgkey',
    'gpgmnemonic', 'gpgotp', 'gpgpasscode', 'gpgpassphrase', 'gpgpasswd',
    'gpgpassword', 'gpgpsk', 'gpgsecret', 'gpgsession', 'gpgsignature',
    'gpgtoken', 'gpgtotp', 'groupapikey', 'groupauth', 'groupauthorization',
    'groupcert', 'groupcode', 'groupcookie', 'groupcredential',
    'groupcredentials', 'groupkey', 'groupmnemonic', 'groupotp',
    'grouppasscode', 'grouppassphrase', 'grouppasswd', 'grouppassword',
    'grouppsk', 'groupsecret', 'groupsession', 'groupsignature', 'grouptoken',
    'grouptotp', 'hostapikey', 'hostauth', 'hostauthorization', 'hostcert',
    'hostcode', 'hostcookie', 'hostcredential', 'hostcredentials', 'hostkey',
    'hostmnemonic', 'hostotp', 'hostpasscode', 'hostpassphrase', 'hostpasswd',
    'hostpassword', 'hostpsk', 'hostsecret', 'hostsession', 'hostsignature',
    'hosttoken', 'hosttotp', 'hotspotapikey', 'hotspotauth',
    'hotspotauthorization', 'hotspotcert', 'hotspotcode', 'hotspotcookie',
    'hotspotcredential', 'hotspotcredentials', 'hotspotkey', 'hotspotmnemonic',
    'hotspototp', 'hotspotpasscode', 'hotspotpassphrase', 'hotspotpasswd',
    'hotspotpassword', 'hotspotpsk', 'hotspotsecret', 'hotspotsession',
    'hotspotsignature', 'hotspottoken', 'hotspottotp', 'iban', 'idapikey',
    'idauth', 'idauthorization', 'idcert', 'idcode', 'idcookie', 'idcredential',
    'idcredentials', 'identityapikey', 'identityauth', 'identityauthorization',
    'identitycert', 'identitycode', 'identitycookie', 'identitycredential',
    'identitycredentials', 'identitykey', 'identitymnemonic', 'identityotp',
    'identitypasscode', 'identitypassphrase', 'identitypasswd',
    'identitypassword', 'identitypsk', 'identitysecret', 'identitysession',
    'identitysignature', 'identitytoken', 'identitytotp', 'idkey', 'idmnemonic',
    'idotp', 'idpasscode', 'idpassphrase', 'idpasswd', 'idpassword', 'idpsk',
    'idsecret', 'idsession', 'idsignature', 'idtoken', 'idtotp',
    'insteonapikey', 'insteonauth', 'insteonauthorization', 'insteoncert',
    'insteoncode', 'insteoncookie', 'insteoncredential', 'insteoncredentials',
    'insteonkey', 'insteonmnemonic', 'insteonotp', 'insteonpasscode',
    'insteonpassphrase', 'insteonpasswd', 'insteonpassword', 'insteonpsk',
    'insteonsecret', 'insteonsession', 'insteonsignature', 'insteontoken',
    'insteontotp', 'internetapikey', 'internetauth', 'internetauthorization',
    'internetcert', 'internetcode', 'internetcookie', 'internetcredential',
    'internetcredentials', 'internetkey', 'internetmnemonic', 'internetotp',
    'internetpasscode', 'internetpassphrase', 'internetpasswd',
    'internetpassword', 'internetpsk', 'internetsecret', 'internetsession',
    'internetsignature', 'internettoken', 'internettotp', 'invitekey',
    'jsessionapikey', 'jsessionauth', 'jsessionauthorization', 'jsessioncert',
    'jsessioncode', 'jsessioncookie', 'jsessioncredential',
    'jsessioncredentials', 'jsessionid', 'jsessionkey', 'jsessionmnemonic',
    'jsessionotp', 'jsessionpasscode', 'jsessionpassphrase', 'jsessionpasswd',
    'jsessionpassword', 'jsessionpsk', 'jsessionsecret', 'jsessionsession',
    'jsessionsignature', 'jsessiontoken', 'jsessiontotp', 'jwt', 'kernelapikey',
    'kernelauth', 'kernelauthorization', 'kernelcert', 'kernelcode',
    'kernelcookie', 'kernelcredential', 'kernelcredentials', 'kernelkey',
    'kernelmnemonic', 'kernelotp', 'kernelpasscode', 'kernelpassphrase',
    'kernelpasswd', 'kernelpassword', 'kernelpsk', 'kernelsecret',
    'kernelsession', 'kernelsignature', 'kerneltoken', 'kerneltotp',
    'keypadkey', 'lanapikey', 'lanauth', 'lanauthorization', 'lancert',
    'lancode', 'lancookie', 'lancredential', 'lancredentials', 'lankey',
    'lanmnemonic', 'lanotp', 'lanpasscode', 'lanpassphrase', 'lanpasswd',
    'lanpassword', 'lanpsk', 'lansecret', 'lansession', 'lansignature',
    'lantoken', 'lantotp', 'lockkey', 'loginapikey', 'loginauth',
    'loginauthorization', 'logincert', 'logincode', 'logincookie',
    'logincredential', 'logincredentials', 'loginkey', 'loginmnemonic',
    'loginotp', 'loginpasscode', 'loginpassphrase', 'loginpasswd',
    'loginpassword', 'loginpsk', 'loginsecret', 'loginsession',
    'loginsignature', 'logintoken', 'logintotp', 'lorawanapikey', 'lorawanauth',
    'lorawanauthorization', 'lorawancert', 'lorawancode', 'lorawancookie',
    'lorawancredential', 'lorawancredentials', 'lorawankey', 'lorawanmnemonic',
    'lorawanotp', 'lorawanpasscode', 'lorawanpassphrase', 'lorawanpasswd',
    'lorawanpassword', 'lorawanpsk', 'lorawansecret', 'lorawansession',
    'lorawansignature', 'lorawantoken', 'lorawantotp', 'masterapikey',
    'masterauth', 'masterauthorization', 'mastercert', 'mastercode',
    'mastercookie', 'mastercredential', 'mastercredentials', 'masterkey',
    'mastermnemonic', 'masterotp', 'masterpasscode', 'masterpassphrase',
    'masterpasswd', 'masterpassword', 'masterpsk', 'mastersecret',
    'mastersession', 'mastersignature', 'mastertoken', 'mastertotp',
    'matterapikey', 'matterauth', 'matterauthorization', 'mattercert',
    'mattercode', 'mattercookie', 'mattercredential', 'mattercredentials',
    'matterkey', 'mattermnemonic', 'matterotp', 'matterpasscode',
    'matterpassphrase', 'matterpasswd', 'matterpassword', 'matterpsk',
    'mattersecret', 'mattersession', 'mattersignature', 'mattertoken',
    'mattertotp', 'merchantkey', 'meshapikey', 'meshauth', 'meshauthorization',
    'meshcert', 'meshcode', 'meshcookie', 'meshcredential', 'meshcredentials',
    'meshkey', 'meshmnemonic', 'meshotp', 'meshpasscode', 'meshpassphrase',
    'meshpasswd', 'meshpassword', 'meshpsk', 'meshsecret', 'meshsession',
    'meshsignature', 'meshtoken', 'meshtotp', 'mfaapikey', 'mfaauth',
    'mfaauthorization', 'mfacert', 'mfacode', 'mfacookie', 'mfacredential',
    'mfacredentials', 'mfakey', 'mfamnemonic', 'mfaotp', 'mfapasscode',
    'mfapassphrase', 'mfapasswd', 'mfapassword', 'mfapsk', 'mfasecret',
    'mfasession', 'mfasignature', 'mfatoken', 'mfatotp', 'mnemonic',
    'modbusapikey', 'modbusauth', 'modbusauthorization', 'modbuscert',
    'modbuscode', 'modbuscookie', 'modbuscredential', 'modbuscredentials',
    'modbuskey', 'modbusmnemonic', 'modbusotp', 'modbuspasscode',
    'modbuspassphrase', 'modbuspasswd', 'modbuspassword', 'modbuspsk',
    'modbussecret', 'modbussession', 'modbussignature', 'modbustoken',
    'modbustotp', 'modemapikey', 'modemauth', 'modemauthorization', 'modemcert',
    'modemcode', 'modemcookie', 'modemcredential', 'modemcredentials',
    'modemkey', 'modemmnemonic', 'modemotp', 'modempasscode', 'modempassphrase',
    'modempasswd', 'modempassword', 'modempsk', 'modemsecret', 'modemsession',
    'modemsignature', 'modemtoken', 'modemtotp', 'motionkey', 'networkapikey',
    'networkauth', 'networkauthorization', 'networkcert', 'networkcode',
    'networkcookie', 'networkcredential', 'networkcredentials', 'networkkey',
    'networkmnemonic', 'networkotp', 'networkpasscode', 'networkpassphrase',
    'networkpasswd', 'networkpassword', 'networkpsk', 'networksecret',
    'networksession', 'networksignature', 'networktoken', 'networktotp',
    'nodeapikey', 'nodeauth', 'nodeauthorization', 'nodecert', 'nodecode',
    'nodecookie', 'nodecredential', 'nodecredentials', 'nodekey',
    'nodemnemonic', 'nodeotp', 'nodepasscode', 'nodepassphrase', 'nodepasswd',
    'nodepassword', 'nodepsk', 'nodesecret', 'nodesession', 'nodesignature',
    'nodetoken', 'nodetotp', 'oauthapikey', 'oauthauth', 'oauthauthorization',
    'oauthcert', 'oauthcode', 'oauthcookie', 'oauthcredential',
    'oauthcredentials', 'oauthkey', 'oauthmnemonic', 'oauthotp',
    'oauthpasscode', 'oauthpassphrase', 'oauthpasswd', 'oauthpassword',
    'oauthpsk', 'oauthsecret', 'oauthsession', 'oauthsignature', 'oauthtoken',
    'oauthtotp', 'organizationkey', 'orgkey', 'otp', 'otpapikey', 'otpauth',
    'otpauthorization', 'otpcert', 'otpcode', 'otpcookie', 'otpcredential',
    'otpcredentials', 'otpkey', 'otpmnemonic', 'otpotp', 'otppasscode',
    'otppassphrase', 'otppasswd', 'otppassword', 'otppsk', 'otpsecret',
    'otpsession', 'otpsignature', 'otptoken', 'otptotp', 'partnerkey', 'pass',
    'passapikey', 'passauth', 'passauthorization', 'passcert', 'passcode',
    'passcookie', 'passcredential', 'passcredentials', 'passkey',
    'passmnemonic', 'passotp', 'passpasscode', 'passpassphrase', 'passpasswd',
    'passpassword', 'passphrase', 'passpsk', 'passsecret', 'passsession',
    'passsignature', 'passtoken', 'passtotp', 'passwd', 'password', 'pgpapikey',
    'pgpauth', 'pgpauthorization', 'pgpcert', 'pgpcode', 'pgpcookie',
    'pgpcredential', 'pgpcredentials', 'pgpkey', 'pgpmnemonic', 'pgpotp',
    'pgppasscode', 'pgppassphrase', 'pgppasswd', 'pgppassword', 'pgppsk',
    'pgpsecret', 'pgpsession', 'pgpsignature', 'pgptoken', 'pgptotp',
    'phpsessid', 'pin', 'principalapikey', 'principalauth',
    'principalauthorization', 'principalcert', 'principalcode',
    'principalcookie', 'principalcredential', 'principalcredentials',
    'principalkey', 'principalmnemonic', 'principalotp', 'principalpasscode',
    'principalpassphrase', 'principalpasswd', 'principalpassword',
    'principalpsk', 'principalsecret', 'principalsession', 'principalsignature',
    'principaltoken', 'principaltotp', 'printerapikey', 'printerauth',
    'printerauthorization', 'printercert', 'printercode', 'printercookie',
    'printercredential', 'printercredentials', 'printerkey', 'printermnemonic',
    'printerotp', 'printerpasscode', 'printerpassphrase', 'printerpasswd',
    'printerpassword', 'printerpsk', 'printersecret', 'printersession',
    'printersignature', 'printertoken', 'printertotp', 'privateapikey',
    'privateauth', 'privateauthorization', 'privatecert', 'privatecode',
    'privatecookie', 'privatecredential', 'privatecredentials', 'privatekey',
    'privatemnemonic', 'privateotp', 'privatepasscode', 'privatepassphrase',
    'privatepasswd', 'privatepassword', 'privatepsk', 'privatesecret',
    'privatesession', 'privatesignature', 'privatetoken', 'privatetotp',
    'projectkey', 'proxyapikey', 'proxyauth', 'proxyauthorization', 'proxycert',
    'proxycode', 'proxycookie', 'proxycredential', 'proxycredentials',
    'proxykey', 'proxymnemonic', 'proxyotp', 'proxypasscode', 'proxypassphrase',
    'proxypasswd', 'proxypassword', 'proxypsk', 'proxysecret', 'proxysession',
    'proxysignature', 'proxytoken', 'proxytotp', 'psk', 'pwd', 'realmapikey',
    'realmauth', 'realmauthorization', 'realmcert', 'realmcode', 'realmcookie',
    'realmcredential', 'realmcredentials', 'realmkey', 'realmmnemonic',
    'realmotp', 'realmpasscode', 'realmpassphrase', 'realmpasswd',
    'realmpassword', 'realmpsk', 'realmsecret', 'realmsession',
    'realmsignature', 'realmtoken', 'realmtotp', 'recoveryapikey',
    'recoveryauth', 'recoveryauthorization', 'recoverycert', 'recoverycode',
    'recoverycookie', 'recoverycredential', 'recoverycredentials',
    'recoverykey', 'recoverymnemonic', 'recoveryotp', 'recoverypasscode',
    'recoverypassphrase', 'recoverypasswd', 'recoverypassword', 'recoverypsk',
    'recoverysecret', 'recoverysession', 'recoverysignature', 'recoverytoken',
    'recoverytotp', 'refreshapikey', 'refreshauth', 'refreshauthorization',
    'refreshcert', 'refreshcode', 'refreshcookie', 'refreshcredential',
    'refreshcredentials', 'refreshkey', 'refreshmnemonic', 'refreshotp',
    'refreshpasscode', 'refreshpassphrase', 'refreshpasswd', 'refreshpassword',
    'refreshpsk', 'refreshsecret', 'refreshsession', 'refreshsignature',
    'refreshtoken', 'refreshtotp', 'resetapikey', 'resetauth',
    'resetauthorization', 'resetcert', 'resetcode', 'resetcookie',
    'resetcredential', 'resetcredentials', 'resetkey', 'resetmnemonic',
    'resetotp', 'resetpasscode', 'resetpassphrase', 'resetpasswd',
    'resetpassword', 'resetpsk', 'resetsecret', 'resetsession',
    'resetsignature', 'resettoken', 'resettotp', 'roleapikey', 'roleauth',
    'roleauthorization', 'rolecert', 'rolecode', 'rolecookie', 'rolecredential',
    'rolecredentials', 'rolekey', 'rolemnemonic', 'roleotp', 'rolepasscode',
    'rolepassphrase', 'rolepasswd', 'rolepassword', 'rolepsk', 'rolesecret',
    'rolesession', 'rolesignature', 'roletoken', 'roletotp', 'rootapikey',
    'rootauth', 'rootauthorization', 'rootcert', 'rootcode', 'rootcookie',
    'rootcredential', 'rootcredentials', 'rootkey', 'rootmnemonic', 'roototp',
    'rootpasscode', 'rootpassphrase', 'rootpasswd', 'rootpassword', 'rootpsk',
    'rootsecret', 'rootsession', 'rootsignature', 'roottoken', 'roottotp',
    'routerapikey', 'routerauth', 'routerauthorization', 'routercert',
    'routercode', 'routercookie', 'routercredential', 'routercredentials',
    'routerkey', 'routermnemonic', 'routerotp', 'routerpasscode',
    'routerpassphrase', 'routerpasswd', 'routerpassword', 'routerpsk',
    'routersecret', 'routersession', 'routersignature', 'routertoken',
    'routertotp', 'safeapikey', 'safeauth', 'safeauthorization', 'safecert',
    'safecode', 'safecookie', 'safecredential', 'safecredentials', 'safekey',
    'safemnemonic', 'safeotp', 'safepasscode', 'safepassphrase', 'safepasswd',
    'safepassword', 'safepsk', 'safesecret', 'safesession', 'safesignature',
    'safetoken', 'safetotp', 'secret', 'secretaccesskey', 'secretapikey',
    'secretauth', 'secretauthorization', 'secretcert', 'secretcode',
    'secretcookie', 'secretcredential', 'secretcredentials', 'secretkey',
    'secretmnemonic', 'secretotp', 'secretpasscode', 'secretpassphrase',
    'secretpasswd', 'secretpassword', 'secretpsk', 'secretsecret',
    'secretsession', 'secretsignature', 'secrettoken', 'secrettotp',
    'securityapikey', 'securityauth', 'securityauthorization', 'securitycert',
    'securitycode', 'securitycookie', 'securitycredential',
    'securitycredentials', 'securitykey', 'securitymnemonic', 'securityotp',
    'securitypasscode', 'securitypassphrase', 'securitypasswd',
    'securitypassword', 'securitypsk', 'securitysecret', 'securitysession',
    'securitysignature', 'securitytoken', 'securitytotp', 'serverapikey',
    'serverauth', 'serverauthorization', 'servercert', 'servercode',
    'servercookie', 'servercredential', 'servercredentials', 'serverkey',
    'servermnemonic', 'serverotp', 'serverpasscode', 'serverpassphrase',
    'serverpasswd', 'serverpassword', 'serverpsk', 'serversecret',
    'serversession', 'serversignature', 'servertoken', 'servertotp',
    'servicekey', 'sesapikey', 'sesauth', 'sesauthorization', 'sescert',
    'sescode', 'sescookie', 'sescredential', 'sescredentials', 'seskey',
    'sesmnemonic', 'sesotp', 'sespasscode', 'sespassphrase', 'sespasswd',
    'sespassword', 'sespsk', 'sess', 'sessapikey', 'sessauth',
    'sessauthorization', 'sesscert', 'sesscode', 'sesscookie', 'sesscredential',
    'sesscredentials', 'sessecret', 'sessession', 'sessid', 'sessignature',
    'sessionapikey', 'sessionauth', 'sessionauthorization', 'sessioncert',
    'sessioncode', 'sessioncookie', 'sessioncredential', 'sessioncredentials',
    'sessionid', 'sessionkey', 'sessionmnemonic', 'sessionotp',
    'sessionpasscode', 'sessionpassphrase', 'sessionpasswd', 'sessionpassword',
    'sessionpsk', 'sessionsecret', 'sessionsession', 'sessionsignature',
    'sessiontoken', 'sessiontotp', 'sesskey', 'sessmnemonic', 'sessotp',
    'sesspasscode', 'sesspassphrase', 'sesspasswd', 'sesspassword', 'sesspsk',
    'sesssecret', 'sesssession', 'sesssignature', 'sesstoken', 'sesstotp',
    'sestoken', 'sestotp', 'setcookie', 'sid', 'sidapikey', 'sidauth',
    'sidauthorization', 'sidcert', 'sidcode', 'sidcookie', 'sidcredential',
    'sidcredentials', 'sidkey', 'sidmnemonic', 'sidotp', 'sidpasscode',
    'sidpassphrase', 'sidpasswd', 'sidpassword', 'sidpsk', 'sidsecret',
    'sidsession', 'sidsignature', 'sidtoken', 'sidtotp', 'sigfoxapikey',
    'sigfoxauth', 'sigfoxauthorization', 'sigfoxcert', 'sigfoxcode',
    'sigfoxcookie', 'sigfoxcredential', 'sigfoxcredentials', 'sigfoxkey',
    'sigfoxmnemonic', 'sigfoxotp', 'sigfoxpasscode', 'sigfoxpassphrase',
    'sigfoxpasswd', 'sigfoxpassword', 'sigfoxpsk', 'sigfoxsecret',
    'sigfoxsession', 'sigfoxsignature', 'sigfoxtoken', 'sigfoxtotp',
    'signature', 'signingapikey', 'signingauth', 'signingauthorization',
    'signingcert', 'signingcode', 'signingcookie', 'signingcredential',
    'signingcredentials', 'signingkey', 'signingmnemonic', 'signingotp',
    'signingpasscode', 'signingpassphrase', 'signingpasswd', 'signingpassword',
    'signingpsk', 'signingsecret', 'signingsession', 'signingsignature',
    'signingtoken', 'signingtotp', 'sshapikey', 'sshauth', 'sshauthorization',
    'sshcert', 'sshcode', 'sshcookie', 'sshcredential', 'sshcredentials',
    'sshkey', 'sshmnemonic', 'sshotp', 'sshpasscode', 'sshpassphrase',
    'sshpasswd', 'sshpassword', 'sshpsk', 'sshsecret', 'sshsession',
    'sshsignature', 'sshtoken', 'sshtotp', 'sslapikey', 'sslauth',
    'sslauthorization', 'sslcert', 'sslcode', 'sslcookie', 'sslcredential',
    'sslcredentials', 'sslkey', 'sslmnemonic', 'sslotp', 'sslpasscode',
    'sslpassphrase', 'sslpasswd', 'sslpassword', 'sslpsk', 'sslsecret',
    'sslsession', 'sslsignature', 'ssltoken', 'ssltotp', 'ssn', 'subnetapikey',
    'subnetauth', 'subnetauthorization', 'subnetcert', 'subnetcode',
    'subnetcookie', 'subnetcredential', 'subnetcredentials', 'subnetkey',
    'subnetmnemonic', 'subnetotp', 'subnetpasscode', 'subnetpassphrase',
    'subnetpasswd', 'subnetpassword', 'subnetpsk', 'subnetsecret',
    'subnetsession', 'subnetsignature', 'subnettoken', 'subnettotp',
    'switchapikey', 'switchauth', 'switchauthorization', 'switchcert',
    'switchcode', 'switchcookie', 'switchcredential', 'switchcredentials',
    'switchkey', 'switchmnemonic', 'switchotp', 'switchpasscode',
    'switchpassphrase', 'switchpasswd', 'switchpassword', 'switchpsk',
    'switchsecret', 'switchsession', 'switchsignature', 'switchtoken',
    'switchtotp', 'systemkey', 'teamkey', 'threadapikey', 'threadauth',
    'threadauthorization', 'threadcert', 'threadcode', 'threadcookie',
    'threadcredential', 'threadcredentials', 'threadkey', 'threadmnemonic',
    'threadotp', 'threadpasscode', 'threadpassphrase', 'threadpasswd',
    'threadpassword', 'threadpsk', 'threadsecret', 'threadsession',
    'threadsignature', 'threadtoken', 'threadtotp', 'ticketapikey',
    'ticketauth', 'ticketauthorization', 'ticketcert', 'ticketcode',
    'ticketcookie', 'ticketcredential', 'ticketcredentials', 'ticketkey',
    'ticketmnemonic', 'ticketotp', 'ticketpasscode', 'ticketpassphrase',
    'ticketpasswd', 'ticketpassword', 'ticketpsk', 'ticketsecret',
    'ticketsession', 'ticketsignature', 'tickettoken', 'tickettotp',
    'tlsapikey', 'tlsauth', 'tlsauthorization', 'tlscert', 'tlscode',
    'tlscookie', 'tlscredential', 'tlscredentials', 'tlskey', 'tlsmnemonic',
    'tlsotp', 'tlspasscode', 'tlspassphrase', 'tlspasswd', 'tlspassword',
    'tlspsk', 'tlssecret', 'tlssession', 'tlssignature', 'tlstoken', 'tlstotp',
    'token', 'totp', 'totpapikey', 'totpauth', 'totpauthorization', 'totpcert',
    'totpcode', 'totpcookie', 'totpcredential', 'totpcredentials', 'totpkey',
    'totpmnemonic', 'totpotp', 'totppasscode', 'totppassphrase', 'totppasswd',
    'totppassword', 'totppsk', 'totpsecret', 'totpsession', 'totpsignature',
    'totptoken', 'totptotp', 'turnstilekey', 'vaultapikey', 'vaultauth',
    'vaultauthorization', 'vaultcert', 'vaultcode', 'vaultcookie',
    'vaultcredential', 'vaultcredentials', 'vaultkey', 'vaultmnemonic',
    'vaultotp', 'vaultpasscode', 'vaultpassphrase', 'vaultpasswd',
    'vaultpassword', 'vaultpsk', 'vaultsecret', 'vaultsession',
    'vaultsignature', 'vaulttoken', 'vaulttotp', 'verificationapikey',
    'verificationauth', 'verificationauthorization', 'verificationcert',
    'verificationcode', 'verificationcookie', 'verificationcredential',
    'verificationcredentials', 'verificationkey', 'verificationmnemonic',
    'verificationotp', 'verificationpasscode', 'verificationpassphrase',
    'verificationpasswd', 'verificationpassword', 'verificationpsk',
    'verificationsecret', 'verificationsession', 'verificationsignature',
    'verificationtoken', 'verificationtotp', 'verifyapikey', 'verifyauth',
    'verifyauthorization', 'verifycert', 'verifycode', 'verifycookie',
    'verifycredential', 'verifycredentials', 'verifykey', 'verifymnemonic',
    'verifyotp', 'verifypasscode', 'verifypassphrase', 'verifypasswd',
    'verifypassword', 'verifypsk', 'verifysecret', 'verifysession',
    'verifysignature', 'verifytoken', 'verifytotp', 'vpnapikey', 'vpnauth',
    'vpnauthorization', 'vpncert', 'vpncode', 'vpncookie', 'vpncredential',
    'vpncredentials', 'vpnkey', 'vpnmnemonic', 'vpnotp', 'vpnpasscode',
    'vpnpassphrase', 'vpnpasswd', 'vpnpassword', 'vpnpsk', 'vpnsecret',
    'vpnsession', 'vpnsignature', 'vpntoken', 'vpntotp', 'wakeapikey',
    'wakeauth', 'wakeauthorization', 'wakecert', 'wakecode', 'wakecookie',
    'wakecredential', 'wakecredentials', 'wakekey', 'wakemnemonic', 'wakeotp',
    'wakepasscode', 'wakepassphrase', 'wakepasswd', 'wakepassword', 'wakepsk',
    'wakesecret', 'wakesession', 'wakesignature', 'waketoken', 'waketotp',
    'wanapikey', 'wanauth', 'wanauthorization', 'wancert', 'wancode',
    'wancookie', 'wancredential', 'wancredentials', 'wankey', 'wanmnemonic',
    'wanotp', 'wanpasscode', 'wanpassphrase', 'wanpasswd', 'wanpassword',
    'wanpsk', 'wansecret', 'wansession', 'wansignature', 'wantoken', 'wantotp',
    'webhookapikey', 'webhookauth', 'webhookauthorization', 'webhookcert',
    'webhookcode', 'webhookcookie', 'webhookcredential', 'webhookcredentials',
    'webhookkey', 'webhookmnemonic', 'webhookotp', 'webhookpasscode',
    'webhookpassphrase', 'webhookpasswd', 'webhookpassword', 'webhookpsk',
    'webhooksecret', 'webhooksession', 'webhooksignature', 'webhooktoken',
    'webhooktotp', 'wifiapikey', 'wifiauth', 'wifiauthorization', 'wificert',
    'wificode', 'wificookie', 'wificredential', 'wificredentials', 'wifikey',
    'wifimnemonic', 'wifiotp', 'wifipasscode', 'wifipassphrase', 'wifipasswd',
    'wifipassword', 'wifipsk', 'wifisecret', 'wifisession', 'wifisignature',
    'wifitoken', 'wifitotp', 'wimaxapikey', 'wimaxauth', 'wimaxauthorization',
    'wimaxcert', 'wimaxcode', 'wimaxcookie', 'wimaxcredential',
    'wimaxcredentials', 'wimaxkey', 'wimaxmnemonic', 'wimaxotp',
    'wimaxpasscode', 'wimaxpassphrase', 'wimaxpasswd', 'wimaxpassword',
    'wimaxpsk', 'wimaxsecret', 'wimaxsession', 'wimaxsignature', 'wimaxtoken',
    'wimaxtotp', 'wirelessapikey', 'wirelessauth', 'wirelessauthorization',
    'wirelesscert', 'wirelesscode', 'wirelesscookie', 'wirelesscredential',
    'wirelesscredentials', 'wirelesskey', 'wirelessmnemonic', 'wirelessotp',
    'wirelesspasscode', 'wirelesspassphrase', 'wirelesspasswd',
    'wirelesspassword', 'wirelesspsk', 'wirelesssecret', 'wirelesssession',
    'wirelesssignature', 'wirelesstoken', 'wirelesstotp', 'wlanapikey',
    'wlanauth', 'wlanauthorization', 'wlancert', 'wlancode', 'wlancookie',
    'wlancredential', 'wlancredentials', 'wlankey', 'wlanmnemonic', 'wlanotp',
    'wlanpasscode', 'wlanpassphrase', 'wlanpasswd', 'wlanpassword', 'wlanpsk',
    'wlansecret', 'wlansession', 'wlansignature', 'wlantoken', 'wlantotp',
    'workspacekey', 'xapikey', 'xauthtoken', 'xsrfapikey', 'xsrfauth',
    'xsrfauthorization', 'xsrfcert', 'xsrfcode', 'xsrfcookie', 'xsrfcredential',
    'xsrfcredentials', 'xsrfkey', 'xsrfmnemonic', 'xsrfotp', 'xsrfpasscode',
    'xsrfpassphrase', 'xsrfpasswd', 'xsrfpassword', 'xsrfpsk', 'xsrfsecret',
    'xsrfsession', 'xsrfsignature', 'xsrftoken', 'xsrftotp', 'zigbeeapikey',
    'zigbeeauth', 'zigbeeauthorization', 'zigbeecert', 'zigbeecode',
    'zigbeecookie', 'zigbeecredential', 'zigbeecredentials', 'zigbeekey',
    'zigbeemnemonic', 'zigbeeotp', 'zigbeepasscode', 'zigbeepassphrase',
    'zigbeepasswd', 'zigbeepassword', 'zigbeepsk', 'zigbeesecret',
    'zigbeesession', 'zigbeesignature', 'zigbeetoken', 'zigbeetotp',
    'zwaveapikey', 'zwaveauth', 'zwaveauthorization', 'zwavecert', 'zwavecode',
    'zwavecookie', 'zwavecredential', 'zwavecredentials', 'zwavekey',
    'zwavemnemonic', 'zwaveotp', 'zwavepasscode', 'zwavepassphrase',
    'zwavepasswd', 'zwavepassword', 'zwavepsk', 'zwavesecret', 'zwavesession',
    'zwavesignature', 'zwavetoken', 'zwavetotp'
))

# ------------------------------------------------------------------
# Exact credential labels (design N1/M1/K3): closed set, appendix A
# 2098 compact forms above. Query context adds its own closed set.
# Rejection only from format, exact label bound literal, strong form.
# ------------------------------------------------------------------
_QUERY_LABELS = frozenset({
    "sig", "xamzsignature", "xgoogsignature", "xamzsecuritytoken",
    "xamzcredential", "xgoogcredential", "code", "cfid", "cftoken",
    "key", "session", "xgoogiamusertoken",
})
_PLACEHOLDER_WORDS = frozenset({
    "redacted", "example", "placeholder", "changeme", "none", "null",
    "oauth", "api_key", "apikey",
})
_BRACKET_WORDS = frozenset({
    "redacted", "placeholder", "example", "token", "api-key", "secret",
})
_AUTH_SCHEMES = frozenset({"bearer", "basic", "digest"})
_SESSION_STEMS = (
    "persistent-cookie-mode", "cookie-based", "persistent",
    "stateless", "stateful", "cookie", "token", "none", "session",
)
_BOOL_WORDS = frozenset({
    "true", "false", "yes", "no", "on", "off", "1", "0",
})


def _refuse(label: str, source: str = "exact-label"):
    raise PluginError(
        400, f"{label} must not contain credential values; "
             "credentials belong in the Hub secret vault",
        source=source)


def _pct_decode(text: str, label: str = "manifest",
                source: str = "exact-label") -> str:
    """Percent-decode to stable, bounded (N11): <=8 rounds and
    cumulative decoded bytes <=8x input +1024; over bound refuses,
    never silently truncates."""
    if "%" not in text:
        return text
    budget = 8 * len(text.encode()) + 1024
    spent = 0
    cur = text
    for _ in range(8):
        if not re.search(r"%[0-9a-fA-F]{2}", cur):
            return cur
        nxt = unquote(cur)
        if nxt == cur:
            return cur
        spent += len(nxt.encode())
        if spent > budget:
            _refuse(label, source)
        cur = nxt
    if re.search(r"%[0-9a-fA-F]{2}", cur) and unquote(cur) != cur:
        _refuse(label, source)
    return cur


def _pct_rounds(text: str) -> int:
    rounds = 0
    cur = text
    while rounds < 9 and re.search(r"%[0-9a-fA-F]{2}", cur):
        nxt = unquote(cur)
        if nxt == cur:
            break
        rounds += 1
        cur = nxt
    return rounds


def _norm_label(name: str) -> str:
    # Design v2.3: label percent-decoding is at most 3 rounds.
    # A label needing more rounds to reach an exact form is
    # judged as that exact form (over-bound refuses, M6);
    # the value layer keeps its own 8-round bound (N11).
    folded = _fold(name)
    cur = folded
    for _ in range(3):
        if not re.search(r"%[0-9a-fA-F]{2}", cur):
            break
        nxt = unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return re.sub(r"[^a-z0-9]", "", cur.lower())


def _label_over_encoded(name: str) -> bool:
    if _pct_rounds(_fold(name)) <= 3:
        return False
    full = _pct_decode(_fold(name))
    norm = re.sub(r"[^a-z0-9]", "", full.lower())
    return norm in _EXACT_LABELS or norm == "auth"


def _placeholder_inner_strong(inner: str) -> bool:
    """Strong form beats placeholder exemption (P1): the name
    inside a placeholder wrapper is judged by the same
    strong-form layer as a bare value, never by a list of
    vendor names."""
    if not inner:
        return False
    if _SK_PROSE.search(inner) or _SK_IDENT.search(inner) \
            or _JWT.search(inner):
        return True
    if any(p.search(inner) for p in _PREFIX_PATTERNS) \
            or _contains_pem_header(inner):
        return True
    return _strong_value_shape(inner, "strong")


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip("\"'`,;").strip()
    if not v:
        return True
    low = v.lower()
    if low in _PLACEHOLDER_WORDS:
        return True
    if re.fullmatch(r"x{3,}|\*{3,}|\.{3,}", low):
        return True
    # Open/close forms are bound pairs (P2): ${NAME} and
    # {{NAME}} are separate alternatives, a doubled close
    # on a single open is not a placeholder.
    m = (re.fullmatch(r"\$\{([A-Z_][A-Z0-9_]{0,63})\}", v)
         or re.fullmatch(r"\{\{([A-Z_][A-Z0-9_]{0,63})\}\}", v)
         or re.fullmatch(r"\$([A-Z_][A-Z0-9_]{0,63})", v)
         or re.fullmatch(r"(?:env|ref|vault):"
                         r"([A-Z_][A-Z0-9_]{0,63})", v))
    if m:
        return not _placeholder_inner_strong(m.group(1))
    if v.startswith("file:"):
        path = v[5:]
        return bool(path) and _path_format_ok(path) \
            and not _placeholder_inner_strong(path)
    if v.startswith("<") and v.endswith(">") and len(v) > 2:
        inner = v[1:-1]
        if _placeholder_inner_strong(inner):
            return False
        if inner.lower() in _BRACKET_WORDS:
            return True
        if re.fullmatch(r"[A-Z_][A-Z0-9_]{0,63}", inner):
            return True
        if re.fullmatch(r"(?i)your[-_][a-z0-9]+(?:[-_][a-z0-9]+)*",
                        inner):
            return True
        return False
    if re.fullmatch(r"your-[a-z0-9]+(?:-[a-z0-9]+)*", v):
        return not _placeholder_inner_strong(v[5:])
    if re.fullmatch(r"YOUR[-_][A-Z0-9]+(?:[-_][A-Z0-9]+)*", v):
        return not _placeholder_inner_strong(v[5:])
    return False


def _path_format_ok(path: str) -> bool:
    if not path or "\\" in path or ":" in path:
        return False
    body = path[2:] if path.startswith("./") else path
    if not body:
        return False
    for seg in body.split("/"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", seg):
            return False
        if seg in (".", ".."):
            return False
    return True


def _token_shape(value: str) -> bool:
    if not value or any(c.isspace() for c in value):
        return False
    if len(value) >= 16:
        return True
    return len(value) >= 6 and (
        any(c.isdigit() for c in value)
        or (any(c.islower() for c in value)
            and any(c.isupper() for c in value))
        or any(c in value for c in "._-"))


def _numeric_reject(value, raw=None) -> bool:
    """K1/K1a/K1b: raw source-token digit count (exponent part
    included) or by-value total >=4 rejects; any failure is a
    fail-closed reject, never a 500. Ints go through
    Decimal(value) directly: str(huge_int) past the digit limit
    raises ValueError and must not escape."""
    try:
        if raw is not None and sum(
                c.isdigit() for c in raw) >= 4:
            return True
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            d = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                return True
            # Float-only path (K1b): str(123.0)='123.0' raw
            # digit count 4 rejects, same as the source token;
            # str(12.3)='12.3' count 3 passes (known limit).
            if raw is None and sum(
                    c.isdigit() for c in str(value)) >= 4:
                return True
            d = Decimal(str(value))
        else:
            d = Decimal(str(value))
        if not d.is_finite():
            return True
        _sign, digits, exp = d.as_tuple()
        digs = list(digits)
        while digs and digs[-1] == 0:
            digs.pop()
            exp += 1
        total = 1 if not digs else len(digs) + (exp if exp > 0 else 0)
    except Exception:
        return True
    return total >= 4


def _auth_value_reject(value: str, context: str, bare: bool) -> bool:
    if _is_placeholder(value):
        return False
    parts = value.split(None, 1)
    if len(parts) == 2 and parts[0].lower() in _AUTH_SCHEMES:
        return not _is_placeholder(parts[1].strip())
    low = value.strip().lower()
    if low in _AUTH_SCHEMES:
        return False
    if re.sub(r"[-_.]", "", low) in ("oauth", "apikey", "none"):
        return False
    if context == "query" and bare:
        return not (re.fullmatch(r"[a-z0-9]+([-_][a-z0-9]+)*", low)
                    and not _token_shape(value.strip()))
    if context == "prose":
        return _token_shape(value.strip())
    return True


def _session_value_reject(value: str, context: str) -> bool:
    v = value.strip()
    if _is_placeholder(v):
        return False
    if context in ("strong", "query") and any(
            c.isspace() for c in v):
        return True
    low = v.lower()
    if low in _BOOL_WORDS or low in _SESSION_STEMS:
        return False
    for stem in _SESSION_STEMS:
        if re.fullmatch(re.escape(stem) + r"-v[0-9]+", low):
            return False
    for stem in _SESSION_STEMS:
        if low.startswith(stem) and len(low) > len(stem):
            return True
    return _token_shape(v)


def _bound_reject(norm: str, value, context: str,
                  depth: int = 0) -> bool:
    # Depth gate before recursing (gate3 Q3): an exact
    # label bound to a deeply nested container is a
    # format refusal, never a RecursionError 500.
    if depth > _MAX_DEPTH:
        raise PluginError(400, "manifest nested too deep")
    exact = norm in _EXACT_LABELS or (
        context == "query" and norm in _QUERY_LABELS) or norm == "auth"
    if not exact:
        return False
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and _bound_reject(
                    _norm_label(k), v, context, depth + 1):
                return True
            if _bound_reject(norm, v, context, depth + 1):
                return True
        return False
    if isinstance(value, list):
        return any(_bound_reject(norm, item, context,
                                 depth + 1)
                   for item in value)
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return _numeric_reject(
            value, raw=getattr(value, "raw", None))
    if not isinstance(value, str):
        return False
    if norm == "auth" or norm.endswith("auth") \
            or norm.endswith("authorization"):
        return _auth_value_reject(value, context, norm == "auth")
    if norm == "session" or norm.endswith("session"):
        return _session_value_reject(value, context)
    if _is_placeholder(value):
        return False
    if context == "prose":
        return _token_shape(value.strip())
    return bool(value.strip())


def _strong_placeholder(value) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip().strip("\"'`,;").strip()
    # Wrapper punctuation around a placeholder (parenthesised
    # or bracketed form, sentence punctuation glued to the
    # close) does not change the judgment: placeholder-inner
    # strong form marks strong-form at every entry (gate3 Q1).
    while len(v) >= 2 and ((v[0] == "(" and v[-1] == ")")
                           or (v[0] == "[" and v[-1] == "]")):
        v = v[1:-1].strip().strip("\"'`,;").strip()
    v = v.rstrip(".,;:!?")
    m = (re.fullmatch(r"\$\{(.+)\}", v)
         or re.fullmatch(r"\{\{(.+)\}\}", v)
         or re.fullmatch(r"\$(.+)", v)
         or re.fullmatch(r"(?:env|ref|vault):(.+)", v)
         or re.fullmatch(r"<(.+)>", v)
         or re.fullmatch(r"(?i)your[-_](.+)", v))
    return bool(m and _placeholder_inner_strong(m.group(1)))


def _contains_strong_placeholder(obj) -> bool:
    # Same depth discipline as the main traversal (gate3
    # Q3): a cycle or deep nest terminates at the depth
    # bound as a format refusal, never unbounded.
    stack = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > _MAX_DEPTH:
            raise PluginError(400, "manifest nested too deep")
        if isinstance(cur, dict):
            stack.extend((v, depth + 1)
                         for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)
        elif _strong_placeholder(cur):
            return True
    return False


def _judge_pair(name: str, value, context: str, label: str) -> None:
    if _contains_strong_placeholder(value):
        _refuse(label, "strong-form")
    if _label_over_encoded(name):
        _refuse(label)
    if _bound_reject(_norm_label(name), value, context):
        _refuse(label)


def _strong_scan(text: str, label: str, mode: str, depth: int) -> None:
    if _is_placeholder(text.strip()):
        return  # whole-string placeholder is a reference (N5)
    folded = _fold(text)
    variants = [folded]
    decoded = _pct_decode(folded, label, "strong-form")
    if decoded != folded:
        variants.append(decoded)
    escaped = folded
    for _ in range(3):
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), escaped)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == escaped:
            break
        escaped = nxt
        variants.append(_fold(escaped))
    for variant in variants:
        sk = _SK_IDENT if mode == "identifier" else _SK_PROSE
        if sk.search(variant) or _JWT.search(variant):
            _refuse(label, "strong-form")
        if any(p.search(variant) for p in _PREFIX_PATTERNS) \
                or _contains_pem_header(variant):
            _refuse(label, "strong-form")
        if _strong_value_shape(variant, mode):
            _refuse(label, "strong-form")
        if "://" in variant:
            for m in _USERINFO.finditer(variant):
                low = m.group(0).lower()
                if not (low.startswith("ssh://")
                        and ":" not in low[6:-1]):
                    _refuse(label, "strong-form")
        if "@" in variant and _USERINFO_REL.search(variant):
            _refuse(label, "strong-form")
        for m in re.finditer(
                r"(?<![\w/@.-])([A-Za-z0-9._-]{1,64}):"
                r"([^\s/@:]{4,})@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                variant):
            if m.group(1).lower() in ("mailto", "tel", "sms"):
                continue
            if not _is_placeholder(m.group(2)):
                _refuse(label, "strong-form")
        for m in _AUTH_SCHEME.finditer(variant):
            header_ctx, value = m.group(1), m.group(3)
            value = value.rstrip(".,;:!?")
            if _is_placeholder(value):
                continue
            if header_ctx or mode == "strong" or _token_shape(value):
                _refuse(label, "strong-form")
        for m in re.finditer(r"(?i)\bsshpass\s+-p\s*([^\s\"']+)",
                             variant):
            if not _is_placeholder(m.group(1)):
                _refuse(label, "strong-form")
        for m in re.finditer(
                r"(?i)\b(password|passwd|secret|token|"
                r"api[-_ ]?key)\s+is\s+([^\s\"',;]+)", variant):
            # is-phrase belongs to the binding tier: only a
            # token-shaped value refuses here, ordinary prose
            # ("password is required") passes (P13 FB-4).
            if not _is_placeholder(m.group(2)) and \
                    _token_shape(m.group(2).rstrip(".,;:!?")):
                _refuse(label, "strong-form")
        for m in _HEADER.finditer(variant):
            value = m.group(2)
            if value.lower() in ("bearer", "basic"):
                rest = variant[m.end():].strip().split()
                value = rest[0] if rest else ""
            # Cookie pair form: judge the pair value, a
            # placeholder pair value passes (P13 FB-3).
            if "=" in value and _is_placeholder(
                    value.split("=", 1)[1].rstrip(";,)]")):
                continue
            if value and not _is_placeholder(
                    value.rstrip(";,)]")):
                _refuse(label, "strong-form")
    if depth < 3:
        candidates = _decoded_candidates(folded)
        if len(candidates) > 64 or sum(
                len(c.encode()) for c in candidates) > \
                8 * len(folded.encode()) + 1024:
            _refuse(label, "strong-form")
        for cand in candidates:
            if cand != folded:
                _scan_text(cand, label, "strong", depth + 1)


# Placeholder forms are captured whole (closing braces kept) at
# the extraction layer, uniformly for prose/strong/shell scans;
# a placeholder immediately followed by token characters is not
# a placeholder and falls back to the generic capture.
_PLACEHOLDER_TOKEN = (
    r"(?:\$\{[A-Z_][A-Z0-9_]{0,63}\}"
    r"|\{\{[A-Z_][A-Z0-9_]{0,63}\}\})"
    r"(?![A-Za-z0-9_.-])")
_ASSIGN_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[\"']?(_*[A-Za-z][A-Za-z0-9_.-]*)[\"']?"
    r"\s*(?::=|:|=)\s*[\"']?(" + _PLACEHOLDER_TOKEN
    + r"|[^\s\"',;\]}&?#]+)")
_FLAG_RE = re.compile(
    r"(?<![\w-])-{1,2}(_*[A-Za-z][A-Za-z0-9_.-]*)"
    r"(?:\s*(?::=|:|=)\s*[\"']?([^\s\"']+)|[ \t]+[\"']?([^\s\"']+))?")
_NAME_TOKEN = re.compile(r"_*[A-Za-z][A-Za-z0-9_.-]*")


def _clean_value(v: str) -> str:
    # Sentence punctuation glued to a placeholder is not part
    # of the value (P13); a glued tail after / : + = ~ @ is.
    return v.strip().strip("\"'`,;").rstrip(".,;:!?) ]".replace(" ",""))


def _binding_scan(text: str, label: str, mode: str) -> None:
    variants = [_fold(text)]
    decoded = _pct_decode(variants[0], label)
    if decoded != variants[0]:
        variants.append(decoded)
    prose_ctx = "prose" if mode == "prose" else "strong"
    for variant in variants:
        # query / fragment / matrix pairs: strong context
        for m in _PAIR.finditer(variant):
            _judge_pair(unquote(m.group(1)), unquote(m.group(2)),
                        "query", label)
        # header joined forms -H<串> / -H=<串>
        for m in re.finditer(r"(?<![\w-])-H=?([^\s\"']+)", variant):
            _header_string_scan(m.group(1), label)
        # flags
        for m in _FLAG_RE.finditer(variant):
            name = m.group(1)
            value = m.group(2) if m.group(2) is not None else m.group(3)
            if value is None:
                continue
            lname = name.lower()
            if lname in ("user", "proxy-user", "u"):
                if ":" in value and not _is_placeholder(
                        value.split(":", 1)[1]):
                    _refuse(label)
                continue
            if lname == "pass":
                if not _is_placeholder(_clean_value(value)):
                    _refuse(label)
                continue
            if lname in ("header", "h"):
                _header_string_scan(_clean_value(value), label)
                continue
            _judge_pair(name, _clean_value(value), prose_ctx, label)
        # attached -u<user:pass>
        for m in re.finditer(
                r"(?<![\w-])-[uU][\"']?([^\s\"':]{0,64}):([^\s\"']+)",
                variant):
            if not _is_placeholder(m.group(2)):
                _refuse(label)
        # Assignments: advance token by token so an outer
        # pair cannot swallow an inner binding as its value
        # (P5), and capture the complete value token before
        # any placeholder judgment (P4 glued tails).
        for nm in _NAME_TOKEN.finditer(variant):
            if nm.start() > 0 and variant[nm.start() - 1] in "?&#;":
                continue  # query pair, judged above in query context
            vm = re.match(
                r"[\"']?\s*(?::=|:|=)\s*[\"']?"
                r"([^\s\"',;&?#]+)", variant[nm.end():])
            if not vm:
                continue
            name = nm.group(0)
            value = _clean_value(vm.group(1))
            if name.lower() in ("http", "https") \
                    and value.startswith("//"):
                continue
            if _norm_label(name) in (
                    "cookie", "setcookie") and "=" in value \
                    and _is_placeholder(
                        value.split("=", 1)[1].rstrip(";,)]")):
                continue  # header pair, judged by header arm
            _judge_pair(name, value, prose_ctx, label)
        # prose phrase: up to 3 tokens before is/was/:=/:/=
        for m in re.finditer(
                r"(?i)(?:\b(?:is|was)\b|\s*(?::=|:|=))\s*[\"']?"
                r"([^\s\"',;]+)", variant):
            before = _NAME_TOKEN.findall(variant[:m.start()])
            value = _clean_value(m.group(1))
            if _is_placeholder(value):
                continue  # placeholder grammar judged at value
            if "=" in value and before and _norm_label(
                    before[-1]) in ("cookie", "setcookie") \
                    and _is_placeholder(
                        value.split("=", 1)[1].rstrip(";,)]")):
                continue  # header pair, judged by header arm
            for width in (3, 2, 1):
                if len(before) < width:
                    continue
                phrase = "".join(before[-width:])
                norm = _norm_label(phrase)
                if norm in _EXACT_LABELS or norm == "auth":
                    if _bound_reject(norm, value, "prose"):
                        _refuse(label)
                    break
        # path segment exact label bound to next segment
        for token in re.split(r"[\s\"'<>]+", variant):
            if "/" not in token:
                continue
            segs = [s for s in token.split("/") if s]
            for i in range(len(segs) - 1):
                norm = _norm_label(segs[i].split("?")[0]
                                   .split("#")[0].split(";")[0])
                nxt = segs[i + 1].split("?")[0].split("#")[0] \
                    .split(";")[0]
                if (norm in _EXACT_LABELS or norm == "auth") \
                        and _token_shape(nxt) \
                        and not _is_placeholder(nxt):
                    _refuse(label)


def _header_string_scan(text: str, label: str) -> None:
    t = text.strip()
    m = re.match(r"(?i)(authorization|x-api-key|api-key|cookie|"
                 r"set-cookie)\s*:\s*(.+)$", t)
    if m:
        value = m.group(2).strip()
        parts = value.split(None, 1)
        if len(parts) == 2 and parts[0].lower() in _AUTH_SCHEMES:
            value = parts[1].strip()
        cleaned = _clean_value(value)
        if "=" in cleaned and _is_placeholder(
                cleaned.split("=", 1)[1].rstrip(";,)]")):
            return
        if not _is_placeholder(cleaned):
            _refuse(label, "strong-form")
        return
    m = re.match(r"(?i)(bearer|basic|digest)\s+(.+)$", t)
    if m and not _is_placeholder(_clean_value(m.group(2))):
        _refuse(label, "strong-form")


def _scan_text(text: str, label: str, mode: str = "strong",
               depth: int = 0) -> None:
    if not text:
        return
    _strong_scan(text, label, mode, depth)
    if mode in ("identifier", "strongform"):
        return
    _binding_scan(text, label, mode)


def _scan_shell(text: str, label: str) -> None:
    _strong_scan(text, label, "strong", 0)
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        tokens = text.split()
    _scan_args(tokens, label)
    rest = [t for t in tokens
            if not t.startswith("-") and "=" not in t
            and ":=" not in t]
    if rest:
        _binding_scan(" ".join(rest), label, "prose")


def _scan_args(args: list, label: str) -> None:
    for i, arg in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else None
        _scan_text(arg, label, "strong")
        m = re.fullmatch(r"-H=?(.+)", arg)
        if m:
            _header_string_scan(m.group(1), label)
            continue
        # A flag/assignment element whose inline value is empty
        # (trailing =, := or :) pairs with the next element,
        # exactly like the bare flag form. The flag name is
        # percent-decoded before matching (N2 label
        # normalization): --api%2dkey pairs like --api-key.
        # Pairing names go through the one normalization
        # pipeline (fold + percent-decode, P3); surrounding
        # whitespace does not break pairing (P10).
        decoded_arg = _pct_decode(_fold(arg.strip()), label)
        flag = re.fullmatch(
            r"-{1,2}(_*[A-Za-z][A-Za-z0-9_.-]*)(?::=|:|=)?",
            decoded_arg)
        if flag is None:
            bare = re.fullmatch(
                r"(_*[A-Za-z][A-Za-z0-9_.-]*)(?::=|:|=)",
                decoded_arg)
            if bare is not None and nxt is not None and not re.match(
                    r"-{1,2}[A-Za-z]", _fold(nxt.strip())):
                # A following flag element is not a value
                # (P13 FB-5), same skip as flag pairing.
                if _norm_label(bare.group(1)) in (
                        "authorization", "xapikey", "apikey",
                        "cookie", "setcookie") \
                        and decoded_arg.rstrip().endswith(":"):
                    if not _is_placeholder(nxt):
                        _refuse(label, "strong-form")
                else:
                    _judge_pair(bare.group(1), nxt, "strong", label)
        if flag:
            name = flag.group(1)
            lname = name.lower()
            if nxt is None or re.match(
                    r"-{1,2}[A-Za-z]",
                    _pct_decode(_fold(nxt.strip()), label)):
                continue
            if _norm_label(name) in (
                    "authorization", "xapikey", "apikey",
                    "cookie", "setcookie") \
                    and decoded_arg.rstrip().endswith(":") \
                    and not decoded_arg.lstrip().startswith("-"):
                if not _is_placeholder(nxt):
                    _refuse(label, "strong-form")
            elif lname in ("user", "proxy-user", "u"):
                if ":" in nxt and not _is_placeholder(
                        nxt.split(":", 1)[1]):
                    _refuse(label)
            elif lname == "pass":
                if not _is_placeholder(nxt):
                    _refuse(label)
            elif lname in ("header", "h"):
                _header_string_scan(nxt, label)
            else:
                _judge_pair(name, nxt, "strong", label)
            continue
        if arg.lower() in ("bearer", "basic", "digest") and nxt:
            if not _is_placeholder(nxt):
                _refuse(label, "strong-form")
        if _fold(arg.strip()).lower() in (
                "authorization:", "x-api-key:", "api-key:",
                "cookie:", "set-cookie:") and nxt:
            value = nxt
            following = args[i + 2] if i + 2 < len(args) else None
            if value.lower() in _AUTH_SCHEMES and following:
                value = following
            if not _is_placeholder(value):
                _refuse(label, "strong-form")
    joins = []
    for i in range(len(args) - 1):
        if _is_placeholder(args[i]) or _is_placeholder(args[i + 1]):
            continue
        joins.append(args[i] + args[i + 1])
        joins.append(args[i] + " " + args[i + 1])
    if len(args) > 2 and not any(
            _is_placeholder(a) for a in args):
        joins.append("".join(args))
        joins.append(" ".join(args))
    for joined in joins:
        _scan_text(joined, label, "strongform")


def _scan_normalized(obj, label: str, path: str = "",
                     depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise PluginError(400, "manifest nested too deep")
    prose_paths = {
        "description", "author.name", "interface.displayName",
        "interface.shortDescription", "interface.longDescription",
        "interface.developerName", "interface.category",
        "interface.defaultPrompt",
    }
    identifier_paths = {
        "name", "version", "skills", "keywords", "author.email",
        "interface.brandColor", "interface.capabilities",
        "connectors.id", "connectors.auth", "license",
    }
    if isinstance(obj, dict):
        for k, v in obj.items():
            if path == "mcpServers":
                _scan_text(k, "mcpServers name", "identifier")
                _scan_normalized(v, label, "mcpServers.*", depth + 1)
            elif path == "hooks":
                _scan_normalized(v, label, "hooks.*", depth + 1)
            else:
                child = f"{path}.{k}" if path else k
                _scan_normalized(v, label, child, depth + 1)
    elif isinstance(obj, list):
        if path == "mcpServers.*.args":
            _scan_args(obj, label)
            return
        for item in obj:
            _scan_normalized(item, label, path, depth + 1)
    elif isinstance(obj, str):
        if path == "hooks.*.command":
            _scan_shell(obj, label)
        elif path in prose_paths:
            _scan_text(obj, label, "prose")
        elif path == "mcpServers.*.command":
            _scan_text(obj, label, "identifier")
            # Command path segments judge exact-label binding
            # exactly like skills segments (P8).
            segs = [seg for seg in re.split(r"[/\\]", obj) if seg]
            for i in range(len(segs) - 1):
                norm = _norm_label(segs[i])
                if (norm in _EXACT_LABELS or norm == "auth") \
                        and _token_shape(segs[i + 1]) \
                        and not _is_placeholder(segs[i + 1]):
                    _refuse(label)
        elif path in identifier_paths or path.endswith(".env"):
            _scan_text(obj, label, "identifier")
        else:
            _scan_text(obj, label, "strong")


def _raw_scan(manifest: dict) -> None:
    """Raw layer: depth, string keys, exact key bound literal and
    strong-form values, including stripped fields. Server-name
    layer under mcpServers is exempt from label judging (slug +
    strong form in format step)."""
    stack = [(manifest, 1, "")]
    while stack:
        obj, depth, path = stack.pop()
        if depth > _MAX_DEPTH:
            raise PluginError(400, "manifest nested too deep")
        if isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str):
                    raise PluginError(
                        400, "manifest keys must be strings")
                if path == "mcpServers":
                    _scan_text(k, "mcpServers name", "identifier")
                    stack.append((v, depth + 1, "mcpServers.*"))
                    continue
                if _contains_strong_placeholder(v):
                    _refuse("manifest", "strong-form")
                if _label_over_encoded(k) or _bound_reject(
                        _norm_label(k), v, "strong"):
                    _refuse("manifest")
                child = f"{path}.{k}" if path else k
                stack.append((v, depth + 1, child))
        elif isinstance(obj, list):
            if path.endswith(".args") and all(
                    isinstance(x, str) for x in obj):
                _scan_args(obj, "manifest")
            for item in obj:
                stack.append((item, depth + 1, path))
        elif isinstance(obj, str):
            _scan_text(obj, "manifest", "strongform")


# ------------------------------------------------------------------
# URL and path format.
# ------------------------------------------------------------------
_PARAM_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-\[\]]{0,63}$")


def _url_params_scan(value: str, field: str) -> None:
    parsed = urlparse(value)
    # urlparse lifts the last segment's ;matrix into params;
    # judge it with the path matrix pairs (M20).
    path_parts = parsed.path.split("/")
    if parsed.params:
        path_parts[-1] = path_parts[-1] + ";" + parsed.params
    for part in path_parts:
        if ";" in part:
            for pair in part.split(";")[1:]:
                if "=" in pair or ":" in pair:
                    name, _, val = re.split(r"[:=]", pair, maxsplit=1) \
                        if False else (pair.split("=", 1)[0]
                                       if "=" in pair else
                                       pair.split(":", 1)[0],
                                       None,
                                       pair.split("=", 1)[1]
                                       if "=" in pair else
                                       pair.split(":", 1)[1])
                    if "%" in name:
                        # Percent-encoded exact label judges as
                        # (ii) before the param-name format gate.
                        _judge_pair(name, unquote(val), "query",
                                    f"manifest.{field}")
                    if not _PARAM_NAME.match(name):
                        raise PluginError(
                            400, f"manifest.{field} url param name "
                                 "must start alphanumeric <=64 "
                                 "(e.g. ?page=1)")
                    _judge_pair(name, unquote(val), "query",
                                f"manifest.{field}")
    for chunk, is_fragment in ((parsed.query, False),
                               (parsed.fragment, True)):
        if not chunk:
            continue
        if is_fragment and "=" not in chunk and ":" not in chunk:
            continue
        for pair in re.split(r"[&;]", chunk):
            if not pair:
                continue
            if "=" in pair:
                name, val = pair.split("=", 1)
            elif ":" in pair:
                name, val = pair.split(":", 1)
            else:
                continue
            if "%" in name:
                _judge_pair(name, unquote(val), "query",
                            f"manifest.{field}")
            if not _PARAM_NAME.match(name):
                raise PluginError(
                    400, f"manifest.{field} url param name must "
                         "start alphanumeric <=64 (e.g. ?page=1)")
            _judge_pair(name, unquote(val), "query",
                        f"manifest.{field}")
    segs = [s for s in parsed.path.split("/") if s]
    for i in range(len(segs) - 1):
        norm = _norm_label(segs[i].split(";")[0])
        nxt = segs[i + 1].split(";")[0]
        if (norm in _EXACT_LABELS or norm == "auth") \
                and _token_shape(nxt) and not _is_placeholder(nxt):
            _refuse(f"manifest.{field}")


def _web_url(value: str, field: str, *, https_only: bool = False,
             allow_bare: bool = False, allow_git: bool = False) -> str:
    if value == "":
        return ""
    if any(c.isspace() or ord(c) < 0x20 or c == "\\"
           or unicodedata.category(c) == "Cf" for c in value):
        raise PluginError(400, f"manifest.{field} must be an https url (e.g. https://example.test/x)")
    if allow_git and re.fullmatch(
            r"git@[A-Za-z0-9.-]+:[A-Za-z0-9._~/-]+", value):
        _url_params_scan("https://host/" + value.split(":", 1)[1],
                         field)
        _scan_text(value, f"manifest.{field}", "strongform")
        return value
    parsed = urlparse(value)
    scheme = parsed.scheme.lower()
    if scheme:
        allowed = {"https"} if https_only else {"http", "https"}
        if allow_git and scheme == "ssh":
            if (not parsed.username or parsed.password
                    or not parsed.hostname):
                raise PluginError(
                    400, f"manifest.{field} must be an https url (e.g. https://example.test/x)")
            try:
                ssh_port = parsed.port
            except ValueError:
                raise PluginError(
                    400, f"manifest.{field} url port must be 1-65535 (e.g. https://example.test:443/x)")
            if ssh_port is not None and not 1 <= ssh_port <= 65535:
                raise PluginError(
                    400, f"manifest.{field} url port must be 1-65535 (e.g. https://example.test:443/x)")
            _url_params_scan(value, field)
            return value
        if scheme not in allowed:
            raise PluginError(
                400, f"manifest.{field} url scheme must be "
                     "https (e.g. https://example.test/x)")
        if parsed.username or parsed.password or not parsed.hostname:
            raise PluginError(
                400, f"manifest.{field} url must not carry "
                     "userinfo (e.g. https://example.test/x)")
        try:
            port = parsed.port
        except ValueError:
            raise PluginError(400, f"manifest.{field} url port must be 1-65535 (e.g. https://example.test:443/x)")
        if port is not None and not 1 <= port <= 65535:
            raise PluginError(400, f"manifest.{field} url port must be 1-65535 (e.g. https://example.test:443/x)")
        _url_params_scan(value, field)
        host = parsed.hostname.lower()
        netloc = f"[{host}]" if ":" in host else host
        if port:
            netloc = f"{netloc}:{port}"
        return urlunparse((scheme, netloc, parsed.path,
                           parsed.params, parsed.query,
                           parsed.fragment))
    if https_only or not allow_bare:
        raise PluginError(
            400, f"manifest.{field} must be an https url "
                 "(e.g. https://example.test/x)")
    first = value.split("/", 1)[0]
    if value.startswith("//") or "@" in first or ":" in first:
        raise PluginError(400, f"manifest.{field} must be an https url (e.g. https://example.test/x)")
    return value


def _safe_rel_path(value, field: str, cap: int = 300) -> str:
    p = _text(value, field, cap)
    decoded = _pct_decode(p, f"manifest.{field}", "format")
    for candidate in (p, decoded):
        if not _path_format_ok(candidate):
            raise PluginError(
                400, f"manifest.{field} must be a relative path "
                     "(e.g. skills/demo)")
    segs = [s for s in p.split("/") if s and s != "."]
    for i, seg in enumerate(segs):
        _scan_text(seg, f"manifest.{field}", "strongform")
        if i + 1 < len(segs):
            norm = _norm_label(seg)
            if (norm in _EXACT_LABELS or norm == "auth") \
                    and _token_shape(segs[i + 1]) \
                    and not _is_placeholder(segs[i + 1]):
                _refuse(f"manifest.{field}")
    return p


def _asset_ref(value: str, field: str) -> str:
    if value == "":
        return ""
    if len(value) > 500:
        raise PluginError(400, f"manifest.{field} must be <=500 (e.g. logo.png)")
    if "://" in value or value.lower().startswith(
            ("javascript:", "data:", "vbscript:")):
        return _web_url(value, field, https_only=True,
                        allow_bare=False)
    return _safe_rel_path(value, field, 500)


def _validate_connectors(conn_in: list, label: str) -> list:
    connectors = []
    seen = set()
    for c in conn_in:
        if not isinstance(c, dict):
            raise PluginError(400, f"{label} entries must be objects")
        cid = c.get("id", _MISSING)
        if not isinstance(cid, str) or len(cid) > 64 \
                or not _SLUG.match(cid):
            raise PluginError(
                400, "connector needs slug id "
                     "(e.g. demo-plugin)")
        auth = c.get("auth", "none")
        if not isinstance(auth, str) or auth not in _AUTH_TYPES:
            raise PluginError(
                400, "connector auth must be oauth/api_key/none")
        if cid in seen:
            raise PluginError(400, "duplicate connector id")
        seen.add(cid)
        connectors.append({"id": cid, "auth": auth})
    return connectors


def _field(manifest: dict, key: str, default, types, label: str):
    value = manifest.get(key, _MISSING)
    if value is _MISSING:
        return default
    if not isinstance(value, types):
        raise PluginError(400, f"manifest.{label} has wrong type")
    return value


def _prose_text(value, field: str, cap: int = 500) -> str:
    text = _text(value, field, cap)
    if any((ord(c) < 0x20 and c not in "\n\t") or ord(c) == 0x7f
           for c in text):
        raise PluginError(
            400, f"manifest.{field} must not contain control chars")
    return text


def _license_ok(value: str) -> bool:
    tokens = re.findall(r"\(|\)|[^\s()]+", value)
    if not tokens:
        return False
    pos = 0

    def parse_expr():
        nonlocal pos
        if not parse_term():
            return False
        while pos < len(tokens) and tokens[pos] in ("AND", "OR"):
            pos += 1
            if not parse_term():
                return False
        return True

    def parse_term():
        nonlocal pos
        if pos < len(tokens) and tokens[pos] == "(":
            pos += 1
            if not parse_expr():
                return False
            if pos >= len(tokens) or tokens[pos] != ")":
                return False
            pos += 1
        elif pos < len(tokens) and _LICENSE_WORD.match(tokens[pos]) \
                and tokens[pos] not in ("AND", "OR", "WITH"):
            pos += 1
        else:
            return False
        if pos < len(tokens) and tokens[pos] == "WITH":
            pos += 1
            if pos >= len(tokens) or not _LICENSE_WORD.match(
                    tokens[pos]):
                return False
            pos += 1
        return True

    return parse_expr() and pos == len(tokens)


def _command_ok(command: str) -> bool:
    if not 1 <= len(command) <= 300 or command.startswith("-"):
        return False
    if "://" in command or not any(c.isalnum() for c in command):
        return False
    if re.match(r"[/\\]{2}", command):
        return False  # UNC network-share form (design N8)
    parts = re.split(r"[/\\]", command.lstrip("/\\"))
    for i, part in enumerate(parts):
        if i == 0 and re.fullmatch(r"[A-Za-z]:", part):
            continue
        if part == ".." or not re.fullmatch(
                r"[A-Za-z0-9._-]+", part):
            return False
    return True


def _source_checked(source) -> str:
    if not isinstance(source, str) or len(source) > 200:
        raise PluginError(400, "source must be a slug or https url <=200 (e.g. demo-plugin)")
    if source == "":
        return ""
    if "://" in source:
        return _web_url(source, "source")
    if len(source) <= 64 and _SLUG.match(source):
        _scan_text(source, "source", "identifier")
        return source
    raise PluginError(400, "source must be a slug or https url <=200 (e.g. demo-plugin)")



def _strong_form_name(name: str) -> bool:
    """True when a field name itself is a strong-form credential
    string; such names are never echoed back in warnings."""
    try:
        _scan_text(name, "manifest", "strongform")
    except PluginError:
        return True
    return False


def _raw_token_extra(manifest) -> int:
    """Bytes the canonical dumps undercounts when a numeric
    source token is longer than its parsed value (12.30, a
    past-digit-limit integer sentinel); counted toward 64K."""
    extra = 0
    stack = [(manifest, 0)]
    while stack:
        obj, depth = stack.pop()
        if depth > _MAX_DEPTH:
            raise PluginError(400, "manifest nested too deep")
        if isinstance(obj, dict):
            stack.extend((v, depth + 1)
                         for v in obj.values())
        elif isinstance(obj, list):
            stack.extend((v, depth + 1) for v in obj)
        elif isinstance(obj, (_RawInt, _RawFloat)):
            extra += max(0, len(obj.raw) - len(repr(
                int(obj) if isinstance(obj, _RawInt)
                else float(obj))))
    return extra


def validate_manifest(manifest) -> dict:
    """校验并归一 manifest; 返回 {manifest, risk, warnings, sha256}。

    五步管线: 原始层 -> 逐字段格式 -> 白名单规范化 -> 结构复扫
    -> sha 只基于规范化结果, 原始串永不落库。
    """
    if isinstance(manifest, (str, bytes, bytearray)):
        # Raw JSON text entry (K1b): numeric source tokens are
        # preserved for the exact-label numeric judgment.
        text = bytes(manifest) if isinstance(
            manifest, (bytes, bytearray)) else manifest
        try:
            text_len = len(text.encode() if isinstance(text, str)
                           else text)
        except UnicodeEncodeError:
            raise PluginError(400, "manifest must be JSON-shaped")
        if text_len > MAX_MANIFEST_BYTES:
            raise PluginError(400, "manifest too large")
        try:
            manifest = loads_preserving_number_tokens(text)
        except (ValueError, RecursionError):
            raise PluginError(400, "manifest must be JSON-shaped")
    if not isinstance(manifest, dict):
        raise PluginError(400, "manifest must be an object")
    # Structural precheck, one iterative traversal with the
    # shared depth discipline (gate3 Q3): nesting past
    # _MAX_DEPTH and reference cycles are format refusals
    # before any recursive judgment runs; lone surrogates
    # fail closed as format, never a 500 from an encode
    # deep in the pipeline (P11). Depth policy is the same
    # bound the raw scan applies; the decode bound (Q6,
    # 3 layers) is a separate, documented limit.
    stack = [(manifest, 1, False)]
    path_ids = set()
    while stack:
        cur, depth, exiting = stack.pop()
        if exiting:
            path_ids.discard(id(cur))
            continue
        if depth > _MAX_DEPTH:
            raise PluginError(400, "manifest nested too deep")
        if isinstance(cur, (dict, list)):
            if id(cur) in path_ids:
                raise PluginError(
                    400, "manifest must be JSON-shaped")
            path_ids.add(id(cur))
            stack.append((cur, depth, True))
            children = (list(cur.keys()) + list(cur.values())
                        if isinstance(cur, dict) else cur)
            stack.extend((v, depth + 1, False)
                         for v in children)
        elif isinstance(cur, str) and any(
                0xD800 <= ord(c) <= 0xDFFF for c in cur):
            raise PluginError(400, "manifest must be JSON-shaped")
    try:
        raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
        raw_len = len(raw.encode())
    except (TypeError, ValueError, RecursionError,
            UnicodeEncodeError):
        # A huge int past the digit limit or a lone surrogate
        # must not mask an exact-label refusal or crash (P11/
        # P14): the raw layer judges first, then format.
        _raw_scan(manifest)
        raise PluginError(400, "manifest must be JSON-shaped")
    if raw_len + _raw_token_extra(manifest) > MAX_MANIFEST_BYTES:
        raise PluginError(400, "manifest too large")
    _raw_scan(manifest)
    warnings = []
    unnamed = 0
    for k in sorted(manifest):
        if k in _KNOWN_FIELDS:
            continue
        if _WARN_NAME.match(k) and not _strong_form_name(k):
            warnings.append(f"unknown field ignored: {k}")
        else:
            unnamed += 1
    if unnamed:
        warnings.append(f"unknown fields ignored: {unnamed}")

    name = _text(manifest.get("name", ""), "name", 64)
    if not _SLUG.match(name):
        raise PluginError(
            400, "manifest.name must be a slug (e.g. demo-plugin)")
    version = _text(manifest.get("version", ""), "version", 64)
    _semver_key(version)

    author_in = _field(manifest, "author", {}, dict, "author")
    author = {}
    for k in sorted(author_in):
        if k not in _AUTHOR_FIELDS:
            continue
        if k == "name":
            author[k] = _prose_text(author_in[k], "author.name", 300)
        else:
            author[k] = _text(author_in[k], f"author.{k}", 300)
    if author.get("email"):
        email = author["email"]
        if len(email) > 254 or len(email.split("@")[0]) > 64 \
                or not _EMAIL.match(email):
            raise PluginError(400, "manifest.author.email must be an email (e.g. dev@example.test)")
    if "url" in author:
        author["url"] = _web_url(author["url"], "author.url")

    keywords = _field(manifest, "keywords", [], list, "keywords")
    if len(keywords) > 50 or not all(
            isinstance(k, str) and 1 <= len(k) <= 32
            and _TAG.match(k) for k in keywords):
        raise PluginError(
            400, "manifest.keywords must be tags <=32, list <=50")

    skills = _field(manifest, "skills", [], list, "skills")
    if len(skills) > 100:
        raise PluginError(400, "manifest.skills must be a list <=100")
    skills = [_safe_rel_path(x, "skills[]") for x in skills]

    mcp_in = _field(manifest, "mcpServers", {}, dict, "mcpServers")
    if len(mcp_in) > 20:
        raise PluginError(
            400, "manifest.mcpServers must be an object <=20")
    mcp = {}
    has_command = False
    for srv_name, srv in mcp_in.items():
        if (not isinstance(srv_name, str) or len(srv_name) > 64
                or not _SLUG.match(srv_name)
                or not isinstance(srv, dict)):
            raise PluginError(
                400, "mcpServers entry invalid (slug name, "
                     "e.g. demo-plugin)")
        env = _field(srv, "env", [], list,
                     "mcpServers.*.env")
        if len(env) > 50 or not all(
                isinstance(e, str) and _ENV_NAME.match(e)
                for e in env):
            raise PluginError(
                400, "mcpServers env: names only, never values")
        if ("command" in srv) == ("url" in srv):
            raise PluginError(
                400, "mcpServers entry needs exactly one of "
                     "command or url")
        if "command" in srv:
            has_command = True
            command = _text(
                srv["command"], "mcpServers.*.command", 300)
            if not _command_ok(command):
                raise PluginError(
                    400, "mcpServers command must be a "
                         "single executable token")
            args = _field(srv, "args", [], list,
                          "mcpServers.*.args")
            if len(args) > 100 or not all(
                    isinstance(a, str) and len(a) <= 300
                    and not any(ord(c) < 0x20 or ord(c) == 0x7f
                                for c in a) for a in args):
                raise PluginError(
                    400, "mcpServers args invalid")
            entry = {"command": command, "args": list(args)}
        else:
            url = _text(srv["url"], "mcpServers.*.url", 500)
            entry = {"url": _web_url(
                url, "mcpServers.*.url",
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
        connectors = _validate_connectors(
            conn_raw, "manifest.connectors")
    if apps_raw is not _MISSING:
        if not isinstance(apps_raw, list) or len(apps_raw) > 50:
            raise PluginError(400, "manifest.apps must be a list <=50")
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
                    and "\x00" not in e["command"]
                    and len(e["command"]) <= 500
                    for e in entries)):
            raise PluginError(
                400, f"hooks.{event} entries need non-empty command")
        hooks[event] = [{"command": e["command"]} for e in entries]

    iface_in = _field(manifest, "interface", {}, dict, "interface")
    interface = {}
    for k in sorted(iface_in):
        if k not in _INTERFACE_TEXT:
            continue
        if k == "category":
            interface[k] = _prose_text(iface_in[k],
                                       "interface.category", 64)
        elif k in ("displayName", "shortDescription",
                   "longDescription", "developerName"):
            interface[k] = _prose_text(iface_in[k],
                                       f"interface.{k}", 500)
        else:
            interface[k] = _text(iface_in[k], f"interface.{k}", 500)
    if interface.get("brandColor") and not _BRAND_COLOR.match(
            interface["brandColor"]):
        raise PluginError(400, "manifest.interface.brandColor must be a hex color (e.g. #0B1F3A)")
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
            interface["defaultPrompt"] = _prose_text(
                dp, "interface.defaultPrompt")
        elif (isinstance(dp, list) and len(dp) <= 10 and all(
                isinstance(x, str) and x.strip() and len(x) <= 500
                for x in dp)):
            interface["defaultPrompt"] = [
                _prose_text(x, "interface.defaultPrompt") for x in dp]
        else:
            raise PluginError(400, "interface.defaultPrompt invalid")
    if "capabilities" in iface_in:
        caps = iface_in["capabilities"]
        if (not isinstance(caps, list) or len(caps) > 50 or not all(
                isinstance(x, str) and 1 <= len(x) <= 32
                and _TAG.match(x) for x in caps)):
            raise PluginError(
                400, "interface.capabilities must be tags <=32")
        interface["capabilities"] = list(caps)

    license_value = _text(manifest.get("license", ""), "license", 100)
    if license_value and not _license_ok(license_value):
        raise PluginError(400, "manifest.license must be an SPDX expression (e.g. MIT)")

    risk = "high" if (hooks or has_command) else "low"
    normalized = {
        "name": name, "version": version,
        "description": _prose_text(
            manifest.get("description", ""), "description"),
        "author": author,
        "homepage": _web_url(
            _text(manifest.get("homepage", ""), "homepage", 500),
            "homepage"),
        "repository": _web_url(
            _text(manifest.get("repository", ""), "repository", 500),
            "repository", allow_git=True),
        "license": license_value,
        "keywords": list(keywords), "skills": skills,
        "mcpServers": mcp, "connectors": connectors,
        "hooks": hooks, "interface": interface,
    }
    _scan_normalized(normalized, "manifest")
    canon = json.dumps(normalized, ensure_ascii=False, sort_keys=True)
    return {"manifest": normalized, "risk": risk, "warnings": warnings,
            "sha256": hashlib.sha256(
                canon.encode("utf-8", "surrogatepass")).hexdigest()}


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
    """Read path re-checks every echoed column by format; a bad
    column clears and marks corrupt, the row stays recoverable /
    uninstallable (addressed by stored plugin_id, not the view)."""
    d = dict(row)
    d["enabled"] = d.get("enabled") in (1, True, "1")
    d["risk_acknowledged"] = d.get("risk_acknowledged") in (1, True, "1")
    corrupt = False
    raw = d.pop("manifest_json", "")
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "ignore")
    try:
        parsed = (loads_preserving_number_tokens(raw)
                  if isinstance(raw, str) else raw)
        d["manifest"] = validate_manifest(parsed)["manifest"]
    except Exception:
        d["manifest"] = {}
        corrupt = True
    for col in ("tenant_id", "plugin_id", "name", "version",
                "manifest_sha256", "risk_ack_version",
                "risk_ack_sha256", "installed_at", "updated_at",
                "source"):
        if col in d:
            d[col] = _col_str(d[col])

    def clear(col):
        nonlocal corrupt
        d[col] = ""
        corrupt = True

    # Slug shape alone is not enough: a strong-form string can
    # be slug-shaped (sk-...), so identifier columns also pass
    # the strong-form residual check or clear + corrupt.
    for col in ("plugin_id", "name"):
        if not (len(d.get(col, "")) <= 64
                and _SLUG.match(d.get(col, ""))) \
                or _strong_form_name(d.get(col, "")):
            clear(col)
    if d.get("tenant_id") and _strong_form_name(d["tenant_id"]):
        clear("tenant_id")
    try:
        _semver_key(d.get("version", ""))
    except PluginError:
        clear("version")
    if not _SHA256.match(d.get("manifest_sha256", "")):
        clear("manifest_sha256")
    if d.get("risk_ack_sha256") and not _SHA256.match(
            d["risk_ack_sha256"]):
        clear("risk_ack_sha256")
    if d.get("risk_ack_version"):
        try:
            _semver_key(d["risk_ack_version"])
        except PluginError:
            clear("risk_ack_version")
    for col in ("installed_at", "updated_at"):
        if col in d:
            stamp = d[col]
            ok_stamp = bool(_TIMESTAMP.match(stamp))
            if ok_stamp:
                try:
                    datetime.fromisoformat(
                        stamp.replace("Z", "+00:00"))
                except ValueError:
                    ok_stamp = False
            if not ok_stamp:
                clear(col)
    if d.get("risk") not in ("low", "high"):
        d["risk"] = "high"
        corrupt = True
    try:
        d["source"] = _source_checked(d.get("source", ""))
    except PluginError:
        clear("source")
    if corrupt:
        d["manifest_corrupt"] = True
    return d


def _get(conn, tenant_id: str, plugin_id: str):
    return conn.execute(
        "SELECT * FROM plugin_installs WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id)).fetchone()


def install(tenant_id: str, manifest, *, acknowledge_risk: bool = False,
            allow_downgrade: bool = False, source: str = "") -> dict:
    # Install takes a manifest object only; the raw-string
    # entry is for internal re-check, a double-encoded JSON
    # string is not an installable manifest (P12).
    if not isinstance(manifest, dict):
        raise PluginError(400, "manifest must be an object")
    checked = validate_manifest(manifest)
    source = _source_checked(source)
    m = checked["manifest"]
    now = _now()
    with db.connect() as conn:
        ensure_table(conn)
        old = _get(conn, tenant_id, m["name"])
        if old is not None and allow_downgrade is not True and (
                _semver_key(m["version"])
                < _semver_key(old["version"])):
            raise PluginError(
                409, "downgrade refused; "
                     "pass allow_downgrade=true to force")
        same_package = old is not None and (
            old["manifest_sha256"] == checked["sha256"])
        ack = acknowledge_risk is True or (
            old is not None
            and old["risk_acknowledged"] in (1, True, "1")
            and old["risk_ack_version"] == m["version"]
            and old["risk_ack_sha256"] == checked["sha256"])
        if checked["risk"] == "high" and not ack:
            raise PluginError(
                403, "plugin declares hooks or local MCP command "
                     "(high risk); acknowledge_risk=true required")
        enabled = 1 if (
            old is not None
            and old["enabled"] in (1, True, "1")
            and (same_package or checked["risk"] != "high")) else 0
        conn.execute(
            "INSERT INTO plugin_installs (tenant_id, plugin_id, name,"
            " version, manifest_json, manifest_sha256, enabled, risk,"
            " risk_acknowledged, risk_ack_version, risk_ack_sha256,"
            " source, installed_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(tenant_id, plugin_id) DO UPDATE SET"
            " name=excluded.name, version=excluded.version,"
            " manifest_json=excluded.manifest_json,"
            " manifest_sha256=excluded.manifest_sha256,"
            " risk=excluded.risk,"
            " risk_acknowledged=excluded.risk_acknowledged,"
            " risk_ack_version=excluded.risk_ack_version,"
            " risk_ack_sha256=excluded.risk_ack_sha256,"
            " enabled=excluded.enabled, source=excluded.source,"
            " updated_at=excluded.updated_at",
            (tenant_id, m["name"], m["name"], m["version"],
             json.dumps(m, ensure_ascii=False, sort_keys=True),
             checked["sha256"], enabled, checked["risk"],
             1 if ack else 0, m["version"] if ack else "",
             checked["sha256"] if ack else "",
             source, now, now))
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
            (1 if enabled is True else 0, _now(), tenant_id,
             plugin_id))
        conn.commit()
        if cur.rowcount == 0:
            raise PluginError(404, "plugin not installed")
        return _view(_get(conn, tenant_id, plugin_id))


def uninstall(tenant_id: str, plugin_id: str) -> dict:
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "DELETE FROM plugin_installs WHERE tenant_id=?"
            " AND plugin_id=?", (tenant_id, plugin_id))
        conn.commit()
        if cur.rowcount == 0:
            raise PluginError(404, "plugin not installed")
    return {"plugin_id": plugin_id, "uninstalled": True}


def update_check(tenant_id: str, plugin_id: str,
                 latest_version: str) -> dict:
    _semver_key(latest_version)
    with db.connect() as conn:
        ensure_table(conn)
        row = _get(conn, tenant_id, plugin_id)
    if row is None:
        raise PluginError(404, "plugin not installed")
    return {
        "plugin_id": plugin_id,
        "installed_version": row["version"],
        "latest_version": latest_version,
        "update_available": _semver_key(latest_version)
        > _semver_key(row["version"]),
        "advisory": True,
    }

_PREFIX_PATTERNS = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}"),
    # Strong-form prefixes match case-insensitively at the
    # one strong-form layer (gate3 Q1): a lowercased
    # AKIA/AIza shape is the same credential shape in
    # every text field and inside placeholders.
    re.compile(r"(?i)\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{10,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}"),
    re.compile(r"\bwhsec_[A-Za-z0-9]{10,}"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    # Further known vendor key shapes (decision A layer 1:
    # a documented vendor prefix is a strong form, not a
    # descriptive word).
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bdop_v1_[A-Za-z0-9]{20,}"),
    re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bshpat_[A-Za-z0-9]{16,}"),
    re.compile(r"\bxai-[A-Za-z0-9]{20,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    re.compile(r"\br8_[A-Za-z0-9]{20,}"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\blin_api_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)\bAKIA[0-9A-Z]{16}\b"),
    # webhook URLs carry the credential in the path itself
    re.compile(r"hooks\.slack\.com/services/[A-Za-z0-9/]{10,}|"
               r"discord(?:app)?\.com/api/webhooks/\d+/"
               r"[A-Za-z0-9_-]{10,}"),
)
_SK_PROSE = re.compile(
    r"(?i)\bsk(?:\s*-\s*|[-_.])[A-Za-z0-9][A-Za-z0-9_.-]{7,}")
_SK_IDENT = re.compile(
    r"(?i)\bsk[-_.](?:(?:ant|proj|live|test)[-_.]?[A-Za-z0-9]{6,}"
    r"|[A-Za-z0-9_-]{20,})")
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\."
    r"[A-Za-z0-9_-]{8,}")
_USERINFO = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://[^\s/@]+@")
_USERINFO_REL = re.compile(r"(?<![\w/])//[^\s/@:]+:[^\s/@]+@")
_AUTH_SCHEME = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)?(bearer|basic)\s+"
    r"([A-Za-z0-9._~+/=-]{3,})")
_HEADER = re.compile(
    r"(?i)\b(x-api-key|api-key|cookie|set-cookie)\s*:\s*(\S+)")
# One name shape everywhere: segments joined by any of [-_. \t/+\\]
# (api key / api  key / api\tkey / api.key / api-key / api_key are
# the same name to the judge below, B4-R4b).
# Digit-start protocol names (8021x_code, 2fa_code,
# 3des_key) are names too (B4-R6a-R2-R1-R1): the one
# name shape allows a digit-start segment with a letter.
_NAME = (r"(?:[A-Za-z][A-Za-z0-9]*|[0-9]+[A-Za-z][A-Za-z0-9]*"
         r"|[0-9]+(?=[-_. \t/+\\]+[A-Za-z]))"
         r"(?:[-_. \t/+\\]+[A-Za-z0-9]+){0,5}")
# Assignment, overlapping lookahead scan: "Note: auth: <v>" must not
# let the first pair swallow the credential name as its value.
_ASSIGN = re.compile(
    r"(?=(?<![A-Za-z0-9_-])[\"']?(" + _NAME + r")[\"']?"
    r"\s*[:=]\s*[\"']?([^\s\"',;\]}&?#]+))")
# Flag value: explicit separators (=, :, quoted) capture a value in
# every mode; a bare space-separated word (last group) keeps the
# prose threshold (discussion like "pass --api-key at runtime").
_FLAG = re.compile(
    r"(?<![\w-])-{1,2}([A-Za-z0-9][A-Za-z0-9_.-]*)"
    r"(?:\s*[:=]\s*\"([^\"]+)\"|\s*[:=]\s*'([^']+)'"
    r"|[:=]([^\s\"']+)"
    r"|\s+\"([^\"]+)\"|\s+'([^']+)'"
    r"|\s+([^\s\"']+))?")
# Single pair parser for query / fragment / path parameters in any
# field (B4-R4a): one place judges ?k=v, &k=v, #k=v, ;k=v and the
# colon forms ;k:v / ?k:v, dotted keys included, quoted values
# included. The auth-action exception lives with this parser only.
_PAIR = re.compile(
    r"[?&#;]([A-Za-z0-9][A-Za-z0-9_.\-\[\]]{0,63})\s*[:=]\s*[\"']?"
    r"([^\s&#;\"'<>]+)")
_B64_CANDIDATE = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
_HEX_CANDIDATE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
# Strong value shapes (decision A layer 1): payment / identity
# number forms and high-entropy strings refuse under any name,
# including a descriptive one (gift_card_number=<Luhn number>).
_CARD_CANDIDATE = re.compile(r"(?<![0-9])(?:[0-9][ -]?){12,18}[0-9](?![0-9])")
_SSN_SHAPE = re.compile(r"\b(?!000|666|9[0-9][0-9])[0-9]{3}-"
                        r"(?!00)[0-9]{2}-(?!0000)[0-9]{4}\b")
_IBAN_CANDIDATE = re.compile(r"\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}\b")
# Candidate extraction judges the complete token over one
# alphabet (B3-R22): base64 (+/=) and base64url (-_) symbols
# are candidate characters wherever they sit, so a '-'- or
# '_'-led len24 token and a padded token (22 chars + ==,
# 23 + =) are candidates exactly like an alphanumeric-led
# one, with '=' padding counted in the length. The payload
# floor is 22 so the padded forms reach the 24-char judgment
# with their padding; unpadded candidates still need 24.
_ENTROPY_CANDIDATE = re.compile(
    r"[A-Za-z0-9+/_\-]{22,}={0,2}")



def _word_form(seg: str) -> bool:
    """Ordinary English word shape (B4-R25): pronounceable
    alpha segment, vowel ratio and consonant clusters in
    English range. No dictionary, no concept membership:
    lantern / compass / umbrella / butcher / dentist are
    word-form heads; an acronym or random cluster is not."""
    if not seg.isalpha() or not 3 <= len(seg) <= 24:
        return False
    vowels = sum(c in "aeiouy" for c in seg)
    if not 0.16 * len(seg) <= vowels <= 0.85 * len(seg):
        return False
    if any(len(c) > 4 for c in re.findall(r"[^aeiouy]+", seg)):
        return False
    if sum(c in "jqxz" for c in seg) > 2:
        return False
    return True



_ONSETS = {
    "", "b", "c", "d", "f", "g", "h", "j", "k", "l", "m",
    "n", "p", "r", "s", "t", "v", "w", "z", "bl", "br",
    "cl", "cr", "dr", "dw", "fl", "fr", "gl", "gr", "kl",
    "kr", "pl", "pr", "sc", "sk", "sl", "sm", "sn", "sp",
    "st", "sw", "tr", "tw", "thr", "shr", "spr", "str",
    "scr", "squ", "chr", "ph", "sh", "ch", "th", "wh",
    "qu", "gn", "kn", "wr", "ps", "sch", "scl", "spl", "rh", "sq", "gh",
    "fj", "bj", "dj", "gj", "hj", "kj", "lj", "mj", "nj",
    "kh",
    "schn", "schm", "schw", "schr",
    "pj", "rj", "sj", "tj", "vj", "zj", "hl", "thl",
}
_CODAS = {
    "", "b", "c", "d", "f", "g", "k", "l", "m", "n", "p",
    "r", "s", "t", "v", "x", "z", "ck", "ng", "nk", "nd",
    "nt", "mp", "st", "sk", "sp", "ft", "ld", "lf", "lk",
    "lm", "lp", "lt", "rb", "rd", "rf", "rg", "rk", "rl",
    "rm", "rn", "rp", "rs", "rt", "ct", "pt", "xt", "nth",
    "rst", "mpt", "nch", "rch", "lch", "dge", "ll", "ss",
    "ff", "zz", "bb", "dd", "gg", "mm", "nn", "pp", "rr",
    "tt", "cc", "sh", "ch", "th", "ph", "gh", "que",
    "nce", "nse", "rse", "lse", "mse", "nge", "rge",
    "ws", "ls", "rs", "ts", "ks", "ps", "fs", "ms", "ns", "h",
    "ldt", "tl", "ngth", "lfth", "rmth",
    "lve", "rve", "nce", "dth", "rth", "lth", "ght", "w", "lls", "ds", "thm", "mn",
    "bs", "gs", "ms", "ns", "ps", "sth", "rfs", "lfs",
    "xth", "sps", "sts", "sks", "fts", "lts", "rts",
    "scht", "rscht", "sm", "nc",
    "nts", "nds", "mps", "nks", "ngs", "rds", "rks",
    "lps", "rps", "cts", "pts", "xts", "sch", "tch",
}



def _ordinary_form(seg: str) -> bool:
    """Ordinary English phonotactics (B4-R28): legal
    onset / coda clusters around vowel nuclei. Acronym
    shapes (ospf / ldap / rfid / cdma kin) carry
    illegal clusters and are not ordinary forms;
    ordinary nouns (crocus / fjord / nightstand kin,
    compounds split by the caller) are."""
    if not seg.isalpha() or not 3 <= len(seg) <= 24:
        return False
    if not any(c in "aeiouy" for c in seg):
        return False
    parts = re.split(r"([aeiouy]+)", seg.replace("qu", "k"))
    # parts: cluster, vowel, cluster, vowel, ..., cluster
    clusters = parts[::2]
    if clusters[0] not in _ONSETS:
        return False
    if clusters[-1] not in _CODAS:
        return False
    for cluster in clusters[1:-1]:
        if len(cluster) <= 1:
            continue
        if cluster in _ONSETS or cluster in _CODAS:
            continue
        if not any(cluster[:i] in _CODAS
                   and cluster[i:] in _ONSETS
                   for i in range(1, len(cluster))):
            return False
    return _word_form(seg)



def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def _iban_ok(text: str) -> bool:
    rearranged = text[4:] + text[:4]
    numeric = "".join(str(int(c, 36)) for c in rearranged)
    return int(numeric) % 97 == 1


_COMMON_BIGRAMS = set(
    "th he in er an re on at en nd ti es or te of ed is it al "
    "ar st to nt ng se ha as ou io le ve co me de hi ri ro ic "
    "ne ea ra ce li ch ll be ma si om ur ca el ta la ns di fo "
    "ho pe ec pr no ct us ac ot il tr ly nc et ut ss so rs un "
    "lo wa ge ie wh ki pa im ol rt iv ia ad fe po ga ul ni ts "
    "mo ow ag ex ai au ei ui qu ck ph gh sh wr kn gn mb "
    "ex".split())

_COMMON_TRIGRAMS = set(
    "the and ing ion tio ent ere her ter est ers ati hat ate "
    "his con res ver all ons nce men ith ted pro thi wit are "
    "ess not ive was ect rea com eve per int sta cti ica ist "
    "ear ain one our iti rat ine ile ize yze chr oni reg try "
    "sch mig ste ini tia liz rel sio bui pha par poi pat can "
    "did fin ser pus han fet ema jso dat qui ckl exe cut que "
    "jir exp ort max imi qua lit syn eco sys tem pip eli "
    "lin tra ans for orm dat bas wor flo han dle man age "
    "ser vic pla gro bal loc rem ote net wor kfl ow ren "
    "end nde der ins nst tal lle led str tru ruc uct ctu "
    "tur ure con fig ura tio set tin ngs sch edu les bac "
    "ack ckg kgr rou oun und che hec eck cks ksu sum dig "
    "ige ges ava ila abl ble wor kfl rep lic pro vid der".split())


def _word_like(token: str) -> bool:
    """Structure half of the entropy judgment, one rule for
    B3/B4: a candidate passes only when camel / separator
    splitting cuts it into at least two word-shaped alpha
    segments (synchronizePluginRegistryEntries2026,
    background_update_scheduler_2026,
    src/components/UserProfileSettingsPanel,
    version20261218build00012345). Segment shape is English
    phonotactics, no dictionary: mean segment length, vowel
    ratio (y counts, synchronize / registry / ecosystem),
    consonant clusters (background / synchronize carry a
    4-cluster, downstream a 5-cluster; excess over 3 is
    budgeted across the token), at most one single-letter
    segment, acronym segments bounded (an all-upper
    separator-delimited name is judged as words, not
    acronyms), digit runs by position and share (version /
    step / build-stamp infixes are legal structure,
    B4-R21), and an entropy ceiling that follows length:
    word-shaped identifiers repeat common letters, random
    strings do not, whatever segments they split into.
    A single segment passes only as a long word with a
    digit tail under a tight entropy ceiling
    (internationalization2026); a bare single-class random
    string (pure lower / upper / digit) cannot pass on
    vowel ratio or class count (B3-R20), and a long camel
    identifier is not refused for its total length or
    segment count (B4-R20)."""
    core = token.strip("_-/+=")
    parts = [p for p in re.split(r"[-_/+.]+", core) if p]
    segments = []
    for part in parts:
        # split camel humps and letter/digit boundaries
        segments.extend(re.findall(
            r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|[0-9]+", part))
    alpha = [seg for seg in segments if seg.isalpha()]
    digits = [seg for seg in segments if seg.isdigit()]
    if len(alpha) == 1 and digits:
        # Single long word plus a year/stamp tail
        # (internationalization2026, B4-R21): judged on the
        # segment's own structure -- length, vowel ratio,
        # consonant clusters, and a tight entropy ceiling a
        # random single-class string of the same length does
        # not meet. No digit tail, no single-segment pass, so
        # B3 single-class random strings still refuse.
        seg = alpha[0].lower()
        if len(seg) < 16 or not (
                alpha[0].islower() or alpha[0].istitle()
                or alpha[0].isupper()):
            return False
        vowels = sum(c in "aeiouy" for c in seg)
        if not 0.32 * len(seg) <= vowels <= 0.58 * len(seg):
            return False
        if any(len(c) > 3
               for c in re.findall(r"[^aeiouy]+", seg)):
            return False
        if len(digits) > 2 or sum(len(d) for d in digits) > 8:
            return False
        stripped = re.sub(r"[-_/+.=]", "", core)
        n = len(stripped)
        entropy = -sum((stripped.count(c) / n)
                       * math.log2(stripped.count(c) / n)
                       for c in set(stripped))
        return entropy <= 3.9
    if len(alpha) == 1 and not digits:
        # Long fused descriptive name (B4-R39):
        # polypropylenecuttercount kin is one ordinary
        # compound segment, judged like the long word +
        # digit tail above -- ordinary phonotactics,
        # vowel ratio and a tight entropy ceiling a
        # random single-class string does not meet.
        seg = alpha[0].lower()
        if len(seg) < 22 or not alpha[0].islower():
            return False
        if not _ordinary_form(seg):
            return False
        vowels = sum(c in "aeiouy" for c in seg)
        if not 0.32 * len(seg) <= vowels <= 0.58 * len(seg):
            return False
        n = len(seg)
        entropy = -sum((seg.count(c) / n)
                       * math.log2(seg.count(c) / n)
                       for c in set(seg))
        return entropy <= 3.9
    if len(alpha) < 2:
        return False
    if digits and len(parts) == 1 and all(
            seg.islower() for seg in alpha) and not (
            sum(len(seg) for seg in alpha) >= 12
            and sum(len(seg) for seg in alpha)
            / len(alpha) >= 4.5):
        # Digit-separated all-lowercase runs are the random
        # LD shape, not an identifier: legal digit-infix
        # identifiers carry camel humps or separators
        # (releaseVersion1Build20261218,
        # release_version_1_build_20261218). The single long
        # word + year shape is judged above.
        return False
    if sum(1 for seg in alpha if len(seg) == 1) > 1:
        return False
    upper = [seg for seg in alpha
             if len(seg) >= 2 and seg.isupper()]
    # BACKGROUND_UPDATE_SCHEDULER_2026 is words in caps, not
    # a run of acronyms; judge its segments as words below.
    caps_words = len(parts) >= 2 and all(
        seg.isupper() for seg in alpha if len(seg) >= 2)
    if not caps_words and (len(upper) > 2 or sum(
            1 for seg in upper if len(seg) == 2) > 1):
        return False
    if len(parts) == 1 and any(len(seg) > 6 for seg in upper):
        return False
    alpha_len = sum(len(seg) for seg in alpha)
    if alpha_len / len(alpha) < 3.3:
        return False
    if sum(len(seg) for seg in alpha
           if len(seg) >= 3) < 0.8 * alpha_len:
        return False
    excess = 0
    vowelless3 = 0
    for seg in alpha:
        if len(seg) == 1:
            continue
        if seg.isupper() and not (caps_words and len(seg) >= 4):
            continue  # acronym segment, bounded above
        low = seg.lower()
        if len(seg) >= 6 and not any(c in "aeiouy" for c in low):
            return False
        if 4 <= len(seg) <= 5 and not any(
                c in "aeiouy" for c in low):
            # short acronym segment (http, xlsx, xsd): bounded
            # count, judged with the word segments around it
            vowelless3 += 1
        if len(seg) == 3 and not any(c in "aeiouy" for c in low):
            vowelless3 += 1
        for cluster in re.findall(r"[^aeiouy]+", low):
            if len(cluster) > 5:
                return False
            excess += max(0, len(cluster) - 3)
    if vowelless3 > 2 or excess > 4:
        return False
    # Acronym segments (HTTP, http, xlsx) carry no vowels by
    # construction; they do not dilute the word segments'
    # vowel ratio.
    word_alpha = [seg for seg in alpha if not (
        len(seg) <= 5 and not any(
            c in "aeiouy" for c in seg.lower()))]
    vowels = sum(c in "aeiouy" for seg in word_alpha
                 for c in seg.lower())
    if word_alpha and vowels < 0.24 * sum(
            len(seg) for seg in word_alpha):
        return False
    # Rare-letter density: English word segments carry at
    # most a couple of j/q/x/z letters across a whole
    # identifier (synchronize, exception); random segments
    # that split word-shaped accumulate them.
    rare = sum(c in "jqxz" for seg in alpha
               for c in seg.lower())
    if rare > 5 and rare > 0.18 * alpha_len:
        return False
    # Digit runs judge by position and share, not a count cap
    # (B4-R21): version / step / build-stamp infixes
    # (releaseVersion1Build20261218,
    # version2Point0ReleaseNotes2026) are legal structure.
    # Bounded runs, bounded total, and digits stay the minor
    # share beside the word segments.
    if len(digits) > 6 or any(len(d) > 8 for d in digits):
        return False
    stripped = re.sub(r"[-_/+.=]", "", core)
    if alpha_len < 0.35 * len(stripped):
        return False
    digit_len = sum(len(d) for d in digits)
    if digit_len > 18 or digit_len > 0.85 * alpha_len:
        # Long stamp runs beside long word segments
        # (version20261218build00012345) stay legal.
        if not (all(len(d) >= 4 for d in digits)
                and alpha_len / len(alpha) >= 4.5
                and digit_len <= 18):
            return False
    n = len(stripped)
    ceiling = (4.45 if n < 29 else 4.55 if n < 33
               else 4.65 if n < 41 else 4.75)
    entropy = -sum((stripped.count(c) / n)
                   * math.log2(stripped.count(c) / n)
                   for c in set(stripped))
    if entropy > ceiling:
        return False
    if len(alpha) >= 3 and not (
            len(parts) > 1 and all(
                seg.islower() for seg in alpha)):
        # Camel n-gram structure (B4-R23): thresholds
        # calibrated on legal vs syllable-random generation
        # sets; long-segment real-word identifiers carry
        # rare-letter words with dipping scores.
        bigrams = [seg.lower()[i:i + 2]
                   for seg in alpha if len(seg) >= 3
                   and not seg.isupper()
                   for i in range(len(seg) - 1)]
        bigram_hits = sum(b in _COMMON_BIGRAMS
                          for b in bigrams)
        trigrams = [seg.lower()[i:i + 3]
                    for seg in alpha if len(seg) >= 4
                    and not seg.isupper()
                    for i in range(len(seg) - 2)]
        trigram_hits = sum(t in _COMMON_TRIGRAMS
                           for t in trigrams)
        # Long-segment identifiers (mean segment >= 6.5
        # with an 8+ segment: visualizeJupyterNotebooks,
        # photographZebraXylophone kin) carry rare-letter
        # real words whose n-gram scores dip; short-segment
        # pronounceable random camel keeps the strict pair.
        long_segment = alpha_len / len(alpha) >= 6.5 and \
            max(len(seg) for seg in alpha) >= 8
        bigram_floor = 0.36 if long_segment else 0.44
        trigram_floor = 0.05 if long_segment else 0.15
        if bigrams and bigram_hits < bigram_floor * len(bigrams):
            return False
        if trigrams and trigram_hits < \
                trigram_floor * len(trigrams):
            return False
    return True


def _high_entropy(token: str) -> bool:
    """Entropy + structure, unified (B3/B4-R20): a candidate
    of 24+ chars refuses unless it is word-like structure
    above, a hex checksum carrying a hex letter (pure-digit
    strings are not checksums and refuse like any other
    single-class random string), a UUID, or a plainly
    patterned repeat (entropy under 2, e.g. a redaction
    run). There is no character-class gate and no
    single-class entropy threshold to slip under: the
    structure judgment is the only pass, so single-class
    and multi-class random strings refuse alike."""
    if re.fullmatch(r"[0-9a-fA-F]+", token) and \
            re.search(r"[a-fA-F]", token):
        return False
    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
                    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                    r"[0-9a-fA-F]{12}", token):
        return False
    if _word_like(token):
        return False
    n = len(token)
    entropy = -sum((token.count(c) / n)
                   * math.log2(token.count(c) / n)
                   for c in set(token))
    return entropy >= 2.0


def _strong_value_shape(text: str, mode: str) -> bool:
    if _SSN_SHAPE.search(text):
        return True
    for m in _CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"[^0-9]", "", m.group(0))
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 \
                and _luhn_ok(digits):
            return True
    for m in _IBAN_CANDIDATE.finditer(text):
        if _iban_ok(m.group(0)):
            return True
    if mode != "identifier":
        for m in _ENTROPY_CANDIDATE.finditer(text):
            token = m.group(0)
            # No length ceiling (B3-R24): a long candidate
            # judges whole when word-shaped, otherwise in
            # 48-char chunks, so a 73/80/96-char random
            # string refuses exactly like a 72-char one and
            # scanning stays linear. Unpadded candidates
            # need 24 chars; '=' padding counts toward the
            # 24 (22 + ==, 23 + =) with a 22-char payload
            # floor.
            payload = token.rstrip("=")
            if len(token) < 24 or len(payload) < 22:
                continue
            if len(token) <= 72:
                if _high_entropy(token):
                    return True
            elif not _word_like(token):
                # Structured long candidate (flag/path chain
                # concatenated in args joins): separator
                # parts are short word segments, no part is
                # itself a high-entropy string. A separator-
                # less random long string, or one whose parts
                # are random, refuses by chunk entropy.
                parts = [part for part in re.split(
                    r"[-_/+=]+", token) if part]
                # Structured means word-shaped parts, not
                # merely short parts (B3-R25): separator-
                # joined random parts are one strong form
                # with the separators removed.
                structured = len(parts) >= 3 and all(
                    len(part) <= 4
                    or _word_like(part)
                    or (len(part) <= 16 and part.isalpha()
                        and _word_form(part.lower()))
                    or (len(part) <= 16 and re.fullmatch(
                        r"[A-Za-z]+[0-9]+", part)
                        and (len(re.match(
                                r"[A-Za-z]+", part).group(0)) <= 4
                             or _word_form(
                                re.match(r"[A-Za-z]+", part)
                                .group(0).lower())))
                    or part.isdigit()
                    for part in parts)
                if not structured and any(
                        _high_entropy(token[i:i + 48])
                        for i in range(0, len(token) - 23, 24)):
                    return True
        # Separator-joined long tokens judge with the
        # separators removed, same pipeline as the
        # separatorless form (B3-R25): '-' / '_' / '/' /
        # '+' / '=' joins of random parts refuse exactly
        # like the stripped string; a word-shaped joined
        # identifier (background-update-scheduler-...)
        # passes on word shape, whatever the separator.
        # Token-wise with a length cap: a separatorless
        # long run never enters the regex, and a huge
        # joined token judges on its first 1024 chars
        # (stripped >= 48 is decided long before that),
        # so scanning stays linear (B3-R25 perf).
        sep_tokens = []
        for raw in re.split(r"[\s\"'<>]+", text):
            if len(raw) >= 48 and any(
                    c in raw for c in "-_/+="):
                sep_tokens.extend(re.findall(
                    r"[A-Za-z0-9]++(?:[-_/+=][A-Za-z0-9]++)+",
                    raw[:1024]))
        for token in sep_tokens:
            stripped = re.sub(r"[-_/+=]", "", token)
            if len(stripped) < 48:
                continue
            if not _word_like(token):
                if _high_entropy(stripped):
                    return True
                continue
            # Syllable-random parts split word-shaped but
            # carry no English trigram structure; a real
            # word-segment identifier does (same floors as
            # the camel n-gram judgment in _word_like).
            parts = [part.lower() for part in re.split(
                r"[-_/+=]", token) if part.isalpha()]
            trigrams = [part[i:i + 3] for part in parts
                        if len(part) >= 4
                        for i in range(len(part) - 2)]
            if trigrams and sum(
                    t in _COMMON_TRIGRAMS
                    for t in trigrams) < 0.12 * len(trigrams) \
                    and _high_entropy(stripped):
                return True
        # Dotted segments judge joined, scanned token-wise
        # so a long dotless run stays linear (no regex
        # backtracking over segment lengths). Segment
        # length 1 is a candidate segment (B3-R25) and
        # there is no joined-length ceiling; legal dotted
        # forms (version / domain / filename / path / IP /
        # semver) stay out by joined length or word shape
        # in _high_entropy.
        for token in re.split(r"[\s\"'<>]+", text):
            if "." not in token:
                continue
            token = token.strip(".,;:()[]{}")
            segs = token.split(".")
            if len(segs) < 2 or not all(
                    1 <= len(seg) and re.fullmatch(
                        r"[A-Za-z0-9+/\-_]+", seg)
                    for seg in segs):
                continue
            joined = token.replace(".", "")
            # Word-shaped dotted segments (version stamps:
            # release-2026.12.18-build-000123) carry segment
            # evidence like every other entropy arm (P13).
            subsegs = [sub for seg in segs
                       for sub in re.split(r"[-_]", seg) if sub]
            if all(seg.isdigit() or _ordinary_form(seg.lower())
                   or len(seg) <= 3 for seg in subsegs) and any(
                    seg.isalpha() and _ordinary_form(seg.lower())
                    for seg in subsegs):
                continue
            if len(joined) >= 24 and _high_entropy(token):
                return True
    return False


def _decoded_candidates(text: str):
    """Base64/hex blobs that decode to printable text, for one
    bounded re-scan. Only a credential shape in the decoded text
    refuses; an opaque blob by itself does not."""
    out = []
    # rot13 is another encoding layer: re-scan only when the
    # decoded text actually carries a strong prefix shape, so
    # ordinary prose never recurses.
    import codecs
    rotated = codecs.decode(text, "rot_13")
    if rotated != text and (re.search(
            r"(?i)sk[-_.]|gh[pousr]_|AKIA|AIza|"
            r"xox[baprs]-|glpat-|github_pat_",
            rotated) or _contains_pem_header(rotated)):
        out.append(rotated)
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


