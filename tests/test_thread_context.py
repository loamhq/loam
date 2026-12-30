#!/usr/bin/env python3
"""Check recent history, summaries, quoted replies and context boundaries for fresh and resumed turns."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "display": who.capitalize()}))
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


def text(t):
    return {"type": "assistant", "parent_tool_use_id": None,
            "message": {"content": [{"type": "text", "text": t}]}}


def tool(tid, name, inp):
    return {"type": "assistant", "parent_tool_use_id": None,
            "message": {"content": [{"type": "tool_use", "id": tid, "name": name,
                                     "input": inp}]}}


def output(tid, out):
    return {"type": "user", "parent_tool_use_id": None,
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                     "content": out}]}}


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
        self.prompts = []
        self.background_tasks = []
        self.log = []
        self.seq = 0
        self.turns = []
        self.live = True

    def is_live(self):
        return self.live

    def busy(self):
        return None

    def save(self):
        pass

    def watch(self, q):
        self.subs.add(q)

    def unwatch(self, q):
        self.subs.discard(q)

    def working_behind(self):
        return False

    def replay(self, since):
        return [e for e in self.log if e["seq"] > since]

    def emit(self, ev):
        self.seq += 1
        ev = {**ev, "seq": self.seq}
        self.log.append(ev)
        for q in list(self.subs):
            q.put_nowait(ev)

    async def send_message(self, prompt, attachments=None):
        self.prompts.append(prompt)
        script, self.script = self.script or [text("ok"), result(0)], []

        async def play():
            for ev in script:
                await asyncio.sleep(0.002)
                self.emit(ev)
        asyncio.get_running_loop().create_task(play())
        return 1


class Broker:
    def __init__(self):
        self.sessions = {}

    async def start_session(self, agent, session_id=None, resume=False,
                            provider=None, model=None):
        if session_id in self.sessions:
            return self.sessions[session_id]
        s = Session(agent, provider)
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


async def main():
    W = threads.recent_window

    # -- the window heuristic ---------------------------------------------------
    def at(minute):
        return f"2026-11-11T{10 + minute // 60:02d}:{minute % 60:02d}:00Z"
    msgs = [{"id": f"m{i}", "at": at(t)} for i, t in
            enumerate([0, 5, 10, 50, 55, 60, 61], start=1)]
    check("the window stops at a gap of more than 30 minutes",
          [m["id"] for m in W(msgs)], ["m4", "m5", "m6", "m7"])
    edge = [{"id": "m1", "at": at(0)}, {"id": "m2", "at": at(30)}]
    check("a gap of exactly 30 minutes is not a pause",
          [m["id"] for m in W(edge)], ["m1", "m2"])
    many = [{"id": f"m{i}", "at": at(i)} for i in range(1, 51)]
    check("at most 20 messages", [m["id"] for m in W(many)][::19], ["m31", "m50"])
    check("the newest is always in, even after a long pause",
          [m["id"] for m in W([{"id": "m1", "at": at(0)}, {"id": "m2", "at": at(200)}])],
          ["m2"])
    odd = [{"id": "m1", "at": at(0)}, {"id": "m2", "at": None},
           {"id": "m3", "at": at(100)}]
    check("a gap that cannot be read is not a pause",
          [m["id"] for m in W(odd)], ["m1", "m2", "m3"])
    check("deterministic: the same record, the same window",
          W(msgs) == W(list(msgs)), True)
    check("an empty record is an empty window", W([]), [])

    # -- a first turn with no summary ------------------------------------------
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = Broker()
    # The provider can speak freely on the private pipe. These words would
    # wake Iris if they ever reached normal reply or mention handling.
    private_calls = []
    async def summarize(sid, prompt):
        private_calls.append((sid, prompt))
        return "Private handoff: @Iris should remember the beds."
    fake.private_summary = summarize
    server.broker = fake
    server.threads = engine_mod.ThreadEngine(fake)
    labs = TMP / "ai-labs"
    before_tree = tree(labs)

    tid = (await call(server, "POST", "/v1/threads", {"persona": "ada"}))[1]["id"]
    for i in range(30):
        threads.append(tid, threads.OWNER if i % 2 == 0 else "iris", f"old {i}")
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "hello ada"})
    await settle(server, tid)
    ada = next(s for s in fake.sessions.values() if s.agent == "ada")
    first = ada.prompts[0]
    mine = threads.summary_path("ada", tid)
    check("no summary yet: the first turn says so",
          "You have no summary of this thread yet" in first, True)
    check("...the recent exchange is in: the message and the 19 before it",
          ("hello ada" in first, "old 11" in first, "old 10" in first),
          (True, True, False))
    check("...with the thread file's path for the rest",
          f"Earlier history is in the thread file, {threads.record_path(tid)}" in first,
          True)
    check("...and asks only for the reply, including on the first turn",
          ("Finish when you have answered" in first, "update it" in first,
           "write one before" in first), (True, False, False))
    check("...and the broker wrote no summary", mine.exists(), False)

    # -- reply_to outside the window -------------------------------------------
    msgs = threads.read(tid)[1]
    far = next(m for m in msgs if m["text"] == "old 2")
    ada.script = [text("about that"), result(1)]
    n = len(ada.prompts)
    await call(server, "POST", f"/v1/threads/{tid}/messages",
               {"text": "back to this", "reply_to": far["id"]})
    await settle(server, tid)
    prompt = ada.prompts[n]
    check("a reply to a message outside the window shows it whole",
          (f"{OWNER_NAME}'s {far['id']} of" in prompt, "> old 2" in prompt), (True, True))
    check("...and nothing else from outside it", "old 3" in prompt, False)
    check("a resumed session is told only what is new",
          ("New in the thread since your last turn" in prompt,
           "hello ada" in prompt), (True, False))
    check("...and gets no summary block", "<your-summary>" in prompt, False)

    # Many new messages while away: the window, and how many it left out.
    for i in range(25):
        threads.append(tid, "iris", f"while away {i}")
    n = len(ada.prompts)
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "catch up"})
    await settle(server, tid)
    prompt = ada.prompts[n]
    check("new messages outside the window are counted, not shown",
          ("[6 earlier messages new to you are not shown here" in prompt,
           "while away 5" in prompt, "while away 6" in prompt), (True, False, True))

    # -- rotation ---------------------------------------------------------------
    check("the threshold: 40% of a 200k window, else 150k",
          (engine_mod.rotate_at({"used": 1, "window": 200_000}),
           engine_mod.rotate_at({"used": 1, "window": 1_000_000}),
           engine_mod.rotate_at({"used": 1, "window": None})),
          (80_000, 150_000, 150_000))
    # The persona writes its summary (in its own workspace, as itself).
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text("Ada's view: we are planning the beds. Open: soil test.\n")
    persona_wrote = {str(mine.relative_to(labs)), str(mine.parent.relative_to(labs))}
    sessions_before = len(fake.sessions)

    ada.turns = [{"context": {"used": 149_999, "window": 1_000_000}}]
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "under"})
    await settle(server, tid)
    check("below the threshold: the session is resumed",
          (len(fake.sessions), threads.session_for(tid, "ada")["session_id"]),
          (sessions_before, ada.id))
    check("...and its context is remembered",
          threads.session_for(tid, "ada").get("context"),
          {"used": 149_999, "window": 1_000_000})

    ada.turns = [{"context": {"used": 150_000, "window": 1_000_000}}]
    ada.background_tasks = [{"id": "t1", "description": "a long build"}]
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "busy"})
    await settle(server, tid)
    check("past the threshold with work out: resumed, not rotated",
          threads.session_for(tid, "ada")["session_id"], ada.id)
    ada.background_tasks = []
    server.threads.stop_all_tails()

    # A reply the old session made with nobody watching.
    ada.emit(text("a late thought nobody heard"))
    ada.emit(result(1))
    count_before = len(threads.read(tid)[1])
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "over"})
    await settle(server, tid)
    new = threads.session_for(tid, "ada")["session_id"]
    fresh = fake.sessions[new]
    msgs = threads.read(tid)[1]
    check("past the threshold: the turn starts a fresh session",
          (new != ada.id, len(fresh.prompts)), (True, 1))
    check("...seeded with the persona's own summary",
          "<your-summary>\nAda's view: we are planning the beds. Open: soil test.\n"
          "</your-summary>" in fresh.prompts[0], True)
    check("...the recent exchange and the file",
          ("over" in fresh.prompts[0], str(threads.record_path(tid)) in fresh.prompts[0]),
          (True, True))
    added = [(m["author"], m["text"], bool(m.get("late"))) for m in msgs[count_before:]]
    check("no lost reply: the old session's unheard reply, then the turn's",
          added, [(OWNER, "over", False),
                  ("ada", "a late thought nobody heard", True), ("ada", "ok", False)])
    check("...and no system line", [m for m in msgs[count_before:]
                                   if m["author"] == "system"], [])
    status, counts = await call(server, "GET", "/v1/threads/writer")
    check("the writer counts the rotation", counts.get("rotated"), 1)
    n = len(fresh.prompts)
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "next"})
    await settle(server, tid)
    check("the fresh session is resumed at the next turn",
          (threads.session_for(tid, "ada")["session_id"], len(fresh.prompts)),
          (new, n + 1))

    # A not-resident session past the threshold rotates on the remembered size.
    fresh.live = False
    fresh.turns = []
    kept = threads.session_for(tid, "ada")
    threads.remember_session(tid, "ada", kept["session_id"], kept["engine"],
                             kept["through"], seq=kept.get("seq"),
                             context={"used": 90_000, "window": 200_000})
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "later"})
    await settle(server, tid)
    check("a session no longer resident rotates on its remembered context",
          threads.session_for(tid, "ada")["session_id"] not in (new, ada.id), True)

    # -- hidden turns, their timer, collisions and restart recovery ---------------
    import time
    from loam_thread_summaries import Summaries
    engine = server.threads
    hk = engine.handoffs
    key = (tid, "ada")
    # Rotation above may have obtained an early handoff. This next turn
    # resets the quiet clock. Two quick real turns buy only one summary.
    n = len(private_calls)
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "new detail"})
    await settle(server, tid)
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "one more detail"})
    await settle(server, tid)
    due = threads.session_for(*key)["summary_due"]
    check("ordinary replies debounce for 30 minutes", (len(private_calls) == n,
          1798 < due - time.time() <= 1800, list(hk.timers) == [key]), (True, True, True))

    # Restart the timer owner with time advanced rather than waiting half an hour.
    from unittest.mock import patch
    await hk.close()
    engine.handoffs = hk = Summaries(engine)
    row = engine.summary(tid)
    count = len(threads.read(tid)[1])
    stream = engine.listen(tid)
    with patch("loam_thread_summaries.time.time", return_value=due + 1):
        hk.restore()
        await asyncio.sleep(.02)
    check("overdue work resumes once, on the bound session",
          (len(private_calls), private_calls[-1][0],
           "one more detail" in private_calls[-1][1]),
          (n + 1, threads.session_for(*key)["session_id"], True))
    check("housekeeping produces no event, message, unread or working change",
          (stream.empty(), len(threads.read(tid)[1]), engine.summary(tid)), (True, count, row))
    hk.restore()
    check("clean sessions restore no timers", not hk.timers, True)

    started, cancelled = asyncio.Event(), asyncio.Event()
    async def slow_summary(sid, prompt):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()
    fake.private_summary = slow_summary
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "before collision"})
    await settle(server, tid)
    hk.expedite(key)
    await asyncio.wait_for(started.wait(), 1)
    check("private run is absent from the active turns and working members",
          (engine.active, engine.summary(tid)["working"]), ({}, 0))
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "real message wins"})
    await settle(server, tid)
    check("new input preempts the private run and gets a normal answer",
          (cancelled.is_set(), threads.read(tid)[1][-1]["text"]), (True, "ok"))
    saved = threads.load_state("handoffs.json")[tid]["ada"]
    check("interruption keeps the last completed checkpoint", saved["text"],
          "Private handoff: @Iris should remember the beds.")
    # Rotation is already due when this real input arrives. It goes directly
    # to a fresh session; its prompt explicitly covers the stale-summary gap.
    old = fake.sessions[threads.session_for(*key)["session_id"]]
    old.turns = [{"context": {"used": 150_000, "window": 1_000_000}}]
    await call(server, "POST", f"/v1/threads/{tid}/messages", {"text": "after checkpoint"})
    await settle(server, tid)
    prompt = fake.sessions[threads.session_for(*key)["session_id"]].prompts[-1]
    check("fresh session gets the checkpoint boundary, stale guidance and newest input",
          all(part in prompt for part in [saved["text"], "through " + saved["through"],
              "intervening messages", "after checkpoint", str(threads.record_path(tid))]), True)
    engine.unlisten(tid, stream)
    new_session = fake.sessions[threads.session_for(*key)["session_id"]]
    new_session.last_activity = time.time()
    fixture_turn = engine_mod.Turn(*key, 0, "fixture")
    due = engine.summary_due(fixture_turn, new_session)
    check("resident session is due at its planned idle reap", round(due - new_session.last_activity),
          max(cfg.THREAD_IDLE_S, cfg.DEFAULT_THREAD_IDLE_S))
    new_session.turns = [{"context": {"used": 150_000}}]
    check("a known rotation is due immediately", engine.summary_due(fixture_turn, new_session)
          <= time.time(), True)

    from loam_provider_session import BrokerError
    async def failed_summary(sid, prompt):
        raise BrokerError(502, "private opencode turn failed (summary_process_exit)",
                          {"failure_kind": "summary_process_exit"})

    async def blank_summary(sid, prompt):
        return " \n"

    with threads.locked(threads.VAULT):
        all_s = threads.load_state("sessions.json")
        all_s[tid]["ada"]["summary_due"] = time.time() - 5
        threads.save_state("sessions.json", all_s)
    for provider_reply in (failed_summary, blank_summary):
        fake.private_summary = provider_reply
        await hk.run(key)
        check(f"{provider_reply.__name__} keeps the entire previous handoff",
              threads.load_state("handoffs.json")[tid]["ada"] == saved, True)

    # Budget guidance & over-long previous handoff in prompt_for(), derived from
    # SUMMARY_CHARS so target and hard limit cannot drift apart.
    from loam_thread_summaries import prompt_for
    p_meta, p_msgs, _ = threads.read(tid)
    over_tail = "UNFINISHED: finish soil pH test on south bed"
    over_prev = ("Historical detail. " * 520) + over_tail
    assert len(over_prev) > threads.SUMMARY_CHARS
    over_prompt = prompt_for(key, p_meta, p_msgs, over_prev, p_msgs[-2]["id"])
    check("over-long previous handoff states derived target/limit, rewrite rule, and preserves tail",
          ("6,000" in over_prompt
           and "8,000" in over_prompt
           and "rewrite" in over_prompt.lower()
           and "condense" in over_prompt.lower()
           and f"{len(over_prev):,} characters" in over_prompt
           and over_tail in over_prompt),
          True)
    near_prev = "N" * 7900
    near_prompt = prompt_for(key, p_meta, p_msgs, near_prev, p_msgs[-2]["id"])
    check("near-limit previous handoff warns and instructs condensing under target",
          ("7,900 characters" in near_prompt
           and "6,000" in near_prompt
           and "8,000" in near_prompt),
          True)
    with patch.object(threads, "SUMMARY_CHARS", 4000):
        scaled_prompt = prompt_for(key, p_meta, p_msgs, "short prior", p_msgs[-2]["id"])
    check("prompt_for derives target and limit dynamically from SUMMARY_CHARS",
          ("3,000" in scaled_prompt and "4,000" in scaled_prompt),
          True)

    # An answer that still exceeds SUMMARY_CHARS after retry (502 summary_oversized)
    # preserves the last good handoff, logs the failure reason, and does not loop.
    async def oversized_summary(sid, prompt):
        raise BrokerError(
            502,
            "private antigravity turn failed (summary_oversized: 8400 chars exceeds 8000 after shorten retry)",
            {"failure_kind": "summary_oversized"},
        )
    logged_lines = []
    with patch("loam_thread_summaries.steps.log", side_effect=logged_lines.append):
        fake.private_summary = oversized_summary
        with threads.locked(threads.VAULT):
            all_s = threads.load_state("sessions.json")
            all_s[tid]["ada"]["summary_due"] = time.time() - 5
            threads.save_state("sessions.json", all_s)
        hk.expedite(key)
        await asyncio.sleep(.05)
    check("summary_oversized keeps last good handoff, logs reason, and does not loop",
          (threads.load_state("handoffs.json")[tid]["ada"] == saved,
           any("summary_oversized" in line for line in logged_lines),
           not hk.timers,
           not hk.running),
          (True, True, True, True))

    # A summary that hits its ceiling (504) clears summary_due so it is skipped
    # until the next real turn, keeps the last good handoff, and leaves no timer.
    async def timed_out_summary(sid, prompt):
        raise BrokerError(504, "private opencode turn timed out after 180s")
    fake.private_summary = timed_out_summary
    with threads.locked(threads.VAULT):
        all_s = threads.load_state("sessions.json")
        all_s[tid]["ada"]["summary_due"] = time.time() - 5
        threads.save_state("sessions.json", all_s)
    hk.expedite(key)
    await asyncio.sleep(.05)
    check("timed-out summary clears summary_due and leaves no retry timer",
          ("summary_due" not in (threads.session_for(*key) or {}), not hk.timers, not hk.running),
          (True, True, True))
    check("timed-out summary preserves the last good handoff",
          threads.load_state("handoffs.json")[tid]["ada"]["text"],
          "Private handoff: @Iris should remember the beds.")
    hk.restore()
    check("restore does not re-arm a summary skipped after timeout", not hk.timers, True)

    # Belt-and-suspenders client-side ceiling cancels an unresponsive host RPC.
    rpc_cancelled = asyncio.Event()
    async def stuck_rpc(sid, prompt):
        try:
            await asyncio.Future()
        finally:
            rpc_cancelled.set()
    fake.private_summary = stuck_rpc
    with threads.locked(threads.VAULT):
        all_s = threads.load_state("sessions.json")
        all_s[tid]["ada"]["summary_due"] = time.time() - 5
        threads.save_state("sessions.json", all_s)
    with patch("loam_thread_summaries.RPC_TIMEOUT_S", 0.05):
        hk.expedite(key)
        await asyncio.wait_for(rpc_cancelled.wait(), 1)
        await asyncio.sleep(.05)
    check("client-side RPC ceiling cancels stuck summary and clears summary_due",
          (rpc_cancelled.is_set(), "summary_due" not in (threads.session_for(*key) or {}),
           not hk.timers, not hk.running),
          (True, True, True, True))
    await hk.close()

    # -- RemoteSession result context before broker.session snapshot --------------
    # On the split broker/host path, `result` carries `context` before the
    # follow-up `broker.session` snapshot updates `turns`. Without reading
    # `result["context"]`, an over-threshold turn schedules a 10-minute idle
    # timer instead of an immediate handoff, and the next turn rotates onto a
    # fresh session with no summary.
    from loam_session_client import RemoteSession
    engine.handoffs = hk = Summaries(engine)
    rview = {
        "incarnation": "inc-1",
        "permissions": [],
        "background": {"tasks": []},
        "behind": False,
        "busy": None,
        "running_model": "claude-test",
        "task_times": {},
        "steers": True,
        "last_activity": time.time(),
        "pid": 1234,
        "record": {
            "session_id": "remote-rot-1",
            "record_seq": 10,
            "status": "idle",
            "live": True,
            "agent": "ada",
            "model": "claude-test",
            "provider": "claude-code",
            "effort": None,
            "state": "running",
            "turns": [{"context": {"used": 147_282, "window": 1_000_000}}],
            "thread_id": None,
            "loam_thread_id": tid,
            "cli_session_id": "remote-rot-1",
            "last_event_at": None,
            "title": "Test",
        },
    }
    remote = RemoteSession(None, rview)
    check("RemoteSession reads prior turn context before live result",
          engine_mod.session_context(remote), {"used": 147_282, "window": 1_000_000})
    # A replayed (live=False) older result must not clobber the view's turns.
    remote.event({"type": "result", "parent_tool_use_id": None, "seq": 9,
                  "context": {"used": 99_000, "window": 1_000_000}}, live=False)
    check("replayed result does not override view turns context",
          engine_mod.session_context(remote), {"used": 147_282, "window": 1_000_000})
    # A live top-level result updates context immediately, before broker.session.
    remote.event({"type": "result", "parent_tool_use_id": None, "seq": 11,
                  "context": {"used": 154_834, "window": 1_000_000}}, live=True)
    check("live result context is visible before broker.session arrives",
          engine_mod.session_context(remote), {"used": 154_834, "window": 1_000_000})
    due_rot = engine.summary_due(engine_mod.Turn(tid, "ada", 0, "rot-check"), remote)
    check("over-threshold RemoteSession result schedules immediate handoff",
          due_rot <= time.time(), True)
    # Once the authoritative broker.session arrives, turns takes over cleanly.
    remote.event({
        **rview["record"],
        "type": "broker.session",
        "turns": [{"context": {"used": 147_282, "window": 1_000_000}},
                  {"context": {"used": 60_000, "window": 1_000_000}}],
    }, live=True)
    check("broker.session snapshot supersedes temporary live result context",
          engine_mod.session_context(remote), {"used": 60_000, "window": 1_000_000})
    await hk.close()

    # -- end-to-end: empty or missing engines across all four providers -----------
    # A thread whose frontmatter has `engines: {}` or omits `engines` resolves
    # each member's default provider, stores it in sessions.json, triggers a
    # private handoff, and on an over-threshold turn hands that summary to the
    # rotated fresh session.
    engine.handoffs = hk = Summaries(engine)
    saved_handoffs = []

    async def ok_private_summary(sid, prompt):
        saved_handoffs.append((sid, prompt))
        return f"Handoff from {sid}"

    fake.private_summary = ok_private_summary
    providers = ("claude-code", "codex", "antigravity", "opencode")
    for idx, prov in enumerate(providers):
        _, created = await call(server, "POST", "/v1/threads", {
            "title": f"Default engine {prov}",
            "members": ["ada", "iris"],
            "default": "ada",
        })
        pt = created["id"]
        if idx % 2 == 1:
            # Strip the `engines:` line entirely from frontmatter to test missing key.
            rp = threads.record_path(pt)
            raw = rp.read_text("utf-8")
            rp.write_text("\n".join(l for l in raw.splitlines()
                                    if not l.startswith("engines:")) + "\n", "utf-8")
            threads.clear_cache()
        meta_p, _, _ = threads.read(pt)
        check(f"{prov}: thread has empty engines map", meta_p["engines"], {})
        default_choice = {"provider": prov, "model": None, "effort": None}
        with patch.object(threads, "persona_defaults", return_value=default_choice):
            await call(server, "POST", f"/v1/threads/{pt}/messages",
                       {"text": "@ada @iris hello default engine"})
            await settle(server, pt)
        for member in ("ada", "iris"):
            srow = threads.session_for(pt, member)
            check(f"{prov}/{member}: resolved engine and summary_due saved",
                  (srow.get("engine"), "summary_due" in srow), (prov, True))
            hk.expedite((pt, member))
        await asyncio.sleep(.05)
        hstate = threads.load_state("handoffs.json").get(pt, {})
        check(f"{prov}: private handoff saved for every member",
              sorted(hstate.keys()), ["ada", "iris"])

    # End-to-end rotation race: a turn whose `result` carries over-threshold
    # `context` (before `turns` is updated) must persist that context and run
    # its private summary before the next turn rotates to a fresh session.
    _, rot_t = await call(server, "POST", "/v1/threads", {"persona": "iris"})
    rtid = rot_t["id"]
    with patch.object(threads, "persona_defaults",
                      return_value={"provider": "claude-code", "model": None, "effort": None}):
        await call(server, "POST", f"/v1/threads/{rtid}/messages", {"text": "turn 1"})
        await settle(server, rtid)
        rsess = fake.sessions[threads.session_for(rtid, "iris")["session_id"]]
        rsess.turns = [{"context": {"used": 147_282, "window": 1_000_000}}]
        rsess.last_activity = time.time()
        # Deliver result carrying over-threshold context without updating `turns` first
        # (matching the split broker/host frame order where `result` precedes `broker.session`).
        rsess.script = [
            text("turn 2 answer"),
            {**result(1), "context": {"used": 154_834, "window": 1_000_000}},
        ]
        await call(server, "POST", f"/v1/threads/{rtid}/messages", {"text": "turn 2"})
        await settle(server, rtid)
        await asyncio.sleep(.05)
        kept_after = threads.session_for(rtid, "iris")
        check("result context persisted in sessions.json before broker.session",
              kept_after.get("context"), {"used": 154_834, "window": 1_000_000})
        h_rot = threads.load_state("handoffs.json").get(rtid, {}).get("iris", {})
        check("over-threshold turn ran immediate handoff before rotation",
              h_rot.get("text"), f"Handoff from {rsess.id}")
        # Now the host's broker.session catches up in the live registry; the
        # next turn rotates and must receive that saved handoff in <your-summary>.
        rsess.turns.append({"context": {"used": 154_834, "window": 1_000_000}})
        await call(server, "POST", f"/v1/threads/{rtid}/messages", {"text": "turn 3"})
        await settle(server, rtid)
        fresh_rot = fake.sessions[threads.session_for(rtid, "iris")["session_id"]]
        check("rotated fresh session opened with the saved handoff",
              (fresh_rot.id != rsess.id,
               f"Handoff from {rsess.id}" in fresh_rot.prompts[0],
               "You have no summary of this thread yet." in fresh_rot.prompts[0]),
              (True, True, False))
    await hk.close()

    # -- the broker never writes into a persona workspace ------------------------
    after_tree = tree(labs)
    check("the broker wrote nothing into a persona workspace",
          sorted(set(after_tree) - set(before_tree) - persona_wrote), [])
    check("...and changed no file there", [p for p in before_tree
                                          if (labs / p).is_file()
                                          and after_tree.get(p) != before_tree[p]], [])
    check("...and the summary is as the persona wrote it",
          mine.read_text(), "Ada's view: we are planning the beds. Open: soil test.\n")
    server.threads.stop_all_tails()


def tree(root):
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.stat().st_size)
            for p in root.rglob("*")}


asyncio.run(main())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
