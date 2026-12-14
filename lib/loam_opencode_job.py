"""An engineer job or nightly reviewer run on OpenCode 2.x.

Runs ``opencode serve --hostname 127.0.0.1 --port <port>`` as one ephemeral
process per run, wrapped in the launcher's mount-namespace wall for engineer
jobs (``lib/loam_worktree.walled``). Everything is passed through
``OPENCODE_CONFIG_CONTENT`` with ``OPENCODE_DISABLE_PROJECT_CONFIG=1``, so
neither an engineer's git worktree nor the reviewer's tree is ever dirtied.

Why ``opencode serve`` (matching ``lib/loam_opencode_wake.py`` and
``OpenCodeSession``):

- **Structured SSE streaming** written line by line to ``opencode.jsonl`` in
  the job/run directory so the launcher's heartbeat tracks live activity and
  stall detection works identically to Codex and Antigravity.
- **No hanging prompts:** replies immediately to ``permission.asked``
  (``"once"`` for engineer jobs, ``"reject"`` for the reviewer) and cancels
  ``form.created`` so a headless run never blocks waiting for a human.
- **Clean continuation across worktrees:** ``POST /api/session/<parent>/fork``
  preserves the parent session verbatim (even after the parent's landed
  worktree directory has been removed), and when the continuation runs in a
  new worktree path, stable ``POST /api/session/<id>/move`` moves the forked
  session to the new working directory before sending the prompt.
- **Reviewer confinement:** uses native 2.x ordered ``permissions``
  (``*`` -> ``deny``, ``<mcp>_*`` -> ``allow``) globally and on the
  ``loam-reviewer`` agent, rejects any ``permission.asked`` event, and serves
  reads/listings/greps and scoped Markdown writes strictly through
  ``mcp/files_server.py`` (excluding ``15_CONVERSATIONS/``).
- **Whole-group cancellation:** checks the job's ``cancelled`` marker while
  streaming, sends best-effort ``POST /api/session/<id>/interrupt``, and
  terminates the server's entire process group (and owned descendants under a
  platform ``sudo unshare`` wall).
- **Honest token & cost reporting:** sums unique ``session.step.ended`` /
  ``session.step.failed`` token counts (keeping reasoning tokens separate
  beside combined ``output_tokens``) and distinguishes OpenCode-reported dollar
  cost from Fireworks catalog estimates and subscription/unpriced runs where
  OpenCode states no dollar cost.
"""

from __future__ import annotations

import http.client
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import loam_codex as codex
import loam_codex_job as codex_job
import loam_engineer as eng
import loam_opencode as opencode
import loam_stuck

PROVIDER_LINE = (
    "You are a project engineer running on OpenCode (`opencode serve`), "
    "headless: OpenCode's own tools (shell, read, write, edit, apply_patch, "
    "glob, grep, subagent, ...). Claude Code's Read, Edit, Grep, Agent, "
    "ToolSearch and Skill tools are not here under those names; the files "
    "below are the instructions the Claude Code engineer reads, unchanged, "
    "and they bind you the same way. Nobody can answer an approval or a "
    "question: decide, and say so in the receipt.")

PLATFORM_LINE = (
    "You are the platform engineer running on OpenCode (`opencode serve`), "
    "headless: OpenCode's own tools (shell, read, write, edit, apply_patch, "
    "glob, grep, subagent, ...), with this box's sudo, behind the job's wall. "
    "Claude Code's Read, Edit, Grep, Agent, ToolSearch and Skill tools are "
    "not here under those names; the files below are the instructions the "
    "Claude Code engineer reads, unchanged, and they bind you the same way, "
    "including every line the Claude engineer's settings would have enforced "
    "for it. Nobody can answer an approval or a question: decide, and say so "
    "in the receipt.")

STREAM = "opencode.jsonl"
INSTRUCTIONS = "instructions.md"
HARNESS = codex_job.HARNESS
SHIM_DIR = Path(__file__).resolve().parent.parent / "bin" / "engineer-path"

REQUEST_TIMEOUT_S = 90.0
STARTUP_TIMEOUT_S = 45.0
SSE_OPEN_TIMEOUT_S = 15.0
POLL_S = 1.0

AUTH_STATUS_CODES = frozenset({401, 403})
QUOTA_STATUS_CODES = frozenset({402, 429})

_AUTH_RE = re.compile(
    r"\b(?:401|403)\b"
    r"|unauthorized"
    r"|invalid api key"
    r"|incorrect api key"
    r"|api key\s+(?:is\s+)?(?:missing|invalid|revoked|expired|rejected)"
    r"|authentication(?:\s+failed|\s+error)?"
    r"|not logged in"
    r"|forbidden"
    r"|entitlement"
    r"|no active .*subscription"
    r"|providerautherror"
    r"|provider\.go-access"
    r"|go-access"
    r"|autherror",
    re.IGNORECASE,
)

_QUOTA_RE = re.compile(
    r"\b(?:402|429)\b"
    r"|insufficient_quota"
    r"|insufficient\s+(?:credits?|balance|funds)"
    r"|out of credits?"
    r"|credit balance"
    r"|payment required"
    r"|billing"
    r"|usage exceeded"
    r"|usage limit"
    r"|spend limit"
    r"|rate.?limit"
    r"|resource_exhausted"
    r"|\bquota\b"
    r"|exhausted your capacity"
    r"|subscribe",
    re.IGNORECASE,
)


def instructions(workdir: Path, platform: bool = False) -> str:
    """The Claude engineer's memory files, under OpenCode's provider line."""
    if platform:
        text = codex_job.instructions(workdir, platform=True)
        return text.replace(codex_job.PLATFORM_LINE, PLATFORM_LINE, 1)
    text = codex_job.instructions(workdir)
    return text.replace(codex_job.PROVIDER_LINE, PROVIDER_LINE, 1)


