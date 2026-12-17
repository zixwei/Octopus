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
        t = self.type.lower()
        t = {"socks": "socks5", "hy2": "hysteria2", "shadowsocks": "ss"}.get(t, t)
        if t not in SUPPORTED_TYPES:
            raise ProxyPoolError(f"unsupported proxy type: {self.type!r}")
        if not self.server or not (1 <= int(self.port) <= 65535):
            raise ProxyPoolError(f"bad proxy endpoint: {self.server!r}:{self.port!r}")
        object.__setattr__(self, "type", t)
        object.__setattr__(self, "port", int(self.port))
        object.__setattr__(self, "params", dict(self.params))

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
        return f"{scheme}://{auth}{self.server}:{self.port}"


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
    if not text or not text.strip():
        raise ProxyPoolError("empty subscription")
    body = text.strip()
    if body.startswith("{") or body.startswith("["):
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = None
        if data is not None:
            items = data.get("proxies", []) if isinstance(data, dict) else data
            proxies = [_proxy_from_mapping(m) for m in items if isinstance(m, dict)]
            proxies = [p for p in proxies if p is not None]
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
    seen: dict[str, Proxy] = {}
    for p in proxies:
        seen.setdefault(p.key, p)
    return list(seen.values())


def _try_base64(body: str) -> Optional[str]:
    compact = re.sub(r"\s+", "", body)
    if "://" in compact or len(compact) < 16:
        return None
    padded = compact + "=" * (-len(compact) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return decoder(padded).decode("utf-8", "strict")
        except (binascii.Error, UnicodeDecodeError, ValueError, TypeError):
            continue
    return None


def parse_proxy_uri(uri: str) -> Proxy:
    scheme, _, rest = uri.partition("://")
    scheme = scheme.lower()
    if scheme == "vmess":
        return _parse_vmess(rest)
    if scheme == "ss":
        return _parse_ss(uri)
    if scheme in ("trojan", "vless", "hysteria2", "hy2", "http", "https", "socks5", "socks"):
        parts = urlsplit(uri)
        if not parts.hostname or not parts.port:
            raise ProxyPoolError(f"missing host/port in {scheme} URI")
        name = unquote(parts.fragment) or f"{scheme}-{parts.hostname}-{parts.port}"
        query = dict(parse_qsl(parts.query))
        user = unquote(parts.username) if parts.username else None
        password = unquote(parts.password) if parts.password else None
        uuid = None
        if scheme in ("vless", "vmess"):
            uuid, user = user, None
        elif scheme in ("trojan", "hysteria2", "hy2") and user and not password:
            password, user = user, None
        return Proxy(name=name, type=scheme, server=parts.hostname, port=parts.port,
                     username=user, password=password, uuid=uuid, params=query)
    raise ProxyPoolError(f"unsupported proxy URI scheme: {scheme!r}")


def _parse_ss(uri: str) -> Proxy:
    parts = urlsplit(uri)
    name = unquote(parts.fragment) or "ss"
    query = dict(parse_qsl(parts.query))
    if parts.hostname and parts.port:  # SIP002: ss://base64(method:password)@host:port
        userinfo = parts.username or ""
        decoded = _try_base64(unquote(userinfo)) or unquote(userinfo)
        method, _, password = decoded.partition(":")
        return Proxy(name=name, type="ss", server=parts.hostname, port=parts.port,
                     password=password or None, params={**query, "cipher": method})
    # Legacy: ss://base64(method:password@host:port)
    decoded = _try_base64(uri[5:].split("#")[0])
    if not decoded or "@" not in decoded:
        raise ProxyPoolError("malformed ss URI")
    creds, _, hostport = decoded.rpartition("@")
    method, _, password = creds.partition(":")
    host, _, port = hostport.rpartition(":")
    return Proxy(name=name, type="ss", server=host, port=int(port),
                 password=password or None, params={**query, "cipher": method})


def _parse_vmess(rest: str) -> Proxy:
    decoded = _try_base64(rest.strip())
    if not decoded:
        raise ProxyPoolError("malformed vmess URI")
    try:
        cfg = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ProxyPoolError("malformed vmess payload") from exc
    params = {k: str(cfg[k]) for k in ("net", "tls", "sni", "host", "path", "scy", "type")
              if cfg.get(k)}
    return Proxy(name=str(cfg.get("ps") or "vmess"), type="vmess",
                 server=str(cfg.get("add", "")), port=int(cfg.get("port", 0)),
                 uuid=str(cfg.get("id") or "") or None, params=params)


# --- Minimal Clash YAML subset parser (no PyYAML dependency) ---------------

def parse_clash_yaml(text: str) -> list[Proxy]:
    """Parse the ``proxies:`` list of a Clash YAML config (subset).

    Handles block items (``- name: x`` + indented keys), flow items
    (``- {name: x, type: ss, ...}``), quoted strings, ints and bools.
    Nested maps (ws-opts etc.) are flattened best-effort: only scalar
    ``path``/``Host`` leaves are kept, under ``ws-path``/``ws-host``.
    For full YAML fidelity, pre-parse with PyYAML and feed dicts to
    ProxyPool.from_mappings().
    """
    lines = text.splitlines()
    items: list[dict[str, str]] = []
    in_proxies = False
    proxies_indent = 0
    current: Optional[dict[str, str]] = None
    current_indent = 0
    nested_key: Optional[str] = None
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if not in_proxies:
            if stripped == "proxies:" or stripped.startswith("proxies:"):
                in_proxies, proxies_indent = True, indent
            continue
        if indent <= proxies_indent and not stripped.startswith("- "):
            break  # next top-level section
        if stripped.startswith("- ") or stripped == "-":
            payload = stripped[1:].strip()
            current, current_indent, nested_key = {}, indent, None
            items.append(current)
            if payload.startswith("{"):
                current.update(_parse_flow_map(payload))
            elif payload:
                _yaml_kv(current, payload)
            continue
        if current is None:
            continue
        if indent <= current_indent:
            continue
        if stripped.endswith(":") and ":" not in stripped[:-1]:
            nested_key = stripped[:-1].strip()
            continue
        if nested_key and indent > current_indent + 2:
            leaf = _yaml_kv({}, stripped)
            for k, v in leaf.items():
                if nested_key == "ws-opts" and k == "path":
                    current["ws-path"] = v
                elif k.lower() == "host":
                    current["ws-host"] = v
            continue
        nested_key = None
        _yaml_kv(current, stripped)
    proxies = [_proxy_from_mapping(m) for m in items]
    return _dedupe([p for p in proxies if p is not None])


def _yaml_scalar(value: str) -> str:
    value = value.strip().rstrip(",")
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _yaml_kv(target: dict[str, str], text: str) -> dict[str, str]:
    key, sep, value = text.partition(":")
    if sep:
        target[key.strip().strip("\"'")] = _yaml_scalar(value)
    return target


def _parse_flow_map(payload: str) -> dict[str, str]:
    inner = payload.strip().strip("{}")
    out: dict[str, str] = {}
    for part in re.split(r",(?![^\"']*[\"'][^\"']*$)", inner):
        if ":" in part:
            _yaml_kv(out, part.strip())
    return out


def _proxy_from_mapping(m: Mapping) -> Optional[Proxy]:
    try:
        params = {}
        for k, v in m.items():
            if k in ("name", "type", "server", "port", "username", "password", "uuid"):
                continue
            if isinstance(v, (str, int, float, bool)):
                params[str(k)] = str(v).lower() if isinstance(v, bool) else str(v)
        return Proxy(
            name=str(m.get("name") or f"{m.get('type')}-{m.get('server')}-{m.get('port')}"),
            type=str(m.get("type", "")),
            server=str(m.get("server", "")),
            port=int(m.get("port", 0)),
            username=str(m["username"]) if m.get("username") else None,
            password=str(m["password"]) if m.get("password") else None,
            uuid=str(m["uuid"]) if m.get("uuid") else None,
            params=params,
        )
    except (ProxyPoolError, ValueError, TypeError):
        return None


# --------------------------------------------------------------------------
# sing-box config generation (interface only, no bundled binary)
# --------------------------------------------------------------------------

def to_singbox_outbound(proxy: Proxy, tag: Optional[str] = None) -> dict:
    """Map one proxy to a sing-box outbound dict. Contains secrets."""
    p = proxy.params
    base: dict = {"tag": tag or proxy.name, "server": proxy.server, "server_port": proxy.port}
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
        _add_tls_transport(out, proxy, tls_default=p.get("tls") in ("tls", "true", "1"))
        return out
    if proxy.type == "vless":
        out = {"type": "vless", **base, "uuid": proxy.uuid or ""}
        if p.get("flow"):
            out["flow"] = p["flow"]
        _add_tls_transport(out, proxy, tls_default=p.get("security") in ("tls", "reality"))
        if p.get("security") == "reality" and p.get("pbk"):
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
                      "insecure": p.get("insecure") in ("1", "true")}
        return out
    raise ProxyPoolError(f"cannot export type {proxy.type!r} to sing-box")


