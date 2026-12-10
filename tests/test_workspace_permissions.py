#!/usr/bin/env python3
"""Verify workspace-internal auto-allow across all providers (interactive and unattended)
while keeping outside-workspace prompts, AskUserQuestion, and explicit denies intact.

Run: python3 tests/test_workspace_permissions.py
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_broker as cfg  # noqa: E402
import loam_codex_wake as cw  # noqa: E402
import loam_permissions as lp  # noqa: E402
import loam_provider_session as ps  # noqa: E402

HOOK = AGENTS / "hooks" / "workspace_permission.py"

results: list[bool] = []


def check(label: str, got, want=True) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok:
        print(f"      got={got!r}  want={want!r}")


class FakeStdin:
    def __init__(self) -> None:
        self.lines: list[dict] = []

    def write(self, data: bytes) -> None:
        self.lines.append(json.loads(data.decode("utf-8")))

    async def drain(self) -> None:
        return None


class FakeProc:
    returncode = None

    def __init__(self) -> None:
        self.stdin = FakeStdin()


def run_hook(workspace: Path, payload: dict) -> dict | None:
    proc = subprocess.run(
        [sys.executable, str(HOOK), "--workspace", str(workspace)],
        input=json.dumps(payload),
        capture_output=True, text=True, check=True,
    )
    out = proc.stdout.strip()
    return json.loads(out) if out else None


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="loam-ws-perm-test-"))
    saved_session_dir = cfg.SESSION_DIR
    saved_ai_labs = cfg.AI_LABS
    try:
        cfg.SESSION_DIR = root / "sessions"
        cfg.AI_LABS = root / "ai-labs"
        ws = cfg.AI_LABS / "iris"
        other_ws = cfg.AI_LABS / "ada"
        sibling_prefix_ws = cfg.AI_LABS / "iris-two"
        vault = root / "vault"

        (ws / "scratch" / "passes-render").mkdir(parents=True)
        (ws / "scratch" / "passes-render" / "p1.png").write_text("png")
        (ws / "scratch" / "keep").mkdir(parents=True)
        (ws / ".claude" / "skills" / "demo").mkdir(parents=True)
        (ws / ".claude" / "skills" / "demo" / "SKILL.md").write_text("# demo\n")
        (ws / "agent.json").write_text(json.dumps({"name": "iris", "workspace": str(ws)}))
        (other_ws / "scratch").mkdir(parents=True)
        (sibling_prefix_ws / "scratch").mkdir(parents=True)
        (vault / "30_LIBRARY" / "Artifacts" / "essay").mkdir(parents=True)
        (vault / "30_LIBRARY" / "Artifacts" / "essay" / "draft.typ").write_text("// WALK: not yet run\n")
        (vault / "99_SYSTEM" / "qa").mkdir(parents=True)
        (vault / "00_INBOX" / "walk").mkdir(parents=True)

        # Symlinks inside workspace for negative & positive symlink tests.
        link_to_vault = ws / "scratch" / "link-vault"
        link_to_vault.symlink_to(vault / "99_SYSTEM" / "qa")
        dangling_out = ws / "scratch" / "dangling-out"
        dangling_out.symlink_to(vault / "does-not-exist")
        link_to_root = ws / "scratch" / "link-root"
        link_to_root.symlink_to(ws)
        link_inside = ws / "scratch" / "link-inside"
        link_inside.symlink_to(ws / "scratch" / "keep")

        # -- 1. Path containment ---------------------------------------------
        check("path: existing subdir inside workspace",
              lp.is_strictly_inside_workspace(str(ws / "scratch" / "passes-render"), ws), True)
        check("path: non-existent leaf inside workspace",
              lp.is_strictly_inside_workspace(str(ws / "scratch" / "new-dir" / "a.txt"), ws), True)
        check("path: symlink inside workspace pointing inside workspace",
              lp.is_strictly_inside_workspace(str(link_inside), ws), True)
        check("path: workspace root itself rejected",
              lp.is_strictly_inside_workspace(str(ws), ws), False)
        check("path: workspace root with trailing slash rejected",
              lp.is_strictly_inside_workspace(str(ws) + "/", ws), False)
        check("path: workspace root via scratch/.. rejected",
              lp.is_strictly_inside_workspace(str(ws / "scratch" / ".."), ws), False)
        check("path: sibling prefix workspace rejected",
              lp.is_strictly_inside_workspace(str(sibling_prefix_ws / "scratch"), ws), False)
        check("path: another agent workspace rejected",
              lp.is_strictly_inside_workspace(str(other_ws / "scratch"), ws), False)
        check("path: vault rejected",
              lp.is_strictly_inside_workspace(str(vault / "99_SYSTEM" / "qa"), ws), False)
        check("path: / rejected",
              lp.is_strictly_inside_workspace("/", ws), False)
        check("path: home rejected",
              lp.is_strictly_inside_workspace(str(Path.home()), ws), False)
        check("path: .. escaping workspace rejected",
              lp.is_strictly_inside_workspace(str(ws / "scratch" / ".." / ".." / "ada" / "scratch"), ws), False)
        check("path: symlink inside workspace pointing to vault rejected",
              lp.is_strictly_inside_workspace(str(link_to_vault), ws), False)
        check("path: child through symlink pointing to vault rejected",
              lp.is_strictly_inside_workspace(str(link_to_vault / "child.txt"), ws), False)
        check("path: dangling symlink pointing outside rejected",
              lp.is_strictly_inside_workspace(str(dangling_out), ws), False)
        check("path: symlink pointing to workspace root rejected",
              lp.is_strictly_inside_workspace(str(link_to_root), ws), False)
        check("path: relative with unknown cwd rejected",
              lp.is_strictly_inside_workspace("scratch/passes-render", ws, cwd=None), False)
        check("path: relative with workspace cwd allowed",
              lp.is_strictly_inside_workspace("scratch/passes-render", ws, cwd=ws), True)
        check("path: relative escaping from workspace cwd rejected",
              lp.is_strictly_inside_workspace("../ada/scratch", ws, cwd=ws), False)

        # -- 2. Exact incident compound Bash & positive cases ----------------
        essay_dir = vault / "30_LIBRARY" / "Artifacts" / "essay"
        render_dir = ws / "scratch" / "passes-render"
        incident_cmd = (
            f"cd {essay_dir} && "
            "sed -i 's|^// WALK: not yet run|// WALK: 2026-12-08, walked|' draft.typ && "
            "head -6 draft.typ | tail -2 && "
            f"rm -rf {render_dir}"
        )
        incident_req = {
            "subtype": "can_use_tool",
            "tool_name": "Bash",
            "input": {"command": incident_cmd, "description": "Record walk and clear scratch renders"},
            "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
            "decision_reason_type": "subcommandResults",
        }
        check("claude: exact compound vault + workspace rm incident auto-allows",
              lp.allow_claude_request(incident_req, ws), True)

        heredoc_cmd = (
            f"cd {essay_dir} && python3 - <<'EOF'\n"
            "p = 'draft.typ'\n"
            "s = open(p).read()\n"
            "open(p, 'w').write(s)\n"
            "EOF\n"
            f"rm -rf {render_dir}"
        )
        heredoc_req = {
            "subtype": "can_use_tool",
            "tool_name": "Bash",
            "input": {"command": heredoc_cmd},
            "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
            "decision_reason_type": "safetyCheck",
        }
        check("claude: compound python heredoc + workspace rm auto-allows",
              lp.allow_claude_request(heredoc_req, ws), True)

        check("claude: cd <ws>/scratch/passes-render && rm -rf . auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"cd {render_dir} && rm -rf ."},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), True)

        check("claude: rmdir on workspace subdir auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"cd {render_dir} && rmdir {render_dir}"},
                  "decision_reason": f"Dangerous rmdir operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), True)

        check("claude: standalone rm -rf . with workspace flagged path auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": "rm -rf ."},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), True)

        check("claude: rm -rf workspace subdir with 2>/dev/null auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {render_dir} 2>/dev/null"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), True)

        check("claude: direct Edit inside workspace auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Edit",
                  "input": {"file_path": str(ws / ".claude" / "skills" / "demo" / "SKILL.md")},
                  "decision_reason": f"Claude requested permissions to edit {ws / '.claude' / 'skills' / 'demo' / 'SKILL.md'} which is a sensitive file.",
                  "decision_reason_type": "safetyCheck",
              }, ws), True)

        check("claude: direct Write inside workspace (non-existent leaf) auto-allows",
              lp.allow_claude_request({
                  "tool_name": "Write",
                  "input": {"file_path": str(ws / "scratch" / "fresh" / "note [draft].md")},
              }, ws), True)

        check("claude: direct NotebookEdit inside workspace auto-allows",
              lp.allow_claude_request({
                  "tool_name": "NotebookEdit",
                  "input": {"notebook_path": str(ws / "scratch" / "nb.ipynb")},
              }, ws), True)

        # -- 3. Negative cases (must NOT auto-allow) -------------------------
        check("negative: deleting workspace root itself asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {ws}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {ws}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: cd <ws> && rm -rf . (workspace root) asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"cd {ws} && rm -rf ."},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {ws}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: cd <ws>/scratch && rm -rf .. (workspace root) asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"cd {ws / 'scratch'} && rm -rf .."},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {ws}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: deleting another agent's workspace asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {other_ws / 'scratch'}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {other_ws / 'scratch'}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: deleting vault dir asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {vault / '99_SYSTEM' / 'qa'}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {vault / '99_SYSTEM' / 'qa'}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: deleting symlink inside workspace pointing outside asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {link_to_vault}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {link_to_vault}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: deleting via .. escaping workspace asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {ws}/scratch/../../vault/99_SYSTEM/qa"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {vault / '99_SYSTEM' / 'qa'}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: compound Bash deleting workspace subdir AND vault dir asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {render_dir} && rm -rf {vault / '99_SYSTEM' / 'qa'}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "subcommandResults",
              }, ws), False)

        check("negative: single rm with both workspace and outside args asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {render_dir} {vault / '99_SYSTEM' / 'qa'}"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: compound cd <vault> + rm workspace + relative rm inside vault asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"cd {vault / '99_SYSTEM'} && rm -rf {render_dir} && rm -rf qa"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "subcommandResults",
              }, ws), False)

        check("negative: compound hiding nested bash -c rm asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {render_dir} && bash -c 'rm -rf {vault}'"},
                  "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "subcommandResults",
              }, ws), False)

        check("negative: dynamic variable in rm asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": 'rm -rf "$DIR/sub"'},
                  "decision_reason": 'Dangerous rm operation on possibly-empty variable path: "$DIR/sub"',
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: glob in rm asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {ws}/scratch/*"},
              }, ws), False)

        check("negative: ambiguous parse reason asks",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rm -rf {render_dir}"},
                  "decision_reason": "Dangerous rm operation not ruled out — the shell may read this command differently than it was parsed",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: rmdir -p asks (removes ancestors)",
              lp.allow_claude_request({
                  "tool_name": "Bash",
                  "input": {"command": f"rmdir -p {render_dir}"},
                  "decision_reason": f"Dangerous rmdir operation on working directory or its ancestor: {render_dir}",
                  "decision_reason_type": "safetyCheck",
              }, ws), False)

        check("negative: Edit on symlink pointing outside asks",
              lp.allow_claude_request({
                  "tool_name": "Edit",
                  "input": {"file_path": str(link_to_vault / "doc.md")},
              }, ws), False)

        check("negative: AskUserQuestion never auto-allows",
              lp.allow_claude_request({
                  "tool_name": "AskUserQuestion",
                  "input": {"questions": [{"question": "Which?", "options": [{"label": "A"}]}]},
              }, ws), False)

        check("negative: explicit deny rule / scheduler / MCP tools never auto-allow",
              all(not lp.allow_claude_request(req, ws) for req in (
                  {"tool_name": "CronCreate", "input": {}},
                  {"tool_name": "mcp__browser__browser_run_code_unsafe", "input": {}},
                  {"tool_name": "mcp__google__gmail_propose_send", "input": {}},
                  {"tool_name": "Edit", "input": {"file_path": str(ws / "scratch" / "a.txt")},
                   "decision_reason": "Denied by rule", "decision_reason_type": "rule"},
              )), True)

        # -- 4. Interactive Session._handle (Claude Code) --------------------
        async def test_sessions() -> None:
            session = ps.Session("iris")
            session.state = "running"
            session.proc = FakeProc()

            # 4a. Compound vault + workspace rm incident -> auto-allows silently (0 cards).
            await session._handle({
                "type": "control_request",
                "request_id": "req-auto-1",
                "request": incident_req,
            })
            check("Claude Session: incident auto-allowed with control_response",
                  len(session.proc.stdin.lines) == 1
                  and session.proc.stdin.lines[0]["response"]["request_id"] == "req-auto-1"
                  and session.proc.stdin.lines[0]["response"]["response"]["behavior"] == "allow",
                  True)
            check("Claude Session: 0 pending permissions and 0 approval cards logged",
                  session.pending == {} and not session.log_path.exists(), True)

            # 4b. Outside-workspace rm -> still raises approval card.
            await session._handle({
                "type": "control_request",
                "request_id": "req-out-1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "input": {"command": f"rm -rf {vault / '99_SYSTEM' / 'qa'}"},
                    "decision_reason": f"Dangerous rm operation on working directory or its ancestor: {vault / '99_SYSTEM' / 'qa'}",
                    "decision_reason_type": "safetyCheck",
                },
            })
            check("Claude Session: outside-workspace rm stays pending as approval card",
                  "req-out-1" in session.pending and len(session.proc.stdin.lines) == 1, True)

            # 4c. AskUserQuestion -> still raises question card.
            await session._handle({
                "type": "control_request",
                "request_id": "req-ask-1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "AskUserQuestion",
                    "input": {"questions": [{"question": "Pick one?", "header": "Pick",
                                             "options": [{"label": "A"}, {"label": "B"}]}]},
                },
            })
            log = [json.loads(line) for line in session.log_path.read_text().splitlines() if line]
            ask_ev = [e for e in log if e.get("request_id") == "req-ask-1"]
            check("Claude Session: AskUserQuestion still emits kind=question card",
                  len(ask_ev) == 1 and ask_ev[0].get("kind") == "question", True)

            # -- 5. Interactive CodexSession._server_request -----------------
            codex_sess = ps.CodexSession("iris")
            codex_sess.state = "running"
            codex_sess.proc = FakeProc()

            # 5a. Workspace rm -rf wrapped in /bin/bash -lc '...' -> auto-accepted.
            await codex_sess._server_request(
                "item/commandExecution/requestApproval", 101,
                {"command": f"/bin/bash -lc 'rm -rf {render_dir}'", "cwd": str(ws)},
            )
            check("CodexSession: workspace rm -rf auto-accepted with 0 cards",
                  codex_sess.pending == {}
                  and len(codex_sess.proc.stdin.lines) == 1
                  and codex_sess.proc.stdin.lines[0] == {"jsonrpc": "2.0", "id": 101,
                                                         "result": {"decision": "accept"}},
                  True)

            # 5b. Outside-workspace rm -rf -> raises approval card.
            await codex_sess._server_request(
                "item/commandExecution/requestApproval", 102,
                {"command": f"/bin/bash -lc 'rm -rf {vault / '99_SYSTEM' / 'qa'}'", "cwd": str(ws)},
            )
            check("CodexSession: outside-workspace rm -rf raises approval card",
                  "codex-102" in codex_sess.pending and len(codex_sess.proc.stdin.lines) == 1, True)

            # 5c. File change inside workspace -> auto-accepted; outside -> asks.
            await codex_sess._server_request(
                "item/fileChange/requestApproval", 103,
                {"changes": {str(ws / "scratch" / "a.txt"): {"type": "update"}}, "cwd": str(ws)},
            )
            check("CodexSession: workspace fileChange auto-accepted",
                  "codex-103" not in codex_sess.pending
                  and codex_sess.proc.stdin.lines[-1]["id"] == 103
                  and codex_sess.proc.stdin.lines[-1]["result"] == {"decision": "accept"},
                  True)

            await codex_sess._server_request(
                "item/fileChange/requestApproval", 104,
                {"changes": {str(vault / "30_LIBRARY" / "x.md"): {"type": "update"}}, "cwd": str(ws)},
            )
            check("CodexSession: outside fileChange still asks",
                  "codex-104" in codex_sess.pending, True)

            # 5d. requestUserInput -> still raises question card.
            await codex_sess._server_request(
                "item/tool/requestUserInput", 105,
                {"questions": [{"id": "q1", "header": "H", "question": "Which?",
                                "options": [{"label": "Yes"}]}]},
            )
            check("CodexSession: requestUserInput still raises question card",
                  "codex-105" in codex_sess.pending
                  and codex_sess.pending["codex-105"]["event"]["kind"] == "question",
                  True)

            # -- 6. Interactive OpenCodeSession._handle_sse (V2) -------------
            oc_sess = ps.OpenCodeSession("iris")
            oc_sess.state = "running"
            oc_sess.thread_id = "ses-1"
            oc_sess._oc.root_session_id = "ses-1"
            oc_calls: list[tuple[str, str, dict | None]] = []

            async def fake_oc_request(method: str, path: str, body=None, timeout=None):
                oc_calls.append((method, path, body))
                return {}

            oc_sess._request = fake_oc_request  # type: ignore[method-assign]

            # 6a. Workspace shell rm -rf -> auto-replied once, 0 cards.
            await oc_sess._handle_sse({
                "type": "permission.asked",
                "data": {
                    "id": "p-ws-1", "sessionID": "ses-1", "action": "shell",
                    "resources": [f"rm -rf {render_dir}"],
                    "metadata": {"command": f"rm -rf {render_dir}", "cwd": str(ws)},
                },
            })
            check("OpenCodeSession: workspace shell rm -rf auto-replied once with 0 cards",
                  oc_sess.pending == {}
                  and oc_calls == [("POST", "/api/session/ses-1/permission/p-ws-1/reply", {"decision": "once"})],
                  True)

            # 6b. Workspace edit -> auto-replied once, 0 cards.
            await oc_sess._handle_sse({
                "type": "permission.asked",
                "data": {
                    "id": "p-ws-2", "sessionID": "ses-1", "action": "edit",
                    "resources": [str(ws / "scratch" / "a.txt")],
                    "metadata": {},
                },
            })
            check("OpenCodeSession: workspace edit auto-replied once with 0 cards",
                  oc_sess.pending == {}
                  and oc_calls[-1] == ("POST", "/api/session/ses-1/permission/p-ws-2/reply", {"decision": "once"}),
                  True)

            # 6c. Outside-workspace / external_directory -> still raises approval card.
            await oc_sess._handle_sse({
                "type": "permission.asked",
                "data": {
                    "id": "p-out-1", "sessionID": "ses-1", "action": "external_directory",
                    "resources": [str(vault / "99_SYSTEM" / "qa")],
                    "metadata": {},
                },
            })
            check("OpenCodeSession: external_directory still raises approval card",
                  "opencode-perm-p-out-1" in oc_sess.pending, True)

            # 6d. form.created -> still raises question card.
            await oc_sess._handle_sse({
                "type": "form.created",
                "data": {
                    "form": {
                        "id": "q-1", "sessionID": "ses-1", "title": "H",
                        "fields": [{"key": "choice", "type": "string", "title": "Pick?",
                                    "options": [{"value": "a", "label": "A"}], "required": True}],
                    },
                },
            })
            check("OpenCodeSession: form.created still raises question card",
                  "opencode-q-q-1" in oc_sess.pending
                  and oc_sess.pending["opencode-q-q-1"]["event"]["kind"] == "question",
                  True)

        asyncio.run(test_sessions())

        # -- 7. Codex unattended wake policy ---------------------------------
        check("codex wake: unattended_answer accepts workspace rm -rf",
              cw.unattended_answer(
                  "item/commandExecution/requestApproval",
                  {"command": f"/bin/bash -lc 'rm -rf {render_dir}'", "cwd": str(ws)},
                  workspace=ws,
              ), {"decision": "accept"})
        check("codex wake: unattended_answer declines outside rm -rf",
              cw.unattended_answer(
                  "item/commandExecution/requestApproval",
                  {"command": f"/bin/bash -lc 'rm -rf {vault / '99_SYSTEM' / 'qa'}'", "cwd": str(ws)},
                  workspace=ws,
              ), {"decision": "decline"})
        check("codex wake: unattended_answer declines workspace root rm -rf",
              cw.unattended_answer(
                  "item/commandExecution/requestApproval",
                  {"command": f"/bin/bash -lc 'rm -rf {ws}'", "cwd": str(ws)},
                  workspace=ws,
              ), {"decision": "decline"})

        class FakeStartServer:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []

            def request(self, method: str, params: dict) -> dict:
                self.calls.append((method, params))
                return {"thread": {"id": "th-1"}}

        fs = FakeStartServer()
        cw.start_thread(fs, ws, "instr", "gpt-5")
        cw.resume_thread(fs, "th-1", ws, "instr", "gpt-5")
        check("codex wake: start_thread and resume_thread set approvalPolicy=on-request",
              all(p.get("approvalPolicy") == "on-request" for _, p in fs.calls), True)

        # -- 8. Unattended Claude PermissionRequest hook + bin/wake argv -----
        allow_out = {
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow"},
            }
        }
        check("hook: allows compound vault + workspace rm",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(render_dir),
                  "tool_name": "Bash",
                  "tool_input": {"command": incident_cmd},
              }), allow_out)
        check("hook: allows direct Edit inside workspace",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(ws),
                  "tool_name": "Edit",
                  "tool_input": {"file_path": str(ws / ".claude" / "skills" / "demo" / "SKILL.md")},
              }), allow_out)
        check("hook: no decision for workspace root rm",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(ws),
                  "tool_name": "Bash",
                  "tool_input": {"command": f"rm -rf {ws}"},
              }), None)
        check("hook: no decision for outside vault rm",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(vault),
                  "tool_name": "Bash",
                  "tool_input": {"command": f"rm -rf {vault / '99_SYSTEM' / 'qa'}"},
              }), None)
        check("hook: no decision for compound workspace + outside rm",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(render_dir),
                  "tool_name": "Bash",
                  "tool_input": {"command": f"rm -rf {render_dir} && rm -rf {vault / '99_SYSTEM' / 'qa'}"},
              }), None)
        check("hook: no decision for symlink pointing outside",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(ws),
                  "tool_name": "Bash",
                  "tool_input": {"command": f"rm -rf {link_to_vault}"},
              }), None)
        check("hook: no decision for AskUserQuestion",
              run_hook(ws, {
                  "hook_event_name": "PermissionRequest",
                  "cwd": str(ws),
                  "tool_name": "AskUserQuestion",
                  "tool_input": {"questions": [{"question": "Q?", "options": [{"label": "A"}]}]},
              }), None)

        # Verify bin/wake claude_argv wires the PermissionRequest hook.
        loader = importlib.machinery.SourceFileLoader("wake_perm_test", str(AGENTS / "bin" / "wake"))
        spec = importlib.util.spec_from_loader("wake_perm_test", loader)
        wake = importlib.util.module_from_spec(spec)
        loader.exec_module(wake)
        argv = wake.claude_argv("iris", "reflection", "hello", None, workspace=ws)
        settings = json.loads(argv[argv.index("--settings") + 1])
        hook_cmd = settings["hooks"]["PermissionRequest"][0]["hooks"][0]["command"]
        check("bin/wake: claude_argv keeps outputStyle=none and wires PermissionRequest hook",
              settings.get("outputStyle") == "none"
              and "workspace_permission.py" in hook_cmd
              and str(ws) in hook_cmd,
              True)

    finally:
        cfg.SESSION_DIR = saved_session_dir
        cfg.AI_LABS = saved_ai_labs
        shutil.rmtree(root, ignore_errors=True)

    print()
    print("FAILURES:", results.count(False))
    sys.exit(1 if False in results else 0)


if __name__ == "__main__":
    main()
