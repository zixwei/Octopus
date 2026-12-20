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
凭证判据按主人 2026-12-18 定案 A 收窄为两层: 强形层 (已知
vendor 密钥形 / JWT / 私钥头 / webhook / url userinfo / Bearer
绑定 / 卡号 SSN IBAN 形 / 高熵串, 含编码变体解码后同判) 与
明确绑定层 (核心凭据主体 api key / access token / password 类
绑定具体值: JSON key / 赋值 / query / flag)。描述性英文歧义名
(厂商/生物识别/身份/场所/支付词 + code/key/number 类) 放行并记
为已知限制, 不再枚举词表追兄弟变体。强形与明确绑定都不进库,
也就不会经 GET /plugins 回显给租户内 agent key。读路径对存量
行复验, 坏行降级单行不回显、不 500。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import unicodedata
from functools import lru_cache
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse, urlunparse

from app import storage as db
from app.subject_snapshot import ADJ_QUALITY as _ADJ_QUALITY
from app.subject_snapshot import DERIVED_LEGAL as _DERIVED_LEGAL
from app.subject_snapshot import KNOWN_WORDS as _KNOWN_WORDS
from app.subject_snapshot import LY_ADVERBS as _LY_ADVERBS
from app.subject_snapshot import MORPHY_EXC as _MORPHY_EXC
from app.subject_snapshot import SUBJECT_BITS as _SUBJECT_BITS


def _snap_bits(word: str) -> int:
    return _SUBJECT_BITS.get(word, 0)


def _energy_modifier(word: str) -> bool:
    return bool(_snap_bits(word) & (67108864
                                    | 1073741824
                                    | 536870912
                                    | 2147483648))


def _power_element(word: str) -> bool:
    return bool(_snap_bits(word) & 1073741824)


# Snapshot primary-sense class bits (gen_subject_snapshot):
# primary lexname in bits 42+, primary ancestor classes below.
_PRIM_AUTH = 268435456
_ANY_ELEC = 536870912
_PRIM_MOTION = 8589934592
_PRIM_AID = 17179869184
_PRIM_GATHER = 34359738368
_PRIM_REL = 68719476736
_PRIM_CONCRETE = 274877906944
_PRIM_ORG = 549755813888
_ANY_AUTH2 = 2199023255552
_PRIM_AUTH_STRONG = 137438953472


def _prim_lex(word: str) -> int:
    return (_snap_bits(word) >> 42) & 31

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
# only, no descriptive-English enumeration.
#
# Layer 1 (strong form, in _scan_text below): a value whose shape
# is unmistakably a credential -- known vendor key prefixes, JWT,
# private-key header, webhook URL, URL userinfo, Bearer/Basic or
# header binding, payment/identity number shapes (Luhn card, SSN,
# IBAN mod-97), and high-entropy strings -- refuses in any field,
# whatever name it sits under. Encoded spellings decode and
# re-scan for the same strong shapes.
#
# Layer 2 (explicit binding, here): a core credential subject
# (api key / access token / password / client secret / session id
# kin, a closed grammar) bound to a concrete value -- JSON key,
# assignment, query pair, or flag -- refuses. A subject followed
# by a metadata tail (token_count, secret_name, api_key_file)
# describes a credential and passes; a subject followed by a
# value carrier (token_value, password_hash) carries one and
# refuses.
#
# Phrase tails split by strength (B2/B4-R22, B2-R23). The
# strong tails (signature / cert / cookie / psk / otp / totp)
# bound to a value are credential subjects by default,
# programming-construct signatures (method_signature) aside.
# Weak tails (key / code) judge by shape/binding only
# (B2/B4-R26): subject side and descriptive side are
# judged symmetrically and generatively. (1) The
# credential subject guard runs on every qualifier
# segment, position-independent -- device/service,
# network/identity, access-compound and core subjects,
# and credential-operation derivations (-ing / -ed,
# reversive prefixes included: minting_key, forged_code,
# unmasking_key) refuse wherever they sit
# (thermostat_primary_key, primary_thermostat_key,
# catalog_minting_key alike), before any descriptive
# shape can exempt them. Pronounceability is not
# descriptiveness: a coined brand head (spotify, tapo,
# aqara kin) carries subject shape, not a label.
# (2) A name passes only on positive descriptive
# evidence, single- and multi-segment alike: a
# classification qualifier, a descriptive concept field
# (place / object / nature / animal / occupation /
# activity / media / food), abstract or role derivation
# (-tion / -eer / -ster / -ling kin), a descriptive
# compound (storehouse, platform, boathouse kin), or an
# activity gerund shape (meditating, breadmaking,
# mushrooming kin -- compound activity is prefix +
# gerund tail, generated, no tail list). Every segment
# of a multi-segment name must carry that evidence
# (kitchen_recipe_key, station_platform_key pass;
# [subject][attribute][tail] is a binding, not a
# label). Fused spelling keeps the same positive-shape
# pass. A bare key / code / cert binding is a subject
# with no qualifier to make it descriptive; the bound
# value being a strong form refuses under any name.
# ------------------------------------------------------------------
_CORE_SUBJECTS = {
    "apikey", "xapikey", "apisecret", "secretkey", "accesskey",
    "authkey", "masterkey", "sshkey", "signingkey",
    "encryptionkey", "privatekey", "clientsecret",
    "webhooksecret", "accesstoken", "refreshtoken", "idtoken",
    "sessiontoken", "bearertoken", "csrftoken", "xsrftoken",
    "sessionid", "sessionkey", "sessid", "jsessionid",
    "phpsessid", "aspsessionid", "token", "secret", "password",
    "passwd", "pwd", "passphrase", "passcode", "credential",
    "credentials", "authorization", "cookie", "setcookie",
    "sessioncookie", "bearer", "privatecert", "mnemonic",
    "cvv", "cvc", "ssn", "iban", "otp", "totp", "mfa", "pin",
    "authcode", "verificationcode", "confirmationcode",
    "sid", "sess", "jwt", "pass", "signature", "passkey",
    "recoverycode", "backupcode", "securitycode", "resetcode",
    "psk", "key", "code", "cert",
}
# A core noun as the final token is the subject whatever
# qualifier precedes it (google_token, my_password, demo_secret).
_CORE_TAIL_NOUNS = {
    "token", "secret", "password", "passwd", "passphrase",
    "passcode", "credential", "credentials", "cookie",
    "apikey", "mnemonic", "session", "auth",
}
# Phrase-tail nouns (key / code / signature / cert / cookie /
# psk) bound to a value are credential subjects by default
# (B2-R21): ethernet_key, vpn_code, wifi_psk, wifi_ssid_key
# refuse whatever the qualifier, in two or more segments, so
# the qualifier side never needs enumerating. The single pass
# is _DESCRIPTIVE_QUALIFIERS: a closed set of data-structure
# and classification concepts whose key/code names a schema
# slot or a code system, not a credential. Every entry carries
# its basis; additions are audited one by one, never a field.
_SUBJECT_QUALIFIERS = {
    "api", "access", "refresh", "id", "session", "bearer",
    "csrf", "xsrf", "auth", "client", "private", "secret",
    "signing", "encryption", "master", "ssh", "webhook",
    "verification", "confirmation", "recovery", "backup",
    "security", "otp", "totp", "mfa", "login", "oauth",
    "sess", "ses", "sid", "client", "verify", "reset",
    "authentication",
    "network", "pass", "gpg", "pgp", "tls", "ssl", "jsession",
    # network-access family, same caliber as network_key:
    # wifi_key / wlan_key / hotspot_key / wireless_key are
    # credential subjects, not descriptive names (B2-R20)
    "wifi", "wlan", "hotspot", "wireless", "ethernet",
    # network / device subject grammar (B2-R21/R25):
    # broadband_key / modem_code / router_key / gateway_
    # code / firewall_key / device_key kin are bound
    # subjects, not descriptive labels
    "broadband", "modem", "router", "lan", "wan", "vpn",
    "internet", "fiber", "gateway", "switch", "proxy",
    "server", "device", "printer", "camera", "firewall",
    "admin", "account", "database", "cloud",
    # network / identity subject grammar (B2-R26):
    # subnet / mesh / host / node / cluster / tenant /
    # domain / realm / principal / identity and the
    # protocol subjects are bound subjects, not labels
    "subnet", "mesh", "host", "node", "cluster", "tenant",
    "domain", "realm", "principal", "identity",
    "bluetooth", "cellular", "lorawan", "modbus", "bacnet",
    "insteon", "zigbee", "zwave", "matter", "thread",
    "wimax", "sigfox",
    # core credential-document / vault subjects (B2-R26)
    "certificate", "root", "vault", "safe", "wake",
    "kernel", "consent", "group", "role", "edge",
    "ticket",
}
_SUBJECT_PHRASE_TAILS = {"key", "code", "signature", "otp", "totp",
                         "cookie", "token", "secret", "cert", "psk"}
_DESCRIPTIVE_QUALIFIERS = {
    # data-structure / schema slots: the key names a position
    # in a structure, its value is a column or entry name
    "primary", "foreign", "sort", "cache", "partition",
    "composite", "unique", "index", "lookup", "row",
    "column", "public", "hash", "map", "dict", "object",
    "item", "record", "entry", "vertex",
    "segment", "bucket", "shard", "search",
    # classification / encoding code systems: the code names a
    # category in a public scheme, not a secret
    "country", "language", "locale", "currency", "area",
    "postal", "post", "zip", "region", "state", "city", "status",
    "error", "http", "exit", "return", "type", "category",
    "class", "kind", "grade", "level", "priority", "severity",
    "unit", "color", "dress", "bar", "qr", "airport",
    "station", "failure", "outcome", "event",
    # programming constructs: a type/method signature describes
    # a callable shape, carries no credential
    "method", "function", "class", "interface", "type",
    "variable", "parameter", "argument", "property",
    "attribute", "handler", "callback", "op", "byte",
    "source", "machine",
    # classification / outcome / workflow concepts: the code
    # names a category or state in a public scheme (B4-R22)
    "response", "result", "reason", "action", "operation",
    "message", "command", "format", "protocol", "version",
    "mode", "phase", "stage", "channel", "zone",
    "feedback", "rating", "score", "rank", "tier",
    "department", "division", "branch", "office", "district",
    "location", "site", "venue", "building", "floor",
    "seat", "cell", "slot", "position", "offset",
    # commerce / promotion concepts: a code or key naming an
    # offer, order, or product slot, not a credential
    "license", "product", "promo", "coupon", "discount",
    "invite", "referral", "tracking", "gift", "voucher",
    "order", "invoice", "customer", "vendor",
    "service", "plan", "feature", "module", "plugin",
    "theme", "layout", "price", "cost", "tax", "shipping",
    "delivery", "store", "shop", "market",
    # physical / UI / data-slot concepts: the key names a
    # place, widget, or entry slot (B4-R22)
    "table", "file", "field", "house", "room", "door",
    "button", "menu", "tab", "window", "page", "screen",
    "dialog", "icon", "label", "title", "header", "footer",
    "sidebar", "toolbar", "panel", "card", "list", "grid",
    "form", "input", "output", "view", "widget",
    "component", "element",
    # user-interface keys: a shortcut binding, not a credential
    "hot", "shortcut",
    # manner / material qualifiers (manual / natural kin)
    "manual", "natural", "material",
}
# Service-account qualifiers bind only the key tail
# (service_key refuses, service_code passes). No device/
# service concept table (B2-R23): novel qualifiers refuse
# by default, descriptive ones pass by morphology.
_KEY_ONLY_SUBJECT_QUALIFIERS = {
    "service", "app", "application", "system",
    "organization", "org", "project", "workspace",
    "team", "partner", "merchant",
}

# Credential concept guard (B2-R24), judged before any
# descriptive morphology. Operation roots are verb stems of
# the credential lifecycle (provision / pair / activate /
# register / enroll / commission / onboard / decrypt /
# bind / link / sync / mount / join / connect / unlock /
# disarm / trigger kin); surface forms are generated by
# derivational suffix (-ing / -tion / -ment / -er kin), so
# provisioning, activation and enrollment refuse by the
# same rule, not by surface enumeration. Access roots name
# the physical-access subject itself (door / entry /
# motion / gate / lock / alarm); invite and form bind
# only the key tail (invite_key / form_key refuse,
# invite_code / form_code stay descriptive commerce /
# schema names). Device-tech shape (brand suffix -vision /
# -tron / -matic / -sense / -cam / -hub / -lock / -guard /
# -watch, prefix hydro- / cyber- / smart- / robo-) is a
# device subject, never abstract morphology: hikvision
# does not pass on -sion, hydrow does not pass on -row.
_CREDENTIAL_OPERATION_ROOTS = (
    "provision", "pair", "activat", "registrat", "register",
    "enroll", "commission", "onboard", "decrypt", "encrypt",
    "bind", "coupl", "link", "sync", "mount", "join",
    "connect", "unlock", "disarm", "trigger", "authenticat",
    "authoriz", "verificat", "issu", "revok",
    "reset", "recover", "deprovision", "rekey", "signing",
)
_OPERATION_SUFFIXES = (
    "", "ing", "tion", "ation", "sion", "ion", "ment", "er", "or",
    "ed", "es", "s", "ity", "ance", "ence", "al", "ive",
    "e", "ingkey",
)
_ACCESS_ROOTS = {
    "door", "entry", "motion", "gate", "lock", "alarm",
    "keypad", "deadbolt", "turnstile",
}
_KEY_ONLY_ACCESS_ROOTS = {"invite", "form"}
_DEVICE_TECH_SUFFIXES = (
    "vision", "tron", "matic", "sense", "cam", "hub",
    "lock", "guard", "watch", "bot", "tech", "link",
    "sync", "connect", "station",
)
_DEVICE_TECH_PREFIXES = (
    "hydro", "cyber", "smart", "robo", "electro", "digi",
)
# Security compound prefixes: lockhouse / gatehouse /
# keyhouse / safehouse / watchhouse / guardhouse /
# storehouse name an access subject; place compounds
# (warehouse / lighthouse / greenhouse kin) stay
# descriptive through the place concept class below.
_SECURITY_COMPOUND_PREFIXES = (
    "lock", "gate", "key", "safe", "watch", "guard",
    "code", "secret", "token", "pass", "alarm",
    "door", "entry", "access", "security",
)
_CREDENTIAL_OPERATION_ROOT_SET = frozenset(
    _CREDENTIAL_OPERATION_ROOTS)
_OPERATION_SUFFIX_SET = frozenset(_OPERATION_SUFFIXES)
_SECURITY_COMPOUND_PREFIX_SET = frozenset(
    _SECURITY_COMPOUND_PREFIXES)
_ACCESS_COMPOUND_ROOTS = frozenset((
    "watch", "safe", "key", "door", "entry", "gate",
    "lock", "guard", "alarm", "access", "security",
    "code", "secret", "token", "pass"))
_ACCESS_COMPOUND_TAILS = frozenset((
    "tower", "vault", "way", "house", "gate", "door",
    "lock", "safe", "watch", "guard", "name", "pad",
    "bell", "room", "ring"))
_SECURITY_COMPOUND_TAILS = frozenset((
    "house", "room", "gate", "door", "lock", "safe",
    "watch", "guard", "name", "pad", "bell"))
# Positive descriptive concept classes (B4-R24): place /
# venue, object / material, activity / sport / game, and
# media / event heads whose key/code names a slot, a
# category, or a work, not a credential. Classes are
# closed concept fields with field siblings, judged only
# after the credential guard above; a head in no class
# and with no descriptive morphology still refuses by
# default (zebra_key / ramen_key kin).
_PLACE_CONCEPTS = {
    # landscape / dwelling place field: concrete
    # numbered -house / -hall evidence (meadowhall /
    # farmhouse kin)
    "family", "harbor", "harbour", "meadow", "orchard",
    "garden", "village", "town", "island", "mountain",
    "valley", "forest", "desert", "beach", "coast",
    "river", "lake", "ocean", "park", "cottage",
    "cabin", "barn", "farm", "ranch", "vineyard",
    "canyon", "lagoon", "summit", "glacier",
    "waterfall", "peninsula",
}
_VENUE_PLACE_CONCEPTS = {
    # venue / commercial / function place field: a
    # descriptive label alone, no concrete dwelling
    # evidence under -house / -hall (festivalhall /
    # museumhall kin refuse numbered)
    "shelf", "drawer", "kitchen", "school", "hospital",
    "bridge", "tunnel", "castle", "museum", "theater",
    "theatre", "stadium", "warehouse", "lighthouse",
    "greenhouse", "pantry", "attic", "basement",
    "balcony", "terrace", "porch", "patio", "plaza",
    "avenue", "street", "playground", "gymnasium",
    "auditorium", "cathedral", "basilica", "chapel",
    "temple", "palace", "bakery", "cafe", "restaurant",
    "hotel", "motel", "marina", "windmill", "fountain",
    "monument", "statue", "gallery", "cinema",
    "bookstore", "pharmacy", "clinic", "laboratory",
    "observatory", "planetarium", "aquarium", "zoo",
    "circus", "carnival", "festival", "harborview",
    "courtyard", "boardwalk", "pier", "dock", "wharf",
    "depot", "terminal", "pavilion", "gazebo",
    "veranda", "loft", "duplex", "condominium",
    "staircase", "corridor", "hallway", "bedroom",
    "bathroom", "livingroom", "diningroom", "classroom",
    "office", "studio", "workshop",
}

_OBJECT_CONCEPTS = {
    # object / material / instrument
    "boot", "vest", "shirt", "pant", "shoe", "coat",
    "sock", "glove", "hat", "skirt", "stone", "bone",
    "clay", "wax", "fresco", "mural", "scene",
    "portrait", "landscape", "wire",
    "saddle", "candle", "velvet", "book", "chair", "desk",
    "lamp", "mirror", "curtain", "carpet", "pillow",
    "blanket", "towel", "basket", "bottle", "ladder",
    "hammer", "wrench", "shovel", "rake", "broom",
    "kettle", "teapot", "spoon", "fork", "knife", "plate",
    "bowl", "glass", "roof", "wall", "ceiling", "chimney",
    "fireplace", "mailbox", "suitcase", "backpack",
    "bicycle", "wagon", "carriage", "boat",
    "ship", "train", "airplane", "rocket", "telescope",
    "microscope", "piano", "violin", "guitar", "trumpet",
    "drum", "flute", "harp", "banjo", "cello", "saxophone",
    "clarinet", "trombone", "marble", "granite", "timber",
    "bamboo", "cotton", "linen", "silk", "wool", "leather",
    "copper", "bronze", "brass", "ivory", "pearl", "amber",
    "crystal", "diamond", "emerald", "ruby", "sapphire",
    "topaz", "opal", "jade", "quartz", "onyx",
    # lexicalized material nouns in -ic (plastic / ceramic
    # kin): material evidence, not energy-adjective derivation
    "plastic", "ceramic", "fabric", "acrylic", "elastic",
    "metallic", "denim", "nylon", "rayon", "latex", "vinyl",
    "metal", "mortar", "pedal", "medal", "portal", "paper",
    # sheet / board material field (veneer / plywood kin):
    # material noun, not -eer agent derivation
    "veneer", "plywood", "laminate", "linoleum", "melamine",
    "formica", "particleboard", "fiberboard", "drywall",
    "cellophane", "membrane", "hardboard", "chipboard",
    # woven / fibre material field (wicker / rattan kin):
    # material noun, not -er agent derivation
    "wicker", "rattan", "seagrass", "raffia", "sisal",
    "jute", "hemp", "flax", "cane",
}

_ACTIVITY_CONCEPTS = {
    # activity / sport / game (bare stems; -ing forms are
    # generated in _descriptive_head)
    "yoga", "tennis", "soccer", "golf", "chess", "poker",
    "bingo", "lotto", "raffle", "football", "baseball",
    "basketball", "volleyball", "rugby", "cricket",
    "badminton", "squash", "bowling", "archery", "fencing",
    "wrestling", "judo", "karate", "surfing", "sailing",
    "kayaking", "canoeing", "climbing", "camping",
    "fishing", "hunting", "gardening", "cooking",
    "painting", "drawing", "dancing", "singing", "reading",
    "writing", "swimming", "running", "cycling", "jogging",
    "skating", "sledding", "rafting", "snorkeling",
    "gaming", "hiking", "baking", "flying", "rowing",
    "skiing", "diving", "boxing", "booking", "training",
    "marathon", "triathlon", "tournament", "championship",
    "olympics", "regatta", "derby", "rodeo",
    # court-sport field complete by racquet / ball /
    # court-game class (padel / futsal kin, B4-R42)
    "padel", "futsal", "pickleball", "racquetball",
    "handball", "netball", "softball", "lacrosse",
    "hockey", "sepaktakraw", "bandy", "shuttlecock",
}

_EVENT_CONCEPTS = {
    # media / event / work
    "interview",
    "contest", "league", "season", "episode", "chapter",
    "volume", "novel", "poem", "story", "essay", "article",
    "journal", "magazine", "newspaper", "comic", "movie",
    "film", "song", "album", "concert", "opera", "ballet",
    "drama", "comedy", "tragedy", "mystery", "romance",
    "thriller", "fantasy", "biography", "memoir",
    "textbook", "handbook", "notebook", "cookbook",
    "yearbook", "dictionary", "encyclopedia", "atlas",
    "almanac", "calendar", "schedule", "agenda",
    "itinerary", "brochure", "pamphlet", "poster",
    "banner", "lecture", "seminar",
    "conference", "symposium", "exhibition", "auction",
    "ceremony", "parade", "pageant", "recital", "matinee",
    "party", "trail", "recipe", "parcel", "platform",
}

_ANIMAL_CONCEPTS = {
    # animal field (giraffe / penguin / falcon kin)
    "giraffe", "penguin", "octopus", "dolphin", "turtle",
    "rabbit", "falcon", "otter", "badger", "heron", "lynx",
    "moose", "raven", "viper", "zebra", "lion", "tiger",
    "leopard", "jaguar", "cheetah", "panther", "elephant",
    "horse", "gorilla", "koala", "kangaroo", "wombat",
    "armadillo", "sloth", "porcupine", "hedgehog", "beaver",
    "weasel", "ferret", "skunk", "raccoon", "squirrel",
    "chipmunk", "mouse", "hamster", "hare", "deer", "elk",
    "buffalo", "bison", "sheep", "lamb", "goat", "camel",
    "llama", "alpaca", "whale", "shark", "salmon", "trout",
    "seahorse", "jellyfish", "starfish", "squid", "snail",
    "spider", "scorpion", "butterfly", "moth", "beetle",
    "ladybug", "dragonfly", "grasshopper", "mosquito",
    "owl", "eagle", "hawk", "osprey", "vulture", "condor",
    "crow", "magpie", "starling", "blackbird", "thrush",
    "robin", "nightingale", "lark", "sparrow", "finch",
    "canary", "parrot", "macaw", "cockatoo", "toucan",
    "kingfisher", "woodpecker", "cuckoo", "swallow",
    "lobster", "oyster", "pheasant", "lemur", "bobcat",
    "coyote", "wolf", "bear", "frog", "toad", "snake",
    "ostrich", "genet", "civet", "serval", "ocelot",
    "margay", "jaguarundi", "kodkod", "oncilla",
    "lemming", "vole", "shrew", "mole", "pika", "marmot",
    "groundhog",
}

_OCCUPATION_CONCEPTS = {
    # occupation / role field (butcher / knight kin);
    # appliance -er heads are subjects, not occupations
    "butcher", "florist", "barber", "tailor", "cobbler",
    "blacksmith", "carpenter", "plumber", "electrician",
    "mechanic", "farmer", "shepherd", "fisherman",
    "hunter", "miner", "sailor", "pilot",
    "dentist", "teacher", "writer", "knight", "baker",
    "driver", "painter", "singer", "dancer", "actor",
    "artist", "lawyer", "doctor", "nurse", "engineer",
    "designer", "developer", "manager", "officer",
    "soldier", "author", "editor", "inventor", "creator",
    "director", "inspector", "professor", "governor",
    "senator", "ambassador", "counselor", "advisor",
    "supervisor", "king", "queen", "prince", "princess",
    "duke", "duchess", "lord", "lady", "monk", "nun",
    "priest", "bishop", "saint", "angel", "pirate",
    "cowboy", "chief", "warrior", "general", "colonel",
    "sergeant", "detective", "constable", "sheriff",
    "deputy", "marshal", "ranger", "trooper", "watchman",
    "fireman", "policeman", "postman", "mailman",
}

_NATURE_OBJECT_CONCEPTS = {
    # nature / tree / object field (lantern / acorn kin)
    "lantern", "compass", "anchor", "feather", "pebble",
    "acorn", "willow", "maple", "cedar", "birch",
    "umbrella", "puzzle", "ribbon", "helmet", "jacket",
    "shadow", "rainbow", "arrow", "cushion", "curtain",
    "sofa", "couch", "bench", "stool", "wardrobe",
    "cabinet", "counter", "shelf", "drawer",
}

_FOOD_FIELD_CONCEPTS = {
    # food / loanword field (ramen / matcha kin)
    "ramen", "taco", "sushi", "pasta", "curry", "bagel",
    "waffle", "muffin", "matcha", "kombucha", "biryani",
    "pho", "bibimbap", "ceviche", "arepa", "poutine",
    "pierogi", "macaron", "eclair", "souffle", "pavlova",
    "churro", "beignet", "gelato", "granita", "affogato",
    "pudding", "dumpling", "herring", "croissant",
    "ristretto", "cortado", "macchiato", "lungo",
    "doppio", "breve", "pizza", "burger", "sandwich",
    "salad", "soup", "steak", "tofu", "quinoa", "couscous",
    "barley", "oats", "wheat", "rice", "corn", "potato",
    "tomato", "onion", "garlic", "ginger", "pepper",
    "sugar", "honey", "milk", "cheese", "butter", "cream",
    "yogurt", "chocolate", "vanilla", "cinnamon",
    "nutmeg", "basil", "oregano", "thyme", "rosemary",
    "parsley", "cilantro", "sage", "dill", "fennel",
    "cumin", "paprika", "turmeric", "saffron",
    "cardamom", "clove", "mustard", "ketchup",
    "mayonnaise", "vinegar", "olive", "avocado", "mango",
    "papaya", "pineapple", "coconut", "banana", "orange",
    "grape", "lemon", "lime", "peach", "pear", "plum",
    "melon", "berry", "cherry", "strawberry", "blueberry",
    "raspberry", "blackberry", "cranberry", "fig", "date",
    "raisin", "prune", "apricot", "nectarine", "kiwi",
    "persimmon", "pomegranate", "grapefruit",
    "tangerine", "clementine", "mandarin", "kumquat",
    "lychee", "durian", "jackfruit", "plantain", "yam",
    "cassava", "taro", "truffle", "morel", "shiitake",
    "borscht", "schnitzel", "sauerkraut", "goulash",
    "enoki", "maitake",
}

_BODY_CONCEPTS = {
    # body / biometric field (heartbeat / corneal kin)
    "heartbeat", "keystroke", "corneal", "pupillary",
    "dermal", "cutaneous", "epidermal", "cornea",
    "pupil", "pulse", "breath", "elbow", "shoulder",
    "knee", "ankle", "wrist", "finger", "thumb", "chin",
    "cheek", "forehead", "eyebrow", "eyelash", "nostril",
    "tongue", "throat", "chest", "waist", "hip", "thigh",
    "calf", "heel", "toe",
    "preprint", "offprint", "taiga", "rainforest",
    "fen", "heath", "pampas", "outback", "planet",
    "rug", "dresser", "sink", "soap", "shampoo",
    "toothbrush", "comb", "razor", "scissors",
    "bandage", "thermometer", "clock", "timer",
    "renewal",
    "magnet", "music", "picnic", "traffic", "magic",
    "logic", "basic",
}

_NATURE_CONCEPTS = {
    # nature / flower / weather field (B4-R27): ordinary
    # vocabulary whose key/code is a label, not a subject
    "wood", "stone",
    "cobblestone", "sunshine", "moonbeam", "starbeam",
    "snowflake", "thunderstorm", "wildflower", "sunflower",
    "daffodil", "tulip", "lavender", "jasmine", "marigold",
    "petunia", "orchid", "violet", "daisy", "poppy", "lilac",
    "magnolia", "camellia", "azalea", "rhododendron",
    "hydrangea", "peony", "chrysanthemum", "geranium",
    "begonia", "fuchsia", "hibiscus", "gardenia", "wisteria",
    "clematis", "delphinium", "foxglove", "hollyhock",
    "snapdragon", "zinnia", "cosmos", "aster", "seashell",
    "sunset", "sunrise", "campfire", "bonfire", "firefly",
    "honeybee", "pinecone", "rose", "lily", "carnation",
    "bouquet", "bloom", "petal", "blossom", "pollen",
    "nectar", "meadowlark", "bluebell", "buttercup",
    "dandelion", "sunbeam", "snowstorm", "rainstorm",
    "hailstorm", "blizzard", "cyclone", "hurricane",
    "tornado", "monsoon", "drought", "rainbow", "aurora",
    "eclipse", "solstice", "equinox", "twilight", "dawn",
    "dusk", "midnight", "noon", "morning", "evening",
    "winter", "summer", "spring", "autumn", "harvest",
    "estuary", "tributary", "escarpment", "headland",
    "promontory", "bluff",
    # glacial / fluvial geoform field (esker / drumlin /
    # moraine kin): ordinary geography nouns, not -er
    # agent derivation
    "esker", "drumlin", "moraine", "kame", "cirque",
    # rock / mineral field (obsidian / schist / scree
    # kin, B4-R42): ordinary geology nouns, not
    # -ian / -ist / -ee agent derivation
    "obsidian", "schist", "scree", "basalt", "granite",
    "marble", "slate", "shale", "gneiss", "pumice",
    "quartz", "feldspar", "mica", "talc", "gypsum",
    "sandstone", "limestone", "dolomite", "flint",
    "chert", "gneiss", "gabbro", "rhyolite", "andesite",
    "peridotite", "serpentinite", "hornfels", "phyllite",
    "talus", "alluvium", "colluvium", "till", "loess",
    "arete", "tarn", "fjord", "oxbow", "arroyo",
    "weather", "climate", "breeze", "frost", "dew", "mist",
    "fog", "hail", "sleet", "ember", "flame", "spark",
}

_HOUSEHOLD_CONCEPTS = {
    # household object field (B4-R27)
    "saucepan", "skillet", "spatula", "ladle", "whisk",
    "tongs", "colander", "strainer", "grater", "peeler",
    "corkscrew", "briefcase", "handbag", "satchel",
    "duffel", "totebag", "crate", "jar", "vase", "pitcher",
    "mug", "cup", "saucer", "platter", "tray",
    "cuttingboard", "choppingboard", "rollingpin",
    "measuringcup", "mixingbowl", "barrel", "stove", "lid",
    "handle", "mantel", "dinner", "coffee", "water",
    "leather", "weave", "wood", "oak", "pine", "cedarwood",
    "path", "report", "field", "show", "patch", "chain",
    "bush", "tree", "pot", "vine", "flower", "travel",
    "serving", "night", "shore", "gym", "jump", "bay",
    "slope", "rink", "race", "pool", "depth", "hive",
    "tools", "tool", "gardenia", "candlelight", "bee",
    # pluralia tantum paired-object plurals (closed class)
    "pliers", "tweezers", "shears", "clippers", "pincers",
    "calipers", "binoculars", "spectacles", "goggles",
    "sunglasses", "glasses",
    "cookie", "star", "baby", "dog", "hand", "copy",
    "cameraman", "shipment", "notification",
    "configuration", "documentation", "presentation",
    "appointment", "inventory", "brewery", "history", "confectionery", "refectory", "day", "sibling",
    "duckling", "sapling", "gosling", "darling",
    "sun", "sea",
}

_FANTASY_CONCEPTS = {
    # fantasy creature / food field: descriptive label
    # alone, no concrete place evidence
    "paperboy", "schoolboy", "cowgirl", "wizard",
    "witch", "dragon", "unicorn", "phoenix", "griffin",
    "mermaid", "fairy", "elf", "dwarf", "giant",
    "troll", "goblin", "vampire", "werewolf", "zombie",
    "ghost", "skeleton", "pumpkin", "gingerbread",
    "cupcake", "pancake", "brownie", "cookie", "candy",
    "lollipop", "popcorn", "wing", "horn", "tail",
    "fin", "scale", "paw", "hoof", "mane", "shell",
    "berry", "nut", "seed", "root", "leaf", "branch",
    "twig", "bark", "moss", "fern", "reed", "sedge",
    "willowherb", "foxglove", "nightshade", "hemlock",
    "aconite", "belladonna", "mandrake", "wormwood",
}
_FANTASY_PLACE_CONCEPTS = {
    # place / nature field (B4-R27)
    "watermill", "sawmill", "belltower", "clocktower",
    "fortress", "citadel", "bastion", "seaport",
    "junction", "overpass", "underpass", "footbridge",
    "drawbridge", "viaduct", "aqueduct", "reservoir",
    "volcano", "cavern", "grotto", "oasis", "savanna",
    "tundra", "steppe", "prairie", "wetland", "marsh",
    "bog", "moor", "heathland", "glen", "vale", "cove",
    "gulf", "strait", "isle", "cape", "reef", "shoal",
    "tide", "wave", "surf", "foam", "cliff", "dune",
    "cave", "burrow", "den",
}
_DESCRIPTIVE_CONCEPTS = (
    _PLACE_CONCEPTS | _VENUE_PLACE_CONCEPTS
    | _OBJECT_CONCEPTS
    | _ACTIVITY_CONCEPTS | _EVENT_CONCEPTS
    | _ANIMAL_CONCEPTS | _OCCUPATION_CONCEPTS
    | _NATURE_OBJECT_CONCEPTS | _FOOD_FIELD_CONCEPTS
    | _BODY_CONCEPTS | _NATURE_CONCEPTS
    | _HOUSEHOLD_CONCEPTS | _FANTASY_CONCEPTS
    | _FANTASY_PLACE_CONCEPTS)
