"""Stop official Claude Code CLI processes without interrupting OAuth refreshes.

Claude Code rotates its refresh token on every OAuth refresh under a
proper-lockfile lock at ``<config dir>/.oauth_refresh.lock`` (plus legacy
``<realpath(config dir)>.lock``), touched every ~5 s and stale at 60 s.
On ``SIGTERM`` (or stream-json stdin EOF) it waits for an in-flight refresh to
finish saving; an immediate ``SIGKILL`` skips that wait and can invalidate the
stored refresh token.

Every call site that stops an official Claude CLI on the box's login follows
two rules via the helpers here:
1. Ask with ``SIGTERM`` first and wait at least ``GRACE_S`` (10 s).
2. Before any ``SIGKILL``, if either refresh lock exists and is fresh, keep
   waiting until it is released or stale, capped at ``MAX_WAIT_S`` (60 s) from
   the ``SIGTERM``.
"""
from __future__ import annotations

import asyncio
import os
import shlex
import signal
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import loam_config as lc

GRACE_S = 10.0
MAX_WAIT_S = 60.0
LOCK_STALE_S = 60.0
POLL_S = 0.25

_BACKGROUND: set[asyncio.Task] = set()
_REAL_SUBPROCESS_RUN = subprocess.run


def config_dir(env: Mapping[str, str] | None = None) -> Path:
    """Resolve Claude Code's config directory the same way the CLI does."""
    source = os.environ if env is None else env
    secure = source.get("CLAUDE_SECURESTORAGE_CONFIG_DIR")
    if secure is not None:
        return Path(secure) if secure else lc.CLAUDE_HOME
    configured = source.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else lc.CLAUDE_HOME


def refresh_lock_paths(env: Mapping[str, str] | None = None) -> tuple[Path, Path]:
    """Primary and legacy OAuth refresh lock paths for Claude Code."""
    base = config_dir(env)
    try:
        real = Path(os.path.realpath(base))
    except OSError:
        real = base
    return base / ".oauth_refresh.lock", Path(f"{real}.lock")


def refresh_lock_fresh(env: Mapping[str, str] | None = None, *,
                       stale_s: float = LOCK_STALE_S,
                       now: float | None = None) -> bool:
    """True when either Claude OAuth refresh lock exists and is not stale."""
    t = time.time() if now is None else now
    for path in refresh_lock_paths(env):
        try:
            st = path.stat()
        except OSError:
            continue
        if t - st.st_mtime < stale_s:
            return True
    return False


def is_claude_cmd(cmd: str) -> bool:
    """True when a /proc cmdline looks like the official Claude Code CLI."""
    text = (cmd or "").strip()
    if not text:
        return False
    try:
        argv0 = shlex.split(text)[0]
    except ValueError:
        argv0 = text.split()[0]
    return (os.path.basename(argv0) == "claude"
            or argv0 == str(lc.CLAUDE_BIN)
            or "/claude/versions/" in argv0)


