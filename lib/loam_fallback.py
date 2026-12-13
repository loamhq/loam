"""When a model fails, the next best model answers, and one line says so.

The owner, 2026-12-14 02:51 Tehran: «Generally, when a model doesn't work for
any reason, automatically switch to the next best available model, but
report back to me in the right way.» Until then a thread turn whose model
failed was "said, never swapped": a mark on the turn and nothing else.

What this module decides, and nothing else (it starts no model):

- **Which model is next** (``pick``): the strongest other model of the same
  class that is up, from the budgeter's pools (lib/loam_budget.py) and their
  live meters. "Available" and "down" are inputs, so the per-model health
  check (lib/loam_claude_alt.py ``refused``, when it exists) and this
  module's own record of failures meet in one place (``down``).
- **The hard limits that hold while falling back:**
  a personal thread, a wake, a cron, the reviewer and any run outside a work
  thread never fall to a Houshcode model; a work thread looks at Houshcode's
  first and may use official ones; the second Claude Code source (Houshcode
  Claude) is never chosen automatically (lib/loam_work_scope.py); no paid
  key (OpenRouter or anything prepaid) is a candidate at all, since only the
  budgeter's subscription pools are; ChatGPT is the owner's own, so it comes
  last, and never at or past its reserve's ceiling (``codex.ceiling``, 70% of
  the five-hour window). A lighter class (Haiku, Flash, GLM) answers a
  heavier request only when nothing of its class is up.
- **The words** (``note``): one quiet line under the answer, "Haiku
  (Houshcode) refused this turn; answered on GPT-6.2-Sol (Houshcode).", with
  readable names and no ids. No card, no notification, except
  ``note_failure``'s one notification when the same model has failed three
  times in a day.
- **What failed lately** (``note_failure`` / ``note_ok``): kept in
  ``<state>/fallback/health.json``. A model that failed a moment ago is
  ``down`` for a short while (``DOWN_S``), so the next turn goes straight to
  the fallback and still says so; after that it is tried again.

It is on only on the real install (``lc.is_install_config()``), like the
budgeter; a test opts in with ``LOAM_FALLBACK=on``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import loam_config as lc

# Failure kinds, as lib/loam_thread_engine.py ``classify_turn_failure`` names
# them, plus ``not_listed`` (the source does not offer the model now) and
# ``down`` (known down before the turn ran).
MODEL_FAILURES = ("provider_refused", "signin", "limit", "not_listed",
                  "network_error", "provider_error")
# A failure of the account or the connection is the whole pool's, not the
# one model's: another model on the same meter and login fails the same way.
# So is an error nobody can name: the pool's other model is the same family
# more often than not ("opus" and "claude-opus-5-5"). Only a refusal or an
# unlisted model is the one model's, and the pool's next model may answer.
POOL_WIDE = ("signin", "limit", "network_error", "provider_error")

# How long a failure keeps a model down (seconds). A refusal comes and goes
# (Houshcode's 403, measured 2026-12-14), a limit until its reset when known.
DOWN_S = {"provider_refused": 10 * 60, "signin": 10 * 60, "not_listed": 10 * 60,
          "limit": 30 * 60, "network_error": 3 * 60, "provider_error": 5 * 60}
NOTIFY_AFTER = 3          # failures of one model in one day before one notification
KEEP_DAYS = 2

# The pools a fallback may use, strongest first within a class. The official
# Claude before Gemini; Houshcode's open models are a lighter class; ChatGPT
# last of all, whatever its meter says (the owner's reserve).
ORDER = ("houshcode-gpt", "claude", "antigravity", "houshcode-open", "codex")
NEVER = ("houshcode-claude",)   # the second Claude Code source: never automatic

# A light model, by its name: Haiku, Flash, Luna, Lite, Mini, Nano, GLM.
_LIGHT_RE = re.compile(r"haiku|flash|luna|lite\b|mini\b|nano\b|glm", re.I)

_lock = threading.Lock()


def on() -> bool:
    flag = os.environ.get("LOAM_FALLBACK", "").strip().lower()
    if flag in ("on", "1", "true", "yes"):
        return True
    if flag in ("off", "0", "false", "no"):
        return False
    return lc.is_install_config()


# --------------------------------------------------------------------------
# Names
# --------------------------------------------------------------------------

def _catalog_name(engine: str | None, model: str) -> str | None:
    try:
        if engine == "opencode":
            import loam_opencode as opencode  # noqa: PLC0415
            rows = opencode.read_models()
        elif engine == "codex":
            import loam_codex as codex  # noqa: PLC0415
            rows = codex.read_models()
        elif engine == "antigravity":
            import loam_antigravity as agy  # noqa: PLC0415
            rows = agy.read_models()
        elif engine == "claude-code":
            import loam_claude_alt as claude_alt  # noqa: PLC0415
            rows = claude_alt.models() if claude_alt.names_ours(model) else []
        else:
            rows = []
    except Exception:  # noqa: BLE001 - a name is never worth a failure
        return None
    for row in rows or []:
        if row.get("id") == model:
            name = row.get("name") or row.get("display_name") or row.get("label")
            return name if isinstance(name, str) and name.strip() else None
    return None


def name(engine: str | None, model: str | None) -> str:
    """A model as a person reads it: "Haiku (Houshcode)", "GPT-6.2-Sol
    (Houshcode)", "Claude Opus 5.5", "GPT-6.2-Sol (ChatGPT)". Never an id
    when a name can be made."""
    model = (model or "").strip()
    if not model:
        return {"claude-code": "Claude", "codex": "ChatGPT", "antigravity": "Gemini",
                "opencode": "OpenCode"}.get(engine or "", "the model")
    found = _catalog_name(engine, model)
    if found:
        # OpenCode's catalog writes "Houshcode · GLM-5.4": the source after.
        head, sep, tail = found.partition(" · ")
        if sep and tail:
            found = f"{tail} ({head})"
        if engine == "codex" and "(" not in found:
            found += " (ChatGPT)"
        return found
    bare = model.split("/", 1)[-1]
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)", bare)
    if m:
        return f"Claude {m.group(1).capitalize()} {m.group(2)}.{m.group(3)}"
    m = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-([a-z]+)-([a-z]+)", bare)
    if m:
        level = {"xhigh": "XHigh"}.get(m.group(3), m.group(3).capitalize())
        return f"Gemini {m.group(1)} {m.group(2).capitalize()} ({level})"
    if bare in ("opus", "sonnet", "haiku", "fable"):
        return bare.capitalize()
    if bare.startswith("gpt-"):
        words = "-".join(w.capitalize() if w.isalpha() else w for w in bare[4:].split("-"))
        return "GPT-" + words + (" (ChatGPT)" if engine == "codex" else
                                 " (Houshcode)" if model.startswith("hooshcode") else "")
    return bare


# --------------------------------------------------------------------------
# What failed lately
# --------------------------------------------------------------------------

def _path() -> Path:
    return Path(lc.STATE) / "fallback" / "health.json"


def _read() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".health", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except OSError:
        pass  # what could not be kept is learnt again


def _key(engine, model) -> str:
    return f"{engine or '?'}:{model or '?'}"


def _day(at: float) -> str:
    """The owner's calendar day of ``at``: "three times in a day" is his day."""
    try:
        from zoneinfo import ZoneInfo  # noqa: PLC0415
        zone = ZoneInfo(lc.TIMEZONE)
    except Exception:  # noqa: BLE001
        zone = timezone.utc
    return datetime.fromtimestamp(at, zone).strftime("%Y-%m-%d")