def sanitize_mcp_prefix(name: str) -> str:
    """Match OpenCode's MCP server name sanitizer (``[^a-zA-Z0-9_-]`` -> ``_``)."""
    return opencode.sanitize_mcp_prefix(name)


def mcp_config(mcp_servers: dict[str, dict] | None) -> dict[str, dict]:
    """Translate Loam's MCP server specs into OpenCode 2.x ``mcp.servers``."""
    return opencode.mcp_servers_v2(
        dict(sorted((mcp_servers or {}).items())),
        timeout_ms=30000,
    )


def engineer_overlay(instructions_file: Path,
                     mcp_servers: dict[str, dict] | None = None) -> dict:
    """Native OpenCode 2.x ``OPENCODE_CONFIG_CONTENT`` overlay for an engineer job."""
    cfg: dict = {
        "instructions": [str(instructions_file)],
        "permissions": opencode.persona_permissions_v2(deny_question=True),
    }
    mcp = mcp_config(mcp_servers)
    if mcp:
        cfg["mcp"] = {"servers": mcp}
    return cfg


def reviewer_overlay(instructions_file: Path,
                     mcp_servers: dict[str, dict] | None = None,
                     agent_name: str = "loam-reviewer") -> dict:
    """Native OpenCode 2.x ``OPENCODE_CONFIG_CONTENT`` overlay for the restricted
    reviewer: denies every built-in tool and allows only its scoped MCP tools."""
    mcp = mcp_config(mcp_servers)
    perms: list[dict] = [{"action": "*", "resource": "*", "effect": "deny"}]
    for name in sorted(mcp):
        perms.append({
            "action": f"{sanitize_mcp_prefix(name)}_*",
            "resource": "*",
            "effect": "allow",
        })
    return {
        "instructions": [str(instructions_file)],
        "mcp": {"servers": mcp},
        "permissions": list(perms),
        "agents": {
            agent_name: {
                "description": (
                    "Loam's nightly reviewer. Reads one persona's workspace "
                    "and writes one note and its own memory via MCP only."
                ),
                "mode": "primary",
                "permissions": list(perms),
            }
        },
    }


def resolve_model(model: str | None,
                  effort: str | None = None) -> tuple[str | None, str | None]:
    """Resolve ``(model, effort)`` dynamically from connected OpenCode backends."""
    chosen = model or eng.opencode_engineer_model()
    if chosen and effort:
        listed = opencode.read_models() or (opencode.login_state().get("models") or [])
        entry = next((m for m in listed if m.get("id") == chosen), None)
        if entry is not None:
            supported = entry.get("efforts") or []
            if effort not in supported:
                effort = None
    return chosen, effort


def _backend_guidance(model: str | None, *, quota: bool = False) -> str:
    if model and model.startswith("fireworks-ai/"):
        if quota:
            return ("Add credit or check your Fireworks AI rate limit, or "
                    "switch model/provider in Settings › Connections › OpenCode.")
        return ("Check or replace your Fireworks AI key in "
                "Settings › Connections › API keys.")
    if model and model.startswith(("hooshcode/", "hooshcode-gpt/")):
        return ("Check the Houshcode token in "
                "Settings › Connections › API keys, or pick another model.")
    if model and model.startswith("opencode-go/"):
        if quota:
            return ("Wait for your OpenCode Go limit to reset or check your "
                    "subscription in Settings › Connections › OpenCode.")
        return ("Check or reconnect your OpenCode Go key in "
                "Settings › Connections › OpenCode.")
    if quota:
        return ("Add credit, wait for the limit to reset, or check "
                "Settings › Connections › OpenCode.")
    return ("Check your Fireworks AI key in Settings › Connections › API keys "
            "or your OpenCode Go key in Settings › Connections › OpenCode.")


def classify_error(message: str | None, *, kind: str | None = None,
                   status_code: int | None = None) -> tuple[bool, bool, bool]:
    """Return ``(account_refused, quota, auth_error)`` for an OpenCode failure."""
    joined = " ".join(part for part in (kind, message) if part).strip()
    is_auth = (status_code in AUTH_STATUS_CODES) or bool(joined and _AUTH_RE.search(joined))
    is_quota = (status_code in QUOTA_STATUS_CODES) or bool(joined and _QUOTA_RE.search(joined))
    # OpenCode Go returns 403 / provider.go-access with "subscribe" text when a
    # key has no active Go subscription — treat as auth/entitlement rather than
    # a tier-retryable quota hit.
    if is_auth and (status_code in AUTH_STATUS_CODES or (kind or "").lower() == "provider.go-access"):
        if not (joined and re.search(r"usage exceeded|usage limit|credit balance|out of credits", joined, re.I)):
            is_quota = False
    return (is_auth or is_quota), is_quota, is_auth


def actionable_refusal(message: str | None, *, model: str | None = None,
                       quota: bool = False, auth_error: bool = False) -> str:
    """Short, owner-facing refusal sentence with a next step in Settings."""
    clean = " ".join((message or "provider refused the request").split())[:260]
    prefix = "out of quota/credit: " if quota and not auth_error else ""
    guidance = _backend_guidance(model, quota=quota and not auth_error)
    if guidance.lower() in clean.lower() or "settings › connections" in clean.lower():
        return f"{prefix}{clean}"
    sep = " " if clean.endswith((".", "!", "?")) else ". "
    return f"{prefix}{clean}{sep}{guidance}"


