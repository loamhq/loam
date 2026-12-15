"""The model budgeter: which pool, and which model in it, for a piece of work.

The owner, 2026-12-13: «انتظار داشتم این انتخاب مدل رو از رو گوش من
برداری… کلاً این‌جوری نباشه که یه مدل رو تموم کنی، تموم شد، بری بعدی.»
That morning three engineer jobs went to Codex in parallel and emptied
ChatGPT's five-hour window in under an hour while Claude sat at 14%. The
meters existed; nothing read them before choosing. This reads them.

Houshcode's pools pace on every window its dashboard reports (2026-12-13):
Claude's seat has a five-hour session as well as the week, open models a
daily token window, and every pool per-minute and per-five-minute request
limits; Token use reads them all (``houshcode-account.json``).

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
   reserve, or a short window (one day or less) at ``NEAR_FULL`` (0.90) or
   more, so the next job does not start where the window is about to stop
   it. The owner's reserve: ChatGPT/Codex is not picked at five-hour ≥ ``codex.start``
   (0.50) nor when the work would plausibly push it past ``codex.ceiling``
   (0.70, with a ×1.25 margin on a large job's estimate, and never a
   large job whose 5h window does not reset before it likely ends), because
   the owner chats with it himself; official Claude likewise
   at ``claude.start`` / ``claude.ceiling`` (0.85 / 0.95), for claude.ai.
   A pool with ``REFUSAL_LIMIT`` refusals within ``REFUSAL_WINDOW_S`` of
   each other is also held out until ``pool-health.json`` records a passing
   probe after the latest refusal.
3. *Soft exclusions.* A hard job is not stacked on a pool already running
   one; work that would take a window past 100% is not started there; a pool
   whose request limits are busy (a fresh request window at ``RATE_BUSY`` or
   more) or that already runs as many jobs as its per-minute limit carries
   (``JOB_RPM`` each) is not given another. Request limits are a throttle on
   parallel work, never a quota: they do not pace and do not score. When
   nothing else is left, the best of these is taken with a warning.
4. *Pace.* Each window's slack is the share of it that has elapsed minus
   what is used, after this work's own estimated cost and half of what the
   jobs already running on it are still expected to spend. A pool is as good
   as its tightest window. Unused capacity close to its reset scores high
   (use it or lose it); a pool ahead of its pace scores low.
5. *Fresh before unknown.* A reading older than ``FRESH_S`` (or
   ``FRESH_DAILY_S`` when its shortest window is a day, ``FRESH_WEEKLY_S``
   for a pool with only a weekly window), or one whose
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

Stdlib only; ``choose`` and ``overview`` start no model. ``read_meters``,
``available``, ``running_jobs``, ``refusals`` and ``pool_health`` read files
and ask CLIs for their login state; every one of them may be replaced by a
test's fixture. ``refresh_health`` and ``probe_pool`` run lightweight checks
before launches or when explicitly asked (``loam budget --probe``).
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import tempfile
import threading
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
FRESH_DAILY_S = 3600
FULL = 0.98
# A window of a day or less this full takes no new job: the job would stop
# within its first minutes when the window does.
NEAR_FULL = 0.90
SHORT_WINDOW_S = 86400
# Pool-level refusal hold: 2+ refusals within an hour hold a pool out until
# a probe passes after the latest refusal.
REFUSAL_WINDOW_S = 3600
REFUSAL_LIMIT = 2
REFUSAL_LOOKBACK_S = 24 * 3600
PROBE_COOLDOWN_S = 10 * 60
PROBE_TIMEOUT_S = 45.0
POOL_HEALTH_FILE = "pool-health.json"
# Request limits (Houshcode's per-minute and per-five-minute): a fresh window
# at this share is busy, and one job is counted at this many requests a
# minute at its peak (2026-12-13: one engineer job on Houshcode Claude made
# 2-4 a minute, 12 in its busiest minute, from the dashboard's history).
RATE_BUSY = 0.80
JOB_RPM = 12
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
    # The seat's five-hour session, measured 2026-12-13 12:03-12:20Z: 40.6%
    # to 43.2% in 17 minutes with two engineer jobs on it (and whatever else
    # used the seat), so at most ~4.6% an hour per job.
    "houshcode-claude": {"small": {"five_hour": 0.02, "seven_day": 0.01},
                         "medium": {"five_hour": 0.05, "seven_day": 0.03},
                         "large": {"five_hour": 0.08, "seven_day": 0.05}},
    "houshcode-gpt": {"small": {"seven_day": 0.01}, "medium": {"seven_day": 0.03},
                      "large": {"seven_day": 0.05}},
    # A day is 20M units, the week 70M: a week's 1% is 3.5% of a day.
    "houshcode-open": {"small": {"day": 0.035, "seven_day": 0.01},
                       "medium": {"day": 0.10, "seven_day": 0.03},
                       "large": {"day": 0.17, "seven_day": 0.05}},
}
LEARN_AFTER = 3
LEARN_LAST = 10

# The owner's reserve is a promise, so a large job on his ChatGPT is judged
# with a margin: the estimate is a median, and a job can run past it (job
# 20261215-010219-524989c3 was estimated at 55% and took 68%). Margin =
# the worst of the last LEARN_LAST measured spends of that pool and size over
# the estimate once there are LEARN_AFTER of them, never below
# MARGIN_FLOOR. And such a job does not start unless the five-hour window
# resets before it likely ends: the median of the last measured durations
# once there are DURATION_AFTER, else DURATION_DEFAULT_S.
MARGIN_FLOOR = 1.25
MARGIN_POOLS = ("codex",)
MARGIN_SIZES = ("large",)
DURATION_AFTER = 2
DURATION_DEFAULT_S = 90 * 60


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
            pool = HOUSHCODE_POOL_IDS.get(row.get("pool"))
            if pool is None:
                continue
            out[pool] = _meter("token-use houshcode-account.json", hc.get("seen_at"),
                               _houshcode_windows(row))
            out[pool]["rate"] = _houshcode_rate(row)
    return out


HOUSHCODE_POOL_IDS = {"claude": "houshcode-claude", "codex": "houshcode-gpt",
                      "opensource": "houshcode-open"}
# Token use's window ids to the budgeter's names.
HOUSHCODE_WINDOW_NAMES = {"session": "five_hour", "hour": "hour", "day": "day",
                          "week": "seven_day", "month": "month"}


def _houshcode_windows(row: dict) -> list:
    """One Houshcode pool's quota windows from Token use's row: every window
    its dashboard reports (``windows``, since 2026-12-13), else the week alone
    from a reading made before then."""
    windows = []
    for w in row.get("windows") or []:
        if not isinstance(w, dict):
            continue
        name = HOUSHCODE_WINDOW_NAMES.get(w.get("id"))
        used, mins = w.get("used"), w.get("window_mins")
        if name is None or not isinstance(used, (int, float)) or isinstance(used, bool):
            continue
        windows.append({"name": name, "used": max(0.0, float(used)),
                        "resets_at": _epoch(w.get("resets_at")),
                        "span": float(mins) * 60 if isinstance(mins, (int, float)) and mins > 0
                        else float(WEEK)})
    if windows:
        return windows
    used, limit = row.get("units_used"), row.get("units_limit")
    if isinstance(used, (int, float)) and isinstance(limit, (int, float)) and limit > 0:
        return [{"name": "seven_day", "used": max(0.0, used / limit),
                 "resets_at": _epoch(row.get("resets_at")), "span": float(WEEK)}]
    return []


def _houshcode_rate(row: dict) -> list:
    """One Houshcode pool's request limits: ``[{name, used_n, limit,
    resets_at, span}]``."""
    out = []
    for r in row.get("rate") or []:
        if not isinstance(r, dict):
            continue
        limit, used, mins = r.get("limit"), r.get("used_n"), r.get("window_mins")
        if not isinstance(limit, (int, float)) or limit <= 0 or not isinstance(mins, (int, float)):
            continue
        out.append({"name": str(r.get("id") or f"per {mins} min"),
                    "used_n": int(used) if isinstance(used, (int, float)) else 0,
                    "limit": int(limit), "resets_at": _epoch(r.get("resets_at")),
                    "span": float(mins) * 60})
    return out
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


def margin(pool: str, size: str, observed: list[dict] | None = None) -> float:
    """What the estimate is multiplied by before it is held against the
    owner's ceiling: 1.0 except for a large job on ``MARGIN_POOLS``."""
    if pool not in MARGIN_POOLS or size not in MARGIN_SIZES:
        return 1.0
    rows = [r for r in (observed if observed is not None else _observations())
            if r.get("pool") == pool and r.get("size") == size]
    spent = [r["spent"]["five_hour"] for r in rows
             if isinstance((r.get("spent") or {}).get("five_hour"), (int, float))]
    base = estimate(pool, size, observed).get("five_hour") or 0
    if len(spent) >= LEARN_AFTER and base > 0:
        return round(max(MARGIN_FLOOR, max(spent[-LEARN_LAST:]) / base), 3)
    return MARGIN_FLOOR