def note_failure(engine, model, kind: str, error: str | None = None, *,
                 used: tuple | None = None, persona: str | None = None,
                 thread: str | None = None, until: float | None = None,
                 now: float | None = None, notify=None) -> dict:
    """Keep that ``model`` on ``engine`` failed (``kind``), and when this is
    its ``NOTIFY_AFTER``th failure today, send one notification (once a day
    per model) naming it and what is used instead (``used``: ``(engine,
    model)``). Returns the model's row. Never raises."""
    at = time.time() if now is None else now
    try:
        with _lock:
            data = _read()
            cutoff = at - KEEP_DAYS * 86400
            row = data.get(_key(engine, model)) or {}
            fails = [f for f in row.get("fails") or [] if f.get("at", 0) >= cutoff]
            fails.append({"at": at, "kind": kind, "error": (error or "")[:300]})
            row.update(engine=engine, model=model, fails=fails[-50:], last_fail=at,
                       last_kind=kind, until=until)
            today = _day(at)
            count = sum(1 for f in fails if _day(f["at"]) == today)
            send = count >= NOTIFY_AFTER and row.get("notified") != today
            if send:
                row["notified"] = today
            data[_key(engine, model)] = row
            _write(data)
        try:
            import loam_claude_alt as claude_alt  # noqa: PLC0415
            outcome = getattr(claude_alt, "note_outcome", None)
            if outcome and claude_alt.names_ours(model):
                outcome(model, error or kind)
        except Exception:  # noqa: BLE001
            pass
        if send:
            text = (f"{name(engine, model)} has failed {count} times today "
                    f"({KIND_WORDS.get(kind, 'failed').format(what='').strip()} the last time)"
                    + (f"; Loam is answering on {name(*used)} instead." if used
                       else "; Loam answers on another model while it does."))
            (notify or _notify)(text, persona=persona, thread=thread)
        return {**row, "today": count}
    except Exception:  # noqa: BLE001 - a record never costs a turn
        return {}


