#!/usr/bin/env python3
"""Regression test: removing or pausing a running scheduled lane's record must
not unlink its .service unit while the service is in flight.

With systemd's default 90s start timeout (lowered to 3s here in a private user
manager so the test finishes quickly), unlinking a running Type=oneshot
service's unit file before a daemon-reload drops TimeoutStartSec=infinity back
to DefaultTimeoutStartSec and drops OnFailure=loam-wake-failed@%N.service. Any
run past the default timeout is killed immediately with Result=timeout (or
killed once it crosses the threshold), losing work after record_fire() and
leaving a `not-found failed` unit behind.

Tests real systemd user units through PrivateManager:
  1. Long one-off calling record_fire() ends cleanly with exit 0, runs code
     after record_fire(), removes its timer immediately, logs timer removal,
     and the next reconcile sweep removes its .service cleanly.
  2. Long one-off exiting non-zero (exit 4) keeps its real exit status,
     and the post-exit sweep removes its .service and clears failed state
     so no `not-found failed` tombstone remains.
  3. Mid-run self-delete, self-pause, external delete (both before and after
     the default timeout), and owner reflection pause all let the running
     service finish cleanly and clean up its .service on the next sweep.
  4. A running cron whose record is deleted mid-run and then killed with
     SIGKILL still triggers OnFailure=loam-wake-failed@%N.service (which
     reports the real death), and the sweep afterwards leaves no failed unit.
  5. A long-running one-off past ONE_OFF_STALE_AFTER is not marked stale
     while its service is still active.
  6. bin/check-drift ignores an in-flight deferred .service, and flags it
     once the service is idle.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "lib"
sys.path.insert(0, str(LIB))

import loam_config as lc  # noqa: E402
import loam_cron  # noqa: E402
import loam_schedule as ls  # noqa: E402
from private_systemd import PrivateManager, Unavailable  # noqa: E402

OWNER = lc.OWNER_ID
results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(
        f"{'PASS' if ok else 'FAIL'}  {label:60}"
        f"{'  | ' + str(detail) if detail else ''}",
        flush=True,
    )


AGENT = f"zzinflight{os.getpid()}"
TMP = Path(tempfile.mkdtemp(prefix="loam-inflight-test-"))
# Lower DefaultTimeoutStartSec to 3s in the private user manager so runs over
# ~4s exercise the exact same systemd reload-timeout path as >90s runs in prod.
(TMP / "systemd" / "config" / "systemd").mkdir(parents=True, exist_ok=True)
(TMP / "systemd" / "config" / "systemd" / "user.conf").write_text(
    "[Manager]\nDefaultTimeoutStartSec=3s\n", encoding="utf-8"
)

try:
    MANAGER = PrivateManager(TMP / "systemd").start()
except Unavailable as exc:
    print(f"SKIP  {exc}")
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(0)

UNITS = MANAGER.unit_dir
LABS = TMP / "ai-labs"
STATE = TMP / "state"
WAKE_STATE = TMP / "wake"
VAULT = TMP / "vault"
(LABS / AGENT / "crons").mkdir(parents=True)
(VAULT / "99_SYSTEM").mkdir(parents=True)
(LABS / AGENT / "agent.json").write_text(
    json.dumps({"name": AGENT, "display": AGENT.capitalize(), "vault": str(VAULT)}, indent=2) + "\n",
    encoding="utf-8",
)

STUB_LIB = TMP / "lib"
shutil.copytree(LIB, STUB_LIB, ignore=shutil.ignore_patterns("__pycache__"))

ONFAIL_LOG = TMP / "onfailure.log"
(UNITS / "loam-wake-failed@.service").write_text(
    f"[Unit]\nDescription=Test OnFailure handler for %i\n\n"
    f"[Service]\nType=oneshot\n"
    f"ExecStart=/bin/sh -c 'echo \"%i\" >> {ONFAIL_LOG}'\n",
    encoding="utf-8",
)
MANAGER.systemctl("daemon-reload")

STUB = TMP / "wake-stub"
STUB.write_text(
    f"""#!/usr/bin/env python3
