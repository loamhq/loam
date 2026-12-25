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
          patch.object(summaries.codex, "env", return_value=dict(os.environ)),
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