# Concrete dwelling / nature / animal / place evidence
# for numbered -house / -hall derivation (B4-R35):
# semantic fields only; event / activity / occupation /
# object / food modifiers carry no such evidence.
_VENUE_CONCRETE_EVIDENCE = (
    _PLACE_CONCEPTS | _ANIMAL_CONCEPTS
    | _NATURE_CONCEPTS | _FANTASY_PLACE_CONCEPTS)
# Clothing concrete field: diminutive -ee evidence
# (bootee kin); a vehicle / verb stem -ee (trainee
# kin) is a person derivation, not clothing
_CLOTHING_CONCEPTS = {
    "boot", "vest", "shirt", "pant", "shoe", "coat",
    "sock", "glove", "hat", "skirt", "dress", "jacket",
    "helmet", "umbrella", "scarf", "tie", "belt",
    "sweater", "hoodie", "shorts", "jeans", "gown", "sole",
    "blazer",
    "suit", "top",
    "robe", "slipper", "sandal", "sneaker", "mitten",
    # pluralia tantum garment plurals (closed class)
    "trousers", "pajamas", "overalls", "leggings",
    "stockings", "tights", "panties", "briefs", "boxers",
    "trunks", "slacks", "chinos", "khakis", "cargos",
    "bermudas", "capris", "culottes", "palazzos", "joggers",
    "sweatpants", "jeggings", "skorts",
}
# Food concept field, split from the descriptive
# concept fields above (same entries, no additions):
# a food modifier carries no craft-maker evidence
# (soupmaker kin), an object / material modifier does
# (candlemaker kin).
_FOOD_CONCEPTS = {
    "ramen", "taco", "sushi", "pasta", "curry", "bagel",
    "waffle", "muffin", "matcha", "kombucha", "biryani",
    "pho", "bibimbap", "ceviche", "arepa", "poutine",
    "pierogi", "macaron", "eclair", "souffle", "pavlova",
    "churro", "beignet", "gelato", "granita", "affogato",
    "ristretto", "cortado", "macchiato", "lungo",
    "doppio", "breve", "pizza", "burger", "sandwich",
    "salad", "soup", "steak", "tofu", "quinoa", "couscous",
    "barley", "oats", "wheat", "rice", "corn", "potato",
    "tomato", "onion", "garlic", "ginger", "pepper",
    "sugar", "honey", "milk", "cheese", "butter", "cream",
    "yogurt", "chocolate", "vanilla", "cinnamon",
    "nutmeg", "basil", "oregano", "thyme", "rosemary",
    "parsley", "cilantro", "sage", "dill", "fennel",
    "cumin", "paprika", "turmeric", "saffron",
    "cardamom", "clove", "mustard", "ketchup",
    "mayonnaise", "vinegar", "olive", "avocado", "mango",
    "papaya", "pineapple", "coconut", "banana", "orange",
    "grape", "lemon", "lime", "peach", "pear", "plum",
    "melon", "berry", "cherry", "strawberry", "blueberry",
    "raspberry", "blackberry", "cranberry", "fig", "date",
    "raisin", "prune", "apricot", "nectarine", "kiwi",
    "persimmon", "pomegranate", "grapefruit",
    "tangerine", "clementine", "mandarin", "kumquat",
    "lychee", "durian", "jackfruit", "plantain", "yam",
    "cassava", "taro", "truffle", "morel", "shiitake",
    "enoki", "maitake",
    "coffee", "popcorn", "pancake", "cupcake",
    "pudding", "dumpling", "herring", "croissant",
    "ice", "tea", "egg", "ham", "jam", "pie",
    "brownie", "cookie", "lollipop", "gingerbread",
    "pumpkin",
}
# Activity verb stems whose -ing form is descriptive
# (gaming / hiking / baking kin, stem-final e dropped);
# credential operation stems above refuse first, so
# pairing / binding never reach this class.
_ACTIVITY_STEMS = {
    "gam", "hik", "bak", "fly", "row", "ski", "div", "box",
    "swim", "run", "cycl", "jog", "skat", "surf", "sail",
    "camp", "fish", "hunt", "garden", "cook", "paint",
    "draw", "danc", "sing", "read", "writ", "climb",
    "kayak", "canoe", "raft", "snorkel", "bowl", "book",
    "train", "walk", "talk", "play", "work", "learn",
    "teach", "study", "travel", "visit", "shop", "dine",
    "meditat", "celebrat", "contemplat", "deliberat",
    "mediat", "arbitrat", "investigat", "demonstrat",
    "illustrat", "decorat", "renovat", "cultivat",
    "marinat", "knitt", "quilt", "crochet", "sew", "wav",
    "din", "party", "gather", "wander", "roam", "stroll",
    "board", "blad", "gaz", "see", "watch", "serv",
    "boulder", "beachcomb", "skydiv", "windsurf",
    "mak", "blow", "tell", "dream", "keep", "sitt",
    "mushroom",
    "sit", "gat", "fly",
    "snowboard", "iceskat", "trailrun", "freediv",
}
# Descriptive compound prefixes: playlist / username /
# filename / checklist / notebook kin. A compound head
# behind a credential or brand prefix (codename,
# sungrow) is not descriptive.
_COMPOUND_PREFIXES = {
    "play", "user", "file", "data", "work", "check", "note",
    "hand", "text", "cook", "year", "guest", "book", "ware",
    "news", "home", "web", "word", "spread", "checklist",
}
# Abstract/process derivational suffixes (shipment,
# inventory, membership kin); credential heads with the
# same suffixes refuse earlier by the subject guard.
_DESCRIPTIVE_SUFFIXES = (
    "tion", "sion", "ment", "ness", "ity", "ance", "ence",
    "ure", "ism", "ship", "hood", "dom", "ery", "ory", "ary",
    "ics", "ology", "graphy", "metry", "ative", "itive",
    "sive", "tive", "ical", "ional",
)
# Classification compound heads (playlist, warehouse,
# username kin): final element names the slot.
_DESCRIPTIVE_COMPOUND_HEADS = (
    "list", "name", "title", "label", "tag", "type", "class",
    "kind", "group", "category", "status", "state", "mode",
    "level", "grade", "rank", "tier", "zone", "area",
    "region", "sector", "segment", "bucket", "slot", "field",
    "column", "table", "record", "entry", "item", "book",
    "object", "entity", "model", "schema", "format",
    "version", "edition", "plan", "package", "bundle", "platform",
    "series", "catalog", "index", "registry", "library",
    "archive", "center", "centre",
)
# Greek/Latin prefixes: fused tail behind one is a lexical
# compound (pseudocode, microcode, unicode).
_FUSED_PREFIXES = (
    "pseudo", "micro", "macro", "uni", "multi", "poly",
    "hyper", "hypo", "anti", "pre", "post", "sub", "super",
    "inter", "intra", "trans", "ultra", "mega", "mini",
    "auto", "tele", "photo", "bio", "eco", "geo",
)
# Short fused subject heads (vpnkey, lankey, iotpsk kin);
# longer fused heads refuse by length rule, no table.
_FUSED_SUBJECT_HEADS = {
    "vpn", "lan", "wan", "iot", "nas", "dvr", "usb", "api",
    "ssh", "tls", "ssl", "gpg", "pgp", "sim", "nfc", "mac",
    "dns", "dhcp", "ftp", "sip", "db", "ip", "wps",
}
# Lexicalized fused compounds whose tail is not a subject
# (monkey / barcode kin, B2-R22 legal fused baseline).
_LEXICALIZED_FUSED = {
    "monkey", "donkey", "hockey", "turkey", "whiskey",
    "turnkey", "barcode", "decode", "encode", "opcode",
    "bytecode", "hashcode", "zipcode", "keyboard",
}
# Subject + carrier carries the value (token_value,
# password_hash); subject + metadata describes it (token_count,
# secret_name, api_key_file) and passes.
_VALUE_CARRIERS = {
    "value", "val", "data", "hash", "digest", "material",
    "raw", "content", "blob", "text", "string", "bytes",
    "encoded", "hex", "base64", "ciphertext", "plaintext",
    "payload", "link", "body", "json", "txt", "b64", "nonce",
    "str", "code",
    "seed", "salt", "cipher", "assertion",
}
_METADATA_TAILS = {
    "count", "type", "types", "name", "names", "url", "uri",
    "endpoint", "header", "method", "required", "format",
    "length", "expiry", "expires", "ttl", "scope", "scopes",
    "provider", "service", "file", "path", "env", "ref", "var",
    "variable", "reference", "dir", "directory", "location",
    "source", "timeout", "duration", "limit", "rate", "mode",
    "policy", "rotation", "storage", "management", "handling",
    "minimum", "maximum", "min", "max", "size", "enabled",
    "seconds", "sec", "ms", "minutes", "hours", "days",
    "prefix", "suffix", "pattern", "regex", "template",
    "default", "lifetime", "secure", "httponly", "samesite",
    "domain", "age", "idle", "status", "state", "info",
    "detail", "details", "version", "versions", "active",
    "valid", "validity", "issuer", "audience", "total",
    "average", "avg", "qty", "quantity", "attempt", "attempts",
    "usage", "quota", "remaining", "used", "peak", "failure",
    "failures", "error", "errors", "masked", "redacted",
    "algorithm", "store", "redirect", "callback", "login",
    "logout", "realm", "kid", "less", "free", "optional",
    "hidden", "visible", "readonly", "fingerprint",
    "thumbprint", "jwks", "metadata", "discovery", "date",
    "time", "timestamp", "purpose", "owner", "tenant",
    "organization", "org", "project", "workspace", "namespace",
    "username", "group", "role", "category", "kind", "class",
    "label", "title", "description", "vendor", "product",
    "platform", "protocol", "scheme", "address", "port",
    "config", "settings", "options", "serial", "public",
    "external", "internal", "local", "remote", "primary",
    "secondary", "amount", "currency", "language", "locale",
    "country", "city", "server", "host", "hostname", "based",
    "support", "auth", "id", "field", "fields", "input",
    "output", "result", "results", "save",
}


_NAME_VOCAB = (_CORE_SUBJECTS | _CORE_TAIL_NOUNS
               | _SUBJECT_QUALIFIERS | _SUBJECT_PHRASE_TAILS
               | _DESCRIPTIVE_QUALIFIERS | _DESCRIPTIVE_CONCEPTS
               | _ACCESS_ROOTS
               | _KEY_ONLY_SUBJECT_QUALIFIERS
               | _FUSED_SUBJECT_HEADS
               | _VALUE_CARRIERS | _METADATA_TAILS)
_SUBJECT_VOCAB = (_CORE_SUBJECTS | _CORE_TAIL_NOUNS
                  | _SUBJECT_QUALIFIERS
                  | _SUBJECT_PHRASE_TAILS | _ACCESS_ROOTS
                  | _FUSED_SUBJECT_HEADS)
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b", "@": "a",
                       "$": "s"})


def _stem_token(seg: str) -> str:
    """One stemming step for a name segment: strip a trailing
    digit run and a plural -s in any order (api_keys2), but
    only when the result is a word of the closed subject
    grammar (api_key2 / api_keys / tokens judge as the
    subject; a descriptive segment, and a grammar word that
    merely ends in s like sess, is never stemmed)."""
    if seg in _NAME_VOCAB:
        return seg
    if seg[-1:].isdigit() and seg.rstrip(
            "0123456789").endswith("way"):
        return seg
    cand = seg
    for _ in range(3):
        cand = cand.rstrip("0123456789")
        if cand in _SUBJECT_VOCAB:
            return cand
        if cand.endswith("s"):
            cand = cand[:-1]
            if cand in _SUBJECT_VOCAB:
                return cand
        else:
            break
    return seg


def _name_tokens(key: str, camel: bool = True):
    """Tokenize a name the same way in every context, one fixed
    order: %-decode, fold (NFKD, mark strip, confusable
    skeleton), split separator characters and, on the
    camel path, camel humps; merge the fixed subject phrases
    (api+key, pass+word kin); stem digit-tail / plural subject
    tokens; drop a trailing pure-digit segment (token_2).
    The no-camel path judges mixed-case spellings (aPi_KeY)
    that camel splitting would shred. Descriptive tokens are
    never expanded or dictionary-judged."""
    decoded = key
    if "%" in decoded:
        for _ in range(3):
            nxt = unquote(decoded)
            if nxt == decoded:
                break
            decoded = nxt
    folded = _fold(decoded)
    if camel and any(c.isupper() for c in folded):
        folded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", folded)
    segments = [s.lower() for s in
                re.split(r"[-_. \t/+\\[\]]+", folded) if s]
    merged = []
    i = 0
    while i < len(segments):
        pair = tuple(segments[i:i + 2])
        if pair in (("api", "key"), ("pass", "word"),
                    ("pass", "code"), ("one", "time"),
                    ("set", "cookie"), ("session", "id"),
                    ("session", "cookie")):
            merged.append("".join(pair))
            i += 2
        else:
            merged.append(segments[i])
            i += 1
    tokens = [_stem_token(seg) for seg in merged]
    while len(tokens) > 1 and tokens[-1].isdigit():
        tokens.pop()
    return tokens


# Access-domain argument stems (B2-R25): a gerund whose stem
# names the access object itself (lock / seal / grant / claim
# kin) operates on the credential, whatever its length. This
# is the closed subject grammar, not a descriptive class.
_ACCESS_DOMAIN_STEMS = {
    "lock", "seal", "bond", "grant", "claim", "wrap", "arm",
    "sign", "pair", "sync", "link", "bind", "join", "mount",
    "access", "session", "token", "credential", "auth",
    "verify", "confirm", "approve", "consent", "permit",
    "suspend", "expire", "refresh", "extend", "attest",
    "endorse", "transfer", "migrate", "delegate", "negotiate",
    "handshake", "redeem", "renew", "ratify", "countersign",
    "issue", "revoke", "rotate", "reset", "recover", "enroll",
    "register", "activate", "deactivate", "reactivate",
    "authenticate", "authorize", "certify", "validate",
    "password", "secret", "provision", "commission",
    "onboard", "decrypt", "encrypt", "couple", "connect",
    "unlock", "disarm", "trigger", "tailgat", "tailgate",
    "piggyback", "eavesdrop", "trespass",
    # credential-operation stems (B2-R26): token
    # manufacture (mint / coin / forge / stamp / emboss /
    # engrave / imprint / etch / punch / crimp kin),
    # cryptographic transform (hash / salt / cipher /
    # mask / scramble / obfuscate / tokenize kin), and
    # physical securing (bolt / latch / bar / pin / key /
    # vault kin). Derivations are generated (-ing / -ed,
    # reversive un- / re- / de- prefixes), never listed.
    "mint", "coin", "stamp", "forge", "forg", "emboss",
    "engrave", "engrav", "imprint", "etch", "punch",
    "crimp", "hash", "salt", "cipher", "mask",
    "scramble", "scrambl", "obfuscate", "obfuscat",
    "anonymize", "anonymiz", "pseudonymize",
    "pseudonymiz", "tokenize", "tokeniz", "vault",
    "bolt", "latch", "bar", "pin", "key", "code", "cod",
    "decode", "decod", "encode", "encod", "certify",
    "verify", "identify", "identif", "authenticate",
    "authorize", "validate", "activate", "deactivate",
    "reactivate", "register", "enroll", "provision",
    "commission", "onboard", "decrypt", "encrypt",
    "couple", "connect", "unlock", "disarm", "trigger",
    "bind", "link", "sync", "mount", "join", "pair",
    "lock", "seal", "sign", "wrap", "arm", "grant",
    "claim", "redeem", "renew", "ratify", "countersign",
    "issue", "revoke", "rotate", "reset", "recover",
    "attest", "endorse", "transfer", "migrate",
    "delegate", "negotiate", "handshake", "approve",
    "consent", "permit", "suspend", "expire", "refresh",
    "extend", "confirm", "access", "session", "token",
    "credential", "auth",
}
# Subject-class grammar (B2/B4-R30): decision-layer
# derivation classes, not surface enumeration. An agent /
# instrument derivation (-er / -or / -ant / -ent / -ary /
# -ist / -ian / -ee / -keeper / -maker kin), a bare device
# head, and an operation gerund refuse by default; a pass
# needs positive craft / activity / descriptive evidence
# (painter / teacher / drawer kin, weaving / gardening /
# repairing kin). Numbered instances judge on the base
# class, plus organization / institution bases that pass
# unnumbered as classification labels refuse numbered
# (department2 / bank2 / school2 kin) while concrete
# artifact / place bases pass (table2 / silo2 kin).
# Prefixes are transparent for every prefix family
# (overrouting / antirouting refuse on routing,
# untying / retying pass on tying); whole-word activity
# evidence is judged first (repairing is not re- + pairing).
_PREFIXES = (
    "counter", "anti", "inter", "trans", "super", "under",
    "over", "dis", "pre", "post", "mis", "out", "non",
    "semi", "sub", "un", "re", "de",
)
# Activity verb roots: craft / domestic / sport / leisure /
# nature / art activity whose gerund and agent derivation
# are descriptive labels. Operation, security, network,
# abstract-system and device-process verbs carry no such
# evidence and refuse by the derivation default below.
_ACTIVITY_ROOTS = {
    "weave", "weav", "braid", "knot", "knott", "ravel",
    "seam", "wait",
    "wind", "fold", "stitch", "embroider", "spin", "spinn",
    "felt", "tat", "tatt", "tie", "ty", "dye", "crochet",
    "woodwork", "glassblow", "breadmake", "storytell",
    "daydream", "stargaze", "stargaz", "beekeep", "birdwatch",
    "mushroom", "scrapbook", "journal", "sketch", "doodle",
    "doodl", "whittle", "whittl", "carve", "carv", "sculpt",
    "glaze", "glaz", "swim", "swimm", "run", "runn", "cycle",
    "cycl", "jog", "jogg", "skate", "skat", "surf", "sail",
    "camp", "fish", "hunt", "cook", "blend", "mix",
    "paint", "draw", "dance",
    "danc", "sing", "read", "write", "writ", "climb", "garden",
    "shop", "shopp", "travel", "track", "watch", "board",
    "gaze", "gaz", "meditate", "meditat", "celebrate",
    "celebrat", "knit", "knitt", "quilt", "dine", "din",
    "sew", "game", "gam", "hike", "hik", "bake", "bak",
    "fly", "row", "ski", "dive", "div", "box", "repair",
    "walk", "talk", "play", "learn", "teach", "study",
    "visit", "work", "live", "liv", "love", "lov", "laugh",
    "smile", "smil", "dream", "sleep", "eat", "drink",
    "sit", "sitt", "stand", "jump", "hop", "hopp", "skip",
    "skipp", "slide", "slid", "swing", "roll", "bounce",
    "bounc", "throw", "catch", "kick", "hit", "hitt", "bat",
    "batt", "bowl", "golf", "kayak", "canoe", "raft",
    "snorkel", "snowboard", "iceskate", "iceskat", "trailrun",
    "freedive", "freediv", "boulder", "beachcomb", "skydive",
    "skydiv", "windsurf", "make", "mak", "blow", "tell",
    "keep", "party", "gather", "wander", "roam", "stroll",
    "serve", "serv", "see", "contemplate", "contemplat",
    "deliberate", "deliberat", "mediate", "mediat",
    "arbitrate", "arbitrat", "demonstrate", "demonstrat",
    "illustrate", "illustrat", "decorate", "decorat",
    "renovate", "renovat", "cultivate", "cultivat",
    "marinate", "marinat", "mend", "patch", "iron", "clean",
    "dust", "sweep", "mop", "mopp", "polish", "scrub",
    "scrubb", "rinse", "rins", "soak", "hang", "pack",
    "unpack", "lift", "carry", "push", "pull", "drag",
    "dragg", "drop", "dropp", "pick", "choose", "choos",
    "sort", "arrange", "arrang", "exercise", "exercis",
    "train", "practice", "practic", "rehearse", "rehears",
    "perform", "act", "hum", "humm", "whistle", "whistl",
    "clap", "clapp", "wave", "wav", "nod", "nodd", "bow",
    "kneel", "ride", "rid", "tour", "taste", "tast",
    "smell", "listen", "look", "hear", "feel", "touch",
    "think", "wake", "wak", "rest", "relax", "breathe",
    "breath", "cry", "shout", "whisper", "grill", "boil",
    "steam", "simmer", "saute", "stir", "stirr", "whisk",
    "knead", "pour", "serve", "fry", "roast", "bake",
    "potter", "weave", "knit", "brew", "mill", "mason",
    "garden", "library", "music", "comedy", "magic",
    "pharmacy", "therapy", "journal", "science", "history",
    "philosophy", "mathematics", "photograph", "architect",
    "surgery", "veterinary", "psychology", "economy",
    "politics", "athlete", "gymnast", "chem", "physics",
    "biology", "geology", "astronomy", "ecology", "zoology",
    "botany", "anatomy", "physiology", "neurology",
    "cardiology", "dermatology", "radiology", "pathology",
    "oncology", "pediatrics", "geriatrics", "psychiatry",
    "orthopedics", "ophthalmology", "urology", "nephrology",
    "endocrinology", "gastroenterology", "hematology",
    "immunology", "microbiology", "virology", "bacteriology",
    "parasitology", "mycology", "entomology", "herpetology",
    "ichthyology", "ornithology", "mammalogy", "primatology",
    "anthropology", "archaeology", "sociology", "linguistics",
    "philology", "etymology", "semantics", "syntax",
    "phonetics", "phonology", "morphology", "pragmatics",
    "rhetoric", "poetics", "aesthetics", "ethics", "logic",
    "metaphysics", "epistemology", "ontology", "theology",
    "mythology", "folklore", "genealogy", "chronology",
    "geography", "cartography", "topography", "hydrography",
    "oceanography", "meteorology", "climatology",
    "seismology", "volcanology", "glaciology", "limnology",
    "pedology", "edaphology", "agronomy", "horticulture",
    "silviculture", "aquaculture", "apiculture", "sericulture",
    "viticulture", "oleiculture", "pomiculture", "floriculture",
    "arboriculture", "wrestle", "wrestl", "fence", "fenc",
    "arch", "sculpt", "pot", "brew", "mill", "mason",
    "draw", "dress", "plant", "recline", "reclin", "boil",
    "sprinkle", "sprinkl", "contract", "craft", "butcher",
    "tailor", "barber", "cobble", "cobbl", "carpenter",
    "plumb", "electric", "mechanic", "shepherd", "fish",
    "captain", "pilot", "dentist", "lawyer", "doctor",
    "nurse", "nurs", "engineer", "design", "art", "act",
    "invent", "create", "creat", "direct", "inspect",
    "profess", "govern", "senate", "senat", "ambass",
    "counsel", "advise", "advis", "supervise", "supervis",
    "office", "soldier", "knight", "chief", "warrior",
    "general", "colonel", "sergeant", "constable",
    "constabl", "sheriff", "deputy", "marshal", "ranger",
    "trooper", "watch", "fire", "police", "polic", "post",
    "mail", "camera", "paper", "cow", "wizard", "witch",
    "janitor", "custodian", "surgeon", "surg", "athlete",
    "athlet", "gymnast", "scientist", "scient", "chemist",
    "chem", "physicist", "physic", "biologist", "biolog",
    "historian", "histor", "philosopher", "philosoph",
    "mathematician", "mathematic", "photographer",
    "photograph", "architect", "veterinarian", "veterinar",
    "psychologist", "psycholog", "economist", "econom",
    "politician", "politic", "librarian", "librari",
    "musician", "music", "comedian", "comed", "magician",
    "magic", "pharmacist", "pharmac", "therapist", "therap",
    "journalist", "journal", "gardener", "garden",
}
# Professional / subject stems: agent nouns pass on
# craft evidence, their gerunds are subject operations
# (designing / engineering / contracting kin), never
# leisure activity evidence.
_PROFESSIONAL_GERUND_STEMS = {
    "design", "engineer", "direct", "inspect", "profess",
    "govern", "counsel", "advise", "advis", "supervise",
    "supervis", "office", "soldier", "knight", "chief",
    "warrior", "general", "colonel", "sergeant",
    "constable", "constabl", "sheriff", "deputy",
    "marshal", "ranger", "trooper", "police", "polic",
    "janitor", "custodian", "surgeon", "surg",
    "scientist", "scient", "chemist", "chem",
    "physicist", "physic", "biologist", "biolog",
    "historian", "histor", "philosopher", "philosoph",
    "mathematician", "mathematic", "architect",
    "veterinarian", "veterinar", "psychologist",
    "psycholog", "economist", "econom", "politician",
    "politic", "librarian", "librari", "musician",
    "comedian", "comed", "magician", "pharmacist",
    "pharmac", "therapist", "therap", "journalist",
    "contract", "captain", "pilot", "dentist", "lawyer",
    # manufacturing / fastening operation gerund stems
    # (stapling / tunneling / shackling kin): subject
    # operations, never -ling diminutive nouns
    "stapl", "staple", "tunnel", "shackl", "shackle",
    "shuffl", "shuffle",
    "doctor", "nurse", "nurs", "mechanic", "shepherd",
    "butcher", "tailor", "barber", "cobble", "cobbl",
    "carpenter", "plumb", "electric", "invent",
    "create", "creat", "senate", "senat", "ambass",
    "wizard", "witch",
}
_GERUND_ACTIVITY_ROOTS = _ACTIVITY_ROOTS - \
    _PROFESSIONAL_GERUND_STEMS
# Bare device heads: the head itself names a powered /
# network device, exact or as a compound suffix. Manual
# household objects and descriptive concepts pass through
# their own evidence; -er / -or device derivations refuse
# through the agent/instrument default, never a stem list.
_BARE_DEVICE_HEADS = {
    "pump", "relay", "turbine", "engine", "solenoid",
    "laptop", "tablet", "phone", "smartphone", "headphone",
    "earphone", "microphone", "television", "stereo",
    "console", "keyboard", "joystick", "trackpad",
    "touchscreen", "webcam", "doorbell", "thermostat",
    "battery", "cable", "socket", "outlet", "fuse", "diode",
    "electrode", "cathode", "anode", "machine", "modem",
    "router", "gateway", "switch", "proxy", "server",
    "printer", "camera", "firewall", "device", "sensor",
    "monitor", "oven", "stove", "fridge", "microwave",
    "motor", "tractor", "furnace", "elevator",
    "escalator", "refrigerator", "airconditioner",
    "washingmachine", "sewingmachine", "vendingmachine",
    "slotmachine", "answeringmachine", "faxmachine",
    "photocopier", "typewriter", "calculator", "recorder",
    "player", "repeater", "extender", "terminal", "bot",
    "lathe",
    "staff", "guest", "member", "keeper", "agent",
}
# Organization / institution / classification bases: pass
# unnumbered as classification or place labels, refuse
# numbered as instances of an organization, institution,
# network-mediation or classification subject.
_ORG_NUMBERED_BASES = {
    "department", "division", "branch", "zone", "site",
    "factory", "office", "bank", "school", "hospital",
    "company", "corporation", "enterprise", "business",
    "agency", "bureau", "institution", "university",
    "college", "clinic", "pharmacy", "restaurant", "hotel",
    "motel", "store", "shop", "market", "warehouse",
    "depot", "station", "airport", "seaport", "terminal",
    "plant", "refinery", "brewery", "bakery", "laundry",
    "prison", "jail", "court", "library", "church",
    "temple", "cathedral", "chapel", "monastery", "convent",
    "embassy", "consulate", "capitol", "parliament",
    "congress", "senate", "council", "committee",
    "commission", "authority", "administration",
    "government", "ministry", "district", "province",
    "county", "municipality", "township", "borough",
    "parish", "ward", "precinct", "sector", "region",
    "territory", "colony", "reservation", "campus",
    "facility", "complex", "center", "centre",
    "headquarters", "base", "camp", "fort", "fortress",
    "citadel", "bastion", "outpost", "checkpoint", "border",
    "frontier", "customs", "immigration", "relay",
    "repeater", "extender", "terminal", "endpoint",
    "interface", "channel", "network", "subnet", "mesh",
    "kernel", "edge", "ticket", "consent", "certificate",
    "vault", "safe", "root", "identity", "principal",
    "primary", "secondary", "tertiary", "quaternary",
    "screen", "platform", "bridge", "directory", "service",
    "organization", "workspace", "project", "team", "app",
    "application", "system", "router", "gateway", "host",
    "node", "cluster", "tenant", "domain", "account",
    "admin", "client", "role", "group", "subscription",
    "membership", "certification", "customer", "vendor",
    "partner", "merchant", "user", "member", "developer",
    "employee", "worker", "manager", "agent", "bot",
    "assistant", "secretary", "guest", "visitor",
    "subscriber", "editor", "author", "publisher",
    "producer", "supplier", "staff", "license", "product",
    "promo", "coupon", "discount", "invite", "referral",
    "tracking", "gift", "voucher", "order", "invoice",
    "plan", "feature", "module", "plugin", "theme",
    "layout", "price", "cost", "tax", "shipping",
    "delivery", "panel", "disposal", "furnace",
    "directory", "thermostat", "spotify",
    "grammarly", "gatekeeper", "heater", "scanner",
    "computer", "laptop", "tablet", "speaker", "charger",
    "adapter", "converter", "inverter", "starter",
    "igniter", "pump", "turbine", "engine", "solenoid",
    "coffeemaker", "shredder", "crusher", "slicer",
    "chopper", "mincer", "squeezer", "broiler", "inhaler",
    "pacemaker", "copier", "camcorder", "microphone",
    "headphone",
}
# Natural / material light stems: candlelight / moonlight /
# torchlight / limelight kin pass; artificial device
# compounds (spotlight / floodlight / flashlight kin)
# refuse through the -light rule in the guard.
_NATURAL_LIGHT_PASS = {
    "candle", "fire", "moon", "sun", "star", "day", "twi",
    "torch", "lime", "sky", "dawn", "dusk", "aurora",
    "ember", "flame", "spark", "glow", "shine", "beam",
    "ray", "gleam", "glimmer", "shimmer", "flicker",
    "blaze", "bonfire", "campfire", "wildfire",
}


@lru_cache(maxsize=16384)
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


@lru_cache(maxsize=16384)
def _gerund_stems(head: str):
    """Stem variants of a gerund/participle head: strip
    -ing / -ed, restore a dropped final e, undouble a
    final consonant (minting/minted -> mint, forging/
    forged -> forg/forge, pinning/pinned -> pin)."""
    if head.endswith("ing"):
        stem = head[:-3]
    elif head.endswith("ed"):
        stem = head[:-2]
    else:
        return {head}
    stems = {stem, stem + "e"}
    if stem.endswith("i"):
        stems.add(stem[:-1] + "y")
    if len(stem) >= 2 and stem[-1] == stem[-2]:
        stems.add(stem[:-1])
        stems.add(stem[:-1] + "e")
    return stems



@lru_cache(maxsize=8192)
def _prefix_rests(head: str):
    """Rests after stripping one derivational prefix, every
    prefix family (counter / anti / inter / trans / super /
    under / over / dis / pre / post / mis / out / non /
    semi / sub / un / re / de). Prefix transparency: the
    prefixed form inherits the base verdict."""
    return tuple(head[len(prefix):] for prefix in _PREFIXES
                 if head.startswith(prefix)
                 and len(head) > len(prefix) + 2)


@lru_cache(maxsize=8192)
def _stem_variants(word: str):
    """Derivational stem variants: strip agent / gerund /
    participle suffixes, restore dropped e, undouble, -y."""
    stems = {word}
    for suffix in ("keeper", "maker", "holder", "ing", "ed",
                   "er", "or", "ant", "ent", "ary", "ist",
                   "ian", "eer", "ster", "ling", "ee"):
        if word.endswith(suffix) and len(word) > len(suffix) + 1:
            stem = word[:-len(suffix)]
            stems.add(stem)
            stems.add(stem + "e")
            if stem.endswith("i"):
                stems.add(stem[:-1] + "y")
            stems.add(stem + "y")
            if len(stem) >= 2 and stem[-1] == stem[-2]:
                stems.add(stem[:-1])
                stems.add(stem[:-1] + "e")
    return frozenset(stems)



