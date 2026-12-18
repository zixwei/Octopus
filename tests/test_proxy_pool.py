import base64
import json
import unittest

from octopus.proxy_pool import (
    Proxy,
    ProxyPool,
    ProxyPoolError,
    parse_clash_yaml,
    parse_proxy_uri,
    parse_subscription,
    to_singbox_config,
    to_singbox_outbound,
)

CLASH_YAML = """
port: 7890
proxies:
  - name: node-a
    type: ss
    server: a.example.com
    port: 8388
    cipher: aes-256-gcm
    password: secret-a
  - {name: node-b, type: trojan, server: b.example.com, port: 443, password: secret-b, sni: b.example.com}
  - name: local-socks
    type: socks5
    server: 127.0.0.1
    port: 1080
    username: u1
    password: secret-c
proxy-groups:
  - name: auto
    type: url-test
"""


def http_proxy(name, port):
    return Proxy(name=name, type="http", server=f"{name}.example.com", port=port,
                 username="user", password="pw-" + name)


class ParseTests(unittest.TestCase):
    def test_clash_yaml_block_and_flow(self):
        proxies = parse_clash_yaml(CLASH_YAML)
        self.assertEqual([p.name for p in proxies], ["node-a", "node-b", "local-socks"])
        self.assertEqual(proxies[0].params["cipher"], "aes-256-gcm")
        self.assertEqual(proxies[1].type, "trojan")
        self.assertEqual(proxies[2].proxy_url(), "socks5://u1:secret-c@127.0.0.1:1080")

    def test_base64_uri_subscription(self):
        ss = "ss://" + base64.urlsafe_b64encode(b"aes-128-gcm:pw1").decode().rstrip("=") \
            + "@s.example.com:8388#ss-node"
        vmess = "vmess://" + base64.b64encode(json.dumps({
            "ps": "vm-node", "add": "v.example.com", "port": "443",
            "id": "11111111-2222-3333-4444-555555555555", "net": "ws",
            "tls": "tls", "host": "v.example.com", "path": "/ws"}).encode()).decode()
        body = base64.b64encode(
            f"{ss}\n{vmess}\ntrojan://pw2@t.example.com:443?sni=t.example.com#tj\n"
            "vless://aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee@l.example.com:443"
            "?security=reality&pbk=PUBKEY&sid=ab&sni=l.example.com#vl\n"
            "hysteria2://pw3@h.example.com:8443?sni=h.example.com#hy\n"
            "unknown://x@x.example.com:1#skip-me\n".encode()).decode()
        proxies = parse_subscription(body)
        self.assertEqual([p.name for p in proxies], ["ss-node", "vm-node", "tj", "vl", "hy"])
        self.assertEqual(proxies[1].params["net"], "ws")
        self.assertEqual(proxies[3].uuid, "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")

    def test_plain_uri_lines_and_json(self):
        proxies = parse_subscription("socks5://u:p@127.0.0.1:1080#s1\nhttp://127.0.0.1:8080#h1")
        self.assertEqual([p.type for p in proxies], ["socks5", "http"])
        proxies = parse_subscription(json.dumps({"proxies": [
            {"name": "j1", "type": "ss", "server": "j.example.com", "port": 8388,
             "cipher": "aes-128-gcm", "password": "x"}]}))
        self.assertEqual(proxies[0].name, "j1")

    def test_empty_and_garbage_raise(self):
        with self.assertRaises(ProxyPoolError):
            parse_subscription("   ")
        with self.assertRaises(ProxyPoolError):
            parse_subscription("not a subscription at all")
        with self.assertRaises(ProxyPoolError):
            parse_proxy_uri("ftp://x.example.com:21")

    def test_repr_redacts_secrets(self):
        p = http_proxy("a", 8080)
        self.assertNotIn("pw-a", repr(p))
        self.assertNotIn("pw-a", str(p))
        self.assertIn("<redacted>", repr(p))

    def test_non_http_proxy_url_rejected(self):
        p = parse_proxy_uri("trojan://pw@t.example.com:443#tj")
        with self.assertRaises(ProxyPoolError):
            p.proxy_url()


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.pool = ProxyPool([http_proxy("a", 8001), http_proxy("b", 8002),
                               http_proxy("c", 8003)],
                              cooldown=60, clock=lambda: self.now[0])

    def test_sticky_and_independent_per_account(self):
        pa = self.pool.acquire("acct-1")
        self.assertIs(self.pool.acquire("acct-1"), pa)
        pb = self.pool.acquire("acct-2")
        pc = self.pool.acquire("acct-3")
        self.assertEqual(len({pa.name, pb.name, pc.name}), 3)

    def test_rotation_round_robin(self):
        names = [self.pool.rotate().name for _ in range(6)]
        self.assertEqual(names, ["a", "b", "c", "a", "b", "c"])

    def test_failover_and_cooldown_expiry(self):
        pa = self.pool.acquire("acct-1")
        self.pool.report_failure(pa)
        pb = self.pool.acquire("acct-1")
        self.assertNotEqual(pb.name, pa.name)
        self.assertNotIn(pa.name, [self.pool.rotate().name for _ in range(4)])
        self.now[0] += 61
        self.assertIn(pa.name, [self.pool.rotate().name for _ in range(3)])

    def test_all_in_cooldown_raises(self):
        for name in ("a", "b", "c"):
            self.pool.report_failure(http_proxy(name, 8001))
        # report_failure keys on type/server/port/name; use real members:
        pool = ProxyPool([http_proxy("x", 9001)], cooldown=60, clock=lambda: self.now[0])
        pool.report_failure(pool.acquire("acct"))
        with self.assertRaises(ProxyPoolError):
            pool.acquire("acct")
        with self.assertRaises(ProxyPoolError):
            ProxyPool().rotate()

    def test_health_check_probe_injection(self):
        p = self.pool.acquire("acct-1")
        self.assertFalse(self.pool.health_check(p, probe=lambda _: False))
        self.assertNotEqual(self.pool.acquire("acct-1").name, p.name)
        self.assertTrue(self.pool.health_check(p, probe=lambda _: True))

    def test_remove_clears_binding_and_snapshot_redacted(self):
        pa = self.pool.acquire("acct-1")
        self.assertTrue(self.pool.remove(pa.name))
        self.assertNotEqual(self.pool.acquire("acct-1").name, pa.name)
        snap = json.dumps(self.pool.snapshot())
        self.assertNotIn("pw-", snap)


