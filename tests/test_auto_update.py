#!/usr/bin/env python3
"""Tests for automatic Loam updates: default-on persistence, toggle via broker
and settings registry, manual updates when off, ahead-of-release no-op,
idle-safe deferral on active work, failure/refusal notify-once latch and latch
clearing, Activity recording, release news, and systemd timer install/upgrade.

Run: python3 tests/test_auto_update.py
"""

from __future__ import annotations

import asyncio
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("LOAM_ATTENTION_DIR", tempfile.mkdtemp(prefix="loam-auto-update-att-"))
os.environ.setdefault("LOAM_WAITERS_DIR", os.environ["LOAM_ATTENTION_DIR"] + "/waiters")

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-auto-update-"))
INSTALL = TMP / "install"
CONFIG = TMP / "loam.toml"
CONFIG.write_text(f'''
timezone = "America/Los_Angeles"
[owner]
id = "sam"
name = "Sam"
[paths]
home = "{TMP}/home"
root = "{INSTALL}"
vault = "{TMP}/vault"
workspaces = "{TMP}/agents"
projects = "{TMP}/projects"
state = "{TMP}/state"
logs = "{TMP}/state/logs"
jobs = "{TMP}/state/jobs"
user_unit_dir = "{TMP}/systemd-user"
''')
os.environ["LOAM_CONFIG"] = str(CONFIG)
os.environ["LOAM_LOCK_DIR"] = str(TMP / "locks")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "state" / "broker" / "settings.json")
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "agents")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
for var in ("LOAM_UPDATE_STATE", "LOAM_UPDATE_RESTART", "LOAM_SESSION_ID", "LOAM_WAKE"):
    os.environ.pop(var, None)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.test",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}
os.environ.update(GIT_ENV)

(TMP / "agents" / "iris").mkdir(parents=True)
(TMP / "agents" / "iris" / "agent.json").write_text(json.dumps({"name": "Iris"}))
(TMP / "vault" / "Conversations").mkdir(parents=True)
(TMP / "state" / "broker").mkdir(parents=True)

sys.path.insert(0, str(ROOT / "lib"))
import loam_activity as activity  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_data_disk as dd  # noqa: E402
import loam_lock as lock  # noqa: E402
import loam_settings as settings  # noqa: E402
import loam_skills as sk  # noqa: E402
import loam_units as units  # noqa: E402
import loam_update as up  # noqa: E402

FAILURES = 0


def check(label: str, got, want) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class FakeBox(up.Box):
    def __init__(self, fail_step: str | None = None, defer_broker: bool = False) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.fail_step = fail_step
        self.defer_broker = defer_broker

    def _hit(self, name: str) -> str:
        self.calls.append(name)
        if name == "broker" and self.defer_broker:
            raise up.BrokerDeferred("held by iris (working)")
        if name == self.fail_step:
            raise RuntimeError(f"synthetic failure in {name}")
        return f"fake {name}"

    def library(self) -> str:
        self.calls.append("library")
        if self.fail_step == "library":
            raise RuntimeError("synthetic failure in library")
        sk.install_library(source=INSTALL / "docs" / "library")
        return "installed"

    def units(self) -> str:
        return self._hit("units")

    def agents(self) -> str:
        return self._hit("agents")

    def providers(self) -> str:
        return self._hit("providers")

    def provider_memory(self) -> str:
        return self._hit("provider-memory")

    def broker(self) -> str:
        return self._hit("broker")

    def gateway(self) -> str:
        return self._hit("gateway")

    def deploy(self) -> str:
        return self._hit("deploy")

    def packages_needed(self) -> bool:
        return False

    def packages(self) -> str:
        return self._hit("packages")

    def app(self) -> str:
        return self._hit("app")

    def swap_needed(self) -> bool:
        return False

    def swap(self) -> str:
        return self._hit("swap")

    def host(self) -> str:
        return self._hit("host")


def clear_notices() -> None:
    d = up.STATE / "notices"
    if d.is_dir():
        for p in d.glob("*.json"):
            p.unlink(missing_ok=True)


def clear_update_state() -> None:
    if up.STATE.exists():
        shutil.rmtree(up.STATE)


# Build a bare origin + hq repo that cuts versioned releases.
ORIGIN, HQ = TMP / "origin.git", TMP / "hq"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(ORIGIN)], check=True)
subprocess.run(["git", "init", "-q", "-b", "main", str(HQ)], check=True)
git(HQ, "remote", "add", "origin", str(ORIGIN))