def login_refusal(model: str | None = None) -> str | None:
    """Return an actionable refusal string when OpenCode (or ``model``'s backend)
    has no usable credential, else None."""
    state = opencode.login_state()
    if not state.get("connected"):
        reason = state.get("reason") or "no model source is connected"
        return actionable_refusal(
            f"OpenCode is not connected: {reason}", model=model, auth_error=True)
    if model and "/" in model:
        prov = model.split("/", 1)[0]
        connected = set(state.get("opencode_providers") or [])
        if prov not in connected:
            backend = next(
                (b for b in (state.get("backends") or [])
                 if b.get("opencode_id") == prov),
                None,
            )
            if backend is not None:
                why = backend.get("reason") or f"{backend.get('name') or prov} is not connected"
                return actionable_refusal(why, model=model, auth_error=True)
    return None


def serve_argv(port: int) -> list[str]:
    return opencode.serve_argv(port)


def env(base: dict | None = None, *, extra_config: dict | None = None,
        server_password: str | None = None,
        command_scratch: Path | None = None) -> dict:
    """``loam_opencode.env`` less the Claude login, with project config disabled
    so nothing in a git checkout overrides the lane. When ``command_scratch`` is
    given (an engineer job, never the reviewer), installs the ``engineer-bash``
    handoff shim for 10-minute foreground commands."""
    out = opencode.env(base, extra_config=extra_config,
                       server_password=server_password)
    out.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    out["OPENCODE_DISABLE_PROJECT_CONFIG"] = "1"
    if command_scratch is not None:
        shim = str(SHIM_DIR)
        for key in ("PATH", "LOAM_WALL_PATH"):
            current = out.get(key)
            if current:
                parts = [p for p in current.split(os.pathsep) if p != shim]
                out[key] = os.pathsep.join([shim, *parts])
            elif key == "PATH":
                out[key] = os.pathsep.join([shim, "/usr/bin", "/bin"])
        # OpenCode prefers $SHELL when set; pointing it at bin/engineer-path/bash
        # keeps its basename `bash` for syntax parsing while routing foreground
        # `-c` commands through engineer-bash (which restores SHELL in clean_env).
        shim_bash = SHIM_DIR / "bash"
        if shim_bash.exists():
            out["SHELL"] = str(shim_bash)
        else:
            out.pop("SHELL", None)
        out["LOAM_COMMAND_SHELL"] = "/bin/bash"
        out["LOAM_COMMAND_SCRATCH"] = str(command_scratch)
        out["LOAM_COMMAND_PATH_SHIM"] = shim
        out["LOAM_COMMAND_STREAM"] = "1"
    return out


def session_db() -> Path:
    return opencode.session_db()


def session_exists(session_id: str | None) -> bool:
    """Whether ``session_id`` exists in OpenCode's local SQLite store (2.x
    ``session_v2`` or pre-migration 1.x ``session``).

    Does not require matching ``directory``: a finished job's worktree is
    removed after landing, and a continuation forks the session and moves the
    fork into its own new worktree via stable ``POST /api/session/<id>/move``.
    """
    if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id:
        return False
    return opencode.session_exists_in_db(session_id)


def _error_details(payload: object) -> tuple[str, str | None, int | None]:
    """Extract ``(message, error_type, status_code)`` from an HTTP/SSE error."""
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            err_type, msg = opencode.error_details(err)
            status = err.get("status")
            if not isinstance(status, int) or isinstance(status, bool):
                data = err.get("data") if isinstance(err.get("data"), dict) else {}
                status = data.get("statusCode")
                if not isinstance(status, int) or isinstance(status, bool):
                    status = err.get("statusCode") if isinstance(err.get("statusCode"), int) else None
            return msg, (err_type or None), status
        msg = str(payload.get("message") or err or "").strip()
        return msg, None, None
    if isinstance(payload, str):
        return payload.strip()[:400], None, None
    return "", None, None


def terminal_retry(payload: dict | None) -> str | None:
    """True-ish reason string when OpenCode's retry event should abort immediately."""
    base = opencode.is_terminal_retry(payload)
    if base:
        return base
    if not isinstance(payload, dict):
        return None
    attempt = payload.get("attempt")
    if isinstance(payload.get("error"), dict):
        msg, kind, status = _error_details({"error": payload["error"]})
    elif payload.get("type") == "retry":
        msg, kind, status = str(payload.get("message") or "").strip(), None, None
    else:
        return None
    _, quota, auth = classify_error(msg, kind=kind, status_code=status)
    if auth:
        return msg or "Provider authentication error"
    if quota and (re.search(r"\b402\b|payment required|insufficient\s+(?:credits?|balance|funds)|out of credits?", msg, re.I)
                  or status == 402
                  or (isinstance(attempt, int) and attempt >= 2)):
        return msg or "Provider quota or credit exhausted"
    return None


