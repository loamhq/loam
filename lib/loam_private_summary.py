"""Ask the member for a private handoff. No process here owns a thread journal."""
import asyncio
import json
import os
from pathlib import Path
import tempfile

import loam_antigravity as agy
import loam_broker as cfg
import loam_claude_alt as claude_alt
import loam_work_scope as work_scope
import loam_codex as codex
import loam_opencode as opencode
from loam_provider_session import first_to_go

# Hard ceiling for a single private handoff turn across all providers.
# A summary is background housekeeping and must never sit open indefinitely
# or hold back a session-host restart.
TIMEOUT_S = 180.0


def command(session, prompt, scratch):
    """Fork durable provider history where supported. The foreground keeps its own cursor."""
    model = session.model or getattr(session, "_init_model", None)
    # A thread's private handoff on a work-only model is had only while the
    # thread is work (lib/loam_work_scope.py): it reads the whole exchange.
    bound = getattr(session, "loam_thread_id", None)
    effective = (model or opencode.default_model()) if session.provider == "opencode" else model
    why = work_scope.session_refusal(session.provider, effective, bound)
    if why:
        raise ValueError(f"private {session.provider} turn is not had: {why}")
    if session.provider == "claude-code":
        # A chat on a second source (lib/loam_claude_alt.py) forks there: its
        # history is in that source's own config folder, which its launcher
        # names. With that source serving nothing the fork is not had at all:
        # the official CLI knows neither the id nor the history.
        if claude_alt.names_ours(model):
            why = claude_alt.unserved(model)
            if why:
                raise ValueError(f"private claude-code turn is not had: {why}")
        binary, picked = claude_alt.launch(model, cfg.CLAUDE)
        return ([binary, "--print", "--safe-mode", "--tools", "",
                 "--strict-mcp-config", "--no-session-persistence", "--output-format", "json",
                 "--resume", session.cli_session_id or session.id, "--fork-session",
                 *(["--model", picked] if picked else [])],
                session.workspace, dict(os.environ, DISABLE_AUTOUPDATER="1"), prompt)
    choice = ["--model", model] if model else []
    if session.provider == "codex":
        argv = [codex.CODEX, "exec", "--skip-git-repo-check", "--ignore-user-config",
                "--ephemeral", "--sandbox", "read-only", "--disable", "hooks",
                "--disable", "shell_tool", "--disable", "unified_exec", "--cd", str(scratch),
                "--output-last-message", str(scratch / "answer"), *choice]
        if session.thread_id:
            argv.extend(["fork", session.thread_id])
        return [*argv, "-"], scratch, codex.env(), prompt
    if session.provider == "antigravity":
        # agy can resume in place but cannot fork. Give the same member its
        # prior handoff and exchange in an isolated print turn without project MCPs.
        denied = ["command(*)", "mcp(*)", "write_file(*)", "read_file(*)",
                  "read_url(*)", "execute_url(*)"]
        return ([agy.AGY, "--print=" + prompt, "--output-format", "json", "--mode", "plan", "--sandbox",
                 "--settings", json.dumps({"permissions": {"deny": denied}}),
                 "--disable-slash-commands",
                 *choice], scratch, agy.env(), None)
    if session.provider == "opencode":
        split = opencode.split_model(model)
        oc_choice = ["--model", f"{split[0]}/{split[1]}"] if split else []
        # Run standalone in the session workspace (no --dir in 2.x; cwd sets
        # the location and PWD is popped). Disable project config and deny
        # tools + MCP so the summary never boots workspace MCP servers, while
        # keeping the persona's rendered instructions and archiving the fork.
        ws = getattr(session, "workspace", None)
        target = Path(ws) if (session.thread_id and ws and Path(ws).is_dir()) else scratch
        argv = [opencode.OPENCODE, "run", "--standalone", "--format", "json",
                "--archived", *oc_choice]
        if session.thread_id:
            argv.extend(["--session", session.thread_id, "--fork"])
        argv.append(prompt)
        extra = {
            "default_agent": opencode.PERSONA_AGENT,
            "agents": {
                opencode.PERSONA_AGENT: {
                    "mode": "primary",
                    "system": opencode.PERSONA_PROMPT,
                },
            },
            "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
            "policies": [{"action": "mcp.use", "resource": "*", "effect": "deny"}],
        }
        agent = getattr(session, "agent", None)
        if isinstance(agent, str) and agent and opencode.has_instructions(agent):
            extra["instructions"] = [str(opencode.instructions_path(agent))]
        oc_env = opencode.env(extra_config=extra)
        oc_env["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
        oc_env.pop("PWD", None)
        return argv, target, oc_env, None
    raise ValueError("provider has no private summary adapter")


async def ask(session, prompt, *, timeout: float = TIMEOUT_S):
    with tempfile.TemporaryDirectory(prefix="thread-summary-") as tmp:
        scratch = Path(tmp)
        argv, cwd, env, stdin = command(session, prompt, scratch)
        # A fork has no delivery address. Its only output consumer is this call.
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            *first_to_go(argv), cwd=cwd, env=env, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL))
        try:
            async with asyncio.timeout(timeout):
                proc = await asyncio.shield(launch)
                stdout, _ = await proc.communicate(stdin.encode() if stdin else b"")
        except TimeoutError:
            raise TimeoutError(
                f"private {session.provider} turn timed out after {timeout:g}s"
            ) from None
        finally:
            # Even if foreground input arrived or the ceiling expired during
            # spawn, reap this exact child and its process group.
            proc = await launch
            if proc.returncode is None:
                codex.kill_group(proc.pid)
                await proc.wait()
        if proc.returncode:
            raise ValueError(f"private {session.provider} turn exited {proc.returncode}")
        if session.provider == "codex":
            return (scratch / "answer").read_text().strip()
        if session.provider == "claude-code":
            result = json.loads(stdout)
            if result.get("is_error") or result.get("subtype") != "success":
                raise ValueError("private Claude turn failed")
            return (result.get("result") or "").strip()
        if session.provider == "opencode":
            texts = []
            for raw in stdout.decode("utf-8", errors="replace").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict) and ev.get("type") == "text":
                    part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
                    txt = part.get("text")
                    if isinstance(txt, str) and txt.strip():
                        texts.append(txt.strip())
                elif isinstance(ev, dict) and ev.get("type") == "error":
                    raise ValueError("private OpenCode turn failed")
            return "\n\n".join(texts).strip()
        result = json.loads(stdout)
        if result.get("status") != "SUCCESS":
            raise ValueError("private Antigravity turn failed")
        return (result.get("response") or "").strip()
