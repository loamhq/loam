"""The model budgeter: which pool, and which model in it, for a piece of work.

The owner, 2026-12-13: «انتظار داشتم این انتخاب مدل رو از رو گوش من
برداری… کلاً این‌جوری نباشه که یه مدل رو تموم کنی، تموم شد، بری بعدی.»
That morning three engineer jobs went to Codex in parallel and emptied
ChatGPT's five-hour window in under an hour while Claude sat at 14%. The
meters existed; nothing read them before choosing. This reads them.

**A pool** is one meter a run spends: official Claude Code (``claude``),
ChatGPT through Codex (``codex``), Gemini through Antigravity
(``antigravity``), and Houshcode's three account pools, Claude through the
second Claude Code source (``houshcode-claude``, lib/loam_claude_alt.py),
GPT and open models through OpenCode (``houshcode-gpt``,
``houshcode-open``).

**The rules, in order** (``choose``):

1. *Quality first.* The tier (quick, standard, hard) names a class of model.
   A pool that has no model of that class cannot take the work; the tier is
   never lowered to save quota.
2. *Hard exclusions.* A pool that is not connected, not allowed for this work
   (Houshcode outside an engineer job or a work thread, or forbidden by the
   brief or the project), full (a window at its limit), or inside the owner's
   reserve: ChatGPT/Codex is not picked at five-hour ≥ ``codex.start``
   (0.50) nor when the work would plausibly push it past ``codex.ceiling``
   (0.70), because the owner chats with it himself; official Claude likewise
   at ``claude.start`` / ``claude.ceiling`` (0.85 / 0.95), for claude.ai.
3. *Soft exclusions.* A hard job is not stacked on a pool already running
   one; work that would take a window past 100% is not started there. When
   nothing else is left, the best of these is taken with a warning.
4. *Pace.* Each window's slack is the share of it that has elapsed minus
   what is used, after this work's own estimated cost and half of what the
   jobs already running on it are still expected to spend. A pool is as good
   as its tightest window. Unused capacity close to its reset scores high
   (use it or lose it); a pool ahead of its pace scores low.
5. *Fresh before unknown.* A reading older than ``FRESH_S`` (or
   ``FRESH_WEEKLY_S`` for a pool with only a weekly window), or one whose
   window has reset since, is unknown, not empty: such pools rank after
   every pool with a fresh reading. A stale reading still excludes: within a
   window, use only goes up, so a stale 1.0 is still full.

Pins: a pool named by the brief, or a project row the owner set by hand,
is honoured as given; the decision then carries a warning for every rule it
breaks.

What a job costs (``estimate``) is a share of each window per pool and
size, seeded from measured jobs (2026-12-12/13: one standard Codex job
alone took 36% of a Plus five-hour window and 6% of the week) and replaced
by the median of the last observations once three clean ones exist
(``observe``, written by the launcher at a job's end).

Stdlib only, and nothing here starts a model. ``read_meters``,
``available`` and ``running_jobs`` read files and ask CLIs for their login
state; every one of them may be replaced by a test's fixture.
"""

from __future__ import annotations

import json
import os
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import loam_config as lc

TIERS = ("quick", "standard", "hard")
SIZES = ("small", "medium", "large")
DEFAULT_SIZE = {"quick": "small", "standard": "medium", "hard": "large"}

FRESH_S = 20 * 60
FRESH_WEEKLY_S = 3 * 3600
FULL = 0.98
# A Houshcode pool is the owner's employer's (lib/loam_work_scope.py). For
# work that is the employer's, it is the first place to spend.
WORK_BONUS = 0.10
# The engineer setting's provider, where one is stored but not pinned: a
# tie-breaker, never more.
PREFERRED_BONUS = 0.02

RESERVE_DEFAULTS = {"codex": {"start": 0.50, "ceiling": 0.70},
                    "claude": {"start": 0.85, "ceiling": 0.95}}

LANES = ("engineer", "chat", "subagent", "wake")

BROKER_DIR = lc.STATE / "broker"
STORE = lc.STATE / "budget"
HOUSHCODE_FILE = lc.PLUGINS / "_data" / "token-use" / "houshcode-account.json"


@dataclass(frozen=True)
class Pool:
    id: str
    name: str
    runtime: str                  # the engineer runtime that spends it
    provider: str                 # the page's provider id
    houshcode: bool = False
    # tier -> (model, effort); a tier missing here is a class this pool has
    # no model of.
    models: dict = field(default_factory=dict)


