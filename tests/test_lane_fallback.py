#!/usr/bin/env python3
"""Wakes, crons and result deliveries fall back to the next best model when theirs fails.

bin/wake's reflection and cron lanes (``run_with_fallback``) and its delivery
of an engineer result (``_deliver``) run once more on the next best model
(lib/loam_fallback.py) when the first model fails, never on Houshcode, and
leave one line in the run record. A failure a fallback answered is not filed
as a failure; one that nothing could answer is, as before. The reviewer's
case is in tests/test_review.py.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="lane-fallback-"))
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "attention")
os.environ.setdefault("LOAM_WAITERS_DIR", str(TMP / "waiters"))
os.environ["LOAM_FALLBACK"] = "on"
sys.path.insert(0, str(ROOT / "lib"))
import loam_attention  # noqa: E402
import loam_budget as budget  # noqa: E402
import loam_fallback as fallback  # noqa: E402
import loam_inbox  # noqa: E402

results: list[bool] = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:70} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def load_wake():
    loader = importlib.machinery.SourceFileLoader("wake_fb", str(ROOT / "bin" / "wake"))
    spec = importlib.util.spec_from_loader("wake_fb", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def workspace(name: str) -> tuple[Path, Path]:
    ws = TMP / "ai-labs" / name
    ws.mkdir(parents=True)
    vault = TMP / "vault"
    (vault / "00_INBOX" / "from-agents").mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({"name": name, "workspace": str(ws),
                                               "vault": str(vault)}))
    (ws / "map.md").write_text("reflect\n")
    return ws, vault


def failures(vault: Path) -> str:
    path = vault / loam_inbox.FAILURE_LOG
    return path.read_text(encoding="utf-8") if path.exists() else ""


def records(wake, agent: str) -> list[dict]:
    path = wake.LOG_DIR / f"wake-{agent}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


UP = {p.id: (True, None) for p in budget.POOLS}
NONE_UP = {p.id: (False, "off") for p in budget.POOLS}


def fixtures(up):
    return (patch.object(budget, "available", return_value=up),
            patch.object(budget, "read_meters", return_value={}),
            patch.object(budget, "_listed", lambda p, m: True),
            patch.object(fallback, "_notify", lambda *a, **k: None))


def reflection(agent: str, up, first_error: str):
    """A reflection whose first run fails at invoke with ``first_error``
    (exit 4) and whose second run succeeds; returns (rc, providers run, wake)."""
    ws, vault = workspace(agent)
    wake = load_wake()
    wake.LOG_DIR = TMP / "logs"
    wake.LANE_PROVIDER, wake.LANE_MODEL, wake.LANE_EFFORT = "claude-code", "claude-opus-5-5", None
    ran = []

    def run(project, agent_, vault_, started, cron=None):
        ran.append((wake.LANE_PROVIDER, wake.LANE_MODEL))
        if len(ran) == 1:
            wake.record_failure(agent_, vault_, f"reflection: claude exited 1: {first_error}")
            wake.log_line(agent_, {"ts": started, "ok": False, "stage": "invoke",
                                   "lane": "reflection", "returncode": 1, "error": first_error})
            return 4
        wake.log_line(agent_, {"ts": started, "ok": True, "lane": "reflection"})
        return 0

    wake.run = run
    a, b, c, d = fixtures(up)
    with a, b, c, d:
        rc = wake.run_with_fallback(ws, agent, vault, "2026-12-14T00:00:00Z", None, "reflection")
    return rc, ran, wake, vault


def main() -> int:
    print("-- a reflection out of usage on the official Claude --")
    rc, ran, wake, vault = reflection("pax", UP, "You've hit your usage limit")
    check("ran again on the next best model, never Houshcode", ran,
          [("claude-code", "claude-opus-5-5"), ("antigravity", "gemini-4-hydrogen-high")])
    check("...and the lane succeeded", rc, 0)
    rows = records(wake, "pax")
    check("the run record carries the one line",
          (rows[-1].get("fallback") or {}).get("note"),
          "Claude Opus 5.5 is out of usage; ran on Gemini 4 Hydrogen (High).")
    check("...and the model that ran", rows[-1].get("provider"), "antigravity")
    check("the failure a fallback answered is not filed", "pax" in failures(vault), False)
    told = [r["fact"] for r in loam_attention.pending() if "pax" in r["fact"]]
    check("...nor told to the system persona", told, [])

    print("-- a cron refused, and nothing else is up --")
    rc, ran, wake, vault = reflection("juno", NONE_UP, "403 Claude isn't available for you right now")
    check("one try only", len(ran), 1)
    check("the failure is filed as before", "juno" in failures(vault), True)
    told = [r["fact"] for r in loam_attention.pending() if "juno" in r["fact"]]
    check("...and the system persona hears of it", len(told), 1)

    print("-- an identity failure is not a model's: no fallback --")
    ws, vault = workspace("otto")
    wake = load_wake()
    wake.LOG_DIR = TMP / "logs"
    wake.LANE_PROVIDER, wake.LANE_MODEL = "claude-code", "claude-opus-5-5"
    tries = []

    def soulless(project, agent_, vault_, started, cron=None):
        tries.append(1)
        wake.record_failure(agent_, vault_, "reflection identity preflight refused: soul missing")
        wake.log_line(agent_, {"ts": started, "ok": False, "stage": "identity",
                               "lane": "reflection", "error": "soul missing"})
        return 5
    wake.run = soulless
    a, b, c, d = fixtures(UP)
    with a, b, c, d:
        rc = wake.run_with_fallback(ws, "otto", vault, "2026-12-14T00:00:00Z", None, "reflection")
    check("an identity failure runs once and is filed", (rc, len(tries), "otto" in failures(vault)),
          (5, 1, True))

    print("-- a result delivery whose model fails --")
    fallback._path().unlink(missing_ok=True)   # what the lanes above learnt
    ws, vault = workspace("wren")
    wake = load_wake()
    wake.LOG_DIR = TMP / "logs"
    wake.LANE_PROVIDER, wake.LANE_MODEL, wake.LANE_EFFORT = "codex", "gpt-6.2-sol", "high"
    seen = []

    def codex_fails(project, cron, lane_text, lane_path, record, session, why):
        seen.append(("codex", session))
        return False, {"error": "stream disconnected: ECONNRESET", "codex_thread": "t1"}, "", False, why

    def claude_answers(project, agent, lane, record, session, why, lane_text):
        seen.append(("claude-code", session))
        return True, {"session_id": "s2"}, "read it", False, why

    wake._deliver_codex, wake._deliver_claude = codex_fails, claude_answers
    record = {"job": "20261214-000000-aaaaaaaa", "persona": "wren", "caller": "run",
              "caller_lane": "reflection", "caller_session": "old-session"}
    a, b, c, d = fixtures(UP)
    with a, b, c, d, patch.object(wake.loam_waiters, "write", lambda r: None), \
            patch.object(wake.loam_waiters, "done", lambda *a_, **k: None):
        outcome = wake._deliver(ws, "wren", vault, record, "result:j", None,
                                "2026-12-14T00:00:00Z", 0.0)
    check("the delivery ran again, fresh, on the next best model",
          seen, [("codex", seen[0][1]), ("claude-code", None)])
    check("...and was handed over", outcome, "fresh")
    rows = [r for r in records(wake, "wren") if r.get("lane") == "result:j"]
    check("the failed attempt is on the record, marked", [r.get("fell_back") for r in rows],
          [True, None])
    check("the delivery's record says what ran instead",
          (rows[-1].get("fallback") or {}).get("note"),
          "GPT-6.2-Sol (ChatGPT) could not be reached; ran on Claude Opus 5.5.")
    check("no failure filed", "wren" in failures(vault), False)

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


sys.exit(main())
