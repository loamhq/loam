#!/usr/bin/env python3
"""Test silent-stdout turn recovery for Antigravity stream-json and --print runs."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_agy_files as af  # noqa: E402
import loam_agy_job as agy_job  # noqa: E402
import loam_antigravity as agy  # noqa: E402
import loam_antigravity_wake as wake  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_provider_session as ps  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_len(fnum: int, data: bytes) -> bytes:
    return _pb_varint((fnum << 3) | 2) + _pb_varint(len(data)) + data


def _pb_varint_field(fnum: int, val: int) -> bytes:
    return _pb_varint((fnum << 3) | 0) + _pb_varint(val)


def _error_payload(message: str, *, terminal: bool) -> bytes:
    detail = _pb_len(1, message.encode("utf-8")) + _pb_len(2, message.encode("utf-8"))
    inner = _pb_len(3, detail) + _pb_varint_field(5 if terminal else 4, 1)
    return _pb_len(24, inner)


def _write_error_db(agy_home: Path, conv_id: str, step_idx: int, message: str, *, terminal: bool) -> None:
    db = agy_home / "conversations" / f"{conv_id}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
        con.execute(
            "INSERT OR REPLACE INTO steps (idx, step_type, step_payload) VALUES (?, ?, ?)",
            (step_idx, af.ERROR_STEP_TYPE, _error_payload(message, terminal=terminal)),
        )
        con.commit()
    finally:
        con.close()


def _make_workspace(root: Path, name: str = "alpha") -> Path:
    ws = root / "ai-labs" / name
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
    (ws / "CLAUDE.md").write_text(f"You are {name}.\n", encoding="utf-8")
    (ws / "agent.json").write_text(json.dumps({"name": name}) + "\n", encoding="utf-8")
    return ws


def _make_fake_stream_agy(root: Path, script_body: str) -> Path:
    exe = root / "fake-agy"
    exe.write_text(f"#!{sys.executable}\n{script_body}\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


class _PatchEnv:
    def __init__(self, root: Path, fake_agy: Path, agy_home: Path) -> None:
        self.root = root
        self.fake_agy = fake_agy
        self.agy_home = agy_home
        self._saved: dict = {}

    def __enter__(self):
        self._saved = {
            "session_dir": cfg.SESSION_DIR,
            "ai_labs": cfg.AI_LABS,
            "agy_bin": agy.AGY,
            "login": agy.login_state,
            "env_home": os.environ.get("LOAM_AGY_CLI_HOME"),
            "silence": ps.AntigravitySession.SILENCE_POLL_S,
            "settle": ps.AntigravitySession.SETTLE_WINDOW_S,
            "wake_silence": wake.SILENCE_POLL_S,
            "wake_settle": wake.SETTLE_WINDOW_S,
            "job_silence": agy_job.SILENCE_POLL_S,
            "job_settle": agy_job.SETTLE_WINDOW_S,
        }
        cfg.SESSION_DIR = self.root / "sessions"
        cfg.AI_LABS = self.root / "ai-labs"
        agy.AGY = str(self.fake_agy)
        agy.login_state = lambda fresh=False: {"connected": True, "reason": None, "models": []}
        os.environ["LOAM_AGY_CLI_HOME"] = str(self.agy_home)
        ps.AntigravitySession.SILENCE_POLL_S = 0.08
        ps.AntigravitySession.SETTLE_WINDOW_S = 0.12
        wake.SILENCE_POLL_S = 0.08
        wake.SETTLE_WINDOW_S = 0.12
        agy_job.SILENCE_POLL_S = 0.08
        agy_job.SETTLE_WINDOW_S = 0.12
        return self

    def __exit__(self, *exc):
        cfg.SESSION_DIR = self._saved["session_dir"]
        cfg.AI_LABS = self._saved["ai_labs"]
        agy.AGY = self._saved["agy_bin"]
        agy.login_state = self._saved["login"]
        if self._saved["env_home"] is None:
            os.environ.pop("LOAM_AGY_CLI_HOME", None)
        else:
            os.environ["LOAM_AGY_CLI_HOME"] = self._saved["env_home"]
        ps.AntigravitySession.SILENCE_POLL_S = self._saved["silence"]
        ps.AntigravitySession.SETTLE_WINDOW_S = self._saved["settle"]
        wake.SILENCE_POLL_S = self._saved["wake_silence"]
        wake.SETTLE_WINDOW_S = self._saved["wake_settle"]
        agy_job.SILENCE_POLL_S = self._saved["job_silence"]
        agy_job.SETTLE_WINDOW_S = self._saved["job_settle"]


async def _run_turn(sess: ps.AntigravitySession, prompt: str, timeout: float = 5.0) -> tuple[list[dict], dict]:
    q: asyncio.Queue = asyncio.Queue()
    sess.subscribers.add(q)
    events: list[dict] = []
    try:
        await sess.send_message(prompt)
        while True:
            ev = await asyncio.wait_for(q.get(), timeout=timeout)
            assert ev is not None, "session closed before emitting result"
            events.append(ev)
            if ev.get("type") == "result":
                return events, ev
    finally:
        sess.subscribers.discard(q)


def test_completed_turn_recovery_truncated_full_and_recycle() -> None:
    """Fake stream-json emits init + tool step_update, then goes silent while writing
    an ERROR_MESSAGE retry step + remaining tool steps + truncated PLANNER_RESPONSE DONE
    backed by transcript_full.jsonl. Session recovers the full reply, closes the turn,
    and recycles the process on the next turn (resuming the same conversation)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        agy_home = root / "agy-home"
        _make_workspace(root)
        calls_log = root / "calls.jsonl"
        full_reply = "Full recovered answer after mid-turn reconnect: " + ("detail " * 80) + "END_MARKER."
        compact_preview = full_reply[:60] + "\n<truncated 500 bytes>"

        fake = _make_fake_stream_agy(
            root,
            f"""
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
conv = args[args.index("--conversation") + 1] if "--conversation" in args else None
model = args[args.index("--model") + 1] if "--model" in args else "gemini-4-neon-high"
agy_home = Path(os.environ["LOAM_AGY_CLI_HOME"])
calls_log = Path({str(calls_log)!r})
active_conv = conv or f"conv-{{os.getpid()}}"

with open(calls_log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"kind": "start", "pid": os.getpid(), "conv": conv}}) + "\\n")

print(json.dumps({{"event": "init", "init": {{
    "conversation_id": active_conv, "model": model,
    "permission_mode": "always-proceed", "tools": ["run_command"],
}}}}), flush=True)

logs_dir = agy_home / "brain" / active_conv / ".system_generated" / "logs"
logs_dir.mkdir(parents=True, exist_ok=True)
t_compact = logs_dir / "transcript.jsonl"
t_full = logs_dir / "transcript_full.jsonl"

def append_both(compact_row, full_row=None):
    with open(t_compact, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(compact_row) + "\\n")
    with open(t_full, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(full_row if full_row is not None else compact_row) + "\\n")

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    prompt = (msg.get("message") or {{}}).get("content") or ""
    if "SILENT_RETRY" in prompt:
        append_both({{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        append_both({{"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "model": model,
                      "input_tokens": 100, "cache_read_tokens": 200, "output_tokens": 20,
                      "tool_calls": [{{"name": "run_command", "args": {{"CommandLine": "echo ok"}}}}]}})
        print(json.dumps({{"event": "step_update", "step_update": {{
            "conversation_id": active_conv, "step_index": 2, "step_type": "tool",
            "tool_name": "run_command", "state": "DONE", "tool_info": {{"output": "ok"}},
        }}}}), flush=True)
        append_both({{"step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE", "content": "ok"}})
        # Stdout now goes completely silent; agy retries internally and writes remaining steps to disk.
        time.sleep(0.05)
        append_both({{"step_index": 3, "source": "SYSTEM", "type": "ERROR_MESSAGE", "status": "DONE",
                      "content": "Error: The stream was interrupted. Please continue the task you were working on."}})
        time.sleep(0.03)
        append_both({{"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "model": model,
                      "input_tokens": 150, "cache_read_tokens": 300, "output_tokens": 30,
                      "tool_calls": [{{"name": "read_file", "args": {{"Path": "/tmp/a"}}}}]}})
        append_both({{"step_index": 5, "source": "MODEL", "type": "GENERIC", "status": "DONE", "content": "file contents"}})
        compact_final = {{
            "step_index": 6, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
            "model": model, "input_tokens": 250, "cache_read_tokens": 500, "output_tokens": 50,
            "content": {compact_preview!r}, "truncated_fields": ["content"],
        }}
        full_final = dict(compact_final)
        full_final["content"] = {full_reply!r}
        full_final.pop("truncated_fields")
        append_both(compact_final, full_final)
        # Hang indefinitely on stdout without emitting anything more.
        while True:
            time.sleep(1.0)
    elif "ALREADY_EMITTED" in prompt:
        append_both({{"step_index": 10, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        reply = "Already streamed on stdout."
        print(json.dumps({{"event": "step_update", "step_update": {{
            "conversation_id": active_conv, "step_index": 11, "step_type": "agent_response",
            "state": "DONE", "text": reply, "usage": {{"input_tokens": 40, "output_tokens": 10}},
        }}}}), flush=True)
        append_both({{"step_index": 11, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                      "model": model, "input_tokens": 40, "output_tokens": 10, "content": reply}})
        while True:
            time.sleep(1.0)
    else:
        reply = f"healthy-after-recycle:{{os.getpid()}}"
        print(json.dumps({{"event": "step_update", "step_update": {{
            "conversation_id": active_conv, "step_index": 20, "step_type": "agent_response",
            "state": "DONE", "text": reply,
        }}}}), flush=True)
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": reply,
            "duration_seconds": 0.05, "num_turns": 1, "usage": {{"input_tokens": 10, "output_tokens": 5}},
        }}}}), flush=True)
""",
        )

        async def scenario() -> None:
            sess = ps.AntigravitySession("alpha", session_id="s-recover-1", model="gemini-4-neon-high")
            await sess.start()
            try:
                pid1 = sess.proc.pid
                conv1 = sess.thread_id
                assert conv1 == f"conv-{pid1}"

                # Turn 1: goes silent after tool step, writes truncated PLANNER_RESPONSE DONE.
                events1, res1 = await _run_turn(sess, "SILENT_RETRY")
                assert res1["is_error"] is False, res1
                assert res1["subtype"] == "success", res1
                assert res1["result"] == full_reply, res1["result"]
                assert res1["usage"]["input_tokens"] == 500, res1["usage"]
                assert res1["usage"]["cache_read_input_tokens"] == 1000, res1["usage"]
                assert res1["usage"]["output_tokens"] == 100, res1["usage"]
                assert res1["num_turns"] == 3, res1
                assert res1["context"]["used"] == 750, res1["context"]
                assistant_texts = [
                    b["text"]
                    for e in events1 if e.get("type") == "assistant"
                    for b in (e.get("message") or {}).get("content", [])
                    if b.get("type") == "text"
                ]
                assert assistant_texts == [full_reply], assistant_texts
                assert sess.status() == "done"
                assert sess._turn_active is False
                assert sess._proc_needs_restart is True
                assert sess.proc is None

                # Turn 2: recycles onto a new PID resuming conv1; already-emitted text is NOT duplicated.
                events2, res2 = await _run_turn(sess, "ALREADY_EMITTED")
                assert res2["is_error"] is False, res2
                assert res2["result"] == "Already streamed on stdout."
                assistant_texts2 = [
                    b["text"]
                    for e in events2 if e.get("type") == "assistant"
                    for b in (e.get("message") or {}).get("content", [])
                    if b.get("type") == "text"
                ]
                assert assistant_texts2 == ["Already streamed on stdout."], assistant_texts2

                # Turn 3: recycles again and completes normally on healthy stdout.
                _, res3 = await _run_turn(sess, "NORMAL_FOLLOWUP")
                assert res3["is_error"] is False, res3
                assert sess.proc is not None and sess.proc.pid != pid1
                assert sess.thread_id == conv1
                assert res3["result"] == f"healthy-after-recycle:{sess.proc.pid}"
            finally:
                await sess.stop(reason="idle")

            starts = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            assert len(starts) == 3, starts
            assert starts[0]["conv"] is None
            assert starts[1]["conv"] == conv1 and starts[1]["pid"] != starts[0]["pid"]
            assert starts[2]["conv"] == conv1 and starts[2]["pid"] != starts[1]["pid"]

        with _PatchEnv(root, fake, agy_home):
            asyncio.run(scenario())


