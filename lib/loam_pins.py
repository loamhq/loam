"""The provider CLIs this release of Loam was tested with, and putting them
on the box.

**``PINS`` is the one place.** A release names the build of each CLI it was
tested with here. A fresh install (``bin/loam-install``, step 7) and an
update to a new release (``lib/loam_update.py``, the ``providers`` step) put
exactly these builds on the box, and nothing else moves a CLI between
releases: no timer, no follower, no CLI updating itself (each lane's
environment turns the CLIs' own updaters off; ``SELF_UPDATE_OFF``). The
owner, 2026-11-19, on each release carrying the versions it was tested with
and a new version arriving with the next release: "Sgtm". It replaced the
daily follower of 2026-11-11 (``provider-follow``), which twice in the week
of 11-16 read Loam's own wake failures as a bad Claude Code build, rolled
back, and restarted everything overnight.

**Moving a pin** is a change to ``PINS`` and nothing else. ``bin/provider-pin
test`` installs the pinned builds beside the live ones and runs the live
parity tests with every CLI path pointed at them by their full paths, so a
branch that moves a pin is tested on the new build before it lands, with the
links untouched. Once landed, ``bin/provider-pin apply`` on a box (or ``loam
update`` on an install) moves the links.

**The layout**, one per provider: a versioned build under ``versions/``
beside the others, and the link the lanes run (``~/.local/bin/<cli>``)
pointing at one of them. A build is installed beside, checked by its own
``--version``, and only then is the link moved, atomically.

**Antigravity** has no install-a-version: its release server answers only
its latest build. Its pin is therefore the build's own address and SHA-512,
read off that server's manifest the day the pin was set, and the install
fetches that file and checks it. While Google keeps the file, the pin
installs; once it does not, an install of this release fails at that step
and says so (it never quietly takes the latest). Its own updater is off in
every lane (``AGY_CLI_DISABLE_AUTO_UPDATE=true``; ``1`` is not read, found
2026-11-19 off its log), but an ``agy`` the owner runs by hand in a shell
without the variable can still update itself: ``bin/check-drift`` reports a
link whose ``--version`` is not the pin, and ``provider-pin apply`` puts it
back.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

import loam_config as lc

# --- the pin ------------------------------------------------------------------

# The builds this release was tested with. Claude Code 2.1.358, Codex 0.180.0,
# Antigravity 1.6.4, and OpenCode 2.6.7 set 2026-12-24 (Claude Code moved for
# Opus 5.6 and Sonnet 5.6 in 2.1.354 plus 2.1.355-2.1.358 bug fixes).
PINS = {
    "claude-code": {"version": "2.1.358"},
    "codex": {"version": "0.180.0"},
    "antigravity": {
        "version": "1.6.4",
        # From https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/<os>_<goarch>.json
        # (linux_amd64.json and linux_arm64.json)
        "builds": {
            "linux-x64": {
                "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
                       "1.6.4-4620199824064512/linux-x64/cli_linux_x64.tar.gz",
                "sha512": "ec5844c3130cd78b9ccdb10ec9bf6f6ec960933b4cc3efe7c23c6a80b4635591"
                          "d2a4b3cc9d8e25c5afe0b60adddca3452cbea67112bade42f09240ad5e1d3272",
            },
            "linux-arm64": {
                "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
                       "1.6.4-4620199824064512/linux-arm/cli_linux_arm64.tar.gz",
                "sha512": "4ccca64dd7eb8aafcc0513350f4d7f3b46c71c2a71751eca329a0c492b4c59fe"
                          "627d9e741786dcba0fb02c70143747392eb1380573ce0629690868afee409265",
            },
        },
    },
    "opencode": {
        "version": "2.6.7",
        # From https://github.com/anomalyco/opencode/releases/tag/v2.6.7 (SHA256SUMS)
        "builds": {
            "linux-x64": {
                "url": "https://github.com/anomalyco/opencode/releases/download/"
                       "v2.6.7/opencode-linux-x64.tar.gz",
                "sha256": "528ca8f31e1260ac12e3a1898227637fec5254fd0286f0b56dbe740b8ba87217",
            },
            "linux-arm64": {
                "url": "https://github.com/anomalyco/opencode/releases/download/"
                       "v2.6.7/opencode-linux-arm64.tar.gz",
                "sha256": "0dfa90d9c80b232d017b6d14432306e47ed491eb9e99efdf2a8c2b4e261ee184",
            },
        },
    },
}

# What turns each CLI's own updater off, in every lane's environment (the
# units, the broker's children, engineer jobs). Claude Code's was already
# there; Antigravity's since 2026-11-19; OpenCode's since 2026-11-28. Codex
# installed from npm does not update itself.
SELF_UPDATE_OFF = {
    "DISABLE_AUTOUPDATER": "1",
    "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    "OPENCODE_DISABLE_AUTOUPDATE": "1",
}

# Builds kept on disk besides the pinned one: the most recent others, so a
# rollback of a release (`loam update rollback`) finds its pin still there.
KEEP_OTHERS = 2

VERSION_RE = re.compile(r"^\d+(\.\d+)*$")


def vkey(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


def is_version(text: str | None) -> bool:
    return bool(text and VERSION_RE.match(text))


def arch() -> str:
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64",
            "arm64": "arm64"}.get(platform.machine(), platform.machine())


def fetch(url: str, timeout: float = 600) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "loam-provider-pin"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _partial(versions: Path, version: str) -> Path:
    return versions / f".{version}.pin-partial-{os.getpid()}"


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _swap(staged: Path, entry: Path, staged_bin: Path, target_bin: Path) -> None:
    """Swap a verified staged build into ``entry`` atomically where possible."""
    entry_is_dir = entry.is_dir() and not entry.is_symlink()
    staged_is_dir = staged.is_dir() and not staged.is_symlink()
    if staged_is_dir and entry_is_dir:
        # Single-binary directory layout (Antigravity, OpenCode): replace the
        # executable in place with one atomic rename, then drop the staging dir.
        if (list(staged.iterdir()) == [staged_bin]
                and staged_bin.is_file() and not staged_bin.is_symlink()
                and not (target_bin.is_dir() and not target_bin.is_symlink())):
            os.replace(staged_bin, target_bin)
            shutil.rmtree(staged, ignore_errors=True)
            return
    if entry_is_dir or (staged_is_dir and (entry.exists() or entry.is_symlink())):
        backup = entry.with_name(f".{entry.name}.pin-old-{os.getpid()}")
        _remove_path(backup)
        os.replace(entry, backup)
        try:
            os.replace(staged, entry)
        except BaseException:
            os.replace(backup, entry)
            raise
        _remove_path(backup)
        return
    os.replace(staged, entry)


# --- one provider ---------------------------------------------------------------

class Provider:
    """One CLI: its link, its builds beside each other, and how to install one."""
    name = ""
    label = ""

    def __init__(self, link: Path, versions: Path) -> None:
        self.link, self.versions = Path(link), Path(versions)

    @property
    def pin(self) -> str:
        return PINS[self.name]["version"]

    def build(self, version: str) -> Path:
        """A version's binary, by its full path."""
        raise NotImplementedError

    def entry(self, version: str) -> Path:
        """What lives in ``versions/`` for a version."""
        return self.versions / version

    def stage(self, version: str, dest: Path) -> None:
        """Install ``version`` into ``dest`` (a path beside ``self.entry(version)``)
        without touching ``self.entry(version)`` or ``self.link``."""
        raise NotImplementedError

    def install(self, version: str) -> None:
        self.versions.mkdir(parents=True, exist_ok=True)
        partial = _partial(self.versions, version)
        _remove_path(partial)
        try:
            self.stage(version, partial)
            entry = self.entry(version)
            target = self.build(version)
            rel = target.relative_to(entry)
            _swap(partial, entry, partial / rel, target)
        except BaseException:
            _remove_path(partial)
            raise

    def live(self) -> str | None:
        """The version the link points at, or None (no link, or not one of ours)."""
        try:
            target = Path(os.readlink(self.link))
        except OSError:
            return None
        if not target.is_absolute():
            target = self.link.parent / target
        try:
            rel = target.relative_to(self.versions)
        except ValueError:
            return None
        return rel.parts[0] if rel.parts else None

    def installed(self) -> list[str]:
        try:
            return sorted((p.name for p in self.versions.iterdir()
                           if is_version(p.name) and self.build(p.name).exists()),
                          key=vkey)
        except OSError:
            return []

    def version_of(self, binary: Path) -> str | None:
        try:
            done = subprocess.run([str(binary), "--version"], capture_output=True,
                                  text=True, timeout=60, stdin=subprocess.DEVNULL,
                                  env={**os.environ, **SELF_UPDATE_OFF})
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"\d+\.\d+\.\d+", done.stdout)
        return m.group(0) if done.returncode == 0 and m else None

    def present(self) -> bool:
        """This CLI is on the box at all (a link or a file where the lanes run it)."""
        return self.link.exists() or self.link.is_symlink()

    def ensure(self, version: str | None = None) -> Path:
        """The build of ``version`` (default: the pin) on disk, installed
        beside the others if it was missing or had the wrong ``--version``;
        the link is never touched."""
        version = version or self.pin
        target = self.build(version)
        entry = self.entry(version)
        if target.exists():
            existing = self.version_of(target)
            if existing == version:
                return target
        else:
            existing = None
        repairing = target.exists() or entry.exists() or entry.is_symlink()
        self.versions.mkdir(parents=True, exist_ok=True)
        partial = _partial(self.versions, version)
        _remove_path(partial)
        try:
            try:
                self.stage(version, partial)
            except Exception as exc:
                if repairing:
                    raise RuntimeError(
                        f"{target} --version says {existing!r}, not {version}; "
                        f"could not stage a fresh build: {exc}"
                    ) from exc
                raise
            rel = target.relative_to(entry)
            staged_bin = partial / rel
            got = self.version_of(staged_bin)
            if got != version:
                if repairing:
                    raise RuntimeError(
                        f"{target} --version says {existing!r}, not {version}; "
                        f"staged replacement --version says {got!r}, not {version}"
                    )
                raise RuntimeError(f"{target} --version says {got!r}, not {version}")
            _swap(partial, entry, staged_bin, target)
        except BaseException:
            _remove_path(partial)
            raise
        return target

    def before_repoint(self, before: str | None, after: str) -> None:
        """Hook called right before ``repoint`` moves the live link."""

    def repoint(self, version: str) -> None:
        """Move the link to a version's build, atomically."""
        target = self.build(version)
        if not target.exists():
            raise FileNotFoundError(target)
        self.link.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.link.with_name(f".{self.link.name}.pin-{os.getpid()}")
        tmp.unlink(missing_ok=True)
        os.symlink(target, tmp)
        os.replace(tmp, self.link)

    def prunable(self) -> list[str]:
        """Builds to remove: all but the pinned one, the live one, and the
        KEEP_OTHERS highest others."""
        keep = {self.pin, self.live()}
        others = [v for v in self.installed() if v not in keep]
        return others[:-KEEP_OTHERS] if KEEP_OTHERS else others

    def remove(self, version: str) -> None:
        entry = self.entry(version)
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink(missing_ok=True)