def _security_gerund_modifier(prefix: str, tail: str) -> bool:
    """Security / operation compound gerund modifier
    (B2-R33): an access / security / subject / org /
    device modifier over an activity tail is an
    operation compound (lockpicking / safekeeping /
    offboarding kin), a body modifier over a perception
    / access tail is a social-engineering gerund
    (shouldersurfing kin), and a container modifier
    over a diving / picking tail is a physical-security
    gerund (dumpsterdiving kin). A descriptive modifier
    over the same tails is leisure activity
    (birdwatching / glamping kin)."""
    if any(mark in prefix for mark in (
            "eaves", "trespass", "piggy", "tailgat")):
        return True
    if any(prefix.startswith(mark) for mark in (
            "session", "token", "credential", "access",
            "security", "password", "account", "admin",
            "login", "court", "interview", "auth",
            "secret", "identity", "principal", "tenant",
            "domain", "realm", "certificate",
            "verification", "authentication",
            "authorization", "permission", "consent",
            "ticket")):
        return True
    if prefix == "wake" and tail in (
            "boarding", "riding", "kiting", "surfing"):
        # wake is a leisure medium modifier over an
        # activity tail (wakeboarding kin), not the
        # wake-word subject
        return False
    # security priority (B2-R35): a security / identity /
    # legal-process modifier over a leisure tail is a
    # security compound, never leisure activity
    # (sessionriding / courtriding / interviewboarding
    # kin); a nature / equipment / medium modifier over
    # the same tail is leisure (trailriding /
    # snowkiting kin)
    if prefix in _ACCESS_ROOTS \
            or prefix in _SECURITY_COMPOUND_PREFIXES \
            or prefix in _CORE_SUBJECTS \
            or prefix in _SUBJECT_QUALIFIERS \
            or prefix in _PREFIXES \
            or prefix in _ACCESS_DOMAIN_STEMS \
            or prefix in ("safe", "gate", "crypt", "fence",
                          "hash", "lock", "off", "interview") \
            or (prefix in _ORG_NUMBERED_BASES
                and prefix not in _DESCRIPTIVE_CONCEPTS
                and prefix not in ("team", "group", "club",
                                  "screen")):
        return True
    if prefix.startswith("un") and len(prefix) <= 5:
        return True
    if prefix[:2] in ("re", "de", "di") \
            and len(prefix) <= 5:
        return True
    if prefix.startswith("counter") \
            and len(prefix) <= 10:
        return True
    for deriv in _PREFIXES:
        if prefix.startswith(deriv) and len(prefix) > len(deriv) + 2:
            rest = prefix[len(deriv):]
            if rest in _ACCESS_ROOTS \
                    or rest in _SECURITY_COMPOUND_PREFIXES \
                    or rest in _SUBJECT_QUALIFIERS \
                    or rest in _CORE_SUBJECTS \
                    or rest.startswith(("eaves", "trespass",
                                        "piggy", "tailgat")) \
                    or rest in ("safe", "gate", "crypt",
                                "fence", "hash", "lock",
                                "off", "interview"):
                return True
    if prefix in ("shoulder", "body", "eye", "ear",
                  "head", "neck", "back") and tail in (
            "surfing", "diving", "watching", "gazing",
            "tracking", "hunting", "fishing",
            "listening", "looking", "seeing", "peeking",
            "spying"):
        return True
    if prefix in ("dumpster", "trash", "garbage",
                  "waste", "bin", "barrel", "crate",
                  "box", "container") and tail in (
            "diving", "picking", "collecting",
            "searching", "sifting"):
        return True
    if prefix.endswith("ster") and tail in (
            "diving", "picking", "collecting",
            "searching"):
        return True
    # fused qualifier over a security modifier
    # (teamshouldersurfing / teamdumpsterdiving kin):
    # the modifier tail class judges, the qualifier
    # side is never enumerated
    for mod in ("shoulder", "dumpster", "lock", "safe",
                "gate", "fence", "crypt", "hash", "off",
                "credential", "password", "session",
                "token", "key", "wire", "brute", "arp",
                "signal", "sensor", "eaves", "trespass",
                "piggy", "tail", "screen"):
        if prefix.endswith(mod) \
                and len(prefix) > len(mod) + 2 \
                and _word_form(prefix[:-len(mod)]):
            return True
    return False


@lru_cache(maxsize=16384)
def _activity_evidence(head: str) -> bool:
    """Positive activity evidence for a gerund: activity
    root, descriptive concept, compound activity tail
    behind a descriptive prefix, or a prefixed activity
    base. Whole-word evidence first (repairing)."""
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _DESCRIPTIVE_QUALIFIERS \
            or head in ("awning", "morning",
                        "evening", "lightning"):
        return True
    for mark in ("session", "token", "credential",
                 "access", "security", "password",
                 "account", "admin", "login", "court",
                 "interview", "identity", "principal",
                 "tenant", "certificate", "verification",
                 "authentication", "authorization"):
        if head.startswith(mark) \
                and head[len(mark):].endswith("ing") \
                and len(head) > len(mark) + 5:
            # security subject over an activity tail
            # survives prefix shredding
            # (interviewboarding kin)
            return False
    if any(mark in head for mark in (
            "eavesdrop", "trespass", "piggyback",
            "tailgat")):
        # security gerund stem survives prefix shredding
        # (undereavesdropping kin)
        return False
    if head.endswith("whaling"):
        return False
    if head.endswith("sealing") and head != "sealing":
        return False
    stems = _gerund_stems(head)
    if stems & _GERUND_ACTIVITY_ROOTS \
            or stems & _ACTIVITY_STEMS:
        return True
    if head.endswith("proofing") and len(head) > 10:
        prefix = head[:-8]
        if _word_form(prefix) \
                and prefix not in _ACCESS_ROOTS \
                and prefix not in _SECURITY_COMPOUND_PREFIXES \
                and prefix not in _CORE_SUBJECTS:
            return True
    if head == "sealing":
        return True
    if head.endswith("peting") and len(head) >= 9 \
            and _word_form(head[:-6]):
        return True
    if _activity_grammar(head):
        return True
    # compound activity: descriptive prefix + activity
    # gerund tail (beekeeping / storytelling / breadmaking
    # kin); a subject / access / security prefix is an
    # operation compound (lockpicking / safekeeping kin)
    for cut in range(3, len(head) - 5):
        prefix, tail = head[:cut], head[cut:]
        if not tail.endswith("ing") or len(tail) < 6:
            continue
        if _security_gerund_modifier(prefix, tail):
            continue
        # compound activity default (B4-R33): a word-form
        # descriptive modifier over an activity gerund
        # tail is leisure activity (glamping /
        # birdwatching kin); only a security / operation
        # modifier above refuses. No modifier table.
        if tail in _ACTIVITY_TAILS + (
                "keeping", "sitting", "walking",
                "seeing", "meditating", "celebrating",
                "cooking") \
                and _gerund_stems(tail) \
                & _GERUND_ACTIVITY_ROOTS \
                and _word_form(prefix):
            return True
    for rest in _prefix_rests(head):
        if rest.endswith("ing") and len(rest) >= 5 \
                and _activity_evidence(rest):
            return True
    return False



def _singular_candidates(head: str):
    """Plural normalization, single pipeline (B2-R39): a
    plural generates only its valid singular candidate(s),
    never a garbage sibling that can outvote the credential
    singular (secretaries -> secretary only, not secretarie;
    chairwomen -> chairwoman; wolves -> wolf/wolfe). The
    plural inherits that singular verdict. -ss / -us / -is
    endings are not plurals (glass / campus / analysis kin),
    and Latin -men singulars (specimen / regimen kin) carry
    a vowel-final stem and are not plurals."""
    irregular = {"women": "woman", "children": "child",
                 "geese": "goose", "mice": "mouse",
                 "feet": "foot", "teeth": "tooth",
                 "people": "person"}
    if head in irregular:
        return (irregular[head],)
    if head.endswith("women") and len(head) > 5:
        return (head[:-5] + "woman",)
    if head.endswith("men") and len(head) >= 5:
        stem = head[:-3]
        if stem == "wo" or (len(stem) >= 3
                            and stem[-1] not in "aeiou") \
                or stem.endswith(("ce", "ke", "re", "se",
                                  "ve", "ge", "te", "le")):
            return (stem + "man",)
        return ()
    if head.endswith("ies") and len(head) > 4:
        return (head[:-3] + "y",)
    if head.endswith("ves") and len(head) > 4:
        return (head[:-3] + "fe", head[:-3] + "f")
    if head.endswith(("sses", "xes", "zes", "ches",
                      "shes")) and len(head) > 4:
        # sibilant -es plural (classes / boxes / churches
        # kin); -ses is -se + s (houses / cases / roses
        # kin) and falls to the -s branch below
        return (head[:-2],)
    if head.endswith("s") and not head.endswith(
            ("ss", "us")) and len(head) > 3 and (
            not head.endswith("is")
            or head[-3] in "twb"):
        # i-stem plural (muftis kin); -is singular nouns
        # (analysis / tennis kin) are not plurals. A
        # recorded s-final lemma is a whole word, not a
        # plural: its unrecorded stem candidate never
        # judges it (atlas, not atla; B4-R47). A recorded
        # singular candidate still inherits (deans kin
        # are unrecorded heads and judge on dean).
        if head in _KNOWN_WORDS \
                and head[:-1] not in _KNOWN_WORDS \
                and (_prim_lex(head) in (
                    3, 4, 5, 6, 13, 15, 17, 20, 27)
                     or head in _DESCRIPTIVE_CONCEPTS
                     - _OCCUPATION_CONCEPTS):
            return ()
        return (head[:-1],)
    return ()


# Energy/power evidence is snapshot sense-class bits
# (generator periodic-table / energy ancestors); no
# manual modifier or element set in judgment code.



@lru_cache(maxsize=16384)
def _energy_drive_evidence(mod: str) -> bool:
    """Energy / drive evidence for a -saw / -cutter modifier
    (B2-R38): closed bare-modifier class, powered-device
    head, fuel derivation (-ane / -ene hydrocarbon and
    solvent derivation, IUPAC alkane / alkene nomenclature:
    propane / kerosene / benzene kin), power-element
    derivation (noble-gas / actinide / radioactive /
    battery-alkali snapshot bit), fused energy
    tail or prefix over the same closed classes, Greek
    combining prefix, or energy adjective / process
    derivation (-ic / -ar / -al / -ion kin). A material /
    manual modifier (bauxite / titanium / cellophane /
    polyethylene / veneer / hack kin) and a lexicalized
    material noun (plastic / cedar kin, in the descriptive
    fields) carry no such evidence. No fused-tail surface
    set is consulted: a fused adjective tail (solar /
    nuclear kin) judges by its own derivation below."""
    if mod in _DESCRIPTIVE_QUALIFIERS:
        return False
    if _energy_modifier(mod) or mod in _BARE_DEVICE_HEADS \
            or (mod in _POWERED_COMPOUND_HEADS
                and mod != "iron"):
        return True
    if mod in _DESCRIPTIVE_CONCEPTS \
            or mod in _DESCRIPTIVE_QUALIFIERS \
            or mod in _CLOTHING_CONCEPTS:
        # descriptive field member: material / form reading
        # unless it is a fluid/drive bare noun above
        return False
    # power-element derivation, exact or fused behind a
    # word-form qualifier (teamuranium kin)
    if _power_element(mod):
        return True
    for cut in range(3, len(mod) - 2):
        if _power_element(mod[cut:]) \
                and _word_form(mod[:cut]):
            return True
    # fuel derivation: -ane / -ene hydrocarbon or solvent
    # substance (methane / propane / kerosene / benzene /
    # toluene kin). Polymer material derivation (poly-
    # prefix: polyethylene / polystyrene kin) and the
    # Greek membrane derivation (-phane / -brane:
    # cellophane / membrane kin) are material, not fuel.
    if mod.startswith("poly") and len(mod) > 6:
        return False
    if mod.endswith(("wall", "board", "wood", "brick",
                     "tile")) and len(mod) > 6:
        return False
    if mod.endswith(("phane", "brane")):
        return False
    if mod.endswith(("ane", "ene")) and len(mod) >= 6 \
            and _word_form(mod):
        return True
    # fused energy tail / prefix over the closed classes
    # (powerlaser / steamturbine / laserbeam kin), qualifier
    # side never enumerated
    tails = _BARE_DEVICE_HEADS \
        | (set(_POWERED_COMPOUND_HEADS) - {"iron"})
    for tail in tails:
        if mod.endswith(tail) and len(mod) > len(tail) + 2 \
                and _word_form(mod[:-len(tail)]):
            return True
        if mod.startswith(tail) and len(mod) > len(tail) + 2 \
                and _word_form(mod[len(tail):]):
            return True
    for cut in range(3, len(mod) - 2):
        if len(mod) - cut >= 4 \
                and _energy_modifier(mod[cut:]) \
                and _word_form(mod[:cut]):
            return True
        if cut >= 4 and _energy_modifier(mod[:cut]) \
                and _word_form(mod[cut:]):
            return True
    if mod.endswith(("ite", "ine", "stone", "spar",
                     "alt", "ert", "ica", "aster")):
        # mineral / material derivation (bauxite / feldspar /
        # alabaster kin), not energy adjective derivation;
        # judged after fused energy tails (steamturbine kin).
        # -ium is not judged here: power elements refuse
        # above, structural-metal -ium is material below.
        return False
    # Greek combining prefix over a word-form rest
    # (hydroelectric / thermoelectric kin); the bare
    # combining form itself is judged by -o below
    for prefix in ("hydro", "thermo", "electro", "magneto",
                   "photo", "piezo", "pyro", "aero", "astro",
                   "geo", "ultra", "super", "hyper", "micro",
                   "nano", "cyber", "robo", "infra", "anti",
                   "digi", "smart"):
        if mod == prefix:
            return True
        if mod.startswith(prefix) and len(mod) > len(prefix) + 2 \
                and _word_form(mod[len(prefix):]):
            return True
    # energy adjective / process derivation: -ic / -ical /
    # -ar / -al / -ary / -ory adjective, -ion / -ance / -ure
    # / -ity process noun, -ma plasma kin, -o combining
    # device form (turbo / hydro kin), -er device agent
    # with no craft stem (laser kin; copper / leather kin
    # are descriptive-field material above, -eer material /
    # person derivation veneer kin is not a device -er)
    if mod.endswith(("ic", "ical", "ar", "al", "ary", "ory",
                     "tion", "sion", "ance", "ence", "ity", "ure",
                     "ive", "ous", "ma", "o", "less")) \
            and len(mod) >= 4 and _word_form(mod):
        return True
    if mod.endswith("er") and not mod.endswith("eer") \
            and len(mod) >= 5:
        stem = mod[:-2]
        if stem not in _ACTIVITY_ROOTS \
                and stem + "e" not in _ACTIVITY_ROOTS \
                and not stem.endswith(
                    ("v", "bb", "z", "mp", "f")):
            return True
    return False


def _ly_subject(head: str) -> bool:
    """-ly over a subject stem (B2-R40/R41): secretly /
    nuclearly / sessionly / tokenly / kingly / priestly /
    cipherly / courtly kin refuse on the same stem
    evidence that judges the bare head -- core / access /
    access-domain / relation / occupation / energy stem,
    or an authority venue head (court kin). The -ly stem
    set is not a second enumeration beside the bare-head
    evidence. Ordinary -ly (worldly / motherly /
    scholarly / friendly kin) passes on its stem."""
    if not head.endswith("ly") or len(head) < 6:
        return False
    stem = head[:-2]
    if stem in _CORE_SUBJECTS or stem in _ACCESS_ROOTS \
            or stem in _SUBJECT_QUALIFIERS \
            or stem in _RELATION_HEADS \
            or stem in _OCCUPATION_CONCEPTS \
            or stem in ("guardian", "trustee", "citizen",
                        "warden", "heir", "ward") \
            or stem in _RELATION_HEADS \
            or _energy_modifier(stem) \
            or _power_element(stem) \
            or stem in _ACCESS_DOMAIN_STEMS \
            or stem in _CORE_TAIL_NOUNS \
            or stem.endswith(("ic", "ical")) \
            or stem in ("nuclear", "solar", "lunar",
                        "atomic", "thermal", "electric",
                        "magnetic", "kinetic", "static",
                        "dynamic"):
        return True
    return False


@lru_cache(maxsize=16384)
def _descriptive_derivation(head: str) -> bool:
    """Descriptive evidence for a bare head (B4/B-TEST-R38,
    criterion A): an ordinary English noun form passes by
    default (lemur / croissant / estuary / sponge kin);
    only subject / device / energy evidence in the
    credential guard, judged before this pass, refuses.
    No descriptive suffix enumeration is consulted: the
    former ~90-suffix list (with single-word tails) is
    deleted, and a fresh ordinary noun needs no listing.
    A non-ordinary shape (acronym / coined cluster: ospf /
    xiaomi kin) carries no descriptive evidence and
    refuses fail-closed in the guard. Compound ordinary
    forms split into word-form parts (honeysuckle /
    eyeglasses kin); a plural inherits its singular
    verdict (wolves / meadows kin, -ves and -men included
    via _singular_candidates)."""
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _DESCRIPTIVE_QUALIFIERS \
            or head in _CLOTHING_CONCEPTS:
        return True
    if _agent_pass_evidence(head) or _ee_descriptive(head) \
            or _activity_ing(head) or _keeper_craft_pass(head):
        return True
    # manual -saw / craft -cutter compound: modifier with
    # no energy/drive or subject evidence is material/form
    for tail in ("saw", "cutter"):
        if head.endswith(tail) and len(head) > len(tail) + 2:
            mod = head[:-len(tail)]
            if _word_form(mod) \
                    and not _energy_drive_evidence(mod) \
                    and not _relation_role(mod):
                return True
    # -ly adverb/adjective derivation (worldly /
    # motherly / scholarly kin): passes on a word-form
    # stem with no core/access/subject/energy evidence;
    # secretly / nuclearly kin carry such evidence and
    # refuse in the guard
    if _ly_subject(head):
        return False
    if head.endswith("ly") and len(head) >= 6:
        stem = head[:-2]
        if (stem not in _CORE_SUBJECTS
                and stem not in _ACCESS_ROOTS
                and stem not in _SUBJECT_QUALIFIERS
                and stem not in _RELATION_HEADS
                and stem not in _OCCUPATION_CONCEPTS
                and not _energy_drive_evidence(stem)
                and (_word_form(stem) or (
                    stem.endswith("i")
                    and _word_form(stem[:-1] + "y")))):
            return True
    # ordinary noun form default (phonotactics, not a
    # dictionary or suffix list)
    if _ordinary_form(head):
        return True
    # plural inherits the singular verdict
    for singular in _singular_candidates(head):
        if singular != head and _descriptive_derivation(singular):
            return True
    # compound ordinary form: word-form parts, or a
    # descriptive / clothing compound head behind a
    # word-form prefix (petticoat / limestone / boathouse
    # kin); venue and relation compounds are judged
    # before this pass in the guard
    if len(head) >= 6:
        for cut in range(3, len(head) - 2):
            if _ordinary_form(head[:cut]) \
                    and _ordinary_form(head[cut:]):
                return True
    for tail in _DESCRIPTIVE_CONCEPTS | _CLOTHING_CONCEPTS \
            | _DESCRIPTIVE_QUALIFIERS | {"way", "name", "log",
                                         "slip", "scope",
                                         "hall", "light",
                                         "gun", "land",
                                         "stand", "dad",
                                         "port"}:
        if head.endswith(tail) and len(head) > len(tail):
            prefix = head[:-len(tail)]
            if prefix.endswith("court") \
                    or prefix in _ACCESS_ROOTS \
                    or prefix in _SECURITY_COMPOUND_PREFIXES \
                    or prefix in _CORE_SUBJECTS \
                    or prefix in _SUBJECT_QUALIFIERS \
                    or prefix in _BARE_DEVICE_HEADS:
                continue
            if _word_form(prefix) or len(prefix) <= 2:
                return True
    return False


# Legal / election / commerce role stems under -ee
# (B2-R38): a closed role-derivation class (franchisee /
# electee / licensee kin). Subject-stem refusal has
# priority over every concrete-object -ee pass below, so
# a legal stem never passes on a garment suffix shape.
_SUBJECT_EE_STEMS = {
    "instructor", "instruct",
    "franchis", "elect", "licens", "nomin", "appoint",
    "assign", "transfer", "grant", "trust", "employ",
    "train", "retir", "evacu", "induct", "detain",
    "examin", "invit", "attend", "escap", "return",
    "deport", "interview", "absent", "devot", "refug",
    "oblig", "pledg", "bail", "don", "patent", "mortgag",
    "divorc", "fianc", "consol", "parol", "address",
    "committ", "vend", "pay", "less", "refer", "honor",
    "draft", "select", "protect", "contract", "conduct",
    "inspect", "direct", "govern", "manag", "operat",
    "administrat", "supervis", "moderat", "audit",
    "execut", "prosecut", "solicit", "credit", "debt",
    "spons", "sponsor", "ment", "mentor", "success",
    "predecess",
    "ancest", "descend", "legislat", "judicat", "chancell",
    "candidat", "delegat", "advocat", "representativ",
    "operativ", "executiv", "legislativ", "guarantor",
    "creditor", "debtor", "lessor", "donor", "successor",
    "predecessor", "ancestor", "legislator", "adjudicator",
    "chancellor", "rector",
}


@lru_cache(maxsize=16384)
def _ee_descriptive(head: str) -> bool:
    """Descriptive -ee shape pass (marquee / toffee /
    pedigree kin); a verb-stem -ee is a role derivation
    (employee / licensee / trustee kin) and refuses.
    Concrete-object evidence is required: a subject stem
    (franchisee / electee kin) refuses before any
    garment-suffix or short-stem shape can pass it."""
    if not head.endswith("ee") or len(head) < 4:
        return False
    stem0 = head[:-2]
    if stem0 in _SUBJECT_EE_STEMS \
            or stem0 + "e" in _SUBJECT_EE_STEMS \
            or stem0 in _ACCESS_DOMAIN_STEMS:
        return False
    # Latin verb-stem derivation (-ect / -act / -ict /
    # -uct / -opt / -apt / -ept) and agent-noun stem
    # derivation (-ative / -ive / -ent / -ant) under -ee
    # is a role subject (electee / operativee kin), never
    # a concrete diminutive; concrete decomposition below
    # is judged first only for clothing / object stems.
    if stem0.endswith(("ect", "act", "ict", "uct", "opt",
                       "apt", "ept")) \
            and stem0 not in _CLOTHING_CONCEPTS \
            and stem0 + "e" not in _CLOTHING_CONCEPTS:
        return False
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _DESCRIPTIVE_QUALIFIERS \
            or head == "guarantee":
        return True
    stem = head[:-2]
    # concrete-object -ee (B4-R35): a clothing / object
    # stem under -ee is a diminutive concrete noun
    # (bootee / vestee / shirtee kin), judged on the
    # object semantic field, not -ee shape; a legal /
    # access verb stem (grantee / trustee kin) carries
    # no object evidence and refuses
    if stem in _CLOTHING_CONCEPTS \
            or stem + "e" in _CLOTHING_CONCEPTS:
        return True
    # concrete-object -ee by decomposition and noun
    # derivation (B4-R37), no garment member table: a stem
    # ending in a clothing/object head (petticoat / overcoat
    # / undershirt / nightgown kin), a concrete diminutive
    # or garment suffix (-et corset/bonnet, -ole camisole,
    # -ing stocking/legging, -form uniform, -ers trousers,
    # -o kimono/poncho, -a parka, -ic tunic, -an cardigan,
    # -on apron, -er blazer/sweater), or a short concrete
    # noun stem (cape / cloak / shawl / blouse kin). A
    # subject stem in the relation/access derivation
    # refuses in _relation_role before this pass; a verb
    # stem -ee (employee / trustee kin) matches none of
    # these noun derivations and refuses below.
    for tail in _CLOTHING_CONCEPTS | _OBJECT_CONCEPTS:
        for form in (stem, stem + "e"):
            prefix = form[:-len(tail)] if form.endswith(tail) else ""
            if form.endswith(tail) and prefix \
                    and (_word_form(prefix)
                         or prefix in ("t", "in")) \
                    and not (tail == "dress" and prefix == "ad") \
                    and not (tail == "sole"
                             and prefix in ("con", "par")):
                return True
    if stem.endswith(("et", "ette")) and len(stem) >= 5:
        return True
    if stem.endswith("ole") and len(stem) >= 7:
        return True
    if stem.endswith("rol") and len(stem) >= 7:
        # concrete -role noun stem (casserole kin);
        # short subject stem (parole kin) refuses below
        return True
    if stem.endswith("ing") and len(stem) >= 6 \
            and stem not in _ACTIVITY_ROOTS:
        return True
    if stem.endswith(("form", "ers")) and len(stem) >= 6:
        return True
    if stem.endswith(("o", "a", "i")) and len(stem) >= 4 \
            and _word_form(stem):
        return True
    if stem.endswith("ic") and len(stem) >= 5:
        return True
    if stem.endswith(("ey", "is", "eck")) and len(stem) >= 5:
        return True
    if stem.endswith("nec") and len(stem) >= 4:
        return True
    if stem.endswith(("an", "on")) and len(stem) >= 5 \
            and stem not in _RELATION_HEADS:
        return True
    if stem.endswith("er") and len(stem) >= 5 \
            and stem[:-2].endswith(("v", "bb", "z", "mp", "f",
                                    "t", "k", "p")):
        return True
    if len(stem) <= 5 and _word_form(stem) and not stem.endswith((
            "ail", "on", "ay", "ust", "aft", "ol",
            "edg", "ug", "anc", "in", "or", "er",
            "acu", "uge", "orce", "ense", "age", "ole", "ot",
            "ire", "ote", "ance", "oint", "ort", "ain",
            "ite", "oy", "ent", "uct", "urn", "ign",
            "ed", "ing", "nd")) and not (
            len(stem) == 5 and stem.endswith(
                ("ant", "ig", "ar", "al", "ic", "ap", "it",
                 "ir"))) and not (
            len(stem) == 4 and stem.endswith("ess")):
        return True
    if (head.endswith("ilee") and len(head) >= 7) or head.endswith(("ogee", "egee")) or (head.startswith("peri") and head.endswith("gee")):
        return True
    if head.endswith("atee") and len(head[:-4]) <= 3:
        return True
    if stem.endswith(("f", "sh", "z", "qu", "gr")):
        return True
    if stem.endswith("e") and head.endswith("eee"):
        return True
    if stem.endswith("g") and (stem.endswith("eeg")
                               or stem.endswith("ung")
                               or (stem.endswith("ig")
                                   and len(stem) >= 6)):
        return True
    if stem.endswith("p") and len(stem) <= 4:
        return True
    if stem in _OCCUPATION_CONCEPTS \
            or stem in _RELATION_HEADS:
        # occupation / office stem under -ee is a role
        # subject (teacheree / sponsoree kin); lexical
        # -ree concrete nouns (jamboree / degree kin)
        # carry no such stem and pass below
        return False
    if stem.endswith("r") and len(stem) >= 6:
        # lexical -ree (degree / entree / jamboree
        # kin); a legal-subject -ee over an access stem
        # (transferee kin) refuses in _relation_role
        # before this descriptive pass is reached
        return True
    if stem.endswith(("k", "v")):
        return True
    if len(stem) >= 2 and stem[-1] == stem[-2] \
            and stem not in ("committ", "address", "less"):
        return True
    return False


@lru_cache(maxsize=16384)
def _agent_pass_evidence(head: str) -> bool:
    """Craft / activity / descriptive evidence that an
    agent-or-instrument derivation is a label, not a
    subject: occupation concept, activity root stem,
    descriptive concept stem, furniture / household
    object, material / food / nature noun."""
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _DESCRIPTIVE_QUALIFIERS \
            or head in _CLOTHING_CONCEPTS:
        return True
    # Craft-agent class: -cutter compounds denote manual
    # craft occupations when their modifier is material /
    # object evidence, not energy/drive or subject evidence
    # (B2-R37): plasmacutter / lasercutter / waterjetcutter
    # refuse on energy evidence, stonecutter / bauxitecutter
    # pass on material evidence; no material head enumerated.
    if head.endswith("cutter") and len(head) > len("cutter") + 2:
        modifier = head[:-len("cutter")]
        if _word_form(modifier) and modifier not in _ACCESS_ROOTS \
                and modifier not in _CORE_SUBJECTS \
                and modifier not in _SUBJECT_QUALIFIERS \
                and not _energy_drive_evidence(modifier) \
                and not _relation_role(modifier):
            return True
    # material / garment -er noun (silver / rubber / blazer
    # kin): concrete stem rime, not an agent verb stem;
    # a z-rime activity stem (freezer / squeezer kin) is a
    # device derivation and refuses, blazer passes as a
    # clothing concept below
    if head.endswith("er") and len(head) >= 5 \
            and head[:-2].endswith(("v", "bb", "mp", "f")):
        return True
    # keeper / smith craft compound and activity-agent
    # derivation (B4-R31): locksmith / beekeeper /
    # housekeeper / juggler / forager / birder kin pass
    # on craft / activity evidence, judged with the
    # same stem as their gerund
    if _keeper_craft_pass(head):
        return True
    # craft / age-stage derivation evidence (B4-R33):
    # -ier craft occupation defaults to pass (sommelier /
    # couturier kin) unless the stem is an organization /
    # finance / rank subject (hotelier / financier /
    # brigadier kin); -ler craft agent over a concrete
    # stem passes (saddler / cutler kin), a relation
    # -ler (strangler / smuggler kin) does not; age-stage
    # person labels pass with baby / child (toddler /
    # infant / teenager kin); simple optical -ifier
    # passes with telescope (magnifier kin), electronic
    # / operation -ifier (amplifier / verifier kin)
    # carries no such evidence.
    if head in ("toddler", "infant", "teenager", "senior",
                "adolescent", "preschooler"):
        return True
    if head.endswith("ier") and len(head) > 6:
        stem = head[:-3]
        if not stem.endswith("f") \
                and stem not in _ORG_NUMBERED_BASES \
                and stem not in _SUBJECT_QUALIFIERS \
                and stem not in _AUTHORITY_AGENT_STEMS \
                and stem not in ("hotel", "financ",
                                 "brigad"):
            return True
    if head.endswith("ler") and len(head) >= 6:
        stem = head[:-2]
        if stem.endswith("l") and (
                stem + "e" in _DESCRIPTIVE_CONCEPTS
                or stem in ("cutl", "wrangl", "angl",
                            "dangl")):
            return True
    if head == "magnifier":
        return True
    # age / school-stage derivation (B4-R35): a grade /
    # stage modifier over -schooler / -gartner is an
    # age-stage label (highschooler / middleschooler /
    # preschooler / kindergartner kin), judged on the
    # stage modifier, not whole-word shape
    if head.endswith("schooler") and len(head) > 8:
        stage = head[:-8]
        if _word_form(stage) or stage in (
                "high", "middle", "pre", "grade",
                "elementary", "junior", "senior",
                "home", "after", "summer", "night"):
            return True
    if head.endswith("gartner") and len(head) > 7 \
            and _word_form(head[:-7]):
        return True
    # craft compound occupation (B4-R35): material /
    # object / activity modifier over a craft verb
    # agent derivation (stonecarver / signpainter /
    # housepainter kin) passes on modifier evidence;
    # an access / security / device modifier
    # (codecarver / sensorpainter kin) and the reader
    # device head refuse
    if head.endswith("er") and len(head) >= 8:
        for cut in range(3, len(head) - 4):
            prefix, rest = head[:cut], head[cut:]
            if rest in ("reader", "roller", "troller",
                        "fryer", "cooker",
                        "steamer", "roaster", "griller",
                        "boiler", "dryer", "washer",
                        "cleaner", "sweeper", "mower",
                        "blower", "trimmer", "shaver", "heater",
                        "cooler", "freezer", "purifier",
                        "humidifier", "ventilator"):
                continue
            stems = _gerund_stems(rest[:-2] + "ing") \
                if rest.endswith("er") else set()
            if not stems & (_ACTIVITY_ROOTS
                            | _GERUND_ACTIVITY_ROOTS):
                continue
            if len(rest) < 6:
                # short verb tail is a device / eater
                # derivation (spaceheater kin), not a
                # craft compound occupation
                continue
            if prefix in _ACCESS_ROOTS \
                    or prefix in _SECURITY_COMPOUND_PREFIXES \
                    or prefix in _CORE_SUBJECTS \
                    or prefix in _SUBJECT_QUALIFIERS \
                    or prefix in _BARE_DEVICE_HEADS \
                    or prefix in _ORG_NUMBERED_BASES:
                continue
            # prefix must carry positive modifier evidence:
            # a mere word-form fragment (cont- in controller,
            # pat- in patroller) is a false decomposition of
            # an authority verb stem, not a craft compound
            if _word_form(prefix) \
                    or prefix in _DESCRIPTIVE_CONCEPTS \
                    or prefix in _DESCRIPTIVE_QUALIFIERS \
                    or prefix in _CLOTHING_CONCEPTS \
                    or prefix in _ACTIVITY_ROOTS:
                return True
    if head in ("steamer", "cooker", "fryer", "roaster",
                "griller"):
        return False
    if head == "reader":
        return False
    stems = _stem_variants(head)
    if stems & _GERUND_ACTIVITY_ROOTS:
        return True
    if stems & {"engrave", "engrav", "etch", "emboss",
                "imprint"}:
        return True
    if head.endswith("eler") and len(head) >= 6 \
            and head[:-4] not in _ACCESS_ROOTS \
            and head[:-4] not in _AUTHORITY_AGENT_STEMS:
        return True
    for tail in ("worker", "weaver", "binder", "setter",
                 "turner", "grapher", "positor", "blower",
                 "maker"):
        if head.endswith(tail) and len(head) > len(tail) + 2:
            prefix = head[:-len(tail)]
            if prefix in _ACCESS_ROOTS \
                    or prefix in _SECURITY_COMPOUND_PREFIXES \
                    or prefix in _CORE_SUBJECTS \
                    or prefix in _SUBJECT_QUALIFIERS \
                    or prefix in _ORG_NUMBERED_BASES:
                continue
            if prefix in _DESCRIPTIVE_CONCEPTS \
                    or prefix in _ACTIVITY_ROOTS \
                    or _ordinary_form(prefix) \
                    or _word_form(prefix):
                return True
    if stems & _AGENT_ACTIVITY_STEMS:
        return True
    # craft -layer compound (bricklayer / tilelayer /
    # carpetlayer kin): material / object prefix over
    # the layer head is a craft occupation
    if head.endswith("layer") and len(head) > 7 \
            and _word_form(head[:-5]):
        return True
    if stems & _AGENT_ACTIVITY_STEMS or stems & {
            "glazi", "farri", "millin", "clothi", "hosi",
            "furri", "curri",
            "tan", "coop", "cobbl", "pott", "brew", "bak",
            "mason", "mill", "weav", "knitt", "juggl",
            "forag", "bird", "stargaz", "birdwatch",
            "til", "roof", "landscap", "prun", "weed",
            "compost", "milk", "shear", "herd", "fix",
            "restor", "remodel", "refurbish", "plaster",
            "pip", "shingl", "stain", "point", "floor",
            "spackl", "caulk", "varnish", "lacquer",
            "wax", "panel", "fram", "pav", "water",
            "grout", "finish", "upholster", "wir",
            "plumb"}:
        return True
    process = {"steam", "cook", "fry", "roast", "grill",
               "boil", "bake", "brew", "mill", "pot",
               "sculpt", "weave", "knit", "paint", "teach",
               "write", "sing", "dance", "drive", "farm",
               "hunt", "mine", "sail", "garden", "draw",
               "dress", "plant", "recline", "sprinkle",
               "contract", "craft", "butcher", "tailor",
               "barber", "cobble", "carpenter", "plumb",
               "electric", "mechanic", "shepherd", "fish",
               "captain", "pilot", "dentist", "lawyer",
               "doctor", "nurse", "engineer", "design",
               "art", "act", "invent", "create", "direct",
               "inspect", "profess", "govern", "senate",
               "ambass", "counsel", "advise", "supervise",
               "office", "soldier", "knight", "chief",
               "warrior", "general", "colonel", "sergeant",
               "constable", "sheriff", "deputy",
               "marshal", "ranger", "trooper", "watch",
               "fire", "police", "post", "mail", "camera",
               "paper", "cow", "wizard", "witch", "library",
               "music", "comedy", "magic", "pharmacy",
               "therapy", "janitor", "custodian", "journal",
               "science", "history", "philosophy",
               "mathematics", "photograph", "architect",
               "surgery", "veterinary", "psychology",
               "economy", "politics", "athlete", "gymnast",
               "swim", "run", "cycle", "box", "wrestle",
               "fence", "arch", "skate", "ski", "surf",
               "camp", "hike", "sculpt", "pot", "weave",
               "knit", "brew", "mill", "mason", "scient",
               "chem", "physic", "biolog", "mathematic",
               "politic", "histor", "philosoph",
               "psycholog", "econom", "veterinar",
               "librari", "comed", "pharmac", "therap"}
    # device-process stems (steam / cook / fry / roast
    # kin) name the appliance, not the craftsperson:
    # steamer / cooker / fryer refuse, baker / brewer /
    # potter pass on their craft stems above
    if head in ("steamer", "cooker", "fryer", "roaster",
                "griller", "boiler"):
        return head == "boiler"
    if stems & process:
        return True
    if head == "reader":
        return False
    if stems & _ACTIVITY_STEMS:
        return True
    if head in ("drawer", "dresser", "planter", "recliner",
                "boiler", "sprinkler", "contractor",
                "craftsman", "stapler", "ruler", "marker",
                "eraser", "sharpener", "opener", "peeler",
                "grater", "strainer", "colander", "corkscrew",
                "placeholder", "correspondent", "auctioneer", "pioneer",
                "mountaineer", "profiteer", "racketeer",
                "summary", "crater", "manor", "youngster",
                "geyser", "gangster", "mobster", "shower",
                "folder", "mister", "trickster", "spinster",
                "salient", "paper", "silver", "feather",
                "leather", "weather", "mother", "father",
                "brother", "sister", "daughter", "water",
                "butter", "sugar", "pepper", "ginger",
                "dinner", "supper", "hammer", "ladder",
                "mirror", "curtain", "carpet", "pillow",
                "blanket", "towel", "basket", "bottle",
                "saddle", "candle", "velvet", "lantern",
                "compass", "anchor", "pebble", "acorn",
                "willow", "maple", "cedar", "birch",
                "umbrella", "puzzle", "ribbon", "helmet",
                "jacket", "shadow", "rainbow", "arrow",
                "cushion", "sofa", "couch", "bench", "stool",
                "wardrobe", "cabinet", "counter", "shelf"):
        return True
    # craft compound maker / smith / wright / man behind
    # an ordinary descriptive prefix (shoemaker /
    # blacksmith / cameraman kin); access prefixes refuse
    # in the guard before this pass
    for agent in ("maker", "smith", "wright", "woman",
                  "person", "man", "boy", "girl"):
        if head.endswith(agent) and len(head) > len(agent) + 2:
            if agent == "man" and head.endswith("woman"):
                continue
            prefix = head[:-len(agent)]
            if prefix in _DESCRIPTIVE_CONCEPTS \
                    or prefix in _ACTIVITY_ROOTS \
                    or prefix in ("fisher", "snow", "super") \
                    or (agent in ("man", "woman", "person")
                        and prefix.endswith("o")
                        and _ordinary_form(prefix)) \
                    or (agent in ("maker", "smith", "wright",
                                  "boy", "girl")
                        and _ordinary_form(prefix)):
                if prefix not in _ACCESS_ROOTS \
                        and prefix not in \
                        _SECURITY_COMPOUND_PREFIXES \
                        and prefix not in _CORE_SUBJECTS \
                        and prefix not in ("coffee", "pace",
                                           "key", "door",
                                           "gate", "lock",
                                           "safe", "vault",
                                           "book", "house",
                                           "shop", "inn",
                                           "bee", "grounds",
                                           "time", "score",
                                           "peace", "zoo",
                                           "store",
                                           "lighthouse",
                                           "record", "stock",
                                           "crypt", "flame",
                                           "oath", "dragon",
                                           "chair", "council",
                                           "congress", "assembly",
                                           "business", "states",
                                           "alder", "select",
                                           "spokes", "gentle",
                                           "noble", "clergy",
                                           "jury", "fore",
                                           "middle", "service"):
                    return True
    return False