def likely_duration(pool: str, size: str, observed: list[dict] | None = None) -> float:
    """Seconds one such job is likely to run: the median of the last measured
    durations once there are ``DURATION_AFTER``, else ``DURATION_DEFAULT_S``."""
    rows = [r for r in (observed if observed is not None else _observations())
            if r.get("pool") == pool and r.get("size") == size]
    secs = [r["seconds"] for r in rows
            if isinstance(r.get("seconds"), (int, float)) and r["seconds"] > 0]
    if len(secs) >= DURATION_AFTER:
        return float(statistics.median(secs[-LEARN_LAST:]))
    return float(DURATION_DEFAULT_S)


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
    # The two readings bracket the job: their gap is its length, give or take
    # the freshness of each.
    gap = (after.get("seen_at") or 0) - (before.get("seen_at") or 0)
    if gap > 0:
        row["seconds"] = round(gap)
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


def _unlisted_why(pool: Pool, model: str) -> str:
    """Why ``model`` is passed over as not listed: the gateway's refusal
    when that is what it is (lib/loam_claude_alt.py), else the plain words."""
    if pool.id == "houshcode-claude":
        try:
            import loam_claude_alt as claude_alt  # noqa: PLC0415
            why = claude_alt.refused(model)
            if why:
                return why
        except Exception:  # noqa: BLE001
            pass
    return f"{model} is not listed now"


