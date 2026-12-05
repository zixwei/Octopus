"""Module 2 - Fleet Control Plane (Connector Registry).

Connectors are tenant-scoped. Admin enable/disable requires the caller's tenant
to own the connector. No credentials are stored -- only the auth_method name
and endpoint.
"""
from app.messaging import now_iso
from app import storage as db


def register_connector(tenant_id, connector_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence="", known_limits=""):
    existing = db.get_connector(connector_id)
    if existing:
        raise ValueError(f"connector {connector_id} already registered")
    created_at = now_iso()
    db.insert_connector(connector_id, tenant_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence, known_limits, "registered", created_at)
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
    if row["status"] not in ("registered", "disabled"):
        raise ValueError(f"cannot move connector {connector_id} from {row['status']} to enabled")
    if not db.set_connector_status(connector_id, "enabled", tenant_id=tenant_id):
        raise ValueError(f"connector {connector_id} not found")
    return get_connector(connector_id, tenant_id)


def disable_connector(tenant_id, connector_id):
    row = db.get_connector(connector_id, tenant_id=tenant_id)
    if not row:
        raise ValueError(f"connector {connector_id} not found")
    if row["status"] not in ("registered", "enabled"):
        raise ValueError(f"cannot move connector {connector_id} from {row['status']} to disabled")
    if not db.set_connector_status(connector_id, "disabled", tenant_id=tenant_id):
        raise ValueError(f"connector {connector_id} not found")
    return get_connector(connector_id, tenant_id)
