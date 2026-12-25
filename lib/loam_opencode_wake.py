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

import loam_account
import loam_codex as codex
import loam_failures as failures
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

class OpenCodeWakeError(Exception):
    """OpenCode could not run the lane: not started, not answering, or refused."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


class OpenCodeResumeError(OpenCodeWakeError):
    """OpenCode could not find or resume the recorded session; caller may fall back."""


def _account_words(text: str | None) -> bool:
    return failures.is_account_refusal(text)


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


@dataclass
class Outcome:
    """What one run on OpenCode came to."""
    ok: bool = False
    reply: str = ""
    thread_id: str | None = None
    model: str | None = None
    turns: int = 0
    tool_calls: int = 0
    had_tool_activity: bool = False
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
    """One OpenCode 2.x ``opencode serve`` in the persona's workspace, with
    HTTP JSON calls and a background SSE reader putting events onto
    ``self.inbox``."""

    def __init__(self, workspace: Path, env: dict, *,
                 port: int | None = None, password: str | None = None,
                 argv: list[str] | None = None,
                 temp_files: list[Path] | None = None,
                 expected_agent: str | None = opencode.PERSONA_AGENT,
                 wait_mcp: bool = True):
        self.workspace = workspace
        self.port = port or _free_port()
        self.password = password or secrets.token_urlsafe(24)
        self._temp_files = list(temp_files or [])
        self._expected_agent = expected_agent
        self._wait_mcp = wait_mcp
        self._auth = opencode.basic_auth_header(self.password)
        run_env = {**env, "OPENCODE_PASSWORD": self.password}
        cmd = argv or opencode.serve_argv(self.port)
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
                status, _ = self.http("GET", "/api/info", timeout=2.0)
                if status == 200:
                    opencode.wait_location_ready_sync(
                        self.http,
                        expected_agent=self._expected_agent,
                        wait_mcp=self._wait_mcp,
                        timeout=15.0,
                    )
                    return
            except OSError:
                pass
            time.sleep(0.1)
        raise OpenCodeWakeError(
            f"opencode serve did not answer /api/info within {STARTUP_TIMEOUT_S:.0f}s"
        )

    def _start_sse(self) -> None:
        self._sse_thread = threading.Thread(target=self._read_sse, daemon=True)
        self._sse_thread.start()
        if not self._sse_ready.wait(timeout=10.0):
            raise OpenCodeWakeError("opencode serve did not open /api/event stream")

    def _read_sse(self) -> None:
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30.0)
            self._sse_conn = conn
            headers = {
                "Authorization": self._auth,
                "Accept": "text/event-stream",
                "x-opencode-directory": opencode.directory_header(self.workspace),
            }
            conn.request("GET", "/api/event", headers=headers)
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
        headers = {
            "Authorization": self._auth,
            "Accept": "application/json",
            "x-opencode-directory": opencode.directory_header(self.workspace),
        }
        encoded = None
        if body is not None:
            encoded = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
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
        return opencode.unwrap_data(payload)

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
        _, msg = opencode.error_details(payload.get("error"))
        if msg:
            return msg
        return str(payload.get("message") or payload.get("error") or "")
    if isinstance(payload, str):
        return payload.strip()[:400]
    return ""


def open_server(workspace: Path, *, supplement: str | None = None,
                probe: bool = False, env: dict | None = None,
                session_file: Path | None = None) -> OpenCodeServer:
    """Launch an OpenCode 2.x ``opencode serve`` in ``workspace`` with
    refreshed instructions and skills."""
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
        extra_cfg["permissions"] = [{"action": "*", "resource": "*", "effect": "deny"}]
        extra_cfg["policies"] = [{"action": "mcp.use", "resource": "*", "effect": "deny"}]
    else:
        extra_cfg["permissions"] = opencode.persona_permissions_v2(deny_question=True)

    run_env = env_for_lane(env, extra_config=extra_cfg)
    if session_file is not None:
        run_env[lw.SESSION_FILE_ENV] = str(session_file)
    expected_agent = (
        opencode.PERSONA_AGENT if (workspace / opencode.CONFIG_FILE).is_file() else None
    )
    try:
        return OpenCodeServer(
            workspace, run_env, temp_files=temp_files,
            expected_agent=expected_agent, wait_mcp=not probe,
        )
    except Exception:
        for p in temp_files:
            p.unlink(missing_ok=True)
        raise


def _has_pending_work(server: OpenCodeServer, session_id: str,
                      running_jobs: set[str]) -> bool:
    if running_jobs:
        return True
    try:
        st, payload = server.http(
            "GET",
            f"/api/experimental/job?sessionID={urllib.parse.quote(session_id, safe='')}"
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
        st, payload = server.http("GET", f"/api/session/{session_id}/inbox", timeout=5.0)
        if st == 200:
            inbox = opencode.unwrap_data(payload)
            if isinstance(inbox, list) and inbox:
                return True
    except OSError:
        pass
    return False


def drive(server: OpenCodeServer, session_id: str, prompt: str, *,
          model: str | None = None, effort: str | None = None,
          outcome: Outcome | None = None, deadline: float | None = None,
          allow_approvals: bool = True, disable_tools: bool = False) -> Outcome:
    """Send ``prompt`` to ``session_id`` and pump V2 SSE events until the root
    execution (and any background subagent follow-ups) complete or fail."""
    del disable_tools  # V2 enforces tool-less probes via permissions/policies on open_server
    out = outcome or Outcome(thread_id=session_id, model=model)
    started_at = time.monotonic()

    mref = opencode.model_ref(model, variant=effort)
    if mref is not None:
        out.model = f"{mref['providerID']}/{mref['id']}"
        server.request("POST", f"/api/session/{session_id}/model", body={"model": mref})

    server.request("POST", f"/api/session/{session_id}/prompt",
                   body={"text": prompt, "delivery": "steer"})
    out.turns += 1

    child_parents: dict[str, str] = {}
    running_jobs: set[str] = set()
    seen_tools: set[str] = set()
    seen_steps: set[str] = set()
    usage_total: dict[str, int] = {
        "input_tokens": 0, "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0, "output_tokens": 0,
    }
    cost_total = 0.0
    part_text: dict[str, str] = {}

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
                server.http("POST", f"/api/session/{session_id}/interrupt", timeout=5.0)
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
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}

        if kind == "session.created":
            sid = data.get("sessionID")
            parent_id = data.get("parentID")
            if isinstance(sid, str) and isinstance(parent_id, str) and parent_id:
                if sid not in child_parents and belongs(parent_id):
                    out.subagents += 1
                child_parents[sid] = parent_id
            continue

        if kind == "experimental.job.updated":
            info = data.get("info") if isinstance(data.get("info"), dict) else {}
            jid = info.get("id")
            owner_sid = info.get("sessionID")
            status = info.get("status")
            if info.get("kind") == "subagent":
                child_sid = info.get("childSessionID")
                if isinstance(child_sid, str) and isinstance(owner_sid, str) and owner_sid:
                    if child_sid not in child_parents and belongs(owner_sid):
                        out.subagents += 1
                    child_parents[child_sid] = owner_sid
            if isinstance(jid, str) and belongs(owner_sid):
                if status == "running":
                    running_jobs.add(jid)
                elif status in ("completed", "error", "cancelled"):
                    running_jobs.discard(jid)
            continue

        if kind == "permission.asked":
            req_id = data.get("id")
            sid = data.get("sessionID")
            target_sid = sid if isinstance(sid, str) and sid else session_id
            if isinstance(req_id, str) and (not sid or belongs(sid)):
                decision = "once" if allow_approvals else "reject"
                try:
                    server.http(
                        "POST", f"/api/session/{target_sid}/permission/{req_id}/reply",
                        body={"decision": decision}, timeout=10.0,
                    )
                except OSError:
                    pass
            continue

        if kind == "form.created":
            form = data.get("form") if isinstance(data.get("form"), dict) else data
            form_id = form.get("id")
            sid = form.get("sessionID")
            target_sid = sid if isinstance(sid, str) and sid else session_id
            if isinstance(form_id, str) and (not sid or belongs(sid)):
                try:
                    server.http(
                        "DELETE", f"/api/session/{target_sid}/form/{form_id}",
                        timeout=10.0,
                    )
                except OSError:
                    pass
            continue

        sid = data.get("sessionID")
        if not belongs(sid):
            continue

        if kind == "session.step.started":
            if sid == session_id:
                mobj = data.get("model")
                if isinstance(mobj, dict):
                    prov_id = mobj.get("providerID")
                    mod_id = mobj.get("id")
                    if isinstance(prov_id, str) and isinstance(mod_id, str) and prov_id and mod_id:
                        out.model = f"{prov_id}/{mod_id}"
            continue

        if kind == "session.text.delta":
            if sid == session_id and isinstance(data.get("delta"), str):
                pid = f"{data.get('assistantMessageID') or ''}:{data.get('ordinal', 0)}"
                part_text[pid] = part_text.get(pid, "") + data["delta"]
            continue

        if kind == "session.text.ended":
            out.events.append((sid, "part:text"))
            if sid == session_id:
                txt = data.get("text")
                if isinstance(txt, str) and txt.strip():
                    pid = f"{data.get('assistantMessageID') or ''}:{data.get('ordinal', 0)}"
                    part_text[pid] = txt
                    out.reply = txt
            continue

        if kind == "session.tool.called":
            out.had_tool_activity = True
            continue

        if kind in ("session.tool.success", "session.tool.failed"):
            out.had_tool_activity = True
            out.events.append((sid, "part:tool"))
            call_id = data.get("id")
            if call_id not in seen_tools:
                if isinstance(call_id, str):
                    seen_tools.add(call_id)
                out.tool_calls += 1
            continue

        if kind in ("session.step.ended", "session.step.failed"):
            out.events.append((sid, "part:step-finish"))
            mid = data.get("assistantMessageID")
            if not (isinstance(mid, str) and mid in seen_steps):
                if isinstance(mid, str):
                    seen_steps.add(mid)
                step_usage = opencode._usage_from_tokens(data.get("tokens"))
                opencode._add_usage(usage_total, step_usage)
                step_cost = data.get("cost")
                if isinstance(step_cost, (int, float)) and not isinstance(step_cost, bool):
                    cost_total += float(step_cost)
            if kind == "session.step.failed" and sid == session_id:
                err_type, err_msg = opencode.error_details(data.get("error"))
                if err_type:
                    out.error_kind = err_type
                if err_msg:
                    out.error = err_msg
            continue

        if kind == "session.retry.scheduled" and sid == session_id:
            out.events.append((sid, "session.retry.scheduled"))
            terminal = opencode.is_terminal_retry(data)
            if terminal:
                err_type, _ = opencode.error_details(data.get("error"))
                if err_type:
                    out.error_kind = err_type
                out.error = terminal
                out.ok = False
                try:
                    server.http("POST", f"/api/session/{session_id}/interrupt", timeout=5.0)
                except OSError:
                    pass
                break
            continue

        if kind == "session.execution.succeeded" and sid == session_id:
            out.events.append((sid, "session.execution.succeeded"))
            if _has_pending_work(server, session_id, running_jobs):
                continue
            out.ok = out.error is None
            break

        if kind == "session.execution.failed" and sid == session_id:
            out.events.append((sid, "session.execution.failed"))
            err_type, err_msg = opencode.error_details(data.get("error"))
            if err_type:
                out.error_kind = err_type
            out.error = err_msg or out.error or "OpenCode turn failed"
            out.ok = False
            break

        if kind == "session.execution.interrupted" and sid == session_id:
            out.events.append((sid, "session.execution.interrupted"))
            out.error = out.error or "OpenCode turn interrupted"
            out.ok = False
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


def _create_session_body(workspace: Path, model: str | None = None,
                         effort: str | None = None) -> dict:
    body: dict = {"location": {"directory": str(workspace)}}
    if (workspace / opencode.CONFIG_FILE).is_file():
        body["agent"] = opencode.PERSONA_AGENT
    mref = opencode.model_ref(model, variant=effort)
    if mref is not None:
        body["model"] = mref
    return body


_last_probe_model: str | None = None


def ask(workspace: Path, model: str | None, prompt: str,
        env: dict | None = None, timeout: float = PROBE_TIMEOUT_S) -> str:
    """One question to a fresh, tool-less session carrying only the persona's
    shared instructions (the identity preflight's half on OpenCode)."""
    global _last_probe_model
    _last_probe_model = model
    server = open_server(workspace, supplement=None, probe=True, env=env)
    sid = None
    try:
        created = server.request(
            "POST", "/api/session", body=_create_session_body(workspace, model))
        sid = created.get("id") if isinstance(created, dict) else None
        if not sid:
            return "opencode did not return a session ID"
        out = drive(
            server, sid, prompt, model=model,
            deadline=time.monotonic() + timeout,
            allow_approvals=False, disable_tools=True,
        )
        if out is not None and out.model:
            _last_probe_model = out.model
    except OpenCodeWakeError as exc:
        if exc.refused or _account_words(str(exc)):
            raise loam_account.AccountRefused(str(exc)) from exc
        return str(exc)
    finally:
        if sid:
            try:
                server.http("DELETE", f"/api/session/{sid}", timeout=5.0)
            except OSError:
                pass
        server.close()
    if not out.ok:
        refused = account_refusal(out)
        if refused:
            raise loam_account.AccountRefused(refused)
        return out.error or "the OpenCode turn failed with no message"
    if out.tool_calls or out.subagents:
        return (
            "identity probe used tools "
            f"(tool_calls={out.tool_calls}, subagents={out.subagents})"
        )
    return out.reply


def session_exists(session_id: str | None, workspace: Path | None = None) -> tuple[bool, str]:
    """Whether ``session_id`` exists in OpenCode's local SQLite store for
    ``workspace`` (checks 2.x ``session_v2`` first, then 1.x ``session``)."""
    if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id:
        return False, "its OpenCode session id is invalid"
    db = opencode.session_db()
    if not db.is_file():
        return False, "its OpenCode session database is gone"
    con = None
    row = None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        for table in ("session_v2", "session"):
            try:
                row = con.execute(
                    f"SELECT directory FROM {table} WHERE id = ?", (session_id,),
                ).fetchone()
                if row is not None:
                    break
            except sqlite3.OperationalError:
                continue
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
    """Run a wake, cron, or delivery turn on OpenCode 2.x (fresh or resumed)."""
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
                status, payload = server.http("GET", f"/api/session/{resume_id}", timeout=10.0)
                if status == 404:
                    opencode.wait_v1_migration_sync(server.http, timeout=30.0)
                    status, payload = server.http("GET", f"/api/session/{resume_id}", timeout=10.0)
            except OSError as exc:
                raise OpenCodeResumeError(f"could not look up session {resume_id}: {exc}") from exc
            if status != 200:
                msg = _error_text(payload) or f"HTTP {status}"
                raise OpenCodeResumeError(f"session {resume_id} not available ({msg})")
            if (workspace / opencode.CONFIG_FILE).is_file():
                try:
                    server.http(
                        "POST", f"/api/session/{resume_id}/agent",
                        body={"agent": opencode.PERSONA_AGENT}, timeout=10.0,
                    )
                except OSError:
                    pass
            sid = resume_id
        else:
            created = server.request(
                "POST", "/api/session",
                body=_create_session_body(workspace, model, effort))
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
    if state.get("connected") or state.get("inconclusive"):
        return None
    return f"OpenCode is not connected: {state.get('reason') or 'no model source'}"


def env_for_lane(base: dict | None = None,
                 extra_config: dict | None = None) -> dict:
    out = opencode.env(base, extra_config=extra_config)
    out.pop(lw.SESSION_ENV, None)
    out.pop(lw.SESSION_FILE_ENV, None)
    out.pop(lw.THREAD_ENV, None)
    return out
