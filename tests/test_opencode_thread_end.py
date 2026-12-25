#!/usr/bin/env python3
"""End-to-end tests for OpenCode thread turn endings and per-step context readings.

Covers:
  1. Every OpenCode thread turn end path without a reply surfaces a visible
     thread mark (persisted in marks_for() and emitted on SSE as turn.mark):
     - multi-step tool turn ending in session.execution.failed
     - session.execution.interrupted (not ended by owner)
     - session.execution.succeeded with tool calls and no assistant text
     - session.stop(reason="idle") mid-turn
     - opencode serve killed with SIGKILL mid-turn (normal SSE EOF)
     - opencode serve dead while SSE socket stays open (no EOF; liveness poll)
     - silent stall where no terminal SSE event arrives and /api/session/active
       confirms the session stopped (both outcome="failed" and missing/stale
       outcome)
     - negative control: quiet turn that /api/session/active still reports as
       running is NOT killed and posts cleanly when its reply arrives
     - defensive ThreadEngine guard for num_turns=0 error subtype
  2. Context reading (context.used and context.window):
     - multi-step tool-only turn records context.used from the latest single
       root step, NEVER the summed turn usage (while preserving summed usage
       on result["usage"] for spend accounting)
     - turn with early commentary text + later tool-only steps updates
       context.used to the latest root step (not stale step 1, not the sum)
     - turn with no root step usage (including child-only usage or raw result
       with only summed usage) leaves context.used as None, NEVER falling back
       to result["usage"]
     - custom-provider model learns context.window honestly from GET /api/model
       when declared, and leaves context.window as None (never guessing) when
       the provider does not report one
"""

from __future__ import annotations

import asyncio
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import sys
import tempfile
import textwrap
import time
import uuid
from contextlib import chdir
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-oc-end-"))
HOME = TMP / "home"
VAULT = HOME / "vault"
WORKSPACES = HOME / "ai-labs"
PLUGINS = HOME / "plugins"
STATE = HOME / ".local" / "state" / "loam"
BIN_DIR = HOME / ".local" / "bin"
for d in (
    HOME,
    VAULT / "15_CONVERSATIONS",
    VAULT / "00_INBOX" / "from-agents",
    WORKSPACES / "ada" / ".opencode",
    PLUGINS,
    STATE / "broker",
    STATE / "threads",
    BIN_DIR,
):
    d.mkdir(parents=True, exist_ok=True)

(WORKSPACES / "ada" / "agent.json").write_text(
    json.dumps({"name": "ada", "display": "Ada", "workspace": str(WORKSPACES / "ada"), "vault": str(VAULT)}),
    encoding="utf-8",
)
(WORKSPACES / "ada" / "soul.md").write_text("You are Ada.\n", encoding="utf-8")
(WORKSPACES / "ada" / "CLAUDE.md").write_text("You are Ada.\n@soul.md\n", encoding="utf-8")
(WORKSPACES / "ada" / ".opencode" / "opencode.json").write_text("{}", encoding="utf-8")

