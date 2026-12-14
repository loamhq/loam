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
import os
import re
import subprocess
import tempfile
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



# --------------------------------------------------------------------------
# Whether a model that is listed will actually answer (2026-12-14).
#
# The launcher lists four aliases whatever the gateway does with them, and
# the gateway sometimes answers a listed model with a 403 "Claude isn't
# available for you right now" (measured 2026-12-14: one alias, probed every
# twenty seconds, answered ok, 429, 403, 429 ... so it is the seat's
# state and not one model's entitlement), or with a 429 "You already have 6
# Claude Code sessions working at once", which is busy, not refused. A short
# real run of each alias is the only way to tell, and it costs a session
# slot for five minutes of the seat's six, so what it found is kept in a file
# every process reads (the broker for the pickers, a job's launcher for the
# budgeter), and a real turn or job that meets a refusal writes it there too.
# Nothing here ever blocks a launch: a launch is itself the best probe, and
# a refusal that expired stops being believed.
# --------------------------------------------------------------------------

HEALTH_FILE = "claude-alt-health.json"
OK_TTL_S = 30 * 60        # a model that answered is believed this long
REFUSED_TTL_S = 10 * 60   # a refusal is believed briefly: it comes and goes
BUSY_RETRY_S = 120        # after a "too many sessions" answer, wait before asking again
# Every run, refused ones too, holds one of the seat's six session slots for
# five minutes, and real chats and jobs need those slots: a check asks at
# most this many aliases at a time, and not again within PROBE_SPACING_S.
MAX_PROBES = 2
PROBE_SPACING_S = 60
CHECK_TIMEOUT_S = 75.0
CHECK_PROMPT = "Reply with just: ok"

# The gateway's own refusal as Claude Code relays it: not a login to renew.
REFUSED_RE = re.compile(r"isn.t available for you|contact your administrator|"
                        r"not (?:available|permitted) for your (?:account|organi[sz]ation)", re.I)
# "Server is temporarily limiting requests (not your usage limit) ... sessions
# working at once": a seat busy with its own sessions, which says nothing of a model.
BUSY_RE = re.compile(r"working at once|temporarily limiting requests", re.I)

_health_lock = threading.Lock()
_checking = threading.Lock()


def _health_path() -> Path:
    return Path(lc.STATE) / HEALTH_FILE