def _descendants(pid: int) -> list[int]:
    kids: dict[int, list[int]] = {}
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            ppid = int(stat[stat.rindex(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(entry.name))
    found, todo = [], [pid]
    while todo:
        for child in kids.get(todo.pop(), []):
            if child not in found:
                found.append(child)
                todo.append(child)
    return found


def _signal_tree(root_pid: int, sig: int) -> None:
    """Signal ``root_pid``'s process group, plus any owned descendants (for
    platform jobs where ``root_pid`` is a root-owned ``sudo unshare`` wrapper)."""
    codex.kill_group(root_pid, sig)
    my_pgid = os.getpgrp()
    seen_groups = {my_pgid}
    for pid in _descendants(root_pid):
        try:
            pgid = os.getpgid(pid)
        except OSError:
            pgid = None
        if pgid and pgid not in seen_groups:
            seen_groups.add(pgid)
            try:
                os.killpg(pgid, sig)
                continue
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def end(proc: subprocess.Popen, grace: float = 10.0) -> None:
    """Stop ``opencode serve`` and its entire process tree: SIGTERM, then SIGKILL."""
    _signal_tree(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.15)
    _signal_tree(proc.pid, signal.SIGKILL)
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        pass


class Run:
    """What an OpenCode 2.x job/review SSE stream reported for this single run."""

    def __init__(self, resumed: str | None = None, model: str | None = None,
                 effort: str | None = None):
        self.asked = resumed
        self.session_id: str | None = None
        self.model: str | None = model
        self.effort: str | None = effort
        self.steps = 0
        self.tool_calls = 0
        self.responses = 0
        self.turns = 0
        self.subagents = 0
        self.reply = ""
        self.failed: str | None = None
        self.error_kind: str | None = None
        self.error_status: int | None = None
        self.account_refused = False
        self.quota = False
        self.auth_error = False
        self.refusal_text: str | None = None
        self.usage: dict[str, int] = {
            "input_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
        }
        self._cost_reported = 0.0
        self._saw_reported_cost = False
        self.cost_usd: float | None = None
        self.cost_source: str = "none"
        self.capped = False
        self.cancelled = False
        self.seen_idle = False
        self.saw_busy = False
        self.refused_tools: list[dict] = []
        self._child_parents: dict[str, str] = {}
        self._running_jobs: dict[str, str | None] = {}  # jobID -> childSessionID
        self._part_text: dict[str, str] = {}
        self._tool_names: dict[str, str] = {}
        self._seen_tools: set[str] = set()
        self._seen_steps: set[str] = set()
        self._seen_text_parts: set[str] = set()

    @property
    def has_running_jobs(self) -> bool:
        return bool(self._running_jobs)

    @property
    def running_child_sessions(self) -> list[str]:
        return [
            csid for csid in self._running_jobs.values()
            if isinstance(csid, str) and csid
        ]

    def belongs(self, sid: str | None) -> bool:
        if not sid or not self.session_id:
            return False
        cur = sid
        seen = set()
        while cur and cur not in seen:
            if cur == self.session_id:
                return True
            seen.add(cur)
            cur = self._child_parents.get(cur)
        return False

    def set_error(self, message: str, *, kind: str | None = None,
                  status_code: int | None = None) -> None:
        self.failed = message
        if kind:
            self.error_kind = kind
        if status_code is not None:
            self.error_status = status_code

    def read_event(self, obj: dict) -> str | None:
        """Consume one OpenCode 2.x SSE event dict.

        Returns ``"idle"`` when the root session has finished an execution,
        ``"retry_abort"`` when a terminal retry should be interrupted
        immediately, else ``None``.
        """
        if not isinstance(obj, dict):
            return None
        kind = obj.get("type")
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}

        if kind == "session.created":
            sid = data.get("sessionID")
            parent_id = data.get("parentID")
            if isinstance(sid, str) and isinstance(parent_id, str) and parent_id:
                if sid not in self._child_parents and self.belongs(parent_id):
                    self.subagents += 1
                self._child_parents[sid] = parent_id
            return None

        if kind == "experimental.job.updated":
            info = data.get("info") if isinstance(data.get("info"), dict) else {}
            jid = info.get("id")
            owner_sid = info.get("sessionID")
            status = info.get("status")
            if info.get("kind") == "subagent":
                child_sid = info.get("childSessionID")
                if isinstance(child_sid, str) and isinstance(owner_sid, str) and owner_sid:
                    if child_sid not in self._child_parents and self.belongs(owner_sid):
                        self.subagents += 1
                    self._child_parents[child_sid] = owner_sid
            if isinstance(jid, str) and self.belongs(owner_sid):
                if status == "running":
                    self._running_jobs[jid] = info.get("childSessionID")
                elif status in ("completed", "error", "cancelled"):
                    self._running_jobs.pop(jid, None)
            return None

        sid = data.get("sessionID")
        if not self.belongs(sid):
            return None
        is_root = (sid == self.session_id)

        if kind == "session.execution.started":
            if is_root:
                self.saw_busy = True
            return None

        if kind == "session.step.started":
            if is_root:
                self.saw_busy = True
                mobj = data.get("model")
                if isinstance(mobj, dict):
                    prov_id = mobj.get("providerID")
                    mod_id = mobj.get("id")
                    if isinstance(prov_id, str) and isinstance(mod_id, str) and prov_id and mod_id:
                        self.model = f"{prov_id}/{mod_id}"
            return None

        if kind == "session.text.delta":
            if is_root and isinstance(data.get("delta"), str):
                pid = f"{data.get('assistantMessageID') or ''}:{data.get('ordinal', 0)}"
                self._part_text[pid] = self._part_text.get(pid, "") + data["delta"]
            return None

        if kind == "session.text.ended":
            if is_root:
                txt = data.get("text")
                if isinstance(txt, str) and txt.strip():
                    pid = f"{data.get('assistantMessageID') or ''}:{data.get('ordinal', 0)}"
                    self._part_text[pid] = txt
                    if pid not in self._seen_text_parts:
                        self._seen_text_parts.add(pid)
                        self.responses += 1
                    self.reply = txt
            return None

        if kind == "session.tool.input.started":
            call_id = data.get("id")
            name = data.get("name")
            if isinstance(call_id, str) and isinstance(name, str) and name:
                self._tool_names[call_id] = name
            return None

        if kind in ("session.tool.success", "session.tool.failed"):
            call_id = data.get("id")
            if call_id not in self._seen_tools:
                if isinstance(call_id, str):
                    self._seen_tools.add(call_id)
                self.tool_calls += 1
                if kind == "session.tool.failed":
                    msg, _, _ = _error_details({"error": data.get("error")})
                    if not msg:
                        msg = opencode.format_tool_content(data.get("content"))
                    self.refused_tools.append({
                        "tool": self._tool_names.get(call_id or "", "tool"),
                        "error": str(msg)[:300],
                    })
            return None

        if kind in ("session.step.ended", "session.step.failed"):
            mid = data.get("assistantMessageID")
            if not (isinstance(mid, str) and mid in self._seen_steps):
                if isinstance(mid, str):
                    self._seen_steps.add(mid)
                self.steps += 1
                tokens = data.get("tokens")
                if isinstance(tokens, dict):
                    step_usage = opencode._usage_from_tokens(tokens)  # noqa: SLF001
                    opencode._add_usage(self.usage, step_usage)  # noqa: SLF001
                    reasoning = tokens.get("reasoning")
                    if isinstance(reasoning, (int, float)) and not isinstance(reasoning, bool) and reasoning > 0:
                        self.usage["reasoning_tokens"] += int(reasoning)
                step_cost = data.get("cost")
                if isinstance(step_cost, (int, float)) and not isinstance(step_cost, bool) and step_cost > 0:
                    self._cost_reported += float(step_cost)
                    self._saw_reported_cost = True
            if kind == "session.step.failed" and is_root and isinstance(data.get("error"), dict):
                msg, err_type, status = _error_details({"error": data["error"]})
                if err_type and ("abort" in err_type.lower() or "interrupt" in err_type.lower()) and (self.cancelled or self.capped):
                    return None
                if msg or err_type:
                    self.set_error(msg or err_type or "OpenCode turn failed",
                                   kind=err_type, status_code=status)
            return None

        if kind == "session.retry.scheduled" and is_root:
            reason = terminal_retry(data)
            if reason:
                _, err_type, status = _error_details({"error": data.get("error")})
                self.set_error(reason, kind=err_type, status_code=status)
                return "retry_abort"
            return None

        if kind == "session.execution.succeeded" and is_root:
            self.seen_idle = True
            return "idle"

        if kind == "session.execution.failed" and is_root:
            msg, err_type, status = _error_details({"error": data.get("error")})
            if not (err_type and ("abort" in err_type.lower() or "interrupt" in err_type.lower()) and (self.cancelled or self.capped)):
                self.set_error(msg or err_type or "OpenCode turn failed",
                               kind=err_type, status_code=status)
            self.seen_idle = True
            return "idle"

        if kind == "session.execution.interrupted" and is_root:
            if not (self.cancelled or self.capped) and not self.failed:
                self.set_error("OpenCode turn interrupted", kind="interrupted")
            self.seen_idle = True
            return "idle"

        return None

    def read(self, line: str) -> str | None:
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return None
        return self.read_event(obj)

    def finalize(self) -> None:
        if not self.reply and self._part_text:
            non_empty = [v for v in self._part_text.values() if v.strip()]
            if non_empty:
                self.reply = non_empty[-1]
        if self._saw_reported_cost and self._cost_reported > 0:
            self.cost_usd = round(self._cost_reported, 6)
            self.cost_source = "reported"
        elif self.model and self.model.startswith("fireworks-ai/") and self.has_tokens:
            est = opencode._estimate_cost_usd(self.model, self.usage)  # noqa: SLF001
            if est is not None and est > 0:
                self.cost_usd = est
                self.cost_source = "estimated"
        if self.failed:
            refused, quota, auth = classify_error(
                self.failed, kind=self.error_kind, status_code=self.error_status)
            self.account_refused = refused or self.account_refused
            self.quota = quota or self.quota
            self.auth_error = auth or self.auth_error
            if self.account_refused and not self.refusal_text:
                self.refusal_text = actionable_refusal(
                    self.failed, model=self.model,
                    quota=self.quota, auth_error=self.auth_error)

    @property
    def has_tokens(self) -> bool:
        return any(self.usage.get(k, 0) > 0 for k in (
            "input_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens", "output_tokens",
        ))

    @property
    def round_trips(self) -> int:
        """API round trips: unique ``session.step.ended`` events when emitted,
        else tool calls plus prompt turns."""
        return self.steps if self.steps else (self.tool_calls + self.turns)


def _http_json(port: int, auth: str, directory: str, method: str, path: str,
               body: dict | None = None,
               timeout: float = REQUEST_TIMEOUT_S) -> tuple[int, object]:
    headers = {
        "Authorization": auth,
        "Accept": "application/json",
        "x-opencode-directory": opencode.directory_header(directory),
    }
    encoded = None
    if body is not None:
        encoded = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=encoded, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        status = resp.status
    finally:
        conn.close()
    if not raw.strip():
        return status, None
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, raw


def _same_dir(a: str | None, b: str) -> bool:
    if not a:
        return False
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return os.path.normpath(a) == os.path.normpath(b)


def _start_sse(port: int, auth: str, directory: str, inbox: queue.Queue,
               stop_flag: threading.Event,
               conn_holder: list) -> threading.Event:
    ready = threading.Event()

    def reader() -> None:
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30.0)
            conn_holder.append(conn)
            conn.request("GET", "/api/event", headers={
                "Authorization": auth,
                "Accept": "text/event-stream",
                "x-opencode-directory": opencode.directory_header(directory),
            })
            resp = conn.getresponse()
            if resp.status != 200:
                inbox.put(None)
                return
            if conn.sock is not None:
                conn.sock.settimeout(None)
            ready.set()
            data_lines: list[str] = []
            while not stop_flag.is_set():
                raw = resp.fp.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if data_lines:
                        payload = "\n".join(data_lines)
                        data_lines.clear()
                        try:
                            obj = json.loads(payload)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(obj, dict):
                            inbox.put(obj)
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip(" "))
        except OSError:
            pass
        finally:
            ready.set()
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            inbox.put(None)

    threading.Thread(target=reader, name="opencode-job-sse", daemon=True).start()
    return ready


