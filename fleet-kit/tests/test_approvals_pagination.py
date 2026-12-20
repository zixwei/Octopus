"""Approvals list pagination + counts (lag fix 2026-12-20).

Full /approvals was 1.18MB / 4.7s on production; badge and page must
fetch bounded newest-first slices and count via SQL.
"""
import os
import tempfile

os.environ.setdefault("AI_FLEET_DB_PATH", tempfile.mktemp(suffix=".db"))

from app import approvals as svc  # noqa: E402
from app.storage import init_db  # noqa: E402


def _seed():
    init_db()
    for i in range(5):
        svc.request_approval("t-lag", "op", f"target-{i}", "agent-a")
    rows = svc.list_approvals(tenant_id="t-lag")
    svc.decide_approval("t-lag", rows[0]["approval_id"], True, "owner")
    return rows


def test_limit_status_counts():
    _seed()
    page = svc.list_approvals(tenant_id="t-lag", status="pending", limit=2)
    assert len(page) == 2
    assert all(r["status"] == "pending" for r in page)
    counts = svc.approval_counts("t-lag")
    assert counts.get("pending") == 4
    assert counts.get("approved", counts.get("granted", 0)) == 1
    # legacy no-limit call still returns everything
    assert len(svc.list_approvals(tenant_id="t-lag")) == 5
