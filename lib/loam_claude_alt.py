"""Claude Code's models through a second source, chosen for one chat at a time.

The second source on this box is Houshcode, a third-party reseller. Its
Claude Code is a different binary with its own config folder, its own login
and its own transcripts, so a launch through it is a different launch: what
is true of one is not true of the other. A chat picks one of its models by an
id written ``<prefix>/<alias>`` (``hooshcode/opus``). Every other launch
stays on the official sign-in -- a wake, the reviewer, and a persona's
default, none of which take one of these ids -- except an engineer job the
budgeter puts on Houshcode's Claude pool (lib/loam_budget.py, 2026-12-13):
bin/engineer-job starts it through ``launch`` like a chat. The launcher
never registers a device; it reuses the one login the seat has.

The binary that starts those launches is named by ``bin.claude_alt`` in
loam.toml. Unset, nothing here does anything at all. Set, it is asked
``--loam-status`` for what it can serve right now. The answer is one JSON
line with no secret in it, it costs one short process, and it is kept for
half a minute. It is asked only when an id shaped like a second source's
comes by, or when a chat's transcripts are looked for, so a box that never
names one never asks.

Measured against Houshcode's bundle 2.1.332 on 2026-12-12: the CLI reports
what it ran on in the official vocabulary (``claude-opus-5-5``), so the
events, the cost estimates and the drift checks read it as they always have.

This module reads loam_config and nothing else of Loam's, so loam_broker and
everything under it can import it.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

import loam_config as lc

# What the launcher is asked, and how long its answer and its patience last.
STATUS_FLAG = "--loam-status"
STATUS_TTL_S = 30.0
PROBE_TIMEOUT_S = 5.0

# What the launcher calls itself when it says nothing better.
SOURCE_DEFAULT = "Houshcode"
PREFIX_DEFAULT = "hooshcode"

_PREFIX = re.compile(r"([a-z0-9][a-z0-9_-]{0,31})/([a-z0-9][a-z0-9._-]{0,63})\Z")
_PREFIX_OK = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}\Z")
_ALIAS_OK = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")

# Said as a 409 to whoever asks a process to resume a chat whose earlier
# turns another source holds. The thread engine takes it as "start fresh".
HELD = ("This chat's earlier turns ran through {other}, in a config folder "
        "the CLI starting now does not read. It continues from its summary "
        "and what is still in its window; the earlier turns stay in the "
        "record.")
OFFICIAL = "the official Claude Code sign-in"

_lock = threading.Lock()
_status: dict[str, tuple[float, dict]] = {}


def _forget() -> None:
    """Drop what the launchers last said, so the next question is asked again."""
    with _lock:
        _status.clear()


def binary() -> str | None:
    """The launcher's path when loam.toml names one, else None: no second source."""
    path = getattr(lc, "CLAUDE_ALT_BIN", None)
    return str(path) if path else None


def split(model) -> tuple[str, str] | None:
    """``(prefix, alias)`` for an id written ``<prefix>/<alias>``, else None.

    As written, never folded or stripped: an id is what its source answers to.
    """
    if not isinstance(model, str):
        return None
    found = _PREFIX.fullmatch(model)
    return (found[1], found[2]) if found else None


def _source_name(value) -> str | None:
    """The name a source is shown under. Its launcher may still say the
    earlier spelling with the qualifier ("Hooshcode (unofficial)"); the
    owner, 2026-12-12, wants Houshcode, written so, and no qualifier."""
    name = _text(value, 80)
    if name and re.match(r"(?i)ho[ou]shcode\b", name):
        return "Houshcode"
    return name


def _text(value, limit: int) -> str | None:
    """A short plain string out of a launcher's answer, or None."""
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value[:limit] if value else None


def _folder(raw: dict) -> str | None:
    """The config folder a launcher's answer names, when it is an absolute
    path; else None."""
    folder = raw.get("config_dir")
    return folder if isinstance(folder, str) and folder.startswith("/") else None


def _off(path: str | None, reason: str | None = None,
         raw: dict | None = None) -> dict:
    """The status of a source that serves nothing right now, and why. What
    its answer says of itself that holds whatever it serves is kept -- the
    name it goes by, the prefix of its ids, the folder it keeps -- since a
    chat on its models is still on one while none is served."""
    raw = raw or {}
    prefix = raw.get("prefix")
    return {"configured": bool(path), "ready": False, "reason": reason,
            "source": _source_name(raw.get("source")) or SOURCE_DEFAULT,
            "prefix": (prefix if isinstance(prefix, str) and _PREFIX_OK.fullmatch(prefix)
                       else PREFIX_DEFAULT),
            "config_dir": _folder(raw), "launcher": path, "binary": None,
            "version": None, "models": []}


