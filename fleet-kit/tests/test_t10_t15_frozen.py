"""T10-T15 frozen interfaces/fixtures (scheme b, card #fuddf3).

What this file proves:
1. The freeze is complete: every fixture carries the interface its test's
   plan section requires as a prerequisite, every case has an expected
   outcome, and the frozen spec doc lists the same decisions.
2. The remaining prototype gap is exactly as documented: all T10-T15
   frozen routes exist now. A 404 here is gap evidence, NOT acceptance,
   and T10-T15 stay UNKNOWN until the features are implemented and
   independently accepted (wuse). T10 was implemented by #r786zi (see
   tests/test_t10_budget.py), T14 likewise (see
   tests/test_t14_artifact.py), T11 likewise (see
   tests/test_t11_a2a_push.py), T12 likewise (see
   tests/test_t12_jws_webhook.py), T13 likewise (see
   tests/test_t13_agent_card.py), and T15 likewise (see
   tests/test_t15_sandbox.py); their routes left this freeze list
   when they landed, and T10/T11/T12/T13/T14/T15 themselves stay UNKNOWN
   until wuse accepts them on #ddjklg.
   See fleet-kit-docs/08-frozen-interfaces-t10-t15.md.

Run:  python -m pytest tests/test_t10_t15_frozen.py -q
"""
import json
import os
import re

import pytest
from fastapi.testclient import TestClient

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "t10_t15")
SPEC_DOC = os.path.join(os.path.dirname(__file__), "..", "..", "fleet-kit-docs",
                        "08-frozen-interfaces-t10-t15.md")

# (fixture file, expected positive cases, expected negative cases)
EXPECTED_COUNTS = {
    "t10_budget.json": (3, 4),
    "t11_a2a_push.json": (2, 5),
    "t12_jws_webhook.json": (1, 9),
    "t13_agent_card.json": (1, 5),
    "t14_artifact.json": (1, 6),
    "t15_sandbox.json": (1, 6),
}

# Frozen routes that must NOT exist in the prototype yet. Each entry is
# (method, path, test id). A non-404 here means the freeze is out of date:
# update the spec, the fixture and the acceptance state instead of weakening
# this test. T10's three routes left this list when #r786zi implemented them
# (tests/test_t10_budget.py is now their acceptance test); T14's three
# routes left it too (tests/test_t14_artifact.py); T11's route left it as
# well (tests/test_t11_a2a_push.py); T12's route left it too
# (tests/test_t12_jws_webhook.py); T13's two routes left it as well
# (tests/test_t13_agent_card.py); T15's route left it too
# (tests/test_t15_sandbox.py). The list is now empty: every T10-T15
# frozen route exists.
FROZEN_ROUTES = []


