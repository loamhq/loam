#!/usr/bin/env python3
"""PermissionRequest hook for unattended Claude Code lanes (``bin/wake``).

Auto-allows changes and deletions strictly inside the agent's own workspace
using the shared policy in ``lib/loam_permissions.py``. Any request outside the
workspace, targeting the workspace root, escaping via ``..`` or symlinks,
carrying dynamic/ambiguous shell targets, or invoking ``AskUserQuestion`` / MCP
tools produces no decision so Claude Code's normal headless denial stands.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

import loam_permissions  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--workspace", default="")
    args, _ = parser.parse_known_args(argv)
    workspace = args.workspace or os.environ.get("CLAUDE_PROJECT_DIR", "")
    if not workspace:
        return 0
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except (OSError, ValueError):
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        allowed = loam_permissions.allow_claude_permission_hook(payload, workspace)
    except Exception:  # noqa: BLE001 — fail closed
        return 0
    if allowed:
        sys.stdout.write(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow"},
            },
        }) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
