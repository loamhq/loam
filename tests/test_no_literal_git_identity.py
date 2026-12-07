#!/usr/bin/env python3
"""Guard against hand-written @users.noreply.github.com or made-up git identities.

Scans every shipped code, script, template, workflow, plugin, deploy, and app
file in the repository and fails if:
  1. A literal ``@users.noreply.github.com`` address appears anywhere in non-test
     code/config/workflow files (addresses must always be constructed from a
     live GitHub API response's numeric ``id`` and ``login``).
  2. A git identity (``user.email``, ``GIT_AUTHOR_EMAIL``, ``GIT_COMMITTER_EMAIL``,
     or a GitHub API ``author``/``committer`` payload) sets a hardcoded email
     address outside the audited local-only / default-engineer set.

Run: python3 tests/test_no_literal_git_identity.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCAN_ROOTS = (
    "bin",
    "lib",
    "app/src",
    "app/public",
    "mcp",
    "hooks",
    "plugins",
    "deploy",
    "engineer-template",
    "systemd",
    "docs/marketplace",
    ".github",
    "install.sh",
)

SKIP_DIR_NAMES = frozenset({
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    "vendor",
})

SKIP_REL_PATHS = frozenset({
    "docs/marketplace/review/test_review.py",
    "docs/marketplace/test_downloads.py",
})

SKIP_REL_PREFIXES = (
    "docs/marketplace/review/proof/",
)

TEXT_SUFFIXES_SKIP = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".woff", ".woff2",
    ".ttf", ".otf", ".pdf", ".tar", ".gz", ".zip", ".db", ".sqlite", ".pyc",
})

# Matches concrete local-parts before @users.noreply.github.com while allowing
# dynamic format strings (`{login}@users.noreply.github.com`), doc placeholders
# (`<login>@users.noreply.github.com`), suffix checks, and escaped regexes.
LITERAL_NOREPLY_RE = re.compile(
    r"(?<![A-Za-z0-9._+{>\\-])"
    r"(?:\d+\+)?"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?:\[bot\])?"
    r"@users\.noreply\.github\.com\b",
    re.IGNORECASE,
)

# Matches hardcoded email addresses assigned to git identity sinks.
_EMAIL_ATOM = r"[A-Za-z0-9._+-]+@(?:[A-Za-z0-9.-]+\.[A-Za-z]{2,}|localhost|local)\b"
GIT_EMAIL_PATTERNS = (
    re.compile(rf"user\.email\s*=\s*['\"]?({_EMAIL_ATOM})", re.IGNORECASE),
    re.compile(rf"user\.email['\"]?\s*(?:,|\s)\s*['\"]?({_EMAIL_ATOM})", re.IGNORECASE),
    re.compile(rf"GIT_(?:AUTHOR|COMMITTER)_EMAIL['\"]?\s*[:=]\s*['\"]?({_EMAIL_ATOM})", re.IGNORECASE),
    re.compile(
        rf"['\"](?:author|committer)['\"]\s*:\s*\{{[^}}]*['\"]email['\"]\s*:\s*['\"]({_EMAIL_ATOM})['\"]",
        re.IGNORECASE,
    ),
    re.compile(rf"(?<![A-Za-z0-9._+-])([A-Za-z0-9._+-]+@(?:localhost|noreply\.local))\b", re.IGNORECASE),
)

# Explicitly audited non-GitHub identities left untouched by design:
# - Default checkout engineer identity for projects without commit_identity
# - Local-only root config history repo (/var/lib/loam-host, never pushed)
# Dynamic f-strings (e.g. `engineer+{name}@noreply.local`, `loam@{domain}`) are
# outside `_EMAIL_ATOM` because `{` is not an email character; any literal
# `@users.noreply.github.com` is ALWAYS rejected with no allowlist.
ALLOWED_LOCAL_EMAILS: dict[str, set[str]] = {
    "bin/provision": {"engineer+loam@noreply.local"},
    "lib/loam_host.py": {"loam-host@localhost"},
}

fails = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global fails  # noqa: PLW0603
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  | {detail}" if detail else ""))


def iter_files() -> list[Path]:
    out: list[Path] = []
    for entry in SCAN_ROOTS:
        p = ROOT / entry
        if not p.exists():
            continue
        if p.is_file():
            out.append(p)
            continue
        for child in sorted(p.rglob("*")):
            if not child.is_file():
                continue
            rel = child.relative_to(ROOT).as_posix()
            if any(part in SKIP_DIR_NAMES for part in child.relative_to(ROOT).parts):
                continue
            if rel in SKIP_REL_PATHS or rel.startswith(SKIP_REL_PREFIXES):
                continue
            if child.suffix.lower() in TEXT_SUFFIXES_SKIP:
                continue
            out.append(child)
    return out


def scan_text(rel: str, text: str) -> tuple[list[str], list[str]]:
    noreply_hits: list[str] = []
    git_email_hits: list[str] = []
    allowed = ALLOWED_LOCAL_EMAILS.get(rel, set())
    for lineno, line in enumerate(text.splitlines(), start=1):
        for m in LITERAL_NOREPLY_RE.finditer(line):
            noreply_hits.append(f"{rel}:{lineno}: {m.group(0)}")
        for pat in GIT_EMAIL_PATTERNS:
            for m in pat.finditer(line):
                addr = m.group(1)
                if addr.lower() not in allowed:
                    git_email_hits.append(f"{rel}:{lineno}: {addr}")
    return noreply_hits, git_email_hits


def main() -> int:
    # Self-checks so a broken regex cannot pass silently.
    samples_bad_noreply = (
        'ident = ["-c", "user.email=loam@users.noreply.github.com"]',
        '"committer": {"name": "bot", "email": "marketplace@users.noreply.github.com"}',
        'git config user.email "12345+ada@users.noreply.github.com"',
        'git config user.email "41898282+github-actions[bot]@users.noreply.github.com"',
        'git config user.email github-actions[bot]@users.noreply.github.com',
    )
    for sample in samples_bad_noreply:
        nh, _ = scan_text("synthetic.py", sample)
        check(f"self-check catches literal noreply: {sample[:48]}", bool(nh))

    samples_bad_git = (
        'git -c user.email=engineering@localhost commit -m x',
        'git("config", "user.email", "bot@example.org")',
        'GIT_AUTHOR_EMAIL="nobody@example.test"',
        '"author": {"name": "Bot", "email": "bot@example.com"}',
    )
    for sample in samples_bad_git:
        _, gh = scan_text("synthetic.py", sample)
        check(f"self-check catches literal git email: {sample[:48]}", bool(gh))

    samples_ok = (
        'return f"{int(user_id)}+{login}@users.noreply.github.com"',
        'if email.lower().endswith("@users.noreply.github.com"):',
        'NOREPLY_RE = re.compile(r"^(\\d+\\+)?[A-Za-z0-9-]+@users\\.noreply\\.github\\.com$")',
        'name and `<id>+<login>@users.noreply.github.com`',
    )
    for sample in samples_ok:
        nh, gh = scan_text("synthetic.py", sample)
        check(f"self-check allows dynamic template: {sample[:48]}", not nh and not gh,
              f"noreply={nh} git={gh}" if (nh or gh) else "")

    # Allowlist sanity: never permit any @users.noreply.github.com entry.
    allow_bad = [
        f"{p}:{a}" for p, addrs in ALLOWED_LOCAL_EMAILS.items()
        for a in addrs if "users.noreply.github.com" in a.lower()
    ]
    check("allowlist contains no @users.noreply.github.com address", not allow_bad, ", ".join(allow_bad))

    files = iter_files()
    check("scanned repository files", len(files) > 50, f"{len(files)} files")

    all_noreply: list[str] = []
    all_git: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        nh, gh = scan_text(rel, text)
        all_noreply.extend(nh)
        all_git.extend(gh)

    check(
        "no hand-written @users.noreply.github.com address in shipped code or workflows",
        not all_noreply,
        "; ".join(all_noreply[:10]),
    )
    check(
        "no unapproved hardcoded email used as a git identity",
        not all_git,
        "; ".join(all_git[:10]),
    )

    print(f"\n{'OK' if fails == 0 else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
