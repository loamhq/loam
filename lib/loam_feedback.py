"""Telling Loam's makers: a bug, a feature request or an idea, upstream.

Draft locally. The GitHub link and the optional makers' relay use the same
scrubbed words. The CLI freezes the preview before asking for consent.

**What is taken out** (``scrub``), by name where the install knows the name
and by shape where it cannot:

- the owner's name and id, the install's Unix user, the box's host name, and
  the name of every agent except the one every install starts with;
- the install's domain, and any host under it;
- paths: the vault, the workspaces, the plugins folder, the state, the
  checkout and the home folder become ``<vault>``, ``<workspaces>``,
  ``<plugins>``, ``<state>``, ``<loam>`` and ``~``; any other
  ``/home/<name>/`` or ``/Users/<name>/`` becomes ``/home/<user>/``;
- e-mail addresses, IP addresses (but loopback), anything shaped like a key
  or a token, the query string of every link, and the target of every
  ``[[wiki link]]`` (a note's name is the vault's content).

The vault's content itself cannot be recognised by shape. The skill that
drives this (``loam-filing-a-bug-or-feature``) tells the agent never to quote
a note, a thread or a memory into a report, and the owner reads every word
before it goes.

**A patch or pull request.** A core change the box's engineer has already
made can go upstream either as a real pull request from the owner's connected
GitHub account (``loam report pr``, ``lib/loam_pr_contribution.py``), or as a
scrubbed diff pasted into an issue when GitHub is not connected
(``draft(..., patch=True)``, ``loam report bug --patch``).

The upstream repository is ``feedback.repo`` in loam.toml (default
``loamhq/loam``). The tests are tests/test_feedback.py.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import urllib.parse
from pathlib import Path

import loam_config as lc

DEFAULT_REPO = "loamhq/loam"
STARTER_AGENTS = ("iris",)        # the agent every install starts with
# A kind and the label its public issue carries. An idea is everything that
# is neither a defect nor a request: "I wish", "this confused me", "I love".
KINDS = {"bug": "bug", "feature": "enhancement", "idea": "idea"}
# GitHub answers a new-issue link of up to about 8 KB; past that it is an
# error page. The link is kept under this, and a longer body is handed to the
# owner to paste.
URL_LIMIT = 7000
PATCH_LINES = 400


def repo() -> str:
    value = lc.get("feedback.repo") or DEFAULT_REPO
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", str(value)):
        raise ValueError(f"feedback.repo {value!r} is not owner/name")
    return str(value)


def is_maker() -> bool:
    """True only when `/etc/loam/loam.toml` explicitly marks this install as a
    maintainer's own (`[feedback] maker = true`). Always false by default so
    other installs keep unsolicited bug/fix report drafts and offers."""
    return lc.get("feedback.maker") is True


def card_fence(ident: str, topic: str | None = None) -> str:
    """The two-line built-in `card` block that renders Loam's ready report card
    for a saved preview ID. Agents paste this verbatim rather than hand-authoring
    HTML/CSS/JS."""
    clean_id = str(ident or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8,32}", clean_id):
        raise ValueError("invalid saved preview ID")
    parts = [f"report={clean_id}"]
    if topic is not None:
        clean_topic = str(topic).strip()
        if clean_topic:
            if len(clean_topic) > 200 or any(ord(c) < 32 or ord(c) == 127 or c == "`" for c in clean_topic):
                raise ValueError("provide a short stable topic for this offer")
            if re.fullmatch(r"[A-Za-z0-9._:/-]+", clean_topic):
                parts.append(f"topic={clean_topic}")
            else:
                safe = clean_topic.replace('"', "")
                parts.append(f'topic="{safe}"')
    return f"```card {' '.join(parts)}\n```"


# ---------------------------------------------------------------------------
# What is personal
# ---------------------------------------------------------------------------

def _agent_names() -> list[str]:
    try:
        import loam_agents  # noqa: PLC0415
        out = []
        for agent in loam_agents.every():
            card = loam_agents.card(agent)
            if agent not in STARTER_AGENTS:
                out.append(agent)
            for field in ("name", "display"):
                val = card.get(field)
                if isinstance(val, str) and val.strip().lower() not in STARTER_AGENTS:
                    out.append(val)
            for old in loam_agents.former_ids_of(card):
                if old not in STARTER_AGENTS:
                    out.append(old)
        return out
    except Exception:  # noqa: BLE001 -- a report is still worth scrubbing without the roster
        return []


def _domain() -> str | None:
    value = lc.get("edge.domain")
    if value:
        return str(value)
    try:
        import loam_deploy  # noqa: PLC0415
        return loam_deploy.domain()
    except Exception:  # noqa: BLE001 -- no deploy layer on this box
        return None


NEVER_PRIVATE = {"loam"}


def private_names() -> list[tuple[str, str]]:
    """``(term, what it is)`` for every name this install knows is its own,
    longest first so a full name goes before its parts."""
    found: list[tuple[str, str]] = []

    def add(term, what):
        term = str(term or "").strip()
        # The product's own name is never personal, and an install's user
        # is `loam` by default: scrubbing it made every "Loam" in a report
        # "<user>" (found by the 0.2.2 rehearsal, 2026-11-18).
        if term.lower() in NEVER_PRIVATE:
            return
        if len(term) >= 3 and term.lower() not in {t.lower() for t, _ in found}:
            found.append((term, what))

    if lc.OWNER_NAME and lc.OWNER_NAME != "the owner":
        add(lc.OWNER_NAME, "your name")
        for part in str(lc.OWNER_NAME).split():
            add(part, "your name")
    if lc.OWNER_ID and lc.OWNER_ID != "owner":
        add(lc.OWNER_ID, "your name")
    for legacy in lc.LEGACY_OWNER_IDS:
        add(legacy, "your name")
    add(lc.USER, "this server's user name")
    try:
        add(socket.gethostname(), "this server's name")
    except OSError:
        pass
    for name in (lc.GIT_NAME, lc.AUTOCOMMIT_NAME):
        if name and name not in ("loam", "Loam"):
            add(name, "a commit name")
    for name in _agent_names():
        add(name, "an agent's name")
    found.sort(key=lambda item: -len(item[0]))
    return found


def _paths() -> list[tuple[str, str]]:
    pairs = [(lc.VAULT, "<vault>"), (lc.WORKSPACES, "<workspaces>"),
             (lc.PLUGINS, "<plugins>"), (lc.STATE, "<state>"), (lc.ROOT, "<loam>"),
             (lc.PROJECTS, "<projects>"), (lc.HOME, "~")]
    out = []
    for path, label in pairs:
        text = str(path).rstrip("/")
        if len(text) > 1:
            out.append((text, label))
    return sorted(out, key=lambda item: -len(item[0]))


# Shapes, each with the words the owner is shown for it.
# The fine-grained token's prefix is split: a scanner (and the push gate's
# deny list) reads the literal as a token.
SECRET = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github" r"_pat_[A-Za-z0-9_]{20,}|sk-ant-[A-Za-z0-9_-]{10,}"
    r"|sk-[A-Za-z0-9_-]{20,}|lak_[A-Za-z0-9_-]{10,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
    r"|(?<![A-Za-z0-9+_-])[A-Za-z0-9+_-]{32,}={0,2}(?![A-Za-z0-9+_-]))")
HEXISH = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")     # commits and hashes stay
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
IPV6 = re.compile(r"(?<![\w:])(?=[0-9A-Fa-f:]*:[0-9A-Fa-f:]*:)[0-9A-Fa-f:]{2,39}(?![\w:])")
HOME_PATH = re.compile(r"(/home/|/Users/)(?!<user>)[^/\s'\"`)]+")
QUERY = re.compile(r"(https?://[^\s?#'\"`)>]+)\?(?!<query>)[^\s#'\"`)>]+")
WIKILINK = re.compile(r"\[\[[^\]]+\]\]")
KEYED = re.compile(r"(?i)\b(token|secret|password|passwd|api[_-]?key|authorization|bearer)"
                   r"(\s*[:=]\s*|\s+)(['\"]?)[^\s'\",;]{6,}\3")


# A vault path: folders, then a file with its extension, or a last folder.
# A name may hold single spaces between words ("Wedding plans.md"), never a
# space before a slash, so a path ends where the sentence goes on.
_WORD = r"[^/\s'\"`)\]>]+"
_NAME = rf"{_WORD}(?: {_WORD})*?"
VAULT_PATH = re.compile(
    rf"<vault>/((?:{_NAME}/)*(?:{_NAME}\.(?:md|json|canvas|txt|pdf|png|jpe?g|webp|csv)\b"
    rf"|{_WORD}))")


def _loam_folders() -> set[str]:
    """The vault's folders that are Loam's own (Inbox, Conversations,
    System/Loam, ...): their names say nothing about the person."""
    names = {"Loam", "skills", "data"}
    for value in lc.VAULT_FOLDERS.values():
        names.update(part for part in str(value).split("/") if part and not part.endswith(".md"))
    return names


def _vault_path(m: re.Match) -> str:
    """``<vault>/Inbox/notes/x.md`` keeps Loam's folders and loses the rest:
    a note's name and its folders are the person's."""
    path = m.group(1)
    library = f"{lc.vault_folder('system')}/Loam/"
    if path.startswith(library) and not path.startswith(library + "data/"):
        return m.group(0)               # Loam's own library, shipped in every release
    parts = path.split("/")
    own = _loam_folders()
    kept = []
    for part in parts:
        if part not in own:
            break
        kept.append(part)
    if len(kept) == len(parts):
        return m.group(0)
    return "<vault>/" + "/".join(kept + ["<note>"])


KNOWN_PREFIX = re.compile(r"^(?:gh[pousr]_|github" r"_pat_|sk-|lak_|xox|AKIA|eyJ|-----BEGIN)")


def looks_secret(found: str) -> bool:
    """A key or token, not a commit, a hash or a long name: a long run with
    no known prefix counts only when it is random-looking (mixed case and
    digits), so `test_engineer_queue_wait_for_the_slot` stays."""
    if HEXISH.match(found):
        return False
    if KNOWN_PREFIX.match(found) or len(found) >= 60:
        return True
    return bool(re.search(r"[a-z]", found) and re.search(r"[A-Z]", found)
                and re.search(r"[0-9]", found))


def scrub(text: str, names: list[tuple[str, str]] | None = None,
          paths: list[tuple[str, str]] | None = None,
          domain: str | None | bool = False) -> tuple[str, dict[str, int]]:
    """``text`` without what is personal, and how many of each kind came
    out (``{"your name": 2, ...}``). ``names``, ``paths`` and ``domain``
    default to this install's own; a test passes its own."""
    removed: dict[str, int] = {}

    def count(what: str, n: int = 1) -> None:
        if n:
            removed[what] = removed.get(what, 0) + n

    names = private_names() if names is None else names
    paths = _paths() if paths is None else paths
    domain = _domain() if domain is False else domain

    def keep_hash(m: re.Match) -> str:
        found = m.group(0)
        if not looks_secret(found):
            return found
        count("a key or a token")
        return "<secret>"

    text = SECRET.sub(keep_hash, text)
    text, n = KEYED.subn(lambda m: f"{m.group(1)}{m.group(2)}<secret>", text)
    count("a key or a token", n)
    text, n = QUERY.subn(r"\1?<query>", text)
    count("the query part of a link", n)
    for path, label in paths:
        text, n = re.subn(re.escape(path) + r"(?=/|\b|$)", label, text)
        count("a path on this server", n)
    text, n = HOME_PATH.subn(r"\1<user>", text)
    count("a path on this server", n)
    text, n = VAULT_PATH.subn(_vault_path, text)
    count("the name of a note", n)
    text, n = EMAIL.subn("<email>", text)
    count("an e-mail address", n)
    if domain:
        text, n = re.subn(r"(?i)(?:[a-z0-9-]+\.)*" + re.escape(domain), "<domain>", text)
        count("this install's web address", n)

    def ip(m: re.Match) -> str:
        try:
            addr = ipaddress.ip_address(m.group(0))
        except ValueError:
            return m.group(0)
        if addr.is_loopback or addr.is_unspecified:
            return m.group(0)
        count("an IP address")
        return "<ip>"

    text = IPV4.sub(ip, text)
    text = IPV6.sub(ip, text)
    for term, what in names:
        text, n = re.subn(r"(?i)(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])",
                          "<agent>" if what == "an agent's name" else "<name>", text)
        count(what, n)
    text, n = WIKILINK.subn("[[<note>]]", text)
    count("the name of a note", n)
    return text, removed


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