def _load(name):
    with open(os.path.join(FIXTURES_DIR, name), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def fixtures():
    return {name: _load(name) for name in EXPECTED_COUNTS}


@pytest.fixture(scope="module")
def spec_text():
    with open(SPEC_DOC, encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def client():
    from app.main import app

    return TestClient(app)


def test_manifest_lists_all_fixtures():
    manifest = _load("manifest.json")
    assert manifest["schema_version"] == 1
    assert manifest["task_card"] == "#fuddf3"
    assert sorted(manifest["fixtures"]) == sorted(EXPECTED_COUNTS)
    for name in manifest["fixtures"]:
        assert os.path.exists(os.path.join(FIXTURES_DIR, name)), name


def test_frozen_fields_present(fixtures):
    for name, data in fixtures.items():
        assert data["test"] in ("T10", "T11", "T12", "T13", "T14", "T15"), name
        assert data.get("frozen"), f"{name}: missing frozen interface"
        assert data.get("cases"), f"{name}: no cases"
        assert data.get("audit_required"), f"{name}: audit requirement missing"


def test_case_counts_match_freeze(fixtures):
    for name, (n_pos, n_neg) in EXPECTED_COUNTS.items():
        cases = fixtures[name]["cases"]
        pos = [c for c in cases if c["kind"] == "positive"]
        neg = [c for c in cases if c["kind"] == "negative"]
        assert len(pos) == n_pos, f"{name}: {len(pos)} positive, expected {n_pos}"
        assert len(neg) == n_neg, f"{name}: {len(neg)} negative, expected {n_neg}"


def test_every_case_has_expected_outcome(fixtures):
    for name, data in fixtures.items():
        for case in data["cases"]:
            assert case.get("id"), f"{name}: case without id"
            assert case.get("name"), f"{name} {case['id']}: no name"
            assert isinstance(case.get("expected"), dict), \
                f"{name} {case['id']}: no expected outcome"
            if case["kind"] == "negative":
                outcome = case["expected"]
                # A negative case refuses (http_status / state / allowed
                # False) or pins over-limit continuation behaviour
                # (in-flight preserved, audit work recorded).
                assert ("http_status" in outcome or "state" in outcome
                        or "registry_state" in outcome
                        or outcome.get("allowed") is False
                        or "preserved" in outcome or "recorded" in outcome), \
                    f"{name} {case['id']}: negative case has no refusal outcome"


def test_ids_unique_per_fixture(fixtures):
    for name, data in fixtures.items():
        ids = [c["id"] for c in data["cases"]]
        assert len(ids) == len(set(ids)), f"{name}: duplicate case ids"


def test_placeholder_vectors_are_flagged(fixtures):
    # T12/T13 positive signatures are placeholders by design: the freeze
    # defines the contract, real JWS vectors are generated at implementation
    # time. Nobody may mistake them for passing vectors.
    for name in ("t12_jws_webhook.json", "t13_agent_card.json"):
        assert fixtures[name].get("vectors_status") == "placeholder", name
        assert "placeholder" in json.dumps(fixtures[name]["cases"],
                                           ensure_ascii=False).lower(), name


def test_no_real_amounts_invented_for_t10(fixtures):
    # Plan T10 forbids inventing amounts: costs are relative to LIMIT only.
    text = json.dumps(fixtures["t10_budget.json"], ensure_ascii=False)
    assert "LIMIT" in text
    assert not re.search(r'"limit_usd_cents":\s*\d+', text), \
        "T10 must not freeze a concrete limit amount"


def test_spec_doc_covers_every_test(spec_text):
    for test_id in ("T10", "T11", "T12", "T13", "T14", "T15"):
        assert f"## {test_id} " in spec_text, f"spec doc missing {test_id}"
    for term in ("USD cents", "TaskPushNotificationConfig", "ES256",
                 "X-Fleet-Event-Id", "VERIFIED", "TRANSFER_FAILED",
                 "/workspace/<task_id>"):
        assert term in spec_text, f"spec doc missing frozen term: {term}"
    assert "UNKNOWN" in spec_text
    assert "404" in spec_text


@pytest.mark.parametrize("method,path,test_id", FROZEN_ROUTES)
def test_frozen_route_does_not_exist_yet(client, method, path, test_id):
    """Gap probe: the route must be absent (404). A 404 here documents the
    known implementation gap; it is NOT acceptance evidence."""
    r = client.request(method, path, json={})
    assert r.status_code == 404, (
        f"{test_id}: frozen route {method} {path} returned "
        f"{r.status_code}, expected 404 (route absent). If the feature was "
        "implemented, update the freeze, the fixture and the acceptance "
        "state instead of weakening this test."
    )


def test_gap_summary_is_honest(client):
    """All remaining frozen routes absent => T10-T15 stay UNKNOWN.
    If any route ever answers, this suite must be updated before anyone
    claims progress. (T10/T11/T12/T13/T14/T15 all left this list when
    #r786zi implemented them; the list is now empty.)"""
    missing = []
    for method, path, test_id in FROZEN_ROUTES:
        r = client.request(method, path, json={})
        missing.append((test_id, method, path, r.status_code))
    assert all(status == 404 for _, _, _, status in missing), missing
    print("\nGAP (frozen, not acceptance): "
          + "; ".join(f"{t} {m} {p} -> {s}" for t, m, p, s in missing))