def _add_tls_transport(out: dict, proxy: Proxy, tls_default: bool) -> None:
    p = proxy.params
    if tls_default:
        out["tls"] = {"enabled": True,
                      "server_name": p.get("sni") or p.get("host") or proxy.server,
                      "insecure": p.get("insecure") in ("1", "true") or p.get("skip-cert-verify") == "true"}
    network = p.get("net") or p.get("network") or p.get("type")
    if network == "ws":
        transport: dict = {"type": "ws", "path": p.get("path") or p.get("ws-path") or "/"}
        host = p.get("host") or p.get("ws-host")
        if host:
            transport["headers"] = {"Host": host}
        out["transport"] = transport
    elif network == "grpc":
        out["transport"] = {"type": "grpc", "service_name": p.get("serviceName", "")}


def to_singbox_config(proxies: Iterable[Proxy], *, selector_tag: str = "octopus-proxy",
                      urltest: bool = True) -> dict:
    """Full sing-box config fragment: outbounds + selector (+ urltest group).

    The user runs their own sing-box binary with this config; Octopus does
    not ship sing-box (GPL-3.0-or-later, see module docstring).
    """
    proxies = list(proxies)
    if not proxies:
        raise ProxyPoolError("no proxies to export")
    tags: list[str] = []
    outbounds: list[dict] = []
    for i, proxy in enumerate(proxies):
        tag = proxy.name if proxy.name not in tags else f"{proxy.name}-{i}"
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
    try:
        with socket.create_connection((proxy.server, proxy.port), timeout=timeout):
            return True
    except OSError:
        return False