_probe_lock = threading.Lock()
_REFUSAL_TAIL_BYTES = 512 * 1024


def _pool_health_path(store: Path | None = None) -> Path:
    return Path(store or STORE) / POOL_HEALTH_FILE


def _read_pool_health(store: Path | None = None) -> dict:
    return _load(_pool_health_path(store)) or {}


def record_probe(pool_id: str, ok: bool, detail: str | None = None,
                 now: float | None = None, store: Path | None = None) -> dict:
    """Record a pool probe outcome in ``STORE / "pool-health.json"`` atomically."""
    at = time.time() if now is None else float(now)
    path = _pool_health_path(store)
    with _probe_lock:
        data = _load(path) or {}
        row = dict(data.get(pool_id) or {}) if isinstance(data.get(pool_id), dict) else {}
        row["last_probe_at"] = at
        row["last_probe_ok"] = bool(ok)
        if ok:
            row["probe_ok_at"] = at
        if detail is not None:
            row["detail"] = str(detail)[:300]
        elif ok:
            row.pop("detail", None)
        data[pool_id] = row
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".pool-health", dir=path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, path)
        except OSError:
            pass
    return row


def _is_refusal_row(row: dict) -> bool:
    return (isinstance(row, dict)
            and row.get("ok") is not True
            and (row.get("stage") == "account_refused" or row.get("usage_limit") is True))


def _refusal_pool(row: dict) -> str | None:
    pool = row.get("budget_pool") or row.get("pool")
    if pool:
        return pool
    return pool_of(row.get("runtime"), row.get("resolved_model") or row.get("model"))


def _read_refusals(now: float | None = None, log_path: Path | None = None) -> list[dict]:
    """Read refusal entries from ``logs/engineer.jsonl`` within the lookback window."""
    at = time.time() if now is None else float(now)
    cutoff = at - REFUSAL_LOOKBACK_S
    path = Path(log_path or (lc.LOGS / "engineer.jsonl"))
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > _REFUSAL_TAIL_BYTES:
                fh.seek(size - _REFUSAL_TAIL_BYTES)
                fh.readline()
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not _is_refusal_row(row):
            continue
        ts = _epoch(row.get("finished") or row.get("ts") or row.get("at"))
        if ts is None or ts < cutoff or ts > at:
            continue
        out.append(row)
    return out


def _refusal_holds(refusals: list | None, pool_health: dict | None,
                   now: float) -> dict[str, dict]:
    """Return ``{pool_id: {"count", "last_at", "why"}}`` for every pool held out
    by repeated refusals with no passing probe recorded after."""
    if not refusals:
        return {}
    cutoff = now - REFUSAL_LOOKBACK_S
    by_pool: dict[str, list[float]] = {}
    for row in refusals:
        if not _is_refusal_row(row):
            continue
        pool_id = _refusal_pool(row)
        if not pool_id:
            continue
        ts = _epoch(row.get("finished") or row.get("ts") or row.get("at"))
        if ts is None or ts < cutoff or ts > now:
            continue
        by_pool.setdefault(pool_id, []).append(ts)

    holds: dict[str, dict] = {}
    health = pool_health if isinstance(pool_health, dict) else {}
    for pool_id, times in by_pool.items():
        times.sort()
        if len(times) < REFUSAL_LIMIT:
            continue
        prow = health.get(pool_id) if isinstance(health.get(pool_id), dict) else {}
        probe_ok_at = _epoch(prow.get("probe_ok_at"))
        trigger_idx = None
        for idx in range(REFUSAL_LIMIT - 1, len(times)):
            if probe_ok_at is not None and times[idx] <= probe_ok_at:
                continue
            if times[idx] - times[idx - REFUSAL_LIMIT + 1] <= REFUSAL_WINDOW_S:
                trigger_idx = idx
        if trigger_idx is None:
            continue
        anchor = times[trigger_idx]
        count = sum(1 for t in times if anchor - REFUSAL_WINDOW_S <= t <= anchor)
        last_at = times[-1]
        holds[pool_id] = {
            "count": count,
            "last_at": last_at,
            "why": f"refused {count}× in 1h (last {_iso(last_at)}); waiting for a passing probe",
        }
    return holds