def _normalized(path: str, raw: dict) -> dict:
    """One launcher answer, brought to the shape every reader here trusts:
    only what a launch can use, each field of the kind and size it must be."""
    if not raw.get("ready"):
        return _off(path, _text(raw.get("reason"), 300) or "it says it is not ready",
                    raw)
    models, seen = [], set()
    for item in raw.get("models") or []:
        if not isinstance(item, dict):
            continue
        alias = item.get("id")
        if not isinstance(alias, str) or not _ALIAS_OK.fullmatch(alias) or alias in seen:
            continue
        seen.add(alias)
        models.append({"id": alias, "name": _text(item.get("name"), 40) or alias})
    if not models:
        return _off(path, "it lists no models", raw)
    prefix = raw.get("prefix")
    if not (isinstance(prefix, str) and _PREFIX_OK.fullmatch(prefix)):
        prefix = PREFIX_DEFAULT
    folder = _folder(raw)
    if folder is None:
        # Without its config folder nothing can say where a chat's transcripts
        # are, which is what tells a process it cannot resume one.
        return _off(path, "it names no config folder", raw)
    return {"configured": True, "ready": True, "reason": None,
            "source": _source_name(raw.get("source")) or SOURCE_DEFAULT,
            "prefix": prefix, "config_dir": folder, "launcher": path,
            "binary": _text(raw.get("binary"), 400),
            "version": _text(raw.get("version"), 40), "models": models}


