#!/usr/bin/env python3
"""Whether a listed Houshcode Claude model will answer (lib/loam_claude_alt.py,
"Whether a model that is listed will actually answer").

The launcher lists four aliases whatever the gateway does. These checks run a
stand-in launcher that answers each alias as a script says (ok, the gateway's
403, the seat's 429) and follow the answer to the places that choose a model:
``listed``/``refusal``, the picker's row, the budgeter's pool, and an
engineer job that meets the 403 mid-run. No gateway, no token, no network.

Run: python3 tests/test_claude_alt_health.py
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-alt-health-"))
STATE = TMP / "state"
STATE.mkdir()
os.environ["LOAM_STATE"] = str(STATE)
sys.path.insert(0, str(AGENTS / "lib"))
import loam_config as lc  # noqa: E402

lc.STATE = STATE
SCRIPT = TMP / "answers.json"      # alias -> what the stand-in says
CALLS = TMP / "calls.log"
LAUNCHER = TMP / "claude"
LAUNCHER.write_text('''#!/usr/bin/env python3
import json, sys, os
a = sys.argv[1:]
if "--loam-status" in a:
    print(json.dumps({"ready": True, "source": "Hooshcode (unofficial)", "prefix": "hooshcode",
        "config_dir": "%s", "models": [{"id": i, "name": i.title()} for i in ("opus", "sonnet", "haiku", "fable")]}))
    sys.exit(0)
alias = a[a.index("--model") + 1]
open("%s", "a").write(alias + "\\n")
says = json.load(open("%s")).get(alias, "ok")
if says == "ok":
    print(json.dumps({"is_error": False, "result": "ok", "subtype": "success"}))
elif says == "403":
    print(json.dumps({"is_error": True, "api_error_status": 403, "subtype": "success",
        "result": "Failed to authenticate. API Error: 403 Claude isn't available for you right now. Please contact your administrator."}))
elif says == "429":
    print(json.dumps({"is_error": True, "api_error_status": 429, "subtype": "success",
        "result": "API Error: Server is temporarily limiting requests (not your usage limit) · You already have 6 Claude Code sessions working at once, the most allowed."}))
elif says == "error":
    sys.stderr.write("gateway 502 bad gateway\\n")
    sys.exit(1)
''' % (TMP / "cfg", CALLS, SCRIPT))
LAUNCHER.chmod(0o755)
lc.CLAUDE_ALT_BIN = str(LAUNCHER)

import loam_budget as budget  # noqa: E402
import loam_claude_alt as alt  # noqa: E402
import loam_work_scope as work_scope  # noqa: E402

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:76} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def say(**answers):
    SCRIPT.write_text(json.dumps(answers))


def calls():
    return CALLS.read_text().split() if CALLS.exists() else []


def reset():
    alt._forget()
    for f in (STATE / alt.HEALTH_FILE, CALLS):
        f.unlink(missing_ok=True)


# -- classifying what a run said ---------------------------------------------
R403 = ("Failed to authenticate. API Error: 403 Claude isn't available for you "
        "right now. Please contact your administrator.")
R429 = ("API Error: Server is temporarily limiting requests (not your usage limit) "
        "· You already have 6 Claude Code sessions working at once, the most allowed.")
check("the gateway's 403 is a refusal", alt.verdict_of(R403, 403), "refused")
check("the seat's session cap is busy, not a refusal", alt.verdict_of(R429, 429), "busy")
check("an official sign-in 403 is neither", alt.verdict_of("403 Please run /login", 403), None)
check("an ordinary answer is neither", alt.verdict_of("ok"), None)

# -- a model that answers, one that is refused -------------------------------
reset()
say(opus="ok", sonnet="403", haiku="ok", fable="403")
found = alt.check()
check("one check asks at most two aliases (every run holds one of the seat's six slots)",
      calls(), ["opus", "sonnet"])
check("and not again within the spacing", (alt.check(), calls())[1], ["opus", "sonnet"])
alt.PROBE_SPACING_S = 0
found = alt.check()
check("the next check asks the rest, each once", sorted(calls()), ["fable", "haiku", "opus", "sonnet"])
check("an answering model is ok", found["opus"]["state"], "ok")
check("a refused model is refused", found["sonnet"]["state"], "refused")
check("listed() is True for an answering one", alt.listed("hooshcode/opus"), True)
check("listed() is False for a refused one", alt.listed("hooshcode/sonnet"), False)
check("serves() still says the launcher lists it", alt.serves("hooshcode/sonnet"), True)
check("refusal() says Houshcode refused it, with the 403",
      "Houshcode refused hooshcode/sonnet" in (alt.refusal("hooshcode/sonnet") or "")
      and "403" in alt.refusal("hooshcode/sonnet"), True)
check("refusal() is None for an answering one", alt.refusal("hooshcode/opus"), None)
check("refusal() is None for an official id", alt.refusal("opus"), None)
check("the work gate says why too", work_scope.listed("claude-code", "hooshcode/fable")[0], False)
rows = {m["id"]: m for m in alt.models()}
check("the picker's row marks the refused model", "refused" in rows["hooshcode/sonnet"], True)
check("and not the answering one", "refused" in rows["hooshcode/opus"], False)
check("a refused model is still launched through the launcher (a launch is the probe)",
      alt.launch("hooshcode/sonnet", "/official")[1], "sonnet")
check("unserved() does not block a launch on a refusal", alt.unserved("hooshcode/sonnet"), None)

# -- the cache: fresh answers are not asked again, stale ones are -------------
before = len(calls())
alt.check()
check("a fresh answer is not asked again", len(calls()), before)
alt.record("hooshcode/sonnet", "refused", now=time.time() - alt.REFUSED_TTL_S - 5)
check("a refusal expires and is no longer believed", alt.refused("hooshcode/sonnet"), None)
say(sonnet="ok")
alt.check(["hooshcode/sonnet"])
check("an expired refusal is asked again, and now answers", alt.listed("hooshcode/sonnet"), True)

# -- busy is not a refusal ----------------------------------------------------
reset()
say(opus="429", sonnet="ok", haiku="ok", fable="ok")
found = alt.check()
check("a busy seat stops the check after one ask", calls(), ["opus"])
check("a busy seat does not refuse the model", alt.refused("hooshcode/opus"), None)
check("and it is not listed as ok either (unknown)", found["opus"]["state"], "unknown")
alt.check()
check("it is not asked again at once", calls(), ["opus"])

# -- a real turn or job that meets the 403 feeds the same cache ---------------
reset()
check("a real failure is recorded as a refusal",
      alt.note_outcome("hooshcode/haiku", R403, 403), "refused")
check("so the model is passed over", alt.listed("hooshcode/haiku"), False)
check("a real success clears it", alt.note_outcome("hooshcode/haiku", None), "ok")
check("and the model is listed again", alt.listed("hooshcode/haiku"), True)
check("an official model's outcome is nobody's here", alt.note_outcome("haiku", R403, 403), None)
check("the sentence a turn or job reports",
      (alt.refused_text("hooshcode/haiku", R403, 403) or "").startswith("Houshcode refused hooshcode/haiku"), True)
check("it is not said of the official sign-in", alt.refused_text("haiku", R403, 403), None)

# -- the budgeter skips a refusing model and says why -------------------------
reset()
NOW = time.time()
win = lambda used, left, span: {"name": "five_hour" if span == 5 else "seven_day",  # noqa: E731
                                 "used": used, "resets_at": NOW + left * 3600, "span": span * 3600}
meters = {"houshcode-claude": {"source": "fixture", "seen_at": NOW - 60,
                               "windows": [win(0.1, 4, 5), win(0.2, 100, 168)]}}
ONLY = {p.id: ((p.id == "houshcode-claude"), None if p.id == "houshcode-claude" else "fixture")
        for p in budget.POOLS}


def decide(tier):
    return budget.choose(tier, now=NOW, meters=meters, running=[], connected=ONLY,
                         reserves=budget.RESERVE_DEFAULTS, observed=[], lane="engineer")


alt.record("hooshcode/opus", "ok")
check("an answering model is chosen", decide("standard")["pool"], "houshcode-claude")
alt.record("hooshcode/opus", "refused", R403)
d = decide("standard")
check("a refusing model's pool is not chosen", d["pool"], None)
why = next(r for r in d["pools"] if r["pool"] == "houshcode-claude")["hard"]
check("and the budgeter says Houshcode refused it", any("Houshcode refused hooshcode/opus" in w for w in why), True)
alt.record("hooshcode/opus", "ok")
alt.record("hooshcode/sonnet", "refused", R403)
d = decide("quick")
check("a quick job whose sonnet is refused steps up to opus, never down",
      (d["pool"], d["model"]), ("houshcode-claude", "hooshcode/opus"))
check("and says so", any("hooshcode/sonnet is refused" in w for w in d["warnings"]), True)
alt.record("hooshcode/opus", "refused", R403)
check("with both refused the pool is not chosen", decide("quick")["pool"], None)
check("refresh_health asks only the tiers' aliases",
      sorted(budget.refresh_health().keys()), ["opus", "sonnet"])

# -- refusal hold + 10-minute cooldown probing via refresh_health --------------
import loam_config as lc_mod  # noqa: E402
lc_mod.LOGS.mkdir(parents=True, exist_ok=True)
eng_log = lc_mod.LOGS / "engineer.jsonl"
ph_path = budget._pool_health_path()
reset()
alt.PROBE_SPACING_S = 0
ph_path.unlink(missing_ok=True)
eng_log.unlink(missing_ok=True)

# 1. Non-ok probe verdicts (refused/busy/error) keep pool held and mirror to pool-health.json
t_base = time.time() - 3600
say(opus="403", sonnet="ok")
alt.record("hooshcode/sonnet", "ok", now=t_base + 1800)  # older ok on sonnet
eng_log.write_text("\n".join(json.dumps(r) for r in (
    {"finished": budget._iso(t_base), "ok": False, "usage_limit": True,
     "budget_pool": "houshcode-claude", "runtime": "claude", "model": "hooshcode/opus"},
    {"finished": budget._iso(t_base + 1800), "ok": False, "usage_limit": True,
     "budget_pool": "houshcode-claude", "runtime": "claude", "model": "hooshcode/opus"},
)) + "\n", encoding="utf-8")

# Within 10-min cooldown -> refresh_health must NOT probe
CALLS.unlink(missing_ok=True)
budget.refresh_health(now=t_base + 1800 + 300)
check("within 10-min cooldown refresh_health does not probe", calls(), [])

# After 10-min cooldown -> probes opus even though sonnet had an older ok
alt.record("hooshcode/opus", "ok", now=t_base + 1900)  # even an older ok on opus
budget.refresh_health(now=t_base + 1800 + 605)
check("after 10-min cooldown refresh_health force-probes opus", calls(), ["opus"])
check("refused probe records ok=False in pool-health.json",
      budget._read_pool_health().get("houshcode-claude", {}).get("last_probe_ok"), False)
check("pool stays held after refused probe",
      budget.choose("standard", now=t_base + 1800 + 606, meters=meters, running=[],
                    connected=ONLY, reserves=budget.RESERVE_DEFAULTS, observed=[])["pool"],
      None)

# Busy probe keeps it held and updates cooldown
say(opus="429")
CALLS.unlink(missing_ok=True)
budget.refresh_health(now=t_base + 1800 + 1210)
check("busy probe updates last_probe_ok=False",
      (calls(), budget._read_pool_health().get("houshcode-claude", {}).get("last_probe_ok")),
      (["opus"], False))

# Error probe also keeps it held and updates cooldown
say(opus="error")
CALLS.unlink(missing_ok=True)
budget.refresh_health(now=t_base + 1800 + 1820)
check("error probe updates last_probe_ok=False and keeps held",
      (calls(), budget._read_pool_health().get("houshcode-claude", {}).get("last_probe_ok"),
       budget.choose("standard", now=t_base + 1800 + 1821, meters=meters, running=[],
                     connected=ONLY, reserves=budget.RESERVE_DEFAULTS, observed=[])["pool"]),
      (["opus"], False, None))

# Passing probe clears the hold
say(opus="ok")
CALLS.unlink(missing_ok=True)
budget.refresh_health(now=t_base + 1800 + 2430)
check("passing probe records ok=True in pool-health.json",
      (calls(), budget._read_pool_health().get("houshcode-claude", {}).get("last_probe_ok")),
      (["opus"], True))
check("pool is unblocked once opus probe passes",
      budget.choose("standard", now=t_base + 1800 + 2435, meters=meters, running=[],
                    connected=ONLY, reserves=budget.RESERVE_DEFAULTS, observed=[])["pool"],
      "houshcode-claude")

eng_log.unlink(missing_ok=True)
ph_path.unlink(missing_ok=True)

# -- an engineer job that meets the 403 is continued like a quota stop --------
loader = importlib.machinery.SourceFileLoader("engineer_job", str(AGENTS / "bin" / "engineer-job"))
spec = importlib.util.spec_from_loader(loader.name, loader)
job = importlib.util.module_from_spec(spec)
loader.exec_module(job)
env403 = {"is_error": True, "result": R403, "api_error_status": 403, "subtype": "success"}
check("hit_limit counts the 403 as a stop to continue elsewhere",
      job.hit_limit("exited 1 (subtype=success)", None, None, None, env403, 1), True)
check("an ordinary failure is still not one",
      job.hit_limit("exited 1", None, None, None, {"is_error": True, "result": "boom"}, 1), False)
reset()
said = job.houshcode_refused("claude", "hooshcode/sonnet", env403)
check("the job says Houshcode refused the model", (said or "").startswith("Houshcode refused hooshcode/sonnet"), True)
check("and the job's refusal is kept for the next choice", alt.listed("hooshcode/sonnet"), False)
check("a job on the official Claude says nothing of it", job.houshcode_refused("claude", "sonnet", env403), None)

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
