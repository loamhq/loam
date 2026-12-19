#!/usr/bin/env python3
"""Check plugin package validation, server discovery and gateway routing against fixture installations."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-plugin-servers-test-"))
YOURS = TMP / "plugins"
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_PLUGIN_SHIPPED"] = ""
os.environ["LOAM_PLUGINS_DIR"] = str(YOURS)
os.environ["LOAM_PLUGIN_STATE"] = str(TMP / "state")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ.pop("LOAM_PLUGIN_UNITS", None)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_plugins as P  # noqa: E402
import loam_plugin_servers as S  # noqa: E402

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:72}"
          f"{'  | ' + str(detail)[:300] if detail != '' else ''}")


def refuses(fn, says):
    try:
        fn()
    except (P.ManifestError, P.PluginError) as exc:
        return says in str(exc), str(exc)
    return False, "no refusal"


def plugin(pid, kind, extra="", files=None, root=YOURS):
    d = root / pid
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    (d / "PLUGIN.md").write_text(f"---\nid: {pid}\nname: {pid.title()}\nversion: 1.0.0\n"
                                 f"api: 0\nkind: [{kind}]\n{extra}---\n\n# {pid}\n")
    for rel, text in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    return d


def row(pid):
    return next(r for r in P.listing()["plugins"] if r["id"] == pid)


def manifest(text):
    data, _ = P.parse_frontmatter("---\n" + text + "---\n")
    return P.manifest_of(data, None)


# ---------------------------------------------------------------------------
# Kinds and fields
# ---------------------------------------------------------------------------

base = "id: x\nname: X\nversion: 1.0.0\napi: 0\n"
for kind in ("theme", "extension", "app", "agent", "skill"):
    m, _ = manifest(base + f"kind: [{kind}]\n")
    check(f"kind {kind} is read", m["kind"] == [kind], m["kind"])
check("an agent is a package alone",
      *refuses(lambda: manifest(base + "kind: [agent, extension]\n"), "an agent package is that alone"))
check("a skill is a package alone",
      *refuses(lambda: manifest(base + "kind: [theme, skill]\n"), "a skill package is that alone"))
check("an unknown kind names the five",
      *refuses(lambda: manifest(base + "kind: [widget]\n"), "theme, extension, app, agent or skill"))
m, w = manifest(base + "kind: [extension]\nserver: {run: node srv/index.js}\n")
check("server.run is read", m["server"] == {"run": "node srv/index.js"}, m.get("server"))
m, w = manifest(base + "kind: [extension]\nserver: python3 -m app\n")
check("server as a string is server.run", m["server"] == {"run": "python3 -m app"})
check("server with no run is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {port: 3}\n"), "server.run"))
check("server.run of two lines is refused",
      *refuses(lambda: manifest(base + 'kind: [extension]\nserver: {run: "a\\nb"}\n'), "server.run"))
m, w = manifest(base + "kind: [extension]\nserver: {run: x, memory: 1G}\n")
check("another server field is a warning, kept", m["server"].get("memory") == "1G"
      and any("server.memory" in x for x in w), w)

plugin("notes", "app", "icon: assets/icon.svg\n",
       {"server/main.py": "print('x')\n", "assets/icon.svg": "<svg/>"})
r = row("notes")
check("an app with server/ is listed, built here, off", (r["broken"], r["switch"], r["on"])
      == (None, "plugin", False), r.get("broken"))
check("its icon is kept", r.get("icon") == "assets/icon.svg", r.get("icon"))
path, ctype = P.file_for("notes", ["assets", "icon.svg"])
check("the files route serves the icon", ctype == "image/svg+xml", ctype)
check("server/ is still never served",
      *refuses(lambda: P.file_for("notes", ["server", "main.py"]), "nothing else"))
check("server_spec defaults to python3 server/main.py (on-demand)",
      P.server_spec(r) == {"run": "python3 server/main.py", "default": True, "always_on": False},
      P.server_spec(r))
m, w = manifest(base + "kind: [extension]\nserver: {always_on: true}\n")
check("server.always_on alone is allowed without warning", m["server"] == {"always_on": True} and w == [], (m, w))
check("server.always_on non-bool is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {always_on: yes}\n"), "server.always_on"))
m, w = manifest(base + "kind: [extension]\nserver: {memory_max: 2g}\n")
check("server.memory_max alone is allowed and canonicalized",
      m["server"] == {"memory_max": "2G"} and w == [], (m, w))
m, w = manifest(base + "kind: [extension]\nserver: {run: python3 server/main.py, memory_max: 8G}\n")
check("server.memory_max at 8G ceiling is accepted",
      m["server"] == {"run": "python3 server/main.py", "memory_max": "8G"} and w == [], (m, w))
check("server.memory_max above 8G ceiling is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {memory_max: 9G}\n"), "between 64M and 8G"))
check("server.memory_max above 8192M is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {memory_max: 8193M}\n"), "between 64M and 8G"))
check("server.memory_max below 64M is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {memory_max: 32M}\n"), "between 64M and 8G"))
check("server.memory_max bad format is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {memory_max: 1.5G}\n"), "server.memory_max"))
check("server.memory_max non-string is refused",
      *refuses(lambda: manifest(base + "kind: [extension]\nserver: {memory_max: 1024}\n"), "server.memory_max"))
check("memory_max_for defensively defaults to 512M on invalid/over-ceiling raw specs",
      (S.memory_max_for(None), S.memory_max_for({}), S.memory_max_for({"memory_max": "64G"}),
       S.memory_max_for({"memory_max": "16M"}), S.memory_max_for({"memory_max": "4g"}))
      == ("512M", "512M", "512M", "512M", "4G"))
plugin("bad-icon", "extension", "icon: ../x.png\n", {"page/main.js": ""})
check("an icon out of the folder is a warning and left out",
      "icon" not in row("bad-icon") and any("icon" in x for x in row("bad-icon")["warnings"]))
plugin("pageapp", "app", "", {"page/main.js": "export function activate(){}\n"})
check("an app with no server/ is broken", "no server/ to run" in (row("pageapp")["broken"] or ""),
      row("pageapp")["broken"])
plugin("nodeish", "extension", "", {"server/main.js": "//\n"})
check("server/main.js runs with node", P.server_spec(row("nodeish"))["run"] == "node server/main.js")
plugin("nothing", "extension", "", {"server/lib.py": "#\n"})
check("server/ with nothing to run: a warning and no spec",
      P.server_spec(row("nothing")) is None
      and any("nothing is run" in x for x in row("nothing")["warnings"]))
plugin("runless", "extension", "server: {run: python3 x.py}\n", {"page/main.js": ""})
check("server.run with no server/ folder: a warning",
      any("no server/ folder" in x for x in row("runless")["warnings"]))

plugin("ada", "agent", "", {"soul.md": "# Ada\n", "skills/write/SKILL.md": "x"})
r = row("ada")
check("an agent package with no memory is listed", r["broken"] is None, r["broken"])
check("...with switch listed, never on", (r["switch"], r["on"]) == ("listed", False))
check("...and no server, even with server/", P.server_spec({**r, "has": {"server": True}}) is None)
check("...its PATCH is a 409 that says why",
      *refuses(lambda: P.set_on("ada", True), "installs or runs none yet"))
plugin("iris", "agent", "", {"soul.md": "x", "memory/2026-11-01.md": "remembered"})
check("an agent carrying memory/ is broken",
      "never carries its memory" in (row("iris")["broken"] or ""), row("iris")["broken"])
plugin("loom", "agent", "", {"soul.md": "x", "notes/deep/MEMORY.md": "remembered"})
check("...and one carrying a MEMORY.md at any depth",
      "notes/deep/MEMORY.md" in (row("loom")["broken"] or ""), row("loom")["broken"])
plugin("writer", "skill", "", {})
check("a skill without SKILL.md: a warning", any("SKILL.md" in x for x in row("writer")["warnings"]))
plugin("writer", "skill", "", {"SKILL.md": "---\nname: writer\n---\n"})
check("a skill with SKILL.md is listed, switch listed",
      (row("writer")["broken"], row("writer")["switch"], row("writer")["warnings"])
      == (None, "listed", []))

# An agent package's install: previewed, never installed.
pkg = plugin("pax", "agent", "", {"soul.md": "x"}, root=TMP / "repo")
real_fetch = P.fetch
P.fetch = lambda src, into: {"folder": pkg, "source": {
    "kind": "link", "repo": "a/b", "path": "", "ref": "v1", "ref_kind": "tag",
    "commit": "0" * 40, "url": "https://github.com/a/b"}}
try:
    prev = P.install({"url": "a/b", "ref": "v1"})
    check("an agent package's preview: installable false, with why",
          prev.get("installable") is False and "installs none yet" in prev.get("why", ""), prev)
    ok, said = refuses(lambda: P.install({"url": "a/b", "ref": "v1",
                                          "confirm": prev["confirm"]}), "Nothing was installed")
    check("...its confirm installs nothing", ok and not (YOURS / "pax").exists(), said)
finally:
    P.fetch = real_fetch


# ---------------------------------------------------------------------------
# The supervisor, against a fake systemd
# ---------------------------------------------------------------------------

class FakeSystemd:
    def __init__(self):
        self.units = {}        # unit -> props
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        out, rc = "", 0
        if args[0] == "systemd-run":
            name = next(a.split("=", 1)[1] for a in args if a.startswith("--unit="))
            folder = next((a.split("=", 2)[2] for a in args
                           if a.startswith("--property=WorkingDirectory=")), "")
            self.units[name] = {"WorkingDirectory": folder,
                                "LoadState": "loaded", "ActiveState": "active",
                                "SubState": "running", "MainPID": "4242", "NRestarts": "0",
                                "Result": "success", "ActiveEnterTimestamp": "now",
                                "ExecMainStatus": "0"}
        elif args[:3] == ["systemctl", "--user", "show"]:
            names = [a for a in args[3:] if a.endswith(".service")]
            blocks = []
            for n in names:
                props = self.units.get(n, {"LoadState": "not-found", "ActiveState": "inactive",
                                           "SubState": "dead", "MainPID": "0",
                                           "NRestarts": "0", "Result": "success",
                                           "ActiveEnterTimestamp": "", "ExecMainStatus": "0"})
                blocks.append("\n".join(f"{k}={v}" for k, v in props.items()))
            out = "\n\n".join(blocks) + "\n"
        elif args[:3] == ["systemctl", "--user", "stop"]:
            u = self.units.get(args[3])
            if u and u["ActiveState"] != "failed":
                self.units.pop(args[3])
        elif args[:3] == ["systemctl", "--user", "reset-failed"]:
            self.units.pop(args[3], None)
        elif args[:3] == ["systemctl", "--user", "list-units"]:
            out = "".join(f"{n} {p['LoadState']} {p['ActiveState']} {p['SubState']} x\n"
                          for n, p in self.units.items())
        elif args[0] == "journalctl":
            out = "Traceback (most recent call last):\nValueError: boom\n"
        return type("Done", (), {"returncode": rc, "stdout": out, "stderr": ""})()

    def started(self):
        return [a for a in self.calls if a[0] == "systemd-run"]


fake = FakeSystemd()
S.run = fake

# Nothing is managed when Yours is not the box's own folder.
P.set_on("notes", True)
check("with Yours elsewhere and no LOAM_PLUGIN_UNITS, nothing starts", fake.started() == [])
check("...and its row says unmanaged", row("notes")["service"]["state"] == "unmanaged",
      row("notes").get("service"))

os.environ["LOAM_PLUGIN_UNITS"] = "1"
P.set_on("notes", False)
fake.calls.clear()
P.set_on("notes", True)
check("on-demand plugin on: stays asleep until woken (no eager systemd-run)",
      fake.started() == [] and row("notes")["service"]["state"] == "asleep",
      (fake.calls, row("notes").get("service")))
port = S.read_ports().get("notes", 0)
bport = S.read_backend_ports().get("notes", 0)
check("...allocates a front port (9100-9299) and paired backend port (9300-9499)",
      9100 <= port < 9300 and 9300 <= bport < 9500, (port, bport))

fake.calls.clear()
S.start("notes", P.wanted_servers()["notes"])
runs = fake.started()
check("wake/start: one transient unit is started", len(runs) == 1, fake.calls)
argv = runs[0] if runs else []
env = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in argv
       if a.startswith("--setenv=")}
props = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in argv
         if a.startswith("--property=")}
check("...named loam-plugin-notes.service", "--unit=loam-plugin-notes.service" in argv)
check("...capped at 512M, no swap, 256 tasks",
      (props.get("MemoryMax"), props.get("MemorySwapMax"), props.get("TasksMax"),
       env.get("LOAM_PLUGIN_MEMORY_MAX"))
      == ("512M", "0", "256", "512M"), (props, env.get("LOAM_PLUGIN_MEMORY_MAX")))
check("...NoNewPrivileges, Restart=on-failure, SuccessExitStatus, 5 starts in 60 s",
      (props.get("NoNewPrivileges"), props.get("Restart"), props.get("SuccessExitStatus"),
       props.get("StartLimitBurst"), props.get("StartLimitIntervalSec"))
      == ("yes", "on-failure", "SIGTERM 143", "5", "60"), props)
check("...in its own folder", props.get("WorkingDirectory") == str(YOURS / "notes"))
check("...run by sh -c, exec'd", argv[-4:] == ["--", "/bin/sh", "-c",
                                               "exec python3 server/main.py"], argv[-4:])
check("...listens on its backend port (9300-9499), same in LOAM_PLUGIN_PORT",
      int(env.get("PORT", 0)) == bport and env.get("LOAM_PLUGIN_PORT") == str(bport), env.get("PORT"))
check("...its id, folder, base, data and settings",
      (env.get("LOAM_PLUGIN_ID"), env.get("LOAM_PLUGIN_DIR"), env.get("LOAM_PLUGIN_BASE"),
       env.get("LOAM_PLUGIN_DATA"), env.get("LOAM_PLUGIN_SETTINGS"))
      == ("notes", str(YOURS / "notes"), "/x/notes/", str(YOURS / "_data" / "notes"),
          str(YOURS / "_settings" / "notes" / "settings.md")), env)
check("...the data and settings folders exist",
      (YOURS / "_data" / "notes").is_dir() and (YOURS / "_settings" / "notes").is_dir())
check("...the broker's URL and its token's file, never the token",
      env.get("LOAM_BROKER_URL", "").startswith("http://")
      and env.get("LOAM_BROKER_TOKEN_FILE", "").endswith("/token")
      and not any("TOKEN=" in a and "FILE" not in a for a in argv), env)
check("...and LOAM_PLUGIN_SERVICES_URL points to the loopback gateway endpoint",
      env.get("LOAM_PLUGIN_SERVICES_URL") == f"http://127.0.0.1:{S.GATEWAY_PORT}/v1/plugin-services",
      env.get("LOAM_PLUGIN_SERVICES_URL"))
import loam_contributions as C  # noqa: E402
check("plugin process _env() also receives LOAM_PLUGIN_SERVICES_URL",
      C._env({"id": "notes", "folder": YOURS / "notes",
              "settings": YOURS / "_settings" / "notes",
              "data": YOURS / "_data" / "notes"}).get("LOAM_PLUGIN_SERVICES_URL")
      == f"http://127.0.0.1:{S.GATEWAY_PORT}/v1/plugin-services")
svc = row("notes")["service"]
check("the row's service: running, wanted, front port, address and pid",
      (svc["state"], svc["wanted"], svc["port"], svc["url"], svc["pid"])
      == ("running", True, port, "/x/notes/", 4242), svc)
check("a running row carries no log unless asked", "log" not in svc)
check("one() carries the log", "log" in P.one("notes")["plugin"]["service"])

fake.calls.clear()
S.start("notes", P.wanted_servers()["notes"])
check("a second start of a running unit does nothing", fake.started() == [], fake.calls)
fake.calls.clear()
P.restart_server("notes")
check("restart: stopped, then started fresh",
      [a[2] for a in fake.calls if a[0] == "systemctl" and a[2] in ("stop", "reset-failed")]
      == ["stop", "reset-failed"] and len(fake.started()) == 1, fake.calls)
check("...on the same front port", S.read_ports()["notes"] == port)

for props_, want in ((dict(ActiveState="failed", SubState="failed"), "failing"),
                     (dict(ActiveState="activating", SubState="auto-restart"), "failing"),
                     (dict(ActiveState="activating", SubState="start"), "starting"),
                     (dict(ActiveState="active", SubState="running"), "running"),
                     (dict(LoadState="not-found"), "stopped")):
    got = S._state({"LoadState": "loaded", **props_})
    check(f"state of {props_}: {want}", got == want, got)

fake.units["loam-plugin-notes.service"].update(ActiveState="failed", SubState="failed",
                                               NRestarts="5", MainPID="0",
                                               Result="exit-code")
svc = row("notes")["service"]
check("a failing row: state failing, restarts and its last log lines",
      (svc["state"], svc["restarts"], svc["log"][-1:]) == ("failing", 5, ["ValueError: boom"]),
      svc)

P.set_on("notes", False)
check("off: the unit is gone, the row says stopped and not wanted",
      "loam-plugin-notes.service" not in fake.units
      and (row("notes")["service"]["state"], row("notes")["service"]["wanted"])
      == ("stopped", False), row("notes").get("service"))
P.set_on("notes", True)
check("on again: asleep (on-demand)", row("notes")["service"]["state"] == "asleep")

# remove stops the unit before the folder goes
order = []
real_stop = S.stop
S.stop = lambda pid: (order.append(("stop", (YOURS / pid).exists())), real_stop(pid))[1]
try:
    P.remove("notes")
finally:
    S.stop = real_stop
check("remove: its server stops while its folder is still there",
      order[:1] == [("stop", True)] and "loam-plugin-notes.service" not in fake.units, order)

# plugin declaring server.memory_max gets that cap in systemd-run, env, and status
plugin("heavy", "extension", "server: {run: python3 server/main.py, memory_max: 4G}\n",
       {"server/main.py": "#\n"})
P.set_on("heavy", True)
fake.calls.clear()
S.start("heavy", P.wanted_servers()["heavy"])
heavy_argv = fake.started()[0] if fake.started() else []
heavy_props = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in heavy_argv
               if a.startswith("--property=")}
heavy_env = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in heavy_argv
             if a.startswith("--setenv=")}
check("plugin declaring server.memory_max starts with that MemoryMax and LOAM_PLUGIN_MEMORY_MAX",
      (heavy_props.get("MemoryMax"), heavy_env.get("LOAM_PLUGIN_MEMORY_MAX"),
       row("heavy")["service"]["memory_max"]) == ("4G", "4G", "4G"),
      (heavy_props.get("MemoryMax"), heavy_env.get("LOAM_PLUGIN_MEMORY_MAX"), row("heavy")["service"]))
P.remove("heavy")

# reconcile: always_on starts eagerly, on-demand stays asleep
plugin("echo", "app", "server: {always_on: true}\n", {"server/main.py": "#\n"})
plugin("sleeper", "extension", "", {"server/main.py": "#\n"})
plugin("other", "extension", "server: {always_on: true}\n", {"server/main.py": "#\n"})
P.set_on("echo", True)
P.set_on("sleeper", True)
P.set_on("other", True)
fake.units.clear()                                  # as after a reboot
fake.units["loam-plugin-other.service"] = {"LoadState": "loaded", "ActiveState": "failed",
                                           "SubState": "failed", "MainPID": "0",
                                           "NRestarts": "5", "Result": "exit-code",
                                           "ActiveEnterTimestamp": "", "ExecMainStatus": "1"}
fake.units["loam-plugin-gone.service"] = dict(fake.units["loam-plugin-other.service"],
                                              ActiveState="active", SubState="running")
fake.calls.clear()
out = S.reconcile()
check("reconcile starts always_on unit that is not loaded and leaves on-demand asleep",
      out["started"] == ["echo"] and out["asleep"] == ["sleeper"], out)
echo_argv = fake.started()[0]
echo_props = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in echo_argv
              if a.startswith("--property=")}
echo_env = {a.split("=", 1)[1].split("=", 1)[0]: a.split("=", 2)[2] for a in echo_argv
            if a.startswith("--setenv=")}
check("...always_on unit uses Restart=always and front port (9100-9299)",
      echo_props.get("Restart") == "always" and int(echo_env.get("PORT", 0)) == S.read_ports()["echo"],
      (echo_props.get("Restart"), echo_env.get("PORT"), S.read_ports().get("echo")))
check("...leaves a failed one alone", "other" not in out["started"]
      and fake.units["loam-plugin-other.service"]["ActiveState"] == "failed")
check("...and stops one no longer wanted", out["stopped"] == ["gone"]
      and "loam-plugin-gone.service" not in fake.units, out)

# A running unit with the right name but the wrong working directory is stale.
fake.units["loam-plugin-echo.service"]["WorkingDirectory"] = "/tmp/a-test/plugins/echo"
fake.calls.clear()
out = S.reconcile()
check("reconcile restarts an always_on unit running from another folder than its plugin's",
      (out["moved"], fake.units["loam-plugin-echo.service"]["WorkingDirectory"])
      == (["echo"], str(YOURS / "echo")), (out, fake.units.get("loam-plugin-echo.service")))
fake.calls.clear()
check("...and leaves one in its own folder alone", S.reconcile()["moved"] == [] and not fake.started())

# an update restarts an always_on unit fresh, and resets a running on-demand unit to asleep
fake.calls.clear()
P._servers_follow("echo", restart=True)
check("an update restarts an always_on unit fresh, and no other",
      [a for a in fake.started()] and all("--unit=loam-plugin-echo.service" in a
                                          for a in fake.started())
      and "loam-plugin-other.service" in fake.units, fake.calls)
S.start("sleeper", P.wanted_servers()["sleeper"])
fake.calls.clear()
P._servers_follow("sleeper", restart=True)
check("an update stops a running on-demand unit so next request wakes fresh",
      "loam-plugin-sleeper.service" not in fake.units and not fake.started(), fake.calls)

# restart writes keys.env before systemd-run starts the unit (issue #46)
import loam_keys as K  # noqa: E402
plugin("keyed", "extension",
       "server: {always_on: true}\nkeys:\n  - provider: openai\n    why: test\n",
       {"server/main.py": "#\n"})
P.set_on("keyed", True)
K.keys_dir().mkdir(parents=True, exist_ok=True)
(K.keys_dir() / "openai.env").write_text("OPENAI_API_KEY=sk-restart-test\n")
kf = K.keys_file("keyed")
kf.unlink(missing_ok=True)
seen_keys_at_start: list[str | None] = []
_orig_run = S.run
def _spy_run(args):
    if args and args[0] == "systemd-run" and "--unit=loam-plugin-keyed.service" in args:
        seen_keys_at_start.append(kf.read_text() if kf.exists() else None)
    return _orig_run(args)
S.run = _spy_run
try:
    P.restart_server("keyed", "engineer")
finally:
    S.run = _orig_run
check("restart_server writes keys.env before systemd-run starts the unit",
      len(seen_keys_at_start) == 1 and seen_keys_at_start[0] is not None
      and "OPENAI_API_KEY=sk-restart-test" in seen_keys_at_start[0],
      seen_keys_at_start)
P.remove("keyed")
os.environ.pop("LOAM_PLUGIN_UNITS")


# ---------------------------------------------------------------------------
# The gateway, on loopback
# ---------------------------------------------------------------------------

seen = []


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        seen.append({"path": self.path, "prefix": self.headers.get("X-Forwarded-Prefix"),
                     "connection": self.headers.get("Connection")})
        body = json.dumps({"path": self.path, "port": self.server.server_port}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


ups = []
for _ in range(2):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ups.append(srv)
dead = free_port()
(TMP / "state").mkdir(exist_ok=True)
(TMP / "state" / "ports.json").write_text(json.dumps({"ports": {
    "echo": ups[0].server_port, "other": ups[1].server_port, "down": dead}}))

loader = importlib.machinery.SourceFileLoader("plugin_gateway", str(AGENTS / "bin" / "plugin-gateway"))
spec = importlib.util.spec_from_loader("plugin_gateway", loader)
gw = importlib.util.module_from_spec(spec)
loader.exec_module(gw)
gport = free_port()


def serve():
    async def main():
        server = await asyncio.start_server(gw.handle, "127.0.0.1", gport, limit=gw.HEAD_MAX)
        async with server:
            await server.serve_forever()
    asyncio.run(main())


threading.Thread(target=serve, daemon=True).start()
for _ in range(50):
    try:
        socket.create_connection(("127.0.0.1", gport), 0.2).close()
        break
    except OSError:
        time.sleep(0.05)

import http.client  # noqa: E402

c = http.client.HTTPConnection("127.0.0.1", gport, timeout=5)
c.request("GET", "/x/echo/hello/world?a=1&b=2")
resp = c.getresponse()
body = json.loads(resp.read())
check("/x/echo/hello/world?a=1&b=2 reaches the plugin as /hello/world?a=1&b=2",
      resp.status == 200 and body["path"] == "/hello/world?a=1&b=2", body)
check("...with X-Forwarded-Prefix /x/echo and Connection: close",
      (seen[-1]["prefix"], seen[-1]["connection"]) == ("/x/echo", "close"), seen[-1])
c.close()

c = http.client.HTTPConnection("127.0.0.1", gport, timeout=5)
c.request("GET", "/x/echo/")
a = json.loads(c.getresponse().read())
try:
    c.request("GET", "/x/other/two")
    b = json.loads(c.getresponse().read())
except (http.client.HTTPException, OSError):
    c.close()
    c = http.client.HTTPConnection("127.0.0.1", gport, timeout=5)
    c.request("GET", "/x/other/two")
    b = json.loads(c.getresponse().read())
check("two requests to two plugins each reach their own",
      (a["port"], a["path"], b["port"], b["path"])
      == (ups[0].server_port, "/", ups[1].server_port, "/two"), (a, b))
c.close()

for path, status, says in (("/x/echo", 308, "/x/echo/"),
                           ("/x/ghost/", 404, "no plugin 'ghost'"),
                           ("/elsewhere", 404, "/x/<id>/"),
                           ("/x/../v1/plugin-services", 404, "/x/<id>/"),
                           ("/x/down/", 502, "not answering")):
    c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
    c.request("GET", path)
    r = c.getresponse()
    text = r.read().decode()
    loc = r.getheader("Location")
    check(f"{path}: {status}", r.status == status and says in (text + (loc or "")),
          (r.status, text.strip(), loc))
    c.close()

# Token-free loopback service discovery on the plugin gateway (2026-12-04)
plugin("svc-alpha", "extension",
       "contributes:\n  plugin.service:\n    - interface: demo.alpha\n      version: 2\n      mount: /svc\n",
       {"server/main.py": "print('a')\n"})
plugin("svc-beta", "extension",
       "contributes:\n  plugin.service:\n    - interface: demo.beta\n      version: 1\n      mount: /beta\n",
       {"server/main.py": "print('b')\n"})
P.set_on("svc-alpha", True)
P.set_on("svc-beta", True)
(TMP / "state" / "ports.json").write_text(json.dumps({"ports": {
    "echo": ups[0].server_port, "other": ups[1].server_port, "down": dead,
    "svc-alpha": 9181, "svc-beta": 9182}}))

# Legacy gateway.json without a "services" key must refresh on demand.
S.write_gateway_state({}, None)
future_t = time.time() + 10
os.utime(S.gateway_state_path(), (future_t, future_t))

c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
c.request("GET", "/v1/plugin-services")
r = c.getresponse()
all_svcs = json.loads(r.read())
check("gateway GET /v1/plugin-services works without bearer token and matches services_for()",
      r.status == 200 and all_svcs == {"services": C.services_for()}
      and len(all_svcs["services"]) == 2
      and r.getheader("Access-Control-Allow-Origin") is None
      and r.getheader("Cache-Control") == "no-store",
      (r.status, all_svcs))
c.close()

c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
c.request("GET", "/v1/plugin-services?interface=demo%2Ealpha")
r = c.getresponse()
one_svc = json.loads(r.read())
check("gateway GET /v1/plugin-services?interface=... filters and decodes exact match",
      r.status == 200 and one_svc == {"services": [{
          "plugin": "svc-alpha", "interface": "demo.alpha", "version": 2,
          "mount": "/svc", "url": "http://127.0.0.1:9181/svc",
      }]},
      (r.status, one_svc))
c.close()

c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
c.request("GET", "/v1/plugin-services?interface=demo.missing")
r = c.getresponse()
empty_svc = json.loads(r.read())
check("gateway GET /v1/plugin-services?interface=demo.missing returns empty list",
      r.status == 200 and empty_svc == {"services": []}, (r.status, empty_svc))
c.close()

# Turning a plugin off removes it immediately from gateway discovery.
P.set_on("svc-beta", False)
c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
c.request("GET", "/v1/plugin-services")
r = c.getresponse()
after_off = json.loads(r.read())
check("turning a plugin off drops it from gateway /v1/plugin-services",
      r.status == 200 and [s["plugin"] for s in after_off["services"]] == ["svc-alpha"],
      (r.status, after_off))
c.close()

# Method & header guards (GET only; reject non-loopback Host, Origin, cross-site Sec-Fetch-Site).
c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
c.request("POST", "/v1/plugin-services", body=b"{}")
r = c.getresponse()
r.read()
check("gateway POST /v1/plugin-services refused with 405 and Allow: GET",
      r.status == 405 and r.getheader("Allow") == "GET", (r.status, r.getheader("Allow")))
c.close()

for label, hdrs in (
    ("non-loopback Host", {"Host": "rebind.example:8933"}),
    ("browser Origin", {"Host": f"127.0.0.1:{gport}", "Origin": "https://other.example"}),
    ("cross-site Sec-Fetch-Site", {"Host": f"127.0.0.1:{gport}", "Sec-Fetch-Site": "cross-site"}),
):
    c = http.client.HTTPConnection("127.0.0.1", gport, timeout=8)
    c.putrequest("GET", "/v1/plugin-services", skip_host=True)
    for k, v in hdrs.items():
        c.putheader(k, v)
    c.endheaders()
    r = c.getresponse()
    r.read()
    check(f"gateway /v1/plugin-services rejects {label} with 403", r.status == 403, r.status)
    c.close()

# Share door never exposes /v1/plugin-services.
dport = free_port()
def serve_door():
    async def main():
        dserver = await asyncio.start_server(gw.door, "127.0.0.1", dport, limit=gw.HEAD_MAX)
        async with dserver:
            await dserver.serve_forever()
    asyncio.run(main())

threading.Thread(target=serve_door, daemon=True).start()
for _ in range(50):
    try:
        socket.create_connection(("127.0.0.1", dport), 0.2).close()
        break
    except OSError:
        time.sleep(0.05)

c = http.client.HTTPConnection("127.0.0.1", dport, timeout=8)
c.request("GET", "/v1/plugin-services")
r = c.getresponse()
r.read()
check("share door port returns 404 on /v1/plugin-services", r.status == 404, r.status)
c.close()

for s in ups:
    s.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
