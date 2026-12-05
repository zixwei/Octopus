"""Stage 1 第 6 项：API / Webhook 连接器示例（仅测试）。

本文件只包含能力测试，不提供可运行脚本，也不改动已冻结的
T12 webhook 规范（POST /webhooks/platform 的行为）。

示例链路：
    POST /connectors 注册连接器（Pending）
    -> POST /connectors/{id}/enable 启用连接器（Active）
    -> 注册并批准 worker agent，创建任务
    -> 用 JWS 签名的 webhook 驱动 POST /webhooks/platform
       首次投递 202 {"duplicate": false}，重放 200 {"duplicate": true}
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fastapi.testclient import TestClient

from app import jws as jws_lib
from app.identity.keyhash import hash_key, hash_key_map
import app.config as config
import app.storage as db
from app.main import app


TENANT_A_HEADERS = {"X-API-Key": "key-a"}

CONNECTOR_ID = "conn-acme-1"
CONNECTOR_BODY = {
    "connector_id": CONNECTOR_ID,
    "vendor": "acme",
    "api_type": "REST",
    "protocol_version": "v1",
    "sdk_version": "1.2.3",
    "connector_version": "0.1.0",
    "auth_method": "api_key",
    "endpoint": "https://api.acme.example/v1",
    "test_evidence": "smoke test passed",
    "known_limits": "rate limit 100/min",
}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    tmp = tmp_path / "fleet-kit-test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp}")
    # 注意：hash_key_map 返回的是 dict，必须先 json.dumps 再写入环境变量，
    # 否则应用读不到任何密钥，所有调用都会返回 401。
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {
                    "agent-key-worker": {
                        "agent_id": "worker",
                        "tenant_id": "tenant-a",
                    }
                }
            )
        ),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    config.DATABASE_PATH = str(tmp)
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _now():
    return datetime.now(timezone.utc)


def _make_task(c):
    r = c.post("/tasks", json={"agent_id": "worker", "title": "t"}, headers={"X-API-Key": "key-a"})
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _seed_es256_key(kid="kid-es256", tenant_id="tenant-a"):
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = jws_lib.jwk_from_public_key(private_key.public_key())
    db.insert_webhook_key(
        kid, tenant_id, "ES256", jwk,
        _iso(_now() - timedelta(hours=1)), _iso(_now() + timedelta(hours=1)),
    )
    return private_key


def _seed_eddsa_key(kid="kid-eddsa", tenant_id="tenant-a"):
    private_key = ed25519.Ed25519PrivateKey.generate()
    jwk = jws_lib.jwk_from_public_key(private_key.public_key())
    db.insert_webhook_key(
        kid, tenant_id, "EdDSA", jwk,
        _iso(_now() - timedelta(hours=1)), _iso(_now() + timedelta(hours=1)),
    )
    return private_key


def _payload(event_id, task_id, tenant_id="tenant-a", iat=None, **extra):
    body = {
        "event_id": event_id,
        "task_id": task_id,
        "tenant_id": tenant_id,
        "iat": int(time.time()) if iat is None else iat,
        "data": {"note": "hello"},
    }
    body.update(extra)
    return json.dumps(body).encode("utf-8")


def _post_webhook(c, jws_text, event_id):
    return c.post(
        "/webhooks/platform",
        content=jws_text.encode("utf-8") if isinstance(jws_text, str) else jws_text,
        headers={"X-Fleet-Event-Id": event_id},
    )


def _register_worker(c):
    # POST /tasks 之前必须先注册并批准 worker agent；
    # name 和 endpoint 均为必填项。
    r = c.post(
        "/agents",
        json={
            "agent_id": "worker",
            "name": "Worker",
            "endpoint": "https://worker.example.local/tasks",
        },
        headers=TENANT_A_HEADERS,
    )
    assert r.status_code == 200, r.text
    r = c.post("/agents/worker/approve", headers=TENANT_A_HEADERS)
    assert r.status_code == 200, r.text


def _register_connector(c, connector_id=CONNECTOR_ID):
    body = dict(CONNECTOR_BODY)
    body["connector_id"] = connector_id
    r = c.post("/connectors", json=body, headers=TENANT_A_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _enable_connector(c, connector_id=CONNECTOR_ID):
    r = c.post(f"/connectors/{connector_id}/enable", headers=TENANT_A_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _audit_rows_chronological(c):
    # GET /audit 返回 dict 列表，detail 已是解析后的 dict；
    # 列表为 newest-first，翻转后按时间顺序检查。
    r = c.get("/audit", headers=TENANT_A_HEADERS)
    assert r.status_code == 200, r.text
    rows = r.json()
    assert isinstance(rows, list), r.text
    return rows[::-1]


def _tamper_payload_segment(token):
    # 只翻转 JWS 中间 payload 段的一个字符，不重签名，
    # 因此签名必然校验失败。不要对改动后的载荷重签名。
    parts = token.split(".")
    assert len(parts) == 3, token
    payload = parts[1]
    idx = len(payload) // 2
    replacement = "A" if payload[idx] != "A" else "B"
    tampered_payload = payload[:idx] + replacement + payload[idx + 1:]
    return ".".join([parts[0], tampered_payload, parts[2]])


def test_example_connector_end_to_end(client):
    connector = _register_connector(client)
    assert connector["status"] == "Pending"
    assert connector["connector_id"] == CONNECTOR_ID
    assert connector["vendor"] == "acme"
    assert connector["api_type"] == "REST"
    assert connector["endpoint"] == "https://api.acme.example/v1"

    enabled = _enable_connector(client)
    assert enabled["status"] == "Active"

    _register_worker(client)
    task_id = _make_task(client)

    private_key = _seed_es256_key()
    event_id = "evt-example-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id),
        private_key,
    )
    # webhook 端点不使用 X-API-Key，认证就是 JWS 本身；
    # 请求体必须是原始 JWS 紧凑串（content=，不是 json=）。
    r = _post_webhook(client, token, event_id)
    assert r.status_code == 202, r.text
    assert r.json() == {"duplicate": False}

    r = client.get(f"/connectors/{CONNECTOR_ID}", headers=TENANT_A_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Active"

    rows = _audit_rows_chronological(client)
    actions = [row["action"] for row in rows]
    assert "connector.register" in actions
    assert "connector.enable" in actions
    assert any(
        row["action"] == "webhook.attempt"
        and row["detail"]["event_id"] == event_id
        and row["detail"]["outcome"] == "accepted"
        for row in rows
    )


def test_replay_returns_200_duplicate(client):
    _register_worker(client)
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    event_id = "evt-replay-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id),
        private_key,
    )

    first = _post_webhook(client, token, event_id)
    assert first.status_code == 202, first.text
    assert first.json() == {"duplicate": False}

    second = _post_webhook(client, token, event_id)
    assert second.status_code == 200, second.text
    assert second.json() == {"duplicate": True}

    assert db.get_delivered_event(event_id) is not None


def test_tampered_payload_rejected(client):
    _register_worker(client)
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    event_id = "evt-tampered-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id),
        private_key,
    )

    tampered = _tamper_payload_segment(token)
    r = _post_webhook(client, tampered, event_id)
    assert r.status_code == 401, r.text
    assert db.get_delivered_event(event_id) is None


def test_wrong_tenant_task_is_404(client):
    _register_worker(client)
    # 任务在 tenant-a 下创建；webhook 密钥与载荷都属于 tenant-b。
    task_id = _make_task(client)
    private_key = _seed_es256_key(tenant_id="tenant-b")
    event_id = "evt-wrong-tenant-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id, tenant_id="tenant-b"),
        private_key,
    )

    r = _post_webhook(client, token, event_id)
    assert r.status_code == 404, r.text
    assert db.get_delivered_event(event_id) is None


def test_stale_iat_rejected(client):
    _register_worker(client)
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    event_id = "evt-stale-iat-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload(event_id, task_id, iat=int(time.time()) - 3600),
        private_key,
    )

    r = _post_webhook(client, token, event_id)
    assert r.status_code == 401, r.text
    assert db.get_delivered_event(event_id) is None


def test_eddsa_positive(client):
    _register_worker(client)
    task_id = _make_task(client)
    private_key = _seed_eddsa_key()
    event_id = "evt-eddsa-1"
    token = jws_lib.sign_compact(
        {"alg": "EdDSA", "kid": "kid-eddsa", "typ": "JWT"},
        _payload(event_id, task_id),
        private_key,
    )

    r = _post_webhook(client, token, event_id)
    assert r.status_code == 202, r.text
    assert r.json() == {"duplicate": False}
    assert db.get_delivered_event(event_id) is not None


def test_event_id_header_mismatch_rejected(client):
    _register_worker(client)
    task_id = _make_task(client)
    private_key = _seed_es256_key()
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-es256", "typ": "JWT"},
        _payload("evt-1", task_id),
        private_key,
    )

    # 载荷 event_id 是 evt-1，但请求头是 evt-2。
    r = _post_webhook(client, token, "evt-2")
    assert r.status_code == 401, r.text
    assert db.get_delivered_event("evt-1") is None
    assert db.get_delivered_event("evt-2") is None


def test_unknown_kid_rejected(client):
    _register_worker(client)
    task_id = _make_task(client)
    # 生成一把全新的 ES256 密钥，但绝不把它入库到信任库中。
    private_key = ec.generate_private_key(ec.SECP256R1())
    event_id = "evt-unknown-kid-1"
    token = jws_lib.sign_compact(
        {"alg": "ES256", "kid": "kid-unknown", "typ": "JWT"},
        _payload(event_id, task_id),
        private_key,
    )

    r = _post_webhook(client, token, event_id)
    assert r.status_code == 401, r.text
    assert db.get_delivered_event(event_id) is None