POOLS: tuple[Pool, ...] = (
    Pool("claude", "Claude (official)", "claude", "claude-code",
         models={"quick": ("claude-sonnet-5-5", None),
                 "standard": ("claude-opus-5-5", None),
                 "hard": ("claude-opus-5-5", None)}),
    Pool("codex", "ChatGPT (Codex)", "codex", "codex",
         models={"quick": ("gpt-6.2-sol", "medium"),
                 "standard": ("gpt-6.2-sol", "high"),
                 "hard": ("gpt-6.2-sol", "xhigh")}),
    Pool("antigravity", "Gemini (Antigravity)", "antigravity", "antigravity",
         models={"quick": ("gemini-4-hydrogen-medium", None),
                 "standard": ("gemini-4-hydrogen-high", None),
                 "hard": ("gemini-4-hydrogen-xhigh", None)}),
    Pool("houshcode-claude", "Houshcode · Claude", "claude", "claude-code",
         houshcode=True,
         models={"quick": ("hooshcode/sonnet", None),
                 "standard": ("hooshcode/opus", None),
                 "hard": ("hooshcode/opus", None)}),
    Pool("houshcode-gpt", "Houshcode · GPT", "opencode", "opencode",
         houshcode=True,
         models={"quick": ("hooshcode-gpt/gpt-6.2-sol", "medium"),
                 "standard": ("hooshcode-gpt/gpt-6.2-sol", "high"),
                 "hard": ("hooshcode-gpt/gpt-6.2-sol", "xhigh")}),
    # Open models: small, well-specified work only. Quality first.
    Pool("houshcode-open", "Houshcode · Open models", "opencode", "opencode",
         houshcode=True,
         models={"quick": ("hooshcode/glm-5.4", None)}),
)
BY_ID = {p.id: p for p in POOLS}
# What a brief's `provider:` names, to the pool it means.
PROVIDER_POOL = {"claude-code": "claude", "claude": "claude", "codex": "codex",
                 "antigravity": "antigravity", "houshcode": "houshcode-claude"}

# The share of each window one job takes, by pool and size, before anything
# was observed. Codex is measured (rollouts of jobs 20261212-201122-108b1cab
# and the three of 2026-12-13); the rest are judgement, replaced by
# observations as they come.
SEED_COSTS = {
    "codex": {"small": {"five_hour": 0.12, "seven_day": 0.02},
              "medium": {"five_hour": 0.36, "seven_day": 0.06},
              "large": {"five_hour": 0.55, "seven_day": 0.09}},
    "claude": {"small": {"five_hour": 0.04, "seven_day": 0.01},
               "medium": {"five_hour": 0.12, "seven_day": 0.03},
               "large": {"five_hour": 0.20, "seven_day": 0.05}},
    "antigravity": {"small": {"five_hour": 0.08, "seven_day": 0.02},
                    "medium": {"five_hour": 0.20, "seven_day": 0.04},
                    "large": {"five_hour": 0.35, "seven_day": 0.07}},
    "houshcode-claude": {"small": {"seven_day": 0.01}, "medium": {"seven_day": 0.03},
                         "large": {"seven_day": 0.05}},
    "houshcode-gpt": {"small": {"seven_day": 0.01}, "medium": {"seven_day": 0.03},
                      "large": {"seven_day": 0.05}},
    "houshcode-open": {"small": {"seven_day": 0.01}, "medium": {"seven_day": 0.03},
                       "large": {"seven_day": 0.05}},
}
LEARN_AFTER = 3
LEARN_LAST = 10


# --------------------------------------------------------------------------
# Readings
# --------------------------------------------------------------------------

