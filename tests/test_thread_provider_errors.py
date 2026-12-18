#!/usr/bin/env python3
"""Replay provider usage-limit and error turn sequences and assert thread marks and retry."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_AGY_CLI_HOME"] = str(TMP / "agy-cli")
for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who.capitalize()}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402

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

# Avoid reading host provider usage files during unit tests, and keep retry
# backoff fast for deterministic tests.
engine_mod._stored_provider_usage = lambda _engine: None
engine_mod.NETWORK_RETRY_DELAYS = (0.01, 0.01, 0.01)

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
        raw = b"".join(self.chunks).decode()
        return int(raw.split()[1]), json.loads(raw.split("\r\n\r\n", 1)[1])


class FakeSession:
    n = 0

    def __init__(self, agent, provider, script):
        FakeSession.n += 1
        self.agent = agent
        self.provider = provider
        self.id = f"sess-{FakeSession.n}"
        self.model = None
        self.subs = set()
        self.script = list(script)
        self.prompts = []
        self.background_tasks = []
        self.turn_active = False
        self.alive = True
        self.seq = 0
        self.turns = []

    def save(self):
        pass

    def is_live(self):
        return self.alive

    def working_behind(self):
        return False

    def status(self):
        return "working" if self.turn_active else "done"

    def watch(self, q):
        self.subs.add(q)

    def unwatch(self, q):
        self.subs.discard(q)

    async def emit(self, ev):
        self.seq += 1
        out = {**ev, "seq": self.seq} if isinstance(ev, dict) else ev
        for q in list(self.subs):
            q.put_nowait(out)

    async def send_message(self, prompt, attachments=None):
        self.prompts.append(prompt)
        self.turn_active = True

        async def play():
            await asyncio.sleep(0.01)
            for ev in self.script:
                await self.emit(ev)
                await asyncio.sleep(0.002)
            self.turn_active = False

        asyncio.create_task(play())


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.scripts = []
        self.starts = []
        self.stopping = False

    def queue_script(self, events):
        self.scripts.append(list(events))

    def load(self, sid):
        return self.sessions[sid]

    async def start_session(self, agent, sid=None, resume=False, provider=None,
                            model=None, effort=None):
        self.starts.append({"agent": agent, "sid": sid, "resume": resume, "provider": provider})
        script = self.scripts.pop(0) if self.scripts else []
        sess = FakeSession(agent, provider or "codex", script)
        sess.model = model
        self.sessions[sess.id] = sess
        return sess


async def wait_idle(eng, tid, persona, timeout=15.0):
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


async def main():
    broker = FakeBroker()
    eng = engine_mod.ThreadEngine(broker)
    srv = broker_mod.Server(broker)
    srv.threads = eng
    srv.thread_model = lambda _p, _e, m: m

    # Patch persona_defaults so each provider choice runs directly in the fake broker.
    orig_defaults = threads.persona_defaults
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "codex",
        "model": None,
        "effort": None,
    }

    def make_thread(title, engine):
        meta = threads.create("ada", title)
        threads.update(meta["id"], engines={"ada": engine})
        return meta["id"]

    try:
        # 1. Replay the exact Codex ChatGPT Plus usage-limit sequence.
        codex_msg = (
            "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), "
            "visit https://chatgpt.com/codex/settings/usage to purchase more credits "
            "or try again at Nov 29th, 2026 2:34 AM."
        )
        broker.queue_script([
            {
                "type": "rate_limit_event",
                "provider": "codex",
                "rate_limit_info": {
                    "status": "rate_limit_reached",
                    "unifiedWindows": {
                        "five_hour": {
                            "utilization": 1.0,
                            "resets_at": "2026-11-29T10:34:10Z",
                            "resets_at_epoch": 1795948450,
                            "resetsAt": 1795948450,
                            "window_mins": 300,
                        }
                    },
                    "planType": "plus",
                },
            },
            {
                "type": "system",
                "subtype": "provider_error",
                "provider": "codex",
                "message": codex_msg,
                "will_retry": False,
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "codex",
                "codex_status": "failed",
                "result": codex_msg,
            },
        ])

        tid = make_thread("New thread", "codex")
        stream = eng.listen(tid)
        msg = eng.post_person(tid, "Hi Ada, can you help me plan this week?")
        await wait_idle(eng, tid, "ada")
        eng.unlisten(tid, stream)

        events = []
        while not stream.empty():
            events.append(stream.get_nowait())
        mark_events = [e for e in events if e.get("type") == "turn.mark" and e.get("text")]

        # Read through the broker's real GET /v1/threads/<id> handler.
        w = FakeWriter()
        await srv.route("GET", f"/v1/threads/{tid}", {}, {}, w)
        status, body = w.json()
        check("GET /v1/threads/<id> answers 200", status, 200)
        check("owner's message is preserved and no fake reply was added",
              [m["id"] for m in body["messages"]], [msg["id"]])
        check("exactly one mark on the thread", len(body["marks"]), 1)
        m = body["marks"][0]
        check("mark never says 'ended without a reply'",
              "ended without a reply" not in m["text"], True)
        check("mark carries limit metadata (kind, provider, plan, resets_at, message_id, retryable)",
              (m.get("kind"), m.get("provider"), m.get("plan"),
               m.get("resets_at"), m.get("message_id"), m.get("retryable")),
              ("limit", "codex", "plus", "2026-11-29T10:34:10Z", msg["id"], True))
        check("mark carries the provider's exact error sentence", m.get("error"), codex_msg)
        check("SSE turn.mark carried the same structured fields",
              (len(mark_events), mark_events[0].get("kind"), mark_events[0].get("resets_at")),
              (1, "limit", "2026-11-29T10:34:10Z"))
        kept = threads.session_for(tid, "ada")
        check("failed turn did not advance seen cursor past owner's message",
              kept.get("through"), "m0")

        # 2. Switch provider to Claude and click Try again (POST /v1/threads/<id>/retry).
        threads.update(tid, engines={"ada": "claude-code"})
        broker.queue_script([
            {"type": "system", "subtype": "init", "model": "claude-sonnet-4-6"},
            {
                "type": "assistant",
                "parent_tool_use_id": None,
                "message": {
                    "role": "assistant",
                    "model": "claude-sonnet-4-6",
                    "content": [{"type": "text", "text": "Happy to help plan your week."}],
                },
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "success",
                "is_error": False,
                "num_turns": 1,
            },
        ])
        w_retry = FakeWriter()
        await srv.route("POST", f"/v1/threads/{tid}/retry",
                        {}, {"persona": "ada", "message": msg["id"]}, w_retry)
        r_status, _ = w_retry.json()
        await wait_idle(eng, tid, "ada")
        _, msgs_after, _ = threads.read(tid)
        last_sess = list(broker.sessions.values())[-1]
        check("POST /v1/threads/<id>/retry returns 200", r_status, 200)
        check("retry cleared the mark", eng.marks_for(tid), [])
        check("retry posted no duplicate owner message and produced Ada's reply",
              [(x["author"], x["text"]) for x in msgs_after],
              [(msgs_after[0]["author"], "Hi Ada, can you help me plan this week?"),
               ("ada", "Happy to help plan your week.")])
        check("retry delivered the original message to the new Claude session",
              "plan this week" in last_sess.prompts[0], True)

        # 3. Claude Code synthetic rate_limit refusal is not posted as an agent reply.
        claude_msg = "You've hit your monthly spend limit. Manage usage credits at claude.ai/settings/usage"
        broker.queue_script([
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "status": "rejected",
                    "unifiedWindows": {
                        "five_hour": {"utilization": 1.0, "resetsAt": 1795948450},
                    },
                    "subscription_type": "claude_pro",
                },
            },
            {
                "type": "assistant",
                "parent_tool_use_id": None,
                "error": "rate_limit",
                "message": {
                    "role": "assistant",
                    "model": "<synthetic>",
                    "content": [{"type": "text", "text": claude_msg}],
                },
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "result": claude_msg,
            },
        ])
        t_claude = make_thread("Claude limit", "claude-code")
        eng.post_person(t_claude, "Check my notes")
        await wait_idle(eng, t_claude, "ada")
        _, claude_msgs, _ = threads.read(t_claude)
        claude_marks = eng.marks_for(t_claude)
        check("Claude synthetic rate-limit refusal is not posted as a persona message",
              len(claude_msgs), 1)
        check("Claude limit mark has kind, provider, plan and resets_at",
              (claude_marks[0].get("kind"), claude_marks[0].get("provider"),
               claude_marks[0].get("plan"), claude_marks[0].get("resets_at")),
              ("limit", "claude-code", "claude_pro", "2026-11-29T10:34:10Z"))

        # 4. Antigravity quota error.
        agy_msg = "RESOURCE_EXHAUSTED: You have exhausted your capacity on this model."
        broker.queue_script([
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "antigravity",
                "antigravity_status": "ERROR",
                "result": agy_msg,
            },
        ])
        t_agy = make_thread("Agy limit", "antigravity")
        eng.post_person(t_agy, "Draft an outline")
        await wait_idle(eng, t_agy, "ada")
        agy_marks = eng.marks_for(t_agy)
        check("Antigravity quota error produces limit mark with raw error",
              (agy_marks[0].get("kind"), agy_marks[0].get("provider"),
               agy_marks[0].get("error"), agy_marks[0].get("retryable")),
              ("limit", "antigravity", agy_msg, True))

        # 5. OpenCode usage exceeded error.
        oc_msg = "Free usage exceeded, subscribe to Go"
        broker.queue_script([
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "opencode",
                "result": oc_msg,
            },
        ])
        t_oc = make_thread("OpenCode limit", "opencode")
        eng.post_person(t_oc, "Summarize this")
        await wait_idle(eng, t_oc, "ada")
        oc_marks = eng.marks_for(t_oc)
        check("OpenCode usage error produces limit mark with raw error",
              (oc_marks[0].get("kind"), oc_marks[0].get("provider"),
               oc_marks[0].get("error"), oc_marks[0].get("retryable")),
              ("limit", "opencode", oc_msg, True))

        # 6. Transient 529 auto-retries quietly then classifies as network;
        # non-transient error classifies as provider_error with no auto-retry.
        overload_script = [
            {
                "type": "system",
                "subtype": "provider_error",
                "provider": "codex",
                "message": "HTTP 529 overloaded",
                "will_retry": False,
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "codex",
                "result": "HTTP 529 overloaded",
            },
        ]
        for _ in range(4):
            broker.queue_script(overload_script)
        t_err = make_thread("Overload", "codex")
        eng.post_person(t_err, "Hello?")
        await wait_idle(eng, t_err, "ada")
        err_marks = eng.marks_for(t_err)
        check("transient 529 overload retries 3 times then classifies as network",
              (err_marks[0].get("kind"), err_marks[0].get("error"),
               err_marks[0].get("attempts"),
               "ended without a reply" not in err_marks[0]["text"]),
              ("network", "HTTP 529 overloaded", 4, True))

        broker.queue_script([
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "codex",
                "result": "Invalid model: unknown-model-99",
            },
        ])
        t_perr = make_thread("Bad model", "codex")
        eng.post_person(t_perr, "Hello again?")
        await wait_idle(eng, t_perr, "ada")
        perr_marks = eng.marks_for(t_perr)
        check("non-transient provider error classifies as provider_error",
              (perr_marks[0].get("kind"), perr_marks[0].get("error"),
               "ended without a reply" not in perr_marks[0]["text"]),
              ("provider_error", "Invalid model: unknown-model-99", True))

        # 7. Genuine silent result (no error) reports 'ended without a reply' with kind='empty'.
        broker.queue_script([
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "success",
                "is_error": False,
                "num_turns": 1,
            },
        ])
        t_silent = make_thread("Silent", "codex")
        eng.post_person(t_silent, "Stay quiet")
        await wait_idle(eng, t_silent, "ada")
        silent_marks = eng.marks_for(t_silent)
        check("genuine non-error silent turn keeps 'ended without a reply' with kind='empty'",
              (silent_marks[0]["text"], silent_marks[0].get("kind"), silent_marks[0].get("retryable")),
              ("Ada's turn ended without a reply", "empty", True))

        # 8. Quiet job-result turn hitting a limit stays silent (no chat noise).
        broker.queue_script([
            {
                "type": "rate_limit_event",
                "provider": "codex",
                "rate_limit_info": {
                    "status": "rate_limit_reached",
                    "unifiedWindows": {"five_hour": {"utilization": 1.0, "resets_at": "2026-11-29T10:34:10Z"}},
                },
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "error_during_execution",
                "is_error": True,
                "provider": "codex",
                "result": codex_msg,
            },
        ])
        t_quiet = make_thread("Quiet job", "codex")
        eng.schedule(engine_mod.Turn(t_quiet, "ada", 0, "job:j-test", note="Job done."))
        await wait_idle(eng, t_quiet, "ada")
        check("quiet job turn hitting usage limit leaves no chat mark",
              eng.marks_for(t_quiet), [])

        # 9. Antigravity NOT_FOUND before replying retries once on a fresh
        # session carrying the persona's prior thread summary and posts clean.
        import hashlib
        empty_digest = hashlib.sha256(b"").hexdigest()
        t_agy = make_thread("Agy NotFound", "antigravity")
        threads.save_state("handoffs.json", {
            t_agy: {"ada": {"text": "SUMMARY_CANARY: prior General notes",
                            "through": "m0", "workspace_digest": empty_digest}}
        })
        not_found_result = {
            "type": "result",
            "parent_tool_use_id": None,
            "subtype": "error_during_execution",
            "is_error": True,
            "provider": "antigravity",
            "antigravity_status": "ERROR",
            "result": "NOT_FOUND (code 404): Requested entity was not found.",
        }
        broker.starts.clear()
        broker.queue_script([not_found_result])
        broker.queue_script([
            {
                "type": "assistant",
                "parent_tool_use_id": None,
                "message": {"role": "assistant", "model": "gemini-4-neon-high",
                            "content": [{"type": "text", "text": "Recovered cleanly on fresh session."}]},
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "success",
                "is_error": False,
                "provider": "antigravity",
                "antigravity_status": "SUCCESS",
                "result": "Recovered cleanly on fresh session.",
            },
        ])
        eng.post_person(t_agy, "Check in please")
        await wait_idle(eng, t_agy, "ada")
        _, agy_msgs, _ = threads.read(t_agy)
        check("Antigravity NOT_FOUND before reply retries on a fresh session (2 starts, both resume=False)",
              [(s["provider"], s["resume"]) for s in broker.starts],
              [("antigravity", False), ("antigravity", False)])
        check("fresh retry replies cleanly and posts to thread",
              [m["text"].strip() for m in agy_msgs if m["author"] == "ada"],
              ["Recovered cleanly on fresh session."])
        check("fresh retry leaves no failure mark", eng.marks_for(t_agy), [])
        retry_sess = broker.sessions[threads.session_for(t_agy, "ada")["session_id"]]
        check("fresh retry prompt carries the persona's thread summary",
              any("SUMMARY_CANARY: prior General notes" in p for p in retry_sess.prompts), True)

        # 10. Antigravity NOT_FOUND on both initial and fresh retry stops after
        # one retry and surfaces a visible retryable failure mark (never silent).
        t_agy2 = make_thread("Agy NotFound Persistent", "antigravity")
        broker.starts.clear()
        broker.queue_script([not_found_result])
        broker.queue_script([not_found_result])
        eng.post_person(t_agy2, "Still broken?")
        await wait_idle(eng, t_agy2, "ada")
        check("persistent Antigravity NOT_FOUND caps at 1 fresh retry (2 starts total)",
              len(broker.starts), 2)
        agy2_marks = eng.marks_for(t_agy2)
        check("persistent Antigravity NOT_FOUND surfaces visible retryable error mark",
              (len(agy2_marks), agy2_marks[0].get("kind"), agy2_marks[0].get("retryable"),
               "NOT_FOUND" in (agy2_marks[0].get("error") or "")),
              (1, "provider_error", True, True))

        # 11. A kept Antigravity session whose previous turn ended poisoned
        # starts a fresh session on the next turn instead of resuming forever.
        t_agy3 = make_thread("Agy Poisoned Prior", "antigravity")
        threads.save_state("handoffs.json", {
            t_agy3: {"ada": {"text": "SUMMARY_CANARY_POISONED",
                             "through": "m1", "workspace_digest": empty_digest}}
        })
        conv_db = TMP / "agy-cli" / "conversations" / "conv-poisoned-1.db"
        conv_db.parent.mkdir(parents=True, exist_ok=True)
        conv_db.write_bytes(b"")
        poisoned_sess = FakeSession("ada", "antigravity", [])
        poisoned_sess.thread_id = "conv-poisoned-1"
        poisoned_sess.turns = [{
            "subtype": "error_during_execution",
            "poisoned": True,
            "error": "NOT_FOUND (code 404): Requested entity was not found.",
        }]
        broker.sessions[poisoned_sess.id] = poisoned_sess
        threads.remember_session(t_agy3, "ada", poisoned_sess.id, "antigravity", "m0")
        broker.starts.clear()
        broker.queue_script([
            {
                "type": "assistant",
                "parent_tool_use_id": None,
                "message": {"role": "assistant", "model": "gemini-4-neon-high",
                            "content": [{"type": "text", "text": "Clean fresh reply."}]},
            },
            {
                "type": "result",
                "parent_tool_use_id": None,
                "subtype": "success",
                "is_error": False,
                "provider": "antigravity",
                "antigravity_status": "SUCCESS",
                "result": "Clean fresh reply.",
            },
        ])
        eng.post_person(t_agy3, "Next turn after poisoned session")
        await wait_idle(eng, t_agy3, "ada")
        check("poisoned Antigravity session rotates to a fresh session (resume=False)",
              [(s["provider"], s["resume"]) for s in broker.starts],
              [("antigravity", False)])
        fresh_sess = broker.sessions[threads.session_for(t_agy3, "ada")["session_id"]]
        check("fresh replacement session differs from poisoned session and receives summary",
              (fresh_sess.id != poisoned_sess.id,
               any("SUMMARY_CANARY_POISONED" in p for p in fresh_sess.prompts)),
              (True, True))
        check("fresh replacement session leaves no error mark", eng.marks_for(t_agy3), [])
    finally:
        threads.persona_defaults = orig_defaults
        shutil.rmtree(TMP, ignore_errors=True)

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    asyncio.run(main())