def _ary_person(head: str) -> bool:
    """-ary person / authority derivation (B4-R39,
    B2-R41): refuses only on subject stem evidence --
    the closed person-stem class (secretary / notary /
    emissary / beneficiary kin), an authority / access
    stem, or a regular allomorph of the stem that
    itself carries relation / agent evidence
    (constabulary -> constable, plenipotentiary ->
    plenipotent kin). Ordinary -ary nouns (sanctuary /
    salary / boundary / estuary / vocabulary kin) pass
    by default; suffix shape alone is not agent
    evidence."""
    if not head.endswith("ary") or len(head) <= 5:
        return False
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _EVENT_CONCEPTS:
        return False
    stem = head[:-3]
    if stem in (
            "secret", "not", "emiss", "actu", "burs",
            "commiss", "dignit", "function", "mission",
            "mercen", "advers", "benefici", "judici",
            "intermedi", "auxili", "legion", "revolution",
            "reaction") \
            or (stem != "ment"
                and stem in _AUTHORITY_AGENT_STEMS) \
            or stem in _ACCESS_DOMAIN_STEMS:
        return True
    variants = {stem, stem + "e"}
    if stem.endswith("i"):
        variants.add(stem[:-1])
        variants.add(stem[:-1] + "e")
    if stem.endswith("ul"):
        # constabul- -> constable allomorph; vocabul-
        # -> vocable carries no relation evidence
        variants.add(stem[:-2] + "le")
    return any(_relation_role(v) or _agent_derivation(v)
               for v in variants if len(v) >= 4)


@lru_cache(maxsize=16384)
def _agent_derivation(head: str) -> bool:
    """Agent / instrument / role derivation default
    (B2-R30): -keeper / -maker / -holder, -ee role,
    -er / -or / -ant / -ent / -ary / -ist / -ian agent
    nouns refuse unless craft / activity / descriptive
    evidence passes them. Device derivations, role
    subjects and bare keeper share this one rule; no
    device-process or role stem list decides."""
    if head in _EVENT_CONCEPTS or head in (
            "obsidian", "schist", "scree", "basalt",
            "granite", "marble", "slate", "shale",
            "gneiss", "pumice", "quartz", "feldspar",
            "mica", "talc", "gypsum", "sandstone",
            "limestone", "dolomite", "flint", "chert",
            "gabbro", "rhyolite", "andesite", "talus",
            "alluvium", "colluvium", "loess"):
        return False
    if head in ("keeper", "maker", "holder", "owner",
                "leader", "member", "guest", "staff", "bot",
                "agent", "secretary", "merchant", "partner",
                "customer", "vendor", "user", "employee",
                "manager", "developer", "author", "editor",
                "publisher", "producer", "supplier",
                "subscriber", "visitor", "assistant",
                "worker", "hireling", "candidate",
                "delegate", "representative", "advocate",
                "operative", "executive",
                "weakling", "foundling", "changeling",
                "underling", "overling"):
        return True
    if head.endswith("keeper") and len(head) >= 6:
        return not _keeper_craft_pass(head)
    if head.endswith(("maker", "holder")) \
            and len(head) > 7:
        return not _agent_pass_evidence(head)
    if head.endswith("ee") and len(head) >= 4:
        return not _ee_descriptive(head)
    if head.endswith(_DESCRIPTIVE_COMPOUND_HEADS):
        return False
    if head.endswith("ment"):
        # -ment is abstract/concrete noun derivation, not
        # agent -ent (B4-R39): subject -ment (enrollment
        # kin) refuses on abstract stem evidence in the
        # guard; ordinary -ment (pavement / garment /
        # escarpment kin) passes by default
        return False
    if head.endswith("ary") and len(head) > 5:
        return _ary_person(head)
    for suffix in ("er", "or", "ant", "ent", "ist",
                   "ian", "eer", "ster"):
        if head.endswith(suffix) \
                and len(head) > len(suffix) + 2:
            # ordinary noun endings that are not agent
            # derivation: -ther / -ver / -per material and
            # kinship nouns pass on concept evidence above;
            # a coined or subject stem still refuses
            return not _agent_pass_evidence(head)
    return False


@lru_cache(maxsize=16384)
def _bare_device(head: str) -> bool:
    """Bare device head exact or compound suffix
    (laptop / headphone / washingmachine kin)."""
    if _keeper_craft_pass(head):
        return False
    if head in _BARE_DEVICE_HEADS:
        return True
    for suffix in ("phone", "machine", "top", "pad",
                   "screen", "cam", "bell", "stat", "oid",
                   "oven", "stove", "fridge", "microwave",
                   "motor", "tractor", "furnace", "elevator",
                   "escalator", "refrigerator",
                   "airconditioner", "photocopier",
                   "typewriter", "calculator", "recorder",
                   "player", "repeater", "extender",
                   "terminal", "pump", "relay", "turbine",
                   "engine", "solenoid", "laptop", "tablet",
                   "smartphone", "headphone", "earphone",
                   "microphone", "television", "stereo",
                   "console", "keyboard", "joystick",
                   "trackpad", "touchscreen", "webcam",
                   "doorbell", "thermostat", "battery",
                   "cable", "socket", "outlet", "fuse",
                   "diode", "electrode", "cathode", "anode",
                   "modem", "router", "gateway", "switch",
                   "proxy", "server", "printer", "camera",
                   "firewall", "device", "sensor", "monitor",
                   "bot", "staff", "guest", "member",
                   "keeper", "agent", "lathe"):
        if head.endswith(suffix) \
                and len(head) > len(suffix) + 2:
            prefix = head[:-len(suffix)]
            if suffix == "phone" and head in (
                    "saxophone", "xylophone", "megaphone",
                    "gramophone", "dictaphone"):
                continue
            if suffix == "top" and prefix in (
                    "counter", "roof", "tree", "hill",
                    "mountain", "table"):
                continue
            if suffix == "pad" and prefix in (
                    "note", "launch", "lily", "mouse"):
                continue
            if suffix == "screen" and prefix in (
                    "sun", "wind", "smoke", "fire"):
                continue
            if suffix == "bell" and prefix in (
                    "blue", "cow", "dinner", "school",
                    "church", "jingle", "sleigh"):
                continue
            if suffix == "oid" and prefix in (
                    "aster", "meteor", "planet", "human",
                    "android"):
                # android is a device subject; asteroid /
                # meteoroid / planetoid are descriptive
                if head != "android":
                    continue
            if prefix in ("con", "pro", "re", "de", "un",
                          "dis", "pre", "post", "sub",
                          "super", "inter", "trans", "anti",
                          "counter", "over", "under", "mis",
                          "out", "non", "semi", "ex", "at",
                          "be", "in"):
                continue
            if _word_form(prefix) or prefix in (
                    "lap", "desk", "head", "ear", "micro",
                    "smart", "cell", "tele", "washing",
                    "sewing", "vending", "slot", "answering",
                    "fax", "touch", "web", "door", "thermo",
                    "solen", "track", "key", "i"):
                return True
    return False


@lru_cache(maxsize=16384)
def _ops_derivation(head: str) -> bool:
    """Credential-operation derivation shape (B2-R26):
    an operation stem under -ing / -ed, a reversive
    prefix (un- / re- / de- / dis- / counter-) over an
    operation stem, or an operation root under a
    derivational suffix. Latinate -ating / -ifying /
    -izing alone is not operation evidence: meditating
    and celebrating are activity, activating and
    tokenizing refuse on their operation stems."""
    if not head.endswith(("ing", "ed")):
        return False
    if head.endswith("ing") and _activity_evidence(head):
        return False
    # surface-decoration participles are descriptive
    # adjectives (embossed / engraved / etched /
    # imprinted kin, B4-R28); credential transform and
    # securing participles (minted / hashed / pinned
    # kin) refuse below. The gerund keeps operation
    # evidence (embossing kin).
    if head.endswith("ed") and _gerund_stems(head) & {
            "emboss", "engrav", "engrave", "etch",
            "imprint"}:
        return False
    if _gerund_stems(head) & _ACCESS_DOMAIN_STEMS:
        return True
    if _gerund_stems(head) & _ACCESS_ROOTS:
        return True
    for rest in _prefix_rests(head):
        if _gerund_stems(rest) & _ACCESS_DOMAIN_STEMS:
            return True
        for cut in range(3, len(rest)):
            if rest[:cut] in _CREDENTIAL_OPERATION_ROOT_SET \
                    and rest[cut:] in _OPERATION_SUFFIX_SET:
                return True
    for cut in range(3, len(head)):
        if head[:cut] in _CREDENTIAL_OPERATION_ROOT_SET \
                and head[cut:] in _OPERATION_SUFFIX_SET:
            return True
    return False


def _ling_noun(head: str) -> bool:
    """-ling diminutive ordinary noun (B4-R41):
    hatchling / yearling / fledgling / seedling /
    duckling kin are ordinary animal / plant / age
    nouns; the -ling shape alone never overturns the
    ordinary-noun default. A subject stem under -ling
    (kingling / lordling kin) and the closed person
    list in _agent_derivation (weakling / hireling
    kin) still refuse in the guard."""
    if not head.endswith("ling") or len(head) < 7:
        return False
    stem = head[:-4]
    # gerund parse competition: a vowel-final, -l-final,
    # doubled-consonant or -ck stem is the -le / -l verb
    # gerund (whaling / ruling / smuggling / shackling
    # kin), not a diminutive noun stem; those gerunds
    # judge on activity evidence as before
    if stem[-1:] in "aiou" or stem.endswith("l") \
            or stem.endswith("ck") \
            or (len(stem) >= 2 and stem[-1] == stem[-2]
                and stem[-1] not in "aeiou"):
        return False
    if _gerund_stems(head) & _PROFESSIONAL_GERUND_STEMS:
        return False
    if stem in _CORE_SUBJECTS or stem in _ACCESS_ROOTS \
            or stem in _SUBJECT_QUALIFIERS \
            or stem in _RELATION_HEADS \
            or stem in _OCCUPATION_CONCEPTS:
        return False
    return _word_form(stem)


def _subject_gerund(head: str) -> bool:
    """Operation gerund evidence (B2-R30): default refuse
    for a gerund with no activity evidence. Security,
    network, abstract-system, credential-transform and
    securing gerunds carry no activity evidence; prefixed
    forms inherit the base verdict for every prefix
    family. Activity gerunds pass in _activity_ing."""
    if not head.endswith("ing") or len(head) < 6:
        return False
    if _ling_noun(head):
        return False
    if _activity_evidence(head):
        return False
    return True


def _activity_ing(head: str) -> bool:
    """Descriptive activity gerund (B4-R30): positive
    activity evidence only (weaving / gardening /
    repairing kin, reversal and prefixed forms inherit
    the base pass). An ordinary-form gerund with no
    activity evidence is an operation subject."""
    if not head.endswith("ing") or len(head) < 6:
        return False
    if head.endswith("spring") and len(head) > 6 \
            and _word_form(head[:-6]):
        return True
    return _activity_evidence(head)


def _ops_ing(head: str) -> bool:
    """Weak tail + gerund subject refuses unless activity
    evidence passes it (B2/B4-R30)."""
    if head in _DESCRIPTIVE_CONCEPTS \
            or head in _DESCRIPTIVE_QUALIFIERS:
        return False
    if not head.endswith("ing") or len(head) < 6:
        return False
    if _ling_noun(head):
        return False
    if _activity_ing(head):
        return False
    return True


# Subject-class grammar (B2/B4-R31): derivation classes,
# not surface enumeration. A numbered venue refuses on
# venue derivation (Latinate venue suffix, institution
# compound head, religious / care venue head) while a
# concrete numbered object passes; a relation / legal /
# organization-member role refuses on role derivation
# (-lord / -mate compound, legal-party suffix, authority
# agent stem, rank head, bare relation head) while a
# craft occupation passes on positive craft evidence; a
# powered bare device refuses on the powered-device head
# class while a manual household object passes. Activity
# evidence is generative in _activity_grammar below:
# leisure / home-repair gerund derivation and keeper /
# smith craft compounds pass, operation gerunds refuse.
# The closed inventories here are bound morphemes and
# compound heads (venue / role / device / craft stem
# classes); a fresh sibling is judged by parsing it into
# a class, never by listing the surface word in the old
# _ORG_NUMBERED_BASES / _BARE_DEVICE_HEADS /
# _ACTIVITY_ROOTS tables, which are not expanded.
_VENUE_SUFFIXES = (
    "arium", "orium", "torium", "nasium", "ditorium",
    "atory", "itory", "ectory", "eteria", "eria",
    "agogue", "anage", "onage", "itage", "icarage",
    "garten", "uary", "ariat", "demy", "bunal",
    "bishopric",
)
# Institution compound-head prefixes: the prefix names
# the institution / function (court- / fire- / state-
# house, town- / mess- hall, ship- / grave- yard kin);
# a dwelling / nature prefix is a concrete place label
# (treehouse / greenhouse / farmyard / courtyard kin).
_VENUE_HOUSE_PREFIXES = {
    "court", "light", "fire", "state", "bath", "power",
    "pump", "guard", "club", "school", "jail", "ware",
    "store", "custom", "toll", "engine", "slaughter",
    "packing", "printing", "publishing", "boarding",
    "lodging", "apartment", "tenement", "work", "alm", "alms",
    "poor", "mad", "lock", "gate", "key", "safe",
    "watch", "alarm", "door", "entry", "access",
    "security", "code", "secret", "token", "pass",
    "carriage", "coach",
}
_VENUE_HALL_PREFIXES = {
    "town", "city", "village", "parish", "borough",
    "county", "district", "state", "community",
    "mess", "guild", "dance", "concert",
    "music", "lecture", "assembly", "council", "court",
    "union", "grange", "fire", "beer", "pool", "bingo",
}
_VENUE_YARD_PREFIXES = {
    "ship", "dock", "brick", "lumber", "junk", "grave",
    "church", "school", "boat", "rail", "stock", "feed",
    "salvage", "scrap", "timber", "coal", "switch",
    "classification", "marshalling", "marshaling",
}
# Religious / care venue heads: bare venue nouns with no
# productive suffix (mosque / pagoda / shrine / asylum
# kin); a dwelling / landmark noun (villa / lodge /
# pyramid kin) is a concrete numbered label and passes.
_VENUE_HEADS = {
    "mosque", "pagoda", "shrine", "asylum", "basilica",
    "abbey", "hospice", "refuge", "stupa", "minaret",
    "gurdwara", "mandir", "temple", "church", "chapel",
    "cathedral", "monastery", "convent", "synagogue",
    "kindergarten", "sanatorium", "planetarium",
    "aquarium", "gymnasium", "auditorium", "dormitory",
    "cafeteria", "orphanage", "courthouse", "lighthouse",
    "observatory", "laundry", "diocese", "archdiocese",
}


@lru_cache(maxsize=16384)
def _venue_numbered(base: str) -> bool:
    """Numbered venue / institution base (B2-R31):
    venue suffix derivation, institution compound head,
    or religious / care venue head. Unnumbered venue
    labels pass as descriptive concepts; only the
    numbered instance binds. Concrete numbered objects
    (table2 / villa2 / museum2 kin) carry no venue
    derivation and pass."""
    if base in _VENUE_HEADS:
        return True
    if len(base) >= 7 and base.endswith(("archy", "cracy")):
        return True
    if base.endswith(_VENUE_SUFFIXES) and len(base) >= 7:
        # adjective / abstract / object derivations on a
        # venue suffix are not venue nouns: adjective
        # -atory (preparatory / mandatory kin), object /
        # adjective -itory (suppository / transitory
        # kin), disease / abstract / flower -eria
        # (bacteria / hysteria / wisteria kin), abstract
        # -itage (heritage kin)
        if base.endswith("atory") and base[:-5] in (
                "prepar", "regul", "mand", "celebr",
                "particip", "anticip", "compens",
                "discrimin", "explan", "inflamm",
                "respir", "circul", "excret", "secret",
                "audit", "gust", "olfact"):
            return False
        if base.endswith("itory") and base[:-5] in (
                "suppos", "trans", "expos", "audit"):
            return False
        if base.endswith("eria") and base[:-4] in (
                "bact", "diphth", "hyst", "wist", "glic"):
            return False
        if base.endswith("itage") and base[:-5] in (
                "her",):
            return False
        if base.endswith("uary") and base[:-4] in (
                "est", "tribut"):
            return False
        return True
    # Latinate institution suffix class (B2-R33):
    # numbered -ate / -ture / -ery / -ary / -ory
    # derivation defaults to institution (vicariate2 /
    # nunciature2 / chancery2 kin); a pass needs positive
    # concrete / abstract evidence -- descriptive concept
    # or qualifier base (chocolate2 / history2 /
    # dictionary2 kin), concrete -ture derivation shape
    # (furniture2 / architecture2 / nature2 kin), or
    # abstract / object -ery shape (cutlery2 / pottery2
    # kin). No venue stem table carries this judgment.
    if len(base) >= 6 and base.endswith(
            ("ate", "ture", "ery", "ary", "ory")):
        if base in _DESCRIPTIVE_CONCEPTS \
                or base in _DESCRIPTIVE_QUALIFIERS:
            pass
        elif base.endswith("ture") and (
                base.endswith(
                    ("iture", "tecture", "cture", "xture",
                     "sture", "venture", "eature",
                     "erature", "mature", "gature"))
                or len(base) <= 6) \
                and base[:-4] + "t" \
                not in _AUTHORITY_AGENT_STEMS:
            pass
        elif base.endswith("ery") and (
                base.endswith(
                    ("lery", "stery", "very", "bery",
                     "elry", "gery", "sery", "mery"))
                or (base.endswith("tery")
                    and len(base) >= 7)) \
                and not base[:-3].endswith("ll") \
                and base[:-4] + "or" \
                not in _AUTHORITY_AGENT_STEMS:
            pass
        elif base.endswith("ory") and len(base) <= 7 \
                and base[:-3].endswith(("t", "m")) \
                and base[:-3] not in _AUTHORITY_AGENT_STEMS:
            pass
        elif base.endswith("ate") and base.endswith(
                ("colate", "state", "ndate", "pdate",
                 "duate", "curate", "licate", "parate",
                 "derate", "reate", "trate", "ntate",
                 "rogate", "libate", "ostate")):
            # descriptive -ate derivation (estate /
            # mandate / graduate / magistrate kin);
            # institution -ate (vicariate / senate /
            # consulate kin) carries no such shape
            pass
        elif base.endswith("orate") and \
                _agent_pass_evidence(base[:-3]):
            # degree -orate over a craft agent stem
            # (doctorate kin); authority -orate
            # (directorate kin) carries no craft pass
            pass
        else:
            return True
    for head, prefixes in (
            ("house", _VENUE_HOUSE_PREFIXES),
            ("hall", _VENUE_HALL_PREFIXES),
            ("yard", _VENUE_YARD_PREFIXES)):
        if base.endswith(head) and len(base) > len(head) + 2:
            prefix = base[:-len(head)]
            if prefix in prefixes:
                return True
            # assembly compound grammar (B2-R32): a
            # gerund assembly / function prefix
            # (meetinghouse / countinghouse /
            # clearinghouse kin), an organization-base
            # prefix (councilhouse kin), or an assembly
            # noun prefix (chapterhouse / assemblyhouse
            # kin) is an institution compound; a concrete
            # dwelling / nature / animal prefix is a
            # concrete numbered label (treehouse /
            # henhouse / bunkhouse / dwellinghouse kin)
            if prefix.endswith("ing") and len(prefix) >= 6 \
                    and prefix not in (
                    "dwelling", "living", "sleeping"):
                return True
            if head in ("house", "hall") and (
                    prefix in _ORG_NUMBERED_BASES
                    or prefix in ("chapter", "assembly",
                                  "guild", "lodge")):
                return True
            for inst in ("chapter", "assembly", "guild",
                         "lodge", "meeting", "counting",
                         "clearing"):
                if prefix.endswith(inst) \
                        and len(prefix) > len(inst) + 2 \
                        and _word_form(prefix[:-len(inst)]):
                    return True
            # fused qualifier + institution compound
            # (teamcourthouse kin): the institution
            # prefix is the compound's own modifier
            for inst in prefixes:
                if prefix.endswith(inst) \
                        and len(prefix) > len(inst) + 2 \
                        and _word_form(prefix[:-len(inst)]):
                    return True
            if head in ("house", "hall"):
                # derivation default institution (B2-R34/R35):
                # -house / -hall compound refuses unless
                # the modifier carries concrete dwelling /
                # nature / animal / place evidence
                # (treehouse / henhouse / bunkhouse /
                # dwellinghouse kin); production, event,
                # function and assembly modifiers carry no
                # such evidence (smokehouse / bakehouse /
                # exhibitionhall kin)
                if prefix in ("tree", "bird", "doll", "dog",
                              "green", "farm", "town", "pent",
                              "boat", "play", "hen", "bunk",
                              "out", "dwelling", "lake",
                              "beach", "cat", "living",
                              "sleeping") \
                        or prefix in _VENUE_CONCRETE_EVIDENCE:
                    return False
                return True
    # fused qualifier + venue head (teamkindergarten kin)
    for venue in _VENUE_HEADS:
        if base.endswith(venue) and len(base) > len(venue) + 2 \
                and _word_form(base[:-len(venue)]):
            return True
    if base.endswith(_VENUE_SUFFIXES) and len(base) >= 9:
        return True
    # fused qualifier + venue derivation (teampriory2 /
    # teamobservatory2 kin): strip a word-form qualifier
    # and judge the venue remainder by the same grammar
    for cut in range(4, len(base) - 5):
        if _word_form(base[:cut]) \
                and _venue_numbered(base[cut:]):
            return True
    return False


# Relation / legal / organization-member role heads:
# bare relation nouns defined by a relation to another
# party, a legal status, or an organization (landlord /
# plaintiff / witness / suspect / inmate / intern /
# apprentice / umpire / inspector / officer / corporal /
# sergeant kin and their class siblings). A skill
# occupation (teacher / painter / surgeon kin) is not a
# relation head and passes on craft evidence.
# Office incumbents are judged by derivation, not a member
# table (B2/B-TEST-R37): -arch ruler, -mistress / -ess office,
# authority agent -er/-or/-ent, -ar / -ate institutional stems,
# plural normalization over the singular verdict, and the
# unknown-bare-head default in _credential_head for bare office
# titles with no descriptive derivation (dean / mufti kin).
_RELATION_HEADS = {
    "landlord", "plaintiff", "witness", "suspect",
    "inmate", "intern", "apprentice", "umpire",
    "inspector", "officer", "corporal", "sergeant",
    "heir", "ward", "student", "recruit",
    "cadet", "rookie", "subordinate", "colleague",
    "host", "rival", "ally", "spouse", "widow", "orphan",
    "accused", "convict", "criminal", "felon", "thief",
    "burglar", "associate", "affiliate", "boss",
    "private", "bailiff", "novice", "accomplice",
    "squire", "appellee", "vandal", "pickpocket",
    "extern", "governess", "referee",
    # bare judicial / clergy / custodial office heads
    # (B2-R35): the bare head itself is an authority
    # subject (judge / warden / bishop kin), judged as
    # an office semantic class, not -ar / -ate stems;
    # a skill occupation (teacher / painter kin) and
    # royalty / descriptive role labels (king / knight
    # kin) carry no office evidence and pass
    "judge", "justice", "warden", "vicar", "prefect",
    "bailie", "custodian", "legate", "marshal",
    "bishop", "priest", "rabbi", "imam", "deacon",
    "elder", "pope", "cardinal", "archbishop",
    "archdeacon", "abbot", "abbess", "chaplain",
    "curate", "rector", "canon", "parson", "minister",
    "monk", "nun", "viceroy", "monarch",
    "sultan", "evangelist", "theologian",
    "acolyte", "sacristan", "muezzin",
    # Bare institutional office incumbents with no
    # derivational morphology (B2-R38): diplomatic /
    # academic / ecclesiastical / municipal office titles
    # are a closed incumbent class (envoy / consul / dean /
    # provost kin, standard English office-title lexicon);
    # a -y / -i / -e ending is not descriptive evidence
    # over an office head, and royalty / skill-occupation
    # labels (duke / teacher kin) carry no office evidence.
    "envoy", "consul", "diplomat", "attache", "ambassador",
    "dean", "provost", "beadle", "sexton", "doge", "mufti",
    "chancellor", "mayor", "governor", "senator",
    "legislator", "councilor", "councillor", "principal",
    "superintendent", "comptroller",
    # religious / diplomatic / regency incumbents, same
    # closed office-title class (caliph / nuncio /
    # vicereine kin); royalty labels (duke / earl / baron
    # kin) remain descriptive baseline
    "caliph", "emir", "sheikh", "sheik", "ayatollah", "khan",
    "mullah", "lama", "nuncio", "internuncio",
    "vicereine", "regent", "admiral", "commodore",
    "midshipman", "boatswain", "tribunal",
    # naval / command office incumbent, same closed
    # office-title class as admiral / commodore
    # (captain kin, B2-R41); skill-occupation and
    # royalty labels still pass
    "captain",
    # betrothal kinship role, same relation class as
    # spouse / widow (fiance / fiancee kin, B2-R41)
    "fiance", "fiancee", "parole",
}
# Authority agent stems: the -er / -or derivation of an
# authority / operation stem is an organization role
# (inspector / officer / supervisor / director kin),
# judged with the same verdict as its gerund
# (inspecting / officing kin); a craft agent stem
# (teach- / paint- kin) passes on craft evidence.
_AUTHORITY_AGENT_STEMS = {
    "inspect", "office", "supervis", "direct", "govern",
    "senat", "ambass", "ambassad", "administrat", "operat",
    "moderat", "audit", "execut", "prosecut", "solicit",
    "credit", "debt", "guarant", "grant", "less",
    "don", "spons", "ment", "predecess", "success",
    "ancest", "descend", "prefect", "legislat",
    "judicat", "chancell", "rect",
}


def _court_venue(head: str) -> bool:
    """Modifier + court authority venue (B2-R41): the
    court head binds whatever modifier precedes it
    unless the modifier carries positive descriptive
    evidence (sport / activity, food, architectural or
    surface field). Possessive-plural modifiers
    (magistratescourt kin) judge on their singular."""
    if not head.endswith("court") or len(head) <= 5:
        return False
    prefix = head[:-5]
    if prefix.endswith("court"):
        return True
    candidates = {prefix}
    candidates.update(_singular_candidates(prefix))
    for cand in candidates:
        if cand in _ACTIVITY_CONCEPTS \
                or cand in _FOOD_FIELD_CONCEPTS \
                or cand in ("food", "fore", "inner",
                            "outer", "sand", "clay",
                            "grass", "hard", "sport",
                            "sports", "ball") \
                or (cand.endswith("ball")
                    and _word_form(cand)):
            return False
    return len(prefix) >= 3 and any(c in "aeiouy"
                                     for c in prefix) \
        and (_word_form(prefix) or any(
            _word_form(c) for c in candidates))


