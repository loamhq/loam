"""Tool permission policy shared across interactive and unattended provider lanes.

Every agent lane launches in ``PERMISSION_MODE`` (``bypassPermissions`` on
Claude Code, ``danger-full-access`` on Codex, ``--dangerously-skip-permissions``
on Antigravity, ``permission: "allow"`` on OpenCode). Provider CLIs still raise
narrow safety checks even in bypass mode (for example Claude Code's
``Dangerous rm operation on working directory or its ancestor`` and Codex's
built-in ``rm -f`` exec-policy prompt).

Agents must never have to ask permission to create, edit, move, or delete files
or directories strictly inside their own workspace. Any prompt targeting a path
outside the workspace, the workspace root itself, a symlink escaping the
workspace, ``..`` traversal escaping the workspace, dynamic/ambiguous shell
targets, ``AskUserQuestion`` / user-input questions, MCP approvals, or explicit
deny rules stays untouched (still asks in interactive threads, still denies in
unattended lanes).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

PERMISSION_MODE = "bypassPermissions"

# Tools that must never be auto-approved by the workspace-internal rule.
_NEVER_AUTO_ALLOW_TOOLS = frozenset({
    "AskUserQuestion",
    "CronCreate",
    "CronDelete",
    "ScheduleWakeup",
    "RemoteTrigger",
    "Monitor",
    "WebFetch",
    "WebSearch",
    "Agent",
    "Task",
    "Skill",
    "request_user_input",
    "question",
})

# File-mutation tools (Claude Code) whose target path(s) can be checked directly.
_FILE_MUTATION_TOOLS = frozenset({
    "Edit",
    "Write",
    "NotebookEdit",
    "MultiEdit",
})

# OpenCode permission names representing file edits/writes.
_OPENCODE_FILE_PERMS = frozenset({
    "edit",
    "write",
    "patch",
    "multiedit",
})

# Shell commands that delete files or directories.
_DELETE_COMMANDS = frozenset({"rm", "rmdir", "unlink", "shred"})

# Shell commands that mutate files/directories when no delete is present.
_WORKSPACE_MUTATION_COMMANDS = _DELETE_COMMANDS | frozenset({
    "mv", "cp", "mkdir", "touch", "chmod", "chown", "chgrp",
    "ln", "truncate", "install", "tee", "sed",
})

# Shell commands that execute nested/dynamic shell code and must fail closed.
_OPAQUE_COMMANDS = frozenset({
    "eval", "exec", "xargs",
    "sh", "bash", "zsh", "dash", "ash", "ksh", "csh", "tcsh", "fish",
})

# Shell control keywords that introduce loops/branching/definitions we refuse to
# reason through dynamically.
_UNSUPPORTED_CONTROL_KEYWORDS = frozenset({
    "for", "while", "until", "case", "select", "function",
})

# Benign command wrappers whose target command still gets inspected.
_SIMPLE_WRAPPERS = frozenset({"nohup", "builtin"})

# Non-path safety reasons that indicate parse ambiguity or dynamic shell
# constructs and must never be auto-approved.
_NON_PATH_SAFETY_SUBSTRINGS = (
    "not ruled out",
    "possibly-empty variable",
    "process_substitution",
    "command substitution",
    "outside allowed working directories",
)

# Claude Code safetyCheck / subcommandResults reason patterns naming a path.
_DANGEROUS_RM_REASON_RE = re.compile(
    r"^Dangerous (?:rm|rmdir) operation on working directory or its ancestor:\s*(.+?)\s*$"
)
_SENSITIVE_EDIT_REASON_RE = re.compile(
    r"^Claude requested permissions to (?:edit|write|delete|modify) (.+?) which is a sensitive file\.?$"
)

# Sensitive directories outside the workspace that must never be written to
# alongside an auto-approved command when no provider reason narrows the check.
_SENSITIVE_HOME_DIRS = (
    ".claude", ".codex", ".gemini", ".config", ".ssh", ".gnupg", ".aws",
)
_SENSITIVE_SYSTEM_ROOTS = (
    Path("/etc"), Path("/boot"), Path("/root"), Path("/usr"), Path("/sbin"),
    Path("/bin"), Path("/lib"), Path("/lib64"), Path("/var"), Path("/sys"),
    Path("/proc"), Path("/dev"),
)

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_FD_REDIR_RE = re.compile(r"^[0-9]*(&?>[>|&]?|<>|<<-?|<<<|<&?)$")


@dataclass
class _Token:
    text: str
    has_expansion: bool = False
    has_glob: bool = False
    quoted: bool = False


@dataclass
class _ShellCmd:
    words: list[_Token] = field(default_factory=list)
    output_redirects: list[_Token] = field(default_factory=list)
    prev_op: str | None = None
    in_pipeline: bool = False
    subshell_depth: int = 0
    has_heredoc: bool = False


def _workspace_real(workspace: Path | str) -> Path | None:
    if not workspace:
        return None
    try:
        ws = Path(workspace).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None
    if not ws.is_absolute() or ws == Path(ws.anchor):
        return None
    return ws


def _expand_path(raw_path: str, cwd: Path | str | None = None) -> Path | None:
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        return None
    if raw_path == "~":
        p = Path.home()
    elif raw_path.startswith("~/"):
        p = Path.home() / raw_path[2:]
    elif raw_path.startswith("~"):
        # Unknown user home (~other): fail closed.
        return None
    else:
        p = Path(raw_path)
    if not p.is_absolute():
        if cwd is None:
            return None
        try:
            base = Path(cwd)
        except (TypeError, ValueError):
            return None
        if not base.is_absolute():
            return None
        p = base / p
    return p


def is_strictly_inside_workspace(raw_path: str, workspace: Path | str,
                                 cwd: Path | str | None = None) -> bool:
    """Return True iff ``raw_path`` resolves strictly beneath ``workspace``.

    - Resolves symlinks along every existing ancestor and on the leaf itself
      (including dangling symlinks), so a symlink inside ``workspace`` pointing
      outside (or to ``workspace`` root) returns False.
    - Non-existent leaf/intermediate segments are normalized lexically after
      resolving the nearest existing ancestor.
    - Returns False for the workspace root itself, ``..`` escaping the
      workspace, another agent's workspace, the vault, or relative paths when
      ``cwd`` is unknown.
    """
    ws_real = _workspace_real(workspace)
    if ws_real is None:
        return False
    p = _expand_path(raw_path, cwd=cwd)
    if p is None:
        return False
    try:
        # Walk every component to catch any symlink located inside the
        # workspace whose target escapes (even if followed by `..` back in).
        cur = Path(p.anchor)
        for part in p.parts[1:]:
            if part == ".":
                continue
            if part == "..":
                cur = cur.parent
                continue
            cur = cur / part
            if cur.is_symlink():
                parent_real = cur.parent.resolve(strict=False)
                link_real = cur.resolve(strict=False)
                if parent_real.is_relative_to(ws_real):
                    if not (link_real.is_relative_to(ws_real) and link_real != ws_real):
                        return False
                cur = link_real
        cur_real = cur.resolve(strict=False)
        direct_real = p.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False
    return (
        cur_real.is_relative_to(ws_real) and cur_real != ws_real
        and direct_real.is_relative_to(ws_real) and direct_real != ws_real
    )


def _is_sensitive_outside_path(raw_path: str, workspace: Path | str,
                               cwd: Path | str | None = None) -> bool:
    """Return True when ``raw_path`` points to a sensitive config/system path
    outside ``workspace``."""
    ws_real = _workspace_real(workspace)
    p = _expand_path(raw_path, cwd=cwd)
    if p is None:
        return False
    try:
        resolved = p.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return True
    if resolved == Path("/dev/null"):
        return False
    if ws_real is not None and resolved.is_relative_to(ws_real) and resolved != ws_real:
        return False
    try:
        home_real = Path.home().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        home_real = Path.home()
    for name in _SENSITIVE_HOME_DIRS:
        target = home_real / name
        if resolved == target or resolved.is_relative_to(target):
            return True
    for root in _SENSITIVE_SYSTEM_ROOTS:
        if resolved == root or resolved.is_relative_to(root):
            return True
    return False


# -- POSIX-subset shell parser ----------------------------------------------

def _parse_shell_commands(script: str) -> list[tuple[str, object]] | None:
    """Parse ``script`` into a flat stream of structured shell items:
    ``("cmd", _ShellCmd)``, ``("subshell_enter", None)``, or
    ``("subshell_exit", None)``.

    Returns None (fail closed) on syntax errors, unclosed quotes, unterminated
    heredocs, command substitution (``$(...)`` or backticks), process
    substitution (``<(...)`` / ``>(...)``), or unquoted heredoc expansions.
    """
    if not isinstance(script, str) or "\x00" in script:
        return None
    n = len(script)
    i = 0
    items: list[tuple[str, object]] = []
    cur = _ShellCmd()
    prev_op: str | None = None
    in_pipeline = False
    depth = 0
    # Pending heredocs queued on the current line: (delim, strip_tabs, quoted)
    pending_heredocs: list[tuple[str, bool, bool]] = []
    expecting_redir_target: str | None = None

    def flush_cmd(next_op: str | None) -> bool:
        nonlocal cur, prev_op, in_pipeline, expecting_redir_target
        if expecting_redir_target is not None:
            return False
        if cur.words or cur.output_redirects:
            cur.prev_op = prev_op
            cur.in_pipeline = in_pipeline or (next_op in ("|", "|&"))
            cur.subshell_depth = depth
            items.append(("cmd", cur))
            cur = _ShellCmd()
        prev_op = next_op
        in_pipeline = next_op in ("|", "|&")
        return True

    def consume_heredocs() -> bool:
        nonlocal i
        while pending_heredocs:
            delim, strip_tabs, quoted = pending_heredocs.pop(0)
            found = False
            while i < n:
                line_end = script.find("\n", i)
                if line_end == -1:
                    line = script[i:]
                    i = n
                else:
                    line = script[i:line_end]
                    i = line_end + 1
                check_line = line.rstrip("\r")
                if strip_tabs:
                    check_line = check_line.lstrip("\t")
                if check_line == delim:
                    found = True
                    break
                if not quoted and ("$(" in line or "`" in line):
                    return False
            if not found:
                return False
        return True

    def read_word() -> _Token | None:
        nonlocal i
        buf: list[str] = []
        has_exp = False
        has_glob = False
        any_quoted = False
        while i < n:
            ch = script[i]
            if ch in (" ", "\t", "\r", "\n", ";", "&", "|", "(", ")", "<", ">"):
                break
            if ch == "'":
                any_quoted = True
                i += 1
                start = i
                end = script.find("'", i)
                if end == -1:
                    return None
                buf.append(script[start:end])
                i = end + 1
            elif ch == '"':
                any_quoted = True
                i += 1
                closed = False
                while i < n:
                    dc = script[i]
                    if dc == '"':
                        i += 1
                        closed = True
                        break
                    if dc == "\\":
                        if i + 1 >= n:
                            return None
                        nxt = script[i + 1]
                        if nxt == "\n":
                            i += 2
                            continue
                        if nxt in ('"', "\\", "$", "`"):
                            buf.append(nxt)
                            i += 2
                        else:
                            buf.append("\\")
                            buf.append(nxt)
                            i += 2
                    elif dc == "`":
                        return None
                    elif dc == "$":
                        if i + 1 < n and script[i + 1] == "(":
                            return None
                        has_exp = True
                        buf.append(dc)
                        i += 1
                    else:
                        buf.append(dc)
                        i += 1
                if not closed:
                    return None
            elif ch == "\\":
                if i + 1 >= n:
                    return None
                nxt = script[i + 1]
                if nxt == "\n":
                    i += 2
                    continue
                buf.append(nxt)
                i += 2
            elif ch == "`":
                return None
            elif ch == "$":
                if i + 1 < n and script[i + 1] == "(":
                    return None
                if i + 1 < n and script[i + 1] == "'":
                    # ANSI-C quoting $'...'
                    any_quoted = True
                    i += 2
                    closed = False
                    while i < n:
                        ac = script[i]
                        if ac == "'":
                            i += 1
                            closed = True
                            break
                        if ac == "\\" and i + 1 < n:
                            buf.append(script[i + 1])
                            i += 2
                        else:
                            buf.append(ac)
                            i += 1
                    if not closed:
                        return None
                else:
                    has_exp = True
                    buf.append(ch)
                    i += 1
            else:
                if ch in ("*", "?", "[", "]", "{", "}"):
                    has_glob = True
                buf.append(ch)
                i += 1
        return _Token("".join(buf), has_expansion=has_exp, has_glob=has_glob,
                      quoted=any_quoted)

    while i < n:
        ch = script[i]
        if ch in (" ", "\t", "\r"):
            i += 1
            continue
        if ch == "\n":
            if not flush_cmd("\n"):
                return None
            i += 1
            if pending_heredocs and not consume_heredocs():
                return None
            continue
        if ch == "#" and expecting_redir_target is None:
            nl = script.find("\n", i)
            i = n if nl == -1 else nl
            continue
        if ch == "(":
            if expecting_redir_target is not None or cur.words:
                # Could be function def `f()` or array assignment: fail closed.
                return None
            depth += 1
            items.append(("subshell_enter", None))
            i += 1
            continue
        if ch == ")":
            if depth <= 0 or not flush_cmd(None):
                return None
            depth -= 1
            items.append(("subshell_exit", None))
            i += 1
            continue
        if ch in (";", "&", "|"):
            # Check `&>` / `&>>` output redirection first.
            if ch == "&" and i + 1 < n and script[i + 1] == ">":
                if i + 2 < n and script[i + 2] == ">":
                    op_r = "&>>"
                    i += 3
                else:
                    op_r = "&>"
                    i += 2
                expecting_redir_target = op_r
                continue
            if ch == ";" and i + 1 < n and script[i + 1] == ";":
                return None
            if ch == "&" and i + 1 < n and script[i + 1] == "&":
                op = "&&"
                i += 2
            elif ch == "|" and i + 1 < n and script[i + 1] == "|":
                op = "||"
                i += 2
            elif ch == "|" and i + 1 < n and script[i + 1] == "&":
                op = "|&"
                i += 2
            else:
                op = ch
                i += 1
            if not flush_cmd(op):
                return None
            continue
        # Process substitution `<(...)` / `>(...)` -> fail closed.
        if ch in ("<", ">") and i + 1 < n and script[i + 1] == "(":
            return None
        # Redirections (`>`, `>>`, `>|`, `<>`, `<`, `<<`, `<<-`, `<<<`, `[0-9]>`, etc.)
        redir_op: str | None = None
        if ch in ("<", ">"):
            if script.startswith("<<-", i):
                redir_op = "<<-"
                i += 3
            elif script.startswith("<<<", i):
                redir_op = "<<<"
                i += 3
            elif script.startswith("<<", i):
                redir_op = "<<"
                i += 2
            elif script.startswith(">>", i) or script.startswith(">|", i) or script.startswith("<>", i) or script.startswith(">&", i) or script.startswith("<&", i):
                redir_op = script[i:i + 2]
                i += 2
            else:
                redir_op = ch
                i += 1
        elif ch.isdigit():
            # Check for `2>`, `1>>`, `2>&1`, etc.
            j = i
            while j < n and script[j].isdigit():
                j += 1
            if j < n and script[j] in ("<", ">") and (j + 1 >= n or script[j + 1] != "("):
                i = j
                continue

        if redir_op is not None:
            if expecting_redir_target is not None:
                return None
            while i < n and script[i] in (" ", "\t"):
                i += 1
            if redir_op in ("<<", "<<-"):
                tok = read_word()
                if tok is None or not tok.text:
                    return None
                pending_heredocs.append((tok.text, redir_op == "<<-", tok.quoted))
                cur.has_heredoc = True
                continue
            expecting_redir_target = redir_op
            continue

        tok = read_word()
        if tok is None:
            return None
        if expecting_redir_target is not None:
            op_r = expecting_redir_target
            expecting_redir_target = None
            if op_r in (">&", "<&"):
                # fd duplication/close (e.g. `2>&1`, `>&-`), not a file path.
                continue
            if op_r in (">", ">>", ">|", "<>", "&>", "&>>"):
                cur.output_redirects.append(tok)
            # Input redirects (`<`, `<<<`) do not mutate files.
            continue
        cur.words.append(tok)

    if depth != 0 or not flush_cmd(None):
        return None
    if pending_heredocs:
        return None
    return items


def _unwrap_top_shell(items: list[tuple[str, object]]) -> list[tuple[str, object]] | None:
    """Unwrap a single top-level ``/bin/bash -lc '<script>'`` or ``sh -c '<script>'``
    invocation (as Codex app-server wraps shell commands)."""
    if len(items) != 1 or items[0][0] != "cmd":
        return items
    cmd: _ShellCmd = items[0][1]  # type: ignore[assignment]
    if cmd.output_redirects or cmd.has_heredoc or len(cmd.words) < 3:
        return items
    prog = Path(cmd.words[0].text.lstrip("\\")).name
    if prog not in ("bash", "sh", "zsh", "dash"):
        return items
    flags = cmd.words[1:-1]
    script_tok = cmd.words[-1]
    if script_tok.has_expansion:
        return items
    # Accept `-c`, `-lc`, `-cl`, `-l -c`, `-c -l`.
    seen_c = False
    for f in flags:
        if f.has_expansion or f.has_glob or not f.text.startswith("-") or len(f.text) < 2:
            return items
        chars = set(f.text[1:])
        if not chars.issubset({"c", "l", "e", "u", "o"}):
            return items
        if "c" in chars:
            seen_c = True
    if not seen_c:
        return items
    return _parse_shell_commands(script_tok.text)


def _strip_prefixes(words: list[_Token]) -> list[_Token] | None:
    """Strip leading env assignments and benign command prefixes.
    Returns remaining tokens, empty list if assignment-only, or None to fail closed."""
    idx = 0
    n = len(words)
    # Strip leading VAR=val assignments.
    while idx < n and not words[idx].quoted and _ENV_ASSIGN_RE.match(words[idx].text):
        idx += 1
    while idx < n:
        w = words[idx]
        if w.has_expansion or w.has_glob:
            return None
        prog = Path(w.text.lstrip("\\")).name
        if prog in _SIMPLE_WRAPPERS:
            idx += 1
            continue
        if prog == "command":
            idx += 1
            while idx < n and words[idx].text.startswith("-"):
                flag = words[idx].text
                idx += 1
                if flag == "--":
                    break
                if flag in ("-v", "-V"):
                    # Read-only lookup, not executing a command.
                    return []
                if flag != "-p":
                    return None
            continue
        if prog == "time":
            idx += 1
            if idx < n and words[idx].text == "-p":
                idx += 1
            continue
        if prog == "nice":
            idx += 1
            if idx < n and words[idx].text == "-n":
                idx += 2
            elif idx < n and words[idx].text.startswith("-n"):
                idx += 1
            continue
        if prog == "env":
            idx += 1
            while idx < n:
                t = words[idx].text
                if t == "--":
                    idx += 1
                    break
                if t in ("-i", "-"):
                    idx += 1
                elif t == "-u":
                    idx += 2
                elif _ENV_ASSIGN_RE.match(t) and not words[idx].quoted:
                    idx += 1
                elif t.startswith("-"):
                    return None
                else:
                    break
            continue
        if prog == "sudo":
            idx += 1
            while idx < n and words[idx].text.startswith("-"):
                flag = words[idx].text
                if flag == "--":
                    idx += 1
                    break
                if flag in ("-n", "-H", "-E", "-k", "-K", "-s"):
                    idx += 1
                elif flag in ("-u", "-g"):
                    idx += 2
                else:
                    return None
            continue
        break
    return words[idx:]


def _extract_flagged_path(decision_reason: str | None,
                          blocked_path: str | None = None) -> tuple[str | None, str | None]:
    """Return ``(kind, path)`` where ``kind`` is ``'delete'``, ``'edit'``, or
    ``'blocked'`` when the provider's reason/field names a concrete path."""
    if isinstance(blocked_path, str) and blocked_path.strip():
        return "blocked", blocked_path.strip()
    if not isinstance(decision_reason, str) or not decision_reason.strip():
        return None, None
    m = _DANGEROUS_RM_REASON_RE.match(decision_reason.strip())
    if m:
        return "delete", m.group(1).strip()
    m = _SENSITIVE_EDIT_REASON_RE.match(decision_reason.strip())
    if m:
        return "edit", m.group(1).strip()
    return None, None


