#!/usr/bin/env python3
"""Verify intermediary while-working messages across all four providers.

Covers:
1. Claude Code (`claude-code`): streamed `text_delta` + complete `assistant` text,
   non-delta `assistant` text, `thinking_delta`/`thinking` exclusion, >160-char
   untruncated capture, live SSE `message.delta` + `turn.step.said`, mid-turn
   snapshot `segments`/`draft`/`did`, no `"Said:"` prefix, finished persistence.
2. Codex (`codex`): `agentMessage` with `phase="commentary"` and
   `phase="partial_answer"` vs `phase="final_answer"`, non-delta `item/completed`,
   `item/started` initial text, unclosed text flush at `turn/completed`,
   `reasoning`/`plan` suppression, immediate live streaming during active
   in-turn helper subagents (including late phase confirmation on `item/completed`).
3. Antigravity (`antigravity`): `step_update` `agent_response` via `text_delta`,
   cumulative `text` fallback, early root text flush before tool/result without
   `DONE`, subagent stream isolation, `thinking`/`thinking_delta` exclusion,
   no duplication against concatenated `result.response`.
4. OpenCode (`opencode`): `opencode serve` SSE `message.part.updated` +
   `message.part.delta`, out-of-order delta buffering without leaking `reasoning`,
   `synthetic`/`ignored` text exclusion, consecutive root text parts closing
   cleanly, and multi-step tool interleaving.
5. Engine invariants: consecutive text blocks separated by `\\n\\n` in live draft,
   `auto_title` tag stripping on `did` (`kind="said"` and legacy `"Said: "`),
   `NO_REPLY` quiet-turn withholding, `max_tools` snapshot trimming keeping all
   spoken messages intact, and `recover_late` preserving full `segments`.
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-interim-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
for who in ("iris", "ada"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who.capitalize()}), encoding="utf-8")
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_antigravity as agy  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_provider_session as ps  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.SESSION_DIR = TMP / "broker-sessions"
cfg.SESSION_DIR.mkdir(parents=True)

OWNER = cfg.lc.OWNER_ID

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

LONG_NOTE_1 = (
    "Reading back through the record before I answer: our October conversation on "
    "craft, your pages from this week, and what you've actually built and how. "
    "A little longer than 160 characters."
)
assert len(LONG_NOTE_1) > 180
LONG_NOTE_2 = (
    "Still reading: your own principles and leadership notes now, then how you've "
    "actually shaped Loam's agents across every provider before writing the answer."
)
assert len(LONG_NOTE_2) > 150
FINAL_TEXT = "Here is the complete final answer after reading everything."

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok:
        print(f"      got:    {got!r}")
        print(f"      wanted: {want!r}")


class ControlledSession:
    """In-memory session where tests push broker events step by step."""

    def __init__(self, sid: str, persona: str, provider: str, model: str):
        self.id = sid
        self.agent = persona
        self.provider = provider
        self.model = model
        self.state = "running"
        self.tell_time = False
        self.idle_timeout_s = 600
        self.seq = 0
        self.journal: list[dict] = []
        self.watchers: set[asyncio.Queue] = set()
        self.background_tasks: list[dict] = []
        self.title: str | None = None
        self.turns: list[dict] = []
        self.sent = asyncio.Event()
        self.prompts: list[str] = []

    def save(self) -> None:
        pass

    def is_live(self) -> bool:
        return self.state == "running"

    def working_behind(self) -> bool:
        return False

    def watch(self, q: asyncio.Queue) -> None:
        self.watchers.add(q)

    def unwatch(self, q: asyncio.Queue) -> None:
        self.watchers.discard(q)

    def replay(self, since: int) -> list[dict]:
        return [e for e in self.journal if e.get("seq", 0) > since]

    async def send_message(self, prompt: str, attachments=None) -> int:
        self.prompts.append(prompt)
        self.sent.set()
        return self.seq

    def push(self, event: dict) -> None:
        self.seq += 1
        stamped = {**event, "seq": self.seq, "session_id": self.id}
        self.journal.append(stamped)
        for q in list(self.watchers):
            q.put_nowait(stamped)

    def push_many(self, events: list[dict]) -> None:
        for ev in events:
            self.push(ev)


class FakeBroker:
    def __init__(self) -> None:
        self.sessions: dict[str, ControlledSession] = {}
        self.stopping = False
        self.remote = False
        self.next_session: ControlledSession | None = None

    async def start_session(self, persona, session_id=None, resume=False,
                            provider="claude-code", model=None, effort=None,
                            loam_thread_id=None):
        if self.next_session is not None:
            sess = self.next_session
            self.next_session = None
        else:
            sid = session_id or f"s-{len(self.sessions) + 1}"
            sess = ControlledSession(sid, persona, provider, model or "test-model")
        self.sessions[sess.id] = sess
        return sess

    def load(self, sid: str) -> ControlledSession:
        return self.sessions[sid]


async def drain_queue(q: asyncio.Queue) -> list[dict]:
    await asyncio.sleep(0.02)
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


async def settle(eng, tid: str) -> None:
    for _ in range(200):
        await asyncio.sleep(0.01)
        if eng.settled(tid):
            return
    raise AssertionError(f"thread {tid} did not settle")


def make_engine():
    fake = FakeBroker()
    eng = engine_mod.ThreadEngine(fake)
    return fake, eng


async def run_provider_e2e(provider: str, model: str, feed_steps) -> None:
    """Drive a live turn through ThreadEngine for one provider, inspecting SSE
    events and mid-turn snapshot state while the turn is STILL running, then
    checking saved message `segments`, `did`, and `text` after completion."""
    fake, eng = make_engine()
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or provider, "model": model, "effort": None}
    row = threads.create("iris", f"{provider} test")
    tid = row["id"]
    sess = ControlledSession(f"sess-{provider}", "iris", provider, model)
    fake.next_session = sess
    sse = eng.listen(tid)
    try:
        threads.append(tid, OWNER, "Please check everything first.")
        eng.schedule(engine_mod.Turn(tid, "iris", 0, "human"))
        await asyncio.wait_for(sess.sent.wait(), timeout=2.0)

        await feed_steps(sess, eng, tid, sse)
        await settle(eng, tid)
        after_events = await drain_queue(sse)

        done_evs = [e for e in after_events if e.get("type") == "message.done"]
        check(f"[{provider}] finished emits message.done", len(done_evs), 1)
        threads._CACHE.clear()
        saved = threads.read(tid)[1][-1]
        check(f"[{provider}] saved text is clean final reply", saved["text"], FINAL_TEXT)
        seg_texts = [s["text"] for s in saved.get("segments") or [] if "text" in s]
        check(f"[{provider}] saved segments hold full >160-char notes",
              seg_texts, [LONG_NOTE_1, LONG_NOTE_2])
        said_did = [d for d in saved.get("did") or [] if d.get("kind") == "said"]
        check(f"[{provider}] saved did uses kind='said' untruncated without 'Said:'",
              said_did, [
                  {"kind": "said", "text": LONG_NOTE_1, "label": LONG_NOTE_1},
                  {"kind": "said", "text": LONG_NOTE_2, "label": LONG_NOTE_2},
              ])
        check(f"[{provider}] no saved did label begins with legacy 'Said: '",
              any(str(d.get("label", "")).startswith("Said: ") for d in saved.get("did") or []),
              False)
        check(f"[{provider}] private thinking never leaked into saved message",
              "SECRET_THOUGHT" in json.dumps(saved), False)
    finally:
        eng.unlisten(tid, sse)


async def test_claude_code() -> None:
    async def feed(sess, eng, tid, sse):
        sess.push({"type": "system", "subtype": "init", "model": "claude-fable-5-2"})
        # Private thinking must never be emitted as spoken text.
        sess.push({"type": "stream_event", "parent_tool_use_id": None,
                   "event": {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "thinking_delta", "thinking": "SECRET_THOUGHT"}}})
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "thinking", "thinking": "SECRET_THOUGHT"}]}})
        # First tool call.
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "tool_use", "id": "t1", "name": "Bash",
                                            "input": {"description": "List notes"}}]}})
        # First >160-char intermediary message streamed via text_delta + assistant.
        half = len(LONG_NOTE_1) // 2
        sess.push({"type": "stream_event", "parent_tool_use_id": None,
                   "event": {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "text_delta", "text": LONG_NOTE_1[:half]}}})
        sess.push({"type": "stream_event", "parent_tool_use_id": None,
                   "event": {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "text_delta", "text": LONG_NOTE_1[half:]}}})
        evs = await drain_queue(sse)
        deltas = [e for e in evs if e.get("type") == "message.delta"]
        check("[claude-code] live SSE delivers full >160-char note before tool starts",
              deltas[-1]["draft"], LONG_NOTE_1)
        check("[claude-code] mid-turn snapshot carries live draft before next tool",
              eng.live_turns(tid)[0].get("draft"), LONG_NOTE_1)

        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "text", "text": LONG_NOTE_1}]}})
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "tool_use", "id": "t2", "name": "Read",
                                            "input": {"file_path": "/w/notes.md"}}]}})
        evs2 = await drain_queue(sse)
        step_evs = [e for e in evs2 if e.get("type") == "turn.step"]
        check("[claude-code] turn.step carries full closed `said` text",
              step_evs[-1].get("said"), LONG_NOTE_1)
        mid = eng.live_turns(tid)[0]
        check("[claude-code] mid-turn snapshot segments keep full note interleaved with tools",
              mid.get("segments"), [
                  {"did": [{"label": "Bash: List notes"}]},
                  {"text": LONG_NOTE_1},
                  {"did": [{"label": "Read: /w/notes.md"}]},
              ])
        check("[claude-code] mid-turn snapshot clears draft once tool starts",
              "draft" in mid, False)

        # Second intermediary message emitted ONLY via assistant block (no text_delta!).
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "text", "text": LONG_NOTE_2}]}})
        evs3 = await drain_queue(sse)
        check("[claude-code] non-delta assistant text emits message.delta immediately",
              [e["draft"] for e in evs3 if e.get("type") == "message.delta"],
              [LONG_NOTE_2])
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "tool_use", "id": "t3", "name": "Read",
                                            "input": {"file_path": "/w/final.md"}}]}})
        await drain_queue(sse)

        # Final answer.
        sess.push({"type": "assistant", "parent_tool_use_id": None,
                   "message": {"model": "claude-fable-5-2", "role": "assistant",
                               "content": [{"type": "text", "text": FINAL_TEXT}]}})
        sess.push({"type": "result", "parent_tool_use_id": None,
                   "subtype": "success", "is_error": False})

    await run_provider_e2e("claude-code", "claude-fable-5-2", feed)


async def test_codex() -> None:
    tr = codex.Translator("sess-codex")
    tr.model = "gpt-6-luna"

    async def feed(sess, eng, tid, sse):
        sess.push_many(tr.feed("turn/started", {"threadId": "th1", "turn": {"id": "tu1"}}))
        # Private reasoning & plan stay silent.
        sess.push_many(tr.feed("item/started", {"item": {"type": "reasoning", "id": "r1"}}))
        sess.push_many(tr.feed("item/reasoning/textDelta", {"itemId": "r1", "delta": "SECRET_THOUGHT"}))
        sess.push_many(tr.feed("item/completed", {"item": {"type": "reasoning", "id": "r1", "summary": ["SECRET_THOUGHT"]}}))
        sess.push_many(tr.feed("item/completed", {"item": {"type": "plan", "id": "pl1", "text": "SECRET_THOUGHT"}}))
        # First intermediary commentary message (streamed via delta).
        sess.push_many(tr.feed("item/started", {"item": {
            "type": "agentMessage", "id": "am1", "phase": "commentary", "text": ""}}))
        sess.push_many(tr.feed("item/agentMessage/delta", {"itemId": "am1", "delta": LONG_NOTE_1[:60]}))
        sess.push_many(tr.feed("item/agentMessage/delta", {"itemId": "am1", "delta": LONG_NOTE_1[60:]}))
        close_ev = tr.feed("item/completed", {"item": {
            "type": "agentMessage", "id": "am1", "phase": "commentary", "text": LONG_NOTE_1}})
        check("[codex] translator preserves message phase on assistant event",
              close_ev[-1]["message"].get("phase"), "commentary")
        sess.push_many(close_ev)
        evs = await drain_queue(sse)
        check("[codex] commentary streams live mid-turn before tool call",
              [e["draft"] for e in evs if e.get("type") == "message.delta"][-1], LONG_NOTE_1)
        # Tool call 1.
        sess.push_many(tr.feed("item/started", {"item": {
            "type": "commandExecution", "id": "c1", "command": "ls notes"}}))
        sess.push_many(tr.feed("item/completed", {"item": {
            "type": "commandExecution", "id": "c1", "status": "completed", "exitCode": 0, "aggregatedOutput": "a.md"}}))
        await drain_queue(sse)
        # Second intermediary partial_answer delivered ONLY on item/completed (no deltas!).
        sess.push_many(tr.feed("item/completed", {"item": {
            "type": "agentMessage", "id": "am2", "phase": "partial_answer", "text": LONG_NOTE_2}}))
        evs2 = await drain_queue(sse)
        check("[codex] non-delta item/completed still emits live message.delta",
              [e["draft"] for e in evs2 if e.get("type") == "message.delta"], [LONG_NOTE_2])
        # Tool call 2.
        sess.push_many(tr.feed("item/started", {"item": {
            "type": "commandExecution", "id": "c2", "command": "cat a.md"}}))
        sess.push_many(tr.feed("item/completed", {"item": {
            "type": "commandExecution", "id": "c2", "status": "completed", "exitCode": 0, "aggregatedOutput": "ok"}}))
        await drain_queue(sse)
        mid = eng.live_turns(tid)[0]
        check("[codex] mid-turn snapshot keeps both full intermediary notes",
              [s["text"] for s in mid.get("segments") or [] if "text" in s],
              [LONG_NOTE_1, LONG_NOTE_2])
        # Final answer.
        sess.push_many(tr.feed("item/started", {"item": {
            "type": "agentMessage", "id": "am3", "phase": "final_answer", "text": ""}}))
        sess.push_many(tr.feed("item/agentMessage/delta", {"itemId": "am3", "delta": FINAL_TEXT}))
        sess.push_many(tr.feed("item/completed", {"item": {
            "type": "agentMessage", "id": "am3", "phase": "final_answer", "text": FINAL_TEXT}}))
        sess.push_many(tr.feed("turn/completed", {"turn": {"id": "tu1", "status": "completed"}}))

    await run_provider_e2e("codex", "gpt-6-luna", feed)

    # Also test CodexSession subagent buffering: partial_answer and late-confirmed
    # commentary stream immediately while active subagents run; final_answer buffers.
    cs = ps.CodexSession.__new__(ps.CodexSession)
    cs.id = "cs-sub"
    cs.agent = "iris"
    cs.provider = "codex"
    cs.state = "running"
    cs.thread_id = "root-th"
    cs.last_activity = 0.0
    cs.background_tasks = []
    cs._codex = codex.Translator(cs.id)
    cs._codex.model = "gpt-6.2-sol"
    cs._root_turn_active = True
    cs._turn_active = True
    cs._suppress_next_init = False
    cs._root_calls = {}
    cs._active_subagents = {"sub-1": {"task_id": "sub-1", "description": "helper"}}
    cs._running_subagents = {"sub-1"}
    cs._subagent_parents = {"sub-1": "root-th"}
    cs._agent_calls = {}
    cs._agent_said = {}
    cs._buffered_root_msgs = []
    cs._buffered_msg_ids = set()
    cs._holding_for_subagents = False
    cs._hold_cycles = 0
    cs._hold_duration_ms = 0
    cs._held_draft_text = ""
    cs._held_results = []
    cs._hold_continue_task = None
    cs._continuation_spoke = False
    cs._stop_requested = False
    cs._last_rate_limit = None
    cs.pending = {}
    emitted: list[dict] = []
    orig_handle = ps.Session._handle

    async def capture(self, ev):
        if self is cs:
            emitted.append(ev)
        else:
            await orig_handle(self, ev)

    ps.Session._handle = capture
    try:
        # partial_answer streams live even with active helper.
        await cs._handle({"method": "item/started", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "p1", "phase": "partial_answer", "text": ""}}})
        await cs._handle({"method": "item/agentMessage/delta", "params": {
            "threadId": "root-th", "itemId": "p1", "delta": "Partial update."}})
        await cs._handle({"method": "item/completed", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "p1", "phase": "partial_answer", "text": "Partial update."}}})
        check("[codex] partial_answer streams immediately while helper runs",
              any(e.get("type") == "assistant" and e["message"]["content"][0]["text"] == "Partial update."
                  for e in emitted), True)
        emitted.clear()

        # item/started with phase=None buffers, then item/completed phase='commentary' flushes!
        await cs._handle({"method": "item/started", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "c1", "phase": None, "text": ""}}})
        await cs._handle({"method": "item/agentMessage/delta", "params": {
            "threadId": "root-th", "itemId": "c1", "delta": "Late phase commentary."}})
        check("[codex] phase=None deltas buffer while helper runs", emitted, [])
        await cs._handle({"method": "item/completed", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "c1", "phase": "commentary", "text": "Late phase commentary."}}})
        check("[codex] item/completed phase='commentary' flushes immediately",
              any(e.get("type") == "assistant" and e["message"]["content"][0]["text"] == "Late phase commentary."
                  for e in emitted), True)
        emitted.clear()

        # phase='final_answer' stays buffered while helper runs.
        await cs._handle({"method": "item/started", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "f1", "phase": "final_answer", "text": ""}}})
        await cs._handle({"method": "item/completed", "params": {
            "threadId": "root-th",
            "item": {"type": "agentMessage", "id": "f1", "phase": "final_answer", "text": "Premature final."}}})
        check("[codex] final_answer stays buffered while helper runs", emitted, [])
    finally:
        ps.Session._handle = orig_handle

    # Unclosed agentMessage at turn/completed flushes cleanly.
    tr2 = codex.Translator("s-unclosed")
    tr2.feed("turn/started", {"threadId": "t", "turn": {"id": "u"}})
    tr2.feed("item/started", {"item": {"type": "agentMessage", "id": "m1", "text": "Start "}})
    tr2.feed("item/agentMessage/delta", {"itemId": "m1", "delta": "end."})
    tail = tr2.feed("turn/completed", {"turn": {"id": "u", "status": "completed"}})
    check("[codex] turn/completed flushes unclosed agentMessage text",
          [e["message"]["content"][0]["text"] for e in tail if e.get("type") == "assistant"],
          ["Start end."])


async def test_antigravity() -> None:
    tr = agy.Translator("sess-antigravity")

    async def feed(sess, eng, tid, sse):
        sess.push_many(tr.feed({"event": "init", "init": {"model": "gemini-4-carbon-low"}}))
        # Empty agent_response with private thinking_delta only must NOT leak.
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 1, "state": "DONE",
            "step_type": "agent_response", "thinking_delta": "SECRET_THOUGHT",
            "thinking": "SECRET_THOUGHT"}}))
        # Subagent text must never emit root stream_events or become top-level prose.
        sub_evs = tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 2, "state": "DONE",
            "step_type": "agent_response", "text_delta": "SECRET_THOUGHT",
            "subagent_info": {"id": "sub1", "name": "helper"}}})
        check("[antigravity] subagent agent_response emits zero root stream_events",
              [e for e in sub_evs if e.get("type") == "stream_event"], [])
        sess.push_many(sub_evs)
        # First >160-char intermediary message streamed via text_delta WITHOUT DONE
        # before the next tool step arrives (early flush test!).
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 3, "state": "ACTIVE",
            "step_type": "agent_response", "text_delta": LONG_NOTE_1[:80]}}))
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 3, "state": "ACTIVE",
            "step_type": "agent_response", "text_delta": LONG_NOTE_1[80:]}}))
        evs = await drain_queue(sse)
        check("[antigravity] live text_delta streams >160-char note mid-turn",
              [e["draft"] for e in evs if e.get("type") == "message.delta"][-1], LONG_NOTE_1)
        # Tool step arrives before step 3 sends DONE -> translator flushes step 3 cleanly.
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 4, "state": "ACTIVE",
            "step_type": "tool", "tool_name": "run_command",
            "tool_info": {"parameters": {"CommandLine": "echo hi"}}}}))
        # Late DONE for step 3 must not duplicate text.
        check("[antigravity] late DONE after early flush is ignored",
              tr.feed({"event": "step_update", "step_update": {
                  "conversation_id": "conv-1", "step_index": 3, "state": "DONE",
                  "step_type": "agent_response", "text_delta": ""}}), [])
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 4, "state": "DONE",
            "step_type": "tool", "tool_name": "run_command",
            "tool_info": {"output": "hi"}}}))
        await drain_queue(sse)
        # Second intermediary message delivered via cumulative `text` field (no text_delta).
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 5, "state": "DONE",
            "step_type": "agent_response", "text": LONG_NOTE_2}}))
        evs2 = await drain_queue(sse)
        check("[antigravity] cumulative `text` field emits live message.delta",
              [e["draft"] for e in evs2 if e.get("type") == "message.delta"], [LONG_NOTE_2])
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 6, "state": "ACTIVE",
            "step_type": "tool", "tool_name": "read_file",
            "tool_info": {"parameters": {"Path": "/w/notes.md"}}}}))
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 6, "state": "DONE",
            "step_type": "tool", "tool_name": "read_file",
            "tool_info": {"output": "contents"}}}))
        await drain_queue(sse)
        # Final answer (plus concatenated result.response, which must NOT duplicate).
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 7, "state": "ACTIVE",
            "step_type": "agent_response", "text_delta": FINAL_TEXT}}))
        sess.push_many(tr.feed({"event": "step_update", "step_update": {
            "conversation_id": "conv-1", "step_index": 7, "state": "DONE",
            "step_type": "agent_response", "text_delta": "\n"}}))
        sess.push_many(tr.feed({"event": "result", "result": {
            "conversation_id": "conv-1", "status": "SUCCESS",
            "response": f"{LONG_NOTE_1}\n{LONG_NOTE_2}\n{FINAL_TEXT}\n"}}))

    await run_provider_e2e("antigravity", "gemini-4-carbon-low", feed)


async def test_opencode() -> None:
    tr = opencode.Translator("sess-opencode", root_session_id="ses_root")

    async def feed(sess, eng, tid, sse):
        sess.push_many(tr.reset_turn("fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro"))
        # Out-of-order reasoning delta BEFORE part.updated must stay buffered then dropped!
        r_early = tr.feed({"type": "message.part.delta", "properties": {
            "sessionID": "ses_root", "messageID": "m1", "partID": "p_reason",
            "field": "text", "delta": "SECRET_THOUGHT"}})
        check("[opencode] unknown-type delta held before part.updated", r_early, [])
        r_decl = tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_reason", "sessionID": "ses_root", "messageID": "m1",
                     "type": "reasoning", "text": "SECRET_THOUGHT"}}})
        check("[opencode] reasoning part discards buffered delta", r_decl, [])
        # Synthetic and ignored text parts are never spoken.
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_syn", "sessionID": "ses_root", "messageID": "m1",
                     "type": "text", "synthetic": True, "text": "SECRET_THOUGHT"}}}))
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_ign", "sessionID": "ses_root", "messageID": "m1",
                     "type": "text", "ignored": True, "text": "SECRET_THOUGHT"}}}))
        # Out-of-order REAL text delta BEFORE part.updated flushes once type="text" confirmed!
        t_early = tr.feed({"type": "message.part.delta", "properties": {
            "sessionID": "ses_root", "messageID": "m1", "partID": "p_t1",
            "field": "text", "delta": LONG_NOTE_1[:50]}})
        check("[opencode] text delta buffered until type confirmed", t_early, [])
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_t1", "sessionID": "ses_root", "messageID": "m1",
                     "type": "text", "text": ""}}}))
        sess.push_many(tr.feed({"type": "message.part.delta", "properties": {
            "sessionID": "ses_root", "messageID": "m1", "partID": "p_t1",
            "field": "text", "delta": LONG_NOTE_1[50:]}}))
        evs = await drain_queue(sse)
        check("[opencode] buffered + live text deltas deliver full >160-char note",
              [e["draft"] for e in evs if e.get("type") == "message.delta"][-1], LONG_NOTE_1)
        # Tool call flushes p_t1 and emits tool_use.
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_tool1", "sessionID": "ses_root", "messageID": "m1",
                     "type": "tool", "callID": "call1", "tool": "read",
                     "state": {"status": "running", "input": {"filePath": "/w/a.md"}}}}}))
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_tool1", "sessionID": "ses_root", "messageID": "m1",
                     "type": "tool", "callID": "call1", "tool": "read",
                     "state": {"status": "completed", "input": {"filePath": "/w/a.md"}, "output": "ok"}}}}))
        await drain_queue(sse)
        # Second intermediary text part sent via message.part.updated + step-finish.
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_t2", "sessionID": "ses_root", "messageID": "m2",
                     "type": "text", "text": LONG_NOTE_2, "time": {"start": 1, "end": 2}}}}))
        evs2 = await drain_queue(sse)
        check("[opencode] part.updated text streams live mid-turn",
              [e["draft"] for e in evs2 if e.get("type") == "message.delta"][-1], LONG_NOTE_2)
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_sf1", "sessionID": "ses_root", "messageID": "m2",
                     "type": "step-finish", "cost": 0.0,
                     "tokens": {"input": 100, "output": 40, "cache": {"read": 0, "write": 0}}}}}))
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_tool2", "sessionID": "ses_root", "messageID": "m2",
                     "type": "tool", "callID": "call2", "tool": "bash",
                     "state": {"status": "running", "input": {"command": "ls"}}}}}))
        await drain_queue(sse)
        # Final answer + session.idle.
        sess.push_many(tr.feed({"type": "message.part.updated", "properties": {
            "part": {"id": "p_t3", "sessionID": "ses_root", "messageID": "m3",
                     "type": "text", "text": FINAL_TEXT, "time": {"start": 3, "end": 4}}}}))
        sess.push_many(tr.feed({"type": "session.idle", "properties": {"sessionID": "ses_root"}}))

    await run_provider_e2e("opencode", "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro", feed)


async def test_engine_invariants() -> None:
    # 1. Consecutive text blocks without an intervening tool call stay separated by \n\n.
    r = engine_mod.Reply()
    r.add_delta("First block.")
    r.said("First block.")
    r.add_delta("Second block.")
    check("consecutive text blocks separate live draft with blank line",
          r.draft, "First block.\n\nSecond block.")

    # 2. Streamed delta closed by a tool without assistant {text} is still preserved.
    r2 = engine_mod.Reply()
    r2.add_delta(LONG_NOTE_1)
    closed = r2.step("Read: file.md", top=True)
    check("unclosed text_delta flushed on top-level tool step", closed, LONG_NOTE_1)
    check("unclosed text_delta stored as kind='said' untruncated",
          r2.did[0], {"kind": "said", "text": LONG_NOTE_1, "label": LONG_NOTE_1})

    # 3. _strip_title_from_did handles both kind='said' and legacy 'Said: '.
    cleaned = engine_mod._strip_title_from_did([
        {"kind": "said", "text": "<thread-title>New Title</thread-title>\n" + LONG_NOTE_1,
         "label": "<thread-title>New Title</thread-title>\n" + LONG_NOTE_1},
        {"kind": "said", "text": "<thread-title>Only Title</thread-title>",
         "label": "<thread-title>Only Title</thread-title>"},
        {"label": "Said: <thread-title>Old</thread-title>\nLegacy note."},
        {"label": "Read: notes.md"},
    ])
    check("_strip_title_from_did cleans structured and legacy entries", cleaned, [
        {"kind": "said", "text": LONG_NOTE_1, "label": LONG_NOTE_1},
        {"label": "Said: Legacy note."},
        {"label": "Read: notes.md"},
    ])

    # 4. _live_segments trims oldest tool steps past max_tools while keeping ALL spoken text.
    fake, eng = make_engine()
    row = threads.create("iris", "Trim test")
    turn = engine_mod.Turn(row["id"], "iris", 0, "human")
    r3 = engine_mod.Reply()
    r3.said(LONG_NOTE_1)
    for i in range(6):
        r3.step(f"Bash: step {i}", top=True)
    r3.said(LONG_NOTE_2)
    for i in range(4):
        r3.step(f"Read: file {i}", top=True)
    trimmed = engine_mod._live_segments(turn, r3, max_tools=5)
    check("_live_segments keeps every spoken message even when tool calls trimmed",
          [s["text"] for s in trimmed if "text" in s], [LONG_NOTE_1, LONG_NOTE_2])
    check("_live_segments keeps latest max_tools tool entries",
          sum(len(s["did"]) for s in trimmed if "did" in s), 5)

    # 5. Quiet turn NO_REPLY is never leaked into _live_segments or turn.step.said.
    qturn = engine_mod.Turn(row["id"], "iris", 0, "cron:quiet")
    qturn_quiet = engine_mod.Turn(row["id"], "iris", 0, "job:123")
    rq = engine_mod.Reply()
    rq.said("NO_REPLY")
    rq.step("Read: x.md", top=True)
    check("quiet turn NO_REPLY omitted from _live_segments",
          [s for s in engine_mod._live_segments(qturn_quiet, rq) if "text" in s], [])
    _ = qturn

    # 6. recover_late preserves full >160-char segments.
    late_row = threads.create("iris", "Late recovery")
    late_sess = ControlledSession("s-late", "iris", "claude-code", "claude-fable-5-2")
    late_sess.push({"type": "assistant", "parent_tool_use_id": None,
                    "message": {"model": "claude-fable-5-2", "role": "assistant",
                                "content": [{"type": "text", "text": LONG_NOTE_1}]}})
    late_sess.push({"type": "assistant", "parent_tool_use_id": None,
                    "message": {"model": "claude-fable-5-2", "role": "assistant",
                                "content": [{"type": "tool_use", "id": "lt1", "name": "Read",
                                             "input": {"file_path": "/w/a.md"}}]}})
    late_sess.push({"type": "assistant", "parent_tool_use_id": None,
                    "message": {"model": "claude-fable-5-2", "role": "assistant",
                                "content": [{"type": "text", "text": FINAL_TEXT}]}})
    late_sess.push({"type": "result", "parent_tool_use_id": None,
                    "subtype": "success", "is_error": False})
    lturn = engine_mod.Turn(late_row["id"], "iris", 0, "human")
    await eng.recover_late(lturn, late_sess, {"seq": 0}, "claude-code", "claude-fable-5-2")
    threads._CACHE.clear()
    late_msgs = threads.read(late_row["id"])[1]
    check("recover_late preserves full >160-char segments",
          late_msgs[-1].get("segments"),
          [{"text": LONG_NOTE_1}, {"did": [{"label": "Read: /w/a.md"}]}])
    check("recover_late stores kind='said' untruncated in did",
          late_msgs[-1]["did"][0],
          {"kind": "said", "text": LONG_NOTE_1, "label": LONG_NOTE_1})


async def main() -> None:
    await test_claude_code()
    await test_codex()
    await test_antigravity()
    await test_opencode()
    await test_engine_invariants()
    if not all(results):
        print(f"\nFAILED ({results.count(False)}/{len(results)})")
        sys.exit(1)
    print(f"\nALL PASSED ({len(results)} checks)")


if __name__ == "__main__":
    asyncio.run(main())