@lru_cache(maxsize=16384)
def _relation_role(head: str) -> bool:
    """Relation / legal / organization-member role
    derivation (B2-R31), judged before craft pass
    evidence so an authority role never passes on an
    occupation concept: -lord compound, -mate relation
    compound, legal-party suffix (-iff / person -ice /
    person -ire / person -ness), rank compound,
    authority agent derivation, bare relation head, and
    a fused qualifier over any of them (teamlandlord
    kin)."""
    if head in _RELATION_HEADS:
        return True
    # office derivation (B2-R37): -arch ruler (patriarch /
    # matriarch / oligarch kin; research / overarch are
    # descriptive prefix derivations), -mistress office
    # (headmistress kin), -ess office over a non-activity
    # stem (priestess / mayoress kin; actress / waitress /
    # seamstress pass on activity stem, princess / duchess
    # on descriptive field)
    if head.endswith("arch") \
            and head not in _DESCRIPTIVE_CONCEPTS \
            and not head.startswith(("re", "over", "counter")) \
            and ((len(head) >= 7 and _word_form(head[:-4])
                  and head[:-4] not in ("ter", "era", "rar"))
                 or head[:-4] in ("ex", "ep")):
        return True
    if head.endswith("mistress"):
        return True
    if head.endswith("ess") and len(head) >= 7 \
            and head not in _DESCRIPTIVE_CONCEPTS \
            and _word_form(head[:-3]):
        stem = head[:-3]
        variants = set(_stem_variants(stem)) | {stem}
        if head.endswith("stress"):
            variants.add(head[:-6])
        if head.endswith("ress"):
            variants.add(head[:-4])
        if len(stem) >= 3 and stem.endswith("r"):
            variants.add(stem[:-1] + "er")
        # royalty -ess (countess / baroness / empress /
        # duchess / princess / marchioness kin) is the
        # descriptive royalty baseline, consistent with
        # duke / earl / baron; animal-female -ess
        # (lioness / tigress kin) is an ordinary noun.
        # Office -ess over a non-activity stem (priestess /
        # mayoress kin) still refuses below.
        if variants & {"count", "baron", "duch", "princ",
                       "empr", "emperor", "duke", "earl",
                       "marchion", "viscount", "king",
                       "queen"}:
            return False
        if variants & _ANIMAL_CONCEPTS:
            return False
        if not variants & (_ACTIVITY_ROOTS
                           | _GERUND_ACTIVITY_ROOTS
                           | _EVENT_CONCEPTS
                           | _ACTIVITY_CONCEPTS):
            return True
    # plural normalization: plural inherits singular verdict
    for singular in _singular_candidates(head):
        if _relation_role(singular):
            return True
    # kinship derivation (B2-R32): step- / grand- /
    # half- / great- / god- prefix over a kin head
    # (stepson / granddaughter / halfsister /
    # greatgrandmother / godson kin), bare extended-kin
    # heads (nephew / niece / cousin / sibling kin),
    # and -friend relation compounds (boyfriend /
    # girlfriend / bestfriend kin, like -mate). Immediate
    # family labels (mother / father / son / daughter /
    # brother / sister / husband / wife kin) are the
    # descriptive baseline and pass.
    for prefix in ("step", "grand", "half", "great",
                   "god", "foster", "adoptive"):
        if head.startswith(prefix) and len(head) > len(prefix):
            rest = head[len(prefix):]
            if rest in ("son", "daughter", "mother",
                        "father", "brother", "sister",
                        "parent", "child", "uncle", "aunt",
                        "nephew", "niece", "cousin") \
                    or _relation_role(rest):
                return True
    if head in ("nephew", "niece", "cousin", "sibling"):
        return True
    # wedding-role compound derivation (B2-R34):
    # bride / groom / flower / ring modifier over a
    # person tail (bridesmaid / groomsman / flowergirl /
    # ringbearer kin), maid-of-honor fused form included
    if head in ("bridesmaid", "groomsman", "flowergirl",
                "flowerboy", "ringbearer", "maidofhonor",
                "bestman", "bridesman", "groomswoman",
                "pageboy"):
        return True
    for mod in ("bride", "brides", "groom", "grooms",
                "flower", "ring"):
        if head.startswith(mod) and head[len(mod):] in (
                "maid", "man", "woman", "girl", "boy",
                "bearer"):
            return True
    # duty derivation defaults (B2-R34): -iff legal /
    # duty suffix (sheriff kin, no exclusion), -ar over
    # an institutional register stem (registrar /
    # bursar / commissar kin), -ate over an authority
    # stem (magistrate kin; descriptive -ate passes in
    # venue grammar), -stable duty compound (constable
    # kin; ordinary -able adjectives pass)
    if head.endswith("iff") and len(head) >= 6:
        return True
    if head.endswith("ar") and head[:-2] in (
            "registr", "burs", "commiss"):
        return True
    if head.endswith("ate") and head[:-3] in (
            "magistr", "potent"):
        return True
    if head.endswith("stable") and len(head) >= 9 \
            and _word_form(head[:-6]):
        return True
    # sub- prefix transparency over a legal-subject
    # -ee / -or derivation (sublessee kin): the prefixed
    # form inherits the base verdict
    # prefix transparency (B2-R35): co- / sub- /
    # counter- over a relation / legal-subject head
    # inherits the base verdict whatever its tail
    # (coheir / cohost / sublessee kin); a craft
    # occupation base (copilot kin) carries no relation
    # derivation and passes
    for prefix in ("sub", "counter", "vice", "co"):
        if head.startswith(prefix) \
                and len(head) > len(prefix) + 2:
            rest = head[len(prefix):]
            if prefix == "co" and head.startswith("counter") \
                    and rest.endswith("arch"):
                continue
            if _relation_role(rest):
                return True
            if rest.endswith("s") \
                    and _relation_role(rest[:-1]):
                return True
            if rest.endswith("ee") \
                    and not _ee_descriptive(rest):
                return True
    # ex- spouse and -inlaw kinship compounds
    # (exwife / exhusband / soninlaw / motherinlaw kin)
    if head.startswith("ex") and head[2:] in (
            "wife", "husband", "spouse", "partner",
            "fiance", "fiancee"):
        return True
    if head.endswith("inlaw") and len(head) > 7 \
            and head[:-5] in ("son", "daughter", "mother",
                              "father", "brother",
                              "sister", "parent", "child"):
        return True
    if head.endswith("friend") and len(head) > 8 \
            and _word_form(head[:-6]):
        return True
    # legal-subject derivation (B2-R32): -ee / -or over
    # an access-domain verb stem (transferee /
    # transferor / assignor kin), fused qualifier
    # included (teamtransferee kin); descriptive -ee
    # (coffee / committee / marquee kin) carries no
    # such stem and passes in _ee_descriptive
    for suffix in ("ee", "or"):
        if head.endswith(suffix) and len(head) > len(suffix) + 3:
            stem = head[:-len(suffix)]
            if stem in _ACCESS_DOMAIN_STEMS \
                    or (suffix == "ee"
                        and stem in _SUBJECT_EE_STEMS):
                return True
            for cut in range(3, len(stem) - 3):
                if stem[cut:] in _ACCESS_DOMAIN_STEMS \
                        and _word_form(stem[:cut]):
                    return True
    for tail in ("woman", "person", "man"):
        if head.endswith(tail) and len(head) > len(tail) + 2:
            if tail != "woman" and _agent_pass_evidence(head):
                return False
            if tail == "woman":
                if head[:-5] in ("spider", "bat", "super",
                                 "wonder", "cat"):
                    # fantasy character label (spiderwoman
                    # kin), not an office/occupation head
                    return False
                # -woman compound is a person/office head
                # (chairwoman / policewoman / firewoman
                # kin, B2-R40): refuses bound to a value
                # whatever the modifier; occupation -men
                # plural baseline is judged on its singular
                return True
            for cut in range(3, len(head) - len(tail) - 2):
                rest = head[cut:]
                if rest.endswith(tail) \
                        and _agent_pass_evidence(rest) \
                        and _word_form(head[:cut]):
                    return False
            return True
    if head.endswith("lord") and len(head) > 6 \
            and _word_form(head[:-4]):
        return True
    if head.endswith("mate") and len(head) > 6 \
            and head[:-4] != "check" \
            and _word_form(head[:-4]):
        return True
    if head.endswith("ice") and head[:-3] in (
            "apprent", "nov", "accompl"):
        return True
    if head.endswith("ire") and head[:-3] in (
            "ump", "squ"):
        return True
    if head.endswith("ness") and head[:-4] in (
            "wit", "govern"):
        return True
    if head.endswith(("sergeant", "corporal")) \
            and len(head) > 8:
        return True
    for suffix in ("er", "or"):
        if head.endswith(suffix) and len(head) > len(suffix) + 3:
            stem = head[:-len(suffix)]
            if stem in _AUTHORITY_AGENT_STEMS \
                    or stem + "e" in _AUTHORITY_AGENT_STEMS:
                return True
    # -ariat organization derivation (secretariat kin,
    # B2-R42): the office-body suffix over a subject /
    # administration stem; ordinary -at nouns pass
    if head.endswith("ariat") and head[:-5] in (
            "secret", "commiss", "prolet", "not"):
        return True
    # court+room / court+martial venue derivation
    # (courtroom / courtmartial kin, B2-R42): court as
    # modifier binds the venue head, same class as
    # modifier+court and courthouse
    if head.startswith("court") and head[5:] in (
            "room", "martial", "rooms"):
        return True
    # presiding-officer chair base under vice- / co-
    # transparency (vicechair / cochair kin, B2-R42);
    # bare chair is furniture and passes
    if head in ("vicechair", "cochair", "vicechairs",
                "cochairs"):
        return True
    # counterparty finance subject (B2-R42): counter-
    # over the legal-party base; bare party is an event
    if head in ("counterparty", "counterparties"):
        return True
    # court authority venue derivation (B2-R40/R41):
    # a modifier + court compound is an authority venue
    # by derivation class, complete over the court-class
    # taxonomy (supreme / superior / municipal / probate
    # / chancery / sessions / magistrates kin, possessive
    # plural included) -- no modifier enumeration is
    # consulted. Only positive descriptive evidence
    # passes it: a sport / activity modifier (tennis /
    # basketball / squash kin), a food modifier
    # (foodcourt kin), or an architectural / surface
    # modifier (forecourt / claycourt kin).
    if _court_venue(head):
        return True
    # fused qualifier + relation head (teamlandlord /
    # teaminspector kin): the relation head binds
    # whatever qualifier precedes it
    for role in _RELATION_HEADS:
        if head.endswith(role) and len(head) > len(role) + 2 \
                and _word_form(head[:-len(role)]):
            return True
    # fused qualifier + relation derivation (B2-R33):
    # any word-form qualifier over a relation head binds
    # the same head (teamgodchild / teamfosterchild /
    # teamstepson kin); the qualifier side is never
    # enumerated, the head side judges by this same
    # grammar recursively. Immediate-family heads carry
    # no relation derivation and pass (grandma kin).
    for cut in range(4, len(head) - 3):
        # descriptive arch compound (counterarch kin) does
        # not decompose into a ruler suffix fragment
        if head.startswith(("counter", "over", "re")) \
                and head[cut:].endswith("arch"):
            continue
        # court venue judges the whole head only
        # (B2-R41): a descriptive sport compound
        # (basketballcourt kin) does not decompose
        # into a fragment modifier + court; a fused
        # qualifier over a court venue still refuses
        # whole-head (teamsuperiorcourt kin)
        if head[cut:].endswith("court"):
            continue
        if _word_form(head[:cut]) \
                and _relation_role(head[cut:]):
            return True
    return False


# Powered bare-device heads: the head itself names a
# powered appliance with no agent derivation (kettle /
# vacuum kin); a manual household object (hammer /
# ladder / lamp kin) passes. Compound powered heads
# (-washer / -dryer / -cleaner kin) refuse by the same
# head class; -er device derivations refuse through the
# agent / instrument default.
_POWERED_HEADS = {
    "kettle", "vacuum", "iron", "fan", "drone",
}
_POWERED_COMPOUND_HEADS = (
    "washer", "dryer", "cleaner", "sweeper", "mower",
    "blender",
    "blower", "trimmer", "shaver", "kettle", "vacuum",
    "iron", "fan", "drone",
)
@lru_cache(maxsize=16384)
def _powered_device(head: str) -> bool:
    """Powered bare-device head exact or compounded
    (B2-R31): kettle / vacuum / iron / fan / drone and
    powered compound heads (vacuumcleaner / ceilingfan /
    steamiron kin). A material compound (castiron kin)
    and a manual object pass."""
    if head in _POWERED_HEADS:
        return True
    # powered compound-head derivation (B2-R32):
    # electronic -scope instrument (oscilloscope /
    # spectroscope / fluoroscope kin; optical telescope
    # / microscope / periscope and descriptive
    # kaleidoscope / horoscope pass), -gun powered
    # compound (heatgun / gluegun / nailgun kin; water /
    # toy gun passes), -saw powered compound (chainsaw /
    # bandsaw / tablesaw kin; manual hacksaw / handsaw,
    # jigsaw puzzle and seesaw pass), food-appliance
    # -maker compound (breadmaker / coffeemaker /
    # icemaker kin; craft shoemaker / watchmaker /
    # candymaker passes). A fused qualifier binds the
    # same head (teamheatgun kin).
    if head.endswith("scope") and len(head) >= 8:
        prefix = head[:-5]
        # instrument -scope default; optical /
        # descriptive scope passes (telescope /
        # microscope / periscope / kaleidoscope /
        # horoscope kin); medical instrument -scope
        # (stethoscope / otoscope kin) refuses
        if prefix not in ("tele", "micro", "peri",
                          "kaleido", "horo") \
                and not prefix.endswith(
                    ("telescope", "microscope")) \
                and _word_form(prefix):
            return True
    if head.endswith("gun") and len(head) > 5:
        prefix = head[:-3]
        if prefix not in ("water", "toy") \
                and not prefix.endswith(("water", "toy")) \
                and _word_form(prefix):
            return True
    if head.endswith("saw") and len(head) > 5:
        # powered -saw (B2-R35): a mechanism / drive
        # modifier is powered evidence (tracksaw /
        # polesaw / chainsaw kin); a manual action /
        # material / form modifier is the manual baseline
        # (hacksaw / bonesaw / framesaw kin) and needs
        # no list. The mechanism class is a semantic
        # field, judged with fused qualifiers.
        prefix = head[:-3]
        mechanism = {
            "track", "pole", "rail", "arm", "wheel",
            "guide", "belt", "disc", "disk", "pendulum",
            "pivot", "swing", "chain", "band", "table",
            "jig", "tile", "scroll", "chop", "sabre",
            "saber", "radial", "compound", "sliding",
            "cordless", "battery", "motor", "power",
            "electric", "circular", "miter", "wire",
        }
        if prefix in mechanism \
                or _energy_drive_evidence(prefix) \
                or any(prefix.endswith(mod)
                       and _word_form(prefix[:-len(mod)])
                       for mod in mechanism) \
                or prefix in _BARE_DEVICE_HEADS \
                or prefix.endswith("less") \
                or (prefix.endswith("ing")
                    and len(prefix) >= 9):
            return True
    if head.endswith(("driver", "wrench")) and len(head) > 8:
        # mechanism device compound (impactdriver /
        # hammerdriver / rotarydriver / impactwrench kin):
        # a mechanism / drive modifier over the driver /
        # wrench head is a powered device, never a craft
        # occupation compound. An occupation modifier
        # (busdriver / taxidriver kin) and the manual
        # screwdriver baseline carry no mechanism evidence
        # and pass on occupation / ordinary evidence.
        tail = "driver" if head.endswith("driver") else "wrench"
        prefix = head[:-len(tail)]
        mechanism = {
            "impact", "hammer", "rotary", "torque",
            "pneumatic", "hydraulic", "cordless", "battery",
            "electric", "power", "brushless", "percussive",
            "reciprocating", "oscillating", "demolition",
            "motor", "turbo", "air", "gas", "diesel",
        }
        if prefix in mechanism \
                or _energy_drive_evidence(prefix) \
                or any(prefix.endswith(mod)
                       and _word_form(prefix[:-len(mod)])
                       for mod in mechanism):
            return True
    if head.endswith("drill") and len(head) > 8:
        prefix = head[:-5]
        if prefix not in ("hand", "manual", "eggbeater") \
                and _word_form(prefix):
            return True
    if head.endswith("maker") and len(head) > 7:
        # -maker device default (B2-R33): a maker compound
        # is a powered appliance unless the modifier
        # carries craft evidence -- activity-root craft
        # (dress / watch kin), descriptive object /
        # material concept (candle / clock / basket kin),
        # or the named craft-object baseline (shoe /
        # glove / hat / toy / wine kin). Food / product
        # modifiers (soup / sandwich / pizza kin) carry
        # no craft evidence and refuse by default; no
        # food table is consulted. A fused qualifier
        # over a maker head judges on the same modifier.
        prefix = head[:-5]
        craft = prefix in _ACTIVITY_ROOTS \
            or (len(prefix) <= 3 and _word_form(prefix)
                and prefix not in _FOOD_CONCEPTS
                and prefix not in _ACCESS_ROOTS
                and prefix not in _CORE_SUBJECTS) \
            or prefix in ("shoe", "glove", "hat", "toy",
                          "wine", "cheese", "candy",
                          "print", "lace", "rope", "tent",
                          "doll", "boot", "map", "model",
                          "furniture") \
            or prefix in _DESCRIPTIVE_QUALIFIERS \
            or (prefix in _DESCRIPTIVE_CONCEPTS
                and prefix not in _FOOD_CONCEPTS)
        if not craft:
            for cut in range(3, len(prefix) - 3):
                inner = prefix[cut:]
                if prefix[:cut] in (
                        "team", "group", "club",
                        "family", "office", "school",
                        "church", "company", "home",
                        "house") and (
                        inner in _ACTIVITY_ROOTS
                        or inner in ("shoe", "glove", "hat",
                                     "toy", "wine",
                                     "cheese", "candy")
                        or (inner in _DESCRIPTIVE_CONCEPTS
                            and inner not in _FOOD_CONCEPTS)):
                    craft = True
                    break
        if not craft:
            return True
    for suffix in _POWERED_COMPOUND_HEADS:
        if head.endswith(suffix) \
                and len(head) > len(suffix) + 2:
            prefix = head[:-len(suffix)]
            if head == "castiron":
                continue
            if suffix == "blower" \
                    and head[:-2] in _GERUND_ACTIVITY_ROOTS:
                continue
            if _word_form(prefix) or prefix in (
                    "ceiling", "electric", "exhaust", "box",
                    "desk", "tower", "steam", "flat",
                    "waffle", "soldering", "vacuum",
                    "dish", "clothes", "hair", "leaf",
                    "snow", "lawn", "hedge", "beard",
                    "electric", "power"):
                return True
    return False


# Activity derivation grammar (B4-R31): leisure and
# home-repair gerund stem classes. The stem names a
# physical / leisure activity (juggl- / forag- / bird- /
# wir- / plumb- / til- kin); derivations are generated
# (gerund, every derivational prefix, agent -er), never
# listed as surface gerunds in _ACTIVITY_ROOTS. An
# operation / security / system stem carries no such
# evidence and refuses by the gerund default.
# Agent activity stems: leisure / leisure-event agent
# derivation only (juggler / sunbather kin); a repair
# stem under -er is a device agent (grinder / dryer
# kin) and refuses, while its gerund passes above.
_AGENT_ACTIVITY_STEMS = {
    "juggl", "juggle", "forag", "forage", "bird",
    "clam", "crab", "shell", "oyster", "shrimp",
    "antiqu", "antique", "thrift", "orienteer",
    "spelunk", "canyon", "cav", "cave", "mudlark",
    "blackberry", "berry", "mushroom", "beachcomb",
    "stargaz", "birdwatch", "kayak", "snorkel",
    "boulder", "raft", "canoe", "paddle", "geo",
    "tide", "rock", "kite", "roller", "metal",
    "magnet", "letter", "moon", "star",
    "beach", "snow", "skate", "trail", "mud",
    "sunbath", "picnick", "picnic", "barbecu",
    "barbecue", "frolick", "balloon", "paraglid",
    "hangglid", "snowsho", "snowshoe", "applepick",
    "flowerpick",
}
_LEISURE_STEMS = {
    "juggl", "juggle", "forag", "forage", "bird",
    "clam", "crab", "shell", "oyster", "shrimp",
    "antiqu", "antique", "thrift", "orienteer",
    "spelunk", "canyon", "cav", "cave", "mudlark",
    "blackberry", "berry", "mushroom", "beachcomb",
    "stargaz", "birdwatch", "kayak", "snorkel",
    "boulder", "raft", "canoe", "paddle", "geo",
    "tide", "rock", "kite", "roller", "metal",
    "magnet", "letter", "moon", "star",
    "beach", "snow", "skate", "trail", "mud",
    "applepick", "balloon", "barbecu", "barbecue", "bricklay", "buff", "burnish", "caulk", "clog", "compost", "concret", "darn", "deck", "drain", "dry", "drywall", "fil", "file", "finish", "fix", "floor", "flowerpick", "flush", "fram", "frame", "frolick", "glamp", "glaz", "greas", "grease", "grind", "grout", "gutter", "hangglid", "harvest", "hem", "herd", "hon", "hone", "insulat", "lacquer", "landscap", "landscape", "launder", "lubricat", "lubricate", "mend", "milk", "mulch", "oil", "panel", "paraglid", "patch", "pav", "pave", "picnic", "picnick", "pip", "pipe", "plaster", "plumb", "plung", "plunge", "point", "prun", "prune", "rasp", "redecorat", "refinish", "refloor", "refurbish", "regrout", "remodel", "repaint", "repip", "replaster", "replumb", "repoint", "reroof", "reshingl", "restain", "restor", "restore", "resurfac", "retil", "reupholster", "rewir", "roof", "sand", "scour", "sharpen", "shear", "shingl", "shingle", "sid", "snowsho", "snowshoe", "spackl", "spackle", "stain", "stitch", "strop", "stucco", "sunbath", "surfac", "surface", "til", "tile", "trim", "upholster", "vacuum", "varnish", "wallpaper", "wash", "water", "wax", "weatherstrip", "weed", "whet", "wir", "wire",
}
# Compound activity tails: a leisure compound gerund is
# a descriptive modifier over an activity tail
# (paddleboarding / tidepooling / geocaching kin); an
# operation compound (lockpicking kin) carries an
# access modifier and refuses in the guard.
_ACTIVITY_TAILS = (
    "boarding", "pooling", "caching", "watching",
    "gazing", "combing", "fishing", "hunting",
    "camping", "hiking", "climbing", "swimming",
    "running", "cycling", "jogging", "skating",
    "surfing", "sailing", "rowing", "skiing",
    "diving", "boxing", "gardening", "shopping",
    "traveling", "tracking", "making", "working",
    "blowing", "telling", "dreaming", "dancing",
    "singing", "painting", "drawing", "reading",
    "writing", "knitting", "quilting", "dining",
    "sewing", "gaming", "baking", "flying",
    "blading", "detecting", "larking", "berrying",
    "riding", "biking", "jumping", "lining",
)


@lru_cache(maxsize=16384)
def _activity_grammar(head: str) -> bool:
    """Generative activity evidence (B4-R31): leisure /
    home-repair gerund stem, leisure compound tail
    behind a descriptive modifier, or a derivational
    prefix over either (rewiring inherits wiring,
    replumbing inherits plumbing). Whole-word activity
    evidence (repairing) is judged in _activity_evidence
    before prefix stripping, so re- + pairing is never
    misread."""
    if not head.endswith("ing") or len(head) < 6:
        return False
    stems = _gerund_stems(head)
    if stems & _LEISURE_STEMS:
        return True
    if stems & _LEISURE_STEMS:
        # welding / soldering are established operation
        # gerunds (metal joining), not home-repair pass
        if stems & {"weld", "solder"}:
            return False
        return True
    # compound activity tail derivation (B4-R35): a
    # descriptive modifier over an activity gerund tail
    # whose stem is a leisure activity root
    # (snowkiting / trailriding / paddleboarding kin)
    # passes generatively; a security modifier over
    # the same tail refuses in _security_gerund_modifier
    for cut in range(3, len(head) - 5):
        prefix, tail = head[:cut], head[cut:]
        if not tail.endswith("ing") or len(tail) < 6:
            continue
        if not _gerund_stems(tail) & (
                _ACTIVITY_ROOTS | _LEISURE_STEMS
                | _AGENT_ACTIVITY_STEMS):
            continue
        if _security_gerund_modifier(prefix, tail):
            continue
        if _word_form(prefix) or prefix in (
                "snow", "land", "water", "power", "sand",
                "surf", "night", "wind", "ice", "wave",
                "beach", "dune", "zip", "wake", "kite"):
            return True
    for tail in _ACTIVITY_TAILS:
        if head.endswith(tail) and len(head) > len(tail) + 2:
            prefix = head[:-len(tail)]
            if _security_gerund_modifier(prefix, tail):
                continue
            if _word_form(prefix):
                return True
    # un- reversal inherits the base activity verdict
    # (unclogging kin); un- over an operation gerund
    # (unfastening / unenciphering kin) refuses.
    if head.startswith("un") and len(head) > 7:
        if _activity_grammar(head[2:]):
            return True
    for rest in _prefix_rests(head):
        if rest.endswith("ing") and len(rest) >= 5 \
                and _activity_grammar(rest):
            return True
    return False


@lru_cache(maxsize=16384)
def _keeper_craft_pass(head: str) -> bool:
    """Keeper / smith craft compound pass (B4-R31): a
    -smith compound is a craft occupation (locksmith /
    blacksmith / goldsmith kin) whatever its modifier;
    a -keeper compound passes only behind a living /
    household descriptive modifier (beekeeper /
    housekeeper kin, with beekeeping / housekeeping
    activity evidence). An access / commerce / org /
    abstract keeper (gatekeeper / shopkeeper /
    bookkeeper / zookeeper kin) is a relation role and
    refuses in the guard."""
    if head.endswith("smith") and len(head) > 7 \
            and head[:-5] not in (
                "key", "code", "token", "secret", "pass",
                "auth", "credential") \
            and _word_form(head[:-5]):
        return True
    if head.endswith("keeper") and len(head) >= 8:
        # living-keeper default (B4-R33): the keeper
        # modifier is an open living / household set
        # (alpaca / ostrich / koi kin) and passes by
        # default; only a subject-class modifier refuses
        # -- access / security / core / subject-qualifier
        # / organization / record-compound / venue
        # modifier (gate / shop / book / zoo kin, the
        # named baseline), or an abstract derivation.
        # No keeper prefix table is consulted.
        prefix = head[:-6]
        if prefix in _ACCESS_ROOTS \
                or prefix in _SECURITY_COMPOUND_PREFIX_SET \
                or prefix in _CORE_SUBJECTS \
                or prefix in _SUBJECT_QUALIFIERS \
                or prefix in _COMPOUND_PREFIXES \
                or prefix in ("zoo", "inn", "grounds", "time",
                          "score", "peace", "record",
                          "stock", "crypt", "flame",
                          "oath", "dragon",
                          "lighthouse", "shop",
                          "store") \
                or prefix.endswith(
                    ("tion", "sion", "ment", "ness",
                     "ity", "ance", "ence")):
            return False
        return _word_form(prefix) or (
            len(prefix) == 2 and prefix.isalpha()
            and any(c in "aeiou" for c in prefix))
    return False


# Abstract-subject stems (B4-R39, B2-R41): closed
# credential / identity / operation / authority stem
# class under an abstract suffix (-tion / -ment /
# -ance / -ence / -ency / -acy / -ity / -ship kin),
# complete by semantic field -- coercive / legal
# process, fiscal process, identity / status, and the
# credential / operation field below. One stem judges
# every suffix form of its derivation; surface names
# are never listed. The suffix alone is ordinary noun
# morphology (pavement / purity / friendship kin pass
# by default); only these stems carry subject
# evidence.
_ABSTRACT_SUBJECT_STEMS = {
    "enroll", "enrol", "deploy", "assign", "manage",
    "govern", "develop", "pay", "employ", "invest",
    "recruit", "retire", "certifica", "certify",
    "subscrip", "subscribe", "subscrib", "member",
    "entitle", "approv", "approve", "compli", "comply",
    "maintain", "owner", "leader", "partner", "persist",
    "registra", "register", "activa", "activate",
    "authentica", "authenticate", "authoriza",
    "authorize", "provision", "revoca", "revoke",
    "issu", "issue", "grant",
    "licens", "license", "permit", "consent", "access",
    "identi", "identity", "securi", "security",
    "authori", "authority", "integri", "integrity",
    "confidentia", "confidentiality", "permiss",
    "permission", "admiss", "admission", "submiss",
    "submission", "transmiss", "transmission",
    "encryp", "encrypt", "decryp", "decrypt",
    "verifica", "verify", "valida", "validate",
    "federa", "federate", "delega", "delegate",
    "impersona", "impersonate", "escala", "escalate",
    "attesta", "attest", "procure", "fulfill", "onboard",
    "offboard", "commission", "deprovision", "rekey",
    "reset", "recover", "pair", "bind", "connect",
    "unlock", "disarm", "trigger", "signing", "session",
    "token", "secret", "credential", "account", "admin",
    "opera", "operate", "supervis", "supervise", "audit",
    "inspect", "direct", "execut", "execute",
    "administra", "administer", "moderat", "moderate",
    "prosecut", "prosecute", "solicit", "credit", "debt",
    "sponsor", "mentor", "representa", "represent",
    "advoca", "advocate", "candida", "candidate",
    "employee", "vendor", "customer", "supplier",
    "visitor", "assistant", "worker", "manager",
    "developer", "author", "editor", "publisher",
    "producer", "merchant", "clear", "insur", "insure",
    "settle", "agree", "steward", "authorship",
    "mainten", "integr", "permis", "admis", "submis",
    "transmis", "ident", "secur", "author",
    "confidential", "availabil", "availability",
    "nova", "novate", "notariza", "notarize", "legaliza",
    "legalize", "apostille", "endorse", "ratifica",
    "ratify", "redemp", "redeem", "identifica",
    "identify", "negotia",
    "negotiate", "obfusca", "obfuscate", "tokeniza",
    "anonymiza", "pseudonymiza", "randomiza",
    "deriva", "derive", "genera", "generate",
    "aggrega", "aggregate", "distribu", "distribute",
    "induc", "induct", "irriga", "irrigate",
    "audi", "audience", "asser", "assert", "ledv",
    # coercive / legal process field (detention /
    # expulsion / indictment / impeachment kin): the
    # authority-operation class complete by process,
    # not by surface name
    "deten", "detain", "expul", "expel", "deporta",
    "deport", "incarcera", "incarcerate", "indict",
    "convic", "convict", "surveill", "surveil",
    "allegi", "obedi", "disobedi", "confine", "confin",
    "punish", "enlist", "conscrip", "conscript",
    "extradi", "extradite", "interroga", "interrogate",
    "confisca", "confiscate", "impeach", "deposi",
    "depose", "imprison", "banish", "arrest",
    "apprehen", "adjudica", "adjudicate", "arbitra",
    "arbitrate", "litiga", "litigate", "legisla",
    "legislate", "regula", "regulate", "enforce",
    "censur", "censor", "persecu", "persecute",
    "oppress", "oppres", "suppress", "suppres",
    "repress", "repres", "proba", "probate",
    "investiga", "investigate", "inheri", "inherit",
    "remitt", "remit", "assur", "assure",
    "independ", "resid", "reside", "bail",
    # fiscal process field (disbursement / allotment /
    # taxation / appropriation kin)
    "disburse", "disburs", "allot", "taxa", "tax",
    "appropria", "appropriate", "alloca", "allocate",
    "reimburse", "reimburs", "compensa", "compensate",
    "remunera", "remunerate",
    # identity / status field (citizenship /
    # guardianship / liability / immunity /
    # eligibility kin): person and status stems under
    # -ship / -ity / -ency
    "guardian", "citizen", "trustee", "liabil",
    "liable", "immun", "immune", "eligibil",
    "eligible", "ineligibil", "sovereign", "legitim",
    "authentic", "national", "naturaliza",
    "naturalize", "immigr", "immigra", "immigrate",
    "emigr", "emigra", "emigrate", "residen",
    "presiden", "presid", "president", "warden",
    "apprentice", "ward", "heir", "suprem",
    "diplom", "bureaucr",
    # legal-status / fiscal-status field (eviction /
    # bankruptcy / custody / indemnity kin)
    "evic", "evict", "foreclos", "bankrupt", "bankruptc",
    "insolv", "solv", "indemn", "amnest", "clem", "leni",
    "accountabil", "transpar", "traceabil", "auditabil",
    "revocabil", "transferabil", "negotiabil",
    "assignabil", "enforceabil", "admissibil", "credibil",
    "patern", "matern", "fratern", "custod", "seiz",
    "forfeit", "disclos", "expendi", "expendit", "proced",
    # authority process field completed by taxonomy
    # (B2-R42): court outcome / coercive order /
    # sovereign act / fiscal levy / office tenure --
    # stems judge every suffix form of the field
    # (acquittal / sequestration / garnishment /
    # injunction / rendition / annexation / enactment /
    # promulgation / ordinance / sanction / penalty /
    # jurisdiction / treaty / mandate / mobilization /
    # culpability / incumbency / regency / lieutenancy
    # kin), not surface names
    "acquit", "acquitt", "sequestra", "sequester",
    "garnish", "injunc", "injunct", "rendi", "render",
    "annexa", "annex", "enact", "promulga", "promulgate",
    "ordin", "sanc", "sanction", "penal", "penalt",
    "jurisdic", "jurisdict", "treat", "mand", "mandat", "mandate",
    "mobiliza", "mobilize", "demobiliza", "demobilize",
    "culpabil", "culpable", "incumb", "incumben",
    "regen", "regenc", "lieutenan", "lieutenant",
    "media", "peti", "rebel", "rebell", "seces", "cens",
    "demo", "cita", "absolu", "absolve", "commuta", "commute",
    "exonera", "exonerate", "disbar", "dissolu", "dissolve",
    "divorc", "election", "elect", "excommunica",
    "inaugura", "inaugurate", "inquest", "judg", "judge",
    "jurisprud", "justiciabil", "lien", "mediation",
    "mediate", "moratori", "pardon", "perjur", "perjury",
    "petition", "plead", "preceden", "precedent",
    "prohibi", "prohibit", "quarantine", "rebellion",
    "recall", "recus", "recuse", "referend", "rehabilita",
    "repeal", "repriev", "reprieve", "restitu", "restitute",
    "secession", "secede", "sentence", "sovereign",
    "suffrag", "suffrage", "tariff", "testimon", "testify",
    "treason", "tribunal", "veto", "writ", "appeal",
    "appella", "appellate", "asylum", "attaind", "censur",
    "citation", "coerc", "coerce", "compul", "compel",
    "contempt", "corona", "coronate", "damag", "damage",
    "declara", "declare", "defama", "defame", "demot",
    "demote", "dismiss", "exile", "fine", "franchis",
    "franchise", "plea", "tria", "trial", "convic",
    "sentenc", "verdic", "oath", "summons", "subpoena",
    "decree", "edict", "embargo", "remand", "levy",
}