def _epoch(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    return None


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _window(name: str, raw, default_s: int) -> dict | None:
    if not isinstance(raw, dict):
        return None
    used = raw.get("utilization")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return None
    mins = raw.get("window_mins")
    span = (float(mins) * 60 if isinstance(mins, (int, float)) and mins > 0
            else float(default_s))
    return {"name": name, "used": max(0.0, float(used)),
            "resets_at": _epoch(raw.get("resets_at_epoch") or raw.get("resets_at")),
            "span": span}


def _meter(source: str, seen_at, windows: list) -> dict:
    return {"source": source, "seen_at": _epoch(seen_at),
            "windows": [w for w in windows if w]}


FIVE_H, WEEK = 5 * 3600, 7 * 86400


def read_meters(broker_dir: Path | None = None,
                houshcode_file: Path | None = None) -> dict:
    """``{pool_id: meter}`` from the files the broker and Token use keep. A
    meter is ``{"source", "seen_at", "windows": [{name, used, resets_at,
    span}]}``; a pool with no file has none."""
    broker_dir = Path(broker_dir or BROKER_DIR)
    out: dict = {}
    claude = _load(broker_dir / "provider-usage.json")
    if claude:
        out["claude"] = _meter("provider-usage.json", claude.get("seen_at"), [
            _window("five_hour", claude.get("five_hour"), FIVE_H),
            _window("seven_day", claude.get("seven_day"), WEEK)])
    codex = _load(broker_dir / "codex-usage.json")
    if codex:
        out["codex"] = _meter("codex-usage.json", codex.get("seen_at"), [
            _window("five_hour", codex.get("five_hour"), FIVE_H),
            _window("seven_day", codex.get("seven_day"), WEEK)])
    agy = _load(broker_dir / "antigravity" / "usage.json")
    if agy:
        buckets = agy.get("buckets") if isinstance(agy.get("buckets"), dict) else {}
        windows = []
        for key, raw in sorted(buckets.items()):
            mins = (raw or {}).get("window_mins") if isinstance(raw, dict) else None
            name = ("five_hour" if mins and mins <= 300 else "seven_day")
            windows.append(_window(name, raw, FIVE_H if name == "five_hour" else WEEK))
        out["antigravity"] = _meter("antigravity/usage.json", agy.get("seen_at"), windows)
    hc = _load(Path(houshcode_file or HOUSHCODE_FILE))
    if hc:
        for row in hc.get("pools") or []:
            if not isinstance(row, dict):
                continue
            pool = {"claude": "houshcode-claude", "codex": "houshcode-gpt",
                    "opensource": "houshcode-open"}.get(row.get("pool"))
            used, limit = row.get("units_used"), row.get("units_limit")
            if pool is None:
                continue
            window = None
            if (isinstance(used, (int, float)) and isinstance(limit, (int, float))
                    and limit > 0):
                window = {"name": "seven_day", "used": max(0.0, used / limit),
                          "resets_at": _epoch(row.get("resets_at")), "span": float(WEEK)}
            out[pool] = _meter("token-use houshcode-account.json", hc.get("seen_at"),
                               [window])
    return out


def settings(path: Path | None = None) -> dict:
    """The owner's reserves, ``{"codex": {"start", "ceiling"}, "claude":
    {...}}``, from the host settings' ``budget`` key over the defaults."""
    if path is None:
        path = Path(os.environ.get("LOAM_HOST_SETTINGS")
                    or BROKER_DIR / "settings.json")
    data = _load(path) or {}
    stored = data.get("budget") if isinstance(data.get("budget"), dict) else {}
    out = {}
    for pool, defaults in RESERVE_DEFAULTS.items():
        row = stored.get(pool) if isinstance(stored.get(pool), dict) else {}
        out[pool] = {k: (float(row[k]) if isinstance(row.get(k), (int, float))
                         and not isinstance(row.get(k), bool) and 0 < row[k] <= 1
                         else v) for k, v in defaults.items()}
    return out


class BudgetError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def update_settings(patch) -> dict:
    """Change the owner's reserves: ``{"codex": {"start": 0.5, "ceiling":
    0.7}, "claude": {...}}``, each a share of the five-hour window in (0, 1],
    null to go back to the default. Returns the reserves now in force."""
    import loam_appearance  # noqa: PLC0415 - the host settings file's one lock
    if not isinstance(patch, dict):
        raise BudgetError("the body is an object")
    patch = {k: v for k, v in patch.items() if k != "by"}
    if not patch:
        raise BudgetError("name a reserve: codex or claude, with start and/or ceiling")
    for pool, row in patch.items():
        if pool not in RESERVE_DEFAULTS:
            raise BudgetError(f"there is no reserve for {pool!r}; there are codex "
                              f"and claude")
        if not isinstance(row, dict) or set(row) - {"start", "ceiling"}:
            raise BudgetError(f"`{pool}` is an object of start and/or ceiling")
        for key, value in row.items():
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, (int, float))
                                      or not 0 < value <= 1):
                raise BudgetError(f"`{pool}.{key}` is a share between 0 and 1 "
                                  f"(0.5 is half the five-hour window), or null")

    def change(current):
        data = dict(current) if isinstance(current, dict) else {}
        for pool, row in patch.items():
            mine = dict(data.get(pool) or {})
            for key, value in row.items():
                if value is None:
                    mine.pop(key, None)
                else:
                    mine[key] = float(value)
            merged = {**RESERVE_DEFAULTS[pool], **mine}
            if merged["start"] > merged["ceiling"]:
                raise BudgetError(f"`{pool}`: start ({merged['start']}) is above "
                                  f"ceiling ({merged['ceiling']})")
            if mine:
                data[pool] = mine
            else:
                data.pop(pool, None)
        return data or None

    try:
        loam_appearance.mutate("budget", change)
    except loam_appearance.AppearanceError as exc:
        raise BudgetError(str(exc), 500) from None
    return settings()


