#!/usr/bin/env python3
"""Verify first-agent recovery via POST /v1/agents/new, schedule arming,
adopted-disk first-time setup, all-archived protection, and preview-tag
update behavior."""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-first-agent-test-"))
LABS = TMP / "ai-labs"
VAULT = TMP / "vault"
STATE = TMP / "state"
UNITS = TMP / "units"
CONFIG = TMP / "loam.toml"
CONFIG.write_text(f"""
timezone = "America/Los_Angeles"
[owner]
id = "sam"
name = "Sam"
[paths]
home = "{TMP / 'home'}"
root = "{AGENTS}"
vault = "{VAULT}"
workspaces = "{LABS}"
projects = "{TMP / 'projects'}"
plugins = "{TMP / 'plugins'}"
state = "{STATE}"
logs = "{STATE / 'logs'}"
jobs = "{STATE / 'jobs'}"
user_unit_dir = "{UNITS}"
""", encoding="utf-8")

os.environ["LOAM_CONFIG"] = str(CONFIG)
os.environ["LOAM_VAULT"] = str(VAULT)
os.environ["LOAM_AI_LABS"] = str(LABS)
os.environ["LOAM_THREADS_STATE"] = str(STATE / "threads")
os.environ["LOAM_AGENTS_STATE"] = str(STATE / "agents")
os.environ["LOAM_HOST_SETTINGS"] = str(STATE / "broker" / "settings.json")
os.environ["LOAM_SCHEDULE_STATE"] = str(STATE / "schedules")
os.environ["LOAM_PLUGIN_SHIPPED"] = str(TMP / "shipped")
os.environ["LOAM_PLUGINS_DIR"] = str(TMP / "yours")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ["LOAM_UI_APPEARANCE_REGISTRY"] = "none"
os.environ.pop("LOAM_WAKE", None)

for d in (LABS, VAULT, STATE, UNITS, TMP / "home", TMP / "shipped", TMP / "yours"):
    d.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_agents  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_cron  # noqa: E402
import loam_schedule as ls  # noqa: E402
import loam_skills  # noqa: E402
import loam_starter as starter  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_units  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
cfg.AI_LABS = LABS
cfg.VAULT = VAULT
lc.VAULT = VAULT
loam_cron.AI_LABS = LABS
loam_cron.UNIT_DIR = UNITS
ls.STATE = STATE / "schedules"
ls.WAKE_STATE = STATE / "wake"
ls.BROKER_SESSIONS = STATE / "sessions"
ls.WRITE_PAGE = False

FAILURES = 0


