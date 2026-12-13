"""Work-only model sources and the work scope that lets them run.

Some model sources on a box are paid for by someone other than the owner:
on the install this was written for, every Houshcode token belongs to the
owner's employer, for the owner's work and nothing else (decided by the
owner, 2026-12-12). Loam calls such a source *work-only*: today that is
every unofficial source, the Houshcode backends OpenCode runs
(``lib/loam_opencode.py`` ``BACKENDS`` with ``unofficial``) and the second
source for Claude Code's models (``lib/loam_claude_alt.py``).

A work-only model runs only where the work is verified:

- **A thread marked work.** ``scope: work`` in its record, set by the owner
  and nobody else (an agent's settings call is refused). A thread with
  messages already in it becomes work only on an explicit confirmation,
  since every earlier message is then readable by a work-only model; a
  branch becomes work only when the thread it came from is work.
- **An engineer job briefed from such a thread** (``thread:`` in its
  brief, checked against the thread's own record, not the brief's word).

Everywhere else (a personal or unclassified thread, a chat with no thread,
a wake, a scheduled run, the reviewer, an agent's default) a work-only
model is refused in words or left out, never run. Nothing is migrated: a
pick saved before this existed stays on the record and is refused until the
owner changes it or marks the thread work.

In a work thread a member the owner did not set a model for runs on its
agent's *work model* (``work_model`` in agent.json) when that is one an
agent can run on and its source lists it now; else on the agent's usual
default, with the reason said.

An agent can run on a work-only source only through a supported transport.
OpenCode's Houshcode backends are ordinary API providers. The second
Claude Code source is not: its launcher rewrites the client's own request
metadata to get past the gateway's refusal of non-interactive runs, so in
chats it stays what it was, a chat's own pick in a thread's model menu, and
is never an agent's work model or anything a chat is given automatically.

**Engineer jobs are the exception** (the owner, 2026-12-13: «انجینیرها
مجازن سراغ هوش کد برن به صورت دیفالت. مگر اینکه من نهی کنم.» — engineers
may use Houshcode by default unless he forbids it). The budgeter
(lib/loam_budget.py) may run any engineer job on a Houshcode pool, Claude
included through the same launcher, unless the brief (`houshcode: no`) or
the engineer's setting (`houshcode: false`) forbids it; a work job looks
there first. Personal chats, wakes and crons are unchanged.

**The nightly reviewer** may run on a Houshcode model only when the owner
stored that pick for it by name (the owner, 2026-12-14: «Your nightly
reviewer must use the freeest smart enough model available (even
Houshcode)»). Automatic selection never picks an unofficial source.

This module reads Loam's catalogs and thread records; it starts nothing.
"""

from __future__ import annotations

import loam_claude_alt as claude_alt
import loam_opencode as opencode

WORK, PERSONAL = "work", "personal"
SCOPES = (WORK, PERSONAL)

# How the pickers name the group these models sit in.
SOURCE = opencode.HOOSHCODE_SOURCE

# The runtime each kind of work-only id runs on, in the pickers' words.
RUNTIME_WORDS = {"opencode": "runs on OpenCode",
                 "claude-code": "runs on Claude Code, this chat only"}


def _opencode_ids() -> frozenset[str]:
    """OpenCode provider ids of the unofficial backends."""
    return frozenset(b["opencode_id"] for b in opencode.BACKENDS if b.get("unofficial"))


def work_only(engine: str | None, model) -> str | None:
    """The source's name when ``model`` on ``engine`` spends a work-only
    source's tokens, else None. Judged by how the id is written, so it holds
    while the source is switched off or lists nothing."""
    if not isinstance(model, str) or "/" not in model:
        return None
    if engine == "opencode":
        prefix = model.split("/", 1)[0].strip()
        return SOURCE if prefix in _opencode_ids() else None
    if engine == "claude-code":
        return claude_alt.status()["source"] if claude_alt.names_ours(model) else None
    return None


def agent_capable(engine: str | None, model) -> bool:
    """Whether an agent may run on this work-only pick outside a chat's own
    model menu: OpenCode's backends, not the second Claude Code source."""
    return engine == "opencode" and work_only(engine, model) is not None


def scope_of(meta: dict | None) -> str | None:
    """``work``, ``personal`` or None (unclassified) as the record says."""
    value = (meta or {}).get("scope")
    return value if value in SCOPES else None


def verified_work(meta: dict | None) -> bool:
    """Whether a thread is work by its own record: marked work, and when it
    is a branch, branched from a thread that is work too (a branch's fresh
    session is handed the window it was branched from)."""
    if scope_of(meta) != WORK:
        return False
    source = (meta or {}).get("branched_from")
    if not source:
        return True
    import loam_threads as threads  # noqa: PLC0415
    try:
        parent, _, _ = threads.read(source)
    except Exception:  # noqa: BLE001 -- a gone source is not verified work
        return False
    return scope_of(parent) == WORK


