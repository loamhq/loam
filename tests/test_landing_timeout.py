#!/usr/bin/env python3
"""Verify landing test-timeout capture, process-group cleanup, queued retry,
no bogus auto-continuation on timeout, and tests/run-all SIGTERM reporting.

Run: python3 tests/run-all test_landing_timeout.py
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
ROOT = Path(tempfile.mkdtemp(prefix="loam-land-timeout-test-"))
os.environ["LOAM_LOCK_DIR"] = str(ROOT / "locks")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_worktree as wt  # noqa: E402

wt.WORKTREES = ROOT / "worktrees"
loam_lock.LOCK_DIR = ROOT / "locks"
os.environ.pop(loam_lock.LIVE_HELD_VAR, None)

LAUNCHER = str(AGENTS / "bin" / "engineer-job")
_loader = importlib.machinery.SourceFileLoader("engineer_job_timeout_test", LAUNCHER)
_spec = importlib.util.spec_from_loader("engineer_job_timeout_test", _loader)
job_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(job_mod)

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:68} {got!r}"[:240]
          + ("" if ok else f"\n      wanted {want!r}"))


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True, text=True, check=True).stdout.strip()


def make_project(name: str, test_command: str) -> eng.Project:
    origin = ROOT / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = ROOT / f"{name}-seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    (seed / "f1.txt").write_text("one\n", encoding="utf-8")
    (seed / "f2.txt").write_text("two\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "start")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    checkout = ROOT / name
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    git(checkout, "config", "user.name", f"{name} engineer")
    git(checkout, "config", "user.email", f"engineer+{name}@noreply.local")
    record = {"name": name, "checkout": str(checkout), "test_command": test_command}
    return eng.Project(name, checkout, ROOT / f"{name}-jobs", platform=False,
                       record=record)


def start(project: eng.Project, job_id: str) -> dict:
    job_dir = project.jobs / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return wt.setup(project, job_id, job_dir, None)


def commit(record: dict, path: str, text: str) -> str:
    tree = Path(record["path"])
    (tree / path).write_text(text, encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", f"edit {path}")
    return git(tree, "rev-parse", "HEAD")


def lock_free(lock_name: str) -> bool:
    probe = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import loam_lock\n"
         "try:\n"
         "    with loam_lock.live(sys.argv[2], 'probe', wait_seconds=0, "
         "on_wait=lambda *a: None):\n"
         "        print('free')\n"
         "except loam_lock.Busy:\n"
         "    print('held')",
         str(AGENTS / "lib"), lock_name],
        capture_output=True, text=True, check=False,
        env={k: v for k, v in os.environ.items() if k != loam_lock.LIVE_HELD_VAR})
    return probe.stdout.strip() == "free"


real_run_tests = wt.run_tests
real_timeout = wt.TEST_TIMEOUT
real_grace = wt.TEST_TERM_GRACE

try:
    # -- 1. run_tests timeout: captures partial output, reaps CPU, kills pgid --
    grandchild_pid_file = ROOT / "grandchild.pid"
    slow_script = ROOT / "slow_suite.py"
    slow_script.write_text(
        "import os, signal, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(grandchild_pid_file)!r}, 'w').write(str(child.pid))\n"
        "def on_term(_s, _f):\n"
        "    print('ACTIVE_ON_TERM: test_fake_slow.py', flush=True)\n"
        "    child.kill()\n"
        "    child.wait()\n"
        "    sys.exit(124)\n"
        "signal.signal(signal.SIGTERM, on_term)\n"
        "print('PARTIAL_LINE_BEFORE_TIMEOUT', flush=True)\n"
        "t0 = time.monotonic()\n"
        "x = 0\n"
        "while time.monotonic() - t0 < 30:\n"
        "    x += 1\n",
        encoding="utf-8",
    )
    proj_t = make_project("timeout_pgid", f"{sys.executable} {slow_script}")
    rec_t = start(proj_t, "20261202-160001-aaaaaaaa")
    wt.TEST_TIMEOUT = 2
    wt.TEST_TERM_GRACE = 3
    try:
        timing_res: dict = {}
        with wt.timed(timing_res, "branch_tests"):
            passed, cmd, out = wt.run_tests(proj_t, Path(rec_t["path"]))
    finally:
        wt.TEST_TIMEOUT = real_timeout
        wt.TEST_TERM_GRACE = real_grace

    time.sleep(0.1)
    gc_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())
    check("run_tests timeout returns False and is_test_timeout",
          (passed, wt.is_test_timeout(out)), (False, True))
    check("run_tests timeout keeps partial output (no bytes->str drop)",
          "PARTIAL_LINE_BEFORE_TIMEOUT" in out, True)
    check("run_tests timeout gives runner SIGTERM grace to report active test",
          "ACTIVE_ON_TERM: test_fake_slow.py" in out, True)
    check("run_tests timeout ends with timeout marker",
          "(timed out after 2 s with no output)" in out, True)
    check("run_tests timeout leaves no orphaned grandchild process",
          pid_alive(gc_pid), False)
    check("run_tests timeout reaps child CPU into RUSAGE_CHILDREN (> 0.2 s)",
          timing_res["timing"]["branch_tests"]["cpu_s"] > 0.2, True)

    # -- 1b. run_tests does NOT kill a suite that is actively making progress --
    prog_script = ROOT / "progressing_suite.py"
    prog_script.write_text(
        "import time\n"
        "for i in range(6):\n"
        "    print(f'ok   step_{i}.py (0 s)', flush=True)\n"
        "    time.sleep(0.5)\n"
        "print('0 failed in 3 s', flush=True)\n",
        encoding="utf-8",
    )
    proj_p = make_project("progress_ok", f"{sys.executable} {prog_script}")
    rec_p = start(proj_p, "20261202-160006-11111111")
    wt.TEST_TIMEOUT = 2
    try:
        p_ok, _p_cmd, p_out = wt.run_tests(proj_p, Path(rec_p["path"]))
    finally:
        wt.TEST_TIMEOUT = real_timeout
    check("run_tests lets an actively progressing suite finish past idle timeout",
          (p_ok, "0 failed in 3 s" in p_out), (True, True))

    # -- 2. tests/run-all: SIGTERM & PER_TEST_TIMEOUT name running test + tail -
    mini = ROOT / "mini_repo"
    (mini / "tests").mkdir(parents=True)
    os.symlink(AGENTS / "lib", mini / "lib")
    os.symlink(AGENTS / "tests" / "offline", mini / "tests" / "offline")
    shutil.copy2(AGENTS / "tests" / "run-all", mini / "tests" / "run-all")

    hang_gc_file = ROOT / "runall_gc.pid"
    (mini / "tests" / "test_hang_demo.py").write_text(
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(hang_gc_file)!r}, 'w').write(str(p.pid))\n"
        "print('PASS  step before hang', flush=True)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )

    # 2a. Outer SIGTERM to tests/run-all
    out_term_log = ROOT / "runall_term.log"
    with open(out_term_log, "wb") as fh:
        p_all = subprocess.Popen(
            [sys.executable, str(mini / "tests" / "run-all"), "--jobs", "1", "test_hang_demo.py"],
            cwd=mini, stdout=fh, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + 10
        while not hang_gc_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        p_all.send_signal(signal.SIGTERM)
        rc_term = p_all.wait(timeout=10)
    term_text = out_term_log.read_text(encoding="utf-8", errors="replace")
    gc_term_pid = int(hang_gc_file.read_text(encoding="utf-8").strip())
    time.sleep(0.1)
    check("run-all SIGTERM exits 124 and names running test file",
          (rc_term, "--- interrupted while running: test_hang_demo.py" in term_text),
          (124, True))
    check("run-all SIGTERM includes partial output tail of running test",
          "PASS  step before hang" in term_text, True)
    check("run-all SIGTERM kills child test process group (no orphan)",
          pid_alive(gc_term_pid), False)

    # 2b. Inner PER_TEST_TIMEOUT in tests/run-all
    hang_gc_file.unlink(missing_ok=True)
    res_per = subprocess.run(
        [sys.executable, str(mini / "tests" / "run-all"), "--jobs", "1", "test_hang_demo.py"],
        cwd=mini, capture_output=True, text=True, timeout=20,
        env={**os.environ, "LOAM_PER_TEST_TIMEOUT": "2"})
    per_text = res_per.stdout + res_per.stderr
    gc_per_pid = int(hang_gc_file.read_text(encoding="utf-8").strip())
    time.sleep(0.1)
    check("run-all PER_TEST_TIMEOUT exits 1 and names timed-out test",
          (res_per.returncode, "--- test_hang_demo.py (exit timeout) ---" in per_text),
          (1, True))
    check("run-all PER_TEST_TIMEOUT keeps partial output (no bytes->str drop)",
          "PASS  step before hang" in per_text and "(timed out after 2 s)" in per_text, True)
    check("run-all PER_TEST_TIMEOUT kills grandchild process",
          pid_alive(gc_per_pid), False)

    # 2c. Progressing test inside tests/run-all finishes past PER_TEST_TIMEOUT idle window
    (mini / "tests" / "test_prog_demo.py").write_text(
        "import time\n"
        "for i in range(6):\n"
        "    print(f'PASS  progress {i}', flush=True)\n"
        "    time.sleep(0.5)\n"
        "print('OK', flush=True)\n",
        encoding="utf-8",
    )
    res_prog = subprocess.run(
        [sys.executable, str(mini / "tests" / "run-all"), "--jobs", "1", "test_prog_demo.py"],
        cwd=mini, capture_output=True, text=True, timeout=20,
        env={**os.environ, "LOAM_PER_TEST_TIMEOUT": "2"})
    check("run-all lets an actively progressing test finish past idle timeout",
          (res_prog.returncode, "ok   test_prog_demo.py" in res_prog.stdout),
          (0, True))

    # -- 3. Landing retries once serialized on outside timeout, then lands -----
    proj_retry = make_project("retry_lands", "true")
    rec_r = start(proj_retry, "20261202-160002-bbbbbbbb")
    commit(rec_r, "f1.txt", "changed\n")
    calls: list[tuple[bool, bool]] = []

    def timeout_then_pass(project, tree):
        calls.append((
            lock_free(project.live_lock),
            lock_free(project.live_lock + wt.RETRY_LOCK_SUFFIX),
        ))
        if len(calls) == 1:
            return False, "python3 tests/run-all", (
                "--- interrupted while running: test_slow.py (890 s) ---\n"
                "(timed out after 900 s)")
        return True, "python3 tests/run-all", "0 failed in 1 s"

    wt.run_tests = timeout_then_pass
    try:
        res_r = wt.land(proj_retry, rec_r, "Retry after timeout")
    finally:
        wt.run_tests = real_run_tests

    check("timeout outside lock triggers 1 queued retry and lands",
          (res_r["state"], res_r.get("timeout_retries"), len(calls)),
          ("landed", 1, 2))
    check("retry holds retry lock while keeping live lock free",
          calls, [(True, True), (True, False)])
    check("timing_cell reports timeout retries",
          "timeout retries 1" in wt.timing_cell(res_r), True)

    # -- 4. Persistent timeout stops as test_timeout, no auto-continuation -----
    proj_stuck = make_project("retry_stuck", "true")
    rec_s = start(proj_stuck, "20261202-160003-cccccccc")
    commit(rec_s, "f1.txt", "still stuck\n")
    before_s = git(proj_stuck.root, "rev-parse", "main")
    stuck_calls = 0

    def always_timeout(project, tree):
        global stuck_calls
        stuck_calls += 1
        return False, "python3 tests/run-all", (
            "--- interrupted while running: test_hang.py (899 s) ---\n"
            "PASS  earlier check\n(timed out after 900 s)")

    wt.run_tests = always_timeout
    try:
        res_s = wt.land(proj_stuck, rec_s, "Stuck test")
    finally:
        wt.run_tests = real_run_tests

    sec_s = wt.receipt_section(proj_stuck, "20261202-160003-cccccccc", res_s)
    meta = {"title": "Stuck test", "briefed_by": "otto",
            "involvement": "go and do it", "max_minutes": 15,
            "auto_continuation": 0}
    dispatched = job_mod.plan_dispatch(proj_stuck, "20261202-160003-cccccccc", meta, res_s)
    check("persistent timeout stops with reason=test_timeout after 1 retry",
          (res_s["state"], res_s["reason"], res_s.get("timeout_retries"),
           stuck_calls, git(proj_stuck.root, "rev-parse", "main")),
          ("not_landed", "test_timeout", 1, 2, before_s))
    check("persistent timeout receipt names running test and says Timed-out run",
          ("Timed-out run of `python3 tests/run-all`" in sec_s
           and "test_hang.py (899 s)" in sec_s
           and "No automatic continuation is dispatched" in sec_s), True)
    check("persistent timeout does NOT auto-dispatch a continuation",
          dispatched, None)

    # -- 5. Real merge failure preserved if follow-up branch check times out ---
    proj_mix = make_project("merge_fail_branch_to", "true")
    a = start(proj_mix, "20261202-160004-dddddddd")
    b = start(proj_mix, "20261202-160005-eeeeeeee")
    commit(b, "f2.txt", "b moves main\n")
    wt.land(proj_mix, b, "Land b")
    commit(a, "f1.txt", "a breaks merge\n")
    mix_calls = 0

    def merge_fails_branch_times_out(project, tree):
        global mix_calls
        mix_calls += 1
        if mix_calls == 1:
            return False, "python3 tests/run-all", "--- test_real_bug.py (exit 1) ---\nFAIL real assertion"
        return False, "python3 tests/run-all", "--- interrupted while running: test_other.py ---\n(timed out after 900 s)"

    wt.run_tests = merge_fails_branch_times_out
    try:
        res_m = wt.land(proj_mix, a, "Land a")
    finally:
        wt.run_tests = real_run_tests

    sec_m = wt.receipt_section(proj_mix, "20261202-160004-dddddddd", res_m)
    check("real merge failure is not hidden by a branch-check timeout",
          (res_m["state"], res_m["reason"], res_m.get("branch_check_timed_out"),
           "test_real_bug.py" in (res_m.get("test") or {}).get("tail", "")),
          ("not_landed", "merged_tests", True, True))
    check("receipt preserves real merge failure and notes branch-check timeout",
          ("test_real_bug.py" in sec_m and "follow-up check of the branch alone timed out" in sec_m),
          True)

    # -- 6. Regression: drain_notify_tasks pattern never spins on done tasks ---
    async def check_drain_no_spin() -> int:
        loop = asyncio.get_running_loop()
        tasks: set[asyncio.Task] = set()

        async def fast():
            return 1

        t = loop.create_task(fast())
        tasks.add(t)
        t.add_done_callback(tasks.discard)
        iters = 0

        async def _drain():
            nonlocal iters
            while True:
                iters += 1
                pending = [x for x in list(tasks) if not x.done()]
                if not pending:
                    await asyncio.sleep(0)
                    if not [x for x in list(tasks) if not x.done()]:
                        break
                    continue
                await asyncio.gather(*pending, return_exceptions=True)
                await asyncio.sleep(0)

        await asyncio.wait_for(loop.create_task(_drain()), timeout=2.0)
        return iters

    drain_iters = asyncio.run(check_drain_no_spin())
    check("fixed drain_notify_tasks exits cleanly without spinning",
          drain_iters <= 3, True)

    # -- 7. Platform landings queue on <live_lock>-test-queue, live lock free --
    import json
    proj_q_base = make_project("plat_queue", "true")
    (proj_q_base.root / "engineer").mkdir(exist_ok=True)
    proj_q = eng.Project(proj_q_base.name, proj_q_base.root / "engineer",
                         proj_q_base.jobs, platform=True, record=proj_q_base.record)
    qa = start(proj_q, "20261202-160007-22222222")
    qb = start(proj_q, "20261202-160008-33333333")
    commit(qa, "f1.txt", "qa change\n")
    commit(qb, "f2.txt", "qb change\n")
    q_helper = ROOT / "land_plat.py"
    q_helper.write_text(f"""
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, {str(AGENTS / "lib")!r})
import loam_engineer as eng, loam_lock, loam_worktree as wt
wt.WORKTREES = Path({str(wt.WORKTREES)!r})
loam_lock.LOCK_DIR = Path({str(loam_lock.LOCK_DIR)!r})
spec = json.loads(Path(sys.argv[1]).read_text())
proj = eng.Project(spec["name"], Path(spec["root"]), Path(spec["jobs"]),
                   platform=True, record=spec["project"])
