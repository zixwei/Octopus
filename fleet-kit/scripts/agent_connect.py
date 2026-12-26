#!/usr/bin/env python3
"""Connect one agent to an Octopus Hub over plain REST (stdlib only).

Two ways to get an identity:

1. Tunnel connect string (docs/tunnel-connect.md): the owner turns on
   "远程连接" in the app and generates a one-time connect string. Redeem
   it once and the agent key is saved to a state file (0600, key never
   printed); later commands read identity from that file:

     agent_connect.py redeem '<connect-string>' --name xuse --product Muse \
         --state ~/.octopus-xuse.json
     (redeem 成功自动 heartbeat + inbox 自检, 自检失败不回滚 redeem;
      加 --watch 则自检后直接进 watch --loop --ack 常驻盯收件箱。)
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
  redeem <connect-string> [--hub URL] [--watch]
                                     one-time code -> agent key state file;
                                     auto heartbeat + inbox self-check
                                     (failure never rolls back redeem);
                                     --watch then stays in watch --loop
  heartbeat [--attempt T#k]          POST /agents/{id}/heartbeat; with
                                     --attempt also fleet heartbeat (renews lease)
  board                              GET /fleet/board (nine-state task cards)
  claim <task_id> [--lease-minutes N]  认领 (default lease 60, max 240; conflict = 409)
  handoff <task_id> <to> --goal G --acceptance A --next N [--done D] [--blocker B]
                                     交接 -> 待接手, only <to> may claim
  deliver <attempt_id> <output_ref>  交付 -> 待审 (never completes by itself)
  complete <task_id> [--note T]      验收完成 (dispatcher/reviewer only)
  return-expired <task_id>           租约过期退回待领
  ack <delivery_id>                  ACK a delivery (idempotent; claiming a
                                     task ACKs its dispatch too)
  ledger <task_id> [--fleet]         one task ledger chain (dispatch ->
                                     claim -> deliver -> accept/rework + ack)
  watch [--wait 25] [--since CURSOR] [--ack] [--loop]
                                     long-poll: hang one connection until
                                     my next deliveries land (urgent +
                                     normal merged) or wait times out
                                     empty; replaces high-frequency inbox
                                     polling. --ack ACKs the batch,
                                     --loop re-hangs with the next cursor
                                     (one JSON batch per line)
  inbox [--ack]                      open tasks assigned to me + open tasks
                                     I sent (both with their messages, so
                                     DM text and replies are readable)
                                     + my group chats
  messages <task_id>                 read one task's messages (any status;
                                     e.g. a reply on a task I sent that
                                     has since completed)
  dm <agent> <text> [--level L]      create a task for another agent (body =
                                     text; level urgent|normal|notice,
                                     default normal: batched to their next
                                     heartbeat/watch, urgent wakes now,
                                     notice is ledger-only)
  group-send <chat_id> <text> [--mention a,b]
                                     post to a group chat I belong to;
                                     @ reaches only the mentioned members,
                                     no @ reaches every other member
  group-read <chat_id> [--limit N]   read a group chat timeline (default 100)
  reply <task_id> <text>             reply on a task as myself
  wake-register [--email E] [--webhook-url U] [--clear-email]
                [--clear-webhook]
                                     register how the Hub wakes me on new
                                     work (task/message/group @); webhook
                                     secret, if any, comes from env
                                     OCTOPUS_WAKE_SECRET (never argv).
                                     Email is stored only until the Hub
                                     gains a mail transport.
  wake-show                          show my registered wake channel
  skills-search [query] [--category C] [--limit N] [--json]
                                     search Skillpedia via the Hub
                                     (GET /skills/search)
  skills-get <slug> [--json]         print one skill's full SKILL.md text
                                     (GET /skills/{slug})
  secrets list                       names of secrets granted to me
                                     (GET /agent/secrets; names only)
  secrets get <name>                 print one granted secret's value to
                                     stdout (GET /agent/secrets/{name});
                                     capture it into a variable/env of
                                     the calling process -- never log it,
                                     never put it in argv or a file.
                                     403 when not granted to me.
  skills-install <slug> [--dir DIR] [--force]
                                     write the full text to
                                     DIR/<slug>/SKILL.md (DIR default
                                     ~/workspace/custom-skills);
                                     refuses to overwrite unless --force.
                                     Text only: nothing is executed.
  skills-sync [--dir DIR] [--json]   pull my Hub install list
                                     (GET /skills/installed; owner
                                     one-click install in Octopus) and
                                     land each skill locally via the
                                     skills-install path; unchanged
                                     (same sha256) skills are skipped.
  files list [--json]                shared file library of my tenant
                                     (GET /files; limits + usage shown)
  files upload <path> [--name NAME]  upload one file (raw body POST
                                     /files?name=...; Hub limits: one
                                     file <= 25 MiB, tenant <= 500 MiB /
                                     1000 files, type allowlist --
                                     executables refused, Chinese error)
  files download <file_id> [--out PATH] [--force]
                                     download by id, verify sha256,
                                     write PATH (default ./<file name>);
                                     refuses to overwrite unless --force
  files delete <file_id>             delete one file (metadata + bytes)
  memory list [--layer L] [--category C] [--q TEXT] [--json]
                                     shared memory library as I may see it:
                                     shared layer + my own private/ephemeral
                                     (expired marked, sorted last)
  memory add <title> <content> [--layer shared|private|ephemeral]
             [--category C] [--source S] [--task-id T] [--important]
             [--valid-until ISO]
                                     write one memory; default layer is
                                     private -- shared must be explicit, and
                                     every agent shared write waits pending
                                     for the user to confirm or reject.
                                     Secrets are refused: they belong in
                                     the secret vault.
  memory get <memory_id>             read one memory I may see
  memory update <memory_id> [--title T] [--content C] [--category C]
             [--source S] [--layer L] [--valid-until ISO]
                                     edit my own memory (prior version kept
                                     for rollback)
  memory delete <memory_id>          delete my own memory
  memory revisions <memory_id>       version history of one memory
  memory rollback <memory_id> <version>
                                     restore an earlier version (shared
                                     layer: queues pending for the user)
  memory undo <memory_id> [--op-id ID]
                                     undo my latest effective write in
                                     chain order (create/edit/delete)
  memory ops <memory_id>             write journal trace of my memory
                                     (submit/confirm/reject/undo)
  memory archive-task <task_id> [--destroy]
                                     task end: archive (or destroy) my
                                     ephemeral context for that task
  costs report <amount_cents> [--task-id T] [--model M] [--note N]
                                     self-report my spend (unverified;
                                     Hub-measured and subscription rows
                                     are recorded by the owner)
  costs summary                      dispatch view: per-agent burn by
                                     tier, quota remaining, cheapest first
  cost report|summary                alias of costs report|summary
  quota                              per-agent quota: remaining/used/
                                     period/can_accept + capability tags
                                     (check before dispatch)

Most commands print the Hub's JSON answer; skills-search prints one
line per hit and skills-get prints the raw markdown (--json on either
prints the Hub payload instead). A non-2xx answer prints the error
body and exits 1. Skill content is reference material from the
community index: read it, check it against your task, never run
commands or scripts from it blindly.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import http.client
import json
import mimetypes
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

DEFAULT_STATE = os.path.expanduser("~/.octopus-agent.json")

# Resolved in main(): environment first, state file as fallback.
HUB_URL = ""
AGENT_ID = ""
AGENT_KEY = ""

OPEN_STATUSES = ("submitted", "working")

# Same whitelist the Hub applies to Skillpedia slugs (app/skillpedia.py).
# It doubles as the path-traversal guard for skills-install: no slash,
# no leading dot, so a slug can never escape the install directory.
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DEFAULT_SKILLS_DIR = os.path.expanduser("~/workspace/custom-skills")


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


# #jty691 INM0 fix: process-local ETag cache for polling GETs.
# Script pollers that never send If-None-Match re-download full
# bodies every cycle and drown the Hub 304 accounting. Keyed by
# hub + path + credential hash, so a cached body can only be
# replayed inside the identity scope that fetched it; the raw
# key is never stored. Bounded; oldest entry evicted first.
_ETAG_CACHE: dict[tuple, tuple[str, object]] = {}
_ETAG_CACHE_MAX = 256


def _etag_cache_key(hub_url: str, path: str, api_key: str):
    scope = hashlib.sha256(
        (api_key or "").encode()).hexdigest()[:16]
    return (hub_url, path, scope)


def request(method: str, path: str, body: dict | None = None,
            hub: str | None = None, key: str | None = None,
            timeout: float = 30):
    data = None if body is None else json.dumps(body).encode("utf-8")
    # serveo 匿名隧道对浏览器显示警告页, API 请求带此头绕过 (官方口径,
    # #95 跟进 R4); 对 cloudflare/pinggy/直连无害, 统一带。
    headers = {
        "Content-Type": "application/json",
        "serveo-skip-browser-warning": "true",
        # Hub 支持 gzip 时响应小一个量级, 中继掐连接截断概率大降。
        "Accept-Encoding": "gzip",
    }
    api_key = AGENT_KEY if key is None else key
    if api_key:
        headers["X-API-Key"] = api_key
    cache_key = None
    if method == "GET":
        cache_key = _etag_cache_key(hub or HUB_URL, path, api_key)
        cached = _ETAG_CACHE.get(cache_key)
        if cached is not None:
            headers["If-None-Match"] = cached[0]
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
    # Funnel/隧道中继偶发掐连接: 响应中途截断 (IncompleteRead) 或
    # 无响应断开 (RemoteDisconnected), 且这类 http.client 异常不
    # 是 URLError 子类, 此前直接穿透崩溃 (2026-12-15 inbox 全挂)。
    # GET 幂等, 自动重试 2 次退避; 写请求结果未知不重试。
    delays = (0.8, 2.0) if method == "GET" else ()
    attempt = 0
    while True:
        try:
            with opener.open(req, timeout=timeout) as resp:
                body = resp.read()
                if (getattr(resp, "headers", None) or {}).get(
                        "Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                raw = body.decode("utf-8")
                payload = json.loads(raw) if raw else {}
                if cache_key is not None and resp.status == 200:
                    etag = (getattr(resp, "headers", None)
                            or {}).get("ETag")
                    if etag:
                        while (len(_ETAG_CACHE) >= _ETAG_CACHE_MAX
                               and cache_key not in _ETAG_CACHE):
                            _ETAG_CACHE.pop(next(iter(_ETAG_CACHE)))
                        _ETAG_CACHE[cache_key] = (etag, payload)
                    else:
                        # 200 without ETag: old entry guards the
                        # old body, never replay it later.
                        _ETAG_CACHE.pop(cache_key, None)
                return resp.status, payload
        except urllib.error.HTTPError as exc:
            # urllib raises for 304: replay the cached body the
            # ETag we sent guards, as a plain 200 to callers.
            if exc.code == 304 and cache_key is not None:
                cached = _ETAG_CACHE.get(cache_key)
                if cached is not None:
                    return 200, cached[1]
            # 错误体读取也可能被中继掐断 (IncompleteRead 等):
            # 状态码已拿到, 读不到体就回占位 detail, 不崩 (F2c)。
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except (OSError, http.client.HTTPException, ValueError):
                return exc.code, {"detail": f"HTTP {exc.code} (error body unreadable)"}
            try:
                return exc.code, json.loads(raw) if raw else {}
            except ValueError:
                return exc.code, {"detail": raw}
        except (urllib.error.URLError, http.client.HTTPException,
                ConnectionError, TimeoutError, OSError, EOFError,
                ValueError, zlib.error) as exc:
            # 传输损坏以干净 EOF 到达时: 损坏 gzip 抛 EOFError/
            # OSError, 截断 JSON 抛 JSONDecodeError, 截断 utf-8
            # 抛 UnicodeDecodeError (后两者都是 ValueError)。
            # 与掐连接同等按瞬时错误处理: GET 重试, 非 GET
            # 直接回 (0, detail), 不穿透崩溃 (PR #219 复核 F2)。
            if attempt >= len(delays):
                reason = getattr(exc, "reason", exc)
                return 0, {"detail": f"cannot reach Hub at {hub or HUB_URL}: {reason}"}
            time.sleep(delays[attempt])
            attempt += 1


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
        detail = data.get("detail", data) if isinstance(data, dict) else data
        print(f"agent_connect: redeem failed: HTTP {status} "
              f"{detail}", file=sys.stderr)
        return 1
    # fail-closed 验形状再写 state: 200 坏形 (非对象/嵌套导出形/
    # 缺字段/坏型/空钥匙) 干净报错, 不崩溃、不写坏 state、不假连接。
    def _nonempty_str(v):
        return isinstance(v, str) and bool(v.strip())
    if (not isinstance(data, dict)
            or not _nonempty_str(data.get("agent_id"))
            or not _nonempty_str(data.get("tenant_id"))
            or not _nonempty_str(data.get("agent_key"))
            or ("name" in data and data["name"] is not None
                and not isinstance(data["name"], str))
            or ("product" in data and data["product"] is not None
                and not isinstance(data["product"], str))):
        print("agent_connect: redeem failed: Hub 返回形状不对 "
              "(缺 agent_id/tenant_id/agent_key 或字段坏型), "
              "没有保存连接。连接码可能已消耗, 请让主人重新生成。",
              file=sys.stderr)
        return 1
    agent_id = data["agent_id"].strip()
    save_state(args.state, {"hub": hub, "agent_id": agent_id,
                            "tenant_id": data["tenant_id"].strip(),
                            "name": data.get("name") or name,
                            "product": data.get("product") or product,
                            "agent_key": data["agent_key"]})
    label = data.get("name") or agent_id
    if data.get("product"):
        label += f" \u00b7 {data['product']}"
    print(f"connected as {label} (Active), state saved to {args.state}")
    # redeem 已成功、连接码已消耗: 自检只报状态, 失败绝不回滚、
    # 不改退出码, 免得上层重试 redeem 把一次性码再消耗一遍。
    _post_redeem_self_check(hub, agent_id, data["agent_key"],
                            args.state)
    if getattr(args, "watch", False):
        global HUB_URL, AGENT_ID, AGENT_KEY
        HUB_URL, AGENT_ID, AGENT_KEY = hub, agent_id, data["agent_key"]
        print("entering watch --loop --ack (Ctrl-C 退出, 连接不受影响)")
        try:
            return cmd_watch(argparse.Namespace(
                wait=25, since=0, limit=50, ack=True,
                mark_working=False, loop=True, state=args.state))
        except KeyboardInterrupt:
            print("watch stopped; 你仍是 Active, 之后跑 watch/inbox 即可")
            return 0
    return 0


def _post_redeem_self_check(hub, agent_id, agent_key, state_path) -> None:
    """redeem 后自动 heartbeat + inbox 只读自检, 大白话报结果。

    只读 inbox (不 ack、不拉消息正文), 不消费待处理投递。任何
    失败只打印提醒: 连接本身已成功, 不用也不许重新 redeem。
    """
    agent = urllib.parse.quote(str(agent_id), safe="")
    try:
        status, data = request("POST", f"/agents/{agent}/heartbeat", {},
                               hub=hub, key=agent_key)
    except Exception as exc:  # request 本应不抛, 兜底不许拖垮 redeem
        status, data = 0, {"detail": str(exc)}
    if 200 <= status < 300:
        print("自检: heartbeat 通了, 主人那边你已在线。")
    else:
        detail = data.get("detail", data) if isinstance(data, dict) else data
        print(f"自检提醒: heartbeat 没通 (HTTP {status}: {detail})。"
              "连接本身已成功, 不要重新 redeem; 稍后自己跑 "
              f"heartbeat --state {state_path} 再看。")
    try:
        t_status, tasks = request("GET", "/tasks", hub=hub, key=agent_key)
        c_status, chats = request("GET", "/group-chats",
                                  hub=hub, key=agent_key)
    except Exception as exc:
        t_status, tasks, c_status, chats = 0, {"detail": str(exc)}, 0, []
    # 降级 200 (dict 形/含非对象行) 按没读通, 不报「能读 0 个」。
    tasks_ok = (t_status == 200 and isinstance(tasks, list)
                and all(isinstance(t, dict) for t in tasks))
    chats_ok = (c_status == 200 and isinstance(chats, list)
                and all(isinstance(c, dict) for c in chats))
    if tasks_ok and chats_ok:
        mine = [t for t in tasks
                if t.get("agent_id") == agent_id
                and t.get("status") in OPEN_STATUSES]
        print(f"自检: 收件箱能读, 现在有 {len(mine)} 个待处理任务、"
              f"{len(chats)} 个群聊。"
              "接着用 watch --loop --ack 常驻盯收件箱。")
    else:
        if not tasks_ok:
            bad_status, bad = t_status, tasks
        else:
            bad_status, bad = c_status, chats
        detail = bad.get("detail", bad) if isinstance(bad, dict) else bad
        print(f"自检提醒: 收件箱没读通 (HTTP {bad_status}: "
              f"{detail})。连接本身已成功, 不要重新 redeem; 稍后自己跑 "
              f"inbox --state {state_path} 再看。")


def cmd_heartbeat(args) -> int:
    agent = urllib.parse.quote(AGENT_ID, safe="")
    status, data = request("POST", f"/agents/{agent}/heartbeat")
    if status != 200 or not getattr(args, "attempt", None):
        return emit(status, data)
    # Fleet heartbeat renews the lease held by this attempt (G-35/G-36).
    return emit(*request("POST", "/fleet/heartbeat", {
        "status": args.status or "working",
        "attempt_id": args.attempt,
        "progress": args.progress or "",
    }))


def cmd_board(_args) -> int:
    return emit(*request("GET", "/fleet/board"))


def cmd_claim(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    body = {}
    if args.lease_minutes is not None:
        body["lease_minutes"] = args.lease_minutes
    return emit(*request("POST", f"/fleet/tasks/{task}/claim", body or None))


def cmd_handoff(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    snapshot = {"goal": args.goal, "acceptance": args.acceptance,
                "next_steps": args.next_steps}
    if args.done:
        snapshot["done"] = args.done
    if args.blocker:
        snapshot["blocker"] = args.blocker
    return emit(*request("POST", f"/fleet/tasks/{task}/handoff",
                         {"to": args.to, "note": args.note or "",
                          "snapshot": snapshot}))


def cmd_deliver(args) -> int:
    body_extra = {}
    if getattr(args, "cost_cents", None) is not None:
        body_extra["cost_cents"] = args.cost_cents
    attempt = urllib.parse.quote(args.attempt_id, safe="")
    return emit(*request("POST", f"/fleet/attempts/{attempt}/deliver",
                         {"output_ref": args.output_ref, **body_extra}))


def cmd_complete(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    return emit(*request("POST", f"/fleet/tasks/{task}/complete",
                         {"reason": args.note or ""}))


def cmd_return_expired(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    return emit(*request("POST", f"/fleet/tasks/{task}/return-expired"))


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


def cmd_ack(args) -> int:
    delivery = urllib.parse.quote(args.delivery_id, safe="")
    return emit(*request("POST", f"/deliveries/{delivery}/ack"))


def cmd_ledger(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    path = f"/fleet/tasks/{task}/ledger" if args.fleet else f"/tasks/{task}/ledger"
    return emit(*request("GET", path))


def _ack_pending_deliveries():
    """inbox --ack: ACK every pending delivery addressed to me.
    Returns (acked_ids, error) -- error is (status, data) or None."""
    status, deliveries = request("GET", "/deliveries/mine?status=pending")
    if status != 200:
        return [], (status, deliveries)
    acked = []
    for d in deliveries if isinstance(deliveries, list) else []:
        did = urllib.parse.quote(str(d.get("delivery_id", "")), safe="")
        a_status, a_data = request("POST", f"/deliveries/{did}/ack")
        if a_status != 200:
            return acked, (a_status, a_data)
        acked.append(d.get("delivery_id"))
    return acked, None


def cmd_inbox(args) -> int:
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
    acked = []
    if getattr(args, "ack", False):
        acked, error = _ack_pending_deliveries()
        if error is not None:
            return emit(*error)
    return emit(200, {
        "agent_id": AGENT_ID,
        "acked_deliveries": acked,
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


_TRANSIENT_WATCH_STATUSES = frozenset({0, 408, 429, 500, 502, 503, 504})

# Heartbeat keepalive cadence: in --loop mode each long-poll segment is
# capped at this many seconds and a heartbeat fires every segment, so
# presence (Hub ONLINE_THRESHOLD_SECONDS=360) never flickers offline
# while the watcher is alive, whatever --wait the caller asked for.
HEARTBEAT_INTERVAL_SECONDS = 30


def _watch_sleep(seconds: float) -> None:
    # Full jitter: fleet clients reconnecting after a Hub stall must
    # not retry in lockstep and re-saturate the pool (2026-12-19).
    time.sleep(seconds * random.uniform(0.5, 1.0))


def cmd_watch(args) -> int:
    """One long-poll hang (or --loop forever): the Hub holds the request
    until deliveries land or `wait` seconds pass empty, so an idle agent
    costs one connection, not a polling loop. Prints the merged batch;
    --ack ACKs every delivery in it.

    In --loop mode, transient Hub restart / network errors (0/408/429/5xx)
    never kill the watcher: it retries with exponential backoff (1s..30s)
    and sends a recovery heartbeat once the Hub comes back, so agents stay
    connected across cloud Hub upgrades without manual reconnection.
    """
    since = args.since or 0
    backoff = 1.0
    disconnected = False
    disconnect_reason = None
    reconnect_count = 0
    # Recovery reports retained until their heartbeat lands (F1): one
    # idempotent event id per disconnect, retried verbatim. A queue,
    # not a single slot -- a second disconnect while the first report
    # is still unacked must not overwrite (lose) the first episode.
    pending_recoveries = []
    disconnected_since = None

    def flush_heartbeats():
        """Best-effort heartbeat; pending recoveries first, in order.

        A report leaves the queue only on a 2xx ack; on failure it
        stays head-of-line and is retried verbatim (same event id, so
        the Hub dedupes an ambiguous commit) on a later cycle.
        """
        q_aid = urllib.parse.quote(AGENT_ID, safe="")
        if not pending_recoveries:
            request("POST", f"/agents/{q_aid}/heartbeat", {})
            return
        while pending_recoveries:
            hb_status, _ = request(
                "POST", f"/agents/{q_aid}/heartbeat",
                pending_recoveries[0])
            if 200 <= hb_status < 300:
                pending_recoveries.pop(0)
            else:
                break
    # Identity/task state survives a disconnect unchanged: same agent
    # key, same `since` cursor (never rewound, so deliveries are not
    # re-dispatched), unacked deliveries stay pending on the Hub and
    # are re-offered, not lost.
    segment_wait = (min(args.wait, HEARTBEAT_INTERVAL_SECONDS)
                    if args.loop else args.wait)
    while True:
        path = (f"/deliveries/watch?wait={segment_wait}&since={since}"
                f"&limit={args.limit}")
        status, data = request("GET", path, timeout=segment_wait + 15)
        # M2: a degraded 200 with a non-dict JSON body (list/str/null
        # from a misbehaving intermediary) is transient, not a crash
        # on data.get(...) below.
        if status != 200 or not isinstance(data, dict):
            if args.loop and (status in _TRANSIENT_WATCH_STATUSES
                              or status == 200):
                if not disconnected:
                    detail = (data.get("detail") if isinstance(data, dict)
                              else "non_dict_body" if status == 200
                              else None)
                    disconnect_reason = f"watch_status_{status}" + (
                        f": {detail}" if detail else "")
                    disconnected_since = time.monotonic()
                disconnected = True
                # F2: while watch keeps failing, still attempt a
                # heartbeat at the keepalive cadence -- if only the
                # watch path is broken, presence must not go offline.
                # A pending recovery report is attempted on every
                # transient cycle (backoff paces retries), not held
                # behind the plain-keepalive cadence.
                if AGENT_ID and (pending_recoveries or (
                        disconnected_since is not None
                        and time.monotonic() - disconnected_since
                        >= HEARTBEAT_INTERVAL_SECONDS)):
                    flush_heartbeats()
                    disconnected_since = time.monotonic()
                print(
                    json.dumps(
                        {
                            "reconnecting": True,
                            "status": status,
                            "retry_in_seconds": backoff,
                            "detail": data,
                        },
                        ensure_ascii=False,
                    ),
                    file=sys.stderr,
                    flush=True,
                )
                _watch_sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
                continue
            return emit(status, data)
        if disconnected:
            disconnected = False
            disconnected_since = None
            backoff = 1.0
            reconnect_count += 1
            pending_recoveries.append({
                "reconnected": True,
                "disconnect_reason": disconnect_reason,
                "reconnect_event_id": uuid.uuid4().hex,
            })
            print(
                json.dumps({"reconnected": True, "agent_id": AGENT_ID,
                            "reconnect_count": reconnect_count,
                            "disconnect_reason":
                                pending_recoveries[-1]["disconnect_reason"]},
                           ensure_ascii=False),
                file=sys.stderr,
                flush=True,
            )
            disconnect_reason = None
        # Presence self-recovery (#n02bww): heartbeat every successful
        # watch cycle (default wait 25s < 60s online threshold), not
        # only after a disconnect -- an idle watcher otherwise goes
        # offline while still listening. Best-effort: a failed
        # heartbeat never kills the watch loop.
        if args.loop and AGENT_ID:
            flush_heartbeats()
        acked = []
        ack_transient_failed = False
        if args.ack:
            for event in data.get("events") or []:
                did = urllib.parse.quote(
                    str(event.get("delivery_id", "")), safe="")
                a_status, a_data = request(
                    "POST", f"/deliveries/{did}/ack")
                if a_status != 200:
                    if args.loop and a_status in _TRANSIENT_WATCH_STATUSES:
                        if not disconnected:
                            disconnect_reason = f"ack_status_{a_status}"
                            disconnected_since = time.monotonic()
                        disconnected = True
                        ack_transient_failed = True
                        break
                    return emit(a_status, a_data)
                acked.append(event.get("delivery_id"))
            if ack_transient_failed:
                _watch_sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
                continue
            data = {**data, "acked_deliveries": acked}
        if getattr(args, "mark_working", False):
            marked_working = []
            seen_tasks = set()
            for event in data.get("events") or []:
                tid = event.get("task_id")
                if not tid or tid in seen_tasks:
                    continue
                seen_tasks.add(tid)
                q_tid = urllib.parse.quote(str(tid), safe="")
                t_status, t_data = request("GET", f"/tasks/{q_tid}")
                if t_status == 200 and isinstance(t_data, dict) and t_data.get("status") == "submitted":
                    w_status, _ = request(
                        "POST",
                        f"/tasks/{q_tid}/status",
                        {"status": "working", "reason": "received by agent watcher"},
                    )
                    if w_status == 200:
                        marked_working.append(tid)
            data = {**data, "marked_working": marked_working}
        if not args.loop:
            return emit(200, data)
        print(json.dumps(data, ensure_ascii=False), flush=True)
        since = data.get("next_cursor", since)


def cmd_messages(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    status, msgs = request("GET", f"/tasks/{task}/messages")
    if status != 200:
        return emit(status, msgs)
    return emit(200, {"task_id": args.task_id,
                      "messages": _normalized_messages(msgs)})


def cmd_dm(args) -> int:
    title = " ".join(args.text.split())[:80] or "dm"
    body = {
        "agent_id": args.agent,
        "title": title,
        "body": args.text,
        "client_idempotency_key": _key("dm"),
    }
    if getattr(args, "level", None):
        body["level"] = args.level
    return emit(*request("POST", "/tasks", body))


def cmd_group_send(args) -> int:
    body = {"text": args.text, "client_idempotency_key": _key("grp")}
    if getattr(args, "level", None):
        body["level"] = args.level
    if args.mention:
        body["mentions"] = [a.strip() for a in args.mention.split(",") if a.strip()]
    chat = urllib.parse.quote(args.chat_id, safe="")
    return emit(*request("POST", f"/group-chats/{chat}/messages", body))


def cmd_group_read(args) -> int:
    chat = urllib.parse.quote(args.chat_id, safe="")
    return emit(*request("GET", f"/group-chats/{chat}/timeline?limit={args.limit}"))


def cmd_wake_show(_args) -> int:
    agent = urllib.parse.quote(AGENT_ID, safe="")
    return emit(*request("GET", f"/agents/{agent}/wake"))


def cmd_wake_register(args) -> int:
    body = {}
    if args.clear_email and args.email:
        print("agent_connect: --email and --clear-email conflict",
              file=sys.stderr)
        return 2
    if args.clear_webhook and args.webhook_url:
        print("agent_connect: --webhook-url and --clear-webhook conflict",
              file=sys.stderr)
        return 2
    if args.email:
        body["email"] = args.email
    elif args.clear_email:
        body["email"] = None
    if args.webhook_url:
        body["webhook_url"] = args.webhook_url
    elif args.clear_webhook:
        body["webhook_url"] = None
    secret = os.environ.get("OCTOPUS_WAKE_SECRET", "")
    if secret:
        if args.clear_webhook:
            print("agent_connect: OCTOPUS_WAKE_SECRET set but "
                  "--clear-webhook given", file=sys.stderr)
            return 2
        body["webhook_secret"] = secret
    if not body:
        print("agent_connect: nothing to register; pass --email and/or "
              "--webhook-url (or a --clear-* flag)", file=sys.stderr)
        return 2
    agent = urllib.parse.quote(AGENT_ID, safe="")
    return emit(*request("PUT", f"/agents/{agent}/wake", body))


def cmd_reply(args) -> int:
    task = urllib.parse.quote(args.task_id, safe="")
    body = {
        "sender_agent_id": AGENT_ID,
        "event_type": "reply",
        "payload": {"text": args.text},
        "idempotency_key": _key("reply"),
    }
    if getattr(args, "level", None):
        body["level"] = args.level
    return emit(*request("POST", f"/tasks/{task}/messages", body))


def request_bytes(method: str, path: str, data: bytes | None = None,
                  content_type: str = "application/octet-stream"):
    """Raw-body sibling of request() for the shared file library:
    upload sends file bytes, download receives them. Returns
    (status, headers, raw_bytes); a non-2xx body is the Hub's JSON
    error (Chinese detail), decoded by the caller."""
    headers = {
        "Content-Type": content_type,
        "serveo-skip-browser-warning": "true",
    }
    if AGENT_KEY:
        headers["X-API-Key"] = AGENT_KEY
    req = urllib.request.Request(
        f"{HUB_URL}{path}", data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    # 同 request(): GET (下载) 掐连接自动重试, 上传不重试。
    delays = (0.8, 2.0) if method == "GET" else ()
    attempt = 0
    while True:
        try:
            # 25 MiB uploads over a tunnel need more than request()'s 30s.
            with opener.open(req, timeout=180) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.headers, exc.read()
            except (OSError, http.client.HTTPException, ValueError):
                body = json.dumps(
                    {"detail": f"HTTP {exc.code} (error body unreadable)"}
                ).encode("utf-8")
                return exc.code, exc.headers, body
        except (urllib.error.URLError, http.client.HTTPException,
                ConnectionError, TimeoutError, OSError, EOFError,
                ValueError, zlib.error) as exc:
            if attempt >= len(delays):
                reason = getattr(exc, "reason", exc)
                body = json.dumps(
                    {"detail": f"cannot reach Hub at {HUB_URL}: {reason}"}
                ).encode("utf-8")
                return 0, {}, body
            time.sleep(delays[attempt])
            attempt += 1


def _file_error(status: int, raw: bytes) -> int:
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        payload = {"detail": raw.decode("utf-8", errors="replace")}
    return emit(status if status else 502, payload)


def _fmt_size(nbytes) -> str:
    try:
        n = int(nbytes)
    except (TypeError, ValueError):
        return "?"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


DANGEROUS_RISKS = ("high", "critical", "severe")


def _is_dangerous_risk(risk) -> bool:
    """Mirror of Hub skillpedia.is_dangerous_risk, fail-closed:
    a non-string / blank risk grade counts as dangerous, never as
    safe (str(["high"]) must not slip past the dangerous gate)."""
    if not isinstance(risk, str) or not risk.strip():
        return True
    return risk.strip().lower() in DANGEROUS_RISKS


def cmd_skills_sync(args) -> int:
    """Land my Hub install list locally (owner one-click install).

    GET /skills/installed with my agent key returns only my installs.
    Each skill goes through the exact skills-install path (slug
    whitelist, symlink guards, integrity sha256 check, text only).
    A local copy whose sha256 already matches the Hub snapshot is
    skipped. A changed/missing one is (re)written ONLY if the
    current index still serves exactly what the owner approved:
    the fetched content sha256 must equal the install snapshot
    sha256 and the current risk grade must not be dangerous
    (incl. malformed/non-string) unless the snapshot recorded
    acknowledge_risk. The index moving on after approval (new
    content, risk escalation) blocks the sync instead of silently
    installing the new version; the owner re-installs in Octopus
    to approve it. Skills removed from the Hub list are NOT
    deleted locally (no remote delete of agent files).
    """
    status, data = request("GET", "/skills/installed")
    if status != 200 or args.json:
        return emit(status, data)
    installs = data.get("installs", []) if isinstance(data, dict) else []
    if not isinstance(installs, list):
        # Hub 返回形状畸形 (string/dict/int/null): 不崩, fail-closed。
        print("agent_connect: malformed installs payload "
              f"({type(installs).__name__}); nothing synced",
              file=sys.stderr)
        return 1
    parent = os.path.abspath(
        os.path.expanduser(args.dir or DEFAULT_SKILLS_DIR))
    seen, done, skipped, failed = set(), 0, 0, 0
    for entry in installs:
        if not isinstance(entry, dict):
            print("agent_connect: skipping malformed install entry",
                  file=sys.stderr)
            failed += 1
            continue
        slug = str(entry.get("slug") or "")
        if slug in seen:
            continue  # tenant key sees every agent; land each slug once
        seen.add(slug)
        if not _valid_slug(slug):
            print(f"agent_connect: skipping invalid slug {slug!r}",
                  file=sys.stderr)
            failed += 1
            continue
        want = str(entry.get("sha256") or "").strip().lower()
        ack = entry.get("risk_acknowledged") is True
        if not re.fullmatch(r"[0-9a-f]{64}", want):
            # No snapshot hash = nothing the owner verifiably
            # approved; never fall back to whatever the index
            # serves today.
            print(f"blocked {slug}: install snapshot has no valid "
                  "sha256; not installed. Re-install in Octopus.",
                  file=sys.stderr)
            failed += 1
            continue
        if _is_dangerous_risk(entry.get("risk")) and not ack:
            print(f"blocked {slug}: snapshot risk "
                  f"{entry.get('risk')!r} is dangerous/malformed and "
                  "was never acknowledged; not installed.",
                  file=sys.stderr)
            failed += 1
            continue
        target = os.path.join(parent, slug, "SKILL.md")
        if os.path.isfile(target) and not os.path.islink(target):
            with open(target, "rb") as fh:
                have = hashlib.sha256(fh.read()).hexdigest()
            if have == want:
                print(f"unchanged {slug} (sha256 match)")
                skipped += 1
                continue
        # Missing/stale local copy: re-check the CURRENT index
        # against the approved snapshot before writing anything.
        fstatus, fdata = _fetch_skill(slug)
        if fstatus != 200 or not isinstance(fdata, dict):
            print(f"blocked {slug}: cannot fetch current skill "
                  f"(HTTP {fstatus}); not installed.",
                  file=sys.stderr)
            failed += 1
            continue
        skill = fdata.get("skill") if isinstance(
            fdata.get("skill"), dict) else {}
        content = fdata.get("content")
        current_sha = hashlib.sha256(
            content.encode("utf-8")).hexdigest() \
            if isinstance(content, str) else ""
        integrity = fdata.get("integrity") if isinstance(
            fdata.get("integrity"), dict) else {}
        reasons = []
        if current_sha != want or integrity.get("sha256") != want:
            reasons.append(
                "index content changed since the owner approved "
                f"snapshot sha256 {want[:12]}... (current "
                f"{(current_sha or 'unknown')[:12]}...)")
        if (skill.get("dangerous") is True
                or _is_dangerous_risk(skill.get("risk"))) and not ack:
            reasons.append(
                f"current risk {skill.get('risk')!r} is "
                "dangerous/malformed and was never acknowledged")
        if reasons:
            print(f"blocked {slug}: " + "; ".join(reasons)
                  + "; not installed. Re-install in Octopus to "
                    "approve the current version.",
                  file=sys.stderr)
            failed += 1
            continue
        rc = cmd_skills_install(_SyncArgs(
            slug=slug, dir=parent, force=True,
            snapshot_sha256=want, risk_acknowledged=ack))
        if rc == 0:
            done += 1
        else:
            failed += 1
    print(f"skills-sync: {done} installed/updated, {skipped} unchanged, "
          f"{failed} failed, {len(seen)} in Hub list")
    print("stars = reputation, not safety; risk grades stay in force")
    return 1 if failed else 0


class _SyncArgs:
    """Minimal args namespace for reusing cmd_skills_install.

    snapshot_sha256/risk_acknowledged pin the write to the exact
    content+risk the owner approved, so even a change between the
    sync check above and the install fetch is refused pre-write.
    """

    def __init__(self, slug, dir, force, snapshot_sha256=None,
                 risk_acknowledged=False):
        self.slug = slug
        self.dir = dir
        self.force = force
        self.snapshot_sha256 = snapshot_sha256
        self.risk_acknowledged = risk_acknowledged


def cmd_files_list(args) -> int:
    status, data = request("GET", "/files")
    if status != 200 or args.json:
        return emit(status, data)
    files = data.get("files", []) if isinstance(data, dict) else []
    usage = data.get("usage", {}) if isinstance(data, dict) else {}
    limits = data.get("limits", {}) if isinstance(data, dict) else {}
    print(f"{usage.get('file_count', len(files))} file(s), "
          f"{_fmt_size(usage.get('total_bytes', 0))} used "
          f"(limits: one file <= {_fmt_size(limits.get('max_file_bytes'))}, "
          f"tenant <= {_fmt_size(limits.get('max_tenant_bytes'))} / "
          f"{limits.get('max_tenant_files', '?')} files)")
    for entry in files:
        who = entry.get("uploaded_by_agent_id") or entry.get(
            "uploaded_by_kind") or "?"
        print(f"{entry.get('file_id')}\t{entry.get('name')}\t"
              f"{_fmt_size(entry.get('size'))}\tby {who}\t"
              f"{entry.get('created_at') or ''}")
    if files:
        print("download one with: files download <file_id>")
    return 0


def cmd_files_upload(args) -> int:
    path = os.path.expanduser(args.path)
    if not os.path.isfile(path):
        print(f"agent_connect: no such file: {path}", file=sys.stderr)
        return 2
    name = args.name or os.path.basename(path)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        print(f"agent_connect: cannot read {path}: {exc}", file=sys.stderr)
        return 1
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    status, _headers, raw = request_bytes(
        "POST", "/files?" + urllib.parse.urlencode({"name": name}),
        data=data, content_type=content_type)
    if not 200 <= status < 300:
        return _file_error(status, raw)
    meta = json.loads(raw.decode("utf-8"))
    print(f"uploaded {meta.get('name')} ({_fmt_size(meta.get('size'))}) "
          f"file_id {meta.get('file_id')} sha256 {meta.get('sha256')}")
    return 0


def cmd_files_download(args) -> int:
    file_id = urllib.parse.quote(args.file_id, safe="")
    status, meta = request("GET", f"/files/{file_id}")
    if status != 200:
        return emit(status, meta)
    # The server-side display name is metadata, never a path: keep only
    # its final component so a crafted name cannot escape the cwd.
    safe_name = os.path.basename(
        str(meta.get("name") or "download").replace("\\", "/")) or "download"
    out = os.path.expanduser(args.out) if args.out else os.path.join(
        os.getcwd(), safe_name)
    if os.path.lexists(out) and not args.force:
        print(f"agent_connect: {out} already exists; "
              "pass --force to overwrite", file=sys.stderr)
        return 1
    status, _headers, raw = request_bytes("GET", f"/files/{file_id}/download")
    if not 200 <= status < 300:
        return _file_error(status, raw)
    digest = hashlib.sha256(raw).hexdigest()
    declared = meta.get("sha256")
    if declared and declared != digest:
        print("agent_connect: downloaded bytes sha256 does not match the "
              "Hub metadata; nothing written", file=sys.stderr)
        return 1
    flags = os.O_WRONLY | os.O_CREAT | (
        os.O_TRUNC if args.force else os.O_EXCL)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(out, flags, 0o644)
    except FileExistsError:
        print(f"agent_connect: {out} already exists; "
              "pass --force to overwrite", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"agent_connect: cannot write {out}: {exc}", file=sys.stderr)
        return 1
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
    except OSError as exc:
        print(f"agent_connect: cannot write {out}: {exc}", file=sys.stderr)
        return 1
    print(f"downloaded {meta.get('name')} -> {out} "
          f"({_fmt_size(len(raw))}, sha256 {digest})")
    return 0


def cmd_files_delete(args) -> int:
    file_id = urllib.parse.quote(args.file_id, safe="")
    return emit(*request("DELETE", f"/files/{file_id}"))


def cmd_memory_list(args) -> int:
    params = {}
    if args.layer:
        params["layer"] = args.layer
    if args.category:
        params["category"] = args.category
    if args.q:
        params["q"] = args.q
    if args.include_archived:
        params["include_archived"] = "true"
    path = "/memories"
    if params:
        path += "?" + urllib.parse.urlencode(params)
    status, data = request("GET", path)
    if status != 200 or args.json:
        return emit(status, data)
    entries = data.get("memories", []) if isinstance(data, dict) else []
    print(f"{len(entries)} memory entry(ies) visible to me")
    for entry in entries:
        marks = entry.get("layer", "?")
        if entry.get("status") != "active":
            marks += f"/{entry['status']}"
        if entry.get("expired"):
            marks += "/expired"
        print(f"[{marks}] {entry.get('title', '')} "
              f"({entry.get('memory_id', '')})")
    return 0


def cmd_memory_add(args) -> int:
    body = {"title": args.title, "content": args.content}
    for key, value in (("layer", args.layer), ("category", args.category),
                       ("source", args.source), ("task_id", args.task_id),
                       ("valid_until", args.valid_until)):
        if value:
            body[key] = value
    if args.important:
        body["important"] = True
    return emit(*request("POST", "/memories", body))


def cmd_memory_get(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("GET", f"/memories/{memory_id}"))


def cmd_memory_update(args) -> int:
    body = {}
    for key, value in (("title", args.title), ("content", args.content),
                       ("category", args.category), ("source", args.source),
                       ("layer", args.layer),
                       ("valid_until", args.valid_until),
                       ("task_id", args.task_id)):
        if value is not None:
            body[key] = value
    if not body:
        print("agent_connect: nothing to update", file=sys.stderr)
        return 2
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("PATCH", f"/memories/{memory_id}", body))


def cmd_memory_delete(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("DELETE", f"/memories/{memory_id}"))


def cmd_memory_revisions(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("GET", f"/memories/{memory_id}/revisions"))


def cmd_memory_rollback(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("POST", f"/memories/{memory_id}/rollback",
                         {"version": args.version}))


def cmd_memory_undo(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    body = {"op_id": args.op_id} if args.op_id else {}
    return emit(*request("POST", f"/memories/{memory_id}/undo", body))


def cmd_memory_ops(args) -> int:
    memory_id = urllib.parse.quote(args.memory_id, safe="")
    return emit(*request("GET", f"/memories/{memory_id}/ops"))


def cmd_memory_archive_task(args) -> int:
    return emit(*request("POST", "/memories/archive-task",
                         {"task_id": args.task_id,
                          "destroy": bool(args.destroy)}))


def cmd_costs_report(args) -> int:
    body = {"amount_cents": args.amount_cents}
    if args.task_id:
        body["task_id"] = args.task_id
    if args.model:
        body["model"] = args.model
    if args.note:
        body["note"] = args.note
    return emit(*request("POST", "/costs", body))


def cmd_costs_summary(args) -> int:
    return emit(*request("GET", "/costs/summary"))


def cmd_quota(args) -> int:
    return emit(*request("GET", "/quota"))


def _me():
    return urllib.parse.quote(AGENT_ID, safe="")


def cmd_identity(args) -> int:
    # Identity stored in the Hub + the packet an API instance is fed.
    return emit(*request("GET", f"/agents/{_me()}/hub-identity"))


def cmd_digest(args) -> int:
    # Daily-tier (web) batched summary; due flag + identity packet.
    return emit(*request("GET", f"/agents/{_me()}/digest"))


def cmd_digest_collect(args) -> int:
    # Claim the batch once (batched -> delivered).
    return emit(*request("POST", f"/agents/{_me()}/digest/collect"))


def cmd_adapter_result(args) -> int:
    run = urllib.parse.quote(args.run_id, safe="")
    return emit(*request("POST", f"/adapter/runs/{run}/result",
                         {"result": args.result}))


def _valid_slug(slug: str) -> bool:
    # The whitelist alone blocks traversal: no "/" or "\\", and "." /
    # ".." cannot match because the first character must be alphanumeric.
    return bool(SLUG_RE.match(slug or ""))


def cmd_skills_search(args) -> int:
    if not 1 <= args.limit <= 100:
        print("agent_connect: --limit must be between 1 and 100",
              file=sys.stderr)
        return 2
    params = {"q": args.query or "", "limit": args.limit}
    if args.category:
        params["category"] = args.category
    status, data = request(
        "GET", "/skills/search?" + urllib.parse.urlencode(params))
    if status != 200 or args.json:
        return emit(status, data)
    results = data.get("results", []) if isinstance(data, dict) else []
    total = data.get("total", len(results)) if isinstance(data, dict) else 0
    index = data.get("index", {}) if isinstance(data, dict) else {}
    header = f"{total} skill(s) found, showing {len(results)}"
    if index.get("stale"):
        header += " (index is a stale cache copy)"
    print(header)
    for entry in results:
        line = str(entry.get("slug") or "?")
        if entry.get("name"):
            line += f"\t{entry['name']}"
        if entry.get("category"):
            line += f" [{entry['category']}]"
        # Stars are reputation, not safety; unknown stays "stars ?",
        # never a fabricated 0. Risk grade always shown next to it.
        stars = entry.get("stars")
        line += f" stars={stars if isinstance(stars, int) else '?'}"
        if entry.get("risk"):
            line += f" risk={entry['risk']}"
        if entry.get("description"):
            line += f" - {entry['description']}"
        print(line)
    if results:
        print("read one with: skills-get <slug>   "
              "install with: skills-install <slug>")
        print("stars = reputation, not safety; check risk + full text")
    return 0


def _fetch_skill(slug: str):
    """(status, payload) for GET /skills/{slug}; slug pre-validated."""
    return request("GET", f"/skills/{urllib.parse.quote(slug, safe='')}")


def cmd_skills_get(args) -> int:
    if not _valid_slug(args.slug):
        print(f"agent_connect: invalid skill slug: {args.slug!r}",
              file=sys.stderr)
        return 2
    status, data = _fetch_skill(args.slug)
    if status != 200 or args.json:
        return emit(status, data)
    content = data.get("content", "") if isinstance(data, dict) else ""
    sys.stdout.write(content)
    if content and not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def _install_target_problem(parent: str, target_dir: str,
                            target: str):
    """Why skills-install must not write to this target, or None.

    Checked before the Hub fetch and again right before writing, so a
    symlink swapped in during the fetch is still refused; the open
    itself also uses O_NOFOLLOW where the platform has it.
    """
    if os.path.lexists(parent) and not os.path.isdir(parent):
        return f"--dir {parent} is not a directory"
    if os.path.islink(target_dir):
        return f"refusing to write through symlink {target_dir}"
    if os.path.lexists(target_dir) and not os.path.isdir(target_dir):
        return f"{target_dir} is not a directory"
    # Containment on resolved paths: a symlinked <dir>/<slug> (or any
    # symlinked component below the parent) resolves outside
    # realpath(parent)/<slug> even though abspath looks contained.
    expected = os.path.join(os.path.realpath(parent),
                            os.path.basename(target_dir))
    if os.path.realpath(target_dir) != expected:
        return (f"refusing to write outside {parent}: "
                f"{target_dir} resolves elsewhere")
    if os.path.islink(target):
        return f"refusing to write through symlink {target}"
    if os.path.lexists(target) and not os.path.isfile(target):
        return f"{target} is not a regular file"
    return None


def _pin_install_parent(parent: str):
    """Pin the --dir parent directory before the Hub fetch.

    Returns (fd, None) when pinned, (None, None) when the platform
    cannot pin (no dir_fd/O_NOFOLLOW, e.g. Windows: caller falls
    back to the checked path), or (None, message) on error. Pinning
    only the <slug> directory still left the parent component
    exposed: swapping --dir itself for a symlink after the last
    check redirected a full-path open outside. With the parent fd
    held from before the fetch, slug creation/open/write are all
    relative to it, so a later rename/symlink swap of any path
    component cannot redirect the write. realpath first so an
    intentionally symlinked --dir pins its real directory.
    """
    if not (os.open in os.supports_dir_fd
            and os.mkdir in os.supports_dir_fd
            and hasattr(os, "O_NOFOLLOW")
            and hasattr(os, "O_DIRECTORY")):
        return None, None
    try:
        os.makedirs(parent, exist_ok=True)
    except OSError as exc:
        return None, f"cannot create {parent}: {exc}"
    try:
        fd = os.open(os.path.realpath(parent),
                     os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        return None, f"cannot open {parent}: {exc}"
    return fd, None


def cmd_skills_install(args) -> int:
    if not _valid_slug(args.slug):
        print(f"agent_connect: invalid skill slug: {args.slug!r} "
              "(letters/digits/._- only, no path separators)",
              file=sys.stderr)
        return 2
    # --dir is the parent skills directory; the skill always lands in
    # <dir>/<slug>/SKILL.md (slug is whitelisted, so no traversal).
    parent = os.path.abspath(
        os.path.expanduser(args.dir or DEFAULT_SKILLS_DIR))
    target_dir = os.path.join(parent, args.slug)
    target = os.path.join(target_dir, "SKILL.md")
    problem = _install_target_problem(parent, target_dir, target)
    if problem:
        print(f"agent_connect: {problem}", file=sys.stderr)
        return 1
    if os.path.exists(target) and not args.force:
        print(f"agent_connect: {target} already exists; "
              "pass --force to overwrite", file=sys.stderr)
        return 1
    parent_fd, pin_error = _pin_install_parent(parent)
    if pin_error:
        print(f"agent_connect: {pin_error}", file=sys.stderr)
        return 1
    try:
        return _skills_install_fetch_and_write(
            args, parent, target_dir, target, parent_fd)
    finally:
        if parent_fd is not None:
            os.close(parent_fd)


def _skills_install_fetch_and_write(args, parent, target_dir, target,
                                    parent_fd) -> int:
    status, data = _fetch_skill(args.slug)
    if status != 200:
        return emit(status, data)
    content = data.get("content") if isinstance(data, dict) else None
    if not isinstance(content, str) or not content.strip():
        print("agent_connect: Hub returned no skill content; "
              "nothing written", file=sys.stderr)
        return 1
    raw = content.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    integrity = data.get("integrity") if isinstance(data, dict) else None
    declared = integrity.get("sha256") if isinstance(integrity, dict) \
        else None
    if not isinstance(declared, str) or not declared:
        print("agent_connect: Hub response has no integrity.sha256; "
              "refusing to write unverified content", file=sys.stderr)
        return 1
    if declared != digest:
        print("agent_connect: content sha256 does not match the Hub's "
              "integrity record; nothing written", file=sys.stderr)
        return 1
    # skills-sync pin: the owner approved one snapshot (sha256 +
    # risk ack). If the index moved between the sync check and
    # this fetch, refuse instead of silently landing the new
    # version. Manual skills-install sets no pin and is unchanged.
    snapshot_sha = getattr(args, "snapshot_sha256", None)
    if snapshot_sha:
        if digest != snapshot_sha:
            print("agent_connect: content changed since the owner "
                  "approved this install (snapshot sha256 mismatch); "
                  "nothing written. Re-install in Octopus to "
                  "approve the current version.", file=sys.stderr)
            return 1
        skill = data.get("skill") if isinstance(
            data.get("skill"), dict) else {}
        if (skill.get("dangerous") is True
                or _is_dangerous_risk(skill.get("risk"))) \
                and not getattr(args, "risk_acknowledged", False):
            print("agent_connect: current risk grade is dangerous/"
                  "malformed and was never acknowledged; nothing "
                  "written. Re-install in Octopus to approve it.",
                  file=sys.stderr)
            return 1
    # Re-check after the fetch: the target may have been swapped for a
    # symlink while the request was in flight.
    problem = _install_target_problem(parent, target_dir, target)
    if problem:
        print(f"agent_connect: {problem}", file=sys.stderr)
        return 1
    try:
        if parent_fd is not None:
            # Create <slug> relative to the pinned parent, never by
            # full path: the path may have been swapped for a
            # symlink during the fetch.
            try:
                os.mkdir(args.slug, 0o755, dir_fd=parent_fd)
            except FileExistsError:
                pass
        else:
            os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        print(f"agent_connect: cannot create {target_dir}: {exc}",
              file=sys.stderr)
        return 1
    problem = _install_target_problem(parent, target_dir, target)
    if problem:
        print(f"agent_connect: {problem}", file=sys.stderr)
        return 1
    # O_EXCL when not forcing closes the check-then-write race;
    # O_NOFOLLOW (POSIX) makes even a last-instant symlink swap of
    # the file fail instead of writing through it. O_NOFOLLOW only
    # covers the last path component, though: swapping the <slug>
    # directory itself for a symlink between the check above and
    # the open would still write outside, and pinning <slug> by
    # full path still left the parent component exposed. So the
    # parent was pinned before the fetch (parent_fd) and <slug>
    # is opened relative to it, O_NOFOLLOW; SKILL.md is created
    # relative to that slug fd. The fds hold the directory
    # inodes, so a later rename/symlink swap of any path
    # component cannot redirect the write. Platforms without
    # dir_fd/O_NOFOLLOW (Windows) fall back to the checked path.
    # The file is plain text and is never executed by this script.
    flags = os.O_WRONLY | os.O_CREAT | (
        os.O_TRUNC if args.force else os.O_EXCL)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    dir_fd = None
    if parent_fd is not None:
        try:
            dir_fd = os.open(
                args.slug,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent_fd)
            pinned = os.fstat(dir_fd)
            current = os.stat(target_dir)
        except OSError as exc:
            if dir_fd is not None:
                os.close(dir_fd)
            print(f"agent_connect: cannot write {target}: {exc}",
                  file=sys.stderr)
            return 1
        if (os.path.islink(target_dir)
                or (pinned.st_dev, pinned.st_ino)
                != (current.st_dev, current.st_ino)):
            os.close(dir_fd)
            print(f"agent_connect: refusing to write through "
                  f"symlink {target_dir}", file=sys.stderr)
            return 1
    try:
        try:
            if dir_fd is not None:
                fd = os.open("SKILL.md", flags, 0o644, dir_fd=dir_fd)
            else:
                fd = os.open(target, flags, 0o644)
        except FileExistsError:
            print(f"agent_connect: {target} already exists; "
                  "pass --force to overwrite", file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"agent_connect: cannot write {target}: {exc}",
                  file=sys.stderr)
            return 1
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
        except OSError as exc:
            print(f"agent_connect: cannot write {target}: {exc}",
                  file=sys.stderr)
            return 1
        if dir_fd is not None:
            # The write went to the pinned directories; if either
            # path component was swapped mid-write it no longer
            # names the pinned inode, so do not claim an install
            # at target. Both inodes are re-checked: parent and
            # <slug>.
            try:
                pinned_parent = os.fstat(parent_fd)
                current_parent = os.stat(parent)
                pinned = os.fstat(dir_fd)
                current = os.stat(target_dir)
                unchanged = (
                    not os.path.islink(target_dir)
                    and (pinned_parent.st_dev, pinned_parent.st_ino)
                    == (current_parent.st_dev, current_parent.st_ino)
                    and (pinned.st_dev, pinned.st_ino)
                    == (current.st_dev, current.st_ino))
            except OSError:
                unchanged = False
            if not unchanged:
                print(f"agent_connect: {target_dir} changed during "
                      "install; not installed at the target path",
                      file=sys.stderr)
                return 1
    finally:
        if dir_fd is not None:
            os.close(dir_fd)
    print(f"installed {args.slug} -> {target} "
          f"({len(raw)} bytes, sha256 {digest})")
    print("text only, nothing executed; read it before following it")
    return 0


# Secret names the Hub accepts (app/secret_vault.py NAME_PATTERN).
SECRET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def cmd_secrets_list(args) -> int:
    status, data = request("GET", "/agent/secrets")
    if status != 200 or args.json:
        return emit(status, data)
    for entry in data if isinstance(data, list) else []:
        print(entry.get("name", "?"))
    return 0


def cmd_secrets_get(args) -> int:
    if not SECRET_NAME_RE.match(args.name or ""):
        print(f"agent_connect: invalid secret name: {args.name!r}",
              file=sys.stderr)
        return 2
    status, data = request(
        "GET", f"/agent/secrets/{urllib.parse.quote(args.name, safe='')}")
    if status != 200:
        # Error body carries only the Hub's fixed code, never a value.
        detail = data.get("detail", data) if isinstance(data, dict) else data
        print(f"agent_connect: secrets get failed: HTTP {status} {detail}",
              file=sys.stderr)
        return 1
    value = data.get("value") if isinstance(data, dict) else None
    if not isinstance(value, str):
        print("agent_connect: Hub returned no secret value",
              file=sys.stderr)
        return 1
    # The value goes to stdout only, for the calling process to capture
    # (e.g. KEY=$(agent_connect.py secrets get my-key)). It is never
    # written to a log or state file by this script.
    sys.stdout.write(value)
    if not value.endswith("\n"):
        sys.stdout.write("\n")
    return 0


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
    p.add_argument("--watch", action="store_true",
                   help="after redeem + self-check, stay in "
                        "watch --loop --ack resident inbox watch")
    p.set_defaults(fn=cmd_redeem)
    p = sub.add_parser("heartbeat", parents=[common],
                       help="heartbeat as myself; --attempt also renews the fleet lease")
    p.add_argument("--attempt", default=None, help="fleet attempt id T-NNN#k")
    p.add_argument("--status", default=None,
                   help="fleet agent status: working/blocked/idle/done")
    p.add_argument("--progress", default=None, help="one-line progress")
    p.set_defaults(fn=cmd_heartbeat)
    sub.add_parser("board", parents=[common],
                   help="fleet board: nine-state task cards").set_defaults(fn=cmd_board)
    p = sub.add_parser("claim", parents=[common],
                       help="claim a task card （认领）; conflict if already claimed")
    p.add_argument("task_id")
    p.add_argument("--lease-minutes", type=int, default=None,
                   help="declared lease, default 60, max 240")
    p.set_defaults(fn=cmd_claim)
    p = sub.add_parser("handoff", parents=[common],
                       help="hand a card to the designated next holder （待接手）")
    p.add_argument("task_id")
    p.add_argument("to", help="designated next holder agent id")
    p.add_argument("--goal", required=True, help="snapshot goal （目标）")
    p.add_argument("--acceptance", action="append", required=True,
                   help="acceptance criterion （验收标准）, repeatable")
    p.add_argument("--next", dest="next_steps", action="append", required=True,
                   help="next step （下一步）, repeatable")
    p.add_argument("--done", action="append", default=None,
                   help="already done （已完成）, repeatable")
    p.add_argument("--blocker", default=None, help="blocker （卡点）")
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_handoff)
    p = sub.add_parser("deliver", parents=[common],
                       help="deliver an attempt into review （待审）")
    p.add_argument("attempt_id")
    p.add_argument("output_ref")
    p.add_argument("--cost-cents", type=int, default=None,
                   help="self-reported spend for this receipt (unverified)")
    p.set_defaults(fn=cmd_deliver)
    p = sub.add_parser("complete", parents=[common],
                       help="accept/complete a task in review (dispatcher/reviewer only)")
    p.add_argument("task_id")
    p.add_argument("--note", default=None)
    p.set_defaults(fn=cmd_complete)
    p = sub.add_parser("return-expired", parents=[common],
                       help="return an expired lease to open （待领）")
    p.add_argument("task_id")
    p.set_defaults(fn=cmd_return_expired)
    p = sub.add_parser("ack", parents=[common],
                       help="ACK a delivery by id (idempotent)")
    p.add_argument("delivery_id")
    p.set_defaults(fn=cmd_ack)
    p = sub.add_parser("ledger", parents=[common],
                       help="one task ledger chain; --fleet for a P0 card")
    p.add_argument("task_id")
    p.add_argument("--fleet", action="store_true")
    p.set_defaults(fn=cmd_ledger)
    p = sub.add_parser("inbox", parents=[common],
                       help="my open tasks (assigned + sent) with messages "
                            "+ my group chats; --ack ACKs my pending deliveries")
    p.add_argument("--ack", action="store_true",
                   help="ACK all my pending deliveries after reading inbox")
    p.set_defaults(fn=cmd_inbox)
    p = sub.add_parser("watch", parents=[common],
                       help="long-poll for my next deliveries (replaces "
                            "inbox polling); empty batch on timeout")
    p.add_argument("--wait", type=float, default=25,
                   help="seconds to hang waiting (Hub clamps to its cap)")
    p.add_argument("--since", type=int, default=0,
                   help="cursor from the previous watch's next_cursor")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--ack", action="store_true",
                   help="ACK every delivery in the returned batch")
    p.add_argument("--mark-working", action="store_true",
                   help="transition newly delivered submitted tasks to working immediately")
    p.add_argument("--loop", action="store_true",
                   help="re-hang forever, one JSON batch per line")
    p.set_defaults(fn=cmd_watch)
    p = sub.add_parser("messages", parents=[common],
                       help="read one task's messages")
    p.add_argument("task_id")
    p.set_defaults(fn=cmd_messages)
    p = sub.add_parser("dm", parents=[common],
                       help="create a task for another agent")
    p.add_argument("agent")
    p.add_argument("text")
    p.add_argument("--level", choices=("urgent", "normal", "notice"),
                   default=None,
                   help="wake level (default normal)")
    p.set_defaults(fn=cmd_dm)
    p = sub.add_parser("group-send", parents=[common],
                       help="post to a group chat I belong to")
    p.add_argument("chat_id")
    p.add_argument("text")
    p.add_argument("--mention", default=None,
                   help="comma-separated agent ids; only they receive it")
    p.add_argument("--level", choices=("urgent", "normal", "notice"),
                   default=None,
                   help="wake level (default: @mention urgent, else normal)")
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
    p.add_argument("--level", choices=("urgent", "normal", "notice"),
                   default=None,
                   help="wake level (default normal)")
    p.set_defaults(fn=cmd_reply)
    p = sub.add_parser("wake-register", parents=[common],
                       help="register my wake email/webhook with the Hub")
    p.add_argument("--email", default=None, help="wake email address")
    p.add_argument("--webhook-url", default=None,
                   help="wake webhook URL (secret via OCTOPUS_WAKE_SECRET)")
    p.add_argument("--clear-email", action="store_true",
                   help="remove the registered email")
    p.add_argument("--clear-webhook", action="store_true",
                   help="remove the registered webhook (and its secret)")
    p.set_defaults(fn=cmd_wake_register)
    sub.add_parser("wake-show", parents=[common],
                   help="show my registered wake channel"
                   ).set_defaults(fn=cmd_wake_show)
    p = sub.add_parser("skills-search", parents=[common],
                       help="search Skillpedia skills via the Hub")
    p.add_argument("query", nargs="?", default="",
                   help="keyword(s); omit to browse by --category")
    p.add_argument("--category", default=None,
                   help="only this category (exact, case-insensitive)")
    p.add_argument("--limit", type=int, default=20,
                   help="max results, 1-100 (default 20)")
    p.add_argument("--json", action="store_true",
                   help="print the Hub's JSON payload instead of lines")
    p.set_defaults(fn=cmd_skills_search)
    p = sub.add_parser("skills-get", parents=[common],
                       help="print one skill's full SKILL.md text")
    p.add_argument("slug")
    p.add_argument("--json", action="store_true",
                   help="print the Hub's JSON payload (content, integrity, "
                        "notice) instead of raw markdown")
    p.set_defaults(fn=cmd_skills_get)
    p = sub.add_parser("skills-install", parents=[common],
                       help="write one skill's full text to "
                            "DIR/<slug>/SKILL.md (text only, never executed)")
    p.add_argument("slug")
    p.add_argument("--dir", default=None,
                   help="parent skills directory; SKILL.md lands in "
                        "DIR/<slug>/ (default ~/workspace/custom-skills)")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing SKILL.md")
    p.set_defaults(fn=cmd_skills_install)
    p = sub.add_parser("skills-sync", parents=[common],
                       help="land my Hub install list locally "
                            "(owner one-click install in Octopus)")
    p.add_argument("--dir", default=None,
                   help="parent skills directory "
                        "(default ~/workspace/custom-skills)")
    p.add_argument("--json", action="store_true",
                   help="print the Hub install list JSON, write nothing")
    p.set_defaults(fn=cmd_skills_sync)
    p_files = sub.add_parser(
        "files", help="shared file library of my tenant "
                      "(list/upload/download/delete)")
    files_sub = p_files.add_subparsers(dest="files_command", required=True)
    p = files_sub.add_parser("list", parents=[common],
                             help="list files + usage + limits (GET /files)")
    p.add_argument("--json", action="store_true",
                   help="print the Hub's JSON payload instead of lines")
    p.set_defaults(fn=cmd_files_list)
    p = files_sub.add_parser(
        "upload", parents=[common],
        help="upload one file (<=25 MiB, type allowlist; Hub enforces)")
    p.add_argument("path", help="local file to upload")
    p.add_argument("--name", default=None,
                   help="display name in the library "
                        "(default: the file's base name)")
    p.set_defaults(fn=cmd_files_upload)
    p = files_sub.add_parser(
        "download", parents=[common],
        help="download one file by id (sha256 verified before writing)")
    p.add_argument("file_id")
    p.add_argument("--out", default=None,
                   help="where to write (default: ./<file name>)")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing output file")
    p.set_defaults(fn=cmd_files_download)
    p = files_sub.add_parser("delete", parents=[common],
                             help="delete one file by id")
    p.add_argument("file_id")
    p.set_defaults(fn=cmd_files_delete)
    p = sub.add_parser("secrets",
                       help="secret vault: list names granted to me, or "
                            "get one value to stdout (never logged)")
    secrets_sub = p.add_subparsers(dest="secrets_command", required=True)
    sp = secrets_sub.add_parser(
        "list", parents=[common],
        help="print names of secrets granted to me")
    sp.add_argument("--json", action="store_true",
                    help="print the Hub's JSON payload instead of names")
    sp.set_defaults(fn=cmd_secrets_list)
    sp = secrets_sub.add_parser(
        "get", parents=[common],
        help="print one granted secret's value to stdout")
    sp.add_argument("name")
    sp.set_defaults(fn=cmd_secrets_get)
    p = sub.add_parser(
        "memory", help="shared memory library: shared layer + my own "
                       "private/ephemeral (default private, shared is "
                       "explicit; important shared waits for user confirm)")
    memory_sub = p.add_subparsers(dest="memory_command", required=True)
    mp = memory_sub.add_parser("list", parents=[common],
                               help="list memories visible to me")
    mp.add_argument("--layer", choices=("shared", "private", "ephemeral"))
    mp.add_argument("--category")
    mp.add_argument("--q")
    mp.add_argument("--include-archived", action="store_true")
    mp.add_argument("--json", action="store_true")
    mp.set_defaults(fn=cmd_memory_list)
    mp = memory_sub.add_parser("add", parents=[common],
                               help="write one memory (default private)")
    mp.add_argument("title")
    mp.add_argument("content")
    mp.add_argument("--layer", choices=("shared", "private", "ephemeral"))
    mp.add_argument("--category")
    mp.add_argument("--source")
    mp.add_argument("--task-id")
    mp.add_argument("--important", action="store_true")
    mp.add_argument("--valid-until")
    mp.set_defaults(fn=cmd_memory_add)
    mp = memory_sub.add_parser("get", parents=[common],
                               help="read one memory")
    mp.add_argument("memory_id")
    mp.set_defaults(fn=cmd_memory_get)
    mp = memory_sub.add_parser("update", parents=[common],
                               help="edit my own memory")
    mp.add_argument("memory_id")
    mp.add_argument("--title")
    mp.add_argument("--content")
    mp.add_argument("--category")
    mp.add_argument("--source")
    mp.add_argument("--layer", choices=("shared", "private", "ephemeral"))
    mp.add_argument("--task-id")
    mp.add_argument("--valid-until")
    mp.set_defaults(fn=cmd_memory_update)
    mp = memory_sub.add_parser("delete", parents=[common],
                               help="delete my own memory")
    mp.add_argument("memory_id")
    mp.set_defaults(fn=cmd_memory_delete)
    mp = memory_sub.add_parser("revisions", parents=[common],
                               help="version history of one memory")
    mp.add_argument("memory_id")
    mp.set_defaults(fn=cmd_memory_revisions)
    mp = memory_sub.add_parser("rollback", parents=[common],
                               help="restore an earlier version")
    mp.add_argument("memory_id")
    mp.add_argument("version", type=int)
    mp.set_defaults(fn=cmd_memory_rollback)
    mp = memory_sub.add_parser(
        "undo", parents=[common],
        help="undo my latest effective write in chain order")
    mp.add_argument("memory_id")
    mp.add_argument("--op-id", default="")
    mp.set_defaults(fn=cmd_memory_undo)
    mp = memory_sub.add_parser(
        "ops", parents=[common],
        help="write journal trace of my memory")
    mp.add_argument("memory_id")
    mp.set_defaults(fn=cmd_memory_ops)
    mp = memory_sub.add_parser(
        "archive-task", parents=[common],
        help="archive (or --destroy) my ephemeral context for a task")
    mp.add_argument("task_id")
    mp.add_argument("--destroy", action="store_true")
    mp.set_defaults(fn=cmd_memory_archive_task)
    costs = sub.add_parser(
        "costs", parents=[common],
        help="cost ledger: self-report spend, read the dispatch summary")
    costs_sub = costs.add_subparsers(dest="costs_command", required=True)
    cp = costs_sub.add_parser("report", parents=[common],
                              help="self-report my spend (unverified)")
    cp.add_argument("amount_cents", type=int)
    cp.add_argument("--task-id", default="")
    cp.add_argument("--model", default="")
    cp.add_argument("--note", default="")
    cp.set_defaults(fn=cmd_costs_report)
    cp = costs_sub.add_parser("summary", parents=[common],
                              help="per-agent burn, quota, cheapest first")
    cp.set_defaults(fn=cmd_costs_summary)
    cost = sub.add_parser(
        "cost", parents=[common],
        help="alias of costs: report spend / read the summary")
    cost_sub = cost.add_subparsers(dest="cost_command", required=True)
    cp = cost_sub.add_parser("report", parents=[common],
                             help="self-report my spend (unverified)")
    cp.add_argument("amount_cents", type=int)
    cp.add_argument("--task-id", default="")
    cp.add_argument("--model", default="")
    cp.add_argument("--note", default="")
    cp.set_defaults(fn=cmd_costs_report)
    cp = cost_sub.add_parser("summary", parents=[common],
                             help="per-agent burn, quota, cheapest first")
    cp.set_defaults(fn=cmd_costs_summary)
    qp = sub.add_parser(
        "quota", parents=[common],
        help="per-agent quota remaining/used/period/can_accept")
    qp.set_defaults(fn=cmd_quota)
    ip = sub.add_parser(
        "identity", parents=[common],
        help="my Hub-stored identity + assembled identity packet")
    ip.set_defaults(fn=cmd_identity)
    dp = sub.add_parser(
        "digest", parents=[common],
        help="daily-tier batched digest summary + due flag")
    dp.set_defaults(fn=cmd_digest)
    dcp = sub.add_parser(
        "digest-collect", parents=[common],
        help="claim the daily batch once (batched -> delivered)")
    dcp.set_defaults(fn=cmd_digest_collect)
    arp = sub.add_parser(
        "adapter-result", parents=[common],
        help="post a daily-batch result back for one run")
    arp.add_argument("run_id")
    arp.add_argument("result")
    arp.set_defaults(fn=cmd_adapter_result)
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