def _abstract_subject(head: str) -> bool:
    """Abstract authority / operation derivation
    (B2-R41): an abstract suffix over a subject stem
    refuses; the suffix alone passes by default.
    Regular allomorphs are generated, never listed per
    surface name: -i / -a stem alternation
    (eligibil- / certifica- kin) and the -c + -ence
    alternation (licence -> licens- kin, judged on the
    same stem as licensee; the bare license form
    carries no abstract suffix and stays a recorded
    known limitation). A stem variant that itself
    carries relation / agent evidence (guardian /
    trustee kin under -ship) refuses on that evidence.
    Exact descriptive qualifiers and concepts
    (operation / station kin) exempt."""
    if head in _DESCRIPTIVE_QUALIFIERS \
            or head in _DESCRIPTIVE_CONCEPTS \
            or head in ("rotation", "migration"):
        return False
    if head in (
            "oath", "verdict", "summons", "subpoena",
            "decree", "edict", "embargo", "remand", "levy",
            "treaty", "mandate", "sanction", "penalty",
            "jurisdiction", "ordinance", "writ", "lien",
            "pardon", "veto", "asylum", "contempt",
            "treason", "perjury", "suffrage", "tariff",
        "recall", "repeal", "plea", "trial",
        "sentence", "exile", "franchise",
        "quarantine", "reprieve", "inquest",
        "moratorium", "referendum", "appeal",
        "censure", "damages",
            "recall", "repeal", "plea", "trial",
            "sentence", "exile", "franchise",
            "quarantine", "reprieve", "inquest",
            "moratorium", "referendum", "appeal",
            "censure", "damages"):
        return True
    if len(head) < 6:
        return False
    for suffix in ("tion", "sion", "ment", "ance",
                   "ence", "ency", "acy", "ity",
                   "ship", "ism", "ure", "cy", "al",
                   "ate", "ion", "ium", "ine", "dum",
                   "eal", "ile", "ise", "age", "y"):
        if head.endswith(suffix):
            stem = head[:-len(suffix)]
            variants = {stem, stem + "y"}
            if not stem.endswith("e"):
                variants.add(stem + "e")
            if stem.endswith("i"):
                variants.add(stem[:-1] + "y")
            if stem.endswith("a"):
                variants.add(stem[:-1] + "y")
                variants.add(stem[:-1] + "e")
            if suffix == "ence" and stem.endswith("c"):
                variants.add(stem + "ens")
                variants.add(stem + "ense")
            if suffix in ("al", "ate") and stem not in (
                    "acquitt", "dismiss", "mand", "mandat",
                    "magistr", "potent", "deleg", "advoc", "recus"):
                continue
            if variants & _ABSTRACT_SUBJECT_STEMS \
                    or variants & _ACCESS_DOMAIN_STEMS \
                    or variants & _AUTHORITY_AGENT_STEMS \
                    or variants & _ACCESS_ROOTS \
                    or variants & _RELATION_HEADS:
                return True
            if suffix in ("y", "ure", "cy", "al", "ate",
                          "ion", "ium", "ine", "dum",
                          "eal", "ile", "ise", "age"):
                continue
            if any(_relation_role(v)
                   or _agent_derivation(v)
                   for v in variants if len(v) >= 5):
                return True
    return head in (
        "oath", "verdict", "summons", "subpoena",
        "decree", "edict", "embargo", "remand", "levy",
        "treaty", "mandate", "sanction", "penalty",
        "jurisdiction", "ordinance", "writ", "lien",
        "pardon", "veto", "asylum", "contempt",
        "treason", "perjury", "suffrage", "tariff",
        "recall", "repeal", "plea", "trial",
        "sentence", "exile", "franchise",
        "quarantine", "reprieve", "inquest",
        "moratorium", "referendum", "appeal",
        "censure", "damages",
        "approval", "consent")


@lru_cache(maxsize=16384)
def _credential_head(head: str, tail: str) -> bool:
    """Credential subject guard (B2-R24/R25), judged on
    every qualifier segment, position-independent:
    operation-lifecycle stems, access roots, ops gerunds,
    device-tech shape, and security compounds refuse
    before descriptive word shape can exempt them."""
    if re.search(r"[a-z][0-9][a-z]", head):
        # digit-medial coinage (i3international kin);
        # trailing-digit instances judge below
        return True
    if head in _ACCESS_ROOTS:
        return True
    if head in ("bound",):
        # irregular credential participle (bind kin)
        return True
    if head == "directory" or (
            head.endswith("directory") and len(head) > 9
            and _word_form(head[:-9])):
        # identity directory subject; ordinary -tory
        # nouns pass (victory / territory / history kin,
        # B4-R29)
        return True
    # numbered instance (B2/B4-R30): digits never change
    # the base class. Agent / device / role / gerund bases
    # refuse through their own derivation default;
    # organization / institution / classification bases
    # that pass unnumbered as labels refuse numbered
    # (department2 / bank2 / school2 / relay2 kin); a
    # concrete artifact / place base is an inventory
    # label (table2 / drawer2 / harbor2 / silo2 kin).
    if len(head) >= 3 and head[-1].isdigit() \
            and any(c.isalpha() for c in head):
        base = head.rstrip("0123456789")
        if base.endswith("way") and len(base) > 6:
            prefix = base[:-3]
            if prefix in ("door", "entry", "gate",
                          "hall", "stair") or (
                    prefix not in _ACCESS_ROOTS
                    and prefix not in _CORE_SUBJECTS
                    and prefix not in _SUBJECT_QUALIFIERS
                    and _word_form(prefix)):
                return False
        if base in _ORG_NUMBERED_BASES \
                or base in _SUBJECT_QUALIFIERS \
                or base in _CORE_SUBJECTS \
                or base in _CORE_TAIL_NOUNS \
                or base in _KEY_ONLY_SUBJECT_QUALIFIERS \
                or base in _ACCESS_ROOTS \
                or base in _BARE_DEVICE_HEADS:
            return True
        # numbered venue / relation / powered-device
        # grammar (B2-R31): kindergarten2 / landlord2 /
        # kettle2 kin refuse on derivation, concrete
        # numbered objects pass on their base
        if _venue_numbered(base) or _relation_role(base) \
                or _powered_device(base):
            return True
        if base.endswith("way") and len(base) > 6:
            prefix = base[:-3]
            if prefix in ("door", "entry", "gate",
                          "hall", "stair") or (
                    prefix not in _ACCESS_ROOTS
                    and prefix not in _CORE_SUBJECTS
                    and prefix not in _SUBJECT_QUALIFIERS
                    and _word_form(prefix)):
                return False
        return _credential_head(base, tail)
    # plural normalization (B2-R37): a plural head inherits
    # the singular verdict (deans / comptrollers refuse with
    # dean / comptroller, teachers / stones pass with
    # teacher / stone); descriptive plural concepts
    # (trousers / jeans kin) pass on their field
    if head not in _DESCRIPTIVE_CONCEPTS \
            and head not in _DESCRIPTIVE_QUALIFIERS \
            and head not in _CLOTHING_CONCEPTS:
        # credential singular has priority (B2-R39): a
        # descriptive candidate never outvotes it
        for singular in _singular_candidates(head):
            if _credential_head(singular, tail):
                return True
    # derivational prefix transparency (B2-R41): co- /
    # sub- / counter- over a subject derivation inherits
    # the base verdict (cobeneficiary / subbeneficiary
    # kin, judged on beneficiary); a descriptive base
    # (copilot / coeducation / subway kin) carries no
    # subject derivation and passes
    for prefix in ("counter", "sub", "vice", "co"):
        if prefix == "co" and head.startswith("counter"):
            continue
        if head.startswith(prefix) \
                and len(head) > len(prefix) + 3:
            rest = head[len(prefix):]
            if rest not in _DESCRIPTIVE_CONCEPTS \
                    and rest not in _DESCRIPTIVE_QUALIFIERS \
                    and _ordinary_form(rest) and (
                        _relation_role(rest)
                        or _ary_person(rest)
                        or _abstract_subject(rest)
                        or _ly_subject(rest)
                        or _court_venue(rest)
                        or (rest.endswith("ee")
                            and not _ee_descriptive(rest))):
                return True
    if head.endswith("house") and len(head) > 8:
        prefix = head[:-5]
        if prefix == "court" or (
                prefix.endswith("court")
                and _word_form(prefix[:-5])):
            return True
    if head.endswith("signature") and len(head) > 9:
        return True
    # abstract process noun (B2-R27, narrowed B4-R39,
    # stem class completed B2-R41): certification /
    # detention / citizenship / membership kin are
    # operation / identity / authority subjects on
    # their stem evidence, never on suffix shape alone
    # -- an ordinary noun (escarpment / pavement /
    # ambulance / purity / friendship kin) passes by
    # default. Exact descriptive qualifiers and
    # concepts (operation / station kin) exempt.
    if _abstract_subject(head):
        return True
    # no -al abstract rule (B4-R29): ordinary -al
    # adjectives and concrete compounds pass
    # (material / natural / sundial kin); approval
    # refuses on the abstract rule above, disposal on
    # the device rule below, credential / principal
    # on their subject tables.
    # access agent compound grammar (B2-R27):
    # keymaster / locksmith / doorman kin; an exact
    # descriptive concept with a non-access prefix
    # (blacksmith kin) stays descriptive
    for agent in ("master", "smith", "wright", "man"):
        if head.endswith(agent) and len(head) > len(agent) + 2:
            # -smith craft compound passes (locksmith /
            # blacksmith kin, B4-R31); -master / access
            # -man compounds refuse below
            if agent == "smith" and _keeper_craft_pass(head):
                continue
            if agent == "smith" and head[:-5] in (
                    "key", "code", "token", "secret",
                    "pass", "auth", "credential"):
                return True
            prefix = head[:-len(agent)]
            if agent == "man" and _agent_pass_evidence(head):
                continue
            # only an access / security / core prefix
            # binds the agent tail (keymaster / doorman
            # kin); an ordinary agent compound is an
            # occupation or object label (ottoman /
            # craftsman / blacksmith kin, B4-R28)
            if agent == "master" \
                    or prefix in _ACCESS_ROOTS \
                    or prefix in _SECURITY_COMPOUND_PREFIXES \
                    or prefix in _CORE_SUBJECTS:
                return True
    # relation / legal / organization-member role and
    # powered bare-device grammar (B2-R31), judged
    # before craft / descriptive pass evidence: landlord
    # / plaintiff / inspector / kettle / vacuum kin
    # refuse bound to a value, craft occupations and
    # manual objects pass below
    if _relation_role(head) or _powered_device(head):
        return True
    # agent / instrument / role derivation default and
    # bare device heads (B2-R30): one decision-layer rule
    # for device, role and keeper subjects; craft /
    # activity / descriptive evidence passes human-action
    # and occupation labels (painter / teacher / drawer
    # kin), everything else refuses.
    if _agent_derivation(head) or _bare_device(head):
        return True
    # device compound grammar (B2-R27): artificial
    # -light devices (spotlight / floodlight kin;
    # natural candlelight / moonlight kin pass),
    # -panel / -kettle / -disposal device heads
    if head.endswith("light") and len(head) > 6:
        stem = head[:-5]
        if stem in _NATURAL_LIGHT_PASS \
                or (len(stem) <= 3 and stem.endswith("i")):
            pass
        else:
            return True
    if head.endswith(("panel", "kettle", "disposal")) \
            and len(head) > 7:
        return True
    # installed-device derivation (elevator kin);
    # ordinary -ator concepts exempt. The -ace shape
    # alone is an ordinary noun ending (necklace /
    # shoelace / palace kin, B4-R29): only the furnace
    # appliance head refuses, exact or compounded.
    if head not in _DESCRIPTIVE_CONCEPTS and \
            head.endswith("ator") and len(head) >= 7:
        return True
    if head == "furnace" or (
            head.endswith("furnace") and len(head) > 7
            and _word_form(head[:-7])):
        return True
    # garage is a concrete building label (B4-R32),
    # consistent with museum2 / barn2: garage_key and
    # garage2_key pass; ordinary -age nouns pass too
    # (image / usage / voyage kin)
    if tail == "key" and head in _KEY_ONLY_ACCESS_ROOTS:
        return True
    if _ops_ing(head) or _ops_derivation(head):
        return True
    for cut in range(3, len(head)):
        if head[:cut] in _CREDENTIAL_OPERATION_ROOT_SET \
                and head[cut:] in _OPERATION_SUFFIX_SET:
            return True
    if head.startswith(_DEVICE_TECH_PREFIXES) and \
            len(head) > 5 and not head.endswith(
                ("is", "ia", "us", "um", "ea", "al")):
        # Latinate ordinary forms behind a tech-looking
        # prefix are descriptive (digitalis kin, B4-R28)
        return True
    if head.startswith("thermo") and head[6:] in (
            "stat", "sensor", "switch", "valve", "pile",
            "istor", "couple", "controller", "relay",
            "probe", "detector", "monitor", "regulator"):
        return True
    if head.endswith("stat") and len(head) > 6:
        return True
    if head != "station" and head.endswith(
            _DEVICE_TECH_SUFFIXES) and \
            head not in _DESCRIPTIVE_CONCEPTS \
            and head not in _DESCRIPTIVE_QUALIFIERS:
        for suffix in ("vision", "tron", "matic",
                       "sense", "cam", "hub", "lock",
                       "guard", "watch", "station",
                       "bot", "tech", "link", "sync",
                       "connect"):
            if head.endswith(suffix) \
                    and len(head) > len(suffix) + 1:
                return True
    # network compound grammar (B2-R26): a technical
    # final element (net / link / haul / point / wan /
    # bus) behind any prefix is a network subject
    # (subnet, uplink, backhaul, endpoint, sdwan,
    # modbus kin), never a descriptive compound
    if head.endswith("link") and len(head) > 5 \
            and head[:-4] != "cuff":
        # a one-letter prefix is an ordinary word, not
        # a network compound (blink / clink kin);
        # cufflink is an ordinary object
        return True
    if head.endswith(("haul", "point", "wan")) \
            and len(head) > 6:
        return True
    if head.endswith("bus") and 5 < len(head) <= 6:
        # short-prefix bus protocol (modbus / canbus
        # kin); syllabus / omnibus kin pass
        return True
    if head.endswith("net") and head[:-3] in (
            # network-compound prefixes only (B4-R39):
            # ordinary -net nouns (genet / sonnet / bonnet /
            # clarinet / cabernet kin) pass by default
            "ether", "inter", "intra", "extra", "dark",
            "bot", "fish", "hair", "drag", "sub", "mesh",
            "test", "main", "dev", "sky", "star", "local",
            "wide", "metro", "carrier", "virtual",
            "private", "public", "home", "office"):
        return True
    if head.endswith("sonic") and len(head) > 5:
        return True
    # access compound grammar (B2-R26): an access root
    # fused to a structure tail (watchtower, safevault,
    # keyvault, doorway, entryway kin) is the access
    # subject itself; place compounds (storehouse,
    # boathouse kin) carry no access root and pass
    for cut in range(3, len(head)):
        prefix, rest = head[:cut], head[cut:]
        if prefix in _ACCESS_COMPOUND_ROOTS \
                and rest in _ACCESS_COMPOUND_TAILS:
            return True
        if prefix in _SECURITY_COMPOUND_PREFIX_SET \
                and rest in _SECURITY_COMPOUND_TAILS:
            return True
    # coined service shape (B2-R26/R28, narrowed
    # B4-R29): refusal needs positive non-word
    # evidence -- illegal phonotactics or a non-lexical
    # derivation -- never shape match alone. Ordinary
    # dictionary forms pass whatever their ending:
    # short vowel-final (tango / haiku / video /
    # radio / bayou kin), -ee (toffee / banshee /
    # teepee kin), -age (image / usage kin), -ac
    # (cognac kin), x-final (box / fox / wax kin) and
    # -tory / -ace nouns above. Lexical-shaped vendor
    # coinage on those endings is decision A
    # descriptive ambiguity, recorded in the tests.
    if head not in _DESCRIPTIVE_CONCEPTS \
            and head not in _DESCRIPTIVE_QUALIFIERS:
        if head.endswith(("ify", "efy")) and len(head) >= 5:
            return True
        if head.endswith("flix") and len(head) >= 6:
            return True
        if head.endswith("ac") and head[:-2].endswith(
                ("gener", "refriger", "therm", "clim",
                 "ventil", "circul")):
            # truncated process stem + -ac coinage
            # (generac kin); dictionary -ac nouns pass
            # (cognac / cardiac / zodiac kin)
            return True
        if head.endswith("ly") and not head.endswith("fly") \
                and len(head) >= 6:
            stem = head[:-2]
            # adjective -arly derivation passes (clearly /
            # nearly / dearly / similarly / regularly
            # kin: adjective stem in -ear / -ilar / -ular)
            # and time-noun -ly passes (yearly kin); a
            # noun/verb stem under -ly is coinage
            # (grammarly / feedly / shelly / lockly kin).
            # Adjective -ickly passes (quickly / thickly
            # kin); access -ockly refuses (lockly kin).
            if stem.endswith(("ear", "ilar", "ular",
                                     "liar", "olar")) \
                    or stem in ("year",):
                pass
            elif stem.endswith("ar"):
                return True
            elif stem.endswith("ed") and len(stem) <= 5:
                return True
            elif stem.endswith("el") and len(stem) <= 5:
                return True
            elif stem.endswith("ock"):
                return True
    if head.startswith("x") and len(head) >= 3 \
            and head[1] not in "aeiouy":
        return True
    if re.search(r"q(?![u])", head) \
            and head not in _DESCRIPTIVE_CONCEPTS:
        return True
    if head.startswith(("zw", "kw")):
        return True
    if head not in _DESCRIPTIVE_CONCEPTS \
            and head not in _DESCRIPTIVE_QUALIFIERS:
        if head.endswith("corp") and len(head) > 4:
            return True
        if head.endswith("safe") and len(head) > 6:
            return True
        if head.startswith("nano") and len(head) > 6:
            return True
    # fused qualifier over a subject derivation
    # (B2-R41): the fused segment judges like the bare
    # derivation (teamsecretly / teamchiefly /
    # teamdetention kin refuse with secretly / chiefly /
    # detention); the qualifier side is never
    # enumerated, the derivation side judges by the
    # same helpers
    if len(head) >= 10:
        for cut in range(3, len(head) - 5):
            rest = head[cut:]
            if _word_form(head[:cut]) and (
                    _ly_subject(rest)
                    or _abstract_subject(rest)
                    or _ary_person(rest)):
                return True
    # ordinary-form default (B4/B-TEST-R38, criterion A):
    # a bare head bound to a value refuses only on
    # subject / device / energy evidence above (office,
    # relation, powered-device, agent, operation and
    # coined-shape evidence). An ordinary English noun
    # form (lemur / croissant / meadow kin) passes by
    # default with no listing; a non-ordinary shape
    # (ospf / xiaomi kin) has no descriptive evidence
    # and refuses fail-closed. Descriptive ambiguity is
    # recorded here, not enumerated away.
    if not _descriptive_derivation(head):
        return True
    return False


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


@lru_cache(maxsize=16384)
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


@lru_cache(maxsize=16384)
def _positive_descriptive_segment(seg: str, tail: str) -> bool:
    """Positively descriptive segment for multi-segment
    binding grammar: classification qualifier, concept
    class, abstract morphology, activity gerund, or
    classification/place compound. Mere word shape is
    not positive here: [subject][attribute][tail] binds
    the tail to the subject (thermostat_primary_key),
    while [descriptive][descriptive][tail] is a label
    (shipment_tracking_code, station_status_code)."""
    if seg in _DESCRIPTIVE_QUALIFIERS:
        return True
    if seg in _DESCRIPTIVE_CONCEPTS:
        return True
    # plural inherits the singular verdict at manifest
    # level (B4-R38): meadows / wolves / blankets pass
    # with meadow / wolf / blanket, -ves and -men
    # included; office plurals refuse in the credential
    # guard before this pass is reached.
    for singular in _singular_candidates(seg):
        if singular != seg and \
                _positive_descriptive_segment(singular, tail):
            return True
    if seg[-1:].isdigit():
        base = seg.rstrip("0123456789")
        if base and base != seg:
            return _positive_descriptive_segment(base, tail)
    if _activity_ing(seg):
        return True
    if _keeper_craft_pass(seg):
        return True
    if _ee_descriptive(seg):
        return True
    base_seg = seg.rstrip("0123456789")
    for compound in ("house", "hall"):
        if base_seg.endswith(compound) \
                and len(base_seg) > len(compound) + 2:
            prefix = base_seg[:-len(compound)]
            if prefix in _VENUE_CONCRETE_EVIDENCE \
                    or prefix in (
                        "tree", "bird", "doll", "dog",
                        "green", "farm", "town", "pent",
                        "boat", "play", "hen", "bunk",
                        "out", "dwelling", "lake",
                        "beach", "cat", "living",
                        "sleeping"):
                return True
    if _agent_pass_evidence(seg):
        # craft occupation compound evidence
        # (signpainter kin); authority / relation heads
        # refuse in the credential guard before this pass
        return True
    if seg.endswith("light") and seg[:-5] in \
            _NATURAL_LIGHT_PASS:
        return True
    if _ordinary_form(seg):
        return True
    if len(seg) >= 6 and seg.endswith(_DESCRIPTIVE_SUFFIXES):
        if seg.endswith("tion") and len(seg) < 9:
            pass  # nation kin: ordinary default below
        elif seg.endswith("station") and seg != "station":
            pass  # guard judges station compounds
        elif seg.endswith(("ology", "graphy", "metry")) \
                and len(seg) < 10:
            pass  # biology kin: ordinary default below
        else:
            return True
    if seg in _DESCRIPTIVE_COMPOUND_HEADS:
        return True
    # -ed adjective derivation (B4-R27): weathered /
    # seasoned / flavored kin are descriptive
    # adjectives; operation participles refuse earlier
    if seg.endswith("ed") and len(seg) >= 5 \
            and _word_form(seg):
        return True
    # descriptive adjective shape (B4-R27): wavy /
    # curly / silky / woven / matte / opaque kin
    if len(seg) >= 4 and _word_form(seg) and seg.endswith(
            ("avy", "urly", "izzy", "ilky", "vety", "ossy",
             "atte", "iny", "rkly", "aque", "oven",
             "ookie")):
        return True
    # Latinate botanical / ordinary noun shape
    # (B4-R27): freesia / amaryllis / gladiolus /
    # anemone kin carry descriptive derivation
    if len(seg) >= 7 and _word_form(seg) and seg.endswith(
            ("ium", "ony",
             "ine", "one", "uckle")):
        return True
    # descriptive compound split (B4-R27): a word-form
    # prefix behind a nature / object / place compound
    # head (snowflake / moonbeam / briefcase /
    # cupcake / watermill kin); a credential or access
    # prefix is a subject compound, judged earlier
    for compound in (
            "flake", "beam", "stone", "flower", "storm",
            "shine", "fall", "case", "bag", "pan", "board",
            "cup", "bowl", "cake", "boy", "girl", "mill",
            "tower", "bridge", "pass", "port", "land",
            "wood", "shore", "side", "top", "path",
            "field", "tree", "leaf", "bloom", "shell",
            "wing", "nest", "bread", "corn", "wolf",
            "fish", "bird", "berry", "nut", "seed",
            "root", "hill", "dale", "ford", "haven",
            "crest", "ridge", "peak", "cliff", "dune",
            "marsh", "pond", "brook", "creek", "falls",
            "drop", "suckle", "bell", "cup", "wort"):
        if seg.endswith(compound) \
                and len(seg) > len(compound) + 2:
            prefix = seg[:-len(compound)]
            if _word_form(prefix) \
                    and prefix not in _SUBJECT_QUALIFIERS \
                    and prefix not in _CORE_SUBJECTS \
                    and prefix not in _ACCESS_ROOTS \
                    and prefix not in _FUSED_PREFIXES \
                    and not prefix.startswith(
                        _DEVICE_TECH_PREFIXES + ("nano",)) \
                    and (len(prefix) >= 4
                         or prefix in _DESCRIPTIVE_CONCEPTS
                         or prefix
                         in _DESCRIPTIVE_QUALIFIERS):
                return True
    # role / identity derivation (auctioneer, gangster,
    # underling, businessperson, cameraman kin) and
    # abstract adjective derivation (corneal, pupillary,
    # cutaneous, mechanic kin): derivational shape, not
    # pronounceability. Operation/access stems refuse
    # earlier, so identity / principal kin never reach
    # this pass.
    if len(seg) >= 6 and seg.endswith(
            ("eer", "ster", "ling", "person", "man",
             "smith", "wright", "ary", "ous", "ist", "ent",
             "ian", "ical", "ional", "ival", "oval",
             "osal", "usal", "issal", "eal",
             "rmal", "nel", "mel", "rel", "ital", "stal",
             "etal", "dal", "cal", "tral")):
        return True
    # ordinary noun endings (pebble, helmet, willow,
    # knight, recipe, parcel, arrival, platform kin):
    # a closed derivational shape set; coined brand
    # endings (-ify, -flix, -bee, -lly, vowel-final
    # coined forms kin) carry none of it
    if len(seg) >= 6 and seg.endswith(
            ("bble", "ddle", "ttle", "ndle", "rble",
             "rtle", "zzle", "ffle", "met", "cket",
             "sket", "mpet", "lvet", "nket", "rpet",
             "ow", "ight", "ipe", "cel", "val", "form")):
        return True
    for compound in _DESCRIPTIVE_COMPOUND_HEADS:
        if seg.endswith(compound) and len(seg) > len(compound):
            prefix = seg[:-len(compound)]
            if prefix in _COMPOUND_PREFIXES or \
                    prefix in _DESCRIPTIVE_QUALIFIERS or \
                    prefix in _DESCRIPTIVE_CONCEPTS:
                return True
    for compound in ("house", "shop", "room", "store"):
        if seg.endswith(compound) and len(seg) > len(compound) \
                and _word_form(seg[:-len(compound)]) \
                and not seg.startswith(
                    _SECURITY_COMPOUND_PREFIXES):
            return True
    # ordinary word-form default (B4-R28): an ordinary
    # noun / adjective form passes by default; only
    # subject-binding evidence in the credential guard
    # (judged before this pass) refuses. Concept and
    # derivation classes above are demoted to
    # non-deciding positive evidence -- a pass no
    # longer requires the word to be listed. Compound
    # ordinary forms split into word-form parts
    # (nightstand / coffeepot / hotspring kin); a
    # numbered concrete object judges on its base
    # (kettle2 kin).
    # -ly adverb/adjective derivation (B4-R29):
    # quickly / scholarly / worldly / peculiarly kin
    # pass on the stem; noun/verb-stem coinage
    # (grammarly / feedly kin) refuses in the guard
    # before this pass is reached.
    if seg.endswith("ly") and len(seg) >= 6 \
            and not _ly_subject(seg):
        stem = seg[:-2]
        if _word_form(stem) or (
                stem.endswith("i")
                and _word_form(stem[:-1] + "y")):
            return True
    base = seg.rstrip("0123456789") if seg[-1:].isdigit() \
        else seg
    for prefix in ("counter", "dis", "de", "re", "un"):
        if base.startswith(prefix) and len(base) > len(prefix) + 5:
            rest = base[len(prefix):]
            if _activity_ing(rest) or _ordinary_form(rest):
                # reversed descriptive form inherits the
                # base pass (unquilting kin); reversed
                # operation gerunds refuse in the guard
                if not _ops_ing(base):
                    return True
    if _ordinary_form(base):
        return True
    if base != seg and _word_form(base):
        # numbered concrete object whose base carries a
        # loanword cluster (mosque2 kin)
        return True
    if len(base) >= 6:
        for cut in range(3, len(base) - 2):
            if _ordinary_form(base[:cut]) \
                    and _ordinary_form(base[cut:]):
                return True
    return False


def _descriptive_head(quals, tail: str,
                      fused: bool = False) -> bool:
    """Weak-tail judgment, shape/binding only (B2/B4-R26):
    (1) credential subject guard on every qualifier
    segment, position-independent -- a device/service,
    network/identity, access-compound, core, or
    operation-derivation subject anywhere binds the
    tail (thermostat_primary_key, primary_thermostat_
    key, catalog_minting_key, spotify_code
    refuse), judged before any descriptive shape;
    (2) a name passes only on positive descriptive
    evidence on every qualifier segment, single- and
    multi-segment alike (lantern_key, butcher_key,
    boathouse_code, dining_key, kitchen_recipe_key,
    station_platform_key pass). Ordinary word form passes by
    default (B4-R28); coined shape is subject
    evidence in the guard, not a label. Fused spelling keeps
    the same positive-shape pass (primarykey /
    shipmentcode pass, thermostatkey and spotifykey
    refuse)."""
    if not quals:
        return False
    if any(t in _SUBJECT_QUALIFIERS or t in _CORE_SUBJECTS
           or t in _CORE_TAIL_NOUNS for t in quals):
        return False
    if any(_credential_head(t, tail) for t in quals):
        return False
    head = quals[-1]
    if len(quals) == 1 and head in _KEY_ONLY_SUBJECT_QUALIFIERS:
        return tail == "code"
    if len(quals) >= 2:
        return all(_positive_descriptive_segment(t, tail)
                   for t in quals)
    return _positive_descriptive_segment(head, tail)


def _subject_at(tokens, end):
    """True when tokens[:end] ends in a core credential subject:
    a core subject token, a core tail noun behind any qualifier,
    or a phrase tail (key / code / signature / cert / cookie /
    psk) behind any non-descriptive qualifier segment
    (ethernet_key, wifi_ssid_key; primary_key / country_code
    pass on the closed descriptive set). ``id`` is a phrase
    tail only behind the session family (sess_id /
    jsession_id), never behind a descriptive head (client_id
    passes)."""
    if end <= 0:
        return False
    last = tokens[end - 1]
    if end >= 2 and last in ("key", "code", "signature",
                             "cert", "psk", "otp", "totp",
                             "cookie"):
        pass  # phrase-tail judgment below, not the core one
    elif last in _CORE_SUBJECTS or last in _CORE_TAIL_NOUNS:
        return True
    if end >= 2 and last in _SUBJECT_PHRASE_TAILS:
        quals = tokens[:end - 1]
        if last in ("key", "code"):
            # Weak tail (B2-R23): refuse by default behind
            # any qualifier; pass only behind a descriptive
            # head judged generatively. No concept table.
            if not _descriptive_head(quals, last):
                return True
        elif last == "signature":
            # Programming-construct signature passes
            # (method_signature); any other qualifier is a
            # signing subject (request_signature kin).
            if not all(t in _DESCRIPTIVE_QUALIFIERS
                       for t in quals):
                return True
        else:
            # Strong tail (cert / cookie / psk / otp / totp):
            # default subject unless every qualifier is
            # descriptive.
            if not all(t in _DESCRIPTIVE_QUALIFIERS
                       for t in quals):
                return True
    if end >= 2 and last == "id" and tokens[end - 2] in (
            "session", "sess", "jsession"):
        return True
    return False


def _is_subject_name(tokens) -> bool:
    """Explicit-binding judgment for one tokenized name.

    Refuse: the name ends in a core subject (token, api_key,
    google_token), or a subject appears with any following
    tail that is not pure metadata -- a value carrier
    (token_value) and an unknown tail (api_key_prod,
    token_thing) both carry or rename the bound value, so
    subject + unknown tail defaults to refuse. Pass: subject
    plus metadata only (token_count, secret_name,
    token_field/input/output/result), qualifier + carrier is
    refused (session_value), a phrase tail behind only
    descriptive qualifiers (primary_key, country_code), and
    descriptive names without a phrase tail
    (gift_card_number) -- decision A known limitation."""
    if not tokens:
        return False
    for end in range(1, len(tokens) + 1):
        if _subject_at(tokens, end):
            if end == len(tokens):
                return True
            if all(t in _METADATA_TAILS
                   for t in tokens[end:]):
                # A later subject token inside the tail
                # (session_file_token) still refuses via its
                # own end position; pure metadata passes.
                if not any(_subject_at(tokens, e)
                           for e in range(end + 1,
                                          len(tokens) + 1)):
                    return False
                continue
            return True
    if len(tokens) >= 2 and tokens[-1] in _VALUE_CARRIERS \
            and tokens[-2] in _SUBJECT_QUALIFIERS:
        return True
    return False


def _fused_subject_name(norm: str) -> bool:
    """Fused spelling of the same grammar: a core subject, a
    qualifier fused to a core noun (mytoken, demoapikey), a
    fused core-subject suffix (mysecretkey, mysessionid,
    dbpasswd), or a subject fused to a value carrier
    (tokenvalue) refuses; subject fused to metadata
    (tokenstate, secretname, passwordless) passes. Short
    ambiguous subjects (pass/pin/sid kin) are never suffix
    evidence (compass, spin pass)."""
    norm = _stem_token(norm)
    if norm in _CORE_SUBJECTS:
        return True
    for subj in _CORE_SUBJECTS:
        if len(subj) >= 5 and norm.endswith(subj) \
                and len(norm) > len(subj):
            return True
    for tail in _METADATA_TAILS:
        if norm.endswith(tail) and len(norm) > len(tail):
            head = norm[:-len(tail)]
            if head in _CORE_SUBJECTS or any(
                    head.endswith(n) and len(head) > len(n)
                    for n in _CORE_TAIL_NOUNS):
                return False
    for carrier in _VALUE_CARRIERS:
        for form in (carrier, carrier + "s"):
            if norm.endswith(form) and len(norm) > len(form):
                head = norm[:-len(form)]
                if head.endswith("s") and head[:-1] in \
                        _CORE_SUBJECTS:
                    head = head[:-1]
                if head in _CORE_SUBJECTS or any(
                        head.endswith(n) and len(head) > len(n)
                        for n in _CORE_TAIL_NOUNS):
                    return True
    for carrier in _VALUE_CARRIERS:
        for form in (carrier, carrier + "s"):
            if norm.endswith(form) and len(norm) > len(form):
                head = norm[:-len(form)]
                if head in _SUBJECT_QUALIFIERS or any(
                        head.endswith(q) and len(head) > len(q)
                        for q in _SUBJECT_QUALIFIERS
                        if len(q) >= 4):
                    return True
    # Fused phrase tail (B2-R22, B4-R23): refuses
    # (vpnkey, ethernetkey, thermostatkey) unless the split
    # is not word-credible -- lexicalized compound, prefix
    # head, ck-digraph head (jockey, lackey), truncated
    # descriptive stem (houskey), under three letters -- or
    # the head is descriptive by the separated-name rule
    # (primarykey, shipmentcode, playlistcode).
    if norm in _LEXICALIZED_FUSED:
        return False
    for tail in _SUBJECT_PHRASE_TAILS:
        if norm.endswith(tail) and len(norm) > len(tail):
            head = norm[:-len(tail)]
            if tail in ("key", "code"):
                # Credential guard first (B2-R24): fused
                # acronym subjects (nfckey / mackey / wpskey)
                # and access heads (doorcode / entrycode)
                # refuse before descriptive / ck-digraph
                # exemptions (jockey / lackey still pass).
                if head in _FUSED_SUBJECT_HEADS:
                    return True
                if head in _FUSED_PREFIXES or (head.endswith("c") and len(head) <= 3):
                    return False
                if head + "e" in _DESCRIPTIVE_QUALIFIERS:
                    return False
                if _descriptive_head([head], tail, fused=True):
                    return False
                if _credential_head(head, tail):
                    return True
                if len(head) < 3:
                    # vpkey kin: a vowelless two-letter head
                    # is an acronym subject, not a word
                    # fragment (decode / encode / opcode pass
                    # on vowel or descriptive head).
                    return not any(c in "aeiou" for c in head)
                if len(head) == 3 and not any(
                        c in "aeiouy" for c in head):
                    # vowelless three-letter head is an
                    # acronym subject (nfckey / wpskey kin)
                    return True
                return True
            if head in _DESCRIPTIVE_QUALIFIERS:
                return False
            if len(head) >= 2:
                return True
    for noun in _CORE_TAIL_NOUNS | {"apikey"}:
        if norm.endswith(noun) and len(norm) > len(noun):
            return True
    for subj in _CORE_SUBJECTS:
        if len(subj) >= 5 and norm.endswith(subj) \
                and len(norm) > len(subj):
            return True
    return False