class ClaudeCode(Provider):
    name, label = "claude-code", "Claude Code"
    DOWNLOADS = "https://downloads.claude.ai/claude-code-releases"

    def __init__(self, link: Path | None = None, versions: Path | None = None) -> None:
        super().__init__(link or lc.CLAUDE_BIN,
                         versions or lc.HOME / ".local/share/claude/versions")

    def build(self, version: str) -> Path:
        return self.versions / version

    def stage(self, version: str, dest: Path) -> None:
        """Straight from the release bucket, checked against its manifest's
        checksum. The vendor's installer is not used: it moves the link."""
        plat = f"linux-{arch()}"
        manifest = json.loads(fetch(f"{self.DOWNLOADS}/{version}/manifest.json", 60))
        want = manifest["platforms"][plat]["checksum"]
        blob = fetch(f"{self.DOWNLOADS}/{version}/{plat}/claude")
        if hashlib.sha256(blob).hexdigest() != want:
            raise ValueError(f"Claude Code {version}: checksum does not match its manifest")
        dest.write_bytes(blob)
        dest.chmod(0o755)


class Codex(Provider):
    name, label = "codex", "Codex"

    def __init__(self, link: Path | None = None, versions: Path | None = None) -> None:
        super().__init__(link or lc.CODEX_BIN,
                         versions or lc.HOME / ".local/share/codex/versions")

    def build(self, version: str) -> Path:
        return self.versions / version / "node_modules" / ".bin" / "codex"

    def stage(self, version: str, dest: Path) -> None:
        """An npm prefix holding ``@openai/codex@<v>`` and nothing else."""
        done = subprocess.run(["npm", "install", "--prefix", str(dest), "--no-audit",
                               "--no-fund", "--loglevel=error", f"@openai/codex@{version}"],
                              capture_output=True, text=True, timeout=900,
                              stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            raise RuntimeError(f"npm install exited {done.returncode}: {done.stderr[-300:]}")


class Antigravity(Provider):
    name, label = "antigravity", "Antigravity"

    def __init__(self, link: Path | None = None, versions: Path | None = None) -> None:
        super().__init__(link or lc.AGY_BIN,
                         versions or lc.HOME / ".local/share/agy/versions")

    def build(self, version: str) -> Path:
        return self.versions / version / "agy"

    def stage(self, version: str, dest: Path) -> None:
        """The pinned build's own file, by the address and SHA-512 the pin
        recorded (the release server offers no other version)."""
        spec = PINS[self.name]
        if version != spec["version"]:
            raise ValueError(f"Antigravity {version}: only the pinned build "
                             f"({spec['version']}) can be installed; its release "
                             f"server serves no other version by name")
        build = spec["builds"].get(f"linux-{arch()}")
        if not build:
            raise ValueError(f"Antigravity {version}: the pin has no build for linux-{arch()}")
        blob = fetch(build["url"])
        if hashlib.sha512(blob).hexdigest() != build["sha512"]:
            raise ValueError(f"Antigravity {version}: the download's SHA-512 is not the pin's")
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            member = tar.getmember("antigravity")
            data = tar.extractfile(member).read()
        dest.mkdir()
        (dest / "agy").write_bytes(data)
        (dest / "agy").chmod(0o755)


class OpenCode(Provider):
    name, label = "opencode", "OpenCode"
    RELEASES = "https://github.com/anomalyco/opencode/releases/download"
    KEEP_DB_BACKUPS = 3

    def __init__(self, link: Path | None = None, versions: Path | None = None,
                 db_path: Path | None = None) -> None:
        super().__init__(link or lc.OPENCODE_BIN,
                         versions or lc.HOME / ".local/share/opencode/versions")
        self.db_path = (Path(db_path) if db_path is not None
                        else lc.STATE / "broker" / "opencode" / "data" / "opencode" / "opencode.db")

    def build(self, version: str) -> Path:
        return self.versions / version / "opencode"

    @staticmethod
    def _sqlite_ok(path: Path) -> bool:
        try:
            con = sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro",
                                  uri=True, timeout=5.0)
            try:
                row = con.execute("PRAGMA integrity_check").fetchone()
            finally:
                con.close()
            return bool(row and row[0] == "ok")
        except sqlite3.Error:
            return False

    def before_repoint(self, before: str | None, after: str) -> None:
        """Snapshot ``opencode.db`` before moving OpenCode to a newer version
        so an overnight update always leaves a consistent pre-migration copy
        for rollback (SQLite migrations in OpenCode 2.6+ are forward-only)."""
        if not (is_version(before) and is_version(after) and vkey(after) > vkey(before)):
            return
        if not self.db_path.is_file() or self.db_path.stat().st_size == 0:
            return
        backups_dir = self.db_path.parent.parent.parent / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(backups_dir, 0o700)
        target = backups_dir / f"opencode-{before}-pre-{after}.db"
        if not (target.is_file() and self._sqlite_ok(target)):
            tmp = backups_dir / f".{target.name}.tmp-{os.getpid()}"
            tmp.unlink(missing_ok=True)
            src_uri = f"file:{urllib.parse.quote(str(self.db_path))}?mode=ro"
            try:
                src = sqlite3.connect(src_uri, uri=True, timeout=30.0)
                try:
                    dst = sqlite3.connect(str(tmp), timeout=30.0)
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                finally:
                    src.close()
                if not self._sqlite_ok(tmp):
                    raise RuntimeError(f"backup integrity check failed for {target}")
                os.chmod(tmp, 0o600)
                os.replace(tmp, target)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        existing = sorted(
            (p for p in backups_dir.glob("opencode-*-pre-*.db") if p.is_file()),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
        )
        for stale in existing[:-self.KEEP_DB_BACKUPS]:
            if stale != target:
                stale.unlink(missing_ok=True)

    def stage(self, version: str, dest: Path) -> None:
        """The release tarball from anomalyco/opencode, verified by SHA-256
        when pinned."""
        plat = f"linux-{arch()}"
        spec = PINS[self.name]
        pinned_build = spec.get("builds", {}).get(plat) if version == spec["version"] else None
        if pinned_build:
            url = pinned_build["url"]
            want_sha = pinned_build.get("sha256")
        else:
            url = f"{self.RELEASES}/v{version}/opencode-{plat}.tar.gz"
            want_sha = None
        blob = fetch(url)
        if want_sha and hashlib.sha256(blob).hexdigest() != want_sha:
            raise ValueError(f"OpenCode {version}: the download's SHA-256 is not the pin's")
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            member = next((m for m in tar.getmembers()
                           if m.isfile() and Path(m.name).name == "opencode"), None)
            if member is None:
                raise ValueError(f"OpenCode {version}: tarball contains no `opencode` binary")
            data = tar.extractfile(member).read()
        dest.mkdir()
        (dest / "opencode").write_bytes(data)
        (dest / "opencode").chmod(0o755)


