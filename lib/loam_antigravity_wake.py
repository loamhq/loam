"""A persona's wake, cron, or unattended delivery on Antigravity (Gemini).

A persona's wakes, crons, and unattended deliveries run on the persona's own
provider (``agent.json`` ``provider``). ``bin/wake`` chooses; this is the
Antigravity half, mirroring ``lib/loam_codex_wake.py`` and
``lib/loam_opencode_wake.py``.

**The same inputs as a Claude/Codex/OpenCode wake.** Before every run,
``.agents/rules/loam-persona-*.md`` is refreshed from ``CLAUDE.md`` and its
imports (split below Antigravity's 24 KB per-file cap with
``trigger: always_on`` frontmatter), ``.agents/skills/`` is refreshed, and
``.agents/mcp_config.json`` supplies the persona's MCP servers (Loam,
composition, engineer, browser, and enabled plugins). For a wake or cron, a
temporary ``--add-dir`` directory carries ``.agents/rules/loam-lane-*.md``
with the unattended wake note and, for a cron, the cron body — keeping
per-run lane instructions out of the persona's persistent workspace rules.

**Identity preflight.** Runs ``agy --print`` in the persona's workspace so
Antigravity genuinely loads ``.agents/rules/loam-persona-*.md``, using a
temporary custom agent (``inheritMcp: false``) and deny rules so no MCP
servers boot and no tools can run. The probe's ephemeral conversation files
are removed afterwards.

Pure stdlib, synchronous: ``bin/wake`` is a oneshot, one process per run.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import loam_account
import loam_agy_files
import loam_agy_job as agy_job
import loam_antigravity as agy
import loam_broker as cfg
import loam_codex as codex
import loam_failures as failures
import loam_waiters as lw

SILENCE_POLL_S = 20.0
SETTLE_WINDOW_S = 8.0

WAKE_NOTE = (
    "This run is launched through Loam's wake launcher on Antigravity "
    "(unattended: nobody is in a conversation with you, and a question for a "
    "person gets no answer). Do not use the scheduling tool; schedules are "
    "files under `crons/`."
)

PROBE_TIMEOUT_S = 120.0
PROBE_AGENT = "loam-identity-probe"
PROBE_DENIED = (
    "command(*)",
    "mcp(*)",
    "write_file(*)",
    "read_file(*)",
    "read_url(*)",
    "execute_url(*)",
)

class AntigravityWakeError(Exception):
    """Antigravity could not run the lane: not started, not answering, or refused."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


def _account_words(text: str | None) -> bool:
    if not text:
        return False
    return failures.is_account_refusal(text) or bool(agy.SIGN_IN_RE.search(text))


def lane_block(lane_label: str, lane_path: Path, lane_text: str) -> str:
    return f"# Lane: {lane_label} ({lane_path})\n\n{lane_text.strip()}"


def wake_supplement(lane_label: str, lane_path: Path | None,
                    lane_text: str | None) -> str:
    """Supplemental instructions loaded via a temporary ``--add-dir`` rule file
    (``.agents/rules/loam-persona-*.md`` already loads the persona's shared
    instructions)."""
    parts = [WAKE_NOTE]
    if lane_text is not None and lane_path is not None:
        parts.append(lane_block(lane_label, lane_path, lane_text))
    return "\n\n".join(parts) + "\n"


def instructions(workspace: Path, lane_label: str, lane_path: Path | None,
                 lane_text: str | None) -> str:
    """Combined instructions a wake or cron receives on Antigravity (the
    persona's shared instructions followed by the lane supplement)."""
    base = agy.instructions(workspace).rstrip()
    supp = wake_supplement(lane_label, lane_path, lane_text).strip()
    return f"{base}\n\n{supp}\n"


def _write_supplement_rules(extra_dir: Path, text: str) -> list[Path]:
    """Write ``text`` as one or more ``trigger: always_on`` rule files under
    ``extra_dir/.agents/rules/loam-lane-*.md``, each within Antigravity's size
    budget and never colliding with ``loam-persona-*.md``."""
    parts = agy.split_rules(text)
    written: list[Path] = []
    for rel, content in parts:
        name = rel.name.replace(agy.RULES_PREFIX, "loam-lane", 1)
        target = extra_dir / agy.RULES_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(target)
    return written


