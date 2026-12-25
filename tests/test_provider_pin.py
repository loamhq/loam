#!/usr/bin/env python3
"""lib/loam_pins.py: the provider CLIs at the release's pin, offline.

1. The pin is one table, well formed: a version per provider, and for
   Antigravity a build address and SHA-512 per platform.
2. ``apply`` on a box at release A's pin, then at release B's (a different
   pin): B's build is installed beside A's, checked by its own --version,
   the link moved; A's is kept; a second apply moves nothing; a dry run
   moves nothing; a build whose --version is wrong does not get the link.
3. ``drift`` names a link off its pin, and nothing when it is on it.
4. The follower's units are retired: gone from systemd/, listed in
   ``loam_units.RETIRED``, and ``retire`` disables and removes them.
5. Every lane's environment turns both CLIs' own updaters off.

Builds are shell scripts that print a version; nothing is downloaded.

Run: python3 tests/test_provider_pin.py
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))
import loam_pins as pins  # noqa: E402
import loam_units  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="test-provider-pin-"))
results: list[bool] = []


def check(label: str, got, want=True) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + ("" if ok else f"  | got {got!r}, want {want!r}"))


# -- 1: the pin --------------------------------------------------------------------
check("one entry per provider the box runs",
      sorted(pins.PINS), ["antigravity", "claude-code", "codex", "opencode"])
check("each pin is a version",
      all(pins.is_version(v["version"]) for v in pins.PINS.values()))
agy = pins.PINS["antigravity"]["builds"]
check("Antigravity's pin names its build for linux-x64 and linux-arm64",
      sorted(agy), ["linux-arm64", "linux-x64"])
check("...each by an https address that carries the version, and a SHA-512",
      all(b["url"].startswith("https://") and pins.PINS["antigravity"]["version"] in b["url"]
          and re.fullmatch(r"[0-9a-f]{128}", b["sha512"]) for b in agy.values()))
oc_builds = pins.PINS["opencode"]["builds"]
check("OpenCode's pin names its build for linux-x64 and linux-arm64",
      sorted(oc_builds), ["linux-arm64", "linux-x64"])
check("...each by an https address that carries the version, and a SHA-256",
      all(b["url"].startswith("https://") and pins.PINS["opencode"]["version"] in b["url"]
          and re.fullmatch(r"[0-9a-f]{64}", b["sha256"]) for b in oc_builds.values()))
check("the classes cover the pin", sorted(c.name for c in pins.PROVIDERS), sorted(pins.PINS))


# -- 2: apply, release A then release B ----------------------------------------------
class Fake(pins.Provider):
    name, label = "claude-code", "Claude Code"
    lie: set[str] = set()
    installs: list[str] = []

    def __init__(self, link=None, versions=None):
        super().__init__(TMP / "bin" / "claude", TMP / "versions")

    def build(self, version):
        return self.versions / version

    def stage(self, version, dest):
        self.installs.append(version)
        says = "9.9.9" if version in self.lie else version
        dest.write_text(f"#!/bin/sh\necho '{says} (Claude Code)'\n")
        dest.chmod(0o755)


real_providers, real_pins = pins.PROVIDERS, dict(pins.PINS)
pins.PROVIDERS = (Fake,)
try:
    pins.PINS["claude-code"] = {"version": "2.1.300"}      # release A
    rows = pins.apply()
    p = Fake()
    check("A: the pinned build installed and the link at it",
          (rows[0]["moved"], rows[0]["installed"], p.live(), p.version_of(p.link)),
          (True, True, "2.1.300", "2.1.300"))
    check("A: the link is a symlink into versions/", os.readlink(p.link), str(p.build("2.1.300")))

    rows = pins.apply()
    check("A again: nothing moves, nothing installs",
          (rows[0]["moved"], rows[0]["installed"], Fake.installs), (False, False, ["2.1.300"]))

    pins.PINS["claude-code"] = {"version": "2.1.310"}      # release B, another pin
    dry = pins.apply(dry=True)
    check("B, dry run: says what it would do and moves nothing",
          (dry[0]["would"], p.live(), Fake.installs),
          ("install 2.1.310 beside and move the link", "2.1.300", ["2.1.300"]))
    check("drift names the link off the new pin",
          len(pins.drift()) == 1 and "pins 2.1.310" in pins.drift()[0])

    rows = pins.apply()
    check("B: the new pin's build installed beside, the link moved to it",
          (rows[0]["before"], rows[0]["after"], rows[0]["installed"], p.version_of(p.link)),
          ("2.1.300", "2.1.310", True, "2.1.310"))
    check("B: A's build is kept beside it", p.installed(), ["2.1.300", "2.1.310"])
    check("drift: nothing, once the box is at the pin", pins.drift(), [])

    for v in ("2.1.290", "2.1.295"):
        Fake().install(v)
    pins.apply()
    check(f"prune: the pin and the {pins.KEEP_OTHERS} highest others kept",
          p.installed(), ["2.1.295", "2.1.300", "2.1.310"])

    Fake.lie = {"2.1.320"}
    pins.PINS["claude-code"] = {"version": "2.1.320"}
    rows = pins.apply()
    check("a build whose own --version is not the pin never gets the link",
          (bool(rows[0]["error"]), "9.9.9" in rows[0]["error"], p.live()),
          (True, True, "2.1.310"))

    shutil.rmtree(TMP / "bin")
    check("a provider not on the box is not drift", pins.drift(), [])
finally:
    pins.PROVIDERS = real_providers
    pins.PINS.clear()
    pins.PINS.update(real_pins)


# -- 3: repairing a wrong or unreadable build at the pinned path (loamhq/loam#55) -----
class FakeAgy(pins.Provider):
    name, label = "antigravity", "Antigravity"
    mode = "ok"  # "ok", "fail", "wrong", "unreadable"

    def __init__(self, link=None, versions=None):
        super().__init__(TMP / "agy-bin" / "agy", TMP / "agy-versions")

    def build(self, version):
        return self.versions / version / "agy"

    def stage(self, version, dest):
        if self.mode == "fail":
            raise OSError("download failed")
        dest.mkdir()
        if self.mode == "wrong":
            body = "#!/bin/sh\necho '1.6.3'\n"
        elif self.mode == "unreadable":
            body = "#!/bin/sh\nexit 1\n"
        else:
            body = f"#!/bin/sh\necho '{version}'\n"
        (dest / "agy").write_text(body)
        (dest / "agy").chmod(0o755)


class FakeCodex(pins.Provider):
    name, label = "codex", "Codex"
    mode = "ok"

    def __init__(self, link=None, versions=None):
        super().__init__(TMP / "codex-bin" / "codex", TMP / "codex-versions")

    def build(self, version):
        return self.versions / version / "node_modules" / ".bin" / "codex"

    def stage(self, version, dest):
        if self.mode == "fail":
            raise RuntimeError("npm install exited 1")
        bin_dir = dest / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True)
        (dest / "node_modules" / "marker").write_text(version)
        (bin_dir / "codex").write_text(f"#!/bin/sh\necho 'codex-cli {version}'\n")
        (bin_dir / "codex").chmod(0o755)


pins.PROVIDERS = (FakeAgy,)
try:
    pins.PINS["antigravity"] = {"version": "1.5.12"}
    agy_p = FakeAgy()
    # Reproduce report: versions/1.5.12/agy self-updated in place to 1.6.3, link points at it.
    agy_p.build("1.5.12").parent.mkdir(parents=True, exist_ok=True)
    agy_p.build("1.5.12").write_text("#!/bin/sh\necho '1.6.3'\n")
    agy_p.build("1.5.12").chmod(0o755)
    agy_p.repoint("1.5.12")

    check("repair: drift flags wrong build at pinned path",
          len(pins.drift()) == 1 and "1.6.3" in pins.drift()[0] and "1.5.12" in pins.drift()[0])
    dry = pins.apply(dry=True)
    check("repair: dry run says reinstall and leaves wrong build untouched",
          (dry[0]["would"], agy_p.version_of(agy_p.link)),
          ("reinstall 1.5.12 and move the link", "1.6.3"))

    FakeAgy.mode = "fail"
    rows = pins.apply()
    check("repair: staging failure keeps existing executable untouched and explains why",
          (bool(rows[0]["error"]), "download failed" in rows[0]["error"],
           agy_p.version_of(agy_p.build("1.5.12")),
           [x.name for x in agy_p.versions.iterdir() if x.name.startswith(".")]),
          (True, True, "1.6.3", []))

    FakeAgy.mode = "wrong"
    rows = pins.apply()
    check("repair: bad staged --version keeps existing executable untouched and explains why",
          (bool(rows[0]["error"]), "staged replacement" in rows[0]["error"],
           agy_p.version_of(agy_p.build("1.5.12")),
           [x.name for x in agy_p.versions.iterdir() if x.name.startswith(".")]),
          (True, True, "1.6.3", []))

    FakeAgy.mode = "ok"
    rows = pins.apply()
    check("repair: apply stages, verifies, and swaps pinned build into place",
          (rows[0]["error"], rows[0]["installed"], rows[0]["moved"],
           agy_p.version_of(agy_p.link), pins.drift(),
           [x.name for x in agy_p.versions.iterdir() if x.name.startswith(".")]),
          (None, True, True, "1.5.12", [], []))

    # Unreadable binary at the pinned path is also repaired.
    agy_p.build("1.5.12").write_text("#!/bin/sh\nexit 1\n")
    agy_p.build("1.5.12").chmod(0o755)
    rows = pins.apply()
    check("repair: unreadable binary at pinned path is replaced",
          (rows[0]["error"], rows[0]["installed"], agy_p.version_of(agy_p.link)),
          (None, True, "1.5.12"))

    # Multi-file directory layout (Codex): wrong build replaced, failure preserves old tree.
    pins.PROVIDERS = (FakeCodex,)
    pins.PINS["codex"] = {"version": "0.170.0"}
    codex_p = FakeCodex()
    codex_p.build("0.170.0").parent.mkdir(parents=True, exist_ok=True)
    (codex_p.entry("0.170.0") / "node_modules" / "marker").write_text("stale")
    codex_p.build("0.170.0").write_text("#!/bin/sh\necho 'codex-cli 0.171.0'\n")
    codex_p.build("0.170.0").chmod(0o755)
    codex_p.repoint("0.170.0")

    FakeCodex.mode = "fail"
    rows = pins.apply()
    check("repair (dir tree): staging failure leaves existing tree untouched",
          (bool(rows[0]["error"]), codex_p.version_of(codex_p.link),
           (codex_p.entry("0.170.0") / "node_modules" / "marker").read_text()),
          (True, "0.171.0", "stale"))

    FakeCodex.mode = "ok"
    rows = pins.apply()
    check("repair (dir tree): apply swaps directory tree cleanly",
          (rows[0]["error"], codex_p.version_of(codex_p.link),
           (codex_p.entry("0.170.0") / "node_modules" / "marker").read_text(),
           [x.name for x in codex_p.versions.iterdir() if x.name.startswith(".")]),
          (None, "0.170.0", "0.170.0", []))
finally:
    pins.PROVIDERS = real_providers
    pins.PINS.clear()
    pins.PINS.update(real_pins)



# -- 4: the follower's units are retired -------------------------------------------------
check("no follower unit in systemd/",
      sorted(p.name for p in (AGENTS / "systemd").glob("loam-provider-follow.*")), [])
FOLLOWER = ["loam-provider-follow.service", "loam-provider-follow.timer"]
check("...and both listed as retired", sorted(u for u in loam_units.RETIRED if u in FOLLOWER),
      FOLLOWER)
check("no follower code left", [p for p in ("bin/provider-follow", "lib/loam_follow.py")
                                if (AGENTS / p).exists()], [])
units = TMP / "units"
(units / "timers.target.wants").mkdir(parents=True)
for u in FOLLOWER:
    (units / u).write_text("[Unit]\n")
os.symlink(units / "loam-provider-follow.timer",
           units / "timers.target.wants" / "loam-provider-follow.timer")
calls = []
gone = loam_units.retire(unit_dir=units, run=lambda *a: calls.append(a))
check("retire: both found, the timer first",
      gone, ["loam-provider-follow.timer", "loam-provider-follow.service"])
check("...disabled and stopped, reloaded",
      calls[:2] + [calls[2]], [("disable", "--now", "loam-provider-follow.timer"),
                               ("disable", "--now", "loam-provider-follow.service"),
                               ("daemon-reload",)])
check("...the files and the enable link removed",
      sorted(str(p.relative_to(units)) for p in units.rglob("*") if not p.is_dir()), [])
check("...and a second run finds nothing", loam_units.retire(unit_dir=units, run=calls.append), [])


# -- 5: the CLIs' own updaters off in every lane ----------------------------------------------
AGY_OFF = "AGY_CLI_DISABLE_AUTO_UPDATE=true"
static = loam_units.rendered(AGENTS / "systemd")
for unit in ("loam-session-broker.service", "loam-reviewer.service"):
    check(f"{unit}: both updaters off",
          "Environment=DISABLE_AUTOUPDATER=1" in static[unit]
          and f"Environment={AGY_OFF}" in static[unit])
# Compare both reflection and cron services against the reconciler's renderer.
import loam_cron  # noqa: E402
for kind, name in (("reflection", "reflection"), ("recurring", "digest")):
    service = loam_cron.render_units(loam_cron.Cron(
        agent="ada", display="Ada", name=name, workspace=Path("/w"),
        path=Path(f"/w/crons/{name}.md"), schedule_text="daily at 03:00 PT",
        oncalendar="*-*-* 03:00:00 America/Los_Angeles", enabled=True,
        body_chars=10, kind=kind))[0]
    check(f"lib/loam_cron.py: the {kind} service turns both off",
          "Environment=DISABLE_AUTOUPDATER=1" in service
          and f"Environment={AGY_OFF}" in service)
check("bin/engineer-job: a job's unit turns Antigravity's off",
      f'"--setenv={AGY_OFF}"' in (AGENTS / "bin" / "engineer-job").read_text())
import loam_antigravity  # noqa: E402
check("loam_antigravity.env(): every agy child has it, as `true`",
      loam_antigravity.env({}).get("AGY_CLI_DISABLE_AUTO_UPDATE"), "true")
check("SELF_UPDATE_OFF says the same", pins.SELF_UPDATE_OFF,
      {"DISABLE_AUTOUPDATER": "1", "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
       "OPENCODE_DISABLE_AUTOUPDATE": "1"})


# -- 6: OpenCode pre-upgrade SQLite DB backup ---------------------------------------------
class FakeOpenCode(pins.OpenCode):
    def __init__(self, link=None, versions=None, db_path=None):
        super().__init__(
            link or TMP / "oc-bin" / "opencode",
            versions or TMP / "oc-versions",
            db_path or TMP / "oc-state" / "data" / "opencode" / "opencode.db",
        )

    def stage(self, version, dest):
        dest.mkdir()
        (dest / "opencode").write_text(f"#!/bin/sh\necho 'opencode v{version}'\n")
        (dest / "opencode").chmod(0o755)


oc_db = TMP / "oc-state" / "data" / "opencode" / "opencode.db"
oc_db.parent.mkdir(parents=True, exist_ok=True)
con = sqlite3.connect(str(oc_db))
con.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY)")
con.execute("INSERT INTO session_v2 VALUES ('ses_orig')")
con.commit()
con.close()

pins.PROVIDERS = (FakeOpenCode,)
try:
    pins.PINS["opencode"] = {"version": "2.5.1"}
    pins.apply()
    backups_dir = TMP / "oc-state" / "backups"
    check("opencode backup: fresh install creates no pre-upgrade backup",
          not backups_dir.exists())

    pins.PINS["opencode"] = {"version": "2.6.7"}
    rows = pins.apply()
    b1 = backups_dir / "opencode-2.5.1-pre-2.6.7.db"
    b1_con = sqlite3.connect(str(b1))
    b1_rows = b1_con.execute("SELECT id FROM session_v2").fetchall()
    b1_con.close()
    check("opencode backup: forward upgrade saves verified 0600 SQLite backup",
          (rows[0]["error"], rows[0]["moved"], b1.is_file(),
           b1.stat().st_mode & 0o777, b1_rows),
          (None, True, True, 0o600, [("ses_orig",)]))

    # Downgrading back to 2.5.1 leaves the pre-upgrade backup intact and adds no downgrade snapshot.
    pins.PINS["opencode"] = {"version": "2.5.1"}
    rows = pins.apply()
    check("opencode backup: downgrade does not clobber or create a downgrade snapshot",
          (rows[0]["error"], sorted(p.name for p in backups_dir.glob("*.db"))),
          (None, ["opencode-2.5.1-pre-2.6.7.db"]))

    # Retention prunes oldest backups beyond KEEP_DB_BACKUPS.
    for old_v, new_v in (("2.6.7", "2.7.0"), ("2.7.0", "2.8.0"), ("2.8.0", "2.9.0")):
        pins.PINS["opencode"] = {"version": old_v}
        pins.apply()
        pins.PINS["opencode"] = {"version": new_v}
        pins.apply()
    kept = sorted(p.name for p in backups_dir.glob("opencode-*-pre-*.db"))
    check("opencode backup: retention keeps the latest KEEP_DB_BACKUPS snapshots",
          (len(kept), "opencode-2.8.0-pre-2.9.0.db" in kept),
          (pins.OpenCode.KEEP_DB_BACKUPS, True))
finally:
    pins.PROVIDERS = real_providers
    pins.PINS.clear()
    pins.PINS.update(real_pins)


# -- 7: provider-pin test fails when a pinned build reports the wrong version ------------
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
_pp_loader = importlib.machinery.SourceFileLoader("provider_pin_cli", str(AGENTS / "bin" / "provider-pin"))
_pp_spec = importlib.util.spec_from_loader("provider_pin_cli", _pp_loader)
_pp = importlib.util.module_from_spec(_pp_spec)
_pp_loader.exec_module(_pp)

pins.PROVIDERS = (Fake,)
try:
    Fake.lie = {"2.1.999"}
    pins.PINS["claude-code"] = {"version": "2.1.999"}
    check("provider-pin test exits 1 when a provider's pinned build reports the wrong version",
          _pp.cmd_test(None), 1)
finally:
    Fake.lie = set()
    pins.PROVIDERS = real_providers
    pins.PINS.clear()
    pins.PINS.update(real_pins)

shutil.rmtree(TMP, ignore_errors=True)
print()
print("FAILURES:", results.count(False))
sys.exit(1 if False in results else 0)
