"""Per-account proxy pool for Octopus (pure standard library).

Borrowed idea (reimplemented from scratch, no third-party code): give every
account its own independent HTTP/SOCKS5 (or Clash-type) proxy, parse Clash
subscriptions, rotate round-robin and fail over on health errors.

sing-box is NOT bundled: upstream sing-box is GPL-3.0-or-later with an added
naming/non-association term, while this repository is proprietary
(All Rights Reserved). Shipping the sing-box binary inside Octopus would
trigger GPL source obligations. This module therefore only *generates*
sing-box outbound JSON for a sing-box binary the user installs themselves,
and otherwise works with plain HTTP/SOCKS5 proxy URLs.

Secrets (passwords, UUIDs) never appear in repr()/str(); they are only
emitted by proxy_url() and to_singbox_outbound(), which the caller must
treat as secret material.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

__all__ = [
    "Proxy",
    "ProxyPool",
    "ProxyPoolError",
    "parse_clash_yaml",
    "parse_subscription",
    "parse_proxy_uri",
    "to_singbox_outbound",
    "to_singbox_config",
    "tcp_probe",
]

SUPPORTED_TYPES = ("http", "https", "socks5", "ss", "vmess", "trojan", "vless", "hysteria2")
_SECRET_KEYS = {"password", "uuid", "auth", "psk", "private-key", "private_key", "token"}


class ProxyPoolError(RuntimeError):
    """Raised when no healthy proxy is available or input is unusable."""


def _validate_server(server: str) -> str:
    """Return a canonical bare host (hostname or IP literal, no brackets).

    Rejects anything that could smuggle userinfo/path/query/fragment into a
    proxy URL (``good.example.com@evil.example.com``, ``/path?x=1#frag``),
    whitespace/control characters, YAML anchors (``*anchor``) and other
    non-host characters. Bracketed IPv6 (``[::1]``) is accepted and stored
    bare (``::1``); proxy_url() re-adds the brackets.
    """
    host = server.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host or len(host) > 253:
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in host):
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    if any(c in host for c in "@/?#\\*[]%!~^|<>\"'`;,&=+$(){}"):
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if ":" in host:  # colon only ever belongs to a valid IPv6 literal
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    if host.endswith(".."):
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    # Canonical form: lower-case, one trailing dot stripped, IDN labels in
    # punycode, so EXAMPLE.com. / example.com / unicode IDN share one
    # rotation key and sing-box never sees a raw unicode server.
    labels = host[:-1].split(".") if host.endswith(".") else host.split(".")
    if all(label.isdigit() for label in labels):
        raise ProxyPoolError(f"bad proxy server: {server!r}")  # not a valid IPv4
    if not labels or any(not label or len(label) > 63 for label in labels):
        raise ProxyPoolError(f"bad proxy server: {server!r}")
    canonical = []
    for label in labels:
        # Hex IP spellings (0x7f000001, 0x7f.1) resolve as IPs in some
        # stacks while looking like hostnames here: reject, fail closed.
        if re.fullmatch(r"0[xX][0-9a-fA-F]+", label):
            raise ProxyPoolError(f"bad proxy server: {server!r}")
        if label.startswith("-") or label.endswith("-"):
            raise ProxyPoolError(f"bad proxy server: {server!r}")
        if not all(c.isalnum() or c in "-_" for c in label):
            raise ProxyPoolError(f"bad proxy server: {server!r}")
        label = label.lower()
        if not label.isascii():
            try:
                label = label.encode("idna").decode("ascii")
            except (UnicodeError, ValueError):
                raise ProxyPoolError(f"bad proxy server: {server!r}") from None
        canonical.append(label)
    return ".".join(canonical)


def _norm_key(key: object) -> str:
    """Case/punctuation-insensitive key form: ``WS-OPTS``, ``ws_opts`` and
    ``wsOpts`` all normalize to ``wsopts``; ``publicKey``/``public-key``/
    ``public_key`` to ``publickey``."""
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


# Normalized param key -> canonical alias the sing-box exporter reads.
_PARAM_ALIASES = {
    "wsoptspath": "ws-path", "wspath": "ws-path",
    "wsoptsheadershost": "ws-host", "headershost": "ws-host",
    "wsoptshost": "ws-host", "wshost": "ws-host",
    "realityoptspublickey": "pbk", "publickey": "pbk",
    "realityoptsshortid": "sid", "shortid": "sid",
    "grpcoptsgrpcservicename": "serviceName",
    "grpcoptsservicename": "serviceName",
    "grpcservicename": "serviceName", "servicename": "serviceName",
    "skipcertverify": "skip-cert-verify",
    "obfspassword": "obfs-password",
}
# Top-level scalar params whose case variants must not be dropped.
_PARAM_CANONICAL = ("sni", "host", "path", "flow", "cipher", "insecure",
                    "security", "network", "obfs", "pbk", "sid")


def _canonicalize_params(params: dict[str, str]) -> dict[str, str]:
    """Resolve alias/case variants to canonical exporter keys.

    ``reality-opts: {publicKey, shortId}``, ``ws-opts.headers: {HOST: ...}``,
    ``Headers``/``ws_opts``/``WS-OPTS`` spellings all land on the same
    canonical keys as the kebab-case forms, so security/transport fields
    are never silently dropped (a dropped reality block would export a
    vless outbound with no TLS at all). A reality block with no recognized
    public key, or ws+grpc opts together, fails loudly instead.
    """
    lookup: dict[str, str] = {}
    for k, v in params.items():
        lookup.setdefault(_norm_key(k), v)
    for norm, canonical in _PARAM_ALIASES.items():
        if norm in lookup:
            params.setdefault(canonical, lookup[norm])
    for canonical in _PARAM_CANONICAL:
        if canonical not in params and _norm_key(canonical) in lookup:
            params[canonical] = lookup[_norm_key(canonical)]
    for key in ("security", "network"):
        if key in params:
            params[key] = params[key].strip().lower()
    has_ws = any(_norm_key(k).startswith("wsopts") for k in params)
    has_grpc = any(_norm_key(k).startswith("grpcopts") for k in params)
    has_reality = any(_norm_key(k).startswith("realityopts") for k in params)
    if has_ws and has_grpc:
        raise ProxyPoolError("proxy has both ws-opts and grpc-opts")
    if has_ws:
        params["network"] = "ws"
    if has_grpc:
        params["network"] = "grpc"
    if has_reality or params.get("security") == "reality":
        if not params.get("pbk"):
            raise ProxyPoolError(
                "reality proxy without a recognized public key "
                "(reality-opts public-key/publicKey)")
        params["security"] = "reality"
    return params


@dataclass(frozen=True)
class Proxy:
    name: str
    type: str
    server: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None
    uuid: Optional[str] = None
    params: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Strict types: no silent coercion (bool/float ports, list servers...).
        if not isinstance(self.name, str) or not isinstance(self.type, str):
            raise ProxyPoolError("proxy name and type must be strings")
        if not isinstance(self.server, str):
            raise ProxyPoolError("proxy server must be a string")
        if type(self.port) is not int or not (1 <= self.port <= 65535):
            raise ProxyPoolError(f"bad proxy port: {self.port!r}")
        for field_name in ("username", "password", "uuid"):
            value = getattr(self, field_name)
            if value is not None and not isinstance(value, str):
                raise ProxyPoolError(f"proxy {field_name} must be a string or None")
        if not isinstance(self.params, Mapping):
            raise ProxyPoolError("proxy params must be a mapping")
        params: dict[str, str] = {}
        for k, v in self.params.items():
            if isinstance(v, bool):
                params[str(k)] = "true" if v else "false"
            elif isinstance(v, (str, int, float)):
                params[str(k)] = str(v)
            else:
                raise ProxyPoolError(f"unsupported proxy param value for {k!r}")
        t = self.type.strip().lower()
        t = {"socks": "socks5", "hy2": "hysteria2", "shadowsocks": "ss"}.get(t, t)
        if t not in SUPPORTED_TYPES:
            raise ProxyPoolError(f"unsupported proxy type: {self.type!r}")
        server = _validate_server(self.server)
        name = self.name.strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise ProxyPoolError("proxy name contains control characters")
        if not name:  # empty name gets a generated one, never an empty tag
            name = f"{t}-{server}-{self.port}"
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "type", t)
        object.__setattr__(self, "server", server)
        object.__setattr__(self, "params", _canonicalize_params(params))

    def __repr__(self) -> str:  # secrets redacted
        auth = "auth=<redacted>" if (self.username or self.password or self.uuid) else "auth=None"
        return f"Proxy(name={self.name!r}, type={self.type!r}, server={self.server!r}, port={self.port}, {auth})"

    __str__ = __repr__

    @property
    def key(self) -> str:
        return f"{self.type}://{self.server}:{self.port}#{self.name}"

    def proxy_url(self) -> str:
        """HTTP/SOCKS5 URL for HTTP clients. Contains the password: keep secret."""
        if self.type not in ("http", "https", "socks5"):
            raise ProxyPoolError(
                f"{self.type} proxies cannot be used as a plain proxy URL; "
                "run them through a user-installed sing-box/Clash core instead"
            )
        scheme = "socks5" if self.type == "socks5" else self.type
        auth = ""
        if self.username:
            auth = _quote(self.username)
            if self.password:
                auth += ":" + _quote(self.password)
            auth += "@"
        host = f"[{self.server}]" if ":" in self.server else self.server
        if not host.isascii():  # IDN hostname -> punycode for URL consumers
            try:
                host = host.encode("idna").decode("ascii")
            except (UnicodeError, ValueError):
                raise ProxyPoolError(f"bad proxy server: {self.server!r}") from None
        return f"{scheme}://{auth}{host}:{self.port}"


def _quote(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")


# --------------------------------------------------------------------------
# Subscription parsing
# --------------------------------------------------------------------------

def parse_subscription(text: str) -> list[Proxy]:
    """Parse a Clash subscription body in any common shape.

    Accepts: Clash YAML (``proxies:`` list), JSON (``{"proxies": [...]}`` or a
    bare list), a base64 blob of proxy URIs (one per line), or plain URI lines.
    Unparseable lines are skipped; raises ProxyPoolError if nothing parses.
    """
    if not isinstance(text, str):
        raise ProxyPoolError("subscription must be text")
    body = text.strip().lstrip("\ufeff").strip()
    if not body:
        raise ProxyPoolError("empty subscription")
    if body.startswith("{") or body.startswith("["):
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, RecursionError):
            data = None
        if data is not None:
            if isinstance(data, dict) and "proxies" in data:
                items = data["proxies"]
            elif isinstance(data, dict):
                items = [data]  # a single proxy object
            else:
                items = data
            if isinstance(items, dict):
                items = [items]
            if isinstance(items, list):
                # Per-entry isolation: one unflattenable entry is skipped,
                # its siblings survive (same contract as bad URI lines).
                proxies = []
                for m in items:
                    try:
                        proxy = _proxy_from_mapping(m)
                    except ProxyPoolError:
                        continue
                    if proxy is not None:
                        proxies.append(proxy)
                if proxies:
                    return _dedupe(proxies)
    if "proxies:" in body or re.search(r"(?m)^\s*-\s*\{?\s*name\s*:", body):
        proxies = parse_clash_yaml(body)
        if proxies:
            return proxies
    decoded = _try_base64(body)
    lines = (decoded or body).splitlines()
    proxies = []
    for line in lines:
        line = line.strip()
        if not line or "://" not in line:
            continue
        try:
            proxies.append(parse_proxy_uri(line))
        except ProxyPoolError:
            continue  # skip unsupported/malformed entries, keep the rest
    if not proxies:
        raise ProxyPoolError("no parseable proxies in subscription")
    return _dedupe(proxies)


def _dedupe(proxies: list[Proxy]) -> list[Proxy]:
    # Same key later in the list wins: a re-issued entry is a credential
    # rotation for that endpoint, not a duplicate to silently drop.
    seen: dict[str, Proxy] = {}
    for p in proxies:
        seen[p.key] = p
    return list(seen.values())


def _b64_text(body: str) -> Optional[str]:
    """Strict base64/base64url decode to text, or None. No garbage decodes:
    characters outside the alphabet reject instead of being silently skipped."""
    compact = re.sub(r"\s+", "", body).rstrip("=")
    if not compact or not re.fullmatch(r"[A-Za-z0-9+/_\-]+", compact):
        return None
    padded = compact.translate(str.maketrans("-_", "+/"))
    padded += "=" * (-len(padded) % 4)
    try:
        return base64.b64decode(padded, validate=True).decode("utf-8", "strict")
    except (binascii.Error, UnicodeDecodeError, ValueError, TypeError):
        return None


def _try_base64(body: str) -> Optional[str]:
    compact = re.sub(r"\s+", "", body)
    if "://" in compact or len(compact) < 16:
        return None
    return _b64_text(compact)


def _strict_port(value: object) -> Optional[int]:
    """int port or digit-string port; bool/float/other types are rejected."""
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{1,5}", value.strip()):
        return int(value.strip())
    return None


def _urlsplit(uri: str, scheme: str):
    """urlsplit + hostname/port access, with every ValueError (bad port
    99999/abc, broken IPv6, NFKC tricks) converted to ProxyPoolError so one
    bad line never kills a whole subscription."""
    try:
        parts = urlsplit(uri)
        host, port = parts.hostname, parts.port
    except ValueError as exc:
        raise ProxyPoolError(f"malformed {scheme} URI") from exc
    return parts, host, port


def parse_proxy_uri(uri: str) -> Proxy:
    if not isinstance(uri, str):
        raise ProxyPoolError("proxy URI must be text")
    uri = uri.strip().lstrip("\ufeff").strip()
    scheme, sep, rest = uri.partition("://")
    scheme = scheme.lower()
    if not sep:
        raise ProxyPoolError("malformed proxy URI")
    if scheme == "vmess":
        return _parse_vmess(rest)
    if scheme == "ss":
        return _parse_ss(uri)
    if scheme in ("trojan", "vless", "hysteria2", "hy2", "http", "https", "socks5", "socks"):
        parts, host, port = _urlsplit(uri, scheme)
        if not host or not port:
            raise ProxyPoolError(f"missing host/port in {scheme} URI")
        name = unquote(parts.fragment) or f"{scheme}-{host}-{port}"
        query = dict(parse_qsl(parts.query))
        user = unquote(parts.username) if parts.username else None
        password = unquote(parts.password) if parts.password else None
        uuid = None
        if scheme == "vless":
            uuid, user = user, None
        elif scheme in ("trojan", "hysteria2", "hy2") and user and not password:
            password, user = user, None
        return Proxy(name=name, type=scheme, server=host, port=port,
                     username=user, password=password, uuid=uuid, params=query)
    raise ProxyPoolError(f"unsupported proxy URI scheme: {scheme!r}")


def _parse_ss(uri: str) -> Proxy:
    parts, host, port = _urlsplit(uri, "ss")
    name = unquote(parts.fragment) or "ss"
    query = dict(parse_qsl(parts.query))
    if host and port:  # SIP002: ss://userinfo@host:port
        if parts.password is not None:
            # Plain userinfo: ss://method:password@host (password may itself
            # contain ':' percent-encoded or raw after the first colon).
            method = unquote(parts.username or "")
            password = unquote(parts.password)
        else:
            userinfo = unquote(parts.username or "")
            if ":" in userinfo:  # plain method:password, never base64-decode
                method, _, password = userinfo.partition(":")
            else:
                # Base64 only counts when it decodes to method:password.
                decoded = _b64_text(userinfo)
                if decoded and ":" in decoded:
                    method, _, password = decoded.partition(":")
                else:
                    method, password = userinfo, ""
        if not method:
            raise ProxyPoolError("malformed ss URI: missing method")
        return Proxy(name=name, type="ss", server=host, port=port,
                     password=password or None, params={**query, "cipher": method})
    if "@" in uri[5:].split("#")[0].split("?")[0]:
        # SIP002 shape but missing host or port (legacy base64 has no '@').
        raise ProxyPoolError("malformed ss URI: missing host/port")
    # Legacy: ss://base64(method:password@host:port)
    decoded = _b64_text(uri[5:].split("#")[0].split("?")[0])
    if not decoded or "@" not in decoded:
        raise ProxyPoolError("malformed ss URI")
    creds, _, hostport = decoded.rpartition("@")
    method, _, password = creds.partition(":")
    host, _, port_text = hostport.rpartition(":")
    port = _strict_port(port_text)
    if not method or not host or port is None:
        raise ProxyPoolError("malformed ss URI")
    return Proxy(name=name, type="ss", server=host, port=port,
                 password=password or None, params={**query, "cipher": method})


def _parse_vmess(rest: str) -> Proxy:
    decoded = _b64_text(rest.strip().split("#")[0])
    if not decoded:
        raise ProxyPoolError("malformed vmess URI")
    try:
        cfg = json.loads(decoded)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ProxyPoolError("malformed vmess payload") from exc
    if not isinstance(cfg, dict):
        raise ProxyPoolError("malformed vmess payload")
    port = _strict_port(cfg.get("port"))
    server = cfg.get("add")
    if port is None or not isinstance(server, str) or not server:
        raise ProxyPoolError("malformed vmess payload: bad server/port")
    params = {}
    for k in ("net", "tls", "sni", "host", "path", "scy", "type"):
        v = cfg.get(k)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v):
            params[k] = str(v)
    ps = cfg.get("ps")
    uid = cfg.get("id")
    return Proxy(name=ps if isinstance(ps, str) and ps else "vmess", type="vmess",
                 server=server, port=port,
                 uuid=uid if isinstance(uid, str) and uid else None, params=params)


# --- Minimal Clash YAML subset parser (no PyYAML dependency) ---------------

def _strip_yaml_comment(line: str) -> str:
    """Strip a trailing ``# comment`` outside quotes. A ``#`` only starts a
    comment at line start or after whitespace (YAML rule), so ``p#ss`` and
    quoted ``"p # ss"`` survive intact."""
    quote = None
    i = 0
    while i < len(line):
        c = line[i]
        if quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = None
        elif quote == "'":
            if c == "'":
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
        i += 1
    return line.rstrip()


def _split_top_level(text: str) -> list[str]:
    """Split on commas at bracket depth 0, outside quotes."""
    parts, depth, quote, start = [], 0, None, 0
    i = 0
    while i < len(text):
        c = text[i]
        if quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = None
        elif quote == "'":
            if c == "'":
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _split_kv(text: str) -> tuple[str, Optional[str]]:
    """Split ``key: value`` on the first depth-0, unquoted colon."""
    depth, quote = 0, None
    for i, c in enumerate(text):
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        elif c == ":" and depth == 0:
            return text[:i].strip().strip("\"'"), text[i + 1:].strip()
    return text.strip().strip("\"'"), None


def _yaml_scalar(value: str) -> str:
    value = value.strip().rstrip(",")
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        return inner.replace("''", "'") if value[0] == "'" else inner
    return value


_MAX_NESTING_DEPTH = 32


def _parse_flow_value(value: str, depth: int = 0):
    if depth > _MAX_NESTING_DEPTH:
        raise ProxyPoolError("proxy entry nested too deeply")
    value = value.strip()
    if value.startswith("{") and value.endswith("}"):
        return _parse_flow_map(value, depth)
    if value.startswith("[") and value.endswith("]"):
        return [_parse_flow_value(p, depth + 1)
                for p in _split_top_level(value[1:-1])]
    return _yaml_scalar(value)


def _parse_flow_map(payload: str, depth: int = 0) -> dict:
    if depth > _MAX_NESTING_DEPTH:
        raise ProxyPoolError("proxy entry nested too deeply")
    inner = payload.strip()
    if inner.startswith("{") and inner.endswith("}"):
        inner = inner[1:-1]
    out: dict = {}
    for part in _split_top_level(inner):
        key, value = _split_kv(part)
        if value is not None:
            out[key] = _parse_flow_value(value, depth + 1)
    return out


def _yaml_kv(target: dict, text: str) -> dict:
    key, value = _split_kv(text)
    if value is None:
        return target
    target[key] = {} if value == "" else _parse_flow_value(value)
    return target


def parse_clash_yaml(text: str) -> list[Proxy]:
    """Parse the ``proxies:`` list of a Clash YAML config (subset).

    Handles block items (``- name: x`` + indented keys), flow items
    (``- {name: x, ...}``), a same-line flow list
    (``proxies: [{...}, {...}]``, possibly spanning lines), quoted strings,
    inline ``# comments`` outside quotes, and nested maps/lists
    (``ws-opts``/``reality-opts``/``grpc-opts``/``headers``), which are
    flattened by _proxy_from_mapping. For full YAML fidelity, pre-parse
    with PyYAML and feed dicts to ProxyPool.from_mappings().
    """
    if not isinstance(text, str):
        raise ProxyPoolError("Clash YAML must be text")
    text = text.lstrip("\ufeff")
    raw_lines = [_strip_yaml_comment(line) for line in text.splitlines()]
    items: list[dict] = []
    bad_item_ids: set[int] = set()  # entries isolated per-entry, siblings kept
    in_proxies = False
    proxies_indent = 0
    current: Optional[dict] = None
    current_indent = 0
    # Stack of (indent, container, parent_dict, key) for nested maps/lists.
    stack: list[list] = []
    i = 0
    while i < len(raw_lines):
        raw = raw_lines[i]
        i += 1
        if not raw.strip() or raw.strip() in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if not in_proxies:
            if stripped == "proxies:" or stripped.startswith("proxies:"):
                in_proxies, proxies_indent = True, indent
                rest = stripped[len("proxies:"):].strip()
                if rest.startswith("["):
                    flow = rest
                    while flow.count("[") > flow.count("]") and i < len(raw_lines):
                        flow += " " + raw_lines[i].strip()
                        i += 1
                    inner = flow[1:flow.rfind("]")] if "]" in flow else flow[1:]
                    for part in _split_top_level(inner):
                        if part.startswith("{"):
                            try:
                                items.append(_parse_flow_map(part))
                            except ProxyPoolError:
                                continue  # skip bad entry, keep siblings
            continue
        is_dash = stripped == "-" or stripped.startswith("- ")
        if is_dash and current is not None and indent > current_indent and stack:
            # Nested list item under the current proxy (e.g. alpn:).
            payload = stripped[1:].strip()
            top = stack[-1]
            if isinstance(top[1], dict) and not top[1]:
                top[1] = []
                top[2][top[3]] = top[1]
            if isinstance(top[1], list):
                try:
                    top[1].append(_parse_flow_value(payload) if payload else "")
                except ProxyPoolError:
                    bad_item_ids.add(id(current))
                    current, stack = None, []
            continue
        if indent <= proxies_indent and not is_dash:
            break  # next top-level section
        if is_dash:
            payload = stripped[1:].strip()
            current, current_indent, stack = {}, indent, []
            items.append(current)
            try:
                if payload.startswith("{"):
                    current.update(_parse_flow_map(payload))
                elif payload:
                    key, value = _split_kv(payload)
                    if value == "":
                        nested: dict = {}
                        current[key] = nested
                        stack.append([indent + 2, nested, current, key])
                    elif value is not None:
                        current[key] = _parse_flow_value(value)
            except ProxyPoolError:
                bad_item_ids.add(id(current))
                current, stack = None, []
            continue
        if current is None or indent <= current_indent:
            continue
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1] if stack and isinstance(stack[-1][1], dict) else current
        key, value = _split_kv(stripped)
        if value is None:
            continue
        if value == "":
            nested = {}
            parent[key] = nested
            stack.append([indent, nested, parent, key])
        else:
            try:
                parent[key] = _parse_flow_value(value)
            except ProxyPoolError:
                bad_item_ids.add(id(current))
                current, stack = None, []
    # Per-entry isolation: an unflattenable/too-deep entry is skipped,
    # never fatal to the whole subscription.
    proxies = []
    for m in items:
        if id(m) in bad_item_ids:
            continue
        try:
            proxy = _proxy_from_mapping(m)
        except ProxyPoolError:
            continue
        if proxy is not None:
            proxies.append(proxy)
    return _dedupe(proxies)


def _flatten_params(m: Mapping) -> dict[str, str]:
    """Flatten nested mapping values into ``a-b-c`` param keys.

    Known Clash nests get their sing-box aliases (ws-opts path/Host,
    reality-opts public-key/short-id, grpc-opts service name). Anything
    that cannot be flattened losslessly (list of maps, exotic objects)
    fails loudly with ProxyPoolError instead of being silently dropped.
    """
    params: dict[str, str] = {}

    def put(key: str, value: object) -> None:
        if isinstance(value, bool):
            params[key] = "true" if value else "false"
        elif isinstance(value, (str, int, float)):
            params[key] = str(value)
        elif value is None:
            return
        else:
            raise ProxyPoolError(f"unsupported nested proxy field: {key!r}")

    def walk(prefix: str, value: object, depth: int = 0,
             path_ids: frozenset = frozenset()) -> None:
        # Depth cap + cycle detection: PyYAML anchors can produce
        # self-referential dicts; both must surface as ProxyPoolError,
        # never RecursionError escaping to the caller.
        if depth > _MAX_NESTING_DEPTH or id(value) in path_ids:
            raise ProxyPoolError(f"unsupported nested proxy field: {prefix!r}")
        if isinstance(value, Mapping):
            path_ids = path_ids | {id(value)}
            for k, v in value.items():
                walk(f"{prefix}-{k}" if prefix else str(k), v, depth + 1, path_ids)
        elif isinstance(value, (list, tuple)):
            if all(isinstance(v, (str, int, float, bool)) or v is None for v in value):
                params[prefix] = ",".join(
                    "true" if v is True else "false" if v is False else str(v)
                    for v in value if v is not None)
            else:
                raise ProxyPoolError(f"unsupported nested proxy field: {prefix!r}")
        else:
            put(prefix, value)

    core_norms = {"name", "type", "server", "port", "username", "password", "uuid"}
    for k, v in m.items():
        if _norm_key(k) in core_norms:
            continue
        walk(str(k), v)
    # Alias/case variants (publicKey, HOST, ws_opts, WS-OPTS...) resolve
    # to the canonical exporter keys; unrecognized reality blocks raise.
    return _canonicalize_params(params)


def _proxy_from_mapping(m: object) -> Optional[Proxy]:
    """One mapping -> Proxy, or None for a malformed entry. Non-mapping
    entries and wrong-typed core fields (list server, float/bool port,
    non-string name/type) return None; unflattenable nested fields raise
    ProxyPoolError loudly (see _flatten_params)."""
    if not isinstance(m, Mapping):
        return None
    params = _flatten_params(m)  # may raise loudly, by design

    def core(key: str):
        # Exact key wins; case/punctuation variants (Name, userName) are
        # accepted rather than silently dropping the entry.
        if key in m:
            value = m[key]
        else:
            value = next((v for k, v in m.items()
                          if _norm_key(k) == _norm_key(key)), None)
        return None if isinstance(value, Mapping) and not value else value

    name, ptype, server = core("name"), core("type"), core("server")
    if name is not None and not isinstance(name, str):
        return None
    if not isinstance(ptype, str) or not isinstance(server, str):
        return None
    port = _strict_port(core("port"))
    if port is None:
        return None

    def secret(key: str) -> tuple[bool, Optional[str]]:
        value = core(key)
        if value is None or value == "":
            return True, None
        if isinstance(value, str):
            return True, value
        if type(value) is int:  # numeric password in JSON/YAML
            return True, str(value)
        return False, None

    ok_u, username = secret("username")
    ok_p, password = secret("password")
    uuid_raw = core("uuid")
    if not ok_u or not ok_p:
        return None
    if uuid_raw is not None and not isinstance(uuid_raw, str):
        return None
    try:
        return Proxy(
            name=name if isinstance(name, str) else "",
            type=ptype,
            server=server,
            port=port,
            username=username,
            password=password,
            uuid=uuid_raw or None,
            params=params,
        )
    except ProxyPoolError:
        return None


# --------------------------------------------------------------------------
# sing-box config generation (interface only, no bundled binary)
# --------------------------------------------------------------------------

def to_singbox_outbound(proxy: Proxy, tag: Optional[str] = None) -> dict:
    """Map one proxy to a sing-box outbound dict. Contains secrets."""
    if not isinstance(proxy, Proxy):
        raise ProxyPoolError("expected a Proxy")
    if tag is not None and not isinstance(tag, str):
        raise ProxyPoolError("sing-box tag must be a string")
    if tag is not None and tag.strip() in ("direct", "octopus-proxy",
                                            "octopus-proxy-auto"):
        # Reserved generated tags: a caller-supplied "direct" would make
        # selector defaults ambiguous with the bare direct outbound.
        raise ProxyPoolError(f"sing-box tag {tag.strip()!r} is reserved")
    if tag is not None and any(ord(c) < 32 or ord(c) == 127 for c in tag):
        raise ProxyPoolError("sing-box tag contains control characters")
    p = proxy.params
    base: dict = {"tag": (tag or "").strip() or proxy.name,
                  "server": proxy.server, "server_port": proxy.port}
    if proxy.type in ("http", "https"):
        out = {"type": "http", **base}
        if proxy.username:
            out["username"] = proxy.username
        if proxy.password:
            out["password"] = proxy.password
        if proxy.type == "https":
            out["tls"] = {"enabled": True, "server_name": p.get("sni", proxy.server)}
        return out
    if proxy.type == "socks5":
        out = {"type": "socks", **base, "version": "5"}
        if proxy.username:
            out["username"] = proxy.username
        if proxy.password:
            out["password"] = proxy.password
        return out
    if proxy.type == "ss":
        return {"type": "shadowsocks", **base,
                "method": p.get("cipher", "aes-128-gcm"), "password": proxy.password or ""}
    if proxy.type == "vmess":
        out = {"type": "vmess", **base, "uuid": proxy.uuid or "",
               "security": p.get("scy", p.get("cipher", "auto"))}
        _add_tls_transport(out, proxy,
                           tls_default=p.get("tls", "").strip().lower()
                           in ("tls", "true", "1"))
        return out
    if proxy.type == "vless":
        out = {"type": "vless", **base, "uuid": proxy.uuid or ""}
        if p.get("flow"):
            out["flow"] = p["flow"]
        _add_tls_transport(out, proxy, tls_default=p.get("security") in ("tls", "reality")
                           or p.get("tls", "").strip().lower() in ("tls", "true", "1")
                           or bool(p.get("pbk")))
        if p.get("pbk"):  # a reality public key always means reality TLS
            out["tls"]["reality"] = {"enabled": True, "public_key": p["pbk"],
                                     "short_id": p.get("sid", "")}
        return out
    if proxy.type == "trojan":
        out = {"type": "trojan", **base, "password": proxy.password or ""}
        _add_tls_transport(out, proxy, tls_default=True)
        return out
    if proxy.type == "hysteria2":
        out = {"type": "hysteria2", **base, "password": proxy.password or ""}
        if p.get("obfs"):
            out["obfs"] = {"type": p["obfs"], "password": p.get("obfs-password", "")}
        out["tls"] = {"enabled": True, "server_name": p.get("sni", proxy.server),
                      "insecure": _truthy(p.get("insecure"))
                      or _truthy(p.get("skip-cert-verify"))}
        return out
    raise ProxyPoolError(f"cannot export type {proxy.type!r} to sing-box")


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes")


def _add_tls_transport(out: dict, proxy: Proxy, tls_default: bool) -> None:
    p = proxy.params
    if tls_default:
        out["tls"] = {"enabled": True,
                      "server_name": p.get("sni") or p.get("host") or proxy.server,
                      "insecure": _truthy(p.get("insecure"))
                      or _truthy(p.get("skip-cert-verify"))}
    network = (p.get("net") or p.get("network") or p.get("type") or "").strip().lower()
    if network == "ws":
        transport: dict = {"type": "ws", "path": p.get("path") or p.get("ws-path") or "/"}
        host = p.get("host") or p.get("ws-host")
        if host:
            transport["headers"] = {"Host": host}
        out["transport"] = transport
    elif network == "grpc":
        out["transport"] = {"type": "grpc",
                            "service_name": p.get("serviceName")
                            or p.get("grpc-opts-grpc-service-name") or ""}


def to_singbox_config(proxies: Iterable[Proxy], *, selector_tag: str = "octopus-proxy",
                      urltest: bool = True) -> dict:
    """Full sing-box config fragment: outbounds + selector (+ urltest group).

    The user runs their own sing-box binary with this config; Octopus does
    not ship sing-box (GPL-3.0-or-later, see module docstring).

    Generated tags (the selector, its urltest group and ``direct``) are
    reserved: a proxy named e.g. ``direct`` or ``octopus-proxy`` is renamed
    (``direct-2``...) so the selector default can never silently become a
    bare direct connection, and every outbound tag is unique and non-empty.
    """
    if isinstance(proxies, (str, bytes)) or not isinstance(selector_tag, str) \
            or not selector_tag.strip() or selector_tag.strip() == "direct" \
            or any(ord(c) < 32 or ord(c) == 127 for c in selector_tag):
        raise ProxyPoolError("bad sing-box config arguments")
    selector_tag = selector_tag.strip()
    try:
        proxies = list(proxies)
    except TypeError:
        raise ProxyPoolError("proxies must be iterable") from None
    if not proxies or not all(isinstance(p, Proxy) for p in proxies):
        raise ProxyPoolError("no proxies to export")
    reserved = {selector_tag, f"{selector_tag}-auto", "direct",
                "octopus-proxy", "octopus-proxy-auto"}
    used: set[str] = set(reserved)
    tags: list[str] = []
    outbounds: list[dict] = []
    for proxy in proxies:
        base_tag = proxy.name.strip() or f"{proxy.type}-{proxy.server}-{proxy.port}"
        tag, n = base_tag, 2
        while tag in used:
            tag = f"{base_tag}-{n}"
            n += 1
        used.add(tag)
        tags.append(tag)
        outbounds.append(to_singbox_outbound(proxy, tag=tag))
    group_tags = list(tags)
    if urltest and len(tags) > 1:
        outbounds.append({"type": "urltest", "tag": f"{selector_tag}-auto",
                          "outbounds": tags, "url": "https://www.gstatic.com/generate_204",
                          "interval": "3m"})
        group_tags = [f"{selector_tag}-auto", *tags]
    outbounds.append({"type": "selector", "tag": selector_tag,
                      "outbounds": group_tags, "default": group_tags[0]})
    outbounds.append({"type": "direct", "tag": "direct"})
    return {"outbounds": outbounds,
            "route": {"final": selector_tag, "auto_detect_interface": True}}


# --------------------------------------------------------------------------
# Pool: sticky per-account binding, rotation, failover
# --------------------------------------------------------------------------

def tcp_probe(proxy: Proxy, timeout: float = 5.0) -> bool:
    """Best-effort TCP reachability check (does not speak the proxy protocol)."""
    if not isinstance(proxy, Proxy):
        raise ProxyPoolError("expected a Proxy")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not (0 < timeout < float("inf")):
        raise ProxyPoolError("timeout must be a positive number")
    try:
        with socket.create_connection((proxy.server, proxy.port), timeout=timeout):
            return True
    except OSError:
        return False


class ProxyPool:
    """Thread-safe pool. Each account sticks to one proxy; a new account
    prefers a proxy no other account is bound to (independent egress).
    When every healthy proxy is already bound, acquire() SHARES one (see
    allow_shared=False to refuse sharing instead). Failed proxies cool
    down and are skipped until the cooldown expires.
    """

    def __init__(self, proxies: Iterable[Proxy] = (), *, cooldown: float = 60.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._proxies: list[Proxy] = []
        self._bindings: dict[str, str] = {}  # account -> proxy key
        self._cooldown_until: dict[str, float] = {}
        self._rr = 0
        if isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) \
                or not (0 <= cooldown < float("inf")):
            raise ProxyPoolError("cooldown must be a non-negative number")
        if not callable(clock):
            raise ProxyPoolError("clock must be callable")
        self._cooldown = float(cooldown)
        self._clock = clock
        if proxies is None or isinstance(proxies, (str, bytes)):
            raise ProxyPoolError("proxies must be an iterable of Proxy")
        try:
            proxies = list(proxies)
        except TypeError:
            raise ProxyPoolError("proxies must be an iterable of Proxy") from None
        for proxy in proxies:
            self.add(proxy)

    @classmethod
    def from_subscription(cls, text: str, **kw) -> "ProxyPool":
        return cls(parse_subscription(text), **kw)

    @classmethod
    def from_mappings(cls, items: Iterable[Mapping], **kw) -> "ProxyPool":
        """Build from Clash-style mappings. Non-mapping entries and
        wrong-typed entries are skipped; unflattenable nested fields
        raise ProxyPoolError loudly instead of being silently dropped."""
        if isinstance(items, (str, bytes, Mapping)):
            raise ProxyPoolError("items must be an iterable of mappings")
        try:
            items = list(items)
        except TypeError:
            raise ProxyPoolError("items must be an iterable of mappings") from None
        proxies = [_proxy_from_mapping(m) for m in items]
        return cls([p for p in proxies if p is not None], **kw)

    def __len__(self) -> int:
        with self._lock:
            return len(self._proxies)

    def add(self, proxy: Proxy) -> bool:
        """Add a proxy. Same key (type/server/port/name) REPLACES the old
        entry in place, so credential rotation takes effect immediately
        for already-bound accounts and clears its cooldown. Returns True
        if an existing entry was replaced."""
        if not isinstance(proxy, Proxy):
            raise ProxyPoolError("expected a Proxy")
        with self._lock:
            for i, existing in enumerate(self._proxies):
                if existing.key == proxy.key:
                    self._proxies[i] = proxy
                    self._cooldown_until.pop(proxy.key, None)
                    return True
            self._proxies.append(proxy)
            return False

    def remove(self, name: str) -> bool:
        """Remove ALL proxies with this name (names are not unique) and
        drop bindings to them. Returns True if anything was removed."""
        if not isinstance(name, str):
            raise ProxyPoolError("name must be a string")
        with self._lock:
            before = len(self._proxies)
            gone = {p.key for p in self._proxies if p.name == name}
            self._proxies = [p for p in self._proxies if p.name != name]
            self._bindings = {a: k for a, k in self._bindings.items() if k not in gone}
            for key in gone:
                self._cooldown_until.pop(key, None)
            return len(self._proxies) != before

    def _healthy(self, proxy: Proxy, now: float) -> bool:
        return self._cooldown_until.get(proxy.key, 0.0) <= now

    def _pick_locked(self, now: float, prefer_unbound: bool,
                     allow_shared: bool = True) -> Proxy:
        if not self._proxies:
            raise ProxyPoolError("proxy pool is empty")
        bound = set(self._bindings.values())
        n = len(self._proxies)
        order = [self._proxies[(self._rr + i) % n] for i in range(n)]
        healthy = [p for p in order if self._healthy(p, now)]
        if not healthy:
            raise ProxyPoolError("all proxies are in cooldown")
        chosen = healthy[0]
        if prefer_unbound:
            unbound = [p for p in healthy if p.key not in bound]
            if unbound:
                chosen = unbound[0]
            elif not allow_shared:
                raise ProxyPoolError(
                    "all healthy proxies are bound to other accounts "
                    "(pool exhausted; sharing refused)")
            # else: pool exhausted -> share healthy[0], explicitly.
        self._rr = (self._proxies.index(chosen) + 1) % n
        return chosen

    def rotate(self) -> Proxy:
        """Next healthy proxy, round-robin, skipping cooldown."""
        with self._lock:
            return self._pick_locked(self._clock(), prefer_unbound=False)

    def acquire(self, account_id: str, *, allow_shared: bool = True) -> Proxy:
        """Sticky proxy for an account; rebinds (failover) if it cooled down.

        A new account prefers an unbound proxy. If every healthy proxy is
        already bound, the account SHARES one by default; pass
        allow_shared=False to raise ProxyPoolError instead of sharing.
        """
        if not isinstance(account_id, str) or not account_id.strip():
            raise ProxyPoolError("account_id is required")
        with self._lock:
            now = self._clock()
            key = self._bindings.get(account_id)
            if key:
                for p in self._proxies:
                    if p.key == key and self._healthy(p, now):
                        return p
            chosen = self._pick_locked(now, prefer_unbound=True,
                                       allow_shared=allow_shared)
            self._bindings[account_id] = chosen.key
            return chosen

    def release(self, account_id: str) -> None:
        if not isinstance(account_id, str):
            raise ProxyPoolError("account_id must be a string")
        with self._lock:
            self._bindings.pop(account_id, None)

    def report_failure(self, proxy: Proxy) -> None:
        if not isinstance(proxy, Proxy):
            raise ProxyPoolError("expected a Proxy")
        with self._lock:
            self._cooldown_until[proxy.key] = self._clock() + self._cooldown

    def report_success(self, proxy: Proxy) -> None:
        if not isinstance(proxy, Proxy):
            raise ProxyPoolError("expected a Proxy")
        with self._lock:
            self._cooldown_until.pop(proxy.key, None)

    def health_check(self, proxy: Proxy, probe: Callable[[Proxy], bool] = tcp_probe) -> bool:
        """Probe one proxy. A probe that RAISES counts as a failure: the
        proxy cools down (so bound accounts fail over) and False returns;
        the exception never propagates and never leaves a bad proxy bound.
        Only an exact ``True`` return counts as healthy: truthy non-bool
        returns (``"degraded"``, ``1``) are failures, fail closed."""
        if not isinstance(proxy, Proxy):
            raise ProxyPoolError("expected a Proxy")
        if not callable(probe):
            raise ProxyPoolError("probe must be callable")
        try:
            ok = probe(proxy) is True
        except Exception:
            ok = False
        if ok:
            self.report_success(proxy)
        else:
            self.report_failure(proxy)
        return ok

    def snapshot(self) -> dict:
        """Redacted status for logs/UI: no secrets and no account ids.
        Bindings are aggregated to per-proxy account counts."""
        with self._lock:
            now = self._clock()
            counts: dict[str, int] = {}
            for key in self._bindings.values():
                counts[key] = counts.get(key, 0) + 1
            return {
                "proxies": [{"name": p.name, "type": p.type, "server": p.server,
                             "port": p.port, "healthy": self._healthy(p, now),
                             "bound_accounts": counts.get(p.key, 0)}
                            for p in self._proxies],
                "bindings": [{"proxy": p.name, "account_count": counts[p.key]}
                             for p in self._proxies if counts.get(p.key)],
            }

    def singbox_config(self, account_id: Optional[str] = None, *,
                       bind: bool = True) -> dict:
        """sing-box config for one account's proxy, or the whole pool.

        With account_id and bind=True (default) this ACQUIRES, i.e. it
        binds the account if it was not bound yet (side effect). Pass
        bind=False to preview without binding: an existing healthy
        binding is used, otherwise a healthy proxy is picked unbound.
        """
        if account_id is not None:
            if bind:
                return to_singbox_config([self.acquire(account_id)], urltest=False)
            if not isinstance(account_id, str) or not account_id.strip():
                raise ProxyPoolError("account_id is required")
            with self._lock:
                now = self._clock()
                key = self._bindings.get(account_id)
                bound = next((p for p in self._proxies
                              if p.key == key and self._healthy(p, now)), None)
                chosen = bound or self._pick_locked(now, prefer_unbound=True)
            return to_singbox_config([chosen], urltest=False)
        with self._lock:
            proxies = list(self._proxies)
        return to_singbox_config(proxies)