BASE_FILES = {
    "manifest.json": '{"version": "1.0.0"}\n',
    ".gitignore": "*.pyc\n*.local\n",
    "docs/library/README.md": "# Library\n",
    "docs/library/skills/loam-a/SKILL.md": "---\nname: loam-a\n---\nA 1.0.0.\n",
    "docs/releases/1.0.0.md": "## For your agent\n\nInitial release.\n",
    "bin/gen-units": "import loam_units\n",
    "bin/provision": "print('provision')\n",
    "bin/session-broker": "print('broker')\n",
    "lib/loam_units.py": "# units 1.0.0\n",
    "systemd/loam-auto-update.timer": "[Timer]\nOnCalendar=*-*-* 00/2:45:00 @TZ@\n",
    "systemd/loam-auto-update.service": "[Service]\nExecStart=/bin/true\n",
    "README.md": "Loam 1.0.0\n",
}
for rel, content in BASE_FILES.items():
    write(HQ / rel, content)
git(HQ, "add", ".")
git(HQ, "commit", "-q", "-m", "release 1.0.0")
git(HQ, "tag", "-a", "1.0.0", "-m", "Loam 1.0.0")
git(HQ, "push", "-q", "origin", "main", "refs/tags/1.0.0")


def publish(version: str, changes: dict[str, str], notes: str | None = None) -> str:
    write(HQ / "manifest.json", json.dumps({"version": version}) + "\n")
    write(HQ / f"docs/releases/{version}.md",
          notes or f"## For your agent\n\nRelease {version} brings automatic updates.\n")
    for rel, content in changes.items():
        write(HQ / rel, content)
    git(HQ, "add", ".")
    git(HQ, "commit", "-q", "-m", f"release {version}")
    git(HQ, "tag", "-a", version, "-m", f"Loam {version}")
    git(HQ, "push", "-q", "origin", "main", f"refs/tags/{version}")
    return git(HQ, "rev-parse", "HEAD")


def reset_install(tag: str = "1.0.0", branch_name: str | None = None) -> None:
    if INSTALL.exists():
        shutil.rmtree(INSTALL)
    subprocess.run(["git", "clone", "-q", "--branch", tag, str(ORIGIN), str(INSTALL)], check=True)
    if branch_name:
        git(INSTALL, "checkout", "-q", "-b", branch_name)
    if sk.loam_dir().exists():
        shutil.rmtree(sk.loam_dir())
    sk.install_library(source=INSTALL / "docs" / "library")
    clear_update_state()


IDLE_VIEW = {"sessions": [], "turns": [], "opening": 0}