def _write_probe_agent(probe_dir: Path) -> Path:
    """Write the ephemeral tool-less, MCP-less agent used for the identity
    preflight."""
    agents_dir = probe_dir / ".agents" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    path = agents_dir / f"{PROBE_AGENT}.md"
    path.write_text(
        "---\n"
        f"name: {PROBE_AGENT}\n"
        "description: Automated identity preflight check.\n"
        "mainAgent: true\n"
        "subagent: false\n"
        "inheritMcp: false\n"
        "tools: []\n"
        "---\n\n"
        "Answer the runtime check concisely without using tools.\n",
        encoding="utf-8",
    )
    return path


def _prompt_arg(extra_dir: Path, prompt: str) -> str:
    """Pass ``prompt`` inline when within ``ARG_MAX_CHARS``, else write it
    into ``extra_dir/prompt.md`` (which is passed via ``--add-dir``)."""
    if len(prompt) <= agy.ARG_MAX_CHARS:
        return prompt
    path = extra_dir / "prompt.md"
    path.write_text(prompt, encoding="utf-8")
    return (
        f"The prompt for this run is too long to pass inline. Read {path} "
        "in full before anything else; it is the whole prompt."
    )


def _cleanup_conversation(conversation_id: str | None, env: dict | None = None) -> None:
    """Remove an ephemeral identity-probe conversation database and brain dir."""
    if not conversation_id or not isinstance(conversation_id, str):
        return
    if "/" in conversation_id or "\\" in conversation_id or ".." in conversation_id:
        return
    home = Path((env or {}).get("HOME") or os.environ.get("HOME") or Path.home())
    cli_dir = home / ".gemini" / "antigravity-cli"
    for target in (
        cli_dir / "conversations" / f"{conversation_id}.db",
        cli_dir / "brain" / conversation_id,
    ):
        try:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        except OSError:
            pass


@dataclass
class Outcome:
    """What one run on Antigravity came to."""

    ok: bool = False
    reply: str = ""
    conversation_id: str | None = None
    model: str | None = None
    turns: int = 0
    tool_calls: int = 0
    had_tool_activity: bool = False
    subagents: int = 0
    num_turns: int | None = None
    error: str | None = None
    error_kind: str | None = None
    ignored_side_call_error: str | None = None
    usage: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    @property
    def round_trips(self) -> int:
        return self.tool_calls + self.turns