def _inside_reserve(pool_id: str, meter: dict | None, reserves: dict, now: float) -> bool:
    reserve = reserves.get(pool_id)
    if not reserve or not meter:
        return False
    a = assess(meter, now)
    five = next((w for w in a["windows"] if w["name"] == "five_hour"), None)
    if five is None or five["reset_since"]:
        return False
    return five["used"] >= reserve["start"]


def _probe_claude_alt(model: str, *, now: float | None = None) -> tuple[str, str | None]:
    import loam_claude_alt as claude_alt  # noqa: PLC0415
    st = claude_alt.status()
    if not st.get("ready"):
        return "error", st.get("reason") or "launcher is not ready"
    alias = claude_alt.split(model)[1] if "/" in model else model
    state, detail = claude_alt.probe_model(alias)
    if state in ("ok", "refused", "busy"):
        claude_alt.record(alias, state, detail, now=now)
    return state, detail


def _probe_opencode(model: str) -> tuple[str, str | None]:
    import loam_opencode as opencode  # noqa: PLC0415
    prefix = model.split("/", 1)[0].lower() if "/" in model else ""
    if prefix not in ("hooshcode", "hooshcode-gpt", "houshcode", "houshcode-gpt"):
        return "error", f"refusing to probe non-Houshcode OpenCode model {model!r}"
    if not shutil.which(opencode.OPENCODE):
        return "error", "opencode is not installed"
    state = opencode.login_state()
    if prefix not in (state.get("opencode_providers") or []):
        return "error", state.get("reason") or f"{prefix} is not connected"
    try:
        with tempfile.TemporaryDirectory(prefix="loam-pool-probe-") as cwd:
            argv = [opencode.OPENCODE, "run", "--pure", "--format", "json",
                    "--dir", cwd, "--model", model, "Reply with just: ok"]
            oc_env = opencode.env(extra_config={"permission": "deny"})
            oc_env["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
            oc_env.pop("PWD", None)
            done = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                  timeout=PROBE_TIMEOUT_S, cwd=cwd, env=oc_env,
                                  stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"the probe did not run ({type(exc).__name__})"
    err_msg = None
    saw_text = False
    for raw in (done.stdout or "").splitlines():
        raw = raw.strip()
        if not raw or not raw.startswith("{"):
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if kind == "text":
            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            if isinstance(part.get("text"), str) and part["text"].strip():
                saw_text = True
        elif kind == "error":
            err = ev.get("error")
            if isinstance(err, dict):
                data = err.get("data") if isinstance(err.get("data"), dict) else {}
                err_msg = data.get("message") or err.get("message") or err.get("name")
            elif isinstance(err, str):
                err_msg = err
            err_msg = err_msg or "opencode error"
    if done.returncode == 0 and not err_msg and saw_text:
        return "ok", None
    detail = err_msg or (done.stderr or "").strip()[-300:] or f"exited {done.returncode}"
    return ("refused" if err_msg else "error"), str(detail)[:300]


def _probe_claude_official(model: str) -> tuple[str, str | None]:
    import loam_provider_defaults as defaults  # noqa: PLC0415
    ok, why = defaults.available("claude-code")
    if not ok:
        return "error", why or "not connected"
    try:
        with tempfile.TemporaryDirectory(prefix="loam-pool-probe-") as cwd:
            argv = [str(lc.CLAUDE_BIN), "-p", "Reply with just: ok", "--model", model,
                    "--output-format", "json", "--max-turns", "1", "--tools", "",
                    "--strict-mcp-config", "--no-session-persistence"]
            env = {**os.environ, "DISABLE_AUTOUPDATER": "1"}
            done = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                  timeout=PROBE_TIMEOUT_S, cwd=cwd, env=env,
                                  stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"the probe did not run ({type(exc).__name__})"
    line = next((ln for ln in reversed((done.stdout or "").splitlines())
                 if ln.startswith("{")), None)
    try:
        body = json.loads(line) if line else {}
    except ValueError:
        body = {}
    if body and not body.get("is_error") and done.returncode == 0:
        return "ok", None
    said = body.get("result") if isinstance(body.get("result"), str) else ""
    detail = said or (done.stderr or "").strip()[-300:] or f"exited {done.returncode}"
    return "error", str(detail)[:300]


def _probe_codex(model: str) -> tuple[str, str | None]:
    import loam_codex as codex  # noqa: PLC0415
    import loam_provider_defaults as defaults  # noqa: PLC0415
    ok, why = defaults.available("codex")
    if not ok:
        return "error", why or "not connected"
    try:
        with tempfile.TemporaryDirectory(prefix="loam-pool-probe-") as cwd:
            ans = Path(cwd) / "answer"
            argv = [codex.CODEX, "exec", "--skip-git-repo-check", "--ignore-user-config",
                    "--ephemeral", "--sandbox", "read-only", "--disable", "hooks",
                    "--disable", "shell_tool", "--disable", "unified_exec",
                    "--cd", cwd, "--output-last-message", str(ans), "-m", model, "-"]
            done = subprocess.run(argv, input="Reply with just: ok", capture_output=True,
                                  text=True, errors="replace", timeout=PROBE_TIMEOUT_S,
                                  cwd=cwd, env=codex.env())
            if done.returncode == 0 and ans.is_file() and ans.read_text(encoding="utf-8").strip():
                return "ok", None
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"the probe did not run ({type(exc).__name__})"
    detail = (done.stderr or done.stdout or "").strip()[-300:] or f"exited {done.returncode}"
    return "error", detail


def _probe_antigravity(model: str) -> tuple[str, str | None]:
    import loam_antigravity as agy  # noqa: PLC0415
    import loam_provider_defaults as defaults  # noqa: PLC0415
    ok, why = defaults.available("antigravity")
    if not ok:
        return "error", why or "not connected"
    denied = ["command(*)", "mcp(*)", "write_file(*)", "read_file(*)",
              "read_url(*)", "execute_url(*)"]
    try:
        with tempfile.TemporaryDirectory(prefix="loam-pool-probe-") as cwd:
            argv = [agy.AGY, "--print=Reply with just: ok", "--output-format", "json",
                    "--mode", "plan", "--sandbox",
                    "--settings", json.dumps({"permissions": {"deny": denied}}),
                    "--disable-slash-commands", "--model", model]
            done = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                  timeout=PROBE_TIMEOUT_S, cwd=cwd, env=agy.env(),
                                  stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", f"the probe did not run ({type(exc).__name__})"
    line = next((ln for ln in reversed((done.stdout or "").splitlines())
                 if ln.startswith("{")), None)
    try:
        body = json.loads(line) if line else {}
    except ValueError:
        body = {}
    if done.returncode == 0 and body.get("status") == "SUCCESS":
        return "ok", None
    detail = ((body.get("response") if isinstance(body.get("response"), str) else "")
              or (done.stderr or "").strip()[-300:] or f"exited {done.returncode}")
    return "error", str(detail)[:300]


def probe_pool(pool_id: str, *, now: float | None = None,
               store: Path | None = None, runner=None) -> dict:
    """Run one lightweight probe for ``pool_id``, record the outcome in
    ``STORE / "pool-health.json"``, and return ``{"pool", "ok", "state",
    "detail", "at"}``. Never spends paid keys."""
    at = time.time() if now is None else float(now)
    pool = BY_ID.get(pool_id)
    if pool is None:
        return {"pool": pool_id, "ok": False, "state": "error",
                "detail": f"unknown pool {pool_id!r}", "at": _iso(at)}
    if pool_id == "houshcode-claude":
        model = (pool.models.get("standard") or ("hooshcode/opus", None))[0]
    else:
        spec = pool.models.get("quick") or next(iter(pool.models.values()), None)
        model = spec[0] if spec else None
    if not model:
        return {"pool": pool_id, "ok": False, "state": "error",
                "detail": "pool has no model to probe", "at": _iso(at)}
    if runner is not None:
        state, detail = runner(pool_id, model)
    elif pool_id == "houshcode-claude":
        state, detail = _probe_claude_alt(model, now=at)
    elif pool.runtime == "opencode":
        state, detail = _probe_opencode(model)
    elif pool_id == "claude":
        state, detail = _probe_claude_official(model)
    elif pool_id == "codex":
        state, detail = _probe_codex(model)
    elif pool_id == "antigravity":
        state, detail = _probe_antigravity(model)
    else:
        state, detail = "error", f"no prober for {pool_id!r}"
    ok = state == "ok"
    rec_detail = (f"{model}: ok" if ok
                  else f"{model}: {state}" + (f" ({detail})" if detail else ""))
    record_probe(pool_id, ok, detail=rec_detail, now=at, store=store)
    return {"pool": pool_id, "ok": ok, "state": state, "detail": detail,
            "at": _iso(at)}


def refresh_health(houshcode: bool = True, *, now: float | None = None,
                   store: Path | None = None, refusals: list | None = None,
                   pool_health: dict | None = None, meters: dict | None = None,
                   reserves: dict | None = None, connected: dict | None = None,
                   runner=None) -> dict:
    """Refresh health before choosing for an engineer job.

    For ``houshcode-claude``, asks Houshcode's Claude gateway about the tier
    aliases when missing or stale, or forces a probe of ``opus`` when held out
    by repeated refusals and ``PROBE_COOLDOWN_S`` has elapsed; every probe
    verdict is recorded in ``pool-health.json``. Other held-out pools whose
    cooldown has elapsed are also probed when safe (never spending paid keys
    and never touching a pool inside its reserve). Never raises."""
    at = time.time() if now is None else float(now)
    try:
        refusals = _read_refusals(at) if refusals is None else refusals
        pool_health = _read_pool_health(store) if pool_health is None else pool_health
        holds = _refusal_holds(refusals, pool_health, at)
    except Exception:  # noqa: BLE001
        holds, pool_health = {}, {}

    out: dict = {}
    if houshcode:
        try:
            import loam_claude_alt as claude_alt  # noqa: PLC0415
            pool = BY_ID["houshcode-claude"]
            aliases = sorted({m[0] for m in pool.models.values() if m})

            def on_probe(alias: str, state: str, detail: str | None) -> None:
                rec_detail = (f"{alias}: ok" if state == "ok"
                              else f"{alias}: {state}" + (f" ({detail})" if detail else ""))
                record_probe("houshcode-claude", state == "ok",
                             detail=rec_detail, now=at, store=store)

            hc_hold = holds.get("houshcode-claude")
            if hc_hold:
                last_probe = _epoch((pool_health.get("houshcode-claude") or {}).get("last_probe_at"))
                last_event = max(hc_hold["last_at"], last_probe or 0.0)
                if at - last_event >= PROBE_COOLDOWN_S:
                    std_model = (pool.models.get("standard") or ("hooshcode/opus", None))[0]
                    std_alias = claude_alt.split(std_model)[1] if "/" in std_model else std_model
                    if runner is not None:
                        probe_pool("houshcode-claude", now=at, store=store, runner=runner)
                    else:
                        claude_alt.check([std_alias], force=True, now=at, on_probe=on_probe)
                out = {a: claude_alt.health(a, now=at) for a in aliases}
            else:
                out = claude_alt.check(aliases, now=at, on_probe=on_probe)
        except Exception:  # noqa: BLE001
            out = {}

    other_holds = [pid for pid in holds if pid != "houshcode-claude" and pid in BY_ID]
    if other_holds:
        try:
            connected = available() if connected is None else connected
            meters = read_meters() if meters is None else meters
            reserves = settings() if reserves is None else reserves
        except Exception:  # noqa: BLE001
            return out
        for pid in other_holds:
            try:
                pool = BY_ID[pid]
                if pool.houshcode and not houshcode:
                    continue
                if not connected.get(pid, (False, None))[0]:
                    continue
                if _inside_reserve(pid, meters.get(pid), reserves, at):
                    continue
                last_probe = _epoch((pool_health.get(pid) or {}).get("last_probe_at"))
                last_event = max(holds[pid]["last_at"], last_probe or 0.0)
                if at - last_event < PROBE_COOLDOWN_S:
                    continue
                probe_pool(pid, now=at, store=store, runner=runner)
            except Exception:  # noqa: BLE001
                continue
    return out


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


# Below FRESH_S: Houshcode Claude has a five-hour window now, so a reading
# older than FRESH_S no longer counts as fresh (Token use itself asks the
# dashboard at most every five minutes).
HOUSHCODE_STALE_S = 10 * 60


def refresh_houshcode(timeout: float = 20.0, path: Path | None = None) -> bool:
    """When Token use's Houshcode reading is older than ten minutes, ask the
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
    return {"five_hour": "5h", "seven_day": "week", "requests_per_minute": "req/min",
            "requests_per_5_minutes": "req/5min"}.get(name, name)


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
    limit = (FRESH_S if shortest <= FIVE_H else FRESH_DAILY_S if shortest <= 86400
             else FRESH_WEEKLY_S)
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


def _rate(meter: dict | None, now: float, running: int) -> dict:
    """A pool's request limits as a throttle: ``windows`` (each with
    ``used_n``, ``limit``, ``resets_at``, ``current``: it has not reset since
    the reading), ``max_parallel`` (jobs its per-minute limit carries at
    ``JOB_RPM`` each, None without one) and ``soft`` (why not to add a job)."""
    out = {"windows": [], "max_parallel": None, "soft": []}
    for r in (meter or {}).get("rate") or []:
        current = r.get("resets_at") is not None and r["resets_at"] > now
        out["windows"].append({"name": r["name"], "used_n": r["used_n"], "limit": r["limit"],
                               "resets_at": _iso(r.get("resets_at")), "current": current})
        if r["span"] <= 60 and r["limit"] > 0:
            out["max_parallel"] = max(1, int(r["limit"] // JOB_RPM))
        if current and r["used_n"] >= RATE_BUSY * r["limit"]:
            out["soft"].append(f"{_short(r['name'])} busy ({r['used_n']}/{r['limit']})")
    if out["max_parallel"] is not None and running >= out["max_parallel"]:
        out["soft"].append(f"{running} jobs already at its request limit "
                           f"({out['max_parallel']} at ~{JOB_RPM}/min each)")
    return out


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
           listed=None, refusals: list | None = None,
           pool_health: dict | None = None) -> dict:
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
    refusals = _read_refusals(now) if refusals is None else refusals
    pool_health = _read_pool_health() if pool_health is None else pool_health
    holds = _refusal_holds(refusals, pool_health, now)
    pin = PROVIDER_POOL.get(pin, pin) if pin else None
    houshcode_ok = houshcode and (lane == "engineer" or work)

    rows = []
    for pool in POOLS:
        a = assess(meters.get(pool.id), now)
        model = _model_for(pool, tier, overrides)
        stepped = None
        if model and pool.id == "houshcode-claude" and not listed(pool, model[0]):
            # The gateway refuses this tier's model (it refuses sonnet and
            # fable far more than opus): a stronger tier's model of the same
            # pool stands in when it answers. Never a weaker one.
            for up in TIERS[TIERS.index(tier) + 1:]:
                other = _model_for(pool, up, overrides)
                if other and other[0] != model[0] and listed(pool, other[0]):
                    stepped, model = f"{model[0]} -> {other[0]}", other
                    break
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
               "stepped_up": stepped,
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
            elif (not w["reset_since"] and w["span"] <= SHORT_WINDOW_S
                  and w["used"] >= NEAR_FULL):
                row["hard"].append(f"{_short(w['name'])} near full ({_pct(w['used'])}, "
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
                mine = cost.get("five_hour", 0)
                m = margin(pool.id, size, observed)
                after = five["used"] + inflight.get("five_hour", 0) + mine * m
                if after > reserve["ceiling"]:
                    why = (f"owner reserve: 5h {_pct(five['used'])} + this "
                           f"{size} job ≈ {_pct(five['used'] + mine)}")
                    if m != 1.0:
                        why += f" ×{m:g} = {_pct(after)}"
                    row["hard"].append(f"{why} > {_pct(reserve['ceiling'])}")
                elif m != 1.0:
                    span = likely_duration(pool.id, size, observed)
                    resets = five.get("resets_at")
                    if resets is None or resets > now + span:
                        row["hard"].append(
                            f"owner reserve: this {size} job runs ~{round(span / 60)} min "
                            f"and the 5h window (at {_pct(five['used'])}) does not reset "
                            f"before it ends ({_iso(resets) if resets else 'reset unknown'})")
        if model is None:
            row["hard"].insert(0, f"no {tier}-class model")
            if pool.id in holds:
                row["hard"].append(holds[pool.id]["why"])
        else:
            if not listed(pool, model[0]):
                row["hard"].insert(0, _unlisted_why(pool, model[0]))
            if pool.id in holds:
                row["hard"].insert(0, holds[pool.id]["why"])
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
        rate = _rate(meters.get(pool.id), now, len(here))
        row["rate"], row["max_parallel"] = rate["windows"], rate["max_parallel"]
        row["soft"].extend(rate["soft"])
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
    if chosen is not None and chosen.get("stepped_up"):
        warnings.append(f"{chosen['stepped_up'].split(' -> ')[0]} is refused by the "
                        f"gateway; its {tier} job runs on {chosen['model']}")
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
        if r.get("rate"):
            parts = [f"{_short(x['name'])} {x['used_n']}/{x['limit']}"
                     + ("" if x["current"] else " (reset since)") for x in r["rate"]]
            cap = (f"; up to {r['max_parallel']} job"
                   f"{'' if r['max_parallel'] == 1 else 's'} at once"
                   if r.get("max_parallel") else "")
            lines.append(f"{'':22} {'':28} {'rate':6} {', '.join(parts)}{cap}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# The overview: what Token use shows (2026-12-13)
# --------------------------------------------------------------------------

def _front(path: Path) -> dict:
    """A brief's frontmatter as plain strings (``title``, ``briefed_by``...)."""
    out: dict = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    if not lines or lines[0].strip() != "---":
        return out
    for line in lines[1:60]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep and key and not key.startswith(" "):
            out[key.strip()] = value.strip().strip('"')
    return out


