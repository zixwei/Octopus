"""Shared test setup.

The denial limiter in app.main and the auth attempt limiter in app.identity
are process-wide state (counts per window), so without a reset, denials or
failed logins from one test would use up the budgets of the next. Every
test starts with empty limiters on the real clock.

Keys are configured in hashed form only (B2): tests present the plaintext
key in X-API-Key and configure app.identity.keyhash.hash_key(...) of it.
"""
import hashlib
import json
import os
import sys
import time

# Set the test API key before any test module is collected: test_denial_flood
# imports app code at module level, which freezes config.API_KEY at import
# time. Without this, collection order decides the key and smoke tests 401.
# Same value as keyhash.hash_key("smoke-test-key"); app is not importable yet.
os.environ["AI_FLEET_API_KEY"] = "sha256:" + hashlib.sha256(b"smoke-test-key").hexdigest()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest


@pytest.fixture(autouse=True)
def _fresh_denial_limiter():
    from app import main

    main.denial_limiter.reset()
    main.denial_limiter.clock = time.time
    yield
    main.denial_limiter.reset()
    main.denial_limiter.clock = time.time


@pytest.fixture(autouse=True)
def _fresh_attempt_limiter():
    from app import identity

    identity.attempt_limiter.reset()
    identity.attempt_limiter.clock = time.monotonic
    yield
    identity.attempt_limiter.reset()
    identity.attempt_limiter.clock = time.monotonic


# P1-1 (Q1/Q2) defaults: the Q1 fail-closed default would break pre-existing
# tests that send messages via a tenant key, and the Q2 fail-closed default
# would break the tests where an agent key creates a task (orch -> worker).
# Give the test tenants a permissive allowlist covering the agents the suite
# uses, so only the new P1-1 tests exercise the deny paths (they override
# these env vars per test via monkeypatch).
_TEST_SEND_AS_AGENTS = [
    "agent-a", "agent-b", "agent-c", "agent-x", "agent-1", "agent-2", "agent-3",
    "agent-key", "ghost", "legacy", "new", "orch", "orchestrator", "other", "worker",
    "orchestrator-a", "worker-a",
]


@pytest.fixture(autouse=True)
def _default_p11_allowlists(monkeypatch):
    # "default" is the DEFAULT_TENANT used by the single API key
    # (AI_FLEET_API_KEY, e.g. the smoke tests' "smoke-test-key").
    monkeypatch.setenv(
        "AI_FLEET_TENANT_SEND_AS",
        json.dumps({
            "tenant-a": _TEST_SEND_AS_AGENTS,
            "tenant-b": _TEST_SEND_AS_AGENTS,
            "default": _TEST_SEND_AS_AGENTS,
        }),
    )
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({"tenant-a": {"orch": ["worker", "worker-a"]}}),
    )
    yield


def admit_agent(client, tenant_key, agent_id, vendor="muse",
                plan_label="Muse Pro",
                account_ref="test-subscription-account"):
    """Full admission flow for tests: attach a subscription declaration,
    verify it, request + grant an agent.admit confirmation, then approve.
    Every step asserts, so a setup failure is loud, not silent.
    Pass a different account_ref when two members in one test need
    distinct subscriptions (same account_ref => same subscription)."""
    import hashlib

    account_ref_hash = hashlib.sha256(account_ref.encode()).hexdigest()
    r = client.post(
        f"/agents/{agent_id}/subscription",
        json={
            "vendor": vendor,
            "plan_label": plan_label,
            "account_ref_hash": account_ref_hash,
            "reference": "test-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "test",
        },
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": agent_id, "reason": "test"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(
        f"/approvals/{approval_id}/approve",
        json={"reason": "test"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/approve",
        json={"approval_id": approval_id},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    return r.json()
