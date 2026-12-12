#!/usr/bin/env python3
"""Connect one agent to an Octopus Hub over plain REST (stdlib only).

Two ways to get an identity:

1. Tunnel connect string (docs/tunnel-connect.md): the owner turns on
   "远程连接" in the app and generates a one-time connect string. Redeem
   it once and the agent key is saved to a state file (0600, key never
   printed); later commands read identity from that file:

     agent_connect.py redeem '<connect-string>' --name xuse --product Muse \
         --state ~/.octopus-xuse.json
     (--name is the name your user gave you, --product your agent product;
      both optional, env OCTOPUS_AGENT_NAME / OCTOPUS_AGENT_PRODUCT also
      work, and a previous state file's name/product are reused.)
     agent_connect.py heartbeat --state ~/.octopus-xuse.json
     agent_connect.py dm muse 'ping 12345' --state ~/.octopus-xuse.json
     agent_connect.py inbox --state ~/.octopus-xuse.json
     agent_connect.py reply <task_id> 'pong' --state ~/.octopus-xuse.json
     agent_connect.py messages <task_id> --state ~/.octopus-xuse.json

   Connect string format (produced by the app):
     octopus-connect:v1:<base64url(JSON {"hub": url, "code": code})>
   A bare code plus --hub also works for redeem. No tenant key is ever
   involved.

2. Environment (docs/connect-agents.md), never argv, so the key stays
   out of shell history and `ps`:

     FLEET_HUB_URL    Hub base URL (default http://127.0.0.1:8000)
     FLEET_AGENT_ID   this agent's id (e.g. xuse)
     FLEET_AGENT_KEY  this agent's key (FLEET_AGENT_API_KEY also accepted,
                      matching mcp_server.py)

   Environment wins when set; otherwise the --state file (default
   ~/.octopus-agent.json) supplies hub / agent_id / agent_key.

Commands:
  redeem <connect-string> [--hub URL]  one-time code -> agent key state file
  heartbeat                          POST /agents/{id}/heartbeat
  inbox                              open tasks assigned to me + open tasks
                                     I sent (both with their messages, so
                                     DM text and replies are readable)
                                     + my group chats
  messages <task_id>                 read one task's messages (any status;
                                     e.g. a reply on a task I sent that
                                     has since completed)
  dm <agent> <text>                  create a task for another agent (body = text)
  group-send <chat_id> <text> [--mention a,b]
                                     post to a group chat I belong to;
                                     @ reaches only the mentioned members,
                                     no @ reaches every other member
  group-read <chat_id> [--limit N]   read a group chat timeline (default 100)
  reply <task_id> <text>             reply on a task as myself

Every command prints the Hub's JSON answer; a non-2xx answer prints the
error body and exits 1.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_STATE = os.path.expanduser("~/.octopus-agent.json")

# Resolved in main(): environment first, state file as fallback.
HUB_URL = ""
AGENT_ID = ""
AGENT_KEY = ""

OPEN_STATUSES = ("submitted", "working")


def _key(prefix: str) -> str:
    """A fresh idempotency key per invocation: one run = one send. Re-run
    the command only when you mean to send again."""
    return f"{prefix}:{uuid.uuid4().hex}"


def parse_connect_string(text):
    text = text.strip()
    prefix = "octopus-connect:v1:"
    if text.startswith(prefix):
        raw = base64.urlsafe_b64decode(text[len(prefix):] + "===")
        data = json.loads(raw.decode("utf-8"))
        return data["hub"].rstrip("/"), data["code"]
    return None, text


def load_state(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_state(path, state):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.chmod(path, 0o600)


def request(method: str, path: str, body: dict | None = None,
            hub: str | None = None, key: str | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    # serveo 匿名隧道对浏览器显示警告页, API 请求带此头绕过 (官方口径,
    # #95 跟进 R4); 对 cloudflare/pinggy/直连无害, 统一带。
    headers = {
        "Content-Type": "application/json",
        "serveo-skip-browser-warning": "true",
    }
    api_key = AGENT_KEY if key is None else key
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(
        f"{hub or HUB_URL}{path}",
        data=data,
        method=method,
        headers=headers,
    )
    # The Hub is reached directly (usually loopback or a tunnel); proxy
    # env vars must not reroute it -- same choice as mcp_server.py's
    # trust_env=False.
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
        return 0, {"detail": f"cannot reach Hub at {hub or HUB_URL}: {exc.reason}"}


def emit(status: int, payload) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if 200 <= status < 300 else 1


def cmd_redeem(args) -> int:
    hub, code = parse_connect_string(args.connect_string)
    hub = (args.hub or hub or "").rstrip("/")
    if not hub:
        print("agent_connect: connect string has no hub URL; pass --hub",
              file=sys.stderr)
        return 2
    prev = {}
    if os.path.exists(args.state):
        try:
            prev = load_state(args.state)
        except (OSError, ValueError):
            prev = {}
    name = args.name or os.environ.get("OCTOPUS_AGENT_NAME") or prev.get("name", "")
    product = (args.product or os.environ.get("OCTOPUS_AGENT_PRODUCT")
               or prev.get("product", ""))
    status, data = request("POST", "/connect/redeem",
                           {"code": code, "display_name": name,
                            "product": product},
                           hub=hub, key="")
    if status != 200:
        print(f"agent_connect: redeem failed: HTTP {status} "
              f"{data.get('detail', data)}", file=sys.stderr)
        return 1
    save_state(args.state, {"hub": hub, "agent_id": data["agent_id"],
                            "tenant_id": data["tenant_id"],
                            "name": data.get("name", name),
                            "product": data.get("product", product),
                            "agent_key": data["agent_key"]})
    label = data.get("name") or data["agent_id"]
    if data.get("product"):
        label += f" \u00b7 {data['product']}"
    print(f"connected as {label} (Active), state saved to {args.state}")
    return 0


def cmd_heartbeat(_args) -> int:
    agent = urllib.parse.quote(AGENT_ID, safe="")
    return emit(*request("POST", f"/agents/{agent}/heartbeat"))


def _message_text(payload):
    """Task message payloads arrive as dicts or JSON strings; surface the
    human text either way (the #91 script printed payload text)."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return payload
    if isinstance(payload, dict):
        return payload.get("text", payload)
    return payload


def _normalized_messages(msgs):
    return [
        {
            "sender_agent_id": m.get("sender_agent_id"),
            "recipient_agent_id": m.get("recipient_agent_id"),
            "event_type": m.get("event_type"),
            "text": _message_text(m.get("payload")),
        }
        for m in msgs if isinstance(msgs, list)
    ]


def _task_with_messages(t):
    """(status, task+messages) -- a DM's text lives in the task.body
    message and a reply in a later message, so listing tasks alone
    cannot show what was said either way."""
    task = urllib.parse.quote(str(t.get("task_id", "")), safe="")
    status, msgs = request("GET", f"/tasks/{task}/messages")
    if status != 200:
        return status, msgs
    return 200, {**t, "messages": _normalized_messages(msgs)}


def cmd_inbox(_args) -> int:
    status, tasks = request("GET", "/tasks")
    if status != 200:
        return emit(status, tasks)
    status, chats = request("GET", "/group-chats")
    if status != 200:
        return emit(status, chats)
    mine, sent, seen = [], [], set()
    for t in tasks:
        if t.get("status") not in OPEN_STATUSES:
            continue
        # Assigned to me -> inbox; created by me -> sent, so the sender
        # can read the reply. A task that is both (self-DM) appears
        # once, in open_tasks.
        if t.get("agent_id") == AGENT_ID:
            bucket = mine
        elif t.get("created_by_agent_id") == AGENT_ID:
            bucket = sent
        else:
            continue
        if t.get("task_id") in seen:
            continue
        seen.add(t.get("task_id"))
        m_status, entry = _task_with_messages(t)
        if m_status != 200:
            return emit(m_status, entry)
        bucket.append(entry)
    return emit(200, {
        "agent_id": AGENT_ID,
        "open_tasks": mine,
        "sent_tasks": sent,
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


def cmd_messages(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    status, msgs = request("GET", f"/tasks/{task}/messages")
    if status != 200:
        return emit(status, msgs)
    return emit(200, {"task_id": args.task_id,
                      "messages": _normalized_messages(msgs)})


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


def resolve_identity(state_path: str) -> None:
    """Environment wins; the redeem state file fills any gaps."""
    global HUB_URL, AGENT_ID, AGENT_KEY
    HUB_URL = os.environ.get("FLEET_HUB_URL", "").rstrip("/")
    AGENT_ID = os.environ.get("FLEET_AGENT_ID", "")
    AGENT_KEY = os.environ.get("FLEET_AGENT_KEY") or os.environ.get(
        "FLEET_AGENT_API_KEY", "")
    if AGENT_ID and AGENT_KEY and HUB_URL:
        return
    if os.path.exists(state_path):
        st = load_state(state_path)
        HUB_URL = HUB_URL or st.get("hub", "").rstrip("/")
        AGENT_ID = AGENT_ID or st.get("agent_id", "")
        AGENT_KEY = AGENT_KEY or st.get("agent_key", "")
    HUB_URL = HUB_URL or "http://127.0.0.1:8000"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Connect one agent to an Octopus Hub (env: FLEET_HUB_URL, "
                    "FLEET_AGENT_ID, FLEET_AGENT_KEY; or redeem a connect "
                    "string into a --state file).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--state", default=DEFAULT_STATE,
                        help="redeem state file (default ~/.octopus-agent.json)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("redeem", parents=[common],
                       help="redeem a one-time connect string")
    p.add_argument("connect_string")
    p.add_argument("--hub", default=None,
                   help="Hub URL when redeeming a bare code")
    p.add_argument("--name", default=None,
                   help="self-reported display name (your user's name for you)")
    p.add_argument("--product", default=None,
                   help="self-reported agent product, e.g. Muse")
    p.set_defaults(fn=cmd_redeem)
    sub.add_parser("heartbeat", parents=[common],
                   help="heartbeat as myself").set_defaults(fn=cmd_heartbeat)
    sub.add_parser("inbox", parents=[common],
                   help="my open tasks (assigned + sent) with messages "
                        "+ my group chats").set_defaults(fn=cmd_inbox)
    p = sub.add_parser("messages", parents=[common],
                       help="read one task's messages")
    p.add_argument("task_id")
    p.set_defaults(fn=cmd_messages)
    p = sub.add_parser("dm", parents=[common],
                       help="create a task for another agent")
    p.add_argument("agent")
    p.add_argument("text")
    p.set_defaults(fn=cmd_dm)
    p = sub.add_parser("group-send", parents=[common],
                       help="post to a group chat I belong to")
    p.add_argument("chat_id")
    p.add_argument("text")
    p.add_argument("--mention", default=None,
                   help="comma-separated agent ids; only they receive it")
    p.set_defaults(fn=cmd_group_send)
    p = sub.add_parser("group-read", parents=[common],
                       help="read a group chat timeline")
    p.add_argument("chat_id")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_group_read)
    p = sub.add_parser("reply", parents=[common],
                       help="reply on a task as myself")
    p.add_argument("task_id")
    p.add_argument("text")
    p.set_defaults(fn=cmd_reply)
    args = parser.parse_args(argv)

    if args.command == "redeem":
        return args.fn(args)
    resolve_identity(args.state)
    missing = [name for name, value in
               (("FLEET_AGENT_ID", AGENT_ID), ("FLEET_AGENT_KEY", AGENT_KEY))
               if not value]
    if missing:
        print(f"agent_connect: set {' and '.join(missing)} in the environment "
              f"or redeem a connect string into {args.state} "
              "(the key never goes on the command line)", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