def _git(*args: str, root=None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root or lc.ROOT), *args], capture_output=True,
                          text=True, timeout=60)


def install_line() -> str:
    """The release and the kind of install, which a maintainer needs and
    which says nothing about the person."""
    try:
        import loam_update  # noqa: PLC0415
        cur = loam_update.current()
        kind = cur["kind"] + (f", {cur['local_commits']} local commits"
                              if cur.get("local_commits") else "")
        return f"Loam {cur.get('version') or 'unknown'} ({kind})"
    except Exception:  # noqa: BLE001 -- a report outlives a broken updater
        try:
            return f"Loam {json.loads((lc.ROOT / 'manifest.json').read_text())['version']}"
        except (OSError, ValueError, KeyError):
            return "Loam (version unknown)"


def local_patch(spec: str | None = None) -> tuple[str, list[str]]:
    """The diff of the checkout's own commits since the running release
    (``spec`` a git range instead), and their subjects."""
    if not spec:
        import loam_update  # noqa: PLC0415
        base = loam_update.tag_of(loam_update.running_version())
        if not base:
            raise ValueError("this checkout has no release tag to measure its own "
                             "commits from; name a range, e.g. `--patch 0.2.1..main`")
        spec = f"refs/tags/{base}..HEAD"
    if spec.startswith("-"):
        raise ValueError("a patch needs a git revision or range")
    root = None
    tree = os.getenv("LOAM_JOB_TREE")
    if tree and os.getenv("LOAM_JOB_CANONICAL") == str(lc.ROOT):
        root = Path(tree)
    log = _git("log", "--no-merges", "--format=%s", spec, "--", root=root)
    if log.returncode:
        raise ValueError(f"git log {spec}: {log.stderr.strip()[:200]}")
    diff = _git("diff", spec.replace("..", "...", 1) if ".." in spec and "..." not in spec
                else spec, "--", root=root)
    if diff.returncode:
        raise ValueError(f"git diff {spec}: {diff.stderr.strip()[:200]}")
    return diff.stdout, [s for s in log.stdout.splitlines() if s.strip()]


