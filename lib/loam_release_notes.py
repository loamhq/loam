"""The release note section shared by the taggers, update delivery, and What's new."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

DIRECTORY = "docs/releases"
AGENT_HEADING = "## For your agent"
DEFAULT_REPO = "loamhq/loam"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_TAG_LINE_RE = re.compile(
    r"^\*\*(Major|Small|Behind the scenes)(?:\s*[·•]\s*([^*]+?))?\.?\*\*(?:\.)?\s*(.*)$",
    re.I,
)


def bare(version: str | None) -> str:
    """Strip any leading ``v`` and whitespace from a release version string."""
    text = str(version or "").strip()
    return text[1:] if text.startswith("v") else text


def version_key(version: str | None) -> tuple[int, int, int] | None:
    """Parse ``X.Y.Z`` (or ``vX.Y.Z``) into a comparable tuple, else None."""
    match = _VERSION_RE.match(str(version or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def release_url(version: str, repo: str = DEFAULT_REPO) -> str:
    """Public GitHub link to a release's full notes file at its release tag."""
    ver = bare(version)
    return f"https://github.com/{repo}/blob/{ver}/{DIRECTORY}/{ver}.md"


def all_releases_url(repo: str = DEFAULT_REPO) -> str:
    """Public GitHub link to the full releases folder."""
    return f"https://github.com/{repo}/tree/main/{DIRECTORY}"


def for_agent(text: str) -> str:
    """Read the agent section up to the next level-two heading."""
    sections = re.split(r"^##[ \t]+", text, flags=re.M)
    for section in sections[1:]:
        heading, _, body = section.partition("\n")
        if f"## {heading.strip()}" == AGENT_HEADING:
            return re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()
    return ""


def parse_notes(text: str) -> dict[str, list[dict[str, str | None]]]:
    """Parse ``## For your agent`` bullets into Major, Small, and Behind the scenes."""
    body = for_agent(text)
    if not body:
        return {"major": [], "small": [], "behind_the_scenes": []}

    raw_items: list[str] = []
    current: str | None = None
    for line in body.splitlines():
        if re.match(r"^-\s+", line):
            if current is not None:
                raw_items.append(current)
            current = re.sub(r"^-\s+", "", line).strip()
        elif not line.strip():
            if current is not None:
                raw_items.append(current)
                current = None
        elif current is not None and not line.lstrip().startswith("#"):
            current = f"{current} {line.strip()}"
    if current is not None:
        raw_items.append(current)

    major: list[dict[str, str | None]] = []
    small: list[dict[str, str | None]] = []
    behind: list[dict[str, str | None]] = []

    for item in raw_items:
        match = _TAG_LINE_RE.match(item)
        if not match:
            if item.strip():
                small.append({"audience": None, "text": item.strip()})
            continue
        tier = match.group(1).strip().lower()
        raw_audience = (match.group(2) or "").strip().rstrip(".:").strip()
        audience = None if not raw_audience or raw_audience.lower() == "everyone" else raw_audience
        rest = match.group(3).strip()
        if not rest:
            continue
        entry = {"audience": audience, "text": rest}
        if tier == "major":
            major.append(entry)
        elif tier == "small":
            small.append(entry)
        else:
            behind.append(entry)

    return {"major": major, "small": small, "behind_the_scenes": behind}


def tag_dates(repo: Path) -> dict[str, str]:
    """Read release tag creation dates (YYYY-MM-DD) from local git metadata."""
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), "for-each-ref",
             "--format=%(refname:short)\t%(creatordate:short)", "refs/tags"],
            capture_output=True, text=True, errors="replace", timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0:
        return {}
    out: dict[str, str] = {}
    for line in done.stdout.splitlines():
        tag, _, day = line.partition("\t")
        ver = bare(tag)
        day = day.strip()
        if version_key(ver) and re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            out[ver] = day
    return out


def build_feed(
    root: Path,
    current_version: str | None = None,
    *,
    past_major_limit: int = 4,
    repo: str = DEFAULT_REPO,
) -> dict:
    """Build the offline What's new feed from the install's own ``docs/releases/``."""
    notes_dir = Path(root) / DIRECTORY
    cur_bare = bare(current_version) if current_version else None
    cur_vk = version_key(cur_bare)

    candidates: list[tuple[tuple[int, int, int], str, Path]] = []
    if notes_dir.is_dir():
        for path in notes_dir.glob("*.md"):
            ver = bare(path.stem)
            vk = version_key(ver)
            if not vk:
                continue
            if cur_vk and vk > cur_vk:
                continue
            candidates.append((vk, ver, path))
    candidates.sort(key=lambda row: row[0], reverse=True)

    dates = tag_dates(Path(root)) if candidates else {}
    releases: list[dict] = []
    past_added = 0

    for idx, (_vk, ver, path) in enumerate(candidates):
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        parsed = parse_notes(raw)
        if idx == 0:
            releases.append({
                "version": ver,
                "date": dates.get(ver),
                "latest": True,
                "url": release_url(ver, repo),
                "major": parsed["major"],
                "small": parsed["small"],
            })
        else:
            if not parsed["major"]:
                continue
            releases.append({
                "version": ver,
                "date": dates.get(ver),
                "latest": False,
                "url": release_url(ver, repo),
                "major": parsed["major"],
                "small": [],
            })
            past_added += 1
            if past_added >= past_major_limit:
                break

    return {
        "current_version": cur_bare if cur_vk else (releases[0]["version"] if releases else None),
        "releases": releases,
        "all_url": all_releases_url(repo),
    }


def requirement(repo: Path, commit: str, version: str) -> str | None:
    """A tag refusal message, or None when the commit carries agent notes."""
    path = f"{DIRECTORY}/{version}.md"
    notes = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{path}"],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    if notes.returncode or not for_agent(notes.stdout):
        return f"add {path} with a nonempty '{AGENT_HEADING}' section (CONTRIBUTING.md)"
    return None
