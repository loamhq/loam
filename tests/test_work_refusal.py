#!/usr/bin/env python3
"""A work thread runs on its agent's work model; a Houshcode Claude 403 is named as the provider's refusal, not a sign-in.

Replays the 2026-12-13 incident (thread t-a32802e5): a thread marked work, an
agent with a work model, and a Claude turn through the second source that the
gateway refuses with a 403.
"""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who.capitalize(), **({"work_model": "hooshcode-gpt/gpt-6.2-sol"} if who == "iris" else {})}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402
OWNER, OWNER_NAME = cfg.lc.OWNER_ID, cfg.lc.OWNER_NAME

cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine
steps_mod = broker_mod.thread_steps

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:66} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def json(self):
        text = b"".join(self.chunks).decode()
        return int(text.split()[1]), json.loads(text.split("\r\n\r\n", 1)[1])

    def items(self):
        text = b"".join(self.chunks).decode()
        return [json.loads(line[6:]) for line in text.splitlines()
                if line.startswith("data: ")]


def text(t, model=None):
    message = {"content": [{"type": "text", "text": t}]}
    if model:
        message["model"] = model
    return {"type": "assistant", "parent_tool_use_id": None, "message": message}


def init(model=None):
    return {"type": "system", "subtype": "init", **({"model": model} if model else {})}


def result(n):
    return {"type": "result", "parent_tool_use_id": None, "num_turns": n}


class Session:
    n = 0

    def __init__(self, agent, provider):
        Session.n += 1
        self.agent, self.provider, self.id = agent, provider, f"sess-{Session.n}"
        self.model = None
        self.subs = set()
        self.script = []
        self.background_tasks = []
        self.behind = False
        self.turn_active = False
        self.alive = True
        self.thread_id = "019a-codex-thread" if provider == "codex" else None
        self.log = []
        self.seq = 0

    def save(self):
        pass

    def is_live(self):
        return self.alive

    def status(self):
        return "working" if self.turn_active else (
            "waiting" if self.working_behind() else "done")

    def watch(self, q):
        self.subs.add(q)

    def unwatch(self, q):
        self.subs.discard(q)

    def working_behind(self):
        return self.behind or bool(self.background_tasks)

    def replay(self, since):
        return [e for e in self.log if e["seq"] > since]

    def emit(self, ev):
        self.seq += 1
        ev = {**ev, "seq": self.seq}
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            self.turn_active = True
        if ev.get("type") == "result":
            self.turn_active = False
        self.log.append(ev)
        for q in list(self.subs):
            q.put_nowait(ev)

    def tasks(self, *names):
        """The harness's list of background tasks, whole, as it says it."""
        self.background_tasks = [{"task_id": n, "description": n} for n in names]
        self.emit({"type": "broker.background_tasks", "count": len(names),
                   "tasks": self.background_tasks})

    async def send_message(self, prompt, attachments=None):
        script, self.script = self.script or [init(), text("hi"), result(1)], []

        async def play():
            for ev in script:
                await asyncio.sleep(0.003)
                if callable(ev):
                    ev(self)
                else:
                    self.emit(ev)
        asyncio.get_running_loop().create_task(play())
        return 1


class Broker:
    def __init__(self):
        self.sessions = {}
        self.started = []
        self.next_script = []

    async def start_session(self, agent, session_id=None, resume=False,
                            provider=None, model=None):
        if session_id in self.sessions:
            return self.sessions[session_id]
        self.started.append((agent, provider, model))
        s = Session(agent, provider)
        s.model = model
        s.script = self.next_script
        self.next_script = []
        self.sessions[s.id] = s
        return s


async def call(server, method, path, payload=None, params=None):
    w = FakeWriter()
    try:
        await server.route(method, path, params or {}, payload or {}, w)
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.json()


async def settle(server, tid, rounds=400):
    for _ in range(rounds):
        await asyncio.sleep(0.01)
        if server.threads.settled(tid):
            return


def session_of(fake, persona):
    return next(s for s in fake.sessions.values() if s.agent == persona)