PROVIDERS = (ClaudeCode, Codex, Antigravity, OpenCode)


def providers(names: list[str] | None = None) -> list[Provider]:
    every = [cls() for cls in PROVIDERS]
    if not names:
        return every
    known = {p.name: p for p in every}
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"unknown provider(s) {unknown}; known: {sorted(known)}")
    return [known[n] for n in names]


# --- the box against the pin -------------------------------------------------------

def status(p: Provider) -> dict:
    said = p.version_of(p.link) if p.present() else None
    return {"provider": p.name, "pinned": p.pin, "link": str(p.link),
            "points_at": p.live(), "says": said, "installed": p.installed(),
            "as_pinned": p.live() == p.pin and said == p.pin}


def drift(only_present: bool = True) -> list[str]:
    """What on the box differs from the pin, as sentences; empty when none.
    A provider not on the box at all is not drift (``only_present``)."""
    out = []
    for p in providers():
        if only_present and not p.present():
            continue
        row = status(p)
        if row["as_pinned"]:
            continue
        out.append(f"{p.label}: {p.link} points at {row['points_at'] or 'no pinned build'} "
                   f"and says {row['says'] or 'nothing'}; this release pins "
                   f"{p.pin}. `bin/provider-pin apply` puts the pin in place.")
    return out


