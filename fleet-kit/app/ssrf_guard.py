"""P1 #szsi4m: unified outbound SSRF guard.

Single entry point for outbound destinations (webhook / SMTP /
connector / fetch). Design: cloud-slimming conforming v2-v2.5, P1.

Rules pinned here:
- scheme whitelist {https, smtp, smtps}; http only via allowlist.
- ports: https 443, http 80 (allowlist), smtp/smtps {465, 587}.
- userinfo rejected; IDN/punycode + trailing-dot + case normalized
  before any comparison; IP literals normalized including IPv6,
  ULA, IPv4-mapped, and octal/hex/short inet_aton forms (a numeric
  host is parsed as an IP here, never handed to DNS as a name).
- DNS: if ANY resolved address is private / reserved / loopback /
  link-local / metadata / unspecified / CGNAT / multicast /
  documentation / benchmarking, the destination is rejected.
- metadata and link-local are never allowlistable, for any role.
- allowlist entries bind tenant+purpose+scheme+host+port, expire in
  <=90 days, are added only by a system admin (tenant admins cannot
  add private entries; per v2.3 only system admins add at all), and
  every add/modify/refusal is audited via callback.
- redirects are revalidated hop by hop; the validated IP is pinned
  for the connection (SNI/cert hostname kept separately) so a second
  resolution cannot rebind the destination.

Call-site migration of existing webhook/SMTP/connector/fetch paths
onto this guard is the next slice; this module is the guard itself.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit

ALLOWED_SCHEMES = {"https", "smtp", "smtps"}
ALLOWLIST_ONLY_SCHEMES = {"http"}
SCHEME_PORTS = {
    "https": {443},
    "http": {80},
    "smtp": {465, 587},
    "smtps": {465, 587},
}
DEFAULT_PORTS = {"https": 443, "http": 80, "smtp": 587, "smtps": 465}
MAX_ALLOWLIST_TTL = timedelta(days=90)
MAX_REDIRECT_HOPS = 5

_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("fd00:ec2::254"),
    ipaddress.ip_address("100.100.100.200"),
}
_METADATA_HOSTS = {"metadata.google.internal", "metadata.google"}
_LOCAL_HOSTS = {"localhost"}

# Explicit deny networks. ipaddress.is_private alone is not the
# decision: it misses reserved 240/4 in some versions, includes
# documentation ranges, and CGNAT handling differs by version.
_DENY_V4 = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8",          # unspecified / software
    "10.0.0.0/8",         # private
    "100.64.0.0/10",      # CGNAT shared address space
    "127.0.0.0/8",        # loopback
    "169.254.0.0/16",     # link-local (incl. cloud metadata)
    "172.16.0.0/12",      # private
    "192.0.0.0/24",       # IETF special registry
    "192.0.2.0/24",       # TEST-NET-1 documentation
    "192.88.99.0/24",     # 6to4 relay anycast (deprecated)
    "192.168.0.0/16",     # private
    "198.18.0.0/15",      # benchmarking
    "198.51.100.0/24",    # TEST-NET-2 documentation
    "203.0.113.0/24",     # TEST-NET-3 documentation
    "224.0.0.0/4",        # multicast
    "240.0.0.0/4",        # reserved (incl. 255.255.255.255)
)]
_DENY_V6 = [ipaddress.ip_network(n) for n in (
    "::/128",             # unspecified
    "::1/128",            # loopback
    "64:ff9b::/96",       # NAT64 (embedded v4 checked separately too)
    "64:ff9b:1::/48",     # local-use NAT64
    "100::/64",           # discard-only
    "2001::/32",          # Teredo (embedded v4 checked separately)
    "2001:db8::/32",      # documentation
    "2002::/16",          # 6to4 (embedded v4 checked separately)
    "fc00::/7",           # unique local
    "fe80::/10",          # link-local
    "ff00::/8",           # multicast
)]


class SSRFRejected(ValueError):
    """Destination refused by the outbound guard. `reason` is a
    stable machine-readable code; `category` names the address
    class when the refusal is address-based."""

    def __init__(self, reason: str, category: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.category = category


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def unwrap_ip(ip):
    """Collapse IPv4-mapped / 6to4 / Teredo embeddings to the IPv4
    they would actually reach, so classification sees the target."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip.sixtofour is not None:
            return ip.sixtofour
        if ip.teredo is not None:
            return ip.teredo[1]
    return ip