def note_ok(engine, model, now: float | None = None) -> None:
    """``model`` answered: it is not down. Never raises."""
    at = time.time() if now is None else now
    try:
        with _lock:
            data = _read()
            row = data.get(_key(engine, model))
            if row is None:
                return  # never failed: nothing to clear
            row["last_ok"] = at
            data[_key(engine, model)] = row
            _write(data)
    except Exception:  # noqa: BLE001
        pass


def failed_lately(engine, model, now: float | None = None) -> dict | None:
    """The last failure of ``model`` when it still keeps it down: ``{"kind",
    "at", "error"}``; None when it answered since or the failure is old."""
    at = time.time() if now is None else now
    row = _read().get(_key(engine, model)) or {}
    last = row.get("last_fail")
    if not isinstance(last, (int, float)) or row.get("last_ok", 0) > last:
        return None
    kind = row.get("last_kind") or "provider_error"
    until = row.get("until")
    end = until if isinstance(until, (int, float)) and until > last \
        else last + DOWN_S.get(kind, 300)
    if at >= end:
        return None
    error = next((f.get("error") for f in reversed(row.get("fails") or [])), None)
    return {"kind": kind, "at": last, "error": error}


def down(engine, model, now: float | None = None) -> dict | None:
    """Why ``model`` should not be tried now, or None: the health check's
    verdict (lib/loam_claude_alt.py ``refused``, where that exists), a model
    its source does not list, or a failure of its own a moment ago."""
    if not model:
        return None
    try:
        import loam_claude_alt as claude_alt  # noqa: PLC0415
        if engine == "claude-code" and claude_alt.names_ours(model):
            refused = getattr(claude_alt, "refused", None)
            why = refused(model) if refused else None
            if why:
                return {"kind": "provider_refused", "at": None, "error": why}
            serves = getattr(claude_alt, "serves", None) or claude_alt.listed
            if claude_alt.status().get("configured") and not serves(model):
                return {"kind": "not_listed", "at": None,
                        "error": claude_alt.refusal(model) or "not listed"}
    except Exception:  # noqa: BLE001
        pass
    return failed_lately(engine, model, now)


# --------------------------------------------------------------------------
# The choice
# --------------------------------------------------------------------------

def light(model: str | None) -> bool:
    """A lighter class than Opus/Sonnet/GPT-6.2/Gemini high: by its name."""
    return bool(model and _LIGHT_RE.search(model))


def pool_of(engine: str | None, model: str | None) -> str | None:
    import loam_budget as budget  # noqa: PLC0415
    runtime = "claude" if engine == "claude-code" else engine
    return budget.pool_of(runtime, model)