def _parse_delete_targets(prog: str, args: list[_Token]) -> list[_Token] | None:
    """Extract target path tokens for ``rm``/``rmdir``/``unlink``/``shred``.
    Returns None (fail closed) on unsafe flags or missing targets."""
    targets: list[_Token] = []
    after_dd = False
    for tok in args:
        if after_dd:
            targets.append(tok)
            continue
        if tok.text == "--":
            after_dd = True
            continue
        if tok.text.startswith("--") and not tok.quoted:
            if prog == "rm" and tok.text.startswith("--no-preserve-root"):
                return None
            if prog == "rmdir" and tok.text == "--parents":
                return None
            continue
        if tok.text.startswith("-") and len(tok.text) > 1 and not tok.quoted:
            if prog == "rmdir" and "p" in tok.text[1:]:
                # `rmdir -p` removes ancestor directories up the tree.
                return None
            continue
        targets.append(tok)
    if not targets:
        return None
    return targets


def allow_bash_command(command: str, workspace: Path | str, *,
                       cwd: Path | str | None = None,
                       decision_reason: str | None = None,
                       blocked_path: str | None = None) -> bool:
    """Return True iff a flagged Bash command may be auto-approved as a
    workspace-internal change or deletion.

    Fails closed (returns False) on any ambiguity, dynamic target, escape, or
    outside-workspace deletion.
    """
    if not isinstance(command, str) or not command.strip():
        return False
    ws_real = _workspace_real(workspace)
    if ws_real is None:
        return False

    # Reject explicit non-path / parse-ambiguity safety checks immediately.
    if isinstance(decision_reason, str) and decision_reason:
        lower = decision_reason.lower()
        for bad in _NON_PATH_SAFETY_SUBSTRINGS:
            if bad in lower:
                return False

    flagged_kind, flagged_path = _extract_flagged_path(decision_reason, blocked_path)
    if flagged_path is not None:
        if not is_strictly_inside_workspace(flagged_path, ws_real, cwd=cwd):
            return False

    items = _parse_shell_commands(command)
    if items is None:
        return False
    items = _unwrap_top_shell(items)
    if items is None or not items:
        return False

    tracked_cwd: Path | None = None
    if cwd is not None:
        try:
            c = Path(cwd)
            if c.is_absolute():
                tracked_cwd = c
        except (TypeError, ValueError):
            tracked_cwd = None
    cwd_stack: list[Path | None] = []

    delete_targets: list[tuple[_Token, Path | None]] = []
    output_redirects: list[tuple[_Token, Path | None]] = []
    mutation_cmds: list[tuple[str, list[_Token], Path | None]] = []
    saw_cd_in_or_branch = False

    for kind, payload in items:
        if kind == "subshell_enter":
            cwd_stack.append(tracked_cwd)
            continue
        if kind == "subshell_exit":
            tracked_cwd = cwd_stack.pop() if cwd_stack else None
            continue
        cmd: _ShellCmd = payload  # type: ignore[assignment]
        if cmd.prev_op == "||" or saw_cd_in_or_branch:
            # Conditional fallback makes subsequent relative cwd uncertain.
            if cmd.prev_op == "||":
                tracked_cwd = None
            saw_cd_in_or_branch = False

        # Track output redirects regardless of command.
        for rtok in cmd.output_redirects:
            output_redirects.append((rtok, tracked_cwd))

        stripped = _strip_prefixes(cmd.words)
        if stripped is None:
            return False
        if not stripped:
            continue

        # Strip shell grouping tokens (`{`, `}`, `!`, `if`, `then`, `else`, `elif`, `fi`).
        while stripped and not stripped[0].quoted and stripped[0].text in ("!", "{", "if", "then", "elif", "else", "fi"):
            if stripped[0].text in ("if", "elif", "else"):
                tracked_cwd = None
            stripped = stripped[1:]
        while stripped and not stripped[-1].quoted and stripped[-1].text in ("}", "fi"):
            stripped = stripped[:-1]
        if not stripped:
            continue

        head = stripped[0]
        if head.has_expansion or head.has_glob:
            return False
        prog = Path(head.text.lstrip("\\")).name
        args = stripped[1:]

        if prog in _UNSUPPORTED_CONTROL_KEYWORDS:
            return False
        if prog in _OPAQUE_COMMANDS:
            return False
        if prog == "find":
            for a in args:
                if a.text in ("-delete", "-exec", "-execdir", "-ok", "-okdir"):
                    return False

        if prog == "cd":
            if cmd.in_pipeline:
                continue
            target_toks = [a for a in args if a.text not in ("-L", "-P", "--")]
            if not target_toks:
                tracked_cwd = Path.home()
            elif len(target_toks) == 1:
                t = target_toks[0]
                if t.has_expansion or t.has_glob or t.text == "-":
                    tracked_cwd = None
                else:
                    tracked_cwd = _expand_path(t.text, cwd=tracked_cwd)
            else:
                tracked_cwd = None
            if cmd.prev_op == "||":
                saw_cd_in_or_branch = True
                tracked_cwd = None
            continue

        if prog in ("pushd", "popd"):
            tracked_cwd = None
            continue

        if prog in _DELETE_COMMANDS:
            targets = _parse_delete_targets(prog, args)
            if targets is None:
                return False
            for t in targets:
                delete_targets.append((t, tracked_cwd))
            continue

        if prog in _WORKSPACE_MUTATION_COMMANDS:
            mutation_cmds.append((prog, args, tracked_cwd))

    # Every output redirection must not point to a sensitive outside path.
    for rtok, rcwd in output_redirects:
        if rtok.has_expansion or rtok.has_glob:
            if flagged_kind is None:
                return False
            continue
        if _is_sensitive_outside_path(rtok.text, ws_real, cwd=rcwd):
            return False

    # Every deletion target across the entire compound command MUST resolve
    # strictly inside the agent's workspace.
    for t, tcwd in delete_targets:
        if t.has_expansion or t.has_glob:
            return False
        if is_strictly_inside_workspace(t.text, ws_real, cwd=tcwd):
            continue
        # Narrow case: single-target `rm -rf .` (or `rmdir .`) when the shell's
        # pre-existing cwd was not carried in the payload, and Claude's own
        # `Dangerous rm/rmdir operation on working directory or its ancestor`
        # already gave the resolved path (verified strictly inside workspace).
        if (tcwd is None and len(delete_targets) == 1
                and flagged_kind == "delete" and flagged_path is not None
                and t.text in (".", "./")):
            continue
        return False

    # When no provider reason narrowed the check (PermissionRequest hook,
    # Codex, OpenCode), also refuse if any non-delete mutation command writes
    # to a sensitive outside path (e.g. ~/.claude, /etc).
    if flagged_kind is None:
        for _prog, margs, mcwd in mutation_cmds:
            for a in margs:
                if a.text.startswith("-") and not a.quoted:
                    continue
                if a.has_expansion or a.has_glob:
                    continue
                if _is_sensitive_outside_path(a.text, ws_real, cwd=mcwd):
                    return False

    # 1) Command contained explicit deletion(s), and ALL of them are strictly
    #    inside the workspace (covers compound vault+scratch-rm commands,
    #    direct `rm -rf`, `rmdir`, Codex `rm -f`, etc.).
    if delete_targets:
        return True

    # 2) Provider explicitly flagged a concrete path (e.g., sensitive file edit)
    #    and we already verified that path is strictly inside the workspace.
    if flagged_path is not None:
        return True

    # 3) No deletion and no provider-named flagged path: auto-allow only when
    #    there is at least one file-mutation command or output redirect and
    #    every target path stays strictly inside the workspace.
    candidate_paths: list[tuple[_Token, Path | None]] = [
        (rtok, rcwd) for rtok, rcwd in output_redirects
        if rtok.text != "/dev/null"
    ]
    for prog, margs, mcwd in mutation_cmds:
        after_dd = False
        skip_next = False
        pos_idx = 0
        sed_has_script_flag = any(
            x.text in ("-e", "-f") or x.text.startswith(("--expression", "--file"))
            for x in margs
        )
        for a in margs:
            if skip_next:
                skip_next = False
                continue
            if not after_dd and a.text == "--":
                after_dd = True
                continue
            if not after_dd and a.text.startswith("-") and not a.quoted:
                if prog == "sed" and a.text in ("-e", "-f"):
                    skip_next = True
                elif prog in ("chmod", "chown", "chgrp", "mkdir", "install", "truncate") and a.text in ("-m", "-o", "-g", "-s"):
                    skip_next = True
                continue
            cur_pos = pos_idx
            pos_idx += 1
            if prog in ("chmod", "chown", "chgrp") and cur_pos == 0:
                continue
            if prog == "sed" and not sed_has_script_flag and cur_pos == 0:
                continue
            candidate_paths.append((a, mcwd))

    if not candidate_paths:
        return False
    for ptok, pcwd in candidate_paths:
        if ptok.has_expansion or ptok.has_glob:
            return False
        if not is_strictly_inside_workspace(ptok.text, ws_real, cwd=pcwd):
            return False
    return True