def classify_ip(ip) -> str | None:
    """None if public, else the deny category."""
    raw = ip
    ip = unwrap_ip(ip)
    if raw in _METADATA_IPS or ip in _METADATA_IPS:
        return "metadata"
    if ip.is_unspecified:
        return "unspecified"
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link_local"
    if ip.is_multicast:
        return "multicast"
    nets = _DENY_V4 if ip.version == 4 else _DENY_V6
    for net in nets:
        if ip in net:
            if net == ipaddress.ip_network("100.64.0.0/10"):
                return "cgnat"
            if net in (ipaddress.ip_network("169.254.0.0/16"),
                       ipaddress.ip_network("fe80::/10")):
                return "link_local"
            if ip.is_reserved:
                return "reserved"
            return "private"
    if ip.is_reserved or ip.is_private or not ip.is_global:
        return "reserved"
    return None


_NUMERIC_PART = re.compile(r"^(0[xX][0-9a-fA-F]+|0[0-7]*|[0-9]+)$")


def _parse_numeric_part(part: str) -> int:
    if part.lower().startswith("0x"):
        return int(part, 16)
    if len(part) > 1 and part.startswith("0"):
        return int(part, 8)
    return int(part, 10)


def parse_ip_literal(host: str):
    """Return an ip_address if `host` is an IP literal in any form
    a downstream resolver might accept (dotted decimal, octal, hex,
    short inet_aton forms, IPv6), else None for a DNS name.
    A numeric-looking host that does not parse raises SSRFRejected
    instead of falling through to DNS."""
    if "%" in host:  # zone ids never leave this guard
        raise SSRFRejected("zone_id_not_allowed")
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    parts = host.split(".")
    if 1 <= len(parts) <= 4 and all(_NUMERIC_PART.match(p) for p in parts):
        values = [_parse_numeric_part(p) for p in parts]
        # inet_aton semantics: all but the last part are single
        # bytes; the last part fills the remaining bytes.
        for v in values[:-1]:
            if v > 255:
                raise SSRFRejected("bad_ip_literal")
        last_max = (1 << (8 * (5 - len(values)))) - 1
        if values[-1] > last_max:
            raise SSRFRejected("bad_ip_literal")
        addr = values[-1]
        for i, v in enumerate(values[:-1]):
            addr |= v << (8 * (3 - i))
        return ipaddress.IPv4Address(addr)
    return None


_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_host(host: str) -> str:
    """Lowercase, strip one trailing dot, IDNA-encode. The result
    is the only form ever compared against allowlist entries."""
    if not host or len(host) > 253:
        raise SSRFRejected("bad_host")
    host = host.strip().lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or ".." in host or "_" in host or " " in host:
        raise SSRFRejected("bad_host")
    # IP literals (incl. obfuscated) normalize to canonical text.
    ip = parse_ip_literal(host)
    if ip is not None:
        return str(unwrap_ip(ip))
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        raise SSRFRejected("bad_host")
    if any(not _LABEL.match(label) for label in ascii_host.split(".")):
        raise SSRFRejected("bad_host")
    return ascii_host


@dataclass(frozen=True)
class AllowlistEntry:
    tenant_id: str
    purpose: str
    scheme: str
    host: str          # normalized
    port: int
    expires_at: datetime
    created_by: str = ""

    def matches(self, tenant_id, purpose, scheme, host, port, now) -> bool:
        return (
            self.tenant_id == tenant_id
            and self.purpose == purpose
            and self.scheme == scheme
            and self.host == host
            and self.port == port
            and _now(now) < self.expires_at
        )


def _audit(audit_cb, event: dict) -> None:
    if audit_cb is not None:
        audit_cb(event)