# --------------------------------------------------------------------------
# What a job costs
# --------------------------------------------------------------------------

def _observations(store: Path | None = None) -> list[dict]:
    path = Path(store or STORE) / "observed.jsonl"
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def estimate(pool: str, size: str, observed: list[dict] | None = None) -> dict:
    """``{window_name: share}`` one job of ``size`` takes of ``pool``: the
    median of the last ``LEARN_LAST`` clean observations once there are
    ``LEARN_AFTER``, else the seed."""
    seed = dict((SEED_COSTS.get(pool) or {}).get(size) or {})
    rows = [r for r in (observed if observed is not None else _observations())
            if r.get("pool") == pool and r.get("size") == size]
    for name in list(seed) or ["five_hour", "seven_day"]:
        spent = [r["spent"][name] for r in rows
                 if isinstance((r.get("spent") or {}).get(name), (int, float))]
        if len(spent) >= LEARN_AFTER:
            seed[name] = round(statistics.median(spent[-LEARN_LAST:]), 4)
    return seed


def observe(pool: str, size: str, before: dict | None, after: dict | None,
            job_id: str, clean: bool, store: Path | None = None) -> dict | None:
    """Record what one job spent, as the difference between its pool's meter
    at launch and after it ended. Only a clean measurement is kept: the job
    ran alone on its pool, both readings are fresh around it, and no window
    reset between them."""
    if not clean or not before or not after:
        return None
    spent = {}
    b_windows = {w["name"]: w for w in before.get("windows") or []}
    for w in after.get("windows") or []:
        b = b_windows.get(w["name"])
        if not b or b.get("resets_at") is None or w.get("resets_at") is None:
            continue
        if abs(b["resets_at"] - w["resets_at"]) > 120:
            continue           # it reset in between
        spent[w["name"]] = round(max(0.0, w["used"] - b["used"]), 4)
    if not spent:
        return None
    row = {"at": _iso(time.time()), "job": job_id, "pool": pool, "size": size,
           "spent": spent}
    path = Path(store or STORE) / "observed.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError:
        return None
    return row


# --------------------------------------------------------------------------
# What is running and what is connected
# --------------------------------------------------------------------------

def pool_of(runtime: str | None, model: str | None) -> str | None:
    """The pool a run spends, from its runtime and model id."""
    model = model or ""
    if runtime == "claude":
        return "houshcode-claude" if model.startswith("hooshcode/") else "claude"
    if runtime == "codex":
        return "codex"
    if runtime == "antigravity":
        return "antigravity"
    if runtime == "opencode":
        prefix = model.split("/", 1)[0].lower() if "/" in model else ""
        if prefix in ("hooshcode-gpt", "houshcode-gpt"):
            return "houshcode-gpt"
        if prefix in ("hooshcode", "houshcode"):
            return "houshcode-open"
        return "opencode"
    return None


JOB_STALE_S = 120