def _has_pending_work(port: int, auth: str, directory: str, sid: str,
                      state: Run) -> bool:
    if state.has_running_jobs:
        return True
    try:
        st, payload = _http_json(
            port, auth, directory, "GET",
            f"/api/experimental/job?sessionID={urllib.parse.quote(sid, safe='')}"
            "&descendants=true&status=running",
            timeout=5.0,
        )
        if st == 200:
            jobs = opencode.unwrap_data(payload)
            if isinstance(jobs, list) and jobs:
                return True
    except OSError:
        pass
    try:
        st, payload = _http_json(
            port, auth, directory, "GET", f"/api/session/{sid}/inbox", timeout=5.0)
        if st == 200:
            inbox = opencode.unwrap_data(payload)
            if isinstance(inbox, list) and inbox:
                return True
    except OSError:
        pass
    return False


def run(*,
        cwd: str,
        timeout: int | None,
        job_dir: Path,
        stderr: Path,
        prompt: str,
        instructions_file: Path,
        mcp_servers: dict[str, dict] | None = None,
        model: str | None = None,
        effort: str | None = None,
        resume_from: str | None = None,
        on_thread=None,
        command_for_port=None,
        cancel_marker: Path | None = None,
        max_turns: int | None = None,
        record_stream: bool = True,
        stop_quiet_commands: bool = False,
        command_scratch: Path | None = None,
        allow_approvals: bool = True,
        disable_builtin_tools: bool = False,
        agent: str | None = None,
        extra_config: dict | None = None,
        ephemeral: bool = False,
        check_login: bool = True,
        record_spend: bool = True,
        base_env: dict | None = None,
        ) -> tuple[int, Run, bool]:
    """Run one OpenCode 2.x job or reviewer session: ``(returncode, Run, timed_out)``.

    Streams every SSE event line by line into ``job_dir / STREAM`` (when
    ``record_stream`` is true) so the launcher's heartbeat reflects live
    activity. Ends the server's entire process group on completion, timeout,
    turn cap, cancellation, or error.
    """
    chosen_model, chosen_effort = resolve_model(model, effort)
    state = Run(resumed=resume_from, model=chosen_model, effort=chosen_effort)
    cap = eng.MAX_TURNS if max_turns is None else max_turns

    if check_login:
        refused = login_refusal(chosen_model)
        if refused:
            state.account_refused = True
            state.auth_error = True
            state.failed = refused
            state.refusal_text = refused
            try:
                stderr.write_text(refused + "\n", encoding="utf-8")
            except OSError:
                pass
            return 1, state, False

    split = opencode.split_model(chosen_model)
    if split is None:
        msg = actionable_refusal(
            "OpenCode has no connected model available",
            model=chosen_model, auth_error=True)
        state.account_refused = True
        state.auth_error = True
        state.failed = msg
        state.refusal_text = msg
        try:
            stderr.write_text(msg + "\n", encoding="utf-8")
        except OSError:
            pass
        return 1, state, False
    state.model = f"{split[0]}/{split[1]}"
    mref = opencode.model_ref(state.model, variant=chosen_effort)

    target_agent = agent or ("loam-reviewer" if disable_builtin_tools else None)
    overlay = (dict(extra_config) if extra_config is not None
               else reviewer_overlay(instructions_file, mcp_servers, target_agent or "loam-reviewer")
               if disable_builtin_tools
               else engineer_overlay(instructions_file, mcp_servers))
    port = opencode.pick_port()
    password = secrets.token_urlsafe(24)
    auth = opencode.basic_auth_header(password)
    run_env = env(base_env, extra_config=overlay, server_password=password,
                  command_scratch=command_scratch)
    command = command_for_port(port) if command_for_port is not None else serve_argv(port)
    directory = str(Path(cwd).resolve())
    deadline = (time.monotonic() + timeout) if timeout is not None else None
    stream_path = (job_dir / STREAM) if record_stream else Path(os.devnull)
    timed_out = False
    proc: subprocess.Popen | None = None
    sse_stop = threading.Event()
    sse_conns: list[http.client.HTTPConnection] = []
    stuck = None
    sid: str | None = None

    def is_cancelled() -> bool:
        return bool(cancel_marker is not None and cancel_marker.is_file())

    def req_sync(method: str, path: str, body: dict | None = None,
                 timeout: float = REQUEST_TIMEOUT_S) -> tuple[int, object]:
        return _http_json(port, auth, directory, method, path, body=body, timeout=timeout)

    def abort_session() -> None:
        if proc is not None and proc.poll() is None:
            for csid in state.running_child_sessions:
                try:
                    _http_json(port, auth, directory, "POST",
                               f"/api/session/{csid}/interrupt", timeout=2.0)
                except OSError:
                    pass
            if sid:
                try:
                    _http_json(port, auth, directory, "POST",
                               f"/api/session/{sid}/interrupt", timeout=3.0)
                except OSError:
                    pass

    with open(stderr, "w", encoding="utf-8") as err, \
            open(stream_path, "a", encoding="utf-8") as out:
        try:
            try:
                proc = subprocess.Popen(
                    command, cwd=cwd, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=err, text=True,
                    env=run_env, start_new_session=True,
                )
            except OSError as exc:
                state.set_error(f"could not start opencode serve: {exc}")
                state.finalize()
                return 1, state, False

            # Wait for /api/info and asynchronous location boot (agent + MCP).
            startup_end = time.monotonic() + STARTUP_TIMEOUT_S
            if deadline is not None:
                startup_end = min(startup_end, deadline)
            healthy = False
            while time.monotonic() < startup_end:
                if is_cancelled():
                    state.cancelled = True
                    return -signal.SIGTERM, state, False
                if proc.poll() is not None:
                    state.set_error(f"opencode serve exited {proc.returncode} before ready")
                    break
                try:
                    st, _ = _http_json(port, auth, directory, "GET",
                                       "/api/info", timeout=2.0)
                    if st == 200:
                        healthy = True
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            if not healthy:
                if deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                elif not state.failed:
                    state.set_error(
                        f"opencode serve did not answer /api/info within "
                        f"{STARTUP_TIMEOUT_S:.0f}s")
                state.finalize()
                return (proc.returncode if proc.poll() is not None else 1), state, timed_out

            opencode.wait_location_ready_sync(
                req_sync,
                expected_agent=target_agent,
                wait_mcp=bool(mcp_servers),
                timeout=15.0,
            )

            # Create or fork (+ stable /move if worktree directory changed) session.
            try:
                if resume_from:
                    st, payload = _http_json(port, auth, directory, "GET",
                                             f"/api/session/{resume_from}", timeout=15.0)
                    if st == 404:
                        opencode.wait_v1_migration_sync(req_sync, timeout=30.0)
                        st, payload = _http_json(port, auth, directory, "GET",
                                                 f"/api/session/{resume_from}", timeout=15.0)
                    if st != 200:
                        msg, name, code = _error_details(payload)
                        state.set_error(
                            f"asked to resume session {resume_from} and it is "
                            f"unavailable ({msg or f'HTTP {st}'})",
                            kind=name, status_code=code or st)
                        state.finalize()
                        return 1, state, False
                    st, forked_raw = _http_json(port, auth, directory, "POST",
                                                f"/api/session/{resume_from}/fork",
                                                body={}, timeout=30.0)
                    forked = opencode.unwrap_data(forked_raw)
                    if st >= 400 or not isinstance(forked, dict) or not forked.get("id"):
                        msg, name, code = _error_details(forked_raw)
                        state.set_error(
                            f"could not fork session {resume_from}: "
                            f"{msg or f'HTTP {st}'}",
                            kind=name, status_code=code or st)
                        state.finalize()
                        return 1, state, False
                    sid = str(forked["id"])
                    loc = forked.get("location")
                    fork_dir = (loc.get("directory") if isinstance(loc, dict)
                                else forked.get("directory"))
                    if not _same_dir(fork_dir if isinstance(fork_dir, str) else None, directory):
                        st_m, moved = _http_json(
                            port, auth, directory, "POST",
                            f"/api/session/{sid}/move",
                            body={"directory": directory},
                            timeout=30.0,
                        )
                        if st_m not in (200, 204):
                            msg, name, code = _error_details(moved)
                            state.set_error(
                                f"could not move forked session {sid} into "
                                f"{directory}: {msg or f'HTTP {st_m}'}",
                                kind=name, status_code=code or st_m)
                            state.finalize()
                            return 1, state, False
                    if target_agent:
                        _http_json(port, auth, directory, "POST",
                                   f"/api/session/{sid}/agent",
                                   body={"agent": target_agent}, timeout=15.0)
                else:
                    create_body: dict = {"location": {"directory": directory}}
                    if target_agent:
                        create_body["agent"] = target_agent
                    if mref:
                        create_body["model"] = mref
                    st, created_raw = _http_json(port, auth, directory, "POST",
                                                 "/api/session", body=create_body,
                                                 timeout=30.0)
                    created = opencode.unwrap_data(created_raw)
                    if st >= 400 or not isinstance(created, dict) or not created.get("id"):
                        msg, name, code = _error_details(created_raw)
                        state.set_error(
                            f"opencode POST /api/session failed: {msg or f'HTTP {st}'}",
                            kind=name, status_code=code or st)
                        state.finalize()
                        return 1, state, False
                    sid = str(created["id"])
            except OSError as exc:
                state.set_error(f"opencode session setup failed: {exc}")
                state.finalize()
                return 1, state, False

            state.session_id = sid
            if on_thread:
                on_thread(sid)

            # Open SSE before submitting prompt so zero events are missed.
            inbox: queue.Queue = queue.Queue()
            sse_ready = _start_sse(port, auth, directory, inbox, sse_stop, sse_conns)
            if not sse_ready.wait(timeout=SSE_OPEN_TIMEOUT_S):
                state.set_error("opencode serve did not open /api/event stream")
                state.finalize()
                return 1, state, False

            try:
                if mref:
                    st_mod, mod_payload = _http_json(
                        port, auth, directory, "POST",
                        f"/api/session/{sid}/model",
                        body={"model": mref}, timeout=REQUEST_TIMEOUT_S)
                    if st_mod >= 400:
                        msg, name, code = _error_details(mod_payload)
                        state.set_error(msg or f"HTTP {st_mod}", kind=name, status_code=code or st_mod)
                        state.finalize()
                        return 1, state, False
                st, payload = _http_json(port, auth, directory, "POST",
                                         f"/api/session/{sid}/prompt",
                                         body={"text": prompt, "delivery": "steer"},
                                         timeout=REQUEST_TIMEOUT_S)
            except OSError as exc:
                state.set_error(f"opencode prompt failed: {exc}")
                state.finalize()
                return 1, state, False
            if st >= 400:
                msg, name, code = _error_details(payload)
                state.set_error(msg or f"HTTP {st}", kind=name, status_code=code or st)
                state.finalize()
                return 1, state, False
            state.turns += 1

            if stop_quiet_commands:
                stuck = loam_stuck.Watch(proc.pid, loam_stuck.opencode_busy, job_dir).start()

            while True:
                if is_cancelled():
                    state.cancelled = True
                    abort_session()
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                    abort_session()
                    break
                try:
                    obj = inbox.get(timeout=POLL_S)
                except queue.Empty:
                    if proc.poll() is not None:
                        if not state.failed and not is_cancelled():
                            state.set_error(
                                f"opencode serve exited {proc.returncode} before the run ended")
                        break
                    continue
                if obj is None:
                    if is_cancelled():
                        state.cancelled = True
                    elif not state.seen_idle and not state.failed:
                        state.set_error("opencode event stream closed before the run ended")
                    break

                raw_line = json.dumps(obj, ensure_ascii=False) + "\n"
                if record_stream:
                    out.write(raw_line)
                    out.flush()
                if stuck:
                    stuck.line(raw_line)

                ev_kind = obj.get("type")
                data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
                if ev_kind == "permission.asked":
                    req_id = data.get("id")
                    ev_sid = data.get("sessionID")
                    target_sid = ev_sid if isinstance(ev_sid, str) and ev_sid else sid
                    if isinstance(req_id, str) and (not ev_sid or state.belongs(ev_sid)):
                        decision = "once" if allow_approvals else "reject"
                        if not allow_approvals:
                            state.refused_tools.append({
                                "tool": str(data.get("action") or data.get("permission") or "permission"),
                                "error": "permission rejected by launcher",
                            })
                        try:
                            _http_json(port, auth, directory, "POST",
                                       f"/api/session/{target_sid}/permission/{req_id}/reply",
                                       body={"decision": decision}, timeout=10.0)
                        except OSError:
                            pass
                    continue
                if ev_kind == "form.created":
                    form = data.get("form") if isinstance(data.get("form"), dict) else data
                    form_id = form.get("id")
                    ev_sid = form.get("sessionID")
                    target_sid = ev_sid if isinstance(ev_sid, str) and ev_sid else sid
                    if isinstance(form_id, str) and (not ev_sid or state.belongs(ev_sid)):
                        try:
                            _http_json(port, auth, directory, "DELETE",
                                       f"/api/session/{target_sid}/form/{form_id}",
                                       timeout=10.0)
                        except OSError:
                            pass
                    continue

                signal_out = state.read_event(obj)
                if signal_out == "retry_abort":
                    abort_session()
                    break
                if signal_out == "idle":
                    if (not state.failed and not state.cancelled and not state.capped
                            and _has_pending_work(port, auth, directory, sid, state)):
                        state.seen_idle = False
                        continue
                    break
                if cap and state.round_trips >= cap and not state.capped:
                    state.capped = True
                    abort_session()
                    break
        finally:
            if stuck is not None:
                stuck.stop()
            if ephemeral and sid and proc is not None and proc.poll() is None:
                try:
                    _http_json(port, auth, directory, "DELETE",
                               f"/api/session/{sid}", timeout=5.0)
                except OSError:
                    pass
            sse_stop.set()
            for conn in sse_conns:
                try:
                    conn.close()
                except OSError:
                    pass
            natural_rc = proc.poll() if proc is not None else None
            if proc is not None:
                end(proc)

    if is_cancelled():
        state.cancelled = True
    state.finalize()
    if (record_spend and state.model and state.model.startswith("fireworks-ai/")
            and state.has_tokens):
        try:
            opencode.record_spend(state.model, state.cost_usd, state.usage,
                                  session_id=state.session_id)
        except OSError:
            pass

    if state.cancelled:
        return -signal.SIGTERM, state, False
    if timed_out:
        return -signal.SIGTERM, state, True
    if state.capped:
        return 0, state, False
    if state.failed:
        return (natural_rc if natural_rc not in (None, 0) else 1), state, False
    if not state.seen_idle:
        state.set_error("no idle event (the stream ended without finishing)")
        state.finalize()
        return (natural_rc if natural_rc not in (None, 0) else 1), state, False
    return 0, state, False