def add_allowlist_entry(entries: list, *, tenant_id, purpose, scheme,
                        host, port, expires_at, actor_role, actor="",
                        audit_cb=None, now=None) -> AllowlistEntry:
    """Create (or replace the same binding) an allowlist entry.
    Only a system admin may add; tenant admins are refused (and the
    refusal is audited). Metadata/link-local hosts are refused for
    every role. Private hosts are system-admin-only by construction."""
    now = _now(now)
    scheme = (scheme or "").lower()

    def refuse(reason, category=None):
        # Refusal audit is best-effort: an ordinary audit failure must
        # never mask the refusal itself (B-AUDIT-FAILOPEN shape 3).
        # BaseException (KeyboardInterrupt/SystemExit) still propagates.
        try:
            _audit(audit_cb, {
                "action": "ssrf.allowlist.refused", "tenant_id": tenant_id,
                "purpose": purpose, "scheme": scheme, "host": host,
                "port": port, "actor": actor, "actor_role": actor_role,
                "reason": reason,
            })
        except Exception:
            pass
        raise SSRFRejected(reason, category)

    if scheme not in ALLOWED_SCHEMES | ALLOWLIST_ONLY_SCHEMES:
        refuse("scheme_not_allowed")
    if port not in SCHEME_PORTS[scheme]:
        refuse("port_not_allowed")
    try:
        norm_host = normalize_host(host)
    except SSRFRejected as exc:
        refuse(exc.reason)
    if norm_host in _METADATA_HOSTS:
        refuse("metadata_never_allowlistable", "metadata")
    ip = parse_ip_literal(norm_host)
    category = classify_ip(ip) if ip is not None else None
    if category in ("metadata", "link_local"):
        refuse("metadata_never_allowlistable", category)
    if actor_role != "system_admin":
        refuse("allowlist_requires_system_admin", category)
    if expires_at is None or expires_at <= now:
        refuse("allowlist_expiry_required")
    if expires_at - now > MAX_ALLOWLIST_TTL:
        refuse("allowlist_expiry_too_long")
    entry = AllowlistEntry(tenant_id, purpose, scheme, norm_host, port,
                           expires_at, actor)
    # Audit BEFORE the state change takes effect (B-AUDIT-FAILOPEN):
    # if the audit write raises, entries stay exactly as they were
    # (snapshot restore also undoes a reentrant callback mutation),
    # for both add and same-binding modify.
    snapshot = list(entries)
    try:
        _audit(audit_cb, {
            "action": "ssrf.allowlist.added", "tenant_id": tenant_id,
            "purpose": purpose, "scheme": scheme, "host": norm_host,
            "port": port, "actor": actor, "actor_role": actor_role,
            "expires_at": expires_at.isoformat(),
        })
    except Exception:
        entries[:] = snapshot
        raise
    # Modify = replace same binding; audited like an add.
    entries[:] = [e for e in entries if not (
        e.tenant_id == tenant_id and e.purpose == purpose
        and e.scheme == scheme and e.host == norm_host and e.port == port)]
    entries.append(entry)
    return entry


@dataclass(frozen=True)
class OutboundTarget:
    url: str
    scheme: str
    host: str            # normalized; SNI / cert hostname
    port: int
    allowlisted: bool = False
    pinned_ip: str | None = None
    resolved_ips: tuple = field(default_factory=tuple)

    @property
    def sni_host(self) -> str | None:
        return None if parse_ip_literal(self.host) is not None else self.host


def _allowlist_match(entries, tenant_id, purpose, scheme, host, port, now):
    return any(e.matches(tenant_id, purpose, scheme, host, port, now)
               for e in (entries or ()))