class SingBoxTests(unittest.TestCase):
    def test_outbound_mapping(self):
        ss = parse_clash_yaml(CLASH_YAML)[0]
        out = to_singbox_outbound(ss)
        self.assertEqual(out["type"], "shadowsocks")
        self.assertEqual(out["method"], "aes-256-gcm")
        self.assertEqual(out["server_port"], 8388)

        vl = parse_proxy_uri(
            "vless://aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee@l.example.com:443"
            "?security=reality&pbk=PUBKEY&sid=ab&sni=l.example.com#vl")
        out = to_singbox_outbound(vl)
        self.assertEqual(out["tls"]["reality"]["public_key"], "PUBKEY")

        socks = Proxy(name="s", type="socks5", server="127.0.0.1", port=1080,
                      username="u", password="p")
        self.assertEqual(to_singbox_outbound(socks)["type"], "socks")

    def test_config_selector_and_urltest(self):
        cfg = to_singbox_config(parse_clash_yaml(CLASH_YAML))
        types = [o["type"] for o in cfg["outbounds"]]
        self.assertIn("selector", types)
        self.assertIn("urltest", types)
        self.assertEqual(cfg["route"]["final"], "octopus-proxy")
        json.dumps(cfg)  # must be JSON-serializable

    def test_pool_singbox_config_per_account(self):
        pool = ProxyPool.from_subscription(CLASH_YAML)
        cfg = pool.singbox_config("acct-1")
        self.assertEqual(cfg["route"]["final"], "octopus-proxy")