def test_negative_no_false_cutoffs() -> None:
    """Never cut off a turn when:
    (a) a step in the current turn has status == 'RUNNING' (even if PLANNER_RESPONSE DONE exists),
    (b) PLANNER_RESPONSE DONE has tool_calls (run_command or exit_plan_mode),
    (c) only an older turn's PLANNER_RESPONSE DONE exists in transcript.jsonl,
    (d) stdout is quiet while the model is still thinking.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        agy_home = root / "agy-home"
        _make_workspace(root)
        gate_dir = root / "gates"
        gate_dir.mkdir()

        fake = _make_fake_stream_agy(
            root,
            f"""
import json, os, sys, time
from pathlib import Path

agy_home = Path(os.environ["LOAM_AGY_CLI_HOME"])
gate_dir = Path({str(gate_dir)!r})
active_conv = f"conv-neg-{{os.getpid()}}"

print(json.dumps({{"event": "init", "init": {{
    "conversation_id": active_conv, "model": "gemini-4-neon-high",
    "permission_mode": "always-proceed", "tools": ["run_command", "exit_plan_mode"],
}}}}), flush=True)

logs_dir = agy_home / "brain" / active_conv / ".system_generated" / "logs"
logs_dir.mkdir(parents=True, exist_ok=True)
t_path = logs_dir / "transcript.jsonl"