def recent_jobs(limit: int = 5, roots: dict | None = None,
                now: float | None = None) -> list[dict]:
    """The last ``limit`` engineer jobs, newest first: ``job``, ``project``,
    ``title``, ``briefed_by``, ``pool``, ``name`` (the pool's), ``model``,
    ``tier``, ``reason`` (the budgeter's line, or how the pool was set before
    it was recorded), ``pinned``, ``warnings``, ``state`` (running,
    completed, failed, ended) and ``outcome`` (the launcher's word for how it
    ended). ``roots``: ``{project: jobs folder}``."""
    now = time.time() if now is None else now
    if roots is None:
        try:
            import loam_engineer as eng  # noqa: PLC0415
            roots = {name: p.jobs for name, p in eng.projects().items()}
        except Exception:  # noqa: BLE001 - no registry, no jobs
            roots = {}
    found = []
    seen_dirs = set()
    for project, root in roots.items():
        try:
            dirs = [d for d in Path(root).iterdir() if (d / "brief.md").is_file()]
        except OSError:
            continue
        for d in dirs:
            key = d.resolve()
            if key in seen_dirs:
                continue
            seen_dirs.add(key)
            found.append((d.name, project, d))
    found.sort(key=lambda t: t[0], reverse=True)
    out = []
    for name, project, d in found[:max(0, limit)]:
        front = _front(d / "brief.md")
        chosen = _load(d / "budget.json") or {}
        engine = _load(d / "engine.json") or {}
        result = _load(d / "result.json")
        try:
            runtime = (d / "runtime").read_text(encoding="utf-8").strip()
        except OSError:
            runtime = None
        pool = chosen.get("pool") or pool_of(runtime, engine.get("model"))
        if chosen.get("pool"):
            reason = chosen.get("reason") or ""
        elif chosen:
            reason = chosen.get("reason") or "the budgeter found no pool"
        else:
            reason = (f"no budgeter record: ran on {runtime or 'an unknown runtime'}"
                      f"{' with ' + engine['model'] if engine.get('model') else ''}")
        outcome = None
        if result is not None:
            state = "completed" if result.get("ok") else "failed"
            outcome = result.get("outcome")
        else:
            try:
                alive = now - (d / "heartbeat").stat().st_mtime < JOB_STALE_S
            except OSError:
                alive = False
            state = "running" if alive else "ended"
        out.append({"job": name, "project": project, "title": front.get("title") or name,
                    "briefed_by": front.get("briefed_by"), "pool": pool,
                    "name": BY_ID[pool].name if pool in BY_ID else (pool or "unknown"),
                    "model": chosen.get("model") or engine.get("model"),
                    "tier": chosen.get("tier") or engine.get("tier") or front.get("tier"),
                    "reason": reason, "pinned": bool(chosen.get("pinned")),
                    "warnings": chosen.get("warnings") or [], "state": state,
                    "outcome": outcome,
                    "at": chosen.get("at") or engine.get("at") or front.get("created")})
    return out