class _StreamParser:
    """Incremental parser for ``agy --output-format stream-json`` lines."""

    def __init__(self, *, model: str | None = None, on_session=None) -> None:
        self.out = Outcome(model=model)
        self.usage = {
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
        }
        self.stepped = False
        self.seen_result = False
        self._seen_subagents: set[str] = set()
        self._root_text: dict[object, str] = {}
        self._reported_session: str | None = None
        self._on_session = on_session

    def _note_session(self, cid: str | None) -> None:
        if cid and cid != self._reported_session:
            self._reported_session = cid
            if self._on_session is not None:
                self._on_session(cid)

    def feed_line(self, line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        self.feed_event(event)

    def feed_event(self, event: dict) -> None:
        out = self.out
        kind = event.get("event")
        if kind == "init":
            init = event.get("init") if isinstance(event.get("init"), dict) else {}
            out.conversation_id = (
                event.get("conversation_id")
                or init.get("conversation_id")
                or out.conversation_id
            )
            self._note_session(out.conversation_id)
            out.model = init.get("model") or out.model
            out.events.append("init")
        elif kind == "step_update":
            step = event.get("step_update")
            step = step if isinstance(step, dict) else event
            out.conversation_id = out.conversation_id or step.get("conversation_id")
            self._note_session(out.conversation_id)
            stype = step.get("step_type")
            state = step.get("state")
            sub = step.get("subagent_info")
            is_sub = isinstance(sub, dict) and bool(sub)
            if is_sub:
                sub_id = str(sub.get("id") or sub.get("name") or step.get("step_index"))
                if sub_id not in self._seen_subagents:
                    self._seen_subagents.add(sub_id)
                    out.subagents += 1
            if stype in agy.TEXT_STEPS and not is_sub:
                idx = step.get("step_index")
                delta = step.get("text_delta") or ""
                if delta:
                    self._root_text[idx] = self._root_text.get(idx, "") + delta
            if stype and stype not in agy.SILENT_STEPS and stype not in agy.TEXT_STEPS:
                out.had_tool_activity = True
            if state != "DONE":
                return
            out.events.append(f"step:{stype}")
            if isinstance(step.get("usage"), dict):
                self.stepped = True
                for key in self.usage:
                    val = step["usage"].get(key)
                    if isinstance(val, int) and not isinstance(val, bool):
                        self.usage[key] += val
            if stype in agy.SILENT_STEPS:
                return
            if stype in agy.TEXT_STEPS:
                if not is_sub:
                    out.turns += 1
            else:
                out.tool_calls += 1
        elif kind == "result":
            self.seen_result = True
            res = event.get("result") if isinstance(event.get("result"), dict) else {}
            out.conversation_id = res.get("conversation_id") or out.conversation_id
            self._note_session(out.conversation_id)
            out.num_turns = res.get("num_turns")
            if not self.stepped and isinstance(res.get("usage"), dict):
                for key in self.usage:
                    val = res["usage"].get(key)
                    if isinstance(val, int) and not isinstance(val, bool):
                        self.usage[key] = val
            status = res.get("status")
            out.events.append(f"result:{status}")
            resp = res.get("response")
            if isinstance(resp, str) and resp.strip():
                out.reply = resp
            if status == "SUCCESS":
                out.ok = True
            else:
                out.ok = False
                out.error_kind = status if isinstance(status, str) else None
                err = res.get("error")
                out.error = (
                    err if isinstance(err, str) and err.strip()
                    else (out.error_kind or "Antigravity turn failed")
                )

    def apply_recovery(self, conv_id: str, snap: dict) -> None:
        if isinstance(snap.get("model"), str) and snap["model"]:
            self.out.model = snap["model"]
        usage = snap.get("usage") or snap.get("step_usage")
        if isinstance(usage, dict):
            # Prefer the full recovered turn usage from disk over partial stdout totals.
            self.stepped = False
            for key in self.usage:
                val = usage.get(key)
                if isinstance(val, int) and not isinstance(val, bool):
                    self.usage[key] = val
        if snap.get("status") == "done":
            reply = snap.get("reply") if isinstance(snap.get("reply"), str) else ""
            if self.out.turns == 0:
                self.out.turns = int(snap.get("num_turns") or 1)
            self.feed_event({
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "status": "SUCCESS",
                    "response": reply,
                    "num_turns": snap.get("num_turns"),
                    "usage": usage,
                },
            })
        else:
            err_text = snap.get("error") or "Antigravity turn terminated with an error"
            self.feed_event({
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "status": "ERROR",
                    "error": err_text,
                    "num_turns": snap.get("num_turns"),
                    "usage": usage,
                },
            })

    def finish(self) -> tuple[Outcome, bool]:
        if not self.out.reply and self._root_text:
            parts = [v for v in self._root_text.values() if v.strip()]
            if parts:
                self.out.reply = parts[-1]
        if any(self.usage.values()):
            self.out.usage = {k: v for k, v in self.usage.items() if v}
        return self.out, self.seen_result


def parse_stream(lines, *, model: str | None = None,
                 on_session=None) -> tuple[Outcome, bool]:
    """Consume ``agy --output-format stream-json`` lines into ``(Outcome, seen_result)``."""
    parser = _StreamParser(model=model, on_session=on_session)
    for line in lines:
        parser.feed_line(line)
    return parser.finish()