FAKE_OC = BIN_DIR / "fake-opencode"
FAKE_OC.write_text(
    textwrap.dedent(
        """\
        #!/usr/bin/env python3
        import http.server
        import json
        import os
        import queue
        import sys
        import threading
        import time
        from pathlib import Path

        args = sys.argv[1:]
        port = int(args[args.index("--port") + 1])
        scenario_file = os.environ["FAKE_OC_SCENARIO_FILE"]

        def load_scenario():
            with open(scenario_file, encoding="utf-8") as fh:
                return json.load(fh)

        sse_clients = []
        lock = threading.Lock()
        state = {"active": False, "outcome": None, "hold_fd": None}

        def push(obj):
            chunk = ("data: " + json.dumps(obj) + "\\n\\n").encode("utf-8")
            with lock:
                for q in list(sse_clients):
                    q.put(chunk)

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, code, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                route = self.path.split("?", 1)[0]
                sc = load_scenario()
                if route == "/api/info":
                    self._json(200, {"data": {"version": "2.5.1"}})
                    return
                if route == "/api/agent":
                    self._json(200, {"data": [{"id": "loam-persona"}]})
                    return
                if route == "/api/mcp":
                    self._json(200, {"data": []})
                    return
                if route == "/api/model":
                    self._json(200, {"data": sc.get("models", [])})
                    return
                if route == "/api/session/active":
                    with lock:
                        act = {"ses_oc_1": {"type": "running"}} if state["active"] else {}
                    self._json(200, {"data": act})
                    return
                if route.endswith("/inbox"):
                    self._json(200, {"data": []})
                    return
                if route.startswith("/api/session/"):
                    with lock:
                        info = {"id": "ses_oc_1"}
                        if state["outcome"] is not None:
                            info["outcome"] = state["outcome"]
                    self._json(200, {"data": info})
                    return
                if route == "/api/event":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(b": connected\\n\\n")
                    self.wfile.flush()
                    q = queue.Queue()
                    with lock:
                        sse_clients.append(q)
                    try:
                        while True:
                            chunk = q.get()
                            if chunk is None:
                                break
                            self.wfile.write(chunk)
                            self.wfile.flush()
                    except OSError:
                        pass
                    finally:
                        with lock:
                            if q in sse_clients:
                                sse_clients.remove(q)
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self):
                route = self.path.split("?", 1)[0]
                n = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(n)) if n else {}
                sc = load_scenario()
                if route == "/api/session":
                    self._json(200, {"data": {"id": "ses_oc_1"}})
                    return
                if route.endswith("/interrupt"):
                    if sc.get("ignore_interrupt"):
                        self._json(200, {"data": {}})
                        return
                    with lock:
                        state["active"] = False
                        state["outcome"] = "interrupted"
                    self._json(200, {"data": {}})
                    push({"type": "session.execution.interrupted", "data": {"sessionID": "ses_oc_1"}})
                    return
                if route.endswith("/prompt"):
                    mode = sc["mode"]
                    if log := sc.get("prompt_log"):
                        text = body["text"]
                        first = "record the fixture effect" in text
                        followup = "answer the queued question" in text
                        with Path(log).open("a") as f:
                            print(json.dumps([first, followup]), file=f)
                        if followup:
                            mode = "slow_active_then_reply"
                    self._json(200, {"data": {"id": "msg_1"}})
                    def run(mode=mode):
                        sid = "ses_oc_1"
                        model_ref = sc.get("model_ref") or {"providerID": "custom-prov", "id": "glm-5.4"}
                        with lock:
                            state["active"] = True
                            state["outcome"] = sc.get("initial_outcome")
                        push({"type": "session.execution.started", "data": {"sessionID": sid}})
                        if mode == "multi_tool_error":
                            for i in range(1, 34):
                                mid = f"m_{i}"
                                push({"type": "session.step.started", "data": {
                                    "sessionID": sid, "assistantMessageID": mid, "model": model_ref,
                                }})
                                if i <= 32:
                                    cid = f"call_{i}"
                                    push({"type": "session.tool.input.started", "data": {
                                        "sessionID": sid, "assistantMessageID": mid, "id": cid, "name": "shell",
                                    }})
                                    push({"type": "session.tool.called", "data": {
                                        "sessionID": sid, "assistantMessageID": mid, "id": cid,
                                        "input": {"command": f"step {i}"},
                                    }})
                                    push({"type": "session.tool.success", "data": {
                                        "sessionID": sid, "assistantMessageID": mid, "id": cid,
                                        "content": [{"type": "text", "text": f"ok {i}"}],
                                    }})
                                    push({"type": "session.step.ended", "data": {
                                        "sessionID": sid, "assistantMessageID": mid, "finish": "tool-calls",
                                        "cost": 0,
                                        "tokens": {
                                            "input": 6000 + i * 10,
                                            "output": 500,
                                            "reasoning": 0,
                                            "cache": {"read": 50000 + i * 200, "write": 0},
                                        },
                                    }})
                                else:
                                    push({"type": "session.step.failed", "data": {
                                        "sessionID": sid, "assistantMessageID": mid,
                                        "error": {"type": "provider.stall", "message": "OpenCode stopped making progress."},
                                    }})
                            with lock:
                                state["active"] = False
                                state["outcome"] = "failed"
                            push({"type": "session.execution.failed", "data": {
                                "sessionID": sid,
                                "error": {"type": "provider.stall", "message": "OpenCode stopped making progress."},
                            }})
                        elif mode == "interrupted":
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            push({"type": "session.tool.input.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "name": "shell",
                            }})
                            push({"type": "session.tool.called", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "input": {"command": "ls"},
                            }})
                            with lock:
                                state["active"] = False
                                state["outcome"] = "interrupted"
                            push({"type": "session.execution.interrupted", "data": {"sessionID": sid}})
                        elif mode == "empty_success":
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            push({"type": "session.tool.input.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "name": "shell",
                            }})
                            push({"type": "session.tool.called", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "input": {"command": "true"},
                            }})
                            push({"type": "session.tool.success", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "content": "ok",
                            }})
                            push({"type": "session.step.ended", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "finish": "stop", "cost": 0,
                                "tokens": {"input": 1200, "output": 50, "reasoning": 0, "cache": {"read": 3000, "write": 0}},
                            }})
                            with lock:
                                state["active"] = False
                                state["outcome"] = "succeeded"
                            push({"type": "session.execution.succeeded", "data": {"sessionID": sid}})
                        elif mode == "hang_until_stop":
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            push({"type": "session.tool.input.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "name": "shell",
                            }})
                            push({"type": "session.tool.called", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "input": {"command": "sleep 60"},
                            }})
                        elif mode == "die_mid_turn":
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            push({"type": "session.tool.input.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "name": "shell",
                            }})
                            push({"type": "session.tool.called", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "input": {"command": "work"},
                            }})
                            time.sleep(0.05)
                            os._exit(137)
                        elif mode in ("silent_stall_failed", "silent_stall_stale_succeeded"):
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            push({"type": "session.tool.input.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "name": "shell",
                            }})
                            push({"type": "session.tool.called", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "input": {"command": "step1"},
                            }})
                            push({"type": "session.tool.success", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "id": "c1", "content": "done",
                            }})
                            push({"type": "session.step.ended", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "finish": "tool-calls", "cost": 0,
                                "tokens": {"input": 4000, "output": 100, "reasoning": 0, "cache": {"read": 12000, "write": 0}},
                            }})
                            # Execution stops on the server without sending any terminal SSE event.
                            with lock:
                                state["active"] = False
                                state["outcome"] = "failed" if mode == "silent_stall_failed" else "succeeded"
                        elif mode == "slow_active_then_reply":
                            push({"type": "session.step.started", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "model": model_ref,
                            }})
                            # Stay active across multiple liveness polls before replying.
                            time.sleep(0.28)
                            push({"type": "session.text.ended", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "ordinal": 0,
                                "text": "Finished slow work cleanly.",
                            }})
                            push({"type": "session.step.ended", "data": {
                                "sessionID": sid, "assistantMessageID": "m1", "finish": "stop", "cost": 0,
                                "tokens": {"input": 2500, "output": 80, "reasoning": 0, "cache": {"read": 5000, "write": 0}},
                            }})
                            with lock:
                                state["active"] = False
                                state["outcome"] = "succeeded"
                            push({"type": "session.execution.succeeded", "data": {"sessionID": sid}})
                    threading.Thread(target=run, daemon=True).start()
                    return
                self._json(200, {"data": {}})

        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.serve_forever()
        """
    ),
    encoding="utf-8",
)
FAKE_OC.chmod(0o755)

