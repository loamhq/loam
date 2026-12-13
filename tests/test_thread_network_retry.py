#!/usr/bin/env python3
"""Exercise real session journals and thread dispatches with fake providers."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import loam_broker as cfg
import loam_opencode as opencode
import loam_provider_session as ps
import loam_thread_engine as engine_mod
import loam_thread_inputs as inputs
import loam_threads as threads

RESET = "Cannot connect to API: ECONNRESET: The socket connection was closed unexpectedly"
IMAGE_ERROR = "ImageDecodeError: Image could not be decoded"


class FakeOpenCode(ps.OpenCodeSession):
    ACCEPT_TIMEOUT_S = .09
    QUIET_TIMEOUT_S = .12
    ERROR_GRACE_S = .015

    def __init__(self, agent, model, scripts):
        super().__init__(agent, model=model)
        self.thread_id = "ses_fixture"
        self._oc = opencode.Translator(self.id, self.thread_id)
        self.state = "running"
        self.proc = SimpleNamespace(returncode=None)
        self.scripts = scripts
        self.prompts = []
        self.aborts = 0
        self.stops = 0
        self._sse_queue = asyncio.Queue()
        self.stdout_task = asyncio.create_task(self._pump_sse())

    def frame(self, kind, **properties):
        self._sse_queue.put_nowait(
            {"type": kind, "properties": {"sessionID": self.thread_id, **properties}})

    async def _request(self, method, path, body=None, timeout=None):
        assert (method, path) == ("POST", f"/session/{self.thread_id}/prompt_async")
        self.prompts.append(body)
        outcome = self.scripts.pop(0)
        if outcome == "http error":
            raise ps.BrokerError(502, "OpenCode rejected the submitted prompt")
        if outcome == "transport error":
            raise ps.BrokerError(502, RESET, {"transport": True})
        if outcome == "silent":
            self.frame("server.heartbeat", sessionID=None)
            self.frame("session.status", sessionID="ses_other", status={"type": "busy"})
            return
        if outcome == "stalled":
            self.frame("session.status", status={"type": "busy"})
            return
        if outcome == "quota":
            self.frame("session.status", status={"type": "retry", "attempt": 1,
                                               "message": "insufficient_quota HTTP 503"})
            return
        if outcome == "image error":
            self.frame("session.error", error={"name": "UnknownError", "data": {"message": IMAGE_ERROR}})
            return
        if outcome in ("network", "partial network"):
            if outcome == "partial network":
                self.frame("message.updated", info={"id": "msg_partial", "role": "assistant",
                                                   "sessionID": self.thread_id})
                self.frame("message.part.updated", part={"id": "part_partial",
                           "messageID": "msg_partial", "type": "text", "text": "Partial draft.",
                           "time": {"start": 1, "end": 2}})
            for attempt in range(1, 6):
                self.frame("session.status", status={"type": "retry", "attempt": attempt,
                                                   "message": RESET})
            self.frame("session.error", error={"name": "APIError", "data": {"message": RESET}})
        else:
            self.frame("message.updated", info={"id": "msg_fixture", "role": "assistant",
                                               "sessionID": self.thread_id})
            self.frame("message.part.updated", part={"id": f"part_{len(self.prompts)}",
                       "messageID": "msg_fixture", "type": "text", "text": "Fixture reply.",
                       "time": {"start": 1, "end": 2}})
        self.frame("session.status", status={"type": "idle"})

    async def _http(self, method, path, body=None, timeout=None):
        assert (method, path) == ("POST", f"/session/{self.thread_id}/abort")
        self.aborts += 1
        return 200, True

    async def _reap(self):
        self.state = "exited"

    async def stop(self, reason=None):
        self.stops += 1
        self.state = "exited"


class FakeClaude(ps.Session):
    def __init__(self, agent, model, scripts):
        super().__init__(agent, model=model)
        self.state = "running"
        self.proc = SimpleNamespace(returncode=None, stdin=object())
        self.scripts = scripts
        self.prompts = []

    async def send_raw(self, obj):
        self.prompts.append(obj)

        async def play(outcome):
            if outcome == "network":
                await self._handle({"type": "system", "subtype": "api_retry",
                                    "error": "connection_error"})
                await self._handle({"type": "assistant", "error": "unknown", "message": {
                    "model": "<synthetic>", "content": [{"type": "text",
                                                       "text": "API Error: Connection error."}]}})
                await self._handle({"type": "result", "subtype": "error_during_execution",
                                    "is_error": True, "errors": ["API Error: Connection error."]})
            else:
                await self._handle({"type": "assistant", "message": {
                    "model": self.model, "content": [{"type": "text", "text": "Fixture reply."}]}})
                await self._handle({"type": "result", "subtype": "success", "num_turns": 1})

        asyncio.get_running_loop().call_soon(asyncio.create_task, play(self.scripts.pop(0)))


class FakeBroker:
    stopping = False

    def __init__(self, scripts):
        self.sessions = {}
        self.scripts = scripts

    def load(self, sid):
        return self.sessions[sid]

    async def start_session(self, agent, sid=None, resume=False, provider=None,
                            model=None, effort=None):
        if sid:
            session = self.load(sid)
            session.state = "running"
            session._stop_requested = False
            return session
        factory = FakeOpenCode if provider == "opencode" else FakeClaude
        session = factory(agent, model, self.scripts)
        self.sessions[session.id] = session
        return session

    async def close(self):
        for session in self.sessions.values():
            if session.stdout_task:
                session._sse_queue.put_nowait(None)
                await session.stdout_task


async def noop(*args):
    pass


def worker(broker):
    eng = engine_mod.ThreadEngine(broker)
    eng.detect_scope = eng._memory_pins = noop
    eng.summary_due = lambda *_: None
    return eng


async def until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.001)


async def check_turn(label, scripts, *, provider="opencode", mark=None, detail=None,
                     queue=False, recover=False, aborts=None, stops=None, attempts=None):
    broker = FakeBroker(scripts)
    eng = worker(broker)
    thread = threads.create("ada", label)["id"]
    threads.update(thread, engines={"ada": provider})
    key = (thread, "ada")
    eng.post_person(thread, "Original request.")
    events = []
    publish = eng.publish
    eng.publish = lambda tid, event: (events.append(event), publish(tid, event))
    if queue:
        eng.post_person(thread, "Queued request.")
    try:
        if recover:
            await until(lambda: (inputs.items(*key)[0].get("dispatch") or {}).get("network_retry"))
            eng.workers[key].cancel()
            await asyncio.gather(eng.workers[key], return_exceptions=True)
            assert not eng.marks_for(thread)
            eng = worker(broker)
            eng.resume_inputs()
        await until(lambda: eng.workers.get(key) is None or eng.workers[key].done())
        session, = broker.sessions.values()
        replies = [m["text"] for m in threads.read(thread)[1] if m["author"] == "ada"]
        original = [m for m in threads.read(thread)[1] if m["text"] == "Original request."]
        assert len(original) == 1 and not inputs.items(*key)
        if mark:
            marks = ([e for e in events if e.get("type") == "turn.mark" and e.get("kind")]
                     if queue else eng.marks_for(thread))
            found, = marks
            assert found["kind"] == mark and detail in found["error"], marks
            assert replies == (["Fixture reply."] if queue else []), replies
        else:
            assert replies == ["Fixture reply."] and not eng.marks_for(thread), replies
        if aborts is not None:
            assert session.aborts == aborts, session.aborts
        if stops is not None:
            assert session.stops == stops, session.stops
        if attempts is not None:
            assert len(session.prompts) == attempts, len(session.prompts)
        receipts = [e["dispatch_id"] for e in session.replay(0)
                    if e.get("type") == "broker.user_message"]
        assert len(receipts) == len(session.prompts) == len(set(receipts)), receipts
        if provider == "opencode" and label.startswith("Network"):
            retries = [e for e in session.replay(0) if e.get("subtype") == "api_retry"]
            assert retries and all(e["message"] == RESET for e in retries)
            assert session.aborts == 0, "native retry number five must not trigger an abort"
        print(f"PASS {label} ({len(session.prompts)} provider prompts)")
    finally:
        eng.stop_tail(thread, "ada")
        await broker.close()


async def main():
    # OpenCode 1.19.6 reports a reset with Bun's developer hint appended.
    bun = RESET + ". For more information, pass `verbose: true` in the second argument to fetch()"
    assert engine_mod._network_turn_error("opencode", None, bun, None, None) == RESET + ".", \
        engine_mod._network_turn_error("opencode", None, bun, None, None)
    print("PASS Bun's fetch hint is left out of the network failure text")
    await check_turn("Network recovery through a worker restart", ["partial network", "success"],
                     recover=True, attempts=2)
    with patch.object(engine_mod, "NETWORK_RETRY_WINDOW_S", .09):
        await check_turn("Network failure after backoff and the final retry", ["network"] * 50,
                         mark="network_error", detail="Loam had already retried this turn")
    await check_turn("Claude Code connection error recovers", ["network", "success"],
                     provider="claude-code", attempts=2)
    await check_turn("Accepted prompt_async emits an error without idle",
                     ["image error", "success"], mark="attachment_error",
                     detail=IMAGE_ERROR, queue=True, aborts=0, attempts=2)
    await check_turn("Rejected prompt_async ends immediately", ["http error"],
                     mark="provider_error", detail="rejected the submitted prompt", attempts=1)
    await check_turn("A lost prompt response is retried after its old process retires",
                     ["transport error", "success"], attempts=2, stops=1)
    await check_turn("Silent OpenCode retires its process and the queue resumes", ["silent", "success"],
                     mark="provider_error", detail="did not accept the message", queue=True,
                     stops=1, attempts=2)
    await check_turn("Admitted OpenCode turns have a separate progress deadline", ["stalled"],
                     mark="provider_error", detail="stopped making progress", stops=1, attempts=1)
    await check_turn("Account failure takes precedence over HTTP 503", ["quota"],
                     mark="limit", detail="insufficient_quota", aborts=1, attempts=1)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    workspace = folder / "workspaces" / "ada"
    workspace.mkdir(parents=True)
    (workspace / "agent.json").write_text(json.dumps({"name": "Ada"}))
    (folder / "conversations").mkdir()
    (folder / "sessions").mkdir()
    threads.AI_LABS = cfg.AI_LABS = workspace.parent
    threads.STATE = folder / "state"
    threads.CONVERSATIONS = folder / "conversations"
    cfg.SESSION_DIR = folder / "sessions"
    threads.persona_defaults = lambda _, provider=None: {
        "provider": provider or "opencode",
        "model": "fixture/model" if provider != "claude-code" else "sonnet",
        "effort": None,
    }
    engine_mod._stored_provider_usage = lambda _: None
    with patch.object(engine_mod, "NETWORK_RETRY_DELAYS", (.04, .06)), \
         patch.object(engine_mod, "NETWORK_FINAL_WAIT_S", .01):
        asyncio.run(main())
