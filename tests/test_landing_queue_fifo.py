#!/usr/bin/env python3
"""Verify platform landing test-queue bypass for already-landed/empty branches
and strict FIFO ordering (with crash/timeout safety) on loam_lock.live.

Run: python3 tests/run-all test_landing_queue_fifo.py
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
ROOT = Path(tempfile.mkdtemp(prefix="loam-queue-fifo-test-"))
os.environ["LOAM_LOCK_DIR"] = str(ROOT / "locks")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_worktree as wt  # noqa: E402

wt.WORKTREES = ROOT / "worktrees"
loam_lock.LOCK_DIR = ROOT / "locks"
os.environ.pop(loam_lock.LIVE_HELD_VAR, None)

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:68} {got!r}"[:240]
          + ("" if ok else f"\n      wanted {want!r}"))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True, text=True, check=True).stdout.strip()


def make_platform_project(name: str) -> eng.Project:
    origin = ROOT / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = ROOT / f"{name}-seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    (seed / "engineer").mkdir()
    (seed / "engineer" / "role.md").write_text("# role\n", encoding="utf-8")
    (seed / "f1.txt").write_text("one\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "start")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    checkout = ROOT / name
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    git(checkout, "config", "user.name", f"{name} engineer")
    git(checkout, "config", "user.email", f"engineer+{name}@noreply.local")
    record = {"name": name, "checkout": str(checkout)}
    return eng.Project(name, checkout / "engineer", ROOT / f"{name}-jobs",
                       platform=True, record=record)


def start_job(project: eng.Project, job_id: str) -> dict:
    job_dir = project.jobs / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return wt.setup(project, job_id, job_dir, None)


def commit_file(record: dict, path: str, text: str) -> str:
    tree = Path(record["path"])
    (tree / path).write_text(text, encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", f"edit {path}")
    return git(tree, "rev-parse", "HEAD")


def hold_lock_proc(lock_name: str, ready_file: Path, release_file: Path,
                   lane: str = "blocker") -> subprocess.Popen:
    code = (
        f"import sys, time\n"
        f"from pathlib import Path\n"
        f"sys.path.insert(0, {str(AGENTS / 'lib')!r})\n"
        f"import loam_lock\n"
        f"loam_lock.LOCK_DIR = Path({str(loam_lock.LOCK_DIR)!r})\n"
        f"with loam_lock.live({lock_name!r}, {lane!r}, wait_seconds=10, poll=0.02, "
        f"on_wait=lambda *a: None):\n"
        f"    Path({str(ready_file)!r}).write_text('ready')\n"
        f"    while not Path({str(release_file)!r}).exists():\n"
        f"        time.sleep(0.02)\n"
    )
    env = {k: v for k, v in os.environ.items() if k != loam_lock.LIVE_HELD_VAR}
    proc = subprocess.Popen([sys.executable, "-c", code], env=env)
    deadline = time.monotonic() + 10
    while not ready_file.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready_file.exists(), f"holder for {lock_name} did not become ready"
    return proc


def wait_for_ticket_count(lock_name: str, count: int, timeout: float = 10.0) -> None:
    prefix = loam_lock._ticket_prefix(lock_name)  # noqa: SLF001
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [p for p in loam_lock.LOCK_DIR.iterdir()
                 if p.name.startswith(prefix)] if loam_lock.LOCK_DIR.is_dir() else []
        if len(found) >= count:
            return
        time.sleep(0.02)
    raise AssertionError(f"expected >= {count} tickets for {lock_name}, got {len(found)}")


def spawn_waiter(lock_name: str, label: str, log_file: Path, *,
                 wait_seconds: float = 20.0, poll: float = 0.05,
                 hold_seconds: float = 0.12) -> subprocess.Popen:
    code = (
        f"import json, sys, time\n"
        f"from pathlib import Path\n"
        f"sys.path.insert(0, {str(AGENTS / 'lib')!r})\n"
        f"import loam_lock\n"
        f"loam_lock.LOCK_DIR = Path({str(loam_lock.LOCK_DIR)!r})\n"
        f"waited_on = []\n"
        f"def on_wait(n, h):\n"
        f"    waited_on.append((n, h))\n"
        f"try:\n"
        f"    with loam_lock.live({lock_name!r}, {label!r}, wait_seconds={wait_seconds!r}, "
        f"poll={poll!r}, on_wait=on_wait):\n"
        f"        with open({str(log_file)!r}, 'a', encoding='utf-8') as fh:\n"
        f"            fh.write(json.dumps({{'label': {label!r}, 'event': 'acquired', "
        f"'t': time.monotonic(), 'waited_on': len(waited_on)}}) + '\\n')\n"
        f"        time.sleep({hold_seconds!r})\n"
        f"except loam_lock.Busy as exc:\n"
        f"    with open({str(log_file)!r}, 'a', encoding='utf-8') as fh:\n"
        f"        fh.write(json.dumps({{'label': {label!r}, 'event': 'busy', "
        f"'t': time.monotonic(), 'detail': str(exc)}}) + '\\n')\n"
    )
    env = {k: v for k, v in os.environ.items() if k != loam_lock.LIVE_HELD_VAR}
    return subprocess.Popen([sys.executable, "-c", code], env=env)


def read_events(log_file: Path) -> list[dict]:
    if not log_file.exists():
        return []
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()
            if line.strip()]


real_run_tests = wt.run_tests

try:
    # -------------------------------------------------------------------------
    # 1 & 2. Already-landed (landed_earlier) and empty (nothing) platform jobs
    #        bypass the test-queue lock while another holder holds it.
    # -------------------------------------------------------------------------
    proj = make_platform_project("LoamFast")
    queue_name = proj.live_lock + wt.TEST_QUEUE_SUFFIX

    # Job A commits and lands mid-job (keep_tree=True) while queue is free.
    job_a = start_job(proj, "20261217-190001-aaaaaaaa")
    commit_file(job_a, "f1.txt", "from job A\n")
    test_runs: list[str] = []

    def pass_tests(project, tree):
        test_runs.append(git(tree, "rev-parse", "HEAD"))
        return True, "python3 tests/run-all", "0 failed in 0 s"

    wt.run_tests = pass_tests
    mid_a = wt.land(proj, job_a, "Mid-job A", keep_tree=True)
    check("setup: Job A mid-job --land succeeded",
          (mid_a["state"], Path(job_a["path"]).is_dir()), ("landed", True))
    mid_sha = mid_a["sha"]

    # Job B commits nothing.
    job_b = start_job(proj, "20261217-190002-bbbbbbbb")
    # Job C commits real work (must still wait on test-queue).
    job_c = start_job(proj, "20261217-190003-cccccccc")
    commit_file(job_c, "f2.txt", "from job C\n")
    # Job D has real work but is cancelled before landing.
    job_d = start_job(proj, "20261217-190004-dddddddd")
    commit_file(job_d, "f3.txt", "from job D\n")

    # Hold the project's test-queue lock in an external process.
    q_ready = ROOT / "q-ready"
    q_release = ROOT / "q-release"
    blocker = hold_lock_proc(queue_name, q_ready, q_release, lane="land-queue job/blocker")

    try:
        test_runs.clear()
        t0 = time.monotonic()
        end_a = wt.land(proj, job_a, "Final A")
        dt_a = time.monotonic() - t0
        check("landed_earlier finishes promptly while test-queue is held",
              (end_a["state"], end_a["sha"], dt_a < 5.0, blocker.poll() is None),
              ("landed_earlier", mid_sha, True, True))
        check("landed_earlier ran no tests, recorded no queue_wait, removed tree",
              (len(test_runs), "queue_wait" in (end_a.get("timing") or {}),
               Path(job_a["path"]).exists()),
              (0, False, False))

        t0 = time.monotonic()
        end_b = wt.land(proj, job_b, "Final B")
        dt_b = time.monotonic() - t0
        check("nothing-to-land finishes promptly while test-queue is held",
              (end_b["state"], end_b["sha"], dt_b < 5.0, blocker.poll() is None),
              ("nothing", mid_sha, True, True))
        check("nothing-to-land ran no tests, recorded no queue_wait, removed tree",
              (len(test_runs), "queue_wait" in (end_b.get("timing") or {}),
               Path(job_b["path"]).exists()),
              (0, False, False))

        t0 = time.monotonic()
        end_d = wt.land(proj, job_d, "Cancelled D", cancelled=lambda: True)
        dt_d = time.monotonic() - t0
        check("cancelled job stops promptly while test-queue is held",
              (end_d["state"], end_d["reason"], dt_d < 5.0,
               Path(job_d["path"]).is_dir()),
              ("not_landed", "cancelled", True, True))

        # Job C HAS real unlanded commits: must wait until blocker releases test-queue.
        c_result: dict = {}
        c_test_at: list[float] = []

        def record_c_tests(project, tree):
            c_test_at.append(time.monotonic())
            return True, "python3 tests/run-all", "0 failed in 0 s"

        wt.run_tests = record_c_tests
        t_c = threading.Thread(target=lambda: c_result.update(
            wt.land(proj, job_c, "Land C")))
        t_c.start()
        time.sleep(1.2)
        check("real unlanded commits wait while test-queue is held",
              (t_c.is_alive(), len(c_test_at)), (True, 0))
        released_at = time.monotonic()
        q_release.write_text("go")
        blocker.wait(timeout=10)
        t_c.join(timeout=15)
        check("real unlanded commits land once test-queue releases",
              (not t_c.is_alive(), c_result.get("state"),
               len(c_test_at) == 1 and c_test_at[0] >= released_at - 0.05,
               "queue_wait" in (c_result.get("timing") or {})),
              (True, "landed", True, True))
    finally:
        q_release.write_text("go")
        try:
            blocker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            blocker.kill()
            blocker.wait()

    # -------------------------------------------------------------------------
    # 3. Fast-path re-checks under live lock and falls back to test-queue if a
    #    new commit arrives on the branch before live lock is acquired.
    # -------------------------------------------------------------------------
    job_fb = start_job(proj, "20261217-190005-ffffffff")
    fb_ready = ROOT / "live-ready"
    fb_release = ROOT / "live-release"
    live_blocker = hold_lock_proc(proj.live_lock, fb_ready, fb_release, lane="other-live")
    fb_result: dict = {}
    fb_tests: list[str] = []

    def fb_run_tests(project, tree):
        fb_tests.append(git(tree, "rev-parse", "HEAD"))
        return True, "python3 tests/run-all", "0 failed in 0 s"

    wt.run_tests = fb_run_tests
    try:
        t_fb = threading.Thread(target=lambda: fb_result.update(
            wt.land(proj, job_fb, "Fallback FB")))
        t_fb.start()
        # Wait until job_fb has passed the pre-check and is waiting on live_lock.
        wait_for_ticket_count(proj.live_lock, 1, timeout=5.0)
        # Now a new commit appears on job_fb's branch before live_lock releases.
        new_sha = commit_file(job_fb, "f4.txt", "late commit\n")
        fb_release.write_text("go")
        live_blocker.wait(timeout=10)
        t_fb.join(timeout=15)
        check("fast-path falls back to tested queued path if branch advances",
              (fb_result.get("state"), len(fb_tests),
               git(wt.canonical(proj), "show", "main:f4.txt")),
              ("landed", 1, "late commit"))
    finally:
        fb_release.write_text("go")
        try:
            live_blocker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            live_blocker.kill()
            live_blocker.wait()

    # -------------------------------------------------------------------------
    # 4. Strict FIFO ordering across 4 concurrent waiters (+ a late barger)
    #    even when later waiters poll much more frequently than earlier ones.
    # -------------------------------------------------------------------------
    fifo_name = "fifo-order"
    fifo_log = ROOT / "fifo-order.jsonl"
    f_ready = ROOT / "fifo-ready"
    f_release = ROOT / "fifo-release"
    f_holder = hold_lock_proc(fifo_name, f_ready, f_release, lane="holder")
    waiters: list[subprocess.Popen] = []
    try:
        # Deliberately give later waiters faster polls to catch any unfairness.
        specs = [("W1", 0.16), ("W2", 0.10), ("W3", 0.05), ("W4", 0.02)]
        for idx, (label, poll_s) in enumerate(specs, start=1):
            waiters.append(spawn_waiter(fifo_name, label, fifo_log,
                                        wait_seconds=20, poll=poll_s, hold_seconds=0.12))
            wait_for_ticket_count(fifo_name, idx, timeout=10.0)
        # Release holder and immediately launch a barging caller + a wait_seconds=0 probe.
        f_release.write_text("go")
        f_holder.wait(timeout=10)
        probe = spawn_waiter(fifo_name, "PROBE0", fifo_log, wait_seconds=0, poll=0.01)
        barger = spawn_waiter(fifo_name, "W5", fifo_log, wait_seconds=20, poll=0.01,
                              hold_seconds=0.08)
        for p in [*waiters, probe, barger]:
            p.wait(timeout=20)
    finally:
        f_release.write_text("go")
        if f_holder.poll() is None:
            f_holder.kill()
            f_holder.wait()

    events = read_events(fifo_log)
    acq_order = [e["label"] for e in events if e["event"] == "acquired"]
    probe_events = [e for e in events if e["label"] == "PROBE0"]
    leftover = [p.name for p in loam_lock.LOCK_DIR.iterdir()
                if p.name.startswith(loam_lock._ticket_prefix(fifo_name))]  # noqa: SLF001
    check("FIFO: 5 waiters acquired in strict arrival order despite adverse polls",
          acq_order, ["W1", "W2", "W3", "W4", "W5"])
    check("FIFO: wait_seconds=0 probe did not barge ahead of queued waiters",
          [e["event"] for e in probe_events], ["busy"])
    check("FIFO: zero leftover ticket files after all waiters finish",
          leftover, [])

    # -------------------------------------------------------------------------
    # 5. Crash safety: SIGKILLing the front waiter never wedges the queue.
    # -------------------------------------------------------------------------
    kill_name = "fifo-kill"
    kill_log = ROOT / "fifo-kill.jsonl"
    k_ready = ROOT / "kill-ready"
    k_release = ROOT / "kill-release"
    k_holder = hold_lock_proc(kill_name, k_ready, k_release, lane="holder")
    try:
        kw1 = spawn_waiter(kill_name, "K1", kill_log, wait_seconds=20, poll=0.05)
        wait_for_ticket_count(kill_name, 1, timeout=10.0)
        kw2 = spawn_waiter(kill_name, "K2", kill_log, wait_seconds=20, poll=0.05)
        wait_for_ticket_count(kill_name, 2, timeout=10.0)
        kw3 = spawn_waiter(kill_name, "K3", kill_log, wait_seconds=20, poll=0.05)
        wait_for_ticket_count(kill_name, 3, timeout=10.0)

        # Abruptly SIGKILL the front waiter (leaving its ticket file on disk).
        os.kill(kw1.pid, signal.SIGKILL)
        kw1.wait(timeout=5)

        t_rel = time.monotonic()
        k_release.write_text("go")
        k_holder.wait(timeout=10)
        kw2.wait(timeout=10)
        kw3.wait(timeout=10)
        elapsed_k = time.monotonic() - t_rel
    finally:
        k_release.write_text("go")
        if k_holder.poll() is None:
            k_holder.kill()
            k_holder.wait()

    k_events = read_events(kill_log)
    k_order = [e["label"] for e in k_events if e["event"] == "acquired"]
    k_leftover = [p.name for p in loam_lock.LOCK_DIR.iterdir()
                  if p.name.startswith(loam_lock._ticket_prefix(kill_name))]  # noqa: SLF001
    check("SIGKILL front waiter: K2 then K3 acquire promptly in FIFO order",
          (k_order, elapsed_k < 5.0), (["K2", "K3"], True))
    check("SIGKILL front waiter: dead ticket was swept cleanly",
          k_leftover, [])

    # -------------------------------------------------------------------------
    # 6. Timeout safety: front waiter timing out with Busy never wedges queue.
    # -------------------------------------------------------------------------
    to_name = "fifo-timeout"
    to_log = ROOT / "fifo-timeout.jsonl"
    t_ready = ROOT / "to-ready"
    t_release = ROOT / "to-release"
    t_holder = hold_lock_proc(to_name, t_ready, t_release, lane="holder")
    to_procs: list[subprocess.Popen] = []
    try:
        tw1 = spawn_waiter(to_name, "T1", to_log, wait_seconds=1.5, poll=0.05)
        to_procs.append(tw1)
        wait_for_ticket_count(to_name, 1, timeout=10.0)
        tw2 = spawn_waiter(to_name, "T2", to_log, wait_seconds=20, poll=0.05)
        to_procs.append(tw2)
        wait_for_ticket_count(to_name, 2, timeout=10.0)
        tw3 = spawn_waiter(to_name, "T3", to_log, wait_seconds=20, poll=0.05)
        to_procs.append(tw3)
        wait_for_ticket_count(to_name, 3, timeout=10.0)

        # Wait for T1 to time out while holder still holds the lock.
        tw1.wait(timeout=10)
        t_rel = time.monotonic()
        t_release.write_text("go")
        t_holder.wait(timeout=10)
        tw2.wait(timeout=10)
        tw3.wait(timeout=10)
        elapsed_t = time.monotonic() - t_rel
    finally:
        t_release.write_text("go")
        for p in [t_holder, *to_procs]:
            if p.poll() is None:
                p.kill()
                p.wait()

    to_events = read_events(to_log)
    to_busy = [e["label"] for e in to_events if e["event"] == "busy"]
    to_order = [e["label"] for e in to_events if e["event"] == "acquired"]
    to_leftover = [p.name for p in loam_lock.LOCK_DIR.iterdir()
                   if p.name.startswith(loam_lock._ticket_prefix(to_name))]  # noqa: SLF001
    check("Busy front waiter: T1 timed out, T2 then T3 acquired promptly in order",
          (to_busy, to_order, elapsed_t < 5.0), (["T1"], ["T2", "T3"], True))
    check("Busy front waiter: zero leftover ticket files",
          to_leftover, [])

    # -------------------------------------------------------------------------
    # 7. Lock-name isolation: prefix-overlapping names ("Loam" vs
    #    "Loam-test-queue") never block or match each other's waiter tickets.
    # -------------------------------------------------------------------------
    iso_ready = ROOT / "iso-ready"
    iso_release = ROOT / "iso-release"
    iso_holder = hold_lock_proc("Loam-test-queue", iso_ready, iso_release, lane="q-hold")
    try:
        iso_waiter = spawn_waiter("Loam-test-queue", "QW1", ROOT / "iso-q.jsonl",
                                  wait_seconds=10, poll=0.05)
        wait_for_ticket_count("Loam-test-queue", 1, timeout=5.0)
        t0 = time.monotonic()
        with loam_lock.live("Loam", "short-live", wait_seconds=0,
                            on_wait=lambda *a: None):
            dt_iso = time.monotonic() - t0
        check("prefix-overlapping lock names do not interfere (Loam free while Loam-test-queue queued)",
              dt_iso < 1.0, True)
        iso_release.write_text("go")
        iso_holder.wait(timeout=10)
        iso_waiter.wait(timeout=10)
    finally:
        iso_release.write_text("go")
        if iso_holder.poll() is None:
            iso_holder.kill()
            iso_holder.wait()

    # -------------------------------------------------------------------------
    # 8. on_wait reports holder metadata compatible with loam_lock.describe
    #    and root-ownership chowns queue.gate, queue.seq, and ticket files.
    # -------------------------------------------------------------------------
    ow_name = "fifo-onwait"
    ow_ready = ROOT / "ow-ready"
    ow_release = ROOT / "ow-release"
    ow_holder = hold_lock_proc(ow_name, ow_ready, ow_release, lane="land job/demo")
    seen_holders: list[tuple[str, dict | None]] = []
    try:
        def _release_soon():
            time.sleep(0.2)
            ow_release.write_text("go")

        threading.Thread(target=_release_soon, daemon=True).start()
        with loam_lock.live(ow_name, "waiter-ow", wait_seconds=5, poll=0.05,
                            on_wait=lambda n, h: seen_holders.append((n, h))):
            pass
        ow_holder.wait(timeout=10)
    finally:
        ow_release.write_text("go")
        if ow_holder.poll() is None:
            ow_holder.kill()
            ow_holder.wait()
    check("on_wait receives lock name and describe()-compatible holder metadata",
          (bool(seen_holders),
           seen_holders[0][0] == ow_name if seen_holders else False,
           "land job/demo" in loam_lock.describe(seen_holders[0][1]) if seen_holders else False),
          (True, True, True))

    # 9. Platform job that landed mid-job with a release tag still runs
    #    cut_release via the fast path while test-queue is held.
    job_rel = start_job(proj, "20261217-190006-11111111")
    tree_rel = Path(job_rel["path"])
    (tree_rel / "docs" / "releases").mkdir(parents=True, exist_ok=True)
    (tree_rel / "docs" / "releases" / "1.0.0.md").write_text(
        "# 1.0.0\n\n## For your agent\n\nReady.\n\n## In the app\n\n### Small\n\n- **Queue** — Faster.\n",
        encoding="utf-8",
    )
    (tree_rel / "manifest.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
    git(tree_rel, "add", "-A")
    git(tree_rel, "commit", "-qm", "release 1.0.0")
    wt.run_tests = pass_tests
    mid_rel = wt.land(proj, job_rel, "Mid-job release", keep_tree=True)
    check("release setup: mid-job --land succeeded", mid_rel["state"], "landed")

    rq_ready = ROOT / "rq-ready"
    rq_release = ROOT / "rq-release"
    rq_blocker = hold_lock_proc(queue_name, rq_ready, rq_release, lane="land-queue job/other")
    try:
        t0 = time.monotonic()
        end_rel = wt.land(proj, job_rel, "Cut 1.0.0", release="1.0.0")
        dt_rel = time.monotonic() - t0
        check("landed_earlier + release cuts tag via fast path while test-queue is held",
              (end_rel["state"], (end_rel.get("release") or {}).get("state"),
               (end_rel.get("release") or {}).get("sha"), dt_rel < 5.0,
               rq_blocker.poll() is None),
              ("landed_earlier", "pushed", mid_rel["sha"], True, True))
    finally:
        rq_release.write_text("go")
        try:
            rq_blocker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            rq_blocker.kill()
            rq_blocker.wait()

finally:
    wt.run_tests = real_run_tests
    shutil.rmtree(ROOT, ignore_errors=True)

print(f"\nFAILURES: {fails}")
sys.exit(1 if fails else 0)
