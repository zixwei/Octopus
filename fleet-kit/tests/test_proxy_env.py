"""NO_PROXY cleaning: bracketed [::1] must not kill httpx clients.

Regression for the 2026-12-23 MCP real-account evidence: NO_PROXY
containing "[::1]" made httpx (trust_env=True) raise
InvalidURL: Invalid port: ':1]' while constructing the client, so
every remote Hub call failed. Variants: [::1] / ::1 / normal / empty,
plus the sibling shapes that break the same parser.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx
import pytest

from app.proxy_env import clean_no_proxy, sanitized_no_proxy_env
import mcp_server


@pytest.mark.parametrize("raw,expected", [
    ("[::1]", "::1"),
    ("::1", "::1"),
    ("localhost,127.0.0.1", "localhost,127.0.0.1"),
    ("", ""),
    (None, ""),
    ("localhost, 127.0.0.1 , [::1]", "localhost,127.0.0.1,::1"),
    ("[::1]:8000", "::1"),
    ("[2001:db8::1]", "2001:db8::1"),
    ("*.example.com", "*.example.com"),
    (".example.com", ".example.com"),
    ("example.com:8080", "example.com:8080"),
    ("example.com:abc", ""),
    ("http://example.com", ""),
    ("[not-an-ip]", ""),
    ("[::1", ""),
    ("exa mple.com", ""),
    (",,", ""),
    ("  ", ""),
    # B1 (wuse PR #410): legal httpx forms must keep bypass semantics.
    ("*", "*"),
    ("10.0.0.0/8", "10.0.0.0/8"),
    ("2001:db8::/32", ""),  # IPv6 CIDR crashes httpx raw; drop
    ("*,localhost", "*,localhost"),
    ("0.0.0.0/0", "0.0.0.0/0"),
    ("192.168.0.0/16", "192.168.0.0/16"),
    ("10.0.0.1/8", "10.0.0.1/8"),
    ("999.0.0.0/8", ""),
    ("example.com.:8080", "example.com.:8080"),
    (".example.com.", ".example.com."),
    ("localhost.", "localhost."),
    ("example.com..", ""),
    ("[10.0.0.5]", "10.0.0.5"),
    ("example.com.", "example.com."),
    ("*.example.com.", "*.example.com."),
    ("[127.0.0.1]", "127.0.0.1"),
    ("[127.0.0.1]:8000", "127.0.0.1"),
    ("10.0.0.0/33", ""),
    ("10.0.0.0/abc", ""),
])
def test_clean_no_proxy_variants(raw, expected):
    assert clean_no_proxy(raw) == expected


@pytest.mark.parametrize("raw", [
    "[::1]", "::1", "localhost,127.0.0.1,[::1]", "", "example.com:abc",
    "*", "10.0.0.0/8", "2001:db8::/32", "example.com.",
    "[127.0.0.1]", "[127.0.0.1]:8000",
])
def test_httpx_client_constructs_after_cleaning(raw, monkeypatch):
    monkeypatch.setenv("NO_PROXY", raw)
    monkeypatch.setenv("no_proxy", raw)
    with sanitized_no_proxy_env():
        client = httpx.Client(base_url="https://example.com", trust_env=True)
    client.close()
    # Original env restored untouched.
    assert os.environ["NO_PROXY"] == raw
    assert os.environ["no_proxy"] == raw


def test_mcp_remote_client_survives_bracketed_ipv6(monkeypatch):
    monkeypatch.setattr(mcp_server, "HUB_URL", "https://hub.example.com")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,[::1]")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,[::1]")
    client = mcp_server._client()
    client.close()


def test_mcp_local_client_stays_direct(monkeypatch):
    monkeypatch.setattr(mcp_server, "HUB_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("NO_PROXY", "[::1]")
    monkeypatch.setenv("no_proxy", "[::1]")
    client = mcp_server._client()
    client.close()


def test_star_keeps_bypass_all_mounts_empty(monkeypatch):
    # NO_PROXY=* means bypass every proxy; cleaning must not flip
    # remote requests back onto the system proxy (B1).
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    with sanitized_no_proxy_env():
        client = httpx.Client(base_url="https://example.com", trust_env=True)
    try:
        assert client._mounts == {}
    finally:
        client.close()
