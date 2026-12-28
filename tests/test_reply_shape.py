#!/usr/bin/env python3
"""Verify reply-shape persona text, skills, OpenCode persona/engineer split,
and dangling conversation.md symlink cleanup across all four provider lanes."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_antigravity as agy
import loam_broker as broker
import loam_codex as codex
import loam_loading as loading
import loam_opencode as opencode
import loam_opencode_job as oc_job
import loam_update as update

passed = 0
failed = 0


def check(label: str, cond: bool, detail: object = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"PASS  {label}")
    else:
        failed += 1
        print(f"FAIL  {label}: {detail}")


# 1. Persona text carries exact approved sentences and reaches every provider lane.
loam_text = (AGENTS / "docs" / "persona" / "loam.md").read_text(encoding="utf-8")
SENTENCE_A = (
    "How they like to be answered, for each kind of question, is part of that "
    "reading. When a reply plainly lands or plainly misses, write down what you "
    "learned in the same turn. Learn this by watching. Only when they are stuck "
    "and cannot say what they want, show two shapes and let them choose."
)
SENTENCE_B = (
    "A short, open question asked out of curiosity is an opening into a subject, "
    "not a request for a small answer: answer what they would ask if they knew a "
    "little more, and when the subject has a structure, draw it."
)
SENTENCE_CALENDAR = (
    "Your calendar is your own: from any conversation or run you can schedule "
    "yourself another, once or on a rhythm, with a purpose of its own "
    "(`loam-what-you-can-reach` says how). Nothing you say you will do later "
    "happens unless a run does it."
)
check("docs/persona/loam.md carries understanding sentences verbatim", SENTENCE_A in loam_text)
check("docs/persona/loam.md carries curiosity/structure sentence verbatim", SENTENCE_B in loam_text)
check("docs/persona/loam.md carries calendar/scheduling paragraph verbatim", SENTENCE_CALENDAR in loam_text)
check("docs/persona/loam.md keeps 'and no more'", "and no more." in loam_text)
check("loam_update agents trigger watches docs/persona/",
      "docs/persona/" in update.TRIGGERS["agents"]["dirs"])

# Render across all 4 providers in a scratch workspace.
prov_loader = importlib.machinery.SourceFileLoader("prov_rs", str(AGENTS / "bin" / "provision"))
prov_spec = importlib.util.spec_from_loader(prov_loader.name, prov_loader)
prov = importlib.util.module_from_spec(prov_spec)
prov_loader.exec_module(prov)

with tempfile.TemporaryDirectory(prefix="loam-reply-shape-") as td:
    ws = Path(td) / "maren"
    ws.mkdir()
    (ws / "soul.md").write_text("# Maren\n", encoding="utf-8")
    (ws / "understanding.md").write_text("# Understanding\n", encoding="utf-8")
    (ws / "map.md").write_text("# Map\n", encoding="utf-8")
    (ws / "agent.json").write_text(json.dumps({"name": "maren", "display": "Maren"}) + "\n", encoding="utf-8")

    # Seed legacy dangling symlink before render_persona_loading.
    styles = ws / ".claude" / "output-styles"
    styles.mkdir(parents=True)
    conv_link = styles / "conversation.md"
    os.symlink("../../_active.md", conv_link)
    check("fixture starts with dangling conversation.md symlink",
          conv_link.is_symlink() and not conv_link.exists())

    prov.render_persona_loading(ws, "Maren")

    check("provision removes retired conversation.md symlink",
          not conv_link.exists() and not conv_link.is_symlink())
    check("provision keeps none.md output style",
          (styles / "none.md").read_text(encoding="utf-8") == prov.NONE_STYLE)

    # A real hand-written file at conversation.md is never unlinked.
    conv_link.write_text("# custom\n", encoding="utf-8")
    prov.render_persona_loading(ws, "Maren")
    check("provision does not unlink a regular file at conversation.md",
          conv_link.is_file() and not conv_link.is_symlink())

    # Claude Code imports docs/persona/loam.md via CLAUDE.md.
    claude_txt = (ws / "CLAUDE.md").read_text(encoding="utf-8")
    check("Claude lane imports docs/persona/loam.md", f"@{loading.LOAM_TEXT}" in claude_txt)

    # Codex rendered instructions contain all required sentences.
    codex_txt = codex.instructions(ws)
    check("Codex lane renders reply-shape and calendar sentences",
          SENTENCE_A in codex_txt and SENTENCE_B in codex_txt and SENTENCE_CALENDAR in codex_txt)

    # Antigravity rendered rules contain all required sentences.
    agy_parts = agy.render_rule_files(ws)
    agy_joined = "\n".join(text for _, text in agy_parts)
    check("Antigravity lane renders reply-shape and calendar sentences",
          SENTENCE_A in agy_joined and SENTENCE_B in agy_joined and SENTENCE_CALENDAR in agy_joined)

    # OpenCode rendered instructions contain all required sentences, and config uses custom persona agent.
    oc_txt = opencode.instructions(ws)
    check("OpenCode lane renders reply-shape and calendar sentences",
          SENTENCE_A in oc_txt and SENTENCE_B in oc_txt and SENTENCE_CALENDAR in oc_txt)
    oc_cfg = json.loads(prov.opencode_config("maren", ws))
    check("OpenCode persona config sets default_agent to loam-persona",
          oc_cfg.get("default_agent") == opencode.PERSONA_AGENT)
    check("OpenCode persona agent carries neutral base prompt",
          oc_cfg.get("agents", {}).get(opencode.PERSONA_AGENT, {}).get("system") == opencode.PERSONA_PROMPT)
    eng_cfg = oc_job.engineer_overlay(Path(td) / "eng.md")
    check("OpenCode engineer overlay keeps built-in coding prompt (no default_agent/agents override)",
          "default_agent" not in eng_cfg and "agents" not in eng_cfg and "agent" not in eng_cfg)

# 3 & 4. Skills updated.
vis_skill = (AGENTS / "docs" / "library" / "skills" / "loam-inline-visuals" / "SKILL.md").read_text(encoding="utf-8")
check("loam-inline-visuals drops 'Otherwise write prose' framing",
      "Otherwise write prose" not in vis_skill and "carries what prose cannot" not in vis_skill)
check("loam-inline-visuals carries principles-first framing and preview pointer",
      "**How it appears.**" in vis_skill
      and "**What a visual is for.**" in vis_skill
      and "**How to think about one.**" in vis_skill
      and "**You can look.**" in vis_skill
      and "When, what and whether to draw is yours to judge." in vis_skill)

ctx_skill = (AGENTS / "docs" / "library" / "skills" / "loam-bringing-context-from-another-ai" / "SKILL.md").read_text(encoding="utf-8")
check("loam-bringing-context-from-another-ai treats other AI's answer shape as evidence for both routes",
      "pasted answer" in ctx_skill and "unpacked export" in ctx_skill and "understanding.md" in ctx_skill)

# 6. Broker PROVIDER_ABOUT carries Codex's plain line without model names or numbers.
codex_about = broker.PROVIDER_ABOUT["codex"]
check("broker PROVIDER_ABOUT['codex'] carries plain guidance line",
      "Answers briefly; suits building more than learning or long explanations." in codex_about)
check("broker PROVIDER_ABOUT['codex'] has no model names or digits",
      not any(ch.isdigit() for ch in codex_about)
      and "gpt-" not in codex_about.lower()
      and "luna" not in codex_about.lower())

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
