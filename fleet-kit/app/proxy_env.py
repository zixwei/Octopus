"""Sanitize NO_PROXY/no_proxy before httpx reads the proxy environment.

httpx (trust_env=True) parses every NO_PROXY entry as a URL-ish host.
The bracketed IPv6 form that Windows and many proxy tools write,
``[::1]``, makes it raise ``InvalidURL: Invalid port: ':1]'`` while
constructing the client, so every remote call fails before it starts
(found in MCP real-account evidence, 2026-12-23). The bare form
``::1`` parses fine.

Cleaning rules, per comma-separated entry:
- ``*`` (bypass-all) -> kept as-is; dropping it would silently send
  traffic through the system proxy, inverting the user's intent.
- ``[addr]`` / ``[addr]:port`` with an IPv4 or IPv6 addr -> bare
  ``addr`` (httpx matches no_proxy by host; the port is dropped).
- IPv4 CIDR (``10.0.0.0/8``) validated with ``ipaddress.ip_network``
  -> kept as-is. IPv6 CIDR crashes httpx raw, so it is dropped.
- Bare IPv6, hostname (single trailing dot allowed, e.g.
  ``example.com.``), ``*.domain``, IPv4, optional ``:digits`` port
  -> kept as-is.
- Anything else (bad port, scheme, spaces inside, junk) -> dropped,
  so one malformed entry cannot take down the whole client.
"""
from __future__ import annotations

import ipaddress
import os
import re
from contextlib import contextmanager

_HOST_RE = re.compile(r"^\*?\.?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.?$")
_CIDR4_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+/\d+$")


def _clean_entry(entry: str) -> str | None:
    entry = entry.strip()
    if not entry:
        return None
    if entry == "*":  # bypass-all; must survive cleaning
        return entry
    if entry.startswith("["):
        end = entry.find("]")
        if end < 0:
            return None
        addr, rest = entry[1:end], entry[end + 1:]
        if rest and not re.fullmatch(r":\d+", rest):
            return None
        try:
            ipaddress.ip_address(addr)  # IPv4 and IPv6 alike
        except ValueError:
            return None
        return addr
    if "/" in entry:  # CIDR; only IPv4 parses in httpx
        if not _CIDR4_RE.match(entry):
            return None
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError:
            return None
        return entry
    if entry.count(":") >= 2:  # bare IPv6
        try:
            ipaddress.ip_address(entry)
        except ValueError:
            return None
        return entry
    host, sep, port = entry.partition(":")
    if sep and not port.isdigit():
        return None
    if not _HOST_RE.match(host):
        return None
    return entry


def clean_no_proxy(value: str | None) -> str:
    if not value:
        return ""
    kept = [c for c in (_clean_entry(e) for e in value.split(",")) if c]
    return ",".join(kept)


@contextmanager
def sanitized_no_proxy_env():
    """Temporarily rewrite NO_PROXY/no_proxy to their cleaned form.

    httpx reads the environment while constructing a client, so wrap
    the construction (or a module-level httpx.post) in this context.
    The original values are restored afterwards; a concurrent client
    construction inside the window only ever sees the cleaned, valid
    form.
    """
    saved = {}
    for name in ("NO_PROXY", "no_proxy"):
        if name in os.environ:
            saved[name] = os.environ[name]
            os.environ[name] = clean_no_proxy(os.environ[name])
    try:
        yield
    finally:
        os.environ.update(saved)
