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
from app._word_lexicon import WORDS as _LEXICON_WORDS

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
    "pass", "ses", "sess", "sessid", "jsessionid", "phpsessid",
    "sessionkey", "sesskey", "aspsessionid", "cfid", "cftoken",
    "passcode", "jwt", "sid", "csrf", "xsrf", "signature", "key",
    # Bare credential / payment / identity stems (round-7):
    # the stem alone is the value, fused spelling included
    # (mnemonic, cvv, ssn, iban, cardnumber, creditcard,
    # bankaccount, taxid kin); metadata tails still describe
    # it (cvv_status, credit_card_type pass in _classify_name).
    "mnemonic", "cvv", "cvc", "ssn", "iban", "cardnumber",
    "creditcard", "debitcard", "bankcard", "bankaccount",
    "accountnumber", "routingnumber", "socialsecuritynumber",
    "taxid", "passportnumber", "driverlicense",
    "driverslicense", "licensenumber",
}
_CREDENTIAL_KEY_SUFFIXES = (
    "token", "secret", "password", "passwd", "apikey", "privatekey",
    "accesskey", "authkey", "signingkey", "encryptionkey",
    "passphrase", "credential", "credentials", "sessid", "sessionid",
    "sesskey", "sessionkey", "mnemonic",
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
    "signature", "sig", "sign", "csrf", "xsrf", "cert",
    "certificate", "pin",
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
# Auth-family heads (B4-R6a-R2-R1): an auth-protocol stem
# class, not a one-member set -- oauth / openid / webauthn /
# kerberos / fido / ldap / radius / saml / sso / passkey kin
# are not generic weak prefixes like user/app: a protocol
# stem joined to a carrier or credential noun (openid_code,
# kerberos_ticket, fido_value) is a credential name, while
# protocol server/host/state/provider/endpoint/redirect_uri
# reference tails stay legit. Judged as stems in every step
# of the one pipeline (carrier compound, noun compound,
# representation, count), fused and separated alike.
_AUTH_FAMILY_HEADS = {
    "oauth", "openid", "openidconnect", "oidc", "webauthn",
    "webauth", "kerberos", "fido", "fido2", "u2f", "ctap",
    "ldap", "radius", "saml", "sso", "passkey", "cas",
    "shibboleth", "scim", "spnego", "ntlm", "mtls", "eap",
    "tacacs", "diameter", "authenticator", "onetime",
    # Protocol kin (B4-R6a-R2-R1-R1): GSSAPI / Kerberos
    # abbreviations, SASL / SCRAM, CHAP kin, EAP methods,
    # PAKE family, digest / basic schemes, STS / IdP kin,
    # login kin and IdP vendors are one auth-protocol stem
    # class, judged in every pipeline step like oauth /
    # openid: joined to a carrier or credential noun they
    # refuse (gssapi_code, okta_value, digest_code,
    # login_code, 2fa_token), reference tails stay legit
    # (okta_domain, krb5_realm, eap_method, login_url).
    "gssapi", "krb5", "krb", "sasl", "scram", "chap",
    "mschap", "mschapv2", "pap", "peap", "ttls", "eapol",
    "8021x", "digest", "basic", "srp", "opaque", "sphinx",
    "spake", "spake2", "sae", "jpake", "pake",
    "sts", "idp", "2fa", "twofactor", "multifactor",
    "login", "signin", "signout", "identity", "federation",
    "federated", "negotiate", "hotp", "psk", "leap",
    "adfs", "okta", "cognito", "keycloak", "digid",
    "bankid", "eidas", "fedid", "auth0", "onelogin", "duo",
    "forgerock", "pingidentity", "ping", "entra",
    "entraid", "azuread", "mitid", "itsme", "bundid",
    "franceconnect", "idme", "yubikey", "securid",
}
_CRED_CARRIERS = {
    "value", "val", "v", "data", "code", "link", "payload", "blob",
    "content", "raw", "body", "text", "bytes", "str", "string",
    "json", "otp", "hash", "digest", "material", "seed", "salt",
    "b64", "txt", "encoded", "cipher", "nonce", "assertion",
    # Encoding / transform forms carry the same value in another
    # spelling (B4-R6b): a stem fused/separated with any of these
    # is a carrier name, one family, not per-variant patches.
    "hex", "base64", "base32", "base58", "base16", "b64url",
    "base64url", "b32", "b58", "b16", "urlencoded", "urlencode",
    "pct", "pctencoded", "percent", "percentencoded", "esc",
    "escape", "escaped", "obfuscated", "encrypted", "ciphertext",
    "ciphered", "decrypted", "plaintext", "cleartext",
    "unencrypted", "rot13", "compress", "compressed", "unicode",
    "hashed", "md5", "sha1", "sha256", "sha512",
    # Transform / container / material-format family
    # (B4-R6b-R1), one class with the digit-pattern forms
    # (base<digits> / b<digits> / sha<digits> / rot<digits> /
    # md<digits> / crc<digits>, judged structurally in
    # _segment_fused, never enumerated): compression,
    # text-encoding and credential-material container
    # spellings carry the same value in another form.
    "bech32", "bech32m", "crockford", "zlib", "gzip",
    "deflate", "inflate", "gunzip", "brotli", "zstd", "lzma",
    "bz2", "bzip2", "snappy", "lz4", "punycode",
    "quotedprintable", "qp", "mime", "pem", "der", "asn1",
    "xor", "uuencode", "xxencode", "yenc", "binhex", "idna",
    "pkcs8", "pkcs12", "p12", "pfx", "jwk", "x509", "spki",
    "hmac", "blake2", "blake3", "keccak", "ripemd", "crc32",
    "crc16", "adler32",
    # Representation family spellings (B4-R6b-R1-R1) for fused
    # segmentation: compression / charset / KDF / cipher /
    # asymmetric / hash / archive / mode / container / format
    # forms carry the same value in another spelling. The
    # decision is structural (see _classify_name): a
    # credential segment joined to any non-reference suffix
    # refuses, listed here or not; this vocabulary only makes
    # fused keyxz / tokenutf8 / passwordbcrypt tokenize the
    # same way separated key_xz / token_utf8 do. A carrier
    # alone or after a non-credential head (file_xz,
    # text_utf8, charset_utf8, data_yaml) stays legit.
    "xz", "utf", "ascii", "latin", "ebcdic", "bcrypt",
    "argon", "argon2id", "scrypt", "pbkdf", "pbkdf2", "aes",
    "des", "3des", "rc", "chacha", "salsa", "blowfish",
    "twofish", "camellia", "serpent", "rsa", "ecdsa", "ecdh",
    "ecdhe", "dsa", "dh", "ed25519", "ed448", "x25519",
    "x448", "curve25519", "secp256k1", "shake", "whirlpool",
    "murmur", "blake2b", "blake2s", "uu", "7z", "zip", "tar",
    "gz", "bz", "lzo", "zpaq", "lz4frame", "cmac", "gcm",
    "cbc", "ecb", "ctr", "ofb", "cfb", "xts", "ocb", "siv",
    "poly1305", "salted", "digested", "mac", "tag", "iv",
    "keystore", "keyring", "vault", "armor", "armored", "pgp",
    "gpg", "openssh", "pkcs", "jwe", "jws", "cose", "cbor",
    "msgpack", "protobuf", "bson", "yaml", "toml", "ini",
    "xml", "csv", "tsv", "plist", "pickle", "avro", "thrift",
    "proto", "cer", "crt", "binary", "octal", "sm2", "sm3",
    "sm4", "oaep", "pss",
    # Credential transport forms (B4-R6 round-6): phrase /
    # word / mnemonic / ticket carry the value when joined
    # to a credential-semantic head (seed_phrase, magic_word,
    # wallet_mnemonic, confirm_ticket); with a classification
    # or object head they stay legit (catch_phrase,
    # stop_word, event_ticket), judged in
    # _head_has_carrier_compound, never as value carriers.
    "phrase", "word", "mnemonic", "ticket",
}
_CRED_NOUNS = {
    "key", "secret", "token", "password", "passwd", "pwd", "pass",
    "passphrase", "credential", "credentials", "cred", "creds",
    "cookie", "auth", "session", "bearer", "signature", "cert",
    "certificate", "apikey", "otp", "totp", "mfa", "pin",
    "ticket", "grant", "nonce", "mnemonic", "cvv", "cvc",
    "ssn", "iban",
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
    # Endpoint family (B4-R6d): server/host describe where auth
    # happens, like url/uri/endpoint, never carry a value.
    "server", "host", "hostname",
    # Count / aggregate family (B4-R6c): totals, averages,
    # attempts and usage describe how many, never carry one.
    "total", "average", "avg", "qty", "quantity", "attempt",
    "attempts", "usage", "quota", "budget", "capacity",
    "threshold", "remaining", "used", "peak", "concurrent",
    # Outcome-count nouns (B4-R6c-R1): failures / errors /
    # denials / lockouts / rejects / successes describe how
    # many, like attempts/totals; a carrier after them still
    # refuses (auth_failure_code), the noun alone passes.
    "failure", "failures", "error", "errors", "denial",
    "denials", "lockout", "lockouts", "reject", "rejects",
    "rejection", "rejections", "success", "successes",
    "fail", "fails", "failed", "failing", "denied", "locked",
    "rejected", "succeeded", "successful", "unsuccessful",
    "errored", "timeouts",
    # Weak states (B4-R6b定性): masked/redacted describe a
    # display state like status; a carrier after them still
    # refuses (token_masked_value), the state alone passes.
    "masked", "redacted",
    # Reference tails (B4-R6c-R1-R1): algorithm / store /
    # redirect / callback / login / realm / kid / flow /
    # subject / claim describe or locate a credential like
    # type/file/path do, never carry one (key_algorithm,
    # token_algorithm, auth_algorithm, oauth_redirect_uri,
    # kerberos_realm, jwt_kid pass; a carrier before them
    # still refuses, see the hash_type rule in
    # _classify_name). Descriptor tails (less / free /
    # optional / hidden / visible) describe a state like
    # masked/redacted (passwordless, token_optional pass).
    "algorithm", "store", "redirect", "callback", "login",
    "logout", "realm", "kid", "less", "flow", "subject",
    "claim", "environment", "region", "optional", "free",
    "hidden", "visible", "readonly",
    # Reference tails (B4-R6b-R1-R1-R1): fingerprint /
    # thumbprint / jwks / discovery / metadata / principal /
    # keytab / kdc / dn and the date / purpose / owner /
    # tenant kin describe or locate a credential like
    # type / file / path do, never carry one
    # (key_fingerprint, oauth_jwks_uri, kerberos_principal,
    # ldap_bind_dn, key_expiry_date, token_purpose,
    # key_owner, token_tenant pass; a carrier before or
    # after them still refuses). One reference class, not
    # per-name exemptions: identity / location / time /
    # ownership / classification nouns alike.
    "fingerprint", "thumbprint", "jwks", "metadata",
    "discovery", "principal", "keytab", "kdc", "dn", "rdn",
    "cn", "ou", "dc", "spn", "upn", "base", "bind", "date",
    "time", "timestamp", "purpose", "owner", "tenant",
    "organization", "organisation", "org", "project",
    "workspace", "namespace", "zone", "username", "group",
    "role", "category", "kind", "class", "label", "title",
    "description", "comment", "note", "notes", "vendor",
    "product", "platform", "protocol", "scheme", "address",
    "port", "document", "configuration", "config",
    "settings", "options", "option", "preference",
    "preferences", "attribute", "attributes", "property",
    "properties", "field", "fields", "column", "table",
    "database", "schema", "index", "bucket", "collection",
    "created", "updated", "modified", "at", "from", "until",
    "on", "in", "to", "for", "by", "with", "as",
    "serial", "form", "button",
    "before", "after", "mechanism", "mechanisms",
    "iterations", "iteration", "rounds", "cost", "factor",
    "factors", "checksum", "etag", "public", "external",
    "internal", "local", "remote", "primary", "secondary",
    "main", "amount", "currency", "language", "locale",
    "country", "city",
}
# Count modifiers (B4-R6c): a quantifier/aggregate/direction
# word in front of a plural stem is a count name (max_sessions,
# input_tokens, number_of_sessions), fused/separated/camel alike.
_COUNT_MODIFIERS = {
    "max", "maximum", "min", "minimum", "total", "avg",
    "average", "peak", "used", "remaining", "num", "number",
    "of", "concurrent", "active", "daily", "weekly", "monthly",
    "yearly", "hourly", "input", "output", "user", "users",
    "current", "open", "expired", "valid", "invalid", "unique",
    "distinct", "new", "created", "issued", "revoked",
    "allowed", "available", "idle", "busy", "live", "alive",
    "failed", "per", "all",
}
_COUNT_TAILS = {
    "count", "total", "average", "avg", "qty", "quantity",
    "attempt", "attempts", "limit", "max", "maximum", "min",
    "minimum", "usage", "remaining", "used", "peak",
    "failure", "failures", "error", "errors", "denial",
    "denials", "lockout", "lockouts", "reject", "rejects",
    "success", "successes",
}
_BARE_CODE_NAMES = {"otp", "totp", "mfa", "pin"}
# Legit words that merely end in a short stem spelling.
_LEGIT_STEM_HEADS = {
    "compass", "monkey", "donkey", "turkey", "hockey", "keyboard",
    "publickey",
}
# Data-key qualifier heads (B4-R6b-R1-R1-R1): a qualifier
# joined to the key noun names a data-structure key, not a
# credential (primary_key, sort_key, cache_key, foreign_key,
# partition_key, dedup_key, idempotency_key pass in every
# path, fused primarykey alike); a credential head joined
# to key still refuses (api_key, secret_key, session_key),
# and an unknown head joined to key still refuses
# (foo_key, foobar_key). Reference segments, one class.
_KEY_QUALIFIERS = {
    "primary", "foreign", "unique", "composite", "candidate",
    "alternate", "alternative", "natural", "surrogate",
    "sort", "partition", "shard", "row", "cache", "dedup",
    "dedupe", "idempotency", "idempotent", "bucket", "range",
    "cluster", "clustering", "distribution", "routing",
    "index", "lookup", "search", "group", "grouping", "join",
    "map", "dictionary", "dict", "object", "record",
    "document", "item", "entry", "storage", "hot", "public",
}
# Object / reference heads: known non-credential nouns that
# may sit between a credential segment and a reference or
# state tail (session_device_id, session_browser_id,
# session_record_id, session_plugin_id, token_device_state
# pass); an unknown segment in the same place before a weak
# state tail refuses (token_foo_state, key_foo_state).
_OBJECT_REFERENCE = {
    "device", "browser", "record", "plugin", "application",
    "resource", "object", "item", "entry", "document",
    "channel", "message", "event", "job", "task", "product",
    "customer", "member", "employee", "vendor", "supplier",
    "store", "shop", "site", "page", "post", "article",
    "image", "video", "audio", "media", "file", "folder",
    "directory", "service", "provider", "project",
    "workspace", "organization", "organisation", "org",
    "team", "group", "role", "permission", "feature",
    "module", "component", "widget", "window", "screen",
    "mobile", "desktop", "laptop", "tablet", "phone",
    "computer", "machine", "node", "cluster", "region",
    "zone", "network", "wifi", "wireless", "ethernet",
    "hardware", "software", "system", "platform", "runtime",
    "process", "thread", "worker", "queue", "topic",
    "stream", "table", "column", "row", "field", "schema",
    "database", "collection", "bucket", "index", "cache",
    "primary", "foreign", "unique", "composite", "sort",
    "partition", "shard", "dedup", "idempotency", "range",
    "routing", "lookup", "search", "join", "map", "dict",
    "dictionary", "storage", "hot", "candidate", "natural",
    "surrogate", "alternate", "alternative", "clustering",
    "distribution", "grouping", "dedupe", "idempotent",
    "miss", "request", "close", "boss", "tenant",
    "category", "owner", "purpose", "date", "fingerprint",
    "client", "user", "account", "email", "profile", "home",
}
# Bare-code purpose heads (B4-R6a-R2-R1-R1): code joined to
# a credential-purpose head refuses in every path
# (confirmation_code, activation_code, reset_code,
# security_code, invite_code, redeem_code, claim_code,
# pairing_code, unlock_code, coupon_code, promo_code,
# gift_code, voucher_code, license_code,
# registration_code, device_code, user_code); reference /
# classification code heads stay legit (failure_code,
# error_code, status_code, country_code, zip_code,
# source_code, qr_code, product_code). Purpose alone or
# with a reference tail stays legit (coupon_type,
# reset_url, confirmation_status, gift_card).
_CODE_PURPOSE_HEADS = {
    "confirmation", "activation", "reset", "security",
    "safety", "invite", "invitation", "redeem", "redemption",
    "claim", "pairing", "unlock", "coupon", "promo",
    "promotion", "gift", "voucher", "license", "licence",
    "registration", "signup", "enrollment", "enrolment",
    "approval", "consent", "validation", "authentication",
    "magic", "temporary", "temp", "entry", "door", "gate",
    "alarm", "safe", "lock", "discount", "offer", "deal",
    "reward", "membership", "subscription", "welcome",
    "onboarding", "device", "user", "confirm", "activate",
    "register", "enroll", "pair", "rescue", "checkin",
    "validate", "approve", "subscribe", "verify",
    "verification", "recover", "restore", "access", "vault",
    "emergency", "sos", "panic", "duress", "distress",
}
# Network identifiers that merely end in the sid spelling
# (B4-R6a-R3-R1-R1): ssid / bssid / essid / capsid are
# Wi-Fi identifiers and a common English word, not session
# ids; fused stem+sid refusals (foosid, devicesid,
# serversid) and separated *_sid are unchanged.
_LEGIT_SID_WORDS = {"ssid", "bssid", "essid", "capsid"}
# Common English words that merely contain a stem
# spelling (keyboard, author, passenger, pineapple,
# signal, sidecar, bypass, certain kin): legit fused
# names, segmentable as one reference token.
_LEGIT_FUSED_WORDS = {
    "possession", "obsession", "accession", "concession",
    "secession", "precession", "procession", "succession",
    "authentic", "authenticate", "authenticated",
    "authenticates", "authenticating", "authenticator",
    "authentication", "authenticity", "author", "authors",
    "authored", "authoring", "authority", "authorities",
    "authorship", "authorize", "authorized", "authorizes",
    "authorizing", "tokenizer", "tokenization", "tokenism",
    "secretary", "secretariat", "secretive", "secretion",
    "keyboard", "keynote", "keystone", "keyhole", "keyless",
    "keylike", "keyline", "keyman", "keymap", "keymark",
    "keypad", "keyphone", "keypunch", "keyring", "keyset",
    "keyshape", "keyshift", "keyside", "keystroke",
    "keyswitch", "keytag", "keytape", "keytone", "keytool",
    "keytop", "keytown", "keytrack", "keytree", "keyup",
    "keyway", "keywest", "keywheel", "keyword", "keywords",
    "keywork", "keyyard", "keychain", "monkey", "donkey",
    "turkey", "hockey", "turnkey", "latchkey", "lowkey",
    "publickey", "passport", "passwordless", "passenger",
    "passion", "passive", "passbook", "passable", "passably",
    "passage", "passalong", "passband", "passcard",
    "passel", "passer", "passerby", "passim", "passing",
    "passivate", "passivated", "passivation", "passivity",
    "passless", "passline", "passlist", "passman",
    "passment", "passometer", "passover", "passpartout",
    "passpath", "passpeak", "passpoint", "passproof",
    "passrate", "passreader", "passroom", "passsheet",
    "passsight", "passsign", "passtime", "passtouch",
    "passup", "passway", "passweb", "bypass", "compass",
    "surpass", "trespass", "underpass", "overpass",
    "credentialed", "accessory", "accessible", "clientele",
    "clientless", "clientlike", "clientship", "refreshment",
    "refreshing", "mastermind", "masterpiece", "masterful",
    "masterclass", "masterwork", "masterplan",
    "masterstroke", "capabilities", "capability",
    "certification", "certain", "certainly", "certainty",
    "certify", "certified", "certifiable", "sessional",
    "privately", "worksession", "subsession",
    "intersession", "multisession", "presession",
    "postsession", "pineapple", "pinball", "pincushion",
    "pinpoint", "pinpointed", "pinstripe", "pinwheel",
    "pinhead", "pinhole", "pinion", "pink", "pinky",
    "pinnacle", "pinned", "pinning", "pins", "pint",
    "pinto", "pinup", "pinworm", "pinata", "pinboard",
    "pincers", "pinch", "pine", "pined", "pines", "ping",
    "pings", "pinkeye", "pinless", "pinlike", "pinna",
    "pinnate", "pinniped", "pinny", "pinprick", "pinscher",
    "pinsetter", "pintail", "pintle", "signal", "signals",
    "signaled", "signaling", "signaller", "signally",
    "sign", "signed", "signer", "signet", "significance",
    "significant", "significantly", "signification",
    "signified", "signifies", "signify", "signpost",
    "signboard", "signcraft", "signifier", "signifying",
    "signless", "signlike", "signman", "signoff", "signon",
    "signsheet", "signshop", "signside", "signsize",
    "signstone", "signtalk", "signtune", "signtype",
    "signway", "signwork", "signyard", "sidecar",
    "sidewalk", "sideline", "sideshow", "sidestep",
    "sideways", "sideway", "siding", "sidereal", "sideboard",
    "sideburns", "sidekick", "sidelight", "sideman",
    "sidemen", "sidepiece", "sideroad", "sidesaddle",
    "sideslip", "sidestepped", "sideswipe", "sidetable",
    "sidetrack", "sidewall", "sideward", "sidewards",
    "sidewinder", "sidewise", "sidle", "sidled", "sidler",
    "sidles", "sidling", "sesame", "sesamoid", "sesamum",
    "apiary", "apical", "apiculture", "apiece", "apish",
    "tokyo", "tokamak", "tokay", "ssid", "bssid", "essid",
    "capsid", "ssids", "bssids", "essids", "capsids",
    "encode", "decode", "postcode", "hyperlink",
    "permalink", "barcode", "codex", "codec",
    # Sign-substring dictionary words (B4-R6 round-6):
    # design / assignment / signatory / chapter kin contain
    # a stem spelling inside a dictionary word, never a
    # credential segment; segmentable as one token in every
    # path (design_code, assignment_code, signatory_id,
    # chapter_code pass; token_sign still refuses).
    "design", "designs", "designed", "designer", "designers",
    "designing", "designate", "designated", "designation",
    "assignment", "assignments", "assign", "assigned",
    "signatory", "signatories", "resign", "resigned",
    "consign", "ensign", "insignia", "chapter", "chapters",
    "traffic", "signboard", "signage", "signoff", "signet",
    "signwriting", "signmaker", "resignation", "consignment",
    "designated",
}
# Weak state tails: a state/status/info tail exempts only
# a known head; an unknown segment before it, joined to a
# credential segment, refuses (token_foo_state,
# foobar_auth). Strong reference tails (id / file / type /
# url / name / fingerprint / ...) exempt an opaque object
# segment alike (session_foo_id, key_foo_file,
# token_foo_type).
_WEAK_TAILS = {
    "state", "status", "info", "detail", "details", "active",
    "valid", "validity", "masked", "redacted", "hidden",
    "visible", "enabled", "secure", "httponly", "samesite",
    "optional", "free", "less", "readonly", "based",
    "support", "auth", "login", "logout", "callback",
    "redirect", "flow",
}

# Credential channel / security heads (B4-R6 round-6): a
# channel or security head joined to a value carrier is a
# credential name in every path (email_code, phone_link,
# secure_value, download_code, wifi_code, home_code, fused
# emailcode / phonecode alike), whatever reference class
# the head also belongs to. Classification / result /
# locator heads joined to the same carriers stay legit
# (outcome_code, district_value, dress_code, author_code);
# the axis is the head semantic class, never a per-name
# exemption list.
_CHANNEL_SECURITY_HEADS = {
    "email", "mail", "sms", "phone", "telephone", "voice",
    "push", "call", "secure", "secured", "download",
    "wifi", "wireless", "bluetooth", "hotspot", "home",
    "garage", "doorbell", "intercom", "keypad", "wallet",
    "signed", "presigned",
    # Biometric security heads (round-7): the biometric
    # class judges as one security class in every pipeline
    # step, whatever classification field the spelling also
    # belongs to (fingerprint/face/thumbprint/faceid_code,
    # fingerprint_key, face_key refuse; key_fingerprint as a
    # metadata tail still passes). Security meaning wins a
    # collision with a classification word.
    "fingerprint", "thumbprint", "face", "faceid", "touchid",
    "palm", "palmprint", "iris", "retina", "retinal",
    "voiceprint", "handprint", "knuckleprint",
    "speakerprint", "facial", "ocular", "auditory",
    "vocal", "nasal", "oral", "dental", "visual",
    "olfactory", "gustatory", "tactile", "gait", "vein",
    "liveness", "captcha", "recaptcha", "hcaptcha",
    "turnstile",
    # Channel proper-name collisions (round-8): only
    # dictionary words that are also channel names stay
    # listed, so the channel reading wins the collision
    # (teams the channel, not team the group). A channel
    # proper name that is not a dictionary word
    # (facetime / whatsapp / webex / zulip / threema /
    # kakaotalk / mattermost kin) needs no listing: the
    # lexicon judge refuses it with a carrier or the key
    # noun exactly like a nonce head. Dictionary words
    # that are also channel names keep their named
    # reading only where already定案 (signal_code passes).
    "teams", "zoom", "slack", "discord", "skype",
    "telegram", "messenger", "hangouts",
}
# Protocol heads and vendor proper-name collisions
# (round-8): joined to a carrier or the key noun they are
# credential names (wpa_phrase, google_key); a reference
# tail stays legit (google_url). Only two classes stay
# listed: the protocol class (wpa / tls / biometric /
# crypto kin) and dictionary words that are also vendor
# proper names, where the vendor reading wins the
# collision (monday / notion / stripe kin, like teams).
# A vendor proper name that is not a dictionary word
# (shopify / airtable / hubspot / zendesk / trello /
# jira / clickup / basecamp / microsoft / github kin)
# needs no listing: the lexicon judge refuses it with a
# carrier or the key noun exactly like a nonce head.
# Vendor enumeration no longer decides any name.
_PROTOCOL_VENDOR_HEADS = {
    "wpa", "wpa2", "wpa3", "wep", "tls", "ssl", "biometric",
    "keystone", "crypto", "bitcoin", "ethereum",
    "google", "apple", "facebook", "amazon", "yahoo",
    "ledger", "netflix", "steam", "playstation",
    "nintendo", "disney", "twitch", "twitter", "notion",
    "oracle", "adobe", "intel", "stripe", "mastercard",
    "anthropic", "copilot", "mistral", "claude",
    "monday", "confluence", "outlook", "workday",
    "perplexity",
}
# Classification / result / locator / object heads: common
# nouns naming what a code or value classifies, results
# from, or locates -- outcome, decision, stage, district,
# grade, brand, batch, invoice, patient, teacher, dress,
# author, passage, sidecar kin, by semantic field (result,
# attribute, organisation, person role, place, thing,
# education, health, business, nature, arts, transport),
# never a credential channel, purpose, protocol or stem.
# An unknown head joined to a value carrier still refuses
# (foo_value, wpa_code, google_value).
_CLASSIFICATION_HEADS = {
    # result / outcome / decision
    "outcome", "decision", "action", "result", "finding",
    "verdict", "conclusion", "judgment", "judgement",
    "diagnosis", "symptom", "treatment", "procedure",
    "cause", "reason", "effect", "impact", "response",
    "answer", "question", "choice", "option", "selection",
    "preference", "feedback", "review", "rating", "score",
    "grade", "rank", "ranking", "level", "stage", "phase",
    "step", "priority", "severity", "risk", "quality",
    "status", "state", "condition", "situation", "event",
    "incident", "accident", "error", "failure", "success",
    "warning", "alert", "notice", "message", "signal",
    "design", "designer", "assignment", "signatory",
    "resign", "consign", "ensign", "insignia", "designate",
    "designation", "assign", "assigned", "traffic", "road",
    "street", "stop", "board", "chapter", "section",
    "clause", "paragraph", "sentence", "letter", "digit",
    "number", "amount", "quantity", "unit", "measure",
    "size", "weight", "height", "width", "depth", "length",
    "volume", "area", "distance", "speed", "temperature",
    "color", "colour", "shape", "style", "pattern", "brand",
    "model", "make", "version", "edition", "series", "batch",
    "lot", "order", "invoice", "receipt", "bill", "price",
    "cost", "fee", "rate", "ratio", "percent", "percentage",
    "tax", "discount", "total", "sum", "balance", "budget",
    "income", "expense", "revenue", "profit", "loss",
    "origin", "destination", "source", "target", "location",
    "position", "place", "site", "venue", "address",
    "district", "county", "province", "region", "zone",
    "city", "town", "village", "country", "nation", "island",
    "river", "lake", "ocean", "sea", "mountain", "forest",
    "park", "garden", "building", "house", "room", "floor",
    "window", "wall", "roof", "kitchen", "bathroom",
    "bedroom", "office", "shop", "store", "market", "bank",
    "hotel", "restaurant", "school", "college", "university",
    "hospital", "clinic", "library", "museum", "theatre",
    "theater", "cinema", "station", "airport", "port",
    "bridge", "tunnel", "factory", "farm", "field",
    "department", "division", "unit", "branch", "section",
    "team", "group", "club", "league", "company", "firm",
    "agency", "bureau", "council", "committee", "board",
    "court", "party", "union", "association", "society",
    "patient", "student", "teacher", "partner", "driver",
    "doctor", "nurse", "manager", "staff", "worker",
    "employee", "customer", "member", "author", "artist",
    "writer", "singer", "actor", "player", "parent",
    "child", "family", "person", "people", "human", "man",
    "woman", "boy", "girl", "friend", "guest", "visitor",
    "owner", "leader", "chief", "head", "officer",
    "professor", "scientist", "engineer", "lawyer", "judge",
    "farmer", "cook", "chef", "baker", "driver", "pilot",
    "captain", "soldier", "guard", "police", "firefighter",
    "dress", "shirt", "shoe", "hat", "bag", "coat", "suit",
    "skirt", "trousers", "jacket", "glove", "sock", "boot",
    "car", "bus", "train", "flight", "ship", "boat",
    "plane", "bicycle", "motorcycle", "truck", "van",
    "food", "drink", "fruit", "vegetable", "meat", "fish",
    "bread", "rice", "coffee", "tea", "wine", "beer",
    "animal", "dog", "cat", "bird", "horse", "cow", "pig",
    "sheep", "tree", "flower", "plant", "grass", "leaf",
    "book", "page", "story", "song", "movie", "film",
    "music", "photo", "picture", "image", "video", "audio",
    "game", "match", "race", "sport", "ball", "toy",
    "course", "class", "subject", "lesson", "exam", "test",
    "homework", "lecture", "seminar", "workshop", "program",
    "project", "task", "job", "work", "activity",
    "operation", "process", "method", "technique", "tool",
    "machine", "device", "equipment", "instrument",
    "product", "item", "goods", "material", "resource",
    "service", "feature", "function", "component", "module",
    "system", "platform", "network", "hardware", "software",
    "computer", "laptop", "tablet", "screen", "keyboard",
    "mouse", "printer", "camera", "watch", "clock", "phone",
    "passage", "sidecar", "barcode", "postcode", "zip",
    "postal", "area", "dial", "calling", "language",
    "currency", "form", "serial", "button", "meta",
    "profile", "server", "host", "state", "qr", "bar",
    "exit", "return", "http", "color", "failure", "error",
    "country", "tax", "reason", "result", "response",
    "source", "type", "category", "kind", "class", "label",
    "title", "name", "group", "role", "vendor", "supplier",
    "product", "platform", "record", "object", "entry",
    "document", "channel", "message", "event", "job",
    "task", "customer", "member", "employee", "store",
    "shop", "site", "page", "post", "article", "image",
    "video", "audio", "media", "file", "folder", "directory",
    "service", "provider", "project", "workspace", "org",
    "team", "feature", "module", "component", "widget",
    "window", "screen", "desktop", "laptop", "tablet",
    "computer", "machine", "node", "cluster", "region",
    "zone", "hardware", "software", "system", "runtime",
    "process", "thread", "worker", "queue", "topic",
    "stream", "table", "column", "row", "field", "schema",
    "database", "collection", "bucket", "index", "cache",
    "tenant", "owner", "purpose", "date", "fingerprint",
    "account", "ethernet", "windows", "window", "meta",
    "catch", "search", "exact", "stop", "support", "help",
    "movie", "train", "flight", "concert", "theatre",
    "theater", "season", "episode", "chapter", "volume",
    "issue", "edition", "author", "editor", "publisher",
    "artist", "album", "track", "genre", "format", "medium",
    "channel", "station", "network", "program", "show",
    "weather", "climate", "season", "month", "week", "day",
    "year", "time", "date", "hour", "minute", "second",
    "morning", "evening", "night", "today", "tomorrow",
    "health", "disease", "illness", "injury", "pain",
    "blood", "heart", "brain", "body", "eye", "ear", "hand",
    "foot", "head", "face", "hair", "skin", "bone",
    "science", "history", "geography", "math", "physics",
    "chemistry", "biology", "economics", "politics",
    "culture", "religion", "philosophy", "literature",
    "poetry", "novel", "drama", "comedy", "tragedy",
    "energy", "power", "electric", "solar", "wind", "water",
    "fire", "earth", "air", "metal", "wood", "stone",
    "glass", "plastic", "paper", "gold", "silver", "iron",
    "steel", "copper", "oil", "gas", "coal", "diamond",
    "harvest", "festival", "wedding", "birthday", "holiday",
    "vacation", "journey", "adventure", "mystery", "treasure",
    "castle", "palace", "temple", "church", "prison",
    "police", "fire", "ambulance", "storm", "rain", "snow",
    "sun", "moon", "star", "sky", "cloud", "thunder",
    "lightning", "earthquake", "flood", "drought", "freedom",
    "justice", "peace", "war", "love", "happiness", "hope",
    "dream", "memory", "idea", "thought", "belief",
    "opinion", "view", "point", "fact", "truth", "future",
    "past", "present", "moment", "period", "era", "age",
    "century", "decade", "trade", "industry", "agriculture",
    "manufacturing", "construction", "transport", "tourism",
    "education", "healthcare", "insurance", "boarding",
    "lottery", "raffle", "admission", "parking", "noun",
    "verb", "adjective", "compound", "root", "base",
    "foreign", "loan", "memory", "learning", "inbox",
    "mailbox", "voicemail", "document", "letter", "note",
    "memo", "report", "record", "file", "folder", "archive",
    "copy", "original", "draft", "final",
}
# A classification head is never a channel/security head,
# whatever field list it also appears in (phone the thing
# vs phone the channel: the channel reading wins).
_CLASSIFICATION_HEADS -= _CHANNEL_SECURITY_HEADS
# Reference-only heads (bar / area / reason / source /
# http / qr / exit / return / dial kin) exempt a carrier
# head (bar_code, area_code pass) but never a weak-tail
# middle (token_bar_state, token_area_state refuse).
_REFERENCE_ONLY_HEADS = {
    "bar", "area", "reason", "source", "http", "qr",
    "exit", "return", "dial", "calling", "result",
    "response", "failure", "error", "status", "country",
    "zip", "postal", "tax", "language", "currency",
    "form", "serial", "button", "meta", "profile",
    "server", "host", "state", "color",
}
_CLASSIFICATION_HEADS -= _REFERENCE_ONLY_HEADS
_REFERENCE_HEADS = _CLASSIFICATION_HEADS | {
    "failure", "error", "status", "country", "zip", "postal",
    "area", "bar", "color", "http", "exit", "return",
    "reason", "result", "response", "source", "qr", "dial",
    "calling", "tax", "language", "currency", "form",
    "serial", "button", "profile", "meta", "state",
    "server", "host",
}
# Identity / role / ownership qualifiers (round-7): a
# qualifier naming a person, a role, a kinship relation, an
# organisation or an ownership container joined to the key
# noun is that identity's key (tenant_key, teacher_key,
# boss_key, username_key refuse), whatever classification
# field the same word belongs to for a code/value head
# (teacher_code, tenant_code still pass). The classification
# head table is never a data-key放行依据; the qualifier
# semantic class decides. Physical-access places, device
# identities and access-medium / lifecycle adjectives are
# the same axis: house_key, device_key, digital_key,
# valid_key refuse, while scope and field descriptors
# (global/local/remote/external/internal, readonly/hidden/
# visible/optional) pass below.
_IDENTITY_KEY_QUALIFIERS = {
    # named identity / ownership / role class
    "tenant", "org", "organization", "organisation", "team",
    "project", "workspace", "member", "guest", "visitor",
    "username", "owner", "issuer", "vendor",
    "partner", "customer", "client", "holder", "bearer",
    "signer", "operator", "employee", "staff", "worker",
    "manager", "leader", "chief", "officer", "captain",
    "driver", "pilot", "farmer", "doctor", "nurse",
    "teacher", "student", "patient", "author", "artist",
    "writer", "singer", "actor", "player", "parent",
    "child", "family", "person", "human", "friend", "boss",
    # kinship / person class
    "people", "man", "woman", "boy", "girl", "mother",
    "father", "brother", "sister", "son", "daughter",
    "husband", "wife", "spouse", "sibling", "cousin",
    "uncle", "aunt", "nephew", "niece", "grandfather",
    "grandmother", "grandparent", "grandchild", "grandson",
    "granddaughter", "boyfriend", "girlfriend", "fiance",
    "fiancee", "widow", "widower", "orphan", "baby",
    "infant", "toddler", "teenager", "adult", "elder",
    "my", "your", "his", "her", "their", "our", "mine",
    "yours", "hers", "theirs", "ours",
    # profession / role class
    "professor", "scientist", "engineer", "lawyer", "judge",
    "cook", "chef", "baker", "soldier", "guard", "police",
    "firefighter", "developer", "designer", "programmer",
    "analyst", "consultant", "contractor", "freelancer",
    "intern", "volunteer", "donor", "subscriber",
    "follower", "viewer", "reader", "listener", "gamer",
    "merchant", "seller", "buyer", "supplier", "landlord",
    "resident", "citizen", "voter", "taxpayer",
    "homeowner", "householder", "retailer", "wholesaler",
    "manufacturer", "producer", "publisher", "editor",
    "journalist", "reporter", "photographer", "musician",
    "dancer", "painter", "poet", "novelist", "athlete",
    "coach", "referee", "umpire", "mechanic", "electrician",
    "plumber", "carpenter", "architect", "surgeon",
    "physician", "dentist", "pharmacist", "therapist",
    "counselor", "counsellor", "psychologist",
    "psychiatrist", "veterinarian", "librarian",
    "historian", "philosopher", "mathematician",
    "physicist", "chemist", "biologist", "economist",
    "politician", "senator", "governor", "mayor",
    "president", "minister", "secretary", "representative",
    "delegate", "ambassador", "diplomat", "sergeant",
    "lieutenant", "colonel", "trainee", "nominee",
    "licensee", "payee", "lessee", "trustee", "attendee",
    "retiree", "interviewee", "refugee", "group", "role",
    # organisation / ownership container class
    "company", "firm", "agency", "bureau", "council",
    "committee", "court", "party", "union", "association",
    "society", "club", "league", "department", "division",
    "branch", "school", "college", "university", "hospital",
    "clinic", "library", "museum", "neighbor", "neighbour",
    "colleague", "teammate", "classmate", "roommate",
    "housemate", "schoolmate", "workmate", "subsidiary",
    "affiliate", "franchise", "startup", "enterprise",
    "corporation", "institution", "foundation", "charity",
    "nonprofit", "government", "ministry", "embassy",
    "consulate",
    # physical-access place / vehicle class
    "house", "apartment", "building", "room", "door",
    "gate", "locker", "cabinet", "drawer", "closet",
    "shed", "barn", "cabin", "condo", "dorm", "suite",
    "hotel", "motel", "garage", "office", "store", "shop",
    "vehicle", "car", "truck", "bike", "bicycle",
    "motorcycle", "boat", "yacht", "plane", "aircraft",
    "lock", "vault", "safe",
    # device / service identity class
    "device", "server", "host", "network", "system",
    "service", "application", "app", "machine", "computer",
    "laptop", "desktop", "tablet", "phone", "camera",
    "printer", "router", "modem", "gateway", "firewall",
    "mobile", "watch", "browser",
    # access-medium / security / lifecycle adjective class
    "digital", "electronic", "magnetic", "personal",
    "confidential", "sensitive", "protected", "restricted",
    "classified", "privileged", "authorized",
    "authenticated", "verified", "trusted", "official",
    "exclusive", "protective", "permission", "authority",
    "principal", "anonymous", "identity", "profile",
    "active", "current", "valid", "expired", "revoked",
    "shared", "preshared", "symmetric", "asymmetric",
    "management", "authentic",
    # Profession / role field (round-8): the semantic
    # field is the class source, agentive derivation in
    # _is_identity_qualifier covers unlisted members
    # (director / supervisor / trader kin by -or/-er,
    # receptionist by -ist, barista by -ista).
    "director", "supervisor", "executive", "broker",
    "teller", "clerk", "cashier", "janitor",
    "receptionist", "lifeguard", "paramedic", "trader",
    "dealer", "coordinator", "stakeholder", "barista",
    "inspector", "auditor", "advisor", "adviser",
    "instructor", "chancellor", "treasurer", "solicitor",
    "barrister", "magistrate", "constable", "sheriff",
    "detective", "investigator", "examiner", "appraiser",
    "assessor", "collector", "hunter", "fisher", "miner",
    "tailor", "butcher", "mason", "potter", "weaver",
    "brewer", "grocer", "florist", "smith", "carter",
    "porter", "usher", "valet", "butler", "maid",
    "housekeeper", "nanny", "babysitter", "caretaker",
    "custodian", "groundskeeper", "lifeguard", "medic",
    "midwife", "orderly", "porter", "surgeon", "vet",
    "optician", "dietitian", "paramedic", "fireman",
    "policeman", "policewoman", "postman", "mailman",
    "milkman", "salesman", "saleswoman", "salesperson",
    "businessman", "businesswoman", "spokesman",
    "spokeswoman", "spokesperson", "chairman",
    "chairwoman", "chairperson", "foreman", "workman",
    "craftsman", "tradesman", "fisherman", "huntsman",
    "marksman", "swordsman", "oarsman", "helmsman",
    "watchman", "guardian", "warden", "keeper",
    "attendant", "assistant", "secretary", "treasurer",
    "comptroller", "accountant", "bookkeeper", "auditor",
    "banker", "cashier", "teller", "broker", "trader",
    "dealer", "agent", "realtor", "landlord", "tenant",
    "lessor", "mortgagor", "borrower", "lender", "creditor",
    "debtor", "payer", "payee", "remitter", "beneficiary",
    # Kinship field (round-8): grandma / stepmother kin,
    # step- / god- / -inlaw compounds derive in
    # _is_identity_qualifier.
    "grandma", "grandpa", "stepmother", "stepfather",
    "stepbrother", "stepsister", "stepson", "stepdaughter",
    "stepchild", "stepparent", "godmother", "godfather",
    "godson", "goddaughter", "godchild", "godparent",
    "motherinlaw", "fatherinlaw", "soninlaw",
    "daughterinlaw", "brotherinlaw", "sisterinlaw",
    "ancestor", "descendant", "offspring", "heir",
    "heiress", "successor", "predecessor", "relative",
    "relation", "kin", "kinsman", "kinswoman", "folks",
    "twin", "triplet", "newborn", "adolescent", "youth",
    "juvenile", "senior", "junior", "freshman",
    "sophomore", "undergraduate", "graduate", "alumnus",
    "alumna", "alumni", "pupil", "scholar", "apprentice",
    "mentor", "protege", "disciple", "follower",
    # Royalty / clergy / rank field.
    "king", "queen", "prince", "princess", "duke",
    "duchess", "lord", "lady", "knight", "baron",
    "baroness", "count", "countess", "earl", "viscount",
    "marquis", "sultan", "emperor", "empress", "monarch",
    "sovereign", "regent", "viceroy", "governor",
    "priest", "monk", "nun", "rabbi", "imam", "bishop",
    "archbishop", "pope", "pastor", "chaplain",
    "missionary", "evangelist", "preacher", "deacon",
    "elder", "saint", "prophet", "apostle", "disciple",
    "admiral", "commander", "marshal",
    "brigadier", "corporal",
    "sailor", "marine", "veteran", "warrior", "fighter",
    "champion", "hero", "heroine", "villain", "thief",
    "robber", "burglar", "murderer", "killer", "prisoner",
    "captive", "slave", "master", "servant", "peasant",
    "nobleman", "gentleman", "gentlewoman", "aristocrat",
    # Organisation / container field (round-8).
    "syndicate", "consortium", "cooperative",
    "partnership", "conglomerate", "guild", "federation",
    "confederation", "alliance", "coalition", "assembly",
    "parliament", "congress", "senate", "cabinet",
    "commission", "board", "panel", "jury", "tribunal",
    "academy", "institute", "seminary", "conservatory",
    "regiment", "battalion", "brigade", "platoon",
    "squadron", "fleet", "crew", "troop", "army", "navy",
    "militia", "posse", "gang", "mob", "crowd", "audience",
    "congregation", "parish", "diocese", "synod",
    # Place / room / building / shop field (round-8):
    # pharmacy / warehouse / cafe / attic / basement /
    # cellar kin; -ery/-ary/-ory/-ium place derivation
    # and house-compounds derive in
    # _is_identity_qualifier.
    "pharmacy", "warehouse", "cafe", "attic", "basement",
    "cellar", "kitchen", "bathroom", "bedroom", "hallway",
    "corridor", "balcony", "terrace", "patio", "porch",
    "deck", "yard", "garden", "orchard", "vineyard",
    "pasture", "meadow", "forest", "jungle", "desert",
    "island", "beach", "coast", "harbor", "harbour",
    "port", "airport", "station", "terminal", "depot",
    "cottage", "villa", "mansion", "palace", "castle",
    "fortress", "tower", "lighthouse", "windmill",
    "factory", "workshop", "studio", "market", "mall",
    "bazaar", "bakery", "butchery", "grocery",
    "restaurant", "bistro", "diner", "bar", "pub",
    "tavern", "inn", "hostel", "resort", "casino", "gym",
    "stadium", "arena", "church", "temple", "mosque",
    "synagogue", "chapel", "monastery", "convent",
    "prison", "jail", "courthouse", "cityhall",
    "townhall", "laboratory", "observatory",
    "dormitory", "auditorium", "gymnasium", "aquarium",
    "planetarium", "sanatorium", "crematorium",
    "mortuary", "cemetery", "graveyard", "mausoleum",
    "colosseum", "athenaeum", "pantry", "laundry",
    "nursery", "playroom", "storeroom", "stockroom",
    "showroom", "classroom", "courtroom", "bedroom",
    "bathroom", "restroom", "washroom", "cloakroom",
    "boardroom", "newsroom", "mailroom", "workroom",
    "greenhouse", "treehouse", "boathouse", "clubhouse",
    "guesthouse", "townhouse", "penthouse", "farmhouse",
    "schoolhouse", "courthouse", "firehouse", "jailhouse",
    "storehouse", "slaughterhouse", "brewhouse",
    "coffeehouse", "teahouse", "bathhouse", "doghouse",
    "henhouse", "birdhouse", "dollhouse", "outhouse",
    "roundhouse", "powerhouse", "customhouse",
    "tutor", "waiter", "waitress", "actress", "hostess",
    "seamstress", "songstress", "huntress", "editress",
    "directress", "inspectress", "instructress",
    "conductress", "proprietress", "benefactress",
    "entrepreneur", "connoisseur", "raconteur",
    "provocateur", "saboteur", "amateur", "auteur",
    "chauffeur", "restaurateur", "voyageur", "masseur",
    "masseuse", "barber", "hairdresser", "beautician",
    "manicurist", "pedicurist", "witness", "victim",
    "suspect", "culprit", "offender", "criminal",
    "convict", "inmate", "hostage", "exile", "nomad",
    "pilgrim", "tourist", "traveler", "traveller",
    "hostess", "detective", "operative", "fugitive",
    "native", "applicant", "defendant", "occupant",
    "inhabitant", "participant", "contestant",
    "immigrant", "emigrant", "migrant", "opponent",
    "proponent", "pedestrian", "vegetarian",
    "humanitarian", "libertarian", "authoritarian",
    "totalitarian", "utilitarian", "egalitarian",
    "parliamentarian", "antiquarian", "comedian",
    "tragedian", "technician", "civilian", "employer",
    "consumer", "provider", "founder", "inventor",
    "investor", "trainer", "walker", "winner", "stranger",
    "foreigner", "passenger", "pitcher", "ruler",
    "speaker", "sponsor", "traitor", "trooper", "victor",
    "winery", "distillery", "refinery", "eatery",
    "creamery", "fishery", "hatchery", "rookery",
    "nunnery", "cannery", "joinery", "bindery",
    "tannery", "pottery", "rectory", "oratory",
    "lavatory", "promontory", "territory", "purgatory",
    "depository", "atrium", "emporium", "podium",
    "rostrum", "symposium", "colloquium", "township",
    "village", "town", "city", "county", "district",
    "province", "country", "nation", "kingdom",
    "empire", "republic", "colony", "territory",
    "lake", "pond", "stream", "ocean", "sea",
    "mountain", "valley", "hill", "cliff", "cave",
    "cavern", "canyon", "gorge", "ravine", "plateau",
    "prairie", "steppe", "tundra", "glacier",
    "volcano", "waterfall", "iceberg", "dune", "oasis",
    "reef", "bay", "gulf", "cape", "shore", "peninsula",
    "delta", "estuary", "lagoon", "marsh", "swamp",
    "bog", "wetland", "woodland", "grassland", "savanna",
    "farm", "ranch", "estate", "manor", "hut", "lodge",
    "chalet", "bungalow", "hall", "chamber", "dungeon",
    "stable", "kennel", "coop", "hive", "nest",
    "burrow", "den", "lair", "border", "frontier",
    "barrier", "carrier", "atelier", "elevator",
    "escalator", "radiator", "ventilator",
    "refrigerator", "calculator", "projector",
    "detector", "connector", "adapter", "sensor",
    "monitor", "scanner", "trailer", "washer",
    "dryer", "freezer", "cooker", "toaster", "blender",
    "mixer", "grinder", "shredder", "printer", "copier",
}
# Standard identifier-scheme nouns (round-7): isbn / issn /
# sku / upc / ean / rgb kin are identifier nouns, a closed
# standards class, exempt as reference heads and data-key
# qualifiers alike (isbn_code, sku_code, zip_key kin).
_IDENTIFIER_HEADS = {
    "isbn", "issn", "ismn", "isrc", "iswc", "doi", "gtin",
    "ean", "upc", "sku", "asin", "vin", "imei", "imsi",
    "iccid", "uuid", "guid", "ulid", "rgb", "cmyk", "hsl",
    "hsv", "zip", "postal",
}
# Dictionary-word judge (round-8): real lexicon membership
# in the normalization layer, never morphology and never
# a nonce blacklist. A corpus-attested common word
# (_LEXICON_WORDS, app/_word_lexicon.py) is a
# classification head / data-key descriptor by word
# class; a nonce non-word (glorp / snarp / quib / foo
# kin) and a non-dictionary proper name (shopify /
# zulip kin) are not in the lexicon and refuse with a
# carrier or the key noun. Common words absent from the
# frequency lexicon but already定案 as classification
# heads stay in the supplement below (quinoa / cafe /
# signoff kin); derivation (plural, -ed/-ing/-ly/-ness
# kin) judges by the stem in _is_dictionary_word.
_LEXICON_SUPPLEMENT = {
    "quinoa", "cafe", "signoff", "readonly", "barista",
    "handprint", "knuckleprint", "speakerprint",
    "palmprint", "voiceprint", "retinal",
    "dancehall", "guildhall", "messhall", "livingroom",
    "diningroom", "sittingroom", "screenprint",
    "lakeshore",
}
# Payment / identity credential stems (round-7): bare stems
# and stem compounds naming a payment or government-identity
# value (mnemonic, cvv, ssn, iban, credit_card,
# card_number, bank_account, routing_number, tax_id,
# passport_number, driver_license kin) refuse in every
# path, fused alike; a metadata remainder describes the
# object and passes (credit_card_type, passport_status,
# cvv_status), a value remainder refuses
# (credit_card_number, credit_card_expiry). Metadata nouns
# alone and ambiguous bare nouns (seed, wallet, keystore,
# passport, license, account) keep their定案 reading.
_BARE_CREDENTIAL_STEMS = {"mnemonic", "cvv", "cvc", "ssn",
                          "iban"}
_PAYMENT_CARD_HEADS = {"credit", "debit", "bank", "prepaid",
                       "charge", "atm", "payment"}
_DOCUMENT_HEADS = {"passport", "license", "licence"}
_IDENTITY_NUMBER_HEADS = {
    "routing", "account", "passport", "license", "licence",
    "tax", "social", "national", "insurance", "medicare",
    "driver", "drivers", "iban", "swift", "bic", "sort",
}
_PAYMENT_METADATA_REMAINDER = {
    "type", "types", "status", "state", "info", "detail",
    "details", "name", "names", "brand", "network",
    "issuer", "scheme", "format", "count", "total",
    "limit", "balance", "amount", "currency", "date",
    "expiry", "expiration", "expires", "validity",
    "country", "language", "locale", "region", "zone",
    "category", "kind", "class", "label", "title",
    "description", "comment", "note", "notes", "version",
    "active", "valid", "masked", "redacted", "hidden",
    "visible", "optional", "readonly", "required",
    "holder",
}


# Value carriers vs representation forms (round-5): a value
# carrier joined to an unknown / purpose / protocol / vendor
# head carries the value; a representation form joined to a
# non-credential head stays legit (file_xz, charset_utf8,
# data_yaml, image_base64).
_VALUE_CARRIERS = {
    "value", "val", "data", "code", "link", "payload",
    "blob", "content", "raw", "body", "text", "bytes",
    "str", "string", "json", "hash", "digest", "material",
    "seed", "salt", "otp", "nonce", "assertion", "txt",
}
# Credential transport carriers (round-6): phrase / word /
# mnemonic / ticket carry the value only with a
# credential-semantic head; signed / presigned / magic /
# invite joined to a url/uri is a bearer URL. A generic
# metadata noun is never a transport carrier (foo_info,
# seed_info, google_url, foo_phrase stay legit).
_TRANSPORT_CARRIERS = {"phrase", "word", "mnemonic", "ticket"}
_BEARER_URL_HEADS = {
    "signed", "presigned", "magic", "invite", "invitation",
}
_CREDENTIAL_TRANSPORT_HEADS = (
    _CRED_STEMS | _AUTH_FAMILY_HEADS | _CODE_PURPOSE_HEADS
    | _CHANNEL_SECURITY_HEADS | _PROTOCOL_VENDOR_HEADS
    | {"seed", "wallet", "mnemonic", "signed", "presigned",
       "code", "crypto", "bitcoin", "ethereum"})
# Data-key qualifiers (round-6): a qualifier joined to the
# key noun names a data-structure key when it is a
# data-structure, generic-descriptor, format or abstract
# classification qualifier (primary_key, modern_key,
# common_key, first_key, text_key, data_key, business_key,
# tenant_key pass, fused modernkey alike). A credential /
# payment / permission / personal / channel qualifier and
# an unknown non-word qualifier still refuse (agent_key,
# payment_key, personal_key, confidential_key, email_key,
# foo_key, google_key). The axis is the qualifier semantic
# class; word-form suffixes decide nothing.
_DATA_KEY_QUALIFIERS = _KEY_QUALIFIERS | {
    # generic descriptors: ordinal, position, cardinality,
    # size, generality
    "modern", "common", "major", "minor", "upper", "lower",
    "first", "second", "third", "fourth", "fifth", "sixth",
    "seventh", "eighth", "ninth", "tenth", "last", "next",
    "previous", "prior", "single", "double", "triple",
    "simple", "empty", "null", "plain", "clear", "top",
    "bottom", "left", "right", "inner", "outer", "main",
    "parent", "child", "node", "leaf", "head", "tail",
    "front", "back", "start", "end", "begin", "final",
    "initial", "original", "default", "custom", "special",
    "general", "normal", "regular", "standard", "generic",
    "abstract", "concrete", "formal", "big", "small",
    "large", "short", "long", "full", "partial", "complete",
    "total", "maximum", "minimum", "max", "min", "newer",
    "older", "earlier", "later", "higher", "lower",
    "greater", "lesser", "primary", "secondary", "tertiary",
    # format / type nouns
    "text", "string", "data", "word", "line", "number",
    "numeric", "integer", "float", "boolean", "bool",
    "char", "character", "byte", "binary", "json", "xml",
    "yaml", "csv", "list", "array", "set", "map", "dict",
    "dictionary", "object", "record", "item", "entry",
    "document", "field", "column", "table", "row", "name",
    "title", "label", "type", "kind", "category", "class",
    "group", "role", "color", "colour", "shape", "style",
    "brand", "model", "batch", "order", "invoice", "cause",
    "origin", "destination", "outcome", "decision",
    "action", "stage", "phase", "level", "district",
    "grade", "rank", "priority", "severity", "risk",
    "quality", "unit", "patient", "student", "partner",
    "teacher", "driver", "dress", "author", "passage",
    "sidecar", "signal", "design", "assignment",
    "signatory", "traffic", "board",
    # abstract / organisational qualifiers
    "business", "technical", "logical", "physical",
    "corporate", "commercial", "virtual", "tenant",
    "organization", "organisation", "org", "project",
    "workspace", "namespace", "zone", "region", "vendor",
    "product", "platform", "document", "configuration",
    "config", "settings", "options", "option", "attribute",
    "property", "properties", "database", "schema",
    "index", "bucket", "collection", "date", "time",
    "timestamp", "purpose", "owner", "language", "locale",
    "country", "city", "environment", "version", "format",
    "source", "location", "domain", "hash", "digest",
    "public", "cache", "storage", "lookup", "search",
    "routing", "partition", "shard", "range", "sort",
    "foreign", "unique", "composite", "candidate",
    "natural", "surrogate", "alternate", "alternative",
    "clustering", "distribution", "grouping", "dedup",
    "dedupe", "idempotency", "idempotent", "hot", "join",
    "manual", "automatic", "dynamic", "static", "constant",
    "variable", "mutable", "immutable", "permanent",
    "provisional", "interim", "atomic", "complex", "nested",
    "flat", "hierarchical", "relational", "structured",
    "unstructured", "ordered", "unordered", "sorted",
    "unsorted", "indexed",
}
_CREDENTIAL_KEY_QUALIFIERS = (
    _CRED_STEMS | _CRED_NOUNS | _AUTH_FAMILY_HEADS
    | _CODE_PURPOSE_HEADS | _CHANNEL_SECURITY_HEADS
    | _PROTOCOL_VENDOR_HEADS | _IDENTITY_KEY_QUALIFIERS | {
        "agent", "assistant", "payment", "billing", "banking",
        "financial", "finance", "money", "cash", "credit",
        "debit", "application", "app", "service", "system",
        "personal", "confidential", "sensitive", "management",
        "authority", "permission", "principal", "exclusive",
        "protective", "official", "authentic", "current",
        "active", "valid", "expired", "revoked",
        "digital", "electronic",
        "magnetic", "admin", "root", "user", "account",
        "customer", "server", "host", "device", "network",
        "ethernet", "identity", "login", "security", "magic",
        "seed", "wallet", "mnemonic", "signed", "presigned",
        "profile", "new", "old", "latest", "spare", "duplicate",
        "replacement", "lost", "stolen", "skeleton",
        "house", "car", "hotel", "bank", "room", "door",
        "lock", "vault", "safe", "garage", "office",
        "encrypted", "encoded", "decoded", "hashed",
        "verified", "trusted", "authorized", "authenticated",
        "issued", "granted", "approved", "confirmed",
        "activated", "registered",
    })
_DATA_KEY_QUALIFIERS |= {
    "global", "local", "remote", "external", "internal",
    "readonly", "hidden", "visible", "optional", "required",
    "nullable", "spatial", "temporal", "textual", "sorting",
    "entity", "edge", "vertex", "route", "setting", "flag",
    "toggle", "experiment", "variant", "segment", "cohort",
    "campaign", "slug", "handle", "ordinal", "cardinal",
    "nominal", "categorical", "deep", "shallow", "wide",
    "narrow", "tiny", "huge", "mini", "micro", "macro",
    "specific", "structural", "functional", "semantic",
    "syntactic", "lexical",
} | _IDENTIFIER_HEADS
_DATA_KEY_QUALIFIERS -= _CREDENTIAL_KEY_QUALIFIERS
# Data-structure / software-component / object nouns whose
# -er/-or spelling is not an agentive person derivation
# (round-8): filter / buffer / header / parser / butter /
# hammer kin stay data-key qualifiers; the agentive
# derivation in _is_identity_qualifier exempts this class
# first, exactly like primary / sort / cache.
_DATA_KEY_QUALIFIERS |= {
    "filter", "buffer", "trigger", "header", "footer",
    "counter", "cursor", "anchor", "banner", "wrapper",
    "divider", "separator", "delimiter", "formatter",
    "parser", "compiler", "interpreter", "scheduler",
    "loader", "builder", "helper", "validator",
    "generator", "iterator", "comparator", "serializer",
    "deserializer", "encoder", "decoder", "converter",
    "transformer", "getter", "setter", "register",
    "parameter", "character", "chapter", "letter",
    "matter", "butter", "hammer", "pepper", "copper",
    "ladder", "guarantee", "dossier", "other", "proper",
    "super", "hyper", "former", "latter", "upper",
    "lower", "inner", "outer", "directory", "inventory",
    "category", "history", "memory", "victory", "story",
    "theory", "delivery", "recovery", "discovery",
    "machinery", "scenery", "stationery", "embroidery",
    "passage", "storage", "message", "package", "luggage",
    "baggage", "heritage", "marriage", "carriage",
    "beverage", "component", "element", "moment",
    "document", "instrument", "experiment", "equipment",
    "environment", "development", "agreement", "statement",
    "movement", "treatment", "employment", "retirement",
    "investment", "announcement", "arrangement",
    "attachment", "important", "different", "recent",
    "frequent", "permanent", "relevant", "significant",
    "efficient", "sufficient", "independent", "dependent",
    "consistent", "persistent", "resistant", "tolerant",
    "ignorant", "arrogant", "elegant", "pleasant",
    "present", "absent", "silent", "violent", "urgent",
    "evident", "confident", "active", "passive", "massive",
    "expensive", "extensive", "intensive", "effective",
    "creative", "alternative", "initiative", "narrative",
    "comparative", "imperative", "declarative",
    "affirmative", "negative", "positive", "responsive",
    "respective", "prospective", "retrospective",
    "ordinary", "necessary", "contrary", "contemporary",
    "literary", "military", "solitary", "hereditary",
    "honorary", "budgetary", "monetary", "planetary",
    "elementary", "supplementary", "complementary",
    "rudimentary", "sedimentary", "parliamentary",
    "disciplinary", "extraordinary", "imaginary",
    "preliminary", "culinary", "veterinary", "sanitary",
    "mandatory", "voluntary", "temporary", "business",
    "darkness", "kindness", "happiness", "sadness",
    "weakness", "fitness", "wellness", "illness",
    "sickness", "madness", "gladness", "boldness",
    "coldness", "hardness", "softness", "roughness",
    "smoothness", "sharpness", "brightness", "lightness",
    "heaviness", "emptiness", "fullness", "loneliness",
    "readiness", "steadiness", "cleanliness", "dirtiness",
    "messiness", "tidiness", "coffee", "degree",
    "committee", "mirror", "container", "corner",
    "dinner", "error", "factor", "flower", "folder",
    "gender", "ginger", "horror", "hunger", "manner",
    "paper", "power", "prayer", "quarter", "sector",
    "shower", "sticker", "sugar", "summer", "supper",
    "winter", "center", "centre", "behavior", "behaviour",
    "calendar", "camera", "cancer", "cluster", "color",
    "colour", "danger", "disaster", "dollar", "feather",
    "fiber", "fibre", "finger", "glacier", "leather",
    "lobster", "lumber", "monster", "motor", "oyster",
    "powder", "river", "silver", "soccer", "spider",
    "thunder", "tiger", "timber", "together", "vapor",
    "vapour", "water", "weather", "whatever", "whisper",
    "wonder", "younger", "fewer", "bother", "gather",
    "remember", "render", "wander", "hamster", "caterpillar",
    "grasshopper", "albatross", "ostrich", "flamingo",
}
_DATA_KEY_QUALIFIERS -= _CREDENTIAL_KEY_QUALIFIERS
# True descriptor segments between a session stem and a
# terminal id (round-6): only a state/status descriptor
# describes the session itself (session_state_id,
# session_status_id refuse); a credential or carrier
# segment there is the value itself (session_token_id,
# session_tenantphrase_id refuse); every other segment is
# an object segment and the name is that object's id
# (session_provider_id, session_version_id,
# session_info_id, session_tenant_id pass), by segment
# class, never by object-word membership.
_DESCRIPTOR_SEGMENTS = {"state", "status"}
_DESCRIPTOR_CHAIN_SEGMENTS = _WEAK_TAILS | {
    "version", "versions", "type", "types", "name", "names",
    "format", "method", "env", "language", "info", "detail",
    "details", "length", "expiry", "expires", "ttl",
    "scope", "scopes", "required", "mode", "policy",
    "algorithm", "mechanism", "mechanisms", "checksum",
    "etag", "amount", "currency", "locale", "created",
    "updated", "modified", "at", "from", "until", "on",
    "in", "to", "for", "by", "with", "as", "before",
    "after",
}
# State weak tails (round-6): a compound credential head
# joined to a state/status/info tail is a credential name
# whatever the head composition (token_secret_state,
# token_auth_state refuse like token_bar_state); a single
# credential segment with the same tail, a credential
# object with a config tail, and an object middle stay
# legit (token_state, api_key_status,
# session_cookie_secure, token_device_state).
_STATE_WEAK_TAILS = {
    "state", "status", "info", "detail", "details",
    "active", "valid", "validity", "masked", "redacted",
    "hidden", "visible",
}


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") \
            and len(word) > 3:
        return word[:-1]
    return word

def _stem_candidates(word: str, suffix: str):
    """Spelling-adjusted stems for one derivation suffix:
    direct strip, silent-e restore, consonant undoubling,
    i->y restore (happily->happy, coordinator->coordinate,
    runner->run, retinal->retina)."""
    if not word.endswith(suffix) or len(word) <= len(suffix):
        return ()
    stem = word[:-len(suffix)] if suffix else word
    out = [stem, stem + "e"]
    if len(stem) >= 2 and stem[-1] == stem[-2]:
        out.append(stem[:-1])
        out.append(stem[:-1] + "e")
    if stem.endswith("i"):
        out.append(stem[:-1] + "y")
    if stem.endswith("t"):
        out.append(stem + "e")
    return tuple(dict.fromkeys(out))


def _in_lexicon(word: str) -> bool:
    return (word in _LEXICON_WORDS
            or word in _LEXICON_SUPPLEMENT
            or word in _VOCAB_WORDS
            or word in _IDENTIFIER_HEADS)


# Derivation suffixes whose stem judges dictionary
# membership (round-8): a derived common word is a
# dictionary word by its stem (designated->designate,
# signage->sign, resignation->resign kin, listed or not).
# -ify / -ize vendor spellings (shopify / spotify kin)
# and compound splitting (airtable / basecamp kin) are
# deliberately not derivation: a proper name coined from
# dictionary parts is still a proper name.
_DERIVATION_SUFFIXES = (
    "ness", "ment", "ship", "hood", "dom", "ful", "less",
    "able", "ible", "ous", "ive", "ical", "ial", "ic",
    "al", "ly", "ed", "ing", "est", "er", "en", "ish",
    "ity", "ies", "ied", "ier", "iest", "es", "s",
)


def _is_dictionary_word(word: str) -> bool:
    """Word-class judge (round-8): real lexicon membership
    in the normalization layer. A corpus-attested common
    word (_LEXICON_WORDS) or a derivation of one is a
    classification head / data-key descriptor by word
    class, listed in a field table or not (recipe /
    volcano / zebra / kangaroo kin pass); a nonce
    non-word (glorp / snarp / quib / foo kin) and a
    non-dictionary proper name (shopify / airtable /
    zulip kin) are not dictionary words however
    pronounceable, and refuse with a carrier or the key
    noun. No morphology heuristic and no nonce blacklist
    decides any name. Digit kin judge as their base
    (recipe2, readonly2), plural kin as their singular.
    Security / purpose / protocol / vendor-collision /
    identity classes are judged by the caller and win
    over this class (monday / teams / retinal kin)."""
    base = word.rstrip("0123456789")
    if not base or not base.isalpha():
        return False
    if _in_lexicon(base) or _in_lexicon(_singular(base)):
        return True
    if len(base) < 3:
        return False
    for suffix in _DERIVATION_SUFFIXES:
        for stem in _stem_candidates(base, suffix):
            if len(stem) >= 3 and _in_lexicon(stem):
                return True
    return False


# Biometric derivation (round-8): the biometric class
# judges by semantic stem + derivation, never by listing
# every derived spelling. A body/voice/speaker + print
# compound (handprint / knuckleprint / speakerprint /
# palmprint / voiceprint kin) and an -al/-ial adjective
# derived from a biometric stem (retina->retinal,
# face->facial kin) are security heads; a non-body print
# compound (blueprint / imprint / newsprint kin) and a
# classification adjective stay classification words.
_BIOMETRIC_STEMS = {
    "fingerprint", "thumbprint", "face", "palm", "iris",
    "retina", "voice", "facial", "gait", "vein",
    "biometric", "liveness",
}
_BODY_PRINT_HEADS = {
    "finger", "thumb", "palm", "hand", "knuckle", "foot",
    "toe", "heel", "sole", "voice", "speaker", "face",
    "eye", "iris", "retina", "lip", "nose", "ear", "hair",
    "skin", "blood", "vein", "gait", "heart", "brain",
}


def _is_biometric_head(word: str) -> bool:
    base = word.rstrip("0123456789")
    if base in _BIOMETRIC_STEMS:
        return True
    if base.endswith("print") and base[:-5] in \
            _BODY_PRINT_HEADS:
        return True
    for suffix in ("ical", "ial", "al", "ic"):
        for stem in _stem_candidates(base, suffix):
            if stem in _BIOMETRIC_STEMS:
                return True
    return False


def _is_security_head(word: str) -> bool:
    """Channel / security semantic class, derivation
    included, one place for every pipeline step."""
    return (word in _CHANNEL_SECURITY_HEADS
            or _is_biometric_head(word))


# Identity qualifier derivation (round-8): a data-key
# qualifier naming a person, kin, role, organisation or
# physical-access place is that identity's key, by
# semantic field + derivation, in either order
# (director_key / key_director / directorkey /
# director2_key alike). Agentive derivation (-er/-or/
# -ist/-ian/-ee/-ess/-ier/-eur/-ista with a lexicon
# stem: director / trader / receptionist / librarian /
# employee / actress / cashier / barista kin), kinship
# compounds (stepmother / godfather / motherinlaw kin)
# and place compounds (warehouse / greenhouse /
# classroom / workshop / bookstore / supermarket /
# backyard / cityhall kin) judge unlisted members; the
# data-structure / descriptor class exempts first
# (filter / buffer / header / parser / butter kin).
_KIN_WORDS = {
    "mother", "father", "brother", "sister", "son",
    "daughter", "child", "parent", "grandmother",
    "grandfather", "grandparent", "grandchild",
    "grandson", "granddaughter", "husband", "wife",
    "spouse", "sibling", "cousin", "uncle", "aunt",
    "nephew", "niece",
}
_PLACE_COMPOUND_TAILS = (
    "house", "room", "shop", "store", "market", "yard",
    "hall",
)
_AGENTIVE_SUFFIXES = (
    "ista", "ier", "eur", "ess", "ee", "ist", "ian",
    "or", "er",
)


def _is_identity_qualifier(word: str) -> bool:
    base = word.rstrip("0123456789")
    if not base or not base.isalpha():
        return False
    if base in _IDENTITY_KEY_QUALIFIERS:
        return True
    if base in _DATA_KEY_QUALIFIERS:
        return False
    singular = _singular(base)
    if singular in _IDENTITY_KEY_QUALIFIERS:
        return True
    for prefix in ("step", "god", "grand"):
        if base.startswith(prefix) and \
                base[len(prefix):] in _KIN_WORDS:
            return True
    if base.endswith("inlaw") and base[:-5] in _KIN_WORDS:
        return True
    for tail in _PLACE_COMPOUND_TAILS:
        if base.endswith(tail) and len(base) > len(tail):
            head = base[:-len(tail)]
            if len(head) >= 3 and _is_dictionary_word(head):
                return True
    if base.endswith("ness"):
        return False
    for suffix in _AGENTIVE_SUFFIXES:
        for stem in _stem_candidates(base, suffix):
            if len(stem) >= 3 and _in_lexicon(stem):
                return True
            if suffix in ("ess", "ian", "ist") and \
                    len(stem) >= 3 and (
                        stem + "er" in _IDENTITY_KEY_QUALIFIERS
                        or stem + "or" in
                        _IDENTITY_KEY_QUALIFIERS
                        or stem + "y" in _LEXICON_WORDS):
                return True
    return False


def _is_reference_word(word: str) -> bool:
    """Reference / object segment class (round-8): listed
    reference segments plus any dictionary word that is
    not a security / purpose / protocol / vendor /
    stem / carrier segment. Identity words are reference
    words for a code/state head (teacher_code,
    director_code, pharmacy_code pass); the data-key
    axis judges them separately. A nonce or proper-name
    head is not a reference word (glorp_code,
    shopify_code, zulip_code refuse)."""
    if word in _REFERENCE_SEGMENTS or word in _REFERENCE_HEADS:
        return True
    if not _is_dictionary_word(word):
        return False
    return not (
        _is_stem(word) or word in _CRED_NOUNS
        or word in _BARE_CODE_NAMES or _is_carrier(word)
        or _plural_of(word) in _CRED_CARRIERS
        or _singular(word) in _CRED_CARRIERS
        or word in _CODE_PURPOSE_HEADS
        or _is_security_head(word)
        or word in _PROTOCOL_VENDOR_HEADS)


def _payment_identity_name(words, tokens, value=None):
    """Payment / identity credential stem judge (round-7),
    one place for every spelling. Returns True (refuse),
    False (metadata remainder, pass), or None (not this
    class)."""
    if not words:
        return None
    # Bare credential stem, digit kin included: mnemonic /
    # cvv / cvc / ssn / iban alone or with a value remainder
    # refuse; a metadata remainder describes it and passes.
    if words[0] in _BARE_CREDENTIAL_STEMS:
        rest = words[1:]
        if not rest:
            return True
        if all(w in _PAYMENT_METADATA_REMAINDER
               or w in _METADATA_TAILS for w in rest):
            return False
        return True
    # Card compounds: credit/debit/bank/prepaid/charge/atm/
    # payment card and card number/cvv/pin/expiry refuse;
    # gift/coupon/membership card keep their定案 reading,
    # card type/status/brand describe and pass.
    card_at = None
    if len(words) >= 2 and words[0] in _PAYMENT_CARD_HEADS \
            and words[1] == "card":
        card_at = 1
    elif words[0] == "card" and len(words) >= 2 and words[1] in (
            "number", "no", "num", "cvv", "cvc", "pin",
            "expiry", "expiration", "code", "value", "key"):
        return True
    if card_at is not None:
        rest = words[card_at + 1:]
        if not rest:
            # Plural numeric is a count (credit_cards=5).
            if tokens[card_at][1] and _is_numeric_value(value):
                return False
            return True
        if all(w in _PAYMENT_METADATA_REMAINDER
               and w not in ("expiry", "expiration", "holder")
               or w in _METADATA_TAILS
               and w not in ("expiry", "expires")
               for w in rest):
            return False
        return True
    # Stem-pair class, word order irrelevant (round-8):
    # a payment / identity stem pair names the identifier
    # value in either order (account_routing_number and
    # routing_account_number, license_plate and
    # plate_license kin), taxpayer derives to the tax
    # stem (taxpayer_id / taxpayer_number / payer_id
    # kin), and a document + plate pair is the plate
    # identifier (license_plate / vehicle_plate /
    # registration_plate / plate_number kin). A metadata
    # remainder describes the object and passes
    # (account_routing_type, license_plate_type,
    # taxpayer_status, passport_number_status kin); a
    # non-metadata remainder is judged by the other rules
    # (driver_license_office, license_plate_frame kin).
    _pairs = (
        frozenset(("account", "routing")),
        frozenset(("bank", "account")),
        frozenset(("bank", "routing")),
        frozenset(("bank", "card")),
        frozenset(("social", "security")),
        frozenset(("national", "insurance")),
        frozenset(("driver", "license")),
        frozenset(("drivers", "license")),
        frozenset(("driver", "licence")),
        frozenset(("license", "plate")),
        frozenset(("licence", "plate")),
        frozenset(("vehicle", "plate")),
        frozenset(("registration", "plate")),
        frozenset(("vehicle", "registration")),
        frozenset(("tax", "payer")),
    )
    _pair_stems = set().union(*_pairs)
    _id_tails = {"number", "no", "num", "id", "code",
                 "value", "key"}
    _present = {w for w in words if w in _pair_stems}
    _has_pair = any(pair <= _present for pair in _pairs)
    _single_stems = {
        "tax", "taxpayer", "payer", "passport", "license",
        "licence", "account", "routing", "card", "plate",
        "registration", "insurance", "medicare", "iban",
        "swift", "bic", "vehicle",
    }
    _code_stems = {
        "passport", "license", "licence", "plate",
        "routing", "swift", "bic", "iban", "taxpayer",
        "payer", "registration", "card",
    }
    _has_single = any(
        w in _single_stems and any(
            t in ("number", "no", "num", "id")
            or (t in ("code", "value", "key")
                and w in _code_stems)
            for t in words if t in _id_tails)
        for w in words)
    _rest = [w for w in words
             if w not in _pair_stems
             and w not in _single_stems
             and w not in _id_tails]
    if _has_pair or _has_single:
        if _is_numeric_value(value) and tokens[-1][1] \
                and not _rest:
            return False
        if _rest and all(
                w in _PAYMENT_METADATA_REMAINDER
                or w in _METADATA_TAILS for w in _rest):
            return False
        if not _rest:
            return True
    # Bank account / document / identity-number compounds:
    # bank_account, routing_number, account_number,
    # social_security_number, tax_id, passport_number,
    # driver_license, license_number kin refuse; a metadata
    # remainder (bank_account_type, passport_status,
    # license_expiry) passes.
    compound = None
    if len(words) >= 2 and words[0] in (
            "bank", "payment", "billing", "card",
            "account") and words[1] in ("details", "detail"):
        compound = 2
    elif len(words) >= 2 and words[0] in (
            "card", "account") and words[1] in (
            "last", "first", "digits", "digit"):
        compound = 2
    elif len(words) >= 2 and words[0] == "cc" and words[1] in (
            "number", "no", "num", "cvv", "cvc", "expiry",
            "expiration"):
        compound = 2
    elif words[:2] == ["swift", "bic"]:
        compound = 2
    elif len(words) >= 3 and words[0] == "bank" and \
            words[1] in _IDENTITY_NUMBER_HEADS and words[2] in (
            "number", "no", "num", "id", "code"):
        compound = 3
    elif len(words) >= 2 and words[0] == "bank" \
            and words[1] in ("account", "details", "detail"):
        compound = 2
    elif len(words) >= 3 and words[0] in (
            "social", "national") and words[1] in (
            "security", "insurance") and words[2] in (
            "number", "no", "num", "id", "code", "value",
            "key"):
        compound = 3
    elif len(words) >= 2 and words[0] in (
            "driver", "drivers") and words[1] in (
            "license", "licence"):
        compound = 2
    elif len(words) >= 2 and words[0] in \
            _IDENTITY_NUMBER_HEADS and words[1] in (
            "number", "no", "num", "id", "code", "value",
            "key"):
        # tax_code / account_code / sort_key keep their
        # classification / data reading; the identity
        # number reading is number/id (tax_id) plus the
        # bank-identifier code forms (routing_code,
        # sort_code, swift_code, iban_code).
        if words[1] in ("code", "value", "key") and not (
                words[0] in ("passport", "license", "licence")
                or (words[0] in ("routing", "swift", "bic",
                                 "iban")
                    and words[1] in ("code", "value"))
                or (words[0] == "sort"
                    and words[1] == "code")):
            compound = None
        else:
            compound = 2
    if compound is not None:
        rest = words[compound:]
        if not rest:
            if tokens[compound - 1][1] and \
                    _is_numeric_value(value):
                return False
            return True
        if all(w in _PAYMENT_METADATA_REMAINDER
               or w in _METADATA_TAILS for w in rest):
            return False
        return True
    return None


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


# ------------------------------------------------------------------
# One name pipeline for every spelling (B4-R5/R6, lists
# 7825332696 + 7833649706 + 7833734699). Fused, separated,
# camel, hyphen, digit-kin and %-encoded names all tokenize
# into the same token sequence, then one fixed decision order
# judges them:
#   1. count names (quantifier + plural stem, stem + attempts,
#      per-unit rates) are metadata;
#   2. a metadata tail (status/state/url/server/host/count/...)
#      exempts only when the head is not a carrier compound --
#      a carrier in the head (authcodes_count, sessionvalue_max)
#      or after a metadata segment (session_state_value) still
#      carries the value, tail or no tail;
#   3. carrier/noun compounds (stem x carrier, carrier x stem,
#      stem x noun, weak prefix x stem, bare one-time codes)
#      carry the value;
#   4. a bare credential segment carries it in query/assign/
#      flag position; a bare plural stem is a count only with
#      a numeric value (sessions=5), otherwise it can carry a
#      list of values (sessions: <value> refuses).
# Credential-object names with a metadata tail stay legit
# (api_key_status, session_cookie_path, auth_token_count):
# the tail describes the object, no carrier is present.
_NAME_VOCAB = {}


def _plural_of(word):
    if word.endswith(("s", "x", "ch", "sh")):
        return word + "es"
    if word.endswith("y") and len(word) > 2 and \
            word[-2] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


_VOCAB_WORDS = (_CRED_STEMS | _CRED_CARRIERS | _CRED_NOUNS
                | _METADATA_TAILS | _COUNT_MODIFIERS
                | _CRED_WEAK_PREFIXES | _BARE_CODE_NAMES
                | _AUTH_FAMILY_HEADS | _KEY_QUALIFIERS
                | _OBJECT_REFERENCE | _CODE_PURPOSE_HEADS
                | _CLASSIFICATION_HEADS
                | _CHANNEL_SECURITY_HEADS
                | _PROTOCOL_VENDOR_HEADS
                | _DATA_KEY_QUALIFIERS
                | _CREDENTIAL_KEY_QUALIFIERS
                | _IDENTITY_KEY_QUALIFIERS | _IDENTIFIER_HEADS
                | _BARE_CREDENTIAL_STEMS
                | {"card", "social", "national", "insurance",
                   "medicare", "swift", "bic", "prepaid",
                   "charge", "atm", "signage", "signoff",
                   "signet", "resignation", "consignment",
                   "designated", "plate", "payer",
                   "taxpayer"}
                | _LEGIT_SID_WORDS | _LEGIT_FUSED_WORDS
                | {"login", "logout", "callback", "basic",
                   "datas", "failure", "error", "zip",
                   "postal", "area", "dial", "calling",
                   "tax", "reason", "result", "response",
                   "exit", "return", "http", "qr", "bar",
                   "source", "mechanism"})
# Deterministic canon (M1): a plural spelling that is also
# listed as its own word (credentials / cookies / failures)
# canonicalizes to its singular, never to itself, so the
# bare-plural flag does not depend on set iteration order.
for _w in sorted(_VOCAB_WORDS):
    _NAME_VOCAB[_w] = _w
for _w in sorted(_VOCAB_WORDS):
    _plural = _plural_of(_w)
    if _plural not in _VOCAB_WORDS or \
            _NAME_VOCAB.get(_plural) == _plural:
        _NAME_VOCAB[_plural] = _w
_NAME_VOCAB["datas"] = "data"
# jwks is a reference noun (public key set endpoint), not
# the plural of the jwk carrier (B4-R6b-R1-R1-R1).
_NAME_VOCAB["jwks"] = "jwks"
# ttls is the EAP-TTLS protocol head, not the plural of
# the ttl metadata tail (B4-R6a-R2-R1-R1).
_NAME_VOCAB["ttls"] = "ttls"
# teams is the channel proper name, not the plural of the
# classification head team (round-7): team_code passes,
# teams_code refuses, fused/camel alike.
_NAME_VOCAB["teams"] = "teams"
_VOCAB_MAX = max(len(w) for w in _NAME_VOCAB)


# Encoding digit-pattern forms (B4-R6b-R1): base<digits>,
# b<digits>, sha<digits>, rot<digits>, md<digits>,
# crc<digits> and the a85/z85/ascii85 kin are one structural
# carrier class, canonicalized to the "encoded" carrier
# token in segmentation, fused and separated alike.
_ENCODING_PATTERN = re.compile(
    r"(?:base|sha|rot|md|crc|aes|utf|shake|pkcs|argon|pbkdf"
    r"|chacha|salsa|rc|blake|murmur|secp|curve|latin|ed|x|b)"
    r"[0-9]+|ascii85|a85|z85")


def _segment_fused(norm):
    """Split one fused spelling into vocab tokens, or None.
    Fewest tokens wins, so apikeystatus parses apikey|status
    (bare stem + tail), never api|key|status. Ties preserve
    credential stem tokens (B4-R6a-R3): connectsid parses
    connect|sid, never the plural-steal connects|id, so the
    sid stem survives segmentation in every path."""
    n = len(norm)
    best = [None] * (n + 1)
    best[n] = []

    def stem_count(tokens):
        return sum(1 for t in tokens
                   if t[0] in _CRED_STEMS or t[0] in _CRED_NOUNS
                   or t[0] in _BARE_CODE_NAMES
                   or t[0] in _AUTH_FAMILY_HEADS)

    for i in range(n - 1, -1, -1):
        chosen = None
        chosen_score = None

        def consider(cand, word_len):
            nonlocal chosen, chosen_score
            score = (len(cand), -stem_count(cand), -word_len)
            if chosen_score is None or score < chosen_score:
                chosen, chosen_score = cand, score

        for j in range(i + 1, min(n, i + _VOCAB_MAX) + 1):
            word = norm[i:j]
            if word not in _NAME_VOCAB or best[j] is None:
                continue
            consider([(_NAME_VOCAB[word],
                       word != _NAME_VOCAB[word],
                       False)] + best[j], len(word))
        m = _ENCODING_PATTERN.match(norm, i)
        if m and best[m.end()] is not None:
            # Representation digit forms keep their form
            # token (utf8 -> utf, aes256 -> aes), so fused
            # utf8authmax judges like separated
            # utf8_auth_max; value-encoding digit forms
            # (base64 / sha256 / rot13 kin) canonicalize to
            # the encoded carrier.
            form = re.match(r"[a-z]+", m.group(0)).group(0)
            canon = form if form in _REPRESENTATION_CARRIERS \
                else "encoded"
            consider([(canon, False, False)]
                     + best[m.end()], m.end() - i)
        best[i] = chosen
    return best[0]


def _is_stem(word):
    return word in _CRED_STEMS or word in _AUTH_FAMILY_HEADS


# Reference segments (B4-R6b-R1-R1 / B4-R6c-R1-R1): the only
# exemption class next to a credential segment. Metadata /
# count / weak-prefix / public-reference segments describe,
# locate or count a credential; anything else joined to a
# credential segment is a representation suffix and refuses.
_REFERENCE_SEGMENTS = (
    _METADATA_TAILS | _COUNT_TAILS | _COUNT_MODIFIERS
    | _CRED_WEAK_PREFIXES | _KEY_QUALIFIERS
    | _OBJECT_REFERENCE | _LEGIT_SID_WORDS
    | _CODE_PURPOSE_HEADS | _CLASSIFICATION_HEADS
    | {"public", "based", "support"})


# Representation carriers vs value carriers: a representation
# prefix in front of auth + a metric/reference tail carries
# no value (xz_auth_count / utf8_auth_max / bcrypt_auth_count
# / rsa_auth_max, adjudicated non-blockers), exactly like
# auth_count / auth_id. A value carrier in the same place
# still refuses (code_auth_max), and a representation form
# joined to any other credential segment still refuses
# (xz_key, rsa_key, key_xz).
_REPRESENTATION_CARRIERS = {
    "xz", "utf", "ascii", "latin", "ebcdic", "bcrypt",
    "argon", "argon2id", "scrypt", "pbkdf", "pbkdf2", "aes",
    "des", "3des", "rc", "chacha", "salsa", "blowfish",
    "twofish", "camellia", "serpent", "rsa", "ecdsa", "ecdh",
    "ecdhe", "dsa", "dh", "ed25519", "ed448", "x25519",
    "x448", "curve25519", "secp256k1", "shake", "whirlpool",
    "murmur", "blake2b", "blake2s", "uu", "7z", "zip", "tar",
    "gz", "bz", "lzo", "zpaq", "lz4frame", "gzip", "zlib",
    "deflate", "inflate", "gunzip", "brotli", "zstd",
    "lzma", "bz2", "bzip2", "snappy", "lz4", "cmac", "gcm",
    "cbc", "ecb", "ctr", "ofb", "cfb", "xts", "ocb", "siv",
    "poly1305",
    "keystore", "keyring", "vault", "armor", "armored", "pgp",
    "gpg", "openssh", "pkcs", "jwe", "jws", "cose", "cbor",
    "msgpack", "protobuf", "bson", "yaml", "toml", "ini",
    "xml", "csv", "tsv", "plist", "pickle", "avro", "thrift",
    "proto", "cer", "crt", "binary", "octal", "sm2", "sm3",
    "sm4", "oaep", "pss",
}
# Value carriers are not representation forms
# (B4-R6e-R1-R1): encoded / mac / tag / iv / salted /
# digested joined to auth/protocol + a reference tail
# refuse like code_auth_count (encoded_auth_count,
# mac_auth_count, tag_auth_count, iv_auth_count,
# salted_auth_count); true representation forms in the
# same place stay legit (xz_auth_count, utf8_auth_max,
# bcrypt_auth_count, rsa_auth_max, zip_auth_count,
# yaml_auth_count).


def _is_carrier(word):
    return word in _CRED_CARRIERS


def _head_has_carrier_compound(tokens):
    """A carrier joined to a stem/noun/bare-code (either order,
    metadata segments in between included) carries the value.
    A carrier alone (code_length) or after a weak/other word
    (user_data_status) does not."""
    words = [t[0] for t in tokens]
    # Channel / security head + value carrier (round-6):
    # email_code, phone_link, secure_value, download_code,
    # wifi_code, home_code refuse in every spelling, even
    # though the head is also an object noun; classification
    # heads with the same carrier stay legit below.
    if any(w in _VALUE_CARRIERS for w in words) and any(
            _is_security_head(w) for w in words):
        return True
    # Credential transport carrier (round-6): phrase / word
    # / mnemonic / ticket with a credential-semantic head
    # carries the value (seed_phrase, magic_phrase,
    # wpa_phrase, wallet_mnemonic, magic_word, seed_word,
    # confirm_ticket, email_ticket); with a classification
    # or object head it stays legit (foo_phrase,
    # catch_phrase, stop_word, event_ticket, support_ticket).
    if any(c in _TRANSPORT_CARRIERS and any(
            w in _CREDENTIAL_TRANSPORT_HEADS and w != c
            for w in words) for c in words):
        return True
    # Bearer URL (round-6): signed / presigned / magic /
    # invite joined to a url/uri carries the credential in
    # the URL itself (signed_url, presigned_uri, magic_url,
    # invite_url); a reference url stays legit (reset_url,
    # login_url, google_url, token_url).
    if any(w in ("url", "uri") for w in words) and any(
            w in _BEARER_URL_HEADS for w in words):
        return True
    # Bare-code purpose compound (B4-R6a-R2-R1-R1): code
    # joined to a credential-purpose head carries the
    # value in every path, metadata segments in between
    # or after included (confirmation_code,
    # confirmation_state_code, confirmation_code_status,
    # code_confirmation); reference code heads have no
    # purpose segment and stay legit (failure_code).
    # Purpose stem class across every carrier (round-5):
    # verb and noun forms are one class (confirm /
    # confirmation, activate / activation, register /
    # registration, pair / pairing) and every value carrier
    # judges alike (confirmation_code / confirmation_value /
    # confirmation_data / confirmation_hash, magic_link,
    # invite_link, reset_link refuse; coupon_type,
    # reset_url, confirmation_status stay legit).
    if any(_is_carrier(w) for w in words) and any(
            w in _CODE_PURPOSE_HEADS and not (
                w in ("device", "user") and not any(
                    c in ("code", "link") for c in words))
            for w in words):
        return True
    for i, word in enumerate(words):
        if not _is_carrier(word):
            continue
        before = [w for w in words[:i]
                  if w not in _METADATA_TAILS or _is_stem(w)]
        after = [w for w in words[i + 1:]
                 if w not in _METADATA_TAILS or _is_stem(w)]
        if any(_is_stem(w) or w in _CRED_NOUNS
               or w in _BARE_CODE_NAMES
               or w in _AUTH_FAMILY_HEADS
               or (_is_carrier(w) and _is_stem(w))
               for w in before):
            return True
        after_raw = words[i + 1:]
        if word in _REPRESENTATION_CARRIERS and len(
                after_raw) >= 2 and (
                after_raw[0] == "auth"
                or after_raw[0] in _AUTH_FAMILY_HEADS) and all(
                w in _REFERENCE_SEGMENTS
                for w in after_raw[1:]):
            continue
        if any(_is_stem(w) or w in _CRED_NOUNS
               or w in _BARE_CODE_NAMES
               or w in _AUTH_FAMILY_HEADS for w in after):
            return True
        # Carrier compound head, default refuse (round-5):
        # a value carrier with a head segment that is not a
        # reference / object / weak-prefix / carrier segment
        # carries the value, whatever the head spells
        # (wpa_code, wpa2_value, google_code, microsoft_hash,
        # biometric_code, tls_code, keystone_value,
        # confirm_code, vault_code, foo_value refuse;
        # failure_code, country_code, zip_code, bar_code,
        # color_code, http_code, exit_code, return_code,
        # error_value, encoded_value, hash_value, user_data,
        # state_value, server_value stay legit). A carrier
        # alone (code_length, value_status) has no head.
        if word in _VALUE_CARRIERS and i > 0 and any(
                (w not in _REFERENCE_HEADS
                 and w not in _REFERENCE_SEGMENTS
                 and w not in _LEGIT_STEM_HEADS
                 and not _is_carrier(w)
                 and not _is_reference_word(w))
                or (w in _CODE_PURPOSE_HEADS
                    and w not in ("device", "user"))
                or _is_security_head(w)
                or w in _PROTOCOL_VENDOR_HEADS
                for w in words[:i]):
            return True
    return False


def _is_numeric_value(value) -> bool:
    """Bare-plural count value shape, one place: %-decoded,
    outer quotes and inner spacing stripped (M3)."""
    if value is None:
        return False
    text = unquote(str(value)).strip().strip("\"'`,;.").strip()
    return re.fullmatch(r"[0-9]+(\.[0-9]+)?", text) is not None


def _classify_name(tokens, mode, value=None):
    """One decision order for every name spelling. ``mode`` is
    "fused" (JSON key / fused segment: a bare stem or stem x
    other word is a field name, not a value) or "key" (query /
    assignment / flag name: a bare credential segment carries
    the value). Returns True when the name carries a credential
    value and must refuse."""
    digit_kin = any(t[0] == "#digit" or t[2] for t in tokens)
    tokens = [t for t in tokens if t[0] != "#digit"]
    if not tokens:
        return False
    if any(t[0] == "#cred" for t in tokens):
        return True
    words = [t[0] for t in tokens]
    # Payment / identity credential stems (round-7) judge
    # before count/metadata readings: the stem compound is
    # the value (credit_card, tax_id, mnemonic refuse even
    # with a numeric value), a metadata remainder passes
    # (credit_card_type, cvv_status).
    payment = _payment_identity_name(words, tokens, value)
    if payment is not None:
        return payment
    # Terminal session+id is the value itself, in every mode
    # (B4-R6a-R1-R1): the session stem class includes the
    # ses/sess/sid abbreviations (ses_id / ses_state_id /
    # ses_status_id refuse like session_state_id), and the
    # look-through crosses carrier / noun / stem segments as
    # well as metadata ones (session_token_id /
    # session_key_id / session_cookie_id / session_oauth_id
    # / session_saml_id refuse). token_state_id and
    # session_id_file (terminal reference tail, not id)
    # stay legit.
    # Plural ids with a numeric value is a count, like
    # other bare-plural numeric counts (B4-R6a-R3-R1-R1:
    # session_ids=5 passes like token_ids=5; a non-numeric
    # session_ids value still carries the ids).
    plural_ids_count = (
        tokens[-1][1] and words[-1] in ("id", "sid")
        and _is_numeric_value(value))
    if len(words) >= 2 and words[-1] == "id" \
            and not plural_ids_count:
        for k in range(len(words) - 2, -1, -1):
            if words[k] not in ("session", "sess", "ses",
                                "sid"):
                continue
            inter = words[k + 1:-1]
            # A credential / carrier segment between the
            # session stem and the terminal id is the value
            # itself (session_token_id, session_key_id,
            # session_sig_id, session_sign_id,
            # session_oauth_id refuse); client is an object
            # segment here (session_client_id passes like
            # oauth_client_id).
            if any((_is_carrier(w) or _is_stem(w)
                    or w in _CRED_NOUNS
                    or w in _BARE_CODE_NAMES)
                   and w != "client" for w in inter):
                return True
            # True descriptor segments only (or none)
            # describe the session itself (session_id,
            # session_state_id, session_status_id refuse);
            # a state/status descriptor in a descriptor
            # chain refuses alike (session_state_info_id);
            # any object segment makes it that object's id
            # (session_provider_id, session_version_id,
            # session_info_id, session_tenant_id,
            # session_foo_id pass), by segment class, never
            # by object-word membership (round-6).
            if not inter or (
                    any(w in _DESCRIPTOR_SEGMENTS
                        for w in inter)
                    and all(w in _DESCRIPTOR_CHAIN_SEGMENTS
                            for w in inter)):
                return True
            break
    # A terminal sid after any head is the session id value
    # itself (B4-R6a-R3), path-consistent fused/separated.
    # The sig segment is a credential stem, so the terminal
    # -id look-through crosses it (B4-R6a-R1-R1-R1:
    # session_sig_id refuses like session_signature_id).
    if len(words) >= 2 and words[-1] == "sid" \
            and not plural_ids_count:
        return True
    if words[-1] == "auth" and len(words) >= 2 and (
            _is_carrier(words[-2]) or words[-2] == "basic"):
        return True
    # Sign segment boundary (round-6): the sign stem
    # refuses only joined to a credential segment or
    # carrier (token_sign, sign_token, sign_value,
    # session_sign_id); joined to a classification, object
    # or reference segment it is the dictionary / road word
    # (traffic_sign, sign_board, road_sign, sign_type,
    # sign_id pass), and dictionary words containing the
    # spelling segment as one token (signal_code,
    # design_code, assignment_code, signatory_id pass).
    if "sign" in words and len(words) >= 2:
        others = [w for w in words if w != "sign"]
        # Dictionary compound (round-7): sign joined to a
        # dictionary noun segment is the dictionary word,
        # fused or separated alike (signpost/signage/
        # signboard/signoff_code, sign_post_code,
        # sign_age_code pass); sign joined to a credential
        # segment or carrier alone still refuses
        # (sign_code, sign_value, token_sign, sign_token).
        non_carrier = [w for w in others
                       if w not in _VALUE_CARRIERS]
        if non_carrier and not any(
                _is_stem(w) or w in _CRED_NOUNS
                or w in _BARE_CODE_NAMES
                or w in _AUTH_FAMILY_HEADS
                or w in _CODE_PURPOSE_HEADS
                or _is_security_head(w)
                or w in _PROTOCOL_VENDOR_HEADS
                for w in non_carrier) and all(
                _is_reference_word(w)
                or w in _METADATA_TAILS
                for w in non_carrier):
            return False
        if not any(_is_carrier(w) or _is_stem(w)
                   or w in _CRED_NOUNS
                   or w in _BARE_CODE_NAMES
                   or w in _AUTH_FAMILY_HEADS
                   or w in _CODE_PURPOSE_HEADS
                   or _is_security_head(w)
                   for w in others) and all(
                w in _CLASSIFICATION_HEADS
                or w in _OBJECT_REFERENCE
                or w in _METADATA_TAILS
                or w in _REFERENCE_SEGMENTS
                or _is_reference_word(w)
                for w in others):
            return False
    # Plural transport carrier with a numeric value is a
    # count, like other event counts (auth_tickets=5,
    # token_tickets=5 pass; auth_ticket with a value
    # refuses below).
    if _is_numeric_value(value) and tokens[-1][1] and \
            words[-1] in _TRANSPORT_CARRIERS:
        return False
    # A carrier compound disqualifies count/bare-plural
    # readings; a lone stem-carrier (otp in max_otps) does not.
    has_carrier = _head_has_carrier_compound(tokens)
    # 1. Count names: quantifier + plural stem, plural stem +
    # count tail, attempts, per-unit rates. A carrier anywhere
    # disqualifies the count reading (authcodes_count).
    if not has_carrier:
        if "per" in words:
            idx = words.index("per")
            core, unit = tokens[:idx], tokens[idx + 1:]
            if core and unit and not any(
                    _is_carrier(t[0]) for t in unit) and (
                    core[-1][1] and _is_stem(core[-1][0])
                    or core[-1][0] in _COUNT_TAILS
                    or _is_stem(core[-1][0])):
                return False
        if words[-1] in ("attempt", "attempts"):
            return False
        # quantifier(s) + [stem] + plural stem (+ tails);
        # leading verb/other segments from an assignment
        # name ("run --max_sessions=5") do not change the
        # count reading.
        i = 0
        while i < len(tokens) and not (
                _is_stem(words[i]) or _is_carrier(words[i])
                or words[i] in _CRED_NOUNS
                or words[i] in _METADATA_TAILS
                or words[i] in _COUNT_MODIFIERS
                or words[i] in _CRED_WEAK_PREFIXES
                or words[i] in _BARE_CODE_NAMES):
            i += 1
        while i < len(tokens) and words[i] in _COUNT_MODIFIERS \
                and words[i] != "per":
            i += 1
        if i and i < len(tokens):
            rest = tokens[i:]
            if rest[0][1] and _is_stem(rest[0][0]) and all(
                    t[0] in _METADATA_TAILS
                    or t[0] in _COUNT_MODIFIERS
                    for t in rest[1:]):
                return False
            if len(rest) >= 2 and _is_stem(rest[0][0]) \
                    and rest[1][1] and _is_stem(rest[1][0]) \
                    and all(t[0] in _METADATA_TAILS
                            or t[0] in _COUNT_MODIFIERS
                            for t in rest[2:]):
                return False
        # plural stem + count/metadata tail(s)
        if tokens[0][1] and _is_stem(words[0]) and len(tokens) > 1 \
                and all(w in _METADATA_TAILS
                        or w in _COUNT_MODIFIERS
                        for w in words[1:]):
            return False
    # Bare plural stem (sessions / tokens / auth_tokens /
    # sessions2): a count only with a numeric value in key
    # position; a field name in fused position.
    if not has_carrier and tokens[-1][1] \
            and _is_stem(words[-1]) and not (
                len(words) > 1 and words[-1] == "credential"
                and any(_is_stem(w) for w in words[:-1])) and not (
                words[-1] == "key" and len(words) > 1 and not any(
                    _is_stem(w) or w in _CRED_WEAK_PREFIXES
                    for w in words[:-1])) and all(
                _is_stem(w) or w in _CRED_WEAK_PREFIXES
                or w not in _METADATA_TAILS
                for w in words[:-1]) and not any(
                w in _COUNT_MODIFIERS for w in words[:-1]):
        if mode == "fused":
            return False
        return not _is_numeric_value(value)
    # 1b. Count determination, structural (B4-R6c-R1-R1): a
    # numeric value with an unknown or plural tail segment is
    # an event count in every path (auth_retries=5,
    # auth_retry=5, auth_foo=5, auth_grants=5,
    # token_tickets=5, JSON {"auth_retries": 5} alike); no
    # per-path event-noun list. Carrier compounds and
    # carrier plurals stay refused (auth_code=5,
    # auth_codes=5, auth_values=5, auth_otps=5,
    # auth_credentials=5), a singular credential noun tail
    # stays refused (auth_token=5), and a credential-shaped
    # value is refused by the value scan, not here.
    if _is_numeric_value(value) and not has_carrier \
            and len(words) >= 2 and not any(
                _is_carrier(w) or w in _BARE_CODE_NAMES
                for w in words) and not (
                words[-1] == "credential") and (
                tokens[-1][1] or words[-1] in _REFERENCE_SEGMENTS
                or words[-1] not in _VOCAB_WORDS):
        return False
    # Digit-suffixed bare credential names (B4-R6a-R3-R1):
    # token2 / session2 / secret2 / key2 / auth2 / sid2 /
    # sid3 refuse in every mode, JSON keys included; a
    # reference/count tail after them (token2_count) and the
    # bare-plural numeric form (sessions2=5) already passed
    # above and stay legit.
    if digit_kin and all(
            w in _KEY_SEGMENTS_CRED or w == "key"
            or w in _CRED_WEAK_PREFIXES for w in words) and any(
            w in _KEY_SEGMENTS_CRED or w == "key"
            for w in words):
        return True
    # 2. Metadata tail chain: exempt only when the head is not
    # a carrier compound (B4-R6a/R6e, one order both ways).
    tail = 0
    while tail < len(tokens):
        word = words[len(tokens) - 1 - tail]
        if word not in _METADATA_TAILS:
            break
        # auth is a stem as well as a tail spelling: never
        # strip it as a tail when the remaining head joins it
        # to a carrier / count / stem reading (code_auth_max,
        # max_auth_failures); the full-sequence carrier
        # judgment below then decides. A lone other head
        # (login_auth) keeps the old tail reading.
        if _is_stem(word) and (tail == len(tokens) - 1 or any(
                _is_carrier(w) or _is_stem(w)
                or w in _COUNT_MODIFIERS
                or w in _CRED_WEAK_PREFIXES
                or w in _METADATA_TAILS
                for w in words[:len(tokens) - 1 - tail])):
            break
        tail += 1
    if tail and tail < len(tokens):
        # Judge the carrier compound on the full sequence,
        # never on the tail-stripped head alone (B4-R6e-R1):
        # auth is both a stem and a tail spelling, so
        # stripping it mid-chain (code_auth_max) must not
        # leave a lone carrier head for the tail exemption.
        # A carrier alone + tail (code_length, user_data_status)
        # still passes; credential-object + tail
        # (auth_token_count) has no carrier and passes.
        # Reference tails after a hash/digest representation
        # describe the algorithm, like key_algorithm /
        # hash_type (B4-R6c-R1-R1): password_hash_type /
        # token_hash_algorithm pass, while a value carrier
        # before a tail (authcode_count) still refuses.
        tail_words = words[len(tokens) - tail:]
        head_words = words[:len(tokens) - tail]
        if any(w in ("algorithm", "type", "format")
               for w in tail_words) and head_words and (
                head_words[-1] in ("hash", "digest")) and all(
                _is_stem(w) or w in _CRED_NOUNS
                or w in _REFERENCE_SEGMENTS
                for w in head_words[:-1]):
            return False
        if _head_has_carrier_compound(tokens):
            return True
        # Unknown middle segment judged before tail
        # exemption (B4-R6b-R1-R1-R2): an unknown segment
        # between a credential segment and a weak state
        # tail refuses (token_foo_state, key_foo_state,
        # foobar_auth); a known object/reference segment
        # in the same place passes (token_device_state,
        # user_auth), and a strong reference tail exempts
        # an opaque object segment alike (session_foo_id,
        # key_foo_file, token_foo_type).
        def _credential(word):
            return (_is_stem(word) or word in _CRED_NOUNS
                    or word in _BARE_CODE_NAMES)

        # Terminal auth (round-6): a terminal auth segment
        # is a credential name whatever the head semantic
        # class (email_auth, phone_auth, login_auth,
        # bar_auth, user_auth refuse alike).
        if tail_words == ["auth"] and head_words:
            return True
        if tail_words[-1] in _WEAK_TAILS:
            # Compound credential head + state weak tail
            # (round-6): token_secret_state and
            # token_auth_state refuse like token_bar_state,
            # whatever the head composition; a single
            # credential segment (token_state, api_key_status)
            # and a config tail (session_cookie_secure)
            # stay legit.
            if tail_words[-1] in _STATE_WEAK_TAILS:
                head_all = words[:-1]
                cred_count = sum(
                    1 for w in head_all
                    if _is_stem(w) or w in _CRED_NOUNS
                    or w in _BARE_CODE_NAMES
                    or w in ("apikey", "passcode",
                             "passphrase"))
                if cred_count >= 2:
                    return True
            # Credential segment + weak tail (round-5): the
            # exemption is structural, never by middle-word
            # membership -- every non-credential head segment
            # must be an object / weak-descriptor segment
            # (token_device_state, session_state_status,
            # api_key_status pass); a known non-object
            # middle refuses exactly like an unknown one
            # (token_bar_state, token_area_state,
            # token_reason_state, token_source_state,
            # token_http_state, token_qr_state,
            # token_exit_state, token_return_state,
            # token_dial_state, token_foo_state refuse).
            # Object-reference exemption stays with strong
            # reference tails (session_foo_id, key_foo_file,
            # token_foo_type pass above).
            # Judge the full sequence minus the terminal
            # weak tail: tail stripping must not eat a
            # metadata middle segment (token_source_state
            # refuses like token_bar_state).
            head_all = words[:-1]
            if any(_credential(w) for w in head_all) and any(
                    not _credential(w)
                    and w not in _OBJECT_REFERENCE
                    and w not in _CLASSIFICATION_HEADS
                    and w not in _WEAK_TAILS
                    and w not in _CRED_WEAK_PREFIXES
                    and w not in ("serial", "form", "button")
                    and not (_is_dictionary_word(w)
                             and w not in
                             _REFERENCE_ONLY_HEADS
                             and not _is_security_head(w)
                             and w not in
                             _PROTOCOL_VENDOR_HEADS
                             and w not in _CODE_PURPOSE_HEADS)
                    for w in head_all):
                return True
        return False
    if tail == len(tokens):
        # A lone metadata word passes (status, server, count);
        # a lone credential stem that is also a tail spelling
        # (auth) still carries the value in key position.
        return mode == "key" and any(
            w in _KEY_SEGMENTS_CRED for w in words)
    # 2a. Data-key qualifier, semantic class (round-6):
    # a data-structure / generic-descriptor / format /
    # abstract-classification qualifier joined to the key
    # noun names a data-structure key (primary_key,
    # modern_key, common_key, first_key, text_key,
    # data_key, business_key, tenant_key, public_key pass);
    # a credential / payment / permission / personal /
    # channel qualifier and an unknown non-word qualifier
    # still refuse (agent_key, payment_key, wireless_key,
    # personal_key, confidential_key, email_key, foo_key,
    # foobar_key, google_key). Word-form suffixes decide
    # nothing; the qualifier semantic class decides.
    if words[-1] == "key" and len(words) >= 2:
        # Identity / role / ownership, credential, channel,
        # payment, purpose, protocol and carrier qualifiers
        # refuse (round-7); a data-structure / descriptor
        # qualifier passes by word class, listed or not
        # (spatial_key, slug_key, readonly2_key pass), an
        # unknown non-word qualifier still refuses below
        # (foo_key, foobar_key). Digit kin judge as their
        # base, in the token or stripped here alike.
        qualifiers = [w if _is_carrier(w)
                      else w.rstrip("0123456789")
                      for w in words[:-1]]
        if any((w in _CREDENTIAL_KEY_QUALIFIERS
                and w != "entry")
               or _is_identity_qualifier(w)
               or _is_security_head(w)
               or (_is_carrier(w)
                   and w not in _DATA_KEY_QUALIFIERS)
               for w in qualifiers):
            return True
        if all(w in _DATA_KEY_QUALIFIERS
               or w in _IDENTIFIER_HEADS
               or w == "entry"
               or (_is_dictionary_word(w)
                   and not _is_identity_qualifier(w)
                   and not _is_security_head(w)
                   and w not in _PROTOCOL_VENDOR_HEADS
                   and w not in _CODE_PURPOSE_HEADS)
               for w in qualifiers):
            return False
    # Key noun joined to an identity segment in either
    # order is that identity's key (key_teacher, key_boss
    # refuse like teacher_key, boss_key); a metadata tail
    # already exempted above keeps its reading
    # (key_owner, key_tenant, key_fingerprint pass).
    if "key" in words and any(
            (_is_identity_qualifier(w)
             or _is_security_head(w)
             or w in _CREDENTIAL_KEY_QUALIFIERS)
            and w not in _METADATA_TAILS for w in words):
        return True
    # 2b. Representation determination, structural
    # (B4-R6b-R1-R1): a credential segment (stem / noun /
    # bare code / auth-protocol head) joined to any
    # non-reference suffix, prefix or middle segment refuses
    # -- key_xz, xz_key, key_state_xz, token_utf8,
    # password_bcrypt, rsa_key, aes256_key, ed25519_key and
    # every unlisted sibling alike, in every path. The only
    # exemption class is reference/count segments (key_file,
    # key_type, key_algorithm, key_store, auth_count,
    # oauth_redirect_uri pass, decided above or here); a
    # non-credential head stays legit (file_xz, text_utf8,
    # charset_utf8, data_yaml, failure_code, error_value,
    # xz_auth_count with no carrier segment).
    if any(_is_stem(w) or (w in _CRED_NOUNS
                           and w != "ticket")
           or w in _BARE_CODE_NAMES for w in words) and any(
            w not in _REFERENCE_SEGMENTS and not _is_stem(w)
            and w not in _CRED_NOUNS and not _is_carrier(w)
            and w not in _BARE_CODE_NAMES
            and not (_is_reference_word(w)
                     and not _is_identity_qualifier(w))
            for w in words):
        return True
    # 3. Carrier / noun compounds carry the value.
    if _head_has_carrier_compound(tokens):
        return True
    if any(w in _BARE_CODE_NAMES for w in words):
        return True
    # stem/weak x (metadata)* x noun/stem adjacency:
    # auth_token, session_key, user_password, oauth_token,
    # session_file_token. Weak prefixes only before a stem or
    # noun (user_data stays legit, handled above).
    core = [w for w in words
            if w not in _METADATA_TAILS or _is_stem(w)]
    for first, second in zip(core, core[1:]):
        if (_is_stem(first) or first in _CRED_WEAK_PREFIXES) \
                and (_is_stem(second) or second in _CRED_NOUNS):
            # api + key already merged to the apikey stem;
            # a lone weak/other prefix before a stem in fused
            # position is a field name (footoken), in key
            # position the credential segment rule below bites.
            if mode == "fused" and first not in _CRED_STEMS \
                    and first not in _AUTH_FAMILY_HEADS \
                    and first not in _CRED_WEAK_PREFIXES:
                continue
            return True
    if words == ["key"]:
        return mode == "key"
    # 4. Bare credential segment in key position.
    if mode == "key":
        cred_segments = _KEY_SEGMENTS_CRED | {
            "apikey", "passcode", "passphrase"}
        if any(w in cred_segments for w in words):
            return True
        if digit_kin and any(_is_stem(w) for w in words):
            return True
    return False


def _fused_fallback(norm, _depth=0):
    """Unparseable fused spelling with an arbitrary prefix
    (foosessionvalue / theauthcode / foosessionstatevalue):
    strip a trailing carrier/noun/metadata spelling and judge
    the head by the same rules. Legit heads that merely end
    in a stem spelling (monkeyvalue, compassvalue) pass."""
    if not norm or _depth > 4:
        return False
    for head in _LEGIT_STEM_HEADS:
        if norm.startswith(head) and norm[len(head):] in _NAME_VOCAB:
            return False
    # Fused unknown-remainder backstop (B4-R6b-R1-R1-R2):
    # a credential segment fused to an unknown
    # non-reference remainder, or an unknown head fused to
    # a credential segment, is the separated credential +
    # non-reference-suffix rule in fused spelling, at any
    # remainder/head length (keyfoobar, authfoobar, fookey,
    # authqqqq, keyqqqq, sidqqqq, otpqqqq, qqqkey, xyzkey
    # refuse like key_foobar / auth_foobar / foo_key; the
    # old length/digit thresholds leaked longer unknown
    # remainders). Segmentable spellings already judged in
    # _classify_name; common English words that merely
    # contain a stem spelling stay legit (keyboard, author,
    # passenger, pineapple, signal, sidecar, sesame,
    # certain, apiary, tokyo, bypass, turnkey kin).
    if norm.rstrip("0123456789") in _LEGIT_FUSED_WORDS:
        return False
    # Fused dictionary compound (round-7): a dictionary
    # head fused to a value carrier or the key noun judges
    # like the separated spelling (recipecode, isbncode,
    # kangarookey pass); a security / purpose / protocol /
    # vendor / stem / nonce head still refuses below
    # (googlecode, wpacode, foocode, secretcode), and an
    # identity head fused to key still refuses
    # (teacherkey kin, segmentable or not).
    for tail in ("code", "value", "link", "data", "hash",
                 "key"):
        if norm.endswith(tail) and len(norm) > len(tail):
            head = norm[:-len(tail)].rstrip("0123456789")
            if _is_reference_word(head) and not (
                    tail == "key"
                    and _is_identity_qualifier(head)):
                return False
            break
    # Purpose + code fused with an unknown head
    # (foobarconfirmationcode kin) refuses like the
    # separated purpose compound.
    if "code" in norm and any(
            w in norm for w in _CODE_PURPOSE_HEADS):
        return True
    # Fused data-key qualifier (businesskey / modernkey /
    # hashkey kin) passes like the separated spelling, by
    # qualifier semantic class; a credential qualifier or
    # an unknown non-word head fused to key still refuses
    # (agentkey, fookey, qqqkey) in the stem scan below.
    if norm.endswith("key") and len(norm) > 3:
        head = norm[:-3].rstrip("0123456789")
        if head in _DATA_KEY_QUALIFIERS or (
                _is_dictionary_word(head)
                and not _is_identity_qualifier(head)
                and not _is_security_head(head)
                and head not in _CREDENTIAL_KEY_QUALIFIERS):
            return False
    stems = sorted(
        _CRED_STEMS | _CRED_NOUNS | _BARE_CODE_NAMES
        | _AUTH_FAMILY_HEADS, key=len, reverse=True)
    for stem in stems:
        if norm.startswith(stem) and len(norm) > len(stem):
            rest = norm[len(stem):].rstrip("0123456789")
            if rest not in _REFERENCE_SEGMENTS and not (
                    rest in _NAME_VOCAB) and not (
                    stem not in _BARE_CREDENTIAL_STEMS
                    and _is_reference_word(rest)
                    and not _is_identity_qualifier(rest)):
                return True
        if norm.endswith(stem) and len(norm) > len(stem):
            head = norm[:-len(stem)]
            if head not in _REFERENCE_SEGMENTS and not (
                    head in _NAME_VOCAB):
                return True
    # Encoding digit-pattern suffix after an arbitrary head
    # (foosessionbase85 kin): same carrier class, same judge.
    m = re.search(
        r"(?:base|sha|rot|md|crc|aes|utf|shake|pkcs|argon"
        r"|pbkdf|chacha|salsa|rc|blake|murmur|secp|curve"
        r"|latin|ed|x|b)[0-9]+$|(?:ascii85|a85|z85)$", norm)
    if m and m.start() > 0:
        head = norm[:m.start()]
        stripped = head
        while True:
            for meta in sorted(_METADATA_TAILS, key=len,
                               reverse=True):
                if stripped.endswith(meta) and \
                        len(stripped) > len(meta):
                    stripped = stripped[:-len(meta)]
                    break
            else:
                break
        if _stem_at_end(stripped, _CRED_STEMS) or \
                _fused_credential_name(head, _depth + 1):
            return True
    tails = sorted(_NAME_VOCAB, key=len, reverse=True)
    for tail in tails:
        if not norm.endswith(tail) or len(norm) <= len(tail):
            continue
        canon = _NAME_VOCAB[tail]
        head = norm[:-len(tail)].rstrip("0123456789")
        if _is_carrier(canon) or canon in _CRED_NOUNS:
            # Fused carrier compound head, default refuse
            # (round-5): an unknown head fused to a value
            # carrier refuses like the separated spelling
            # (wpacode, googlevalue, foovalue); a reference /
            # object / weak-prefix / carrier head stays legit
            # (barcode, errorcode, userdata, encodedvalue,
            # monkeyvalue).
            if canon in _VALUE_CARRIERS and head not in (
                    _REFERENCE_HEADS | _REFERENCE_SEGMENTS
                    | _CRED_WEAK_PREFIXES | _OBJECT_REFERENCE
                    | _METADATA_TAILS | _LEGIT_STEM_HEADS) \
                    and head not in _CRED_CARRIERS \
                    and not _is_reference_word(head):
                return True
            stripped = head
            while True:
                for meta in sorted(_METADATA_TAILS, key=len,
                                   reverse=True):
                    if stripped.endswith(meta) and \
                            len(stripped) > len(meta):
                        stripped = stripped[:-len(meta)]
                        break
                else:
                    break
            if _stem_at_end(stripped, _CRED_STEMS):
                return True
            if _fused_credential_name(head, _depth + 1):
                return True
        elif canon in _METADATA_TAILS or canon in _COUNT_TAILS:
            if _fused_credential_name(head, _depth + 1):
                return True
    return False


def _fused_credential_name(norm: str, _depth: int = 0) -> bool:
    """Judge one fused (separator-free) name. ``norm`` is
    already [a-z0-9] only, %-decoded by the caller."""
    base = norm
    if not base or _depth > 4:
        return False
    if base in ("cfid", "cftoken", "connectsid") or base.endswith(
            ("sessid", "sessionid", "sesskey", "sessionkey")):
        return True
    nodigit_base = base.rstrip("0123456789")
    # Segment-aware sid rule (B4-R6a-R3-R1-R1): ssid /
    # bssid / essid / capsid (and plurals) are network
    # identifiers / a common English word, not session
    # ids, in every path; every other fused stem+sid
    # spelling refuses (foosid, devicesid, serversid and
    # digit kin), separated *_sid unchanged.
    if nodigit_base in _LEGIT_SID_WORDS or (
            nodigit_base.endswith("s")
            and nodigit_base[:-1] in _LEGIT_SID_WORDS):
        return False
    # Digit-suffixed bare credential names, fused spelling
    # (token2 / sid2 / auth2 kin; separated forms judge in
    # _classify_name, same result).
    if nodigit_base != base and (
            nodigit_base in _KEY_SEGMENTS_CRED
            or nodigit_base == "key"):
        return True
    # Fused compound proper-name head (round-8): a
    # non-dictionary compound head fused to a carrier or
    # the key noun refuses like the separated spelling
    # (airtablecode / salesforcekey / datadogcode kin);
    # segmentation into dictionary parts never launders
    # a coined proper name into a classification head.
    # A dictionary, supplement or vocab head (recipecode,
    # errorcode, readonlykey, directorkey kin) judges by
    # the segment pipeline below.
    for _tail in ("code", "value", "link", "data",
                  "hash", "key"):
        if base.endswith(_tail) and len(base) > len(_tail):
            _head = base[:-len(_tail)].rstrip("0123456789")
            if _tail == "key" and (
                    _head in _LEXICON_WORDS
                    or _head in _LEXICON_SUPPLEMENT
                    or _head in _VOCAB_WORDS):
                return _head != "entry" and (
                    _is_identity_qualifier(_head)
                    or _is_security_head(_head)
                    or _head in _CREDENTIAL_KEY_QUALIFIERS)
            if _head not in _LEXICON_WORDS and \
                    _head not in _LEXICON_SUPPLEMENT and \
                    _head not in _VOCAB_WORDS:
                _parsed_head = _segment_fused(_head)
                if _parsed_head is not None and \
                        len(_parsed_head) >= 2 and not any(
                            _is_stem(t[0])
                            or t[0] in _CRED_NOUNS
                            or t[0] in _BARE_CODE_NAMES
                            or t[0] in _AUTH_FAMILY_HEADS
                            or t[0] in _CODE_PURPOSE_HEADS
                            or _is_security_head(t[0])
                            or t[0] in
                            _PROTOCOL_VENDOR_HEADS
                            for t in _parsed_head):
                    return True
            break
    tokens = _segment_fused(base)
    if tokens is None:
        nodigit = re.sub(r"[0-9]", "", base)
        if nodigit != base:
            tokens = _segment_fused(nodigit)
    if tokens is not None:
        if _classify_name(tokens, "fused"):
            return True
        # A segmentable spelling whose terminal segment is
        # a legit sid word passes (ssid kin above); any
        # other segmentable *sid spelling already refused
        # in _classify_name (terminal sid rule).
        return False
    # Sid determination is a suffix rule, independent of
    # the stem list (B4-R6a-R3-R1): unsegmentable
    # devicesid / browsersid / mobilesid / foosid / barsid
    # and digit kin refuse like serversid / clientsid /
    # usersid, fused and separated, JSON keys included.
    if len(nodigit_base) > 3 and nodigit_base.endswith("sid"):
        return True
    # Fused session object id (round-6): an unsegmentable
    # object segment between the session stem and a
    # terminal id passes like the separated spelling
    # (sessionfooid like session_foo_id); a descriptor or
    # credential/carrier middle still refuses
    # (sessionstateid, sessiontokenid,
    # sessiontenantphraseid).
    m = re.fullmatch(r"(?:session|sess|ses|sid)(.+)id", base)
    if m:
        middle = m.group(1)
        if middle in _DESCRIPTOR_CHAIN_SEGMENTS or any(
                w in middle for w in (
                    "state", "status", "token", "secret",
                    "auth", "cookie", "key", "code", "value",
                    "data", "hash", "phrase", "word",
                    "mnemonic", "ticket", "sign", "sig",
                    "otp", "password", "credential", "oauth",
                    "saml", "openid", "kerberos", "session",
                    "sid", "sess", "ses")):
            return True
        return False
    return _fused_fallback(base, _depth)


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
    """JSON keys judge by the identical classify result as
    query / description / flag names (B4-R6a-R1-R1-R1):
    session_foo_id, key_foo_file and token_foo_type pass
    as JSON keys exactly as they do in a query, and
    token2x, oauth2, session_sig_id, confirmation_code,
    keyfoobar and token_foo_state refuse exactly as they
    do in a query. No fused-mode divergence and no
    separator-stripped re-judgment: a scalar (or list)
    value is judged by _key_is_credential_name with the
    same value, so a numeric count passes exactly as
    auth_retries=5 / session_ids=5 does. A dict value is a
    container, not a value carrier: its name is judged
    for carrier compounds only (session_token: {...}
    refuses, session: {...} / auth: {...} containers
    pass, inner keys judged separately), except the
    exact credential-key set, which refuses in any shape.
    The manifest connector auth field (auth: oauth /
    api_key / none) is the one structural scalar
    exemption, like auth=login in a query."""
    if key == "auth" and isinstance(value, str) and \
            value in _AUTH_TYPES:
        return False
    if isinstance(value, dict):
        tokens = _name_tokens(key)
        if _classify_name(tokens, "fused", value):
            return True
        norm = _norm_key(key)
        return norm in _CREDENTIAL_KEYS or norm.endswith(
            _CREDENTIAL_KEY_SUFFIXES)
    return _key_is_credential_name(key, "assign", value)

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
                if _is_credential_key(k, v):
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
# Digit-start protocol names (8021x_code, 2fa_code,
# 3des_key) are names too (B4-R6a-R2-R1-R1): the one
# name shape allows a digit-start segment with a letter.
_NAME = (r"(?:[A-Za-z][A-Za-z0-9]*|[0-9]+[A-Za-z][A-Za-z0-9]*)"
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
    "jsessionid", "phpsessid", "code",
}
_B64_CANDIDATE = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
_HEX_CANDIDATE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_KEY_SEGMENTS_CRED = {
    "token", "secret", "password", "passwd", "pwd", "credential",
    "credentials", "apikey", "authkey", "privatekey", "accesskey",
    "passphrase", "authorization", "cookie", "auth", "jwt", "sid",
    "bearer", "session", "sessionid", "signature", "sig",
    "sign", "pass",
    "ses", "sess", "otp", "totp", "mfa", "pin", "csrf", "xsrf",
    "mnemonic", "cvv", "cvc", "ssn", "iban",
}
# Metadata / reference tails: session_timeout, token_count,
# api_key_file, secret_name, session_status describe a credential,
# never carry one. One set, shared with the fused-name judge.
_KEY_TAIL_SAFE = _METADATA_TAILS


def _name_tokens(key: str):
    """Tokenize a separated/camel name into the same token
    sequence the fused judge sees: segments split on
    [-_. \\t/+\\\\[\\]] plus camel humps, %-decoded, each
    segment expanded by the fused segmentation when it is a
    compound (authcodes -> auth|codes, sessionstate ->
    session|state, maxsessions -> max|sessions)."""
    decoded = key
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", _fold(decoded))
    segments = [s.lower() for s in
                re.split(r"[-_. \t/+\\\[\]]+", camel) if s]
    merged = []
    i = 0
    while i < len(segments):
        pair = tuple(segments[i:i + 2])
        if pair in (("api", "key"), ("pass", "word"),
                    ("pass", "code"), ("quoted", "printable"),
                    ("one", "time"), ("open", "id"),
                    ("sign", "in"), ("sign", "up"),
                    ("sign", "out"), ("log", "in"),
                    ("log", "out"), ("two", "factor"),
                    ("multi", "factor")):
            merged.append("".join(pair))
            i += 2
        elif pair == ("api", "keys"):
            merged.append("apikeys")
            i += 2
        else:
            merged.append(segments[i])
            i += 1
    tokens = []
    for seg in merged:
        if seg.isdigit():
            tokens.append(("#digit", False, True))
        elif seg in _NAME_VOCAB:
            canon = _NAME_VOCAB[seg]
            tokens.append((canon, seg != canon, False))
        elif _ENCODING_PATTERN.fullmatch(seg):
            # Encoding digit forms segment as their carrier
            # / representation token (base85 -> encoded,
            # utf8 -> utf, aes256 -> aes), never as a
            # digit-kin metadata word (base85 is not the
            # base reference tail).
            tokens.extend(_segment_fused(seg))
        else:
            base = seg.rstrip("0123456789")
            if base != seg and base in _NAME_VOCAB:
                canon = _NAME_VOCAB[base]
                tokens.append((canon, base != canon, True))
                continue
            if seg in _LEXICON_WORDS or \
                    seg in _LEXICON_SUPPLEMENT:
                # A dictionary word is one token, however
                # it segments (bookshelf / snowman /
                # ladybug / signpost kin): its parts never
                # judge separately (snowman_key is an
                # object key, not a man key).
                tokens.append((seg, False, False))
                continue
            parsed = _segment_fused(seg)
            if parsed is None:
                nodigit = re.sub(r"[0-9]", "", seg)
                if nodigit != seg:
                    parsed = _segment_fused(nodigit)
            _compound_head = None
            for _tail in ("code", "value", "link", "data",
                          "hash", "key"):
                if seg.endswith(_tail) and \
                        len(seg) > len(_tail):
                    _compound_head = seg[:-len(_tail)] \
                        .rstrip("0123456789")
                    break
            if parsed is not None and len(parsed) >= 2 and (
                    _compound_head is not None and (
                        _compound_head in _LEXICON_WORDS
                        or _compound_head in
                        _LEXICON_SUPPLEMENT
                        or _compound_head in _VOCAB_WORDS
                        or (
                            _segment_fused(_compound_head)
                            is not None
                            and len(_segment_fused(
                                _compound_head)) >= 2
                            and not any(
                                _is_stem(t[0])
                                or t[0] in _CRED_NOUNS
                                or t[0] in _BARE_CODE_NAMES
                                or t[0] in _TRANSPORT_CARRIERS
                                or t[0] in
                                _AUTH_FAMILY_HEADS
                                or t[0] in
                                _CODE_PURPOSE_HEADS
                                or _is_security_head(t[0])
                                or t[0] in
                                _PROTOCOL_VENDOR_HEADS
                                for t in _segment_fused(
                                    _compound_head))))
                    or not any(
                        _is_stem(t[0])
                        or t[0] in _CRED_NOUNS
                        or t[0] in _BARE_CODE_NAMES
                        or t[0] in _TRANSPORT_CARRIERS
                        or t[0] in _AUTH_FAMILY_HEADS
                        or t[0] in _CODE_PURPOSE_HEADS
                        or _is_security_head(t[0])
                        or t[0] in _PROTOCOL_VENDOR_HEADS
                        for t in parsed)):
                # A non-dictionary compound of dictionary
                # parts is a coined proper name, not its
                # parts (airtable / salesforce /
                # servicenow / datadog kin, round-8): it
                # judges as one unknown head, so a carrier
                # or key noun after it refuses exactly like
                # a nonce head. A compound carrying a
                # credential segment still expands
                # (authcodes / sessionstate / readonlykey
                # kin), and a dictionary compound above
                # stays one dictionary token.
                parsed = None
            if parsed is not None:
                tokens.extend(parsed)
            elif _fused_credential_name(seg):
                tokens.append(("#cred", False, False))
            else:
                tokens.append((seg, False, False))
    return tokens


def _key_is_credential_name(key: str, context: str = "assign",
                            value=None) -> bool:
    """Judge a query/assignment/flag name by the one name
    pipeline (B4-R6): tokenize, then the fixed decision order
    in _classify_name. ``value`` only decides the bare-plural
    count form (sessions=5 passes, sessions=<value> refuses)."""
    tokens = _name_tokens(key)
    if not tokens:
        return False
    if _classify_name(tokens, "key", value):
        return True
    # Bare plural stem with a numeric value is a count in
    # every spelling (M1): the exact credential-key set
    # (cookies / credentials) must not override the
    # bare-plural numeric gate that sessions=5 passes.
    words = [t[0] for t in tokens if t[0] != "#digit"]
    if words and tokens[-1][1] and _is_stem(words[-1]) \
            and not _head_has_carrier_compound(tokens) \
            and _is_numeric_value(value) and not (
                len(words) > 1 and words[-1] == "credential"
                and any(_is_stem(w) for w in words[:-1])):
        return False
    norm = _norm_key(key)
    if norm in _CREDENTIAL_KEYS:
        return True
    if norm.endswith(_CREDENTIAL_KEY_SUFFIXES):
        # A count/metadata reading already passed above
        # (token_count, auth_token_count, max_secrets kin);
        # the suffix rule must not re-block it.
        words = [t[0] for t in tokens]
        if words[-1] in _METADATA_TAILS \
                or words[-1] in _COUNT_TAILS:
            return False
        if tokens[-1][1] and any(
                w in _COUNT_MODIFIERS for w in words[:-1]):
            return False
        return True
    return False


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
                key = " ".join(segs)
            if re.split(r"[-_. \t/+\\]+", key.strip().lower())[-1] in (
                    "authorization", "auth") and \
                    value.lower().strip("\"'`,;.") in (
                        "bearer", "basic") + tuple(_AUTH_ACTIONS):
                continue  # scheme/action word, not a value
            if _key_is_credential_name(key, "assign", value) \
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