def check(label: str, got, want=True) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def load_cmd(name: str):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(AGENTS / "bin" / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class FakeSystemd(ls.Systemd):
    def __init__(self, *, active_states: dict[str, str] | None = None):
        super().__init__(unit_dir=UNITS, runtime=True)
        self.calls: list[tuple[str, ...]] = []
        self.active_states = dict(active_states or {})

    def run(self, *args: str) -> subprocess.CompletedProcess:
        self.calls.append(args)
        if len(args) >= 4 and args[:3] == ("show", "-p", "ActiveState"):
            unit = args[-1]
            state = self.active_states.get(unit, "")
            return subprocess.CompletedProcess(args, 0, state + ("\n" if state else ""), "")
        if len(args) >= 2 and args[0] == "start" and args[-1].endswith(".timer"):
            self.active_states[args[-1]] = "active"
        return subprocess.CompletedProcess(args, 0, "", "")


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.token = "test-token"
        self.stopping = False

    async def start_session(self, *a, **k):
        raise AssertionError("no provider turn should start in this test")


broker_mod = load_cmd("session-broker")


def reset_box() -> None:
    for path in (LABS, VAULT, STATE, UNITS):
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
    loam_skills.seed_vault(VAULT)
    loam_agents.clear_cache()


async def post_new(srv) -> tuple[int, dict]:
    class Writer:
        def __init__(self):
            self.buf = bytearray()

        def write(self, data: bytes) -> None:
            self.buf.extend(data)

        async def drain(self) -> None:
            pass

    w = Writer()
    try:
        await srv.agents_route("POST", ["new"], {}, {}, w)
    except broker_mod.BrokerError as exc:
        return exc.status, {"error": exc.message}
    raw = bytes(w.buf).decode("utf-8")
    head, _, body = raw.partition("\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, json.loads(body) if body else {}


def test_broker_new_agent_states() -> None:
    provisioned: list[tuple[str, str]] = []
    sd = FakeSystemd()

    def fake_provision(agent: str, wake: str) -> str:
        provisioned.append((agent, wake))
        ws = LABS / agent
        (ws / "CLAUDE.md").write_text(f"You are {agent.capitalize()}\n", encoding="utf-8")
        ls.change(agent, "reflection", ls.reflection_record(wake),
                  actor="engineer", lane="engineer",
                  reason=f"provisioned with its reflection at {wake}",
                  systemd=sd)
        return "provisioned"

    loam_agents._provision = fake_provision
    loam_agents._reconcile = lambda agent: ls.reconcile([agent], systemd=sd)

    # 1a. Never seeded (no starter.json, no iris folder)
    reset_box()
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    check("1a never seeded: POST /v1/agents/new returns 201 Hello thread and seeds Iris",
          (status, body.get("hello"), body.get("title"), body.get("default"),
           (body.get("seeded_agent") or {}).get("id"), loam_agents.every()),
          (201, True, "Hello", "iris", "iris", ["iris"]))
    check("1a never seeded: reflection timer was armed",
          any(c[0] == "start" and c[-1] == "loam-wake-iris.timer" for c in sd.calls), True)

    # 1b. Completed starter.json present, but iris workspace is gone
    reset_box()
    sd.calls.clear()
    loam_agents._write_json(starter.marker_path(), {
        "agent": "iris", "thread": "t-stale001", "message": "m1",
        "at": "2026-12-01T00:00:00Z", "first_weeks": True,
    })
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    check("1b stale completed marker + missing folder: POST /v1/agents/new recovers Iris & Hello",
          (status, body.get("hello"), loam_agents.every(), starter.status().get("thread") == body.get("id")),
          (201, True, ["iris"], True))

    # 1c. Half-made workspace (agent.json.failed + making marker)
    reset_box()
    (LABS / "iris").mkdir(parents=True)
    (LABS / "iris" / "agent.json.failed").write_text("{}", encoding="utf-8")
    loam_agents._write_json(starter.marker_path(), {
        "state": "making", "agent": "iris", "wake": "01:00", "at": "2026-12-01T00:00:00Z",
    })
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    aside = sorted((loam_agents.state() / "failed-starts").iterdir())
    check("1c half-made iris: sets aside failed start and makes Iris & Hello",
          (status, body.get("hello"), loam_agents.every(), len(aside)),
          (201, True, ["iris"], 1))

    # 1d. Partial iris folder with neither agent.json nor agent.json.failed + corrupt marker
    reset_box()
    (LABS / "iris").mkdir(parents=True)
    (LABS / "iris" / "soul.md").write_text("partial", encoding="utf-8")
    starter.marker_path().parent.mkdir(parents=True, exist_ok=True)
    starter.marker_path().write_text("{corrupt json", encoding="utf-8")
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    aside = sorted((loam_agents.state() / "failed-starts").iterdir())
    check("1d partial folder + corrupt marker: sets aside partial folder and makes Iris & Hello",
          (status, body.get("hello"), loam_agents.every(), len(aside)),
          (201, True, ["iris"], 1))

    # 1e. Concurrent double-tap / two devices: only ONE seed runs, both get same Hello thread
    reset_box()
    entered = threading.Event()
    release = threading.Event()
    seed_calls = 0

    def slow_provision(agent: str, wake: str) -> str:
        nonlocal seed_calls
        seed_calls += 1
        entered.set()
        release.wait(timeout=10)
        return fake_provision(agent, wake)

    loam_agents._provision = slow_provision

    async def run_concurrent():
        srv2 = broker_mod.Server(FakeBroker())
        t1 = asyncio.create_task(post_new(srv2))
        await asyncio.to_thread(entered.wait, 5)
        t2 = asyncio.create_task(post_new(srv2))
        await asyncio.sleep(0.05)
        release.set()
        return await asyncio.gather(t1, t2)

    (s1, b1), (s2, b2) = asyncio.run(run_concurrent())
    hello_count = sum(1 for tid in threads.rebuild_index() if threads.read(tid)[0].get("hello"))
    check("1e concurrent taps: single provision, single Hello thread, identical 201 responses",
          (seed_calls, s1, s2, b1.get("id") == b2.get("id"), b1.get("hello"),
           loam_agents.every(), hello_count),
          (1, 201, 201, True, True, ["iris"], 1))

    # 1f. Failure returns plain 500 telling owner what to do, leaves no live agent
    reset_box()
    loam_agents._provision = lambda agent, wake: (_ for _ in ()).throw(RuntimeError("provision boom"))
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    check("1f failure: returns 500 with plain actionable message and no live agent",
          (status, "Could not set up Iris, your first agent" in body.get("error", ""),
           "Try again" in body.get("error", ""), "loam status" in body.get("error", ""),
           loam_agents.every()),
          (500, True, True, True, []))

    loam_agents._provision = fake_provision

    # 3a. All agents archived: refuse with 409 telling owner to restore one, never resurrect Iris
    reset_box()
    ws = LABS / "iris"
    ws.mkdir(parents=True)
    (ws / "agent.json").write_text(json.dumps({
        "name": "iris", "display": "Iris", "workspace": str(ws), "vault": str(VAULT),
        "archived": {"at": "2026-12-01T00:00:00Z", "by": "sam"},
    }), encoding="utf-8")
    loam_agents.clear_cache()
    srv = broker_mod.Server(FakeBroker())
    status, body = asyncio.run(post_new(srv))
    check("3a all agents archived: returns 409 telling owner to restore, does not resurrect Iris",
          (status, "All of your agents are archived" in body.get("error", ""),
           "Archived" in body.get("error", ""), loam_agents.live(loam_agents.every()),
           loam_agents.archived()),
          (409, True, True, [], ["iris"]))

    # 3b. Live agents exist without Iris: unchanged 409
    ada = LABS / "ada"
    ada.mkdir(parents=True)
    (ada / "agent.json").write_text(json.dumps({
        "name": "ada", "display": "Ada", "workspace": str(ada), "vault": str(VAULT),
    }), encoding="utf-8")
    loam_agents.clear_cache()
    status, body = asyncio.run(post_new(srv))
    check("3b live agent without Iris: keeps existing 409 message",
          (status, body.get("error")),
          (409, "Iris, who makes new agents, is not awake on this box; ask any agent instead"))

    # 3c. Iris awake: unchanged 201 New agent thread
    (ws / "agent.json").write_text(json.dumps({
        "name": "iris", "display": "Iris", "workspace": str(ws), "vault": str(VAULT),
    }), encoding="utf-8")
    loam_agents.clear_cache()
    status, body = asyncio.run(post_new(srv))
    check("3c Iris awake: creates normal 201 New agent thread",
          (status, body.get("title"), body.get("default"), "seeded_agent" in body),
          (201, "New agent", "iris", False))


def test_schedule_xdg_and_inactive_timer_arming() -> None:
    # XDG_RUNTIME_DIR default when unset, preserved when explicitly set
    captured_envs: list[dict] = []

    def fake_subproc_run(argv, **kw):
        captured_envs.append(dict(kw.get("env") or {}))
        return subprocess.CompletedProcess(argv, 0, "", "")

    saved_xdg = os.environ.pop("XDG_RUNTIME_DIR", None)
    saved_dbus = os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
    try:
        with patch.object(ls.subprocess, "run", side_effect=fake_subproc_run):
            ls.Systemd(unit_dir=UNITS).run("daemon-reload")
        check("Systemd.run defaults XDG_RUNTIME_DIR when unset",
              captured_envs[-1].get("XDG_RUNTIME_DIR"), f"/run/user/{os.getuid()}")
        with patch.object(loam_units.subprocess, "run", side_effect=fake_subproc_run):
            loam_units.systemctl("daemon-reload")
        check("loam_units.systemctl defaults XDG_RUNTIME_DIR when unset",
              captured_envs[-1].get("XDG_RUNTIME_DIR"), f"/run/user/{os.getuid()}")
        os.environ["XDG_RUNTIME_DIR"] = "/tmp/custom-xdg"
        with patch.object(ls.subprocess, "run", side_effect=fake_subproc_run):
            ls.Systemd(unit_dir=UNITS).run("daemon-reload")
        check("Systemd.run preserves caller XDG_RUNTIME_DIR",
              captured_envs[-1].get("XDG_RUNTIME_DIR"), "/tmp/custom-xdg")
    finally:
        if saved_xdg is not None:
            os.environ["XDG_RUNTIME_DIR"] = saved_xdg
        else:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        if saved_dbus is not None:
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = saved_dbus

    # Inactive timer with already-matching unit bytes on disk gets armed on reconcile!
    reset_box()
    ws = LABS / "iris"
    (ws / "crons").mkdir(parents=True)
    (ws / "agent.json").write_text(json.dumps({
        "name": "iris", "display": "Iris", "workspace": str(ws), "vault": str(VAULT),
    }), encoding="utf-8")
    loam_agents.clear_cache()
    sd_first = FakeSystemd()
    ls.change("iris", "reflection", ls.reflection_record("01:00"),
              actor="engineer", lane="engineer", reason="initial", systemd=sd_first)
    # Simulate the unit file already existing on disk while inactive in systemd
    sd_inactive = FakeSystemd(active_states={"loam-wake-iris.timer": "inactive"})
    actions = ls.reconcile(["iris"], systemd=sd_inactive)
    check("reconcile arms an existing timer whose unit bytes match when ActiveState is inactive",
          (len(actions),
           any(c[0] == "start" and c[-1] == "loam-wake-iris.timer" for c in sd_inactive.calls),
           sd_inactive.active_states.get("loam-wake-iris.timer")),
          (1, True, "active"))
    # Reconciling again when active is a clean no-op
    sd_inactive.calls.clear()
    actions2 = ls.reconcile(["iris"], systemd=sd_inactive)
    check("reconcile is a no-op once the timer is active",
          (actions2, any(c[0] == "start" for c in sd_inactive.calls)),
          ([], False))


def test_adopted_disk_installer() -> None:
    inst = load_cmd("loam-install")
    cfg_stub = {
        "user": "loam",
        "home": str(TMP / "home"),
        "root": str(AGENTS),
        "vault": str(VAULT),
        "workspaces": str(LABS),
        "projects": str(TMP / "projects"),
        "plugins": str(TMP / "plugins"),
        "edge": {"domain": "loam.test"},
    }

    # 2a. Adopted disk with NO agents: step_vault runs seed-vault --starter without overwriting vault files
    reset_box()
    # Start with a pre-existing owner note and custom About me.md on the adopted disk
    shutil.rmtree(VAULT)
    VAULT.mkdir(parents=True)
    (VAULT / "My notes.md").write_text("owner note\n", encoding="utf-8")
    (VAULT / "About me.md").write_text("# About me\n\nCustom owner bio.\n", encoding="utf-8")
    (VAULT / ".git").mkdir()
    (LABS / ".git").mkdir()
    (LABS / "_shared").mkdir(parents=True)
    (LABS / "_shared" / "reach.md").write_text("# reach\n", encoding="utf-8")

    cmds: list[list[str]] = []

    def fake_as_user(_cfg, argv, **kw):
        cmds.append(argv)
        if argv[:2] == ["python3", f"{AGENTS}/bin/library"] and argv[2] == "seed-vault":
            loam_skills.seed_vault(VAULT, seed_starter_files="--starter" in argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    with patch.object(inst, "LOG", TMP / "install.log"), \
            patch.object(inst, "config_values", return_value=cfg_stub), \
            patch.object(inst, "existing_agents", return_value=([], [])), \
            patch.object(inst, "as_user", side_effect=fake_as_user):
        inst.step_vault(SimpleNamespace(), {"adopted": True})

    check("2a adopted disk with no agents: step_vault runs library seed-vault --starter",
          any(c[-2:] == ["seed-vault", "--starter"] for c in cmds), True)
    check("2a adopted disk with no agents: missing starter pages & folders created, owner files kept",
          ((VAULT / "My notes.md").read_text(),
           (VAULT / "About me.md").read_text(),
           (VAULT / "Projects" / "Loam" / "Loam becomes yours.html").is_file(),
           (VAULT / "Conversations").is_dir(),
           (VAULT / "System" / "Dictation terms.md").is_file()),
          ("owner note\n", "# About me\n\nCustom owner bio.\n", True, True, True))

    # 2b. Adopted disk with NO agents: step_starter runs full first-time setup (seed-starter + preinstall-plugins + provision)
    cmds.clear()

    def fake_as_user_starter(_cfg, argv, **kw):
        cmds.append(argv)
        if len(argv) >= 3 and argv[1].endswith("/bin/library") and argv[2] == "seed-starter":
            return subprocess.CompletedProcess(argv, 0, json.dumps({"agent": "iris", "thread": "t-123"}), "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    ans = {"adopted": True}
    with patch.object(inst, "LOG", TMP / "install.log"), \
            patch.object(inst, "config_values", return_value=cfg_stub), \
            patch.object(inst, "save_answers"), \
            patch.object(inst, "existing_agents", return_value=([], [])), \
            patch.object(inst, "as_user", side_effect=fake_as_user_starter):
        inst.step_starter(SimpleNamespace(), ans)

    ran_labels = [os.path.basename(c[1]) + (" " + " ".join(c[2:]) if len(c) > 2 else "") for c in cmds]
    check("2b adopted disk with no agents: step_starter runs seed-starter, preinstall-plugins, managed-settings, reviewer, engineer",
          ran_labels,
          ["library seed-starter", "preinstall-plugins",
           "provision --managed-settings", "provision --reviewer", "provision --engineer"])

    # 3d. Adopted disk WITH live agents: step_vault runs library install only, step_starter skips seed-starter & Garden
    cmds.clear()
    with patch.object(inst, "LOG", TMP / "install.log"), \
            patch.object(inst, "config_values", return_value=cfg_stub), \
            patch.object(inst, "existing_agents", return_value=(["ada"], ["ada"])), \
            patch.object(inst, "as_user", side_effect=fake_as_user_starter):
        inst.step_vault(SimpleNamespace(), {"adopted": True})
        inst.step_starter(SimpleNamespace(), {"adopted": True})
    ran_labels = [os.path.basename(c[1]) + (" " + " ".join(c[2:]) if len(c) > 2 else "") for c in cmds]
    check("3d adopted disk with live agent: refreshes library only and re-provisions ada without starter or Garden",
          ran_labels,
          ["library install", "provision --managed-settings", "provision --reviewer",
           "provision --engineer", "provision ada"])

    # 3e. Adopted disk with ALL agents archived: skips seed-starter & Garden, tells owner to restore
    cmds.clear()
    said: list[str] = []
    with patch.object(inst, "LOG", TMP / "install.log"), \
            patch.object(inst, "config_values", return_value=cfg_stub), \
            patch.object(inst, "say", side_effect=lambda t, indent=0: said.append(t)), \
            patch.object(inst, "existing_agents", return_value=(["iris"], [])), \
            patch.object(inst, "as_user", side_effect=fake_as_user_starter):
        inst.step_vault(SimpleNamespace(), {"adopted": True})
        inst.step_starter(SimpleNamespace(), {"adopted": True})
    ran_labels = [os.path.basename(c[1]) + (" " + " ".join(c[2:]) if len(c) > 2 else "") for c in cmds]
    check("3e adopted disk with only archived agents: never seeds over them or installs Garden",
          (ran_labels, any("archived" in s.lower() and "restore" in s.lower() for s in said)),
          (["library install", "provision --managed-settings", "provision --reviewer",
            "provision --engineer"], True))


def test_preview_tag_updater() -> None:
    import loam_update as up

    # Set up an isolated upstream bare repo + scratch clone (and scratch vault/workspaces!)
    u_tmp = TMP / "update-preview"
    remote = u_tmp / "origin.git"
    work = u_tmp / "work"
    clone = u_tmp / "install-loam"
    u_vault = u_tmp / "vault"
    u_labs = u_tmp / "workspaces"
    u_state = u_tmp / "update-state"
    for d in (remote, work, u_vault, u_labs, u_state):
        d.mkdir(parents=True)

    def g(cwd: Path, *args: str) -> str:
        res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
        return res.stdout.strip()

    ident = ["-c", "user.name=Test", "-c", "user.email=test@loam.test"]
    g(remote, "init", "--bare", "-b", "main")
    g(work, "init", "-b", "main")
    g(work, "remote", "add", "origin", str(remote))
    (work / "manifest.json").write_text('{"name":"loam","version":"0.2.61"}\n', encoding="utf-8")
    (work / "docs" / "library").mkdir(parents=True)
    (work / "docs" / "library" / "README.md").write_text("Library 0.2.61\n", encoding="utf-8")
    (work / "docs" / "releases").mkdir(parents=True)
    (work / "docs" / "releases" / "signers").write_text("# none\n", encoding="utf-8")
    (work / "bin").mkdir()
    (work / "bin" / "library").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    g(work, "add", "-A")
    g(work, *ident, "commit", "-m", "Release 0.2.61")
    g(work, "tag", "0.2.61")

    # Preview commit (manifest stays 0.2.61)
    (work / "docs" / "library" / "README.md").write_text("Library 0.2.62-preview.1\n", encoding="utf-8")
    g(work, "add", "-A")
    g(work, *ident, "commit", "-m", "Preview fix")
    g(work, "tag", "0.2.62-preview.1")
    g(work, "push", "origin", "main", "--tags")

    # Clone at 0.2.62-preview.1 (detached, like install.sh --version 0.2.62-preview.1)
    subprocess.run(["git", "clone", "--quiet", "--branch", "0.2.62-preview.1", str(remote), str(clone)], check=True)
    # Seed vault library matching preview HEAD
    loam_skills.install_library(source=clone / "docs" / "library", dest=u_vault / "System" / "Loam")

    class FakeBox(up.Box):
        def library(self):
            loam_skills.install_library(source=clone / "docs" / "library", dest=u_vault / "System" / "Loam")
            return "installed"

        def units(self): return "ok"
        def agents(self): return "ok"
        def providers(self): return "ok"
        def provider_memory(self): return "ok"
        def broker(self): return "ok"
        def gateway(self): return "ok"
        def deploy(self): return "ok"
        def packages_needed(self): return False
        def packages(self): return "ok"
        def app(self): return "ok"
        def swap_needed(self): return False
        def swap(self): return "ok"
        def host(self): return "ok"

    with patch.object(up, "STATE", u_state), \
            patch.object(up, "LOG", u_state / "update.jsonl"), \
            patch.object(lc, "ROOT", clone), \
            patch.object(lc, "VAULT", u_vault), \
            patch.object(lc, "WORKSPACES", u_labs):
        # Preview tag is NOT listed as a release in remote_tags
        tags_before = up.remote_tags()
        cur = up.current()
        check("4/5 remote_tags ignores 0.2.62-preview.1",
              ("0.2.62-preview.1" in tags_before, list(tags_before.keys())),
              (False, ["0.2.61"]))
        check("5 preview install reads as stock with 0 local_commits",
              (cur["version"], cur["kind"], cur["local_commits"]),
              ("0.2.61", "stock", 0))

        # Now add a local fake 0.2.62 release on origin (never pushed anywhere real)
        (work / "manifest.json").write_text('{"name":"loam","version":"0.2.62"}\n', encoding="utf-8")
        (work / "docs" / "library" / "README.md").write_text("Library 0.2.62\n", encoding="utf-8")
        (work / "docs" / "releases" / "0.2.62.md").write_text(
            "## For your agent\n\nFirst-agent recovery shipped.\n\n## In the app\n\n- **Small:** Improved first-agent setup.\n",
            encoding="utf-8")
        g(work, "add", "-A")
        g(work, *ident, "commit", "-m", "Release 0.2.62")
        g(work, "tag", "0.2.62")
        g(work, "push", "origin", "main", "--tags")

        res = up.auto_run(scheduled=False, box=FakeBox(), idle_reader=lambda: [],
                          reexec=False, tell=False)
        cur_after = up.current()
        check("5 auto_run moves preview install cleanly to 0.2.62 as stock",
              (res.get("action"), cur_after["version"], cur_after["kind"], cur_after["local_commits"]),
              ("applied", "0.2.62", "stock", 0))


def main() -> int:
    test_broker_new_agent_states()
    test_schedule_xdg_and_inactive_timer_arming()
    test_adopted_disk_installer()
    test_preview_tag_updater()
    print(f"\n{'OK' if not FAILURES else f'{FAILURES} FAILED'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