def running_jobs(roots: list[Path] | None = None, now: float | None = None,
                 skip: str | None = None) -> list[dict]:
    """``[{job, pool, tier, size}]`` for every engineer job running now: a
    heartbeat within two minutes and no verdict. ``skip`` leaves one job out
    (the one being decided for)."""
    now = time.time() if now is None else now
    if roots is None:
        try:
            import loam_engineer as eng  # noqa: PLC0415
            roots = [p.jobs for p in eng.projects().values()]
        except Exception:  # noqa: BLE001 - no registry, no jobs
            roots = []
    out = []
    for root in roots:
        try:
            dirs = list(Path(root).iterdir())
        except OSError:
            continue
        for d in dirs:
            if d.name == skip:
                continue
            try:
                if now - (d / "heartbeat").stat().st_mtime >= JOB_STALE_S:
                    continue
                if (d / "result.json").exists():
                    continue
            except OSError:
                continue
            chosen = _load(d / "budget.json") or {}
            engine = _load(d / "engine.json") or {}
            try:
                runtime = (d / "runtime").read_text(encoding="utf-8").strip()
            except OSError:
                runtime = None
            pool = chosen.get("pool") or pool_of(runtime, engine.get("model"))
            if not pool:
                continue
            tier = chosen.get("tier") or engine.get("tier") or "standard"
            out.append({"job": d.name, "pool": pool, "tier": tier,
                        "size": chosen.get("size") or DEFAULT_SIZE.get(tier, "medium")})
    return out


def _listed(pool: Pool, model: str) -> bool:
    """Whether the pool's catalog offers ``model`` right now."""
    try:
        if pool.id == "codex":
            import loam_codex as codex  # noqa: PLC0415
            rows = codex.read_models()
            return not rows or any(r.get("id") == model for r in rows)
        if pool.id == "antigravity":
            import loam_antigravity as agy  # noqa: PLC0415
            rows = agy.read_models()
            return not rows or any(r.get("id") == model for r in rows)
        if pool.runtime == "opencode":
            import loam_opencode as opencode  # noqa: PLC0415
            return any(r.get("id") == model for r in opencode.read_models())
        if pool.id == "houshcode-claude":
            import loam_claude_alt as claude_alt  # noqa: PLC0415
            return claude_alt.listed(model)
    except Exception:  # noqa: BLE001 - an unreadable catalog is not a yes
        return False
    return True


def available() -> dict:
    """``{pool_id: (connected, why_not)}`` on this box now."""
    out = {}
    try:
        import loam_provider_defaults as defaults  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {p.id: (False, f"providers unreadable ({exc})") for p in POOLS}
    for pool in POOLS:
        try:
            if pool.id == "houshcode-claude":
                import loam_claude_alt as claude_alt  # noqa: PLC0415
                st = claude_alt.status()
                ok = bool(st.get("ready")) and defaults.available("claude-code")[0]
                out[pool.id] = (ok, None if ok else (st.get("reason")
                                                     or "its launcher is not set up"))
            elif pool.runtime == "opencode":
                model = next(iter(pool.models.values()))[0]
                ok = _listed(pool, model)
                out[pool.id] = (ok, None if ok else "OpenCode does not list its models")
            else:
                ok, why = defaults.available(pool.provider)
                out[pool.id] = (bool(ok), why)
        except Exception as exc:  # noqa: BLE001
            out[pool.id] = (False, f"could not tell ({type(exc).__name__})")
    return out


HOUSHCODE_STALE_S = 30 * 60


def refresh_houshcode(timeout: float = 20.0, path: Path | None = None) -> bool:
    """When Token use's Houshcode reading is older than half an hour, ask the
    plugin's own read-only route (``GET /api/summary`` on its local port,
    which reads the account at most every five minutes) so the reading is
    current. Nothing happens when the plugin is not installed or running.
    Never raises."""
    path = Path(path or HOUSHCODE_FILE)
    try:
        if time.time() - path.stat().st_mtime < HOUSHCODE_STALE_S:
            return False
    except OSError:
        return False
    try:
        ports = json.loads((lc.STATE / "plugins" / "ports.json").read_text(encoding="utf-8"))
        port = int((ports.get("backend_ports") or {})["token-use"])
        import urllib.request  # noqa: PLC0415
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary",
                                    timeout=timeout) as resp:
            resp.read(1)
        return True
    except Exception:  # noqa: BLE001 - a plugin's meter is a bonus
        return False