def append(row):
    with open(t_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\\n")

def wait_gate(name):
    g = gate_dir / name
    while not g.exists():
        time.sleep(0.02)

idx = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    prompt = (json.loads(line).get("message") or {{}}).get("content") or ""
    if "SEED_OLD_TURN" in prompt:
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        append({{"step_index": idx, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "old turn reply"}})
        step_id = idx
        idx += 1
        print(json.dumps({{"event": "step_update", "step_update": {{
            "conversation_id": active_conv, "step_index": step_id, "step_type": "agent_response",
            "state": "DONE", "text": "old turn reply",
        }}}}), flush=True)
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "old turn reply", "num_turns": 1,
        }}}}), flush=True)
    elif "CASE_OLD_ONLY" in prompt:
        # Write nothing to transcript.jsonl yet; only turn 1's PLANNER_RESPONSE DONE is on disk.
        wait_gate("release_old_only")
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        append({{"step_index": idx, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "turn 2 ok"}})
        step_id = idx
        idx += 1
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "turn 2 ok", "num_turns": 1,
        }}}}), flush=True)
    elif "CASE_RUNNING_STEP" in prompt:
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        append({{"step_index": idx, "source": "MODEL", "type": "GENERIC", "status": "RUNNING", "content": "background task running"}})
        idx += 1
        # Even if an interim PLANNER_RESPONSE DONE without tool_calls appears while a task is RUNNING, never cut off.
        append({{"step_index": idx, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "waiting on background task"}})
        idx += 1
        wait_gate("release_running")
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "running finished", "num_turns": 1,
        }}}}), flush=True)
    elif "CASE_TOOL_CALLS" in prompt:
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        append({{"step_index": idx, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "tool_calls": [{{"name": "run_command", "args": {{"CommandLine": "sleep 60"}}}}]}})
        idx += 1
        wait_gate("release_tool_calls")
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "tool finished", "num_turns": 1,
        }}}}), flush=True)
    elif "CASE_EXIT_PLAN_MODE" in prompt:
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        append({{"step_index": idx, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "tool_calls": [{{"name": "exit_plan_mode", "args": {{}}}}]}})
        idx += 1
        wait_gate("release_exit_plan")
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "plan transitioned", "num_turns": 1,
        }}}}), flush=True)
    elif "CASE_THINKING_QUIET" in prompt:
        append({{"step_index": idx, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}})
        idx += 1
        wait_gate("release_thinking")
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": "thought complete", "num_turns": 1,
        }}}}), flush=True)