def _end_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    codex.kill_group(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        codex.kill_group(proc.pid, signal.SIGKILL)
        proc.wait()


def _exec_agy(cmd: list[str], cwd: Path, *, env: dict,
              model: str | None = None,
              timeout: float | None = None,
              on_session=None,
              resume_id: str | None = None) -> Outcome:
    """Spawn ``agy``, stream NDJSON events, enforce optional wall-clock timeout,
    recover silently-completed turns from on-disk transcripts when stdout stalls,
    and return ``Outcome``."""
    baseline = loam_agy_files.transcript_baseline(resume_id)
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )
    except OSError as exc:
        raise AntigravityWakeError(f"could not start agy: {exc}") from exc

    stderr_lines: list[str] = []

    def drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                if len(stderr_lines) < 40:
                    stderr_lines.append(line.rstrip())
        except OSError:
            pass

    stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
    stderr_thread.start()

    lines_q: queue.Queue[str | None] = queue.Queue()

    def pump_stdout() -> None:
        if proc.stdout is None:
            lines_q.put(None)
            return
        try:
            for line in proc.stdout:
                lines_q.put(line)
        except OSError:
            pass
        finally:
            lines_q.put(None)

    stdout_thread = threading.Thread(target=pump_stdout, daemon=True)
    stdout_thread.start()

    timed_out = threading.Event()
    done = threading.Event()

    if timeout is not None:
        def clock() -> None:
            if not done.wait(timeout):
                timed_out.set()
                _end_group(proc)

        threading.Thread(target=clock, daemon=True).start()

    parser = _StreamParser(model=model, on_session=on_session)
    recovered = False
    last_stdout_at = time.monotonic()
    settled_sig = None
    settled_since: float | None = None

    try:
        assert proc.stdout is not None
        while True:
            silence_s = max(0.01, float(SILENCE_POLL_S))
            settle_s = max(0.0, float(SETTLE_WINDOW_S))
            if settled_since is not None:
                wait_s = max(0.01, settle_s - (time.monotonic() - settled_since))
                wait_s = min(wait_s, silence_s)
            else:
                wait_s = max(0.01, silence_s - (time.monotonic() - last_stdout_at))
            try:
                line = lines_q.get(timeout=wait_s)
            except queue.Empty:
                conv_id = parser.out.conversation_id or resume_id
                if not conv_id or parser.seen_result or timed_out.is_set():
                    last_stdout_at = time.monotonic()
                    continue
                snap = loam_agy_files.inspect_turn(conv_id, baseline)
                if not lines_q.empty() or timed_out.is_set():
                    continue
                if snap["status"] in ("done", "error"):
                    now_mono = time.monotonic()
                    sig = snap["signature"]
                    if sig != settled_sig:
                        settled_sig = sig
                        settled_since = now_mono
                        if settle_s > 0:
                            continue
                    elif now_mono - (settled_since or now_mono) < settle_s:
                        continue
                    parser.apply_recovery(conv_id, snap)
                    recovered = True
                    _end_group(proc)
                    break
                settled_sig = None
                settled_since = None
                last_stdout_at = time.monotonic()
                continue
            if line is None:
                break
            last_stdout_at = time.monotonic()
            settled_sig = None
            settled_since = None
            parser.feed_line(line)
        out, seen_result = parser.finish()
        returncode = proc.wait()
    finally:
        done.set()
        if proc.poll() is None:
            _end_group(proc)
        stdout_thread.join(timeout=2.0)
        stderr_thread.join(timeout=2.0)

    if timed_out.is_set():
        raise subprocess.TimeoutExpired(agy.AGY, timeout or 0)

    stderr_tail = "; ".join(ln for ln in stderr_lines[-5:] if ln)
    if recovered:
        return out
    if not seen_result:
        out.ok = False
        if returncode != 0:
            out.error = stderr_tail or f"agy exited {returncode} before its result"
        else:
            out.error = "no result event (the stream ended without one)"
    elif returncode != 0 and out.ok:
        out.ok = False
        out.error = stderr_tail or f"agy exited {returncode}"
    elif (not out.ok and returncode == 0 and out.reply.strip()
          and agy_job.side_call_failure(out.error, out.model or model)):
        out.ignored_side_call_error = out.error
        out.error = None
        out.ok = True

    return out


def claude_usage(usage: dict) -> dict:
    """Normalize Antigravity token counts into the wake ledger's names."""
    if not isinstance(usage, dict):
        return {}
    out = {
        "input_tokens": usage.get("input_tokens") or 0,
        "cache_read_input_tokens": usage.get("cache_read_tokens") or 0,
        "output_tokens": usage.get("output_tokens") or 0,
        "thinking_tokens": usage.get("thinking_tokens") or 0,
    }
    return {
        k: v for k, v in out.items()
        if isinstance(v, int) and not isinstance(v, bool) and v
    }


_last_probe_model: str | None = None


