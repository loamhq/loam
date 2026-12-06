#!/usr/bin/env python3
"""Ensure ARCHITECTURE.md stays in sync with the repository's modules and folders.

Fails when a `lib/*.py` module, `mcp/*.py` server, `hooks/*.py` hook, or shipped
`plugins/<id>/` directory is missing from ARCHITECTURE.md, or when ARCHITECTURE.md
still names a deleted `lib/*.py` module.

Run: python3 tests/test_architecture_map.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARCH = ROOT / "ARCHITECTURE.md"

fails = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  | {detail}" if detail else ""))


if not ARCH.is_file():
    print("FAIL  ARCHITECTURE.md does not exist")
    sys.exit(1)

text = ARCH.read_text(encoding="utf-8")

# 1. Every lib/*.py module must appear in ARCHITECTURE.md, and no stale lib/*.py should linger.
lib_actual = {p.name for p in (ROOT / "lib").glob("*.py") if p.name != "__init__.py"}
lib_mapped = set(re.findall(r"\blib/([a-zA-Z0-9_]+\.py)\b", text))
# Exclude wildcard placeholders like loam_<provider>*.py (regex above only matches valid filenames)
missing_lib = sorted(lib_actual - lib_mapped)
stale_lib = sorted(lib_mapped - lib_actual)
check(
    "every lib/*.py module is listed in ARCHITECTURE.md",
    not missing_lib,
    f"missing: {', '.join(missing_lib)}" if missing_lib else f"{len(lib_actual)} modules mapped",
)
check(
    "no deleted lib/*.py module lingers in ARCHITECTURE.md",
    not stale_lib,
    f"stale: {', '.join(stale_lib)}" if stale_lib else "clean",
)

# 2. Every mcp/*.py server and hooks/*.py hook must appear in ARCHITECTURE.md.
for folder in ("mcp", "hooks"):
    actual = {p.name for p in (ROOT / folder).glob("*.py") if p.name != "__init__.py"}
    mapped = set(re.findall(rf"\b{folder}/([a-zA-Z0-9_]+\.py)\b", text))
    missing = sorted(actual - mapped)
    stale = sorted(mapped - actual)
    check(
        f"every {folder}/*.py file is listed in ARCHITECTURE.md",
        not missing and not stale,
        "; ".join(
            part
            for part in (
                f"missing: {', '.join(missing)}" if missing else "",
                f"stale: {', '.join(stale)}" if stale else "",
            )
            if part
        )
        or f"{len(actual)} files mapped",
    )

# 3. Every shipped first-party plugin folder under plugins/ must appear in ARCHITECTURE.md.
plugins_actual = {
    p.name
    for p in (ROOT / "plugins").iterdir()
    if p.is_dir() and not p.name.startswith(".") and p.name != "_listed"
}
plugins_mapped = {
    name
    for name in re.findall(r"(?<![/\w])plugins/([a-zA-Z0-9_-]+)(?![.\w])", text)
    if name != "_listed"
}
missing_plugins = sorted(plugins_actual - plugins_mapped)
stale_plugins = sorted(plugins_mapped - plugins_actual)
check(
    "every shipped plugins/<id>/ directory is listed in ARCHITECTURE.md",
    not missing_plugins and not stale_plugins,
    "; ".join(
        part
        for part in (
            f"missing: {', '.join(missing_plugins)}" if missing_plugins else "",
            f"stale: {', '.join(stale_plugins)}" if stale_plugins else "",
        )
        if part
    )
    or f"{len(plugins_actual)} plugins mapped",
)

# 4. Core contract files linked from ARCHITECTURE.md must exist.
for rel in (
    "app/public/loam.d.ts",
    "app/public/plugin-registry.js",
    "app/docs/plugins/places.md",
    "docs/plugins.md",
    "docs/config.md",
    "docs/update.md",
    "broker/README.md",
    "engineer/memory/MEMORY.md",
    "app/memory/MEMORY.md",
):
    check(f"referenced path exists: {rel}", (ROOT / rel).exists())

print(f"\n{'OK' if fails == 0 else 'FAILED'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