class WuseBlockerTests(unittest.TestCase):
    """Regression matrix for the wuse FAIL on PR #299 (probes A-K)."""

    # 1. server validation / host confusion / IPv6 brackets
    def test_server_host_confusion_rejected(self):
        for bad in ("good.example.com@evil.example.com", "/path?x=1#frag",
                    "a b.example.com", "a\r\nb.example.com", "*anchor",
                    "a/b.example.com", "a?b.example.com", "a#b.example.com",
                    "-bad.example.com", "a..example.com", "999.1.1.1",
                    "user:pass@evil.example.com", "evil.example.com:8080"):
            with self.assertRaises(ProxyPoolError, msg=bad):
                Proxy(name="x", type="http", server=bad, port=8080,
                      username="u", password="p")
        pool = ProxyPool.from_mappings([
            {"name": "x", "type": "http", "server": "good.example.com@evil.example.com",
             "port": 8080, "username": "u", "password": "p"}])
        self.assertEqual(len(pool), 0)

    def test_server_ipv6_and_legal_hostnames(self):
        for server in ("::1", "[::1]", "2001:db8::1"):
            p = Proxy(name="v6", type="socks5", server=server, port=1080,
                      username="u", password="p")
            self.assertNotIn("[", p.server)
            self.assertIn(f"[{p.server}]:1080", p.proxy_url())
        for server in ("a-b.example.com", "under_score.example.com",
                       "trailing.example.com.", "127.0.0.1", "localhost"):
            Proxy(name="ok", type="http", server=server, port=8080)  # no raise
        p = parse_proxy_uri("trojan://pw@[2001:db8::1]:443#v6")
        self.assertEqual(p.server, "2001:db8::1")

    # 2. sing-box tag collisions / empty tag
    def test_singbox_tag_collisions_renamed(self):
        proxies = [Proxy(name=n, type="http", server=f"s{i}.example.com", port=8000 + i)
                   for i, n in enumerate(
                       ("direct", "octopus-proxy", "octopus-proxy-auto", "", "direct"))]
        cfg = to_singbox_config(proxies)
        tags = [o["tag"] for o in cfg["outbounds"]]
        self.assertEqual(len(tags), len(set(tags)))
        self.assertTrue(all(tags))
        selector = next(o for o in cfg["outbounds"] if o["type"] == "selector")
        self.assertNotEqual(selector["default"], "direct")
        self.assertIn(selector["default"], selector["outbounds"])
        direct = [o for o in cfg["outbounds"] if o["type"] == "direct"]
        self.assertEqual([o["tag"] for o in direct], ["direct"])
        self.assertIn("direct-2", tags)
        # selector_tag="direct" is refused, never silently colliding:
        with self.assertRaises(ProxyPoolError):
            to_singbox_config(proxies[:1], selector_tag="direct")
        with self.assertRaises(ProxyPoolError):
            to_singbox_config(proxies[:1], selector_tag="  ")

    # 3. nested mappings flattened, unhandled nested fails loudly
    def test_nested_mappings_flattened(self):
        pool = ProxyPool.from_mappings([
            {"name": "ws", "type": "vmess", "server": "w.example.com", "port": 443,
             "uuid": "11111111-2222-3333-4444-555555555555", "network": "ws",
             "tls": True, "ws-opts": {"path": "/ws-path",
                                      "headers": {"Host": "cdn.example.com"}}},
            {"name": "re", "type": "vless", "server": "r.example.com", "port": 443,
             "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
             "reality-opts": {"public-key": "PUBKEY", "short-id": "ab12"}},
            {"name": "gr", "type": "vless", "server": "g.example.com", "port": 443,
             "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "network": "grpc",
             "tls": True, "grpc-opts": {"grpc-service-name": "svc-name"}},
        ])
        self.assertEqual(len(pool), 3)
        cfg = pool.singbox_config()
        by_tag = {o["tag"]: o for o in cfg["outbounds"]}
        self.assertEqual(by_tag["ws"]["transport"]["path"], "/ws-path")
        self.assertEqual(by_tag["ws"]["transport"]["headers"]["Host"], "cdn.example.com")
        self.assertEqual(by_tag["re"]["tls"]["reality"]["public_key"], "PUBKEY")
        self.assertEqual(by_tag["re"]["tls"]["reality"]["short_id"], "ab12")
        self.assertEqual(by_tag["gr"]["transport"]["service_name"], "svc-name")

    def test_nested_yaml_and_unhandled_loud(self):
        proxies = parse_clash_yaml("""
proxies:
  - name: yaml-ws
    type: vmess
    server: w.example.com
    port: 443
    uuid: 11111111-2222-3333-4444-555555555555
    network: ws
    tls: true
    ws-opts:
      path: /yaml-ws
      headers:
        Host: yaml.example.com
  - name: yaml-re
    type: vless
    server: r.example.com
    port: 443
    uuid: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee
    reality-opts: {public-key: YAMLKEY, short-id: cd34}
""")
        self.assertEqual([p.name for p in proxies], ["yaml-ws", "yaml-re"])
        self.assertEqual(proxies[0].params["ws-path"], "/yaml-ws")
        self.assertEqual(proxies[0].params["ws-host"], "yaml.example.com")
        self.assertEqual(proxies[1].params["pbk"], "YAMLKEY")
        self.assertEqual(proxies[1].params["sid"], "cd34")
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings([
                {"name": "x", "type": "ss", "server": "s.example.com", "port": 8388,
                 "cipher": "aes-128-gcm", "password": "p",
                 "weird": [{"nested": "list-of-maps"}]}])

    # 4. one bad URI must not kill the subscription
    def test_bad_uri_lines_skipped(self):
        legacy_bad = "ss://" + base64.b64encode(
            b"aes-128-gcm:pw@h.example.com:abc").decode() + "#legacy-bad"
        vmess_bad_port = "vmess://" + base64.b64encode(json.dumps(
            {"ps": "bad", "add": "v.example.com", "port": "abc", "id": "x"}).encode()).decode()
        vmess_float_port = "vmess://" + base64.b64encode(json.dumps(
            {"ps": "bad2", "add": "v.example.com", "port": 443.9, "id": "x"}).encode()).decode()
        vmess_list = "vmess://" + base64.b64encode(b'["not", "a", "dict"]').decode()
        body = "\n".join([
            "socks5://u:p@127.0.0.1:1080#good-1",
            "trojan://pw@t.example.com:99999#bad-port-range",
            "trojan://pw@t.example.com:abc#bad-port-text",
            "http://u:p@[::1:8080#bad-ipv6",
            legacy_bad, vmess_bad_port, vmess_float_port, vmess_list,
            "http://127.0.0.1:8080#good-2",
        ])
        proxies = parse_subscription(body)
        self.assertEqual([p.name for p in proxies], ["good-1", "good-2"])
        for bad in ("trojan://pw@t.example.com:99999", "trojan://pw@t.example.com:abc",
                    "http://u:p@[::1:8080", legacy_bad, vmess_bad_port):
            with self.assertRaises(ProxyPoolError, msg=bad):
                parse_proxy_uri(bad)

    # 5. non-object entries / strict types
    def test_from_mappings_type_guards(self):
        valid = {"name": "ok", "type": "ss", "server": "s.example.com", "port": "8388",
                 "cipher": "aes-128-gcm", "password": 12345}
        pool = ProxyPool.from_mappings([
            "x", 123, ["x"], None,
            {"name": "bad-server", "type": "http", "server": ["evil.example.com"],
             "port": 8080},
            {"name": "bad-port-float", "type": "http", "server": "a.example.com",
             "port": 443.9},
            {"name": "bad-port-bool", "type": "http", "server": "a.example.com",
             "port": True},
            {"name": 123, "type": "http", "server": "a.example.com", "port": 8080},
            {"name": "bad-type", "type": 123, "server": "a.example.com", "port": 8080},
            valid,
        ])
        self.assertEqual(len(pool), 1)
        only = pool.acquire("acct")
        self.assertEqual(only.name, "ok")
        self.assertEqual(only.port, 8388)
        self.assertEqual(only.password, "12345")
        for kwargs in ({"port": 443.9}, {"port": True}, {"port": "443"},
                       {"server": ["evil.example.com"]}, {"name": 123}):
            base = {"name": "x", "type": "http", "server": "a.example.com", "port": 8080}
            base.update(kwargs)
            with self.assertRaises(ProxyPoolError, msg=str(kwargs)):
                Proxy(**base)

    # 6. health probe exception cools down
    def test_health_check_probe_exception_cools_down(self):
        pool = ProxyPool([http_proxy("a", 8001), http_proxy("b", 8002)],
                         cooldown=60, clock=lambda: 1000.0)
        first = pool.acquire("acct-1")

        def boom(_proxy):
            raise RuntimeError("probe exploded")

        self.assertFalse(pool.health_check(first, probe=boom))
        self.assertNotEqual(pool.acquire("acct-1").name, first.name)

    # 7. add() credential rotation replaces
    def test_add_replaces_same_key_credentials(self):
        pool = ProxyPool([http_proxy("a", 8001)], cooldown=60, clock=lambda: 1000.0)
        before = pool.acquire("acct-1")
        self.assertIn("pw-a", before.proxy_url())
        rotated = Proxy(name="a", type="http", server="a.example.com", port=8001,
                        username="user", password="pw-rotated")
        self.assertTrue(pool.add(rotated))
        self.assertEqual(len(pool), 1)
        after = pool.acquire("acct-1")
        self.assertIn("pw-rotated", after.proxy_url())
        self.assertNotIn("pw-a@", after.proxy_url())
        # Same-key duplicate later in a subscription also wins.
        proxies = parse_subscription(
            "http://u:old@h.example.com:8080#dup\nhttp://u:new@h.example.com:8080#dup")
        self.assertEqual(len(proxies), 1)
        self.assertEqual(proxies[0].password, "new")

    # 8. Clash inline comments / same-line flow list / plain ss userinfo
    def test_clash_inline_comment_and_flow_list(self):
        proxies = parse_clash_yaml("""
proxies:
  - name: node-a # primary node
    type: ss
    server: a.example.com # main server
    port: 8388 # main port
    cipher: aes-256-gcm
    password: "p # not a comment"
""")
        self.assertEqual(len(proxies), 1)
        self.assertEqual(proxies[0].name, "node-a")
        self.assertEqual(proxies[0].port, 8388)
        self.assertEqual(proxies[0].password, "p # not a comment")
        flow = parse_clash_yaml(
            "proxies: [{name: fa, type: ss, server: a.example.com, port: 8388, "
            "cipher: aes-128-gcm, password: pa}, "
            "{name: fb, type: trojan, server: b.example.com, port: 443, password: pb}]")
        self.assertEqual([p.name for p in flow], ["fa", "fb"])
        flow_multi = parse_clash_yaml(
            "proxies: [\n  {name: ma, type: ss, server: a.example.com, port: 8388, "
            "cipher: aes-128-gcm, password: pa},\n]\nproxy-groups: []\n")
        self.assertEqual([p.name for p in flow_multi], ["ma"])

    def test_ss_plain_userinfo_keeps_password(self):
        p = parse_proxy_uri("ss://aes-128-gcm:secret@s.example.com:8388#plain")
        self.assertEqual(p.params["cipher"], "aes-128-gcm")
        self.assertEqual(p.password, "secret")
        p = parse_proxy_uri("ss://aes-256-gcm:p%3Ass@s.example.com:8388#colon")
        self.assertEqual(p.password, "p:ss")
        encoded = base64.urlsafe_b64encode(b"aes-128-gcm:pw1").decode().rstrip("=")
        p = parse_proxy_uri(f"ss://{encoded}@s.example.com:8388#b64")
        self.assertEqual((p.params["cipher"], p.password), ("aes-128-gcm", "pw1"))
        legacy = "ss://" + base64.b64encode(
            b"aes-128-gcm:pw@s.example.com:8388").decode() + "#legacy"
        p = parse_proxy_uri(legacy)
        self.assertEqual((p.server, p.port, p.password), ("s.example.com", 8388, "pw"))
        # Base64 that does not decode to method:password is not decoded.
        method_only = base64.urlsafe_b64encode(b"aes-128-gcm").decode().rstrip("=")
        p = parse_proxy_uri(f"ss://{method_only}@s.example.com:8388#method-only")
        self.assertIsNone(p.password)

    # Minors
    def test_minors_sharing_remove_snapshot_bind(self):
        pool = ProxyPool([http_proxy("only", 8001)], cooldown=60, clock=lambda: 1000.0)
        first = pool.acquire("acct-secret-1")
        shared = pool.acquire("acct-secret-2")  # pool exhausted: shares, explicit
        self.assertIs(shared, first)
        with self.assertRaises(ProxyPoolError):
            pool.acquire("acct-secret-3", allow_shared=False)
        snap = json.dumps(pool.snapshot())
        self.assertNotIn("acct-secret", snap)  # no account ids in snapshot
        self.assertEqual(pool.snapshot()["proxies"][0]["bound_accounts"], 2)

        pool2 = ProxyPool([http_proxy("dup", 8001),
                           Proxy(name="dup", type="http", server="other.example.com",
                                 port=8002),
                           http_proxy("keep", 8003)])
        self.assertTrue(pool2.remove("dup"))  # removes ALL same-name
        self.assertEqual(len(pool2), 1)

        pool3 = ProxyPool([http_proxy("a", 8001), http_proxy("b", 8002)])
        pool3.singbox_config("acct-x", bind=False)
        self.assertEqual(pool3.snapshot()["bindings"], [])  # no binding side effect
        pool3.singbox_config("acct-x")  # default binds (documented)
        self.assertEqual(len(pool3.snapshot()["bindings"]), 1)

    def test_minors_non_str_and_hysteria_skip_verify(self):
        for fn, arg in ((parse_subscription, 123), (parse_proxy_uri, None),
                        (parse_clash_yaml, b"proxies: []")):
            with self.assertRaises(ProxyPoolError):
                fn(arg)
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings("not-mappings")
        with self.assertRaises(ProxyPoolError):
            ProxyPool([http_proxy("a", 8001)]).acquire(123)
        pool = ProxyPool.from_mappings([
            {"name": "hy", "type": "hysteria2", "server": "h.example.com", "port": 8443,
             "password": "pw", "skip-cert-verify": True, "sni": "h.example.com"}])
        out = to_singbox_outbound(pool.acquire("acct"))
        self.assertTrue(out["tls"]["insecure"])

    def test_legal_shapes_not_rejected(self):
        proxies = parse_clash_yaml("""
proxies:
  - name: "node with spaces"
    type: trojan
    server: t.example.com
    port: 443
    password: 'p:a #ss'
    alpn: [h2, http/1.1]
    skip-cert-verify: true
""")
        self.assertEqual(proxies[0].name, "node with spaces")
        self.assertEqual(proxies[0].password, "p:a #ss")
        self.assertEqual(proxies[0].params["alpn"], "h2,http/1.1")
        out = to_singbox_outbound(proxies[0])
        self.assertTrue(out["tls"]["insecure"])


