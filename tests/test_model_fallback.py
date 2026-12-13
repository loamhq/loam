#!/usr/bin/env python3
"""A turn whose model fails is run once more on the next best model, and one quiet line says so.

The owner, 2026-12-14: "when a model doesn't work for any reason,
automatically switch to the next best available model, but report back to
me in the right way." lib/loam_fallback.py chooses; lib/loam_thread_engine.py
re-runs the turn and writes the line. Covers each failure kind (refusal,
sign-in, quota, not listed, network), the scope rules (a personal thread never
falls to Houshcode; ChatGPT only last and under its reserve's ceiling), the
"nothing qualifies" mark, a model known down, three failures a day, and a
fallback that fails too.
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
os.environ["LOAM_FALLBACK"] = "on"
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
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}")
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
        self.scripts = {}       # model -> the script its session plays once
        self.raise_for = {}     # model -> an exception its start raises

    async def start_session(self, agent, session_id=None, resume=False,
                            provider=None, model=None, **_kw):
        if session_id in self.sessions:
            return self.sessions[session_id]
        self.started.append((agent, provider, model))
        if model in self.raise_for:
            raise self.raise_for[model]
        if model in self.scripts:
            self.next_script = self.scripts.pop(model)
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


import loam_budget as budget  # noqa: E402
import loam_claude_alt as claude_alt  # noqa: E402
import loam_fallback as fallback  # noqa: E402
import loam_opencode as opencode  # noqa: E402
from unittest.mock import patch  # noqa: E402

ALT = {"configured": True, "ready": True, "reason": None, "source": "Houshcode",
       "prefix": "hooshcode", "config_dir": "/nonexistent", "launcher": "/nonexistent/claude",
       "binary": None, "version": None,
       "models": [{"id": "haiku", "name": "Haiku"}, {"id": "opus", "name": "Opus"}]}
GPT = "hooshcode-gpt/gpt-6.2-sol"
GLM = "hooshcode/glm-5.4"
REFUSED = "Failed to authenticate. API Error: 403 Claude isn't available for you right now. Please contact your administrator."
NOW = time.time()
ALL_UP = {p.id: (True, None) for p in budget.POOLS}


def catalog(models):
    return {"connected": True, "auto_connected": False, "reason": None,
            "models": [{"id": m, "name": "Houshcode · " + m.split("/", 1)[1].upper()} for m in models]}


def meter(five=None, week=0.1):
    windows = [{"name": "seven_day", "used": week, "span": 7 * 86400, "resets_at": NOW + 3 * 86400}]
    if five is not None:
        windows.append({"name": "five_hour", "used": five, "span": 5 * 3600, "resets_at": NOW + 3600})
    return {"source": "test", "seen_at": NOW - 60, "windows": windows}


def pick(engine, model, kind="provider_error", work=False, up=None, meters=None, down=None):
    avail = {p.id: ((p.id in up) if up is not None else True, None if up is None or p.id in up else "off")
             for p in budget.POOLS}
    return fallback.pick(engine, model, kind=kind, work=work, available=avail,
                         down_fn=down or (lambda e, m: None), meters=meters or {},
                         reserves=budget.RESERVE_DEFAULTS, listed=lambda p, m: True, now=NOW)


def choice(got):
    return (got["engine"], got["model"])


def selection():
    print("-- the choice, per failure kind --")
    got = pick("claude-code", "hooshcode/haiku", "provider_refused", work=True)
    check("refusal: Houshcode Haiku in a work thread -> Houshcode GPT", choice(got), ("opencode", GPT))
    got = pick("claude-code", "claude-opus-5-5", "signin")
    check("sign-in: the official Claude signed out (personal) -> Gemini, not the same account",
          choice(got), ("antigravity", "gemini-4-hydrogen-high"))
    got = pick("opencode", GPT, "limit", work=True)
    check("quota: Houshcode GPT out of usage (work) -> official Claude, same class",
          choice(got), ("claude-code", "claude-opus-5-5"))
    got = pick("claude-code", "hooshcode/opus", "not_listed", work=True)
    check("not listed: Houshcode Opus (work) -> Houshcode GPT", choice(got), ("opencode", GPT))
    got = pick("codex", "gpt-6.2-sol", "network_error")
    check("network: ChatGPT unreachable (personal) -> official Claude", choice(got),
          ("claude-code", "claude-opus-5-5"))
    got = pick("opencode", GPT, "network_error", work=True)
    check("network: Houshcode GPT unreachable -> not its own account again",
          got["pool"] != "houshcode-gpt", True)
    got = pick("claude-code", "hooshcode/haiku", "provider_refused", work=True,
               up={"houshcode-claude"})
    check("Houshcode Claude is never chosen automatically", got["engine"], None)

    print("-- scope --")
    got = pick("claude-code", "claude-opus-5-5", "limit", work=False,
               up={"claude", "houshcode-gpt", "houshcode-open", "houshcode-claude"})
    check("a personal thread never falls to Houshcode: nothing qualifies", got["engine"], None)
    check("...and the reason says why", "no other model can answer now" in got["why"], True)
    got = pick("claude-code", "claude-opus-5-5", "limit", work=True,
               up={"claude", "houshcode-gpt"})
    check("the same failure in a work thread takes Houshcode", choice(got), ("opencode", GPT))
    got = pick("opencode", "hooshcode-gpt/gpt-6.3-astra", "not_listed", work=True,
               up={"claude", "houshcode-gpt", "houshcode-open", "codex"})
    check("an unlisted model: the same pool's other model may answer", choice(got), ("opencode", GPT))
    got = pick("opencode", GPT, "provider_error", work=True, up={"claude", "houshcode-gpt", "houshcode-open", "codex"})
    check("a work thread prefers official Claude to a lighter Houshcode model",
          choice(got), ("claude-code", "claude-opus-5-5"))
    got = pick("opencode", GPT, "limit", work=True, up={"houshcode-open", "codex"})
    check("a lighter model only when nothing of the class is up (and before ChatGPT)",
          choice(got), ("opencode", GLM))
    got = pick("claude-code", "hooshcode/haiku", "provider_refused", work=True)
    check("a light request (Haiku) gets a quick-tier model", got["effort"], "medium")

    print("-- ChatGPT, the owner's reserve --")
    got = pick("claude-code", "claude-opus-5-5", "limit", up={"claude", "antigravity", "codex"})
    check("ChatGPT comes after every other model", got["pool"], "antigravity")
    got = pick("claude-code", "claude-opus-5-5", "limit", up={"claude", "codex"},
               meters={"codex": meter(five=0.60)})
    check("ChatGPT when nothing else is up, at 60% of its 5h window", got["pool"], "codex")
    got = pick("claude-code", "claude-opus-5-5", "limit", up={"claude", "codex"},
               meters={"codex": meter(five=0.72)})
    check("never past 70% of ChatGPT's 5h window", got["engine"], None)
    check("...and the reason names the reserve", "owner reserve" in (got["why"] or ""), True)
    got = pick("claude-code", "claude-opus-5-5", "limit", up={"claude", "antigravity", "codex"},
               meters={"antigravity": meter(week=0.99)})
    check("a full meter keeps a pool out", got["pool"], "codex")
    got = pick("claude-code", "claude-opus-5-5", "limit",
               down=lambda e, m: {"kind": "limit"} if e == "antigravity" else None)
    check("a model known down is passed over", got["pool"], "codex")
    got = pick("claude-code", "opus", "provider_error")
    check("an unnamed error on an alias is not retried on the same account",
          got["pool"], "antigravity")

    print("-- words --")
    with (patch.object(opencode, "read_models", return_value=catalog([GPT])["models"]),
          patch.object(claude_alt, "status", return_value=ALT)):
        claude_alt._cache = None if hasattr(claude_alt, "_cache") else None
        line = fallback.note(("claude-code", "hooshcode/haiku"), ("opencode", GPT), "provider_refused")
        check("the line names both models readably, no ids",
              line, "Haiku (Houshcode) refused this turn; answered on GPT-6.2-SOL (Houshcode).")
    check("an official id reads as a name", fallback.name("claude-code", "claude-opus-5-5"),
          "Claude Opus 5.5")
    known = fallback.note(("claude-code", "claude-opus-5-5"), ("antigravity", "gemini-x"), "limit", known=True)
    check("a model known down: said as such", known.startswith("Claude Opus 5.5 is out of usage for now;"), True)
    run = fallback.note(("codex", "gpt-6.2-sol"), ("claude-code", "claude-opus-5-5"), "signin",
                        what="this run")
    check("a run (wake, cron, reviewer) says 'ran on'", run.endswith("ran on Claude Opus 5.5."), True)

    print("-- failures remembered, one notification a day --")
    sent = []
    notify = lambda text, **kw: sent.append(text)  # noqa: E731
    for i in range(4):
        fallback.note_failure("claude-code", "hooshcode/sonnet", "provider_refused", REFUSED,
                              used=("opencode", GPT), now=NOW + i, notify=notify)
    check("three failures in a day send one notification, not one per turn", len(sent), 1)
    check("...naming the model and what is used instead",
          "Sonnet" in sent[0] and "3 times today" in sent[0] and "instead" in sent[0], True)
    check("a model that just failed is down", (fallback.failed_lately(
        "claude-code", "hooshcode/sonnet", now=NOW + 5) or {}).get("kind"), "provider_refused")
    check("...and not once its time has passed", fallback.failed_lately(
        "claude-code", "hooshcode/sonnet", now=NOW + 3600), None)
    fallback.note_ok("claude-code", "hooshcode/sonnet", now=NOW + 10)
    check("an answer since clears it", fallback.failed_lately(
        "claude-code", "hooshcode/sonnet", now=NOW + 11), None)


def refusal_script():
    return [init(), {"type": "result", "subtype": "success", "is_error": True,
                     "result": REFUSED, "num_turns": 1, "parent_tool_use_id": None}]


def error_script(words):
    return [init(), {"type": "result", "subtype": "error_during_execution", "is_error": True,
                     "result": words, "num_turns": 1, "parent_tool_use_id": None}]


async def say(server, fake, tid, text="what is pending? @iris"):
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": text})
    await settle(server, tid)
    await asyncio.sleep(0.05)


def system_lines(tid):
    return [m["text"] for m in threads.read(tid)[1] if m.get("kind") == "system"]


def replies(tid):
    return [m for m in threads.read(tid)[1] if m.get("author") == "iris"]


async def engine():
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = Broker()
    server.broker = fake
    server.threads = engine_mod.ThreadEngine(fake)
    cat = catalog([GPT, GLM])
    up = {p.id: (p.id in ("houshcode-gpt", "claude", "houshcode-claude"), None) for p in budget.POOLS}
    with (patch.object(opencode, "login_state", return_value=cat),
          patch.object(opencode, "read_models", return_value=cat["models"]),
          patch.object(claude_alt, "status", return_value=ALT),
          patch.object(budget, "available", return_value=up),
          patch.object(budget, "read_meters", return_value={}),
          patch.object(budget, "settings", return_value=budget.RESERVE_DEFAULTS),
          patch.object(budget, "_listed", lambda p, m: True),
          patch.object(fallback, "_notify", lambda *a, **k: None)):
        print("-- a work thread pinned to Houshcode Haiku, refused --")
        tid = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid, scope="work", engines={"iris": "claude-code"},
                       models={"iris": "hooshcode/haiku"})
        fake.scripts["hooshcode/haiku"] = refusal_script()
        await say(server, fake, tid)
        check("the refused turn ran again on the next best model",
              fake.started[-2:], [("iris", "claude-code", "hooshcode/haiku"), ("iris", "opencode", GPT)])
        msgs = threads.read(tid)[1]
        said = [m for m in msgs if m.get("author") == "iris"]
        check("the owner got an answer in the same turn", [m["text"] for m in said], ["hi"])
        check("...recorded under the model that answered", said[-1].get("model"), GPT)
        tail = [m for m in msgs if m.get("kind") == "system"]
        check("one quiet line under the answer, readable, no ids",
              [m["text"] for m in tail], ["Haiku (Houshcode) refused this turn; answered on GPT-6.2-SOL (Houshcode)."])
        check("...after the answer", msgs.index(tail[-1]) > msgs.index(said[-1]), True)
        check("no mark on the turn (no card)", server.threads._marks_all().get(tid, {}).get("iris"), None)
        meta = threads.read(tid)[0]
        check("the thread's saved model is not changed", (meta.get("models") or {}).get("iris"),
              "hooshcode/haiku")

        print("-- the next turn: Haiku is known down, straight to the fallback --")
        await say(server, fake, tid, "and now? @iris")
        check("no second try on the refusing model", fake.started[-1], ("iris", "opencode", GPT))
        check("...and it is still said in one line",
              system_lines(tid)[-1], "Haiku (Houshcode) is refusing for now; answered on GPT-6.2-SOL (Houshcode).")

        print("-- a session that will not start (raised) falls back too --")
        tid2 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid2, scope="work", engines={"iris": "claude-code"},
                       models={"iris": "hooshcode/opus"})
        fake.raise_for["hooshcode/opus"] = RuntimeError("Houshcode does not list hooshcode/opus right now")
        await say(server, fake, tid2)
        check("a start that raised ran on the fallback", fake.started[-1], ("iris", "opencode", GPT))
        check("...with its line", system_lines(tid2)[-1].endswith("answered on GPT-6.2-SOL (Houshcode)."), True)
        del fake.raise_for["hooshcode/opus"]

        print("-- a personal thread with a Houshcode pick --")
        tid3 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid3, engines={"iris": "opencode"}, models={"iris": GPT})
        await say(server, fake, tid3)
        check("answers on an official model, never Houshcode", fake.started[-1][1:], ("claude-code", "claude-opus-5-5"))
        check("...and says why in one line", system_lines(tid3)[-1],
              "GPT-6.2-SOL (Houshcode) is for work only and this thread is not marked work; answered on Claude Opus 5.5.")

        print("-- the fallback fails too --")
        tid4 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid4, scope="work", engines={"iris": "claude-code"},
                       models={"iris": "claude-opus-5-4"})
        fake.scripts["claude-opus-5-4"] = error_script("API Error: 529 overloaded")
        fake.scripts[GPT] = error_script("API Error: 500 internal server error")
        await say(server, fake, tid4)
        mark = server.threads._marks_all().get(tid4, {}).get("iris") or {}
        check("retried once only, and not on the same account",
              [s[2] for s in fake.started[-2:]], ["claude-opus-5-4", GPT])
        check("the mark names the first failure and the fallback's",
              mark.get("text", "").startswith("Claude Opus 5.4 failed first; Loam tried GPT-6.2-SOL (Houshcode), and Iris's turn failed:"), True)
        check("...and no line in the thread", system_lines(tid4), [])

    print("-- nothing qualifies --")
    none = {p.id: (False, "off") for p in budget.POOLS}
    with (patch.object(opencode, "login_state", return_value=cat),
          patch.object(opencode, "read_models", return_value=cat["models"]),
          patch.object(claude_alt, "status", return_value=ALT),
          patch.object(budget, "available", return_value=none),
          patch.object(budget, "read_meters", return_value={}),
          patch.object(budget, "settings", return_value=budget.RESERVE_DEFAULTS),
          patch.object(fallback, "_notify", lambda *a, **k: None)):
        tid5 = (await call(server, "POST", "/v1/threads", {"persona": "iris"}))[1]["id"]
        threads.update(tid5, scope="work", engines={"iris": "claude-code"},
                       models={"iris": "hooshcode/fable"})
        fake.scripts["hooshcode/fable"] = refusal_script()
        n = len(fake.started)
        await say(server, fake, tid5)
        mark = server.threads._marks_all().get(tid5, {}).get("iris") or {}
        check("nothing else is up: one try", len(fake.started) - n, 1)
        check("the honest mark stays, and says nothing else could answer",
              (mark.get("kind"), mark.get("text", "").endswith("No other model could answer instead.")),
              ("provider_refused", True))
        check("...with today's refusal line in the thread",
              any("Houshcode refused this turn" in t for t in system_lines(tid5)), True)


async def main():
    selection()
    await engine()
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
