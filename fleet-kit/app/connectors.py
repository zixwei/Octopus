"""Module 2 - Fleet Control Plane (Connector Registry).

Connectors are tenant-scoped. Admin enable/disable requires the caller's tenant
to own the connector. No credentials are stored -- only the auth_method name
and endpoint.
"""
from urllib.parse import urlparse

from app.messaging import now_iso
from app import storage as db


class ConnectorValidationError(ValueError):
    """Connector payload failed server-side validation (maps to HTTP 422)."""


# Magpie is a local model gateway: its endpoint must stay on loopback so a
# gateway key can never be sent to an arbitrary host. The desktop client
# already enforces this (loopbackOnly in third_party_connectors.dart); the
# Hub repeats the check so a direct API caller cannot bypass it.
_MAGPIE_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_magpie(connector_id, vendor, api_type):
    for value in (connector_id, vendor, api_type):
        normalized = str(value or "").strip().lower()
        if normalized == "magpie" or normalized.startswith(
            ("magpie-", "magpie_", "magpie:")
        ):
            return True
    return False


def validate_connector_endpoint(connector_id, vendor, api_type, endpoint):
    """Reject a Magpie connector whose endpoint is not loopback.

    Shared by every create/update path: callers that add an update endpoint
    must run this before persisting. Non-Magpie connectors are unaffected.
    Raises ConnectorValidationError with an explicit message on failure.
    """
    if not _is_magpie(connector_id, vendor, api_type):
        return
    raw = str(endpoint or "").strip()
    parsed = urlparse(raw)
    try:
        # Accessing .port raises ValueError for an out-of-range port.
        _ = parsed.port
        host = (parsed.hostname or "").lower()
    except ValueError:
        host = ""
    if (
        not raw
        or any(ch.isspace() for ch in raw)
        or parsed.scheme not in ("http", "https")
        or parsed.username
        or parsed.password
        or host not in _MAGPIE_LOOPBACK_HOSTS
    ):
        raise ConnectorValidationError(
            "Magpie connector endpoint must be a loopback address "
            "(127.0.0.1, localhost or ::1); "
            f"got endpoint {endpoint!r}"
        )


def register_connector(tenant_id, connector_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence="", known_limits=""):
    validate_connector_endpoint(connector_id, vendor, api_type, endpoint)
    existing = db.get_connector(connector_id)
    if existing:
        raise ValueError(f"connector {connector_id} already registered")
    created_at = now_iso()
    db.insert_connector(connector_id, tenant_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence, known_limits, "Pending", created_at)
    return get_connector(connector_id, tenant_id)


def get_connector(connector_id, tenant_id=None):
    row = db.get_connector(connector_id, tenant_id=tenant_id)
    if not row:
        return None
    return row


def list_connectors(tenant_id=None):
    return db.list_connectors(tenant_id=tenant_id)


def enable_connector(tenant_id, connector_id):
    row = db.get_connector(connector_id, tenant_id=tenant_id)
    if not row:
        raise ValueError(f"connector {connector_id} not found")
    if row["status"] not in ("Pending", "Disabled"):
        raise ValueError(f"cannot move connector {connector_id} from {row['status']} to Active")
    if not db.set_connector_status(connector_id, "Active", tenant_id=tenant_id):
        raise ValueError(f"connector {connector_id} not found")
    return get_connector(connector_id, tenant_id)


def disable_connector(tenant_id, connector_id):
    row = db.get_connector(connector_id, tenant_id=tenant_id)
    if not row:
        raise ValueError(f"connector {connector_id} not found")
    if row["status"] not in ("Pending", "Active"):
        raise ValueError(f"cannot move connector {connector_id} from {row['status']} to Disabled")
    if not db.set_connector_status(connector_id, "Disabled", tenant_id=tenant_id):
        raise ValueError(f"connector {connector_id} not found")
    return get_connector(connector_id, tenant_id)
