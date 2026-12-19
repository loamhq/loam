"""Define the engineer job layout, provider defaults and permitted briefers. The
launcher and provisioner share these settings. The long-lived MCP server dispatches
to the launcher so changes apply without reopening a conversation.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

import loam_config as lc
from zoneinfo import ZoneInfo

AGENTS = lc.ROOT
VAULT = lc.VAULT
AI_LABS = lc.WORKSPACES
ENGINEER = AGENTS / "engineer"
LOG_DIR = lc.LOGS

# The model an engineer runs on. Pinned for the reason WAKE_MODEL is pinned:
# a project that runs headless must not run on whatever the CLI defaults to
# that week. The owner's call, 2026-09-16 in chat: every engineer -- the
# platform engineer and each project engineer -- runs Opus 5; the personas
# and the reviewer stay on `fable`. This is the ONE home of the value:
# bin/provision imports it to render the engineer's settings and
# bin/engineer-job passes it as `--model`, so the two cannot disagree.
# Project engineers carry no model in their rendered settings (they are
# portable on purpose) and get it from the launcher's flag alone.
#
# A VERSION, NOT AN ALIAS, since 2026-09-25 (the owner, in chat: "make sure
# whenever we are using Opus in our system, we are using the latest version
# at the time"). This read `opus` until then, and `opus` resolves to
# whatever Opus the running CLI ships -- so the moment the CLI moves, every
# engineer's model moves with it and no file on this box has changed to say
# so. That is the same defect as an unpinned CLI, one layer up. An explicit
# id means a version change is a commit.
#
# `claude-opus-5-5` since 2026-09-25, in the same commit as the CLI pin move
# to 2.1.281 -- and as an explicit id, not `opus` again. Opus 5.5 shipped in
# 2.1.280 ("Added Claude Opus 5.5 (`claude-opus-5-5`), now the default Opus
# model"), and the pin had to move first: earlier the same day this read
# `claude-opus-5` because 2.1.270 could not reach 5.5 at all -- the string
# `claude-opus-5-5` occurred 0 times in that binary and 51 times in 2.1.281,
# and the server labelled it "Opus 5.5 (disabled) / Update to 2.1.280+".
# The two levers are therefore one commit by necessity: this id without the
# CLI move is a model the binary does not know, and the CLI move without
# this id leaves every engineer on 5.0 while `opus` would have moved them
# silently. Verified by causing on 2.1.281 before the commit landed, with
# the flag derived from this constant rather than typed.
ENGINEER_MODEL = os.environ.get("LOAM_ENGINEER_MODEL", "claude-opus-5-5")

# No round-trip cap (2026-11-10, the owner: "Please remove any limitations on
# how long a turn or session can run. I don't want any limitations at all.").
# It was 300 from 2026-09-22 (100 before, a wake's number borrowed), passed
# as `--max-turns` and counted for a Codex job by lib/loam_codex_job.py. The
# environment can still set one for a probe; nothing in a unit does, and
# None means the flag is not passed at all.
MAX_TURNS = (int(os.environ["LOAM_ENGINEER_MAX_TURNS"])
             if os.environ.get("LOAM_ENGINEER_MAX_TURNS") else None)

# Stored runtimes pin project engineers. Unset projects prefer Codex among
# connected providers. The platform engineer uses the conversation order.
RUNTIMES = ("claude", "codex", "antigravity", "opencode")
DEFAULT_RUNTIME = "codex"

# The model and effort a Codex engineer runs on: the ONE home, as
# ENGINEER_MODEL is Claude's, and an id rather than Codex's default for the
# same reason. `gpt-6-luna` since 2026-12-03: `gpt-6.1-sol` (pinned 2026-10-07)
# left Codex's `model/list`, leaving `gpt-6-luna` (default) and `gpt-5.6-luna`.
# `bin/check-drift` says when the list stops offering it.
CODEX_ENGINEER_MODEL = os.environ.get("LOAM_CODEX_ENGINEER_MODEL", "gpt-6-luna")
CODEX_ENGINEER_EFFORT = "high"

# An Antigravity engineer's built-in model (2026-11-15): the one the owner's
# trial named, from `agy models` (1.5.9). Its id carries its thinking level
# (lib/loam_antigravity.py, LEVEL_RE), so there is no separate effort.
AGY_ENGINEER_MODEL = os.environ.get("LOAM_AGY_ENGINEER_MODEL",
                                    "gemini-4-hydrogen-high")

# No wall clock (2026-11-10, the owner, as above). Until then a job had 60
# minutes unless its brief asked for more, up to 180, and a brief from an
# unattended lane was held to 90. `max_minutes` stays as a ceiling a briefer
# may set for one job; absent, a job runs until it is done. Nothing waits
# on it (2026-11-19): the brief returns at once.
DEFAULT_MAX_MINUTES = None

# The server-side tick. It is the discriminator the Move 9 probes earned: a
# client that gave up and a job that died are otherwise indistinguishable,
# and the only reason that report could say the orphaned server *kept
# running* rather than *crashed* is that it was ticking into its own log.
HEARTBEAT_SECONDS = 30

PACIFIC = ZoneInfo(lc.TIMEZONE)

# Deliberately loose in the suffix, and that looseness was bought with a
# failed job. The launcher validates a job id it did NOT mint: the id comes
# from the MCP server, which is a long-lived process started with the persona's
# conversation session, while the launcher is a fresh process on every call.
# So the two can be different vintages of this file. On 2026-09-05 they were --
# the suffix was widened from four hex to eight, the persona's server was still
# minting four, and the launcher refused the id as malformed before the job
# could start. Nothing was lost but the run, and the failure was at least loud;
# a launcher that is strict about a shape somebody else chose is a launcher
# that breaks on its own upgrade.
#
# What is actually load-bearing here is that a job id cannot contain a path
# separator or traverse, which is what this asserts. The suffix is opaque.
#
# The general rule this is an instance of: **changing `lib/` or `mcp/` takes
# effect on the launcher immediately and on a server only when its
# conversation ends** (the server is spawned per conversation session). The wake path has no such seam -- every wake is a fresh
# process -- which is exactly why nothing before Move 9 had to think about it.
#
# Since 2026-09-07 (afternoon) the server mints nothing: it hands the tool's
# arguments to `bin/engineer-job --brief` and the launcher mints the id in
# the same process that validates it, so the two vintages can no longer
# disagree on this shape. The looseness stays for the positional form, which
# servers started before that change still call with an id of their own.
JOB_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4,16}$")


class BriefError(Exception):
    """The brief cannot be run as written. Always returned, never raised at
    a persona as a stack trace."""


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_job_id(moment: datetime | None = None) -> str:
    """Sortable, probably unique, and readable in a directory listing.

    The random suffix is not decoration: two briefs sent in the same second
    from two personas would otherwise land in one directory and overwrite each
    other's brief, and the lock that stops two jobs RUNNING at once is taken
    after the brief is written.

    **Probably is not a guarantee, and the guarantee is `claim_job_dir`.**
    This was four hex digits until tests/test_engineer.py failed on it --
    199 unique ids in 200 draws, which is exactly what the birthday bound
    predicts at 65,536 values and is a coin-flip away at a few hundred. Eight
    hex makes a collision negligible; creating the directory exclusively makes
    it impossible. Both, because "negligible" is how the first version was
    justified too.
    """
    moment = (moment or now_utc()).astimezone(PACIFIC)
    return f"{moment:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"


def _jobs_root(engineer) -> Path:
    """A Project's jobs directory, or `<dir>/jobs` for a plain path -- the
    platform engineer's shape, kept so callers older than the registry
    still resolve."""
    if hasattr(engineer, "jobs"):
        return engineer.jobs
    if Path(engineer) == ENGINEER:
        return lc.JOBS
    return Path(engineer) / "jobs"


def claim_job_dir(engineer, attempts: int = 8) -> tuple[str, Path]:
    """Mint a job id and create its directory EXCLUSIVELY. (job_id, dir).

    `exist_ok=False` is the whole point: the first caller to create the
    directory owns that id, and a loser retries with a new one rather than
    writing its brief over somebody else's.
    """
    for _ in range(attempts):
        job_id = new_job_id()
        directory = job_dir(engineer, job_id)
        try:
            directory.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            continue
        return job_id, directory
    raise BriefError(
        f"could not claim a job directory under {_jobs_root(engineer)} after "
        f"{attempts} attempts")


def job_dir(engineer, job_id: str) -> Path:
    if not JOB_ID_RE.match(job_id):
        raise BriefError(f"not a job id: {job_id!r}")
    return _jobs_root(engineer) / job_id


# ---------------------------------------------------------------------------
# The job's scratch (since 2026-10-21). Every job's session runs with TMPDIR
# set to a directory of its own under /tmp, and the launcher removes it when
# the session ends, success or failure, as it removes gcloud's cache. Caused:
# jobs left ~30 GB of pnpm stores and review checkouts in /tmp and nothing
# removed them, until `/` had 2.5 MB free and running jobs failed. Outside the
# job directory on purpose: that directory is kept, and copied from, after the
# job; scratch is not. bin/sweep-tmp is the backstop for a unit killed before
# its `finally`, and knows the name by its job id.
# ---------------------------------------------------------------------------

SCRATCH_ROOT = Path("/tmp")


def scratch_dir(job_id: str, root: Path | None = None) -> Path:
    if not JOB_ID_RE.match(job_id):
        raise BriefError(f"not a job id: {job_id!r}")
    return (root or SCRATCH_ROOT) / f"loam-job-{job_id}"


def make_scratch(job_id: str, root: Path | None = None) -> Path:
    """The job's scratch, empty and private. A continuation of the same id
    (recovery's rerun) starts clean rather than with a dead run's leavings."""
    path = scratch_dir(job_id, root)
    remove_scratch(job_id, root)
    path.mkdir(mode=0o700, parents=True)
    return path


def remove_scratch(job_id: str, root: Path | None = None) -> None:
    """Gone, whatever is in it. `--one-file-system`, so a mount a tool left
    inside it stops the removal instead of being descended into; rm is used
    rather than shutil because a build leaves read-only directories behind
    (Go's module cache does) and rm -rf as the owner still removes those."""
    import subprocess  # noqa: PLC0415
    path = scratch_dir(job_id, root)
    if os.path.lexists(path):
        subprocess.run(["chmod", "-R", "u+w", "--", str(path)],
                       capture_output=True, check=False)
        res = subprocess.run(["rm", "-rf", "--one-file-system", "--", str(path)],
                             capture_output=True, check=False)
        if (res.returncode != 0 and root is None
                and not path.is_symlink() and os.path.lexists(path)):
            subprocess.run(["sudo", "-n", "rm", "-rf", "--one-file-system", "--", str(path)],
                           capture_output=True, check=False)


# ---------------------------------------------------------------------------
# Process reaping for finished or orphaned engineer jobs.
#
# A job runs inside `loam-engineer-<job_id>.service`, whose cgroup systemd
# tears down at exit. Two things can outlive the session while landing still
# runs inside the same unit (or escape the unit altogether):
#   1. Child processes inside `loam-engineer-<job_id>.service` whose binary
#      scrubbed its own `/proc/<pid>/environ` (e.g. `chromium-headless-shell`,
#      which drops `LOAM_WAKE` and `LOAM_JOB_DIR` from `environ` and can leave
#      renderer/zygote trees alive when a shell wrapper is terminated without
#      killing its process group).
#   2. Helpers that moved into a sibling transient scope (via `systemd-run
#      --scope` or D-Bus `app-org.chromium.Chromium-*.scope`), either still
#      carrying `LOAM_WAKE=engineer:<id>` / `LOAM_JOB_DIR` in `environ` or
#      referencing the job's scratch directory (`/tmp/loam-job-<id>`) in
#      `cmdline`.
# Scanning `/proc` by `environ`, unit cgroup, and scratch-path cmdline catches
# all three before scratch removal and before landing tests begin.
# ---------------------------------------------------------------------------

_CGROUP_ENGINEER_RE = re.compile(r"/loam-engineer-(\d{8}-\d{6}-[0-9a-f]{4,16})\.service(?:/|$)")
_SCRATCH_CMDLINE_RE = re.compile(r"(?:^|[=\s/])loam-job-"
                                 r"(\d{8}-\d{6}-[0-9a-f]{4,16})(?:/|[\s\0\"']|$)")


def _ancestor_pids(start: int, proc_root: Path = Path("/proc")) -> set[int]:
    anc: set[int] = set()
    cur = start
    while cur > 1 and cur not in anc:
        anc.add(cur)
        try:
            text = (proc_root / str(cur) / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        ppid = 0
        for line in text.splitlines():
            if line.startswith("PPid:"):
                try:
                    ppid = int(line.split(":", 1)[1].strip())
                except ValueError:
                    ppid = 0
                break
        if ppid <= 1:
            break
        cur = ppid
    return anc


def _is_persistent_loam_unit(cgroup_text: str) -> bool:
    """True when a process belongs to a non-engineer Loam service unit (never reaped)."""
    for line in cgroup_text.splitlines():
        unit = line.rsplit("/", 1)[-1].strip()
        if unit.startswith("loam-") and unit.endswith(".service") and not unit.startswith("loam-engineer-"):
            return True
    return False


def _job_id_from_cgroup(cgroup_text: str) -> str | None:
    match = _CGROUP_ENGINEER_RE.search(cgroup_text)
    if match and JOB_ID_RE.match(match.group(1)):
        return match.group(1)
    return None


def _job_id_from_cmdline(cmdline: str) -> str | None:
    match = _SCRATCH_CMDLINE_RE.search(cmdline)
    if match and JOB_ID_RE.match(match.group(1)):
        return match.group(1)
    return None


def job_id_of_pid(pid: int, proc_root: Path = Path("/proc")) -> str | None:
    """Return the engineer job id carried by `pid`'s environment, or None."""
    try:
        raw = (proc_root / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    job_dir_id: str | None = None
    for entry in raw.split(b"\0"):
        if entry.startswith(b"LOAM_WAKE=engineer:"):
            cand = entry[len(b"LOAM_WAKE=engineer:"):].decode("utf-8", errors="replace").strip()
            if JOB_ID_RE.match(cand):
                return cand
        elif entry.startswith(b"LOAM_JOB_DIR="):
            cand = Path(entry[len(b"LOAM_JOB_DIR="):].decode("utf-8", errors="replace")).name
            if JOB_ID_RE.match(cand):
                job_dir_id = cand
    return job_dir_id


def find_job_processes(
    job_id: str | None = None,
    *,
    proc_root: Path = Path("/proc"),
    exclude_pids: set[int] | None = None,
    uid: int | None = None,
) -> list[dict]:
    """List processes belonging to `job_id` (or all engineer jobs if `job_id` is None),
    excluding our own ancestor chain and any persistent non-engineer Loam service."""
    my_uid = os.getuid() if uid is None else uid
    skip = _ancestor_pids(os.getpid(), proc_root) | set(exclude_pids or ())
    found: list[dict] = []
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in skip:
            continue
        try:
            if entry.stat().st_uid != my_uid:
                continue
        except OSError:
            continue
        try:
            cgroup = (entry / "cgroup").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            cgroup = ""
        if _is_persistent_loam_unit(cgroup):
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", errors="replace").strip()
        except OSError:
            cmd = ""
        jid = (job_id_of_pid(pid, proc_root)
               or _job_id_from_cgroup(cgroup)
               or _job_id_from_cmdline(cmd))
        if jid is None or (job_id is not None and jid != job_id):
            continue
        found.append({"pid": pid, "job_id": jid, "cgroup": cgroup, "cmd": cmd[:200]})
    return found


def _terminate_pids(targets: list[dict], *, grace: float = 3.0) -> list[dict]:
    import signal  # noqa: PLC0415
    import time  # noqa: PLC0415
    import loam_claude_stop as claude_stop  # noqa: PLC0415

    if not targets:
        return []
    started = time.monotonic()
    alive: dict[int, dict] = {}
    for item in targets:
        pid = item["pid"]
        try:
            os.kill(pid, signal.SIGTERM)
            alive[pid] = {**item, "killed": False}
        except ProcessLookupError:
            continue
        except PermissionError:
            continue

    def _prune(pids: dict[int, dict]) -> None:
        for pid in list(pids):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pids.pop(pid, None)

    deadline = started + max(0.0, grace)
    while alive and time.monotonic() < deadline:
        _prune(alive)
        if alive:
            time.sleep(0.05)
    claude_alive = {pid: item for pid, item in alive.items()
                    if claude_stop.is_claude_cmd(item.get("cmd", ""))}
    for pid, item in list(alive.items()):
        if pid in claude_alive:
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            item["killed"] = True
        except (ProcessLookupError, PermissionError):
            pass
    if claude_alive:
        grace_end = started + max(grace, claude_stop.GRACE_S)
        while claude_alive and time.monotonic() < grace_end:
            _prune(claude_alive)
            if claude_alive:
                time.sleep(min(claude_stop.POLL_S, max(0.0, grace_end - time.monotonic())))
        cap = started + max(grace, claude_stop.MAX_WAIT_S)
        while (claude_alive and time.monotonic() < cap
               and claude_stop.refresh_lock_fresh()):
            _prune(claude_alive)
            if claude_alive:
                time.sleep(min(claude_stop.POLL_S, max(0.0, cap - time.monotonic())))
        for pid, item in list(claude_alive.items()):
            try:
                os.kill(pid, signal.SIGKILL)
                item["killed"] = True
            except (ProcessLookupError, PermissionError):
                pass
    reaped = []
    for item in targets:
        pid = item["pid"]
        rec = alive.get(pid)
        reaped.append(rec if rec is not None else {**item, "killed": False})
    return reaped


def reap_job_processes(
    job_id: str,
    *,
    grace: float = 3.0,
    proc_root: Path = Path("/proc"),
    exclude_pids: set[int] | None = None,
) -> list[dict]:
    """Terminate any process still carrying `job_id`'s environment (including
    helpers that escaped into a sibling transient `systemd-run --scope`)."""
    if not JOB_ID_RE.match(job_id):
        return []
    targets = find_job_processes(job_id, proc_root=proc_root, exclude_pids=exclude_pids)
    return _terminate_pids(targets, grace=grace)


def reap_orphaned_job_processes(
    is_active,
    *,
    grace: float = 3.0,
    proc_root: Path = Path("/proc"),
    exclude_pids: set[int] | None = None,
) -> list[dict]:
    """Reap leftover processes for any engineer job whose unit is no longer active."""
    all_procs = find_job_processes(None, proc_root=proc_root, exclude_pids=exclude_pids)
    if not all_procs:
        return []
    active_cache: dict[str, bool] = {}
    orphans: list[dict] = []
    for item in all_procs:
        jid = item["job_id"]
        if jid not in active_cache:
            try:
                active_cache[jid] = bool(is_active(jid))
            except Exception:
                active_cache[jid] = True  # fail safe: never kill if state is unknown
        if not active_cache[jid]:
            orphans.append(item)
    return _terminate_pids(orphans, grace=grace)


# ---------------------------------------------------------------------------
# The session id. Minted here, per job, and written into the job directory
# before the CLI is started.
#
# Since 2026-09-22 (continuation). The CLI will resume a session by id, which
# is what lets a capped job be continued instead of re-read from scratch --
# but the id has to be KNOWN, and the launcher used to learn it only from the
# result envelope, which a job that was killed or timed out never prints. So
# the launcher chooses the id (`--session-id <uuid>`, CLI 2.1.260) rather than
# discovering it. Two things follow, and both are the point: a job cut off at
# its wall clock still has a resumable session, and the round-trip count and
# API error in its record can be read from a transcript whose name was known
# before the run began.
# ---------------------------------------------------------------------------

def new_session_id() -> str:
    """A session id for one job. The CLI requires a valid UUID."""
    import uuid  # noqa: PLC0415
    return str(uuid.uuid4())


def session_id_file(engineer, job_id: str) -> Path:
    return job_dir(engineer, job_id) / "session-id"


def recorded_session(engineer, job_id: str) -> str | None:
    """Return the recorded provider session ID, or None when an older job did not save one."""
    try:
        value = session_id_file(engineer, job_id).read_text(encoding="utf-8").strip()
    except (OSError, BriefError):
        return None
    return value or None


def locate_job(job_id: str) -> "Project | None":
    """Which project's jobs root holds `job_id`, or None.

    Only so a brief that asks to continue another project's job is told which
    project it belongs to. A session can be resumed only in the tree it ran
    in -- the CLI stores transcripts per working directory -- so this is a
    refusal either way, and naming the project turns it into something the
    persona can act on.
    """
    for project in projects().values():
        try:
            if job_dir(project, job_id).is_dir():
                return project
        except BriefError:
            return None
    return None


def slug_for(text: str, limit: int = 48) -> str:
    """Derive a filename fragment from the brief. Keep a one-line title whole, including
    colons. In a multiline brief, skip key-value headers before choosing the first line
    of prose.
    """
    if "\n" not in text.strip():
        line = text.strip().lstrip("#").strip() or "job"
    else:
        for line in text.splitlines():
            line = line.strip().lstrip("#").strip()
            if line and not line.startswith("---") and ":" not in line[:20]:
                break
        else:
            line = "job"
    slug = re.sub(r"[^a-z0-9]+", "-", line.lower()).strip("-")
    return (slug[:limit].rstrip("-") or "job")


def log_line(payload: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "engineer.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


# ---------------------------------------------------------------------------
# Projects. Which engineer serves which name, and where each one runs.
#
# The platform engineer is built in: its root is `agents/engineer/`, its jobs
# live beside it, and it has the vault and ai-labs because the runtime is its
# project. Every other engineer is a PROJECT engineer, registered by
# `bin/provision --project` as one JSON file in local state, and
# read from disk on every call so a project provisioned an hour ago is
# accepted by a server started yesterday. The registry file is the record;
# it carries no secret -- the deploy key it names lives in ~/.ssh, and the
# account token is never a project's.
#
# A project engineer's root is its repo's checkout on the box (decision 5's
# container comes with Move 10; a bind-mount of the same path keeps every
# registered path true). Its jobs live OUTSIDE the checkout, under
# `agents/state/projects/<name>/jobs/`, because the brief and the receipt are
# this runtime's protocol and nothing of that protocol goes into a repo a
# stranger may clone (decision 21). The launcher grants the job directory to
# the session with `--add-dir` at launch, so the repo's own settings never
# have to name a path on this box.
# ---------------------------------------------------------------------------

# `LOAM_PROJECTS_DIR` (2026-11-15) is a seam for a throwaway project, as
# LOAM_HOST_SETTINGS is for the settings: a registry of one scratch record,
# so a real job can be run on a runtime no registered project is on without
# a record in this repository. Nothing in a unit or generator sets it; the
# launcher hands it into the job's unit when its caller had it.
PROJECT_STATE = lc.STATE / "projects"
PROJECTS_DIR = Path(os.environ.get("LOAM_PROJECTS_DIR") or PROJECT_STATE / "registry")
LEGACY_PROJECTS_DIR = AGENTS / "projects"
PROJECT_CHECKOUTS = lc.PROJECTS
PROJECT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class Project:
    """One engineer: where it runs, where its jobs go, what it may push with."""

    def __init__(self, name: str, root: Path, jobs: Path, *, platform: bool,
                 repo: str | None = None, remote: str | None = None,
                 deploy_key: Path | None = None, record: dict | None = None):
        self.name = name
        self.root = root
        self.jobs = jobs
        self.platform = platform
        self.repo = repo
        self.remote = remote
        self.deploy_key = deploy_key
        self.record = record or {}

    @property
    def lock_name(self) -> str:
        # The name a job's run slot and markers are held under. Until
        # 2026-10-02 it was also a lock that ran one job at a time per
        # engineer; each job now has a worktree of its own
        # (lib/loam_worktree.py) and only the global slot cap counts it.
        return "engineer" if self.platform else f"engineer-{self.name}"

    @property
    def subdir(self) -> str | None:
        """Return the folder this project owns in a shared checkout, or None for a whole-repo
        project. Jobs run inside the folder and the landing checks every changed path
        against it.
        """
        if self.platform:
            return None
        value = self.record.get("subdir")
        if not isinstance(value, str):
            return None
        value = value.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*", value) or ".." in value.split("/"):
            return None
        return value

    @property
    def lane_of(self) -> str | None:
        """Return the engineer responsible for a scoped project, or None for a separate
        engineer. A scope inherits the engineer's provider and keeps its own path, tests and
        deployment boundaries.
        """
        if self.platform or not self.subdir:
            return None
        if self.root.resolve() != lc.ROOT.resolve():
            return None
        return "Loam"

    @property
    def live_lock(self) -> str:
        """The live lock a landing of this project takes: its own name, or,
        for a folder of Loam's own checkout, Loam's, because the two land on
        one `main`."""
        if self.subdir and self.root.resolve() == lc.ROOT.resolve():
            return "Loam"
        return self.name

    @property
    def pull_request(self) -> bool:
        """Check whether the project lands by pull request. Such projects use the
        installation's PR path and skip the local main merge and deployment.
        """
        return not self.platform and self.record.get("landing") == "pull_request"

    @property
    def record_runtime(self) -> str | None:
        """A runtime explicitly stored on the project record."""
        value = self.record.get("runtime")
        return value if not self.platform and value in RUNTIMES else None

    @property
    def runtime(self) -> str | None:
        """The CLI a new job will run on."""
        return engineer_choice(self)["runtime"]

    def receipts_dir(self, vault: Path) -> Path:
        # `vault_folder` (since 2026-10-07) when the vault already has a
        # folder for the project under another spelling: `widget`'s receipts go
        # to `Widget/`, because the Mac and the phone cannot hold two folders
        # that differ only in case.
        # Under the install's projects folder (`vault.projects`; 40_PROJECTS
        # on the first install, Projects on one made by install.sh).
        folder = self.record.get("vault_folder") or self.name
        return vault / lc.vault_folder("projects") / folder / "receipts"

    def vault_write_dir(self) -> Path | None:
        """Return the existing project folder explicitly opened for job deliverables."""
        folder = self.record.get("vault_folder")
        if self.platform or self.record.get("vault_write") is not True:
            return None
        if not isinstance(folder, str) or folder in ("", ".", "..") or "/" in folder:
            return None
        top = VAULT / lc.vault_folder("projects")
        path = top / folder
        if path.is_dir() and path.resolve() == VAULT.resolve() / lc.vault_folder("projects") / folder:
            return path
        return None

    def __repr__(self) -> str:
        return f"Project({self.name!r}, root={str(self.root)!r})"


# ---------------------------------------------------------------------------
# What an engineer runs on, as the owner set it (2026-11-13).
#
# The owner, 2026-11-13 11:59 in chat: "customizing and editing the engineers
# and other systems ... being able for me to be able to set the provider for
# them." Settings > Agents > Engineers sets a provider, a model and a
# thinking level for each engineer, and one default for every other project,
# and a project's "deploy when a job lands". They are kept in the broker's
# host settings file (`state/broker/settings.json`, key `engineers`; written
# by lib/loam_profile.py under the broker's one lock), not in
# `projects/<name>.json`, because that record is tracked in this repo and a
# page's write must not dirty the canonical checkout. Read here, on every
# launch, so a change applies from the next job; a job already running
# finishes on what it started with.
#
# Precedence: the engineer's own setting, else (project engineers only) the
# default for every other project, else the record's `runtime` and the
# built-in model and effort above. The platform engineer has its own setting
# and uses the connection default when unset.
# ---------------------------------------------------------------------------

HOST_SETTINGS = lc.STATE / "broker" / "settings.json"
# The page's provider ids for the CLIs a job runs on.
PROVIDER_OF = {"claude": "claude-code", "codex": "codex",
               "antigravity": "antigravity", "opencode": "opencode"}
RUNTIME_OF = {v: k for k, v in PROVIDER_OF.items()}


def opencode_engineer_model() -> str | None:
    """Default model for an OpenCode engineer, read dynamically from the
    connected backend's listed models (never hardcoded)."""
    explicit = os.environ.get("LOAM_OPENCODE_ENGINEER_MODEL")
    if explicit and explicit.strip():
        return explicit.strip()
    import loam_opencode as opencode  # noqa: PLC0415
    return opencode.default_model()


def builtin_choice(runtime: str | None) -> tuple[str | None, str | None]:
    """(model, effort) a runtime runs on when nobody chose."""
    if runtime is None:
        return None, None
    if runtime == "codex":
        return CODEX_ENGINEER_MODEL, CODEX_ENGINEER_EFFORT
    if runtime == "antigravity":
        return AGY_ENGINEER_MODEL, None
    if runtime == "opencode":
        return opencode_engineer_model(), None
    return ENGINEER_MODEL, None


def host_settings_path() -> Path:
    return Path(os.environ.get("LOAM_HOST_SETTINGS") or HOST_SETTINGS)


def engineer_settings() -> dict:
    """``{"default": {...}, "projects": {name: {...}}}`` as stored; empty
    when nothing was ever set or the file cannot be read (a launch never
    fails on a settings file: it runs on the record)."""
    try:
        data = json.loads(host_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    value = data.get("engineers") if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def settings_project(project: "Project") -> "Project":
    """Return the engineer whose provider setting governs the job, following a scoped
    project to its owning engineer.
    """
    return platform_project() if project.lane_of == "Loam" else project


def engineer_choice(project: "Project", settings: dict | None = None) -> dict:
    """``{"runtime", "model", "effort", "source"}`` a new job of this
    engineer runs on. ``source`` is ``own``, ``default`` or ``record``."""
    project = settings_project(project)
    stored = engineer_settings() if settings is None else settings
    own = (stored.get("projects") or {}).get(project.name)
    default = stored.get("default")
    row, source = None, "record"
    if isinstance(own, dict) and own.get("provider") in RUNTIME_OF:
        row, source = own, "own"
    elif (not project.platform and isinstance(default, dict)
          and default.get("provider") in RUNTIME_OF):
        row, source = default, "default"
    runtime = RUNTIME_OF[row["provider"]] if row else project.record_runtime
    if runtime is None:
        runtime, source = automatic_runtime(platform=project.platform), "automatic"
    model, effort = builtin_choice(runtime)
    if source == "automatic":
        from loam_provider_defaults import compatible_defaults  # noqa: PLC0415
        model, effort = compatible_defaults(PROVIDER_OF.get(runtime), model, effort)
    if row:
        model = row.get("model") or model
        effort = row.get("effort") or effort
    return {"runtime": runtime, "model": model, "effort": effort,
            "source": source}


def automatic_runtime(*, platform: bool = False) -> str | None:
    from loam_provider_defaults import ORDER, automatic  # noqa: PLC0415
    # A project engineer preferred Codex before inheritance was available.
    preferred = PROVIDER_OF[DEFAULT_RUNTIME]
    order = ORDER if platform else (preferred, *(p for p in ORDER if p != preferred))
    return RUNTIME_OF.get(automatic(order))


def choice_for(project: "Project", runtime: str) -> tuple[str, str | None]:
    """(model, effort) for a job of this engineer on ``runtime``: the
    setting's when it is for that runtime, else the built-in (a continuation
    runs on its parent's CLI, which may not be the one chosen since)."""
    choice = engineer_choice(project)
    if choice["runtime"] == runtime:
        return choice["model"], choice["effort"]
    return builtin_choice(runtime)


# ---------------------------------------------------------------------------
# Three tiers per engineer (2026-11-15).
#
# The owner, 2026-11-15 20:53 PT: "Can we have personas have the ability to
# pick between 3 models from the list models the provider provides based on
# task? We set those three they can choose from?" So each engineer's setting
# (a project's own, or `default`) may carry `tiers`: `{"quick": <model>,
# "standard": <model>, "hard": <model>}`, each a model its provider lists
# (on Antigravity the id carries its level). A brief names a tier, never a
# model, so a brief survives model churn; left out it is `standard`. A tier
# nobody set is the engineer's `model` (or the provider's built-in), exactly
# as before tiers existed, so an engineer nobody set runs as it did. Tiers
# belong to the setting's provider: a provider change drops them, as it
# drops `model` and `effort` (lib/loam_profile.py, `update_engineer`).
# ---------------------------------------------------------------------------

TIERS = ("quick", "standard", "hard")
DEFAULT_TIER = "standard"


def tier_below(tier: str | None) -> str | None:
    """The tier a quota failure falls back to: one down, and none below
    `quick`."""
    if tier not in TIERS:
        return None
    i = TIERS.index(tier)
    return TIERS[i - 1] if i > 0 else None


def _setting_row(project: "Project", stored: dict) -> dict | None:
    """The setting row ``engineer_choice`` chose for this engineer, or
    None when it runs on its record."""
    project = settings_project(project)
    own = (stored.get("projects") or {}).get(project.name)
    default = stored.get("default")
    if isinstance(own, dict) and own.get("provider") in RUNTIME_OF:
        return own
    if (not project.platform and isinstance(default, dict)
            and default.get("provider") in RUNTIME_OF):
        return default
    return None


def tier_models(project: "Project", settings: dict | None = None) -> dict:
    """``{tier: model or None}`` as set for this engineer's next job: the
    chosen setting row's ``tiers``, None for each one nobody set."""
    stored = engineer_settings() if settings is None else settings
    row = _setting_row(project, stored)
    tiers = (row or {}).get("tiers") if row else None
    tiers = tiers if isinstance(tiers, dict) else {}
    return {t: (tiers.get(t) if isinstance(tiers.get(t), str) and tiers.get(t)
                else None) for t in TIERS}


def tier_choice(project: "Project", runtime: str, tier: str | None,
                settings: dict | None = None) -> dict:
    """``{"tier", "model", "effort", "from"}`` for a job of this engineer
    on ``runtime`` at ``tier`` (None: `standard`). ``from`` is ``tier``
    when the tier is set, ``model`` when it falls back to the engineer's
    model or the built-in. A tier set for another runtime than the one the
    job runs on (a continuation of a job on an older provider) does not
    apply, as ``choice_for``."""
    tier = tier if tier in TIERS else DEFAULT_TIER
    stored = engineer_settings() if settings is None else settings
    choice = engineer_choice(project, stored)
    if choice["runtime"] == runtime:
        model, effort = choice["model"], choice["effort"]
        set_model = tier_models(project, stored)[tier]
    else:
        (model, effort), set_model = builtin_choice(runtime), None
    if set_model:
        return {"tier": tier, "model": set_model, "effort": effort, "from": "tier"}
    return {"tier": tier, "model": model, "effort": effort, "from": "model"}


def deploy_default(project: "Project") -> bool:
    """Read the engineer's deploy-on-landing preference, defaulting to off. An app-only
    scope inherits its former project setting until the owner sets an explicit
    preference on its engineer.
    """
    rows = engineer_settings().get("projects") or {}
    names = ([settings_project(project).name, project.name]
             if project.lane_of else [project.name])
    for name in names:
        own = rows.get(name)
        if isinstance(own, dict) and isinstance(own.get("deploy_on_land"), bool):
            return own["deploy_on_land"]
    return False


def platform_project() -> Project:
    return Project("Loam", ENGINEER, lc.JOBS, platform=True)


def project_record_path(name: str) -> Path:
    path = PROJECTS_DIR / f"{name}.json"
    if not path.exists() and reads_legacy_registry():
        legacy = LEGACY_PROJECTS_DIR / path.name
        if legacy.is_file():
            return legacy
    return path


def reads_legacy_registry() -> bool:
    return (PROJECTS_DIR == PROJECT_STATE / "registry"
            and not os.environ.get("LOAM_PROJECTS_DIR"))


def project_record_paths() -> list[Path]:
    """Read new local records alongside existing checkout-local records."""
    records = {path.name: path for path in LEGACY_PROJECTS_DIR.glob("*.json")} \
        if reads_legacy_registry() else {}
    records.update((path.name, path) for path in PROJECTS_DIR.glob("*.json"))
    return sorted(records.values(), key=lambda path: path.name)


def load_project_record(path: Path) -> Project:
    record = json.loads(path.read_text(encoding="utf-8"))
    name = record["name"]
    return Project(
        name, Path(record["checkout"]), PROJECT_STATE / name / "jobs",
        platform=False, repo=record.get("repo"), remote=record.get("remote"),
        deploy_key=Path(record["deploy_key"]) if record.get("deploy_key") else None,
        record=record,
    )


# ---------------------------------------------------------------------------
# The Loam engineer's app-only scope (2026-11-19).
#
# Until then the app (`app/` of Loam's checkout since 2026-11-16) had an
# engineer of its own, `loam-ui`, registered in `projects/loam-ui.json`. The
# owner, 2026-11-19, asked why it was separate and approved one engineer,
# "after app-only safeguards carry over". So a brief to `Loam` with
# `scope: app` is the app-only workflow, and the folder project is how it
# runs: the job's session in `app/` of its tree, a landing that refuses any
# path outside `app/`, `cd app && npm test` as its tests, no sudo
# (NoNewPrivileges) and no account token, open to every persona as the app
# engineer was, and `deploy` putting the landed commit on `loam-ui` alone,
# which restarts the app's unit and never the broker. What changed is whose
# it is: the Loam engineer's provider and tiers, its row in Settings (one
# engineer, with the app's deploy toggle on it), its name in Activity.
#
# Its internal name stays `loam-ui` on purpose: it is the app's deployment
# record, its unit, its jobs folder (`state/projects/loam-ui/jobs/`), its
# worktrees and its receipts folder, so every job, receipt, continuation and
# release from before is where it was and rolls back the way it did. A
# registered record of that name is still read when it exists (the first
# install's, with its history), and an install without one gets the same
# scope built in, from the checkout's `app/`.
# ---------------------------------------------------------------------------

APP_LANE = "loam-ui"
APP_SCOPE = "app"
APP_TEST_COMMAND = "cd app && npm test"
SCOPES = ("", "all", APP_SCOPE)


def app_lane(registered: "dict[str, Project] | None" = None) -> "Project | None":
    """The Loam engineer's app-only scope as a project, or None when the
    checkout has no app. The registered record when there is one (the
    scope's history lives under its name), else built in."""
    if registered is None:
        try:
            found = load_project_record(project_record_path(APP_LANE))
        except (OSError, ValueError, KeyError):
            found = None
    else:
        found = registered.get(APP_LANE)
    if found is not None:
        # A project of that name that is not the app's folder (a separate
        # repository, as it was before 2026-11-16) keeps its name, and the
        # scope stands aside rather than take it.
        return found if found.lane_of == "Loam" else None
    if not (lc.ROOT / APP_SCOPE / "package.json").is_file():
        return None
    record = {"name": APP_LANE, "checkout": str(lc.ROOT), "subdir": APP_SCOPE,
              "test_command": APP_TEST_COMMAND, "built_in": True}
    return Project(APP_LANE, lc.ROOT, PROJECT_STATE / APP_LANE / "jobs",
                   platform=False, record=record)


def projects() -> dict[str, Project]:
    """Every engineer this box can brief, and the Loam engineer's app-only
    scope, by project name. Read from disk each time, never cached, for the
    reason above. ``engineers()`` is the same without the scope."""
    found = {"Loam": platform_project()}
    for path in project_record_paths():
        try:
            project = load_project_record(path)
        except (OSError, ValueError, KeyError):
            continue   # a half-written record is check-drift's finding
        found[project.name] = project
    lane = app_lane(found)
    if lane is not None:
        found[lane.name] = lane
    return found


def engineers() -> dict[str, Project]:
    """The engineers, one row each: ``projects()`` without a scope of one
    of them. What Settings lists and what a refusal names."""
    return {n: p for n, p in projects().items() if not p.lane_of}


def display_name(project: "Project | None") -> str:
    """How a person reads whose job it is: `Loam (app)` for the app-only
    scope, the project's name otherwise."""
    if project is None:
        return ""
    lane_of = getattr(project, "lane_of", None)
    return f"{lane_of} ({APP_SCOPE})" if lane_of else project.name


def brief_target(name: str, scope: str = "",
                 continue_job: str = "") -> "tuple[Project | None, str | None]":
    """Resolve a brief's engineer and optional scope or return a refusal. Accept the legacy
    app project name and keep continuations in their original scope. Refuse unsupported
    scopes.
    """
    scope = (scope or "").strip().lower()
    if scope not in SCOPES:
        return None, (f"scope {scope!r} is not one the Loam engineer has: "
                      f"`app` (the app-only workflow: `{APP_SCOPE}/` and "
                      f"nothing else) or left out (the whole of Loam).")
    known = projects()
    project = known.get(name)
    if project is None:
        return None, None
    lane = app_lane(known)
    if scope == APP_SCOPE:
        if project.platform or project.lane_of:
            if lane is None:
                return None, ("scope `app`: this install's checkout has no "
                              f"`{APP_SCOPE}/`, so there is no app-only workflow "
                              "to run. Leave scope out.")
            return lane, None
        return None, (f"scope `app` is the Loam engineer's app-only workflow; "
                      f"{name} is an engineer of its own and has no scope. "
                      f"Leave it out.")
    if project.lane_of and scope == "all":
        return None, (f"{name} is the Loam engineer's app-only scope, and "
                      f"`scope: all` asks for the whole of Loam: brief `Loam` "
                      f"with scope left out for that.")
    if project.platform and continue_job and lane is not None \
            and scope != "all":
        try:
            if job_dir(lane, continue_job).is_dir():
                return lane, None
        except BriefError:
            pass
    return project, None


def resolve_project(key: str) -> Project | None:
    """By name, or by root directory -- the latter so an MCP server started
    before this function existed, which still calls the launcher with a
    path, keeps working until its session ends."""
    known = projects()
    if key in known:
        return known[key]
    try:
        root = Path(key).resolve()
    except OSError:
        return None
    for project in known.values():
        if project.root.resolve() == root:
            return project
    return None


# ---------------------------------------------------------------------------
# Who may brief which project.
#
# **The personas `engineer.briefers` names (/etc/loam/loam.toml) brief the
# platform engineer; project engineers are open to every persona.** The
# platform engineer holds full sudo and the runtime itself, so an install may
# have one persona carry that line to its owner; a project engineer writes
# one repo behind NoNewPrivileges and its own deploy key, which is a brief
# anyone may send. Absent, every persona may: a fresh install has one person
# and often one persona, and a list naming nobody there would leave the
# runtime with no one to brief it. The first install names one persona
# alone, the owner's rule of 2026-09-11 in chat; until 2026-11-14 that name was this module's constant.
#
# Enforced HERE rather than in the tool's description, because a description
# is a request. Until 2026-09-25 nothing compared the caller to the project:
# all seven personas carry `mcp__engineer__brief` unscoped, so the rule lived
# only in whether each persona remembered it. What the launcher already knew
# is everything the rule needs -- `LOAM_AGENT` says who is calling and
# `projects()` says which projects exist -- so the comparison is one function
# and no persona's files change.
#
# **The deploy lane is the exception, and it is the Move 10 default, not a
# loophole.** A project engineer's build reaches its container by
# `bin/deploy <app> up <commit>`, which is sudo, which is Loam's. Recorded
# default (Move 10, 2026-09-08): the platform engineer runs it on a persona's
# brief. With the rule above and no exception, a persona could not ask for a
# deploy of its own site without another persona in the middle -- which is
# what happened on 2026-09-16, when it needed the owner's sanction to ask. So a Loam brief
# whose title begins `Deploy <project>`, for a project a project engineer is
# provisioned for, is accepted from any persona. The shape is not invented:
# all five Loam briefs from other personas this box has ever run were titled
# `Deploy <its site> at <commit>`, from one persona, in September.
# ---------------------------------------------------------------------------

PLATFORM_BRIEFERS = lc.ENGINEER_BRIEFERS

# `Deploy <project>` and whatever follows (the five real ones read
# `Deploy <its site> at 90496b3`). The verb is matched
# case-insensitively because a persona writes a title as prose; the project
# name is matched against the registry EXACTLY, because that is a name the
# runtime chose and a near-miss is a refusal worth reading rather than a
# guess worth acting on.
DEPLOY_TITLE_RE = re.compile(r"^deploy\s+(\S+)", re.IGNORECASE)


def deploy_target(title: str) -> str | None:
    """The project a `Deploy <project>` title names, when a project engineer
    is provisioned for it. None for every other title, including a deploy of
    a name no engineer serves and a deploy of `Loam` itself."""
    match = DEPLOY_TITLE_RE.match((title or "").strip())
    if not match:
        return None
    project = projects().get(match.group(1))
    if project is None or project.platform:
        return None
    return project.name


def brief_refusal(project: "Project", briefed_by: str, title: str,
                  briefers: tuple[str, ...] | None = None) -> str | None:
    """Why this persona may not send this brief to this project, or None.

    One function, both doors: `accept` asks it with the caller's identity from
    `LOAM_AGENT`, and `preflight` asks it again with `briefed_by` read back out
    of the brief's own header, so a brief written by hand cannot take a path
    the tool refuses. A brief that names no briefer is refused too -- the rule
    is a list of who may, and an unnamed caller is not on it.
    """
    if not project.platform:
        return None                      # every project engineer is open
    briefers = PLATFORM_BRIEFERS if briefers is None else briefers
    who = (briefed_by or "").strip()
    if who and (not briefers or who.lower() in briefers):
        return None
    if deploy_target(title):
        return None

    deployable = sorted(p.name for p in projects().values() if not p.platform)
    if deployable:
        lane = (
            f"The one {project.name} brief any persona may send is a deploy of "
            f"a project engineer's build: a title beginning `Deploy <project>`, "
            f"where <project> is one of {', '.join(deployable)} — the platform "
            f"engineer runs `bin/deploy <project> up <commit>`, which is sudo, "
            f"which is why it is a {project.name} brief at all."
        )
    else:
        lane = (
            f"The one {project.name} brief any persona may send is a deploy of "
            f"a project engineer's build, and no project engineer is "
            f"provisioned, so there is none to ask for today."
        )
    named = f"{who!r}" if who else "nobody"
    if not briefers:
        return (
            f"Refused before starting: a brief to project {project.name} names "
            f"the persona sending it, and this one names nobody. This is not "
            f"queued — there is nothing to wait for. This brief's title is "
            f"{title.strip()!r}.")
    listed = (briefers[0] if len(briefers) == 1
              else ", ".join(briefers[:-1]) + " and " + briefers[-1])
    return (
        f"Refused before starting: project {project.name} is briefed by "
        f"{listed} and by nobody else, and this brief is from {named}. "
        f"{lc.OWNER_NAME}'s rule (`engineer.briefers` in {lc.CONFIG_FILE}): the "
        f"platform engineer holds sudo and the runtime itself, so "
        f"{'one persona briefs' if len(briefers) == 1 else 'only those personas brief'} "
        f"it; every project engineer is open to every persona. This is not "
        f"queued — there is nothing to wait for.\n"
        f"\n"
        f"{lane} This brief's title is {title.strip()!r}.\n"
        f"\n"
        + (f"Work on the app alone is open to every persona: the same brief "
           f"with `scope: app` changes `{APP_SCOPE}/` and nothing else, without "
           f"sudo.\n\n" if app_lane() is not None else "")
        + f"Anything else for {project.name} goes to "
        f"{briefers[0].capitalize()}, who asks {lc.OWNER_NAME} when it needs to."
    )


# ---------------------------------------------------------------------------
# Unattended lanes (2026-11-09).
#
# Every lane may brief: a wake, a cron and a one-off have what a conversation
# has, the engineer included (the owner, 2026-11-09: "lift the restrictions for
# the agents when the personas wake up"). Until then a table here,
# UNATTENDED_BRIEFERS, named the one cron allowed to brief (a persona's
# `infra-watch`, 2026-10-06) and refused the rest; its one-off
# `first-resize` woke on 11-08 without `headroom` and could do nothing. Until
# 2026-11-10 a brief from such a lane was held to a 90-minute clock
# (UNATTENDED_MAX_MINUTES) so the lane's own clock could outlast it; both
# clocks went that day, and the lane simply waits for its job.
# ---------------------------------------------------------------------------


def unattended(lane: str | None) -> bool:
    """Whether LOAM_WAKE names a lane nobody is present in.

    Unset is a conversation (the broker pops the variable on purpose), as is
    `conversation`; `engineer:<job>` is a job, which a conversation started.
    Every other value -- `reflection`, `cron:<name>`, the reviewer's
    `review:<run>` -- is a scheduled run with nobody in the room.
    """
    value = (lane or "").strip().lower()
    return bool(value) and value != "conversation" \
        and not value.startswith("engineer:")


def git_head(repo: Path) -> str | None:
    """The repo's HEAD, or None. Advisory: never fails a job."""
    import subprocess  # noqa: PLC0415
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def git_heads(project: "Project | None" = None) -> dict[str, str | None]:
    """The trees a job can move, before and after. The launcher's fact, not
    the engineer's claim -- a receipt that says "committed" and a repo whose
    HEAD did not move are two readings the persona can now compare without
    believing either one.

    The platform engineer's trees are the three it can reach. A project
    engineer's is its own checkout, and only that: the other three are not
    in its hands, and a row that cannot move is a row that teaches nothing.
    """
    if project is not None and not project.platform:
        return {project.name: git_head(project.root)}
    return {
        "agents": git_head(AGENTS),
        "vault": git_head(VAULT),
        "ai-labs": git_head(AI_LABS),
    }