CFG_TOML = TMP / "loam.toml"
CFG_TOML.write_text(
    f'[install]\nhome = "{HOME}"\n'
    f'[paths]\nhome = "{HOME}"\nvault = "{VAULT}"\nworkspaces = "{WORKSPACES}"\n'
    f'plugins = "{PLUGINS}"\nstate = "{STATE}"\n'
    f'[bin]\nopencode = "{FAKE_OC}"\n',
    encoding="utf-8",
)
SCENARIO_FILE = TMP / "scenario.json"
os.environ["LOAM_CONFIG"] = str(CFG_TOML)
os.environ["LOAM_VAULT"] = str(VAULT)
os.environ["LOAM_AI_LABS"] = str(WORKSPACES)
os.environ["LOAM_THREADS_STATE"] = str(STATE / "threads")
os.environ["LOAM_USAGE_READS"] = "off"
os.environ["FAKE_OC_SCENARIO_FILE"] = str(SCENARIO_FILE)

sys.path.insert(0, str(AGENTS / "lib"))

import loam_broker as cfg  # noqa: E402
import loam_opencode as oc  # noqa: E402
import loam_provider_session as ps  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]

loader = importlib.machinery.SourceFileLoader("session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine
engine_mod._stored_provider_usage = lambda _engine: None
engine_mod.NETWORK_RETRY_DELAYS = (0.01, 0.01, 0.01)

FAILS: list[str] = []


def check(label: str, got, want=True) -> None:
    if got == want:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}\n      got:  {got!r}\n      want: {want!r}")
        FAILS.append(label)


class RealOpenCodeBroker:
    def __init__(self) -> None:
        self.sessions: dict[str, ps.OpenCodeSession] = {}
        self.stopping = False
        self.remote = False

    def load(self, sid: str):
        return self.sessions[sid]

    async def start_session(self, agent: str, session_id: str | None = None,
                            resume: bool = False, provider: str | None = None,
                            model: str | None = None, effort: str | None = None,
                            loam_thread_id: str | None = None):
        if session_id and session_id in self.sessions and self.sessions[session_id].is_live():
            return self.sessions[session_id]
        sess = ps.OpenCodeSession(agent, session_id=session_id, model=model, effort=effort)
        sess.loam_thread_id = loam_thread_id
        self.sessions[sess.id] = sess
        await sess.start(resume=resume)
        return sess