""",
        )

        async def scenario() -> None:
            sess = ps.AntigravitySession("alpha", session_id="s-neg-1", model="gemini-4-neon-high")
            await sess.start()
            try:
                pid0 = sess.proc.pid
                _, seed_res = await _run_turn(sess, "SEED_OLD_TURN")
                assert seed_res["is_error"] is False and seed_res["result"] == "old turn reply"

                async def check_stays_active(prompt: str, gate_name: str, expected_reply: str) -> None:
                    q: asyncio.Queue = asyncio.Queue()
                    sess.subscribers.add(q)
                    try:
                        await sess.send_message(prompt)
                        # Wait well past SILENCE_POLL_S + SETTLE_WINDOW_S (0.08 + 0.12 = 0.20s).
                        await asyncio.sleep(0.45)
                        assert sess._turn_active is True, f"{prompt}: cut off early!"
                        assert sess.proc is not None and sess.proc.pid == pid0, f"{prompt}: recycled early!"
                        drained = []
                        while not q.empty():
                            drained.append(q.get_nowait())
                        assert not any(e.get("type") == "result" for e in drained if e), (prompt, drained)
                        (gate_dir / gate_name).write_text("go\n", encoding="utf-8")
                        while True:
                            ev = await asyncio.wait_for(q.get(), timeout=5.0)
                            if ev is not None and ev.get("type") == "result":
                                assert ev["is_error"] is False and ev["result"] == expected_reply, ev
                                break
                    finally:
                        sess.subscribers.discard(q)

                await check_stays_active("CASE_OLD_ONLY", "release_old_only", "turn 2 ok")
                await check_stays_active("CASE_RUNNING_STEP", "release_running", "running finished")
                await check_stays_active("CASE_TOOL_CALLS", "release_tool_calls", "tool finished")
                await check_stays_active("CASE_EXIT_PLAN_MODE", "release_exit_plan", "plan transitioned")
                await check_stays_active("CASE_THINKING_QUIET", "release_thinking", "thought complete")
            finally:
                await sess.stop(reason="idle")

        with _PatchEnv(root, fake, agy_home):
            asyncio.run(scenario())


def test_silent_stream_terminal_error_recovery() -> None:
    """Recover cleanly when stdout stalls on a terminal error either (a) at the tail of
    transcript.jsonl or (b) in conversations/<id>.db (has_terminal_error becomes True),
    closing the turn with an error result and recycling into a fresh conversation."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        agy_home = root / "agy-home"
        _make_workspace(root)

        fake = _make_fake_stream_agy(
            root,
            f"""
import json, os, sqlite3, sys, time
from pathlib import Path

args = sys.argv[1:]
conv = args[args.index("--conversation") + 1] if "--conversation" in args else None
agy_home = Path(os.environ["LOAM_AGY_CLI_HOME"])
active_conv = conv or f"conv-err-{{os.getpid()}}"

print(json.dumps({{"event": "init", "init": {{
    "conversation_id": active_conv, "model": "gemini-4-neon-high",
    "permission_mode": "always-proceed", "tools": [],
}}}}), flush=True)

logs_dir = agy_home / "brain" / active_conv / ".system_generated" / "logs"
logs_dir.mkdir(parents=True, exist_ok=True)
t_path = logs_dir / "transcript.jsonl"

def pb_varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)

def pb_len(fnum, data):
    return pb_varint((fnum << 3) | 2) + pb_varint(len(data)) + data

def pb_vi(fnum, val):
    return pb_varint((fnum << 3) | 0) + pb_varint(val)

def write_terminal_db(cid, idx, msg):
    db = agy_home / "conversations" / f"{{cid}}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    detail = pb_len(1, msg.encode("utf-8")) + pb_len(2, msg.encode("utf-8"))
    payload = pb_len(24, pb_len(3, detail) + pb_vi(5, 1))
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE IF NOT EXISTS steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
    con.execute("INSERT OR REPLACE INTO steps (idx, step_type, step_payload) VALUES (?, 17, ?)", (idx, payload))
    con.commit()
    con.close()

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    prompt = (json.loads(line).get("message") or {{}}).get("content") or ""
    if "TRANSCRIPT_TERM_ERR" in prompt:
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}}) + "\\n")
            fh.write(json.dumps({{"step_index": 1, "source": "SYSTEM", "type": "ERROR_MESSAGE", "status": "ERROR", "content": "Agent execution terminated due to error: upstream 500"}}) + "\\n")
        while True:
            time.sleep(1.0)
    elif "DB_TERM_ERR" in prompt:
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": prompt}}) + "\\n")
        write_terminal_db(active_conv, 1, "RESOURCE_EXHAUSTED (code 429): Individual quota reached.")
        while True:
            time.sleep(1.0)
    else:
        reply = f"recovered-fresh:{{active_conv}}"
        print(json.dumps({{"event": "step_update", "step_update": {{
            "conversation_id": active_conv, "step_index": 1, "step_type": "agent_response",
            "state": "DONE", "text": reply,
        }}}}), flush=True)
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": active_conv, "status": "SUCCESS", "response": reply, "num_turns": 1,
        }}}}), flush=True)
""",
        )

        async def scenario() -> None:
            sess = ps.AntigravitySession("alpha", session_id="s-err-1", model="gemini-4-neon-high")
            await sess.start()
            try:
                conv1 = sess.thread_id
                _, res1 = await _run_turn(sess, "TRANSCRIPT_TERM_ERR")
                assert res1["is_error"] is True, res1
                assert "upstream 500" in (res1.get("result") or ""), res1
                assert sess.status() == "failed"
                assert sess._proc_needs_restart is True
                assert sess.proc is None
                assert sess.turns[-1].get("poisoned") is True

                # Next turn starts a fresh conversation (not resuming poisoned conv1) and hits DB-only terminal error.
                _, res2 = await _run_turn(sess, "DB_TERM_ERR")
                conv2 = sess.thread_id
                assert conv2 != conv1
                assert res2["is_error"] is True, res2
                assert "RESOURCE_EXHAUSTED" in (res2.get("result") or ""), res2
                assert sess.status() == "failed"
                assert sess._proc_needs_restart is True
                assert sess.proc is None

                # Next turn recycles again into a clean conversation and succeeds.
                _, res3 = await _run_turn(sess, "FRESH_OK")
                assert res3["is_error"] is False, res3
                assert sess.thread_id not in (conv1, conv2)
                assert res3["result"] == f"recovered-fresh:{sess.thread_id}"
            finally:
                await sess.stop(reason="idle")

        with _PatchEnv(root, fake, agy_home):
            asyncio.run(scenario())


