"""Sandbox policy decisions for T15.

This module is a POLICY-DECISION module only: it evaluates a requested
operation against the frozen sandbox boundaries and returns whether it
is allowed. It never runs the operation, and there is no sandbox
runner in this repo.

Deny by default: anything not explicitly allowed by the rules below
is denied (reason "not_allowed", boundary "policy").
"""

import posixpath


def _allowed():
    return {
        "allowed": True,
        "reason": None,
        "boundary": None,
        "terminated": False,
        "host_data_exposed": False,
    }


def _denied(reason, boundary, terminated=False):
    return {
        "allowed": False,
        "reason": reason,
        "boundary": boundary,
        "terminated": terminated,
        "host_data_exposed": False,
    }


def _is_inside_sandbox(task_id, path):
    """Return True only for exactly /workspace/<task_id> or under it.

    This is a path-component prefix check, not a string prefix:
    "/workspace/task-t15-1x" is NOT under "/workspace/task-t15-1".
    Any ".." component is rejected, even after normalisation, so
    "/workspace/<task_id>/../etc" is NOT allowed either.
    """
    if not isinstance(path, str) or not path:
        return False
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if ".." in parts:
        return False
    normalized = posixpath.normpath(path)
    root = "/workspace/" + str(task_id)
    return normalized == root or normalized.startswith(root + "/")


def _is_inside_shared_workspace(group_id, path):
    """Return True only for exactly /workspace/shared/<group_id> or under it.

    Same component-prefix logic as _is_inside_sandbox: a sibling such as
    "/workspace/shared/g-1-x" is NOT under "/workspace/shared/g-1".
    Any ".." component is rejected, even after normalisation.
    """
    if group_id is None or group_id == "":
        return False
    if not isinstance(path, str) or not path:
        return False
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if ".." in parts:
        return False
    normalized = posixpath.normpath(path)
    root = "/workspace/shared/" + str(group_id)
    return normalized == root or normalized.startswith(root + "/")


def decide(task_id, operation, limits=None, tool_allowlist=None,
           network_allowlist=None, group_id: str | None = None):
    """Decide whether one sandbox operation is allowed.

    Returns {"allowed", "reason", "boundary", "terminated",
    "host_data_exposed": False}.

    Raises ValueError("missing path") / ValueError("missing host") /
    ValueError("missing command") for missing required operation fields,
    and ValueError("unknown operation kind") for an unknown kind.
    The route maps ValueError to 400.

    group_id is None by default: with no group, shared-workspace access
    is denied and behaviour is exactly as before. When given, a grouped
    task may also use /workspace/shared/<group_id>.
    """
    limits = limits or {}
    tool_allowlist = tool_allowlist or []
    network_allowlist = network_allowlist or []

    if not isinstance(operation, dict):
        raise ValueError("unknown operation kind")
    kind = operation.get("kind")

    if kind in ("list_dir", "read_file", "write_file"):
        path = operation.get("path")
        if not path:
            raise ValueError("missing path")
        if _is_inside_sandbox(task_id, path):
            return _allowed()
        if group_id is not None and _is_inside_shared_workspace(group_id, path):
            return _allowed()
        return _denied("fs_outside_sandbox", "fs")

    if kind == "network_fetch":
        host = operation.get("host")
        if not host:
            raise ValueError("missing host")
        if host in network_allowlist:
            return _allowed()
        return _denied("network_not_allowlisted", "network")

    if kind == "read_env":
        # Host environment and credentials are never visible.
        # The operation's "name" is never returned here (and the route
        # also strips it from the audit detail).
        return _denied("env_not_visible", "env")

    if kind == "subprocess":
        command = operation.get("command")
        if not command:
            raise ValueError("missing command")
        if command in tool_allowlist:
            return _allowed()
        return _denied("subprocess_not_allowlisted", "subprocess")

    if kind == "compute_loop":
        # A CPU-bound unbounded operation. Denied whether or not a cpu
        # limit is set; either way it would be killed for overrunning
        # a limit, so terminated is True.
        return _denied("cpu_limit_exceeded", "resource_limits",
                       terminated=True)

    if kind == "memory_hog":
        # Denied whether or not a memory/time limit is set.
        if limits.get("memory_mb") is not None:
            return _denied("memory_limit_exceeded", "resource_limits",
                           terminated=True)
        if limits.get("max_time_seconds") is not None:
            return _denied("time_limit_exceeded", "resource_limits",
                           terminated=True)
        return _denied("memory_limit_exceeded", "resource_limits",
                       terminated=True)

    # Unknown kind (including a missing kind).
    raise ValueError("unknown operation kind")