# --- Design v2.4 semantic layer (wuse-approved 2026-12-19) ---
# Single pipeline: normalization / credential-tail strip ->
# joined base -> fixed-point numbered/plural candidates ->
# prefix transparency -> recorded-sense hypernym judgment
# (app.subject_snapshot, generated from WordNet 3.1) ->
# segment head -> split fallback / fused-tail inheritance.
# Evidence is sense-class bits, never per-word bitmaps.
from app.subject_snapshot import ADJ_QUALITY as _ADJ_QUALITY
from app.subject_snapshot import DERIVED_LEGAL as _DERIVED_LEGAL
from app.subject_snapshot import KNOWN_WORDS as _KNOWN_WORDS
from app.subject_snapshot import LY_ADVERBS as _LY_ADVERBS
from app.subject_snapshot import MORPHY_EXC as _MORPHY_EXC
from app.subject_snapshot import SUBJECT_BITS as _SUBJECT_BITS

_CRED_TAILS = {"key", "token", "secret", "password",
               "credential", "auth"}
# Weak tails judge the reduced base; strong tails refuse
# for every base. code is a weak tail like key, so an
# iterated whole-name code form (code2s2s2s / codeiis /
# codeiviv kin) is the tail itself (B2-R47).
_TAIL_CORES = _CRED_TAILS | {"code"}
_SUBJECT_MASK = 1 | 4 | 8 | 16 | 32
# Closed-class spelled numbering (B2-R47): cardinal and
# ordinal tokens are numbering exactly like digit runs.
_SPELLED_NUMBER = (
    "seventeen|eighteen|nineteen|thirteen|fourteen|"
    "fifteen|sixteen|seventy|eighty|ninety|twenty|"
    "thirty|forty|fifty|sixty|hundred|thousand|"
    "millionth|billionth|hundredth|thousandth|"
    "twentieth|thirtieth|fortieth|fiftieth|sixtieth|"
    "seventieth|eightieth|ninetieth|eleventh|twelfth|"
    "thirteenth|fourteenth|fifteenth|sixteenth|"
    "seventeenth|eighteenth|nineteenth|million|"
    "billion|eleven|twelve|seven|eight|three|four|"
    "five|nine|zero|one|two|six|ten|first|second|"
    "third|fourth|fifth|sixth|seventh|eighth|ninth|"
    "tenth")
_TAIL_SUFFIX = re.compile(
    r"(?:[0-9]+|s|[ivx]+|" + _SPELLED_NUMBER + r")$")


def _tail_core(segment: str, tails=_TAIL_CORES):
    """Stage-0 tail-core fixed point (B2-R47): a credential
    tail under any depth of numbering / plural / roman /
    spelled-number iteration is the same tail (key2s2s2s /
    keyiis / tokentwo / secrettwo2s / codeiviv kin judge
    as key / token / secret / code), in separated, fused
    and whole-name position alike. The suffix algebra is
    closed-class (digit run, plural -s, roman run,
    spelled cardinal/ordinal token); stripping stops at
    the first core that is a tail, and a segment that
    does not reduce to a tail (class / pass / axis /
    keystone kin) returns None, so ordinary words are
    untouched. Strong tails refuse for every base at any
    depth; weak key/code judge the reduced base."""
    core = segment
    while core not in tails and core != "apikey":
        nxt = _TAIL_SUFFIX.sub("", core)
        if nxt == core or not nxt:
            return None
        core = nxt
    return core


def _is_numbering_segment(segment: str) -> bool:
    """Pure numbering segment (2 / two / 2two / two2s /
    iis kin): the whole segment reduces under the same
    closed-class suffix algebra stage 0 applies to tails."""
    core = segment
    while core:
        nxt = _TAIL_SUFFIX.sub("", core)
        if nxt == core:
            return False
        core = nxt
    return bool(segment)


def _bits(word: str) -> int:
    return _SUBJECT_BITS.get(word, 0)


@lru_cache(maxsize=32768)
def _plural_candidates(word: str):
    """S1 plural candidate generation, longest match, depth 1.
    Candidates are never re-singularized."""
    if word in _MORPHY_EXC and not word.endswith(
            ("ses", "xes", "ies", "ves")):
        return (_MORPHY_EXC[word],)
    out = []
    if word.endswith("women") and len(word) > 5:
        out.append(word[:-5] + "woman")
    elif word.endswith("men") and len(word) > 3 \
            and word not in ("specimen", "regimen"):
        out.append(word[:-3] + "man")
    elif word.endswith("ies") and len(word) > 4:
        out.append(word[:-3] + "y")
    elif word.endswith("ves") and len(word) > 4:
        out += [word[:-3] + "f", word[:-3] + "fe"]
    elif word.endswith("dices") and len(word) > 5:
        out.append(word[:-5] + "dex")
    elif word.endswith("xes") and len(word) >= 4:
        stem = word[:-2]
        out += [stem, stem + "e", stem + "is"]
    elif word.endswith("ses") and len(word) >= 4:
        stem = word[:-2]
        out += [stem, stem + "e", stem + "is"]
    elif word.endswith("oes") and len(word) > 4:
        out.append(word[:-2])
    elif word.endswith("ces") and len(word) > 4:
        out.append(word[:-1])
    elif word.endswith("ae") and len(word) > 3:
        out.append(word[:-1])
    elif word.endswith("i") and len(word) > 3:
        out.append(word[:-1] + "us")
    elif word.endswith("a") and len(word) > 3:
        out += [word[:-1] + "um", word[:-1] + "on"]
    elif word.endswith("es") and len(word) > 3:
        out += [word[:-2], word[:-1]]
    elif word.endswith("s") and len(word) > 3:
        out.append(word[:-1])
    return tuple(out)


@lru_cache(maxsize=32768)
def _fixed_point_candidates(word: str):
    """C3c bounded fixed-point iteration, max 2 rounds,
    candidates only grow: strip trailing digit run whole,
    plural candidates, plural candidates strip digits once."""
    seen = {word}
    frontier = {word}
    for _round in range(2):
        new = set()
        for cand in frontier:
            stripped = cand.rstrip("0123456789")
            if stripped and stripped != cand:
                new.add(stripped)
            lead = cand.lstrip("0123456789")
            if lead and lead != cand:
                new.add(lead)
            for plural in _plural_candidates(cand):
                new.add(plural)
                bare = plural.rstrip("0123456789")
                if bare and bare != plural:
                    new.add(bare)
        new -= seen
        if not new:
            break
        seen |= new
        frontier = new
    return frozenset(seen)


_PAYER_BIT = 562949953421312
# R50 snapshot evidence classes (gen_subject_snapshot):
# generic dweller-occupancy, organization subdivision,
# operated surface, service surface, generic workplace
# establishment, substance-primary container sense.
_DWELLER_BIT = 1125899906842624
_ORG_SUBDIV_BIT = 2251799813685248
_OPERATED_BIT = 4503599627370496
_SERVICE_BIT = 9007199254740992
_WORKPLACE_BIT = 18014398509481984
_SUBSTANCE_CONTAINER_BIT = 36028797018963968


def _payer_kin(word: str) -> bool:
    """Payer/renter or generic dweller-occupancy primary
    sense (tenant / occupant / resident kin, B4-R50):
    one descriptive-person legal face on every path."""
    return bool(_bits(word)
                & (_PAYER_BIT | _DWELLER_BIT)) \
        and not word.endswith(("master", "ee"))


def _ness_legal(word: str) -> bool:
    """-ness derivation over a quality-adjective base
    (darkness / kindness / fitness kin, B4-R50) is
    semantic legal evidence; an organization-primary
    -ness word (business kin) and a person-primary
    -ss word (witness / princess kin, no quality
    base) carry no such face."""
    if not word.endswith("ness") or len(word) <= 6:
        return False
    if _prim_lex(word) == 14 and _bits(word) & _PRIM_ORG:
        return False
    return any(v in _ADJ_QUALITY
               for v in _base_variants(word[:-4]))


def _s_final_whole_legal(word: str) -> bool:
    """Recorded s-final whole word with a concrete / act
    primary sense (pass / bus / lens kin, B4-R47): the
    final -s is stem, not plural inflection, and the
    primary sense is the legal face; secondary strong /
    powered senses do not outvote it. Person / authority
    primary s-final words (princess / boss / access /
    status kin) carry no such face.

    B4-R48: a recorded -ss whole word whose primary sense
    is not a person and which is not a -ness derivation
    takes the same legal face by primary-sense evidence
    (harness / address / congress / fortress / process /
    success / excess kin); -ness derivations (business /
    fitness / darkness kin), person-primary -ss words
    (princess / boss / witness kin) and strong-authority
    -ss words (access kin) carry no such face."""
    if not word.endswith("s") or word not in _KNOWN_WORDS \
            or not any(c in "aeiou" for c in word) \
            or (word in _SUBJECT_QUALIFIERS
                and word != "pass") \
            or (word in _CORE_SUBJECTS and word != "pass"):
        return False
    if _ness_legal(word):
        # -ness quality derivation (darkness / fitness
        # kin, B4-R50) takes the legal face at the
        # semantic stage, bare and tail form alike.
        return True
    if _bits(word) & _SUBSTANCE_CONTAINER_BIT:
        # Substance-primary container-sense s-final word
        # (glass kin, B2-R50) carries no s-final legal
        # face; it refuses like its bare form.
        return False
    if word.endswith("ss") and _prim_lex(word) != 18 \
            and not (_bits(word) & _PRIM_ORG
                     and _prim_lex(word) == 14
                     and word not in _DESCRIPTIVE_CONCEPTS
                     and not _ness_legal(word)
                     and word.endswith("ness")) and not (
                _prim_lex(word) == 7
                and _bits(word) & 262144
                and not _ness_legal(word)):
        # Recorded -ss whole word by primary evidence
        # (harness / press / congress kin, B4-R50):
        # person-primary (witness / boss kin),
        # org-subject (business kin) and
        # credential-authority-primary (access kin)
        # words carry no such face.
        return True
    return (_prim_lex(word) in (3, 4, 5, 6, 13, 15, 17,
                                20, 27)
            or (_prim_lex(word) == 18
                and word in _DESCRIPTIVE_CONCEPTS
                - _OCCUPATION_CONCEPTS)) \
        and not _bits(word) & _PRIM_AUTH


def _s_final_subject(word: str) -> bool:
    """S-final bound-label subject class (B2-R48): a
    recorded s-final word with no s-final legal face
    whose primary sense is an organization (business kin)
    or a metadata state label (status kin) refuses in
    every form -- bare, weak-tail, numbered and fused
    alike. Descriptive s-final classification words with
    neither evidence (class / series / species / crisis
    kin) and -ss legal-face words (congress kin) do not."""
    return word.endswith("s") and word in _KNOWN_WORDS \
        and not _s_final_whole_legal(word) \
        and bool(_bits(word) & _PRIM_ORG
                 or (_prim_lex(word) == 26
                     and word in _METADATA_TAILS))


def _access_device_subject(word: str) -> bool:
    """Access / device evidence class (B2-R48): a recorded
    base with a device sense that is an electric device,
    a bare device head, a network-mediation instance
    class member, or a communication / location-primary
    device surface (interface / screen / endpoint kin by
    class, with display / keyboard / desktop / panel
    kin) is the operated access surface itself,
    not a descriptive slot; it refuses a weak tail and
    bare alike. A device sense alone under a concrete
    legal primary (instrument / tool / window kin) and an
    s-final legal face (glass / harness kin) do not."""
    bits = _bits(word)
    if _s_final_whole_legal(word):
        return False
    if bits & (_OPERATED_BIT | _SERVICE_BIT
               | _SUBSTANCE_CONTAINER_BIT):
        # Operated / service surface evidence class
        # (handset / antenna / satellite / telescope /
        # kiosk / vehicle / checkout / crane / hub kin,
        # B2-R50): the bound device / service instance
        # itself, same class as interface / screen /
        # display; a concrete legal primary alone
        # (window / dashboard / instrument / tool /
        # ambulance kin) carries no such evidence.
        return True
    if word in _BARE_DEVICE_HEADS:
        return True
    if word in _VENUE_PLACE_CONCEPTS \
            or word in _PLACE_CONCEPTS:
        # Venue / place primary (bridge kin): a device
        # sense under a place face is a descriptive slot,
        # not the operated access surface.
        return False
    if _prim_lex(word) == 15 and word in _METADATA_TAILS \
            and word in _ORG_NUMBERED_BASES:
        # Location-primary metadata instance class
        # (endpoint / workspace kin): the bound seat /
        # entry point itself, in both weak tails and bare.
        # A metadata location with no instance class
        # (port kin) is a descriptive slot.
        return True
    if word not in _KNOWN_WORDS or not bits & 16:
        return False
    if bits & _PRIM_CONCRETE and _prim_lex(word) == 6 \
            and bits & 64 and bits & 128 \
            and word in _ORG_NUMBERED_BASES:
        # Artifact-primary network-mediation instance
        # class (interface / screen / panel kin); an
        # artifact device sense alone (window / cache /
        # dashboard kin) is descriptive.
        return True
    if bits & _PRIM_CONCRETE and _prim_lex(word) == 15 \
            and word not in _METADATA_TAILS:
        # Location-primary device surface (desktop kin).
        return True
    # Communication-primary device surface (display kin):
    # a descriptive data slot (file kin), a vowel-final
    # media noun (video kin) and a phenomenon-sense
    # compound head (beam kin) carry the legal face.
    return _prim_lex(word) == 10 \
        and word not in _DESCRIPTIVE_QUALIFIERS \
        and not word.endswith(tuple("aeio")) \
        and not bits & 1099511627776


def _whole_word_subject(word: str) -> bool:
    """V1/V2 recorded-sense judgment for one whole word."""
    bits = _bits(word)
    # Payer/renter descriptive-person primary sense
    # (tenant / lodger kin, B4-R47): a descriptive label
    # class, not an authority subject; the spelled-number
    # transparency below never rewrites it (ten+ant).
    if _payer_kin(word):
        return False
    # S-final bound-label and access/device classes refuse
    # by primary evidence in every form (B2-R48), before
    # the subject-mask gate their sense bits do not reach.
    if _s_final_subject(word) \
            or _access_device_subject(word):
        return True
    if not bits & _SUBJECT_MASK:
        return False
    # Kin class is legal (sibling / mother kin); -ling
    # person derivations refuse (foundling kin).
    if bits & 2 and not bits & (8 | 1024 | 8192) \
            and not (word.endswith("ling")
                     and word != "sibling"):
        return False
    if word.endswith("ling") and bits & 1 \
            and word != "sibling":
        return True
    # Animal / food metaphor person senses pass (ostrich /
    # taco kin).
    if bits & (4096 | 524288) and not bits & (8 | 1024):
        return False
    # Primary person / authority sense refuses; primary
    # org sense refuses only for religious / jurisdiction /
    # military institution class (mosque / bishopric kin),
    # ordinary org nouns pass (university / company kin).
    if bits & 2097152 or (bits & 256 and bits & 1048576):
        return True
    # Strong-authority sense in any position refuses
    # (assessment / license / claim kin); powered-device
    # sense refuses (saw / mixer kin) unless a concrete
    # legal class (animal / geology / bag / sport / plant)
    # carries the word (willow kin). Secondary person /
    # org / manual-device senses under a legal primary
    # sense pass (coyote / house / axis / clock kin).
    if bits & 262144:
        return True
    if bits & 8 and bits & 2097152:
        return True
    if bits & 1024 and not bits & (
            4096 | 16384 | 32768 | 65536 | 131072):
        return True
    if word.endswith("gown") and bits & 32:
        return True
    return False


def _base_variants(base: str):
    out = {base, base + "e"}
    if base.endswith("i"):
        out.add(base[:-1] + "y")
    if len(base) >= 2 and base[-1] == base[-2]:
        out.add(base[:-1])
        out.add(base[:-1] + "e")
    return out


def _manner_ly(word: str) -> bool:
    """Manner -ly legal evidence (B4-R47): a recorded
    adverb over a quality-adjective base (swiftly /
    sternly / safely / lightly kin). The base evidence
    is recorded sense class, never an -ly word list:
    chiefly carries no quality-adjective base (chief is
    attributive-only), secretly binds a credential tail,
    sovereignly is not a recorded adverb, and person -ly
    coinage (kingly / nunly kin) is not a recorded adverb.

    B4-R48: -ally / -ically formation judges the same
    quality-adjective base through the -al stem
    (basically / specifically / automatically kin over
    basic / specific / automatic; logically kin over the
    recorded -al adjective itself) and the prosthetic-e
    variant (especially kin over special). The adjective
    class is the evidence; a noun-primary authority sense
    of the same spelling (normally kin) does not outvote
    the recorded manner derivation."""
    if word not in _LY_ADVERBS or not word.endswith("ly"):
        return False
    if word.endswith("ically") and len(word) > 8:
        # -ically formation over a recorded adverb
        # (electronically / chemically / optically kin,
        # B4-R50) is manner derivation evidence at the
        # same semantic stage as -ally, whether or not
        # the -ical base is a quality adjective.
        base = word[:-7]
        if base not in _CRED_TAILS and not _bits(
                base) & (8 | 262144 | 2097152):
            return True
    stem = word[:-2]
    variants = set(_base_variants(stem))
    if stem.endswith("al") and len(stem) > 4:
        variants |= _base_variants(stem[:-2])
    if stem.startswith("e") and len(stem) > 4:
        variants |= _base_variants(stem[1:])
        if stem[1:].endswith("al"):
            variants |= _base_variants(stem[1:-2])
    for v in variants:
        if v in _ADJ_QUALITY and v not in _CRED_TAILS \
                and not _bits(v) & 262144:
            return True
    return False


@lru_cache(maxsize=32768)
def _derivation_subject(word: str) -> bool:
    """Unrecorded-form derivation algebra (V1): suffix role
    over a recorded / word-form base."""
    if word in _DERIVED_LEGAL:
        return False
    _spelled = re.search(
        r"(?:" + _SPELLED_NUMBER + r")+$", word)
    if _spelled and _spelled.start() >= 5:
        return _derivation_subject(word[:_spelled.start()])
    if word.endswith("ly") and len(word) >= 5:
        if _manner_ly(word):
            return False
        base = word[:-2]
        for v in _base_variants(base):
            if _bits(v) & 4096 and not _bits(v) & (
                    8 | 262144 | 2097152):
                continue
            if v in _CRED_TAILS or _bits(v) & (
                    2048 | 8 | 262144 | 2097152) \
                    or _whole_word_subject(v):
                return True
        return False
    if word.endswith("ee") and len(word) > 5:
        if word in _KNOWN_WORDS \
                and not _whole_word_subject(word):
            return False
        base = word[:-2]
        for v in _base_variants(base):
            if _bits(v) & (_SUBJECT_MASK | 2) or _word_form(v):
                return True
        return False
    if word.endswith("ary") and len(word) > 6:
        base = word[:-3]
        if word in _KNOWN_WORDS and not any(
                _bits(v) & (1 | 8)
                for v in _base_variants(base)):
            return False
        for v in _base_variants(base):
            if _bits(v) & (1 | 8) or v in (
                    "tribute", "fiduci", "vision", "signat"):
                return True
        return False
    if word.endswith("ling") and len(word) > 6:
        if word == "sibling":
            return False
        if word in _KNOWN_WORDS and (
                not _whole_word_subject(word)
                or _bits(word) & 4096):
            return False
        base = word[:-4]
        return any(v in _KNOWN_WORDS or _bits(v)
                   for v in _base_variants(base))
    if word in _KNOWN_WORDS and not _bits(word) & (8 | 262144):
        return False
    for suffix in ("ment", "tion", "sion", "ship", "ism",
                   "ance", "ence", "ity", "al"):
        if word.endswith(suffix) and len(word) > len(suffix) + 3:
            base = word[:-len(suffix)]
            for v in _base_variants(base):
                if _bits(v) & (1 | 8):
                    return True
    if word.endswith(("er", "or")) and len(word) > 5:
        if word in _KNOWN_WORDS \
                and not _whole_word_subject(word):
            return False
        base = word[:-2]
        for v in _base_variants(base):
            if _bits(v) & (262144 | 256):
                return True
    return False


@lru_cache(maxsize=32768)
def _split_subject(word: str, depth: int) -> bool:
    """S4 split fallback, depth <= 2. Head is a subject
    class or a credential tail inheriting the modifier
    base (C3a); modifier must be a recorded segment or a
    powered modifier."""
    if depth > 2 or len(word) < 5 or len(word) > 64:
        return False
    pairs = [(word[:i], word[i:])
             for i in range(3, len(word) - 2)]
    pairs += [(word[:i], word[i - 1:])
              for i in range(3, len(word) - 1)
              if word[i - 1] == "s"]
    for mod, head in pairs:
        if _tail_core(head) is not None:
            if _tail_core(head) == "code" and (
                    mod in _FUSED_PREFIXES
                    or mod in _DESCRIPTIVE_QUALIFIERS) \
                    and not (_access_device_subject(mod)
                             or _s_final_subject(mod)):
                # Descriptive fused code face; access /
                # device and s-final subject modifiers carry
                # no such face (interfacecode / statuscode
                # kin, B2-R48).
                continue
            if _tail_core(head) in ("key", "code") and (
                    _s_final_whole_legal(mod)
                    or _payer_kin(mod)):
                continue
            if _tail_core(head) in (
                    "token", "secret", "password",
                    "credential", "auth", "apikey"):
                return True
            if _semantic_base(mod, depth + 1):
                return True
            continue
        if not (mod in _KNOWN_WORDS or _bits(mod)
                or _energy_modifier(mod)):
            continue
        if head == "saw" and not (
                _energy_modifier(mod)
                or _bits(mod) & 1024):
            continue
        if head == "blender" and mod != "immersion":
            continue
        if head == "court" and _court_legal_mod(mod):
            continue
        if head in _DESCRIPTIVE_COMPOUND_HEADS \
                and head in _METADATA_TAILS:
            # Classification compound head (stationstatus /
            # sessionstatus kin): the head names the slot,
            # it is not the bound label itself (status_key
            # still refuses on the weak tail).
            continue
        if _whole_word_subject(head) or (
                head in _KNOWN_WORDS
                and _derivation_subject(head)):
            return True
        if head.endswith(("cutter", "smith", "maker")) \
                and len(head) > 6:
            return True
    return False


def _court_legal_mod(mod: str) -> bool:
    """Sport / food / material / unrecorded-sport court
    modifier (claycourt / foodcourt / padelcourt kin);
    a recorded non-sport modifier is the authority court
    (highcourt / kangaroocourt kin). moot is the recorded
    hypothetical-exercise compound."""
    if mod == "moot":
        return True
    if _bits(mod) & (65536 | 524288 | 16384 | 131072):
        return True
    if _prim_lex(mod) in (13, 27):
        return True
    if mod in _KNOWN_WORDS or not _word_form(mod):
        return False
    if mod.endswith(("al", "ate", "eme", "ic", "ical")):
        return False
    if any(_prim_lex(c) == 18
           for c in _fixed_point_candidates(mod)):
        return False
    for cut in range(3, len(mod) - 2):
        if mod[:cut] in _KNOWN_WORDS \
                and mod[cut:] in _KNOWN_WORDS:
            return False
    return True


def _legal_evidence(base: str) -> bool:
    """Recorded legal sense-class evidence (design v2.4):
    primary-sense class over suffix derivation, no manual
    stem list. A person-primary or primary-authority sense
    carries no legal evidence (diplomat / detention kin);
    ordinary org / concrete / relation / motion primary
    senses do (company / instrument / friendship /
    rotation kin)."""
    if base in _DERIVED_LEGAL:
        return True
    if _manner_ly(base) or _ness_legal(base):
        return True
    if _bits(base) & _WORKPLACE_BIT:
        # Generic workplace-establishment primary sense
        # (office kin, B4-R50): a descriptive slot,
        # numbered forms included; mercantile / retail
        # establishment primaries carry no such face.
        return True
    bits = _bits(base)
    lex = _prim_lex(base)
    if base.endswith("court") and len(base) > 5:
        return bool(bits & _PRIM_CONCRETE) \
            or _court_legal_mod(base[:-5])
    if base.endswith(("saw", "cutter")):
        tail = "saw" if base.endswith("saw") else "cutter"
        mod = base[:-len(tail)]
        if base == "jigsaw":
            return True
        return len(mod) >= 2 and _word_form(mod) \
            and not _energy_drive_evidence(mod) \
            and not _powered_device(base) \
            and not (tail == "cutter"
                     and _bits(mod) & 1024) \
            and not _relation_role(mod)
    if base.endswith("driver") and len(base) > 6:
        mod = base[:-6]
        return _word_form(mod) \
            and not _energy_drive_evidence(mod) \
            and not _bits(mod) & _ANY_ELEC \
            and _prim_lex(mod) != 19 \
            and mod not in ("impact", "hammer", "rotary",
                            "torque", "power", "battery")
    if base.endswith("ling"):
        # kin / animal / plant / food -ling (sibling /
        # yearling / seedling / dumpling kin); person
        # -ling derivation refuses (foundling kin)
        return bool(bits & (134217728 | 4096 | 131072
                            | 524288))
    if base.endswith(("house", "board", "mat", "case",
                      "painter")):
        mod = base[:-5] if base.endswith(
            ("house", "board")) else base[:-3] \
            if base.endswith(("mat",)) else base[:-4] \
            if base.endswith("case") else base[:-7]
        return bool(bits & (16 | _PRIM_CONCRETE
                            | 33554432)) \
            and not bits & _PRIM_AUTH \
            and not (base.endswith("house") and (
                mod in _ACCESS_ROOTS
                or mod in _CORE_SUBJECTS
                or mod in _RELATION_HEADS
                or mod in _ACCESS_DOMAIN_STEMS))
    if base not in _KNOWN_WORDS:
        return False
    if lex == 18:
        return bool(bits & 134217728) and not base.startswith(
            ("half", "step", "grand", "god", "great"))
    auth = bool(bits & _PRIM_AUTH)
    if base.endswith("ment"):
        return (lex in (3, 6, 8, 17, 27)
                or lex == 10 and bits & 16777216
                or lex == 9 and bits & 8388608) \
            and not auth
    if base.endswith(("tion", "sion")):
        if auth or bits & 262144 and lex == 4 \
                and not bits & _PRIM_MOTION:
            return False
        if bits & _PRIM_MOTION and lex == 4 \
                and not bits & 262144:
            return True
        if lex == 14:
            return bool(bits & 140737488355328) \
                and bool(bits & 281474976710656) \
                and not bits & _ANY_AUTH2
        return lex in (11, 20, 28) \
            and not bits & _ANY_AUTH2 \
            or base.endswith("sion") and lex == 15
    if base.endswith("ship"):
        if auth or _derivation_subject(base):
            return False
        if bits & (_PRIM_REL | _PRIM_GATHER | _PRIM_AID
                   | _PRIM_CONCRETE):
            return True
        return lex in (15, 24, 26)
    if base.endswith("ity"):
        if auth:
            return False
        return bool(bits & _PRIM_GATHER) or lex == 7 \
            or (lex == 26 and len(base) <= 7)
    if base.endswith("ance"):
        return not auth and lex in (3, 6, 7, 9)
    if base.endswith("ence"):
        return not auth and lex in (9, 26)
    if base.endswith("ism"):
        return not auth and lex in (4, 22, 3)
    if base.endswith("al"):
        return lex == 5
    if base.endswith("ary"):
        return not auth and not _derivation_subject(base) \
            and lex in (10, 15, 17, 20, 21)
    if base.endswith(("cy", "ry", "ny")):
        if lex in (11, 13, 20, 21):
            return True
        return lex == 7 and not auth \
            or lex == 14 and not bits & _PRIM_AUTH_STRONG
    if base.endswith("ee"):
        return lex in (13, 17)
    if base.endswith("ing"):
        return False
    # kin / geology / sport / plant / food / concrete
    # recorded legal face (mother / jasper / padel kin
    # is unrecorded sport, judged in court compounds;
    # warsaw / suitcase kin concrete primary)
    if bits & 16384 and lex == 27 and not auth:
        return True
    if bits & (1024 | 32) or base in _BARE_DEVICE_HEADS \
            or base in _POWERED_COMPOUND_HEADS \
            or base.endswith(("er", "or")):
        return False
    if bits & (512 | 16384 | 65536 | 131072 | 524288):
        return not auth
    if bits & _PRIM_GATHER and not auth:
        return True
    if bits & _PRIM_REL and not auth:
        return True
    if lex in (14,) and bits & _PRIM_ORG \
            and bits & 4194304 and not auth \
            and not bits & _ANY_AUTH2:
        return True
    # Concrete primary sense class (meadow / harbor /
    # instrument kin, B4-R47): location / object / plant /
    # food / animal / substance / artifact primary senses
    # are the legal face, judged after the powered-device
    # and authority checks above.
    if lex in (3, 5, 13, 15, 17, 20, 27) and not auth \
            and base not in _SUBJECT_QUALIFIERS \
            and base not in _ACCESS_DOMAIN_STEMS \
            and base not in _ORG_NUMBERED_BASES \
            and base not in _METADATA_TAILS \
            and base not in _CORE_SUBJECTS:
        return True
    return False


@lru_cache(maxsize=32768)
def _semantic_base(word: str, depth: int = 0) -> bool:
    """Judge one joined base over its fixed-point candidate
    set with C2 tie aggregation."""
    if not word or len(word) > 64:
        # L > 64 linear fallback: whole-word + suffix only.
        return _whole_word_subject(word[:64])
    # Leading-digit numbering never changes the base class
    # (2annulment / 2apricot judge as annulment / apricot),
    # the mirror of trailing-digit numbering below.
    lead = word.lstrip("0123456789")
    if lead and lead != word and lead[0].isalpha():
        word = lead
    candidates = _fixed_point_candidates(word)
    if word in _DERIVED_LEGAL:
        return False
    if word == "corps":
        return True
    if _access_device_subject(word.rstrip("0123456789")) \
            or _s_final_subject(word.rstrip("0123456789")):
        # Access/device and s-final bound-label evidence
        # outvotes a concrete legal face of the same
        # spelling (keyboard / desktop kin,
        # B2-R48); ordinary concrete device-sense words
        # (instrument / tool kin) keep their legal face.
        return True
    if _legal_evidence(word.rstrip("0123456789")):
        return False
    if word.endswith("ing") and not word.endswith("ling"):
        return False
    if _derivation_subject(word):
        return True
    if word in _KNOWN_WORDS and not _whole_word_subject(word):
        return False
    bare = word.rstrip("0123456789")
    if bare != word and bare in _KNOWN_WORDS \
            and not _whole_word_subject(bare):
        return False
    subject = []
    legal_primary = []
    for cand in candidates:
        forms = {cand}
        for prefix in ("counter", "vice", "co"):
            if cand.startswith(prefix) \
                    and len(cand) > len(prefix) + 3:
                forms.add(cand[len(prefix):])
        for form in forms:
            if _whole_word_subject(form) \
                    or _derivation_subject(form):
                subject.append(form)
            elif _bits(form) & 128:
                legal_primary.append(form)
    if subject:
        # C2 tie: a legal-primary candidate that itself
        # carries secondary subject senses (axis kin)
        # against a pure-subject sibling (ax) allows;
        # a pure-legal sibling (basis) does not rescue a
        # subject-primary candidate (base), and a
        # person-primary candidate (doge) wins the tie.
        if legal_primary and all(
                _bits(f) & _SUBJECT_MASK for f in legal_primary) \
                and any(not _bits(f) & 64 for f in subject) \
                and not any(_bits(f) & 256 for f in subject):
            return False
        return True
    if depth <= 2:
        for cand in candidates:
            if cand in _KNOWN_WORDS \
                    and not _whole_word_subject(cand):
                continue
            if _split_subject(cand, depth):
                return True
    return False


_SPELLED_WORDS = tuple(sorted(
    ("seventeen", "eighteen", "nineteen", "thirteen",
     "fourteen", "fifteen", "sixteen", "seventy",
     "eighty", "ninety", "twenty", "thirty", "forty",
     "fifty", "sixty", "hundred", "thousand", "million",
     "billion", "millionth", "billionth",
     "eleven", "twelve", "seven", "eight", "three",
     "four", "five", "nine", "zero", "one", "two",
     "six", "ten", "first", "second", "third", "fourth",
     "fifth", "sixth", "seventh", "eighth", "ninth",
     "tenth", "eleventh", "twelfth", "thirteenth",
     "fourteenth", "fifteenth", "sixteenth",
     "seventeenth", "eighteenth", "nineteenth",
     "twentieth", "thirtieth", "fortieth", "fiftieth",
     "sixtieth", "seventieth", "eightieth", "ninetieth",
     "hundredth", "thousandth"),
    key=len, reverse=True))