def validate_outbound_url(url: str, *, tenant_id: str, purpose: str,
                          allowlist=(), now=None) -> OutboundTarget:
    """Scheme/port/userinfo/host-shape validation plus IP-literal
    classification. Hostnames still need resolve_and_validate()
    before connecting; IP literals are fully decided here."""
    now = _now(now)
    if not url or any(c in url for c in " \t\r\n\\"):
        raise SSRFRejected("bad_url")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES | ALLOWLIST_ONLY_SCHEMES:
        raise SSRFRejected("scheme_not_allowed")
    if parts.username is not None or parts.password is not None \
            or "@" in parts.netloc:
        raise SSRFRejected("userinfo_not_allowed")
    if not parts.hostname:
        raise SSRFRejected("bad_host")
    try:
        explicit_port = parts.port
    except ValueError:
        raise SSRFRejected("bad_port")
    port = explicit_port if explicit_port is not None \
        else DEFAULT_PORTS[scheme]
    if port not in SCHEME_PORTS[scheme]:
        raise SSRFRejected("port_not_allowed")
    host = normalize_host(parts.hostname)
    if host in _METADATA_HOSTS:
        raise SSRFRejected("metadata_never_allowlistable", "metadata")
    if host in _LOCAL_HOSTS or host.endswith(".localhost"):
        raise SSRFRejected("non_public_address", "loopback")
    allowlisted = _allowlist_match(
        allowlist, tenant_id, purpose, scheme, host, port, now)
    if scheme in ALLOWLIST_ONLY_SCHEMES and not allowlisted:
        raise SSRFRejected("http_requires_allowlist")
    ip = parse_ip_literal(host)
    if ip is not None:
        category = classify_ip(ip)
        if category in ("metadata", "link_local"):
            raise SSRFRejected("metadata_never_allowlistable", category)
        if category is not None and not allowlisted:
            raise SSRFRejected("non_public_address", category)
    return OutboundTarget(url=url, scheme=scheme, host=host, port=port,
                          allowlisted=allowlisted,
                          pinned_ip=str(unwrap_ip(ip)) if ip else None,
                          resolved_ips=(str(unwrap_ip(ip)),) if ip else ())


def _default_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({info[4][0] for info in infos})


def resolve_and_validate(url: str, *, tenant_id: str, purpose: str,
                         allowlist=(), resolver=None, now=None
                         ) -> OutboundTarget:
    """Full pipeline: URL validation + DNS any-result check. The
    returned target pins one validated IP; connect to that IP (with
    sni_host for TLS), never re-resolve the hostname."""
    target = validate_outbound_url(
        url, tenant_id=tenant_id, purpose=purpose,
        allowlist=allowlist, now=now)
    if target.pinned_ip is not None:
        return target
    resolve = resolver or _default_resolver
    try:
        answers = resolve(target.host)
    except SSRFRejected:
        raise
    except Exception:
        raise SSRFRejected("dns_resolution_failed")
    if not answers:
        raise SSRFRejected("dns_resolution_failed")
    parsed = []
    for answer in answers:
        ip = parse_ip_literal(str(answer).strip())
        if ip is None:
            raise SSRFRejected("dns_bad_answer")
        category = classify_ip(ip)
        if category in ("metadata", "link_local"):
            raise SSRFRejected("metadata_never_allowlistable", category)
        if category is not None and not target.allowlisted:
            raise SSRFRejected("non_public_address", category)
        parsed.append(str(unwrap_ip(ip)))
    return OutboundTarget(
        url=target.url, scheme=target.scheme, host=target.host,
        port=target.port, allowlisted=target.allowlisted,
        pinned_ip=parsed[0], resolved_ips=tuple(parsed))


def validate_redirect_chain(start_url: str, locations, *,
                            tenant_id: str, purpose: str,
                            allowlist=(), resolver=None, now=None
                            ) -> OutboundTarget:
    """Revalidate every redirect hop through the full pipeline.
    Relative and protocol-relative Locations are resolved against
    the current URL first, so they cannot smuggle a new host."""
    if len(locations) > MAX_REDIRECT_HOPS:
        raise SSRFRejected("too_many_redirects")
    current = start_url
    target = resolve_and_validate(
        current, tenant_id=tenant_id, purpose=purpose,
        allowlist=allowlist, resolver=resolver, now=now)
    for location in locations:
        current = urljoin(current, location)
        target = resolve_and_validate(
            current, tenant_id=tenant_id, purpose=purpose,
            allowlist=allowlist, resolver=resolver, now=now)
    return target


def connect_validated(target: OutboundTarget, *, timeout=10.0,
                      ssl_context: ssl.SSLContext | None = None,
                      socket_factory=None):
    """Open a TCP connection to the pinned IP. For TLS schemes the
    certificate is verified against the original hostname (SNI),
    not the IP. socket_factory is injectable for tests."""
    if target.pinned_ip is None:
        raise SSRFRejected("target_not_resolved")
    factory = socket_factory or (
        lambda addr, timeout: socket.create_connection(addr, timeout=timeout))
    sock = factory((target.pinned_ip, target.port), timeout)
    if target.scheme in ("https", "smtps"):
        ctx = ssl_context or ssl.create_default_context()
        sock = ctx.wrap_socket(sock, server_hostname=target.sni_host
                               or target.host)
    return sock