class WuseRereviewTests(unittest.TestCase):
    """Regression matrix for the wuse re-review FAIL on PR #299 (A/B/C)."""

    GOOD = {"name": "good", "type": "ss", "server": "g.example.com",
            "port": 8388, "cipher": "aes-128-gcm", "password": "p"}

    # A. one unflattenable entry must not kill the YAML/JSON subscription
    def test_bad_entry_isolated_json_and_yaml(self):
        bad = dict(self.GOOD, name="bad", x=[{"a": 1}])
        proxies = parse_subscription(json.dumps({"proxies": [bad, self.GOOD]}))
        self.assertEqual([p.name for p in proxies], ["good"])
        proxies = parse_subscription(json.dumps([bad, self.GOOD]))
        self.assertEqual([p.name for p in proxies], ["good"])
        proxies = parse_clash_yaml(
            "proxies:\n"
            "  - {name: bad, type: ss, server: b.example.com, port: 8388, "
            "cipher: aes-128-gcm, password: p, x: [{a: 1}]}\n"
            "  - {name: good, type: ss, server: g.example.com, port: 8388, "
            "cipher: aes-128-gcm, password: p}\n")
        self.assertEqual([p.name for p in proxies], ["good"])
        proxies = parse_clash_yaml(
            "proxies: [{name: bad, type: ss, server: b.example.com, port: 8388, "
            "x: [{a: 1}]}, {name: good, type: ss, server: g.example.com, "
            "port: 8388, cipher: aes-128-gcm, password: p}]")
        self.assertEqual([p.name for p in proxies], ["good"])
        # Block entry with an unflattenable nested list; sibling survives.
        proxies = parse_subscription(
            "proxies:\n"
            "  - name: bad\n    type: ss\n    server: b.example.com\n"
            "    port: 8388\n    x: [{a: 1}]\n"
            "  - name: good\n    type: ss\n    server: g.example.com\n"
            "    port: 8388\n    cipher: aes-128-gcm\n    password: p\n")
        self.assertEqual([p.name for p in proxies], ["good"])
        # Nothing parseable still raises; from_mappings stays loud.
        with self.assertRaises(ProxyPoolError):
            parse_subscription(json.dumps({"proxies": [bad]}))
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings([bad])

    # B. deep nesting / cycles surface as ProxyPoolError, never RecursionError
    def test_deep_nesting_and_cycles(self):
        deep_flow = ("proxies:\n"
                     "  - {name: bad, type: ss, server: b.example.com, "
                     "port: 8388, x: " + "[" * 3000 + "]" * 3000 + "}\n"
                     "  - {name: good, type: ss, server: g.example.com, "
                     "port: 8388, cipher: aes-128-gcm, password: p}\n")
        self.assertEqual([p.name for p in parse_subscription(deep_flow)], ["good"])
        deep = cur = {}
        for _ in range(3000):
            cur["a"] = {}
            cur = cur["a"]
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings([dict(self.GOOD, x=deep)])
        cyclic = {"name": "cyc"}
        cyclic["self"] = cyclic
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings([dict(self.GOOD, x=cyclic)])
        # Deep JSON body: ProxyPoolError, not RecursionError.
        with self.assertRaises(ProxyPoolError):
            parse_subscription("[" * 3000 + "]" * 3000)
        # Block-indented deep nesting: entry skipped, sibling kept.
        lines = ["proxies:", "  - name: bad", "    type: ss",
                 "    server: b.example.com", "    port: 8388"]
        for i in range(60):
            lines.append("    " + "  " * i + f"nest{i}:")
        lines += ["  - name: good", "    type: ss",
                  "    server: g.example.com", "    port: 8388",
                  "    cipher: aes-128-gcm", "    password: p"]
        self.assertEqual([p.name for p in parse_clash_yaml("\n".join(lines))],
                         ["good"])

    # C. alias/case variants must not drop security/transport fields
    def test_alias_case_variants(self):
        pool = ProxyPool.from_mappings([
            {"name": "re", "type": "vless", "server": "r.example.com",
             "port": 443, "uuid": "u",
             "reality-opts": {"publicKey": "PUBKEY", "shortId": "ab12"}},
            {"name": "re2", "type": "vless", "server": "r2.example.com",
             "port": 443, "uuid": "u",
             "REALITY_OPTS": {"public_key": "KEY2", "short_id": "cd34"}},
            {"name": "ws", "type": "vmess", "server": "w.example.com",
             "port": 443, "uuid": "u", "tls": True,
             "ws_opts": {"Path": "/p1", "Headers": {"HOST": "cdn.example.com"}}},
            {"name": "ws2", "type": "vmess", "server": "w2.example.com",
             "port": 443, "uuid": "u", "tls": True,
             "WS-OPTS": {"path": "/p2", "headers": {"host": "cdn2.example.com"}}},
            {"name": "gr", "type": "vless", "server": "g.example.com",
             "port": 443, "uuid": "u", "tls": True,
             "grpc_opts": {"serviceName": "svc"}},
        ])
        by_tag = {o["tag"]: o for o in pool.singbox_config()["outbounds"]}
        self.assertEqual(by_tag["re"]["tls"]["reality"]["public_key"], "PUBKEY")
        self.assertEqual(by_tag["re"]["tls"]["reality"]["short_id"], "ab12")
        self.assertEqual(by_tag["re2"]["tls"]["reality"]["public_key"], "KEY2")
        self.assertEqual(by_tag["ws"]["transport"]["path"], "/p1")
        self.assertEqual(by_tag["ws"]["transport"]["headers"]["Host"],
                         "cdn.example.com")
        self.assertEqual(by_tag["ws2"]["transport"]["path"], "/p2")
        self.assertEqual(by_tag["ws2"]["transport"]["headers"]["Host"],
                         "cdn2.example.com")
        self.assertEqual(by_tag["gr"]["transport"]["service_name"], "svc")
        # YAML spelling of the same variants.
        proxies = parse_clash_yaml(
            "proxies:\n"
            "  - name: yre\n    type: vless\n    server: r.example.com\n"
            "    port: 443\n    uuid: u\n"
            "    reality-opts: {publicKey: YAMLKEY, shortId: ef56}\n")
        out = to_singbox_outbound(proxies[0])
        self.assertEqual(out["tls"]["reality"]["public_key"], "YAMLKEY")
        # Reality block with no recognized public key fails loudly
        # (from_mappings) and is skipped per-entry in a subscription.
        with self.assertRaises(ProxyPoolError):
            ProxyPool.from_mappings([
                {"name": "re", "type": "vless", "server": "r.example.com",
                 "port": 443, "uuid": "u", "reality-opts": {"foo": "bar"}}])
        proxies = parse_subscription(json.dumps({"proxies": [
            {"name": "re", "type": "vless", "server": "r.example.com",
             "port": 443, "uuid": "u", "reality-opts": {"short-id": "ab"}},
            self.GOOD]}))
        self.assertEqual([p.name for p in proxies], ["good"])

    # Minors: BOM, hex IP, canonical server, health bool, API guards, tag
    def test_rereview_minors(self):
        self.assertEqual(parse_subscription("\ufeff" + CLASH_YAML)[0].name,
                         "node-a")
        self.assertEqual(parse_subscription(
            "\ufeff" + json.dumps({"proxies": [self.GOOD]}))[0].name, "good")
        self.assertEqual(parse_subscription(
            "\ufeffsocks5://u:p@127.0.0.1:1080#s1")[0].name, "s1")
        for bad in ("0x7f000001", "0x7f.1", "0X7F.0.0.1"):
            with self.assertRaises(ProxyPoolError, msg=bad):
                Proxy(name="x", type="http", server=bad, port=8080)
        p1 = Proxy(name="a", type="http", server="EXAMPLE.com.", port=8080)
        p2 = Proxy(name="a", type="http", server="example.com", port=8080)
        self.assertEqual(p1.server, "example.com")
        self.assertEqual(p1.key, p2.key)  # rotation keys collide canonically
        idn = Proxy(name="idn", type="http", server="münchen.example", port=8080)
        self.assertTrue(idn.server.isascii())
        self.assertIn("xn--", idn.server)
        self.assertEqual(to_singbox_outbound(idn)["server"], idn.server)

        pool = ProxyPool([http_proxy("a", 8001), http_proxy("b", 8002)],
                         cooldown=60, clock=lambda: 1000.0)
        first = pool.acquire("acct")
        self.assertFalse(pool.health_check(first, probe=lambda _: "degraded"))
        self.assertNotEqual(pool.acquire("acct").name, first.name)

        from octopus.proxy_pool import tcp_probe
        with self.assertRaises(ProxyPoolError):
            ProxyPool(None)
        with self.assertRaises(ProxyPoolError):
            tcp_probe({"server": "x"})
        with self.assertRaises(ProxyPoolError):
            tcp_probe(first, timeout=-1)
        with self.assertRaises(ProxyPoolError):
            to_singbox_outbound(first, tag="direct")
        with self.assertRaises(ProxyPoolError):
            to_singbox_outbound(first, tag="octopus-proxy")


if __name__ == "__main__":
    unittest.main()
