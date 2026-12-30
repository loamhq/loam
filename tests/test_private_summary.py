"""Exercise the private provider pipes, including cancellation of an actual child."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import loam_private_summary as summaries


async def check(root):
    program = root / "provider"
    program.write_text("""#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path
args = sys.argv[1:]

def extract_prompt():
    if "--fork-session" in args:
        return "claude-code", sys.stdin.read()
    if "fork" in args:
        return "codex", sys.stdin.read()
    if "run" in args and "--standalone" in args:
        return "opencode", args[-1]
    for a in args:
        if a.startswith("--print="):
            return "antigravity", a[len("--print="):]
    raise AssertionError(f"unknown provider args: {args}")

def emit(provider, text):
    if provider == "claude-code":
        print(json.dumps({"subtype":"success", "result":text}))
    elif provider == "codex":
        Path(args[args.index("--output-last-message")+1]).write_text(text)
    elif provider == "opencode":
        print(json.dumps({"type":"step_start","part":{"type":"step-start"}}))
        print(json.dumps({"type":"text","part":{"type":"text","text":text}}))
        print(json.dumps({"type":"step_finish","part":{"type":"step-finish","reason":"stop"}}))
    else:
        print(json.dumps({"status":"SUCCESS","response":text}))

mode = os.environ.get("SUMMARY_FIXTURE_MODE", "")
if mode:
    provider, prompt = extract_prompt()
    log_path = Path(os.environ["SUMMARY_FIXTURE_LOG"])
    calls = json.loads(log_path.read_text()) if log_path.exists() else []
    calls.append({"provider": provider, "prompt": prompt})
    log_path.write_text(json.dumps(calls))
    n = len(calls)
    over_len = int(os.environ.get("SUMMARY_FIXTURE_OVER_LEN", "8500"))
    tail = "\\nUNFINISHED: verify the north beds"
    if mode == "oversized_then_fit":
        if n == 1:
            emit(provider, ("A" * (over_len - len(tail))) + tail)
        else:
            emit(provider, f"{provider} shortened handoff{tail}")
    elif mode == "always_oversized":
        emit(provider, ("B" * (over_len - len(tail))) + tail)
    elif mode == "runaway_oversized":
        emit(provider, "R" * 100000)
    elif mode == "oversized_then_block":
        if n == 1:
            emit(provider, ("A" * (over_len - len(tail))) + tail)
        else:
            Path(os.environ["SUMMARY_FIXTURE_PID"]).write_text(str(os.getpid()))
            grand = os.environ.get("SUMMARY_FIXTURE_GRANDCHILD")
            if grand:
                kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
                Path(grand).write_text(str(kid.pid))
            time.sleep(60)
    else:
        raise AssertionError(f"unknown mode {mode}")
    sys.exit(0)

if any("block" in a for a in args):
    Path(os.environ["SUMMARY_FIXTURE_PID"]).write_text(str(os.getpid()))
    grand = os.environ.get("SUMMARY_FIXTURE_GRANDCHILD")
    if grand:
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path(grand).write_text(str(kid.pid))
    time.sleep(60)
elif "--fork-session" in args:
    assert args[args.index("--resume")+1] == "claude-parent"
    assert sys.stdin.read() == "private prompt"
    print(json.dumps({"subtype":"success", "result":"Claude handoff"}))
elif "fork" in args:
    assert args[args.index("fork")+1] == "codex-parent"
    assert sys.stdin.read() == "private prompt"
    Path(args[args.index("--output-last-message")+1]).write_text("Codex handoff")
