#!/usr/bin/env python3
"""Verify that any agent, from any run (conversation, wake, cron, attention),
can start a new chat with its owner via `bin/thread start` and the `engineer`
MCP server's `thread` tool across all four providers (Claude Code, Codex,
OpenCode, Antigravity).

Covers:
- `bin/thread start` from conversation, reflection wake, cron, and attention
  lane environments (title, opening message in caller's name, caller as sole
  member and default, manual title preserved across owner replies, unread=1,
  first_unseen=m1, seen after owner opens).
- Broker `/v1/threads/<id>/posted` handoff: live `thread.changed` broadcast on
  the thread-list stream, automatic Web Push notification matching `post`
  (`everything` vs `agents`), and `@mention` wake under the agent chain cap.
- Input validation and orphan prevention (empty title, empty text, unknown
  agent, unkept local image, valid local image, leading-dash text via `--`).
- `mcp/engineer_server.py` `thread` tool over stdio JSON-RPC (with and without
  explicit `by`, relying on `LOAM_AGENT`).
- All four provider configs rendered by `bin/provision` expose the `engineer`
  MCP server with `LOAM_AGENT`, and `bin/wake` + provider lane envs supply
  `LOAM_AGENT` across reflection, cron, attention, and result runs.
"""

from __future__ import annotations

import asyncio
import base64
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-thread-start-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_VAPID_FILE"] = str(TMP / "secrets" / "vapid.json")
os.environ["LOAM_NOTIFICATIONS_FILE"] = str(TMP / "state" / "notifications" / "state.json")

TOKEN_FILE = TMP / "broker" / "token"
TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
TOKEN_FILE.write_text("test-token-thread-start\n", encoding="utf-8")
os.environ["LOAM_BROKER_TOKEN_FILE"] = str(TOKEN_FILE)

for who in ("iris", "cleo"):
    ws = TMP / "ai-labs" / who
    ws.mkdir(parents=True)
    (ws / "agent.json").write_text(
        json.dumps({"name": who, "display": who.capitalize(), "vault": str(TMP / "vault")}),
        encoding="utf-8",
    )
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "98_ATTACHMENTS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(ROOT / "lib"))

FAILURES = 0


def check(label: str, got, want) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


broker_mod = load("session_broker_start", ROOT / "bin" / "session-broker")
engine_mod = broker_mod.loam_thread_engine
threads = broker_mod.threads_rec
threads.roster = lambda: ["iris", "cleo"]
OWNER = threads.OWNER

import loam_antigravity_wake as agy_wake  # noqa: E402
import loam_codex_wake as codex_wake  # noqa: E402
import loam_notifications as ln  # noqa: E402
import loam_opencode_wake as oc_wake  # noqa: E402

# 1x1 valid PNG for inline-image attachment checks.
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class Writer:
    def __init__(self):
        self.chunks: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.chunks.append(data)

    async def drain(self) -> None:
        pass

    def status(self) -> int:
        return int(b"".join(self.chunks).split(b" ", 2)[1])

    def json(self) -> dict:
        return json.loads(b"".join(self.chunks).decode().split("\r\n\r\n", 1)[1])


class FakeBroker:
    def __init__(self):
        self.sessions, self.record_subscribers = {}, set()
        self.stopping = False

    def live(self):
        return []


async def route(server, method: str, path: str, payload: dict | None = None,
                params: dict | None = None):
    wr = Writer()
    await server.route(method, path, params or {}, payload or {}, wr)
    return wr.status(), wr.json()


def run_thread_cli(args: list[str], extra_env: dict[str, str]) -> tuple[int, dict]:
    env = {
        **os.environ,
        "LOAM_BROKER_PORT": "1",  # unused unless overridden in extra_env
        **extra_env,
    }
    proc = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "thread"), *args],
        capture_output=True, text=True, env=env,
    )
    return proc.returncode, json.loads(proc.stdout)


