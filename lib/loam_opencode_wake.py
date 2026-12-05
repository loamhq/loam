"""A persona's wake or cron on OpenCode.

A persona's wakes, crons, and unattended deliveries run on the persona's own
provider (``agent.json`` ``provider``). ``bin/wake`` chooses; this is the
OpenCode half, following ``lib/loam_codex_wake.py``.

**The same inputs as a Claude/Codex wake.** ``.opencode/opencode.json`` points
OpenCode at the persona's rendered shared instructions file and every configured
MCP server (Loam, engineer, plugins). For a wake or cron, ``OPENCODE_CONFIG_CONTENT``
appends a temporary instruction file carrying the unattended wake header and,
for a cron, the cron body.

**Why ``opencode serve`` over ``opencode run``.** ``opencode serve`` lets the
wake subscribe to structured SSE events, reply to any stray permission or
question request without hanging, separate child subagent sessions from the
root reply, delete ephemeral identity-probe sessions cleanly, and reuse the
exact same protocol as the interactive broker (``OpenCodeSession``).

Pure stdlib, synchronous: ``bin/wake`` is a oneshot, one process per run.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import queue
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import loam_codex as codex
import loam_opencode as opencode
import loam_waiters as lw

WAKE_NOTE = (
    "This run is launched through Loam's wake launcher on OpenCode "
    "(unattended: nobody is in a conversation with you, and a question for a "
    "person gets no answer)."
)

REQUEST_TIMEOUT_S = 90.0
STARTUP_TIMEOUT_S = 30.0
PROBE_TIMEOUT_S = 120.0
POLL_S = 2.0

ACCOUNT_WORDS = (
    "401", "403", "unauthorized", "invalid api key", "incorrect api key",
    "authentication", "not logged in", "log in", "login",
    "entitlement", "subscription", "subscribe", "usage exceeded",
    "insufficient_quota", "quota", "usage limit", "rate limit",
    "billing", "credit balance",
)

# Built-in tools to disable during the tool-less identity preflight.
_PROBE_DISABLED_TOOLS = {
    "bash": False, "read": False, "edit": False, "write": False,
    "glob": False, "grep": False, "list": False, "task": False,
    "webfetch": False, "websearch": False, "skill": False,
    "todowrite": False, "todoread": False, "question": False,
    "lsp": False, "patch": False, "multiedit": False,
}


class OpenCodeWakeError(Exception):
    """OpenCode could not run the lane: not started, not answering, or refused."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


class OpenCodeResumeError(OpenCodeWakeError):
    """OpenCode could not find or resume the recorded session; caller may fall back."""


def _account_words(text: str | None) -> bool:
    flat = (text or "").lower()
    return any(word in flat for word in ACCOUNT_WORDS)


def lane_block(lane_label: str, lane_path: Path, lane_text: str) -> str:
    return f"# Lane: {lane_label} ({lane_path})\n\n{lane_text.strip()}"


def wake_supplement(lane_label: str, lane_path: Path | None,
                    lane_text: str | None) -> str:
    """Supplemental instructions appended for a wake or cron via
    ``OPENCODE_CONFIG_CONTENT`` (``.opencode/opencode.json`` already loads the
    persona's shared instructions)."""
    parts = [WAKE_NOTE]
    if lane_text is not None and lane_path is not None:
        parts.append(lane_block(lane_label, lane_path, lane_text))
    return "\n\n".join(parts) + "\n"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _disabled_mcp_overlay(workspace: Path) -> dict[str, dict]:
    """Disable every MCP server declared in ``.opencode/opencode.json`` so the
    identity probe never spawns MCP subprocesses."""
    cfg_path = workspace / opencode.CONFIG_FILE
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        return {}
    out: dict[str, dict] = {}
    for name in mcp:
        if name in ("timeout", "servers"):
            continue
        if isinstance(name, str) and name:
            out[name] = {"enabled": False}
    servers = mcp.get("servers")
    if isinstance(servers, dict):
        for name in servers:
            if isinstance(name, str) and name:
                out[name] = {"enabled": False}
    return out