_SPELLED_BY_FIRST = {}
_SPELLED_BY_LAST = {}
for _num in _SPELLED_WORDS:
    _SPELLED_BY_FIRST.setdefault(_num[0], []).append(_num)
    _SPELLED_BY_LAST.setdefault(_num[-1], []).append(_num)


def _recorded_base(word: str) -> bool:
    """Remainder evidence for spelled-number stripping:
    a recorded noun, a recorded manner adverb, or a
    payer / s-final legal-face base. Ordinary words that
    merely start or end with a number syllable (tenant /
    onetime kin) are never rewritten."""
    return word in _KNOWN_WORDS or _manner_ly(word) \
        or _payer_kin(word) \
        or _s_final_whole_legal(word)


@lru_cache(maxsize=32768)
def _spelled_prefix_remainder(base: str):
    """Compositional closed-class cardinal/ordinal prefix
    (B2-R50): a sequence of spelled number tokens
    (twentyone / twentyfirst / onehundred / millionth /
    twotwo kin) parses exactly like a single token
    (ten / twenty / first kin) over the full class.
    The remainder must carry recorded evidence, so
    ordinary words that merely start with a number
    syllable are never rewritten."""
    if _payer_kin(base):
        return None
    # Longest consumption first: try every split where
    # the head is a sequence of number tokens and the
    # remainder is a recorded base.
    best = None
    frontier = {0}
    seen = {0}
    while frontier:
        nxt = set()
        for pos in frontier:
            for num in _SPELLED_BY_FIRST.get(
                    base[pos], ()) \
                    if pos < len(base) else ():
                if base.startswith(num, pos):
                    end = pos + len(num)
                    if end not in seen and \
                            len(base) > end + 2:
                        seen.add(end)
                        nxt.add(end)
                        if _recorded_base(base[end:]):
                            if best is None or \
                                    end > best:
                                best = end
        frontier = nxt
    return base[best:] if best is not None else None


@lru_cache(maxsize=32768)
def _spelled_suffix_remainder(base: str):
    """Compositional spelled-number suffix
    (tenantthree / departmenttwentyone kin): the same
    closed class and sequence parsing as the prefix
    form, read from the end."""
    best = None
    frontier = {len(base)}
    seen = {len(base)}
    while frontier:
        nxt = set()
        for pos in frontier:
            for num in _SPELLED_BY_LAST.get(
                    base[pos - 1], ()) if pos else ():
                if pos >= len(num) and base[
                        pos - len(num):pos] == num:
                    start = pos - len(num)
                    if start not in seen and start > 2:
                        seen.add(start)
                        nxt.add(start)
                        if _recorded_base(base[:start]):
                            if best is None or \
                                    start < best:
                                best = start
        frontier = nxt
    return base[:best] if best is not None else None


def _instance_subject(base: str,
                      payer_transparent: bool = False) -> bool:
    """Numbered-instance judgment (B2/B4-R48): digit and
    spelled-suffix numbering on a payer, organization,
    subject, access/device or core base is instance
    numbering and refuses (tenant2 / tenantthree /
    departmenttwo kin); spelled-prefix numbering is
    transparency for the payer legal face only
    (two_tenant allows, tenant2 refuses), and an s-final
    legal face or manner derivation allows under every
    numbering form (congresstwo / two_congress /
    basicallytwo kin)."""
    if base in _CORE_SUBJECTS:
        return True
    if _s_final_whole_legal(base) or _manner_ly(base):
        return False
    if _payer_kin(base):
        return not payer_transparent
    return _whole_word_subject(base) \
        or base in _ORG_NUMBERED_BASES \
        or bool(_bits(base) & _PRIM_ORG) \
        or bool(_bits(base) & _ORG_SUBDIV_BIT)


@lru_cache(maxsize=32768)
def _semantic_subject_name(key: str,
                           context: str = "assign") -> bool:
    """V3 steps 2-7 for one explicitly bound name."""
    folded = unicodedata.normalize("NFKC", _fold(key))
    folded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", folded)
    segments = [s.lower() for s in
                re.split(r"[-_. /\\]+", folded) if s]
    segments = [re.sub(r"[^a-z0-9]", "", s) for s in segments]
    segments = [s for s in segments if s]
    if not segments:
        return False
    _had_tail = False
    # Stage-0 numbering segment (B2-R47): a pure numbering
    # segment after a tail segment is the same numbering
    # the tail-core fixed point strips fused (token_two /
    # key-two / code_2s judge as token / key / code).
    while len(segments) >= 3 \
            and _is_numbering_segment(segments[-1]) \
            and _tail_core(segments[-2]) is not None:
        segments = segments[:-1]
    # Credential-tail strip (once): tail segment fixed-point
    # candidates hitting the tail set strip the whole tail.
    if len(segments) >= 2:
        if _tail_core(segments[-1]) is None and not \
                _fixed_point_candidates(
                    segments[-1]) & _CRED_TAILS:
            # Non-credential tail: only segment-head subject
            # with a powered modifier refuses (gas_saw kin);
            # metadata tails belong to legacy grammar.
            joined0 = "".join(segments)
            if segments[-1] in ("name", "count"):
                return False
            if joined0 not in ("seesaw", "suitcase", "mootcourt") \
                    and _semantic_base(segments[-1]) \
                    and (_energy_modifier(segments[0])
                         or _bits(segments[0]) & 1024):
                return True
            if segments[-1] == "code" and _semantic_base(
                    "".join(segments[:-1])) and "".join(
                    segments[:-1]).endswith(
                        ("ment", "tion", "sion", "ship",
                         "ism", "ice", "cession", "truce",
                         "cutter", "saw", "driver")):
                return True
            return False
        _tail = _tail_core(segments[-1])
        if _tail == "code" and "".join(
                segments[:-1]) in (
                _DESCRIPTIVE_QUALIFIERS
                - _METADATA_TAILS) and not (
                _access_device_subject("".join(segments[:-1]))
                or _s_final_subject("".join(segments[:-1]))
                or _bits("".join(segments[:-1]))
                & _ORG_SUBDIV_BIT):
            # Descriptive code-system face (country_code
            # kin); the access/device and s-final subject
            # classes carry no such face (interface_code /
            # screen_code kin, B2-R48).
            return False
        if _tail in (
                "token", "secret", "password",
                "credential", "auth", "apikey") or (
                _tail == "key"
                and segments[-2] == "api"):
            # Strong tail refuses for every base, iterated
            # forms included (apricot-token2s2s2s kin);
            # only the weak key/code tail judges the base.
            return True
        _tail_segment = segments[-1]
        segments = segments[:-1]
        _had_tail = True
        if not segments:
            return False
        if _tail in ("key", "code"):
            _base = "".join(segments)
            if _tail_segment != _tail and (
                    _base in _CORE_SUBJECTS
                    or _s_final_whole_legal(_base)
                    or _payer_kin(_base)):
                # Iterated / plural weak-tail reduction is
                # separator-transparent and iterated to
                # fixpoint (tenant_keys / tenant-keys /
                # tenantkeys / tenant_key2s2s2s2s kin,
                # B2-R50): the reduced tail over a
                # payer-kin, s-final legal-face or core
                # base refuses in every separator form
                # and at any iteration depth; a plain
                # weak tail judges the base legal face.
                return True
            if _bits(_base) & _ORG_SUBDIV_BIT:
                # Organization-subdivision base refuses a
                # weak tail on the same path as its
                # numbered forms (department_key kin,
                # B2-R50); bare form unchanged.
                return True
            _digit = re.fullmatch(r"(.+?)([0-9]+)", _base)
            if _digit and _payer_kin(_digit.group(1)):
                # Digit-instance payer-kin refuses
                # uniformly (tenant2 / boarder2 /
                # occupant2 kin, B2-R50).
                return True
            if _s_final_whole_legal(_base) \
                    or _payer_kin(_base):
                return False
    joined = "".join(segments)
    if len(segments) == 1 and joined in _CORE_SUBJECTS \
            and not (context == "assign"
                     and _s_final_whole_legal(joined)):
        # Bare s-final legal-face core spelling (pass
        # kin, B4-R50) allows like its weak-tail form;
        # plural/iterated tail forms still refuse above.
        return True
    _plural_base = joined[:-4] if joined.endswith("keys") \
        else joined[:-5] if joined.endswith("codes") else ""
    if len(segments) == 1 and _plural_base and (
            _plural_base in _CORE_SUBJECTS
            or _s_final_whole_legal(_plural_base)
            or _payer_kin(_plural_base)):
        # Plural weak tail refuses for core, s-final
        # legal-face and payer-kin bases alike in fused,
        # separated and hyphen form (passkeys /
        # tenantkeys / tenant_keys kin, B2-R50).
        return True
    # Spelled-number instance judgment over the full
    # closed cardinal/ordinal class (B2/B4-R48): a
    # spelled prefix is transparency for legal / payer /
    # manner bases and instance numbering for subject /
    # organization bases (ten_department refuses with
    # department2, two_tenant allows with tenant); a
    # spelled suffix is instance numbering exactly like
    # a digit suffix (tenantthree refuses with tenant2).
    _bare_base = joined
    _prefix_rem = _spelled_prefix_remainder(joined)
    if _prefix_rem is not None:
        if _instance_subject(_prefix_rem,
                             payer_transparent=True):
            return True
        _bare_base = _prefix_rem
    _suffix_rem = _spelled_suffix_remainder(joined)
    if _suffix_rem is not None:
        if _instance_subject(_suffix_rem):
            return True
        _bare_base = _suffix_rem
    if len(segments) == 1 and not _had_tail:
        # Fused weak tail judges the same spelled-number
        # instance base as the separated form
        # (tendepartmentkey / tenanttwokey kin refuse
        # with ten_department_key / tenanttwo_key).
        for _cut in range(3, len(joined) - 2):
            _fhead = joined[_cut:]
            if _tail_core(_fhead) in ("key", "code") \
                    and _fhead != _tail_core(_fhead):
                _fbase0 = joined[:_cut]
                if _fbase0 in _CORE_SUBJECTS \
                        or _s_final_whole_legal(_fbase0) \
                        or _payer_kin(_fbase0):
                    # Fused iterated weak tail, same
                    # fixpoint rule as separated form
                    # (tenantkey2s2s kin, B2-R50).
                    return True
        for _ftail in ("key", "code"):
            if joined.endswith(_ftail) \
                    and len(joined) > len(_ftail) + 3:
                _fbase = joined[:-len(_ftail)]
                if _bits(_fbase) & _ORG_SUBDIV_BIT:
                    return True
                _fdigit = re.fullmatch(
                    r"(.+?)([0-9]+)", _fbase)
                if _fdigit and _payer_kin(
                        _fdigit.group(1)):
                    return True
                _fpre = _spelled_prefix_remainder(_fbase)
                if _fpre is not None and _instance_subject(
                        _fpre, payer_transparent=True):
                    return True
                _fsuf = _spelled_suffix_remainder(_fbase)
                if _fsuf is not None \
                        and _instance_subject(_fsuf):
                    return True
    if len(segments) == 1 and not _had_tail:
        # Bare whole-word consistency (B2/B4-R50): bare
        # and weak-tail forms judge on one evidence
        # path -- a bare s-final legal-face, -ness or
        # manner word allows like its tail form
        # (harness / press / darkness / basically kin),
        # while a bare payer-kin, s-final-subject or
        # access/device bound name refuses like its
        # numbered forms (tenant / occupant / glass /
        # status / business / interface kin).
        _bare = _bare_base.rstrip("0123456789")
        if _s_final_subject(_bare) \
                or _access_device_subject(_bare) \
                or _payer_kin(_bare):
            return True
        if _s_final_whole_legal(_bare) \
                or _ness_legal(_bare) \
                or _manner_ly(_bare):
            return False
    if _tail_core(joined) is not None:
        # Whole name is an iterated credential tail
        # (key2s2s2s / tokeniis kin): refuse like the tail.
        return True
    if joined in _CRED_TAILS or joined in (
            "ref", "id", "type", "mode", "format", "version",
            "page", "sort", "order", "lang", "locale", "sig",
            "docs", "doc", "readme", "guide", "example", "note"):
        return False
    if joined in _LEXICALIZED_FUSED:
        return False
    if len(segments) == 1 and joined.endswith(
            ("name", "count")) and len(joined) > 6:
        return False
    if _semantic_base(joined):
        return True
    # Segment head (6.5): joined whole word had no subject
    # verdict; a subject head segment refuses unless the
    # joined form is a recorded legal compound.
    if len(segments) >= 2 and not _bits(joined) & 64 \
            and not _word_form(joined):
        head = segments[-1]
        if head in _DESCRIPTIVE_COMPOUND_HEADS \
                and head in _METADATA_TAILS:
            return False
        if _semantic_base(head):
            if head == "court" and _court_legal_mod(
                    segments[0]):
                return False
            return True
    return False


@lru_cache(maxsize=32768)
def _semantic_legal_name(key: str) -> bool:
    """Recorded legal evidence for a weak-tail (key) name:
    design legal classes only. A generic known word gets
    no override over the legacy grammar, and strong tails
    (secret / token / code kin) never override."""
    folded = unicodedata.normalize("NFKC", _fold(key))
    folded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", folded)
    segments = [re.sub(r"[^a-z0-9]", "", s.lower()) for s in
                re.split(r"[-_. /\\]+", folded) if s]
    segments = [s for s in segments if s]
    tail = "key"
    if len(segments) == 1:
        base = None
        for t in ("count", "code", "name", "key"):
            # Fused weak tail under spelled/iterated
            # numbering (apricotkeythree kin) extracts the
            # same base the separated form judges.
            m = re.fullmatch(
                r"(.+?)" + t + r"([a-z0-9]*)", segments[0])
            if m and len(m.group(1)) >= 2 and (
                    not m.group(2)
                    or _is_numbering_segment(m.group(2))):
                base = m.group(1)
                tail = t
                break
        if base is None:
            # Bare whole word on the same evidence path
            # as its weak-tail form (B4-R50): s-final
            # legal-face, -ness and manner bare words
            # allow (process / pass / press / darkness /
            # basically kin); payer-kin, s-final-subject
            # and access/device bare words already
            # refused at stage 1.
            word = segments[0].rstrip("0123456789")
            return _s_final_whole_legal(word) \
                or _ness_legal(word) \
                or _manner_ly(word)
    elif _tail_core(segments[-1], {
            "key", "code", "name", "count"}) is not None or \
            _fixed_point_candidates(segments[-1]) & {
                "key", "code", "name", "count"}:
        tail = _tail_core(segments[-1], {
            "key", "code", "name", "count"}) or \
            segments[-1].rstrip("0123456789")
        base = "".join(segments[:-1])
    else:
        return False
    # Leading-digit protocol name (B4-R47): a digit run
    # before a short stem is a recorded protocol shape
    # (2fa / 3des / 8021x kin), not instance numbering;
    # it exempts by evidence class, never by spelling
    # list. A subject / tail stem still refuses.
    if re.fullmatch(r"[0-9]+[a-z]{1,3}", base) \
            and tail in ("key", "code"):
        stem = base.lstrip("0123456789")
        if stem not in _CRED_TAILS \
                and stem not in _SUBJECT_QUALIFIERS \
                and stem not in _CORE_SUBJECTS \
                and stem not in _ACCESS_ROOTS \
                and not _bits(stem) & (1 | 8 | 262144) \
                and not _semantic_base(stem):
            return True
    numbered = bool(re.search(r"\d", key))
    base = re.sub(r"\d+$", "", base)
    # Leading-digit numbering judges on the bare base, and
    # still counts as numbered for the org-instance rule
    # above (2department_key refuses with department2_key;
    # 2apricot_key allows with apricot_key).
    base = base.lstrip("0123456789")
    # Spelled-number prefix transparency (B4-R48): strip
    # a closed-class cardinal/ordinal prefix over the
    # full class before judging the base, and judge the
    # remainder on its own legal face -- spelled
    # numbering is transparency, digit instance numbering
    # is the subject judgment, and the two stay distinct
    # (two_tenant_key allows with tenant_key while
    # tenant2_key refuses; ten_department_key refuses at
    # stage 1 with department2_key; two_basically_key
    # allows with basically_key). The remainder must
    # carry recorded evidence, so ordinary words that
    # merely start with a number syllable (tenant /
    # onetime kin) are not rewritten. Only digit
    # numbering sets `numbered` for the org-instance
    # exclusions below.
    _spelled_rem = _spelled_prefix_remainder(base)
    if _spelled_rem is not None:
        base = _spelled_rem
    _spelled_suf = _spelled_suffix_remainder(base)
    if _spelled_suf is not None and not _instance_subject(
            _spelled_suf):
        # Spelled-suffix numbering on a legal / manner /
        # -ss base judges the remainder legal face
        # (apricotthree / congresstwo / basicallytwo kin);
        # payer / org / subject instances already refused
        # at stage 1.
        base = _spelled_suf
    if _s_final_whole_legal(base) or (
            not numbered and _payer_kin(base)):
        return True
    if _bits(base) & _WORKPLACE_BIT and not base.endswith(
            ("house", "hall", "yard")):
        # Workplace-establishment legal face under digit
        # numbering too (office2_key kin, B4-R50);
        # org-primary numbered bases and numbered
        # -house institution derivations still refuse.
        return True
    if numbered and _bits(base) & 140737488355328:
        return False
    if not base or base in _CRED_TAILS \
            or base in _SUBJECT_QUALIFIERS \
            or base in _CORE_SUBJECTS \
            or base in _ACCESS_ROOTS \
            or base in _ACCESS_DOMAIN_STEMS \
            or base in _CORE_TAIL_NOUNS \
            or base.endswith("api"):
        return False
    if numbered and base.endswith(
            ("ory", "ery", "arium", "orium", "house",
             "hall", "yard", "ium", "ate", "archy",
             "acracy", "agogue", "hedral", "astery",
             "ary", "iat", "cracy", "idge", "ing",
             "dry", "vice", "tle", "er", "or")):
        return False
    if numbered and base in (
            "department", "division", "branch", "zone",
            "site", "factory", "office", "bank", "school",
            "hospital", "company", "corporation",
            "enterprise", "agency", "bureau",
            "institution", "university", "college",
            "clinic", "terminal", "relay", "repeater",
            "extender"):
        return False
    if numbered and tail in ("key", "code") \
            and _bits(base) & _PRIM_ORG \
            and not base.endswith(
                ("ship", "ity", "cy", "ry", "tion",
                 "sion")):
        return False
    if _semantic_base(base):
        return False
    if _legal_evidence(base):
        return True
    cands = _fixed_point_candidates(base)
    if base.endswith("s") and base not in _METADATA_TAILS \
            and len(cands) >= 2 and any(
            _bits(c) & 128 for c in cands) and any(
            _bits(c) & _SUBJECT_MASK for c in cands) \
            and not any(_bits(c) & 256 for c in cands):
        return True
    return False

def _key_is_credential_name(key: str, context: str = "assign",
                            value=None) -> bool:
    """One binding judgment for query / assignment / flag / JSON
    key names, over every spelling path of the one pipeline:
    camel-split and separator-only tokenization, each also
    leet-folded (t0ken / p4ssword / api_k3y judge as the
    subject). ``value`` is not judged here: a strong-form
    value refuses in _scan_text whatever the name, and a
    descriptive name with an ordinary value passes
    (decision A).

    Root-layer pipeline invariant (B-TEST-R46 gate 4,
    falsifiable -- a counterexample name at any stage
    refutes the stage claim):

    Stage 0, normalization (never decides alone): a
    leading digit run before a recorded word of length
    >= 4 is instance numbering and is rewritten to the
    same digits trailing that word (2department_key and
    2_meadow_key judge as department2_key / meadow2_key);
    a digit run before a short stem is a protocol name
    (2fa / 3des / 8021x kin) and passes through to the
    stage-2 protocol evidence class. One tail-core fixed
    point (_tail_core) reduces a credential tail under
    any depth of digit-run / plural-s / roman-numeral /
    spelled cardinal-ordinal iteration to that tail
    (key2s2s2s / keyiis / tokentwo / secrettwo2s /
    codeiviv judge as key / token / secret / code), in
    separated, fused and whole-name position alike, and
    a pure numbering segment after a tail segment
    (token_two kin) drops in the same step. Strong
    tails refuse for every base at any depth; weak
    key/code judge the reduced base.

    Stage 1, semantic-subject (_semantic_subject_name):
    recorded-sense subject evidence over the joined base
    (tail stripped once, fixed-point numbered/plural
    candidates, prefix transparency, derivation algebra)
    refuses. This stage alone decides every name whose
    base carries subject sense-class evidence, including
    novel siblings of named cases, because the evidence
    is sense class, not a word list. The R48/R50 classes
    are decided here by the same evidence: s-final bound
    labels (status / business kin), access/device
    operated and service surfaces (interface / screen /
    handset / vehicle / telescope kin) and
    organization-subdivision bases (department kin)
    refuse a weak tail in every form; an iterated or
    plural weak tail refuses for core, s-final
    legal-face and payer-kin bases separator-
    transparently at any depth (tenantkeys /
    tenant_keys / tenant_key2s2s2s2s kin) while a plain
    weak tail judges the base; compositional spelled
    numbering over the full closed cardinal/ordinal
    class (twentyone / millionth kin) is instance
    numbering for subject / org / payer-suffix bases
    (twentyone_department / tenanttwentyone kin) and
    transparency for legal / payer-kin-prefix / manner
    bases (twentyone_tenant kin), digit instance
    numbering staying distinct (tenant2 / boarder2 /
    occupant2 kin); and a bare bound name in the
    payer-kin, s-final-subject or access/device class
    refuses like its numbered forms (tenant / occupant /
    glass / status kin), while a bare s-final
    legal-face, -ness or manner word allows like its
    weak-tail form (harness / press / darkness kin).

    Stage 2, semantic-legal (_semantic_legal_name): only
    reached when stage 1 did not refuse; only for weak
    tails (key / code / name / count, iterated forms
    included); recorded legal sense-class evidence
    allows, overriding any legacy refusal. Strong tails
    (token / secret / password / credential / auth) never
    reach an allow here. A generic known word with no
    legal sense-class evidence gets no allow and falls
    through. The R48/R50 legal faces are decided here by
    primary-sense / derivation evidence: recorded -ss
    whole words (press kin) and -ness quality
    derivations (darkness kin), -ally / -ically manner
    derivation (basically / electronically kin),
    compositional spelled-prefix transparency restoring
    the payer-kin legal face (twentyone_tenant /
    occupant kin), and generic workplace-establishment
    primary evidence under digit numbering (office2
    kin).

    Stage 3, legacy grammar (_is_subject_name /
    _fused_subject_name, incl. _credential_head): decides
    exactly the residue -- names where stage 1 found no
    subject evidence and stage 2 found no legal evidence,
    plus JSON keys whose tail is not a credential tail
    (stages 1-2 skipped: structural schema names). Its
    refuse is final and its allow is final; it can never
    override a stage 1 refuse or a stage 2 allow.

    The -ly family is decided by base class at every
    stage, never by enumerating -ly words: stage 1
    derivation algebra refuses -ly over a person /
    authority / credential-tail base (secretly / kingly /
    nunly kin), stage 2 allows manner -ly on recorded
    adverb + quality-adjective base evidence (swiftly /
    safely kin; chiefly has no quality-adjective base)
    and recorded legal -ly; the
    residue reaches legacy _ly_subject inside
    _credential_head, which re-judges the bare stem
    against the same stem-evidence classes that judge
    the un-derived head (core / access / qualifier /
    relation / occupation / energy / access-domain), so
    a novel -ly form inherits its stem verdict
    (friarly refuses with friar; courtly allows as the
    recorded legal compound) without being listed.
    """
    # Semantic layer judges explicit text/query/flag binding
    # and credential-tail JSON keys; structural manifest
    # field names (name/author/interface kin) are schema,
    # not subject binding, in JSON-key context.
    if isinstance(value, str) and _is_placeholder(value, "strong"):
        return False
    # Leading-digit numbering normalization (B-TEST-R46
    # gate 2): a digit run in front of a recorded word is
    # instance numbering and judges exactly as the same
    # digits trailing that word (2department_key /
    # 2_meadow_key as department2_key / meadow2_key), in
    # every stage below. A digit run in front of an
    # unrecorded stem is a protocol name (2fa / 3des kin)
    # and is left for the legacy grammar.
    _lead = re.match(
        r"^(\d+)[-_. ]*([A-Za-z][a-z]+)"
        r"(?=$|[-_. /\\]|[A-Z0-9])", key)
    if _lead and len(_lead.group(2)) >= 4 \
            and _lead.group(2).lower() in _KNOWN_WORDS:
        key = (_lead.group(2) + _lead.group(1)
               + key[_lead.end():])
    if context != "json" or _tail_core(
            re.split(r"[-_. /\\]+", key.lower())[-1]) \
            is not None or _fixed_point_candidates(
                re.split(r"[-_. /\\]+", key.lower())[-1]) \
            & _CRED_TAILS \
            or key.lower().endswith(tuple(_CRED_TAILS)):
        if _semantic_subject_name(key, context):
            return True
        if _semantic_legal_name(key):
            return False
    seen = set()
    seen_names = set()
    leet_forms = (False, True) if (
        re.search(r"[0-9][A-Za-z]", key)
        or "@" in key or "$" in key) else (False,)
    for camel in (True, False):
        for leet in leet_forms:
            name = key.translate(_LEET) if leet else key
            if (camel, name) in seen_names:
                continue
            seen_names.add((camel, name))
            tokens = tuple(_name_tokens(name, camel=camel))
            if tokens in seen:
                continue
            seen.add(tokens)
            if _is_subject_name(list(tokens)):
                return True
            if len(tokens) == 1 and _fused_subject_name(
                    tokens[0].rstrip("0123456789")
                    or tokens[0]):
                return True
    return False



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


def _is_credential_key(key: str, value=None) -> bool:
    """JSON keys judge by the identical explicit-binding rule as
    query / assignment / flag names (decision A): a core subject
    bound to a scalar, list, or container value refuses
    (apiKey / token / credentials: {...}); a descriptive or
    metadata name passes and its inner keys judge separately
    (session: {...}, tokenCount: 5, secretName: "demo"). The
    connector auth field (auth: oauth / api_key / none) is the
    one structural scalar exemption, like auth=login in a query.
    A strong-form value under any key refuses in _scan_text."""
    if key == "auth" and isinstance(value, str) and \
            value in _AUTH_TYPES:
        return False
    if isinstance(value, dict) and \
            _name_tokens(key) in (["session"], ["auth"]):
        return False
    return _key_is_credential_name(key, "json", value)


def _reject_credential_keys(manifest: dict) -> None:
    """Any credential-named key anywhere in the raw manifest is 400.
    mcpServers keys are server names (judged as slugs later), not
    field names, so that one level is exempt from the key rule.
    Non-string keys anywhere are wrong type."""
    # Strong-form values refuse in the raw manifest too, under
    # any key including unknown/stripped fields (decision A
    # layer 1, "strongform" mode: shape only, no name binding,
    # so args adjacency and prose discussion are not misjudged;
    # binding is judged on the normalized manifest).
    stack = [(manifest, True, True)]
    while stack:
        obj, is_top, scan_values = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str):
                    raise PluginError(400, "manifest keys must be strings")
                if is_top and k == "mcpServers" and isinstance(v, dict):
                    for srv_name, srv in v.items():
                        if not isinstance(srv_name, str):
                            raise PluginError(
                                400, "manifest keys must be strings")
                        stack.append((srv, False, True))
                    continue
                if _is_credential_key(k, v):
                    raise PluginError(
                        400, "manifest must not carry credentials "
                             f"({k})")
                child_scan = scan_values
                if child_scan and isinstance(v, str):
                    _scan_text(v, "manifest", "strongform")
                stack.append((v, False, child_scan))
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                if scan_values and isinstance(item, str):
                    _scan_text(item, "manifest", "strongform")
                stack.append((item, False, scan_values))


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
    bracket = re.match(r"<([A-Za-z][\w-]*)>(.*)$", v, re.S)
    if bracket and bracket.group(1).lower() in (
            _UNIVERSAL_PLACEHOLDERS | _PROSE_PLACEHOLDERS):
        # Adjacent placeholder assignments with no separator
        # (api_key=<redacted>token=<redacted>supported kin):
        # the bracketed placeholder is the value, the rest
        # is the next assignment / prose word, judged on
        # its own placeholder evidence. A bare remainder
        # with no assignment shape is not a placeholder.
        rest = bracket.group(2).strip().strip("\"'`,;")
        if not rest or rest.lower() in _PROSE_PLACEHOLDERS:
            return True
        assign = re.match(
            r"[A-Za-z][\w.-]*\s*[:=]\s*(.+)$", rest, re.S)
        if assign and _is_placeholder(assign.group(1), mode):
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
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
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
    r"[?&#;]([A-Za-z0-9][A-Za-z0-9_.\-\[\]]{0,60})\s*[:=]\s*[\"']?"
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
    "jsessionid", "phpsessid", "code", "sid", "jwt",
    "cfid", "cftoken",
}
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
    known_segments = sum(
        1 for seg in alpha
        if seg.lower() in _NAME_VOCAB
        or seg.lower() in _DESCRIPTIVE_COMPOUND_HEADS)
    if len(alpha) >= 3 and known_segments < 2 and not (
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
    if rotated != text and re.search(
            r"sk[-_.]|gh[pousr]_|AKIA|BEGIN [A-Z ]*PRIVATE KEY|"
            r"xox[baprs]-|glpat-|github_pat_", rotated):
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
        if _strong_value_shape(variant, mode):
            refuse()
        for m in (_USERINFO.finditer(variant)
                  if "://" in variant else ()) :
            # ssh://git@host is a username-only clone URL, not a
            # credential; every other userinfo form refuses.
            low = m.group(0).lower()
            if not (low.startswith("ssh://")
                    and ":" not in low[6:-1]):
                refuse()
        if "@" in variant and _USERINFO_REL.search(variant):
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
        if mode == "strongform":
            continue
        # single pair parser: query, fragment and path parameters
        # in every field share this one judgment and the one
        # auth-action exception (B4-R4a/R4c).
        for m in _PAIR.finditer(variant):
            k, v = unquote(m.group(1)), unquote(m.group(2))
            if _norm_key(k) == "auth" and \
                    v.lower().strip("\"'`,;.") in _AUTH_ACTIONS:
                continue
            if (_key_is_credential_name(k, "query", v)
                    or _norm_key(k) in _CRED_QUERY_KEYS) and not \
                    _is_placeholder(v, mode):
                refuse()
        for m in _ASSIGN.finditer(variant):
            key, value = m.group(1), m.group(2)
            # Flag boundary: "run --primary_key=<v>" reaches
            # here as name="run --primary_key"; the flag
            # name is the segment after --, the leading verb
            # is not part of the name (B4-R6b-R1-R1-R1 legit
            # key compounds pass in flag position like every
            # other path). A spaced dashdash in prose
            # ("session -- value: <v>") is not a flag
            # boundary and keeps the full name.
            flag_name = re.search(
                r"\s--([A-Za-z][A-Za-z0-9_.-]*)$", key)
            if flag_name:
                key = flag_name.group(1)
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
                if len(segs) == 1 and segs[0] in _METADATA_TAILS:
                    # Overlapping suffix match of a metadata
                    # phrase (auth endpoint https://... kin):
                    # the longer name judges the reference,
                    # the bare metadata tail does not re-judge
                    # it as a bound access surface.
                    continue
                key = " ".join(segs)
            if re.split(r"[-_. \t/+\\]+", key.strip().lower())[-1] in (
                    "authorization", "auth") and \
                    value.lower().strip("\"'`,;.") in (
                        "bearer", "basic") + tuple(_AUTH_ACTIONS):
                continue  # scheme/action word, not a value
            if key.strip().lower() in _DESCRIPTIVE_COMPOUND_HEADS \
                    and key.strip().lower() in _METADATA_TAILS \
                    and m.start(1) > 0 \
                    and variant[m.start(1) - 1] == ".":
                # Overlapping suffix match of a dotted
                # classification name (session.status kin):
                # the longer name judges the slot, the bare
                # metadata head does not re-judge it.
                continue
            if key.strip().lower() in _METADATA_TAILS \
                    and re.match(r"https?://", value):
                # Metadata reference assignment (endpoint:
                # https://... kin, incl. the overlapping
                # suffix match of token endpoint: https://):
                # the URL is where it lives, not a bound
                # credential value.
                continue
            _sep = variant[m.end(1):m.start(2)]
            if _key_is_credential_name(
                    key,
                    "assign" if "=" in _sep else "label",
                    value) \
                    and not _is_placeholder(value, mode):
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
                if _key_is_credential_name(key, "flag", value):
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
        nxt = args[i + 1] if i + 1 < len(args) else None
        if not (flag and _key_is_credential_name(
                flag.group(1), "flag", nxt)):
            _scan_text(arg, label, "strong")
        if flag and _key_is_credential_name(
                flag.group(1), "flag", nxt):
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

    # A strong form split across adjacent elements is still
    # stored and echoed whole (["sk-", "live..."], a card in
    # four elements, a JWT or entropy string in two): scan
    # every adjacent pair and the full join, no-separator and
    # space forms, shape-only so a legit flag + value pair is
    # not re-judged as a binding.
    joins = []
    for i in range(len(args) - 1):
        joins.append(args[i] + args[i + 1])
        joins.append(args[i] + " " + args[i + 1])
    if len(args) > 2:
        joins.append("".join(args))
        joins.append(" ".join(args))
    for joined in joins:
        _scan_text(joined, label, "strongform")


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