import json, os, signal, sys, time
from pathlib import Path

sys.path.insert(0, {str(STUB_LIB)!r})
import loam_cron, loam_schedule as ls

loam_cron.AI_LABS = Path({str(LABS)!r})
loam_cron.UNIT_DIR = Path({str(UNITS)!r})
ls.STATE = Path({str(STATE)!r})
ls.WAKE_STATE = Path({str(WAKE_STATE)!r})
ls.RUNTIME, ls.WRITE_PAGE = True, False

agent = Path(sys.argv[1]).name
cron = sys.argv[3] if len(sys.argv) > 3 and sys.argv[2] == "--cron" else "reflection"
cfg = json.loads((Path({str(TMP)!r}) / f"cfg-{{cron}}.json").read_text(encoding="utf-8"))
marker = Path({str(TMP)!r}) / f"out-{{cron}}.jsonl"

def note(ev, **kw):
    with marker.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"t": round(time.time(), 3), "ev": ev, **kw}}) + "\\n")

def on_term(signum, _frame):
    note("signal", signum=signum)
    sys.exit(128 + signum)

signal.signal(signal.SIGTERM, on_term)
note("start", pid=os.getpid())

mode = cfg["mode"]
if mode == "oneoff_record_fire":
    time.sleep(cfg["sleep"])
    note("before_record_fire")
    ls.record_fire(agent, cron, cfg.get("outcome", "ran"), lane=f"cron:{{cron}}")
    note("after_record_fire")
    time.sleep(0.3)
    note("clean_exit")
    sys.exit(cfg.get("exit_code", 0))
elif mode == "self_delete":
    time.sleep(cfg["sleep_before"])
    note("before_self_delete")
    ls.change(agent, cron, None, actor=agent, lane="cron", reason="done")
    note("after_self_delete")
    time.sleep(cfg["sleep_after"])
    note("clean_exit")
elif mode == "self_pause":
    time.sleep(cfg["sleep_before"])
    note("before_self_pause")
    ls.set_key(agent, cron, "enabled", "false", actor=agent, lane="cron", reason="pause self")
    note("after_self_pause")
    time.sleep(cfg["sleep_after"])
    note("clean_exit")
elif mode == "sleep_only":
    time.sleep(cfg["sleep"])
    note("clean_exit")