spans = []
live_free = []
def fake_tests(project, tree):
    t0 = time.time()
    probe = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import loam_lock\\n"
         "try:\\n"
         "    with loam_lock.live(sys.argv[2], 'p', wait_seconds=0, on_wait=lambda *a: None):\\n"
         "        print('free')\\n"
         "except loam_lock.Busy:\\n"
         "    print('held')\\n",
         {str(AGENTS / "lib")!r}, project.live_lock],
        capture_output=True, text=True, check=False)
    live_free.append(probe.stdout.strip() == "free")
    time.sleep(1.5)
    spans.append([t0, time.time()])
    return True, "python3 tests/run-all", "0 failed in 1 s"
wt.run_tests = fake_tests
res = wt.land(proj, spec["record"], "Land " + spec["record"]["job"])
Path(sys.argv[2]).write_text(json.dumps({{"result": res, "spans": spans,
    "live_free": live_free}}, default=str))
""", encoding="utf-8")
    q_procs, q_outs = [], []
    for idx, rec in enumerate((qa, qb)):
        sp = ROOT / f"qspec{idx}.json"
        sp.write_text(json.dumps({
            "name": proj_q.name, "root": str(proj_q.root),
            "jobs": str(proj_q.jobs), "project": proj_q.record, "record": rec,
        }), encoding="utf-8")
        out_f = ROOT / f"qout{idx}.json"
        q_outs.append(out_f)
        env = {k: v for k, v in os.environ.items() if k != loam_lock.LIVE_HELD_VAR}
        q_procs.append(subprocess.Popen([sys.executable, str(q_helper), str(sp), str(out_f)], env=env))
    for p in q_procs:
        p.wait(timeout=30)
    q_got = [json.loads(o.read_text(encoding="utf-8")) for o in q_outs]
    q_first, q_second = sorted(q_got, key=lambda g: g["spans"][0][0])
    check("platform landings both land with zero re-tests",
          ([g["result"]["state"] for g in q_got], [g["result"]["retests"] for g in q_got]),
          (["landed", "landed"], [0, 0]))
    check("platform landings serialize test runs (zero overlap)",
          q_first["spans"][0][1] <= q_second["spans"][0][0] + 0.2, True)
    check("platform landings keep live_lock free during tests",
          (q_first["live_free"], q_second["live_free"]), ([True], [True]))
    check("second platform landing records queue_wait in timing_cell",
          "queue wait" in wt.timing_cell(q_second["result"]), True)

finally:
    wt.run_tests = real_run_tests
    wt.TEST_TIMEOUT = real_timeout
    wt.TEST_TERM_GRACE = real_grace
    shutil.rmtree(ROOT, ignore_errors=True)

print(f"\nFAILURES: {fails}")
sys.exit(1 if fails else 0)