def overview(now: float | None = None, recent: int = 5, **inputs) -> dict:
    """What the budgeter would do now, for a page: ``picks`` (per tier: the
    pool, model and its one-line reason), ``pools`` (every pool's windows,
    each with ``used``, ``elapsed`` and ``resets_at``, its request limits,
    freshness, and why it is passed over at the standard tier), ``recent``
    (``recent_jobs``) and ``reserves``. Reads the meters as they are; it asks
    nobody for a new reading. ``inputs`` are ``choose``'s fixtures."""
    now = time.time() if now is None else now
    shared = {"meters": inputs.get("meters"), "running": inputs.get("running"),
              "connected": inputs.get("connected"), "reserves": inputs.get("reserves"),
              "observed": inputs.get("observed"),
              "refusals": inputs.get("refusals"),
              "pool_health": inputs.get("pool_health")}
    shared["meters"] = read_meters() if shared["meters"] is None else shared["meters"]
    shared["running"] = (running_jobs(now=now) if shared["running"] is None
                         else shared["running"])
    shared["connected"] = available() if shared["connected"] is None else shared["connected"]
    shared["reserves"] = settings() if shared["reserves"] is None else shared["reserves"]
    shared["observed"] = _observations() if shared["observed"] is None else shared["observed"]
    shared["refusals"] = _read_refusals(now) if shared["refusals"] is None else shared["refusals"]
    shared["pool_health"] = (_read_pool_health() if shared["pool_health"] is None
                             else shared["pool_health"])
    listed = inputs.get("listed")
    picks, decisions = {}, {}
    for tier in TIERS:
        d = choose(tier, now=now, listed=listed, **shared)
        decisions[tier] = d
        picks[tier] = {k: d.get(k) for k in ("pool", "model", "effort", "reason", "warnings",
                                             "size")}
        picks[tier]["name"] = BY_ID[d["pool"]].name if d.get("pool") else None
    pools = []
    for r in decisions["standard"]["pools"]:
        ok, why = shared["connected"].get(r["pool"], (False, None))
        pools.append({"pool": r["pool"], "name": r["name"], "connected": bool(ok),
                      "why_not_connected": None if ok else why, "fresh": r["fresh"],
                      "known": r["known"], "stale_why": r["stale_why"], "age_min": r["age_min"],
                      "running": r["running"], "max_parallel": r.get("max_parallel"),
                      "rate": r.get("rate") or [],
                      "windows": [{k: w[k] for k in ("name", "used", "elapsed", "pace",
                                                     "resets_at", "reset_since")}
                                  for w in r["windows"]],
                      "passed_over": r["hard"] + r["soft"]})
    return {"at": _iso(now), "picks": picks, "pools": pools,
            "recent": recent_jobs(recent, inputs.get("roots"), now=now),
            "reserves": shared["reserves"]}
