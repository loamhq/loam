"""`loam update`: move this install to a newer release, and back (first
release, L13; the owner's decision 3, 2026-11-14: "tap to update, owning only
Loam's parts and `System/Loam/`").

**What an update replaces.** Only what ships: the checkout (``paths.root``'s
repository, moved to a release tag) and ``<vault>/<system>/Loam/``, copied
from the library. Nothing else is written: no agent workspace, no other
part of the vault (``System/skills/`` included), no Yours plugin, nothing in
``/etc/loam/``, no state but this module's own folder, no provider home, no
``_shared/reach.md``. What the new code then regenerates (units, the agents'
provisioned files) is the generators' to write, as on any install.

**Two kinds of install**, told apart by the checkout itself:

- *stock*: HEAD holds no commit the running release's tag does not. The
  update moves the checkout to the tag (a detached checkout, or a
  fast-forward of the branch it is on).
- *development* (a developer's): HEAD has local commits. The update merges the tag
  into the branch, and the local commits stay.

**The clean-tree rule** (the plan's §2). The update refuses, and hands the
job to the person's agent, when (a) on a stock install
``git status --porcelain --ignored`` lists anything besides Loam's rendered
engineer harnesses, or (b) on a development install the merge with
the tag conflicts (found by ``git merge-tree`` before anything moves; a
development tree must also have no uncommitted change, since a merge would
mix it in). A refusal names what it found.

**System/Loam is replaced whole**, and first compared with the library of
the release that is running now: what differs there is somebody's edit. It
is shown (``check``, ``diff``, the route), an apply with edits waits for a
yes (``accept_library_edits``), and the whole folder is copied to
``<state>/update/backups/<run>/`` before it is replaced, so even an edit
said yes to can be read again.

**After the move**, from the new code, each only when what it reads
changed between the two commits: the user units (``gen-units``), every
live agent's provisioned files (``provision``), the provider CLIs at the
release's pin (``provider-pin apply``, lib/loam_pins.py), the providers' memory pins
(``provider-memory pin``), the broker (``restart-broker --when-idle``: it
waits until no session is working, then restarts and must answer again on a
new process) and the plugin gateway. "What it reads" is the script and the
transitive closure of the ``lib/`` modules it imports, read from the new
commit, plus the folders named in ``TRIGGERS``.

**A failed apply puts the previous release back**: the checkout at its old
commit, System/Loam from the backup, the same regenerations from the old
code, the broker restarted again if it had been. The record says which step
failed and that the old release is running. ``rollback`` does the same for
the last successful apply, in one command.

**A release must be signed** (2026-11-19, lib/loam_signing.py): before
anything moves, the tag is checked against the maintainer keys in
``docs/releases/signers`` of the release running now, and a release that
does not verify is refused (``signature``) and never half-applied. The move
goes to the commit the verified tag object names, not to the tag's name
again. While the running release carries no key, nothing is checked and the
status says so.

**Release notes go to the person's agent**, never to the person as a
changelog. A notice (``<state>/update/notices/``) is left for the broker,
which hands it to the agent chosen to hear of Loam's matters (Settings ›
Agents; lib/loam_attention.py) as the input of a run, with nothing posted
anywhere (2026-11-19); the notice names the notes to read, and the agent
decides what matters to the owner. On a first-weeks install release news belongs
in the original Hello thread while it exists. Notices: a newer
release found (once per version), applied, refused, failed and rolled back.

The broker's routes (``/v1/update``) and the CLI (``bin/loam-update``)
both call this module; the page contract is ``docs/update.md``.

Apply and rollback run as their own process (a transient user unit), so
the broker restart they end with cannot cut them off. After moving the
checkout, the CLI re-execs into the target release's ``bin/loam-update``
(when that release supports ``--resume-apply`` / ``--resume-rollback``) so
post-move steps run in a fresh interpreter with the new release's modules
and regeneration steps. Everything an in-process apply or rollback can call
is also imported before the move, so rollbacks to older releases and
in-process callers never lazily import new-release modules into an
old-release process.
"""

from __future__ import annotations

import contextlib
import difflib
import http.client
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import loam_agents
import loam_attention
import loam_broker as cfg
import loam_claim_start
import loam_config as lc
import loam_deploy
import loam_engineer
import loam_install
import loam_live
import loam_lock
import loam_release_notes
import loam_signing
import loam_skills as sk
import loam_starter
import loam_swap
import loam_threads
import loam_units

STATE = Path(os.environ.get("LOAM_UPDATE_STATE") or lc.STATE / "update")
LOG = lc.LOGS / "update.jsonl"
REMOTE = "origin"
TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
PREVIEW_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)-preview\.(\d+)$")
VERSION_FILE = "manifest.json"
# Release notes, in the release's own tree: `<version>.md`. With none, the
# annotated tag's message; with neither, the commit subjects between the two
# releases, as material for the agent and never shown to the person as is.
NOTES_DIR = loam_release_notes.DIRECTORY
KEEP_BACKUPS = 5
BROKER_UNIT = "loam-session-broker.service"
GATEWAY_UNIT = "loam-plugins-gateway.service"
AUTO_BY = "loam-auto-update"
AUTO_UPDATE_DEFAULT = True
AUTO_DAILY_AT = "04:00"
AUTO_TIMER_UNIT = "loam-auto-update.timer"
AUTO_SERVICE_UNIT = "loam-auto-update.service"
# How long a restarted broker has to answer again on a new process.
BROKER_UP_S = 90
# A unified diff of the person's edits is cut at this many lines; the files
# are always all named.
DIFF_LINES = 400

# What each regeneration reads: a script whose import closure is followed,
# and folders (relative to the runtime) whose change alone is enough.
TRIGGERS = {
    "units": {"script": "bin/gen-units", "dirs": ["systemd/"],
              "skip": ["systemd/system/"]},
    "agents": {"script": "bin/provision", "dirs": ["docs/persona/", "engineer-template/", "engineer/install/", "plugins/"]},
    # The provider CLIs at the new release's pin (lib/loam_pins.py,
    # 2026-11-19): a moved pin installs its builds and moves the links, and
    # then the memory pins and the broker follow, so new sessions run them.
    "providers": {"script": "bin/provider-pin", "dirs": []},
    "provider-memory": {"script": "bin/provider-memory", "dirs": ["lib/loam_pins.py"]},
    "broker": {"script": "bin/session-broker", "also": ["bin/session-host"],
               "dirs": ["broker/", "plugins/", "lib/loam_pins.py", "systemd/session/",
                        "systemd/loam-session-broker.service"]},
    "gateway": {"script": "bin/plugin-gateway", "also": ["bin/plugin-servers"],
                "dirs": ["systemd/loam-plugins-gateway.service", "plugins/"]},
    # Loam's own app runs from a release of this checkout (2026-11-16): the
    # deployment layer is re-rendered (its unit template among it), then the
    # app is unpacked at the new commit and restarted, and put back on its
    # old release if the new one does not answer.
    "deploy": {"script": "bin/gen-deploy", "also": ["bin/browser-proxy", "bin/loam-claim", "bin/loam-data-disk"],
               "dirs": ["deploy/", "broker/firewall.sh",
                        "systemd/system/loam-claim.service",
                        "systemd/system/loam-broker-firewall.service"]},
    # Additive system packages required by the runtime/app (lib/loam_install.py,
    # RUNTIME_PACKAGES): installs only missing packages, never removes on rollback.
    "packages": {"script": "", "dirs": ["lib/loam_install.py"]},
    "app": {"script": "bin/deploy", "dirs": ["app/", "deploy/"]},
    # Tiered swap (zram + local swapfile, lib/loam_swap.py): leaves operator
    # swap untouched, ensures swap on installs that had none.
    "swap": {"script": "bin/loam-swap", "dirs": ["systemd/system/loam-swap.service"]},
    # The host history's timer (2026-11-19, lib/loam_host.py): root's, so
    # gen-units does not install it; `loam host install` does.
    "host": {"script": "bin/loam-host", "dirs": ["systemd/system/loam-host-history."]},
}
STEP_WORDS = {
    "preflight": "Checking the install",
    "backup": "Keeping a copy of System/Loam",
    "move": "Moving Loam to the new release",
    "verify": "Checking the release now in place",
    "back": "Putting the previous release's code back",
    "library-back": "Putting System/Loam back as it was before the update",
    "library": "Replacing System/Loam",
    "units": "Regenerating the units",
    "agents": "Re-provisioning the agents",
    "providers": "Putting the AI tools at the versions this release was tested with",
    "provider-memory": "Pinning the providers' memory off",
    "broker": "Restarting the broker when every session is idle",
    "gateway": "Restarting the plugin gateway",
    "deploy": "Regenerating the web front and the app's unit",
    "packages": "Checking required system packages",
    "app": "Starting the app on the release now in place",
    "swap": "Checking swap space",
    "host": "Installing the host history's timer",
    "views": "Refreshing the agents' skill views",
    "undo-move": "Putting the previous release's code back",
    "undo-library": "Putting System/Loam back",
    "undo-views": "Refreshing the agents' skill views",
    "undo-units": "Regenerating the units from the previous release",
    "undo-agents": "Re-provisioning the agents from the previous release",
    "undo-providers": "Putting the AI tools back at the previous release's versions",
    "undo-provider-memory": "Pinning the providers' memory again",
    "undo-broker": "Restarting the broker on the previous release",
    "undo-gateway": "Restarting the plugin gateway on the previous release",
    "undo-deploy": "Regenerating the web front from the previous release",
    "undo-packages": "Leaving system packages intact",
    "undo-app": "Starting the app on the previous release",
    "undo-swap": "Leaving swap state intact",
    "undo-host": "Putting the host history's timer back as the previous release had it",
}


class Refusal(Exception):
    """The update will not run, for a reason the person's agent can act on.
    ``code`` is stable for the app; ``message`` is the sentence to show."""

    def __init__(self, code: str, message: str, **detail) -> None:
        super().__init__(message)
        self.code, self.message, self.detail = code, message, detail

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.detail}


class BrokerDeferred(RuntimeError):
    """``restart-broker --when-idle`` deferred (exit 75, 2026-11-17): the box
    did not go idle within its ceiling, so the broker was not restarted and
    still runs the code it started with."""


class StepFailed(Exception):
    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step, self.message = step, message


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -- git ------------------------------------------------------------------------

def runtime() -> Path:
    """The live runtime: where `bin/` and `lib/` are."""
    return lc.ROOT


def git(*args: str, check: bool = True, cwd: Path | None = None,
        text: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", "-C", str(cwd or runtime()), *args],
                          capture_output=True, text=text, check=False,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                               "LC_ALL": "C"})
    if check and done.returncode != 0:
        err = done.stderr if text else done.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"git {' '.join(args)}: {err.strip() or done.returncode}")
    return done


def repo_top() -> Path:
    done = git("rev-parse", "--show-toplevel", check=False)
    if done.returncode != 0 and "dubious ownership" in done.stderr:
        # git refuses a repository another user owns (found 2026-11-17 by
        # the 0.2.0 walk: `loam update` as root read as "not a git
        # checkout"). bin/loam-update drops to the install's user first;
        # this says so plainly if anything still reaches here as another.
        raise Refusal("not-owner", f"{runtime()} belongs to the user "
                      f"{lc.USER}, and git will not read it as another user. "
                      f"Run `loam update` (it switches to {lc.USER} by itself "
                      f"when run as root), or `sudo -u {lc.USER} loam update`.")
    if done.returncode != 0:
        raise Refusal("no-git", f"{runtime()} is not a git checkout, so there is "
                                "nothing an update can move. Loam is updated by "
                                "moving its checkout to a release tag.")
    return Path(done.stdout.strip())


def prefix() -> str:
    """The runtime's folder inside the repository (`` `` here; ``runtime/``
    if the release lays the runtime out under one)."""
    return git("rev-parse", "--show-prefix").stdout.strip()


def library_prefix() -> str:
    """The library's path inside the repository (``docs/library/``)."""
    # Measured in the checkout loam_skills lives in, then read as a path
    # in the live one: the layout is the same in both.
    rel = os.path.relpath(sk.LIBRARY, Path(sk.__file__).resolve().parent.parent)
    return (prefix() + rel.replace(os.sep, "/")).rstrip("/") + "/"


def version_key(tag: str | None) -> tuple[int, int, int] | None:
    m = TAG_RE.match(tag or "")
    return tuple(int(x) for x in m.groups()) if m else None


def bare(tag: str) -> str:
    return tag[1:] if tag.startswith("v") else tag


def show(rev: str, path: str) -> str | None:
    done = git("show", f"{rev}:{path}", check=False)
    return done.stdout if done.returncode == 0 else None


def version_at(rev: str) -> str | None:
    text = show(rev, VERSION_FILE)
    try:
        value = json.loads(text).get("version") if text else None
    except ValueError:
        return None
    return value if isinstance(value, str) else None


def running_version() -> str | None:
    """The version the running checkout says it is: its manifest's."""
    try:
        value = json.loads((repo_top() / VERSION_FILE).read_text()).get("version")
    except (OSError, ValueError):
        return None
    return value if isinstance(value, str) else None


def head() -> str:
    return git("rev-parse", "HEAD").stdout.strip()


def branch() -> str | None:
    done = git("symbolic-ref", "-q", "--short", "HEAD", check=False)
    return done.stdout.strip() or None


