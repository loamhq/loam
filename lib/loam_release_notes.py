"""The release note section shared by the taggers, update delivery, and What's new."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

DIRECTORY = "docs/releases"
IMAGES_SUBDIR = "images"
AGENT_HEADING = "## For your agent"
APP_HEADING = "## In the app"
DEFAULT_REPO = "loamhq/loam"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_TAG_LINE_RE = re.compile(
    r"^\*\*(Major|Small|Behind the scenes)(?:\s*[·•]\s*([^*]+?))?\.?\*\*(?:\.)?\s*(.*)$",
    re.I,
)
_IMAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:png|webp|jpe?g)$", re.I)
_SHOW_ME_RE = re.compile(r"^(?:settings:[a-z0-9-]+|chat:new|files(?::(?:vault|spaces|loam))?|apps|market)$")
_FIELD_RE = re.compile(r"^-\s+\*\*([A-Za-z ]+):?\*\*:?\s*(.+)$")
_COMMENT_FIELD_RE = re.compile(r"^<!--\s*([A-Za-z ]+?):\s*(.+?)\s*-->$")
_APP_ONLY_KEYS = frozenset({"image", "show me", "ask"})
_SMALL_TITLE_RE = re.compile(r"^\*\*([^*]+?)\*\*\s*(?:[—–-]\s*|\.\s*)(.*)$")
_IMAGE_TYPES = {
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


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


def _section(text: str, heading_title: str, *, strip_comments: bool = True) -> str:
    """Read one level-two section up to the next level-two heading."""
    sections = re.split(r"^##[ \t]+", text, flags=re.M)
    for section in sections[1:]:
        heading, _, body = section.partition("\n")
        if f"## {heading.strip()}" == heading_title:
            if strip_comments:
                body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
            return body.strip()
    return ""


def for_agent(text: str) -> str:
    """Read the agent section up to the next level-two heading."""
    return _section(text, AGENT_HEADING)


def for_app(text: str) -> str:
    """Read the app-facing release notes section up to the next level-two heading."""
    return _section(text, APP_HEADING)


def resolve_image(root: Path, filename: str) -> tuple[Path, str] | None:
    """Safely resolve a bundled release screenshot under ``docs/releases/images/``."""
    name = str(filename or "").strip()
    if not _IMAGE_NAME_RE.match(name):
        return None
    base = (Path(root) / DIRECTORY / IMAGES_SUBDIR).resolve()
    target = (base / name).resolve()
    if target.parent != base or not target.is_file():
        return None
    ctype = _IMAGE_TYPES.get(target.suffix.lower())
    return (target, ctype) if ctype else None


def public_release_body(text: str) -> str:
    """Return release notes suitable for public GitHub pages.

    Removes app-only metadata lines (``Image``, ``Show me``, ``Ask`` — whether
    written as bullets or HTML comments) from ``## In the app`` so GitHub does
    not render raw deep-link codes or filenames while Settings › What's new
    keeps reading them from ``docs/releases/<version>.md``.
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_app = False
    removed = False
    for line in lines:
        stripped = line.strip()
        if re.match(r"^##[ \t]+", line):
            in_app = f"## {line[2:].strip()}" == APP_HEADING
            out.append(line)
            continue
        if in_app:
            field = _FIELD_RE.match(stripped) or _COMMENT_FIELD_RE.match(stripped)
            if field and field.group(1).strip().lower() in _APP_ONLY_KEYS:
                removed = True
                continue
        out.append(line)
    if not removed:
        return text
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(out))
    if text.endswith("\n"):
        cleaned = cleaned.rstrip("\n") + "\n"
    return cleaned


