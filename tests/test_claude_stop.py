#!/usr/bin/env python3
"""Verify OAuth-refresh-safe shutdown of official Claude Code CLI processes.

Never starts the real Claude CLI or touches the real ~/.claude directory:
every test points CLAUDE_CONFIG_DIR at a scratch directory and drives a small
synthetic Python script.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_broker as cfg  # noqa: E402
import loam_claude_stop as claude_stop  # noqa: E402
import loam_provider_session as ps  # noqa: E402

results: list[bool] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {name}" + (f" ({detail})" if detail and not ok else ""))


FAKE_CLI = r"""
import json, os, signal, sys, time
from pathlib import Path

mode = sys.argv[1]
cfg_dir = Path(os.environ["CLAUDE_CONFIG_DIR"])
lock = cfg_dir / ".oauth_refresh.lock"
marker = Path(sys.argv[2])

def note(word: str) -> None:
    with marker.open("a", encoding="utf-8") as fh:
        fh.write(word + "\n")

if mode == "graceful_refresh":
    lock.mkdir(exist_ok=True)
    def on_term(*_):
        note("got_sigterm")
        time.sleep(0.55)
        try:
            lock.rmdir()
        except OSError:
            pass
        note("saved_tokens")
        sys.exit(0)
    signal.signal(signal.SIGTERM, on_term)
    print("ready", flush=True)
    time.sleep(30)

elif mode == "ignore_no_lock":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print("ready", flush=True)
    time.sleep(30)

elif mode == "ignore_fresh_lock":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    lock.mkdir(exist_ok=True)
    print("ready", flush=True)
    while True:
        os.utime(lock, None)
        time.sleep(0.08)

elif mode == "usage_read":
    lock.mkdir(exist_ok=True)
    finished = False
    def finish(*_):
        global finished
        if finished:
            return
        finished = True
        note("got_graceful")
        time.sleep(0.35)
        try:
            lock.rmdir()
        except OSError:
            pass
        note("saved_tokens")
        sys.exit(0)
    signal.signal(signal.SIGTERM, finish)
    for line in sys.stdin:
        obj = json.loads(line)
        if obj.get("request_id") == "ask":
            print(json.dumps({
                "type": "control_response",
                "response": {"request_id": "ask", "subtype": "success",
                             "response": {"rate_limits_available": True}},
            }), flush=True)
    finish()