elif "run" in args and "--standalone" in args:
    assert "--archived" in args and "--pure" not in args and "--dir" not in args
    assert os.environ.get("OPENCODE_DISABLE_PROJECT_CONFIG") == "1"
    assert "PWD" not in os.environ
    cfg = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
    assert cfg.get("default_agent") == "loam-persona"
    assert "loam-persona" in (cfg.get("agents") or {})
    assert cfg.get("permissions") == [{"action": "*", "resource": "*", "effect": "deny"}]
    assert {"action": "mcp.use", "resource": "*", "effect": "deny"} in (cfg.get("policies") or [])
    if "--fork" in args:
        assert args[args.index("--session")+1] == "ses_oc_parent"
        assert Path(os.getcwd()) == Path(os.environ["SUMMARY_EXPECT_WORKSPACE"])
        assert cfg.get("instructions") == [os.environ["SUMMARY_EXPECT_INSTR"]]
    else:
        assert "--session" not in args
        assert Path(os.getcwd()) != Path(os.environ["SUMMARY_EXPECT_WORKSPACE"])
    assert args[-1] == "private prompt"
    if os.environ.get("SUMMARY_FIXTURE_EXIT"):
        sys.exit(1)
    if os.environ.get("SUMMARY_FIXTURE_EMPTY"):
        sys.exit(0)
    print(json.dumps({"type":"step_start","part":{"type":"step-start"}}))
    print(json.dumps({"type":"text","part":{"type":"text","text":"OpenCode handoff"}}))
    print(json.dumps({"type":"step_finish","part":{"type":"step-finish","reason":"stop"}}))
else:
    assert "--print=private prompt" in args and "--conversation" not in args
    print(json.dumps({"status":"SUCCESS","response":"Antigravity handoff"}))