def _meter_block(pool_id: str, meter: dict | None, reserves: dict, now: float) -> str | None:
    """Why a pool's meter keeps it out of a fallback, or None."""
    import loam_budget as budget  # noqa: PLC0415
    a = budget.assess(meter, now)
    for w in a["windows"]:
        if w["reset_since"]:
            continue
        if w["used"] >= budget.FULL:
            return f"{budget._short(w['name'])} full"
        if w["span"] <= budget.SHORT_WINDOW_S and w["used"] >= budget.NEAR_FULL:
            return f"{budget._short(w['name'])} near full"
    five = next((w for w in a["windows"] if w["name"] == "five_hour"
                 and not w["reset_since"]), None)
    reserve = reserves.get(pool_id)
    # A turn is small: the reserve's ceiling is the line, not its start
    # (the owner's 50/70 rule: ChatGPT only when nothing else is up, and
    # never past 70%).
    if reserve and five is not None and five["used"] >= reserve["ceiling"]:
        return f"owner reserve: 5h at {round(five['used'] * 100)}%"
    return None


def pick(engine: str | None, model: str | None, *, kind: str = "provider_error",
         work: bool = False, lane: str = "chat", exclude: tuple | list = (),
         available: dict | None = None, down_fn=None, meters: dict | None = None,
         reserves: dict | None = None, listed=None, now: float | None = None) -> dict:
    """The model to answer instead of ``model`` on ``engine``, which failed
    with ``kind``: ``{"engine", "model", "effort", "pool", "name", "why"}``,
    or ``{"engine": None, "why": ...}`` when nothing qualifies.

    ``work``: a verified work thread (Houshcode first, official allowed);
    otherwise no Houshcode model at all. ``lane`` is said in the reason only.
    ``exclude``: ``(engine, model)`` pairs already tried. ``available``
    (``{pool: (ok, why)}``), ``down_fn(engine, model)``, ``meters``,
    ``reserves`` and ``listed(pool, model)`` default to the box's own."""
    import loam_budget as budget  # noqa: PLC0415
    at = time.time() if now is None else now
    available = budget.available() if available is None else available
    down_fn = down if down_fn is None else down_fn
    meters = budget.read_meters() if meters is None else meters
    reserves = budget.settings() if reserves is None else reserves
    listed = budget._listed if listed is None else listed
    failed_pool = pool_of(engine, model)
    tried = {(e, m) for e, m in exclude} | {(engine, model)}
    want_light = light(model)
    rows, skipped = [], []
    for rank, pid in enumerate(ORDER):
        pool = budget.BY_ID.get(pid)
        if pool is None or pid in NEVER:
            continue
        if pool.houshcode and not work:
            continue  # never Houshcode outside a work thread: not even said
        if pid == failed_pool and kind in POOL_WIDE:
            skipped.append(f"{pool.name}: the same account")
            continue
        tier = "quick" if want_light else "standard"
        spec = pool.models.get(tier) or pool.models.get("quick")
        lower = tier not in pool.models
        if spec is None:
            continue
        cand_engine, cand_model, effort = pool.provider, spec[0], spec[1]
        if (cand_engine, cand_model) in tried:
            continue
        ok, why = available.get(pid, (False, "unknown"))
        if not ok:
            skipped.append(f"{pool.name}: {why or 'not connected'}")
            continue
        try:
            if not listed(pool, cand_model):
                skipped.append(f"{pool.name}: {cand_model} not listed")
                continue
        except Exception:  # noqa: BLE001
            continue
        gone = down_fn(cand_engine, cand_model)
        if gone:
            skipped.append(f"{pool.name}: down ({gone.get('kind')})")
            continue
        block = _meter_block(pid, meters.get(pid), reserves, at)
        if block:
            skipped.append(f"{pool.name}: {block}")
            continue
        rows.append({"rank": (pid == "codex", lower, not (work and pool.houshcode), rank),
                     "engine": cand_engine, "model": cand_model, "effort": effort,
                     "pool": pid})
    if not rows:
        why = "; ".join(skipped) or "no other model is connected"
        return {"engine": None, "model": None, "effort": None, "pool": None,
                "name": None, "why": f"no other model can answer now ({why})"}
    best = min(rows, key=lambda r: r["rank"])
    return {"engine": best["engine"], "model": best["model"], "effort": best["effort"],
            "pool": best["pool"], "name": name(best["engine"], best["model"]),
            "why": f"next best for {lane}" + (f" (passed over: {'; '.join(skipped)})"
                                              if skipped else "")}