def issue_url(title: str, body: str, kind: str, repository: str | None = None) -> str:
    query = {"title": title, "body": body, "labels": KINDS[kind]}
    return (f"https://github.com/{repository or repo()}/issues/new?"
            + urllib.parse.urlencode(query, quote_via=urllib.parse.quote))


def draft(kind: str, title: str, body: str, *, patch: bool | str = False,
          names=None, paths=None, domain=False, diagnostics: bool | None = None, at=None) -> dict:
    """The report as it would be sent: its scrubbed title and body, what
    was taken out, and the link that opens it on GitHub. Nothing is sent."""
    if kind not in KINDS:
        raise ValueError(f"a report is a bug, a feature or an idea, not {kind!r}")
    title, body = (title or "").strip(), (body or "").strip()
    if not title:
        raise ValueError("a report needs a title: one line saying what is wrong or wanted")
    if not body:
        raise ValueError("a report needs a body: what happened, what is wanted and why, "
                         "or the thought itself")
    parts = [body]
    subjects: list[str] = []
    patch_files: list[str] = []
    if patch:
        diff, subjects = local_patch(patch if isinstance(patch, str) else None)
        if not diff.strip():
            raise ValueError("there is no local change to send: the checkout has no "
                             "commits of its own since the release")
        for ln in diff.splitlines():
            if ln.startswith("diff --git a/"):
                b_part = ln.partition(" b/")[2].strip()
                if b_part and b_part not in patch_files:
                    patch_files.append(b_part)
        lines = diff.splitlines()
        cut = len(lines) > PATCH_LINES
        shown = "\n".join(lines[:PATCH_LINES])
        parts.append("### A fix made on this install\n\n"
                     + "".join(f"- {s}\n" for s in subjects)
                     + f"\n```diff\n{shown}\n```"
                     + (f"\n\n(The diff is cut at {PATCH_LINES} of its {len(lines)} lines.)"
                        if cut else ""))
    if diagnostics is None:
        diagnostics = kind == "bug"
    import loam_report_diagnostics as diag
    origin = diag.code_origin(title, body, files=patch_files)
    clean_title, removed = scrub(title, names, paths, domain)

    def clean(part):
        value, counts = scrub(part, names, paths, domain)
        for key, n in counts.items():
            removed[key] = removed.get(key, 0) + n
        return value

    sections = [clean("\n\n".join(parts))]
    if diagnostics:
        sections.append(diag.bounded(clean(diag.collect(at)), diag.LIMIT))
    sections.append(f"---\n{clean(install_line())}. Written by an agent on a Loam install and "
                    "sent by its owner, with personal details taken out.")
    clean_body = "\n\n".join(sections)
    url = issue_url(clean_title, clean_body, kind)
    fits = len(url) <= URL_LIMIT
    if not fits:
        url = issue_url(clean_title, "(The report is pasted below.)", kind)
    return {
        "repo": repo(),
        "kind": kind,
        "label": KINDS[kind],
        "title": clean_title,
        "body": clean_body,
        "removed": removed,
        "url": url,
        "fits": fits,
        "patch": [scrub(s, names, paths, domain)[0] for s in subjects] if patch else None,
        "code_origin": origin,
        "id": hashlib.sha256("\0".join((repo(), kind, clean_title, clean_body)).encode()).hexdigest()[:12],
    }


