#!/usr/bin/env python3
"""End-to-end verification of the unified failure path across all four providers:
classifier, half-reply preservation, quiet pre-tool retry + had_tool_activity guard,
PR #26 notice precedence, live server-side sign-in expiry (Issue #18), non-chat
runs (wake, wake-failed, engineer-job, review), and Activity plain reasons.
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-unified-failures-"))

os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "state" / "attention")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "state" / "schedule")
os.environ["LOAM_WAITERS_DIR"] = str(TMP / "state" / "waiters")
os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(TMP / "state" / "provider-auth-refusals.json")
os.environ["LOAM_AGY_CLI_HOME"] = str(TMP / "agy-cli")
os.environ["LOAM_WAKE_RETRY_DELAYS"] = "0,0,0"
os.environ["LOAM_ENGINEER_RETRY_DELAYS"] = "0,0,0"
os.environ["LOAM_REVIEWER_RETRY_DELAYS"] = "0,0,0"

for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "vault": str(TMP / "vault")}),
        encoding="utf-8",
    )
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)
(TMP / "logs").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_antigravity as agy  # noqa: E402
import loam_attention  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_check  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_failures as failures  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_session  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.STATE_DIR = TMP / "state" / "broker"
cfg.SESSION_DIR = cfg.STATE_DIR / "sessions"
cfg.STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_bin(name: str, filename: str):
    loader = importlib.machinery.SourceFileLoader(name, str(AGENTS / "bin" / filename))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


broker_mod = load_bin("session_broker_uf", "session-broker")
engine_mod = broker_mod.loam_thread_engine
engine_mod._stored_provider_usage = lambda _engine: None
engine_mod.NETWORK_RETRY_DELAYS = (0.01, 0.01, 0.01)

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self):
        self.chunks: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.chunks.append(data)

    async def drain(self) -> None:
        return None

    def json(self):
        raw = b"".join(self.chunks).decode()
        return int(raw.split()[1]), json.loads(raw.split("\r\n\r\n", 1)[1])


class FakeSession:
    n = 0

    def __init__(self, agent: str, provider: str, script: list[dict], *,
                 step_delay: float = 0.002):
        FakeSession.n += 1
        self.agent = agent
        self.provider = provider
        self.id = f"uf-sess-{FakeSession.n}"
        self.model = None
        self.subs: set[asyncio.Queue] = set()
        self.script = list(script)
        self.step_delay = step_delay
        self.prompts: list[str] = []
        self.background_tasks: list[dict] = []
        self.turn_active = False
        self.alive = True
        self.seq = 0
        self.turns: list[dict] = []

    def save(self) -> None:
        pass

    def is_live(self) -> bool:
        return self.alive

    def working_behind(self) -> bool:
        return False

    def status(self) -> str:
        return "working" if self.turn_active else "done"

    def watch(self, q: asyncio.Queue) -> None:
        self.subs.add(q)

    def unwatch(self, q: asyncio.Queue) -> None:
        self.subs.discard(q)

    async def emit(self, ev: dict) -> None:
        self.seq += 1
        out = {**ev, "seq": self.seq} if isinstance(ev, dict) else ev
        for q in list(self.subs):
            q.put_nowait(out)

    async def send_message(self, prompt: str, attachments=None) -> None:
        self.prompts.append(prompt)
        self.turn_active = True

        async def play() -> None:
            await asyncio.sleep(0.005)
            for ev in self.script:
                if callable(ev):
                    ev(self)
                else:
                    await self.emit(ev)
                await asyncio.sleep(self.step_delay)
            self.turn_active = False

        asyncio.create_task(play())


class FakeBroker:
    def __init__(self):
        self.sessions: dict[str, FakeSession] = {}
        self.scripts: list[tuple[list[dict], float]] = []
        self.starts: list[dict] = []
        self.stopping = False
        self.notified: list[dict] = []

        def fake_sender(sub, payload):
            self.notified.append(payload)
            return True

        self.notification_sender = fake_sender
        self.notification_presence = None

    def queue_script(self, events: list[dict], *, step_delay: float = 0.002) -> None:
        self.scripts.append((list(events), step_delay))

    def load(self, sid: str):
        return self.sessions[sid]

    async def start_session(self, agent: str, sid=None, resume=False, provider=None,
                            model=None, effort=None):
        self.starts.append({"agent": agent, "sid": sid, "resume": resume, "provider": provider})
        script, step_delay = self.scripts.pop(0) if self.scripts else ([], 0.002)
        sess = FakeSession(agent, provider or "claude-code", script, step_delay=step_delay)
        sess.model = model
        self.sessions[sess.id] = sess
        return sess


async def wait_idle(eng, tid: str, persona: str, timeout: float = 10.0) -> None:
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


def test_classifier_matrix() -> None:
    now = 1_795_900_000.0  # fixed reference timestamp
    future_iso = "2026-11-29T10:34:10Z"

    # 1. All 4 providers × signin (including OpenCode Go & Fireworks Decision #3)
    f_cl = failures.classify("claude-code", raw_error="OAuth token has expired", retryable=True)
    check("Claude subscription refusal without HTTP status is signin",
          failures.classify("claude-code", raw_error=(
              "Your organization has disabled Claude subscription access for Claude Code"
              " · Use an Anthropic API key instead, or ask your admin to enable access"
          )).kind, "signin")
    check("Claude structured organization refusal without HTTP status is signin",
          failures.classify("claude-code", result_event={
              "api_error_category": "oauth_org_not_allowed", "result": "Access denied"
          }).kind, "signin")
    check("Claude signin summary & target",
          (f_cl.kind, f_cl.summary, f_cl.button, f_cl.button_label,
           f_cl.button_target, f_cl.owner_action_needed, f_cl.auto_retryable),
          ("signin", "Claude needs you to sign in again", "signin", "Sign in",
           {"page": "provider", "provider": "claude-code"}, True, False))

    f_cx = failures.classify("codex", raw_error="401 Unauthorized", retryable=True)
    check("Codex signin summary & target",
          (f_cx.kind, f_cx.summary, f_cx.button, f_cx.button_target),
          ("signin", "ChatGPT needs you to sign in again", "signin",
           {"page": "provider", "provider": "codex"}))

    f_ag = failures.classify("antigravity", raw_error="UNAUTHENTICATED: please log in", retryable=True)
    check("Antigravity signin summary & target",
          (f_ag.kind, f_ag.summary, f_ag.button, f_ag.button_target),
          ("signin", "Gemini needs you to sign in again", "signin",
           {"page": "provider", "provider": "antigravity"}))

    f_oc_go = failures.classify(
        "opencode", raw_error="403 Forbidden: no active OpenCode Go subscription",
        error_category="provider.go-access", model="opencode-go/glm-5", retryable=True,
    )
    check("OpenCode Go auth uses 'OpenCode needs a valid key' + 'Check key'",
          (f_oc_go.kind, f_oc_go.summary, f_oc_go.button, f_oc_go.button_label,
           f_oc_go.button_target),
          ("signin", "OpenCode needs a valid key", "check_key", "Check key",
           {"page": "provider", "provider": "opencode"}))

    f_oc_fw = failures.classify(
        "opencode", raw_error="401 Invalid API key",
        model="fireworks-ai/accounts/fireworks/models/glm-5", retryable=True,
    )
    check("OpenCode Fireworks auth routes 'Check key' to Fireworks API key",
          (f_oc_fw.kind, f_oc_fw.summary, f_oc_fw.button, f_oc_fw.button_label,
           f_oc_fw.button_target),
          ("signin", "OpenCode needs a valid key", "check_key", "Check key",
           {"page": "api-key", "provider": "fireworks"}))

    # 2. Limit: single provider vs switchable (Decision #4) & Antigravity pool-matched cache (Decision #7)
    f_lim_single = failures.classify(
        "claude-code", raw_error="429 rate limit exceeded",
        retryable=True, can_switch_model=False, now=now,
    )
    check("Limit with nothing else to switch to offers 'Try again'",
          (f_lim_single.kind, f_lim_single.summary, f_lim_single.button, f_lim_single.button_label),
          ("limit", "You've hit your Claude limit", "retry", "Try again"))

    f_lim_multi = failures.classify(
        "codex", raw_error="You've hit your usage limit",
        rate_limit={"status": "rate_limit_reached", "unifiedWindows": {
            "five_hour": {"utilization": 1.0, "resets_at": future_iso},
        }},
        retryable=True, can_switch_model=True, now=now,
    )
    check("Limit with reset time and switchable provider offers 'Switch model'",
          (f_lim_multi.kind, f_lim_multi.resets_at,
           f_lim_multi.summary.startswith("You've hit your limit until "),
           f_lim_multi.button, f_lim_multi.button_label),
          ("limit", future_iso, True, "switch_model", "Switch model"))

    agy_cache = {
        "buckets": {
            "gemini": {"limit_name": "Gemini Pro", "utilization": 1.0, "resets_at": future_iso},
            "claude_gpt": {"limit_name": "Claude / GPT", "utilization": 0.2, "resets_at": "2026-11-30T00:00:00Z"},
        },
    }
    f_ag_pool = failures.classify(
        "antigravity", raw_error="RESOURCE_EXHAUSTED: exhausted your capacity",
        model="gemini-3-pro-high", stored_usage=agy_cache,
        retryable=True, can_switch_model=True, now=now,
    )
    check("Antigravity limit uses pool-matched cached reset time (no subprocess)",
          (f_ag_pool.kind, f_ag_pool.resets_at,
           f_ag_pool.summary.startswith("You've hit your limit until ")),
          ("limit", future_iso, True))

    f_ag_unknown = failures.classify(
        "antigravity", raw_error="RESOURCE_EXHAUSTED: exhausted your capacity",
        model="claude-sonnet-4-6", stored_usage=agy_cache,
        retryable=True, can_switch_model=False, now=now,
    )
    check("Antigravity limit omits time when matching pool is not exhausted in cache",
          (f_ag_unknown.kind, f_ag_unknown.resets_at, f_ag_unknown.summary, f_ag_unknown.button),
          ("limit", None, "You've hit your Gemini limit", "retry"))

    f_fw_402 = failures.classify(
        "opencode", raw_error="HTTP 402 Payment Required: credit balance is too low",
        model="fireworks-ai/accounts/fireworks/models/glm-5",
        stored_usage={"five_hour": {"utilization": 1.0, "resets_at": future_iso}},
        retryable=True, can_switch_model=False, now=now,
    )
    check("Fireworks 402 does not borrow OpenCode Go reset time",
          (f_fw_402.kind, f_fw_402.resets_at, f_fw_402.summary),
          ("limit", None, "You're out of credit on Fireworks AI"))

    # 3. Remaining 6 kinds: network, bad_attachment, provider_error, no_room, killed (normal & OOM), empty
    f_net = failures.classify("claude-code", raw_error="HTTP 503 Service Unavailable",
                              model="claude-sonnet-4-6", retryable=True)
    check("network kind is auto_retryable with 'Lost the connection'",
          (f_net.kind, f_net.summary, f_net.auto_retryable, f_net.owner_action_needed, f_net.button),
          ("network", "Lost the connection", True, False, "retry"))
    check("capsule short reasons and model propagate onto mark_extra across all kinds",
          (
              f_net.mark_extra().get("reason"),
              f_net.mark_extra().get("model"),
              f_cl.reason,
              f_cx.reason,
              f_ag.reason,
              f_oc_go.reason,
              f_lim_single.reason,
              f_lim_multi.reason.startswith("Limit reached · back "),
              f_fw_402.reason,
              failures.classify("claude-code", raw_error="invalid_image: corrupt").reason,
              failures.classify("claude-code", raw_error="oops", explicit_kind="no_room").reason,
              failures.classify("claude-code", raw_error="oom", explicit_kind="killed", oom=True).reason,
              failures.classify("claude-code", raw_error="killed", explicit_kind="killed").reason,
              failures.classify("claude-code", raw_error="empty", explicit_kind="empty").reason,
              failures.classify("claude-code", raw_error="bad param").reason,
          ),
          (
              "Lost the connection",
              "claude-sonnet-4-6",
              "Claude signed you out",
              "ChatGPT signed you out",
              "Gemini signed you out",
              "OpenCode key needed",
              "Limit reached",
              True,
              "Out of Fireworks credit",
              "Couldn’t read the attachment",
              "Loam ran out of room",
              "Ran out of memory",
              "Stopped unexpectedly",
              "Ended without a reply",
              "Claude didn’t answer",
          ))

    f_att = failures.classify("claude-code", raw_error="400 invalid_image: could not process image", retryable=True)
    check("bad_attachment is NOT retryable and has no button",
          (f_att.kind, f_att.summary, f_att.retryable, f_att.auto_retryable, f_att.button),
          ("bad_attachment", "Claude couldn't read the attachment", False, False, None))

    f_pe = failures.classify("codex", raw_error="Invalid model: nope-99", retryable=True)
    check("provider_error is retryable manually but not auto-retryable",
          (f_pe.kind, f_pe.summary, f_pe.retryable, f_pe.auto_retryable, f_pe.button),
          ("provider_error", "ChatGPT couldn't answer", True, False, "retry"))

    f_nr = failures.classify("claude-code", raw_error="box full", explicit_kind="no_room", who="Ada", retryable=True)
    check("no_room summary & button",
          (f_nr.kind, f_nr.summary, f_nr.button),
          ("no_room", "Loam ran out of room for Ada", "retry"))

    f_oom = failures.classify("claude-code", raw_error="killed", explicit_kind="killed", oom=True, who="Ada", retryable=True)
    check("killed (OOM) says 'Ran out of memory'",
          (f_oom.kind, f_oom.summary, f_oom.button),
          ("killed", "Ran out of memory", "retry"))

    f_k = failures.classify("claude-code", raw_error="exited", explicit_kind="killed", oom=False, who="Ada", retryable=True)
    check("killed (non-OOM) says 'Ada couldn't finish'",
          (f_k.kind, f_k.summary, f_k.button),
          ("killed", "Ada couldn't finish", "retry"))

    f_emp = failures.classify("claude-code", raw_error="ended without a reply", explicit_kind="empty", who="Ada", retryable=True)
    check("empty summary & button",
          (f_emp.kind, f_emp.summary, f_emp.button),
          ("empty", "Ada ended without a reply", "retry"))

    # 4. False-positive guards from the deleted tables
    f_cache = failures.classify("claude-code", raw_error="DNS cache expired during lookup", retryable=True)
    check("'cache expired' is not misclassified as signin",
          f_cache.kind != "signin", True)
    check("ordinary prose about 'billing' does not trigger PROSE_REFUSAL_RE",
          failures.is_prose_refusal("I reviewed the billing table and updated the rate limit docs."), False)


def test_translators_half_reply() -> dict[str, list[dict]]:
    # Codex: streamed text + failed turn/completed -> NO completed assistant flushed
    cx_tr = codex.Translator("s-cx-1")
    cx_tr.model = "gpt-5-codex"
    cx_events = []
    cx_events.extend(cx_tr.feed("turn/started", {"turn": {"id": "t1"}}))
    cx_events.extend(cx_tr.feed("item/agentMessage/delta", {"itemId": "m1", "delta": "Halfway through..."}))
    cx_events.extend(cx_tr.feed("turn/completed", {
        "turn": {"id": "t1", "status": "failed", "error": {"message": "HTTP 502 Bad Gateway"}},
    }))
    check("Codex translator does NOT flush completed assistant on failed turn",
          [e["type"] for e in cx_events if e.get("type") == "assistant"], [])
    check("Codex translator still emits stream text_delta and error result",
          (any(e.get("type") == "stream_event" for e in cx_events),
           any(e.get("type") == "result" and e.get("is_error") for e in cx_events)),
          (True, True))

    # Codex: LATE_ITEMS (webSearch starting empty) + failed turn -> had_tool_activity=True on result
    cx_tr2 = codex.Translator("s-cx-2")
    cx_tr2.model = "gpt-5-codex"
    cx_tr2.feed("turn/started", {"turn": {"id": "t2"}})
    cx_tr2.feed("item/started", {"item": {"id": "ws1", "type": "webSearch"}})
    cx_res2 = cx_tr2.feed("turn/completed", {
        "turn": {"id": "t2", "status": "failed", "error": {"message": "HTTP 503 Service Unavailable"}},
    })
    res_ev2 = next(e for e in cx_res2 if e.get("type") == "result")
    check("Codex translator marks had_tool_activity=True when LATE_ITEMS started before failure",
          res_ev2.get("had_tool_activity"), True)

    # Antigravity: streamed text_delta + ERROR result -> NO completed assistant flushed
    ag_tr = agy.Translator("s-ag-1")
    ag_events = []
    ag_events.extend(ag_tr.feed({"event": "init", "conversation_id": "c1", "init": {"model": "gemini-3-pro"}}))
    ag_events.extend(ag_tr.feed({
        "event": "step_update",
        "step_update": {"step_index": 0, "step_type": "agent_response", "state": "RUNNING", "text_delta": "Starting plan..."},
    }))
    ag_events.extend(ag_tr.feed({
        "event": "result",
        "result": {"status": "ERROR", "error": "RESOURCE_EXHAUSTED: quota"},
    }))
    check("Antigravity translator does NOT flush completed assistant on ERROR",
          [e["type"] for e in ag_events if e.get("type") == "assistant"], [])
    check("Antigravity translator emitted text_delta and error result",
          (any(e.get("type") == "stream_event" for e in ag_events),
           any(e.get("type") == "result" and e.get("is_error") for e in ag_events)),
          (True, True))

    # OpenCode: text delta + non-terminal retry (api_retry) + step.failed + finish -> NO completed assistant flushed
    oc_tr = opencode.Translator("s-oc-1", root_session_id="oc-1")
    oc_events = list(oc_tr.reset_turn(model="opencode-go/glm-5"))
    oc_events.extend(oc_tr.feed({"type": "session.text.started", "data": {
        "sessionID": "oc-1", "assistantMessageID": "am1", "ordinal": 0,
    }}))
    oc_events.extend(oc_tr.feed({"type": "session.text.delta", "data": {
        "sessionID": "oc-1", "assistantMessageID": "am1", "ordinal": 0, "delta": "Draft answer...",
    }}))
    oc_events.extend(oc_tr.feed({"type": "session.retry.scheduled", "data": {
        "sessionID": "oc-1", "assistantMessageID": "am1", "attempt": 1,
        "error": {"name": "APIError", "data": {"statusCode": 503, "message": "Service Unavailable"}},
    }}))
    oc_events.extend(oc_tr.feed({"type": "session.step.failed", "data": {
        "sessionID": "oc-1", "assistantMessageID": "am1",
        "error": {"name": "APIError", "data": {"statusCode": 429, "message": "Rate limit exceeded"}},
    }}))
    oc_events.extend(oc_tr.finish())
    check("OpenCode translator emits system/api_retry on retry.scheduled",
          any(e.get("type") == "system" and e.get("subtype") == "api_retry" for e in oc_events), True)
    check("OpenCode translator does NOT flush completed assistant on failed turn",
          [e["type"] for e in oc_events if e.get("type") == "assistant"], [])
    check("OpenCode translator emitted text_delta and error result",
          (any(e.get("type") == "stream_event" for e in oc_events),
           any(e.get("type") == "result" and e.get("is_error") for e in oc_events)),
          (True, True))
    return {"codex": cx_events, "antigravity": ag_events, "opencode": oc_events}


async def test_thread_engine_paths(translated: dict[str, list[dict]]) -> None:
    broker = FakeBroker()
    eng = engine_mod.ThreadEngine(broker)
    srv = broker_mod.Server(broker)
    srv.threads = eng
    srv.thread_model = lambda _p, _e, m: m

    orig_defaults = threads.persona_defaults
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "claude-code", "model": None, "effort": None,
    }

    def make_thread(title: str, engine: str) -> str:
        meta = threads.create("ada", title)
        threads.update(meta["id"], engines={"ada": engine})
        return meta["id"]

    try:
        # 1. Half-reply preservation + zero Markdown + zero push + zero attention + replacement on first visible text
        loam_attention.done(loam_attention.pending())
        broker.notified.clear()
        tid = make_thread("Half-reply lifecycle", "claude-code")
        broker.queue_script([
            {"type": "system", "subtype": "init", "model": "claude-sonnet-4-6"},
            {"type": "stream_event", "parent_tool_use_id": None,
             "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Here is the first half"}}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "You've hit your monthly spend limit"},
        ])
        msg = eng.post_person(tid, "Explain the architecture")
        await wait_idle(eng, tid, "ada")
        _, msgs, _ = threads.read(tid)
        marks = eng.marks_for(tid)
        check("half-reply: nothing saved to Markdown record", [m["id"] for m in msgs], [msg["id"]])
        check("half-reply: seen cursor stayed at m0", (threads.session_for(tid, "ada") or {}).get("through"), "m0")
        check("half-reply: zero phone notifications fired", broker.notified, [])
        check("half-reply: zero attention items enqueued from chat", loam_attention.pending(), [])
        check("half-reply: mark holds partial text + structured limit fields",
              (len(marks), marks[0].get("kind"), (marks[0].get("partial") or {}).get("text"),
               marks[0].get("retryable"), bool(marks[0].get("summary"))),
              (1, "limit", "Here is the first half", True, True))

        # Retry #1 fails BEFORE producing any visible text (after running a tool step) -> original partial stays!
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"path": "a.py"}}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "Invalid model: broken"},
        ])
        eng.retry_turn(tid, "ada", msg["id"])
        await wait_idle(eng, tid, "ada")
        marks_after_fail = eng.marks_for(tid)
        check("retry that fails before visible text keeps original partial",
              ((marks_after_fail[0].get("partial") or {}).get("text"),
               marks_after_fail[0].get("replacing"),
               marks_after_fail[0].get("kind")),
              ("Here is the first half", None, "provider_error"))

        # Retry #2: holds partial with replacing=True during tool step, clears mark right before first message.delta!
        stream = eng.listen(tid)
        saw_replacing_mid_turn = []

        def inspect_mid(_sess):
            m = eng.marks_for(tid)
            saw_replacing_mid_turn.append(
                (len(m), m[0].get("replacing") if m else None,
                 (m[0].get("partial") or {}).get("text") if m else None)
            )

        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "content": [{"type": "tool_use", "id": "t2", "name": "Read", "input": {"path": "b.py"}}]}},
            inspect_mid,
            {"type": "stream_event", "parent_tool_use_id": None,
             "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Fresh complete answer."}}},
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "model": "claude-sonnet-4-6",
                "content": [{"type": "text", "text": "Fresh complete answer."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.retry_turn(tid, "ada", msg["id"])
        await wait_idle(eng, tid, "ada")
        eng.unlisten(tid, stream)
        evs = []
        while not stream.empty():
            evs.append(stream.get_nowait())
        clear_idx = next((i for i, e in enumerate(evs) if e.get("type") == "turn.mark" and e.get("text") is None), -1)
        delta_idx = next((i for i, e in enumerate(evs) if e.get("type") == "message.delta"), -1)
        _, msgs_final, _ = threads.read(tid)
        check("replacing mark stayed held across tool step until first visible text",
              saw_replacing_mid_turn, [(1, True, "Here is the first half")])
        check("replacing mark cleared immediately before first message.delta",
              clear_idx >= 0 and delta_idx > clear_idx, True)
        check("only clean replacement reply saved to Markdown (never stitched)",
              [(m["author"], m["text"]) for m in msgs_final],
              [(msgs_final[0]["author"], "Explain the architecture"), ("ada", "Fresh complete answer.")])
        check("mark is gone after clean replacement", eng.marks_for(tid), [])

        # 1b. End-to-end translated mid-stream failures for Antigravity, OpenCode, and Codex
        for prov, want_text, want_kind in (
            ("antigravity", "Starting plan...", "limit"),
            ("opencode", "Draft answer...", "limit"),
        ):
            tid_p = make_thread(f"Half-reply {prov}", prov)
            broker.queue_script(translated[prov])
            m_p = eng.post_person(tid_p, f"Ask {prov}")
            await wait_idle(eng, tid_p, "ada")
            _, p_msgs, _ = threads.read(tid_p)
            p_marks = eng.marks_for(tid_p)
            check(f"{prov} translated half-reply stays on mark, never in Markdown",
                  ([m["id"] for m in p_msgs], p_marks[0].get("kind"),
                   (p_marks[0].get("partial") or {}).get("text")),
                  ([m_p["id"]], want_kind, want_text))

        # Codex translated mid-stream 502 auto-retries on fresh session, holds partial during retry,
        # and replaces on first visible text of attempt 2!
        tid_cx_hr = make_thread("Codex half-reply auto-retry", "codex")
        broker.starts.clear()
        broker.queue_script(translated["codex"])
        broker.queue_script([
            {"type": "stream_event", "parent_tool_use_id": None,
             "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Clean retry reply."}}},
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "model": "gpt-5-codex",
                "content": [{"type": "text", "text": "Clean retry reply."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_cx_hr, "Codex question")
        await wait_idle(eng, tid_cx_hr, "ada")
        _, cx_msgs, _ = threads.read(tid_cx_hr)
        check("Codex half-reply 502 auto-retries cleanly on fresh session and posts clean reply",
              (len(broker.starts), broker.starts[1]["resume"],
               [(m["author"], m["text"]) for m in cx_msgs][1:], eng.marks_for(tid_cx_hr)),
              (2, False, [("ada", "Clean retry reply.")], []))

        # 2. Pre-tool transient network failure retries quietly (no turn.finished flicker, no continuation prompt)
        tid_net = make_thread("Pre-tool network retry", "claude-code")
        stream_net = eng.listen(tid_net)
        broker.starts.clear()
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 503 Service Unavailable"},
        ])
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "model": "claude-sonnet-4-6",
                "content": [{"type": "text", "text": "Recovered cleanly."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_net, "Ping?")
        await wait_idle(eng, tid_net, "ada")
        eng.unlisten(tid_net, stream_net)
        net_evs = []
        while not stream_net.empty():
            net_evs.append(stream_net.get_nowait())
        retry_evs = [e for e in net_evs if e.get("type") == "turn.retrying"]
        started_evs = [e for e in net_evs if e.get("type") == "turn.started"]
        finished_evs = [e for e in net_evs if e.get("type") == "turn.finished"]
        last_sess = broker.sessions[threads.session_for(tid_net, "ada")["session_id"]]
        check("pre-tool 503 emits turn.retrying (native=False) and succeeds on attempt 2",
              (len(retry_evs), retry_evs[0].get("native"), retry_evs[0].get("attempt"),
               len(started_evs), len(finished_evs)),
              (1, False, 1, 1, 1))
        check("retry prompt is clean with no continuation prompt",
              ("Ping?" in last_sess.prompts[0], "continue" not in last_sess.prompts[0].lower()),
              (True, True))

        # 3. Post-tool NEVER auto-retries across Claude (content_block_start tool_use), Codex (LATE_ITEMS),
        #    Antigravity (NOT_FOUND after tool_use - closes _RetryFresh hole!), and OpenCode (tool_use)
        tid_cl_tool = make_thread("Claude post-tool", "claude-code")
        broker.starts.clear()
        broker.queue_script([
            {"type": "stream_event", "parent_tool_use_id": None,
             "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "id": "tu1", "name": "Bash"}}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 503 Service Unavailable"},
        ])
        eng.post_person(tid_cl_tool, "Run ls")
        await wait_idle(eng, tid_cl_tool, "ada")
        check("Claude content_block_start(tool_use) blocks auto-retry (1 start only)",
              (len(broker.starts), eng.marks_for(tid_cl_tool)[0].get("kind")),
              (1, "network"))

        tid_cx_late = make_thread("Codex late item", "codex")
        broker.starts.clear()
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "had_tool_activity": True, "result": "HTTP 503 Service Unavailable"},
        ])
        eng.post_person(tid_cx_late, "Search web")
        await wait_idle(eng, tid_cx_late, "ada")
        check("Codex had_tool_activity (LATE_ITEMS) blocks auto-retry (1 start only)",
              (len(broker.starts), eng.marks_for(tid_cx_late)[0].get("kind")),
              (1, "network"))

        tid_ag_nf = make_thread("Agy NOT_FOUND post-tool", "antigravity")
        broker.starts.clear()
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "content": [{"type": "tool_use", "id": "ag1", "name": "Bash", "input": {"command": "touch x"}}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "NOT_FOUND (code 404): Requested entity was not found."},
        ])
        eng.post_person(tid_ag_nf, "Create file")
        await wait_idle(eng, tid_ag_nf, "ada")
        check("Antigravity NOT_FOUND after tool_use does NOT _RetryFresh (1 start only)",
              (len(broker.starts), eng.marks_for(tid_ag_nf)[0].get("kind")),
              (1, "provider_error"))

        # 4. Provider-native api_retry emits turn.retrying(native=True)
        tid_native = make_thread("Native api_retry", "claude-code")
        stream_nat = eng.listen(tid_native)
        broker.queue_script([
            {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 3,
             "retry_delay_ms": 1200, "error": "server_error"},
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "content": [{"type": "text", "text": "OK after native retry."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_native, "Hi")
        await wait_idle(eng, tid_native, "ada")
        eng.unlisten(tid_native, stream_nat)
        nat_evs = []
        while not stream_nat.empty():
            nat_evs.append(stream_nat.get_nowait())
        nat_retries = [e for e in nat_evs if e.get("type") == "turn.retrying"]
        check("provider-native api_retry emits turn.retrying(native=True)",
              (len(nat_retries), nat_retries[0].get("native"), nat_retries[0].get("delay_ms")),
              (1, True, 1200))

        # 4b. Stopping a turn (mark_ended) during retry backoff wakes immediately
        orig_delays = engine_mod.NETWORK_RETRY_DELAYS
        engine_mod.NETWORK_RETRY_DELAYS = (30.0, 30.0, 30.0)
        try:
            tid_stop = make_thread("Stop during retry", "claude-code")
            broker.starts.clear()
            broker.queue_script([
                {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
                 "is_error": True, "result": "HTTP 503 Service Unavailable"},
            ])
            t0 = time.monotonic()
            eng.post_person(tid_stop, "Cancel me")
            # Wait until turn enters retrying backoff
            for _ in range(200):
                if (eng.turns.get((tid_stop, "ada")) or {}).get("retrying"):
                    break
                await asyncio.sleep(0.01)
            sess_stop = eng.turn_sessions.get((tid_stop, "ada"))
            eng.mark_ended(sess_stop.id)
            await wait_idle(eng, tid_stop, "ada", timeout=3.0)
            elapsed_stop = time.monotonic() - t0
            check("mark_ended wakes retry backoff sleep immediately (< 2s vs 30s delay)",
                  (elapsed_stop < 2.0, len(broker.starts)), (True, 1))
        finally:
            engine_mod.NETWORK_RETRY_DELAYS = orig_delays

        # 5. PR #26 regression: non-fatal notice never hides 'ended without a reply'
        tid_p26 = make_thread("PR 26 notice", "claude-code")
        broker.queue_script([
            {"type": "system", "subtype": "notice", "message": "Skipped unreadable attachment foo.heic"},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_p26, "Look at this")
        await wait_idle(eng, tid_p26, "ada")
        p26_marks = eng.marks_for(tid_p26)
        check("PR #26 regression: non-fatal notice never hides 'ended without a reply'",
              (len(p26_marks), p26_marks[0]["text"], p26_marks[0].get("kind"),
               p26_marks[0].get("reason"), p26_marks[0].get("button"), p26_marks[0].get("retryable")),
              (1, "Ada's turn ended without a reply", "empty", "Ended without a reply", "retry", True))

        # 5b. Session exit (broker.exit) and session closed (EOF) both emit structured 'killed' marks
        tid_exit = make_thread("Session exited", "claude-code")
        broker.queue_script([
            {"type": "broker.exit", "reason": "exit", "exit_code": 1},
        ])
        eng.post_person(tid_exit, "Check exit")
        await wait_idle(eng, tid_exit, "ada")
        exit_marks = eng.marks_for(tid_exit)
        check("session exit emits structured killed mark with Try again",
              (len(exit_marks), exit_marks[0].get("kind"), exit_marks[0].get("reason"),
               exit_marks[0].get("button"), exit_marks[0].get("retryable")),
              (1, "killed", "Stopped unexpectedly", "retry", True))

        tid_closed = make_thread("Session closed", "claude-code")
        broker.queue_script([None])  # EOF on event stream -> ended='closed'
        eng.post_person(tid_closed, "Check closed")
        await wait_idle(eng, tid_closed, "ada")
        closed_marks = eng.marks_for(tid_closed)
        check("session closed emits structured killed mark with Try again",
              (len(closed_marks), closed_marks[0].get("kind"), closed_marks[0].get("reason"),
               closed_marks[0].get("button"), closed_marks[0].get("retryable")),
              (1, "killed", "Stopped unexpectedly", "retry", True))

        # 5c. Owner-stopped turn where harness answers with result(error_interrupted) before
        #     broker.exit (real t-68cd4e80 regression): posts ended_line, NEVER a bare mark.
        tid_stop_res = make_thread("Stop with interrupted result", "antigravity")
        broker.queue_script([
            lambda s: eng.mark_ended(s.id, by="owner"),
            {"type": "result", "parent_tool_use_id": None,
             "subtype": "error_interrupted", "is_error": True,
             "result": "interrupted", "provider": "antigravity"},
            {"type": "broker.exit", "exit_code": 1},
        ])
        eng.post_person(tid_stop_res, "Start long work")
        await wait_idle(eng, tid_stop_res, "ada")
        stop_marks = eng.marks_for(tid_stop_res)
        _, stop_msgs, _ = threads.read(tid_stop_res)
        stop_sys = [m["text"] for m in stop_msgs if m.get("kind") == "system"]
        check("owner-stopped turn with result(error_interrupted) posts ended_line and writes no bare mark",
              (len(stop_marks), any("ended Ada's turn" in s for s in stop_sys)),
              (0, True))

        # 5d. Legacy unstructured marks on disk upgrade at load in marks_for(), while
        #     no-agent thread marks and archived-agent marks stay plain Loam lines.
        tid_legacy = make_thread("Legacy marks", "antigravity")
        threads.update(tid_legacy, models={"ada": "gemini-4-neon-xhigh"})
        eng._marks_all()[tid_legacy] = {
            "ada": {
                "persona": "ada",
                "text": "Ada's turn ended without a reply",
                "at": "2026-12-18T02:33:21Z",
            },
            "": {
                "persona": None,
                "text": "Nobody to reach: bring someone in first",
                "at": "2026-11-19T19:18:00Z",
            },
        }
        leg = eng.marks_for(tid_legacy)
        leg_nobody = next(m for m in leg if m.get("persona") is None)
        leg_ada = next(m for m in leg if m.get("persona") == "ada")
        check("legacy 'ended without a reply' mark upgrades at load with kind, reason, button, provider, model",
              (leg_ada.get("kind"), leg_ada.get("reason"), leg_ada.get("button"),
               leg_ada.get("button_label"), leg_ada.get("retryable"),
               leg_ada.get("provider"), leg_ada.get("model")),
              ("empty", "Ended without a reply", "retry", "Try again", True,
               "antigravity", "gemini-4-neon-xhigh"))
        check("thread-level 'Nobody to reach' mark stays bare Loam line",
              (leg_nobody.get("kind"), leg_nobody.get("reason"), leg_nobody.get("text")),
              (None, None, "Nobody to reach: bring someone in first"))

        for leg_text, exp_kind, exp_reason in [
            ("Ada's turn ended: its session exited", "killed", "Stopped unexpectedly"),
            ("Ada's turn ended: its session closed", "killed", "Stopped unexpectedly"),
            ("Ada's turn ended: the broker restarted", "killed", "Loam restarted"),
        ]:
            eng._marks_all()[tid_legacy] = {
                "ada": {"persona": "ada", "text": leg_text, "at": "2026-12-18T02:33:21Z"},
            }
            got_m = eng.marks_for(tid_legacy)[0]
            check(f"legacy mark {leg_text!r} upgrades to structured capsule",
                  (got_m.get("kind"), got_m.get("reason"), got_m.get("button"), got_m.get("retryable")),
                  (exp_kind, exp_reason, "retry", True))

        eng._marks_all()[tid_legacy] = {
            "ada": {
                "persona": "ada",
                "text": "Ada is archived, so it won't answer. Tag another agent, or restore Ada in Settings › Agents › Archived.",
                "at": "2026-12-18T02:33:21Z",
            },
        }
        arch_m = eng.marks_for(tid_legacy)[0]
        check("archived agent mark stays plain Loam notice (no failure kind)",
              (arch_m.get("kind"), arch_m.get("reason")), (None, None))

        # 6. Live server-side sign-in expiry flips loam_check immediately & clears on successful turn
        failures.clear_auth_refusal("claude-code")
        tid_auth = make_thread("Live auth expiry", "claude-code")
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "error": "authentication_failed",
             "message": {"role": "assistant", "model": "<synthetic>",
                         "content": [{"type": "text", "text": "OAuth token has expired"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "OAuth token has expired"},
        ])
        eng.post_person(tid_auth, "Hello?")
        await wait_idle(eng, tid_auth, "ada")
        check("chat signin failure immediately records live auth refusal",
              "claude-code" in failures.active_auth_refusals(), True)

        rs_blocked = loam_check.run_status(
            time.time(),
            ["ada"],
            {"claude-code": {"connected": True}},
        )
        check("loam_check flips agents_can_run=False immediately on live Claude signin refusal",
              (rs_blocked["agents_can_run"], rs_blocked["why"],
               rs_blocked["action"]["label"], rs_blocked["action"]["provider"]),
              (False, ["Sign in to Claude again"], "Sign in to Claude again", "claude-code"))

        # Successful turn clears the live auth refusal automatically
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None, "message": {
                "role": "assistant", "content": [{"type": "text", "text": "Back online!"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success", "is_error": False, "num_turns": 1},
        ])
        eng.retry_turn(tid_auth, "ada")
        await wait_idle(eng, tid_auth, "ada")
        check("successful turn clears live auth refusal immediately",
              "claude-code" in failures.active_auth_refusals(), False)
        rs_recovered = loam_check.run_status(
            time.time(),
            ["ada"],
            {"claude-code": {"connected": True}},
        )
        check("loam_check flips back to agents_can_run=True after successful turn",
              rs_recovered["agents_can_run"], True)

        # OpenCode live auth refusal says 'Check your OpenCode key' (Decision #3)
        failures.record_auth_refusal("opencode", "401 Invalid API key", source="test")
        rs_oc = loam_check.run_status(
            time.time(),
            ["ada"],
            {"opencode": {"connected": True}},
        )
        check("loam_check uses 'Check your OpenCode key' for OpenCode auth refusal",
              (rs_oc["agents_can_run"], rs_oc["why"], rs_oc["action"]["label"]),
              (False, ["Check your OpenCode key"], "Check your OpenCode key"))
        failures.clear_auth_refusal("opencode")
    finally:
        threads.persona_defaults = orig_defaults


def test_non_chat_and_activity() -> None:
    import loam_activity as activity
    import loam_schedule as ls

    activity.WAKE_LOGS = TMP / "logs"

    # 1. Issue #18: Claude OAuth expiry in engineer-job classifies as signin + account_refused + Activity why
    ej = load_bin("engineer_job_uf", "engineer-job")
    sess_dir = TMP / "claude-sessions" / "proj"
    sess_dir.mkdir(parents=True)
    sid = "claude-oauth-expired-18"
    (sess_dir / f"{sid}.jsonl").write_text(
        json.dumps({
            "type": "assistant",
            "isApiErrorMessage": True,
            "error": "authentication_failed",
            "message": {"id": "msg_1", "content": [{"type": "text", "text": "OAuth token has expired"}]},
        }) + "\n",
        encoding="utf-8",
    )
    orig_sessions_dir = loam_session.SESSIONS_DIR
    loam_session.SESSIONS_DIR = TMP / "claude-sessions"
    try:
        f_ej, cause = ej._classify_job_failure(
            "claude",
            outcome="exited 1 (subtype=None)",
            returncode=1,
            timed_out=False,
            capped=False,
            ceiling={},
            envelope={"session_id": sid},
            ran_as=sid,
            model="claude-opus-4-7",
        )
        check("Issue #18: Claude engineer-job OAuth expiry classifies as signin (not exited 1)",
              (f_ej.kind, f_ej.summary, f_ej.owner_action_needed, cause),
              ("signin", "Claude needs you to sign in again", True,
               "authentication_failed: OAuth token has expired"))
        check("loam_session.has_tool_activity is False for error-only session",
              loam_session.has_tool_activity(sid), False)
        (sess_dir / f"{sid}.jsonl").write_text(
            json.dumps({
                "type": "assistant",
                "message": {"id": "msg_2", "content": [{"type": "tool_use", "id": "tu_1", "name": "Bash"}]},
            }) + "\n",
            encoding="utf-8",
        )
        check("loam_session.has_tool_activity is True once any tool_use block lands",
              loam_session.has_tool_activity(sid), True)
    finally:
        loam_session.SESSIONS_DIR = orig_sessions_dir

    # 2. Activity plain `why` on failed wake fire (including OOM killed) & reviewer run
    started = "2026-12-17T10:00:00Z"
    finished = "2026-12-17T10:01:00Z"
    oom_fail = failures.classify("claude-code", raw_error="oom-kill", explicit_kind="killed", oom=True).activity_dict()
    (TMP / "logs" / "wake-ada.jsonl").write_text(
        json.dumps({
            "ts": started, "finished": finished, "ok": False, "stage": "died_mid_run",
            "lane": "reflection", "systemd_result": "oom-kill",
            "error": "reflection died mid-run", "failure": oom_fail,
        }) + "\n",
        encoding="utf-8",
    )
    fire_item = activity._fire_item({
        "id": "fire-1", "ts": finished, "agent": "ada", "record": "reflection",
        "outcome": "killed", "lane": "reflection", "started": started, "finished": finished,
        "stage": "systemd result=oom-kill code=killed status=9",
    })
    check("Activity failed fire exposes plain 'Ran out of memory' in why + failure",
          (fire_item.get("why"), (fire_item.get("failure") or {}).get("kind")),
          ("Ran out of memory", "killed"))

    # 3. Reviewer runs appear in Activity with plain why
    rev_fail = failures.classify("opencode", raw_error="401 Invalid API key", model="opencode-go/glm-5").activity_dict()
    (TMP / "logs" / "reviewer.jsonl").write_text(
        json.dumps({
            "run": "20261217-100200", "lane": "review", "persona": "ada",
            "started": started, "finished": finished, "ok": False,
            "stage": "account_refused", "outcome": "account_refused (opencode: 401 Invalid API key)",
            "failure": rev_fail,
        }) + "\n",
        encoding="utf-8",
    )
    rev_items = activity.reviewer_runs()
    check("Activity reviewer_runs() surfaces failed review with plain why",
          (len(rev_items), rev_items[0]["kind"], rev_items[0]["agent"],
           rev_items[0]["outcome"], rev_items[0].get("why")),
          (1, "fire", "reviewer", "failed", "OpenCode needs a valid key"))

    # 4. bin/wake with LANE_PROVIDER=None writes failed wake log, Activity fire, and wakes attention
    wake = load_bin("wake_uf", "wake")
    wake.LOG_DIR = TMP / "logs"
    wake.STATE_DIR = TMP / "state" / "wake"
    loam_attention.done(loam_attention.pending())
    orig_choice = wake.loam_profile.lane_choice
    orig_due = wake.loam_due.refuse_if_not_due
    orig_argv = list(sys.argv)
    try:
        wake.loam_profile.lane_choice = lambda *a, **kw: {
            "provider": None, "model": None, "effort": None,
            "note": "Connect a provider in Settings › Connections.",
        }
        wake.loam_due.refuse_if_not_due = lambda *a, **kw: False
        sys.argv = ["wake", str(TMP / "ai-labs" / "iris")]
        rc = wake._main()
        iris_rows = [json.loads(line) for line in (TMP / "logs" / "wake-iris.jsonl").read_text().splitlines() if line.strip()]
        att_facts = [r["fact"] for r in loam_attention.pending()]
        sched_fires = [e for e in ls.events() if e.get("agent") == "iris" and e.get("kind") == "fire"]
        check("bin/wake LANE_PROVIDER=None logs failed row, fire, and notifies attention",
              (rc, iris_rows[-1]["ok"], iris_rows[-1]["stage"],
               iris_rows[-1]["failure"]["summary"],
               sched_fires[-1]["outcome"],
               any("No AI provider is connected" in f and "Only the owner can fix this." in f for f in att_facts)),
              (0, False, "no_provider", "No AI provider is connected", "failed", True))
    finally:
        wake.loam_profile.lane_choice = orig_choice
        wake.loam_due.refuse_if_not_due = orig_due
        sys.argv = orig_argv

    # 5. bin/wake pre-tool transient 503 retries quietly and succeeds; post-tool 503 never retries
    import loam_codex_wake as cw
    import loam_identity
    wake.LANE_PROVIDER, wake.LANE_MODEL, wake.LANE_EFFORT = "codex", "gpt-5-codex", None
    orig_login_refusal = cw.login_refusal
    orig_preflight = loam_identity.preflight_identity
    orig_cw_run = cw.run
    orig_cw_instr = cw.instructions
    orig_cw_env = cw.env_for_lane
    orig_lane_prompt = wake.lane_prompt
    calls_pre: list[int] = []
    try:
        cw.login_refusal = lambda: None
        loam_identity.preflight_identity = lambda *a, **kw: ("canary", "decoy")
        cw.instructions = lambda *a, **kw: "instructions"
        cw.env_for_lane = lambda: {}
        wake.lane_prompt = lambda *a, **kw: ("prompt", "abc123", TMP / "state" / "wake" / "ada.json")

        def run_flaky(*a, **kw):
            calls_pre.append(1)
            if len(calls_pre) == 1:
                return cw.Outcome(ok=False, error="HTTP 503 Service Unavailable", had_tool_activity=False)
            return cw.Outcome(ok=True, reply="All clear", thread_id="th-ok")

        cw.run = run_flaky
        rc_pre = wake.run_codex(TMP / "ai-labs" / "ada", "ada", TMP / "vault", started, None, "reflection", None, None)
        check("bin/wake pre-tool transient 503 retries quietly and succeeds on attempt 2",
              (rc_pre, len(calls_pre)), (0, 2))

        calls_post: list[int] = []

        def run_post_tool(*a, **kw):
            calls_post.append(1)
            return cw.Outcome(ok=False, error="HTTP 503 Service Unavailable", had_tool_activity=True)

        cw.run = run_post_tool
        rc_post = wake.run_codex(TMP / "ai-labs" / "ada", "ada", TMP / "vault", started, None, "reflection", None, None)
        check("bin/wake post-tool transient 503 NEVER auto-retries (1 attempt only)",
              (rc_post, len(calls_post)), (4, 1))
    finally:
        cw.login_refusal = orig_login_refusal
        loam_identity.preflight_identity = orig_preflight
        cw.run = orig_cw_run
        cw.instructions = orig_cw_instr
        cw.env_for_lane = orig_cw_env
        wake.lane_prompt = orig_lane_prompt

    # 6. Out-of-band credential file updates auto-clear recorded auth refusals
    #    on Antigravity (TOKEN_FILE) and OpenCode (GO_AUTH_FILE / fireworks.env).
    import loam_antigravity as agy_mod
    import loam_keys as keys_mod
    import loam_opencode as oc_mod
    orig_agy_tok = agy_mod.TOKEN_FILE
    orig_oc_go = oc_mod.GO_AUTH_FILE
    orig_keys_dir = keys_mod.keys_dir
    try:
        cred_dir = TMP / "creds"
        cred_dir.mkdir(parents=True, exist_ok=True)
        agy_tok = cred_dir / "antigravity-oauth-token"
        oc_go = cred_dir / "go-auth.json"
        fw_env = cred_dir / "fireworks.env"
        agy_tok.write_text("old", encoding="utf-8")
        oc_go.write_text("{}", encoding="utf-8")
        fw_env.write_text("FIREWORKS_API_KEY=old\n", encoding="utf-8")
        os.utime(agy_tok, (1_700_000_000, 1_700_000_000))
        os.utime(oc_go, (1_700_000_000, 1_700_000_000))
        os.utime(fw_env, (1_700_000_000, 1_700_000_000))
        agy_mod.TOKEN_FILE = agy_tok
        oc_mod.GO_AUTH_FILE = oc_go
        keys_mod.keys_dir = lambda: cred_dir

        failures.record_auth_refusal("antigravity", "UNAUTHENTICATED", source="test")
        failures.record_auth_refusal("opencode", "Invalid API key", source="test")
        before = set(failures.active_auth_refusals().keys())
        os.utime(agy_tok, (1_700_000_100, 1_700_000_100))
        os.utime(fw_env, (1_700_000_100, 1_700_000_100))
        after = set(failures.active_auth_refusals().keys())
        check("credential mtime advance auto-clears Antigravity and OpenCode auth refusals",
              ("antigravity" in before and "opencode" in before,
               "antigravity" not in after and "opencode" not in after),
              (True, True))
    finally:
        agy_mod.TOKEN_FILE = orig_agy_tok
        oc_mod.GO_AUTH_FILE = orig_oc_go
        keys_mod.keys_dir = orig_keys_dir

    # 7. Limit classification must NEVER spawn CLI/HTTP probes on the broker loop
    orig_ag_probe = agy_mod._probe
    orig_oc_probe = oc_mod._probe
    orig_ag_cache = agy_mod._login_cache
    orig_oc_cache = oc_mod._login_cache
    probe_calls: list[str] = []
    try:
        agy_mod._login_cache = None
        oc_mod._login_cache = None
        agy_mod._probe = lambda *a, **kw: (probe_calls.append("agy"), {"connected": False})[1]
        oc_mod._probe = lambda *a, **kw: (probe_calls.append("oc"), {"connected": False})[1]
        t0 = time.monotonic()
        f_lim = failures.classify("claude-code", raw_error="HTTP 429 rate_limit", retryable=True)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        check("limit classification never invokes agy/opencode probes and finishes fast",
              (f_lim.kind, probe_calls, elapsed_ms < 500.0),
              ("limit", [], True))
    finally:
        agy_mod._probe = orig_ag_probe
        oc_mod._probe = orig_oc_probe
        agy_mod._login_cache = orig_ag_cache
        oc_mod._login_cache = orig_oc_cache


async def main() -> None:
    try:
        test_classifier_matrix()
        translated = test_translators_half_reply()
        await test_thread_engine_paths(translated)
        test_non_chat_and_activity()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    asyncio.run(main())
