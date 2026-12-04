#!/usr/bin/env python3
"""Verify provider-specific session checks and concise findings."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent

fails = 0


def check(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


def load():
    path = AGENTS / "bin" / "check-drift"
    loader = importlib.machinery.SourceFileLoader("check_drift", str(path))
    spec = importlib.util.spec_from_loader("check_drift", loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lane_checks(cd) -> None:
    import loam_engineer as eng
    asked = []
    eng.engineer_choice = lambda project, settings=None: {"runtime": "claude", "model": "fable"}
    eng.platform_project = lambda: None
    cd.sess.effective_model = lambda ws: (asked.append(ws.name) or
                                          ("claude-fable-5-2", "s.jsonl", None))
    cd.sess.model_verdict = lambda configured, seen, chosen: (
        ("ok", "") if configured in seen[0] else ("drift", ""))
    cd.brk.chosen_model = lambda stem: None
    prov = type("P", (), {"REVIEWER_MODEL": "fable"})

    cd.loam_profile.reviewer_provider = lambda: "antigravity"
    cd.loam_profile.reviewer_choice = lambda model, *a, **k: ("gemini-4-hydrogen-high", None)
    findings: list = []
    notes = cd.check_lane_models(findings, [], prov)
    check("the reviewer on Antigravity is not compared with a Claude session",
          "reviewer" not in asked and not findings, repr((asked, findings)))
    check("...and the note says where it runs without Claude-centric phrasing",
          any("reviewer: on Gemini" in n and "no Claude family" not in n for n in notes),
          repr(notes))

    # Non-Claude personas name their actual provider (never hardcoded to Codex).
    import tempfile, shutil
    tmp_labs = Path(tempfile.mkdtemp(prefix="loam-cd-labs-"))
    saved_labs = cd.AI_LABS
    try:
        cd.AI_LABS = tmp_labs
        for name, prov_id in (("gem", "antigravity"), ("oc", "opencode"), ("gpt", "codex")):
            d = tmp_labs / name
            d.mkdir()
            (d / "agent.json").write_text(json.dumps({"name": name, "provider": prov_id}))
        prov_with_settings = type("P", (), {"REVIEWER_MODEL": "fable",
                                            "settings": staticmethod(lambda _ws: {"model": "fable"})})
        p_findings: list = []
        p_notes = cd.check_lane_models(p_findings, ["gem", "oc", "gpt"], prov_with_settings)
        check("check_lane_models names Gemini, OpenCode, and ChatGPT accurately",
              any("gem: wakes and crons run on Gemini" in n for n in p_notes)
              and any("oc: wakes and crons run on OpenCode" in n for n in p_notes)
              and any("gpt: wakes and crons run on ChatGPT" in n for n in p_notes),
              repr(p_notes))
    finally:
        cd.AI_LABS = saved_labs
        shutil.rmtree(tmp_labs, ignore_errors=True)

    cd.loam_profile.reviewer_provider = lambda: "claude-code"
    cd.loam_profile.reviewer_choice = lambda model, *a, **k: ("opus", None)
    findings = []
    cd.check_lane_models(findings, [], prov)
    check("the reviewer on Claude Code still is",
          [f[0] for f in findings] == ["reviewer effective model"], repr(findings))


def main() -> int:
    cd = load()
    lane_checks(cd)

    # Quiet mode must identify the differing item in a single line.
    diff = ("rendered from role.md @ aaa; the source is now @ bbb. Re-render.\n"
            "--- live:x\n+++ generator\n@@ -24,2 +24,3 @@\n same\n+- **New line.**")
    line = cd.one_line(diff)
    check("--quiet: a moved source and its diff are one line",
          line == "rendered from role.md @ aaa; the source is now @ bbb: +1/-0 "
                  "line(s) against the generator from line 24, first +- **New line.**",
          repr(line))
    check("--quiet: a message alone is its first line",
          cd.one_line("\nfirst\nsecond") == "first", cd.one_line("\nfirst\nsecond"))
    check("--quiet: a long line is cut", len(cd.one_line("x" * 500)) == 240)

    print(f"\n{'OK' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
