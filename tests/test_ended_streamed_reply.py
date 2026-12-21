#!/usr/bin/env python3
"""Verify that ending a turn mid-stream (Stop / Activity End) preserves all
owner-visible streamed text once across all four providers (claude-code,
codex, opencode, antigravity), without doubling completed blocks, without
firing mentions in the ended reply, and without changing empty-stop, normal,
hand-over, or failure paths.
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
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-ended-streamed-"))

os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "state" / "attention")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "state" / "schedule")
os.environ["LOAM_WAITERS_DIR"] = str(TMP / "state" / "waiters")
os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(TMP / "state" / "provider-auth-refusals.json")

for who in ("ada", "sam"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "vault": str(TMP / "vault")}),
        encoding="utf-8",
    )
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_antigravity as agy  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_thread_steps as steps  # noqa: E402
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


broker_mod = load_bin("session_broker_esr", "session-broker")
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

    def __init__(self, agent: str, provider: str, script: list, *,
                 on_stop=None, step_delay: float = 0.002):
        FakeSession.n += 1
        self.agent = agent
        self.provider = provider
        self.id = f"esr-sess-{FakeSession.n}"
        self.model = None
        self.effort = None
        self.subs: set[asyncio.Queue] = set()
        self.script = list(script)
        self.on_stop = on_stop
        self.step_delay = step_delay
        self.prompts: list[str] = []
        self.background_tasks: list[dict] = []
        self.turn_active = False
        self.alive = True
        self.state = "running"
        self.seq = 0
        self.turns: list[dict] = []
        self._stop_event = asyncio.Event()

    def save(self) -> None:
        pass

    def is_live(self) -> bool:
        return self.alive

    def working_behind(self) -> bool:
        return False

    def status(self) -> str:
        return "working" if self.turn_active else "done"

    def meta(self) -> dict:
        return {"id": self.id, "agent": self.agent, "provider": self.provider,
                "state": self.state, "status": self.status()}

    def watch(self, q: asyncio.Queue) -> None:
        self.subs.add(q)

    def unwatch(self, q: asyncio.Queue) -> None:
        self.subs.discard(q)

    async def emit(self, ev) -> None:
        if ev is None:
            for q in list(self.subs):
                q.put_nowait(None)
            return
        self.seq += 1
        out = {**ev, "seq": self.seq} if isinstance(ev, dict) else ev
        for q in list(self.subs):
            q.put_nowait(out)

    async def stop(self, reason: str | None = None) -> None:
        self._stop_event.set()
        if self.on_stop is not None:
            for ev in self.on_stop(self):
                await self.emit(ev)
        else:
            await self.emit({"type": "broker.exit", "session_id": self.id, "exit_code": 143})
        self.alive = False
        self.state = "exited"
        self.turn_active = False
        await self.emit(None)

    async def send_message(self, prompt: str, attachments=None) -> None:
        self.prompts.append(prompt)
        self.turn_active = True

        async def play() -> None:
            await asyncio.sleep(0.005)
            for item in self.script:
                if item == "WAIT_STOP":
                    await self._stop_event.wait()
                    return
                if callable(item):
                    res = item(self)
                    if asyncio.iscoroutine(res):
                        await res
                else:
                    await self.emit(item)
                await asyncio.sleep(self.step_delay)
            self.turn_active = False

        asyncio.create_task(play())


class FakeBroker:
    def __init__(self):
        self.sessions: dict[str, FakeSession] = {}
        self.scripts: list[tuple[list, object, float]] = []
        self.starts: list[tuple[str, str]] = []
        self.stopping = False
        self.remote = False

    def queue_script(self, events: list, *, on_stop=None, step_delay: float = 0.002) -> None:
        self.scripts.append((list(events), on_stop, step_delay))

    async def start_session(self, agent: str, session_id=None, resume: bool = False,
                            provider: str | None = None, model=None, effort=None,
                            **_kw) -> FakeSession:
        events, on_stop, delay = (self.scripts.pop(0) if self.scripts else ([], None, 0.002))
        s = FakeSession(agent, provider or "claude-code", events,
                        on_stop=on_stop, step_delay=delay)
        if session_id:
            s.id = session_id
        s.model = model
        s.effort = effort
        self.sessions[s.id] = s
        self.starts.append((agent, s.provider))
        return s

    def live(self):
        return [s for s in self.sessions.values() if s.is_live()]

    def load(self, sid: str):
        return self.sessions[sid]


def text_delta(chunk: str) -> dict:
    return {
        "type": "stream_event",
        "parent_tool_use_id": None,
        "event": {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": chunk},
        },
    }


def assistant_text(text: str, model: str = "claude-test") -> dict:
    return {
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}],
        },
    }


def assistant_thinking(thought: str = "thinking...") -> dict:
    return {
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {
            "role": "assistant",
            "model": "claude-test",
            "content": [{"type": "thinking", "thinking": thought}],
        },
    }


def assistant_tool(call_id: str, name: str, inp: dict) -> dict:
    return {
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {
            "role": "assistant",
            "model": "claude-test",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": inp}],
        },
    }


def user_tool_result(call_id: str, content: str) -> dict:
    return {
        "type": "user",
        "parent_tool_use_id": None,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call_id, "content": content}],
        },
    }


async def wait_idle(eng, tid: str, persona: str = "ada", timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        q = eng.queues.get((tid, persona))
        if (tid, persona) not in eng.turns and (q is None or q.empty()):
            await asyncio.sleep(0.03)
            if (tid, persona) not in eng.turns and (q is None or q.empty()):
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {(tid, persona)} to settle")


async def call(server, method: str, path: str, body=None):
    w = FakeWriter()
    try:
        await server.route(method, path, {}, body or {}, w)
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.json()


async def run() -> None:
    broker = FakeBroker()
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = broker
    server.threads = engine_mod.ThreadEngine(broker)
    eng = server.threads

    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "claude-code", "model": None, "effort": None,
    }

    def make_thread(title: str, engine: str, members=("ada",), auto_title: bool = False) -> str:
        t = threads.create("ada", None if auto_title else title, members=list(members))
        tid = t["id"]
        threads.update(tid, engines={"ada": engine})
        if auto_title:
            threads.update(tid, title=title, title_source="first_message")
        return tid

    async def stop_via_delete_after_delta(tid: str, expected_draft: str,
                                          persona: str = "ada") -> tuple[int, dict]:
        evq = eng.listen(tid)
        try:
            async with asyncio.timeout(5):
                while True:
                    ev = await evq.get()
                    if ev.get("type") == "message.delta" and ev.get("draft") == expected_draft:
                        break
        finally:
            eng.unlisten(tid, evq)
        sess = eng.turn_sessions[(tid, persona)]
        return await call(server, "DELETE", f"/v1/sessions/{sess.id}")

    # ------------------------------------------------------------------
    # 1. Claude Code: real stream_event deltas + DELETE /v1/sessions/:id
    #    (SIGTERM / broker.exit before any assistant text block).
    #    Includes an @sam mention to verify mentions=False on ended reply.
    # ------------------------------------------------------------------
    tid_claude = make_thread("Claude mid-stream stop", "claude-code", members=("ada", "sam"))
    broker.starts.clear()
    claude_chunks = ["# How compost works\n\n", "Microbes break down ", "@sam leaves and scraps."]
    claude_expected = "".join(claude_chunks)
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        assistant_thinking("planning"),
        *[text_delta(c) for c in claude_chunks],
        "WAIT_STOP",
    ])
    eng.post_person(tid_claude, "@ada write a long guide")
    status, rec = await stop_via_delete_after_delta(tid_claude, claude_expected)
    await wait_idle(eng, tid_claude, "ada")
    await wait_idle(eng, tid_claude, "sam")
    _, msgs, _ = threads.read(tid_claude)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    ada_msg = msgs[-2]
    st_entry = steps.read(tid_claude, ada_msg["id"]).get(ada_msg["id"]) or {}
    text_steps = [s.get("text") for s in st_entry.get("steps") or [] if s.get("type") == "text"]
    check("[claude-code] DELETE mid-stream keeps streamed text once + ended line",
          (status, rec.get("ended_turn_in"), tail),
          (200, tid_claude, [
              ("ada", "message", claude_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ]))
    check("[claude-code] steps record marks ended and carries finalized text step",
          (st_entry.get("ended"), text_steps),
          ("ended", [claude_expected]))
    check("[claude-code] mention inside ended partial does not wake @sam; no failure mark",
          (broker.starts, len(eng.marks_for(tid_claude))),
          ([("ada", "claude-code")], 0))

    # ------------------------------------------------------------------
    # 2a. Antigravity: real AntigravityTranslator deltas + SIGTERM (broker.exit)
    # ------------------------------------------------------------------
    tid_agy = make_thread("Antigravity SIGTERM stop", "antigravity")
    agy_tr = agy.Translator("agy-s1")
    agy_chunks = ["First paragraph on ", "soil microbes ", "and aeration."]
    agy_expected = "".join(agy_chunks)
    agy_events = agy_tr.feed({"event": "init", "conversation_id": "conv-1",
                              "init": {"model": "gemini-test"}})
    for chunk in agy_chunks:
        agy_events += agy_tr.feed({
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "step_type": "agent_response",
                "state": "RUNNING",
                "text_delta": chunk,
            },
        })
    broker.queue_script([*agy_events, "WAIT_STOP"])
    eng.post_person(tid_agy, "Write a long note")
    status, _ = await stop_via_delete_after_delta(tid_agy, agy_expected)
    await wait_idle(eng, tid_agy, "ada")
    _, msgs, _ = threads.read(tid_agy)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    agy_steps = steps.read(tid_agy, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[antigravity] SIGTERM mid-stream keeps streamed text once + ended line",
          (status, tail, [s["text"] for s in agy_steps.get("steps") or [] if s.get("type") == "text"]),
          (200, [
              ("ada", "message", agy_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [agy_expected]))

    # ------------------------------------------------------------------
    # 2b. Antigravity: graceful CANCELED result (translator flushes assistant)
    #     must NOT double the text.
    # ------------------------------------------------------------------
    tid_agy2 = make_thread("Antigravity CANCELED stop", "antigravity")
    agy_tr2 = agy.Translator("agy-s2")
    agy_ev2 = agy_tr2.feed({"event": "init", "conversation_id": "conv-2",
                            "init": {"model": "gemini-test"}})
    for chunk in agy_chunks:
        agy_ev2 += agy_tr2.feed({
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "step_type": "agent_response",
                "state": "RUNNING",
                "text_delta": chunk,
            },
        })
    agy_cancel = agy_tr2.feed({"event": "result", "result": {"status": "CANCELED"}})
    broker.queue_script([*agy_ev2, "WAIT_STOP"], on_stop=lambda _s: agy_cancel)
    eng.post_person(tid_agy2, "Write a long note")
    await stop_via_delete_after_delta(tid_agy2, agy_expected)
    await wait_idle(eng, tid_agy2, "ada")
    _, msgs, _ = threads.read(tid_agy2)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    agy2_steps = steps.read(tid_agy2, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[antigravity] CANCELED result keeps streamed text once (no doubling)",
          (tail, [s["text"] for s in agy2_steps.get("steps") or [] if s.get("type") == "text"]),
          ([
              ("ada", "message", agy_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [agy_expected]))

    # ------------------------------------------------------------------
    # 3a. Codex: real CodexTranslator deltas + graceful turn/interrupt
    #     (turn/completed interrupted flushes assistant) -> kept once, no doubling.
    # ------------------------------------------------------------------
    tid_codex = make_thread("Codex interrupted stop", "codex")
    cx = codex.Translator("cx-s1")
    cx.model = "codex-test"
    cx_chunks = ["Carbon and nitrogen ", "balance drives ", "thermophilic heat."]
    cx_expected = "".join(cx_chunks)
    cx_events = cx.feed("turn/started", {"threadId": "th-1", "turn": {"id": "turn-1"}})
    for chunk in cx_chunks:
        cx_events += cx.feed("item/agentMessage/delta", {"itemId": "item-1", "delta": chunk})
    cx_stop = cx.feed("turn/completed", {"turn": {"id": "turn-1", "status": "interrupted"}})
    broker.queue_script([*cx_events, "WAIT_STOP"], on_stop=lambda _s: cx_stop)
    eng.post_person(tid_codex, "Explain compost heat")
    await stop_via_delete_after_delta(tid_codex, cx_expected)
    await wait_idle(eng, tid_codex, "ada")
    _, msgs, _ = threads.read(tid_codex)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    cx_steps = steps.read(tid_codex, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[codex] graceful interrupt keeps streamed text once (no doubling)",
          (tail, [s["text"] for s in cx_steps.get("steps") or [] if s.get("type") == "text"]),
          ([
              ("ada", "message", cx_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [cx_expected]))

    # ------------------------------------------------------------------
    # 3b. Codex: hard stop (broker.exit before turn/completed) -> still kept once.
    # ------------------------------------------------------------------
    tid_codex2 = make_thread("Codex hard stop", "codex")
    cx2 = codex.Translator("cx-s2")
    cx2.model = "codex-test"
    cx2_events = cx2.feed("turn/started", {"threadId": "th-2", "turn": {"id": "turn-2"}})
    for chunk in cx_chunks:
        cx2_events += cx2.feed("item/agentMessage/delta", {"itemId": "item-2", "delta": chunk})
    broker.queue_script([*cx2_events, "WAIT_STOP"])
    eng.post_person(tid_codex2, "Explain compost heat")
    await stop_via_delete_after_delta(tid_codex2, cx_expected)
    await wait_idle(eng, tid_codex2, "ada")
    _, msgs, _ = threads.read(tid_codex2)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    cx2_steps = steps.read(tid_codex2, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[codex] hard stop before turn/completed keeps streamed text once",
          (tail, [s["text"] for s in cx2_steps.get("steps") or [] if s.get("type") == "text"]),
          ([
              ("ada", "message", cx_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [cx_expected]))

    # ------------------------------------------------------------------
    # 4a. OpenCode: real OpenCodeTranslator deltas + session.step.failed(abort)
    #     + session.execution.interrupted (translator drops _part_open on
    #     step.failed, so no assistant event is emitted) -> still kept once!
    # ------------------------------------------------------------------
    tid_oc = make_thread("OpenCode aborted step stop", "opencode")
    oc = opencode.Translator("oc-s1", root_session_id="root-1")
    oc_chunks = ["Moisture should feel ", "like a wrung-out ", "sponge."]
    oc_expected = "".join(oc_chunks)
    oc_events = oc.reset_turn(model="opencode/test-model")
    oc_events += oc.feed({"type": "session.text.started", "data": {
        "sessionID": "root-1", "assistantMessageID": "am-1", "ordinal": 0,
    }})
    for chunk in oc_chunks:
        oc_events += oc.feed({"type": "session.text.delta", "data": {
            "sessionID": "root-1", "assistantMessageID": "am-1", "ordinal": 0,
            "delta": chunk,
        }})
    oc_stop = oc.feed({"type": "session.step.failed", "data": {
        "sessionID": "root-1", "assistantMessageID": "am-1",
        "error": {"name": "MessageAbortedError", "message": "aborted"},
    }}) + oc.feed({"type": "session.execution.interrupted", "data": {"sessionID": "root-1"}})
    broker.queue_script([*oc_events, "WAIT_STOP"], on_stop=lambda _s: oc_stop)
    eng.post_person(tid_oc, "Explain moisture")
    await stop_via_delete_after_delta(tid_oc, oc_expected)
    await wait_idle(eng, tid_oc, "ada")
    _, msgs, _ = threads.read(tid_oc)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    oc_steps = steps.read(tid_oc, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[opencode] step.failed(abort)+interrupted keeps streamed text once",
          (tail, [s["text"] for s in oc_steps.get("steps") or [] if s.get("type") == "text"]),
          ([
              ("ada", "message", oc_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [oc_expected]))

    # ------------------------------------------------------------------
    # 4b. OpenCode: execution.interrupted directly (translator flushes assistant)
    #     must NOT double the text.
    # ------------------------------------------------------------------
    tid_oc2 = make_thread("OpenCode direct interrupt stop", "opencode")
    oc2 = opencode.Translator("oc-s2", root_session_id="root-2")
    oc2_events = oc2.reset_turn(model="opencode/test-model")
    oc2_events += oc2.feed({"type": "session.text.started", "data": {
        "sessionID": "root-2", "assistantMessageID": "am-2", "ordinal": 0,
    }})
    for chunk in oc_chunks:
        oc2_events += oc2.feed({"type": "session.text.delta", "data": {
            "sessionID": "root-2", "assistantMessageID": "am-2", "ordinal": 0,
            "delta": chunk,
        }})
    oc2_stop = oc2.feed({"type": "session.execution.interrupted", "data": {"sessionID": "root-2"}})
    broker.queue_script([*oc2_events, "WAIT_STOP"], on_stop=lambda _s: oc2_stop)
    eng.post_person(tid_oc2, "Explain moisture")
    await stop_via_delete_after_delta(tid_oc2, oc_expected)
    await wait_idle(eng, tid_oc2, "ada")
    _, msgs, _ = threads.read(tid_oc2)
    tail = [(m["author"], m["kind"], m["text"]) for m in msgs[-2:]]
    oc2_steps = steps.read(tid_oc2, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("[opencode] direct interrupt keeps streamed text once (no doubling)",
          (tail, [s["text"] for s in oc2_steps.get("steps") or [] if s.get("type") == "text"]),
          ([
              ("ada", "message", oc_expected),
              ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn"),
          ], [oc_expected]))

    # ------------------------------------------------------------------
    # 5a. Completed block + its deltas: no doubling on stop.
    # ------------------------------------------------------------------
    tid_nodup = make_thread("Completed plus deltas", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("Block one "),
        text_delta("complete."),
        assistant_text("Block one complete."),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_nodup, "Say block one")
    await wait_idle(eng, tid_nodup, "ada")
    _, msgs, _ = threads.read(tid_nodup)
    st_nodup = steps.read(tid_nodup, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("completed block + its deltas appears once on stop",
          ([(m["author"], m["text"]) for m in msgs[-2:]],
           [s["text"] for s in st_nodup.get("steps") or [] if s.get("type") == "text"]),
          ([("ada", "Block one complete."),
            ("system", f"{threads.display(threads.OWNER)} ended Ada's turn")],
           ["Block one complete."]))

    # ------------------------------------------------------------------
    # 5b. Completed block 1 + unclosed deltas for block 2 (no tool step):
    #     keeps both once, in order.
    # ------------------------------------------------------------------
    tid_two = make_thread("Two blocks partial second", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("First block."),
        assistant_text("First block."),
        text_delta("Second "),
        text_delta("block partial"),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_two, "Write two blocks")
    await wait_idle(eng, tid_two, "ada")
    _, msgs, _ = threads.read(tid_two)
    st_two = steps.read(tid_two, msgs[-2]["id"]).get(msgs[-2]["id"]) or {}
    check("completed block 1 + streamed block 2 kept once in record and steps",
          (msgs[-2]["text"],
           [s["text"] for s in st_two.get("steps") or [] if s.get("type") == "text"]),
          ("First block.\n\nSecond block partial",
           ["First block.", "Second block partial"]))

    # ------------------------------------------------------------------
    # 5c. Block 1 + tool step + unclosed deltas for block 2:
    #     keeps block 2 as main text, block 1 + tool in segments, and both in steps.
    # ------------------------------------------------------------------
    tid_tool = make_thread("Tool then streamed block", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("Let me check."),
        assistant_text("Let me check."),
        assistant_tool("call-1", "Read", {"file_path": "/tmp/soil.md"}),
        user_tool_result("call-1", "ok"),
        text_delta("Found it: "),
        text_delta("loam is balanced."),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_tool, "Check soil.md")
    await wait_idle(eng, tid_tool, "ada")
    _, msgs, _ = threads.read(tid_tool)
    tool_msg = msgs[-2]
    st_tool = steps.read(tid_tool, tool_msg["id"]).get(tool_msg["id"]) or {}
    check("text + tool + streamed text keeps trailing text in record and steps",
          (tool_msg["text"],
           [s.get("text") for s in tool_msg.get("segments") or [] if "text" in s],
           [s["text"] for s in st_tool.get("steps") or [] if s.get("type") == "text"]),
          ("Found it: loam is balanced.",
           ["Let me check."],
           ["Let me check.", "Found it: loam is balanced."]))

    # ------------------------------------------------------------------
    # 6a. Ended before any text: only the ended system line (unchanged).
    # ------------------------------------------------------------------
    tid_empty = make_thread("Stop before text", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        assistant_thinking("still thinking"),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_empty, "Think hard")
    await wait_idle(eng, tid_empty, "ada")
    _, msgs, _ = threads.read(tid_empty)
    check("ended before any text posts only the ended system line",
          [(m["author"], m["kind"], m["text"]) for m in msgs],
          [(threads.OWNER, "message", "Think hard"),
           ("system", "system", f"{threads.display(threads.OWNER)} ended Ada's turn")])

    # ------------------------------------------------------------------
    # 6b. Withheld partial auto-title / reply-mark (nothing shown on screen):
    #     treated as ended before any text.
    # ------------------------------------------------------------------
    tid_withheld = make_thread("Withheld auto-title", "claude-code", auto_title=True)
    threads.append(tid_withheld, threads.OWNER, "First note")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("<thread-title>Half title"),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_withheld, "Second message")
    await wait_idle(eng, tid_withheld, "ada")
    _, msgs, _ = threads.read(tid_withheld)
    check("stopped during withheld unclosed <thread-title> posts only ended line",
          [(m["author"], m["kind"]) for m in msgs],
          [(threads.OWNER, "message"), (threads.OWNER, "message"), ("system", "system")])

    tid_rm_hold = make_thread("Withheld reply mark", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("↩ m1"),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_rm_hold, "Ask something")
    await wait_idle(eng, tid_rm_hold, "ada")
    _, msgs, _ = threads.read(tid_rm_hold)
    check("stopped during withheld partial reply marker posts only ended line",
          [(m["author"], m["kind"]) for m in msgs],
          [(threads.OWNER, "message"), ("system", "system")])

    # ------------------------------------------------------------------
    # 6c. Auto-title complete + body streamed before stop:
    #     title applied and stripped, body kept cleanly.
    # ------------------------------------------------------------------
    tid_titled = make_thread("Auto-titled stream stop", "claude-code", auto_title=True)
    # Second owner message triggers auto_title on a first_message-titled thread
    threads.append(tid_titled, threads.OWNER, "First note")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("<thread-title>Soil Guide</thread-title>\n\n"),
        text_delta("Start with brown leaves."),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_titled, "Tell me more")
    await wait_idle(eng, tid_titled, "ada")
    meta_titled, msgs, _ = threads.read(tid_titled)
    check("stopped after complete <thread-title> + body strips title and keeps body",
          (meta_titled["title"], msgs[-2]["author"], msgs[-2]["text"]),
          ("Soil Guide", "ada", "Start with brown leaves."))

    # ------------------------------------------------------------------
    # 6d. Reply marker + body streamed before stop:
    #     reply_to extracted and marker stripped cleanly.
    # ------------------------------------------------------------------
    tid_rm = make_thread("Reply mark stream stop", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("↩ m1 "),
        text_delta("Good question, "),
        text_delta("here is why."),
        lambda s: eng.mark_ended(s.id),
        {"type": "broker.exit", "exit_code": 143},
    ])
    eng.post_person(tid_rm, "Why does compost heat up?")
    await wait_idle(eng, tid_rm, "ada")
    _, msgs, _ = threads.read(tid_rm)
    check("stopped after reply marker + body keeps reply_to and clean text",
          (msgs[-2].get("reply_to"), msgs[-2]["text"]),
          ("m1", "Good question, here is why."))

    # ------------------------------------------------------------------
    # 7a. Normal finished reply: unchanged, appears once, no ended line.
    # ------------------------------------------------------------------
    tid_norm = make_thread("Normal reply", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("All "),
        text_delta("done."),
        assistant_text("All done."),
        {"type": "result", "parent_tool_use_id": None, "subtype": "success",
         "is_error": False, "num_turns": 1},
    ])
    eng.post_person(tid_norm, "Finish normally")
    await wait_idle(eng, tid_norm, "ada")
    _, msgs, _ = threads.read(tid_norm)
    check("normal finished reply unchanged (once, no ended line)",
          [(m["author"], m["kind"], m["text"]) for m in msgs],
          [(threads.OWNER, "message", "Finish normally"),
           ("ada", "message", "All done.")])

    # ------------------------------------------------------------------
    # 7b. Unexpected exit (NO mark_ended) after streaming deltas:
    #     NOT saved as a durable Markdown message; held as dimmed partial on mark.
    # ------------------------------------------------------------------
    tid_crash = make_thread("Unexpected crash mid-stream", "claude-code")
    broker.queue_script([
        {"type": "system", "subtype": "init", "model": "claude-test"},
        text_delta("Halfway "),
        text_delta("through..."),
        {"type": "broker.exit", "exit_code": 1},
    ])
    eng.post_person(tid_crash, "Crash mid-stream")
    await wait_idle(eng, tid_crash, "ada")
    _, msgs, _ = threads.read(tid_crash)
    crash_marks = eng.marks_for(tid_crash)
    check("unexpected exit keeps partial on failure mark, not in Markdown",
          ([(m["author"], m["text"]) for m in msgs],
           len(crash_marks),
           crash_marks[0].get("kind") if crash_marks else None,
           (crash_marks[0].get("partial") or {}).get("text") if crash_marks else None),
          ([(threads.OWNER, "Crash mid-stream")], 1, "killed", "Halfway through..."))


try:
    asyncio.run(run())
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