# -- Provider entry points --------------------------------------------------

def _file_tool_paths(tool_name: str, tool_input: dict) -> list[str] | None:
    if not isinstance(tool_input, dict):
        return None
    if tool_name == "NotebookEdit":
        p = tool_input.get("notebook_path")
        return [p] if isinstance(p, str) and p else None
    paths: list[str] = []
    fp = tool_input.get("file_path")
    if isinstance(fp, str) and fp:
        paths.append(fp)
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("file_path"), str) and item["file_path"]:
                paths.append(item["file_path"])
    return paths or None


def allow_claude_request(request: dict, workspace: Path | str, *,
                         cwd: Path | str | None = None) -> bool:
    """Return True iff a Claude Code ``can_use_tool`` request targets changes
    or deletions strictly inside ``workspace`` and should be auto-allowed."""
    if not isinstance(request, dict):
        return False
    tool_name = request.get("tool_name")
    if not isinstance(tool_name, str) or not tool_name:
        return False
    if tool_name in _NEVER_AUTO_ALLOW_TOOLS or tool_name.startswith("mcp__"):
        return False

    reason = request.get("decision_reason")
    reason_type = request.get("decision_reason_type")
    blocked_path = request.get("blocked_path") or request.get("blockedPath")
    # Never override an explicit permission rule (deny/ask).
    if reason_type == "rule":
        return False
    if isinstance(reason, str) and any(w in reason.lower() for w in ("denied by", "deny rule")):
        return False

    tool_input = request.get("input") if isinstance(request.get("input"), dict) else {}

    if tool_name in _FILE_MUTATION_TOOLS:
        paths = _file_tool_paths(tool_name, tool_input)
        if not paths:
            return False
        if not all(is_strictly_inside_workspace(p, workspace, cwd=cwd) for p in paths):
            return False
        _, flagged = _extract_flagged_path(reason, blocked_path)
        if flagged is not None and not is_strictly_inside_workspace(flagged, workspace, cwd=cwd):
            return False
        return True

    if tool_name == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str):
            return False
        return allow_bash_command(
            command, workspace, cwd=cwd,
            decision_reason=reason, blocked_path=blocked_path,
        )

    return False


