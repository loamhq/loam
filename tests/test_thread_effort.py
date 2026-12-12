#!/usr/bin/env python3
"""Exercise per-thread thinking-level (effort) persistence, validation, turn launch,
incompatible-model clearing, and reply metadata recording."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")

for who, card in (
    ("ada", {"name": "Ada", "model": "opus", "effort": "medium"}),
    ("bryn", {"name": "Bryn", "provider": "codex", "model": "gpt-6.1-sol"}),
    ("cleo", {"name": "Cleo", "provider": "antigravity", "model": "gemini-4-neon-high"}),
    ("nova", {"name": "Nova", "provider": "opencode"}),
):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(json.dumps(card))

(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402
import loam_thread_steps as thread_steps  # noqa: E402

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

# Deterministic catalogs across all 4 providers.
CODEX_MODELS = [
    {"id": "gpt-6.1-sol", "name": "GPT-6.1-Sol", "default": False,
     "efforts": ["low", "medium", "high", "xhigh", "max", "ultra"]},
    {"id": "gpt-6-luna", "name": "GPT-6-Luna", "default": True,
     "efforts": ["low", "medium", "high", "xhigh", "max"]},
]
AGY_MODELS = [
    {"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
    {"id": "gemini-4-neon-xhigh", "name": "Gemini 4 Neon (XHigh)"},
    {"id": "gemini-4-neon-medium", "name": "Gemini 4 Neon (Medium)"},
    {"id": "gemini-4-neon-low", "name": "Gemini 4 Neon (Low)"},
    {"id": "gemini-4-carbon-medium", "name": "Gemini 4 Carbon (Medium)"},
    {"id": "gemini-4-carbon-high", "name": "Gemini 4 Carbon (High)"},
    {"id": "gemini-4-carbon-low", "name": "Gemini 4 Carbon (Low)"},
    {"id": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen (High)"},
    {"id": "gemini-4-hydrogen-xhigh", "name": "Gemini 4 Hydrogen (XHigh)"},
    {"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen (Medium)"},
    {"id": "gemini-4-hydrogen-low", "name": "Gemini 4 Hydrogen (Low)"},
    {"id": "gemini-pro-orchestrator-neon", "name": "Orchestrator (Neon)"},
    {"id": "gemini-pro-orchestrator", "name": "Orchestrator (Carbon)"},
    {"id": "claude-opus-5-5-low", "name": "Claude Opus 5.5 (Low)"},
    {"id": "claude-opus-5-5-medium", "name": "Claude Opus 5.5 (Medium)"},
    {"id": "claude-opus-5-5-high", "name": "Claude Opus 5.5 (High)"},
    {"id": "claude-sonnet-5-5-low", "name": "Claude Sonnet 5.5 (Low)"},
    {"id": "claude-sonnet-5-5-medium", "name": "Claude Sonnet 5.5 (Medium)"},
    {"id": "claude-sonnet-5-5-high", "name": "Claude Sonnet 5.5 (High)"},
]
OC_MODELS = [
    {"id": "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro", "name": "Kimi K3.1 Pro",
     "default": True, "efforts": ["low", "medium", "high"]},
    {"id": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash", "name": "DeepSeek V4.1 Flash",
     "default": False, "efforts": []},
    {"id": "hooshcode-gpt/gpt-6.3-astra", "name": "GPT-6.3-Astra", "efforts": ["low", "high"]},
    {"id": "hooshcode/glm-5.3", "name": "GLM-5.3", "efforts": []},
]

broker_mod.codex.read_models = lambda: list(CODEX_MODELS)
broker_mod.codex.efforts = lambda: ["low", "medium", "high", "xhigh", "max", "ultra"]
broker_mod.codex.model_ok = lambda v: any(m["id"] == v for m in CODEX_MODELS)

broker_mod.agy.login_state = lambda fresh=False: {"connected": True, "models": list(AGY_MODELS), "reason": None}
broker_mod.agy.read_models = lambda: list(AGY_MODELS)

broker_mod.opencode.login_state = lambda fresh=False: {
    "connected": True, "models": list(OC_MODELS), "default_model": OC_MODELS[0]["id"], "reason": None}
broker_mod.opencode.read_models = lambda: list(OC_MODELS)
broker_mod.opencode.default_model = lambda: OC_MODELS[0]["id"]
broker_mod.opencode.model_ok = lambda v: any(m["id"] == v for m in OC_MODELS)

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:68} got={got!r}")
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


class FakeSession:
    n = 0

    def __init__(self, agent, provider, sid, model=None, effort=None):
        self.agent, self.provider, self.id = agent, provider, sid
        self.model = model
        self.effort = effort
        self.subs = set()
        self.choices = []
        self.launches = []
        self.seq = 0
        self.background_tasks = []

    def save(self):
        pass

    def watch(self, q):
        self.subs.add(q)

    def unwatch(self, q):
        self.subs.discard(q)

    def working_behind(self):
        return False

    async def set_choices(self, changes):
        self.choices.append(dict(changes))
        for k, v in changes.items():
            setattr(self, k, v)
        return []

    async def send_message(self, prompt, attachments=None):
        self.launches.append({"model": self.model, "effort": self.effort})
        self.seq += 1
        default_model = broker_mod.opencode.default_model() if self.provider == "opencode" else "claude-opus-5-5"
        events = [
            {"type": "assistant", "seq": self.seq, "parent_tool_use_id": None,
             "message": {"model": self.model or default_model,
                         "content": [{"type": "text", "text": f"reply at {self.effort}"}]}},
            {"type": "result", "seq": self.seq + 1, "parent_tool_use_id": None,
             "usage": {"input_tokens": 100, "output_tokens": 20},
             "duration_ms": 500, "total_cost_usd": 0.005, "is_error": False},
        ]
        self.seq += 1
        for ev in events:
            for q in list(self.subs):
                q.put_nowait(ev)


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.start_calls = []

    async def start_session(self, agent, session_id=None, resume=False,
                            provider=None, model=None, effort=None):
        self.start_calls.append({
            "agent": agent, "resume": resume, "provider": provider,
            "model": model, "effort": effort,
        })
        if resume and session_id in self.sessions:
            return self.sessions[session_id]
        FakeSession.n += 1
        sid = session_id or f"s{FakeSession.n}"
        s = FakeSession(agent, provider or "claude-code", sid, model=model, effort=effort)
        self.sessions[sid] = s
        return s


async def main():
    broker = FakeBroker()
    server = broker_mod.Server(broker)

    async def call(method, path, body=None):
        w = FakeWriter()
        try:
            await server.route(method, path, {}, body or {}, w)
        except (broker_mod.BrokerError, threads.ThreadError) as exc:
            return exc.status, {"error": exc.message}
        return w.json()

    async def settle(tid, rounds=300):
        for _ in range(rounds):
            await asyncio.sleep(0.01)
            if server.threads.settled(tid):
                return

    # 1. Create thread with Ada (profile: claude-code, model=opus, effort=medium)
    code, row = await call("POST", "/v1/threads", {"persona": "ada", "title": "Effort test"})
    tid = row["id"]
    ada = row["members"][0]
    check("new thread exposes effort=None and profile default_model/default_effort",
          (code, ada["effort"], ada["default_model"], ada["default_effort"]),
          (201, None, "opus", "medium"))

    # 2. First turn inherits agent profile effort ("medium") and records it on reply + steps
    code, _ = await call("POST", f"/v1/threads/{tid}/messages", {"text": "First turn"})
    await settle(tid)
    _, got = await call("GET", f"/v1/threads/{tid}")
    m2 = got["messages"][-1]
    step_entries = thread_steps.read(tid, m2["id"])
    check("inherited profile effort launches turn and persists on reply & steps",
          (code, broker.start_calls[-1]["effort"], m2.get("effort"),
           step_entries[m2["id"]].get("effort")),
          (200, "medium", "medium", "medium"))

    # 3. PATCH sets thread effort override ("max"), persists in frontmatter and GET/list
    code, patched = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"ada": "max"}})
    threads._CACHE.clear()
    _, reloaded = await call("GET", f"/v1/threads/{tid}")
    _, listed = await call("GET", "/v1/threads")
    listed_row = next(r for r in listed["threads"] if r["id"] == tid)
    front_text = threads.record_path(tid).read_text("utf-8")
    check("PATCH effort persists to frontmatter, GET, and list",
          (code, patched["members"][0]["effort"], reloaded["thread"]["members"][0]["effort"],
           listed_row["members"][0]["effort"], "efforts: {ada: max}" in front_text),
          (200, "max", "max", "max", True))

    # 4. Next turn applies thread override ("max") via set_choices on the resident session
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "Second turn"})
    await settle(tid)
    threads._CACHE.clear()
    _, got2 = await call("GET", f"/v1/threads/{tid}")
    ada_replies = [m for m in got2["messages"] if m["author"] == "ada"]
    sess = next(iter(broker.sessions.values()))
    check("second turn uses thread effort max while keeping earlier reply at medium",
          ({"effort": "max"} in sess.choices, [m.get("effort") for m in ada_replies]),
          (True, ["medium", "max"]))

    # 5. Clear Ada's profile effort and thread override -> session.effort clears to None
    (TMP / "ai-labs" / "ada" / "agent.json").write_text(json.dumps({"name": "Ada", "model": "opus"}))
    code, cleared = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"ada": None}})
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "Third turn"})
    await settle(tid)
    _, got3 = await call("GET", f"/v1/threads/{tid}")
    m_third = [m for m in got3["messages"] if m["author"] == "ada"][-1]
    check("clearing thread effort clears session.effort and omits effort on reply",
          (code, cleared["members"][0]["effort"], {"effort": None} in sess.choices, m_third.get("effort")),
          (200, None, True, None))

    # 6. Invalid effort is refused (400)
    code, err = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"ada": "turbo"}})
    check("invalid effort on Claude is refused with 400", (code, "effort" in err["error"]), (400, True))

    # 7. Codex incompatible model switch clears thread effort automatically (ultra -> gpt-6-luna)
    await call("PATCH", f"/v1/threads/{tid}", {"add": ["bryn"]})
    code1, r1 = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"bryn": "ultra"}})
    bryn1 = next(m for m in r1["members"] if m["persona"] == "bryn")
    code2, r2 = await call("PATCH", f"/v1/threads/{tid}", {"model": {"bryn": "gpt-6-luna"}})
    bryn2 = next(m for m in r2["members"] if m["persona"] == "bryn")
    code3, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"bryn": "ultra"}})
    check("Codex ultra effort clears when switching to gpt-6-luna and is refused on gpt-6-luna",
          (code1, bryn1["effort"], code2, bryn2["effort"], code3),
          (200, "ultra", 200, None, 400))

    # 8. Antigravity: generic parsing, variant resolution, thread effort override & inheritance
    agy_mod = broker_mod.agy
    check("agy.split_model parses level-encoded IDs and leaves non-suffixed IDs intact",
          (agy_mod.split_model("gemini-4-neon-xhigh"),
           agy_mod.split_model("claude-opus-5-5-medium"),
           agy_mod.split_model("gemini-pro-orchestrator-neon")),
          (("gemini-4-neon", "xhigh"), ("claude-opus-5-5", "medium"),
           ("gemini-pro-orchestrator-neon", None)))
    check("agy.efforts_for returns sorted per-family levels and [] for level-less orchestrator",
          (agy_mod.efforts_for("gemini-4-neon-high", AGY_MODELS),
           agy_mod.efforts_for("gemini-4-carbon-medium", AGY_MODELS),
           agy_mod.efforts_for("claude-opus-5-5-low", AGY_MODELS),
           agy_mod.efforts_for("gemini-pro-orchestrator-neon", AGY_MODELS)),
          (["low", "medium", "high", "xhigh"],
           ["low", "medium", "high"],
           ["low", "medium", "high"],
           []))
    check("agy.resolve_variant maps variant/base to concrete ID, drops effort on level-less orchestrator",
          (agy_mod.resolve_variant("gemini-4-neon-high", "xhigh", AGY_MODELS),
           agy_mod.resolve_variant("gemini-4-neon", "low", AGY_MODELS),
           agy_mod.resolve_variant("gemini-pro-orchestrator-neon", "xhigh", AGY_MODELS)),
          (("gemini-4-neon-xhigh", None),
           ("gemini-4-neon-low", None),
           ("gemini-pro-orchestrator-neon", None)))
    argv_variant = agy_mod.argv("hi", None, "gemini-4-neon-high", "xhigh")
    argv_family = agy_mod.argv("hi", None, "gemini-4-neon", "low")
    argv_orch = agy_mod.argv("hi", None, "gemini-pro-orchestrator-neon", "xhigh")
    check("agy.argv: level-suffixed, family, and level-less orchestrator all omit --effort",
          (argv_variant[argv_variant.index("--model") + 1], "--effort" in argv_variant,
           argv_family[argv_family.index("--model") + 1], "--effort" in argv_family,
           argv_orch[argv_orch.index("--model") + 1], "--effort" in argv_orch),
          ("gemini-4-neon-xhigh", False,
           "gemini-4-neon-low", False,
           "gemini-pro-orchestrator-neon", False))

    await call("PATCH", f"/v1/threads/{tid}", {"add": ["cleo"]})
    # Cleo's profile is gemini-4-neon-high; overriding ONLY Thinking to xhigh keeps model=None
    # and runs gemini-4-neon-xhigh (with session effort=None) while recording effort=xhigh on reply.
    code_neon_x, r_neon_x = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "xhigh"}})
    cleo_neon_x = next(m for m in r_neon_x["members"] if m["persona"] == "cleo")
    code_neon_bad, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "max"}})
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "@cleo hello at xhigh"})
    await settle(tid)
    _, got4 = await call("GET", f"/v1/threads/{tid}")
    cleo_reply1 = [m for m in got4["messages"] if m["author"] == "cleo"][-1]
    cleo_steps1 = thread_steps.read(tid, cleo_reply1["id"])
    check("Antigravity Neon thread effort override runs concrete variant and records effort",
          (code_neon_x, cleo_neon_x["model"], cleo_neon_x["effort"], code_neon_bad,
           broker.start_calls[-1]["model"], broker.start_calls[-1]["effort"],
           cleo_reply1.get("model"), cleo_reply1.get("effort"),
           cleo_steps1[cleo_reply1["id"]].get("effort")),
          (200, None, "xhigh", 400,
           "gemini-4-neon-xhigh", None,
           "gemini-4-neon-xhigh", "xhigh", "xhigh"))

    # Switching from Neon (at xhigh) to Carbon (low/medium/high) clears incompatible xhigh automatically
    code_carbon, r_carbon = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"cleo": "gemini-4-carbon-high"},
    })
    cleo_carbon = next(m for m in r_carbon["members"] if m["persona"] == "cleo")
    code_carbon_xhigh, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "xhigh"}})
    code_carbon_low, r_carbon_low = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "low"}})
    cleo_carbon_low = next(m for m in r_carbon_low["members"] if m["persona"] == "cleo")
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "@cleo carbon low"})
    await settle(tid)
    _, got5 = await call("GET", f"/v1/threads/{tid}")
    cleo_reply2 = [m for m in got5["messages"] if m["author"] == "cleo"][-1]
    check("Antigravity switch Neon xhigh -> Carbon clears xhigh, refuses xhigh, runs Carbon low",
          (code_carbon, cleo_carbon["effort"], code_carbon_xhigh,
           code_carbon_low, cleo_carbon_low["effort"],
           cleo_reply2.get("model"), cleo_reply2.get("effort")),
          (200, None, 400, 200, "low", "gemini-4-carbon-low", "low"))

    # Clearing model & effort back to None restores Cleo's profile inheritance (gemini-4-neon-high)
    code_reset, r_reset = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"cleo": None}, "effort": {"cleo": None},
    })
    cleo_reset = next(m for m in r_reset["members"] if m["persona"] == "cleo")
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "@cleo back to default"})
    await settle(tid)
    _, got6 = await call("GET", f"/v1/threads/{tid}")
    cleo_reply3 = [m for m in got6["messages"] if m["author"] == "cleo"][-1]
    check("clearing Antigravity overrides restores profile default variant and recorded effort",
          (code_reset, cleo_reset["model"], cleo_reset["effort"],
           cleo_reply3.get("model"), cleo_reply3.get("effort")),
          (200, None, None, "gemini-4-neon-high", "high"))

    # Level-less Antigravity model (Orchestrator) refuses effort and runs with effort=None
    code_orch_bad, _ = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"cleo": "gemini-pro-orchestrator-neon"},
        "effort": {"cleo": "max"},
    })
    code_orch, r_orch = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"cleo": "gemini-pro-orchestrator-neon"},
    })
    cleo_orch = next(m for m in r_orch["members"] if m["persona"] == "cleo")
    await call("POST", f"/v1/threads/{tid}/messages", {"text": "@cleo orchestrator turn"})
    await settle(tid)
    _, got7 = await call("GET", f"/v1/threads/{tid}")
    cleo_reply4 = [m for m in got7["messages"] if m["author"] == "cleo"][-1]
    check("Antigravity Orchestrator refuses effort and runs with effort=None",
          (code_orch_bad, code_orch, cleo_orch["model"], cleo_orch["effort"],
           broker.start_calls[-1]["model"], broker.start_calls[-1]["effort"],
           cleo_reply4.get("model"), cleo_reply4.get("effort")),
          (400, 200, "gemini-pro-orchestrator-neon", None,
           "gemini-pro-orchestrator-neon", None,
           "gemini-pro-orchestrator-neon", None))

    # Antigravity Claude variants behave identically (low/medium/high; xhigh refused)
    code_ac, r_ac = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"cleo": "claude-opus-5-5-high"},
    })
    cleo_ac = next(m for m in r_ac["members"] if m["persona"] == "cleo")
    code_ac_bad, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "xhigh"}})
    code_ac_med, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"cleo": "medium"}})
    check("Antigravity Claude Opus 5.5 clears incompatible max, refuses xhigh, accepts medium",
          (code_ac, cleo_ac["effort"], code_ac_bad, code_ac_med),
          (200, None, 400, 200))

    # 9. Engine switch clears effort too
    await call("PATCH", f"/v1/threads/{tid}", {"effort": {"ada": "high"}})
    code_eng, r_eng = await call("PATCH", f"/v1/threads/{tid}", {"engine": {"ada": "codex"}})
    ada_eng = next(m for m in r_eng["members"] if m["persona"] == "ada")
    check("engine switch clears thread effort override",
          (code_eng, ada_eng["engine"], ada_eng["effort"]),
          (200, "codex", None))

    # 10. OpenCode: model with efforts accepts effort; switching to model with efforts:[] clears & refuses
    await call("PATCH", f"/v1/threads/{tid}", {"add": ["nova"]})
    code_oc1, r_oc1 = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"nova": "high"}})
    nova1 = next(m for m in r_oc1["members"] if m["persona"] == "nova")
    code_oc2, r_oc2 = await call("PATCH", f"/v1/threads/{tid}", {
        "model": {"nova": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash"}})
    nova2 = next(m for m in r_oc2["members"] if m["persona"] == "nova")
    code_oc3, _ = await call("PATCH", f"/v1/threads/{tid}", {"effort": {"nova": "high"}})
    check("OpenCode effort works on reasoning model, clears and refuses on non-reasoning model",
          (code_oc1, nova1["effort"], code_oc2, nova2["effort"], code_oc3),
          (200, "high", 200, None, 400))

    # Follow the picker's PATCH bodies through the real broker into a fake session.
    gpt, glm = OC_MODELS[-2]["id"], OC_MODELS[-1]["id"]
    card = TMP / "ai-labs" / "ada" / "agent.json"
    card.write_text(json.dumps({"name": "Ada", "provider": "claude-code", "model": "opus", "work_model": gpt}))
    _, work = await call("POST", "/v1/threads", {"persona": "ada", "title": "Work choices"})
    path = f"/v1/threads/{work['id']}"
    await call("PATCH", path, {"scope": "work"})

    async def work_turn():
        status, _ = await call("POST", f"{path}/messages", {"text": "A fixture turn"})
        assert status == 200
        await settle(work["id"])
        _, row = await call("GET", path)
        reply = [m for m in row["messages"] if m["author"] == "ada"][-1]
        return reply.get("engine"), reply.get("model"), reply.get("effort")

    check("a work thread inherits the agent's Houshcode choice at dispatch",
          await work_turn(), ("opencode", gpt, None))
    code, _ = await call("PATCH", path, {"engine": {"ada": "opencode"}, "model": {"ada": gpt}, "effort": {"ada": "high"}})
    threads._CACHE.clear()
    _, row = await call("GET", path)
    picked = row["thread"]["members"][0]
    check("an inherited work model's thinking override saves the runtime and dispatches high",
          (code, picked["engine_override"], picked["model"], picked["effort"], await work_turn()),
          (200, "opencode", gpt, "high", ("opencode", gpt, "high")))
    await call("PATCH", path, {"engine": {"ada": "opencode"}, "model": {"ada": glm}, "effort": {"ada": None}})
    check("switching to Houshcode GLM dispatches without GPT thinking",
          await work_turn(), ("opencode", glm, None))
    await call("PATCH", path, {"engine": {"ada": "opencode"}, "model": {"ada": None}, "effort": {"ada": None}})
    check("switching back to direct OpenCode dispatches its regular model",
          await work_turn(), ("opencode", OC_MODELS[0]["id"], None))
    await call("PATCH", path, {"engine": {"ada": None}, "model": {"ada": None}, "effort": {"ada": None}})
    check("clearing the thread choices returns to the inherited work model",
          await work_turn(), ("opencode", gpt, None))

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    asyncio.run(main())