def apply(names: list[str] | None = None, dry: bool = False,
          prune: bool = True) -> list[dict]:
    """Every provider at its pin: installed beside if missing, checked by
    its own ``--version``, and the link moved. One row per provider:
    ``before``, ``after``, ``moved``, ``error``. Nothing restarts here; a
    caller that moved a link restarts what holds the old build."""
    rows = []
    for p in providers(names):
        row = {"provider": p.name, "pinned": p.pin, "before": p.live(),
               "before_says": p.version_of(p.link) if p.present() else None,
               "moved": False, "installed": False, "removed": [], "error": None}
        try:
            if row["before"] == p.pin and row["before_says"] == p.pin:
                row["after"] = p.pin
            elif dry:
                row["after"] = row["before"]
                target = p.build(p.pin)
                if not target.exists():
                    row["would"] = f"install {p.pin} beside and move the link"
                elif p.version_of(target) != p.pin:
                    row["would"] = f"reinstall {p.pin} and move the link"
                else:
                    row["would"] = "move the link"
            else:
                target = p.build(p.pin)
                row["installed"] = not target.exists() or p.version_of(target) != p.pin
                p.ensure()
                p.before_repoint(row["before"] or row["before_says"], p.pin)
                p.repoint(p.pin)
                row["after"], row["moved"] = p.live(), True
                if p.version_of(p.link) != p.pin:
                    raise RuntimeError(f"{p.link} --version does not say {p.pin} "
                                       f"after the move")
            if prune and not dry:
                for v in p.prunable():
                    p.remove(v)
                    row["removed"].append(v)
        except Exception as exc:  # noqa: BLE001 -- the row says it
            row["error"] = f"{type(exc).__name__}: {exc}"
            row.setdefault("after", p.live())
        rows.append(row)
    return rows