def _read_health() -> dict:
    try:
        data = json.loads(_health_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_health(data: dict) -> None:
    path = _health_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".claude-alt-health", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except OSError:
        pass  # a verdict that could not be kept is asked again


def verdict_of(text, status=None) -> str | None:
    """What an error text from a run says of the model: ``"refused"`` for the
    gateway's 403, ``"busy"`` for the seat's session cap, else None. The
    words decide, not the status alone: a 403 that says to sign in is a login."""
    if not isinstance(text, str) or not text:
        return None
    if REFUSED_RE.search(text):
        return "refused"
    if BUSY_RE.search(text):
        return "busy"
    return None


def refused_text(model, text, status=None) -> str | None:
    """The sentence a turn or job reports when ``model`` (one of the second
    source's ids) met the gateway's refusal in ``text``: "Houshcode refused
    hooshcode/haiku ...". None when it did not, or the model is not ours."""
    if not names_ours(model) or verdict_of(text, status) != "refused":
        return None
    return (f"{status_source()} refused {model}: its gateway answered 403 "
            f"\"Claude isn't available for you right now\". That is Houshcode's "
            f"to settle, not a sign-in to renew, and it comes and goes.")


def status_source() -> str:
    return status()["source"]


def record(model, state: str, detail: str | None = None, now: float | None = None) -> None:
    """Keep what a run of ``model`` found: ``ok``, ``refused`` or ``busy``.
    A busy seat says nothing of the model, so it only delays the next probe."""
    parts = split(model) if "/" in str(model) else (None, model)
    alias = parts[1] if parts else None
    if not alias or state not in ("ok", "refused", "busy"):
        return
    at = time.time() if now is None else now
    with _health_lock:
        data = _read_health()
        row = data.get(alias) if isinstance(data.get(alias), dict) else {}
        if state == "busy":
            row["busy_at"] = at
        else:
            row = {"state": state, "at": at, "detail": (detail or "")[:300]}
        data[alias] = row
        _write_health(data)


def note_outcome(model, error_text=None, status=None, now: float | None = None) -> str | None:
    """A real turn's or job's result, fed back: its error text when it failed
    (None when it worked). Returns the verdict it recorded, if any."""
    if not names_ours(model):
        return None
    if not error_text:
        record(model, "ok", now=now)
        return "ok"
    found = verdict_of(error_text, status)
    if found:
        record(model, found, error_text, now=now)
    return found


def health(model, now: float | None = None) -> dict:
    """What is known of ``model`` (an id or an alias): ``state`` is ``ok``,
    ``refused`` or ``unknown`` (never asked, or the answer is stale),
    ``at`` when, ``detail``, and ``fresh`` whether it is still believed."""
    parts = split(model) if "/" in str(model) else (None, model)
    alias = parts[1] if parts else None
    row = _read_health().get(alias) if alias else None
    row = row if isinstance(row, dict) else {}
    at = row.get("at") if isinstance(row.get("at"), (int, float)) else None
    state = row.get("state") if row.get("state") in ("ok", "refused") else None
    ttl = REFUSED_TTL_S if state == "refused" else OK_TTL_S
    now = time.time() if now is None else now
    fresh = bool(state and at is not None and now - at < ttl)
    return {"state": state if fresh else "unknown", "at": at, "fresh": fresh,
            "detail": row.get("detail") or None,
            "busy_at": row.get("busy_at") if isinstance(row.get("busy_at"), (int, float)) else None}


def refused(model, now: float | None = None) -> str | None:
    """Why ``model`` should not be chosen for a turn or a job right now: the
    gateway refused it a moment ago. Read from what is kept; never asks the
    gateway. None when it did not, or the id is not ours."""
    if not names_ours(model):
        return None
    found = health(model, now)
    if found["state"] != "refused":
        return None
    when = time.strftime("%H:%M UTC", time.gmtime(found["at"]))
    return (f"{status()['source']} refused {model} at {when} (403 \"Claude isn't "
            f"available for you right now\"); it is tried again in a few minutes")


def probe_model(alias: str) -> tuple[str, str | None]:
    """Run ``alias`` once through the launcher, as short as a run gets, and
    say what came of it: ``("ok" | "refused" | "busy" | "error", detail)``."""
    path = binary()
    if not path:
        return "error", "no launcher"
    argv = [path, "-p", CHECK_PROMPT, "--model", alias, "--output-format", "json",
            "--max-turns", "1"]
    try:
        with tempfile.TemporaryDirectory(prefix="loam-alt-check-") as cwd:
            done = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                  timeout=CHECK_TIMEOUT_S, cwd=cwd, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"the check did not run ({type(exc).__name__})"
    line = next((ln for ln in reversed(done.stdout.splitlines()) if ln.startswith("{")), None)
    try:
        body = json.loads(line) if line else {}
    except ValueError:
        body = {}
    said = body.get("result") if isinstance(body.get("result"), str) else ""
    if not said:
        said = (done.stderr or "").strip()[-300:]
    if body and not body.get("is_error"):
        return "ok", None
    found = verdict_of(said, body.get("api_error_status"))
    return (found or "error"), (said[:300] or f"exited {done.returncode}")


def _probed_lately(now: float | None = None) -> bool:
    at = _read_health().get("_probe_at")
    now = time.time() if now is None else now
    return isinstance(at, (int, float)) and 0 <= now - at < PROBE_SPACING_S


def _mark_probe(now: float | None = None) -> None:
    with _health_lock:
        data = _read_health()
        data["_probe_at"] = time.time() if now is None else now
        _write_health(data)


def check(models=None, *, force: bool = False, now: float | None = None,
          on_probe=None) -> dict:
    """Make sure what is known of each model is current: ask the gateway about
    every listed alias (or those named) whose answer is missing or has
    expired, one at a time, and stop when the seat says it is busy. At most
    one check runs at a time in a process. Returns ``{alias: health}``.
    Never raises."""
    out: dict = {}
    try:
        st = status()
        if not st["ready"]:
            return out
        wanted = [split(m)[1] if "/" in str(m) else m for m in models] if models \
            else [m["id"] for m in st["models"]]
        if not _checking.acquire(blocking=False):
            return {a: health(a, now) for a in wanted}
        try:
            asked = 0
            for alias in wanted:
                found = health(alias, now)
                stale = force or not found["fresh"]
                recent = found["busy_at"] is not None and \
                    (time.time() if now is None else now) - found["busy_at"] < BUSY_RETRY_S
                if stale and recent:
                    break  # the seat said it was full a moment ago, for every alias
                if stale:
                    if asked >= MAX_PROBES or (asked == 0 and _probed_lately(now)):
                        break
                    asked += 1
                    _mark_probe(now)
                    state, detail = probe_model(alias)
                    if state in ("ok", "refused", "busy"):
                        record(alias, state, detail, now=now)
                    if on_probe is not None:
                        try:
                            on_probe(alias, state, detail)
                        except Exception:  # noqa: BLE001
                            pass
                    if state == "busy":
                        break  # the seat is full; asking more adds to it
        finally:
            _checking.release()
        return {a: health(a, now) for a in wanted}
    except Exception:  # noqa: BLE001 - a health check never takes its caller down
        return out


def check_soon() -> None:
    """``check()`` in the background, for a caller that must not wait (the
    pickers' list). Cheap when nothing is stale."""
    try:
        st = status()
        if not st["ready"]:
            return
        if all(health(m["id"])["fresh"] or (health(m["id"])["busy_at"] or 0) > time.time() - BUSY_RETRY_S
               for m in st["models"]):
            return
        threading.Thread(target=check, daemon=True, name="claude-alt-check").start()
    except Exception:  # noqa: BLE001
        pass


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
        return refused(model)
    why = st["reason"] or ("its list is "
                           + ", ".join(f"{st['prefix']}/{m['id']}" for m in st["models"]))
    return (f"{model!r} is not a model {st['source']} offers right now: {why}")


def serves(model) -> bool:
    """Whether the second source's launcher lists ``model``: an id written
    under its prefix and in its list. An id with no prefix (answered without
    asking the launcher), one written under another's prefix, and the
    source's own while it serves nothing are not. This says whose launcher
    starts it, not whether the gateway will answer: that is ``listed``."""
    parts = split(model)
    if parts is None:
        return False
    return _serves(status(), parts)


def listed(model) -> bool:
    """Whether ``model`` can be chosen for a turn or a job now: served, and
    not refused by the gateway a moment ago (``refused``)."""
    return serves(model) and refused(model) is None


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
    if model and serves(model):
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
    check_soon()
    out = []
    for m in st["models"]:
        mid = f"{st['prefix']}/{m['id']}"
        row = {"id": mid, "name": f"{m['name']} ({tag})",
               "source": st["source"], "unofficial": True, "per_chat": True,
               "default": False}
        # A model the gateway refused a moment ago is still listed, marked,
        # with the reason: the pickers show it and do not offer it.
        why = refused(mid)
        if why:
            row["refused"] = why
        out.append(row)
    return out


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
