#!/usr/bin/env python3
"""Exercise engineer jobs and reviewer confinement on OpenCode against a local
fake ``opencode serve`` (no network, no API spend).

Run: python3 tests/test_engineer_opencode.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys

# The tier-down quota retry is off by default since 2026-12-13 (the tier is
# never lowered to save quota; bin/engineer-job `quota_fallback`). These
# checks exercise the mechanism, kept behind its switch.
os.environ["LOAM_TIER_DOWN_RETRY"] = "1"
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_engineer as eng  # noqa: E402
import loam_opencode as oc  # noqa: E402
import loam_opencode_job as oj  # noqa: E402
import loam_profile as profile  # noqa: E402
import loam_provider_defaults as pd  # noqa: E402
import loam_stuck  # noqa: E402

fails = 0


def check(label: str, got, want=True) -> None:
    global fails
    ok = got == want
    fails += not ok
    line = f"{'PASS' if ok else 'FAIL'}  {label:64} {got!r}"[:220]
    print(line + ("" if ok else f"   want {want!r}"))


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


FAKE_SERVER = r'''#!/usr/bin/env python3
import base64, http.server, json, os, queue, socketserver, subprocess, sys, threading, time, urllib.parse
from pathlib import Path

args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
pw = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
want_auth = "Basic " + base64.b64encode(f"opencode:{pw}".encode()).decode()
mode = os.environ.get("FAKE_OC_MODE", "ok")
log_path = Path(os.environ["FAKE_OC_LOG"])
events_q: queue.Queue = queue.Queue()
records = {
    "argv": args,
    "cwd": os.getcwd(),
    "config": json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}"),
    "disable_project_config": os.environ.get("OPENCODE_DISABLE_PROJECT_CONFIG"),
    "claude_token": "CLAUDE_CODE_OAUTH_TOKEN" in os.environ,
    "bash_timeout_ms": os.environ.get("OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS"),
    "shell": os.environ.get("SHELL"),
    "requests": [],
    "child_pid": None,
}
sessions = {"ses_parent_1": {"id": "ses_parent_1", "directory": "/nonexistent/old-worktree"}}
child_proc = None
save_lock = threading.Lock()

def save():
    with save_lock:
        temp = log_path.with_suffix(".new")
        temp.write_text(json.dumps(records, indent=2), encoding="utf-8")
        temp.replace(log_path)

def push(ev):
    events_q.put(ev)

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _auth(self):
        if self.headers.get("Authorization") != want_auth:
            self.send_response(401)
            self.end_headers()
            return False
        return True

    def _json(self, code, payload=None):
        self.send_response(code)
        if payload is not None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        else:
            self.send_header("Content-Length", "0")
            self.end_headers()

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        if not self._auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/global/health":
            self._json(200, {"healthy": True, "version": "1.19.6-fake"})
            return
        if path == "/experimental/tool/ids":
            self._json(200, ["bash", "read", "write", "apply_patch", "future_shell_tool", "files_read"])
            return
        if path == "/event":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.flush()
            while True:
                try:
                    ev = events_q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if ev is None:
                    break
                try:
                    self.wfile.write(("data: " + json.dumps(ev) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                except OSError:
                    break
            return
        if path.startswith("/session/"):
            sid = path.split("/", 2)[2]
            if sid in sessions:
                self._json(200, sessions[sid])
            else:
                self._json(404, {"error": {"message": "session not found"}})
            return
        self._json(404, {"error": "unknown"})

    def do_DELETE(self):
        if not self._auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        records["requests"].append(("DELETE", parsed.path, None))
        save()
        self._json(200, {"deleted": True})

    def do_POST(self):
        global child_proc
        if not self._auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._body()
        records["requests"].append(("POST", path, body))
        save()
        if path == "/session":
            sid = "ses_fresh_1"
            qs = urllib.parse.parse_qs(parsed.query)
            sessions[sid] = {"id": sid, "directory": (qs.get("directory") or [os.getcwd()])[0]}
            self._json(200, sessions[sid])
            return
        if path == "/session/ses_parent_1/fork":
            fid = "ses_forked_2"
            sessions[fid] = {"id": fid, "directory": "/nonexistent/old-worktree"}
            self._json(200, sessions[fid])
            return
        if path == "/experimental/control-plane/move-session":
            sid = body["sessionID"]
            dest = body["destination"]["directory"]
            sessions[sid]["directory"] = dest
            self._json(204, None)
            return
        if path.startswith("/permission/") and path.endswith("/reply"):
            self._json(200, {"ok": True})
            return
        if path.startswith("/question/") and path.endswith("/reject"):
            self._json(200, {"ok": True})
            return
        if path.endswith("/abort"):
            self._json(200, {"ok": True})
            return
        if path.endswith("/prompt_async"):
            sid = path.split("/")[2]
            self._json(204, None)
            def emit():
                global child_proc
                push({"type": "session.status", "properties": {"sessionID": sid, "status": {"type": "busy"}}})
                if mode == "cancel":
                    child_proc = subprocess.Popen(["sleep", "60"])
                    records["child_pid"] = child_proc.pid
                    save()
                    # Notify parent via heartbeat event so it triggers cancel
                    push({"type": "message.part.updated", "properties": {
                        "part": {"id": "p_wait", "sessionID": sid, "type": "text", "text": "working..."}}})
                    time.sleep(60)
                    return
                if mode == "auth_401":
                    push({"type": "session.error", "properties": {
                        "sessionID": sid,
                        "error": {"name": "APIError", "data": {"statusCode": 401, "message": "Invalid API key"}}}})
                    push({"type": "session.status", "properties": {"sessionID": sid, "status": {"type": "idle"}}})
                    return
                if mode == "quota_429":
                    push({"type": "session.status", "properties": {
                        "sessionID": sid,
                        "status": {"type": "retry", "attempt": 2, "message": "429 rate limit exceeded"}}})
                    return
                if mode == "credit_402":
                    push({"type": "session.error", "properties": {
                        "sessionID": sid,
                        "error": {"name": "APIError", "data": {"statusCode": 402, "message": "Insufficient credit balance"}}}})
                    push({"type": "session.status", "properties": {"sessionID": sid, "status": {"type": "idle"}}})
                    return
                push({"type": "permission.asked", "properties": {"id": "perm_1", "sessionID": sid, "permission": "bash"}})
                push({"type": "question.asked", "properties": {"id": "q_1", "sessionID": sid}})
                push({"type": "session.created", "properties": {"info": {"id": "ses_sub_1", "parentID": sid}}})
                push({"type": "message.updated", "properties": {
                    "info": {"id": "m1", "sessionID": sid, "role": "assistant",
                             "providerID": body["model"]["providerID"],
                             "modelID": body["model"]["modelID"]}}})
                push({"type": "message.part.updated", "properties": {
                    "part": {"id": "pt1", "messageID": "m1", "sessionID": sid, "type": "tool",
                             "callID": "c1", "tool": "bash", "state": {"status": "completed"}}}})
                # Duplicate tool completion should be deduped
                push({"type": "message.part.updated", "properties": {
                    "part": {"id": "pt1", "messageID": "m1", "sessionID": sid, "type": "tool",
                             "callID": "c1", "tool": "bash", "state": {"status": "completed"}}}})
                push({"type": "message.part.updated", "properties": {
                    "part": {"id": "ps1", "messageID": "m1", "sessionID": sid, "type": "step-finish",
                             "tokens": {"input": 1000, "output": 200, "reasoning": 50,
                                        "cache": {"read": 400, "write": 10}},
                             "cost": 0.0025 if mode == "ok" else 0}}})
                # Duplicate step-finish should be deduped
                push({"type": "message.part.updated", "properties": {
                    "part": {"id": "ps1", "messageID": "m1", "sessionID": sid, "type": "step-finish",
                             "tokens": {"input": 1000, "output": 200, "reasoning": 50,
                                        "cache": {"read": 400, "write": 10}},
                             "cost": 0.0025 if mode == "ok" else 0}}})
                push({"type": "message.part.updated", "properties": {
                    "part": {"id": "ptxt", "messageID": "m1", "sessionID": sid, "type": "text",
                             "text": "Done cleanly."}}})
                push({"type": "session.status", "properties": {"sessionID": sid, "status": {"type": "idle"}}})
            threading.Thread(target=emit, daemon=True).start()
            return
        self._json(404, {"error": "unknown"})

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

srv = Server(("127.0.0.1", port), Handler)
srv.serve_forever()
'''


def main() -> int:
    job = load("engineer_job_oc_test", AGENTS / "bin" / "engineer-job")
    drift = load("check_drift_oc_test", AGENTS / "bin" / "check-drift")
    ebash = load("engineer_bash_oc_test", AGENTS / "bin" / "engineer-bash")
    root = Path(tempfile.mkdtemp(prefix="loam-engineer-oc-"))
    fake_bin = root / "opencode-fake"
    fake_bin.write_text(FAKE_SERVER, encoding="utf-8")
    fake_bin.chmod(0o755)
    models = [
        {"id": "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
         "name": "Kimi K3.1 Pro", "efforts": [], "default": True,
         "cost": {"input": 2.0, "output": 10.0, "cache_read": 0.2}},
        {"id": "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
         "name": "DeepSeek V4.1 Flash", "efforts": [],
         "cost": {"input": 0.3, "output": 1.2, "cache_read": 0.006}},
        {"id": "opencode-go/glm-5.3", "name": "GLM 5.3",
         "efforts": ["low", "high"]},
    ]
    fake_state = {
        "connected": True, "reason": None,
        "opencode_providers": ["fireworks-ai", "opencode-go"],
        "models": models,
        "default_model": models[0]["id"],
        "backends": [
            {"id": "fireworks", "opencode_id": "fireworks-ai", "name": "Fireworks AI", "connected": True, "reason": None},
            {"id": "opencode-go", "opencode_id": "opencode-go", "name": "OpenCode Go", "connected": True, "reason": None},
        ],
    }
    try:
        # 1. Constants & dynamic defaults
        check("RUNTIMES includes opencode", eng.RUNTIMES, ("claude", "codex", "antigravity", "opencode"))
        check("PROVIDER_OF maps opencode", eng.PROVIDER_OF["opencode"], "opencode")
        check("ENGINEER_PROVIDERS has all four", profile.ENGINEER_PROVIDERS,
              ("claude-code", "codex", "antigravity", "opencode"))
        check("REVIEWER_PROVIDERS matches ENGINEER_PROVIDERS",
              profile.REVIEWER_PROVIDERS, profile.ENGINEER_PROVIDERS)

        with patch.object(oc, "login_state", lambda fresh=False: fake_state), \
                patch.object(oc, "read_models", lambda: models), \
                patch.object(pd, "available", lambda p, login=None: (p == "opencode", None)):
            check("builtin_choice picks connected default dynamically",
                  eng.builtin_choice("opencode"), (models[0]["id"], None))
            check("OpenCode-only platform automatic_runtime is opencode",
                  eng.automatic_runtime(platform=True), "opencode")
            check("OpenCode-only project automatic_runtime is opencode",
                  eng.automatic_runtime(platform=False), "opencode")
            proj = eng.Project("demo", root, root / "jobs", platform=False)
            check("OpenCode-only engineer_choice resolves opencode + default model",
                  eng.engineer_choice(proj, {}),
                  {"runtime": "opencode", "model": models[0]["id"],
                   "effort": None, "source": "automatic"})
            r_prov, r_auto = profile.reviewer_routing({})
            check("OpenCode-only reviewer_routing picks opencode (only_connected)",
                  (r_prov, r_auto),
                  ("opencode", {"provider": "opencode", "reason": "only_connected", "fallback": False}))
            check("reviewer_choice on opencode resolves default model",
                  profile.reviewer_choice("fable", provider="opencode", stored={}),
                  (models[0]["id"], None))
            check("resolve_model drops effort unsupported by target tier model",
                  oj.resolve_model(models[1]["id"], "high"), (models[1]["id"], None))
            check("resolve_model keeps effort supported by target model",
                  oj.resolve_model(models[2]["id"], "high"), (models[2]["id"], "high"))

        # 2. Instructions, MCP translation, overlays, env & engineer-bash SHELL cleanup
        ws = root / "ws"
        ws.mkdir()
        (ws / "role.md").write_text("ROLE-BODY\n", encoding="utf-8")
        (ws / "CLAUDE.md").write_text("@role.md\n", encoding="utf-8")
        check("project instructions carry OpenCode line and imported role.md",
              oj.PROVIDER_LINE in oj.instructions(ws) and "ROLE-BODY" in oj.instructions(ws))
        check("platform instructions carry OpenCode platform line",
              oj.PLATFORM_LINE in oj.instructions(ws, platform=True))

        servers = {
            "files": {"command": "/bin/py", "args": ["files.py"], "env": {"A": "1"}},
            "hr-cf.v1": {"type": "http", "url": "http://127.0.0.1:9999/mcp", "timeout": 15000},
        }
        mc = oj.mcp_config(servers)
        check("mcp_config local & remote conversion",
              mc["files"] == {"type": "local", "command": ["/bin/py", "files.py"],
                              "timeout": 120000, "environment": {"A": "1"}}
              and mc["hr-cf.v1"] == {"type": "remote", "url": "http://127.0.0.1:9999/mcp",
                                     "oauth": False, "timeout": 15000})
        ro = oj.reviewer_overlay(root / "instr.md", servers)
        check("reviewer_overlay denies * and allows sanitized MCP prefixes",
              ro["permission"], {"*": "deny", "files_*": "allow", "hr-cf_v1_*": "allow"})

        with patch.object(oc, "login_state", lambda fresh=False: fake_state), \
                patch.object(oc, "DATA_HOME", root / "xdg" / "data"), \
                patch.object(oc, "CONFIG_HOME", root / "xdg" / "config"), \
                patch.object(oc, "STATE_HOME", root / "xdg" / "state"), \
                patch.object(oc, "CACHE_HOME", root / "xdg" / "cache"), \
                patch.object(oc, "fireworks_key", lambda: ("fw_fake", "test")), \
                patch.object(oc, "go_key", lambda: None):
            scratch = root / "scratch"
            scratch.mkdir()
            e_eng = oj.env({"PATH": "/usr/bin:/bin", "CLAUDE_CODE_OAUTH_TOKEN": "secret"},
                           extra_config=ro, command_scratch=scratch)
            check("engineer env strips Claude token, sets project config off, installs bash shim",
                  "CLAUDE_CODE_OAUTH_TOKEN" not in e_eng
                  and e_eng["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
                  and e_eng["OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS"] == "660000"
                  and e_eng["PATH"].startswith(str(oj.SHIM_DIR) + os.pathsep)
                  and e_eng["SHELL"] == str(oj.SHIM_DIR / "bash"))
            cleaned = ebash.clean_env(e_eng)
            check("engineer-bash clean_env restores SHELL to /bin/bash and drops shim PATH",
                  cleaned["SHELL"] == "/bin/bash"
                  and str(oj.SHIM_DIR) not in cleaned["PATH"].split(os.pathsep))
            e_rev = oj.env({"PATH": "/usr/bin:/bin", "SHELL": "/bin/bash"}, extra_config=ro)
            check("reviewer env does not install bash shim",
                  "LOAM_COMMAND_SCRATCH" not in e_rev and e_rev["SHELL"] == "/bin/bash")

        # 3. Error classification & usage formatting
        check("classify 401 -> account_refused + auth_error, not quota",
              oj.classify_error("Invalid API key", status_code=401), (True, False, True))
        check("classify 403 OpenCode Go EntitlementError -> auth_error, not quota",
              oj.classify_error("Please subscribe to OpenCode Go", kind="EntitlementError", status_code=403),
              (True, False, True))
        check("classify 402 credit exhausted -> account_refused + quota, not auth",
              oj.classify_error("Insufficient credit balance", status_code=402), (True, True, False))
        check("classify 429 rate limit -> account_refused + quota",
              oj.classify_error("Rate limit exceeded", status_code=429), (True, True, False))
        check("classify ordinary 500 -> not account_refused",
              oj.classify_error("Internal server error", status_code=500), (False, False, False))
        ref_dot = oj.actionable_refusal(
            "Fireworks says the key is not valid.",
            model="fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
            auth_error=True,
        )
        check("actionable_refusal avoids double period on trailing punctuation",
              "not valid. Check" in ref_dot and ".." not in ref_dot, True)

        with patch.object(oc, "read_models", lambda: models), \
                patch.object(oc, "read_usage", lambda: {"five_hour": {"utilization": 0.25}}):
            r_go = oj.Run(model="opencode-go/glm-5.3")
            r_go.usage["input_tokens"] = 500
            r_go.usage["output_tokens"] = 100
            r_go.finalize()
            check("usage_text honest on OpenCode Go subscription",
                  "no dollar cost stated (OpenCode Go subscription)" in oj.usage_text(r_go)
                  and "5-hour 25%" in oj.usage_text(r_go))
            r_est = oj.Run(model=models[0]["id"])
            r_est.usage["input_tokens"] = 1_000_000
            r_est.usage["output_tokens"] = 100_000
            r_est.finalize()
            check("usage_text distinguishes Fireworks catalog estimate when cost=0",
                  r_est.cost_source == "estimated" and r_est.cost_usd == 3.0
                  and "estimated from Fireworks catalog rates" in oj.usage_text(r_est))
            r_unpriced = oj.Run(model="other/custom-model")
            r_unpriced.usage["input_tokens"] = 50
            r_unpriced.finalize()
            check("usage_text honest when model has no catalog pricing",
                  "no dollar cost stated by OpenCode" in oj.usage_text(r_unpriced))
            r_empty = oj.Run(model=models[0]["id"])
            r_empty.finalize()
            check("usage_text honest when zero tokens reported",
                  oj.usage_text(r_empty), "no token or cost reading reported by OpenCode")

        # 4. loam_stuck.opencode_busy
        check("opencode_busy reports running tool",
              loam_stuck.opencode_busy({"type": "message.part.updated", "properties": {
                  "part": {"type": "tool", "tool": "bash", "state": {
                      "status": "running", "input": {"command": "pytest"}}}}}),
              "pytest")
        check("opencode_busy returns None for completed tool",
              loam_stuck.opencode_busy({"type": "message.part.updated", "properties": {
                  "part": {"type": "tool", "tool": "bash", "state": {"status": "completed"}}}}),
              None)

        # 5. Live loopback fake opencode serve runs
        xdg_data = root / "xdg" / "data"
        db_path = xdg_data / "opencode" / "opencode.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT)")
        con.execute("INSERT INTO session VALUES ('ses_parent_1', '/nonexistent/old-worktree')")
        con.commit()
        con.close()

        instr_file = root / "instructions.md"
        instr_file.write_text("# Instructions\n", encoding="utf-8")

        with patch.object(oc, "OPENCODE", str(fake_bin)), \
                patch.object(oc, "login_state", lambda fresh=False: fake_state), \
                patch.object(oc, "read_models", lambda: models), \
                patch.object(oc, "DATA_HOME", xdg_data), \
                patch.object(oc, "CONFIG_HOME", root / "xdg" / "config"), \
                patch.object(oc, "STATE_HOME", root / "xdg" / "state"), \
                patch.object(oc, "CACHE_HOME", root / "xdg" / "cache"), \
                patch.object(oc, "SPEND_FILE", root / "xdg" / "spend.json"), \
                patch.object(oc, "USAGE_FILE", root / "xdg" / "usage.json"), \
                patch.object(oc, "fireworks_key", lambda: ("fw_fake", "test")), \
                patch.object(oc, "go_key", lambda: None):
            check("session_exists finds parent even when its old worktree directory is gone",
                  oj.session_exists("ses_parent_1") and not oj.session_exists("ses_missing"))

            # 5a. Normal engineer run + SSE stream + reported cost + dedup + subagent
            j1 = root / "job1"
            j1.mkdir()
            log1 = root / "log1.json"
            seen_sids: list[str] = []
            rc, st, to = oj.run(
                cwd=str(ws), timeout=30, job_dir=j1, stderr=j1 / "stderr.log",
                prompt="make a small edit", instructions_file=instr_file,
                mcp_servers={"demo": {"command": "/bin/true"}},
                model=models[0]["id"], on_thread=seen_sids.append,
                command_scratch=root / "scratch1",
                base_env={**os.environ, "FAKE_OC_MODE": "ok", "FAKE_OC_LOG": str(log1),
                          "CLAUDE_CODE_OAUTH_TOKEN": "leak-me-not"},
            )
            rec1 = json.loads(log1.read_text(encoding="utf-8"))
            stream_lines = (j1 / oj.STREAM).read_text(encoding="utf-8").splitlines()
            check("normal run completes with exit 0, no timeout, session callback",
                  (rc, to, seen_sids, st.session_id), (0, False, ["ses_fresh_1"], "ses_fresh_1"))
            check("normal run dedups tool/step-finish, counts reasoning & subagent, reports cost",
                  (st.steps, st.tool_calls, st.subagents, st.usage["input_tokens"],
                   st.usage["output_tokens"], st.usage["reasoning_tokens"],
                   st.cost_usd, st.cost_source),
                  (1, 1, 1, 1000, 250, 50, 0.0025, "reported"))
            check("SSE written line-by-line to opencode.jsonl for heartbeat",
                  len(stream_lines) >= 6)
            check("permission approved once & question rejected & Claude token stripped",
                  ("POST", "/permission/perm_1/reply", {"reply": "once"}) in [tuple(r) for r in rec1["requests"]]
                  and ("POST", "/question/q_1/reject", {}) in [tuple(r) for r in rec1["requests"]]
                  and not rec1["claude_token"]
                  and rec1["disable_project_config"] == "1")
            check("engineer MCP injected via OPENCODE_CONFIG_CONTENT without touching repo",
                  "demo" in rec1["config"].get("mcp", {})
                  and not (ws / ".opencode").exists())

            # 5b. Continuation across deleted worktree (fork + move-session)
            j2 = root / "job2"
            j2.mkdir()
            ws2 = root / "ws2"
            ws2.mkdir()
            log2 = root / "log2.json"
            rc2, st2, _ = oj.run(
                cwd=str(ws2), timeout=30, job_dir=j2, stderr=j2 / "stderr.log",
                prompt="what was the secret token?", instructions_file=instr_file,
                model=models[0]["id"], resume_from="ses_parent_1",
                base_env={**os.environ, "FAKE_OC_MODE": "ok", "FAKE_OC_LOG": str(log2)},
            )
            rec2 = json.loads(log2.read_text(encoding="utf-8"))
            reqs2 = [(r[0], r[1]) for r in rec2["requests"]]
            check("continuation forks parent and moves fork to new worktree directory",
                  rc2 == 0 and st2.session_id == "ses_forked_2"
                  and ("POST", "/session/ses_parent_1/fork") in reqs2
                  and ("POST", "/experimental/control-plane/move-session") in reqs2
                  and ("POST", "/session/ses_forked_2/prompt_async") in reqs2)

            # 5c. Missing parent session refused loudly without creating fresh session
            j_miss = root / "job_miss"
            j_miss.mkdir()
            log_miss = root / "log_miss.json"
            rc_m, st_m, _ = oj.run(
                cwd=str(ws2), timeout=30, job_dir=j_miss, stderr=j_miss / "stderr.log",
                prompt="hi", instructions_file=instr_file,
                model=models[0]["id"], resume_from="ses_does_not_exist",
                base_env={**os.environ, "FAKE_OC_MODE": "ok", "FAKE_OC_LOG": str(log_miss)},
            )
            check("missing parent session fails cleanly without starting fresh",
                  rc_m != 0 and st_m.session_id is None
                  and "ses_does_not_exist" in (st_m.failed or ""))

            # 5d. Cancellation stops session and kills whole process group (incl. child)
            j_can = root / "job_can"
            j_can.mkdir()
            log_can = root / "log_can.json"
            marker = j_can / "cancelled"

            def trigger_cancel():
                for _ in range(100):
                    if log_can.is_file():
                        d = json.loads(log_can.read_text(encoding="utf-8"))
                        if d.get("child_pid"):
                            marker.write_text('{"at":"now","by":"test"}\n', encoding="utf-8")
                            return
                    time.sleep(0.05)

            t = threading.Thread(target=trigger_cancel, daemon=True)
            t.start()
            rc_c, st_c, to_c = oj.run(
                cwd=str(ws), timeout=30, job_dir=j_can, stderr=j_can / "stderr.log",
                prompt="sleep forever", instructions_file=instr_file,
                model=models[0]["id"], cancel_marker=marker,
                base_env={**os.environ, "FAKE_OC_MODE": "cancel", "FAKE_OC_LOG": str(log_can)},
            )
            t.join(timeout=5)
            child_pid = json.loads(log_can.read_text(encoding="utf-8")).get("child_pid")
            child_alive = False
            if child_pid:
                time.sleep(0.2)
                try:
                    os.kill(child_pid, 0)
                    child_alive = True
                except ProcessLookupError:
                    child_alive = False
            check("cancel exits -SIGTERM, marks cancelled, leaves no child process alive",
                  (rc_c, st_c.cancelled, to_c, bool(child_pid), child_alive),
                  (-signal.SIGTERM, True, False, True, False))

            # 5e. Reviewer mode disables dynamic future built-in tool, rejects permissions, deletes session
            j_rev = root / "job_rev"
            j_rev.mkdir()
            log_rev = root / "log_rev.json"
            rc_r, st_r, _ = oj.run(
                cwd=str(ws), timeout=30, job_dir=j_rev, stderr=j_rev / "stderr.log",
                prompt="review alpha", instructions_file=instr_file,
                mcp_servers={"files": {"command": "/bin/true"}},
                model=models[0]["id"], allow_approvals=False,
                disable_builtin_tools=True, agent="loam-reviewer", ephemeral=True,
                base_env={**os.environ, "FAKE_OC_MODE": "ok", "FAKE_OC_LOG": str(log_rev)},
            )
            rec_r = json.loads(log_rev.read_text(encoding="utf-8"))
            pa = next(r[2] for r in rec_r["requests"] if r[1].endswith("/prompt_async"))
            check("reviewer disables future_shell_tool & apply_patch, keeps files_read enabled",
                  rc_r == 0 and pa.get("agent") == "loam-reviewer"
                  and pa["tools"].get("future_shell_tool") is False
                  and pa["tools"].get("apply_patch") is False
                  and pa["tools"].get("bash") is False
                  and "files_read" not in pa["tools"])
            check("reviewer rejects permission.asked and deletes ephemeral session",
                  ("POST", "/permission/perm_1/reply", {"reply": "reject"}) in [tuple(r) for r in rec_r["requests"]]
                  and ("DELETE", "/session/ses_fresh_1", None) in [tuple(r) for r in rec_r["requests"]])

            # 5f. Auth refusal (401) and credit exhaustion (402) and retry-429 abort
            for mode_name, want_quota, want_auth in (
                ("auth_401", False, True),
                ("credit_402", True, False),
                ("quota_429", True, False),
            ):
                jd = root / f"job_{mode_name}"
                jd.mkdir()
                lf = root / f"log_{mode_name}.json"
                rc_e, st_e, _ = oj.run(
                    cwd=str(ws), timeout=30, job_dir=jd, stderr=jd / "stderr.log",
                    prompt="hi", instructions_file=instr_file,
                    model=models[0]["id"],
                    base_env={**os.environ, "FAKE_OC_MODE": mode_name, "FAKE_OC_LOG": str(lf)},
                )
                check(f"{mode_name}: account_refused with actionable Settings text",
                      rc_e != 0 and st_e.account_refused
                      and st_e.quota is want_quota and st_e.auth_error is want_auth
                      and "Settings › Connections" in (st_e.refusal_text or ""))

            # 5g. bin/engineer-job run_opencode quota fallback (retries on 429, does NOT retry on 401)
            attempts: list[str] = []

            def fake_run(**kw):
                attempts.append(kw["model"])
                r = oj.Run(model=kw["model"])
                if kw["model"] == models[0]["id"]:
                    r.set_error("429 rate limit exceeded", status_code=429)
                    r.finalize()
                    return 1, r, False
                r.session_id = "ses_retry_ok"
                r.seen_idle = True
                r.finalize()
                return 0, r, False

            proj_oc = eng.Project("ocproj", root, root / "ocjobs", platform=False)
            jp = job.paths(proj_oc, "20261204-102502-aaaaaaaa")
            jp["dir"].mkdir(parents=True)
            settings_file = root / "host-settings.json"
            settings_file.write_text(json.dumps({"engineers": {"projects": {"ocproj": {
                "provider": "opencode",
                "model": models[0]["id"],
                "tiers": {"quick": models[1]["id"], "standard": models[0]["id"]},
            }}}}), encoding="utf-8")
            choice = {"tier": "standard", "model": models[0]["id"], "effort": None, "from": "tier"}
            with patch.dict(os.environ, {"LOAM_HOST_SETTINGS": str(settings_file)}), \
                    patch.object(oj, "run", fake_run):
                rc_q, st_q, _, used_m, _ = job.run_opencode(
                    proj_oc, "opencode", choice, lambda port: [str(fake_bin)],
                    instr_file, {}, str(ws), {"max_minutes": None}, jp, None, "do work")
            check("run_opencode retries once on tier below on quota error and updates engine.json",
                  (rc_q, attempts, used_m, choice["retry"]["tier"],
                   job.job_engine(jp).get("model")),
                  (0, [models[0]["id"], models[1]["id"]], models[1]["id"],
                   "quick", models[1]["id"]))

            attempts.clear()

            def fake_run_401(**kw):
                attempts.append(kw["model"])
                r = oj.Run(model=kw["model"])
                r.set_error("401 Invalid API key", status_code=401)
                r.finalize()
                return 1, r, False

            choice2 = {"tier": "standard", "model": models[0]["id"], "effort": None, "from": "tier"}
            with patch.dict(os.environ, {"LOAM_HOST_SETTINGS": str(settings_file)}), \
                    patch.object(oj, "run", fake_run_401):
                rc_a, st_a, _, _, _ = job.run_opencode(
                    proj_oc, "opencode", choice2, lambda port: [str(fake_bin)],
                    instr_file, {}, str(ws), {"max_minutes": None}, jp, None, "do work")
            check("run_opencode does NOT retry lower tier on 401 invalid API key",
                  (rc_a != 0, attempts, st_a.account_refused, "retry" not in choice2),
                  (True, [models[0]["id"]], True, True))

            # 5h. bin/check-drift runtime_findings for opencode
            check("check-drift: opencode runtime clean when binary present",
                  drift.runtime_findings(eng.Project("p", root, root / "j", platform=False,
                                                     record={"runtime": "opencode"}), models),
                  [])
            with patch.dict(os.environ, {"LOAM_OPENCODE_ENGINEER_MODEL": "fireworks-ai/missing"}):
                found = drift.runtime_findings(
                    eng.Project("p", root, root / "j", platform=False,
                                record={"runtime": "opencode"}), models)
            check("check-drift: flags unlisted explicit LOAM_OPENCODE_ENGINEER_MODEL",
                  any("LOAM_OPENCODE_ENGINEER_MODEL" in f for f in found))

        # 6. Disconnected login_refusal before spawning server
        down_state = {
            "connected": False, "reason": "Add a Fireworks API key or connect OpenCode Go",
            "opencode_providers": [], "models": [], "default_model": None, "backends": [],
        }
        with patch.object(oc, "login_state", lambda fresh=False: down_state):
            jd = root / "job_down"
            jd.mkdir()
            rc_d, st_d, _ = oj.run(
                cwd=str(ws), timeout=10, job_dir=jd, stderr=jd / "stderr.log",
                prompt="hi", instructions_file=instr_file, model=models[0]["id"],
            )
            check("disconnected OpenCode returns account_refused immediately without spawning",
                  rc_d == 1 and st_d.account_refused and st_d.auth_error
                  and "Settings › Connections" in (st_d.refusal_text or ""))

        print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
        return 1 if fails else 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