async def wait_idle(eng, tid: str, persona: str, timeout: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        q = eng.queues.get((tid, persona))
        w = eng.workers.get((tid, persona))
        if ((tid, persona) not in eng.turns
                and (q is None or q.empty())
                and (w is None or w.done())):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {(tid, persona)}")


def drain_stream(q: asyncio.Queue) -> list[dict]:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


async def run_scenario(eng, broker, title: str, scenario: dict, model: str,
                       *, after_start=None):
    SCENARIO_FILE.write_text(json.dumps(scenario), encoding="utf-8")
    meta = threads.create("ada", title)
    tid = meta["id"]
    threads.update(tid, engines={"ada": "opencode"}, models={"ada": model})
    stream = eng.listen(tid)
    eng.post_person(tid, f"Run {title}")
    if after_start is not None:
        await after_start(tid)
    await wait_idle(eng, tid, "ada")
    eng.unlisten(tid, stream)
    events = drain_stream(stream)
    marks = eng.marks_for(tid)
    mark_evs = [e for e in events if e.get("type") == "turn.mark" and e.get("text")]
    _, msgs, _ = threads.read(tid)
    sess_row = threads.session_for(tid, "ada")
    sess = broker.sessions.get(sess_row["session_id"]) if sess_row else None
    return tid, marks, mark_evs, msgs, sess_row, sess


async def stop_with_queued_input():
    from loam_session_client import RemoteRegistry
    from loam_session_host import SessionHost
    from loam_session_socket import listen
    import loam_thread_inputs as inputs

    log = TMP / "stop-prompts.jsonl"
    SCENARIO_FILE.write_text(json.dumps({
        "mode": "hang_until_stop", "ignore_interrupt": True, "prompt_log": str(log),
    }))
    socket_path = Path("runtime/host.sock")
    host = SessionHost()
    async with listen(host, socket_path):
        remote = RemoteRegistry(socket_path)
        fixture_key = uuid.uuid4().hex
        remote.token = fixture_key
        server = broker_mod.Server(remote)
        eng = server.threads
        tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
        port = tcp.sockets[0].getsockname()[1]

        def request(method, path):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request(method, path, headers={"Authorization": f"Bearer {fixture_key}"})
                response = conn.getresponse()
                assert response.status == 200, response.status
                return json.load(response)
            finally:
                conn.close()

        tid = threads.create("ada", "Stop the fixture")["id"]
        threads.update(tid, engines={"ada": "opencode"}, models={"ada": "custom-prov/glm-5.4"})
        key = tid, "ada"
        try:
            eng.post_person(tid, "record the fixture effect")
            async with asyncio.timeout(10):
                while key not in eng.turn_watch or not eng.turn_sessions[key]._busy:
                    await asyncio.sleep(.01)
            session = host.load(eng.turn_sessions[key].id)
            proc = session.proc
            started = time.monotonic()
            async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
                stop = tasks.create_task(asyncio.to_thread(request, "DELETE", f"/v1/sessions/{session.id}"))
                async with asyncio.timeout(8):
                    while not session._stop_requested:
                        await asyncio.sleep(.01)
                eng.post_person(tid, "answer the queued question")
                assert inputs.items(*key)[-1].get("sent") is None
            assert stop.result()["ended_turn_in"] == tid
            stopped_s = time.monotonic() - started
            assert proc.returncode == -signal.SIGTERM, proc.returncode
            await wait_idle(eng, *key)
            body = await asyncio.to_thread(request, "GET", f"/v1/threads/{tid}")
            assert body["turns"] == []
            messages = body["messages"]
            assert [m["text"] for m in messages if m["author"] == "ada"] == ["Finished slow work cleanly."]
            ended, = [m["text"] for m in messages if m["author"] == "system"]
            assert ended.endswith(" ended Ada's turn")
            assert [json.loads(line) for line in log.read_text().splitlines()] == [[True, False], [False, True]]
            assert inputs.items(*key) == []
            print(f"PASS Stop via HTTP/host socket: SIGTERM and DELETE in {stopped_s:.2f}s; "
                  f"queued reply and refresh in {time.monotonic() - started:.2f}s; each prompt sent once")
        finally:
            tcp.close()
            await tcp.wait_closed()
            eng.stop_all_tails()
            await remote.client.close_readers()
            for session in host.sessions.values():
                if session.state == "running":
                    await session.stop()


async def main() -> None:
    saved_oc = oc.OPENCODE
    saved_login = oc.login_state
    saved_defaults = threads.persona_defaults
    saved_poll = ps.OpenCodeSession.LIVENESS_POLL_S
    saved_confirm = ps.OpenCodeSession.INACTIVE_CONFIRM_POLLS

    oc.OPENCODE = str(FAKE_OC)
    oc.login_state = lambda fresh=False: {
        "connected": True,
        "reason": None,
        "opencode_providers": ["custom-prov"],
        "models": [],
        "default_model": "custom-prov/glm-5.4",
    }
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "opencode",
        "model": "custom-prov/glm-5.4",
        "effort": None,
    }
    ps.OpenCodeSession.LIVENESS_POLL_S = 0.05
    ps.OpenCodeSession.INACTIVE_CONFIRM_POLLS = 2

    broker = RealOpenCodeBroker()
    eng = engine_mod.ThreadEngine(broker)

    try:
        with chdir(TMP):  # Keep the Unix socket path within sun_path on long test roots.
            await stop_with_queued_input()
        # ------------------------------------------------------------------
        # 1. 33-step tool turn ending in session.execution.failed
        #    ("OpenCode stopped making progress.") + context.used NOT summed
        #    + custom-provider context.window learned from GET /api/model
        # ------------------------------------------------------------------
        custom_models = [{
            "providerID": "custom-prov",
            "id": "glm-5.4",
            "name": "GLM 5.4",
            "limit": {"context": 131072, "output": 16384},
        }]
        tid1, marks1, mark_evs1, msgs1, srow1, sess1 = await run_scenario(
            eng, broker, "Multi-tool error",
            {"mode": "multi_tool_error", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("1a. multi-tool error result leaves a visible mark in the thread",
              (len(marks1), len(mark_evs1), marks1[0].get("kind"),
               marks1[0].get("error"), marks1[0].get("retryable")),
              (1, 1, "provider_error", "OpenCode stopped making progress.", True))
        check("1b. no fake reply appended to thread on multi-tool error",
              len(msgs1), 1)

        # Verify step 32 context vs 32-step sum:
        # step i: input = 6000 + i*10, cache_read = 50000 + i*200
        # step 32 single request: 6320 + 56400 = 62720
        # 32-step sum: sum(6000+i*10) + sum(50000+i*200) = 197280 + 1705600 = 1902880
        turn1 = sess1.turns[-1]
        expected_last_step_ctx = (6000 + 32 * 10) + (50000 + 32 * 200)
        expected_summed_input = sum(6000 + i * 10 for i in range(1, 33))
        expected_summed_cache = sum(50000 + i * 200 for i in range(1, 33))
        check("2a. context.used is the latest single step (62,720), NOT the 32-step sum (1,902,880)",
              turn1["context"]["used"], expected_last_step_ctx)
        check("2b. result usage still holds the 32-step sum for spend accounting",
              (turn1["usage"]["input_tokens"], turn1["usage"]["cache_read_input_tokens"]),
              (expected_summed_input, expected_summed_cache))
        check("2c. custom-provider context.window learned honestly from GET /api/model",
              turn1["context"]["window"], 131072)
        check("2d. sessions.json remembered single-step context and learned window",
              srow1.get("context"), {"used": expected_last_step_ctx, "window": 131072})
        await sess1.stop(reason="test")

        # ------------------------------------------------------------------
        # 2. Custom-provider model WITHOUT limit.context -> window is None
        #    (never guessed)
        # ------------------------------------------------------------------
        tid_nw, marks_nw, _, _, _, sess_nw = await run_scenario(
            eng, broker, "Custom no window",
            {"mode": "empty_success", "models": [{"providerID": "custom-prov", "id": "glm-nolimit"}]},
            "custom-prov/glm-nolimit",
        )
        check("3a. success with tool calls and no text marks 'ended without a reply'",
              (len(marks_nw), marks_nw[0].get("kind"), marks_nw[0]["text"], marks_nw[0].get("retryable")),
              (1, "empty", "Ada's turn ended without a reply", True))
        check("3b. custom model without limit.context leaves context.window as None (never guesses)",
              sess_nw.turns[-1]["context"], {"used": 4200, "window": None})
        await sess_nw.stop(reason="test")

        # ------------------------------------------------------------------
        # 3. Interrupted result (not ended by owner) -> visible mark
        # ------------------------------------------------------------------
        _, marks_int, mark_evs_int, msgs_int, _, sess_int = await run_scenario(
            eng, broker, "Interrupted",
            {"mode": "interrupted", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("4. interrupted OpenCode turn (not owner-ended) leaves visible mark",
              (len(marks_int), len(mark_evs_int), marks_int[0].get("kind"),
               "Interrupted" in (marks_int[0].get("error") or ""), len(msgs_int)),
              (1, 1, "provider_error", True, 1))
        await sess_int.stop(reason="test")

        # ------------------------------------------------------------------
        # 4. session.stop(reason="idle") mid-turn -> visible mark
        # ------------------------------------------------------------------
        async def stop_as_idle(tid: str):
            for _ in range(200):
                sess = eng.turn_sessions.get((tid, "ada"))
                if sess is not None and sess._turn_active and sess._turn_dispatched:
                    await asyncio.sleep(0.03)
                    await sess.stop(reason="idle")
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("session never became active")

        _, marks_idle, mark_evs_idle, msgs_idle, _, _ = await run_scenario(
            eng, broker, "Idle kill mid-turn",
            {"mode": "hang_until_stop", "models": custom_models},
            "custom-prov/glm-5.4",
            after_start=stop_as_idle,
        )
        check("5. session.stop(reason='idle') mid-turn leaves visible mark in thread",
              (len(marks_idle), len(mark_evs_idle), bool(marks_idle[0].get("text")), len(msgs_idle)),
              (1, 1, True, 1))

        # ------------------------------------------------------------------
        # 5. Process dying unexpectedly mid-turn (SIGKILL / os._exit(137))
        # ------------------------------------------------------------------
        _, marks_die, mark_evs_die, msgs_die, _, _ = await run_scenario(
            eng, broker, "Process death",
            {"mode": "die_mid_turn", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("6. OpenCode process dying mid-turn leaves visible mark in thread",
              (len(marks_die), len(mark_evs_die),
               "opencode exited before its result" in (marks_die[0].get("error") or ""),
               len(msgs_die)),
              (1, 1, True, 1))

        # ------------------------------------------------------------------
        # 6. Process dies while SSE socket never gets EOF (liveness poll path)
        # ------------------------------------------------------------------
        async def simulate_dead_proc_no_eof(tid: str):
            for _ in range(200):
                sess = eng.turn_sessions.get((tid, "ada"))
                if sess is not None and sess._turn_active and sess._turn_dispatched:
                    await asyncio.sleep(0.03)
                    # Replace proc with a stub whose returncode is already set while
                    # keeping the mock server socket open (so SSE does not EOF on its own).
                    real_proc = sess.proc
                    class DeadProc:
                        pid = real_proc.pid
                        returncode = -9
                        async def wait(self):
                            return -9
                    sess.proc = DeadProc()
                    await wait_idle(eng, tid, "ada")
                    try:
                        os.killpg(real_proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("session never became active")

        _, marks_noeof, mark_evs_noeof, _, _, _ = await run_scenario(
            eng, broker, "Dead proc without SSE EOF",
            {"mode": "hang_until_stop", "models": custom_models},
            "custom-prov/glm-5.4",
            after_start=simulate_dead_proc_no_eof,
        )
        check("7. dead OpenCode process without SSE EOF caught by liveness poll and marked",
              (len(marks_noeof), len(mark_evs_noeof),
               "opencode exited before its result" in (marks_noeof[0].get("error") or "")),
              (1, 1, True))

        # ------------------------------------------------------------------
        # 7a. Silent stall: no terminal SSE event arrives, server alive,
        #     /api/session/active empty, outcome="failed" -> visible mark
        # ------------------------------------------------------------------
        _, marks_sf, mark_evs_sf, msgs_sf, _, sess_sf = await run_scenario(
            eng, broker, "Silent stall failed",
            {"mode": "silent_stall_failed", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("8a. silent stall (no terminal SSE, outcome=failed) ends and marks thread",
              (len(marks_sf), len(mark_evs_sf), marks_sf[0].get("kind"),
               "OpenCode turn failed" in (marks_sf[0].get("error") or ""), len(msgs_sf)),
              (1, 1, "provider_error", True, 1))
        check("8b. silent stall still records single-step context (16,000) and window",
              sess_sf.turns[-1]["context"], {"used": 16000, "window": 131072})
        await sess_sf.stop(reason="test")

        # ------------------------------------------------------------------
        # 7b. Silent stall: no terminal SSE event, server alive, stale
        #     outcome="succeeded" with NO text streamed in this turn -> mark
        # ------------------------------------------------------------------
        _, marks_ss, mark_evs_ss, msgs_ss, _, sess_ss = await run_scenario(
            eng, broker, "Silent stall stale outcome",
            {"mode": "silent_stall_stale_succeeded", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("9. silent stall with stale outcome=succeeded and no text marks thread",
              (len(marks_ss), len(mark_evs_ss), marks_ss[0].get("kind"),
               "ended without finishing" in (marks_ss[0].get("error") or ""), len(msgs_ss)),
              (1, 1, "provider_error", True, 1))
        await sess_ss.stop(reason="test")

        # ------------------------------------------------------------------
        # 8. Negative control: quiet turn still listed in /api/session/active
        #    survives past INACTIVE_CONFIRM_POLLS and posts its reply cleanly
        # ------------------------------------------------------------------
        _, marks_ok, _, msgs_ok, _, sess_ok = await run_scenario(
            eng, broker, "Slow active turn",
            {"mode": "slow_active_then_reply", "models": custom_models},
            "custom-prov/glm-5.4",
        )
        check("10. quiet turn still active in /api/session/active is NOT killed and posts cleanly",
              (marks_ok, [m["text"].strip() for m in msgs_ok if m["author"] == "ada"]),
              ([], ["Finished slow work cleanly."]))
        await sess_ok.stop(reason="test")

        # ------------------------------------------------------------------
        # 9. Unit-level checks on Session._handle for OpenCode context.used:
        #    - early commentary text + later tool-only steps -> latest step
        #    - child-only usage or raw summed result without context_usage -> None
        #    - zero-assistant-event turn still resolves context.window from modelUsage
        # ------------------------------------------------------------------
        class MemSession(ps.Session):
            def __init__(self):
                super().__init__("ada", provider="opencode", model="custom-prov/glm-5.4")
                self.emitted = []

            def save(self):
                pass

            async def emit(self, event: dict) -> dict:
                self.seq += 1
                event["seq"] = self.seq
                self.emitted.append(dict(event))
                return event

        # 9a. Commentary text in step 1 (10k) + tool-only steps 2..4 (growing to 80k)
        s_multi = MemSession()
        tr = oc.Translator(s_multi.id, "ses_root", context_windows={"custom-prov/glm-5.4": 131072})
        for ev in tr.reset_turn(model="custom-prov/glm-5.4"):
            await s_multi._handle(ev)
        # Step 1: text before tool_use -> assistant closes BEFORE step.ended (usage=None)
        for raw in (
            {"type": "session.text.started", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "ordinal": 0}},
            {"type": "session.text.delta", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "ordinal": 0, "delta": "Checking..."}},
            {"type": "session.tool.input.started", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "id": "t1", "name": "shell"}},
            {"type": "session.tool.called", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "id": "t1", "input": {"command": "ls"}}},
            {"type": "session.tool.success", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "id": "t1", "content": "ok"}},
            {"type": "session.step.ended", "data": {"sessionID": "ses_root", "assistantMessageID": "s1", "tokens": {"input": 2000, "output": 100, "cache": {"read": 8000, "write": 0}}}},
            # Step 2: text + tool -> assistant closes with step 1's usage (10k), then step 2 ends with 30k
            {"type": "session.text.started", "data": {"sessionID": "ses_root", "assistantMessageID": "s2", "ordinal": 0}},
            {"type": "session.text.delta", "data": {"sessionID": "ses_root", "assistantMessageID": "s2", "ordinal": 0, "delta": "Next..."}},
            {"type": "session.tool.called", "data": {"sessionID": "ses_root", "assistantMessageID": "s2", "id": "t2", "input": {"command": "pwd"}}},
            {"type": "session.step.ended", "data": {"sessionID": "ses_root", "assistantMessageID": "s2", "tokens": {"input": 5000, "output": 100, "cache": {"read": 25000, "write": 0}}}},
            # Step 3: tool-only -> ends with 80k
            {"type": "session.tool.called", "data": {"sessionID": "ses_root", "assistantMessageID": "s3", "id": "t3", "input": {"command": "id"}}},
            {"type": "session.step.ended", "data": {"sessionID": "ses_root", "assistantMessageID": "s3", "tokens": {"input": 10000, "output": 100, "cache": {"read": 70000, "write": 0}}}},
            # Step 4 fails
            {"type": "session.execution.failed", "data": {"sessionID": "ses_root", "error": {"message": "provider failed"}}},
        ):
            for ev in tr.feed(raw):
                await s_multi._handle(ev)
        check("11. early text + later tool-only steps reports latest single step (80,000), not stale 10k or 120k sum",
              s_multi.turns[-1]["context"], {"used": 80000, "window": 131072})

        # 9b. Child subagent usage only (no root step tokens) -> context.used MUST be None
        s_child = MemSession()
        tr_c = oc.Translator(s_child.id, "ses_root", context_windows={"custom-prov/glm-5.4": 131072})
        for ev in tr_c.reset_turn(model="custom-prov/glm-5.4"):
            await s_child._handle(ev)
        for raw in (
            {"type": "session.created", "data": {"sessionID": "ses_child", "parentID": "ses_root"}},
            {"type": "session.step.ended", "data": {"sessionID": "ses_child", "assistantMessageID": "mc1", "tokens": {"input": 50000, "output": 200, "cache": {"read": 90000, "write": 0}}}},
            {"type": "session.execution.failed", "data": {"sessionID": "ses_root", "error": {"message": "root failed"}}},
        ):
            for ev in tr_c.feed(raw):
                await s_child._handle(ev)
        check("12. child-only token usage never leaks into root context.used (stays None)",
              s_child.turns[-1]["context"], {"used": None, "window": 131072})

        # 9c. Raw OpenCode result with summed `usage` and NO `context_usage` and NO assistant usage -> None!
        s_raw = MemSession()
        await s_raw._handle({"type": "system", "subtype": "init", "provider": "opencode", "model": "custom-prov/glm-5.4"})
        await s_raw._handle({
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "provider": "opencode",
            "usage": {"input_tokens": 203927, "cache_read_input_tokens": 1774912, "output_tokens": 17970},
            "modelUsage": {},
            "result": "OpenCode stopped making progress.",
        })
        check("13. raw OpenCode result with only summed usage never sets context.used to sum (stays None)",
              s_raw.turns[-1]["context"], {"used": None, "window": None})

        # 9d. Defensive ThreadEngine check: num_turns=0 with error subtype marks immediately
        class FakeNumZeroSession:
            id = "sess-num0"
            agent = "ada"
            provider = "opencode"
            model = "custom-prov/glm-5.4"
            background_tasks = []
            turns = []
            seq = 0

            def __init__(self):
                self.subs = set()

            def save(self): pass
            def is_live(self): return True
            def working_behind(self): return False
            def status(self): return "done"
            def watch(self, q): self.subs.add(q)
            def unwatch(self, q): self.subs.discard(q)

            async def send_message(self, prompt, attachments=None):
                async def play():
                    await asyncio.sleep(0.01)
                    self.seq += 1
                    ev = {
                        "type": "result", "seq": self.seq, "parent_tool_use_id": None,
                        "provider": "opencode", "num_turns": 0, "is_error": False,
                        "subtype": "error_interrupted", "result": "Interrupted",
                    }
                    for q in list(self.subs):
                        q.put_nowait(ev)
                asyncio.create_task(play())

        class MiniBroker:
            stopping = False
            remote = False
            sessions = {}
            async def start_session(self, *a, **kw):
                s = FakeNumZeroSession()
                self.sessions[s.id] = s
                return s
            def load(self, sid): return self.sessions[sid]

        eng_nz = engine_mod.ThreadEngine(MiniBroker())
        t_nz = threads.create("ada", "NumZero error subtype")["id"]
        threads.update(t_nz, engines={"ada": "opencode"})
        eng_nz.post_person(t_nz, "Test num_turns=0 error subtype")
        await wait_idle(eng_nz, t_nz, "ada")
        marks_nz = eng_nz.marks_for(t_nz)
        check("14. num_turns=0 result with error_interrupted subtype marks thread immediately",
              (len(marks_nz), marks_nz[0].get("kind"), "Interrupted" in (marks_nz[0].get("error") or "")),
              (1, "provider_error", True))

    finally:
        oc.OPENCODE = saved_oc
        oc.login_state = saved_login
        threads.persona_defaults = saved_defaults
        ps.OpenCodeSession.LIVENESS_POLL_S = saved_poll
        ps.OpenCodeSession.INACTIVE_CONFIRM_POLLS = saved_confirm
        for s in list(broker.sessions.values()):
            if s.is_live():
                try:
                    await s.stop(reason="cleanup")
                except Exception:
                    pass
        shutil.rmtree(TMP, ignore_errors=True)

    if FAILS:
        print(f"\nFAILED ({len(FAILS)}): {', '.join(FAILS)}")
        sys.exit(1)
    print("\nALL PASSED")


if __name__ == "__main__":
    asyncio.run(main())
