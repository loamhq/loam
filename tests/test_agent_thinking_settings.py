#!/usr/bin/env python3
"""Exercise agent-accessible thinking-level and schedule model/effort settings
through `bin/settings` itself across all four providers, including refusals,
unattended wake behavior, Antigravity level-encoded model preservation, and
wake lane resolution."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "schedules")

for who, card in (
    ("ada", {"name": "ada", "display": "Ada", "provider": "claude-code", "model": "sonnet", "effort": "medium"}),
    ("bryn", {"name": "bryn", "display": "Bryn", "provider": "codex", "model": "gpt-6.1-sol"}),
    # Cleo mirrors the 17 Dec regression setup: Antigravity agent with default effort="high" in agent.json
    ("cleo", {"name": "cleo", "display": "Cleo", "provider": "antigravity", "effort": "high"}),
    ("dana", {"name": "dana", "display": "Dana", "provider": "antigravity", "model": "gemini-4-neon-high"}),
    ("nova", {"name": "nova", "display": "Nova", "provider": "opencode", "model": "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro", "effort": "medium"}),
):
    (TMP / "ai-labs" / who / "crons").mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(json.dumps(card), encoding="utf-8")

(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)
(TMP / "vault" / "System").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_cron  # noqa: E402
import loam_profile  # noqa: E402
import loam_provider_defaults as providers  # noqa: E402
import loam_schedule as ls  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_activity as activity  # noqa: E402

loam_cron.AI_LABS = TMP / "ai-labs"
loam_cron.VAULT = TMP / "vault"
loam_cron.UNIT_DIR = TMP / "units"
loam_cron.UNIT_DIR.mkdir(parents=True)
ls.WRITE_PAGE = False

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
    {"id": "gemini-4-carbon-high", "name": "Gemini 4 Carbon (High)"},
    {"id": "gemini-4-carbon-low", "name": "Gemini 4 Carbon (Low)"},
    {"id": "gemini-pro-orchestrator-neon", "name": "Orchestrator (Neon)"},
]
OC_MODELS = [
    {"id": "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro", "name": "Kimi K3.1 Pro",
     "default": True, "efforts": ["low", "medium", "high"]},
    {"id": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash", "name": "DeepSeek V4.1 Flash",
     "default": False, "efforts": []},
]

broker_mod.codex.read_models = lambda: list(CODEX_MODELS)
broker_mod.codex.efforts = lambda: ["low", "medium", "high", "xhigh", "max", "ultra"]
broker_mod.codex.model_ok = lambda v: any(m["id"] == v for m in CODEX_MODELS)
broker_mod.codex.login_state = lambda fresh=False: {"connected": True, "models": list(CODEX_MODELS), "reason": None}

broker_mod.agy.login_state = lambda fresh=False: {"connected": True, "models": list(AGY_MODELS), "reason": None}
broker_mod.agy.read_models = lambda: list(AGY_MODELS)

broker_mod.opencode.login_state = lambda fresh=False: {
    "connected": True, "models": list(OC_MODELS), "default_model": OC_MODELS[0]["id"], "reason": None}
broker_mod.opencode.read_models = lambda: list(OC_MODELS)
broker_mod.opencode.default_model = lambda: OC_MODELS[0]["id"]
broker_mod.opencode.model_ok = lambda v: any(m["id"] == v for m in OC_MODELS)

cfg.login_state = lambda fresh=False: {"connected": True, "reason": None}
providers.available = lambda provider, login=None: (True, None)
loam_cron.assert_systemd_parses = lambda spec: spec


class FakeSystemd(ls.Systemd):
    def __init__(self):
        super().__init__(unit_dir=loam_cron.UNIT_DIR, runtime=True)

    def reload(self):
        pass

    def arm(self, timer):
        pass

    def disarm(self, timer):
        pass

    def next_elapse(self, timer):
        return ""

    def timers(self, timers):
        return {t: {"next": "2026-12-23T12:00:00Z", "last": None, "running_since": None} for t in timers}


activity.SYSTEMD = FakeSystemd()

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:70}"
          f"{'  | ' + str(detail)[:220] if detail != '' else ''}")


class FakeSession:
    n = 0

    def __init__(self, agent, provider, sid, model=None, effort=None):
        self.agent, self.provider, self.id = agent, provider, sid
        self.model = model
        self.effort = effort
        self.subs = set()
        self.choices = []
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
        self.seq += 1
        events = [
            {"type": "assistant", "seq": self.seq, "parent_tool_use_id": None,
             "message": {"model": self.model or "claude-opus-5-5",
                         "content": [{"type": "text", "text": f"ok {self.model} {self.effort}"}]}},
            {"type": "result", "seq": self.seq + 1, "parent_tool_use_id": None,
             "usage": {"input_tokens": 50, "output_tokens": 10},
             "duration_ms": 200, "total_cost_usd": 0.001, "is_error": False},
        ]
        self.seq += 1
        for ev in events:
            for q in list(self.subs):
                q.put_nowait(ev)


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.start_calls = []
        self.token = "test-token"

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


TOKEN = TMP / "token"
TOKEN.write_text("test-token", encoding="utf-8")


async def cli(port, *argv, lane=None, agent="ada"):
    env = dict(os.environ, LOAM_BROKER_URL=f"http://127.0.0.1:{port}",
               LOAM_BROKER_TOKEN_FILE=str(TOKEN), LOAM_AGENT=agent)
    env.pop("LOAM_WAKE", None)
    if lane:
        env["LOAM_WAKE"] = lane
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(AGENTS / "bin" / "settings"), *argv, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    try:
        return json.loads(out)
    except ValueError:
        return {"ok": False, "error": f"no JSON: {out!r} {err[-400:]!r}"}


async def http(port, method, path, body=None):
    import urllib.request  # noqa: PLC0415

    def go():
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer test-token",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    return await asyncio.to_thread(go)


def system_lines(tid):
    return [m["text"] for m in threads.read(tid)[1] if m.get("kind") == "system"]


async def settle(server, tid, rounds=300):
    for _ in range(rounds):
        await asyncio.sleep(0.01)
        if server.threads.settled(tid):
            return


async def main():
    fake = FakeBroker()
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = fake
    server.threads = engine_mod.ThreadEngine(fake)
    server.providers = lambda fresh=False: [
        {"id": "claude-code", "connected": True,
         "models": [{"id": a, "name": n} for a, n in cfg.CLAUDE_CODE_MODELS],
         "efforts": list(cfg.EFFORTS)},
        {"id": "codex", "connected": True, "models": list(CODEX_MODELS),
         "efforts": ["low", "medium", "high", "xhigh", "max", "ultra"]},
        {"id": "antigravity", "connected": True, "models": list(AGY_MODELS),
         "efforts": list(broker_mod.agy.EFFORTS)},
        {"id": "opencode", "connected": True, "models": list(OC_MODELS),
         "efforts": ["low", "medium", "high"]},
    ]
    tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]

    future = (datetime.now(timezone.utc) + timedelta(days=2)).astimezone(
        loam_cron.pt_zone()).strftime("%Y-%m-%d %H:%M PT")
    future2 = (datetime.now(timezone.utc) + timedelta(days=3)).astimezone(
        loam_cron.pt_zone()).strftime("%Y-%m-%d %H:%M PT")

    try:
        # 1. `describe` exposes thread.effort, schedule.model, schedule.effort
        d_te = await cli(port, "describe", "thread.effort")
        d_sm = await cli(port, "describe", "schedule.model")
        d_se = await cli(port, "describe", "schedule.effort")
        check("describe thread.effort returns persona setting with live provider efforts",
              d_te.get("ok") and d_te["setting"]["reach"] == "persona"
              and d_te["setting"].get("member") is True
              and set(d_te["setting"].get("allowed") or {}) == {"claude-code", "codex", "antigravity", "opencode"},
              d_te)
        check("describe schedule.model & schedule.effort return persona settings with allowed values",
              d_sm.get("ok") and d_se.get("ok")
              and "claude-code" in (d_sm["setting"].get("allowed") or {})
              and "codex" in (d_se["setting"].get("allowed") or {}),
              (d_sm.get("ok"), d_se.get("ok")))

        # 2. `thread.effort` through bin/settings across all 4 providers
        created = await cli(port, "do", "thread.create",
                            json.dumps({"title": "Thinking test", "persona": "ada"}))
        tid = (created.get("answer") or {}).get("id")
        for member in ("bryn", "cleo", "dana", "nova"):
            await cli(port, "do", "thread.members.add", member, "--target", tid)

        # Claude Code: set max, get max, system line, reset null
        out = await cli(port, "set", "thread.effort", "max", "--target", tid, "--member", "ada")
        got = await cli(port, "get", "thread.effort", "--target", tid, "--member", "ada")
        check("bin/settings set/get thread.effort on Claude Code + thread system line",
              out.get("ok") and out.get("value") == "max" and got.get("value") == "max"
              and "Ada set Ada's thinking level to max" in system_lines(tid),
              (out, system_lines(tid)[-2:]))
        out_null = await cli(port, "set", "thread.effort", "null", "--target", tid, "--member", "ada")
        check("bin/settings set thread.effort null resets to agent default with system line",
              out_null.get("ok") and out_null.get("value") is None
              and "Ada put Ada back on its own thinking level" in system_lines(tid),
              (out_null, system_lines(tid)[-1:]))

        # Codex: ultra works on gpt-6.1-sol; refused on gpt-6-luna
        out_cx = await cli(port, "set", "thread.effort", "ultra", "--target", tid, "--member", "bryn")
        await cli(port, "set", "thread.model", "gpt-6-luna", "--target", tid, "--member", "bryn")
        ref_cx = await cli(port, "set", "thread.effort", "ultra", "--target", tid, "--member", "bryn")
        check("bin/settings thread.effort on Codex: accepts ultra on sol, refuses on luna naming levels",
              out_cx.get("ok") and out_cx.get("value") == "ultra"
              and ref_cx.get("ok") is False and "low, medium, high, xhigh, max" in ref_cx.get("error", ""),
              (out_cx.get("value"), ref_cx))

        # OpenCode: accepts high on kimi, refuses on non-reasoning deepseek
        out_oc = await cli(port, "set", "thread.effort", "high", "--target", tid, "--member", "nova")
        await cli(port, "set", "thread.model",
                  "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
                  "--target", tid, "--member", "nova")
        ref_oc = await cli(port, "set", "thread.effort", "high", "--target", tid, "--member", "nova")
        check("bin/settings thread.effort on OpenCode: accepts on reasoning model, refuses on non-reasoning",
              out_oc.get("ok") and out_oc.get("value") == "high"
              and ref_oc.get("ok") is False and "not offered" in ref_oc.get("error", ""),
              (out_oc.get("value"), ref_oc))

        # Refusals on Claude invalid level & Antigravity level-less Orchestrator
        ref_cl = await cli(port, "set", "thread.effort", "turbo", "--target", tid, "--member", "ada")
        await cli(port, "set", "thread.model", "gemini-pro-orchestrator-neon", "--target", tid, "--member", "dana")
        ref_orch = await cli(port, "set", "thread.effort", "high", "--target", tid, "--member", "dana")
        check("bin/settings thread.effort refuses unknown level (Claude) and level-less model (Antigravity)",
              ref_cl.get("ok") is False and "low, medium, high, xhigh, max" in ref_cl.get("error", "")
              and ref_orch.get("ok") is False and "not offered" in ref_orch.get("error", ""),
              (ref_cl, ref_orch))

        # 3. Antigravity 17 Dec regression: cleo has effort="high" in agent.json,
        # thread.model set to gemini-4-neon-xhigh -> MUST run gemini-4-neon-xhigh, NOT high!
        out_agy = await cli(port, "set", "thread.model", "gemini-4-neon-xhigh",
                            "--target", tid, "--member", "cleo")
        await http(port, "POST", f"/v1/threads/{tid}/messages", {"text": "@cleo run at xhigh"})
        await settle(server, tid)
        _, tdata = await http(port, "GET", f"/v1/threads/{tid}")
        cleo_msg = [m for m in tdata["messages"] if m["author"] == "cleo"][-1]
        check("Antigravity 17 Dec regression: thread.model *-xhigh runs xhigh even when agent.json has effort=high",
              out_agy.get("ok")
              and fake.start_calls[-1]["model"] == "gemini-4-neon-xhigh"
              and fake.start_calls[-1]["effort"] is None
              and cleo_msg.get("model") == "gemini-4-neon-xhigh"
              and cleo_msg.get("effort") == "xhigh",
              (fake.start_calls[-1], cleo_msg.get("model"), cleo_msg.get("effort")))

        # Setting thread.effort low then thread.model gemini-4-neon-xhigh clears stale low effort
        await cli(port, "set", "thread.effort", "low", "--target", tid, "--member", "cleo")
        await cli(port, "set", "thread.model", "gemini-4-neon-xhigh", "--target", tid, "--member", "cleo")
        got_eff = await cli(port, "get", "thread.effort", "--target", tid, "--member", "cleo")
        await http(port, "POST", f"/v1/threads/{tid}/messages", {"text": "@cleo still xhigh"})
        await settle(server, tid)
        cleo_sess = next(s for s in fake.sessions.values() if s.agent == "cleo")
        check("Antigravity: setting thread.model *-xhigh clears prior thread.effort low so run stays xhigh",
              got_eff.get("value") is None and cleo_sess.model == "gemini-4-neon-xhigh",
              (got_eff, cleo_sess.model, cleo_sess.effort))

        # Single PATCH pairing conflicting Antigravity model + effort is refused 400
        status_conf, err_conf = await http(
            port, "PATCH", f"/v1/threads/{tid}",
            {"model": {"cleo": "gemini-4-neon-xhigh"}, "effort": {"cleo": "low"}, "by": "ada"})
        check("Antigravity: pairing gemini-4-neon-xhigh with effort=low in one PATCH is refused 400",
              status_conf == 400 and "already carries thinking level 'xhigh'" in err_conf.get("error", ""),
              (status_conf, err_conf))

        # 4. Schedules via bin/settings from an UNATTENDED wake (LOAM_WAKE=reflection)
        # agent.model and agent.effort remain refused unattended
        ref_am = await cli(port, "set", "agent.model", "opus", "--target", "ada",
                           agent="ada", lane="reflection")
        ref_ae = await cli(port, "set", "agent.effort", "max", "--target", "ada",
                           agent="ada", lane="reflection")
        check("agent.model and agent.effort remain refused on unattended wakes",
              ref_am.get("ok") is False and "unattended" in ref_am.get("error", "")
              and ref_ae.get("ok") is False and "unattended" in ref_ae.get("error", ""),
              (ref_am.get("error"), ref_ae.get("error")))

        # Claude Code: unattended one-off schedule with model=opus, effort=max
        c_cl = await cli(port, "do", "schedule.create", json.dumps({
            "name": "their-year", "at": future, "note": "Write the yearly piece",
            "body": "Compose the yearly piece.", "model": "opus", "effort": "max",
        }), "--target", "ada", "--reason", "heavy yearly piece", agent="ada", lane="reflection")
        g_cm = await cli(port, "get", "schedule.model", "--target", "ada/their-year", agent="ada")
        g_ce = await cli(port, "get", "schedule.effort", "--target", "ada/their-year", agent="ada")
        check("unattended schedule.create (one-off, Claude) sets model & effort and reads back",
              c_cl.get("ok") and g_cm.get("value") == "opus" and g_ce.get("value") == "max",
              (c_cl.get("ok"), g_cm.get("value"), g_ce.get("value")))

        # Recurring schedule: create then change model & effort via schedule.model / schedule.effort, then null
        c_rec = await cli(port, "do", "schedule.create", json.dumps({
            "name": "weekly-synthesis", "schedule": "Sundays at 06:00 PT",
            "body": "Synthesize the week.",
        }), "--target", "ada", "--reason", "weekly synthesis", agent="ada", lane="reflection")
        s_m = await cli(port, "set", "schedule.model", "opus", "--target", "ada/weekly-synthesis",
                        "--reason", "use opus", agent="ada", lane="reflection")
        s_e = await cli(port, "set", "schedule.effort", "max", "--target", "ada/weekly-synthesis",
                        "--reason", "full thinking", agent="ada", lane="reflection")
        s_en = await cli(port, "set", "schedule.effort", "null", "--target", "ada/weekly-synthesis",
                         "--reason", "back to default thinking", agent="ada", lane="reflection")
        check("recurring schedule: schedule.model & schedule.effort set and reset to null unattended",
              c_rec.get("ok") and s_m.get("value") == "opus"
              and s_e.get("value") == "max" and s_en.get("value") is None,
              (s_m.get("value"), s_e.get("value"), s_en.get("value")))

        # Codex schedule: accepts ultra on gpt-6.1-sol, refuses ultra on gpt-6-luna
        c_cx = await cli(port, "do", "schedule.create", json.dumps({
            "name": "codex-deep", "at": future, "note": "Deep codex pass",
            "body": "Work carefully.", "model": "gpt-6.1-sol", "effort": "ultra",
        }), "--target", "bryn", "--reason", "deep pass", agent="bryn", lane="reflection")
        ref_cx_s = await cli(port, "do", "schedule.create", json.dumps({
            "name": "codex-bad", "at": future2, "note": "Bad codex level",
            "body": "Work.", "model": "gpt-6-luna", "effort": "ultra",
        }), "--target", "bryn", "--reason", "test refusal", agent="bryn", lane="reflection")
        check("Codex schedule: accepts gpt-6.1-sol+ultra, refuses gpt-6-luna+ultra naming levels",
              c_cx.get("ok") and ref_cx_s.get("ok") is False
              and "low, medium, high, xhigh, max" in ref_cx_s.get("error", ""),
              (c_cx.get("ok"), ref_cx_s.get("error")))

        # Antigravity schedules:
        # - cleo (agent.json effort=high) creates one-off with model=gemini-4-neon-xhigh
        # - dana (agent.json model=gemini-4-neon-high) creates one-off with effort=xhigh only
        # - conflicting model=gemini-4-neon-xhigh + effort=low is REFUSED
        # - level-less gemini-pro-orchestrator-neon + effort=high is REFUSED
        c_agy1 = await cli(port, "do", "schedule.create", json.dumps({
            "name": "year-neon", "at": future, "note": "Yearly piece",
            "body": "Write it.", "model": "gemini-4-neon-xhigh",
        }), "--target", "cleo", "--reason", "full thinking", agent="cleo", lane="reflection")
        c_agy2 = await cli(port, "do", "schedule.create", json.dumps({
            "name": "year-effort", "at": future, "note": "Yearly piece",
            "body": "Write it.", "effort": "xhigh",
        }), "--target", "dana", "--reason", "full thinking", agent="dana", lane="reflection")
        ref_agy_conf = await cli(port, "do", "schedule.create", json.dumps({
            "name": "year-conflict", "at": future2, "note": "Conflict",
            "body": "Write it.", "model": "gemini-4-neon-xhigh", "effort": "low",
        }), "--target", "cleo", "--reason", "test conflict", agent="cleo", lane="reflection")
        ref_agy_orch = await cli(port, "do", "schedule.create", json.dumps({
            "name": "year-orch", "at": future2, "note": "Orchestrator",
            "body": "Write it.", "model": "gemini-pro-orchestrator-neon", "effort": "high",
        }), "--target", "cleo", "--reason", "test level-less", agent="cleo", lane="reflection")
        check("Antigravity schedules: accepts *-xhigh and effort-only; refuses conflict and level-less",
              c_agy1.get("ok") and c_agy2.get("ok")
              and ref_agy_conf.get("ok") is False and "already carries thinking level 'xhigh'" in ref_agy_conf.get("error", "")
              and ref_agy_orch.get("ok") is False and "not offered" in ref_agy_orch.get("error", ""),
              (c_agy1.get("ok"), c_agy2.get("ok"), ref_agy_conf.get("error"), ref_agy_orch.get("error")))

        # OpenCode schedules: accepts kimi+high; refuses non-reasoning deepseek+high; refuses bad model
        c_oc = await cli(port, "do", "schedule.create", json.dumps({
            "name": "oc-deep", "at": future, "note": "OpenCode deep",
            "body": "Write it.",
            "model": "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
            "effort": "high",
        }), "--target", "nova", "--reason", "deep", agent="nova", lane="reflection")
        ref_oc_s = await cli(port, "do", "schedule.create", json.dumps({
            "name": "oc-nonreason", "at": future2, "note": "Non-reasoning",
            "body": "Write it.",
            "model": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
            "effort": "high",
        }), "--target", "nova", "--reason", "test", agent="nova", lane="reflection")
        ref_bad_m = await cli(port, "set", "schedule.model", "nonexistent-model",
                              "--target", "ada/their-year", "--reason", "test", agent="ada")
        check("OpenCode & Claude schedule refusals: non-reasoning effort and unknown model refused clearly",
              c_oc.get("ok")
              and ref_oc_s.get("ok") is False and "not offered" in ref_oc_s.get("error", "")
              and ref_bad_m.get("ok") is False and "not one this CLI takes" in ref_bad_m.get("error", ""),
              (c_oc.get("ok"), ref_oc_s.get("error"), ref_bad_m.get("error")))

        # Cross-agent & missing-reason refusals on schedule.effort
        ref_cross = await cli(port, "set", "schedule.effort", "low",
                              "--target", "bryn/codex-deep", "--reason", "nope", agent="ada")
        ref_noreason = await cli(port, "set", "schedule.effort", "low",
                                 "--target", "ada/their-year", agent="ada")
        check("schedule.effort enforces own-agent ownership and required reason",
              ref_cross.get("ok") is False and "own schedules only" in ref_cross.get("error", "")
              and ref_noreason.get("ok") is False and "carries a reason" in ref_noreason.get("error", ""),
              (ref_cross.get("error"), ref_noreason.get("error")))

        # 5. Schedule API rows & agent profile rows expose model and effort
        _, s_rows = await http(port, "GET", "/v1/schedules?agent=ada")
        yr = next(r for r in s_rows["schedules"] if r["name"] == "their-year")
        _, prof_rows = await http(port, "GET", "/v1/agents/ada")
        prof_yr = next(r for r in prof_rows["schedule"] if r["name"] == "their-year")
        check("GET /v1/schedules and GET /v1/agents/<agent> expose schedule model and effort",
              (yr["model"], yr["effort"], prof_yr["model"], prof_yr["effort"])
              == ("opus", "max", "opus", "max"),
              (yr.get("model"), yr.get("effort"), prof_yr.get("model"), prof_yr.get("effort")))

        # 6. Wake launch resolution (`record_overrides` + `lane_choice`) across all 4 providers
        def resolved(agent_name, sched_name):
            ws = TMP / "ai-labs" / agent_name
            card = json.loads((ws / "agent.json").read_text(encoding="utf-8"))
            sm, se = ls.record_overrides(ws, sched_name)
            return loam_profile.lane_choice(card, loam_profile.WAKE_MODEL_DEFAULT, model=sm, effort=se)

        r_cl = resolved("ada", "their-year")
        r_cx = resolved("bryn", "codex-deep")
        r_agy1 = resolved("cleo", "year-neon")
        r_agy2 = resolved("dana", "year-effort")
        r_oc = resolved("nova", "oc-deep")
        # OpenCode model-only override to non-reasoning model clears inherited effort from agent.json
        await cli(port, "do", "schedule.create", json.dumps({
            "name": "oc-fast", "at": future2, "note": "Fast non-reasoning",
            "body": "Quick check.",
            "model": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
        }), "--target", "nova", "--reason", "fast", agent="nova", lane="reflection")
        r_oc_fast = resolved("nova", "oc-fast")
        # Schedule without overrides runs on agent defaults unchanged
        await cli(port, "do", "schedule.create", json.dumps({
            "name": "plain-cron", "schedule": "Mondays at 07:00 PT",
            "body": "Ordinary run.",
        }), "--target", "ada", "--reason", "ordinary", agent="ada")
        r_plain = resolved("ada", "plain-cron")

        check("lane_choice honors schedule model & effort across all 4 providers without downgrading Antigravity",
              (r_cl["provider"], r_cl["model"], r_cl["effort"]) == ("claude-code", "opus", "max")
              and (r_cx["provider"], r_cx["model"], r_cx["effort"]) == ("codex", "gpt-6.1-sol", "ultra")
              and (r_agy1["provider"], r_agy1["model"], r_agy1["effort"]) == ("antigravity", "gemini-4-neon-xhigh", None)
              and (r_agy2["provider"], r_agy2["model"], r_agy2["effort"]) == ("antigravity", "gemini-4-neon-xhigh", None)
              and (r_oc["provider"], r_oc["model"], r_oc["effort"]) == ("opencode", "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro", "high")
              and (r_oc_fast["provider"], r_oc_fast["model"], r_oc_fast["effort"]) == ("opencode", "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash", None)
              and (r_plain["provider"], r_plain["model"], r_plain["effort"]) == ("claude-code", "sonnet", "medium"),
              (r_cl, r_cx, r_agy1, r_agy2, r_oc, r_oc_fast, r_plain))

        # 7. Generated vault schedule page shows overrides when set and leaves default schedules clean
        page = loam_cron.schedule_page(TMP / "vault", names=["ada"])
        check("schedule_page shows model & thinking for overridden schedule and omits them on plain schedule",
              "model `opus`, max thinking" in page
              and "`plain-cron`" in page and "`plain-cron` (" not in page,
              page)

    finally:
        tcp.close()
        await tcp.wait_closed()

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    asyncio.run(main())