def descendants(pid: int, proc_root: Path = Path("/proc")) -> list[int]:
    """Return live descendant PIDs of ``pid`` by walking ``/proc``."""
    kids: dict[int, list[int]] = {}
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            ppid = int(stat[stat.rindex(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(entry.name))
    found, todo = [], [pid]
    while todo:
        for child in kids.get(todo.pop(), ()):
            if child not in found:
                found.append(child)
                todo.append(child)
    return found


def _signal_target(proc, sig: int, *, pgid: int | None = None,
                   tree: bool = False) -> None:
    if pgid is not None:
        try:
            os.killpg(pgid, sig)
        except OSError:
            pass
        return
    if tree:
        pid = getattr(proc, "pid", None)
        if isinstance(pid, int):
            for target in [pid, *descendants(pid)]:
                try:
                    os.kill(target, sig)
                except OSError:
                    pass
        return
    try:
        if sig == signal.SIGTERM:
            proc.terminate()
        elif sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.send_signal(sig)
    except OSError:
        pass


def _stop_sync(proc: subprocess.Popen, wait_fn: Callable[[float], bool], *,
               pgid: int | None = None, tree: bool = False,
               env: Mapping[str, str] | None = None,
               grace_s: float = GRACE_S, max_wait_s: float = MAX_WAIT_S,
               stale_s: float = LOCK_STALE_S, poll_s: float = POLL_S) -> bool:
    if proc.poll() is not None:
        return False
    started = time.monotonic()
    _signal_target(proc, signal.SIGTERM, pgid=pgid, tree=tree)
    if wait_fn(max(0.0, grace_s)):
        return False
    cap = started + max(grace_s, max_wait_s)
    while (proc.poll() is None
           and time.monotonic() < cap
           and refresh_lock_fresh(env, stale_s=stale_s)):
        if wait_fn(min(poll_s, max(0.0, cap - time.monotonic()))):
            return False
    if proc.poll() is not None:
        return False
    _signal_target(proc, signal.SIGKILL, pgid=pgid, tree=tree)
    wait_fn(5.0)
    return True


def stop_process(proc: subprocess.Popen, *, pgid: int | None = None,
                 tree: bool = False, env: Mapping[str, str] | None = None,
                 grace_s: float = GRACE_S, max_wait_s: float = MAX_WAIT_S,
                 stale_s: float = LOCK_STALE_S, poll_s: float = POLL_S) -> bool:
    """Stop a Popen Claude CLI politely. Returns True if SIGKILL was needed."""
    def wait_once(timeout: float) -> bool:
        try:
            proc.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False

    return _stop_sync(proc, wait_once, pgid=pgid, tree=tree, env=env,
                      grace_s=grace_s, max_wait_s=max_wait_s,
                      stale_s=stale_s, poll_s=poll_s)


def run_claude(argv: list[str], *, timeout: float | None = None,
               cwd: str | Path | None = None,
               env: Mapping[str, str] | None = None,
               stdin=subprocess.DEVNULL, capture_output: bool = True,
               text: bool = True, tree: bool = False,
               grace_s: float = GRACE_S, max_wait_s: float = MAX_WAIT_S,
               stale_s: float = LOCK_STALE_S,
               poll_s: float = POLL_S) -> subprocess.CompletedProcess:
    """Run an official Claude CLI like ``subprocess.run(..., check=False)``,
    stopping it politely with SIGTERM + refresh-lock wait on timeout instead of
    an immediate SIGKILL."""
    if subprocess.run is not _REAL_SUBPROCESS_RUN:
        # Tests stub the CLI by replacing subprocess.run; honor that seam so
        # no test ever spawns the real Claude binary.
        return subprocess.run(
            argv, cwd=None if cwd is None else str(cwd), env=env, stdin=stdin,
            capture_output=capture_output, text=text, check=False, timeout=timeout,
        )
    proc = subprocess.Popen(
        argv, cwd=None if cwd is None else str(cwd), env=env, stdin=stdin,
        stdout=subprocess.PIPE if capture_output else None,
        stderr=subprocess.PIPE if capture_output else None, text=text,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.output, exc.stderr

        def drain(wait_for: float) -> bool:
            nonlocal stdout, stderr
            try:
                stdout, stderr = proc.communicate(timeout=max(0.0, wait_for))
                return True
            except subprocess.TimeoutExpired as inner:
                if inner.output is not None:
                    stdout = inner.output
                if inner.stderr is not None:
                    stderr = inner.stderr
                return proc.poll() is not None

        _stop_sync(proc, drain, tree=tree, env=env, grace_s=grace_s,
                   max_wait_s=max_wait_s, stale_s=stale_s, poll_s=poll_s)
        raise subprocess.TimeoutExpired(
            argv, timeout, output=stdout, stderr=stderr
        ) from None
    except BaseException:
        stop_process(proc, tree=tree, env=env, grace_s=grace_s,
                     max_wait_s=max_wait_s, stale_s=stale_s, poll_s=poll_s)
        raise


async def finish_async(proc: asyncio.subprocess.Process, started: float, *,
                       pgid: int | None = None,
                       env: Mapping[str, str] | None = None,
                       grace_s: float = GRACE_S, max_wait_s: float = MAX_WAIT_S,
                       stale_s: float = LOCK_STALE_S,
                       poll_s: float = POLL_S) -> bool:
    """Finish stopping an asyncio Claude process that already received SIGTERM
    at ``started``. Returns True if SIGKILL was needed."""
    if proc.returncode is not None:
        return False

    async def wait_once(wait_for: float) -> bool:
        try:
            async with asyncio.timeout(max(0.0, wait_for)):
                await proc.wait()
            return True
        except TimeoutError:
            return False

    rem_grace = started + grace_s - time.monotonic()
    if rem_grace > 0 and await wait_once(rem_grace):
        return False
    cap = started + max(grace_s, max_wait_s)
    while (proc.returncode is None
           and time.monotonic() < cap
           and refresh_lock_fresh(env, stale_s=stale_s)):
        if await wait_once(min(poll_s, max(0.0, cap - time.monotonic()))):
            return False
    if proc.returncode is not None:
        return False
    _signal_target(proc, signal.SIGKILL, pgid=pgid)
    await wait_once(5.0)
    return True


async def stop_async(proc: asyncio.subprocess.Process, *,
                     pgid: int | None = None,
                     env: Mapping[str, str] | None = None,
                     grace_s: float = GRACE_S, max_wait_s: float = MAX_WAIT_S,
                     stale_s: float = LOCK_STALE_S,
                     poll_s: float = POLL_S) -> bool:
    """Stop an asyncio Claude process politely. Returns True if SIGKILL was needed."""
    if proc.returncode is not None:
        return False
    started = time.monotonic()
    _signal_target(proc, signal.SIGTERM, pgid=pgid)
    return await finish_async(proc, started, pgid=pgid, env=env, grace_s=grace_s,
                              max_wait_s=max_wait_s, stale_s=stale_s, poll_s=poll_s)


def defer_finish(proc: asyncio.subprocess.Process, started: float,
                 **kwargs) -> asyncio.Task:
    """Watch an already-SIGTERM'd Claude process in the background so the
    caller can end the turn on screen immediately without risking SIGKILL
    while a refresh lock is fresh."""
    async def _run() -> bool:
        try:
            return await finish_async(proc, started, **kwargs)
        except asyncio.CancelledError:
            return False

    task = asyncio.create_task(_run(), name=f"claude-stop-{getattr(proc, 'pid', '?')}")
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return task