def refresh(timeout: float = 20.0) -> bool:
    """Ask the broker to read every provider's usage now (``GET
    /v1/providers``, which reads each at most once a minute), and Token use
    for Houshcode's when its reading is old. True when the broker answered.
    Never raises."""
    refresh_houshcode(timeout)
    try:
        import loam_settings as settings_api  # noqa: PLC0415
        settings_api.call("GET", "/v1/providers", timeout=int(timeout))
        return True
    except Exception:  # noqa: BLE001 - a launch never waits on the broker
        return False


# --------------------------------------------------------------------------
# The decision
# --------------------------------------------------------------------------

def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pct(x: float | None) -> str:
    return "?" if x is None else f"{round(x * 100)}%"


def _short(name: str) -> str:
    return {"five_hour": "5h", "seven_day": "week"}.get(name, name)


def assess(meter: dict | None, now: float) -> dict:
    """One pool's reading, judged: ``fresh`` (bool), ``age_s``, and each
    window with ``elapsed`` (0..1 of it gone) and ``reset_since`` (it has
    reset after the reading, so what is used now is not known)."""
    if not meter or not meter.get("windows"):
        return {"known": False, "fresh": False, "age_s": None, "windows": [],
                "why": "no reading"}
    seen = meter.get("seen_at")
    age = None if seen is None else max(0.0, now - seen)
    shortest = min(w["span"] for w in meter["windows"])
    limit = FRESH_S if shortest <= FIVE_H else FRESH_WEEKLY_S
    windows, reset_since = [], False
    for w in meter["windows"]:
        reset = w.get("resets_at")
        row = dict(w)
        if reset is None:
            row.update(elapsed=None, reset_since=False)
        elif reset <= now:
            row.update(elapsed=None, reset_since=True)
            reset_since = True
        else:
            row.update(elapsed=min(1.0, max(0.0, 1 - (reset - now) / w["span"])),
                       reset_since=False)
        windows.append(row)
    fresh = age is not None and age <= limit and not reset_since
    why = None
    if not fresh:
        why = ("a window reset since its reading" if reset_since
               else f"its reading is {int(age // 60)} min old" if age is not None
               else "its reading has no time")
    return {"known": True, "fresh": fresh, "age_s": age, "windows": windows, "why": why}


def _model_for(pool: Pool, tier: str, overrides: dict | None) -> tuple | None:
    own = ((overrides or {}).get(pool.id) or {}).get(tier)
    if own:
        return own if isinstance(own, tuple) else (own, None)
    return pool.models.get(tier)


