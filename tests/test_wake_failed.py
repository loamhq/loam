"""Exercise wake and its failure reporter against a temporary vault. A failure report must reflect the actual process outcome."""

import json, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
AGENT = "wakefailedselftest"
# Use the same runtime state and log layout as the wake launcher.
sys.path.insert(0, str(AGENTS / "lib"))
import loam_config as lc  # noqa: E402
STATE = lc.STATE / "wake" / f"{AGENT}.running"
LOG = lc.LOGS / f"wake-{AGENT}.jsonl"
# Put the schedule fire log in the fixture's schedule state directory.
os.environ["LOAM_SCHEDULE_STATE"] = tempfile.mkdtemp(prefix="loam-wake-failed-sched-")

attention = Path(os.environ["LOAM_SCHEDULE_STATE"]) / "attention"
os.environ["LOAM_ATTENTION_DIR"] = str(attention)
os.environ["LOAM_RESULTS_KICK"] = "0"
fails = 0


def check(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


def read_log():
    return [json.loads(l) for l in LOG.read_text().splitlines() if l.strip()] if LOG.exists() else []


def note_bullets(vault):
    note = vault / "00_INBOX" / "from-agents" / "loam-wake-failures.md"
    if not note.exists():
        return []
    return [l for l in note.read_text().splitlines() if l.startswith("- `")]


def make_project(tmp):
    """A minimal agent with no cron file."""
    proj, vault = tmp / "proj", tmp / "vault"
    proj.mkdir(); (vault / "00_INBOX" / "from-agents").mkdir(parents=True)
    (proj / "agent.json").write_text(json.dumps({
        "name": AGENT, "display": "Test", "emoji": "x",
        "workspace": str(proj), "vault": str(vault),
        "wake_schedule": "23:59", "wake_timezone": "America/Los_Angeles",
    }))
    return proj, vault


def cleanup():
    STATE.unlink(missing_ok=True)
    LOG.unlink(missing_ok=True)


cleanup()
try:
    # --- 1. wrapper records its own failure, then wake-failed stays silent ---
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj, vault = make_project(tmp)
        r = subprocess.run([str(AGENTS / "bin" / "wake"), str(proj), "--cron", "missing"],
                           capture_output=True, text=True)
        check("bin/wake refuses at preflight (exit 3)", r.returncode == 3, f"exit={r.returncode}")
        check("wrapper wrote one log line", len(read_log()) == 1, str(read_log()))
        check("wrapper wrote one vault bullet", len(note_bullets(vault)) == 1)
        check("finally cleared the run marker", not STATE.exists(),
              "marker survived a recorded failure; wake-failed would double-report")

        r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                           capture_output=True, text=True)
        check("wake-failed exits 0 with no marker", r.returncode == 0, r.stderr[:120])
        check("wake-failed added NO second log line", len(read_log()) == 1, str(read_log()))
        check("wake-failed added NO second bullet", len(note_bullets(vault)) == 1)
    cleanup()

    # --- 2. wrapper dies mid-run: the marker survives and is reported ---
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj, vault = make_project(tmp)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({
            "ts": "2026-08-30T10:00:11Z", "pid": 3827846, "vault": str(vault)}))

        r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                           capture_output=True, text=True)
        check("wake-failed exits 0", r.returncode == 0, r.stderr[:120])
        log = read_log()
        check("recorded one died_mid_run entry",
              len(log) == 1 and log[0].get("stage") == "died_mid_run", str(log))
        check("kept the dead run's own start time",
              log and log[0].get("ts") == "2026-08-30T10:00:11Z", str(log))
        check("reached the vault the dead run was using", len(note_bullets(vault)) == 1)
        facts = [json.loads(p.read_text())["fact"] for p in attention.glob("2*.json")]
        check("the attention run receives both the refused and killed wake",
              any("preflight" in fact for fact in facts) and any("died_mid_run" in fact for fact in facts))
        check("consumed the marker", not STATE.exists(),
              "a surviving marker makes the next failure look unrecorded too")
    cleanup()

    # --- 3. the clear lives only in the finally ---
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj, vault = make_project(tmp)
        probe = tmp / "probe.py"
        probe.write_text(
            "import importlib.machinery, importlib.util, os, sys\n"
            "l = importlib.machinery.SourceFileLoader('wake', %r)\n"
            "sp = importlib.util.spec_from_loader('wake', l)\n"
            "m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n"
            "def killed(*a, **k):\n"
            "    assert (m.STATE_DIR / (%r + '.running')).exists(), 'no marker in flight'\n"
            "    os._exit(137)\n"
            "m.run = killed\n"
            "sys.argv = ['wake', %r]\n"
            "m.main()\n" % (str(AGENTS / "bin" / "wake"), AGENT, str(proj))
        )
        r = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True)
        check("marker exists while the run is in flight", r.returncode == 137,
              f"exit={r.returncode} {r.stderr.strip()[:140]}")
        check("an exit that skips finally leaves the marker", STATE.exists(),
              "the clear is reachable from somewhere other than the finally; "
              "a killed wake would report as already handled")

        # And the ordinary error path must still clear it -- otherwise case 1
        # passes for the wrong reason and every handled failure double-reports.
        STATE.unlink(missing_ok=True)
        probe.write_text(
            "import importlib.machinery, importlib.util, sys\n"
            "l = importlib.machinery.SourceFileLoader('wake', %r)\n"
            "sp = importlib.util.spec_from_loader('wake', l)\n"
            "m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n"
            "def boom(*a, **k):\n"
            "    raise RuntimeError('unhandled')\n"
            "m.run = boom\n"
            "sys.argv = ['wake', %r]\n"
            "try:\n"
            "    m.main()\n"
            "except RuntimeError:\n"
            "    pass\n" % (str(AGENTS / "bin" / "wake"), str(proj))
        )
        r = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True)
        check("an unhandled exception still clears the marker", not STATE.exists(),
              r.stderr.strip()[:140])
    cleanup()

    # --- 4. non-reflection lanes never write a reflection fire (Issue 49) ---
    sched_events = Path(os.environ["LOAM_SCHEDULE_STATE"]) / "events.jsonl"

    def read_events():
        return ([json.loads(l) for l in sched_events.read_text().splitlines() if l.strip()]
                if sched_events.exists() else [])

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj, vault = make_project(tmp)

        # 4a. Attention delivery killed mid-run stays on lane/record "attention",
        # never written as a failed Reflection.
        sched_events.unlink(missing_ok=True)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({
            "ts": "2026-12-23T10:00:00Z", "pid": 999999,
            "vault": str(vault), "lane": "attention"}))
        r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                           capture_output=True, text=True)
        log = read_log()
        evs = read_events()
        check("attention death exits 0 and logs on lane attention",
              r.returncode == 0 and len(log) == 1 and log[0].get("lane") == "attention",
              f"rc={r.returncode} log={log}")
        check("attention death records fire on attention, never reflection",
              len(evs) == 1 and evs[0].get("kind") == "fire"
              and evs[0].get("record") == "attention"
              and evs[0].get("lane") == "attention"
              and evs[0].get("outcome") == "killed",
              str(evs))
        check("attention death reaches the failure log under attention",
              any("attention died mid-run" in b for b in note_bullets(vault)),
              str(note_bullets(vault)))
        cleanup()

        # 4b. Other non-schedule lanes (job:..., conversation, review, result:...)
        # keep their failure in wake-<agent>.jsonl and the failure log, and write
        # no schedule fire event at all.
        for lane in ("job:20261223-000001-deadbeef", "conversation", "review",
                     "result:20261223-000001-deadbeef"):
            sched_events.unlink(missing_ok=True)
            STATE.write_text(json.dumps({
                "ts": "2026-12-23T10:05:00Z", "pid": 999999,
                "vault": str(vault), "lane": lane}))
            r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                               capture_output=True, text=True)
            log = read_log()
            evs = read_events()
            check(f"{lane} death keeps failure on its own lane without writing schedule fire",
                  r.returncode == 0 and len(log) == 1 and log[0].get("lane") == lane
                  and evs == [],
                  f"rc={r.returncode} log={log} evs={evs}")
            cleanup()

        # 4c. Reflection and cron:<name> lanes still write their own schedule fires.
        sched_events.unlink(missing_ok=True)
        STATE.write_text(json.dumps({
            "ts": "2026-12-23T10:10:00Z", "pid": 999999,
            "vault": str(vault), "lane": "reflection"}))
        r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                           capture_output=True, text=True)
        evs = read_events()
        check("reflection death still writes a reflection fire",
              r.returncode == 0 and len(evs) == 1
              and evs[0].get("record") == "reflection"
              and evs[0].get("lane") == "reflection"
              and evs[0].get("outcome") == "killed",
              str(evs))
        cleanup()

        sched_events.unlink(missing_ok=True)
        STATE.write_text(json.dumps({
            "ts": "2026-12-23T10:15:00Z", "pid": 999999,
            "vault": str(vault), "lane": "cron:digest"}))
        r = subprocess.run([str(AGENTS / "bin" / "wake-failed"), f"loam-wake-{AGENT}"],
                           capture_output=True, text=True)
        evs = read_events()
        check("cron death still writes its cron fire",
              r.returncode == 0 and len(evs) == 1
              and evs[0].get("record") == "digest"
              and evs[0].get("lane") == "cron:digest"
              and evs[0].get("outcome") == "killed",
              str(evs))
        cleanup()
finally:
    cleanup()

print()
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