@dataclass
class Outcome:
    """What one run on OpenCode came to."""
    ok: bool = False
    reply: str = ""
    thread_id: str | None = None
    model: str | None = None
    turns: int = 0
    tool_calls: int = 0
    subagents: int = 0
    error: str | None = None
    error_kind: str | None = None
    usage: dict = field(default_factory=dict)
    cost_usd: float | None = None
    events: list = field(default_factory=list)

    @property
    def round_trips(self) -> int:
        return self.tool_calls + self.turns


class OpenCodeServer:
    """One ``opencode serve`` in the persona's workspace, with HTTP JSON calls
    and a background SSE reader putting events onto ``self.inbox``."""

    def __init__(self, workspace: Path, env: dict, *,
                 port: int | None = None, password: str | None = None,
                 argv: list[str] | None = None,
                 temp_files: list[Path] | None = None):
        self.workspace = workspace
        self.port = port or _free_port()
        self.password = password or secrets.token_urlsafe(24)
        self._temp_files = list(temp_files or [])
        token = base64.b64encode(f"opencode:{self.password}".encode("utf-8")).decode("ascii")
        self._auth = f"Basic {token}"
        run_env = {**env, "OPENCODE_SERVER_PASSWORD": self.password}
        cmd = argv or [
            opencode.OPENCODE, "serve",
            "--hostname", "127.0.0.1",
            "--port", str(self.port),
            "--pure",
        ]
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(workspace),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                env=run_env,
                start_new_session=True,
            )
        except OSError as exc:
            self._cleanup_temps()
            raise OpenCodeWakeError(f"could not start opencode: {exc}") from exc
        self.inbox: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._sse_conn: http.client.HTTPConnection | None = None
        self._sse_thread: threading.Thread | None = None
        self._sse_ready = threading.Event()
        self._stderr_lines: list[str] = []
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        try:
            self._wait_ready()
            self._start_sse()
        except Exception:
            self.close()
            raise

    def _drain_stderr(self) -> None:
        if self.proc.stderr is None:
            return
        try:
            for line in self.proc.stderr:
                if len(self._stderr_lines) < 40:
                    self._stderr_lines.append(line.rstrip())
        except OSError:
            pass

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                detail = "; ".join(self._stderr_lines[-5:])
                raise OpenCodeWakeError(
                    f"opencode serve exited {self.proc.returncode}"
                    + (f": {detail}" if detail else "")
                )
            try:
                status, _ = self.http("GET", "/global/health", timeout=2.0)
                if status == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        raise OpenCodeWakeError(
            f"opencode serve did not answer /global/health within {STARTUP_TIMEOUT_S:.0f}s"
        )

    def _start_sse(self) -> None:
        self._sse_thread = threading.Thread(target=self._read_sse, daemon=True)
        self._sse_thread.start()
        if not self._sse_ready.wait(timeout=10.0):
            raise OpenCodeWakeError("opencode serve did not open /event stream")

    def _read_sse(self) -> None:
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30.0)
            self._sse_conn = conn
            headers = {
                "Authorization": self._auth,
                "Accept": "text/event-stream",
            }
            path = "/event?directory=" + urllib.parse.quote(str(self.workspace), safe="")
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                self.inbox.put(None)
                return
            # Clear socket read timeout once stream is open so quiet turns don't break SSE.
            if conn.sock is not None:
                conn.sock.settimeout(None)
            self._sse_ready.set()
            data_lines: list[str] = []
            while not self._stop.is_set():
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
                            self.inbox.put(obj)
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip(" "))
        except OSError:
            pass
        finally:
            self._sse_ready.set()
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            self.inbox.put(None)

    def http(self, method: str, path: str, body: dict | None = None,
             timeout: float = REQUEST_TIMEOUT_S) -> tuple[int, object]:
        sep = "&" if "?" in path else "?"
        full = f"{path}{sep}directory={urllib.parse.quote(str(self.workspace), safe='')}"
        headers = {"Authorization": self._auth, "Accept": "application/json"}
        encoded = None
        if body is not None:
            encoded = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, full, body=encoded, headers=headers)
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

    def request(self, method: str, path: str, body: dict | None = None,
                timeout: float = REQUEST_TIMEOUT_S) -> object:
        try:
            status, payload = self.http(method, path, body=body, timeout=timeout)
        except OSError as exc:
            raise OpenCodeWakeError(f"opencode {method} {path}: {exc}") from exc
        if status >= 400:
            msg = _error_text(payload) or f"HTTP {status}"
            raise OpenCodeWakeError(
                f"opencode {method} {path}: {msg}",
                refused=(status in (401, 403) or _account_words(msg)),
            )
        return payload

    def next_event(self, timeout: float = POLL_S):
        """Next SSE event dict, ``None`` when stream ended, or ``False`` on poll timeout."""
        try:
            obj = self.inbox.get(timeout=timeout)
        except queue.Empty:
            return False
        if obj is None:
            self.inbox.put(None)
        return obj

    def _cleanup_temps(self) -> None:
        for p in self._temp_files:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        self._temp_files.clear()

    def close(self) -> None:
        self._stop.set()
        if self._sse_conn is not None:
            try:
                self._sse_conn.close()
            except OSError:
                pass
        if self.proc.poll() is None:
            codex.kill_group(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                codex.kill_group(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
        self._cleanup_temps()


def _error_text(payload: object) -> str:
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            return str(data.get("message") or err.get("message") or err.get("name") or "")
        return str(payload.get("message") or err or "")
    if isinstance(payload, str):
        return payload.strip()[:400]
    return ""


def open_server(workspace: Path, *, supplement: str | None = None,
                probe: bool = False, env: dict | None = None,
                session_file: Path | None = None) -> OpenCodeServer:
    """Launch an ``opencode serve`` in ``workspace`` with refreshed instructions
    and skills."""
    try:
        name = json.loads((workspace / "agent.json").read_text(encoding="utf-8"))["name"]
    except (OSError, ValueError, KeyError, TypeError):
        name = None
    if name:
        opencode.write_instructions(name, workspace)
        import loam_skills  # noqa: PLC0415
        loam_skills.quiet_refresh(workspace)

    temp_files: list[Path] = []
    if session_file is not None:
        temp_files.append(session_file)
    extra_cfg: dict = {}
    if supplement:
        fd, tmp = tempfile.mkstemp(prefix="loam-oc-wake-", suffix=".md")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(supplement)
        tmp_path = Path(tmp)
        temp_files.append(tmp_path)
        extra_cfg["instructions"] = [str(tmp_path)]
    if probe:
        disabled_mcp = _disabled_mcp_overlay(workspace)
        if disabled_mcp:
            extra_cfg["mcp"] = disabled_mcp
        extra_cfg["permission"] = "deny"
    else:
        extra_cfg["permission"] = "allow"

    run_env = env_for_lane(env, extra_config=extra_cfg)
    if session_file is not None:
        run_env[lw.SESSION_FILE_ENV] = str(session_file)
    try:
        return OpenCodeServer(workspace, run_env, temp_files=temp_files)
    except Exception:
        for p in temp_files:
            p.unlink(missing_ok=True)
        raise


def drive(server: OpenCodeServer, session_id: str, prompt: str, *,
          model: str | None = None, effort: str | None = None,
          outcome: Outcome | None = None, deadline: float | None = None,
          allow_approvals: bool = True, disable_tools: bool = False) -> Outcome:
    """Send ``prompt`` to ``session_id`` and pump SSE events until the root
    session goes idle (or errors/times out)."""
    out = outcome or Outcome(thread_id=session_id, model=model)
    started_at = time.monotonic()

    body: dict = {"parts": [{"type": "text", "text": prompt}]}
    split = opencode.split_model(model)
    if split:
        body["model"] = {"providerID": split[0], "modelID": split[1]}
        out.model = f"{split[0]}/{split[1]}"
    if effort:
        body["variant"] = effort
    if disable_tools:
        body["tools"] = dict(_PROBE_DISABLED_TOOLS)

    server.request("POST", f"/session/{session_id}/prompt_async", body=body)
    out.turns += 1

    child_parents: dict[str, str] = {}
    msg_roles: dict[str, str] = {}
    seen_tools: set[str] = set()
    seen_steps: set[str] = set()
    usage_total: dict[str, int] = {
        "input_tokens": 0, "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0, "output_tokens": 0,
    }
    cost_total = 0.0
    part_text: dict[str, str] = {}
    part_types: dict[str, str] = {}
    saw_busy = False

    def belongs(sid: str | None) -> bool:
        cur = sid
        seen = set()
        while cur and cur not in seen:
            if cur == session_id:
                return True
            seen.add(cur)
            cur = child_parents.get(cur)
        return False

    while True:
        if deadline is not None and time.monotonic() > deadline:
            try:
                server.http("POST", f"/session/{session_id}/abort", timeout=5.0)
            except OSError:
                pass
            raise subprocess.TimeoutExpired(
                "opencode serve", max(round(deadline - started_at), 0)
            )
        obj = server.next_event()
        if obj is False:
            if server.proc.poll() is not None:
                out.error = out.error or "opencode serve exited before the run ended"
                break
            continue
        if obj is None:
            out.error = out.error or "opencode event stream closed before the run ended"
            break

        kind = obj.get("type")
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}

        if kind in ("session.created", "session.updated"):
            info = props.get("info") if isinstance(props.get("info"), dict) else {}
            sid = info.get("id") or props.get("sessionID")
            parent_id = info.get("parentID")
            if isinstance(sid, str) and isinstance(parent_id, str) and parent_id:
                if sid not in child_parents and belongs(parent_id):
                    out.subagents += 1
                child_parents[sid] = parent_id
            continue

        if kind == "permission.asked":
            req_id = props.get("id")
            sid = props.get("sessionID")
            if isinstance(req_id, str) and (not sid or belongs(sid)):
                reply = "once" if allow_approvals else "reject"
                try:
                    server.http("POST", f"/permission/{req_id}/reply",
                                body={"reply": reply}, timeout=10.0)
                except OSError:
                    pass
            continue

        if kind == "question.asked":
            req_id = props.get("id")
            sid = props.get("sessionID")
            if isinstance(req_id, str) and (not sid or belongs(sid)):
                try:
                    server.http("POST", f"/question/{req_id}/reject",
                                body={}, timeout=10.0)
                except OSError:
                    pass
            continue

        if kind == "message.updated":
            info = props.get("info") if isinstance(props.get("info"), dict) else {}
            sid = info.get("sessionID") or props.get("sessionID")
            if not belongs(sid):
                continue
            mid = info.get("id")
            role = info.get("role")
            if isinstance(mid, str) and isinstance(role, str):
                msg_roles[mid] = role
            if sid == session_id and role == "assistant":
                prov_id = info.get("providerID")
                mod_id = info.get("modelID")
                if isinstance(prov_id, str) and isinstance(mod_id, str) and prov_id and mod_id:
                    out.model = f"{prov_id}/{mod_id}"
                err = info.get("error")
                if isinstance(err, dict):
                    name = str(err.get("name") or "")
                    data = err.get("data") if isinstance(err.get("data"), dict) else {}
                    msg = data.get("message") or err.get("message") or name
                    if name:
                        out.error_kind = name
                    if msg:
                        out.error = str(msg)
            continue

        if kind == "message.part.delta":
            sid = props.get("sessionID")
            if sid != session_id:
                continue
            mid = props.get("messageID")
            if mid and msg_roles.get(mid) == "user":
                continue
            pid = props.get("partID")
            if (props.get("field") == "text" and isinstance(pid, str)
                    and part_types.get(pid) == "text"
                    and isinstance(props.get("delta"), str)):
                part_text[pid] = part_text.get(pid, "") + props["delta"]
            continue

        if kind == "message.part.updated":
            part = props.get("part") if isinstance(props.get("part"), dict) else {}
            sid = part.get("sessionID") or props.get("sessionID")
            if not belongs(sid):
                continue
            mid = part.get("messageID")
            if mid and msg_roles.get(mid) == "user":
                continue
            pid = part.get("id")
            ptype = part.get("type")
            if isinstance(pid, str) and isinstance(ptype, str):
                part_types[pid] = ptype
            out.events.append((sid, f"part:{ptype}"))

            if ptype == "text" and sid == session_id:
                txt = part.get("text")
                if isinstance(txt, str) and txt.strip():
                    if isinstance(pid, str):
                        part_text[pid] = txt
                    out.reply = txt
            elif ptype == "tool":
                state = part.get("state") if isinstance(part.get("state"), dict) else {}
                call_id = part.get("callID") or pid
                if state.get("status") in ("completed", "error") and call_id not in seen_tools:
                    if isinstance(call_id, str):
                        seen_tools.add(call_id)
                    out.tool_calls += 1
            elif ptype == "step-finish":
                if isinstance(pid, str) and pid in seen_steps:
                    continue
                if isinstance(pid, str):
                    seen_steps.add(pid)
                step_usage = opencode._usage_from_tokens(part.get("tokens"))
                opencode._add_usage(usage_total, step_usage)
                step_cost = part.get("cost")
                if isinstance(step_cost, (int, float)) and not isinstance(step_cost, bool):
                    cost_total += float(step_cost)
            continue

        if kind == "session.error":
            sid = props.get("sessionID")
            if sid and sid != session_id:
                continue
            err = props.get("error") if isinstance(props.get("error"), dict) else {}
            name = str(err.get("name") or "")
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            msg = data.get("message") or err.get("message") or name or "OpenCode turn failed"
            if name:
                out.error_kind = name
            out.error = str(msg)
            out.events.append((sid, "session.error"))
            continue

        if kind == "session.status":
            sid = props.get("sessionID")
            if sid != session_id:
                continue
            status_obj = props.get("status") if isinstance(props.get("status"), dict) else {}
            st = status_obj.get("type")
            out.events.append((sid, f"session.status:{st}"))
            if st == "busy":
                saw_busy = True
            elif st == "retry":
                terminal = opencode.is_terminal_retry(status_obj)
                if terminal:
                    out.error = terminal
                    out.ok = False
                    try:
                        server.http("POST", f"/session/{session_id}/abort", timeout=5.0)
                    except OSError:
                        pass
                    break
            elif st == "idle" and (saw_busy or out.reply or out.error or seen_steps):
                out.ok = out.error is None
                break
            continue

        if kind == "session.idle":
            sid = props.get("sessionID")
            if sid == session_id:
                out.events.append((sid, "session.idle"))
                out.ok = out.error is None
                break

    if not out.reply and part_text:
        last_val = [v for v in part_text.values() if v.strip()]
        if last_val:
            out.reply = last_val[-1]
    if any(usage_total.values()):
        out.usage = {k: v for k, v in usage_total.items() if v}
    if cost_total > 0:
        out.cost_usd = round(cost_total, 6)
    elif out.model and out.model.startswith("fireworks-ai/") and out.usage:
        est = opencode._estimate_cost_usd(out.model, out.usage)
        if est is not None and est > 0:
            out.cost_usd = est
    if out.model and out.model.startswith("fireworks-ai/") and out.usage:
        try:
            opencode.record_spend(out.model, out.cost_usd, out.usage, session_id=session_id)
        except OSError:
            pass
    return out


def claude_usage(usage: dict) -> dict:
    """OpenCode token counts are already in Anthropic/Loam naming."""
    return {k: v for k, v in (usage or {}).items()
            if isinstance(v, int) and not isinstance(v, bool) and v}


def ask(workspace: Path, model: str | None, prompt: str,
        env: dict | None = None, timeout: float = PROBE_TIMEOUT_S) -> str:
    """One question to a fresh, tool-less session carrying only the persona's
    shared instructions (the identity preflight's half on OpenCode)."""
    server = open_server(workspace, supplement=None, probe=True, env=env)
    sid = None
    try:
        created = server.request("POST", "/session", body={})
        sid = created.get("id") if isinstance(created, dict) else None
        if not sid:
            return "opencode did not return a session ID"
        out = drive(
            server, sid, prompt, model=model,
            deadline=time.monotonic() + timeout,
            allow_approvals=False, disable_tools=True,
        )
    except OpenCodeWakeError as exc:
        return str(exc)
    finally:
        if sid:
            try:
                server.http("DELETE", f"/session/{sid}", timeout=5.0)
            except OSError:
                pass
        server.close()
    if not out.ok:
        return out.error or "the OpenCode turn failed with no message"
    if out.tool_calls or out.subagents:
        return (
            "identity probe used tools "
            f"(tool_calls={out.tool_calls}, subagents={out.subagents})"
        )
    return out.reply


def session_exists(session_id: str | None, workspace: Path | None = None) -> tuple[bool, str]:
    """Whether ``session_id`` exists in OpenCode's local SQLite store for ``workspace``."""
    if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id:
        return False, "its OpenCode session id is invalid"
    db = opencode.DATA_HOME / "opencode" / "opencode.db"
    if not db.is_file():
        return False, "its OpenCode session database is gone"
    con = None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        row = con.execute("SELECT directory FROM session WHERE id = ?", (session_id,)).fetchone()
    except (OSError, sqlite3.Error):
        return False, "its OpenCode session database could not be read"
    finally:
        if con is not None:
            con.close()
    if row is None:
        return False, "its OpenCode session is gone"
    directory = str(row[0]).strip() if isinstance(row[0], str) and row[0].strip() else None
    if workspace is not None and directory:
        try:
            if Path(directory).resolve() != workspace.resolve():
                return False, "its OpenCode session belongs to another workspace"
        except OSError:
            pass
    return True, ""


def run(workspace: Path, lane_label: str, lane_path: Path | None,
        lane_text: str | None, prompt: str, *,
        model: str | None, effort: str | None, timeout: float | None = None,
        env: dict | None = None, resume_id: str | None = None) -> Outcome:
    """Run a wake, cron, or delivery turn on OpenCode (fresh or resumed)."""
    deadline = time.monotonic() + timeout if timeout else None
    supplement = wake_supplement(lane_label, lane_path, lane_text)
    fd, tmp_name = tempfile.mkstemp(prefix="loam-oc-session-")
    os.close(fd)
    session_file = Path(tmp_name)
    if resume_id:
        lw.write_session_file(session_file, resume_id)
    server = open_server(workspace, supplement=supplement, probe=False,
                         env=env, session_file=session_file)
    try:
        if resume_id:
            try:
                status, payload = server.http("GET", f"/session/{resume_id}", timeout=10.0)
            except OSError as exc:
                raise OpenCodeResumeError(f"could not look up session {resume_id}: {exc}") from exc
            if status != 200:
                msg = _error_text(payload) or f"HTTP {status}"
                raise OpenCodeResumeError(f"session {resume_id} not available ({msg})")
            sid = resume_id
        else:
            created = server.request("POST", "/session", body={})
            sid = created.get("id") if isinstance(created, dict) else None
            if not sid:
                raise OpenCodeWakeError("opencode did not return a session ID")
        lw.write_session_file(session_file, sid)
        out = Outcome(thread_id=sid, model=model)
        return drive(server, sid, prompt, model=model, effort=effort,
                     outcome=out, deadline=deadline)
    finally:
        server.close()


def account_refusal(out: Outcome) -> str | None:
    if out.ok:
        return None
    if out.error_kind and _account_words(out.error_kind):
        return f"{out.error_kind}: {out.error or ''}".strip()
    if _account_words(out.error):
        return out.error
    return None


def login_refusal() -> str | None:
    state = opencode.login_state()
    if state.get("connected"):
        return None
    return f"OpenCode is not connected: {state.get('reason') or 'no model source'}"


def env_for_lane(base: dict | None = None,
                 extra_config: dict | None = None) -> dict:
    out = opencode.env(base, extra_config=extra_config)
    out.pop(lw.SESSION_ENV, None)
    out.pop(lw.SESSION_FILE_ENV, None)
    out.pop(lw.THREAD_ENV, None)
    return out