def choose(tier: str | None, *, work: bool = False, size: str | None = None,
           lane: str = "engineer", houshcode: bool = True,
           pin: str | None = None, exclude: tuple | list = (),
           prefer: str | None = None, overrides: dict | None = None,
           now: float | None = None, meters: dict | None = None,
           running: list | None = None, connected: dict | None = None,
           reserves: dict | None = None, observed: list | None = None,
           listed=None) -> dict:
    """The pool and model for one piece of work, and why, as a dict:
    ``pool``, ``runtime``, ``provider``, ``model``, ``effort``, ``tier``,
    ``size``, ``reason`` (one line), ``pinned``, ``warnings`` and ``pools``
    (every pool as judged). ``pool`` is None when nothing can take it.

    ``lane``: ``engineer`` may spend Houshcode unless ``houshcode`` is False;
    any other lane only for ``work``. ``prefer`` is a stored, unpinned
    provider's pool: a tie-breaker. ``overrides``: ``{pool: {tier: model or
    (model, effort)}}`` the engineer's settings name for that pool."""
    tier = tier if tier in TIERS else "standard"
    size = size if size in SIZES else DEFAULT_SIZE[tier]
    now = time.time() if now is None else now
    meters = read_meters() if meters is None else meters
    running = running_jobs(now=now) if running is None else running
    connected = available() if connected is None else connected
    reserves = settings() if reserves is None else reserves
    observed = _observations() if observed is None else observed
    listed = _listed if listed is None else listed
    pin = PROVIDER_POOL.get(pin, pin) if pin else None
    houshcode_ok = houshcode and (lane == "engineer" or work)

    rows = []
    for pool in POOLS:
        a = assess(meters.get(pool.id), now)
        model = _model_for(pool, tier, overrides)
        cost = estimate(pool.id, size, observed)
        here = [j for j in running if j.get("pool") == pool.id]
        inflight: dict = {}
        for j in here:
            for name, share in estimate(pool.id, j.get("size") or "medium",
                                        observed).items():
                inflight[name] = inflight.get(name, 0.0) + share / 2
        row = {"pool": pool.id, "name": pool.name, "runtime": pool.runtime,
               "model": model[0] if model else None,
               "effort": model[1] if model else None,
               "fresh": a["fresh"], "known": a["known"], "stale_why": a["why"],
               "age_min": None if a["age_s"] is None else round(a["age_s"] / 60),
               "running": [j["job"] for j in here], "cost": cost,
               "windows": [], "hard": [], "soft": [], "score": None}
        tightest = None
        for w in a["windows"]:
            after = None if w["reset_since"] else w["used"] + inflight.get(w["name"], 0) \
                + cost.get(w["name"], 0)
            slack = (None if w["elapsed"] is None or after is None
                     else round(w["elapsed"] - after, 4))
            row["windows"].append({
                "name": w["name"], "used": round(w["used"], 4),
                "elapsed": None if w["elapsed"] is None else round(w["elapsed"], 4),
                "pace": (None if w["elapsed"] is None
                         else round(w["used"] - w["elapsed"], 4)),
                "after": None if after is None else round(after, 4),
                "slack": slack, "resets_at": _iso(w.get("resets_at")),
                "reset_since": w["reset_since"]})
            if slack is not None and (tightest is None or slack < tightest):
                tightest = slack
            # A stale reading is a lower bound within its window: still full.
            if not w["reset_since"] and w["used"] >= FULL:
                row["hard"].append(f"{_short(w['name'])} full ({_pct(w['used'])}, "
                                   f"resets {_iso(w.get('resets_at'))})")
            elif after is not None and after > 1.0:
                row["soft"].append(f"{_short(w['name'])} would pass 100% "
                                   f"({_pct(w['used'])} + {_pct(after - w['used'])})")
        five = next((w for w in a["windows"] if w["name"] == "five_hour"), None)
        reserve = reserves.get(pool.id)
        if reserve and five is not None and not five["reset_since"]:
            if five["used"] >= reserve["start"]:
                row["hard"].append(f"owner reserve: 5h at {_pct(five['used'])} ≥ "
                                   f"{_pct(reserve['start'])}")
            else:
                after = five["used"] + inflight.get("five_hour", 0) \
                    + cost.get("five_hour", 0)
                if after > reserve["ceiling"]:
                    row["hard"].append(
                        f"owner reserve: 5h {_pct(five['used'])} + this "
                        f"{size} job ≈ {_pct(after)} > {_pct(reserve['ceiling'])}")
        if model is None:
            row["hard"].insert(0, f"no {tier}-class model")
        elif not listed(pool, model[0]):
            row["hard"].insert(0, f"{model[0]} is not listed now")
        ok, why = connected.get(pool.id, (False, "unknown pool"))
        if not ok:
            row["hard"].insert(0, f"not connected ({why or 'no login'})")
        if pool.houshcode and not houshcode_ok:
            row["hard"].insert(0, "Houshcode is not for this work"
                               if lane != "engineer" else "Houshcode forbidden here")
        if pool.id in exclude:
            row["hard"].insert(0, "ran out on this job already")
        if tier == "hard" and any(j.get("tier") == "hard" for j in here):
            row["soft"].append("already running a hard job")
        if a["fresh"] and tightest is not None:
            score = tightest
            if work and pool.houshcode:
                score += WORK_BONUS
            if prefer and pool.id == prefer:
                score += PREFERRED_BONUS
            row["score"] = round(score, 4)
        rows.append(row)

    def rank(row):
        # fresh first, then by score, then the table's own order
        return (0 if row["score"] is not None else 1,
                -(row["score"] if row["score"] is not None else 0),
                0 if prefer and row["pool"] == prefer else 1,
                [p.id for p in POOLS].index(row["pool"]))

    warnings: list[str] = []
    chosen = None
    if pin:
        chosen = next((r for r in rows if r["pool"] == pin), None)
        if chosen is None:
            warnings.append(f"the pinned pool {pin!r} is not one this box knows")
        else:
            for why in chosen["hard"] + chosen["soft"]:
                warnings.append(f"pinned {chosen['name']} although {why}")
            if not chosen["model"]:
                chosen = None
    if chosen is None and not pin:
        clean = sorted((r for r in rows if not r["hard"] and not r["soft"]), key=rank)
        soft = sorted((r for r in rows if not r["hard"] and r["soft"]), key=rank)
        if clean:
            chosen = clean[0]
        elif soft:
            chosen = soft[0]
            warnings.append(f"no pool is clear; {chosen['name']} taken although "
                            + "; ".join(chosen["soft"]))
    decision = {"tier": tier, "size": size, "work": work, "lane": lane,
                "pinned": bool(pin), "warnings": warnings, "pools": rows,
                "at": _iso(now)}
    if chosen is None:
        why = "; ".join(f"{r['name']}: {(r['hard'] + r['soft'])[0]}" for r in rows)
        decision.update(pool=None, runtime=None, provider=None, model=None,
                        effort=None, reason=f"no pool can take a {tier} job now — {why}")
        return decision
    pool = BY_ID[chosen["pool"]]
    decision.update(pool=pool.id, runtime=pool.runtime, provider=pool.provider,
                    model=chosen["model"], effort=chosen["effort"],
                    reason=_reason(chosen, rows, tier, size, pin))
    return decision


