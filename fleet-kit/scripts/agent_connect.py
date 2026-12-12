#!/usr/bin/env python3
"""Connect an external agent to an Octopus Hub through a tunnel.

The owner turns on "远程连接" in the app and generates a one-time connect
string. The agent redeems it once and gets its own agent key; after that
it talks to the Hub with that key (heartbeat / DM / inbox). No tenant key
is ever involved. See docs/tunnel-connect.md.

Usage:
  agent_connect.py redeem '<connect-string>' --state ~/.octopus-xuse.json
  agent_connect.py heartbeat --state ~/.octopus-xuse.json
  agent_connect.py dm muse 'ping 12345' --state ~/.octopus-xuse.json
  agent_connect.py inbox --state ~/.octopus-xuse.json
  agent_connect.py reply <task_id> 'pong' --state ~/.octopus-xuse.json

The state file holds the agent key: it is written 0600 and the key is
never printed. Connect string format (produced by the app):
  octopus-connect:v1:<base64url(JSON {"hub": url, "code": code})>
A bare code plus --hub also works for redeem.
"""
import argparse
import base64
import json
import os
import sys
import urllib.request
import uuid


def parse_connect_string(text):
    text = text.strip()
    prefix = "octopus-connect:v1:"
    if text.startswith(prefix):
        raw = base64.urlsafe_b64decode(text[len(prefix):] + "===")
        data = json.loads(raw.decode("utf-8"))
        return data["hub"].rstrip("/"), data["code"]
    return None, text


def call(hub, method, path, key=None, body=None):
    req = urllib.request.Request(
        hub + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json",
                 **({"X-API-Key": key} if key else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def load_state(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_state(path, state):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.chmod(path, 0o600)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["redeem", "heartbeat", "dm", "inbox", "reply"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--state", default=os.path.expanduser("~/.octopus-agent.json"))
    ap.add_argument("--hub", default=None)
    a = ap.parse_args()

    if a.cmd == "redeem":
        hub, code = parse_connect_string(a.args[0])
        hub = (a.hub or hub or "").rstrip("/")
        if not hub:
            sys.exit("connect string has no hub URL; pass --hub")
        status, data = call(hub, "POST", "/connect/redeem", body={"code": code})
        if status != 200:
            sys.exit(f"redeem failed: HTTP {status} {data.get('detail', data)}")
        save_state(a.state, {"hub": hub, "agent_id": data["agent_id"],
                             "tenant_id": data["tenant_id"],
                             "agent_key": data["agent_key"]})
        print(f"connected as {data['agent_id']} (Active), state saved to {a.state}")
        return

    st = load_state(a.state)
    hub, key, me = st["hub"], st["agent_key"], st["agent_id"]

    if a.cmd == "heartbeat":
        status, data = call(hub, "POST", f"/agents/{me}/heartbeat", key, {})
        print(f"heartbeat HTTP {status}: {data.get('presence', data)}")
    elif a.cmd == "dm":
        to, text = a.args[0], " ".join(a.args[1:])
        status, task = call(hub, "POST", "/tasks", key, {
            "agent_id": to, "title": text[:80],
            "client_idempotency_key": uuid.uuid4().hex})
        if status != 200:
            sys.exit(f"dm task failed: HTTP {status} {task}")
        status, msg = call(hub, "POST", f"/tasks/{task['task_id']}/messages", key, {
            "sender_agent_id": me, "recipient_agent_id": to,
            "event_type": "task.message",
            "payload": {"text": text},
            "idempotency_key": uuid.uuid4().hex})
        print(f"dm to {to}: task {task['task_id']} message HTTP {status}")
    elif a.cmd == "inbox":
        status, tasks = call(hub, "GET", "/tasks", key)
        mine = [t for t in tasks if t.get("agent_id") == me] \
            if isinstance(tasks, list) else []
        for t in mine:
            print(t["task_id"], t["status"], t["title"])
            s2, msgs = call(hub, "GET", f"/tasks/{t['task_id']}/messages", key)
            for m in msgs if isinstance(msgs, list) else []:
                payload = m.get("payload") or {}
                if isinstance(payload, str):
                    try:
                        payload = json.loads(payload)
                    except ValueError:
                        payload = {"text": payload}
                print("  ", m.get("sender_agent_id"), "->",
                      m.get("recipient_agent_id"), payload.get("text", payload))
    elif a.cmd == "reply":
        task_id, text = a.args[0], " ".join(a.args[1:])
        status, msg = call(hub, "POST", f"/tasks/{task_id}/messages", key, {
            "sender_agent_id": me, "event_type": "task.message",
            "payload": {"text": text},
            "idempotency_key": uuid.uuid4().hex})
        print(f"reply HTTP {status}")


if __name__ == "__main__":
    main()