def allow_claude_permission_hook(payload: dict, workspace: Path | str) -> bool:
    """Return True iff a Claude Code ``PermissionRequest`` hook payload (used
    by unattended ``bin/wake`` runs) should be auto-allowed."""
    if not isinstance(payload, dict):
        return False
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    return allow_claude_request(
        {
            "tool_name": tool_name,
            "input": tool_input,
            "decision_reason": payload.get("decision_reason"),
            "decision_reason_type": payload.get("decision_reason_type"),
            "blocked_path": payload.get("blocked_path") or payload.get("blockedPath"),
        },
        workspace,
        cwd=cwd,
    )


def allow_codex_request(method: str, params: dict, workspace: Path | str) -> bool:
    """Return True iff a Codex app-server approval request targets changes or
    deletions strictly inside ``workspace`` and should be auto-accepted."""
    if not isinstance(params, dict):
        return False
    if method in ("item/tool/requestUserInput", "mcpServer/elicitation/request",
                  "item/permissions/requestApproval"):
        return False

    if method in ("item/commandExecution/requestApproval", "execCommandApproval"):
        command = params.get("command")
        if isinstance(command, list):
            # Preserve exact tokens via quoting when Codex sends argv list.
            import shlex  # noqa: PLC0415
            command = " ".join(shlex.quote(str(c)) for c in command)
        if not isinstance(command, str) or not command.strip():
            return False
        cwd = params.get("cwd") if isinstance(params.get("cwd"), str) else None
        return allow_bash_command(
            command, workspace, cwd=cwd,
            decision_reason=params.get("reason") if isinstance(params.get("reason"), str) else None,
        )

    if method in ("item/fileChange/requestApproval", "applyPatchApproval"):
        cwd = params.get("cwd") if isinstance(params.get("cwd"), str) else None
        paths: list[str] = []
        for key in ("changes", "fileChanges", "files"):
            val = params.get(key)
            if isinstance(val, dict):
                paths.extend(str(k) for k in val.keys() if k)
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item:
                        paths.append(item)
                    elif isinstance(item, dict):
                        p = item.get("path") or item.get("file_path") or item.get("filePath")
                        if isinstance(p, str) and p:
                            paths.append(p)
        if paths:
            return all(is_strictly_inside_workspace(p, workspace, cwd=cwd) for p in paths)
        grant_root = params.get("grantRoot")
        if isinstance(grant_root, str) and grant_root:
            return is_strictly_inside_workspace(grant_root, workspace, cwd=cwd)
        return False

    return False