def _brief_row(row: dict) -> str:
    parts = []
    for w in row["windows"]:
        if w["reset_since"]:
            parts.append(f"{_short(w['name'])} reset since read")
        elif w["elapsed"] is None:
            parts.append(f"{_short(w['name'])} {_pct(w['used'])}")
        else:
            parts.append(f"{_short(w['name'])} {_pct(w['used'])} at "
                         f"{_pct(w['elapsed'])} elapsed")
    text = ", ".join(parts) or "no reading"
    if row["known"] and not row["fresh"]:
        text += f" ({row['stale_why']})"
    return text


def _reason(chosen: dict, rows: list, tier: str, size: str, pin) -> str:
    """One line: what was chosen, its numbers, and why not the others."""
    head = (f"{chosen['name']} `{chosen['model']}`"
            + (f" ({chosen['effort']})" if chosen["effort"] else "")
            + f" for a {tier} job (~{size}): ")
    if pin:
        head += "pinned; "
    head += _brief_row(chosen)
    if chosen["score"] is not None:
        head += f", slack {chosen['score']:+.2f}"
    elif not pin:
        head += ", no fresh reading anywhere better"
    others = []
    for r in rows:
        if r is chosen:
            continue
        if r["hard"] or r["soft"]:
            first = (r["hard"] + r["soft"])[0]
            if first.startswith(("not connected", "no ", "Houshcode")):
                continue
            others.append(f"{r['name']}: {first}")
        elif r["score"] is not None:
            others.append(f"{r['name']}: slack {r['score']:+.2f}")
        else:
            others.append(f"{r['name']}: {r['stale_why'] or 'unknown'}")
    return head + (" — not " + "; ".join(others) if others else "")


def text(decision: dict) -> str:
    """The decision and every pool's pacing, for a person."""
    lines = [f"Choice: {decision['reason']}"]
    for w in decision.get("warnings") or []:
        lines.append(f"Warning: {w}")
    lines.append("")
    lines.append(f"{'pool':22} {'model':28} {'window':6} {'used':>5} {'elapsed':>8} "
                 f"{'after':>6} {'slack':>6}  resets / why")
    for r in decision["pools"]:
        why = "; ".join(r["hard"] + r["soft"])
        model = (r["model"] or "—") + (f" ({r['effort']})" if r["effort"] else "")
        if not r["windows"]:
            lines.append(f"{r['name']:22} {model:28} {'—':6} {'':>5} {'':>8} {'':>6} "
                         f"{'':>6}  {why or 'no reading'}")
        for i, w in enumerate(r["windows"]):
            tail = (w["resets_at"] or "")[5:16].replace("T", " ") + "Z"
            if i == 0:
                extra = [s for s in (why, None if r["fresh"] else r["stale_why"],
                                     f"running {', '.join(r['running'])}"
                                     if r["running"] else None) if s]
                tail += ("  " + "; ".join(extra)) if extra else ""
            lines.append(
                f"{(r['name'] if i == 0 else ''):22} {(model if i == 0 else ''):28} "
                f"{_short(w['name']):6} {_pct(w['used']):>5} "
                f"{_pct(w['elapsed']):>8} {_pct(w['after']):>6} "
                f"{('' if w['slack'] is None else format(w['slack'], '+.2f')):>6}  {tail}")
    return "\n".join(lines)