try:
    # ------------------------------------------------------------------
    # 1. Default-on setting, persistence, and --data-dir layout
    # ------------------------------------------------------------------
    reset_install("1.0.0")
    st = up.status()
    check("auto_update defaults to True on fresh install", st["auto_update"], True)
    check("settings.json is not created prematurely", not (up.STATE / "settings.json").exists(), True)

    st_off = up.set_auto_update(False, by="sam")
    check("set_auto_update(False) persists to settings.json",
          (st_off["auto_update"], json.loads((up.STATE / "settings.json").read_text())["auto_update"]),
          (False, False))
    check("re-reading status preserves False", up.status()["auto_update"], False)

    try:
        up.set_auto_update("no")
        check("non-boolean auto_update rejected", False, "ValueError")
    except ValueError:
        check("non-boolean auto_update rejected", True, True)

    st_on = up.set_auto_update(True, by="sam")
    check("set_auto_update(True) restores True", st_on["auto_update"], True)

    # Verify --data-dir keeps .local/state/loam/update on the data disk (not a local overlay).
    overlay_rels = {rel for _, rel, _ in dd.LOCAL_OVERLAYS}
    check("state/update is not in data-disk server-local overlays",
          not any(rel == ".local/state/loam/update" or ".local/state/loam/update".startswith(rel + "/")
                  for rel in overlay_rels), True)

    # ------------------------------------------------------------------
    # 2. Broker API + unified settings registry (`system.auto_update`)
    # ------------------------------------------------------------------
    async def test_broker_and_settings() -> None:
        import loam_broker as cfg
        import loam_threads as threads
        cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
        cfg.roster = threads.roster
        cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
        cfg.VAULT = TMP / "vault"

        loader = importlib.machinery.SourceFileLoader("session_broker_auto", str(ROOT / "bin" / "session-broker"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        broker_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(broker_mod)

        token_file = TMP / "broker-token"
        token_file.write_text("test-token-auto\n", encoding="utf-8")
        broker_mod.cfg.TOKEN_PATH = token_file
        broker_mod.cfg.read_token = lambda: "test-token-auto"

        server = broker_mod.Server(broker_mod.Broker())
        tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
        port = tcp.sockets[0].getsockname()[1]
        old_url = os.environ.get("LOAM_BROKER_URL")
        old_tok = os.environ.get("LOAM_BROKER_TOKEN_FILE")
        os.environ["LOAM_BROKER_URL"] = f"http://127.0.0.1:{port}"
        os.environ["LOAM_BROKER_TOKEN_FILE"] = str(token_file)
        try:
            def api(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
                import urllib.error
                import urllib.request
                data = json.dumps(body).encode() if body is not None else None
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    method=method,
                    data=data,
                    headers={"Authorization": "Bearer test-token-auto", "Content-Type": "application/json"},
                )
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status, json.loads(resp.read())
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read())

            code, body = await asyncio.to_thread(api, "GET", "/v1/update")
            check("GET /v1/update returns auto_update=True by default",
                  (code, body.get("auto_update")), (200, True))

            code, body = await asyncio.to_thread(api, "PATCH", "/v1/update", {"auto_update": False})
            check("PATCH /v1/update turns auto_update off",
                  (code, body.get("auto_update")), (200, False))

            code, body = await asyncio.to_thread(api, "PATCH", "/v1/update", {"auto_update": "false"})
            check("PATCH /v1/update rejects non-boolean with 400", code, 400)

            code, body = await asyncio.to_thread(api, "PATCH", "/v1/update", {"auto_update": True, "extra": 1})
            check("PATCH /v1/update rejects unknown fields with 400", code, 400)

            # Settings registry: get, set, unattended refusal.
            got = await asyncio.to_thread(settings.get, "system.auto_update")
            check("settings.get('system.auto_update') reads False", got["value"], False)

            changed = await asyncio.to_thread(settings.change, "system.auto_update", True, "iris")
            check("settings.change('system.auto_update', True, 'iris') sets True",
                  (changed["ok"], changed["value"]), (True, True))

            os.environ["LOAM_WAKE"] = "reflection"
            try:
                await asyncio.to_thread(settings.change, "system.auto_update", False, "iris")
                check("unattended lane cannot toggle system.auto_update", False, "SettingsError")
            except settings.SettingsError:
                check("unattended lane cannot toggle system.auto_update", True, True)
            finally:
                os.environ.pop("LOAM_WAKE", None)
        finally:
            tcp.close()
            await tcp.wait_closed()
            if old_url is None:
                os.environ.pop("LOAM_BROKER_URL", None)
            else:
                os.environ["LOAM_BROKER_URL"] = old_url
            if old_tok is None:
                os.environ.pop("LOAM_BROKER_TOKEN_FILE", None)
            else:
                os.environ["LOAM_BROKER_TOKEN_FILE"] = old_tok

    asyncio.run(test_broker_and_settings())

    # ------------------------------------------------------------------
    # 3. Already-at-or-ahead-of-latest-release checkout is a clean no-op
    # ------------------------------------------------------------------
    reset_install("1.0.0")
    res = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("stock install at latest tag is up-to-date no-op", res["action"], "up-to-date")

    # Development checkout ahead of 1.0.0 with local commits.
    reset_install("1.0.0", branch_name="main")
    write(INSTALL / "local-feature.txt", "ahead of release\n")
    git(INSTALL, "add", "local-feature.txt")
    git(INSTALL, "commit", "-q", "-m", "local unreleased work")
    ahead_sha = git(INSTALL, "rev-parse", "HEAD")
    res = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("dev box ahead of latest tag is clean no-op (no downgrade/clobber)",
          (res["action"], git(INSTALL, "rev-parse", "HEAD"), (INSTALL / "local-feature.txt").exists()),
          ("up-to-date", ahead_sha, True))

    # Development checkout whose manifest is bumped above latest tag (2.0.0 > 1.0.0).
    write(INSTALL / "manifest.json", '{"version": "2.0.0"}\n')
    git(INSTALL, "add", "manifest.json")
    git(INSTALL, "commit", "-q", "-m", "bump dev version")
    ahead_sha2 = git(INSTALL, "rev-parse", "HEAD")
    res = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("dev box with higher manifest version is clean no-op",
          (res["action"], git(INSTALL, "rev-parse", "HEAD")), ("up-to-date", ahead_sha2))

    # Checkout whose HEAD already contains the newer tag's commit as an ancestor.
    v110 = publish("1.1.0", {"README.md": "Loam 1.1.0\n", "docs/library/README.md": "# Library 1.1.0\n"})
    reset_install("1.1.0", branch_name="main")
    # Even if manifest.json were somehow older while HEAD is a descendant of v110:
    write(INSTALL / "manifest.json", '{"version": "1.0.0"}\n')
    git(INSTALL, "add", "manifest.json")
    git(INSTALL, "commit", "-q", "-m", "descendant of 1.1.0")
    desc_sha = git(INSTALL, "rev-parse", "HEAD")
    res = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("descendant of latest tag commit is treated as already ahead (no-op)",
          (res["action"], git(INSTALL, "rev-parse", "HEAD"), up.status()["check"]["available"]),
          ("up-to-date", desc_sha, False))

    # ------------------------------------------------------------------
    # 4. Toggle OFF stops auto-update; check & manual update still work
    # ------------------------------------------------------------------
    reset_install("1.0.0")
    up.set_auto_update(False, by="sam")
    res = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("auto_update=False checks without applying",
          (res["action"], res["available"], res["latest"], up.running_version()),
          ("disabled", True, "1.1.0", "1.0.0"))
    check("periodic check when off populates check.json for About Loam",
          up.status()["check"]["available"], True)
    check("periodic check when off tells attention agent once",
          len(up.owed_notices()), 1)

    # Manual apply still succeeds while auto_update=False, and keeps auto_update=False!
    manual_box = FakeBox()
    mrec = up.apply(box=manual_box, by=None)
    check("manual apply succeeds when auto_update=False",
          (mrec["outcome"], up.running_version(), up.auto_update_enabled()),
          ("applied", "1.1.0", False))

    # ------------------------------------------------------------------
    # 5. Busy box defers cleanly across turns, warm sessions, jobs, wakes, landings
    # ------------------------------------------------------------------
    publish("1.2.0", {"README.md": "Loam 1.2.0\n", "docs/library/README.md": "# Library 1.2.0\n"})
    reset_install("1.1.0")
    lock_dir = TMP / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)

    # 5a. Active chat turn
    busy_turn = {"sessions": [], "turns": [{"persona": "iris", "thread_id": "t-1"}], "opening": 0}
    check("idle_blockers catches active chat turn",
          bool(up.idle_blockers(broker_view=busy_turn, lock_dir=lock_dir, projects=[])), True)

    # 5b. Warm resident session within idle window
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    warm_sess = {"sessions": [{"id": "s1", "agent": "iris", "kind": "thread", "state": "idle",
                               "idle_since": now_s}], "turns": [], "opening": 0}
    check("idle_blockers catches warm resident session",
          bool(up.idle_blockers(broker_view=warm_sess, lock_dir=lock_dir, projects=[])), True)

    # 5c. Broker unreadable
    check("idle_blockers counts unreadable broker as busy",
          bool(up.idle_blockers(broker_view=None, lock_dir=lock_dir, projects=[])), True)

    # 5d. Running engineer job (run-*.lock)
    job_lock = lock_dir / "run-99999-1.lock"
    with open(job_lock, "w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(json.dumps({"agent": "Loam", "lane": "job:20261202-000000-abc", "pid": os.getpid(), "since": now_s}))
        fh.flush()
        b = up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[])
        check("idle_blockers catches running engineer job lock", any("engineer job" in x for x in b), True)
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    job_lock.unlink(missing_ok=True)

    # 5e. Running wake/cron (agent-*.lock)
    wake_lock = lock_dir / "agent-iris.lock"
    with open(wake_lock, "w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(json.dumps({"agent": "iris", "lane": "reflection", "pid": os.getpid(), "since": now_s}))
        fh.flush()
        b = up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[])
        check("idle_blockers catches active wake/cron lock", any("iris" in x for x in b), True)
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    wake_lock.unlink(missing_ok=True)

    # 5f. Landing & queued engineer job markers
    jobs_dir = TMP / "fake-jobs"
    landing_dir = jobs_dir / "20261202-000001-def"
    landing_dir.mkdir(parents=True)
    (landing_dir / "landing").write_text(json.dumps({"pid": os.getpid(), "phase": "tests", "since": now_s}))
    b = up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[jobs_dir])
    check("idle_blockers catches landing engineer job", any("20261202-000001-def" in x for x in b), True)
    (landing_dir / "result.json").write_text("{}")
    b_done = up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[jobs_dir])
    check("finished job with result.json is no longer busy", b_done, [])

    queued_dir = jobs_dir / "20261202-000002-ghi"
    queued_dir.mkdir(parents=True)
    (queued_dir / "queued").write_text(json.dumps({"joined": now_s}))
    b = up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[jobs_dir])
    check("idle_blockers catches queued engineer job", any("queued" in x for x in b), True)
    (queued_dir / "cancelled").write_text("1")
    check("cancelled queued job is no longer busy",
          up.idle_blockers(broker_view=IDLE_VIEW, lock_dir=lock_dir, projects=[jobs_dir]), [])

    # 5g. Full scheduled deferral + catching next idle window without redundant network check
    t_before = datetime(2026, 12, 3, 10, 30, tzinfo=timezone.utc).timestamp()   # 02:30 PST (< 04:00)
    t_night = datetime(2026, 12, 3, 12, 50, tzinfo=timezone.utc).timestamp()    # 04:50 PST (>= 04:00)
    t_later = datetime(2026, 12, 3, 14, 50, tzinfo=timezone.utc).timestamp()    # 06:50 PST (same day)
    t_idle = datetime(2026, 12, 3, 16, 50, tzinfo=timezone.utc).timestamp()     # 08:50 PST (same day)

    res0 = up.auto_run(scheduled=True, now=t_before, box=FakeBox(), idle_reader=lambda: [])
    check("scheduled tick before 04:00 local is a noop", res0["action"], "noop")

    res1 = up.auto_run(scheduled=True, now=t_night, box=FakeBox(),
                       idle_reader=lambda: ["iris's turn in general in flight"])
    check("busy nightly tick defers cleanly without moving checkout or notifying",
          (res1["action"], up.running_version(), len(up.owed_notices()),
           up.status()["auto"]["status"], up.status()["auto"]["paused"]),
          ("deferred", "1.1.0", 0, "deferred", None))

    # Next tick while still busy stays deferred without hitting origin again.
    orig_remote = up.remote_tags
    remote_calls = [0]
    def counted_remote():
        remote_calls[0] += 1
        return orig_remote()
    up.remote_tags = counted_remote
    try:
        res2 = up.auto_run(scheduled=True, now=t_later, box=FakeBox(),
                           idle_reader=lambda: ["engineer job j1 running"])
        check("deferred retry while still busy skips network check",
              (res2["action"], remote_calls[0]), ("deferred", 0))

        # Next tick once idle catches the idle window and applies 1.2.0!
        auto_box = FakeBox()
        res3 = up.auto_run(scheduled=True, now=t_idle, box=auto_box, idle_reader=lambda: [])
        check("deferred update applies cleanly on next idle window",
              (res3["action"], up.running_version(), up.status()["auto"]["status"],
               up.status()["auto"]["deferred"]),
              ("applied", "1.2.0", "applied", None))

        # Verify Activity item & release news were produced!
        act_items = [i for i in activity.items() if i.get("kind") == "loam-update"]
        check("successful automatic update recorded in Activity",
              (len(act_items), act_items[0]["from_version"], act_items[0]["version"],
               act_items[0]["automatic"], "automatically" in act_items[0]["outcome"]),
              (1, "1.1.0", "1.2.0", True, True))
        notices = up.owed_notices()
        check("successful automatic update leaves release-news notice for attention agent",
              (len(notices), notices[0]["kind"], "For your agent" in notices[0]["note"],
               "Loam updated from 1.1.0 to 1.2.0." == notices[0]["line"]),
              (1, "applied", True, True))

        # Another scheduled tick on the same day is a zero-network noop.
        calls_before = remote_calls[0]
        res4 = up.auto_run(scheduled=True, now=t_idle + 7200, box=FakeBox(), idle_reader=lambda: [])
        check("subsequent tick same day after apply is zero-network noop",
              (res4["action"], remote_calls[0] == calls_before), ("noop", True))
    finally:
        up.remote_tags = orig_remote

    # 5h. BrokerDeferred mid-apply rolls back and defers (no permanent latch, no failure notice)
    publish("1.2.1", {"bin/session-broker": "print('broker 1.2.1')\n"})
    reset_install("1.2.0")
    clear_notices()
    res_def = up.auto_run(box=FakeBox(defer_broker=True), idle_reader=lambda: [])
    check("mid-apply BrokerDeferred rolls back and defers without latching or alarming",
          (res_def["action"], up.running_version(), up.status()["auto"]["status"],
           up.status()["auto"]["paused"], len(up.owed_notices())),
          ("deferred", "1.2.0", "deferred", None, 0))

    # ------------------------------------------------------------------
    # 6. Failure / conflict latch, notify-once, and clearing on new tag or manual retry
    # ------------------------------------------------------------------
    # 6a. Merge conflict on development checkout
    publish("1.3.0", {"README.md": "Loam 1.3.0 upstream\n"})
    reset_install("1.2.0", branch_name="main")
    write(INSTALL / "README.md", "My conflicting local line\n")
    git(INSTALL, "add", "README.md")
    git(INSTALL, "commit", "-q", "-m", "local edit to README")
    dev_head = git(INSTALL, "rev-parse", "HEAD")

    r_conf1 = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("conflicting release pauses and leaves checkout untouched",
          (r_conf1["action"], r_conf1["paused"]["code"], git(INSTALL, "rev-parse", "HEAD")),
          ("paused", "conflict", dev_head))
    check("conflicting release notifies attention agent once", len(up.owed_notices()), 1)
    clear_notices()

    r_conf2 = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("subsequent auto run skips latched conflicting tag without re-notifying",
          (r_conf2["action"], len(up.owed_notices())), ("skipped-latched", 0))

    # Explicit manual retry clears the latch!
    manual_ref = up.apply(box=FakeBox(), by=None)
    check("explicit manual retry clears the paused latch",
          (manual_ref["outcome"], up.read_auto()["paused"]), ("refused", None))

    # 6b. Step failure rolls back, latches tag, notifies once, skips next run, clears on newer tag
    reset_install("1.2.0")
    r_fail1 = up.auto_run(box=FakeBox(fail_step="library"), idle_reader=lambda: [])
    check("failed step rolls back and latches tag",
          (r_fail1["action"], up.running_version(), r_fail1["paused"]["version"],
           r_fail1["paused"]["rolled_back"]),
          ("paused", "1.2.0", "1.3.0", True))
    check("failed step notifies attention agent once", len(up.owed_notices()), 1)
    clear_notices()

    fail_box2 = FakeBox(fail_step="library")
    r_fail2 = up.auto_run(box=fail_box2, idle_reader=lambda: [])
    check("subsequent auto run skips latched failed tag with zero apply attempts and zero notices",
          (r_fail2["action"], fail_box2.calls, len(up.owed_notices())),
          ("skipped-latched", [], 0))

    # Newer tag 1.4.0 clears the 1.3.0 latch and applies cleanly!
    publish("1.4.0", {"README.md": "Loam 1.4.0\n", "docs/library/README.md": "# Library 1.4.0\n"})
    ok_box = FakeBox()
    r_new = up.auto_run(box=ok_box, idle_reader=lambda: [])
    check("newer release tag clears previous failure latch and applies cleanly",
          (r_new["action"], up.running_version(), up.status()["auto"]["paused"]),
          ("applied", "1.4.0", None))

    # 6c. Local System/Loam edits pause auto-update once without overwriting owner edits
    publish("1.5.0", {"README.md": "Loam 1.5.0\n"})
    write(sk.loam_dir() / "README.md", "# Owner customized this\n")
    clear_notices()
    r_lib1 = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("System/Loam edits pause auto-update and keep owner file intact",
          (r_lib1["action"], r_lib1["paused"]["code"], up.running_version(),
           (sk.loam_dir() / "README.md").read_text()),
          ("paused", "library-edits", "1.4.0", "# Owner customized this\n"))
    check("System/Loam pause notifies attention agent once", len(up.owed_notices()), 1)
    clear_notices()
    r_lib2 = up.auto_run(box=FakeBox(), idle_reader=lambda: [])
    check("System/Loam pause skips on next run without re-notifying",
          (r_lib2["action"], len(up.owed_notices())), ("skipped-latched", 0))

    # ------------------------------------------------------------------
    # 7. Systemd unit rendering, install/upgrade arming, and rollback cleanup
    # ------------------------------------------------------------------
    rendered = units.rendered(ROOT / "systemd")
    check("loam-auto-update.timer and .service are rendered by loam_units",
          ("loam-auto-update.timer" in rendered, "loam-auto-update.service" in rendered),
          (True, True))
    timer_text = rendered["loam-auto-update.timer"]
    service_text = rendered["loam-auto-update.service"]
    check("timer uses RandomizedDelaySec, Persistent=true, and install timezone",
          ("RandomizedDelaySec=45min" in timer_text,
           "Persistent=true" in timer_text,
           "America/Los_Angeles" in timer_text),
          (True, True, True))
    check("service invokes bin/loam-update auto --scheduled",
          "bin/loam-update auto --scheduled" in service_text, True)

    # Verify gen-units arms the new timer on upgrade when previously absent.
    unit_dir = TMP / "upgrade-units"
    unit_dir.mkdir()
    # Pre-seed every other unit except loam-auto-update.* (simulating upgrade from older release).
    for name, text in rendered.items():
        if not name.startswith("loam-auto-update."):
            (unit_dir / name).write_text(text, encoding="utf-8")
    fake_bin = TMP / "fake-bin"
    fake_bin.mkdir()
    ctl_log = TMP / "ctl.log"
    (fake_bin / "systemctl").write_text(
        f"#!/bin/sh\necho \"$*\" >> {ctl_log}\n"
        "case \"$*\" in *show*) echo 0;; esac\nexit 0\n"
    )
    (fake_bin / "systemctl").chmod(0o755)
    upg_cfg = TMP / "upg.toml"
    upg_cfg.write_text(f'timezone = "America/Los_Angeles"\n[paths]\nhome = "{TMP}/home"\n'
                       f'root = "{ROOT}"\nstate = "{TMP}/upg-state"\n'
                       f'logs = "{TMP}/upg-state/logs"\nuser_unit_dir = "{unit_dir}"\n')
    env = {**os.environ, "LOAM_CONFIG": str(upg_cfg), "PATH": f"{fake_bin}:{os.environ['PATH']}",
           "LOAM_CRONTAB_FILE": str(TMP / "empty-crontab")}
    (TMP / "empty-crontab").write_text("")
    gen = subprocess.run([sys.executable, str(ROOT / "bin" / "gen-units")],
                         capture_output=True, text=True, env=env)
    calls_txt = ctl_log.read_text() if ctl_log.exists() else ""
    check("gen-units on upgrade installs and arms loam-auto-update.timer",
          (gen.returncode, (unit_dir / "loam-auto-update.timer").is_file(),
           "--user enable loam-auto-update.timer" in calls_txt,
           "--user start loam-auto-update.timer" in calls_txt),
          (0, True, True, True))

    # Verify rollback cleanup when moving back to a commit without loam-auto-update.timer.
    lc.USER_UNIT_DIR.mkdir(parents=True, exist_ok=True)
    (lc.USER_UNIT_DIR / up.AUTO_TIMER_UNIT).write_text(timer_text, encoding="utf-8")
    (lc.USER_UNIT_DIR / up.AUTO_SERVICE_UNIT).write_text(service_text, encoding="utf-8")
    # Create an older commit in HQ without systemd/loam-auto-update.timer.
    (HQ / "systemd" / "loam-auto-update.timer").unlink()
    git(HQ, "add", "-A")
    git(HQ, "commit", "-q", "-m", "pre-auto-update")
    older_sha = git(HQ, "rev-parse", "HEAD")
    git(HQ, "push", "-q", "origin", f"{older_sha}:refs/tags/0.9.0")
    reset_install("1.0.0")
    up.fetch_tag("0.9.0")
    up.remove_auto_update_if_older("refs/tags/0.9.0")
    check("rollback to older release removes loam-auto-update user units",
          ((lc.USER_UNIT_DIR / up.AUTO_TIMER_UNIT).exists(),
           (lc.USER_UNIT_DIR / up.AUTO_SERVICE_UNIT).exists()),
          (False, False))

finally:
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.rmtree(os.environ.get("LOAM_ATTENTION_DIR", ""), ignore_errors=True)

print(f"\n{'OK' if FAILURES == 0 else f'{FAILURES} FAILED'}")
sys.exit(1 if FAILURES else 0)