def _fmt_usd(amount: float) -> str:
    if amount >= 0.01:
        return f"${amount:.4f}"
    return f"${amount:.6f}"


def _go_meters_note() -> str:
    usage = opencode.read_usage()
    if not isinstance(usage, dict):
        return ""
    parts = []
    for key, label in (("five_hour", "5-hour"), ("seven_day", "weekly"), ("monthly", "monthly")):
        window = usage.get(key)
        if isinstance(window, dict) and isinstance(window.get("utilization"), (int, float)):
            parts.append(f"{label} {round(float(window['utilization']) * 100)}%")
    return f"; cached OpenCode Go meters: {', '.join(parts)}" if parts else ""


def usage_text(state: Run) -> str:
    """The receipt's cost cell for an OpenCode job — explicit about reported
    dollar cost vs catalog estimate vs unpriced/subscription runs."""
    u = state.usage
    if not state.has_tokens and state.cost_usd is None:
        return "no token or cost reading reported by OpenCode"
    cache_bits = [f"{u.get('cache_read_input_tokens', 0):,} cached"]
    if u.get("cache_creation_input_tokens", 0):
        cache_bits.append(f"{u['cache_creation_input_tokens']:,} cache write")
    out_text = f"{u.get('output_tokens', 0):,} output"
    if u.get("reasoning_tokens", 0):
        out_text += f" ({u['reasoning_tokens']:,} of it reasoning)"
    tokens = f"{u.get('input_tokens', 0):,} input tokens ({', '.join(cache_bits)}), {out_text}"
    if state.cost_source == "reported" and state.cost_usd is not None:
        return f"{_fmt_usd(state.cost_usd)} (reported by OpenCode); {tokens}"
    if state.cost_source == "estimated" and state.cost_usd is not None:
        return (f"~{_fmt_usd(state.cost_usd)} (estimated from Fireworks catalog "
                f"rates; OpenCode reported no dollar cost); {tokens}")
    if state.model and state.model.startswith("opencode-go/"):
        return f"{tokens}; no dollar cost stated (OpenCode Go subscription){_go_meters_note()}"
    return f"{tokens}; no dollar cost stated by OpenCode (no catalog pricing for this model)"