def show(report: dict) -> str:
    """The words for the agent to show the owner before they say yes."""
    if report.get("kind") == "pr":
        import loam_pr_contribution as prc  # noqa: PLC0415
        return prc.show_pr(report)
    removed = report["removed"]
    taken = ("Taken out: " + "; ".join(f"{what} ({n})" for what, n in sorted(removed.items()))
             + ".") if removed else "Nothing personal was found to take out."
    lines = [f"To Loam's makers, as {'an' if report['kind'] == 'idea' else 'a'} "
             f"{report['kind']}:", "",
             f"Title: {report['title']}", "", report["body"], "", taken, ""]
    if report.get("code_origin"):
        import loam_report_diagnostics as diag  # noqa: PLC0415
        origin_text = diag.format_code_origin(report["code_origin"])
        if origin_text:
            lines.extend([origin_text, ""])
    if report.get("relay"):
        lines.append(f"Send it? On approval, use the saved preview {report['id']} "
                     f"with loam report send {report['id']} --yes. The owner can also file from their GitHub account.")
    else:
        lines.append("Sending without a GitHub account is not available on this install yet. "
                     "The owner can file from their GitHub account.")
    if report["fits"]:
        lines.append("On the owner's yes, give them this link: it opens the report on "
                     "GitHub filled in, and it is sent when they press Submit, signed "
                     "in to their own account:")
    else:
        lines.append("The report is too long for a link to carry. On the owner's yes, "
                     "give them this link: it opens the report on GitHub with its "
                     "title; they paste the body above into it and press Submit, "
                     "signed in to their own account:")
    lines.append(report["url"])
    lines.append(f"Saved preview: {report['id']}")
    if report.get("relay"):
        lines.append(f"Relay: {report['relay']} → {report['repo']}. "
                     f"Labels: {report['label']}, sent-from-Loam. "
                     "The relay also receives a random install ID for rate limiting.")
    lines.append("")
    lines.append("Offer this draft in a thread using Loam's ready report card "
                 "(paste verbatim; do not draw your own card or visual):")
    lines.append(report.get("card") or card_fence(report["id"], report.get("topic")))
    return "\n".join(lines)