def ask(workspace: Path, model: str | None, prompt: str,
        env: dict | None = None, timeout: float = PROBE_TIMEOUT_S) -> str:
    """One question to a fresh, tool-less, MCP-less session in ``workspace``
    carrying the persona's rendered ``.agents/rules/loam-persona-*.md`` files
    (the identity preflight's half on Antigravity)."""
    global _last_probe_model
    _last_probe_model = model
    agy.write_instructions(workspace)
    run_env = env_for_lane(env)
    probe_dir = Path(tempfile.mkdtemp(prefix="loam-agy-probe-"))
    out: Outcome | None = None
    try:
        _write_probe_agent(probe_dir)
        cmd = [
            agy.AGY,
            f"--print={prompt}",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--mode", "plan",
            "--agent", PROBE_AGENT,
            "--settings", json.dumps({"permissions": {"deny": list(PROBE_DENIED)}}),
            *(["--model", model] if model else []),
            "--add-dir", str(probe_dir),
        ]
        out = _exec_agy(cmd, workspace, env=run_env, model=model, timeout=timeout)
        if out is not None and out.model:
            _last_probe_model = out.model
    except AntigravityWakeError as exc:
        if exc.refused or _account_words(str(exc)):
            raise loam_account.AccountRefused(str(exc)) from exc
        return str(exc)
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
        if out is not None:
            _cleanup_conversation(out.conversation_id, run_env)
    if not out.ok:
        refused = account_refusal(out)
        if refused:
            raise loam_account.AccountRefused(refused)
        return out.error or "the Antigravity turn failed with no message"
    if out.tool_calls or out.subagents:
        return (
            "identity probe used tools "
            f"(tool_calls={out.tool_calls}, subagents={out.subagents})"
        )
    return out.reply


def run(workspace: Path, lane_label: str, lane_path: Path | None,
        lane_text: str | None, prompt: str, *,
        model: str | None, effort: str | None, timeout: float | None = None,
        env: dict | None = None, vault: Path | None = None,
        resume_id: str | None = None) -> Outcome:
    """Run a reflection wake, cron, or unattended delivery on Antigravity."""
    if not (workspace / agy.MCP_FILE).is_file():
        raise AntigravityWakeError(
            f"{workspace.name} has no {agy.MCP_FILE}; "
            f"run bin/provision --antigravity {workspace.name}"
        )
    agy.write_instructions(workspace)
    import loam_skills  # noqa: PLC0415
    loam_skills.quiet_refresh(workspace)

    run_env = env_for_lane(env)
    extra_dir = Path(tempfile.mkdtemp(prefix="loam-agy-wake-"))
    try:
        session_file = extra_dir / "session_id"
        run_env[lw.SESSION_FILE_ENV] = str(session_file)
        if resume_id:
            lw.write_session_file(session_file, resume_id)
        supplement = wake_supplement(lane_label, lane_path, lane_text)
        _write_supplement_rules(extra_dir, supplement)
        extra_dirs = list(agy.skill_dirs(workspace, vault))
        if cfg.LARGE_FILES_ROOT.is_dir():
            large_resolved = cfg.LARGE_FILES_ROOT.resolve()
            if large_resolved not in extra_dirs:
                extra_dirs.append(large_resolved)
        extra_dirs.append(extra_dir)
        prompt_text = _prompt_arg(extra_dir, prompt)
        resolved_model, resolved_effort = agy.resolve_variant(model, effort)
        cmd = agy.argv(prompt_text, resume_id, resolved_model, resolved_effort, extra_dirs=extra_dirs)
        return _exec_agy(
            cmd, workspace, env=run_env, model=resolved_model, timeout=timeout,
            on_session=lambda cid: lw.write_session_file(session_file, cid),
            resume_id=resume_id,
        )
    finally:
        shutil.rmtree(extra_dir, ignore_errors=True)


def account_refusal(out: Outcome) -> str | None:
    if out.ok:
        return None
    if out.error:
        found = loam_account.refusal(out.error)
        if found:
            return found
    if out.error_kind and _account_words(out.error_kind):
        return f"{out.error_kind}: {out.error or ''}".strip()
    if _account_words(out.error):
        return out.error
    return None


def login_refusal() -> str | None:
    state = agy.login_state()
    if state.get("connected") or state.get("inconclusive"):
        return None
    return f"Gemini is not signed in: {state.get('reason') or 'no login'}"


def env_for_lane(base: dict | None = None) -> dict:
    """Antigravity environment for an unattended wake or cron: strip API keys,
    Claude OAuth token, and broker session id so the owner's login bills and
    nothing mistakes the lane for a conversation."""
    out = agy.env(base)
    out.pop(lw.SESSION_ENV, None)
    out.pop(lw.SESSION_FILE_ENV, None)
    out.pop(lw.THREAD_ENV, None)
    out.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    return out