def register_push_device() -> None:
    """Register one enabled push subscription so notify_thread_message delivers."""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415

    ln.ensure_vapid()
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
    )
    p256dh = base64.urlsafe_b64encode(pub).rstrip(b"=").decode("ascii")
    auth = base64.urlsafe_b64encode(b"\x22" * 16).rstrip(b"=").decode("ascii")
    ln.subscribe_device({
        "endpoint": "https://push.example/device-1",
        "keys": {"p256dh": p256dh, "auth": auth},
        "label": "Phone",
        "origin": "https://loam.example",
    })


async def run_async_checks() -> None:
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = FakeBroker()
    engine = engine_mod.ThreadEngine(server.broker)
    engine.broker = server
    server.threads = engine
    server._thread_list_inflight = None
    turns: list[tuple[str, str, int, str]] = []
    engine.schedule = lambda turn, persist=True: turns.append(
        (turn.thread_id, turn.persona, turn.chain, turn.reason))

    sent_pushes: list[dict] = []

    def fake_sender(device, envelope, vapid, *, topic=None, urgency="high"):
        sent_pushes.append({
            "device": device["id"],
            "title": envelope["notification"]["title"],
            "body": envelope["notification"]["body"],
            "data": envelope["notification"]["data"],
            "topic": topic,
        })
        return {"id": device["id"], "endpoint": device["endpoint"],
                "status": 201, "outcome": "delivered"}

    server.notification_presence = None
    server.notification_sender = fake_sender
    register_push_device()

    # 1. Start a thread from every lane environment (conversation, reflection, cron, attention).
    lane_cases = [
        ("conversation", {"LOAM_AGENT": "iris", "LOAM_THREAD_ID": "t-other",
                          "LOAM_SESSION_ID": "sess-conv"}),
        ("reflection", {"LOAM_AGENT": "iris", "LOAM_WAKE": "reflection"}),
        ("cron", {"LOAM_AGENT": "iris", "LOAM_WAKE": "cron:disk-watch"}),
        ("attention", {"LOAM_AGENT": "iris", "LOAM_WAKE": "attention"}),
    ]
    for lane_name, lane_env in lane_cases:
        title = f"Disk check ({lane_name})"
        body_text = f"- Disk crossed 85% during {lane_name}."
        rc, out = run_thread_cli(["start", "--", title, body_text], lane_env)
        tid = out.get("thread")
        check(f"{lane_name} lane: bin/thread start succeeds",
              (rc, out.get("ok"), out.get("title"), bool(tid),
               (out.get("message") or {}).get("id"),
               (out.get("message") or {}).get("author"),
               (out.get("message") or {}).get("kind"),
               (out.get("message") or {}).get("text")),
              (0, True, title, True, "m1", "iris", "message", body_text))
        meta, msgs, path = threads.read(tid)
        check(f"{lane_name} lane: record has caller as sole member and default, not pinned",
              (meta["members"], meta["default"], bool(meta.get("pinned")), len(msgs), Path(out["record"]) == path),
              (["iris"], "iris", False, 1, True))
        ts_row = threads.load_state("threads.json").get(tid, {})
        check(f"{lane_name} lane: title is manual and protected from auto-title",
              (ts_row.get("placeholder_title"), ts_row.get("title_source"),
               threads.can_auto_title(tid, meta)),
              (False, "manual", False))
        # Owner's first reply never overwrites the agent's title.
        threads.title_from_first(tid, "Thanks, please clean them up.")
        check(f"{lane_name} lane: owner reply preserves starting title",
              threads.read(tid)[0]["title"], title)
        # Appears in thread listing with unread=1 and first_unseen=m1.
        listed = next((r for r in threads.listing() if r["id"] == tid), None)
        check(f"{lane_name} lane: shows in thread list unread=1 with last author=iris",
              (bool(listed), (listed or {}).get("unread"),
               ((listed or {}).get("last") or {}).get("author"),
               threads.first_unseen(tid, msgs)),
              (True, 1, "iris", "m1"))

    # 2. Broker handoff: live thread-list SSE row, auto push notification, and @mention wake.
    list_queue = engine.listen_list()
    sent_pushes.clear()
    turns.clear()

    told_requests: list[tuple[str, dict]] = []

    class BrokerStub(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            told_requests.append((self.path, body))
            resp = json.dumps({"woke": ["cleo"]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, *args):
            pass

    stub = http.server.HTTPServer(("127.0.0.1", 0), BrokerStub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    cli = load("thread_cli_start", ROOT / "bin" / "thread")
    import contextlib  # noqa: PLC0415
    import io  # noqa: PLC0415
    import loam_broker as cfg  # noqa: PLC0415
    prev_bind, prev_port, prev_tok = cfg.BIND_ADDR, cfg.PORT, cfg.read_token
    cfg.BIND_ADDR, cfg.PORT, cfg.read_token = "127.0.0.1", stub.server_address[1], lambda: "t"
    prev_argv = sys.argv[:]
    out_buf = io.StringIO()
    try:
        sys.argv = [
            "thread", "start", "Antigravity logs",
            "Disk is at 90% from old logs. @cleo can you check?", "--by", "iris",
        ]
        with contextlib.redirect_stdout(out_buf):
            rc = cli.main()
        started = json.loads(out_buf.getvalue())
    finally:
        sys.argv = prev_argv
        cfg.BIND_ADDR, cfg.PORT, cfg.read_token = prev_bind, prev_port, prev_tok
        stub.shutdown()
    new_tid = started["thread"]
    check("bin/thread start tells the broker via /v1/threads/<id>/posted",
          (rc, started.get("woke"), told_requests),
          (0, ["cleo"], [(f"/v1/threads/{new_tid}/posted", {"message": "m1", "by": "iris"})]))

    # Now drive the real broker route for that new thread and verify SSE + push + @mention wake.
    code, posted_body = await route(
        server, "POST", f"/v1/threads/{new_tid}/posted",
        {"message": started["message"]["id"], "by": "iris"},
    )
    # Let the background auto-notify task finish.
    for task in list(getattr(engine, "_notify_tasks", ())):
        await task
    events = []
    while not list_queue.empty():
        events.append(list_queue.get_nowait())
    engine.unlisten_list(list_queue)
    changed = [e for e in events if e.get("type") == "thread.changed" and e.get("thread") == new_tid]
    check("broker /posted emits thread.changed on the thread list stream for the new thread",
          (code, bool(changed), (changed[0]["summary"]["title"] if changed else None),
           (changed[0]["summary"]["unread"] if changed else None),
           [m["persona"] for m in (changed[0]["summary"]["members"] if changed else [])]),
          (200, True, "Antigravity logs", 1, ["iris"]))
    check("broker /posted wakes @mentioned peer matching post",
          (posted_body.get("woke"), [(t[0], t[1], t[2], t[3]) for t in turns]),
          (["cleo"], [(new_tid, "cleo", 1, "mention")]))
    check("broker /posted triggers auto Web Push notification in everything mode",
          (len(sent_pushes), sent_pushes[0]["title"] if sent_pushes else None,
           sent_pushes[0]["data"]["thread"] if sent_pushes else None,
           sent_pushes[0]["data"]["source"] if sent_pushes else None),
          (1, "Iris · Antigravity logs", new_tid, "auto"))

    # Opening the thread marks it seen (unread drops to 0), matching post.
    code_open, opened = await route(server, "GET", f"/v1/threads/{new_tid}")
    check("opening the new thread marks m1 seen and clears unread",
          (code_open, opened["thread"]["unread"], opened["first_unseen_message_id"],
           [(m["id"], m["author"], m["kind"]) for m in opened["messages"]]),
          (200, 0, "m1", [("m1", "iris", "message"), ("m2", "system", "system")]))

    # In `agents` notification level, auto push is skipped just like `post`.
    ln.update_settings({"level": "agents"})
    sent_pushes.clear()
    _, quiet = run_thread_cli(
        ["start", "Quiet topic", "No auto push in agents mode."],
        {"LOAM_AGENT": "iris"},
    )
    code_q, _ = await route(
        server, "POST", f"/v1/threads/{quiet['thread']}/posted",
        {"message": quiet["message"]["id"], "by": "iris"},
    )
    for task in list(getattr(engine, "_notify_tasks", ())):
        await task
    check("agents notification level suppresses auto push for start just like post",
          (code_q, len(sent_pushes)), (200, 0))

    # 3. Validation and orphan prevention.
    before_ids = set(threads.index())
    rc_empty_title, err_title = run_thread_cli(["start", "   ", "Some text"], {"LOAM_AGENT": "iris"})
    rc_empty_text, err_text = run_thread_cli(["start", "Title", "   "], {"LOAM_AGENT": "iris"})
    rc_no_agent, err_agent = run_thread_cli(
        ["start", "Title", "Text"], {"LOAM_AGENT": ""},
    )
    rc_bad_img, err_img = run_thread_cli(
        ["start", "Title", f"Look:\n\n![missing]({TMP / 'nope.png'})"],
        {"LOAM_AGENT": "iris"},
    )
    check("validation errors refuse and leave no orphan thread on disk",
          (rc_empty_title, err_title["ok"],
           rc_empty_text, err_text["ok"],
           rc_no_agent, err_agent["ok"],
           rc_bad_img, err_img["ok"],
           set(threads.index()) == before_ids),
          (1, False, 1, False, 1, False, 1, False, True))

    # Valid local image is kept as an attachment on m1.
    img_file = TMP / "vault" / "chart.png"
    img_file.write_bytes(TINY_PNG)
    rc_img, ok_img = run_thread_cli(
        ["start", "Chart", f"Here it is:\n\n![chart]({img_file})"],
        {"LOAM_AGENT": "iris"},
    )
    check("bin/thread start keeps a valid local image in attachments",
          (rc_img, ok_img.get("ok"), len((ok_img.get("message") or {}).get("attachments") or [])),
          (0, True, 1))


def check_mcp_end_to_end() -> None:
    """Talk real JSON-RPC over stdio to mcp/engineer_server.py invoking real bin/thread."""
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "mcp" / "engineer_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "LOAM_AGENT": "iris", "LOAM_BROKER_PORT": "1"},
        cwd=str(TMP / "ai-labs" / "iris"),
    )
    assert proc.stdin and proc.stdout

    def call_rpc(req_id: int, method: str, params: dict) -> dict:
        msg = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        proc.stdin.write((msg + "\n").encode("utf-8"))
        proc.stdin.flush()
        line = proc.stdout.readline().decode("utf-8")
        return json.loads(line)

    try:
        init = call_rpc(1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        })
        check("engineer MCP server initializes cleanly",
              (init.get("result") or {}).get("serverInfo", {}).get("name"),
              "loam-engineer")
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode())
        proc.stdin.flush()

        # Call `thread` with action="start" and omit `by` to prove LOAM_AGENT is inherited.
        resp = call_rpc(2, "tools/call", {
            "name": "thread",
            "arguments": {
                "action": "start",
                "title": "From MCP",
                "text": "- Started via engineer MCP server",
            },
        })
        content = ((resp.get("result") or {}).get("content") or [{}])[0].get("text") or "{}"
        payload = json.loads(content)
        tid = payload.get("thread")
        check("engineer MCP `thread` action=start creates thread and m1 using LOAM_AGENT",
              (payload.get("ok"), payload.get("title"),
               (payload.get("message") or {}).get("author"),
               (payload.get("message") or {}).get("text"),
               bool(tid and tid in threads.index())),
              (True, "From MCP", "iris", "- Started via engineer MCP server", True))
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def check_providers_and_wake_env() -> None:
    """Verify every provider exposes the engineer MCP server with LOAM_AGENT and
    every wake/cron/attention runner preserves LOAM_AGENT."""
    provision = load("provision_start_check", ROOT / "bin" / "provision")
    ws = TMP / "ai-labs" / "iris"

    # 1. Claude Code (.mcp.json)
    claude_mcp = provision.mcp_config("iris", ws)["mcpServers"]
    check("Claude Code exposes engineer MCP server with LOAM_AGENT",
          ("engineer" in claude_mcp,
           claude_mcp["engineer"]["args"][0].endswith("mcp/engineer_server.py"),
           claude_mcp["engineer"]["env"].get("LOAM_AGENT")),
          (True, True, "iris"))

    # 2. Codex (.codex/config.toml)
    codex_toml = tomllib.loads(provision.codex_config("iris", ws))
    codex_eng = codex_toml.get("mcp_servers", {}).get("engineer", {})
    check("Codex exposes engineer MCP server with LOAM_AGENT and no disabled thread tool",
          (bool(codex_eng),
           (codex_eng.get("env") or {}).get("LOAM_AGENT"),
           "LOAM_AGENT" in (codex_eng.get("env_vars") or []),
           "thread" not in (codex_eng.get("disabled_tools") or [])),
          (True, "iris", True, True))

    # 3. Antigravity (.agents/mcp_config.json)
    agy_mcp = provision.antigravity_mcp("iris", ws)["mcpServers"]
    check("Antigravity exposes engineer MCP server with LOAM_AGENT",
          ("engineer" in agy_mcp,
           (agy_mcp["engineer"].get("env") or {}).get("LOAM_AGENT")),
          (True, "iris"))

    # 4. OpenCode (.opencode/opencode.json)
    oc_cfg = json.loads(provision.opencode_config("iris", ws))
    oc_eng = (oc_cfg.get("mcp") or {}).get("servers", {}).get("engineer", {})
    oc_denied = {r.get("action") for r in (oc_cfg.get("permissions") or []) if r.get("effect") == "deny"}
    check("OpenCode exposes engineer MCP server with LOAM_AGENT and direct tool listing",
          (bool(oc_eng),
           oc_eng.get("codemode"),
           oc_eng.get("protocol"),
           (oc_eng.get("environment") or {}).get("LOAM_AGENT"),
           "engineer_thread" not in oc_denied),
          (True, False, "legacy", "iris", True))

    # 5. Wake/cron/attention lane environments preserve LOAM_AGENT on Codex, Antigravity, OpenCode.
    base_env = {**os.environ, "LOAM_AGENT": "iris", "LOAM_WAKE": "attention"}
    check("Codex, Antigravity, and OpenCode wake lane envs preserve LOAM_AGENT",
          (codex_wake.env_for_lane(base_env).get("LOAM_AGENT"),
           agy_wake.env_for_lane(base_env).get("LOAM_AGENT"),
           oc_wake.env_for_lane(base_env).get("LOAM_AGENT")),
          ("iris", "iris", "iris"))

    # 6. bin/wake sets LOAM_AGENT in main, results_main, deliver_attention, and deliver_result.
    wake_src = (ROOT / "bin" / "wake").read_text(encoding="utf-8")
    check("bin/wake sets LOAM_AGENT across reflection/cron, results, attention, and result lanes",
          wake_src.count('os.environ["LOAM_AGENT"] = agent') >= 4, True)

    # 7. Docs mention `start` concisely and never mention Hello in the threads section.
    reach_skill = (ROOT / "docs" / "library" / "skills" / "loam-what-you-can-reach" / "SKILL.md").read_text("utf-8")
    threads_para = next(
        (p for p in reach_skill.split("\n\n") if p.startswith("**Threads.**")), "",
    )
    check("loam-what-you-can-reach Threads paragraph mentions `start` and says nothing about Hello",
          ("`start`" in threads_para, "hello" not in threads_para.lower()),
          (True, True))


try:
    asyncio.run(run_async_checks())
    check_mcp_end_to_end()
    check_providers_and_wake_env()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

sys.exit(1 if FAILURES else 0)