def thread_is_work(thread_id: str | None) -> bool:
    """``verified_work`` for a thread named by id; False with no id or no
    such thread."""
    if not thread_id:
        return False
    import loam_threads as threads  # noqa: PLC0415
    try:
        meta, _, _ = threads.read(thread_id)
    except Exception:  # noqa: BLE001
        return False
    return verified_work(meta)


def refusal(engine: str | None, model, *, work: bool, where: str = "This thread") -> str | None:
    """Why a work-only pick may not run here, in one sentence; None when it
    may, or when the pick is not work-only."""
    source = work_only(engine, model)
    if source is None or work:
        return None
    return (f"{where} is not marked as work, so {model!r} is not used: "
            f"{source} models are for work only. Mark the thread as work in its "
            f"details, or pick another model for this member.")


def session_refusal(provider: str | None, model, thread_id: str | None) -> str | None:
    """The last gate before a process or a turn runs on ``model``: refused
    when it is work-only and the session is not bound to a verified work
    thread. A chat with no thread is unclassified."""
    if work_only(provider, model) is None:
        return None
    if thread_is_work(thread_id):
        return None
    where = "This thread" if thread_id else "A chat outside a thread"
    return refusal(provider, model, work=False, where=where)


def listed(engine: str, model: str) -> tuple[bool, str | None]:
    """Whether the source lists ``model`` right now, and why not. Read from
    the catalogs Loam already keeps, never from the source itself."""
    if engine == "opencode":
        state = opencode.login_state()
        ids = {m.get("id") for m in (state.get("models") or opencode.read_models() or [])}
        if model in ids:
            return True, None
        return False, f"{SOURCE} does not list {model} right now"
    if engine == "claude-code":
        return claude_alt.listed(model), claude_alt.refusal(model)
    return False, f"{engine} has no work-only models"


def work_model(card: dict | None) -> dict | None:
    """The agent's work model as stored: ``{"provider", "model"}``, or None
    when unset or not one an agent can run on."""
    raw = (card or {}).get("work_model")
    if isinstance(raw, str) and raw.strip():
        raw = {"provider": "opencode", "model": raw.strip()}
    if not isinstance(raw, dict):
        return None
    provider, model = raw.get("provider"), raw.get("model")
    if not (isinstance(provider, str) and isinstance(model, str)):
        return None
    return {"provider": provider, "model": model} if agent_capable(provider, model) else None


def work_choice(card: dict | None) -> dict:
    """What a work thread's member with no model of its own would run on:
    ``{"provider", "model", "available", "reason"}`` for the agent's work
    model, or ``{"provider": None, ...}`` when the agent has none."""
    pick = work_model(card)
    if pick is None:
        return {"provider": None, "model": None, "available": False,
                "reason": "no work model is set for this agent"}
    ok, why = listed(pick["provider"], pick["model"])
    return {**pick, "available": ok, "reason": None if ok else why}


def route(meta: dict, persona: str, choice: dict, card: dict | None) -> tuple[dict, str | None]:
    """A turn's ``{"provider", "model", "effort"}`` in a thread, and a note
    to say why when its work model was passed over.

    ``choice`` is the member's usual choice (``persona_defaults`` with the
    thread's own engine). The work model applies only in a verified work
    thread, to a member whose engine and model the thread does not set.
    """
    out = {"provider": choice.get("provider"), "model": choice.get("model"),
           "effort": choice.get("effort")}
    if not verified_work(meta):
        return out, None
    if (meta.get("engines") or {}).get(persona) or (meta.get("models") or {}).get(persona):
        return out, None
    work = work_choice(card)
    if work["provider"] is None:
        return out, None
    if not work["available"]:
        return out, (f"The work model {work['model']} was not used: "
                     f"{work['reason']}. This turn runs on the agent's default.")
    import loam_provider_defaults as providers  # noqa: PLC0415
    effort = choice.get("effort") if choice.get("provider") == work["provider"] else None
    if not providers.effort_fits(work["provider"], work["model"], effort):
        effort = None
    return {"provider": work["provider"], "model": work["model"], "effort": effort}, None


def mark_refusal(meta: dict, messages: list, scope, *, confirmed: bool) -> str | None:
    """Why a thread may not take ``scope`` now; None when it may."""
    if scope is not None and scope not in SCOPES:
        return "`scope` is work, personal or null"
    if scope != WORK or scope_of(meta) == WORK:
        return None
    source = meta.get("branched_from")
    if source:
        import loam_threads as threads  # noqa: PLC0415
        try:
            parent, _, _ = threads.read(source)
        except Exception:  # noqa: BLE001
            parent = None
        if scope_of(parent) != WORK:
            return ("This thread was branched from one that is not work, and its "
                    "agents are handed that thread's messages: mark the thread it "
                    "came from as work first, or start a new thread.")
    said = [m for m in messages if m.get("kind") != "system"]
    if (said or meta.get("imported_from")) and not confirmed:
        return (f"This thread already has {len(said)} message"
                f"{'' if len(said) == 1 else 's'}; marking it work lets work-only "
                f"models read all of them. Confirm to mark it work anyway.")
    return None