class ProxyPool:
    """Thread-safe pool. Each account sticks to one proxy; a new account
    prefers a proxy no other account is bound to (independent egress).
    Failed proxies cool down and are skipped until the cooldown expires.
    """

    def __init__(self, proxies: Iterable[Proxy] = (), *, cooldown: float = 60.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._proxies: list[Proxy] = []
        self._bindings: dict[str, str] = {}  # account -> proxy key
        self._cooldown_until: dict[str, float] = {}
        self._rr = 0
        self._cooldown = float(cooldown)
        self._clock = clock
        for proxy in proxies:
            self.add(proxy)

    @classmethod
    def from_subscription(cls, text: str, **kw) -> "ProxyPool":
        return cls(parse_subscription(text), **kw)

    @classmethod
    def from_mappings(cls, items: Iterable[Mapping], **kw) -> "ProxyPool":
        proxies = [_proxy_from_mapping(m) for m in items]
        return cls([p for p in proxies if p is not None], **kw)

    def __len__(self) -> int:
        with self._lock:
            return len(self._proxies)

    def add(self, proxy: Proxy) -> None:
        with self._lock:
            if any(p.key == proxy.key for p in self._proxies):
                return
            self._proxies.append(proxy)

    def remove(self, name: str) -> bool:
        with self._lock:
            before = len(self._proxies)
            gone = {p.key for p in self._proxies if p.name == name}
            self._proxies = [p for p in self._proxies if p.name != name]
            self._bindings = {a: k for a, k in self._bindings.items() if k not in gone}
            return len(self._proxies) != before

    def _healthy(self, proxy: Proxy, now: float) -> bool:
        return self._cooldown_until.get(proxy.key, 0.0) <= now

    def _pick_locked(self, now: float, prefer_unbound: bool) -> Proxy:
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
            for p in healthy:
                if p.key not in bound:
                    chosen = p
                    break
        self._rr = (self._proxies.index(chosen) + 1) % n
        return chosen

    def rotate(self) -> Proxy:
        """Next healthy proxy, round-robin, skipping cooldown."""
        with self._lock:
            return self._pick_locked(self._clock(), prefer_unbound=False)

    def acquire(self, account_id: str) -> Proxy:
        """Sticky proxy for an account; rebinds (failover) if it cooled down."""
        if not account_id:
            raise ProxyPoolError("account_id is required")
        with self._lock:
            now = self._clock()
            key = self._bindings.get(account_id)
            if key:
                for p in self._proxies:
                    if p.key == key and self._healthy(p, now):
                        return p
            chosen = self._pick_locked(now, prefer_unbound=True)
            self._bindings[account_id] = chosen.key
            return chosen

    def release(self, account_id: str) -> None:
        with self._lock:
            self._bindings.pop(account_id, None)

    def report_failure(self, proxy: Proxy) -> None:
        with self._lock:
            self._cooldown_until[proxy.key] = self._clock() + self._cooldown

    def report_success(self, proxy: Proxy) -> None:
        with self._lock:
            self._cooldown_until.pop(proxy.key, None)

    def health_check(self, proxy: Proxy, probe: Callable[[Proxy], bool] = tcp_probe) -> bool:
        ok = bool(probe(proxy))
        if ok:
            self.report_success(proxy)
        else:
            self.report_failure(proxy)
        return ok

    def snapshot(self) -> dict:
        """Redacted status for logs/UI: no secrets."""
        with self._lock:
            now = self._clock()
            return {
                "proxies": [{"name": p.name, "type": p.type, "server": p.server,
                             "port": p.port, "healthy": self._healthy(p, now)}
                            for p in self._proxies],
                "bindings": {a: next((p.name for p in self._proxies if p.key == k), k)
                             for a, k in self._bindings.items()},
            }

    def singbox_config(self, account_id: Optional[str] = None) -> dict:
        """sing-box config for one account's bound proxy, or the whole pool."""
        if account_id is not None:
            return to_singbox_config([self.acquire(account_id)], urltest=False)
        with self._lock:
            proxies = list(self._proxies)
        return to_singbox_config(proxies)