def allow_opencode_request(props: dict, workspace: Path | str) -> bool:
    """Return True iff an OpenCode ``permission.asked`` SSE event (V2 ``action``/
    ``resources`` or V1 ``permission``/``patterns``) targets changes or
    deletions strictly inside ``workspace``."""
    if not isinstance(props, dict):
        return False
    perm = str(props.get("action") or props.get("permission") or "").strip().lower()
    if not perm or perm in ("question", "external_directory", "doom_loop"):
        return False
    raw_res = props.get("resources") if isinstance(props.get("resources"), list) else props.get("patterns")
    patterns = raw_res if isinstance(raw_res, list) else []
    meta = props.get("metadata") if isinstance(props.get("metadata"), dict) else {}
    cwd = meta.get("cwd") if isinstance(meta.get("cwd"), str) else str(workspace)

    if perm in _OPENCODE_FILE_PERMS:
        paths = [str(p) for p in patterns if isinstance(p, str) and p.strip()]
        for key in ("filepath", "filePath", "file_path", "path"):
            v = meta.get(key)
            if isinstance(v, str) and v.strip() and v not in paths:
                paths.append(v)
        if not paths:
            return False
        return all(is_strictly_inside_workspace(p, workspace, cwd=cwd) for p in paths)

    if perm in ("shell", "bash"):
        command = meta.get("command")
        if isinstance(command, str) and command.strip():
            return allow_bash_command(command, workspace, cwd=cwd)
        cmds = [p for p in patterns if isinstance(p, str) and p.strip()]
        if not cmds:
            return False
        return all(allow_bash_command(cmd, workspace, cwd=cwd) for cmd in cmds)

    return False
