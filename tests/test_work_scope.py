#!/usr/bin/env python3
"""Work-only models and the work scope (lib/loam_work_scope.py), by causing them.

Every catalog here is a fixture: no source is asked anything, nothing is
started, no token exists. The threads are the sealed suite's own.

Run: python3 tests/run-all test_work_scope.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys

# The tier-down quota retry is off by default since 2026-12-13 (the tier is
# never lowered to save quota; bin/engineer-job `quota_fallback`). These
# checks exercise the mechanism, kept behind its switch.
__import__("os").environ["LOAM_TIER_DOWN_RETRY"] = "1"
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_claude_alt as claude_alt  # noqa: E402
import loam_config  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_profile  # noqa: E402
import loam_provider_defaults as providers  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_work_scope as ws  # noqa: E402

results: list[bool] = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:<78}"
          + ("" if ok else f" got={got!r} want={want!r}"))


# The OpenCode catalog as Loam keeps it, with two Houshcode backends and an
# official one. `hooshcode/glm-old` is a stale id: picked once, listed no more.
CATALOG = {"connected": True, "auto_connected": True, "reason": None,
           "models": [{"id": "hooshcode/glm-5.3", "name": "Houshcode · GLM-5.3"},
                      {"id": "hooshcode-gpt/gpt-6-luna", "name": "Houshcode · GPT-6-Luna"},
                      {"id": "fireworks-ai/kimi-k3", "name": "Kimi K3"}]}
# The second Claude Code source, as its launcher would say it is ready.
ALT = {"configured": True, "ready": True, "reason": None,
       "source": "Houshcode", "prefix": "hooshcode",
       "config_dir": "/nonexistent", "launcher": "/nonexistent/claude",
       "binary": None, "version": None,
       "models": [{"id": "opus", "name": "Opus"}]}
AGENT = threads.roster()[0]
CARD = threads.AI_LABS / AGENT / "agent.json"


def set_card(**fields):
    card = json.loads(CARD.read_text())
    for key, value in fields.items():
        if value is None:
            card.pop(key, None)
        else:
            card[key] = value
    CARD.write_text(json.dumps(card))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def part_sources():
    check("A Houshcode's open models on OpenCode are work-only",
          ws.work_only("opencode", "hooshcode/glm-5.3"), "Houshcode")
    check("A ...and its GPT models", ws.work_only("opencode", "hooshcode-gpt/gpt-6-luna"),
          "Houshcode")
    check("A ...a stale id of theirs still is, by how it is written",
          ws.work_only("opencode", "hooshcode/glm-old"), "Houshcode")
    check("A an official OpenCode backend is not",
          ws.work_only("opencode", "fireworks-ai/kimi-k3"), None)
    check("A the second Claude Code source's id is work-only",
          ws.work_only("claude-code", "hooshcode/opus"), "Houshcode")
    check("A ...while an official alias is not, and costs no launcher question",
          ws.work_only("claude-code", "opus"), None)
    check("A an id on another runtime is that runtime's own",
          [ws.work_only("codex", "hooshcode/gpt"), ws.work_only(None, "hooshcode/glm-5.3")],
          [None, None])
    check("A an agent may run on OpenCode's, never on the second Claude Code source",
          [ws.agent_capable("opencode", "hooshcode/glm-5.3"),
           ws.agent_capable("claude-code", "hooshcode/opus"),
           ws.agent_capable("opencode", "fireworks-ai/kimi-k3")],
          [True, False, False])


def part_scope():
    empty = threads.create(AGENT, "Fresh work")["id"]
    meta, msgs, _ = threads.read(empty)
    check("B a new thread is unclassified", (ws.scope_of(meta), ws.verified_work(meta)),
          (None, False))
    threads.update(empty, scope="work")
    meta, _, path = threads.read(empty)
    check("B an empty thread is marked work at once, and the record says so",
          (meta["scope"], "scope: work" in path.read_text()), ("work", True))
    check("B ...it is verified work", ws.verified_work(meta), True)

    said = threads.create(AGENT, "Old chat")["id"]
    threads.append(said, "owner", "personal things", kind="message")
    try:
        threads.update(said, scope="work")
        outcome = None
    except threads.ThreadError as exc:
        outcome = (exc.status, "Confirm" in exc.message)
    check("B a thread with messages is not marked work without a confirmation",
          outcome, (409, True))
    check("B ...and stays unclassified", threads.read(said)[0]["scope"], None)
    threads.update(said, scope="personal")
    check("B marking it personal needs nothing", threads.read(said)[0]["scope"], "personal")
    threads.update(said, scope="work", scope_confirmed=True)
    check("B ...and work, once confirmed", threads.read(said)[0]["scope"], "work")
    threads.update(said, scope=None)
    meta, _, path = threads.read(said)
    check("B a cleared mark leaves nothing in the record",
          (meta["scope"], "scope:" in path.read_text()), (None, False))
    try:
        threads.update(said, scope="office")
        outcome = None
    except threads.ThreadError as exc:
        outcome = exc.status
    check("B an unknown scope is refused", outcome, 400)

    # A branch is handed its source's window: it is work only with its source.
    branch = threads.create(AGENT, "Branch")["id"]
    with threads.locked(threads.VAULT):
        meta, _, path = threads.read(branch)
        meta["branched_from"] = said
        threads._rewrite(path, meta)
    try:
        threads.update(branch, scope="work", scope_confirmed=True)
        outcome = None
    except threads.ThreadError as exc:
        outcome = exc.status
    check("B a branch of a thread that is not work cannot be marked work", outcome, 409)
    threads.update(said, scope="work", scope_confirmed=True)
    threads.update(branch, scope="work")
    check("B ...it can once its source is", ws.verified_work(threads.read(branch)[0]), True)
    threads.update(said, scope="personal")
    check("B ...and stops being verified work when its source stops",
          ws.verified_work(threads.read(branch)[0]), False)
    return empty, said


def part_refusal(work_tid, other_tid):
    with patch.object(loam_config, "CLAUDE_ALT_BIN", Path(ALT["launcher"])):
        check("C config export includes the configured second Claude launcher",
              loam_config.as_dict()["bin.claude_alt"], ALT["launcher"])
    work = ws.verified_work(threads.read(work_tid)[0])
    other = ws.verified_work(threads.read(other_tid)[0])
    check("C a work-only pick runs in a work thread",
          ws.refusal("opencode", "hooshcode/glm-5.3", work=work), None)
    why = ws.refusal("opencode", "hooshcode/glm-5.3", work=other)
    check("C ...and is refused in words in a personal one",
          bool(why and "not marked as work" in why and "hooshcode/glm-5.3" in why), True)
    check("C an official pick runs anywhere",
          ws.refusal("opencode", "fireworks-ai/kimi-k3", work=False), None)
    check("C a session bound to no thread is unclassified",
          bool(ws.session_refusal("opencode", "hooshcode/glm-5.3", None)), True)
    check("C ...one bound to a thread that is gone is too",
          bool(ws.session_refusal("opencode", "hooshcode/glm-5.3", "t-gone")), True)
    check("C ...one bound to a work thread runs",
          ws.session_refusal("opencode", "hooshcode/glm-5.3", work_tid), None)
    check("C ...one bound to a personal thread does not",
          bool(ws.session_refusal("opencode", "hooshcode/glm-5.3", other_tid)), True)


def part_routing(work_tid, other_tid):
    usual = {"provider": "claude-code", "model": "sonnet", "effort": "high"}
    set_card(work_model=None)
    meta = threads.read(work_tid)[0]
    check("D with no work model the agent's default runs in a work thread",
          ws.route(meta, AGENT, usual, threads.provider_card(AGENT)),
          ({"provider": "claude-code", "model": "sonnet", "effort": "high"}, None))
    set_card(work_model="hooshcode/glm-5.3")
    card = threads.provider_card(AGENT)
    check("D with one set, a work thread's member it sets nothing for runs on it",
          ws.route(meta, AGENT, usual, card),
          ({"provider": "opencode", "model": "hooshcode/glm-5.3", "effort": None}, None))
    pinned = dict(meta, engines={AGENT: "claude-code"}, models={AGENT: "opus"})
    check("D ...a model the owner set for the member in the thread wins",
          ws.route(pinned, AGENT, usual, card)[0]["model"], "sonnet")
    check("D ...and nowhere but a work thread is it used",
          ws.route(threads.read(other_tid)[0], AGENT, usual, card)[0]["model"], "sonnet")
    set_card(work_model="hooshcode/glm-old")
    routed, note = ws.route(meta, AGENT, usual, threads.provider_card(AGENT))
    check("D a stale work model falls back to the agent's default, saying why",
          (routed["model"], bool(note and "hooshcode/glm-old" in note
                                 and "does not list" in note)), ("sonnet", True))
    set_card(work_model={"provider": "claude-code", "model": "hooshcode/opus"})
    check("D a Claude model of the second source is never an agent's work model",
          ws.work_choice(threads.provider_card(AGENT))["provider"], None)
    set_card(work_model="hooshcode/glm-5.3")
    summary = threads.summary(work_tid)
    member = summary["members"][0]
    check("D the thread's row says it is work and what the member's work model is",
          (summary["scope"], summary["work"], member["work_model"]["model"],
           member["work_model"]["available"]),
          ("work", True, "hooshcode/glm-5.3", True))
    check("D ...and a personal thread's row offers none",
          threads.summary(other_tid)["members"][0]["work_model"], None)


def part_defaults():
    card = {"provider": "opencode", "model": "hooshcode/glm-5.3"}
    check("E a work-only model on an agent's card from before is no default anywhere",
          providers.agent_choice(card, "opencode")["model"], None)
    check("E ...an official one still is",
          providers.agent_choice({"provider": "opencode", "model": "fireworks-ai/kimi-k3"},
                                 "opencode")["model"], "fireworks-ai/kimi-k3")

    def check_fn(provider, field, value):
        return value

    try:
        loam_profile._apply_defaults({"provider": "opencode"},
                                     {"model": "hooshcode/glm-5.3"}, check_fn)
        outcome = None
    except loam_profile.ProfileError as exc:
        outcome = "work model" in exc.message
    check("E a work-only model is refused as an agent's default, pointing at work_model",
          outcome, True)
    new = loam_profile._apply_defaults({"provider": "claude-code"},
                                       {"work_model": "hooshcode-gpt/gpt-6-luna"}, check_fn)
    check("E an OpenCode work-only model is taken as the work model, the default untouched",
          (new.get("work_model"), new.get("provider"), new.get("model")),
          ("hooshcode-gpt/gpt-6-luna", "claude-code", None))
    outcomes = []
    for value in ("hooshcode/opus", "fireworks-ai/kimi-k3", "hooshcode/glm-old"):
        try:
            loam_profile._apply_defaults({}, {"work_model": value}, check_fn)
            outcomes.append(None)
        except loam_profile.ProfileError as exc:
            outcomes.append(exc.status)
    # `hooshcode/opus` as a work model is read as an OpenCode id under
    # Houshcode's prefix, which OpenCode does not list: the Claude alias has
    # no way in.
    check("E ...a Claude alias, an official model and a stale one are refused",
          outcomes, [409, 400, 409])
    check("E null clears it", "work_model" in loam_profile._apply_defaults(
        {"work_model": "hooshcode/glm-5.3"}, {"work_model": None}, check_fn), False)
    check("E wakes and scheduled runs keep it out (lane_choice)",
          loam_profile.lane_choice({"provider": "opencode", "model": "hooshcode/glm-5.3"},
                                   "fable")["model"], None)


def part_jobs(work_tid, other_tid):
    job = load("engineer_job_work_test", ROOT / "bin" / "engineer-job")
    set_card(work_model="hooshcode/glm-5.3")
    tier = {"tier": "standard", "model": "fireworks-ai/kimi-k3", "effort": None, "from": "tier"}
    work_brief = {"thread": work_tid, "briefed_by": AGENT}
    got = job.work_scoped("opencode", work_brief, tier)
    check("F a job briefed from a work thread runs on the briefing agent's work model",
          (got["model"], got["from"], got["work"]), ("hooshcode/glm-5.3", "work", True))
    check("F ...the receipt's row says so", "work model" in job.model_text(got), True)
    got = job.work_scoped("claude", work_brief, {**tier, "model": "opus"})
    check("F ...on another runtime its tier runs as set",
          (got["model"], got["from"], got["work"]), ("opus", "tier", True))
    stale = {**tier, "model": "hooshcode/glm-5.3"}
    with patch.object(job.eng, "builtin_choice", return_value=("fireworks-ai/kimi-k3", None)):
        got = job.work_scoped("opencode", {"thread": other_tid, "briefed_by": AGENT}, stale)
        check("F a job from a thread not marked work does not run on a work-only tier",
              (got["model"], got["work_refused"], got["work"]),
              ("fireworks-ai/kimi-k3", "hooshcode/glm-5.3", False))
        check("F ...and its receipt row says what was passed over",
              "is work-only" in job.model_text(got), True)
        got = job.work_scoped("opencode", {"thread": "", "briefed_by": AGENT}, stale)
        check("F ...nor does a job with no thread", got["model"], "fireworks-ai/kimi-k3")
        forged = {"thread": other_tid, "briefed_by": AGENT, "scope": "work"}
        check("F ...a brief's own word is not the thread's record",
              job.work_scoped("opencode", forged, stale)["work"], False)
    with patch.object(job.eng, "tier_choice",
                      return_value={"tier": "quick", "model": "hooshcode/glm-5.3",
                                    "effort": None, "from": "tier"}):
        down, why = job.quota_fallback(None, "opencode", {**tier, "work": False})
        check("F a quota retry is not made on a work-only tier outside work",
              (down, "work-only" in why), (None, True))
        down, _ = job.quota_fallback(None, "opencode", {**tier, "work": True})
        check("F ...and is inside it", down["model"], "hooshcode/glm-5.3")


def main():
    with (patch.object(opencode, "login_state", return_value=CATALOG),
          patch.object(opencode, "read_models", return_value=CATALOG["models"]),
          patch.object(claude_alt, "status", return_value=ALT)):
        part_sources()
        work_tid, other_tid = part_scope()
        threads.update(work_tid, scope="work")
        personal = threads.create(AGENT, "Personal")["id"]
        threads.update(personal, scope="personal")
        part_refusal(work_tid, personal)
        part_routing(work_tid, personal)
        part_defaults()
        part_jobs(work_tid, personal)
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