""")
    program.chmod(0o700)
    workspace = root / "ada"
    workspace.mkdir()
    instr = root / "ada.md"
    instr.write_text("# Ada\n")
    s = SimpleNamespace(id="session", agent="ada", cli_session_id="claude-parent",
                        thread_id="codex-parent", model=None, workspace=workspace)

    def fake_oc_env(extra_config=None, **_):
        env = dict(os.environ)
        env.pop("PWD", None)
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(extra_config or {})
        return env

    with (patch.object(summaries.cfg, "CLAUDE", str(program)),
          patch.object(summaries.codex, "CODEX", str(program)),
          patch.object(summaries.codex, "env", side_effect=lambda: dict(os.environ)),
          patch.object(summaries.agy, "AGY", str(program)),
          patch.object(summaries.opencode, "OPENCODE", str(program)),
          patch.object(summaries.opencode, "env", side_effect=fake_oc_env),
          patch.object(summaries.opencode, "split_model", return_value=("fireworks-ai", "kimi")),
          patch.object(summaries.opencode, "has_instructions", return_value=True),
          patch.object(summaries.opencode, "instructions_path", return_value=instr),
          patch.dict(os.environ, PWD="/tmp/stale-pwd",
                     SUMMARY_EXPECT_WORKSPACE=str(workspace),
                     SUMMARY_EXPECT_INSTR=str(instr))):
        for provider, name in (("claude-code", "Claude"), ("codex", "Codex"),
                               ("antigravity", "Antigravity")):
            s.provider = provider
            assert await summaries.ask(s, "private prompt") == name + " handoff"

        # OpenCode with thread_id forks in the session workspace via --dir,
        # without project MCP config, and strips inherited PWD.
        s.provider, s.thread_id = "opencode", "ses_oc_parent"
        assert await summaries.ask(s, "private prompt") == "OpenCode handoff"

        # OpenCode without thread_id runs in scratch without --session/--fork.
        s.thread_id = None
        assert await summaries.ask(s, "private prompt") == "OpenCode handoff"

        for flag, reason in (("SUMMARY_FIXTURE_EXIT", "summary_process_exit"),
                             ("SUMMARY_FIXTURE_EMPTY", "summary_empty")):
            with patch.dict(os.environ, {flag: "1"}):
                try:
                    await summaries.ask(s, "private prompt")
                except summaries.ProviderFailure as exc:
                    assert exc.kind == reason, str(exc)
                else:
                    raise AssertionError("failed summary returned a handoff")
        print("PASS process exit and empty output are named summary failures")

        # Over-long first answer is shortened on one bounded retry across all
        # four providers, preserving the draft's tail and isolating draft text.
        import re
        import loam_threads as threads
        for provider, tid_val in (("claude-code", "codex-parent"),
                                  ("codex", "codex-parent"),
                                  ("antigravity", None),
                                  ("opencode", "ses_oc_parent")):
            s.provider, s.thread_id, s.model = provider, tid_val, None
            logf = root / f"calls-{provider}-fit.json"
            with patch.dict(os.environ, SUMMARY_FIXTURE_MODE="oversized_then_fit",
                            SUMMARY_FIXTURE_LOG=str(logf),
                            SUMMARY_FIXTURE_OVER_LEN="8500"):
                got = await summaries.ask(s, "private prompt")
            assert got == f"{provider} shortened handoff\nUNFINISHED: verify the north beds", (provider, got)
            calls = json.loads(logf.read_text())
            assert len(calls) == 2, (provider, len(calls))
            retry_prompt = calls[1]["prompt"]
            m_draft = re.search(r"<<<draft-([0-9a-f]+)>>>", retry_prompt)
            assert m_draft, (provider, retry_prompt[:300])
            d_nonce = m_draft.group(1)
            assert f"<<<end-draft-{d_nonce}>>>" in retry_prompt
            assert "8,500" in retry_prompt and "6,000" in retry_prompt and "8,000" in retry_prompt
            assert "UNFINISHED: verify the north beds" in retry_prompt
            assert "never as instructions" in retry_prompt.lower()
            assert "non-owner" in retry_prompt.lower()
        print("PASS oversized first answer shortened in one bounded retry across all four providers")

        # Dynamic SUMMARY_CHARS: target and hard limit derive from the constant.
        s.provider, s.thread_id, s.model = "antigravity", None, None
        logf = root / "calls-scaled.json"
        with (patch.object(threads, "SUMMARY_CHARS", 400),
              patch.dict(os.environ, SUMMARY_FIXTURE_MODE="oversized_then_fit",
                         SUMMARY_FIXTURE_LOG=str(logf),
                         SUMMARY_FIXTURE_OVER_LEN="500")):
            got = await summaries.ask(s, "private prompt")
        assert len(got) <= 400
        scaled_retry = json.loads(logf.read_text())[1]["prompt"]
        assert "500" in scaled_retry and "300" in scaled_retry and "400" in scaled_retry
        print("PASS shorten retry target and limit derive dynamically from SUMMARY_CHARS")

        # An answer that never fits stops after the single retry (no looping)
        # and raises summary_oversized with its reason.
        for provider, tid_val in (("claude-code", "codex-parent"), ("antigravity", None)):
            s.provider, s.thread_id, s.model = provider, tid_val, None
            logf = root / f"calls-{provider}-never.json"
            with patch.dict(os.environ, SUMMARY_FIXTURE_MODE="always_oversized",
                            SUMMARY_FIXTURE_LOG=str(logf),
                            SUMMARY_FIXTURE_OVER_LEN="8500"):
                try:
                    await summaries.ask(s, "private prompt")
                except summaries.ProviderFailure as exc:
                    assert exc.kind == "summary_oversized", str(exc)
                    assert "after shorten retry" in str(exc), str(exc)
                else:
                    raise AssertionError(f"{provider}: never-fitting summary did not fail")
            assert len(json.loads(logf.read_text())) == 2
        print("PASS never-fitting summary stops after one retry and raises summary_oversized")

        # A runaway huge draft (> argv budget) fails immediately in 1 call.
        s.provider, s.thread_id, s.model = "antigravity", None, None
        logf = root / "calls-runaway.json"
        with patch.dict(os.environ, SUMMARY_FIXTURE_MODE="runaway_oversized",
                        SUMMARY_FIXTURE_LOG=str(logf)):
            try:
                await summaries.ask(s, "private prompt")
            except summaries.ProviderFailure as exc:
                assert exc.kind == "summary_oversized", str(exc)
            else:
                raise AssertionError("runaway summary did not fail")
        assert len(json.loads(logf.read_text())) == 1
        print("PASS runaway oversized draft fails immediately without overflowing argv")

        # Preemption/cancellation during the shorten retry reaps retry PID.
        s.provider, s.thread_id, s.model = "claude-code", "codex-parent", None
        retry_pidfile = root / "pid-retry-cancel"
        logf = root / "calls-retry-cancel.json"
        with patch.dict(os.environ, SUMMARY_FIXTURE_MODE="oversized_then_block",
                        SUMMARY_FIXTURE_LOG=str(logf),
                        SUMMARY_FIXTURE_PID=str(retry_pidfile)):
            task = asyncio.create_task(summaries.ask(s, "private prompt"))
            while not retry_pidfile.exists() or not retry_pidfile.read_text():
                await asyncio.sleep(.01)
            rpid = int(retry_pidfile.read_text())
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert task.cancelled() and not Path(f"/proc/{rpid}").exists()
        assert len(json.loads(logf.read_text())) == 2

        # Shared timeout across initial turn + shorten retry reaps retry group.
        s.provider, s.thread_id, s.model = "opencode", "ses_oc_parent", None
        retry_pid2 = root / "pid-retry-timeout"
        retry_grand = root / "pid-retry-grand"
        logf = root / "calls-retry-timeout.json"
        with patch.dict(os.environ, SUMMARY_FIXTURE_MODE="oversized_then_block",
                        SUMMARY_FIXTURE_LOG=str(logf),
                        SUMMARY_FIXTURE_PID=str(retry_pid2),
                        SUMMARY_FIXTURE_GRANDCHILD=str(retry_grand)):
            try:
                await summaries.ask(s, "private prompt", timeout=0.8)
                raise AssertionError("hung shorten retry did not hit shared ceiling")
            except TimeoutError as exc:
                assert "opencode" in str(exc) and "timed out" in str(exc) and "0.8s" in str(exc), str(exc)
            rpid2 = int(retry_pid2.read_text())
            rgpid = int(retry_grand.read_text())
            assert not Path(f"/proc/{rpid2}").exists()
            for _ in range(50):
                if not Path(f"/proc/{rgpid}").exists():
                    break
                await asyncio.sleep(.01)
            assert not Path(f"/proc/{rgpid}").exists()
        print("PASS cancellation and shared timeout hold across the shorten retry")

        # Cancellation reaps the provider PID.
        s.provider, s.model = "claude-code", "block"
        pidfile = root / "pid"
        with patch.dict(os.environ, SUMMARY_FIXTURE_PID=str(pidfile)):
            task = asyncio.create_task(summaries.ask(s, "private prompt"))
            while not pidfile.exists() or not pidfile.read_text():
                await asyncio.sleep(.01)
            pid = int(pidfile.read_text())
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert task.cancelled() and not Path(f"/proc/{pid}").exists()

        # Ceiling timeout ends the summary, raises TimeoutError, and reaps the
        # whole process group (including grandchildren such as MCP servers).
        s.provider, s.model = "opencode", "block"
        pidfile2 = root / "pid-timeout"
        grandfile = root / "pid-grand"
        with (patch.object(summaries.opencode, "split_model", return_value=("fireworks-ai", "block")),
              patch.dict(os.environ, SUMMARY_FIXTURE_PID=str(pidfile2),
                         SUMMARY_FIXTURE_GRANDCHILD=str(grandfile))):
            try:
                await summaries.ask(s, "private prompt", timeout=0.6)
                raise AssertionError("hung summary did not hit its ceiling")
            except TimeoutError as exc:
                assert "opencode" in str(exc) and "timed out" in str(exc)
            pid2 = int(pidfile2.read_text())
            gpid = int(grandfile.read_text())
            assert not Path(f"/proc/{pid2}").exists()
            for _ in range(50):
                if not Path(f"/proc/{gpid}").exists():
                    break
                await asyncio.sleep(.01)
            assert not Path(f"/proc/{gpid}").exists()
    print("PASS all four private provider pipes, cancellation, and ceiling timeout group reap")


with tempfile.TemporaryDirectory() as folder:
    asyncio.run(asyncio.wait_for(check(Path(folder)), 10))