import loam_claude_alt as claude_alt  # noqa: E402
import loam_opencode as opencode  # noqa: E402
from unittest.mock import patch  # noqa: E402

ALT = {"configured": True, "ready": True, "reason": None, "source": "Houshcode",
       "prefix": "hooshcode", "config_dir": "/nonexistent", "launcher": "/nonexistent/claude",
       "binary": None, "version": None, "models": [{"id": "haiku", "name": "Haiku"}]}
GPT = "hooshcode-gpt/gpt-6.2-sol"
REFUSED = "Failed to authenticate. API Error: 403 Claude isn't available for you right now. Please contact your administrator."


def catalog(models):
    return {"connected": True, "auto_connected": False, "reason": None,
            "models": [{"id": m, "name": m} for m in models]}


def refusal_script():
    return [init(), {"type": "result", "subtype": "success", "is_error": True,
                     "result": REFUSED, "num_turns": 1, "parent_tool_use_id": None}]


async def say(server, fake, tid, script=None):
    fake.next_script = script or []
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "what is pending? @iris"})
    await settle(server, tid)
    await asyncio.sleep(0.05)


async def main():
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = Broker()
    server.broker = fake
    server.threads = engine_mod.ThreadEngine(fake)
    cat = catalog(["hooshcode-gpt/gpt-6.2-sol"])
    with (patch.object(opencode, "login_state", return_value=cat),
          patch.object(opencode, "read_models", return_value=cat["models"]),
          patch.object(claude_alt, "status", return_value=ALT)):
        # -- a work thread's member runs on the agent's work model -------------
        tid = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid, scope="work")
        await say(server, fake, tid)
        check("a work thread runs Iris on her work model, on the runtime it needs",
              fake.started[-1][1:], ("opencode", GPT))

        # -- the work model is not listed: the default runs, and the thread says so
        cat2 = catalog(["hooshcode/glm-5.3"])
        with (patch.object(opencode, "login_state", return_value=cat2),
              patch.object(opencode, "read_models", return_value=cat2["models"])):
            tid2 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
            threads.update(tid2, scope="work")
            await say(server, fake, tid2)
            lines = [m["text"] for m in threads.read(tid2)[1] if m.get("kind") == "system"]
            check("a passed-over work model reaches the thread as a line",
                  any(GPT in t and "was not used" in t for t in lines), True)
            check("...and the fallback is never a Houshcode Claude alias",
                  claude_alt.names_ours(fake.started[-1][2]), False)

        # -- a Houshcode Claude turn refused with 403 -------------------------
        tid3 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid3, scope="work", engines={"iris": "claude-code"},
                       models={"iris": "hooshcode/haiku"})
        await say(server, fake, tid3, refusal_script())
        mark = server.threads._marks_all().get(tid3, {}).get("iris") or {}
        check("a Houshcode 403 is marked as the provider's refusal, naming it",
              (mark.get("kind"), mark.get("refused_by")), ("provider_refused", "Houshcode"))
        lines = [m["text"] for m in threads.read(tid3)[1] if m.get("kind") == "system"]
        check("...and the thread says which provider refused and that signing in won't help",
              any("Houshcode refused" in t and "Signing in again will not help" in t for t in lines), True)

    # -- the same words from the official Claude stay a sign-in -----------------
    official = engine_mod.classify_turn_failure("iris", "claude-code", provider_error=REFUSED,
                                                model="opus")
    check("the official Claude's 403 stays the sign-in kind", official["kind"], "signin")
    alt = engine_mod.classify_turn_failure("iris", "claude-code", provider_error=REFUSED,
                                           model="hooshcode/haiku")
    check("a Houshcode Claude 403 is not a sign-in",
          (alt["kind"], alt["extra"].get("refused_by")), ("provider_refused", "Houshcode"))
    expired = engine_mod.classify_turn_failure(
        "iris", "claude-code", provider_error="Failed to authenticate: OAuth session expired",
        model="hooshcode/haiku")
    check("...but a Houshcode answer that is no refusal keeps its kind", expired["kind"], "signin")
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
