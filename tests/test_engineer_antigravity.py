#!/usr/bin/env python3
"""Exercise project-engineer launch, provider errors and continuation against a stub
Antigravity CLI.

Run: python3 tests/test_engineer_antigravity.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import loam_agy_job as aj  # noqa: E402
import loam_antigravity as agy  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_worktree as wt  # noqa: E402

AGENTS = Path(__file__).resolve().parent.parent
fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:60} {got!r}"[:220]
          + ("" if ok else f"   want {want!r}"))


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


job = load("engineer_job_under_test_agy", AGENTS / "bin" / "engineer-job")
drift = load("check_drift_under_test_agy", AGENTS / "bin" / "check-drift")
root = Path(tempfile.mkdtemp(prefix="loam-engineer-agy-"))


def project(record: dict) -> eng.Project:
    return eng.Project(record.get("name", "p"), root, root / "jobs",
                       platform=False, record=record)


def stub(body: str) -> Path:
    path = root / f"agy-stub-{len(list(root.glob('agy-stub-*')))}"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def event(obj: dict) -> str:
    return "echo '" + json.dumps(obj) + "'\n"


# Sample of the model list emitted by provider version 1.5.9.
MODELS_TEXT = ("Fetching available models...\n"
               "gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\n"
               "gemini-4-hydrogen-xhigh\tGemini 4 Hydrogen (XHigh)\n"
               "gemini-pro-orchestrator\tOrchestrator (Carbon)\n"
               "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
               "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
               "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n")

# One step as the wire carries it (1.5.9): under its own key.
def step(index, stype, state, **rest) -> dict:
    return {"event": "step_update", "step_update": {
        "conversation_id": "C-1", "step_index": index, "state": state,
        "step_type": stype, **rest}}


try:
    # -- the setting -------------------------------------------------------
    check("record runtime antigravity", project({"runtime": "antigravity"}).runtime,
          "antigravity")
    loam = eng.Project("Loam", root, root / "jobs", platform=True,
                       record={"runtime": "antigravity"})
    check("platform engineer: Claude Code with no setting, whatever its record says",
          loam.runtime, "claude")
    check("nothing defaults to it", eng.DEFAULT_RUNTIME, "codex")
    check("built-in: the trial's model, no separate effort",
          eng.builtin_choice("antigravity"), ("gemini-4-hydrogen-high", None))
    check("the page's id", eng.PROVIDER_OF["antigravity"], "antigravity")
    choice = eng.engineer_choice(project({"runtime": "codex"}),
                                 {"projects": {"p": {"provider": "antigravity",
                                                     "model": "gemini-4-hydrogen-xhigh"}}})
    check("a setting moves a Codex record to agy, with its model",
          (choice["runtime"], choice["model"], choice["source"]),
          ("antigravity", "gemini-4-hydrogen-xhigh", "own"))
    # The platform provider is independent of the project default.
    choice = eng.engineer_choice(loam, {"projects": {"Loam": {"provider": "antigravity"}}})
    check("Loam's own setting: antigravity", (choice["runtime"], choice["model"]),
          ("antigravity", eng.AGY_ENGINEER_MODEL))
    choice = eng.engineer_choice(loam, {"default": {"provider": "antigravity"}})
    check("...the default is never Loam's", (choice["runtime"], choice["source"]),
          ("claude", "automatic"))

    # -- the models --------------------------------------------------------
    models = agy.parse_models(MODELS_TEXT)
    check("models: every tab-separated id, none of the header",
          [m["id"] for m in models],
          ["gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh",
           "gemini-pro-orchestrator", "gemini-3.8-flash-low",
           "claude-opus-5-5-high", "gpt-oss-120b-medium"])
    check("models: the name after the tab", models[0]["name"], "Gemini 4 Hydrogen (High)")
    check("level: carried by -high, -xhigh",
          (agy.carries_level("gemini-4-hydrogen-high"),
           agy.carries_level("gemini-4-hydrogen-xhigh"),
           agy.carries_level("gemini-pro-orchestrator"),
           agy.carries_level("gemini-4-hydrogen"), agy.carries_level(None)),
          (True, True, False, False, False))
    persona = agy.argv("hi", None, "gemini-4-hydrogen-low", "xhigh")
    check("persona argv: no --effort beside an id that carries one",
          "--effort" in persona, False)
    persona = agy.argv("hi", None, "gemini-4-hydrogen", "high")
    check("persona argv: --effort beside a family id",
          persona[-2:], ["--effort", "high"])

    check("drift: antigravity with the built-in listed is clean",
          drift.runtime_findings(project({"runtime": "antigravity"}), models)
          if Path(agy.AGY).exists() else [], [])
    found = drift.runtime_findings(project({"runtime": "antigravity"}),
                                   [{"id": "gemini-0"}])
    check("drift: an unlisted built-in is named",
          any("AGY_ENGINEER_MODEL" in f for f in found), True)

    # -- the persona translation, on the wire's shape ----------------------
    t = agy.Translator("s1")
    events = []
    for line in ({"event": "init", "conversation_id": "C-1", "init": {"model": "m"}},
                 step(1, "tool", "ACTIVE", tool_name="run_command",
                      tool_info={"name": "run_command",
                                 "parameters": {"CommandLine": "ls"}}),
                 step(1, "tool", "DONE", tool_name="run_command",
                      tool_info={"name": "run_command",
                                 "parameters": {"CommandLine": "ls"}, "output": "a"}),
                 step(2, "agent_response", "ACTIVE", text_delta="He"),
                 step(2, "agent_response", "DONE", text_delta="y")):
        events += t.feed(line)
    calls = [b for e in events if e["type"] == "assistant"
             for b in e["message"]["content"] if b["type"] == "tool_use"]
    check("translator: a nested step's tool call, with its parameters",
          calls and calls[0]["input"], {"CommandLine": "ls"})
    texts = [b["text"] for e in events if e["type"] == "assistant"
             for b in e["message"]["content"] if b["type"] == "text"]
    check("translator: a nested step's text", texts, ["Hey"])
    check("translator: the conversation", t.conversation_id, "C-1")

    # -- the instructions --------------------------------------------------
    ws = root / "tree"
    (ws / ".git").mkdir(parents=True)
    (ws / "CLAUDE.md").write_text("@role.md\n\n@project.md\n")
    (ws / "role.md").write_text("ROLE TEXT\n")
    (ws / "project.md").write_text("PROJECT TEXT\n")
    text = aj.instructions(ws)
    check("instructions: Antigravity's line first", text.startswith(aj.PROVIDER_LINE), True)
    check("instructions: the role's and project's text",
          ("ROLE TEXT" in text, "PROJECT TEXT" in text), (True, True))
    message = aj.compose(text, "THE PROMPT")
    check("message: instructions, then the prompt",
          message.index("ROLE TEXT") < message.index("THE PROMPT"), True)

    # -- the command line --------------------------------------------------
    jd = root / "job"
    jd.mkdir()
    argv = aj.argv(prompt="P", job_dir=jd, conversation=None)
    check("argv: print mode, stream-json, no approvals",
          (argv[0], argv[1], "stream-json" in argv,
           "--dangerously-skip-permissions" in argv), (agy.AGY, "--print=P", True, True))
    check("argv: the built-in model", argv[argv.index("--model") + 1],
          eng.AGY_ENGINEER_MODEL)
    check("argv: no --effort beside it", "--effort" in argv, False)
    check("argv: the job directory added", argv[argv.index("--add-dir") + 1], str(jd))
    check("argv: a fresh job names no conversation", "--conversation" in argv, False)
    cont = aj.argv(prompt="P", job_dir=jd, conversation="C-9",
                   model="gemini-4-hydrogen", effort="high")
    check("argv: continuation resumes its conversation",
          cont[cont.index("--conversation") + 1], "C-9")
    check("argv: a family id takes the effort", cont[cont.index("--effort") + 1], "high")
    check("launched_model reads it back",
          job.launched_model(argv), (eng.AGY_ENGINEER_MODEL, None))
    short = aj.prompt_arg(jd, "short")
    check("prompt: short is inline, and kept", (short, (jd / aj.PROMPT_FILE).read_text()),
          ("short", "short"))
    long = aj.prompt_arg(jd, "x" * (agy.ARG_MAX_CHARS + 1))
    check("prompt: long is a pointer to the job's copy",
          str(jd / aj.PROMPT_FILE) in long and len(long) < 1000, True)

    env = aj.env({"GEMINI_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t", "A": "1"})
    check("env: API key and Claude login out",
          ("GEMINI_API_KEY" in env, "CLAUDE_CODE_OAUTH_TOKEN" in env, env["A"]),
          (False, False, "1"))
    check("env: without command_scratch, no bash handoff shim",
          ("LOAM_COMMAND_SCRATCH" in env, "LOAM_COMMAND_PATH_SHIM" in env),
          (False, False))
    senv = aj.env({"PATH": "/usr/bin:/bin", "LOAM_WALL_PATH": "/usr/bin:/bin"},
                  command_scratch=jd / "scratch")
    check("env: with command_scratch, shim leads PATH and LOAM_WALL_PATH",
          (senv["PATH"].split(":")[0], senv["LOAM_WALL_PATH"].split(":")[0],
           senv["LOAM_COMMAND_SCRATCH"], senv["LOAM_COMMAND_STREAM"]),
          (str(aj.SHIM_DIR), str(aj.SHIM_DIR), str(jd / "scratch"), "1"))

    # -- engineer lane MCP servers -----------------------------------------
    mcp_path = aj.write_mcp_config(jd, {
        "google": {"command": "/bin/sh", "args": ["-c", "exec python3 google_mcp.py"],
                   "env": {"LOAM_LANE": "engineer"}, "timeout": 30000},
        "remote": {"type": "http", "url": "http://127.0.0.1:9999/mcp"},
    })
    check("mcp: writes job_dir/.agents/mcp_config.json with 0600 mode",
          (mcp_path, mcp_path.stat().st_mode & 0o777, mcp_path.parent.stat().st_mode & 0o777),
          (jd / ".agents" / "mcp_config.json", 0o600, 0o700))
    mcp_doc = json.loads(mcp_path.read_text())["mcpServers"]
    check("mcp: translates stdio, env, timeoutSeconds and http serverUrl",
          (mcp_doc["google"], mcp_doc["remote"]),
          ({"command": "/bin/sh", "args": ["-c", "exec python3 google_mcp.py"],
            "env": {"LOAM_LANE": "engineer"}, "timeoutSeconds": 30},
           {"serverUrl": "http://127.0.0.1:9999/mcp"}))
    check("mcp: empty servers removes stale config",
          (aj.write_mcp_config(jd, {}), mcp_path.exists()), (None, False))

    # -- the stream --------------------------------------------------------
    usage = {"input_tokens": 100, "output_tokens": 7, "thinking_tokens": 3,
             "cache_read_tokens": 40, "total_tokens": 107}
    good = stub(
        event({"event": "init", "conversation_id": "C-1",
               "init": {"model": "gemini-4-hydrogen-high"}})
        + event(step(0, "user_input", "DONE"))
        + event(step(1, "tool", "ACTIVE", tool_name="run_command"))
        + event(step(1, "tool", "DONE", tool_name="run_command"))
        + event(step(2, "agent_response", "ACTIVE", text_delta="o"))
        + event(step(2, "agent_response", "DONE", text_delta="k",
                     usage={"input_tokens": 60, "output_tokens": 5,
                            "thinking_tokens": 2, "cache_read_tokens": 30}))
        + event({"event": "result", "result": {
            "conversation_id": "C-1", "status": "SUCCESS", "response": "ok",
            "num_turns": 1, "usage": usage}}))
    seen = []
    rc, run, timed_out = aj.run([str(good)], str(ws), 30, jd, jd / "err",
                                on_thread=seen.append)
    check("run: exit 0, not timed out, no failure", (rc, timed_out, run.failed),
          (0, False, None))
    check("run: conversation reported once", seen, ["C-1"])
    check("run: round trips = tool steps + replies",
          (run.tool_calls, run.responses, run.round_trips), (1, 1, 2))
    check("run: usage is this run's steps, not the conversation's result",
          (run.usage, run.conversation_usage["input_tokens"]),
          ({"input_tokens": 60, "cache_read_tokens": 30,
            "output_tokens": 5, "thinking_tokens": 2}, 100))
    check("run: model from init", run.model, "gemini-4-hydrogen-high")
    check("run: stream on disk, every line",
          len((jd / aj.STREAM).read_text().splitlines()), 7)
    check("usage text: tokens, no dollars", "no dollar cost" in aj.usage_text(run), True)

    bad = stub(event({"event": "result", "result": {
        "conversation_id": "", "status": "ERROR", "response": "",
        "error": "invalid model selection"}}) + "exit 1\n")
    rc, run, _ = aj.run([str(bad)], str(ws), 30, jd, jd / "err")
    check("an ERROR result: exit 1 and its error", (rc, run.failed),
          (1, "invalid model selection"))
    check("an ERROR result that is not quota is not called quota", run.quota, False)
    quota = stub(event({"event": "result", "result": {
        "status": "ERROR", "error": "RESOURCE_EXHAUSTED: You have exhausted your capacity"}})
        + "exit 1\n")
    rc, run, _ = aj.run([str(quota)], str(ws), 30, jd, jd / "err")
    check("a quota error is named as one", run.quota, True)
    # An unrelated side call's failure must not override the job model's result.
    side = ("API error (attempt 1): UNAVAILABLE (code 503): No capacity available "
            "for model gemini-4-hydrogen-high on the server")
    check("side call: a 503 naming another model is the side call's",
          aj.side_call_failure(side, "claude-opus-5-5-high"), "gemini-4-hydrogen-high")
    check("side call: a 503 naming the job's own model is the job's",
          aj.side_call_failure(side, "gemini-4-hydrogen-high"), None)
    check("side call: the same model without its level is the job's",
          aj.side_call_failure(side.replace("-high on", " on"), "gemini-4-hydrogen-high"),
          None)
    check("side call: a 503 naming no model is the job's",
          aj.side_call_failure("UNAVAILABLE (code 503)", "claude-opus-5-5-high"), None)
    check("side call: a non-transient error is the job's",
          aj.side_call_failure("invalid model selection for model gemini-x",
                               "claude-opus-5-5-high"), None)
    silent = stub(event({"event": "init", "conversation_id": "C-2", "init": {}}))
    rc, run, _ = aj.run([str(silent)], str(ws), 30, jd, jd / "err")
    check("no result event: a failure even on exit 0",
          (rc, run.failed is not None), (0, True))
    other = stub(event({"event": "init", "conversation_id": "C-new", "init": {}})
                 + event({"event": "result", "result": {
                     "conversation_id": "C-new", "status": "SUCCESS"}}))
    rc, run, _ = aj.run([str(other)], str(ws), 30, jd, jd / "err", resumed="C-old")
    check("a resume onto a new conversation: a failure",
          (run.resumed_other, "C-old" in (run.failed or "")), (True, True))

    # -- stale vs genuine trajectory errors (agy 1.5.12 fixtures) ----------
    def step_for(cid, index, stype, state, **rest) -> dict:
        return {"event": "step_update", "step_update": {
            "conversation_id": cid, "step_index": index, "state": state,
            "step_type": stype, **rest}}

    quota_msg = ("Individual quota reached. Please upgrade your subscription "
                 "to increase your limits. Resets in 48h4m25s.")
    agy_err_line = (
        'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): '
        + quota_msg
        + '","status":"RESOURCE_EXHAUSTED","error_code":429,"code_kind":"http",'
        '"retryable":true,"error_id":"conv-err-7"}'
    )
    check("stderr_has_error: benign idle wait and empty stderr are clean",
          (aj.stderr_has_error(""),
           aj.stderr_has_error("root agent idle; waiting for 1 background task(s) to finish\n"),
           aj.stderr_has_error("warning: run ended with no output and no recorded error\n")),
          (False, False, False))
    check("stderr_has_error: error:/AGY_ERROR:/quota lines are errors",
          (aj.stderr_has_error(f"error: {quota_msg}\n"),
           aj.stderr_has_error(f"{agy_err_line}\n"),
           aj.stderr_has_error("root agent idle; waiting for 1 background task(s) to finish\n"
                               "error: interrupted\n")),
          (True, True, True))

    # 1. Resumed run that did real work and exited 0 with no refusal on stderr,
    # while agy's result carried an earlier refusal from the same conversation.
    stale_resumed = stub(
        event({"event": "init", "conversation_id": "C-stale",
               "init": {"model": "gemini-4-hydrogen-high"}})
        + event(step_for("C-stale", 8, "user_input", "DONE"))
        + event(step_for("C-stale", 430, "tool", "DONE", tool_name="write_file"))
        + event(step_for("C-stale", 433, "agent_response", "DONE",
                         usage={"input_tokens": 2643, "output_tokens": 1164,
                                "thinking_tokens": 122, "cache_read_tokens": 99354}))
        + event({"event": "result", "result": {
            "conversation_id": "C-stale", "status": "ERROR",
            "response": "Finished all requested changes and wrote the receipt.",
            "error": quota_msg, "duration_seconds": 5250.8, "num_turns": 4,
            "finished_reason": "error"}})
        + "echo 'root agent idle; waiting for 1 background task(s) to finish' >&2\n"
        + "exit 0\n")
    rc, run, _ = aj.run([str(stale_resumed)], str(ws), 30, jd, jd / "err",
                        resumed="C-stale")
    check("stale resumed refusal: exit 0, not failed, not quota, stale kept",
          (rc, run.failed, run.quota, run.stale_error, run.error_steps,
           run.responses_after_error),
          (0, None, False, quota_msg, 0, 1))
    check("stale resumed refusal: outcome is completed",
          job.antigravity_outcome(rc, run, "gemini-4-hydrogen-high", True),
          ("completed", ""))

    # 2. Resumed run with stale refusal and empty stderr.
    stale_empty_stderr = stub(
        event({"event": "init", "conversation_id": "C-stale",
               "init": {"model": "gemini-4-hydrogen-low"}})
        + event(step_for("C-stale", 434, "user_input", "DONE"))
        + event(step_for("C-stale", 435, "system_message", "DONE"))
        + event(step_for("C-stale", 438, "agent_response", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-stale", "status": "ERROR",
            "response": "Already landed.", "error": quota_msg,
            "num_turns": 5, "finished_reason": "error"}})
        + "exit 0\n")
    rc, run, _ = aj.run([str(stale_empty_stderr)], str(ws), 30, jd, jd / "err",
                        resumed="C-stale")
    check("stale resumed refusal with empty stderr: cleared, system_message silent",
          (rc, run.failed, run.quota, run.tool_calls, run.responses),
          (0, None, False, 0, 1))

    # 3. Genuine immediate refusal on a resumed conversation (exit 3 + AGY_ERROR + error_message).
    genuine_immediate = stub(
        event({"event": "init", "conversation_id": "C-stale",
               "init": {"model": "gemini-4-hydrogen-high"}})
        + event(step_for("C-stale", 5, "user_input", "DONE"))
        + event(step_for("C-stale", 6, "system_message", "DONE"))
        + event(step_for("C-stale", 7, "error_message", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-stale", "status": "ERROR", "response": "",
            "error": quota_msg, "duration_seconds": 62.9, "num_turns": 3,
            "finished_reason": "error"}})
        + f"echo 'error: {quota_msg}' >&2\n"
        + f"echo '{agy_err_line}' >&2\n"
        + "exit 3\n")
    rc, run, _ = aj.run([str(genuine_immediate)], str(ws), 30, jd, jd / "err",
                        resumed="C-stale")
    check("genuine immediate refusal: exit 3, quota=True, failed kept, not stale",
          (rc, run.quota, run.failed, run.stale_error, run.error_steps,
           run.responses_after_error, run.tool_calls),
          (3, True, quota_msg, None, 1, 0, 0))
    check("genuine immediate refusal: outcome names out of quota",
          job.antigravity_outcome(rc, run, "gemini-4-hydrogen-high", False)[0],
          f"exited 3 (antigravity: out of quota: {quota_msg})")

    # 4. Genuine mid-run refusal AFTER real work (exit 3 + AGY_ERROR + trailing error_message).
    midrun_msg = ("Individual quota reached. Please upgrade your subscription "
                  "to increase your limits. Resets in 63h42m1s.")
    midrun_err = (
        'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): '
        + midrun_msg
        + '","status":"RESOURCE_EXHAUSTED","error_code":429,"code_kind":"http",'
        '"retryable":true,"error_id":"conv-err-185"}'
    )
    genuine_midrun = stub(
        event({"event": "init", "conversation_id": "C-mid",
               "init": {"model": "gemini-4-hydrogen-high"}})
        + event(step_for("C-mid", 0, "user_input", "DONE"))
        + event(step_for("C-mid", 182, "agent_response", "DONE"))
        + event(step_for("C-mid", 183, "tool", "DONE", tool_name="read_file"))
        + event(step_for("C-mid", 184, "tool", "DONE", tool_name="run_command"))
        + event(step_for("C-mid", 185, "error_message", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-mid", "status": "ERROR",
            "response": "Partial work before truncation",
            "error": midrun_msg, "num_turns": 1, "finished_reason": "error"}})
        + "echo 'root agent idle; waiting for 1 background task(s) to finish' >&2\n"
        + f"echo 'error: {midrun_msg} (response may be truncated)' >&2\n"
        + f"echo '{midrun_err}' >&2\n"
        + "exit 3\n")
    rc, run, _ = aj.run([str(genuine_midrun)], str(ws), 30, jd, jd / "err")
    check("genuine mid-run refusal: exit 3, quota=True even after real work",
          (rc, run.quota, run.failed, run.stale_error, run.responses,
           run.error_steps, run.responses_after_error),
          (3, True, midrun_msg, None, 1, 1, 0))

    # 5. Each individual guard protects against misclassifying a real refusal:
    # (a) trailing error_message (even if exit 0 and clean stderr, or only subagent replied after)
    rc0_trailing_err = stub(
        event({"event": "init", "conversation_id": "C-g1", "init": {}})
        + event(step_for("C-g1", 1, "agent_response", "DONE"))
        + event(step_for("C-g1", 2, "error_message", "DONE"))
        + event(step_for("C-g1", 3, "agent_response", "DONE",
                         subagent_info={"id": "sub-1", "name": "helper"}))
        + event({"event": "result", "result": {
            "conversation_id": "C-g1", "status": "ERROR",
            "error": quota_msg, "finished_reason": "error"}})
        + "exit 0\n")
    rc, run, _ = aj.run([str(rc0_trailing_err)], str(ws), 30, jd, jd / "err")
    check("guard: trailing error_message (even with subagent reply) stays quota",
          (rc, run.quota, run.stale_error), (0, True, None))

    # (b) error on this run's own stderr (even if exit 0 and root agent_response ran)
    rc0_stderr_err = stub(
        event({"event": "init", "conversation_id": "C-g2", "init": {}})
        + event(step_for("C-g2", 1, "agent_response", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-g2", "status": "ERROR",
            "error": quota_msg, "finished_reason": "error"}})
        + f"echo '{agy_err_line}' >&2\n"
        + "exit 0\n")
    rc, run, _ = aj.run([str(rc0_stderr_err)], str(ws), 30, jd, jd / "err",
                        resumed="C-g2")
    check("guard: AGY_ERROR on stderr keeps refusal even on exit 0",
          (rc, run.quota, run.stale_error), (0, True, None))

    # (c) interrupted result is never treated as stale
    rc0_interrupted = stub(
        event({"event": "init", "conversation_id": "C-g3", "init": {}})
        + event(step_for("C-g3", 1, "agent_response", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-g3", "status": "ERROR",
            "error": "interrupted", "finished_reason": "interrupted"}})
        + "exit 0\n")
    rc, run, _ = aj.run([str(rc0_interrupted)], str(ws), 30, jd, jd / "err",
                        resumed="C-g3")
    check("guard: interrupted result is never treated as stale",
          (rc, run.failed, run.stale_error), (0, "interrupted", None))

    # (d) fresh run with no prior conversation and no error_message step is NOT stale
    fresh_rc0_err = stub(
        event({"event": "init", "conversation_id": "C-fresh", "init": {}})
        + event(step_for("C-fresh", 1, "agent_response", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-fresh", "status": "ERROR",
            "error": quota_msg, "finished_reason": "error"}})
        + "exit 0\n")
    rc, run, _ = aj.run([str(fresh_rc0_err)], str(ws), 30, jd, jd / "err")
    check("guard: fresh run with no error_message step is not treated as stale",
          (rc, run.quota, run.stale_error), (0, True, None))

    # (e) mid-run transient error followed by real recovery (root agent_response), exit 0, clean stderr
    recovered_midrun = stub(
        event({"event": "init", "conversation_id": "C-rec", "init": {}})
        + event(step_for("C-rec", 229, "error_message", "DONE"))
        + event(step_for("C-rec", 243, "tool", "DONE", tool_name="write_file"))
        + event(step_for("C-rec", 244, "agent_response", "DONE"))
        + event({"event": "result", "result": {
            "conversation_id": "C-rec", "status": "ERROR",
            "response": "Recovered and finished.",
            "error": "NOT_FOUND (code 404): Requested entity was not found.",
            "finished_reason": "error"}})
        + "exit 0\n")
    rc, run, _ = aj.run([str(recovered_midrun)], str(ws), 30, jd, jd / "err")
    check("recovered mid-run transient error: exit 0 + root reply clears stale error",
          (rc, run.failed, run.quota, run.error_steps, run.responses_after_error,
           "404" in (run.stale_error or "")),
          (0, None, False, 1, 1, True))

    # -- the cap and the clock ---------------------------------------------
    old_cap = eng.MAX_TURNS
    eng.MAX_TURNS = 3
    try:
        loop = stub(event({"event": "init", "conversation_id": "C-cap", "init": {}})
                    + "while true; do\n  "
                    + event(step(1, "tool", "DONE", tool_name="run_command"))
                    + "  sleep 0.05\ndone\n")
        started = time.monotonic()
        rc, run, _ = aj.run([str(loop)], str(ws), 60, jd, jd / "err")
        check("cap: ended at MAX_TURNS", (run.capped, run.round_trips), (True, 3))
        check("cap: well before the clock", time.monotonic() - started < 20, True)
    finally:
        eng.MAX_TURNS = old_cap
    hang = stub(event({"event": "init", "conversation_id": "C-hang", "init": {}})
                + "sleep 300\n")
    started = time.monotonic()
    rc, run, timed_out = aj.run([str(hang)], str(ws), 2, jd, jd / "err")
    check("clock: timed out within seconds",
          (timed_out, time.monotonic() - started < 15, run.conversation_id),
          (True, True, "C-hang"))

    # -- the wall ----------------------------------------------------------
    tree = root / "wall-tree"
    (tree / ".git").mkdir(parents=True)
    (tree / "role.md").write_text("r")
    wproj = eng.Project("w", root / "wall-canon", root / "wall-jobs",
                        platform=False, record={})
    (root / "wall-canon").mkdir()
    script = wt.wall_script(wproj, {"path": str(tree)}, jd,
                            [tree / "role.md", tree / "absent.md"])
    check("wall: the harness bound read-only",
          f"mount -o remount,bind,ro {tree / 'role.md'}" in script.replace("'", ""), True)
    check("wall: an absent path skipped", "absent.md" in script, False)
    check("wall: nothing protected by default",
          "role.md" in wt.wall_script(wproj, {"path": str(tree)}, jd), False)

    # -- a continuation ----------------------------------------------------
    cproj = eng.Project("p", root / "cp", root / "cp-jobs", platform=False,
                        record={"runtime": "antigravity"})
    parent_dir = root / "cp-jobs" / "20261115-000000-aaaaaaaa"
    parent_dir.mkdir(parents=True)
    (parent_dir / "session-id").write_text("C-cont\n")
    (parent_dir / "runtime").write_text("antigravity\n")
    (parent_dir / "result.json").write_text("{}")
    check("continuation: parent's runtime",
          job.job_runtime({"runtime": parent_dir / "runtime"}), "antigravity")
    old = aj.CONVERSATIONS
    aj.CONVERSATIONS = root / "convs"
    try:
        sid, refusal = job.resolve_continuation(cproj, "20261115-000000-aaaaaaaa")
        check("continuation: a missing conversation is refused, and where",
              (sid, refusal is not None and str(root / "convs") in refusal), (None, True))
        aj.CONVERSATIONS.mkdir()
        (aj.CONVERSATIONS / "C-cont.db").write_text("")
        check("continuation: an Antigravity parent resumes by its conversation",
              job.resolve_continuation(cproj, "20261115-000000-aaaaaaaa"),
              ("C-cont", None))
    finally:
        aj.CONVERSATIONS = old
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{'OK' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