def test_hidden_retry_error_in_db_does_not_abort_before_retry_finishes() -> None:
    """When agy writes a hidden transient ERROR_MESSAGE (shown=0, hidden=1 in DB) and
    sleeps before retrying, inspect_turn treats it as running so agy can finish."""
    with tempfile.TemporaryDirectory() as tmp:
        agy_home = Path(tmp) / "agy-home"
        saved = os.environ.get("LOAM_AGY_CLI_HOME")
        os.environ["LOAM_AGY_CLI_HOME"] = str(agy_home)
        try:
            cid = "conv-hidden-retry"
            t_path = agy_home / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
            _write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": "hi"},
                {"step_index": 1, "source": "SYSTEM", "type": "ERROR_MESSAGE", "status": "DONE",
                 "content": "Error: The stream was interrupted. Please continue the task you were working on."},
            ])
            _write_error_db(agy_home, cid, 1, "The stream was interrupted.", terminal=False)
            snap = af.inspect_turn(cid, {"line_count": 0, "max_step_index": -1, "db_max_idx": -1, "had_terminal_error": False})
            assert snap["status"] == "running", snap

            # Once agy writes the final PLANNER_RESPONSE DONE, inspect_turn returns done.
            _append_jsonl(t_path, {
                "step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-high", "input_tokens": 50, "output_tokens": 12,
                "content": "Retry succeeded cleanly.",
            })
            snap2 = af.inspect_turn(cid, {"line_count": 0, "max_step_index": -1, "db_max_idx": -1, "had_terminal_error": False})
            assert snap2["status"] == "done" and snap2["reply"] == "Retry succeeded cleanly.", snap2
        finally:
            if saved is None:
                os.environ.pop("LOAM_AGY_CLI_HOME", None)
            else:
                os.environ["LOAM_AGY_CLI_HOME"] = saved