"""


def _write_fake(tmp: Path) -> Path:
    script = tmp / "fake_claude.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    return script


def test_lock_freshness(tmp: Path) -> None:
    cfg_dir = tmp / "cfg-fresh"
    cfg_dir.mkdir()
    env = {"CLAUDE_CONFIG_DIR": str(cfg_dir)}
    check("no lock -> not fresh", not claude_stop.refresh_lock_fresh(env))

    primary, legacy = claude_stop.refresh_lock_paths(env)
    primary.mkdir()
    check("fresh primary lock detected", claude_stop.refresh_lock_fresh(env))
    old = time.time() - 65.0
    os.utime(primary, (old, old))
    check("stale primary lock (>= 60 s) ignored",
          not claude_stop.refresh_lock_fresh(env))
    primary.rmdir()

    legacy.mkdir()
    check("fresh legacy <realpath>.lock detected",
          claude_stop.refresh_lock_fresh(env))
    os.utime(legacy, (old, old))
    check("stale legacy lock ignored", not claude_stop.refresh_lock_fresh(env))
    legacy.rmdir()


def test_graceful_exit_with_fresh_lock(tmp: Path, fake: Path) -> None:
    cfg_dir = tmp / "cfg-graceful"
    cfg_dir.mkdir()
    marker = tmp / "marker-graceful.txt"
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(cfg_dir)}
    t0 = time.monotonic()
    timed_out = False
    try:
        claude_stop.run_claude(
            [sys.executable, str(fake), "graceful_refresh", str(marker)],
            timeout=0.25, env=env, grace_s=0.2, max_wait_s=3.0, poll_s=0.05,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
    elapsed = time.monotonic() - t0
    words = marker.read_text(encoding="utf-8").splitlines() if marker.is_file() else []
    check("graceful refresh: run still ends with TimeoutExpired", timed_out)
    check("graceful refresh: received SIGTERM and finished saving (no SIGKILL)",
          words == ["got_sigterm", "saved_tokens"], f"words={words!r}")
    check("graceful refresh: lock released cleanly",
          not (cfg_dir / ".oauth_refresh.lock").exists())
    check("graceful refresh: ended promptly after save",
          0.6 <= elapsed < 2.5, f"elapsed={elapsed:.2f}s")


def test_ignore_sigterm_without_lock(tmp: Path, fake: Path) -> None:
    cfg_dir = tmp / "cfg-nolock"
    cfg_dir.mkdir()
    marker = tmp / "marker-nolock.txt"
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(cfg_dir)}
    t0 = time.monotonic()
    timed_out = False
    try:
        claude_stop.run_claude(
            [sys.executable, str(fake), "ignore_no_lock", str(marker)],
            timeout=0.15, env=env, grace_s=0.35, max_wait_s=3.0, poll_s=0.05,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
    elapsed = time.monotonic() - t0
    check("ignore SIGTERM, no lock: raises TimeoutExpired", timed_out)
    check("ignore SIGTERM, no lock: killed at usual grace time, not cap",
          0.45 <= elapsed < 1.5, f"elapsed={elapsed:.2f}s")


def test_ignore_sigterm_with_perpetual_fresh_lock(tmp: Path, fake: Path) -> None:
    cfg_dir = tmp / "cfg-cap"
    cfg_dir.mkdir()
    marker = tmp / "marker-cap.txt"
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(cfg_dir)}
    proc = subprocess.Popen(
        [sys.executable, str(fake), "ignore_fresh_lock", str(marker)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    assert proc.stdout is not None
    proc.stdout.readline()  # wait until lock is created and SIG_IGN is installed
    t0 = time.monotonic()
    killed = claude_stop.stop_process(
        proc, env=env, grace_s=0.2, max_wait_s=1.0, stale_s=60.0, poll_s=0.05,
    )
    elapsed = time.monotonic() - t0
    check("perpetual fresh lock: SIGKILLed at cap",
          killed and proc.returncode == -signal.SIGKILL,
          f"killed={killed} rc={proc.returncode}")
    check("perpetual fresh lock: waited past grace until cap",
          0.9 <= elapsed < 2.2, f"elapsed={elapsed:.2f}s")


def test_usage_read_stops_politely(tmp: Path, fake: Path) -> None:
    cfg_dir = tmp / "cfg-usage"
    cfg_dir.mkdir()
    marker = tmp / "marker-usage.txt"
    wrapper = tmp / "fake-claude-usage"
    wrapper.write_text(
        f"#!/bin/sh\nexec {sys.executable} {fake} usage_read {marker}\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    old_claude = cfg.CLAUDE
    old_env = os.environ.get("CLAUDE_CONFIG_DIR")
    cfg.CLAUDE = str(wrapper)
    os.environ["CLAUDE_CONFIG_DIR"] = str(cfg_dir)
    try:
        answer = cfg.claude_control_call({"subtype": "get_usage"}, timeout=5.0)
    finally:
        cfg.CLAUDE = old_claude
        if old_env is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = old_env
    words = marker.read_text(encoding="utf-8").splitlines() if marker.is_file() else []
    check("usage read: returned control response",
          answer == {"rate_limits_available": True}, f"answer={answer!r}")
    check("usage read: CLI finished refresh cleanly instead of immediate SIGKILL",
          "saved_tokens" in words, f"words={words!r}")


async def _test_session_stop_defers_kill(tmp: Path, fake: Path) -> None:
    cfg_dir = tmp / "cfg-session"
    cfg_dir.mkdir()
    marker = tmp / "marker-session.txt"
    old_env = os.environ.get("CLAUDE_CONFIG_DIR")
    os.environ["CLAUDE_CONFIG_DIR"] = str(cfg_dir)
    try:
        sess = ps.Session("iris", "test-claude-stop-session")
        sess.state = "running"
        sess._turn_active = True
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(fake), "graceful_refresh", str(marker),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "CLAUDE_CONFIG_DIR": str(cfg_dir)},
        )
        assert proc.stdout is not None
        await proc.stdout.readline()  # lock is now fresh
        sess.proc = proc
        sess.stdout_task = asyncio.create_task(sess._pump_stdout())
        q: asyncio.Queue = asyncio.Queue()
        sess.subscribers.add(q)

        t0 = time.monotonic()
        await sess.stop()
        ui_elapsed = time.monotonic() - t0
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        exits = [e for e in events if isinstance(e, dict) and e.get("type") == "broker.exit"]
        check("Session.stop with fresh lock: ends turn on screen at once",
              ui_elapsed < 0.45 and sess.state == "exited" and len(exits) == 1,
              f"ui_elapsed={ui_elapsed:.2f}s state={sess.state} exits={len(exits)}")
        check("Session.stop with fresh lock: process still alive finishing refresh",
              proc.returncode is None)

        bg = list(claude_stop._BACKGROUND)
        if bg:
            await asyncio.gather(*bg)
        words = marker.read_text(encoding="utf-8").splitlines() if marker.is_file() else []
        check("Session.stop with fresh lock: background reaper let refresh finish cleanly",
              proc.returncode == 0 and words == ["got_sigterm", "saved_tokens"],
              f"rc={proc.returncode} words={words!r}")
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = old_env


def main() -> int:
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
        tmp = Path(d)
        fake = _write_fake(tmp)
        test_lock_freshness(tmp)
        test_graceful_exit_with_fresh_lock(tmp, fake)
        test_ignore_sigterm_without_lock(tmp, fake)
        test_ignore_sigterm_with_perpetual_fresh_lock(tmp, fake)
        test_usage_read_stops_politely(tmp, fake)
        asyncio.run(_test_session_stop_defers_kill(tmp, fake))
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