def is_ahead_of_commit(commit: str | None) -> bool:
    """True when ``commit`` already exists in this checkout's history and is
    an ancestor of HEAD (so this install is already at or ahead of that
    release)."""
    if not commit or not re.fullmatch(r"[0-9a-fA-F]{7,64}", str(commit)):
        return False
    return git("merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode == 0


def remote_tags() -> dict[str, str]:
    """Every release tag where releases come from, newest first:
    ``{tag: commit}``. Reads only (``ls-remote``)."""
    done = git("ls-remote", "--tags", REMOTE, check=False)
    if done.returncode != 0:
        raise Refusal("unreachable", "Loam could not reach the place its releases "
                                     f"come from ({REMOTE}): "
                                     + (done.stderr.strip().splitlines() or ["no answer"])[-1])
    tags: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in done.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        elif version_key(name):
            tags[name] = sha
    tags = {t: peeled.get(t, s) for t, s in tags.items()}
    return dict(sorted(tags.items(), key=lambda kv: version_key(kv[0]), reverse=True))


def fetch_tag(tag: str) -> None:
    """The tag's objects and its ref, into the checkout's `.git` only (the
    working tree is untouched)."""
    git("fetch", "--quiet", "--no-tags", REMOTE,
        f"+refs/tags/{tag}:refs/tags/{tag}")


def trusted_signers() -> str | None:
    """The maintainer keys this install trusts: ``docs/releases/signers`` as
    the running release committed it (HEAD's, never the working tree's and
    never the incoming release's)."""
    return show("HEAD", f"{prefix()}{loam_signing.SIGNERS_FILE}")


def signing() -> dict:
    """How this install checks releases, for the status."""
    keys = loam_signing.key_lines(trusted_signers())
    return {"keys": len(keys), "checked": bool(keys),
            "message": (f"Releases are checked against {len(keys)} maintainer "
                        f"key(s) before they run." if keys else
                        "Releases are not checked: the running release carries "
                        "no maintainer key.")}


def check_signature(tag: str) -> dict:
    """Verify the fetched ``tag`` against the keys this install trusts.
    Returns the verifier's result; raises Refusal(``signature``) when the
    release does not verify."""
    res = loam_signing.verify_tag(repo_top(), tag, trusted_signers())
    if not res["ok"]:
        raise Refusal("signature", res["message"] + " It may have been tampered "
                      "with, so nothing was changed and it will not be applied.",
                      reason=res["reason"], to=bare(tag))
    return res


def tag_of(version: str | None) -> str | None:
    """The local tag naming ``version`` (``1.2.0`` or ``v1.2.0``)."""
    if not version:
        return None
    for name in (version, f"v{version}"):
        if git("rev-parse", "-q", "--verify", f"refs/tags/{name}^{{commit}}",
               check=False).returncode == 0:
            return name
    return None


def preview_tag_of(current: str | None) -> str | None:
    """Newest local preview tag (``X.Y.Z-preview.N``) that is an ancestor of
    HEAD (including HEAD itself) and targets a release newer than ``current``.
    Lets an install installed from a preview tag stay ``stock`` until the real
    release ships, rather than treating the preview commits as local edits."""
    cur_vk = version_key(current)
    done = git("tag", "--merged", "HEAD", check=False)
    if done.returncode != 0:
        return None
    best: tuple[tuple[int, int, int, int], str] | None = None
    for raw in done.stdout.splitlines():
        name = raw.strip()
        m = PREVIEW_TAG_RE.match(name)
        if not m:
            continue
        vk = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if cur_vk and vk <= cur_vk:
            continue
        key = (*vk, int(m.group(4)))
        if best is None or key > best[0]:
            best = (key, name)
    return best[1] if best else None


def local_commits(current: str | None) -> list[str]:
    """Commits HEAD holds that the running release (or an installed preview
    tag ahead of it) does not: none on a stock install. Measured from the
    installed preview tag when present, else the running version's tag when
    the checkout has it, else from every tag it has."""
    base = preview_tag_of(current) or tag_of(current)
    spec = [f"refs/tags/{base}..HEAD"] if base else ["HEAD", "--not", "--tags"]
    out = git("rev-list", "--no-merges", "--format=%h %s", *spec).stdout
    return [ln for ln in out.splitlines() if not ln.startswith("commit ")]


def dirt(kind: str) -> list[str]:
    """What `git status` says is in the tree: with ignored files on a stock
    install (rule a), without them on a development one. Provision renders
    the platform and app-only engineer harnesses beside the code."""
    args = ["status", "--porcelain", "--untracked-files=all"]
    if kind == "stock":
        args.append("--ignored")
    pre = prefix()
    platform_harness = tuple(pre + name for name in lc.ENGINEER_HARNESS)
    app_harness = {f"{pre}{loam_engineer.APP_SCOPE}/{name}" for name in
                   ("CLAUDE.md", "role.md", "project.md", ".claude/settings.json")}

    reviewer_harness = {pre + name for name in lc.REVIEWER_HARNESS}

    def ours(line: str) -> bool:
        path = line[3:].strip().strip('"')
        cache = Path(path)
        bytecode = cache.suffix == ".pyc" or (
            cache.parent.name == "__pycache__" and re.search(r"\.pyc\.\d+$", cache.name))
        return untracked(line) and (bytecode or path in app_harness or path in reviewer_harness or any(
            path == h or path.startswith(h + "/") for h in platform_harness))
    return [ln for ln in git(*args).stdout.splitlines() if ln.strip() and not ours(ln)]


def untracked(line: str) -> bool:
    return line[:2] in ("??", "!!")


def merge_conflicts(tag: str) -> list[str]:
    """The files a merge of ``tag`` into HEAD would conflict in; none when
    it merges clean (or when every local commit already landed upstream in
    content and dissolves cleanly). Nothing in the tree or the index moves."""
    target = f"refs/tags/{tag}"
    try:
        import loam_pr_contribution as prc  # noqa: PLC0415
        plan = prc.dissolve_plan(repo_top(), target)
        if plan.get("dissolve"):
            return list(plan.get("conflicts") or [])
    except Exception:  # noqa: BLE001 -- fall back to plain merge-tree check
        pass
    done = git("merge-tree", "--write-tree", "--name-only", "--no-messages",
               "HEAD", target, check=False)
    if done.returncode == 0:
        return []
    if done.returncode == 1:
        return [ln for ln in done.stdout.splitlines()[1:] if ln.strip()]
    raise RuntimeError(f"git merge-tree: {done.stderr.strip()}")


def changed_files(old: str, new: str) -> list[str]:
    return [ln for ln in git("diff", "--name-only", old, new).stdout.splitlines() if ln]


def import_closure(rev: str, script: str) -> set[str]:
    """``script`` and every ``lib/loam_*.py`` it imports, transitively, as
    they are at ``rev`` (paths relative to the repository)."""
    pre = prefix()
    seen: set[str] = set()
    todo = [pre + script]
    pattern = re.compile(r"^\s*(?:from|import)\s+(loam_[a-z0-9_]+)", re.M)
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        text = show(rev, path)
        if text is None:
            continue
        seen.add(path)
        for mod in pattern.findall(text):
            todo.append(f"{pre}lib/{mod}.py")
    return seen


def needs(step: str, old: str, new: str, changed: list[str]) -> bool:
    spec = TRIGGERS[step]
    pre = prefix()
    reads = (import_closure(new, spec["script"]) | import_closure(old, spec["script"])) if spec.get("script") else set()
    for entry in spec.get("also", []):
        reads |= import_closure(new, entry) | import_closure(old, entry)
    if not reads and not spec["dirs"]:
        return False
    for path in changed:
        if any(path.startswith(pre + s) for s in spec.get("skip", [])):
            continue
        if path in reads or any(path.startswith(pre + d) for d in spec["dirs"]):
            return True
    return False


# -- the library ------------------------------------------------------------------

def library_at(rev: str, into: Path) -> Path:
    """The library as it is at ``rev``, unpacked under ``into``."""
    lib = library_prefix()
    done = git("archive", "--format=tar", rev, lib, check=False, text=False)
    into.mkdir(parents=True, exist_ok=True)
    if done.returncode == 0:
        with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
            # Python 3.11.2 (Debian 12) has no extraction filter; the
            # archive is git's of this repository, and only plain files and
            # folders under the library's own path are taken from it.
            members = [m for m in tar.getmembers()
                       if (m.isfile() or m.isdir()) and m.name.startswith(lib)
                       and ".." not in Path(m.name).parts]
            tar.extractall(into, members=members)
    return into / lib


def _read(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError):
        return ["(not text)\n"]


def library_edits(rev: str = "HEAD") -> dict:
    """How ``<system>/Loam/`` differs from the library of the release at
    ``rev`` (the one running): somebody's edits. ``edited``, ``added`` (in
    the vault only), ``deleted`` (in the library only), and ``diff``, a
    unified diff of them, cut at DIFF_LINES."""
    dest = sk.loam_dir()
    with tempfile.TemporaryDirectory(prefix="loam-update-lib-") as tmp:
        lib = library_at(rev, Path(tmp))
        if not dest.is_dir():
            return {"folder": str(dest), "edited": [], "added": [], "deleted": [],
                    "diff": "", "any": False, "installed": False}
        d = sk.library_diff(source=lib, dest=dest)
        lines: list[str] = []
        for name in d["changed"]:
            lines += difflib.unified_diff(_read(lib / name), _read(dest / name),
                                          f"shipped/{name}", f"yours/{name}")
        for name in d["removed"]:
            lines += difflib.unified_diff([], _read(dest / name), "/dev/null",
                                          f"yours/{name}")
        for name in d["added"]:
            lines += [f"deleted: {name}\n"]
    cut = len(lines) > DIFF_LINES
    text = "".join(lines[:DIFF_LINES]) + (
        f"\n… {len(lines) - DIFF_LINES} more lines\n" if cut else "")
    return {"folder": str(dest), "edited": d["changed"], "added": d["removed"],
            "deleted": d["added"], "diff": text,
            "any": any(d.values()), "installed": True}


def library_changes(old: str, new: str) -> dict:
    """What the release itself changes in System/Loam: names only."""
    with tempfile.TemporaryDirectory(prefix="loam-update-lib-") as tmp:
        a = library_at(old, Path(tmp) / "old")
        b = library_at(new, Path(tmp) / "new")
        d = sk.library_diff(source=b, dest=a)
    return {"added": d["added"], "removed": d["removed"], "changed": d["changed"]}


# -- this module's own state ----------------------------------------------------------

def _path(name: str) -> Path:
    return STATE / name


def read_json(name: str) -> dict | None:
    try:
        return json.loads(_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(name: str, value: dict) -> None:
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def log(entry: dict) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": now_iso(), **entry}, ensure_ascii=False) + "\n")
    except OSError:
        pass


@contextlib.contextmanager
def run_lock(lock_fd: int | None = None):
    """One apply or rollback at a time. Raises Refusal if one is running.
    When ``lock_fd`` is given (inherited across an exec handoff), adopt that
    already-locked descriptor instead of re-opening ``run.lock``."""
    STATE.mkdir(parents=True, exist_ok=True)
    if lock_fd is not None:
        os.set_inheritable(lock_fd, False)
        fh = os.fdopen(lock_fd, "a+")
    else:
        fh = open(_path("run.lock"), "a+")  # noqa: SIM115
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            raise Refusal("busy", "An update is already running; its progress is "
                                  "in Settings › About Loam.") from None
    try:
        yield fh.fileno()
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def running() -> bool:
    STATE.mkdir(parents=True, exist_ok=True)
    with open(_path("run.lock"), "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
    return False


# -- automatic-update preference, state and Activity history ----------------------

def read_settings() -> dict:
    """The owner's update preferences, persisted under ``STATE`` (on the data
    disk when ``--data-dir`` is used). Automatic updates default to on."""
    raw = read_json("settings.json")
    if not isinstance(raw, dict):
        raw = {}
    enabled = raw.get("auto_update")
    if not isinstance(enabled, bool):
        enabled = AUTO_UPDATE_DEFAULT
    return {
        "auto_update": enabled,
        "updated_at": raw.get("updated_at") if isinstance(raw.get("updated_at"), str) else None,
        "updated_by": raw.get("updated_by") if isinstance(raw.get("updated_by"), str) else None,
    }


def auto_update_enabled() -> bool:
    return read_settings()["auto_update"]


def set_auto_update(enabled, by: str | None = None) -> dict:
    """Persist the owner's automatic-updates preference and return ``status()``."""
    if not isinstance(enabled, bool):
        raise ValueError("`auto_update` must be true or false.")
    write_json("settings.json", {
        "auto_update": enabled,
        "updated_at": now_iso(),
        "updated_by": by or lc.OWNER_ID,
    })
    if not enabled:
        auto = read_auto()
        if auto.get("deferred") is not None or auto.get("status") == "deferred":
            auto["deferred"] = None
            auto["status"] = "disabled"
            write_auto(auto)
    log({"kind": "setting", "auto_update": enabled, "by": by or lc.OWNER_ID})
    return status()


WHATS_NEW_FILE = "whats_new.json"


def read_whats_new() -> dict | None:
    """The owner's synced What's new banner state under ``STATE`` (on the data
    disk when ``--data-dir`` is used)."""
    raw = read_json(WHATS_NEW_FILE)
    return raw if isinstance(raw, dict) else None


def _running_version_safe(root: Path | None = None) -> str | None:
    if root is not None:
        try:
            data = json.loads((Path(root) / VERSION_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        ver = data.get("version") if isinstance(data, dict) else None
        return bare(ver) if isinstance(ver, str) and version_key(ver) else None
    try:
        ver = running_version()
    except (Refusal, RuntimeError, OSError):
        return None
    return bare(ver) if isinstance(ver, str) and version_key(ver) else None


def whats_new_state(*, root: Path | None = None, current_ver: str | None = None,
                    init: bool = True) -> dict:
    """Return the local release notes feed and synced updated-banner state.

    First observation on an install with no ``whats_new.json`` sets a baseline:
    if ``last.json`` (or an in-flight ``pending.json``) proves an update just
    landed on ``current_ver``, the banner shows for ``current_ver``; otherwise
    (e.g. a fresh install), ``seen_version`` initializes to ``current_ver`` so
    no false banner shows, and any later move to a newer version (by automatic
    update or by hand) displays the banner once.
    """
    repo = Path(root) if root is not None else runtime()
    cur_ver = bare(current_ver) if current_ver is not None else _running_version_safe(root)
    cur_vk = version_key(cur_ver)
    last = read_json("last.json")
    pending = read_json("pending.json")
    record = read_whats_new()

    if record is None and cur_vk:
        last_to = bare(last.get("to_version")) if isinstance(last, dict) else ""
        last_from = bare(last.get("from_version")) if isinstance(last, dict) else ""
        pend_to = bare(pending.get("to_version")) if isinstance(pending, dict) else ""
        pend_from = bare(pending.get("from_version")) if isinstance(pending, dict) else ""
        if last_to == cur_ver and last_from != cur_ver:
            record = {
                "seen_version": last_from if version_key(last_from) else None,
                "seen_at": None,
                "reason": "pre-update",
            }
        elif pend_to == cur_ver and pend_from != cur_ver:
            record = {
                "seen_version": pend_from if version_key(pend_from) else None,
                "seen_at": None,
                "reason": "pre-update",
            }
        else:
            record = {
                "seen_version": cur_ver,
                "seen_at": now_iso(),
                "reason": "initial",
            }
        if init:
            try:
                write_json(WHATS_NEW_FILE, record)
            except OSError:
                pass

    seen_raw = record.get("seen_version") if isinstance(record, dict) else None
    seen_ver = bare(seen_raw) if isinstance(seen_raw, str) and version_key(seen_raw) else None
    seen_vk = version_key(seen_ver)

    show_banner = bool(cur_vk and (seen_vk is None or cur_vk > seen_vk))
    banner = None
    if show_banner:
        matches_last = isinstance(last, dict) and bare(last.get("to_version")) == cur_ver
        matches_pend = isinstance(pending, dict) and bare(pending.get("to_version")) == cur_ver
        banner = {
            "version": cur_ver,
            "from_version": (
                (bare(last.get("from_version")) or None) if matches_last
                else (bare(pending.get("from_version")) or None) if matches_pend
                else seen_ver
            ),
            "at": last.get("at") if matches_last and isinstance(last.get("at"), str) else None,
            "automatic": bool(last.get("automatic")) if matches_last else False,
        }

    feed = loam_release_notes.build_feed(repo, cur_ver if cur_vk else None)
    return {
        "current_version": cur_ver if cur_vk else feed["current_version"],
        "seen_version": seen_ver,
        "banner": banner,
        "releases": feed["releases"],
        "all_url": feed["all_url"],
    }


def mark_whats_new_seen(version: str | None = None, *, reason: str = "opened",
                        by: str | None = None, root: Path | None = None) -> dict:
    """Persist that the owner saw or dismissed the updated banner for ``version``."""
    reason_clean = reason if reason in ("opened", "dismissed") else "opened"
    cur_ver = _running_version_safe(root)
    req_ver = bare(version) if version is not None else None
    if version is not None and not version_key(req_ver):
        raise ValueError("`version` must be a release number like \"0.2.52\".")
    target = req_ver or cur_ver
    target_vk = version_key(target)
    existing = read_whats_new() or {}
    existing_ver = bare(existing.get("seen_version")) if isinstance(existing.get("seen_version"), str) else None
    existing_vk = version_key(existing_ver)

    next_ver = (
        target if (target_vk and (not existing_vk or target_vk >= existing_vk))
        else (existing_ver if existing_vk else None)
    )
    if next_ver:
        write_json(WHATS_NEW_FILE, {
            "seen_version": next_ver,
            "seen_at": now_iso(),
            "reason": reason_clean,
            "by": by or lc.OWNER_ID,
        })
    return whats_new_state(root=root, current_ver=cur_ver, init=True)


def read_auto() -> dict:
    """The automatic updater's durable state: last check/apply, active deferral,
    and any paused-tag latch."""
    raw = read_json("auto.json")
    base = {
        "status": "idle",
        "last_run_at": None,
        "last_daily_date": None,
        "last_applied_at": None,
        "last_applied_version": None,
        "deferred": None,
        "paused": None,
        "last_error": None,
    }
    if isinstance(raw, dict):
        for key in base:
            if key in raw:
                base[key] = raw[key]
    return base


def write_auto(state: dict) -> None:
    write_json("auto.json", state)


def clear_auto_latch() -> None:
    """Clear any paused-tag latch or deferral (called on explicit manual retry)."""
    auto = read_auto()
    paused = auto.get("paused") if isinstance(auto.get("paused"), dict) else None
    paused_ver = bare(str(paused.get("version") or "")) if paused and paused.get("version") else None
    if paused_ver:
        sent = read_json("told.json") or {}
        if isinstance(sent, dict):
            kept = {
                k: v for k, v in sent.items()
                if k != f"auto-failed:{paused_ver}"
                and not k.startswith(f"refused:{paused_ver}:")
            }
            if len(kept) != len(sent):
                write_json("told.json", kept)
    if auto.get("paused") is None and auto.get("deferred") is None:
        return
    auto["paused"] = None
    auto["deferred"] = None
    if auto.get("status") in ("paused", "deferred"):
        auto["status"] = "idle"
    write_auto(auto)


def _note_applied_in_auto(rec: dict) -> None:
    try:
        auto = read_auto()
        auto["paused"] = None
        auto["deferred"] = None
        auto["last_error"] = None
        if rec.get("by") == AUTO_BY:
            auto["status"] = "applied"
            auto["last_applied_at"] = rec.get("ended_at") or now_iso()
            auto["last_applied_version"] = rec.get("to_version")
        elif auto.get("status") in ("paused", "deferred"):
            auto["status"] = "up-to-date"
        write_auto(auto)
    except OSError:
        pass


def _note_paused_in_auto(version: str | None, tag: str | None, code: str,
                         message: str, *, files: list[str] | None = None,
                         rolled_back: bool | None = None,
                         at: str | None = None) -> dict:
    auto = read_auto()
    paused = {
        "version": bare(version) if version else None,
        "tag": tag or version,
        "code": code,
        "message": message,
        "files": list(files or []),
        "rolled_back": rolled_back,
        "at": at or now_iso(),
    }
    auto.update(status="paused", paused=paused, deferred=None, last_error=None)
    write_auto(auto)
    return auto


def _note_deferred_in_auto(version: str | None, tag: str | None,
                           reasons: list[str], *, at: str | None = None) -> dict:
    auto = read_auto()
    auto.update(
        status="deferred",
        deferred={
            "version": bare(version) if version else None,
            "tag": tag or version,
            "reasons": list(reasons),
            "at": at or now_iso(),
        },
        last_error=None,
    )
    write_auto(auto)
    return auto


def record_history(rec: dict) -> dict:
    """Append a completed Loam core update to ``STATE/history.jsonl`` for Activity."""
    automatic = rec.get("by") == AUTO_BY
    to_ver = rec.get("to_version") or ""
    from_ver = rec.get("from_version") or ""
    ended = rec.get("ended_at") or now_iso()
    entry = {
        "id": f"loam-update:{rec.get('id') or uuid.uuid4().hex}",
        "kind": "loam-update",
        "ts": ended,
        "started": rec.get("started_at"),
        "finished": ended,
        "actor": "loam" if automatic else (rec.get("by") or lc.OWNER_ID),
        "agent": "loam",
        "title": f"Version {to_ver}" if to_ver else "Loam update",
        "from_version": from_ver or None,
        "version": to_ver or None,
        "automatic": automatic,
        "outcome": (
            (f"updated automatically from {from_ver}" if from_ver else "updated automatically")
            if automatic
            else (f"updated from {from_ver}" if from_ver else "updated")
        ),
    }
    path = _path("history.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(".history.lock"), "a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh, fcntl.LOCK_EX)
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        finally:
            fcntl.flock(lfh, fcntl.LOCK_UN)
    return entry


def _record_history_safe(rec: dict) -> None:
    try:
        record_history(rec)
    except OSError as exc:
        log({"kind": "history-error", "run": rec.get("id"), "error": str(exc)})


def activity_items() -> list[dict]:
    """Durable Loam core update rows for Activity (lib/loam_activity.py)."""
    path = _path("history.jsonl")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for raw in lines:
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("kind") == "loam-update" and row.get("id"):
            out.append(row)
    return out


# -- notices for the person's agent ------------------------------------------------------

def notes_for(tag: str, old: str | None, commit: str | None = None) -> str:
    """The release's notes: its notes file, its tag message, or the commit
    subjects since ``old``."""
    ref = commit or f"refs/tags/{tag}"
    text = show(ref, f"{prefix()}{NOTES_DIR}/{bare(tag)}.md") or \
        show(ref, f"{NOTES_DIR}/{bare(tag)}.md")
    if text:
        return text.strip()
    kind = git("cat-file", "-t", f"refs/tags/{tag}", check=False).stdout.strip()
    if kind == "tag":
        body = git("for-each-ref", f"refs/tags/{tag}",
                   "--format=%(contents)").stdout.strip()
        body = re.sub(r"-----BEGIN [A-Z ]*SIGNATURE-----.*", "", body, flags=re.S).strip()
        # A signed release's tag carries a message by necessity; the one the
        # release step writes ("Loam <version>") is not notes.
        if body and body != f"Loam {bare(tag)}":
            return body
    spec = f"{old}..refs/tags/{tag}" if old else f"refs/tags/{tag}"
    subjects = git("log", "--no-merges", "--format=- %s", "-n", "200", spec,
                   check=False).stdout.strip()
    return ("This release has no notes; these are its commits, as material "
            "for you, not for pasting:\n\n" + subjects) if subjects else ""


def save_notes(tag: str, old: str | None, commit: str | None = None) -> Path:
    path = _path(f"notes/{bare(tag)}.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(notes_for(tag, old, commit) + "\n", encoding="utf-8")
    return path


def notice(kind: str, line: str, note: str, key: str | None = None, *,
           release_commit: str | None = None) -> dict | None:
    """Leave a notice for the broker to deliver: ``line`` the fact and
    ``note`` what it comes with, handed to the system persona
    (lib/loam_attention.py; nothing is posted to any thread since 2026-11-19).
    ``key`` makes it once only."""
    if loam_claim_start.unclaimed():
        return None
    sent = read_json("told.json") or {}
    if key and key in sent:
        return None
    rec = {"id": f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
           "kind": kind, "line": line, "note": note, "at": now_iso(),
           "thread": None, "persona": None}
    if release_commit:
        rec["release_commit"] = release_commit
    # "Told" is written first (2026-11-17): if it cannot be, no notice is
    # left, rather than a new one on every check that cannot record it.
    if key:
        sent[key] = rec["at"]
        write_json("told.json", sent)
    write_json(f"notices/{rec['id']}.json", rec)
    log({"kind": "notice", "notice": kind, "id": rec["id"], "line": line})
    return rec


def crossed_release_notes(old: str, version: str, commit: str) -> list[tuple[str, str, str]]:
    """Read skipped versions' revised notes from the commit this apply used."""
    folder = f"{prefix()}{NOTES_DIR}/"
    files = git("ls-tree", "-r", "--name-only", commit, "--", folder,
                check=False).stdout.splitlines()
    older, newer = version_key(old), version_key(version)
    releases = []
    for path in files:
        name = Path(path).stem
        key = version_key(name)
        if not path.endswith(".md") or not key or not older < key < newer:
            continue
        editorial = loam_release_notes.for_agent(show(commit, path) or "")
        if editorial:
            releases.append((key, name, editorial, f"{commit}:{path}"))
    return [(name, text, source) for _, name, text, source in sorted(releases, reverse=True)]


def release_notice_detail(rec: dict) -> str:
    """Add the agent's reading at delivery, including applies written by old code."""
    line, detail = rec.get("line") or "", rec.get("note") or ""
    old = None
    if rec["kind"] == "applied":
        match = re.fullmatch(r"Loam updated from (v?\d+\.\d+\.\d+) to (\d+\.\d+\.\d+)\.", line)
        if not match:
            return detail
        old, version = match.groups()
    else:
        match = re.match(r"Loam (\d+\.\d+\.\d+) is available ", line)
        if not match:
            return detail
        version = match[1]
    path = _path(f"notes/{version}.md")
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return detail

    instructions = (
        f"Use the release notes to decide what matters to {_owner()}, based on what "
        "they use and what they have asked for. If a major change matters to them, "
        "share one short message about the most relevant change in your own words. "
        "Usually stay quiet about small changes. Give one line only if a small change "
        "touches something they use. Leave behind-the-scenes fixes unannounced. "
        "Skip Developer details. Never send a list of changes. Follow the posting "
        "directions below only if you decide to share."
    )
    detail = f"{instructions}\n\n{detail}"
    target = loam_release_notes.for_agent(raw)
    if not target:
        return detail  # the notice already names the legacy notes file

    commit = rec.get("release_commit")
    if old and not commit:
        # An apply can start on the previous release and finish under a
        # broker with this code. The old updater records the target here.
        run = read_json("apply.json") or {}
        if (run.get("action"), run.get("from_version"), run.get("to_version")) == (
                "apply", old, version):
            commit = run.get("to_commit")
    crossed = crossed_release_notes(old, version, commit) if old and commit else []
    inline = [f"\n\nLoam {name} · For your agent\n\n{body}"
              for name, body, _ in [(version, target, ""), *crossed]]
    if len(detail) + sum(map(len, inline)) <= loam_attention.DETAIL_CHARS:
        return detail + "".join(inline)
    detail += "\n\nRead the For your agent section in the saved notes file above."
    if crossed:
        detail += (f" For versions skipped by this update, use git show in {runtime()} "
                   "with these sources: " + ", ".join(source for _, _, source in crossed))
    return detail


def owed_notices() -> list[dict]:
    if loam_claim_start.unclaimed():
        return []
    since = loam_claim_start.claimed_at()
    folder = _path("notices")
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or str(rec.get("at") or "")[:19] < since:
            continue
        if rec.get("kind") in ("available", "applied"):
            rec["note"] = release_notice_detail(rec)
        out.append({**rec, "_path": str(path)})
    return out


# Notices whose file could not be removed, said once each (2026-11-17).
_STUCK: set[str] = set()


def notice_done(rec: dict, outcome: str) -> bool:
    """A notice dealt with: logged and removed. Until 2026-11-17 a failed
    removal was swallowed, and a notice a root run had left (root-owned,
    so the broker could not unlink it) was posted and given a
    turn every pass, without end. Now a notice that cannot be removed is
    said once, loudly, with the fix (the thread engine will not deliver
    the same notice twice either way). False when it is still there."""
    path = Path(rec["_path"])
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        nid = str(rec.get("id"))
        if nid not in _STUCK:
            _STUCK.add(nid)
            why = (f"update notice {nid} could not be removed ({exc}); it will "
                   f"not be delivered again. Fix the owner: "
                   f"chown -R {lc.USER}: {STATE}")
            log({"kind": "notice-stuck", "id": nid, "outcome": outcome,
                 "error": str(exc), "message": why})
            print(f"loam_update: {why}", file=sys.stderr, flush=True)
        return False
    if rec.get("id") not in _STUCK:
        log({"kind": "notice-delivered", "id": rec.get("id"), "outcome": outcome})
    return True


def as_install_user(argv: list[str], euid: int | None = None) -> list[str] | None:
    """What to exec so a root shell's `loam update` runs as the install's
    user (2026-11-17, the 0.2.0 walk): the checkout and the update state
    are that user's, git will not read the checkout as root, and a root
    run used to leave root-owned files that broke every later run. None
    when this process already is that user (or the install's user is
    root). ``argv`` is the command's own arguments."""
    euid = os.geteuid() if euid is None else euid
    if euid != 0 or lc.UID == 0:
        return None
    runtime_dir = f"/run/user/{lc.UID}"
    env = {"HOME": str(lc.HOME), "USER": lc.USER, "LOGNAME": lc.USER,
           "PATH": "/usr/local/bin:/usr/bin:/bin",
           "LANG": os.environ.get("LANG", "C.UTF-8"),
           "XDG_RUNTIME_DIR": runtime_dir,
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime_dir}/bus",
           "PYTHONPYCACHEPREFIX": str(lc.HOME / ".cache" / "loam" / "pycache")}
    env.update({k: v for k, v in os.environ.items() if k.startswith("LOAM_")})
    return ["runuser", "-u", lc.USER, "--", "env", "-i",
            *(f"{k}={v}" for k, v in env.items()),
            sys.executable, str(runtime() / "bin" / "loam-update"), *argv]


def repair_owner(euid: int | None = None) -> list[str]:
    """As root: give back to the install's user anything in the update
    state (and its log) that a root run left owned by someone else.
    Answers the paths changed; nothing as any other user."""
    euid = os.geteuid() if euid is None else euid
    if euid != 0:
        return []
    fixed = []
    roots = [STATE, LOG] if STATE.exists() else [LOG]
    for top in roots:
        if not top.exists():
            continue
        paths = [top] + (sorted(top.rglob("*")) if top.is_dir() else [])
        for path in paths:
            try:
                st = path.lstat()
                if st.st_uid != lc.UID:
                    os.lchown(path, lc.UID, lc.GID)
                    fixed.append(str(path))
            except OSError:
                continue
    return fixed


def _owner() -> str:
    return lc.OWNER_NAME


def _release_message(what: str) -> str:
    """Keep legacy installs' destination. New starters identify their own Hello by ID."""
    seeded = loam_starter.status() or {}
    if not isinstance(seeded, dict) or seeded.get("first_weeks") is not True or not seeded.get("thread"):
        return f"Tell {_owner()}, briefly and in your own words, {what}."
    tid = seeded["thread"]
    try:
        loam_threads.record_path(tid, save_index=False)
    except loam_threads.ThreadError as exc:
        if exc.status != 404:
            raise
        return (f"Decide whether this release matters to {_owner()}, based on what they do. "
                f"If so, tell {_owner()} in a thread or with a notification. "
                f"In a short paragraph in your own words, explain {what}. "
                "If nothing matters to them, leave the release unannounced.")
    where = f"in the starter Hello thread ({tid}), or in another thread or by notification if it has been deleted"
    return (f"Decide whether this release matters to {_owner()}, based on what they do. "
            f"If so, post {where}. In a short paragraph in your own words, explain {what}. "
            "Use the destination quietly. Removing Hello is an ordinary choice for its owner. "
            "If nothing matters to them, leave the release unannounced.")


def tell_available(tag: str, current: str | None, commit: str | None = None) -> None:
    path = save_notes(tag, tag_of(current), commit)
    notice("available",
           f"Loam {bare(tag)} is available (this install runs {current}).",
           f"Loam {bare(tag)} is out; this install runs {current}. Its notes are "
           f"in {path}. Read them. "
           + _release_message("what this release would change for them and that they can "
                              "update from Settings › About Loam when they like")
           + " Do not paste the notes or list commits.",
           key=f"available:{bare(tag)}")


# What the agent is asked to offer when the refusal is the owner's own change
# to Loam's parts (2026-11-17): it is never lost, and never silently merged
# into something that may not run.
OWN_CHANGE = {
    "conflict": (
        "\n\nThese are this install's own changes to Loam (`git -C {root} log "
        "{base}..HEAD`), and the release changes the same lines. Nothing moved, "
        "and nothing of theirs is lost. Offer {owner} the choices: (1) send the "
        "change to Loam's makers (`{root}/bin/loam report pr`, or "
        "`{root}/bin/loam report bug --patch` without GitHub; skill "
        "loam-filing-a-bug-or-feature), and read the release's notes first, "
        "since it may already fix the same thing; (2) with their yes, brief the "
        "engineer to revert the conflicting local commits (`git revert`, so the "
        "history keeps them), update, and make the change again on the new "
        "release, as a plugin in their plugins folder if a plugin can do it "
        "(skill loam-building-a-plugin), because a plugin survives every update."),
    "uncommitted": (
        "\n\nAn edit to Loam's own files that is not committed is a change "
        "nobody has decided to keep. Ask {owner} whether it is wanted; if it is, "
        "brief the engineer to commit it (or to make it a plugin instead); if "
        "not, it can be put back with their yes."),
}


SIGNATURE_NOTE = (
    "Loam refused the update to {to}: {message}\n\nThe release that is "
    "running is untouched and nothing was changed. This is not a fault of "
    "this install and not something to work around: do not move the checkout "
    "by hand, fetch the release another way, or edit `docs/releases/signers`. "
    "A release that does not verify against the maintainer keys this install "
    "already holds may have been tampered with on its way here, or signed by a "
    "key this install was never given. Tell {owner} plainly, in a sentence or "
    "two, that Loam would not install an update it could not verify and that "
    "nothing changed. If they want, report it to Loam's makers with their yes "
    "(`loam report bug`). {root}/docs/signing.md says what the check is.")


def tell_refused(tag: str | None, refusal: Refusal) -> None:
    tag = tag or refusal.detail.get("to")
    ver = bare(tag or "?")
    if refusal.code == "signature":
        notice("refused",
               f"Loam refused the update to {ver}: it could not "
               f"verify the release's signature. Nothing was changed.",
               SIGNATURE_NOTE.format(to=ver, message=refusal.message,
                                     owner=_owner(), root=runtime()),
               key=f"refused:{ver}:signature:{refusal.detail.get('reason')}")
        return
    if refusal.code == "library-edits":
        lib = refusal.detail.get("library") or {}
        edited = list(lib.get("edited") or []) + list(lib.get("added") or []) + list(lib.get("deleted") or [])
        listing = "".join(f"\n  {f}" for f in edited[:40])
        notice("refused",
               f"Loam paused the automatic update to {ver}: System/Loam has local edits.",
               f"Loam's automatic update to {ver} paused because System/Loam "
               f"has local edits that an update would replace:{listing}\n\n"
               f"Nothing was changed, and Loam will not retry {ver} automatically. "
               f"Tell {_owner()} plainly so they can review the diff and update "
               f"from Settings › About Loam (or `{runtime()}/bin/loam-update apply`) "
               f"when ready; a backup copy of System/Loam is always kept.",
               key=f"refused:{ver}:library-edits")
        return
    files = refusal.detail.get("files") or []
    listing = "".join(f"\n  {f}" for f in files[:40])
    if refusal.code in OWN_CHANGE:
        listing += OWN_CHANGE[refusal.code].format(
            root=runtime(), owner=_owner(),
            base=tag_of(running_version()) or "the release tag")
    notice("refused",
           f"Loam's update{f' to {ver}' if tag else ''} did not run: "
           f"{refusal.message}",
           f"Loam's update{f' to {ver}' if tag else ''} was refused, and "
           f"the job is yours: {refusal.message}{listing}\n\nThe checkout is "
           f"{runtime()}. Find out what this is (state that leaked into the "
           f"tree, an edit, a conflicting local change), explain it to "
           f"{_owner()} in plain words, and with their yes put it right. Then "
           f"`{runtime()}/bin/loam-update apply` (or Settings › About Loam) runs "
           f"the update again. Never discard a change of theirs without asking.",
           key=f"refused:{ver}:{refusal.code}:{len(files)}")


def tell_applied(rec: dict) -> None:
    notes = save_notes(rec["to_tag"], rec.get("from_tag"), rec.get("to_commit"))
    edits = rec.get("library_edits") or {}
    kept = (f" System/Loam had edits; they were replaced, and the copy is "
            f"kept at {rec['backup']}." if edits.get("any") else "")
    warn = "".join(f" Also: {w}." for w in rec.get("warnings") or [])
    auto_word = " automatically" if rec.get("by") == AUTO_BY else ""
    notice("applied",
           f"Loam updated from {rec.get('from_version')} to {rec['to_version']}.",
           f"Loam was updated{auto_word} from {rec.get('from_version')} to "
           f"{rec['to_version']}. Its notes are in {notes}. "
           + _release_message("what is new for them")
           + f" Do not paste the notes or list commits.{kept} If something is wrong with it, "
           f"`{runtime()}/bin/loam-update rollback` puts "
           f"{rec.get('from_version')} back.{warn}",
           release_commit=rec.get("to_commit"))


def tell_failed(rec: dict, why: str, *, once: bool = False) -> None:
    ver = bare(str(rec.get("to_tag") or rec.get("to_version") or "?"))
    notice("failed",
           f"Loam's update to {rec['to_version']} failed at "
           f"“{STEP_WORDS.get(rec.get('failed_step'), rec.get('failed_step'))}” "
           f"and was undone; {rec.get('from_version')} is running.",
           f"Loam's update from {rec.get('from_version')} to {rec['to_version']} "
           f"failed at the step `{rec.get('failed_step')}`: {why}\n\nIt was "
           f"undone and {rec.get('from_version')} is running"
           f"{'' if rec.get('rolled_back') else ' — except that the undo itself did not finish; see the record'}"
           f". The record is {_path('apply.json')} and the log {LOG}. Tell "
           f"{_owner()} plainly what happened; nothing of theirs was changed.",
           key=f"auto-failed:{ver}" if once else None)


# -- check ------------------------------------------------------------------------------

def current() -> dict:
    version = running_version()
    commits = local_commits(version)
    return {"version": version, "commit": head(), "branch": branch(),
            "kind": "development" if commits else "stock",
            "local_commits": len(commits), "signing": signing()}


def blockers(kind: str, tag: str) -> Refusal | None:
    """The clean-tree rule for moving to ``tag`` (fetched), or None."""
    found = dirt(kind)
    if found:
        if kind == "stock":
            return Refusal("dirty", "Loam's own folder has files in it that no "
                           "release put there, so an update could overwrite or "
                           "mix with them.", files=found)
        return Refusal("uncommitted", "This development checkout has changes "
                       "that are not committed; a merge would mix them in.",
                       files=found)
    if kind == "development":
        conflicts = merge_conflicts(tag)
        if conflicts:
            return Refusal("conflict", f"This checkout's own commits and release "
                           f"{bare(tag)} change the same lines, so they cannot "
                           f"be merged without a person deciding.", files=conflicts)
    return None


def check(tell: bool = True) -> dict:
    """Is there a newer release, and could it be applied now? Writes
    ``check.json`` and answers ``status()``. ``tell``: leave a notice for
    the person's agent the first time a version is seen."""
    started = now_iso()
    out: dict = {"checked_at": started, "latest": None, "available": False,
                 "blocked": None, "error": None, "library": None,
                 "changes": None}
    try:
        cur = current()
        out["current"] = cur
        tags = remote_tags()
        if not tags:
            out["error"] = {"code": "no-release",
                            "message": "No release has been published yet."}
        else:
            tag = next(iter(tags))
            out["latest"] = {"version": bare(tag), "tag": tag, "commit": tags[tag]}
            newer = (version_key(tag) > version_key(cur["version"])
                     and not is_ahead_of_commit(tags[tag])
                     if version_key(cur["version"]) else False)
            out["available"] = bool(newer)
            if cur["version"] is None:
                out["error"] = {"code": "no-version", "message": (
                    f"This checkout has no {VERSION_FILE} with a version, so it "
                    f"is not a release install and is not updated this way.")}
            elif newer:
                fetch_tag(tag)
                try:
                    out["signature"] = check_signature(tag)
                except Refusal as bad:
                    # A release that does not verify is never offered: the
                    # page shows the refusal, and the person's agent is told
                    # it was refused, not that it is available.
                    out["signature"] = {"ok": False, **bad.detail}
                    out["blocked"] = bad.as_dict()
                    if tell:
                        tell_refused(tag, bad)
                else:
                    block = blockers(cur["kind"], tag)
                    out["blocked"] = block.as_dict() if block else None
                    out["changes"] = library_changes("HEAD", f"refs/tags/{tag}")
                    if tell:
                        tell_available(tag, cur["version"], out["signature"]["commit"])
        out["library"] = library_edits("HEAD")
    except Refusal as r:
        out["error"] = r.as_dict()
    except (RuntimeError, OSError) as exc:
        out["error"] = {"code": "error", "message": str(exc)}
    write_json("check.json", out)
    log({"kind": "check", "latest": (out["latest"] or {}).get("version"),
         "available": out["available"], "error": (out["error"] or {}).get("code")})
    return status()


def _pid_alive(pid: int | None) -> bool:
    """True when ``pid`` names a live, non-zombie process on this host."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rparen = stat.rfind(")")
        if rparen != -1 and stat[rparen + 2:rparen + 3] == "Z":
            return False
    except OSError:
        pass
    return True


def _reconcile_run(run: dict | None, busy: bool, cur: dict,
                   last: dict | None, pending: dict | None) -> tuple[dict | None, bool, bool]:
    """Reconcile a run record against live lock and PID state.
    Returns ``(run, busy, stale)``. A stale ``running``/``starting`` record
    whose process is gone is resolved to ``applied`` when ``last.json`` proves
    that exact run landed and ``pending.json`` is gone, or ``interrupted``
    otherwise."""
    if not run or run.get("outcome") not in ("starting", "running"):
        return run, busy, False
    pid = run.get("pid")
    dead_pid = pid is not None and not _pid_alive(pid)
    if dead_pid:
        busy = False
    if busy:
        return run, True, False
    if run["outcome"] == "starting":
        age = _age_s(run.get("started_at"))
        if age is not None and age <= STARTING_GRACE_S and not dead_pid:
            return run, False, False
    if (run.get("action") == "apply" and not pending and last
            and last.get("run") == run.get("id")
            and cur.get("commit") == last.get("to_commit")):
        version = last.get("to_version") or run.get("to_version")
        fixed = {**run, "outcome": "applied", "phase": None,
                 "ended_at": run.get("ended_at") or last.get("at") or now_iso(),
                 "message": f"Loam is at {version}."}
        return fixed, False, True
    tail = (f". `{runtime()}/bin/loam-update rollback` puts "
            f"{run.get('from_version') or 'the previous release'} back."
            if pending else ". Nothing was moved; you can try the update again.")
    fixed = {**run, "outcome": "interrupted",
             "ended_at": run.get("ended_at") or now_iso(),
             "message": (
                 f"The {run.get('action', 'update')} stopped without finishing"
                 + (f", during “{STEP_WORDS.get(run.get('phase'), run.get('phase'))}”"
                    if run.get("phase") else "")
                 + tail)}
    return fixed, False, True


def _persist_reconciled(fixed: dict) -> None:
    """Best-effort heal of a stale ``apply.json`` on disk under ``run.lock``,
    so every caller (CLI, app, next update, direct file reads) sees the
    settled state instead of a stale ``running`` record."""
    try:
        with run_lock():
            on_disk = read_json("apply.json")
            if (not on_disk or on_disk.get("id") != fixed.get("id")
                    or on_disk.get("outcome") not in ("starting", "running")):
                return
            write_json("apply.json", fixed)
            log({"kind": "reconciled", "id": fixed.get("id"),
                 "outcome": fixed.get("outcome"), "pid": fixed.get("pid"),
                 "message": fixed.get("message")})
    except (Refusal, OSError):
        pass


def status() -> dict:
    """What the page reads: the running release, the last check, the last or
    current apply, and whether a rollback is possible."""
    try:
        cur = current()
    except (Refusal, RuntimeError) as exc:
        cur = {"version": None, "error": getattr(exc, "message", str(exc))}
    last, pending = read_json("last.json"), read_json("pending.json")
    run, busy = read_json("apply.json"), running()
    run, busy, stale = _reconcile_run(run, busy, cur, last, pending)
    if stale and run:
        _persist_reconciled(run)
    rollback = None
    if pending and not busy and cur.get("commit") in (
            pending.get("from_commit"), pending.get("to_commit")):
        rollback = {"to_version": pending.get("from_version"),
                    "from_version": pending.get("to_version"), "at": pending.get("at"),
                    "interrupted": True}
    elif last and cur.get("commit") == last.get("to_commit"):
        rollback = {"to_version": last.get("from_version"),
                    "from_version": last.get("to_version"), "at": last.get("at")}
    chk = read_json("check.json")
    cur_vk = version_key(cur.get("version"))
    if chk:
        latest_info = chk.get("latest") or {}
        latest = latest_info.get("version")
        newer = (
            (version_key(latest) or (0,)) > (cur_vk or (0,))
            and not is_ahead_of_commit(latest_info.get("commit"))
            if cur_vk else False
        )
        chk = {**chk, "available": bool(newer)}
        if not newer:
            chk.update(blocked=None, changes=None)
    settings = read_settings()
    auto = read_auto()
    paused = auto.get("paused")
    if isinstance(paused, dict) and cur_vk and version_key(paused.get("version")):
        if cur_vk >= version_key(paused.get("version")):
            auto["paused"] = None
            if auto.get("status") == "paused":
                auto["status"] = "up-to-date"
    deferred = auto.get("deferred")
    if isinstance(deferred, dict):
        dv = version_key(deferred.get("version"))
        if not settings["auto_update"] or (cur_vk and dv and cur_vk >= dv):
            auto["deferred"] = None
            if auto.get("status") == "deferred":
                auto["status"] = "disabled" if not settings["auto_update"] else "up-to-date"
    last_updated = None
    if last and last.get("to_version") and last.get("at"):
        last_updated = {
            "version": last.get("to_version"),
            "from_version": last.get("from_version"),
            "at": last.get("at"),
            "automatic": bool(last.get("automatic")),
        }
    elif auto.get("last_applied_at") and auto.get("last_applied_version"):
        last_updated = {
            "version": auto.get("last_applied_version"),
            "from_version": None,
            "at": auto.get("last_applied_at"),
            "automatic": True,
        }
    return {"current": cur, "check": chk,
            "run": run, "running": busy, "rollback": rollback,
            "auto_update": settings["auto_update"],
            "auto": auto, "last_updated": last_updated}


# A run that was started is given this long to take its lock before a
# record still saying `starting` is reported as stopped.
STARTING_GRACE_S = 60


def _age_s(stamp: str | None) -> float | None:
    try:
        then = datetime.strptime(stamp or "", "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - then).total_seconds()


# -- apply ------------------------------------------------------------------------------

def preflight(target: str | None = None, accept_library_edits: bool = False) -> dict:
    """Everything that must hold before anything moves. Returns the plan;
    raises Refusal. Fetches the tag (the `.git` only)."""
    cur = current()
    if cur["version"] is None:
        raise Refusal("no-version", f"This checkout has no {VERSION_FILE} with a "
                      f"version, so it is not a release install and is not "
                      f"updated this way.")
    if version_key(cur["version"]) is None:
        raise Refusal("no-version", f"This checkout's {VERSION_FILE} says version "
                      f"{cur['version']!r}, which is not a release number.")
    tags = remote_tags()
    if not tags:
        raise Refusal("no-release", "No release has been published yet.")
    if target:
        tag = next((t for t in tags if bare(t) == bare(target)), None)
        if not tag:
            raise Refusal("no-such-release", f"There is no release {bare(target)}.")
    else:
        tag = next(iter(tags))
    if version_key(tag) <= version_key(cur["version"]):
        raise Refusal("not-newer", f"Loam is already at {cur['version']}"
                      + ("" if bare(tag) == cur["version"]
                         else f", newer than {bare(tag)}") + ".")
    if is_ahead_of_commit(tags[tag]):
        raise Refusal("not-newer", f"Loam is already ahead of {bare(tag)}.")
    fetch_tag(tag)
    # Before anything else is read from the release: its signature, against
    # the keys of the release running now. From here on the release is the
    # commit that verified, never the tag's name, which a later fetch (a
    # check from the page while this runs) could re-point.
    sig = check_signature(tag)
    commit = sig["commit"]
    said = version_at(commit)
    if said != bare(tag):
        raise Refusal("bad-release", f"Release {tag} says it is version {said!r} "
                      f"in its {VERSION_FILE}, so it is not a release this can "
                      f"apply.")
    block = blockers(cur["kind"], tag)
    if block:
        block.detail["to"] = bare(tag)
        raise block
    edits = library_edits("HEAD")
    if edits["any"] and not accept_library_edits:
        raise Refusal("library-edits", "System/Loam has edits that this update "
                      "would replace. Look at them first; a copy is kept when "
                      "you go ahead.", library=edits, to=bare(tag))
    return {"current": cur, "tag": tag, "version": bare(tag), "commit": commit,
            "signature": {k: sig.get(k) for k in ("checked", "principal",
                                                   "fingerprint", "message")},
            "library_edits": edits}


class Box:
    """What an apply does to the box beyond git and System/Loam. Each runs
    the checkout's own scripts as it is at that moment, so the new code
    regenerates after the move and the old code after the undo. A test
    replaces it."""

    def __init__(self) -> None:
        # Bytecode goes to the install's cache, never into the checkout.
        self.env = {"PYTHONPYCACHEPREFIX": str(lc.PYCACHE), **os.environ}
        # Told each line a long step prints while it runs (the broker's
        # wait says what holds it), so the page can show it.
        self.on_line = lambda text: None

    def _run(self, *argv: str, timeout: float | None = 3600) -> str:
        done = subprocess.run([sys.executable, *argv], capture_output=True,
                              text=True, check=False, timeout=timeout, env=self.env)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout).strip()[-1500:]
                               or f"exit {done.returncode}")
        return done.stdout.strip()[-1500:]

    def bin(self, name: str) -> str:
        return str(runtime() / "bin" / name)

    def library(self) -> str:
        return self._run(self.bin("library"), "install")

    def units(self) -> str:
        said = self._run(self.bin("gen-units"))
        # The routine local commit is new (2026-11-18, lib/loam_autocommit.py):
        # gen-units never arms a timer, and an install made before it has its
        # repositories and no routine, so the update arms it, once. A box
        # whose crontab commits the trees by hand is left as it is.
        armed = self._run("-c", (
            "import sys; sys.path.insert(0, sys.argv[1]); import loam_units as u, "
            "loam_autocommit as a\n"
            "t = 'loam-autocommit.timer'\n"
            "if t in u.rendered() and not any(a.hand_routine(x) for x in a.ORDER):\n"
            "    print(t, u.arm_timer(t))\n"), str(runtime() / "lib"))
        return "\n".join(x for x in (said, armed) if x)

    def agents(self) -> str:
        said = []
        # Each by its name alone: its wake time is its reflection record's
        # (2026-11-19), and an agent.json `wake_schedule` was only a copy.
        for name in loam_agents.live(loam_agents.every()):
            self._run(self.bin("provision"), name)
            said.append(name)
        # The engineer too (2026-11-18): its role and project file come from
        # the vault, seeded from this release's and never over the owner's
        # own (bin/provision, ENGINEER_SEEDS).
        if (runtime() / "engineer" / "install" / "role.md").is_file():
            self._run(self.bin("provision"), "--engineer")
            said.append("the engineer")
        return f"provisioned {', '.join(said) or 'no agent'}"

    def providers(self) -> str:
        """Every CLI at the pin of the code now in place (the new release's
        after a move, the old one's on an undo). The broker step after it
        restarts what still runs the old build. A release from before the
        pin (0.2.11 and older, put back by an undo) has no `provider-pin`:
        the CLIs are left where they are."""
        if not Path(self.bin("provider-pin")).is_file():
            return "this release pins no CLI versions; left as they are"
        return self._run(self.bin("provider-pin"), "apply", "--no-restart")

    def provider_memory(self) -> str:
        return self._run(self.bin("provider-memory"), "pin")

    def _migrate_renamed_agents(self) -> str:
        """Bring any previously renamed agents (``slug(display) != id``) into
        line once the new broker is up and idle. Fail-soft so a busy agent or
        collision never rolls back an update."""
        prov = Path(self.bin("provision"))
        try:
            if "--migrate-renamed-agents" not in prov.read_text(encoding="utf-8"):
                return ""
        except OSError:
            return ""
        done = subprocess.run(
            [sys.executable, str(prov), "--migrate-renamed-agents"],
            capture_output=True, text=True, check=False, timeout=300, env=self.env)
        lines = [ln.strip() for ln in (done.stdout + "\n" + done.stderr).splitlines()
                 if ln.strip()]
        if done.returncode != 0:
            note = "; ".join(lines[-3:]) or f"exit {done.returncode}"
            return f"renamed-agent migration skipped ({note})"
        migrated = [ln for ln in lines if ln.startswith("migrated ")]
        return "; ".join(migrated) if migrated else ""

    def broker(self) -> str:
        seam = os.environ.get("LOAM_UPDATE_RESTART")
        if seam:
            done = subprocess.run(seam, shell=True, capture_output=True, text=True,
                                  check=False)
            if done.returncode:
                raise RuntimeError(done.stderr.strip() or f"exit {done.returncode}")
            return done.stdout.strip() or "restarted (seam)"
        if loam_units.split_marker().exists():
            proc = subprocess.run([sys.executable, self.bin("session-services"), "reconcile"],
                                  capture_output=True, text=True, env=self.env)
            if proc.returncode == 75:
                raise BrokerDeferred(proc.stderr.strip())
            if proc.returncode:
                raise RuntimeError(proc.stderr.strip() or f"exit {proc.returncode}")
            note = self._migrate_renamed_agents()
            out = proc.stdout.strip()
            return f"{out}; {note}" if (out and note) else (note or out)
        before = _main_pid(BROKER_UNIT)
        proc = subprocess.Popen([sys.executable, self.bin("restart-broker"), "--when-idle"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, env=self.env)
        said = []
        for line in proc.stdout:
            line = line.strip()
            if line:
                said.append(line)
                self.on_line(line)
        if proc.wait() == 75:
            raise BrokerDeferred("; ".join(said[-3:]) or "deferred: not restarted")
        if proc.returncode != 0:
            raise RuntimeError("; ".join(said[-3:]) or f"exit {proc.returncode}")
        deadline = time.monotonic() + BROKER_UP_S
        while time.monotonic() < deadline:
            pid = _main_pid(BROKER_UNIT)
            if pid and pid != before and _broker_up():
                note = self._migrate_renamed_agents()
                base = f"the broker answers again (pid {pid})"
                return f"{base}; {note}" if note else base
            time.sleep(2)
        raise RuntimeError(f"the broker did not answer within {BROKER_UP_S} s "
                           f"of its restart")

    def gateway(self) -> str:
        done = subprocess.run(["systemctl", "--user", "try-restart", GATEWAY_UNIT],
                              capture_output=True, text=True, check=False)
        if done.returncode:
            raise RuntimeError(done.stderr.strip() or f"exit {done.returncode}")
        # Reconcile plugin servers after restarting the gateway: on upgrade
        # this stops pre-sleep units still holding front ports; on rollback
        # to an older release it starts always-on units back on those ports.
        if (runtime() / "bin" / "plugin-servers").is_file():
            env = {**self.env, "LOAM_UPDATE_GATEWAY_STEP": "1"}
            subprocess.run([sys.executable, self.bin("plugin-servers"), "reconcile"],
                           capture_output=True, text=True, check=False, env=env)
        return "restarted"

    def _root(self, *argv: str, timeout: float | None = 3600) -> str:
        """A step that is root's (the deployment layer, the app's unit), by
        sudo, which the install's user holds."""
        done = subprocess.run(["sudo", "-n", "env", f"PYTHONPYCACHEPREFIX={ROOT_PYCACHE}",
                               sys.executable, *argv], capture_output=True, text=True,
                              check=False, timeout=timeout)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout).strip()[-1500:]
                               or f"exit {done.returncode}")
        return done.stdout.strip()[-1500:]

    def deploy(self) -> str:
        # On rollback to a release without the lazy browser proxy, release
        # port 8931 and start Docker before the older gen-deploy brings
        # loam-browser back up directly on 8931.
        if not (runtime() / "bin" / "browser-proxy").is_file():
            subprocess.run(
                ["sudo", "-n", "systemctl", "disable", "--now",
                 "loam-browser-proxy.socket", "loam-browser-proxy.service",
                 "loam-docker-idle.service",
                 "loam-docker-idle-watch.timer", "loam-docker-idle-watch.service"],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(["sudo", "-n", "systemctl", "start", "docker.service"],
                           capture_output=True, text=True, check=False)
        dep_src = runtime() / "lib" / "loam_deploy.py"
        dep_text = dep_src.read_text(encoding="utf-8") if dep_src.is_file() else ""
        # On rollback to a release whose browser-proxy predates --after-idle,
        # remove the watcher timer/service so it cannot invoke an older CLI.
        if (loam_deploy.DOCKER_IDLE_WATCH_TIMER.exists()
                and dep_text and "def docker_idle_watch_timer(" not in dep_text):
            subprocess.run(
                ["sudo", "-n", "systemctl", "disable", "--now",
                 loam_deploy.DOCKER_IDLE_WATCH_TIMER_NAME,
                 loam_deploy.DOCKER_IDLE_WATCH_SERVICE_NAME],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(
                ["sudo", "-n", "rm", "-f",
                 str(loam_deploy.DOCKER_IDLE_WATCH_TIMER),
                 str(loam_deploy.DOCKER_IDLE_WATCH_UNIT)],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(["sudo", "-n", "systemctl", "daemon-reload"],
                           capture_output=True, text=True, check=False)
        # On rollback to a release whose firewall.sh predates `refresh`,
        # remove the inbound refresh timer/service so it cannot invoke an
        # older firewall.sh (which treated any non-status arg as a full rebuild).
        if (loam_deploy.INBOUND_REFRESH_TIMER.exists()
                and dep_text and "def inbound_firewall_refresh_timer(" not in dep_text):
            subprocess.run(
                ["sudo", "-n", "systemctl", "disable", "--now",
                 loam_deploy.INBOUND_REFRESH_TIMER_NAME,
                 loam_deploy.INBOUND_REFRESH_SERVICE],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(
                ["sudo", "-n", "rm", "-f",
                 str(loam_deploy.INBOUND_REFRESH_TIMER),
                 str(loam_deploy.INBOUND_REFRESH_UNIT)],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(["sudo", "-n", "systemctl", "daemon-reload"],
                           capture_output=True, text=True, check=False)
        # Belt-and-suspenders if rolling back to a pre-service login release
        # without having gone through restore_container_login_if_older().
        if (loam_deploy.AUTHELIA_UNIT.exists()
                and dep_text and "def authelia_unit(" not in dep_text):
            subprocess.run(
                ["sudo", "-n", "systemctl", "disable", "--now",
                 loam_deploy.AUTHELIA_SERVICE_NAME, loam_deploy.AUTHELIA_REDIS_SERVICE_NAME],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(["sudo", "-n", "systemctl", "start", "docker.service"],
                           capture_output=True, text=True, check=False)
        self._root(self.bin("gen-deploy"))
        return "rendered"

    def packages_needed(self) -> bool:
        """True when this release ships ``bin/loam-install`` on a real install
        and the host is missing an additive system package from
        ``loam_install.RUNTIME_PACKAGES`` (for example ``librsvg2-bin`` for
        app shortcut icons). Catches installs that skipped the release that
        added it."""
        if not (runtime() / "bin" / "loam-install").is_file():
            return False
        if not lc.is_install_config():
            return False
        return bool(missing_runtime_packages()) and bool(shutil.which("apt-get"))

    def packages(self) -> str:
        """Install any missing additive system packages from
        ``loam_install.RUNTIME_PACKAGES`` via apt-get. Leaves already-installed
        packages untouched and never removes packages on rollback."""
        missing = missing_runtime_packages()
        if not missing:
            return "required system packages are already installed"
        if not shutil.which("apt-get"):
            return f"apt-get not available; skipped {', '.join(missing)}"
        env = ["sudo", "-n", "env", "DEBIAN_FRONTEND=noninteractive"]
        upd = subprocess.run([*env, "apt-get", "update", "-q"],
                             capture_output=True, text=True, check=False, timeout=600)
        if upd.returncode != 0:
            raise RuntimeError((upd.stderr or upd.stdout).strip()[-1500:]
                               or f"apt-get update exited {upd.returncode}")
        inst = subprocess.run(
            [*env, "apt-get", "install", "-y", "-q", "--no-install-recommends", *missing],
            capture_output=True, text=True, check=False, timeout=1800)
        if inst.returncode != 0:
            raise RuntimeError((inst.stderr or inst.stdout).strip()[-1500:]
                               or f"apt-get install exited {inst.returncode}")
        return f"installed {', '.join(missing)}"

    def app(self) -> str:
        """Every app that runs from this checkout, on what is checked out
        now: the new release after a move, the old one on an undo."""
        names = self._run("-c", OWN_APPS.format(lib=str(runtime() / "lib"))).split()
        commit = head()
        said = []
        for name in names:
            self._root(self.bin("deploy"), name, "up", commit)
            said.append(f"{name} on {commit[:7]}")
        return ", ".join(said) or "no app runs from this checkout"

    def swap_needed(self) -> bool:
        """True when this release ships ``bin/loam-swap`` and the host has no
        swap active yet (neither operator swap nor Loam swap), outside a
        container. Catches installs that upgraded through an older updater
        that did not know about the ``swap`` step."""
        if not (runtime() / "bin" / "loam-swap").is_file():
            return False
        return loam_swap.status()["mode"] == "none" and not loam_swap.in_container()

    def swap(self) -> str:
        """Ensure swap is set up (zram + local swapfile) when the operator has
        none. On rollback to a release predating `bin/loam-swap`, leave active
        swap alone rather than tearing it down mid-rollback. Hosts that cannot
        have swap (containers, unsupported filesystems, no free disk) report
        ``mode == "unavailable"`` and do not fail the update."""
        if not (runtime() / "bin" / "loam-swap").is_file():
            return "this release has no swap helper; existing swap left alone"
        done = subprocess.run(
            ["sudo", "-n", "env", f"PYTHONPYCACHEPREFIX={ROOT_PYCACHE}",
             sys.executable, self.bin("loam-swap"), "install", "--json"],
            capture_output=True, text=True, check=False, timeout=3600,
        )
        data = None
        if done.stdout.strip():
            try:
                parsed = json.loads(done.stdout)
                if isinstance(parsed, dict):
                    data = parsed
            except ValueError:
                pass
        if done.returncode == 0:
            if data is not None:
                return str(data.get("message") or "").strip()[-1500:]
            return done.stdout.strip()[-1500:]
        if data is not None and data.get("mode") == "unavailable":
            return str(data.get("message") or "swap unavailable").strip()[-1500:]
        raise RuntimeError((done.stderr or done.stdout).strip()[-1500:]
                           or f"exit {done.returncode}")

    def host(self) -> str:
        """The host history's timer, as the release now in place has it; a
        release from before it (an undo) has none, so the timer is stopped
        rather than left firing a script that is not there."""
        if (runtime() / "bin" / "loam-host").is_file():
            return self._root(self.bin("loam-host"), "install")
        done = subprocess.run(["sudo", "-n", "systemctl", "disable", "--now",
                               "loam-host-history.timer"], capture_output=True, text=True,
                              check=False)
        return "the host history's timer is off: this release has none" + (
            "" if done.returncode == 0 else f" ({done.stderr.strip()[-200:]})")


def missing_runtime_packages() -> list[str]:
    """Packages from ``loam_install.RUNTIME_PACKAGES`` whose binary is not on
    PATH. Empty when the box already has every required tool."""
    pkgs = getattr(loam_install, "RUNTIME_PACKAGES", ())
    return [pkg for pkg, binary in pkgs if not shutil.which(binary)]


# Root's Python bytecode, outside the checkout (bin/loam-install's too).
ROOT_PYCACHE = "/var/cache/loam/pycache"

# The apps that run from this checkout, read by the code now in place.
OWN_APPS = """
import sys
sys.path.insert(0, {lib!r})
import loam_config as lc, loam_deploy as d
root = lc.ROOT.resolve()
print(" ".join(a.name for a in d.records()
               if a.service and a.checkout and a.checkout.resolve() == root))
"""


def _main_pid(unit: str) -> int:
    done = subprocess.run(["systemctl", "--user", "show", "-p", "MainPID",
                           "--value", unit], capture_output=True, text=True, check=False)
    try:
        return int(done.stdout.strip() or 0)
    except ValueError:
        return 0


def _broker_up() -> bool:
    try:
        conn = http.client.HTTPConnection(cfg.BIND_ADDR, cfg.PORT, timeout=5)
        conn.request("GET", "/up")
        return conn.getresponse().status == 200
    except OSError:
        return False


class Run:
    """One apply or rollback's record, written to ``apply.json`` at each
    step so the page can follow it."""

    def __init__(self, action: str, rec: dict) -> None:
        self.rec = {"action": action, "outcome": "running", "phase": None,
                    "started_at": now_iso(), "ended_at": None,
                    "pid": os.getpid(), "steps": [], "message": None, **rec}
        self.rec["id"] = rec.get("id") or (
            f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}")
        self.save()

    @classmethod
    def resume(cls, rec: dict) -> "Run":
        inst = cls.__new__(cls)
        inst.rec = dict(rec)
        inst.rec["pid"] = os.getpid()
        inst.save()
        return inst

    def save(self) -> None:
        write_json("apply.json", self.rec)

    def step(self, name: str, fn, *args):
        entry = {"name": name, "words": STEP_WORDS.get(name, name),
                 "status": "running", "started_at": now_iso(), "detail": None}
        self.rec["steps"].append(entry)
        self.rec["phase"] = name
        self.save()
        try:
            detail = fn(*args)
        except Refusal:
            entry.update(status="refused", ended_at=now_iso())
            self.save()
            raise
        except Exception as exc:  # noqa: BLE001 -- every failure is the record's
            entry.update(status="failed", ended_at=now_iso(), detail=str(exc)[-1500:],
                         **({"deferred": True} if isinstance(exc, BrokerDeferred) else {}))
            self.save()
            raise StepFailed(name, str(exc)) from exc
        entry.update(status="done", ended_at=now_iso(),
                     detail=detail if isinstance(detail, str) else None)
        self.save()
        return detail

    def note(self, text: str) -> None:
        """A line from the running step, as its detail until it ends."""
        if self.rec["steps"] and self.rec["steps"][-1]["status"] == "running":
            self.rec["steps"][-1]["detail"] = text[-500:]
            self.save()

    def skip(self, name: str, why: str) -> None:
        self.rec["steps"].append({"name": name, "words": STEP_WORDS.get(name, name),
                                  "status": "skipped", "detail": why,
                                  "started_at": now_iso(), "ended_at": now_iso()})
        self.save()

    def end(self, outcome: str, message: str) -> dict:
        self.rec.update(outcome=outcome, message=message, ended_at=now_iso(),
                        phase=None)
        self.save()
        log({"kind": self.rec["action"], "id": self.rec["id"], "outcome": outcome,
             "from": self.rec.get("from_version"), "to": self.rec.get("to_version"),
             "message": message})
        return self.rec


def backup_library(run_id: str, keep: str | None = None) -> str | None:
    src = sk.loam_dir()
    if not src.is_dir():
        return None
    dst = _path(f"backups/{run_id}/{sk.LOAM_DIR}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Not the kept folder: it is never restored from a backup (restore_library).
    shutil.copytree(src, dst, symlinks=True,
                    ignore=lambda d, names: [sk.KEPT_DIR] if Path(d) == src else [])
    protected = {dst.parent.resolve()}
    if keep:
        protected.add(Path(keep).parent.resolve())
    for meta_name in ("last.json", "pending.json"):
        meta = read_json(meta_name) or {}
        if meta.get("backup"):
            protected.add(Path(meta["backup"]).parent.resolve())
    folders = sorted(p for p in _path("backups").iterdir() if p.is_dir())
    for old in folders[:-KEEP_BACKUPS]:
        if old.resolve() not in protected:
            shutil.rmtree(old, ignore_errors=True)
    return str(dst)


def restore_library(backup: str | None) -> str:
    """System/Loam exactly as the backup has it (or gone, if there was none)."""
    dst = sk.loam_dir()
    tmp = dst.with_name(f".{sk.LOAM_DIR}.restore-{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    if backup and Path(backup).is_dir():
        shutil.copytree(backup, tmp, symlinks=True)
    old = dst.with_name(f".{sk.LOAM_DIR}.undone-{os.getpid()}")
    if dst.exists():
        os.replace(dst, old)
    # The kept folder is the person's data as it is now, never the backup's
    # older copy (lib/loam_skills.py, KEPT_DIR).
    if tmp.exists() or (old / sk.KEPT_DIR).is_dir():
        tmp.mkdir(parents=True, exist_ok=True)
        sk.carry_kept(old, tmp)
    if tmp.exists():
        os.replace(tmp, dst)
    shutil.rmtree(old, ignore_errors=True)
    return f"restored from {backup}" if backup else "removed (there was none before)"


def refresh_views() -> str:
    changed = sk.refresh()
    return f"{len(changed)} skill view(s) changed" if changed else "views current"


def _preload_for_move() -> None:
    """Import every ``loam_*`` module an in-process apply, undo, or rollback
    could touch before the checkout moves, so no post-move call lazily imports
    a module from a different release into this process."""
    for name in ("loam_session_services", "loam_files", "loam_profile",
                 "loam_provider_defaults", "loam_pr_terms", "loam_pr_contribution"):
        try:
            __import__(name)
        except ImportError:
            pass


def _safe_tell(kind: str, fn, run: Run | None = None) -> None:
    """Leave an agent notice without ever letting a notice failure overturn
    a recorded run outcome or leave ``apply.json`` marked ``running``."""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        log({"kind": "notice-error", "notice": kind,
             "run": run.rec.get("id") if run else None, "error": str(exc)})
        print(f"loam_update: could not leave {kind} notice: {exc}",
              file=sys.stderr, flush=True)
        if run is not None:
            warnings = list(run.rec.get("warnings") or [])
            warnings.append(f"could not leave {kind} notice: {exc}")
            run.rec["warnings"] = warnings
            run.save()


def _target_supports_resume(action: str) -> bool:
    """True when the checkout now on disk understands ``--resume-<action>``."""
    script = runtime() / "bin" / "loam-update"
    try:
        return f"--resume-{action}" in script.read_text(encoding="utf-8")
    except OSError:
        return False


def _exec_resume(action: str, run_id: str, lock_fd: int | None, *,
                 tell: bool = True, extra: list[str] | None = None) -> None:
    """Replace this process with the target release's ``bin/loam-update``
    while keeping the same PID and holding ``run.lock`` continuously."""
    script = str(runtime() / "bin" / "loam-update")
    argv = [sys.executable, "-B", script, action, "--foreground",
            f"--resume-{action}", "--run-id", run_id]
    if lock_fd is not None:
        argv += ["--lock-fd", str(lock_fd)]
    if not tell:
        argv.append("--no-tell")
    if extra:
        argv.extend(extra)
    if lock_fd is not None:
        os.set_inheritable(lock_fd, True)
    try:
        os.execv(sys.executable, argv)
    except OSError:
        if lock_fd is not None:
            os.set_inheritable(lock_fd, False)
        raise


def combine_if_older(target):
    # Called under the live lock, before moving away from the code that can
    # safely drain a separate host. Older releases install the combined unit.
    if loam_units.split_marker().exists() and show(target, prefix() + "bin/session-services") is None:
        from loam_session_services import Deferred, replace
        try:
            replace("combined")
        except Deferred as exc:
            raise Refusal("busy", str(exc)) from exc


def move_to(tag: str, kind: str, commit: str | None = None,
            dissolved_out: list[str] | None = None) -> str:
    """Move the checkout to release ``tag``: to ``commit``, the one its
    signature check verified, when given."""
    target = commit or f"refs/tags/{tag}"
    with loam_lock.live("Loam", "update"):
        combine_if_older(target)
        if kind == "development":
            plan: dict = {}
            try:
                import loam_pr_contribution as prc  # noqa: PLC0415
                plan = prc.dissolve_plan(repo_top(), target)
            except Exception:  # noqa: BLE001 -- fall back to plain merge
                plan = {}
            if isinstance(plan, dict) and plan.get("dissolve"):
                if plan.get("conflicts"):
                    raise Refusal(
                        "conflict",
                        f"This checkout's remaining local commits and release "
                        f"{bare(tag)} change the same lines, so they cannot be "
                        f"merged without a person deciding.",
                        files=plan["conflicts"],
                    )
                try:
                    _, n_dissolved, n_kept = prc.apply_dissolve(repo_top(), target, plan)
                except prc.ContributionError as exc:
                    raise Refusal("conflict", f"Merging release {bare(tag)} stopped: {exc}") from None
                if dissolved_out is not None:
                    dissolved_out.extend(plan.get("pr_ids") or [])
                noun = "contribution" if n_dissolved == 1 else "contributions"
                if n_kept == 0:
                    return f"moved {branch() or 'HEAD'} to {tag} ({n_dissolved} merged {noun} dissolved)"
                knoun = "commit" if n_kept == 1 else "commits"
                return (f"replayed {n_kept} local {knoun} onto {tag} "
                        f"({n_dissolved} merged {noun} dissolved)")
            who = [] if git("config", "user.email", check=False).stdout.strip() else [
                "-c", f"user.name={lc.AUTOCOMMIT_NAME}",
                "-c", f"user.email={lc.AUTOCOMMIT_EMAIL}"]
            done = git(*who, "merge", "--no-edit", "-m", f"Merge Loam release {bare(tag)}",
                       target, check=False)
            if done.returncode:
                git("merge", "--abort", check=False)
                raise Refusal("conflict", f"Merging release {bare(tag)} stopped: "
                              + (done.stdout + done.stderr).strip()[-500:])
            return f"merged {tag} into {branch() or 'HEAD'}"
        if branch():
            git("merge", "--ff-only", "--quiet", target)
            return f"{branch()} fast-forwarded to {tag}"
        git("checkout", "--quiet", "--detach", target)
        return f"checked out {tag}"


def _target_has_native_login(target: str) -> bool:
    text = show(target, prefix() + "lib/loam_deploy.py") or ""
    return "def authelia_unit(" in text


def restore_container_login_if_older(target: str) -> None:
    """Called under the live lock before moving to a release that predates
    native login services: hands login data back to Docker and removes the
    native login units while this release's helper is still on disk."""
    if not loam_deploy.AUTHELIA_UNIT.exists() and not loam_deploy.AUTHELIA_REDIS_UNIT.exists():
        return
    if _target_has_native_login(target):
        return
    gen_deploy = runtime() / "bin" / "gen-deploy"
    if not gen_deploy.is_file():
        return
    done = subprocess.run(
        ["sudo", "-n", "env", f"PYTHONPYCACHEPREFIX={ROOT_PYCACHE}",
         sys.executable, str(gen_deploy), "--restore-container-login"],
        capture_output=True, text=True, check=False, timeout=900,
    )
    if done.returncode != 0:
        raise RuntimeError(
            "could not hand the login back to Docker for rollback: "
            + ((done.stderr or done.stdout).strip()[-500:] or f"exit {done.returncode}")
        )


def _target_has_docker_idle_watch(target: str) -> bool:
    text = show(target, prefix() + "lib/loam_deploy.py") or ""
    return "def docker_idle_watch_timer(" in text


def remove_docker_idle_watch_if_older(target: str) -> None:
    """Called under the live lock before moving back to a release whose
    browser-proxy predates --after-idle (0.2.36 and older): disables and removes
    loam-docker-idle-watch.{timer,service} before git reset and re-exec, because
    older releases (0.2.35+) support --resume-rollback and re-exec before Box.deploy()."""
    timer, unit = loam_deploy.DOCKER_IDLE_WATCH_TIMER, loam_deploy.DOCKER_IDLE_WATCH_UNIT
    if not timer.exists() and not unit.exists():
        return
    if not lc.is_install_config() and str(timer).startswith("/etc/systemd/"):
        return
    if not (runtime() / "bin" / "gen-deploy").is_file():
        return
    if show(target, prefix() + "lib/loam_deploy.py") is None or _target_has_docker_idle_watch(target):
        return
    subprocess.run(
        ["sudo", "-n", "systemctl", "disable", "--now",
         loam_deploy.DOCKER_IDLE_WATCH_TIMER_NAME,
         loam_deploy.DOCKER_IDLE_WATCH_SERVICE_NAME],
        capture_output=True, text=True, check=False,
    )
    subprocess.run(
        ["sudo", "-n", "rm", "-f", str(timer), str(unit)],
        capture_output=True, text=True, check=False,
    )
    subprocess.run(
        ["sudo", "-n", "systemctl", "daemon-reload"],
        capture_output=True, text=True, check=False,
    )


def _target_has_inbound_refresh(target: str) -> bool:
    text = show(target, prefix() + "lib/loam_deploy.py") or ""
    return "def inbound_firewall_refresh_timer(" in text


def remove_inbound_refresh_if_older(target: str) -> None:
    """Called under the live lock before moving back to a release whose
    firewall.sh predates `refresh`: disables and removes
    loam-inbound-firewall-refresh.{timer,service} before git reset and re-exec."""
    timer, unit = loam_deploy.INBOUND_REFRESH_TIMER, loam_deploy.INBOUND_REFRESH_UNIT
    if not timer.exists() and not unit.exists():
        return
    if not lc.is_install_config() and str(timer).startswith("/etc/systemd/"):
        return
    if not (runtime() / "bin" / "gen-deploy").is_file():
        return
    if show(target, prefix() + "lib/loam_deploy.py") is None or _target_has_inbound_refresh(target):
        return
    subprocess.run(
        ["sudo", "-n", "systemctl", "disable", "--now",
         loam_deploy.INBOUND_REFRESH_TIMER_NAME,
         loam_deploy.INBOUND_REFRESH_SERVICE],
        capture_output=True, text=True, check=False,
    )
    subprocess.run(
        ["sudo", "-n", "rm", "-f", str(timer), str(unit)],
        capture_output=True, text=True, check=False,
    )
    subprocess.run(
        ["sudo", "-n", "systemctl", "daemon-reload"],
        capture_output=True, text=True, check=False,
    )


def remove_auto_update_if_older(target: str) -> None:
    """Called under the live lock before moving back to a release that predates
    loam-auto-update.{timer,service}: disables and removes both user units so
    the timer cannot invoke an older bin/loam-update that lacks ``auto``."""
    timer = lc.USER_UNIT_DIR / AUTO_TIMER_UNIT
    service = lc.USER_UNIT_DIR / AUTO_SERVICE_UNIT
    if not timer.exists() and not service.exists():
        return
    if show(target, prefix() + f"systemd/{AUTO_TIMER_UNIT}") is not None:
        return
    if lc.is_install_config():
        for unit in (AUTO_TIMER_UNIT, AUTO_SERVICE_UNIT):
            subprocess.run(["systemctl", "--user", "disable", "--now", unit],
                           capture_output=True, text=True, check=False)
    timer.unlink(missing_ok=True)
    service.unlink(missing_ok=True)
    for wants in lc.USER_UNIT_DIR.glob("*.wants"):
        (wants / AUTO_TIMER_UNIT).unlink(missing_ok=True)
        (wants / AUTO_SERVICE_UNIT).unlink(missing_ok=True)
    if lc.is_install_config():
        subprocess.run(["systemctl", "--user", "daemon-reload"],
                       capture_output=True, text=True, check=False)


def reset_to(commit: str) -> str:
    with loam_lock.live("Loam", "update"):
        combine_if_older(commit)
        restore_container_login_if_older(commit)
        remove_docker_idle_watch_if_older(commit)
        remove_inbound_refresh_if_older(commit)
        remove_auto_update_if_older(commit)
        git("merge", "--abort", check=False)
        git("reset", "--quiet", "--hard", commit)
    return f"the checkout is at {commit[:12]} again"


def verify(version: str) -> str:
    said = running_version()
    if said != version:
        raise RuntimeError(f"after the move {VERSION_FILE} says {said!r}, not {version!r}")
    return f"{VERSION_FILE} says {version}"


REGEN = ("units", "agents", "providers", "provider-memory", "broker", "gateway",
         "deploy", "packages", "app", "swap", "host")


def _regenerate(run: Run, box: Box, old: str, new: str, changed: list[str],
                done: list[str]) -> None:
    for name in REGEN:
        if needs(name, old, new, changed):
            run.step(name, getattr(box, name.replace("-", "_")))
            done.append(name)
        elif name == "packages" and box.packages_needed():
            run.step(name, box.packages)
            done.append(name)
        elif name == "swap" and box.swap_needed():
            run.step(name, box.swap)
            done.append(name)
        else:
            run.skip(name, "nothing it reads changed")


def apply(target: str | None = None, accept_library_edits: bool = False,
          box: Box | None = None, run_id: str | None = None, by: str | None = None,
          tell: bool = True, reexec: bool = False,
          reexec_extra: list[str] | None = None) -> dict:
    """Move this install to ``target`` (default: the newest release), in
    this process. Returns the run's record; never raises for a refusal or a
    failure, which are the record's ``outcome``."""
    box = box or Box()
    try:
        with run_lock() as lock_fd:
            return _apply(target, accept_library_edits, box, run_id, by,
                          tell=tell, reexec=reexec, reexec_extra=reexec_extra,
                          lock_fd=lock_fd)
    except Refusal as r:
        # Only `busy` reaches here: a second run while one holds the lock.
        return {"outcome": "refused", "refusal": r.as_dict(), "message": r.message}


def resume_apply(box: Box | None = None, run_id: str | None = None,
                 tell: bool = True, lock_fd: int | None = None) -> dict:
    """Finish an apply after the checkout has moved and the updater
    re-execed into the new release's code."""
    box = box or Box()
    try:
        with run_lock(lock_fd=lock_fd):
            _preload_for_move()
            rec = read_json("apply.json")
            pending = read_json("pending.json")
            if not rec or not pending:
                raise RuntimeError("cannot resume apply: missing apply.json or pending.json")
            if run_id and rec.get("id") != run_id:
                raise RuntimeError(f"cannot resume apply: run id mismatch ({rec.get('id')} != {run_id})")
            run = Run.resume(rec)
            box.on_line = run.note
            return _finish_apply(run, pending, box, tell=tell)
    except Refusal as r:
        return {"outcome": "refused", "refusal": r.as_dict(), "message": r.message}


def _is_broker_deferred(rec: dict | None) -> bool:
    return bool(rec and any(e.get("name") == "broker" and e.get("deferred")
                            for e in rec.get("steps") or []))


def _apply(target, accept_library_edits, box, run_id, by, *,
           tell: bool = True, reexec: bool = False,
           reexec_extra: list[str] | None = None,
           lock_fd: int | None = None) -> dict:
    _preload_for_move()
    if by != AUTO_BY:
        clear_auto_latch()
    run = Run("apply", {"id": run_id, "by": by, "to_version": target and bare(target)})
    box.on_line = run.note
    try:
        plan = run.step("preflight", preflight, target, accept_library_edits)
    except Refusal as r:
        run.rec["refusal"] = r.as_dict()
        res = run.end("refused", r.message)
        if by == AUTO_BY and r.code not in ("busy", "not-newer", "no-release", "no-version", "unreachable"):
            ref_ver = r.detail.get("to") or (target and bare(target))
            _note_paused_in_auto(ref_ver, r.detail.get("to") or target, r.code, r.message,
                                 files=r.detail.get("files"))
        # Edits waiting on a yes are the person's to look at during a manual
        # apply, not a refusal to hand on; an unattended auto-update pauses and
        # tells the attention agent once.
        if tell and (r.code != "library-edits" or by == AUTO_BY):
            ref_tag = r.detail.get("to") or (target and (tag_of(target) or target))
            _safe_tell("refused", lambda: tell_refused(ref_tag, r), run)
        return res
    except StepFailed as f:
        res = run.end("failed", f"The check before the update failed: {f.message}. "
                                f"Nothing was changed.")
        if by == AUTO_BY and target:
            _note_paused_in_auto(bare(target), target, "preflight", f.message, rolled_back=True)
        return res
    cur, tag = plan["current"], plan["tag"]
    run.rec.update(from_version=cur["version"], from_commit=cur["commit"],
                   from_tag=tag_of(cur["version"]), to_version=plan["version"],
                   to_tag=tag, to_commit=plan["commit"], kind=cur["kind"],
                   signature=plan.get("signature"),
                   library_edits={k: plan["library_edits"][k]
                                  for k in ("any", "edited", "added", "deleted")})
    run.save()
    backup = None
    done: list[str] = []
    # The rollback point, on disk before anything moves: an apply that is
    # killed mid-way (a reboot, the OOM killer) leaves no record of its own
    # end, and `rollback` reads this to put the previous release back.
    pending = {"from_version": cur["version"], "from_commit": cur["commit"],
               "to_version": plan["version"], "to_commit": plan["commit"],
               "kind": cur["kind"], "backup": None, "library_replaced": False,
               "ran": done, "run": run.rec["id"], "at": now_iso()}
    write_json("pending.json", pending)
    try:
        backup = run.step("backup", backup_library, run.rec["id"])
        run.rec["backup"] = pending["backup"] = backup
        write_json("pending.json", pending)
        dissolved_prs: list[str] = []
        try:
            run.step("move", move_to, tag, cur["kind"], plan["commit"], dissolved_prs)
        except Refusal as r:
            run.rec["refusal"] = r.as_dict()
            _path("pending.json").unlink(missing_ok=True)
            res = run.end("refused", r.message)
            if by == AUTO_BY and r.code != "busy":
                _note_paused_in_auto(plan["version"], tag, r.code, r.message,
                                     files=r.detail.get("files"), rolled_back=True)
            if tell:
                _safe_tell("refused", lambda: tell_refused(tag, r), run)
            return res
        new = head()
        run.rec["merged_commit"] = pending["to_commit"] = new
        if dissolved_prs:
            run.rec["dissolved_prs"] = pending["dissolved_prs"] = dissolved_prs
        run.save()
        write_json("pending.json", pending)
    except StepFailed as f:
        run.rec["failed_step"] = f.step
        # Undone whatever step failed: a reset to the old commit and the
        # backup put back are both no-ops when nothing had moved yet.
        run.rec["rolled_back"] = (True if f.step == "backup" else
                                  _undo(run, box, cur["commit"], backup, done))
        if run.rec["rolled_back"]:
            _path("pending.json").unlink(missing_ok=True)
        else:
            write_json("pending.json", {**pending, "ran": done})
        state = "back at" if run.rec["rolled_back"] else "trying to put back"
        res = run.end("failed",
                      f"The update failed at “{STEP_WORDS.get(f.step, f.step)}”: "
                      f"{f.message.strip().splitlines()[-1] if f.message.strip() else ''}. "
                      f"Loam is {state} {cur['version']}.")
        if by == AUTO_BY:
            _note_paused_in_auto(plan["version"], tag, f.step, res["message"],
                                 rolled_back=run.rec["rolled_back"])
        if tell:
            _safe_tell("failed", lambda: tell_failed(run.rec, f.message, once=(by == AUTO_BY)), run)
        return res
    if reexec and _target_supports_resume("apply"):
        try:
            _exec_resume("apply", run.rec["id"], lock_fd, tell=tell, extra=reexec_extra)
        except OSError:
            pass
    return _finish_apply(run, pending, box, tell=tell)


def _finish_apply(run: Run, pending: dict, box: Box, *, tell: bool = True) -> dict:
    from_commit = pending["from_commit"]
    from_version = pending["from_version"]
    to_version = pending["to_version"]
    kind = pending["kind"]
    backup = pending.get("backup")
    done: list[str] = list(pending.get("ran") or [])
    new = head()
    by = run.rec.get("by")
    try:
        run.step("verify", verify, to_version)
        pending["library_replaced"] = True
        write_json("pending.json", pending)
        run.step("library", box.library)
        done.append("library")
        changed = changed_files(from_commit, new)
        run.rec["changed_files"] = len(changed)
        by_hand = [f for f in changed
                   if f.startswith(prefix() + "systemd/system/")
                   and not f.endswith(("/loam-swap.service",
                                       "/loam-claim.service",
                                       "/loam-broker-firewall.service"))]
        if by_hand:
            run.rec["warnings"] = [f"system units changed and are installed by hand "
                                   f"(root): {', '.join(by_hand)}"]
        _regenerate(run, box, from_commit, new, changed, done)
    except StepFailed as f:
        run.rec["failed_step"] = f.step
        run.rec["rolled_back"] = _undo(run, box, from_commit, backup, done)
        if run.rec["rolled_back"]:
            _path("pending.json").unlink(missing_ok=True)
        else:
            write_json("pending.json", {**pending, "ran": done})
        deferred = _is_broker_deferred(run.rec)
        state = "back at" if run.rec["rolled_back"] else "trying to put back"
        res = run.end("failed",
                      f"The update failed at “{STEP_WORDS.get(f.step, f.step)}”: "
                      f"{f.message.strip().splitlines()[-1] if f.message.strip() else ''}. "
                      f"Loam is {state} {from_version}.")
        if by == AUTO_BY and deferred:
            _note_deferred_in_auto(to_version, run.rec.get("to_tag") or to_version,
                                   ["active work held the broker restart; rolled back cleanly"])
        else:
            if by == AUTO_BY:
                _note_paused_in_auto(to_version, run.rec.get("to_tag") or to_version,
                                     f.step, res["message"],
                                     rolled_back=run.rec["rolled_back"])
            if tell:
                _safe_tell("failed", lambda: tell_failed(run.rec, f.message, once=(by == AUTO_BY)), run)
        return res
    if pending.get("dissolved_prs"):
        try:
            import loam_pr_contribution as prc  # noqa: PLC0415
            prc.mark_dissolved(list(pending["dissolved_prs"]), to_version)
        except Exception:  # noqa: BLE001
            pass
    write_json("last.json", {"from_version": from_version, "from_commit": from_commit,
                             "to_version": to_version, "to_commit": head(),
                             "kind": kind, "backup": backup, "ran": done,
                             "at": now_iso(), "run": run.rec["id"],
                             "by": by, "automatic": by == AUTO_BY})
    _path("pending.json").unlink(missing_ok=True)
    res = run.end("applied", f"Loam is at {to_version}.")
    _record_history_safe(res)
    _note_applied_in_auto(res)
    if tell:
        _safe_tell("applied", lambda: tell_applied(run.rec), run)
    return res


def _undo(run: Run, box: Box, old_commit: str, backup: str | None,
          done: list[str]) -> bool:
    """Put the previous release back after a failure: the checkout, then
    System/Loam, then what was regenerated, from the old code."""
    ok = True
    for name, fn, args in (("undo-move", reset_to, (old_commit,)),
                           ("undo-library", restore_library, (backup,)),
                           ("undo-views", refresh_views, ())):
        try:
            run.step(name, fn, *args)
        except StepFailed:
            ok = False
    deferred = any(e.get("name") == "broker" and e.get("deferred")
                   for e in run.rec.get("steps") or [])
    for name in REGEN:
        if name == "broker" and deferred:
            # Never restarted, so it runs the release it started on: nothing
            # to undo, and a second idle wait would only defer again.
            run.skip("undo-broker", "the broker was not restarted (its restart "
                     "deferred: the box was not idle), so it runs the previous "
                     "release already")
            continue
        if name == "packages" and name in done:
            run.skip("undo-packages", "installed system packages are left in place")
            continue
        if (name in done
                or (name == "broker" and run.rec.get("failed_step") == "broker")
                or (name == "deploy" and run.rec.get("failed_step") == "deploy")):
            try:
                run.step(f"undo-{name}", getattr(box, name.replace("-", "_")))
            except StepFailed:
                ok = False
    return ok


def rollback(box: Box | None = None, run_id: str | None = None,
             by: str | None = None, tell: bool = True, reexec: bool = False,
             reexec_extra: list[str] | None = None) -> dict:
    """Put back the release the last successful apply replaced."""
    box = box or Box()
    try:
        with run_lock() as lock_fd:
            return _rollback(box, run_id, by, tell=tell, reexec=reexec,
                             reexec_extra=reexec_extra, lock_fd=lock_fd)
    except Refusal as r:
        return {"outcome": "refused", "refusal": r.as_dict(), "message": r.message}


def resume_rollback(box: Box | None = None, run_id: str | None = None,
                    tell: bool = True, lock_fd: int | None = None) -> dict:
    """Finish a rollback after the checkout was reset and the updater
    re-execed into the target release's code."""
    box = box or Box()
    try:
        with run_lock(lock_fd=lock_fd):
            _preload_for_move()
            rec = read_json("apply.json")
            last = read_json("rollback.json")
            if not rec or not last:
                raise RuntimeError("cannot resume rollback: missing apply.json or rollback.json")
            if run_id and rec.get("id") != run_id:
                raise RuntimeError(f"cannot resume rollback: run id mismatch ({rec.get('id')} != {run_id})")
            run = Run.resume(rec)
            box.on_line = run.note
            return _finish_rollback(run, last, box, by=run.rec.get("by"), tell=tell)
    except Refusal as r:
        return {"outcome": "refused", "refusal": r.as_dict(), "message": r.message}


def rollback_preflight() -> dict:
    """The rollback point: an apply that stopped without finishing
    (``pending.json``) first, else the last one that landed (``last.json``)."""
    pending = read_json("pending.json")
    cur = current()
    if pending:
        if cur["commit"] not in (pending["from_commit"], pending["to_commit"]):
            raise Refusal("moved-since", f"Loam has changed since the update to "
                          f"{pending['to_version']} stopped (the checkout is at "
                          f"{cur['commit'][:12]}), so a rollback would discard that.")
        # The tree is the stopped run's own doing, not somebody's: no
        # dirt check; `reset --hard` puts back what is tracked and removes
        # nothing untracked.
        return {**pending, "interrupted": True, "_file": "pending.json"}
    last = read_json("last.json")
    if not last:
        raise Refusal("nothing-to-roll-back", "There is no update to roll back.")
    if cur["commit"] != last["to_commit"]:
        raise Refusal("moved-since", f"Loam has changed since the update to "
                      f"{last['to_version']} (the checkout is at "
                      f"{cur['commit'][:12]}, not {last['to_commit'][:12]}), so "
                      f"rolling back would discard that too.")
    found = dirt(last.get("kind") or cur["kind"])
    if found:
        raise Refusal("dirty", "Loam's own folder has files in it that no release "
                      "put there; a rollback would overwrite them.", files=found)
    return {**last, "_file": "last.json"}


def _rollback(box, run_id, by, *, tell: bool = True, reexec: bool = False,
              reexec_extra: list[str] | None = None,
              lock_fd: int | None = None) -> dict:
    _preload_for_move()
    run = Run("rollback", {"id": run_id, "by": by})
    box.on_line = run.note
    try:
        last = run.step("preflight", rollback_preflight)
    except Refusal as r:
        run.rec["refusal"] = r.as_dict()
        return run.end("refused", r.message)
    run.rec.update(from_version=last["to_version"], to_version=last["from_version"],
                   from_commit=last["to_commit"], to_commit=last["from_commit"])
    run.save()
    try:
        here = run.step("backup", backup_library, run.rec["id"], last.get("backup"))
        run.rec["backup"] = here
        run.save()
        write_json("rollback.json", last)
        run.step("back", reset_to, last["from_commit"])
    except StepFailed as f:
        _path("rollback.json").unlink(missing_ok=True)
        run.rec["failed_step"] = f.step
        res = run.end("failed", f"The rollback failed at “{STEP_WORDS.get(f.step, f.step)}”: "
                      f"{f.message.strip().splitlines()[-1] if f.message.strip() else ''}.")
        if tell:
            _safe_tell("failed", lambda: notice(
                "failed", f"Rolling Loam back to {last['from_version']} failed at "
                f"“{STEP_WORDS.get(f.step, f.step)}”.",
                f"A rollback of Loam from {last['to_version']} to "
                f"{last['from_version']} failed at `{f.step}`: {f.message}\n\nThe "
                f"record is {_path('apply.json')}. Tell {_owner()} plainly; the "
                f"checkout is at {head()[:12]}."), run)
        return res
    if reexec and _target_supports_resume("rollback"):
        try:
            _exec_resume("rollback", run.rec["id"], lock_fd, tell=tell, extra=reexec_extra)
        except OSError:
            pass
    return _finish_rollback(run, last, box, by=by, tell=tell)


def _finish_rollback(run: Run, last: dict, box: Box, *, by: str | None = None,
                     tell: bool = True) -> dict:
    try:
        run.step("verify", verify, last["from_version"])
        if last.get("interrupted") and not last.get("library_replaced"):
            run.skip("library-back", "the stopped update had not replaced it")
        else:
            run.step("library-back", restore_library, last.get("backup"))
        run.step("views", refresh_views)
        changed = changed_files(last["from_commit"], last["to_commit"])
        done: list[str] = []
        _regenerate(run, box, last["to_commit"], last["from_commit"], changed, done)
    except StepFailed as f:
        _path("rollback.json").unlink(missing_ok=True)
        run.rec["failed_step"] = f.step
        res = run.end("failed", f"The rollback failed at “{STEP_WORDS.get(f.step, f.step)}”: "
                      f"{f.message.strip().splitlines()[-1] if f.message.strip() else ''}.")
        if tell:
            _safe_tell("failed", lambda: notice(
                "failed", f"Rolling Loam back to {last['from_version']} failed at "
                f"“{STEP_WORDS.get(f.step, f.step)}”.",
                f"A rollback of Loam from {last['to_version']} to "
                f"{last['from_version']} failed at `{f.step}`: {f.message}\n\nThe "
                f"record is {_path('apply.json')}. Tell {_owner()} plainly; the "
                f"checkout is at {head()[:12]}."), run)
        return res
    _path("rollback.json").unlink(missing_ok=True)
    _path(last["_file"]).unlink(missing_ok=True)
    res = run.end("rolled-back", f"Loam is back at {last['from_version']}.")
    if tell:
        _safe_tell("rolled-back", lambda: notice(
            "rolled-back", f"Loam was rolled back from {last['to_version']} to "
            f"{last['from_version']}.",
            f"Loam was rolled back from {last['to_version']} to "
            f"{last['from_version']}{f' by {by}' if by else ''}. Tell {_owner()} "
            f"briefly, in your own words, that the earlier release is running "
            f"again."), run)
    return res


# -- starting a run as its own process ------------------------------------------------------

def start(action: str, target: str | None = None, accept_library_edits: bool = False,
          by: str | None = None, tell: bool = True) -> dict:
    """Check what must hold, then run ``action`` (``apply`` or ``rollback``)
    as its own process, so a broker restart cannot cut it. Raises Refusal
    for what the page can show at once; answers the run's first record."""
    if running():
        raise Refusal("busy", "An update is already running.")
    if action == "apply":
        if by != AUTO_BY:
            clear_auto_latch()
        try:
            preflight(target, accept_library_edits)
        except Refusal as r:
            if tell and r.code != "library-edits":
                ref_tag = r.detail.get("to") or (target and (tag_of(target) or target))
                _safe_tell("refused", lambda: tell_refused(ref_tag, r))
            raise
    elif action == "rollback":
        rollback_preflight()
    else:
        raise ValueError(action)
    run_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    argv = [sys.executable, str(runtime() / "bin" / "loam-update"), action,
            "--foreground", "--quiet", "--run-id", run_id]
    if action == "apply":
        if target:
            argv += ["--to", target]
        if accept_library_edits:
            argv.append("--yes")
    if by:
        argv += ["--by", by]
    if not tell:
        argv.append("--no-tell")
    write_json("apply.json", {"id": run_id, "action": action, "outcome": "starting",
                              "started_at": now_iso(), "steps": [], "by": by,
                              "message": None, "phase": "starting"})
    spawn(argv, run_id)
    return read_json("apply.json") or {}


def spawn(argv: list[str], run_id: str) -> None:
    """A transient user unit when systemd is there (it outlives the broker
    and the shell that asked); a detached process otherwise."""
    keep = {k: v for k, v in os.environ.items()
            if k.startswith("LOAM_") or k in ("PATH", "HOME", "PYTHONPYCACHEPREFIX",
                                              "XDG_RUNTIME_DIR", "LANG",
                                              "DBUS_SESSION_BUS_ADDRESS")}
    if not os.environ.get("LOAM_UPDATE_NO_UNIT"):
        # Never a plain child as the fallback: started by the broker, a child
        # is in the broker's cgroup, and the restart it ends with kills it.
        cmd = ["systemd-run", "--user", "--quiet", "--collect",
               f"--unit=loam-update-{run_id}", "--description=Loam update",
               *[f"--setenv={k}={v}" for k, v in keep.items()], *argv]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, check=False)
        except OSError as exc:
            done = subprocess.CompletedProcess(cmd, 1, "", str(exc))
        if done.returncode != 0:
            write_json("apply.json", {**(read_json("apply.json") or {}),
                                      "outcome": "failed", "ended_at": now_iso(),
                                      "message": "The update could not be started "
                                      f"as its own unit: {done.stderr.strip()}"})
            raise RuntimeError(f"systemd-run: {done.stderr.strip()}")
        return
    _path("runs").mkdir(parents=True, exist_ok=True)
    out = open(_path(f"runs/{run_id}.log"), "a")  # noqa: SIM115
    subprocess.Popen(argv, stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                     start_new_session=True, env=keep, cwd="/")


# -- idle detection and scheduled automatic updates ------------------------------------

def _flock_held(path: Path) -> bool:
    """True when another open file description holds an exclusive flock on
    ``path``. Uses read-only open + LOCK_SH | LOCK_NB so the lock file is never
    created or truncated."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def idle_blockers(*, broker_view=None, lock_dir: Path | None = None,
                  projects=None) -> list[str]:
    """Positive reasons an automatic update must defer now; empty means the box
    is idle (no active/warm chat turns, engineer jobs, wakes, crons, reviewer,
    landings, live locks, or running updates)."""
    reasons: list[str] = []
    if running():
        reasons.append("an update is already running")
    view = loam_live.broker_live() if broker_view is None else (
        broker_view() if callable(broker_view) else broker_view)
    reasons.extend(loam_live.planned_restart_blockers(view))

    ldir = lock_dir or loam_lock.LOCK_DIR
    seen_pids: set[int] = set()
    try:
        run_paths = sorted(ldir.glob("run-*.lock")) if ldir.is_dir() else []
    except OSError:
        run_paths = []
    for path in run_paths:
        if not _flock_held(path):
            continue
        holder = loam_lock._read_holder(path)  # noqa: SLF001
        if holder:
            pid = holder.get("pid")
            if isinstance(pid, int):
                seen_pids.add(pid)
            lane = str(holder.get("lane") or "")
            if lane.startswith("job:"):
                reasons.append(f"engineer job {lane[4:]} running")
            else:
                reasons.append(loam_lock.describe(holder))
        else:
            reasons.append(f"active run lock ({path.name})")

    try:
        agent_locks = sorted(ldir.glob("agent-*.lock")) if ldir.is_dir() else []
    except OSError:
        agent_locks = []
    for path in agent_locks:
        if not _flock_held(path):
            continue
        holder = loam_lock._read_holder(path)  # noqa: SLF001
        if holder and isinstance(holder.get("pid"), int) and holder["pid"] in seen_pids:
            continue
        who = path.stem.removeprefix("agent-")
        reasons.append(f"{who}'s scheduled run active" if not holder
                       else loam_lock.describe(holder))

    try:
        live_locks = sorted(ldir.glob("live-*.lock")) if ldir.is_dir() else []
    except OSError:
        live_locks = []
    for path in live_locks:
        if not _flock_held(path):
            continue
        holder = loam_lock._read_holder(path)  # noqa: SLF001
        reasons.append(f"{path.stem} held by {loam_lock.describe(holder)}")

    proj_list = (loam_engineer.projects().values() if projects is None
                 else (projects() if callable(projects) else projects))
    for proj in proj_list:
        jobs_dir = proj.jobs if hasattr(proj, "jobs") else Path(proj)
        if not jobs_dir.is_dir():
            continue
        try:
            landing_markers = sorted(jobs_dir.glob("*/landing"))
            queued_markers = sorted(jobs_dir.glob("*/queued"))
        except OSError:
            continue
        for marker in landing_markers:
            jdir = marker.parent
            if (jdir / "result.json").is_file() or (jdir / "cancelled").is_file():
                continue
            try:
                st = json.loads(marker.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            pid = st.get("pid") if isinstance(st, dict) else None
            if isinstance(pid, int) and _pid_alive(pid):
                phase = st.get("phase") or "landing"
                reasons.append(f"engineer job {jdir.name} {phase}")
        for marker in queued_markers:
            jdir = marker.parent
            if (jdir / "result.json").is_file() or (jdir / "cancelled").is_file():
                continue
            reasons.append(f"engineer job {jdir.name} queued")

    return list(dict.fromkeys(reasons))


def _local_day(at: float) -> tuple[str, str]:
    """(YYYY-MM-DD, HH:MM) in the install's configured timezone."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # noqa: PLC0415
    try:
        tz = ZoneInfo(lc.TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone.utc
    local = datetime.fromtimestamp(at, tz)
    return local.strftime("%Y-%m-%d"), local.strftime("%H:%M")


def _read_idle_blockers(idle_reader=None) -> list[str]:
    try:
        found = idle_reader() if idle_reader is not None else idle_blockers()
        return [str(x) for x in found if x]
    except Exception as exc:  # noqa: BLE001 -- an unreadable box is busy
        return [f"could not verify box idle state ({exc}; counted as busy)"]


def _run_apply_subprocess(target: str, run_id: str, *, tell: bool = True) -> dict:
    """Invoke ``bin/loam-update apply --foreground`` in a child process so it
    can re-exec cleanly into the target release's code and still return final
    outcome control to ``auto_run()``."""
    argv = [sys.executable, "-B", str(runtime() / "bin" / "loam-update"),
            "apply", "--foreground", "--quiet", "--to", target,
            "--by", AUTO_BY, "--run-id", run_id]
    if not tell:
        argv.append("--no-tell")
    env = {"PYTHONPYCACHEPREFIX": str(lc.PYCACHE), **os.environ}
    done = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    rec = read_json("apply.json") or {}
    if rec.get("id") == run_id:
        return rec
    err = (done.stderr or done.stdout or f"exit {done.returncode}").strip()[-500:]
    return {"id": run_id, "action": "apply", "outcome": "failed",
            "to_version": bare(target), "rolled_back": False,
            "message": f"Automatic update ended unexpectedly: {err}"}


def auto_run(*, scheduled: bool = False, box: Box | None = None,
             idle_reader=None, now: float | None = None,
             reexec: bool | None = None, tell: bool = True) -> dict:
    """One automatic-update pass (called by ``loam-auto-update.service`` with
    ``scheduled=True`` or directly via ``loam update auto``).

    - When ``scheduled=True``: hits ``origin`` once per local night (at/after
      ``AUTO_DAILY_AT``). On other ticks, returns immediately with zero network
      calls unless a previous run deferred on active work, in which case it
      checks local idle state first and applies once idle.
    - When ``auto_update`` is off: checks for new releases so Settings › About
      Loam shows available updates, and never applies anything.
    - When already at or ahead of the latest release tag: clean no-op.
    - When active work is detected (chat turns, engineer jobs, wakes, crons,
      landings): defers cleanly without interrupting anything or latching.
    - When an apply is refused or fails (and rolls back): records a per-tag
      latch in ``auto.json``, notifies the attention agent once for that tag,
      and skips repeating that tag on subsequent nights until a newer tag ships
      or the owner retries manually.
    """
    at = time.time() if now is None else now
    at_iso = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    today, hhmm = _local_day(at)
    enabled = auto_update_enabled()
    state = read_auto()

    if scheduled:
        daily_due = (state.get("last_daily_date") != today) and (hhmm >= AUTO_DAILY_AT)
        retry_deferred = bool(enabled and state.get("status") == "deferred" and state.get("deferred"))
        if not daily_due and not retry_deferred:
            return {"action": "noop", "reason": "not-due",
                    "auto_update": enabled, "auto": state}
        if retry_deferred and not daily_due:
            reasons = _read_idle_blockers(idle_reader)
            if reasons:
                deferred = dict(state.get("deferred") or {})
                deferred.update(reasons=reasons, at=at_iso)
                state.update(status="deferred", last_run_at=at_iso, deferred=deferred)
                write_auto(state)
                return {"action": "deferred", "version": deferred.get("version"),
                        "reasons": reasons, "auto_update": enabled, "auto": state}
    else:
        daily_due = True

    st = check(tell=(tell and not enabled))
    state = read_auto()
    state["last_run_at"] = at_iso
    if daily_due:
        state["last_daily_date"] = today

    cur = st.get("current") or {}
    chk = st.get("check") or {}
    err = chk.get("error")
    latest = chk.get("latest") or {}
    latest_ver = latest.get("version")
    latest_tag = latest.get("tag")

    if not enabled:
        state["deferred"] = None
        if err and err.get("code") not in ("no-release", "no-version"):
            state.update(status="error", last_error=err)
        else:
            state.update(status="disabled", last_error=None)
        write_auto(state)
        log({"kind": "auto", "outcome": "disabled",
             "available": bool(chk.get("available")), "latest": latest_ver})
        return {"action": "disabled", "available": bool(chk.get("available")),
                "latest": latest_ver, "auto_update": False, "auto": state}

    if err:
        if err.get("code") in ("no-release", "no-version"):
            state.update(status="up-to-date", deferred=None, last_error=None)
            write_auto(state)
            return {"action": "up-to-date", "reason": err.get("code"),
                    "auto_update": True, "auto": state}
        state.update(status="error", last_error=err)
        write_auto(state)
        log({"kind": "auto", "outcome": "error", "error": err})
        return {"action": "error", "error": err, "auto_update": True, "auto": state}

    if not chk.get("available") or not latest_ver:
        paused = state.get("paused")
        if (isinstance(paused, dict) and version_key(cur.get("version"))
                and version_key(paused.get("version"))
                and version_key(cur.get("version")) >= version_key(paused.get("version"))):
            state["paused"] = None
        state.update(status="up-to-date", deferred=None, last_error=None)
        write_auto(state)
        log({"kind": "auto", "outcome": "up-to-date",
             "current": cur.get("version"), "latest": latest_ver})
        return {"action": "up-to-date", "current": cur.get("version"),
                "latest": latest_ver, "auto_update": True, "auto": state}

    # Check failure latch for this release tag.
    paused = state.get("paused")
    if isinstance(paused, dict) and paused.get("version"):
        pv, lv = version_key(paused.get("version")), version_key(latest_ver)
        if pv and lv and lv <= pv:
            state.update(status="paused", deferred=None, last_error=None)
            write_auto(state)
            log({"kind": "auto", "outcome": "skipped-latched",
                 "version": latest_ver, "code": paused.get("code")})
            return {"action": "skipped-latched", "version": latest_ver,
                    "paused": paused, "auto_update": True, "auto": state}
        # Newer release tag arrived: clear the old latch.
        state["paused"] = None

    # Check preflight blockers before checking idle or touching the checkout.
    blocked = chk.get("blocked")
    if isinstance(blocked, dict):
        detail = {k: v for k, v in blocked.items() if k not in ("code", "message")}
        detail.setdefault("to", latest_ver)
        refusal = Refusal(blocked.get("code") or "refused",
                          blocked.get("message") or "The update could not be applied.",
                          **detail)
        state = _note_paused_in_auto(
            latest_ver, latest_tag, refusal.code, refusal.message,
            files=blocked.get("files"), rolled_back=None, at=at_iso)
        state["last_run_at"] = at_iso
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        if tell:
            _safe_tell("refused", lambda: tell_refused(latest_tag, refusal))
        log({"kind": "auto", "outcome": "paused", "version": latest_ver,
             "code": refusal.code})
        return {"action": "paused", "version": latest_ver,
                "paused": state["paused"], "auto_update": True, "auto": state}

    lib_edits = chk.get("library")
    if isinstance(lib_edits, dict) and lib_edits.get("any"):
        refusal = Refusal(
            "library-edits",
            "System/Loam has local edits that an automatic update will not overwrite without your review.",
            library=lib_edits, to=latest_ver)
        state = _note_paused_in_auto(
            latest_ver, latest_tag, "library-edits", refusal.message,
            files=list(lib_edits.get("edited") or []) + list(lib_edits.get("added") or [])
            + list(lib_edits.get("deleted") or []),
            rolled_back=None, at=at_iso)
        state["last_run_at"] = at_iso
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        if tell:
            _safe_tell("refused", lambda: tell_refused(latest_tag, refusal))
        log({"kind": "auto", "outcome": "paused", "version": latest_ver,
             "code": "library-edits"})
        return {"action": "paused", "version": latest_ver,
                "paused": state["paused"], "auto_update": True, "auto": state}

    # Never interrupt active work: defer cleanly until idle.
    reasons = _read_idle_blockers(idle_reader)
    if reasons:
        state = _note_deferred_in_auto(latest_ver, latest_tag, reasons, at=at_iso)
        state["last_run_at"] = at_iso
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        log({"kind": "auto", "outcome": "deferred", "version": latest_ver,
             "reasons": reasons})
        return {"action": "deferred", "version": latest_ver, "reasons": reasons,
                "auto_update": True, "auto": state}

    # Persist last_run_at / last_daily_date / cleared latch before applying.
    write_auto(state)
    use_subproc = (box is None) if reexec is None else (reexec and box is None)
    run_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    if use_subproc:
        rec = _run_apply_subprocess(latest_ver, run_id, tell=tell)
    else:
        rec = apply(target=latest_ver, accept_library_edits=False, box=box,
                    run_id=run_id, by=AUTO_BY, tell=tell, reexec=False)

    outcome = rec.get("outcome")
    if outcome == "applied":
        state = read_auto()
        state.update(status="applied", last_run_at=at_iso,
                     last_applied_at=rec.get("ended_at") or at_iso,
                     last_applied_version=latest_ver,
                     deferred=None, paused=None, last_error=None)
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        log({"kind": "auto", "outcome": "applied", "version": latest_ver, "run": rec.get("id")})
        return {"action": "applied", "version": latest_ver, "run": rec,
                "auto_update": True, "auto": state}

    refusal = rec.get("refusal") or {}
    if outcome == "refused" and refusal.get("code") == "busy":
        state = _note_deferred_in_auto(
            latest_ver, latest_tag, ["another update is already running"], at=at_iso)
        state["last_run_at"] = at_iso
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        return {"action": "deferred", "version": latest_ver,
                "reasons": state["deferred"]["reasons"], "run": rec,
                "auto_update": True, "auto": state}

    if outcome == "failed" and _is_broker_deferred(rec):
        state = _note_deferred_in_auto(
            latest_ver, latest_tag,
            ["active work held the broker restart; rolled back cleanly"], at=at_iso)
        state["last_run_at"] = at_iso
        if daily_due:
            state["last_daily_date"] = today
        write_auto(state)
        return {"action": "deferred", "version": latest_ver,
                "reasons": state["deferred"]["reasons"], "run": rec,
                "auto_update": True, "auto": state}

    code = refusal.get("code") or rec.get("failed_step") or outcome or "failed"
    msg = rec.get("message") or refusal.get("message") or "The automatic update could not apply."
    state = _note_paused_in_auto(
        latest_ver, latest_tag, code, msg,
        files=refusal.get("files"), rolled_back=rec.get("rolled_back"),
        at=rec.get("ended_at") or at_iso)
    state["last_run_at"] = at_iso
    if daily_due:
        state["last_daily_date"] = today
    write_auto(state)
    log({"kind": "auto", "outcome": "paused", "version": latest_ver,
         "code": code, "run": rec.get("id")})
    return {"action": "paused", "version": latest_ver, "paused": state["paused"],
            "run": rec, "auto_update": True, "auto": state}
