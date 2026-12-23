"""Sanitize NO_PROXY/no_proxy before httpx reads the proxy environment.

httpx (trust_env=True) parses every NO_PROXY entry as a URL-ish host.
The bracketed IPv6 form that Windows and many proxy tools write,
``[::1]``, makes it raise ``InvalidURL: Invalid port: ':1]'`` while
constructing the client, so every remote call fails before it starts
(found in MCP real-account evidence, 2026-12-23). The bare form
``::1`` parses fine.

Cleaning rules, per comma-separated entry:
- ``[addr]`` / ``[addr]:port`` with an IPv4/IPv6 addr -> bare ``addr``
  (httpx matches no_proxy by host; the port is dropped).
- ``*`` (bypass-all), CIDR ranges, bare IPv6, hostname (trailing dot
  included), ``*.domain``, IPv4, optional ``:digits`` port -> kept
  as-is: these are legal forms httpx parses, and dropping them would
  silently flip bypass semantics (wuse review B1, PR #410).
- Anything else (bad port, scheme, spaces inside, junk) -> dropped,
  so one malformed entry cannot take down the whole client.
"""
from __future__ import annotations

import ipaddress
import os
import re
from contextlib import contextmanager

_HOST_RE = re.compile(r"^\*?\.?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.?$")


def _clean_entry(entry: str) -> str | None:
    entry = entry.strip()
    if not entry:
        return None
    if entry == "*":
        return entry
    if "/" in entry:  # CIDR range, IPv4 or IPv6
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError:
            return None
        return entry
    if entry.startswith("["):
        end = entry.find("]")
        if end < 0:
            return None
        addr, rest = entry[1:end], entry[end + 1:]
        if rest and not re.fullmatch(r":\d+", rest):
            return None
        try:
            ipaddress.ip_address(addr)
        except ValueError:
            return None
        return addr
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