def test_settle_window_resets_when_followup_step_arrives() -> None:
    """If agy appends a follow-up step during the settle window after an interim
    PLANNER_RESPONSE DONE, the settle timer resets and recovery waits for the
    final settled PLANNER_RESPONSE DONE."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        agy_home = root / "agy-home"
        _make_workspace(root)

        fake = _make_fake_stream_agy(
            root,
            """
import json, os, sys, time
from pathlib import Path

agy_home = Path(os.environ["LOAM_AGY_CLI_HOME"])
cid = f"conv-settle-{os.getpid()}"
print(json.dumps({"event": "init", "init": {"conversation_id": cid, "model": "gemini-4-neon-high", "tools": []}}), flush=True)
logs = agy_home / "brain" / cid / ".system_generated" / "logs"
logs.mkdir(parents=True, exist_ok=True)
t_path = logs / "transcript.jsonl"

def append(row):
    with open(t_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\\n")

for raw in sys.stdin:
    if not raw.strip():
        continue
    append({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "hi"})
    append({"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-4-neon-high", "content": "interim reply"})
    # Sleep longer than SILENCE_POLL_S (0.08s) so the watchdog observes step 1,
    # but shorter than SILENCE_POLL_S + SETTLE_WINDOW_S (0.08 + 0.30 = 0.38s).
    time.sleep(0.18)
    append({"step_index": 2, "type": "SYSTEM_MESSAGE", "status": "DONE", "content": "follow-up handoff"})
    append({"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE", "model": "gemini-4-neon-high", "content": "final settled reply"})
    while True:
        time.sleep(1.0)
""",
        )

        async def scenario() -> None:
            sess = ps.AntigravitySession("alpha", session_id="s-settle-1", model="gemini-4-neon-high")
            await sess.start()
            try:
                _, res = await _run_turn(sess, "trigger settle reset")
                assert res["is_error"] is False, res
                assert res["result"] == "final settled reply", res
            finally:
                await sess.stop(reason="idle")

        with _PatchEnv(root, fake, agy_home):
            ps.AntigravitySession.SETTLE_WINDOW_S = 0.30
            asyncio.run(scenario())


def test_oneshot_print_recovery_wake_and_job() -> None:
    """One-shot agy --print runners (loam_antigravity_wake._exec_agy and loam_agy_job.run)
    also recover cleanly when stdout goes silent after writing PLANNER_RESPONSE DONE."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        agy_home = root / "agy-home"
        ws = _make_workspace(root)
        fake_print = _make_fake_stream_agy(
            root,
            """
import json, os, sys, time
from pathlib import Path

agy_home = Path(os.environ["LOAM_AGY_CLI_HOME"])
cid = f"conv-print-{os.getpid()}"
print(json.dumps({"event": "init", "conversation_id": cid, "init": {"model": "gemini-4-neon-high"}}), flush=True)
logs = agy_home / "brain" / cid / ".system_generated" / "logs"
logs.mkdir(parents=True, exist_ok=True)
(logs / "transcript.jsonl").write_text("\\n".join([
    json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "do work"}),
    json.dumps({"step_index": 1, "type": "ERROR_MESSAGE", "status": "DONE", "content": "Error: The stream was interrupted."}),
    json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-high", "input_tokens": 120, "cache_read_tokens": 300,
                "output_tokens": 45, "content": "One-shot print recovered."}),
]) + "\\n", encoding="utf-8")
while True:
    time.sleep(1.0)
""",
        )

        with _PatchEnv(root, fake_print, agy_home):
            # 1. loam_antigravity_wake._exec_agy
            out = wake._exec_agy([str(fake_print)], ws, env=dict(os.environ), timeout=5.0)
            assert out.ok is True, out
            assert out.reply == "One-shot print recovered.", out
            assert out.usage.get("input_tokens") == 120, out.usage
            assert out.usage.get("output_tokens") == 45, out.usage

            # 2. loam_agy_job.run
            job_dir = root / "job-1"
            job_dir.mkdir()
            rc, state, timed_out = agy_job.run(
                [str(fake_print)], str(ws), 5, job_dir, job_dir / "stderr.log",
            )
            assert timed_out is False
            assert rc == 0, (rc, state.failed)
            assert state.seen_result is True and state.failed is None, state.failed
            assert state.status == "SUCCESS"
            assert state.usage["input_tokens"] == 120, state.usage
            assert state.usage["output_tokens"] == 45, state.usage
            stream_lines = [json.loads(l) for l in (job_dir / agy_job.STREAM).read_text(encoding="utf-8").splitlines() if l.strip()]
            assert any(e.get("event") == "result" and (e.get("result") or {}).get("response") == "One-shot print recovered."
                       for e in stream_lines), stream_lines


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"ok {fn.__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
