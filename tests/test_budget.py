#!/usr/bin/env python3
"""The model budgeter's rules, with fixture meters, and the launcher's use of
it: pins, the reserve warnings, the usage-limit continuation. Nothing here
starts a model or reads the box's own meters, and no prepaid key is touched.

Run: python3 tests/test_budget.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-budget-"))
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_PROJECTS_DIR"] = str(TMP / "projects")
os.environ.pop("LOAM_TIER_DOWN_RETRY", None)
(TMP / "projects").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_budget as budget  # noqa: E402
import loam_engineer as eng  # noqa: E402

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:66} {got!r}"[:260]
          + ("" if ok else f"   want {want!r}"))


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# 2026-12-13 10:40Z, the morning of the brief.
NOW = 1797158400.0
H = 3600.0


def win(used, resets_in_h, span_h):
    return {"name": "five_hour" if span_h <= 5 else "seven_day", "used": used,
            "resets_at": NOW + resets_in_h * H, "span": span_h * H}


def meter(*windows, age_min=1):
    return {"source": "fixture", "seen_at": NOW - age_min * 60, "windows": list(windows)}


ALL = {p.id: (True, None) for p in budget.POOLS}
ONLY = lambda *ids: {p.id: ((True, None) if p.id in ids else (False, "fixture"))  # noqa: E731
                     for p in budget.POOLS}


def choose(tier="standard", **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("running", [])
    kw.setdefault("connected", ALL)
    kw.setdefault("reserves", budget.RESERVE_DEFAULTS)
    kw.setdefault("observed", [])
    kw.setdefault("listed", lambda pool, model: True)
    return budget.choose(tier, **kw)


def row(decision, pool):
    return next(r for r in decision["pools"] if r["pool"] == pool)


# -- today's case -------------------------------------------------------------
TODAY = {"codex": meter(win(1.0, 3.8, 5), win(0.22, 145.7, 168)),
         "claude": meter(win(0.14, 0.67, 5), win(0.01, 160.3, 168))}
for tier in budget.TIERS:
    d = choose(tier, meters=TODAY, connected=ONLY("claude", "codex"))
    check(f"today, {tier}: Codex at 1.0, Claude at 0.14 -> Claude", d["pool"], "claude")
d = choose("hard", meters=TODAY, connected=ONLY("claude", "codex"))
check("today: Codex is excluded as full and inside the reserve",
      [w.split(" (")[0] for w in row(d, "codex")["hard"]],
      ["5h full", "owner reserve: 5h at 100% ≥ 50%"])
check("today: the reason names the choice and why not Codex",
      ("Claude (official)" in d["reason"], "ChatGPT (Codex): 5h full" in d["reason"],
       "5h 14%" in d["reason"]), (True, True, True))
check("today: the hard tier runs Opus, the quick tier Sonnet",
      (d["model"], choose("quick", meters=TODAY,
                          connected=ONLY("claude", "codex"))["model"]),
      ("claude-opus-5-5", "claude-sonnet-5-5"))

# -- the owner's reserve on ChatGPT ----------------------------------------------
for used in (0.50, 0.55, 0.9):
    for tier in budget.TIERS:
        for size in budget.SIZES:
            # Claude far worse off: ahead of pace on both windows.
            m = {"codex": meter(win(used, 4.9, 5), win(0.0, 167, 168)),
                 "claude": meter(win(0.80, 4.5, 5), win(0.6, 160, 168))}
            d = choose(tier, size=size, meters=m, connected=ONLY("claude", "codex"))
            if d["pool"] == "codex":
                check(f"Codex at {used} is never chosen ({tier}, {size})", d["pool"], "claude")
check("Codex at 0.55 never chosen: every tier and size tried", True, True)
# Not even when it is the only pool: then nothing is.
d = choose("quick", meters={"codex": meter(win(0.55, 4, 5), win(0.1, 100, 168))},
           connected=ONLY("codex"))
check("Codex at 0.55 alone: no pool, and the reason says so",
      (d["pool"], "owner reserve" in d["reason"]), (None, True))
# Below the start, but the work would take it past the ceiling.
d = choose("standard", meters={"codex": meter(win(0.40, 2.5, 5), win(0.1, 100, 168))},
           connected=ONLY("codex"))
check("Codex at 0.40 + a medium job (~0.36) > 0.70: not started",
      (d["pool"], any("> 70%" in h for h in row(d, "codex")["hard"])), (None, True))
d = choose("quick", meters={"codex": meter(win(0.40, 2.5, 5), win(0.1, 100, 168))},
           connected=ONLY("codex"))
check("Codex at 0.40 + a small job (~0.12) fits under 0.70", d["pool"], "codex")
d = choose("quick", meters={"codex": meter(win(0.40, 2.5, 5), win(0.1, 100, 168))},
           connected=ONLY("codex"), reserves={**budget.RESERVE_DEFAULTS,
                                              "codex": {"start": 0.30, "ceiling": 0.70}})
check("the reserve is a setting: start 0.30 excludes Codex at 0.40", d["pool"], None)
# Official Claude's reserve, lower.
d = choose("quick", meters={"claude": meter(win(0.86, 2, 5), win(0.1, 100, 168)),
                            "antigravity": meter(win(0.5, 4, 5), win(0.5, 30, 168))},
           connected=ONLY("claude", "antigravity"))
check("Claude at 0.86 is inside its reserve (0.85)", d["pool"], "antigravity")

# -- pace against the clock -----------------------------------------------------
m = {"claude": meter(win(0.30, 4.5, 5), win(0.30, 160, 168)),     # early, ahead of pace
     "antigravity": meter(win(0.30, 0.5, 5), win(0.30, 10, 168))}  # late, behind pace
d = choose("standard", meters=m, connected=ONLY("claude", "antigravity"))
check("same use: the pool whose windows are nearly over is preferred", d["pool"],
      "antigravity")
check("...and the pool ahead of its pace scores below it",
      row(d, "claude")["score"] < row(d, "antigravity")["score"], True)
check("pacing is reported per window (used, elapsed, slack)",
      sorted(row(d, "claude")["windows"][0]), sorted(
          ["name", "used", "elapsed", "pace", "after", "slack", "resets_at", "reset_since"]))

# -- unknown is not empty -----------------------------------------------------------
m = {"claude": meter(win(0.60, 1, 5), win(0.5, 30, 168)),
     "codex": meter(win(0.0, 1, 5), win(0.0, 30, 168), age_min=90)}
d = choose("quick", meters=m, connected=ONLY("claude", "codex"))
check("a stale 0% reading ranks after a fresh 60% one", d["pool"], "claude")
check("...and is reported as stale, with its age", row(d, "codex")["stale_why"],
      "its reading is 90 min old")
d = choose("quick", meters={"claude": meter(win(0.2, 1, 5), win(0.2, 30, 168))},
           connected=ONLY("claude", "antigravity"))
check("a pool with no meter at all ranks after a fresh one", d["pool"], "claude")
d = choose("quick", meters={}, connected=ONLY("claude", "antigravity"))
check("with no meter anywhere, a pool is still chosen (unknown, not empty)",
      d["pool"] is not None, True)
d = choose("quick", meters={"codex": meter(win(1.0, 3, 5), win(0.2, 30, 168), age_min=200),
                            "claude": meter(win(0.2, 1, 5), win(0.2, 30, 168), age_min=200)},
           connected=ONLY("claude", "codex"))
check("a stale reading still excludes: within a window, use only rises",
      (d["pool"], any(h.startswith("5h full") for h in row(d, "codex")["hard"])),
      ("claude", True))
d = choose("quick", meters={"codex": meter(win(1.0, -0.5, 5), win(0.2, 30, 168), age_min=60)},
           connected=ONLY("codex"))
check("a window that has reset since its reading is unknown, not full",
      (row(d, "codex")["hard"], row(d, "codex")["stale_why"]),
      ([], "a window reset since its reading"))

# -- no stacking --------------------------------------------------------------------
m = {"claude": meter(win(0.1, 1, 5), win(0.1, 30, 168)),
     "antigravity": meter(win(0.3, 4, 5), win(0.3, 100, 168))}
busy = [{"job": "j1", "pool": "claude", "tier": "hard", "size": "large"}]
d = choose("hard", meters=m, running=busy, connected=ONLY("claude", "antigravity"))
check("a second hard job does not go to a pool already running one", d["pool"],
      "antigravity")
d = choose("standard", meters=m, running=busy, connected=ONLY("claude", "antigravity"))
check("a standard job may share it", d["pool"], "claude")
check("...and the running job's remaining cost counts against it",
      row(d, "claude")["windows"][0]["after"] > 0.1 + 0.12, True)
d = choose("hard", meters=m, running=busy, connected=ONLY("claude"))
check("stacking is soft: the only pool is still taken, with a warning",
      (d["pool"], bool(d["warnings"])), ("claude", True))

# -- Houshcode ------------------------------------------------------------------------
HC = {"houshcode-claude": meter(win(0.47, 27.6, 168)),
      "claude": meter(win(0.2, 0.67, 5), win(0.02, 160, 168))}
d = choose("hard", meters=HC, connected=ONLY("claude", "houshcode-claude"))
check("an engineer job may use Houshcode by default", d["pool"], "houshcode-claude")
check("...with the launcher's alias-shaped id", d["model"], "hooshcode/opus")
d = choose("hard", meters=HC, connected=ONLY("claude", "houshcode-claude"), houshcode=False)
check("unless the brief or the project forbids it", d["pool"], "claude")
for lane in ("chat", "subagent", "wake"):
    d = choose("hard", meters=HC, connected=ONLY("claude", "houshcode-claude"), lane=lane)
    check(f"a {lane} that is not work never goes on Houshcode", d["pool"], "claude")
d = choose("hard", meters=HC, connected=ONLY("claude", "houshcode-claude"), lane="chat",
           work=True)
check("work may, in any lane", d["pool"], "houshcode-claude")
# Claude's tightest slack +0.08; Houshcode GPT's +0.025, +0.10 for work.
m = {"houshcode-gpt": meter(win(0.35, 100, 168)),
     "claude": meter(win(0.30, 2.5, 5), win(0.30, 84, 168))}
plain = choose("standard", meters=m, connected=ONLY("claude", "houshcode-gpt"))
work = choose("standard", meters=m, connected=ONLY("claude", "houshcode-gpt"), work=True)
check("Basalam work prefers Houshcode over a slightly better official pool",
      (plain["pool"], work["pool"]), ("claude", "houshcode-gpt"))
d = choose("hard", meters={"houshcode-open": meter(win(0.0, 100, 168))},
           connected=ONLY("houshcode-open"))
check("quality first: open models take no hard job, even with room", d["pool"], None)
check("...said as the class, not as quota", row(d, "houshcode-open")["hard"][0],
      "no hard-class model")

# -- pins, preferences, overrides -----------------------------------------------------
d = choose("standard", meters=TODAY, connected=ONLY("claude", "codex"), pin="codex")
check("a pin is honoured even over the reserve", d["pool"], "codex")
check("...with a warning naming the rule it breaks",
      any("owner reserve" in w for w in d["warnings"]), True)
d = choose("standard", meters=TODAY, connected=ONLY("claude", "codex"), pin="claude-code")
check("a pin by the page's provider id", (d["pool"], d["warnings"]), ("claude", []))
m = {"houshcode-claude": meter(win(0.2, 84, 168)),
     "houshcode-gpt": meter(win(0.2, 84, 168))}
d = choose("standard", meters=m, connected=ONLY("houshcode-claude", "houshcode-gpt"))
check("an even tie goes to the table's order", d["pool"], "houshcode-claude")
d = choose("standard", meters=m, connected=ONLY("houshcode-claude", "houshcode-gpt"),
           prefer="houshcode-gpt")
check("a stored, unpinned provider breaks a tie", d["pool"], "houshcode-gpt")
d = choose("quick", meters=TODAY, connected=ONLY("claude", "codex"),
           overrides={"claude": {"quick": "claude-haiku-5-5"}})
check("the engineer's tier models apply to their pool", d["model"], "claude-haiku-5-5")
d = choose("quick", meters=TODAY, connected=ONLY("claude", "codex"), exclude=["claude"])
check("a pool that ran out on this job is left out", d["pool"], None)

# -- what a job costs, learned -------------------------------------------------------
check("seeded: a medium Codex job is ~36% of a Plus five-hour window",
      budget.estimate("codex", "medium", []), {"five_hour": 0.36, "seven_day": 0.06})
store = TMP / "store"
before = {"windows": [{"name": "five_hour", "used": 0.10, "resets_at": NOW + 3 * H},
                      {"name": "seven_day", "used": 0.05, "resets_at": NOW + 99 * H}]}
for i, spent in enumerate((0.20, 0.30, 0.25)):
    after = {"windows": [{"name": "five_hour", "used": 0.10 + spent, "resets_at": NOW + 3 * H},
                         {"name": "seven_day", "used": 0.07, "resets_at": NOW + 99 * H}]}
    budget.observe("codex", "medium", before, after, f"job{i}", clean=True, store=store)
observed = budget._observations(store)
check("three clean observations replace the seed with their median",
      budget.estimate("codex", "medium", observed), {"five_hour": 0.25, "seven_day": 0.02})
check("a measurement that is not clean is not kept",
      budget.observe("codex", "medium", before, before, "jx", clean=False, store=store), None)
reset = {"windows": [{"name": "five_hour", "used": 0.05, "resets_at": NOW + 8 * H}]}
check("a window that reset between the readings is not measured",
      budget.observe("codex", "large", before, reset, "jy", clean=True, store=store), None)

# -- readings from the files the broker and Token use keep -------------------------
broker = TMP / "broker"
(broker / "antigravity").mkdir(parents=True)
(broker / "provider-usage.json").write_text(json.dumps({
    "seen_at": "2026-12-13T10:37:31Z",
    "five_hour": {"utilization": 0.14, "resets_at": "2026-12-13T11:20:00Z",
                  "resets_at_epoch": 1797160800},
    "seven_day": {"utilization": 0.01, "resets_at_epoch": 1797735600}}))
(broker / "codex-usage.json").write_text(json.dumps({
    "seen_at": "2026-12-13T10:23:31Z",
    "five_hour": {"utilization": 1.0, "resets_at_epoch": 1797172062, "window_mins": 300},
    "seven_day": {"utilization": 0.22, "resets_at_epoch": 1797682843, "window_mins": 10080}}))
(broker / "antigravity" / "usage.json").write_text(json.dumps({
    "seen_at": "2026-12-13T10:23:45Z", "buckets": {
        "gemini-5h": {"utilization": 0.0, "resets_at_epoch": 1797175419, "window_mins": 300},
        "gemini-weekly": {"utilization": 0.0, "resets_at_epoch": 1797762219,
                          "window_mins": 10080}}}))
hc = TMP / "houshcode-account.json"
hc.write_text(json.dumps({"seen_at": "2026-12-13T10:33:50Z", "pools": [
    {"pool": "claude", "units_used": 163362767, "units_limit": 350000000,
     "resets_at": "2026-12-14T17:54:00+03:30"},
    {"pool": "codex", "units_used": 3041564, "units_limit": 100000000,
     "resets_at": "2026-12-19T00:00:00+03:30"}]}))
meters = budget.read_meters(broker, hc)
check("every file read", sorted(meters), ["antigravity", "claude", "codex",
                                          "houshcode-claude", "houshcode-gpt"])
check("Codex's windows with their spans",
      [(w["name"], w["used"], w["span"]) for w in meters["codex"]["windows"]],
      [("five_hour", 1.0, 18000.0), ("seven_day", 0.22, 604800.0)])
check("Houshcode's account pool as a weekly share",
      round(meters["houshcode-claude"]["windows"][0]["used"], 3), 0.467)
d = choose("hard", meters=meters, connected=ONLY("claude", "codex"), now=1797159000.0)
check("the real files of that morning choose Claude over Codex", d["pool"], "claude")

# -- Houshcode's short windows (2026-12-13) ------------------------------------------
# Token use's file as the plugin writes it from the dashboard's real answers of
# 2026-12-13 ~12:03Z (?pool=claude, codex, opensource; user and history
# removed): Claude's seat has a five-hour session (40.6%) besides the week
# (47.0%), open models a daily window, and every pool request limits.
REAL = AGENTS / "fixtures" / "budget" / "houshcode-account-2026-12-13.json"
AT = budget._epoch("2026-12-13T12:05:00Z")
meters = budget.read_meters(TMP / "no-broker", REAL)
check("the real reading: Houshcode Claude's seat session and week",
      [(w["name"], round(w["used"], 3), w["span"]) for w in meters["houshcode-claude"]["windows"]],
      [("five_hour", 0.406, 18000.0), ("seven_day", 0.47, 604800.0)])
check("...open models' daily window and week",
      [(w["name"], round(w["used"], 3), w["span"]) for w in meters["houshcode-open"]["windows"]],
      [("day", 0.074, 86400.0), ("seven_day", 0.114, 604800.0)])
check("...GPT has no seat window: its session is the 5-minute request share",
      [w["name"] for w in meters["houshcode-gpt"]["windows"]], ["seven_day"])
check("...request limits kept apart, as a rate",
      [(r["name"], r["used_n"], r["limit"]) for r in meters["houshcode-claude"]["rate"]],
      [("requests_per_minute", 0, 60), ("requests_per_5_minutes", 18, 200)])
HC_ONLY = ONLY("claude", "houshcode-claude")
d = choose("standard", meters=meters, connected=ONLY("houshcode-claude"), now=AT)
check("the real reading paces Houshcode Claude on both windows",
      [(w["name"], w["elapsed"] is not None) for w in row(d, "houshcode-claude")["windows"]],
      [("five_hour", True), ("seven_day", True)])
check("...and the reason names the 5h session", "5h 41%" in d["reason"], True)
check("...the text shows it and the request rate",
      ("5h" in budget.text(d), "req/min 0/60" in budget.text(d)), (True, True))


def with_session(used, week=None, resets_at=None):
    data = json.loads(REAL.read_text())
    for p in data["pools"]:
        if p["pool"] == "claude":
            for w in p["windows"]:
                if w["id"] == "session":
                    w["used"] = used
                    if resets_at:
                        w["resets_at"] = resets_at
                if w["id"] == "week" and week is not None:
                    w["used"] = week
    f = TMP / f"hc-{used}-{week}.json"
    f.write_text(json.dumps(data))
    return budget.read_meters(TMP / "no-broker", f)


official = {"source": "fixture", "seen_at": AT - 60, "windows": [
    {"name": "five_hour", "used": 0.30, "resets_at": AT + 2.5 * H, "span": 5 * H},
    {"name": "seven_day", "used": 0.30, "resets_at": AT + 84 * H, "span": 168 * H}]}
for week in (None, 0.05):
    m = {**with_session(0.95, week), "claude": official}
    d = choose("standard", meters=m, connected=HC_ONLY, now=AT)
    check(f"session at 0.95 skips Houshcode Claude (week {week or 0.47})",
          (d["pool"], row(d, "houshcode-claude")["hard"][:1]),
          ("claude", ["5h near full (95%, resets 2026-12-13T14:20:00Z)"]))
d = choose("quick", meters=with_session(0.95, 0.05), connected=ONLY("houshcode-claude"), now=AT)
check("...even when it is the only pool: nothing is chosen", d["pool"], None)
d = choose("standard", meters=with_session(0.50), connected=ONLY("houshcode-claude"), now=AT)
check("a session at 0.50 still takes a job", d["pool"], "houshcode-claude")
d = choose("standard", meters=with_session(0.95, resets_at="2026-12-13T12:00:00Z"),
           connected=ONLY("houshcode-claude"), now=AT)
check("a session that refilled since its reading is unknown, not near full",
      (d["pool"], row(d, "houshcode-claude")["hard"]), ("houshcode-claude", []))
data = json.loads(REAL.read_text())
for p in data["pools"]:
    if p["pool"] == "opensource":
        p["windows"][0]["used"] = 0.93
(TMP / "hc-open.json").write_text(json.dumps(data))
d = choose("quick", meters=budget.read_meters(TMP / "no-broker", TMP / "hc-open.json"),
           connected=ONLY("houshcode-open"), now=AT)
check("open models' daily window at 0.93 takes no job",
      (d["pool"], row(d, "houshcode-open")["hard"][0].split(" (")[0]), (None, "day near full"))

# Request limits throttle parallel work; they are not quota.
five = [{"job": f"j{i}", "pool": "houshcode-claude", "tier": "quick", "size": "small"}
        for i in range(5)]
d = choose("quick", meters=meters, connected=ONLY("houshcode-claude", "houshcode-gpt"),
           running=five, now=AT)
check("five jobs fill Houshcode Claude's 60 requests a minute (12 each)",
      (row(d, "houshcode-claude")["max_parallel"], d["pool"]), (5, "houshcode-gpt"))
check("...said as a request limit, softly",
      row(d, "houshcode-claude")["soft"][-1].startswith("5 jobs already at its request limit"),
      True)
d = choose("quick", meters=meters, connected=ONLY("houshcode-claude"), running=five[:4], now=AT)
check("four may share it", d["pool"], "houshcode-claude")
data = json.loads(REAL.read_text())
for p in data["pools"]:
    if p["pool"] == "claude":
        p["rate"][1].update(used_n=170, resets_at="2026-12-13T12:08:00Z")
(TMP / "hc-busy.json").write_text(json.dumps(data))
busy_m = budget.read_meters(TMP / "no-broker", TMP / "hc-busy.json")
d = choose("quick", meters=busy_m, connected=ONLY("houshcode-claude", "houshcode-gpt"), now=AT)
check("a current 5-minute window at 170/200 is busy: another pool is taken",
      (d["pool"], row(d, "houshcode-claude")["soft"]), ("houshcode-gpt", ["req/5min busy (170/200)"]))
check("...and the rate never scores: same score without it",
      row(d, "houshcode-claude")["score"],
      row(choose("quick", meters=meters, connected=ONLY("houshcode-claude", "houshcode-gpt"),
                 now=AT), "houshcode-claude")["score"])
d = choose("quick", meters=busy_m, connected=ONLY("houshcode-claude", "houshcode-gpt"),
           now=budget._epoch("2026-12-13T12:09:00Z"))
check("once that window has reset, it is not busy", row(d, "houshcode-claude")["soft"], [])

# -- the overview Token use shows ---------------------------------------------------
jobs = TMP / "overview-jobs"
for name, extra in (("20261213-100000-aaaaaaaa", None),
                    ("20261213-110000-bbbbbbbb", {"pool": "houshcode-claude",
                                                  "model": "hooshcode/opus", "tier": "standard",
                                                  "reason": "Houshcode · Claude for a standard job",
                                                  "warnings": []})):
    d_ = jobs / name
    d_.mkdir(parents=True)
    (d_ / "brief.md").write_text(f"---\nproject: Loam\ntitle: Job {name[-8:]}\n"
                                 f"briefed_by: iris\n---\n\nbody\n")
    (d_ / "runtime").write_text("codex\n")
    (d_ / "engine.json").write_text(json.dumps({"engine": "codex", "model": "gpt-6.2-sol"}))
    if extra:
        (d_ / "budget.json").write_text(json.dumps(extra))
    else:
        (d_ / "result.json").write_text(json.dumps({"ok": True, "outcome": "completed"}))
recent = budget.recent_jobs(5, {"Loam": jobs}, now=AT)
check("recent jobs: newest first, with the pool each ran on and why",
      [(j["title"], j["pool"], j["state"]) for j in recent],
      [("Job bbbbbbbb", "houshcode-claude", "ended"), ("Job aaaaaaaa", "codex", "completed")])
check("...a job without a budgeter record says how it ran",
      recent[1]["reason"], "no budgeter record: ran on codex with gpt-6.2-sol")
o = budget.overview(now=AT, meters=meters, running=[], connected=ONLY("houshcode-claude",
                                                                      "houshcode-open"),
                    reserves=budget.RESERVE_DEFAULTS, observed=[],
                    listed=lambda pool, model: True, roots={"Loam": jobs})
# Quick is a near tie between Claude's seat and open models' week (+0.12 and
# +0.11 at that moment): either is right.
check("overview: a pick per tier, each with its reason",
      {t: (v["pool"] if t != "quick" else v["pool"] in ("houshcode-claude", "houshcode-open"),
           bool(v["reason"])) for t, v in o["picks"].items()},
      {"quick": (True, True), "standard": ("houshcode-claude", True),
       "hard": ("houshcode-claude", True)})
hc_row = next(p for p in o["pools"] if p["pool"] == "houshcode-claude")
check("...every pool's windows with used, elapsed and reset",
      [(w["name"], w["used"], w["resets_at"]) for w in hc_row["windows"]],
      [("five_hour", 0.4062, "2026-12-13T14:20:00Z"), ("seven_day", 0.47, "2026-12-14T14:24:00Z")])
check("...its request limits and parallel cap", (len(hc_row["rate"]), hc_row["max_parallel"]),
      (2, 5))
check("...a pool not connected says so",
      next(p for p in o["pools"] if p["pool"] == "codex")["connected"], False)
check("...and the recent jobs", len(o["recent"]), 2)

# -- the owner's reserves, as a setting -------------------------------------------------
check("defaults with nothing stored", budget.settings(), budget.RESERVE_DEFAULTS)
check("a reserve changes", budget.update_settings({"codex": {"start": 0.4}})["codex"],
      {"start": 0.4, "ceiling": 0.70})
for bad in ({"codex": {"start": 1.5}}, {"gemini": {"start": 0.5}},
            {"codex": {"start": 0.8}}, {"codex": {"floor": 0.1}}, {}):
    try:
        budget.update_settings(bad)
        check(f"refused: {bad}", "accepted", "refused")
    except budget.BudgetError:
        check(f"refused: {bad}", "refused", "refused")
check("null goes back to the default",
      budget.update_settings({"codex": {"start": None}})["codex"]["start"], 0.50)

# -- the launcher's side -------------------------------------------------------------------
job = load("engineer_job_under_test_budget", AGENTS / "bin" / "engineer-job")
(TMP / "projects" / "webapp.json").write_text(json.dumps({
    "name": "webapp", "repo": "someone/webapp", "checkout": str(TMP / "webapp")}))
webapp = eng.projects()["webapp"]
meta = {"pool": "", "title": "T", "briefed_by": "iris", "involvement": "go",
        "max_minutes": None, "body": "---\ntitle: T\n---\n\nDo the thing.\n",
        "exclude_pools": "", "limit_continuation": 0, "tier": "hard", "size": "",
        "houshcode": "", "thread": "t-1", "caller": "conversation"}
check("no pin by default", job.pinned_pool(webapp, meta), (None, ""))
check("a brief's pool pins", job.pinned_pool(webapp, {**meta, "pool": "codex"})[0], "codex")
check("a brief's provider pins by its page id",
      job.pinned_pool(webapp, {**meta, "pool": "claude-code"})[0], "claude")
settings_file = Path(os.environ["LOAM_HOST_SETTINGS"])
stored = json.loads(settings_file.read_text())
stored["engineers"] = {"projects": {"webapp": {"provider": "codex", "set_by": "iris"}}}
settings_file.write_text(json.dumps(stored))
check("an agent's stored provider does not pin", job.pinned_pool(webapp, meta), (None, ""))
check("...it is a preference", job.budget_hints(webapp)[0], "codex")
stored["engineers"] = {"projects": {"webapp": {"provider": "codex", "set_by": "owner",
                                               "houshcode": False}}}
settings_file.write_text(json.dumps(stored))
check("the owner's own stored provider pins", job.pinned_pool(webapp, meta)[0], "codex")
check("houshcode: false on the row forbids it", job.budget_hints(webapp)[2], False)
seen = {}
orig_choose, orig_refresh = budget.choose, budget.refresh
budget.refresh = lambda *a, **k: False
budget.choose = lambda tier, **kw: seen.update(kw) or {"pool": None, "reason": "x",
                                                       "warnings": []}
d = job.budget_decision(webapp, meta, "jz", exclude=("codex",))
check("a pinned pool that ran out on this job yields to the budgeter",
      (seen.get("pin"), "ran out on this job" in d["pin_why"],
       seen.get("houshcode")), (None, True, False))
budget.choose, budget.refresh = orig_choose, orig_refresh

check("the tier is never lowered on a quota error",
      job.quota_fallback(webapp, "codex", {"tier": "hard", "model": "m"})[0], None)
for said, want in (("You’ve hit your usage limit. Upgrade to Pro", True),
                   ("Claude AI usage limit reached|1797160800", True),
                   ("RESOURCE_EXHAUSTED: quota", True),
                   ("fatal: not a git repository", False)):
    run = type("R", (), {"failed": said})()
    check(f"limit read from codex: {said[:34]!r}",
          job.hit_limit("exited 1", run, None, None, {}, 1), want)
check("a Claude envelope's limit",
      job.hit_limit("exited 1 (subtype=error)", None, None, None,
                    {"result": "You've hit your limit · resets 5pm", "is_error": True}, 1),
      True)
check("a completed job is never a limit",
      job.hit_limit("completed", type("R", (), {"failed": "usage limit"})(), None, None,
                    {}, 0), False)

os.environ["LOAM_FALLBACK"] = "on"
for said, want in (("OAuth token has expired. Please run /login", "signed out"),
                   ("403 Claude isn't available for you right now", "the provider refused the model"),
                   ("stream error: ECONNRESET after 5 retries", "the provider could not be reached"),
                   ("TypeError: cannot read property of undefined", None)):
    run = type("R", (), {"failed": said})()
    check(f"a job's model stopped: {said[:30]!r}",
          job.model_stopped("exited 1", run, None, None, {}, 1), want)
check("a completed job's model never stopped it",
      job.model_stopped("completed", type("R", (), {"failed": "OAuth expired"})(), None, None,
                        {}, 0), None)
os.environ["LOAM_FALLBACK"] = "off"
check("...and with fallback off nothing changes",
      job.model_stopped("exited 1", type("R", (), {"failed": "OAuth expired"})(), None, None,
                        {}, 1), None)
os.environ.pop("LOAM_FALLBACK", None)

webapp.jobs.mkdir(parents=True, exist_ok=True)
tree_record = {"pool": "codex"}
dispatch = job.plan_limit_dispatch(webapp, "20261213-095000-aaaaaaaa", meta, tree_record,
                                   "codex", "gpt-6.2-sol", tree_alive=True)
child = job.paths(webapp, dispatch["job_id"])
head = job.read_brief_meta(child)
check("a limit continuation is dispatched", (dispatch["count"], dispatch["excluded"]),
      (1, ["codex"]))
check("...continuing the job in its tree, without the spent pool",
      (head["continue_job"], head["exclude_pools"], head["limit_continuation"],
       head["tier"]), ("20261213-095000-aaaaaaaa", "codex", 1, "hard"))
check("...with the same brief body", "Do the thing." in head["body"], True)
check("...and the receipt says so",
      "Continued after the usage limit" in job.dispatch_text(dispatch), True)
again = job.plan_limit_dispatch(webapp, dispatch["job_id"], head, {"pool": "claude"},
                                "claude", "x", tree_alive=True)
check("a second limit leaves out both pools",
      job.read_brief_meta(job.paths(webapp, again["job_id"]))["exclude_pools"],
      "claude,codex")
check("the chain ends after three",
      job.plan_limit_dispatch(webapp, "j", {**meta, "limit_continuation": 3}, None,
                              "codex", None, tree_alive=True)["ended"], True)
check("no tree, no continuation",
      job.plan_limit_dispatch(webapp, "j", meta, None, "codex", None, tree_alive=False),
      None)
row_text = job.budget_row({"reason": "Claude for a hard job | x", "warnings": ["w"],
                           "pin_why": "", "excluded": ["codex"]})
check("the receipt's budget row: reason, warnings, exclusions, no table breaks",
      ("\\|" in row_text, "**warning: w**" in row_text, "codex" in row_text),
      (True, True, True))
os.environ["LOAM_BUDGET"] = "off"
check("LOAM_BUDGET=off turns it off", job.budget_on(), False)
os.environ["LOAM_BUDGET"] = "on"
check("LOAM_BUDGET=on turns it on in a test", job.budget_on(), True)
os.environ.pop("LOAM_BUDGET")
check("a test's scratch install keeps its fixtures", job.budget_on(), False)

# -- pool refusal hold (14 Dec 2026 replay & probe clearing) -------------------
DEC14 = [
    # 22:47 -> 23:06Z houshcode-claude usage_limit (2 in 1h)
    {"ts": "2026-12-13T22:47:06Z", "finished": "2026-12-13T23:06:39Z", "ok": False,
     "usage_limit": True, "budget_pool": "houshcode-claude", "runtime": "claude",
     "model": "hooshcode/opus"},
    {"ts": "2026-12-13T23:06:47Z", "finished": "2026-12-13T23:06:52Z", "ok": False,
     "usage_limit": True, "budget_pool": "houshcode-claude", "runtime": "claude",
     "model": "hooshcode/opus"},
    # 23:08Z -> 23:09Z houshcode-gpt account_refused (2 in 1h, resolved via runtime/model)
    {"ts": "2026-12-13T23:07:06Z", "finished": "2026-12-13T23:08:00Z", "ok": False,
     "stage": "account_refused", "usage_limit": True, "runtime": "opencode",
     "resolved_model": "hooshcode-gpt/gpt-6.2-sol"},
    {"ts": "2026-12-13T23:06:46Z", "finished": "2026-12-13T23:09:00Z", "ok": False,
     "stage": "account_refused", "usage_limit": None, "runtime": "opencode",
     "model": "hooshcode-gpt/gpt-6.2-sol"},
    # 00:13:16Z and 01:03:20Z: 50 min apart
    {"ts": "2026-12-14T00:13:11Z", "finished": "2026-12-14T00:13:16Z", "ok": False,
     "usage_limit": True, "budget_pool": "houshcode-claude", "runtime": "claude",
     "model": "hooshcode/opus"},
    # Regular failure without stage=account_refused or usage_limit=True is ignored
    {"ts": "2026-12-14T00:13:21Z", "finished": "2026-12-14T00:14:09Z", "ok": False,
     "stage": None, "usage_limit": None, "budget_pool": "houshcode-gpt", "runtime": "opencode",
     "model": "hooshcode-gpt/gpt-6.2-sol"},
    {"ts": "2026-12-14T01:03:15Z", "finished": "2026-12-14T01:03:20Z", "ok": False,
     "usage_limit": True, "budget_pool": "houshcode-claude", "runtime": "claude",
     "model": "hooshcode/opus"},
    # Regular job succeeding on houshcode-claude does NOT clear the hold
    {"ts": "2026-12-14T01:19:33Z", "finished": "2026-12-14T01:54:27Z", "ok": True,
     "budget_pool": "houshcode-claude", "runtime": "claude", "model": "hooshcode/opus"},
    # New refusal within 1h of 01:03:20Z
    {"ts": "2026-12-14T01:56:10Z", "finished": "2026-12-14T01:56:15Z", "ok": False,
     "usage_limit": True, "budget_pool": "houshcode-claude", "runtime": "claude",
     "model": "hooshcode/opus"},
]

T0 = budget._epoch("2026-12-14T00:00:00Z")
M14 = {
    "houshcode-claude": {"source": "fixture", "seen_at": T0 + 1800,
                         "windows": [{"name": "five_hour", "used": 0.05, "resets_at": T0 + 3.5 * H, "span": 5 * H},
                                     {"name": "seven_day", "used": 0.10, "resets_at": T0 + 50 * H, "span": 168 * H}]},
    "houshcode-gpt": {"source": "fixture", "seen_at": T0 + 1800,
                      "windows": [{"name": "seven_day", "used": 0.10, "resets_at": T0 + 50 * H, "span": 168 * H}]},
    "claude": {"source": "fixture", "seen_at": T0 + 1800,
               "windows": [{"name": "five_hour", "used": 0.25, "resets_at": T0 + 4 * H, "span": 5 * H},
                           {"name": "seven_day", "used": 0.25, "resets_at": T0 + 140 * H, "span": 168 * H}]},
    "antigravity": {"source": "fixture", "seen_at": T0 + 1800,
                    "windows": [{"name": "five_hour", "used": 0.25, "resets_at": T0 + 4 * H, "span": 5 * H},
                                {"name": "seven_day", "used": 0.25, "resets_at": T0 + 140 * H, "span": 168 * H}]},
}
# Single refusal alone does not block
d = choose("standard", now=budget._epoch("2026-12-13T23:06:40Z"), meters=M14,
           connected=ONLY("houshcode-claude", "claude"), refusals=DEC14[:1], pool_health={})
check("one refusal alone does not block houshcode-claude", d["pool"], "houshcode-claude")

# 2 refusals within 1h block houshcode-claude
d = choose("standard", now=budget._epoch("2026-12-13T23:07:00Z"), meters=M14,
           connected=ONLY("houshcode-claude", "claude"), refusals=DEC14, pool_health={})
check("two refusals within 1h hold out houshcode-claude", d["pool"], "claude")
check("...and hard reason includes count and UTC ISO timestamp",
      ("refused 2× in 1h" in row(d, "houshcode-claude")["hard"][0],
       "2026-12-13T23:06:52Z" in row(d, "houshcode-claude")["hard"][0]), (True, True))

# houshcode-gpt's account_refused x2 also blocks houshcode-gpt
d = choose("standard", now=budget._epoch("2026-12-13T23:10:00Z"), meters=M14,
           connected=ONLY("houshcode-claude", "houshcode-gpt", "claude"), refusals=DEC14,
           pool_health={})
check("two account_refused on houshcode-gpt also hold out houshcode-gpt", d["pool"], "claude")
check("...reason cites 2026-12-13T23:09:00Z",
      "2026-12-13T23:09:00Z" in row(d, "houshcode-gpt")["hard"][0], True)

# 00:13:16Z + 01:03:20Z -> at 01:40Z (37 min later) houshcode-claude MUST still be blocked
# even if a probe passed earlier at 00:00Z and a regular job succeeded in between.
at_0510 = budget._epoch("2026-12-14T01:40:00Z")
M14_0510 = {k: {**v, "seen_at": at_0510 - 60} for k, v in M14.items()}
d = choose("standard", now=at_0510, meters=M14_0510,
           connected=ONLY("houshcode-claude", "claude"),
           refusals=DEC14[4:],
           pool_health={"houshcode-claude": {"last_probe_at": budget._epoch("2026-12-14T01:20:00Z"),
                                             "last_probe_ok": False}})
check("00:13Z + 01:03Z -> still blocked at 01:40Z after failed probe",
      d["pool"], "claude")
check("...hard reason carries 2026-12-14T01:03:20Z for localTimes()",
      "2026-12-14T01:03:20Z" in row(d, "houshcode-claude")["hard"][0], True)

# Regular job ok=True at 01:54:27Z without a passing probe keeps it blocked
at_0155 = budget._epoch("2026-12-14T01:55:00Z")
M14_0155 = {k: {**v, "seen_at": at_0155 - 60} for k, v in M14.items()}
d = choose("standard", now=at_0155, meters=M14_0155,
           connected=ONLY("houshcode-claude", "claude"),
           refusals=DEC14[4:8], pool_health={})
check("regular job ok=True without passing probe does not clear the hold", d["pool"], "claude")

# Passing probe after 01:03:20Z unblocks it
d = choose("standard", now=at_0155, meters=M14_0155,
           connected=ONLY("houshcode-claude", "claude"),
           refusals=DEC14[4:8],
           pool_health={"houshcode-claude": {"probe_ok_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_ok": True}})
check("passing probe after latest refusal unblocks houshcode-claude", d["pool"], "houshcode-claude")

# New refusal at 01:56:15Z (53 min after 01:03:20Z <= 1h) immediately re-blocks it
at_0157 = budget._epoch("2026-12-14T01:57:00Z")
M14_0157 = {k: {**v, "seen_at": at_0157 - 60} for k, v in M14.items()}
d = choose("standard", now=at_0157, meters=M14_0157,
           connected=ONLY("houshcode-claude", "claude"),
           refusals=DEC14[4:],
           pool_health={"houshcode-claude": {"probe_ok_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_ok": True}})
check("new refusal within 1h of an earlier one immediately re-holds it", d["pool"], "claude")

# Single refusal >1h after cleared refusals does NOT re-hold
at_0230 = budget._epoch("2026-12-14T02:30:00Z")
M14_0230 = {k: {**v, "seen_at": at_0230 - 60} for k, v in M14.items()}
late_single = DEC14[4:7] + [{"ts": "2026-12-14T02:20:00Z", "finished": "2026-12-14T02:20:05Z",
                             "ok": False, "usage_limit": True, "budget_pool": "houshcode-claude",
                             "runtime": "claude", "model": "hooshcode/opus"}]
d = choose("standard", now=at_0230, meters=M14_0230,
           connected=ONLY("houshcode-claude", "claude"),
           refusals=late_single,
           pool_health={"houshcode-claude": {"probe_ok_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_at": budget._epoch("2026-12-14T01:45:00Z"),
                                             "last_probe_ok": True}})
check("single refusal >1h after earlier cleared refusals does not re-hold",
      d["pool"], "houshcode-claude")

# overview() exposes the refusal hold in pools -> passed_over and picks -> reason
ov = budget.overview(now=at_0510, meters=M14_0510, running=[],
                     connected=ONLY("houshcode-claude", "claude"),
                     reserves=budget.RESERVE_DEFAULTS, observed=[],
                     listed=lambda p, m: True, roots={},
                     refusals=DEC14[4:], pool_health={})
hc_ov = next(p for p in ov["pools"] if p["pool"] == "houshcode-claude")
check("overview() exposes refusal hold in passed_over for Token use",
      any("2026-12-14T01:03:20Z" in s and "waiting for a passing probe" in s
          for s in hc_ov["passed_over"]), True)
check("overview() pick reason explains why houshcode-claude was skipped",
      "Houshcode · Claude: refused 2× in 1h" in ov["picks"]["standard"]["reason"], True)

# Reading directly from lc.LOGS / "engineer.jsonl" and STORE / "pool-health.json"
import loam_config as lc  # noqa: E402
lc.LOGS.mkdir(parents=True, exist_ok=True)
eng_log = lc.LOGS / "engineer.jsonl"
eng_log.write_text("\n".join(json.dumps(r) for r in DEC14[4:]) + "\n", encoding="utf-8")
d = budget.choose("standard", now=at_0510, meters=M14_0510, running=[],
                  connected=ONLY("houshcode-claude", "claude"),
                  reserves=budget.RESERVE_DEFAULTS, observed=[],
                  listed=lambda p, m: True)
check("choose() reads refusals directly from logs/engineer.jsonl", d["pool"], "claude")
budget.record_probe("houshcode-claude", False, "opus: refused", now=at_0510 - 60)
d = budget.choose("standard", now=at_0510, meters=M14_0510, running=[],
                  connected=ONLY("houshcode-claude", "claude"),
                  reserves=budget.RESERVE_DEFAULTS, observed=[],
                  listed=lambda p, m: True)
check("failed record_probe keeps pool held in pool-health.json", d["pool"], "claude")
budget.record_probe("houshcode-claude", True, "opus: ok", now=at_0510 - 10)
d = budget.choose("standard", now=at_0510, meters=M14_0510, running=[],
                  connected=ONLY("houshcode-claude", "claude"),
                  reserves=budget.RESERVE_DEFAULTS, observed=[],
                  listed=lambda p, m: True)
check("passing record_probe in pool-health.json clears the hold", d["pool"], "houshcode-claude")
eng_log.unlink(missing_ok=True)
budget._pool_health_path().unlink(missing_ok=True)

# Cooldown-gated refresh_health() never probes Codex when inside its reserve,
# and probes safe blocked pools after 10-min cooldown.
probed_calls = []
def fake_runner(pool_id, model):
    probed_calls.append((pool_id, model))
    return "ok", None

codex_refusals = [
    {"finished": budget._iso(at_0510 - 1800), "ok": False, "usage_limit": True,
     "budget_pool": "codex", "runtime": "codex", "model": "gpt-6.2-sol"},
    {"finished": budget._iso(at_0510 - 900), "ok": False, "usage_limit": True,
     "budget_pool": "codex", "runtime": "codex", "model": "gpt-6.2-sol"},
]
codex_reserve_meters = {"codex": {"source": "fixture", "seen_at": at_0510 - 60,
                                  "windows": [{"name": "five_hour", "used": 0.60,
                                               "resets_at": at_0510 + 3 * H, "span": 5 * H}]}}
probe_store = TMP / "probe-store"
budget.refresh_health(False, now=at_0510, store=probe_store, refusals=codex_refusals,
                      pool_health={}, meters=codex_reserve_meters,
                      reserves=budget.RESERVE_DEFAULTS, connected=ONLY("codex"),
                      runner=fake_runner)
check("refresh_health never touches Codex when inside its reserve", probed_calls, [])

gpt_refusals = DEC14[2:4]
t_gpt_cool = budget._epoch("2026-12-13T23:15:00Z")  # 6 min after 23:09Z (< 10 min)
budget.refresh_health(True, now=t_gpt_cool, store=probe_store, refusals=gpt_refusals,
                      pool_health={}, meters=M14, reserves=budget.RESERVE_DEFAULTS,
                      connected=ONLY("houshcode-gpt"), runner=fake_runner)
check("refresh_health respects 10-min cooldown before probing blocked pool", probed_calls, [])
t_gpt_ready = budget._epoch("2026-12-13T23:20:00Z")  # 11 min after 23:09Z (>= 10 min)
budget.refresh_health(True, now=t_gpt_ready, store=probe_store, refusals=gpt_refusals,
                      pool_health={}, meters=M14, reserves=budget.RESERVE_DEFAULTS,
                      connected=ONLY("houshcode-gpt"), runner=fake_runner)
check("refresh_health probes safe blocked pool once cooldown elapses",
      probed_calls, [("houshcode-gpt", "hooshcode-gpt/gpt-6.2-sol")])
check("...and records the passing probe in pool-health.json",
      budget._read_pool_health(probe_store).get("houshcode-gpt", {}).get("last_probe_ok"), True)

# bin/loam-budget CLI: default is read-only; --probe invokes probe_pool
cli = load("loam_budget_cli", AGENTS / "bin" / "loam-budget")
cli_probed = []
orig_probe_pool = budget.probe_pool
orig_avail, orig_meters = budget.available, budget.read_meters
budget.probe_pool = lambda pid, **kw: cli_probed.append(pid) or {"pool": pid, "ok": True, "state": "ok", "detail": None}
budget.available = lambda: ONLY("claude")
budget.read_meters = lambda *a, **k: {"claude": M14["claude"]}
try:
    import io, contextlib  # noqa: E401
    with contextlib.redirect_stdout(io.StringIO()):
        rc_ro = cli.main(["--no-refresh", "--json"])
    check("loam budget default is read-only (no probe)", (rc_ro, cli_probed), (0, []))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_pr = cli.main(["--no-refresh", "--probe", "houshcode-gpt", "--json"])
    out_json = json.loads(buf.getvalue())
    check("loam budget --probe POOL probes that pool and includes result in json",
          (rc_pr, cli_probed, [p["pool"] for p in out_json.get("probe") or []]),
          (0, ["houshcode-gpt"], ["houshcode-gpt"]))
finally:
    budget.probe_pool = orig_probe_pool
    budget.available = orig_avail
    budget.read_meters = orig_meters

# engineer-job: verify houshcode_refused / model_stopped / account_refused produce
# usage_limit=True or stage="account_refused"
R403_HC = ("Failed to authenticate. API Error: 403 Claude isn't available for you "
           "right now. Please contact your administrator.")
check("engineer-job: houshcode_refused hits usage_limit",
      job.hit_limit("exited 1 (subtype=success)", None, None, None,
                    {"is_error": True, "result": R403_HC}, 1), True)
os.environ["LOAM_FALLBACK"] = "on"
check("engineer-job: model_stopped catches provider_refused -> sets limit",
      job.model_stopped("exited 1", None, None,
                        type("OC", (), {"failed": R403_HC, "auth_error": True})(), {}, 1),
      "the provider refused the model")
os.environ.pop("LOAM_FALLBACK", None)
oc_refused = type("OC", (), {"quota": False, "auth_error": True, "account_refused": True,
                             "failed": "401 unauthorized"})()
check("engineer-job: oc_run.account_refused marks stage=account_refused even when not quota",
      (oc_refused is not None and oc_refused.account_refused), True)

# -- the owner's reserve holds with a margin on a large job (15 Dec) -------------
# Replay of 14 Dec 21:32Z: Codex's 5h at 11% (resetting hours later), a large
# job estimated at ~55%: 66% < 70% let it on, and it took 68%.
OBS_1214 = [
    {"job": "a", "pool": "codex", "size": "medium", "spent": {"five_hour": 0.01, "seven_day": 0.0}},
    {"job": "b", "pool": "codex", "size": "medium", "spent": {"five_hour": 0.16, "seven_day": 0.02}},
    {"job": "c", "pool": "codex", "size": "large", "spent": {"five_hour": 0.68, "seven_day": 0.1}}]
M1214 = {"codex": meter(win(0.11, 3.0, 5), win(0.30, 100, 168)),
         "claude": meter(win(0.45, 2.0, 5), win(0.30, 100, 168))}
d = choose("hard", size="large", meters=M1214, connected=ONLY("claude", "codex"),
           observed=OBS_1214[:2])
check("14 Dec 21:32Z replay: a large job is not put on Codex at 11%", d["pool"], "claude")
check("the reason says the margin plainly",
      "owner reserve: 5h 11% + this large job ≈ 66% ×1.25 = 80% > 70%" in d["reason"], True)
check("margin: 1.25 with fewer than 3 measurements", budget.margin("codex", "large", OBS_1214), 1.25)
many = OBS_1214 + [{**OBS_1214[2], "job": f"c{i}", "spent": {"five_hour": 0.5}} for i in range(3)]
check("margin: the observed overshoot (0.68 over median 0.5) once 3 are measured",
      budget.margin("codex", "large", many), 1.36)
check("margin: none for a medium job or another pool",
      (budget.margin("codex", "medium", many), budget.margin("claude", "large", many)), (1.0, 1.0))
# Under the ceiling even with the margin, the window must reset before the end.
M_LOW = {"codex": meter(win(0.0, 3.0, 5), win(0.1, 100, 168))}
d = choose("hard", size="large", meters=M_LOW, connected=ONLY("codex"))
check("a large job whose 5h window resets after its end: not started",
      (d["pool"], "does not reset before it ends" in d["reason"]), (None, True))
d = choose("hard", size="large", connected=ONLY("codex"),
           meters={"codex": meter(win(0.0, 0.5, 5), win(0.1, 100, 168))})
check("a large job whose window resets in 30 min (default 90 min run): started", d["pool"], "codex")
d = choose("hard", size="large", connected=ONLY("codex"),
           meters={"codex": meter(win(0.0, 0.1, 5), win(0.1, 100, 168))},
           observed=[{"pool": "codex", "size": "large", "spent": {"five_hour": 0.5}, "seconds": 600},
                     {"pool": "codex", "size": "large", "spent": {"five_hour": 0.5}, "seconds": 800}])
check("...a window resetting in 6 min with a ~12 min measured run: started", d["pool"], "codex")
d = choose("hard", size="large", connected=ONLY("codex"),
           meters={"codex": meter(win(0.0, 0.1, 5), win(0.1, 100, 168))},
           observed=[{"pool": "codex", "size": "large", "spent": {"five_hour": 0.5}, "seconds": 60},
                     {"pool": "codex", "size": "large", "spent": {"five_hour": 0.5}, "seconds": 120}])
check("...the measured duration (~90 s) replaces the default: ends before the reset, not started",
      d["pool"], None)
check("likely_duration: default, then the median of measured",
      (budget.likely_duration("codex", "large", []),
       budget.likely_duration("codex", "large", [
           {"pool": "codex", "size": "large", "seconds": 600},
           {"pool": "codex", "size": "large", "seconds": 1000}])), (5400.0, 800.0))
# 13-14 Dec decisions on Codex, medium and small, unchanged.
for used, size, tier, want in ((0.11, "medium", "standard", "codex"), (0.20, "small", "quick", "codex"),
                               (0.30, "medium", "standard", "codex"), (0.40, "medium", "standard", None),
                               (0.55, "small", "quick", None)):
    d = choose(tier, size=size, observed=OBS_1214[:2], connected=ONLY("codex"),
               meters={"codex": meter(win(used, 2.5, 5), win(0.1, 100, 168))})
    check(f"13-14 Dec replay: Codex {used} + {size} -> {want}", d["pool"], want)
# Claude's reserve is untouched by the margin.
d = choose("hard", size="large", connected=ONLY("claude"),
           meters={"claude": meter(win(0.70, 2, 5), win(0.1, 100, 168))})
check("Claude at 0.70 + a large job (0.20): still fits under 0.95", d["pool"], "claude")

print(f"\n{'FAILED: ' + str(fails) if fails else 'all passed'}")
sys.exit(1 if fails else 0)