""",
    encoding="utf-8",
)
STUB.chmod(0o755)

loam_cron.AI_LABS = LABS
loam_cron.UNIT_DIR = UNITS
loam_cron.WAKE_BIN = STUB
ls.STATE = STATE
ls.WAKE_STATE = WAKE_STATE
ls.RUNTIME, ls.WRITE_PAGE = True, False
SD = ls.Systemd(unit_dir=UNITS)

PT = loam_cron.pt_zone()
NOW = datetime.now(timezone.utc)
FUTURE = NOW + timedelta(days=2)


def props(unit: str) -> dict[str, str]:
    out = MANAGER.systemctl(
        "show",
        "-p",
        "LoadState,ActiveState,SubState,Result,ExecMainCode,ExecMainStatus,TimeoutStartUSec,MainPID",
        unit,
    ).stdout.strip()
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def wait_done(unit: str, timeout: float = 20.0) -> dict[str, str]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = props(unit)
        if p.get("ActiveState") in ("inactive", "failed"):
            return p
        time.sleep(0.2)
    return props(unit)


def wait_active(unit: str, timeout: float = 10.0) -> dict[str, str]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        p = props(unit)
        if p.get("ActiveState") in ls.IN_FLIGHT and p.get("MainPID", "0") != "0":
            return p
        time.sleep(0.1)
    return props(unit)


def notes(cron: str) -> list[str]:
    p = TMP / f"out-{cron}.jsonl"
    if not p.exists():
        return []
    return [json.loads(line)["ev"] for line in p.read_text(encoding="utf-8").splitlines()]


def failed_units() -> str:
    return MANAGER.systemctl("list-units", "--failed", "--no-legend", "--plain").stdout.strip()


def one_off_text(moment: datetime, note: str) -> str:
    return (
        f"---\nat: {moment.astimezone(PT):%Y-%m-%d %H:%M} PT\n"
        f"note: {note}\nenabled: true\n---\nbody\n"
    )


def recurring_text(schedule: str = "daily at 05:00 PT") -> str:
    return f"---\nschedule: {schedule}\nenabled: true\n---\nbody\n"


def load_check_drift():
    loader = importlib.machinery.SourceFileLoader("check_drift_inflight", str(ROOT / "bin" / "check-drift"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.AI_LABS = LABS
    mod.UNIT_DIR = UNITS
    return mod


try:
    default_t = MANAGER.systemctl("show", "-p", "DefaultTimeoutStartUSec", "--value").stdout.strip()
    check("private manager has lowered default start timeout (3s)", default_t == "3s", default_t)

    # 1. Long one-off calling record_fire() past default timeout
    cron = "oneoff-ok"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "oneoff_record_fire", "sleep": 4.2}))
    ls.change(AGENT, cron, one_off_text(FUTURE, "long ok"), actor=AGENT, lane="conversation", reason="t1", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    timer = f"loam-cron-{AGENT}-{cron}.timer"
    SD.start(unit)
    p = wait_done(unit)
    evs = notes(cron)
    rec_head = ls.header_of((LABS / AGENT / "crons" / f"{cron}.md").read_text(encoding="utf-8"))
    timer_removed_events = [
        e for e in ls.events()
        if e.get("kind") == "timer" and e.get("unit") == timer and e.get("action") == "removed"
    ]
    check(
        "one-off >timeout: finishes cleanly after record_fire()",
        p.get("Result") == "success"
        and p.get("ExecMainStatus") == "0"
        and p.get("TimeoutStartUSec") == "infinity"
        and evs == ["start", "before_record_fire", "after_record_fire", "clean_exit"],
        f"props={p} notes={evs}",
    )
    check(
        "  record marked done and timer removed immediately, service held",
        rec_head.get("done", "").endswith(" ran")
        and not (UNITS / timer).exists()
        and (UNITS / unit).exists()
        and len(timer_removed_events) == 1,
        f"done={rec_head.get('done')!r} timer_exists={(UNITS / timer).exists()} svc_exists={(UNITS / unit).exists()}",
    )
    sweep_actions = ls.reconcile([AGENT], systemd=SD)
    check(
        "  post-exit sweep removes .service cleanly with no duplicate timer event",
        not (UNITS / unit).exists()
        and sweep_actions == []
        and failed_units() == ""
        and len([
            e for e in ls.events()
            if e.get("kind") == "timer" and e.get("unit") == timer and e.get("action") == "removed"
        ]) == 1,
        f"svc_exists={(UNITS / unit).exists()} actions={sweep_actions} failed={failed_units()!r}",
    )

    # 2. Long one-off exiting non-zero (real exit status 4, no failed tombstone after sweep)
    cron = "oneoff-fail"
    (TMP / f"cfg-{cron}.json").write_text(
        json.dumps({"mode": "oneoff_record_fire", "sleep": 4.2, "outcome": "failed", "exit_code": 4})
    )
    ls.change(AGENT, cron, one_off_text(FUTURE, "long fail"), actor=AGENT, lane="conversation", reason="t2", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    SD.start(unit)
    p = wait_done(unit)
    time.sleep(0.4)
    check(
        "one-off >timeout exit 4: keeps real exit status (not timeout)",
        p.get("Result") == "exit-code"
        and p.get("ExecMainStatus") == "4"
        and notes(cron) == ["start", "before_record_fire", "after_record_fire", "clean_exit"],
        f"props={p} notes={notes(cron)}",
    )
    ls.reconcile([AGENT], systemd=SD)
    check(
        "  post-exit sweep removes failed .service and clears failed state",
        not (UNITS / unit).exists() and failed_units() == "",
        f"svc_exists={(UNITS / unit).exists()} failed={failed_units()!r}",
    )

    # 3. Self-delete mid-run (>timeout)
    cron = "self-del"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "self_delete", "sleep_before": 4.0, "sleep_after": 0.8}))
    ls.change(AGENT, cron, recurring_text(), actor=AGENT, lane="conversation", reason="t3", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    SD.start(unit)
    p = wait_done(unit)
    ls.reconcile([AGENT], systemd=SD)
    check(
        "self-delete >timeout: run finishes cleanly, sweep removes .service",
        p.get("Result") == "success"
        and notes(cron) == ["start", "before_self_delete", "after_self_delete", "clean_exit"]
        and not (UNITS / unit).exists()
        and failed_units() == "",
        f"props={p} notes={notes(cron)}",
    )

    # 4. Self-pause mid-run (>timeout)
    cron = "self-pause"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "self_pause", "sleep_before": 4.0, "sleep_after": 0.8}))
    ls.change(AGENT, cron, recurring_text(), actor=AGENT, lane="conversation", reason="t4", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    SD.start(unit)
    p = wait_done(unit)
    ls.reconcile([AGENT], systemd=SD)
    check(
        "self-pause >timeout: run finishes cleanly, sweep removes .service",
        p.get("Result") == "success"
        and notes(cron) == ["start", "before_self_pause", "after_self_pause", "clean_exit"]
        and not (UNITS / unit).exists()
        and failed_units() == "",
        f"props={p} notes={notes(cron)}",
    )

    # 5. External delete BEFORE timeout (at ~0.8s), run lasts 4.5s > 3s, plus check-drift check
    cron = "ext-early-del"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "sleep_only", "sleep": 4.5}))
    ls.change(AGENT, cron, recurring_text(), actor=AGENT, lane="conversation", reason="t5", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    timer = f"loam-cron-{AGENT}-{cron}.timer"
    SD.start(unit)
    wait_active(unit)
    time.sleep(0.5)
    ls.change(AGENT, cron, None, actor=OWNER, lane="conversation", systemd=SD)
    # While still running, .timer is gone, .service stays, and check-drift does not flag it.
    drift = load_check_drift()
    findings_inflight: list = []
    drift.check_crons(findings_inflight, [AGENT])
    orphan_inflight = [f for f in findings_inflight if unit in f[0] or unit in f[1]]
    mid_timer_gone = not (UNITS / timer).exists()
    mid_svc_kept = (UNITS / unit).exists()
    p = wait_done(unit)
    # After exit, before sweep: check-drift SHOULD flag the idle orphan .service.
    findings_idle: list = []
    drift.check_crons(findings_idle, [AGENT])
    orphan_idle = [f for f in findings_idle if unit in f[0] or unit in f[1]]
    ls.reconcile([AGENT], systemd=SD)
    check(
        "external delete before timeout: survives past timeout, sweep cleans up",
        mid_timer_gone
        and mid_svc_kept
        and p.get("Result") == "success"
        and notes(cron) == ["start", "clean_exit"]
        and not (UNITS / unit).exists()
        and failed_units() == "",
        f"props={p} notes={notes(cron)}",
    )
    check(
        "check-drift: ignores in-flight deferred .service, flags idle one",
        len(orphan_inflight) == 0 and len(orphan_idle) == 1,
        f"inflight={orphan_inflight} idle={orphan_idle}",
    )

    # 6. Owner pauses reflection mid-run (>timeout)
    (TMP / "cfg-reflection.json").write_text(json.dumps({"mode": "sleep_only", "sleep": 4.5}))
    ls.change(
        AGENT, "reflection", ls.reflection_record("04:00"),
        actor="engineer", lane="engineer", reason="t6", systemd=SD,
    )
    refl_unit = f"loam-wake-{AGENT}.service"
    refl_timer = f"loam-wake-{AGENT}.timer"
    SD.start(refl_unit)
    wait_active(refl_unit)
    time.sleep(0.5)
    ls.set_key(AGENT, "reflection", "enabled", "false", actor=OWNER, lane="app", systemd=SD)
    refl_mid_ok = not (UNITS / refl_timer).exists() and (UNITS / refl_unit).exists()
    p = wait_done(refl_unit)
    ls.reconcile([AGENT], systemd=SD)
    check(
        "reflection paused mid-run: survives past timeout, sweep removes .service",
        refl_mid_ok
        and p.get("Result") == "success"
        and notes("reflection") == ["start", "clean_exit"]
        and not (UNITS / refl_unit).exists()
        and failed_units() == "",
        f"mid_ok={refl_mid_ok} props={p} notes={notes('reflection')}",
    )

    # 7. Deleted mid-run, then REAL SIGKILL -> OnFailure=loam-wake-failed@ still fires!
    cron = "real-kill"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "sleep_only", "sleep": 20.0}))
    ls.change(AGENT, cron, recurring_text(), actor=AGENT, lane="conversation", reason="t7", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    SD.start(unit)
    ap = wait_active(unit)
    time.sleep(0.3)
    ls.change(AGENT, cron, None, actor=OWNER, lane="conversation", systemd=SD)
    os.kill(int(ap["MainPID"]), signal.SIGKILL)
    p = wait_done(unit)
    time.sleep(0.6)
    onfails = ONFAIL_LOG.read_text(encoding="utf-8").splitlines() if ONFAIL_LOG.exists() else []
    ls.reconcile([AGENT], systemd=SD)
    check(
        "deleted mid-run then SIGKILL: OnFailure still fires, sweep clears failed",
        p.get("Result") == "signal"
        and p.get("ExecMainStatus") == "9"
        and f"loam-cron-{AGENT}-{cron}" in onfails
        and not (UNITS / unit).exists()
        and failed_units() == "",
        f"props={p} onfails={onfails} failed={failed_units()!r}",
    )

    # 8. Long-running one-off past ONE_OFF_STALE_AFTER is not marked stale while in flight
    cron = "not-stale"
    (TMP / f"cfg-{cron}.json").write_text(json.dumps({"mode": "sleep_only", "sleep": 4.0}))
    ls.change(AGENT, cron, one_off_text(FUTURE, "long running"), actor=AGENT, lane="conversation", reason="t8", systemd=SD)
    unit = f"loam-cron-{AGENT}-{cron}.service"
    SD.start(unit)
    wait_active(unit)
    # Reconcile with a simulated clock 4 hours past cron.at while the service is active.
    ls.reconcile([AGENT], now=FUTURE + timedelta(hours=4), systemd=SD)
    still_not_done = not ls.header_of((LABS / AGENT / "crons" / f"{cron}.md").read_text(encoding="utf-8")).get("done")
    p = wait_done(unit)
    # Now idle: reconciling 4 hours past cron.at marks it stale as usual.
    ls.reconcile([AGENT], now=FUTURE + timedelta(hours=4), systemd=SD)
    marked_stale = bool(ls.header_of((LABS / AGENT / "crons" / f"{cron}.md").read_text(encoding="utf-8")).get("done"))
    check(
        "stale one-off sweep skips an actively running service",
        still_not_done and p.get("Result") == "success" and marked_stale and not (UNITS / unit).exists(),
        f"still_not_done={still_not_done} props={p} marked_stale={marked_stale}",
    )

    # 9. Box's own user manager untouched
    live = subprocess.run(
        ["systemctl", "--user", "list-units", "--all", "--no-legend", "--plain", f"*{AGENT}*"],
        capture_output=True,
        text=True,
        check=False,
        env={
            **{k: v for k, v in os.environ.items() if k not in MANAGER.env()},
            "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
        },
        timeout=30,
    )
    check("box's own user manager never held a test unit", live.stdout.strip() == "", live.stdout.strip()[:200])
finally:
    MANAGER.stop()
    shutil.rmtree(TMP, ignore_errors=True)

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} passed")
sys.exit(1 if failed else 0)
