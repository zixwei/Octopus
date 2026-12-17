# Proxy pool (per-account egress, Clash parsing, sing-box interface)

`octopus/proxy_pool.py` is a pure-standard-library module that gives every
account its own independent proxy, parses Clash subscriptions, rotates
round-robin, and fails over when a proxy errors.

## What it does

- **Per-account sticky binding**: `ProxyPool.acquire(account_id)` always
  returns the same proxy for an account, and a new account prefers a proxy
  no other account is bound to, so accounts do not share an egress IP while
  the pool has spare proxies. When every healthy proxy is already bound,
  `acquire()` shares one by default; pass `allow_shared=False` to raise
  `ProxyPoolError` instead of sharing.
- **Rotation + failover**: `rotate()` is round-robin; `report_failure(p)`
  puts a proxy in cooldown (default 60s) and `acquire()` rebinds the account
  to the next healthy proxy. `health_check(p, probe=...)` takes an injected
  probe; the default is a plain TCP connect check. Only an exact `True`
  probe return counts as healthy; a raising probe or a truthy non-bool
  return (`"degraded"`, `1`) cools the proxy down.
- **Clash subscription parsing**: `parse_subscription(text)` accepts Clash
  YAML (`proxies:` list, block and flow style), JSON (`{"proxies": [...]}`),
  base64 URI lists, and plain URI lines (a leading BOM is stripped).
  Schemes: `ss`, `vmess`, `trojan`, `vless`, `hysteria2`, `http`, `https`,
  `socks5`. One malformed entry never kills the subscription: bad URI
  lines, unflattenable YAML/JSON entries and over-deep nesting are skipped
  per entry, and `ProxyPoolError` is raised only if nothing parses. The
  YAML parser is a deliberate subset (no PyYAML dependency); nested maps
  (`ws-opts`/`reality-opts`/`grpc-opts`/`headers`, including alias and case
  variants like `publicKey`, `HOST`, `ws_opts`, `WS-OPTS`) are flattened
  to canonical exporter keys, and nested shapes that cannot be flattened
  losslessly (list of maps, bytes, cycles, depth over 32) raise
  `ProxyPoolError` on the `from_mappings()` path instead of being silently
  dropped. A reality block with no recognized public key also raises
  rather than exporting a vless outbound without TLS. For full YAML
  fidelity, parse with PyYAML upstream and pass dicts to
  `ProxyPool.from_mappings()`.
- **Plain proxy URLs**: HTTP/SOCKS5 proxies expose `proxy_url()` for HTTP
  clients. Clash-type proxies (ss/vmess/...) cannot be used that way and
  raise instead of silently returning something wrong.
- **Secrets**: passwords/UUIDs never appear in `repr()`, `str()`, or
  `snapshot()`. They are emitted only by `proxy_url()` and the sing-box
  exporters; treat those outputs as secret material and never log them.

## sing-box: interface only, no bundled binary (license)

Upstream sing-box (SagerNet/sing-box) is licensed **GPL-3.0-or-later with an
additional term** barring derivative works from using the sing-box name or
implying association without prior consent (GitHub therefore shows the
license as NOASSERTION). This repository is proprietary (All Rights
Reserved, see `LICENSE`). Bundling or linking the sing-box binary into
Octopus would trigger GPL source-disclosure obligations for the combined
work, which conflicts with the current license.

So Octopus does **not** ship sing-box. `to_singbox_outbound()` /
`to_singbox_config()` / `ProxyPool.singbox_config()` only generate sing-box
outbound JSON (selector + urltest groups included) for a sing-box binary the
user installs and runs themselves. Generated tags (`direct`,
`octopus-proxy`, `octopus-proxy-auto`, the selector and its urltest group)
are reserved: colliding proxy names are renamed, and a caller-supplied
reserved `tag=` to `to_singbox_outbound()` raises. Server names are
canonicalized (lower-case, trailing dot stripped, IDN in punycode, hex IP
spellings rejected) so exports never carry a raw unicode server.
`ProxyPool.singbox_config(account_id)` binds the account by default (side
effect); pass `bind=False` to preview without binding. If Octopus ever wants to bundle a proxy
core, that needs a license decision first (relicense, separate GPL
component with source offer, or a permissively licensed core).

The same rule applies to the account-manager project this design was
inspired by: only the idea (per-account proxy, subscription parsing,
rotation/failover) was borrowed; all code here is original.

## Usage

```python
from octopus.proxy_pool import ProxyPool

pool = ProxyPool.from_subscription(subscription_text)  # Clash YAML / base64 / URIs
proxy = pool.acquire("account-42")                     # sticky, independent
url = proxy.proxy_url()                                # http/socks5 only, secret
config = pool.singbox_config("account-42")             # for user-installed sing-box
pool.report_failure(proxy)                             # cooldown + failover on next acquire
```

Tests: `python -m unittest tests.test_proxy_pool -v` (no dependencies).