def _probe(path: str) -> dict:
    """Ask the launcher once. Whatever it says, the answer is a status."""
    try:
        done = subprocess.run([path, STATUS_FLAG], capture_output=True, text=True,
                              errors="replace", timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return _off(path, f"its launcher did not answer ({type(exc).__name__})")
    line = next((ln for ln in reversed(done.stdout.splitlines())
                 if ln.startswith("{")), None)
    if done.returncode != 0 or line is None:
        return _off(path, f"its launcher exited {done.returncode} without a status line")
    try:
        # A line that starts with "{" is an object or not JSON at all.
        return _normalized(path, json.loads(line))
    except ValueError:
        return _off(path, "its launcher's status line is not JSON")


def status() -> dict:
    """What the second source serves right now: ``configured``, ``ready``,
    ``reason``, ``source``, ``prefix``, ``config_dir``, ``launcher``,
    ``binary``, ``version`` and ``models``. Asking costs one short process, so
    an answer is kept for ``STATUS_TTL_S``. Nothing here raises."""
    path = binary()
    if not path:
        return _off(None)
    now = time.monotonic()
    with _lock:
        hit = _status.get(path)
        if hit is None or now - hit[0] >= STATUS_TTL_S:
            hit = (now, _probe(path))
            _status[path] = hit
    # A copy: no reader can bend what the next one is told.
    return {**hit[1], "models": [dict(m) for m in hit[1]["models"]]}


def source_of(model) -> str | None:
    """The second source's name when ``model`` is written under its prefix,
    else None: the id is somebody else's to judge."""
    parts = split(model)
    if parts is None:
        return None
    st = status()
    return st["source"] if st["configured"] and parts[0] == st["prefix"] else None


def _serves(st: dict, parts: tuple[str, str]) -> bool:
    """Whether the source, as ``st`` says of it right now, serves the id
    ``parts`` names: ready, the id under its prefix and in its list. One
    predicate for every question of the kind, since a launch is decided on it."""
    return (st["ready"] and parts[0] == st["prefix"]
            and any(m["id"] == parts[1] for m in st["models"]))


def refusal(model) -> str | None:
    """Why no process can start on ``model`` right now, in one sentence; None
    when one can, and when the id is not the second source's."""
    parts = split(model)
    if parts is None:
        return None
    st = status()
    if not st["configured"] or parts[0] != st["prefix"]:
        return None
    if _serves(st, parts):
        return None
    why = st["reason"] or ("its list is "
                           + ", ".join(f"{st['prefix']}/{m['id']}" for m in st["models"]))
    return (f"{model!r} is not a model {st['source']} offers right now: {why}")


def listed(model) -> bool:
    """Whether the second source serves ``model`` right now: an id written
    under its prefix and in its list. An id with no prefix (answered without
    asking the launcher), one written under another's prefix, and the
    source's own while it serves nothing are not."""
    parts = split(model)
    if parts is None:
        return False
    return _serves(status(), parts)


def names_ours(model) -> bool:
    """Whether ``model`` is written as one of the second source's ids: under
    its prefix, as this box names it. Not a question of what the source
    serves: this says whose id it is while the source is switched off or not
    ready, where ``listed`` says False."""
    parts = split(model)
    return bool(parts) and parts[0] == status()["prefix"]


def unserved(model) -> str | None:
    """Why no process on this box can start on ``model``, asked just before
    one would; None when one can.

    A launch reads its model off a session's record, written when it was
    picked, and not off a request checked a moment ago: the source may have
    stopped serving since, or been switched off with the pick still on the
    record. The official CLI takes no id with a slash in it, so such an id is
    refused in words rather than left to the CLI's.
    """
    parts = split(model)
    if parts is None:
        return None
    if _serves(status(), parts):
        return None
    return refusal(model) or (
        f"{model!r} names a model of a second source this box does not have. "
        f"Pick another in this chat's model menu.")


def unprefixed(value: str) -> str:
    """``value`` as the CLI reports the model it ran on: a second source's
    alias without its prefix, and anything else as it is."""
    if not isinstance(value, str) or "/" not in value:
        return value
    parts = split(value)
    st = status()
    if parts and st["configured"] and parts[0] == st["prefix"]:
        return parts[1]
    return value


def launch(model, official: str) -> tuple[str, str | None]:
    """The CLI to start for ``model`` and the model name to hand it. A model
    the second source serves starts its launcher with the alias alone; every
    other starts the official binary exactly as before."""
    if model and listed(model):
        path = binary()
        if path:
            return path, split(model)[1]
    return official, model


def models() -> list[dict]:
    """What the providers row lists for the second source, in the shape of
    its other entries: nothing when the source serves nothing right now.

    ``per_chat`` marks what a thread's own model menu offers and a persona's
    default, the engineer's tiers and the reviewer's never do."""
    st = status()
    if not st["ready"]:
        return []
    # "Houshcode" names its models "Opus (Houshcode)".
    tag = st["source"].partition(" (")[0]
    return [{"id": f"{st['prefix']}/{m['id']}", "name": f"{m['name']} ({tag})",
             "source": st["source"], "unofficial": True, "per_chat": True,
             "default": False}
            for m in st["models"]]


def transcript_roots() -> tuple[Path, ...]:
    """Where the second source's sessions write their transcripts: the
    ``projects`` of its own config folder, from the moment its launcher is
    named; nothing else. It does not depend on what the source serves right
    now: what its folder holds is still there when it stops serving, and a
    chat leaving it is told where its earlier turns are just the same."""
    st = status()
    folder = st["config_dir"]
    return (Path(folder) / "projects",) if st["configured"] and folder else ()


def _resume_id(argv: list[str]) -> str | None:
    """The session a command line resumes, or None when it starts fresh."""
    for index, item in enumerate(argv):
        if item == "--resume" and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith("--resume="):
            return item.partition("=")[2]
    return None


def history_elsewhere(argv: list[str], alt: bool) -> str | None:
    """Why the CLI in ``argv`` cannot read the chat it resumes, or None.

    A source's CLI resumes by session id and looks for the transcript in its
    own config folder. A chat that moves from one source to the other keeps
    its id, and the process would find no file where it looks. When the file
    is in the other source's folder, that is said here, once, as a sentence
    the caller raises; when neither has it the CLI is left to speak.
    ``alt`` says which of the two is starting.
    """
    session_id = _resume_id(argv)
    if not session_id:
        return None
    st = status()
    if not st["configured"] or not st["config_dir"]:
        # Without the second source's folder there is no "other" side to look in.
        return None
    official = lc.CLAUDE_HOME / "projects"
    second = Path(st["config_dir"]) / "projects"
    mine, theirs = (second, official) if alt else (official, second)
    try:
        if next(mine.glob(f"*/{session_id}.jsonl"), None) is not None:
            return None
        if next(theirs.glob(f"*/{session_id}.jsonl"), None) is None:
            return None
    except OSError:
        return None
    # The file is where the other source keeps its chats, so the earlier
    # turns ran through that one: the official sign-in when the second
    # source's CLI is starting, and the second source the other way round.
    return HELD.format(other=OFFICIAL if alt else st["source"])