# --------------------------------------------------------------------------
# What kind of failure a run's error text is (for lanes with no thread)
# --------------------------------------------------------------------------

# The thread engine classifies its own turns (``classify_turn_failure``);
# a wake, a cron, a delivery and the reviewer have only a run's error text.
_REFUSED_RE = re.compile(r"isn.t available for you|contact your administrator|"
                         r"not (?:available|permitted) for your (?:account|organi[sz]ation)", re.I)
_LIMIT_RE = re.compile(r"rate[_ ]?limit|usage[_ ]?limit|usagelimitexceeded|spend limit|"
                       r"out of usage|out of credits|hit your (?:usage |monthly spend )?limit|"
                       r"usage exceeded|insufficient_quota|credit balance|\bquota\b|"
                       r"resource_exhausted|exhausted your capacity|\b429\b", re.I)
_AUTH_RE = re.compile(r"authenticat|oauth|expired|unauthori[sz]ed|\b401\b|\b403\b|"
                      r"not logged in|log ?in again|sign ?in again|please run /login|"
                      r"credential|forbidden", re.I)
_UNLISTED_RE = re.compile(r"model[^.]{0,40}(?:not found|not supported|does not exist|"
                          r"isn.t (?:listed|offered|supported))|unknown model|"
                          r"not a model .{0,40}offers", re.I)
_NETWORK_RE = re.compile(r"ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|socket hang up|"
                         r"Cannot connect to API|connection (?:reset|refused|error)|"
                         r"network (?:error|is unreachable)|request timed out|\b50[234]\b|overloaded|\b529\b",
                         re.I)


def kind_of(text: str | None) -> str:
    """A run's error text as one of ``MODEL_FAILURES``."""
    raw = text or ""
    if _REFUSED_RE.search(raw):
        return "provider_refused"
    if _LIMIT_RE.search(raw):
        return "limit"
    if _AUTH_RE.search(raw):
        return "signin"
    if _UNLISTED_RE.search(raw):
        return "not_listed"
    if _NETWORK_RE.search(raw):
        return "network_error"
    return "provider_error"


# --------------------------------------------------------------------------
# The words
# --------------------------------------------------------------------------

KIND_WORDS = {
    "provider_refused": "refused {what}",
    "signin": "is signed out",
    "limit": "is out of usage",
    "not_listed": "is not offered right now",
    "network_error": "could not be reached",
    "provider_error": "failed {what}",
    "down": "is down",
    "work_only": "is for work only",
}


def note(failed: tuple, used: tuple, kind: str, *, what: str = "this turn",
         known: bool = False) -> str:
    """The one line: "Haiku (Houshcode) refused this turn; answered on
    GPT-6.2-Sol (Houshcode)." ``known``: the model was skipped because it was
    known down, not tried."""
    who = name(*failed)
    words = KIND_WORDS.get(kind, "failed {what}")
    if kind == "work_only":
        head = f"{who} is for work only and this thread is not marked work"
    elif known:
        head = {"provider_refused": f"{who} is refusing for now",
                "limit": f"{who} is out of usage for now",
                "signin": f"{who} is signed out",
                "not_listed": f"{who} is not offered right now"}.get(kind, f"{who} is down for now")
    else:
        head = f"{who} {words.format(what=what)}"
    verb = "answered" if what.endswith("turn") else "ran"
    return f"{head}; {verb} on {name(*used)}."


def _notify(text: str, persona: str | None = None, thread: str | None = None) -> None:
    try:
        import loam_offline  # noqa: PLC0415
        if loam_offline.offline():
            return
        import loam_notifications as notifications  # noqa: PLC0415
        by = persona
        if not by:
            import loam_attention  # noqa: PLC0415
            by = loam_attention.persona()
        if by:
            notifications.send(by=by, text=text, thread=thread)
    except Exception:  # noqa: BLE001 - a notification never costs a turn
        pass
