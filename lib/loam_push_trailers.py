"""Verified contributor-trailer handling shared by `push_gate` and `bin/scrub-check`.

Pure standard-library module (no `loam_config` or host config files) so
`bin/scrub-check` can import it on any checkout or mirror.

A gated repository keeps private names out of public pushes and cuts while still
allowing honest attribution trailers in a commit message's final trailer block:

- The commit's own resolved identity (`own`) in exact `Signed-off-by:` and
  `Contributor-agreement: CLA-<version>` trailers.
- Any public contributor identity (`<Name> <<id>+<login>@users.noreply.github.com>`
  or `<Name> <<login>@users.noreply.github.com>`) already published in the
  repository's remote history (`origin/main`), in exact `Co-authored-by:`,
  `Signed-off-by:`, and `Contributor-agreement: CLA-<version>` trailers.

Nothing outside the final LF-delimited trailer paragraph is ever stripped, and
no identity is exempted unless its exact `<Name> <<noreply>>` string is already
public on the published branch (either as a commit author with a GitHub noreply
address or as matching `Signed-off-by:` + `Contributor-agreement:` trailers).
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from collections.abc import Sequence, Set as AbstractSet
from pathlib import Path

# Invisible/filler code points beyond Unicode's Cc/Cf/Zl/Zp/Cs/Co/Cn/non-ASCII-Zs
# categories (aligned with `lib/loam_pr_accept.py`).
_INVISIBLE_CP = frozenset({
    0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5,
    0x180B, 0x180C, 0x180D, 0x180E, 0x180F,
    0x2800, 0x3164, 0xFFA0,
})

NAME_MAX = 100

# GitHub noreply addresses for human accounts (excludes `[bot]` accounts and
# non-noreply domains). Pure ASCII to prevent homoglyph or whitespace tricks.
NOREPLY_EMAIL_RE = re.compile(
    r"^(?:[1-9][0-9]{0,15}\+)?"
    r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}"
    r"@users\.noreply\.github\.com\Z",
    re.ASCII,
)

# Exact `<Name> <<email>>` separated by one ASCII space, no nested angle brackets.
IDENTITY_RE = re.compile(r"^([^<>]+) <([^<>\s]+)>\Z")

# Single-line git trailer: pure-ASCII key, literal `: `, printable non-control start.
# Leading whitespace is forbidden, so folded multi-line continuations are rejected.
SINGLE_LINE_TRAILER_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9-]*: [^\x00-\x1f\x7f].*\Z",
    re.ASCII,
)

# `git cherry-pick -x` adds this line directly inside the final trailer paragraph.
CHERRY_PICK_LINE_RE = re.compile(
    r"^\(cherry picked from commit [0-9a-fA-F]{7,64}\)\Z",
    re.ASCII,
)

# Value portion of `Contributor-agreement: CLA-<major>.<minor> <Name> <<email>>`.
# Bounded strictly to two short numeric components so arbitrary dotted-numeric
# strings (such as `@box-ip` IPv4 addresses or phone/ID numbers) cannot match.
CLA_VALUE_RE = re.compile(
    r"^CLA-[1-9][0-9]?\.[0-9]{1,2} (?P<who>.+)\Z",
    re.ASCII,
)


def is_disallowed_char(ch: str) -> bool:
    """True when `ch` is a control, bidi/format, line/paragraph separator,
    surrogate/private/unassigned, non-ASCII space, or invisible filler/VS char."""
    if ch in ("\r", "\n", "\t", "\ufffd"):
        return True
    cp = ord(ch)
    if cp in _INVISIBLE_CP or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return True
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn") or (cat == "Zs" and ch != " ")


def has_disallowed_chars(text: str) -> bool:
    return any(is_disallowed_char(ch) for ch in text)


def is_noreply_email(email: str) -> bool:
    return bool(email and NOREPLY_EMAIL_RE.fullmatch(email))


def valid_noreply_identity(name: str, email: str) -> bool:
    """True iff `name` and `email` form a clean public GitHub noreply identity."""
    if not name or len(name) > NAME_MAX or name != name.strip():
        return False
    if "<" in name or ">" in name or has_disallowed_chars(name):
        return False
    return is_noreply_email(email)


def split_noreply_identity(who: str) -> tuple[str, str] | None:
    """Parse exact `<Name> <<noreply>>` or return None."""
    if not who or has_disallowed_chars(who):
        return None
    m = IDENTITY_RE.fullmatch(who)
    if not m:
        return None
    name, email = m.group(1), m.group(2)
    if not valid_noreply_identity(name, email):
        return None
    return name, email


def final_trailer_span(lines: list[str]) -> tuple[int, int] | None:
    """Return `(start, end)` of the final LF-delimited trailer paragraph, or None.

    Requires:
    - At least one visible, non-disallowed character before an empty (`""`) line
      separating the subject/body from the final paragraph.
    - Every line in `lines[start:end]` is free of disallowed/hidden/CR characters
      and is either a valid single-line `Key: value` trailer (no leading spaces,
      so no folded continuations) or a `(cherry picked from commit <hex>)` line.
    """
    end = len(lines)
    while end > 0 and lines[end - 1] == "":
        end -= 1
    if end == 0:
        return None
    start = end
    while start > 0 and lines[start - 1] != "":
        start -= 1
    if start == 0:
        return None
    if not any(
        any(not ch.isspace() and not is_disallowed_char(ch) for ch in ln)
        for ln in lines[:start]
    ):
        return None
    for ln in lines[start:end]:
        if has_disallowed_chars(ln):
            return None
        if not (SINGLE_LINE_TRAILER_RE.fullmatch(ln) or CHERRY_PICK_LINE_RE.fullmatch(ln)):
            return None
    return start, end


def _commit_contributor_identities(an: str, ae: str, body: str) -> set[str]:
    """Extract verified public GitHub noreply identities from one published commit."""
    found: set[str] = set()
    if valid_noreply_identity(an, ae):
        found.add(f"{an} <{ae}>")
    lines = body.split("\n")
    span = final_trailer_span(lines)
    if span is None:
        return found
    start, end = span
    dco: set[str] = set()
    cla: set[str] = set()
    for ln in lines[start:end]:
        key, sep, val = ln.partition(": ")
        if not sep:
            continue
        klow = key.lower()
        if klow == "signed-off-by":
            if split_noreply_identity(val) is not None:
                dco.add(val)
        elif klow == "contributor-agreement":
            m = CLA_VALUE_RE.fullmatch(val)
            if m and split_noreply_identity(m.group("who")) is not None:
                cla.add(m.group("who"))
    found.update(dco & cla)
    return found


def _valid_own_identity(who: str) -> bool:
    """True when `who` is a clean `<Name> <<email>>` string (any domain)."""
    if not who or who != who.strip() or has_disallowed_chars(who):
        return False
    m = IDENTITY_RE.fullmatch(who)
    if not m:
        return False
    name, email = m.group(1), m.group(2)
    return bool(name and len(name) <= NAME_MAX and name == name.strip() and "@" in email)


def published_contributors(repo: Path, refs: str | Sequence[str] | None) -> frozenset[str]:
    """Return exact `<Name> <<noreply>>` identities already published in `refs`.

    Uses `git log --no-merges -z` with NUL delimiters so commit messages cannot
    inject separators. Only non-merge commits reachable from `refs` are read.
    """
    if not refs:
        return frozenset()
    ref_list = [refs] if isinstance(refs, str) else list(refs)
    clean_refs = [r.strip() for r in ref_list if isinstance(r, str) and r.strip()]
    if not clean_refs or any(
        r.startswith("-") or r.startswith("^") or ".." in r for r in clean_refs
    ):
        return frozenset()
    try:
        res = subprocess.run(
            ["git", "-C", str(repo), "log", "--no-merges", "-z",
             "--format=%an%x00%ae%x00%B", *clean_refs, "--"],
            capture_output=True, check=False, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    if res.returncode != 0 or not res.stdout:
        return frozenset()
    parts = res.stdout.decode("utf-8", "replace").split("\x00")
    # `-z` appends one trailing NUL after the final commit's body.
    if parts and parts[-1] == "":
        parts.pop()
    if len(parts) % 3 != 0:
        return frozenset()
    found: set[str] = set()
    for idx in range(0, len(parts), 3):
        found.update(_commit_contributor_identities(parts[idx], parts[idx + 1], parts[idx + 2]))
    return frozenset(found)


def strip_allowed_trailers(
    body: str,
    *,
    own: str = "",
    contributors: AbstractSet[str] = frozenset(),
) -> str:
    """Return `body` with verified attribution trailers in the final trailer
    paragraph replaced by empty lines, leaving every other line untouched.

    - `own`: exact resolved commit identity (`Name <email>`), allowed only in
      `Signed-off-by:` and `Contributor-agreement: CLA-<major>.<minor>` (never
      `Co-authored-by:`).
    - `contributors`: verified public contributor `<Name> <<noreply>>` strings
      from published history (re-validated here; `own` is excluded), allowed in
      `Co-authored-by:`, `Signed-off-by:`, and
      `Contributor-agreement: CLA-<major>.<minor>`.
    """
    if not body or (not own and not contributors):
        return body
    safe_own = own if _valid_own_identity(own) else ""
    safe_contributors = frozenset(
        c for c in contributors
        if isinstance(c, str) and c != safe_own and split_noreply_identity(c) is not None
    )
    if not safe_own and not safe_contributors:
        return body
    lines = body.split("\n")
    span = final_trailer_span(lines)
    if span is None:
        return body
    start, end = span
    changed = False
    for i in range(start, end):
        ln = lines[i]
        key, sep, val = ln.partition(": ")
        if not sep:
            continue
        klow = key.lower()
        if klow == "co-authored-by":
            if val in safe_contributors:
                lines[i] = ""
                changed = True
        elif klow == "signed-off-by":
            if (safe_own and val == safe_own) or val in safe_contributors:
                lines[i] = ""
                changed = True
        elif klow == "contributor-agreement":
            m = CLA_VALUE_RE.fullmatch(val)
            if m:
                who = m.group("who")
                if (safe_own and who == safe_own) or who in safe_contributors:
                    lines[i] = ""
                    changed = True
    return "\n".join(lines) if changed else body
