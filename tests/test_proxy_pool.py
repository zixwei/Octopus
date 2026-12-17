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


if __name__ == "__main__":
    unittest.main()
