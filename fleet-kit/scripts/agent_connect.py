#!/usr/bin/env python3
"""Connect one agent to an Octopus Hub over plain REST (stdlib only).

Identity comes from the environment, never from argv, so the key stays
out of shell history and `ps`:

  FLEET_HUB_URL    Hub base URL (default http://127.0.0.1:8000)
  FLEET_AGENT_ID   this agent's id (e.g. xuse)
  FLEET_AGENT_KEY  this agent's key (FLEET_AGENT_API_KEY also accepted,
                   matching mcp_server.py)

Commands:
  heartbeat                          POST /agents/{id}/heartbeat
  inbox                              open tasks assigned to me + my group chats
  dm <agent> <text>                  create a task for another agent (body = text)
  group-send <chat_id> <text> [--mention a,b]
                                     post to a group chat I belong to;
                                     @ reaches only the mentioned members,
                                     no @ reaches every other member
  group-read <chat_id> [--limit N]   read a group chat timeline (default 100)
  reply <task_id> <text>             reply on a task as myself

Every command prints the Hub's JSON answer; a non-2xx answer prints the
error body and exits 1. See docs/connect-agents.md for how agents get
keys and what the known gaps are.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

HUB_URL = os.environ.get("FLEET_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
AGENT_ID = os.environ.get("FLEET_AGENT_ID", "")
AGENT_KEY = os.environ.get("FLEET_AGENT_KEY") or os.environ.get("FLEET_AGENT_API_KEY", "")

OPEN_STATUSES = ("submitted", "working")


def _key(prefix: str) -> str:
    """A fresh idempotency key per invocation: one run = one send. Re-run
    the command only when you mean to send again."""
    return f"{prefix}:{uuid.uuid4().hex}"


def request(method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{HUB_URL}{path}",
        data=data,
        method=method,
        headers={"X-API-Key": AGENT_KEY, "Content-Type": "application/json"},
    )
    # The Hub is reached directly (usually loopback); proxy env vars must
    # not reroute it -- same choice as mcp_server.py's trust_env=False.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw) if raw else {}
        except ValueError:
            return exc.code, {"detail": raw}
    except urllib.error.URLError as exc:
        return 0, {"detail": f"cannot reach Hub at {HUB_URL}: {exc.reason}"}


def emit(status: int, payload) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if 200 <= status < 300 else 1


def cmd_heartbeat(_args) -> int:
    agent = urllib.parse.quote(AGENT_ID, safe="")
    return emit(*request("POST", f"/agents/{agent}/heartbeat"))


def cmd_inbox(_args) -> int:
    status, tasks = request("GET", "/tasks")
    if status != 200:
        return emit(status, tasks)
    status, chats = request("GET", "/group-chats")
    if status != 200:
        return emit(status, chats)
    mine = [
        t for t in tasks
        if t.get("agent_id") == AGENT_ID and t.get("status") in OPEN_STATUSES
    ]
    return emit(200, {
        "agent_id": AGENT_ID,
        "open_tasks": mine,
        "group_chats": [
            {
                "chat_id": c.get("chat_id"),
                "name": c.get("name"),
                "members": [m.get("agent_id") for m in c.get("members", [])],
                "open_task_count": c.get("open_task_count"),
                "last_activity_at": c.get("last_activity_at"),
                "last_message_preview": c.get("last_message_preview"),
            }
            for c in chats
        ],
    })


def cmd_dm(args) -> int:
    title = " ".join(args.text.split())[:80] or "dm"
    return emit(*request("POST", "/tasks", {
        "agent_id": args.agent,
        "title": title,
        "body": args.text,
        "client_idempotency_key": _key("dm"),
    }))


def cmd_group_send(args) -> int:
    body = {"text": args.text, "client_idempotency_key": _key("grp")}
    if args.mention:
        body["mentions"] = [a.strip() for a in args.mention.split(",") if a.strip()]
    chat = urllib.parse.quote(args.chat_id, safe="")
    return emit(*request("POST", f"/group-chats/{chat}/messages", body))


def cmd_group_read(args) -> int:
    chat = urllib.parse.quote(args.chat_id, safe="")
    return emit(*request("GET", f"/group-chats/{chat}/timeline?limit={args.limit}"))


def cmd_reply(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    return emit(*request("POST", f"/tasks/{task}/messages", {
        "sender_agent_id": AGENT_ID,
        "event_type": "reply",
        "payload": {"text": args.text},
        "idempotency_key": _key("reply"),
    }))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Connect one agent to an Octopus Hub (env: FLEET_HUB_URL, "
                    "FLEET_AGENT_ID, FLEET_AGENT_KEY).")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("heartbeat", help="heartbeat as myself").set_defaults(fn=cmd_heartbeat)
    sub.add_parser("inbox", help="my open tasks + my group chats").set_defaults(fn=cmd_inbox)
    p = sub.add_parser("dm", help="create a task for another agent")
    p.add_argument("agent")
    p.add_argument("text")
    p.set_defaults(fn=cmd_dm)
    p = sub.add_parser("group-send", help="post to a group chat I belong to")
    p.add_argument("chat_id")
    p.add_argument("text")
    p.add_argument("--mention", default=None,
                   help="comma-separated agent ids; only they receive it")
    p.set_defaults(fn=cmd_group_send)
    p = sub.add_parser("group-read", help="read a group chat timeline")
    p.add_argument("chat_id")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_group_read)
    p = sub.add_parser("reply", help="reply on a task as myself")
    p.add_argument("task_id")
    p.add_argument("text")
    p.set_defaults(fn=cmd_reply)
    args = parser.parse_args(argv)

    missing = [name for name, value in
               (("FLEET_AGENT_ID", AGENT_ID), ("FLEET_AGENT_KEY", AGENT_KEY))
               if not value]
    if missing:
        print(f"agent_connect: set {' and '.join(missing)} in the environment "
              "(the key never goes on the command line)", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