def parse_app_notes(text: str, *, images_dir: Path | None = None) -> dict[str, list[dict]] | None:
    """Parse ``## In the app`` into concise Major and Small items for Settings › What's new."""
    body = _section(text, APP_HEADING, strip_comments=False)
    if not body:
        return None

    major: list[dict] = []
    small: list[dict] = []

    sub_parts = re.split(r"^###[ \t]+", body, flags=re.M)
    for part in sub_parts[1:]:
        sub_head, _, sub_body = part.partition("\n")
        kind = sub_head.strip().lower()
        if kind == "major":
            item_parts = re.split(r"^####[ \t]+", sub_body, flags=re.M)
            for item_raw in item_parts[1:]:
                title_line, _, rest = item_raw.partition("\n")
                title = title_line.strip()
                if not title:
                    continue
                summary_lines: list[str] = []
                where: str | None = None
                image: str | None = None
                show_me: str | None = None
                ask: str | None = None
                kept_lines: list[str] = []
                for raw_line in rest.splitlines():
                    cm = _COMMENT_FIELD_RE.match(raw_line.strip())
                    if cm:
                        ckey = cm.group(1).strip().lower()
                        cval = cm.group(2).strip()
                        if ckey in _APP_ONLY_KEYS:
                            if ckey == "image" and _IMAGE_NAME_RE.match(cval):
                                if images_dir is None or (images_dir / cval).is_file():
                                    image = cval
                            elif ckey == "show me" and _SHOW_ME_RE.match(cval):
                                show_me = cval
                            elif ckey == "ask" and cval:
                                ask = cval
                            continue
                    kept_lines.append(raw_line)
                cleaned_rest = re.sub(r"<!--.*?-->", "", "\n".join(kept_lines), flags=re.S)
                for raw_line in cleaned_rest.splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    field = _FIELD_RE.match(line)
                    if field:
                        key = field.group(1).strip().lower()
                        val = field.group(2).strip()
                        if key == "where" and val:
                            where = val
                        elif key == "image" and _IMAGE_NAME_RE.match(val):
                            if images_dir is None or (images_dir / val).is_file():
                                image = val
                        elif key == "show me" and _SHOW_ME_RE.match(val):
                            show_me = val
                        elif key == "ask" and val:
                            ask = val
                    elif not line.startswith("- "):
                        summary_lines.append(line)
                major.append({
                    "title": title,
                    "summary": " ".join(summary_lines).strip() or None,
                    "where": where,
                    "image": image,
                    "show_me": show_me,
                    "ask": ask,
                })
        elif kind == "small":
            sub_body = re.sub(r"<!--.*?-->", "", sub_body, flags=re.S)
            cur: str | None = None
            bullets: list[str] = []
            for raw_line in sub_body.splitlines():
                if re.match(r"^-\s+", raw_line):
                    if cur is not None:
                        bullets.append(cur)
                    cur = re.sub(r"^-\s+", "", raw_line).strip()
                elif not raw_line.strip():
                    if cur is not None:
                        bullets.append(cur)
                        cur = None
                elif cur is not None and not raw_line.lstrip().startswith("#"):
                    cur = f"{cur} {raw_line.strip()}"
            if cur is not None:
                bullets.append(cur)
            for bullet in bullets:
                m = _SMALL_TITLE_RE.match(bullet)
                if m:
                    small.append({
                        "title": m.group(1).strip().rstrip("."),
                        "summary": m.group(2).strip() or None,
                    })
                elif bullet.strip():
                    small.append({"title": None, "summary": bullet.strip()})

    if not major and not small:
        return None
    return {"major": major, "small": small}


def _fallback_title(text: str) -> str:
    """Extract a short title-only line when a release lacks ``## In the app``."""
    raw = str(text or "").strip()
    lead = re.match(r"^\*\*([^*]+?)\*\*(?:\s|$)", raw)
    if lead:
        title = lead.group(1).strip().rstrip(".")
        if len(title) >= 12:
            return title
    plain = re.sub(r"\*\*([^*]+?)\*\*", r"\1", raw)
    plain = re.sub(r"`([^`]+?)`", r"\1", plain)
    plain = re.sub(r"\[([^\]]+?)\]\([^)]+\)", r"\1", plain)
    first_sentence = re.split(r"(?<=[.!?])\s+", plain, maxsplit=1)[0].strip().rstrip(".")
    if len(first_sentence) <= 96:
        return first_sentence
    cut = first_sentence[:93].rsplit(" ", 1)[0].rstrip(",;:—–-")
    return f"{cut}…"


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
    images_dir = notes_dir / IMAGES_SUBDIR
    releases: list[dict] = []
    past_added = 0

    for idx, (_vk, ver, path) in enumerate(candidates):
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        app_parsed = parse_app_notes(raw, images_dir=images_dir)
        if app_parsed is not None:
            has_app_notes = True
            major_items = app_parsed["major"]
            small_items = app_parsed["small"]
        else:
            has_app_notes = False
            agent_parsed = parse_notes(raw)
            major_items = [
                {
                    "title": _fallback_title(item["text"]),
                    "summary": None,
                    "where": None,
                    "image": None,
                    "show_me": None,
                    "ask": None,
                    "audience": item["audience"],
                }
                for item in agent_parsed["major"]
            ]
            small_items = [
                {
                    "title": _fallback_title(item["text"]),
                    "summary": None,
                    "audience": item["audience"],
                }
                for item in agent_parsed["small"]
            ]
        if idx == 0:
            releases.append({
                "version": ver,
                "date": dates.get(ver),
                "latest": True,
                "has_app_notes": has_app_notes,
                "url": release_url(ver, repo),
                "major": major_items,
                "small": small_items,
            })
        else:
            if not major_items:
                continue
            releases.append({
                "version": ver,
                "date": dates.get(ver),
                "latest": False,
                "has_app_notes": has_app_notes,
                "url": release_url(ver, repo),
                "major": major_items,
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
    """A tag refusal message, or None when the commit carries agent and app notes."""
    path = f"{DIRECTORY}/{version}.md"
    notes = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{path}"],
        capture_output=True, text=True, errors="replace", timeout=30,
    )
    if notes.returncode or not for_agent(notes.stdout):
        return f"add {path} with a nonempty '{AGENT_HEADING}' section (docs/maintainers.md)"
    if not parse_app_notes(notes.stdout):
        return f"add a nonempty '{APP_HEADING}' section to {path} (docs/maintainers.md)"
    return None
