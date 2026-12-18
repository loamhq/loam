"""The marketplace: one list of plugins, read from a URL, installed by link.

Added 2026-11-17. Decided 2026-11-13: one public GitHub repository holds a
list file; builders host their own work and ask by pull request to be listed;
Settings › Market (Settings › Plugins until 2026-11-18) reads the list and
installs from it through the same two calls as any link
(lib/loam_plugins.install); installing from any link still works.

**The list** is ``list.json`` at ``marketplace.list`` in loam.toml (default
``DEFAULT_LIST``; an empty string turns the section off). Its format, and the
repository it comes from, are in docs/plugins.md, "The marketplace";
``docs/marketplace/`` in this repository is that repository's content.

**Reading it** never errors at the page. A list that is not there (404: not
published yet) or that lists nothing is ``state: "empty"``; one that cannot
be reached or read is ``state: "unreachable"`` with a sentence; an entry that
breaks a rule is left out and counted in ``skipped`` with its reason, and the
rest are drawn. The answer is kept for ``TTL`` seconds in the process that
asked (the broker), so opening Settings does not fetch every time.

**Sharing by link** (``share``): the plugin's files pushed from the owner's
plugins folder to the root of a repository on their connected GitHub (one
plugin per repository, created when missing: private by default, or public
only on the owner's explicit yes), at the tag of its version; the answer is
the link to install it by.

**Asking to be listed** (``listing_request``): the entry for a plugin at a
tagged link, read from the plugin itself (the first, writing-nothing call of
an install), and a link to GitHub in the marketplace repository: the new-file
page with ``listings/<id>.json`` filled in for a brand-new plugin, or the edit
page for ``listings/<id>.json`` when updating an existing listing (preserving
its existing cover, creator links and optional metadata). The owner opens it
signed in to their own account and proposes the change as a pull request.
Nothing is sent from the box.

**A listing's own page** (``details``, 2026-11-18, Settings › Market): what
the plugin at the listing's link says of itself, read the way an install's
first call reads it (fetched at its tag, PLUGIN.md read, nothing written):
its declaration in full, its version, author and guide, its README, and for
a theme its token CSS and options, so the Market can draw its swatch and let
the owner try it before getting it. Its icon, its cover (the listing's
``cover``, else a theme's own ``image``), the README's pictures and its
theme.css are kept in this process for ``file``. Kept ``DETAILS_TTL`` seconds per link: a listing names a tag, so
what it holds does not change under a reader.

**Optional fields** (2026-11-18): ``featured: true`` makes a listing the
Market's lead story; ``cover`` and ``cover_dark`` are its pictures (in the
plugin's folder, or an https address; ``image`` is ``cover``'s older name);
``readme`` names the README in the folder (README.md when absent); and
``author`` may carry the creator's links. See "The creator, the cover and the
README" below.

**Finding things, for an agent** (``search``, 2026-11-18): the listings
that answer plain words, ranked by the Market page's own search (run in
Node from app/public/market.js, so there is one matching rule), each with
the line that shows its card in a reply (``card_line``).

The tests are tests/test_marketplace.py.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import loam_config as lc
import loam_install

DEFAULT_REPO = "loamhq/marketplace"
DEFAULT_LIST = f"https://raw.githubusercontent.com/{DEFAULT_REPO}/main/list.json"
DEFAULT_SUBMIT = f"https://{loam_install.BASE_DOMAIN}/market/api/submit"
TTL = 600
DETAILS_TTL = 3600
TIMEOUT = 8
SUBMIT_TIMEOUT = 20
STATUS_WAIT_DEFAULT = 180
STATUS_POLL_DEFAULT = 5
MAX_BYTES = 1 << 20
FORMAT = 1

ID = re.compile(r"^[a-z][a-z0-9-]*$")
KINDS = ("theme", "extension", "app", "agent", "skill")
LIMITS = {"name": 60, "author": 60, "description": 200}

_cache: dict = {}
_lock = threading.Lock()
# A listing's details, by link: {"at", "body", "files": {name: (bytes, type)}}.
_details: dict = {}
_details_locks: dict[str, threading.Lock] = {}
ICON_MAX = 512 * 1024
IMAGE_MAX = 3 * 1024 * 1024
THEME_MAX = 128 * 1024
# A listing's screenshots (2026-11-19, `screenshots` in PLUGIN.md): each
# picture at most IMAGE_MAX, all of them together at most SHOTS_TOTAL.
SHOTS_TOTAL = 16 * 1024 * 1024
# A listed theme's display faces, so its preview wears them before install:
# its fonts.css and the .woff2/.woff files beside it, each at most FONT_MAX.
FONT_MAX = 400 * 1024
FONTS_MAX = 8
FONT_NAME = re.compile(r"^[A-Za-z0-9_-]+\.(?:woff2|woff)$")
GUIDE_MAX = 8000


def list_url() -> str:
    value = lc.get("marketplace.list")
    return DEFAULT_LIST if value is None else str(value).strip()


def repo() -> str:
    value = str(lc.get("marketplace.repo") or DEFAULT_REPO)
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", value):
        raise ValueError(f"marketplace.repo {value!r} is not owner/name")
    return value


def submit_url() -> str:
    """Direct Market submission endpoint (``marketplace.submit`` in loam.toml;
    defaults to ``DEFAULT_SUBMIT``; empty string disables direct submit)."""
    value = lc.get("marketplace.submit")
    return DEFAULT_SUBMIT if value is None else str(value).strip()


def status_url() -> str:
    """Market submission status endpoint (``marketplace.status`` in loam.toml,
    or the sibling ``/status`` of ``marketplace.submit``)."""
    value = lc.get("marketplace.status")
    if value is not None:
        return str(value).strip()
    sub = submit_url()
    if not sub:
        return ""
    return urllib.parse.urljoin(sub.rstrip("/"), "status")


# ---------------------------------------------------------------------------
# The format
# ---------------------------------------------------------------------------

def check_entry(entry) -> tuple[dict | None, str | None]:
    """One listing, made safe to draw, or the reason it is left out."""
    import loam_plugins  # noqa: PLC0415
    if not isinstance(entry, dict):
        return None, "an entry is an object"
    pid = entry.get("id")
    if not isinstance(pid, str) or not ID.match(pid):
        return None, f"`id` {pid!r} is not a plugin id (lower case, digits, dashes)"
    out = {"id": pid}
    for field, required in (("name", True), ("author", True), ("description", False)):
        value = author_name(entry) if field == "author" else entry.get(field)
        if value is None and not required:
            continue
        if not isinstance(value, str) or not value.strip():
            return None, f"{pid}: `{field}` is a line of text"
        value = " ".join(value.split())
        if len(value) > LIMITS[field]:
            return None, f"{pid}: `{field}` is longer than {LIMITS[field]} characters"
        out[field] = value
    kind = entry.get("kind")
    kind = [kind] if isinstance(kind, str) else kind
    if not isinstance(kind, list) or not kind or any(k not in KINDS for k in kind):
        return None, f"{pid}: `kind` is one or more of {', '.join(KINDS)}"
    out["kind"] = list(dict.fromkeys(kind))
    link = entry.get("link")
    if not isinstance(link, str):
        return None, f"{pid}: `link` is the plugin's GitHub link at a tag or a commit"
    try:
        src = loam_plugins.parse_source({"url": link})
    except loam_plugins.PluginError as exc:
        return None, f"{pid}: {exc.message}"
    if not src["ref"]:
        # A listing is pinned: its readers see what its link names, always.
        return None, f"{pid}: `link` is the plugin's GitHub link at a tag or a commit"
    out.update(link=link.strip(), repo=src["repo"], ref=src["ref"], path=src["path"])
    home = entry.get("homepage")
    if isinstance(home, str) and home.startswith("https://") and len(home) < 300:
        out["homepage"] = home
    if isinstance(entry.get("version"), str) and loam_plugins.VERSION.match(entry["version"]):
        out["version"] = entry["version"]
    # The Market's lead story and its cover (2026-11-18): optional; a value
    # that is not one is left out, never the listing.
    if entry.get("featured") is True:
        out["featured"] = True
    # The creator (2026-11-18): a name, and the links they choose to show.
    out["creator"] = creator_of(entry, out["author"])
    # The cover (2026-11-18): `cover` and `cover_dark`, a picture in the
    # plugin's folder at its tag or an https address; `image` is the older
    # name for `cover`, still read.
    for field, source in (("cover", entry.get("cover", entry.get("image"))),
                          ("cover_dark", entry.get("cover_dark"))):
        value = cover_value(source)
        if value:
            out[field] = value
            out[f"{field}_url"] = public_url(out, value)
    readme = entry.get("readme")
    if isinstance(readme, str) and is_readme_path(readme):
        out["readme"] = readme
    review = review_of(entry.get("review"))
    if review:
        out["review"] = review
        # The commit the reviewer read is the one this listing delivers: the
        # page reads and installs it by commit, so a tag moved after the
        # review changes nothing here.
        folder = review.get("folder", out["path"])
        out["pinned_link"] = (f"https://github.com/{out['repo']}/tree/{review['commit']}"
                              + (f"/{folder}" if folder else ""))
        out["pin"] = {"ref": review["commit"], "path": folder}
        import loam_market_asset
        asset = loam_market_asset.descriptor(entry.get("asset"), out["repo"], pid)
        if asset:
            out["asset"] = asset
    return out, None


# ---------------------------------------------------------------------------
# Loam's note (2026-11-19)
# ---------------------------------------------------------------------------
#
# The owner, 2026-11-19: a plugin that comes onto the Market is reviewed
# first, new listings and updates alike, and its page carries a section from
# Loam on "where it touches, what are the different things that it might
# change, what are some of the things that are in the code that might be
# interesting to the user". The marketplace's reviewer writes it beside each
# listing (``notes/<id>.json``) and its build.py copies it into list.json as
# the listing's ``review``: the commit it read, the version, the date and the
# note. It is Loam's words, never the maker's, so it comes only from there;
# a listing file that carries its own is refused by the marketplace's rules.
# Every field is optional and bounded here; a value that is not one is left
# out, never the listing.

NOTE_LISTS = ("touches", "may_change", "worth_knowing", "differences", "changed")
NOTE_ITEMS, NOTE_ITEM_MAX, NOTE_SUMMARY_MAX = 8, 400, 600
SHA = re.compile(r"^[0-9a-f]{40}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
FOLDER = re.compile(r"^(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$")


def _line(value, limit: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def review_of(raw) -> dict | None:
    """A listing's ``review`` made safe to draw, or None: a whole commit and
    a note with a summary, at least."""
    if not isinstance(raw, dict) or not isinstance(raw.get("commit"), str) \
            or not SHA.match(raw["commit"]):
        return None
    note = raw.get("note") if isinstance(raw.get("note"), dict) else {}
    summary = _line(note.get("summary"), NOTE_SUMMARY_MAX)
    if not summary:
        return None
    out_note: dict = {"summary": summary}
    for field in NOTE_LISTS:
        items = note.get(field)
        if isinstance(items, list):
            lines = [x for x in (_line(i, NOTE_ITEM_MAX) for i in items) if x][:NOTE_ITEMS]
            if lines:
                out_note[field] = lines
    since = _line(note.get("since"), 40)
    if since and "changed" in out_note:
        out_note["since"] = since
    out = {"commit": raw["commit"], "note": out_note}
    version = raw.get("version")
    if isinstance(version, str) and len(version) <= 40 and re.match(r"^\d+\.\d+\.\d+", version):
        out["version"] = version
    at = raw.get("reviewed_at")
    if isinstance(at, str) and DATE.match(at):
        out["reviewed_at"] = at[:10]
    folder = raw.get("folder")
    if isinstance(folder, str) and (folder == "" or (FOLDER.match(folder) and ".." not in folder.split("/"))):
        out["folder"] = folder
    return out


# ---------------------------------------------------------------------------
# The creator, the cover and the README (2026-11-18)
# ---------------------------------------------------------------------------
#
# The owner, 2026-11-18: "Plugins should be able to have their repo readme
# displayed on their page and be able to have a beautiful cover photo with
# it. They should also have the creator ... The creator should also be able
# to attach their personal links, like social media, patreon, personal
# website, etc. optionally."
#
# **A listing's `author`** is a name, or ``{"name", "links": [{"label",
# "url"}]}``. The marketplace's build.py writes list.json with ``author`` as
# the name alone and the whole as ``creator``, so a Loam from before this
# reads the name and every listing stays on its list; this one reads
# ``creator`` first. Each link's kind (GitHub, Patreon, email, ...) is read
# from its address here, once, so the page and an agent's tool agree.

LINKS_MAX = 8
LABEL_MAX = 40
URL_MAX = 300

# A link's kind, by its host (or a host under it). Order matters only where
# hosts could overlap; none do.
LINK_HOSTS = (
    ("github", ("github.com",)),
    ("gitlab", ("gitlab.com",)),
    ("codeberg", ("codeberg.org",)),
    ("x", ("x.com", "twitter.com")),
    ("bluesky", ("bsky.app", "bsky.social")),
    ("instagram", ("instagram.com",)),
    ("threads", ("threads.net", "threads.com")),
    ("youtube", ("youtube.com", "youtu.be")),
    ("tiktok", ("tiktok.com",)),
    ("twitch", ("twitch.tv",)),
    ("linkedin", ("linkedin.com",)),
    ("patreon", ("patreon.com",)),
    ("kofi", ("ko-fi.com",)),
    ("buymeacoffee", ("buymeacoffee.com",)),
    ("substack", ("substack.com",)),
    ("discord", ("discord.gg", "discord.com")),
    ("mastodon", ("mastodon.social", "mastodon.online", "mastodon.world", "mstdn.social",
                  "mas.to", "fosstodon.org", "hachyderm.io", "infosec.exchange",
                  "techhub.social", "universeodon.com", "social.coop", "mastodon.art",
                  "kolektiva.social", "toot.community", "indieweb.social")),
)
LINK_LABEL = {
    "github": "GitHub", "gitlab": "GitLab", "codeberg": "Codeberg", "x": "X",
    "bluesky": "Bluesky", "instagram": "Instagram", "threads": "Threads", "youtube": "YouTube",
    "tiktok": "TikTok", "twitch": "Twitch", "linkedin": "LinkedIn", "patreon": "Patreon",
    "kofi": "Ko-fi", "buymeacoffee": "Buy Me a Coffee", "substack": "Substack",
    "discord": "Discord", "mastodon": "Mastodon", "email": "Email", "website": "Website",
}
LINK_KINDS = tuple(LINK_LABEL)
# Any other host whose path is just /@name is a Mastodon (or another
# fediverse) profile: the form every instance uses.
FEDIVERSE_PATH = re.compile(r"^/@[A-Za-z0-9_.]+(?:@[A-Za-z0-9.-]+)?/?$")


def link_kind(url: str) -> str:
    """The kind of a creator's link, read from its address."""
    if url.lower().startswith("mailto:"):
        return "email"
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    for kind, hosts in LINK_HOSTS:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return kind
    if FEDIVERSE_PATH.match(parts.path or ""):
        return "mastodon"
    return "website"


def check_link(raw) -> dict | None:
    """One ``{label, url}`` made safe to draw, with its kind, or None."""
    if isinstance(raw, str):
        raw = {"url": raw}
    if not isinstance(raw, dict):
        return None
    url = raw.get("url")
    if not isinstance(url, str):
        return None
    url = url.strip()
    if len(url) > URL_MAX or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    if url.lower().startswith("mailto:"):
        if not re.match(r"^mailto:[^@/?#]+@[^@/?#]+\.[^@/?#]+$", url, re.I):
            return None
    elif not url.startswith("https://") or not urllib.parse.urlsplit(url).hostname:
        return None
    kind = link_kind(url)
    label = raw.get("label")
    label = " ".join(label.split()) if isinstance(label, str) else ""
    if not label:
        label = LINK_LABEL[kind] if kind != "website" else (
            (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.") or "Website")
    return {"label": label[:LABEL_MAX], "url": url, "kind": kind}


def creator_of(entry: dict, name: str) -> dict:
    """``{"name", "links"}``: the listing's ``creator`` (as build.py writes
    it), else an ``author`` object, else the name alone. A link that is not
    one is left out, never the listing."""
    source = entry.get("creator") if isinstance(entry.get("creator"), dict) else entry.get("author")
    raw = source.get("links") if isinstance(source, dict) else None
    links, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        link = check_link(item)
        if link and link["url"] not in seen and len(links) < LINKS_MAX:
            seen.add(link["url"])
            links.append(link)
    return {"name": name, "links": links}


def author_name(entry: dict):
    """The name a listing gives its maker, whichever form it is in."""
    for field in ("creator", "author"):
        value = entry.get(field)
        if isinstance(value, dict):
            value = value.get("name")
        if isinstance(value, str) and value.strip():
            return value
    return entry.get("author")


def cover_value(value) -> str | None:
    """A cover as a listing may name it: a picture in the plugin's folder,
    or an https address of one."""
    import loam_plugins  # noqa: PLC0415
    if not isinstance(value, str) or not value.strip() or len(value) > URL_MAX:
        return None
    value = value.strip()
    if value.startswith("https://"):
        parts = urllib.parse.urlsplit(value)
        return value if parts.hostname and not any(c.isspace() for c in value) else None
    return value if loam_plugins.IMAGE.match(value) else None


def is_url(value: str) -> bool:
    return value.startswith("https://")


def public_url(entry: dict, value: str) -> str:
    """Where anyone can see a cover: its address, or the file in the
    plugin's folder at the listing's tag, on GitHub."""
    if is_url(value):
        return value
    folder = "/".join(p for p in (entry["path"], value) if p)
    return f"https://raw.githubusercontent.com/{entry['repo']}/{entry['ref']}/{folder}"


README_PATH = re.compile(r"^(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:md|markdown)$",
                         re.I)


def is_readme_path(value: str) -> bool:
    return (len(value) < 200 and bool(README_PATH.match(value))
            and ".." not in value.split("/"))


def parse(text: str) -> tuple[list[dict], list[str]]:
    """``list.json``'s text into its entries, sorted by name, and the
    reasons for any left out. A list that is not one raises ValueError."""
    return catalog_entries(catalog_data(text))


def catalog_data(text):
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ValueError(f"the list is not JSON ({exc})") from None


def catalog_entries(data) -> tuple[list[dict], list[str]]:
    if not isinstance(data, dict) or not isinstance(data.get("plugins", []), list):
        raise ValueError('the list is an object with a "plugins" array')
    if data.get("version", FORMAT) != FORMAT:
        raise ValueError(f"the list is format {data.get('version')!r}; this Loam reads "
                         f"format {FORMAT}")
    entries, skipped, seen = [], [], set()
    for raw in data.get("plugins", []):
        entry, why = check_entry(raw)
        if why:
            skipped.append(why)
        elif entry["id"] in seen:
            skipped.append(f"{entry['id']}: listed twice")
        else:
            seen.add(entry["id"])
            entries.append(entry)
    entries.sort(key=lambda e: (e["name"].lower(), e["id"]))
    return entries, skipped


# ---------------------------------------------------------------------------
# Reading it
# ---------------------------------------------------------------------------

def fetch(url: str) -> tuple[str, str | None]:
    """``(state, text)``: ``listed`` with the text, ``empty`` when there is
    no list there yet, or ``unreachable`` with the reason as the text."""
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost", "file://")):
        return "unreachable", "the marketplace's address is not an https link"
    import http.client
    req = urllib.request.Request(url, headers={"User-Agent": "loam-marketplace",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 -- checked above
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "empty", None
        return "unreachable", f"the list's host answered {exc.code}"
    except FileNotFoundError:
        return "empty", None
    except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        return "unreachable", f"the list could not be fetched ({reason})"
    if len(raw) > MAX_BYTES:
        return "unreachable", "the list is larger than 1 MiB"
    return "listed", raw.decode("utf-8", errors="replace")


def read(url: str | None = None, refresh: bool = False) -> dict:
    """The list as the page draws it, before it is matched to what is
    installed. Cached for ``TTL`` seconds per URL."""
    url = list_url() if url is None else url
    if not url:
        return {"url": None, "state": "off", "plugins": [], "skipped": [],
                "checked_at": None, "message": None}
    with _lock:
        hit = _cache.get(url)
        if hit and not refresh and time.time() - hit["_at"] < TTL:
            return {k: v for k, v in hit.items() if k != "_at"}
    state, text = fetch(url)
    out = {"url": url, "state": state, "plugins": [], "skipped": [], "message": None,
           "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if state == "listed":
        try:
            catalog = catalog_data(text or "")
            out["plugins"], out["skipped"] = catalog_entries(catalog)
            if out["plugins"] and catalog.get("stats") == "stats.json":
                totals = {e["id"]: e["downloads"] for e in (hit or {}).get("plugins", [])
                          if "downloads" in e}
                for pid, count in downloads(url).items():
                    totals[pid] = max(totals.get(pid, 0), count)
                for entry in out["plugins"]:
                    if entry["id"] in totals:
                        entry["downloads"] = totals[entry["id"]]
            if not out["plugins"]:
                out["state"] = "empty"
        except ValueError as exc:
            out.update(state="unreachable", message=str(exc))
    elif state == "unreachable":
        out["message"] = text
    with _lock:
        _cache[url] = {**out, "_at": time.time()}
    return out


def asset_for(src):
    """Resolve transport only from the configured catalog at the exact reviewed pin."""
    try:
        entries = read()["plugins"]
    except (OSError, ValueError):
        return None
    for entry in entries:
        if (entry.get("asset") and entry["repo"] == src["repo"]
                and entry.get("pin") == {"ref": src["ref"], "path": src["path"]}):
            return entry["asset"]
    return None


def downloads(url):
    """Read the optional sibling stats file on the catalog's own host."""
    from urllib.parse import urljoin
    state, raw = fetch(urljoin(url, "stats.json"))
    if state == "listed":
        try:
            return download_totals(json.loads(raw))
        except ValueError:
            pass
    return {}


def download_totals(data):
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("plugins"), dict):
        return {}
    return {pid: r["downloads"] for pid, r in data["plugins"].items()
            if isinstance(r, dict) and type(r.get("downloads")) is int
            and 0 <= r["downloads"] <= 2**53 - 1}


def listing(refresh: bool = False) -> dict:
    """``GET /v1/marketplace``: the list, each entry marked with whether a
    plugin of its id is installed here and at which version."""
    out = read(refresh=refresh)
    if refresh:
        with _lock:
            _details.clear()
    try:
        import loam_plugins  # noqa: PLC0415
        rows = [r for r in loam_plugins.listing().get("plugins", []) if r.get("effective")]
    except Exception:  # noqa: BLE001 -- the list is still worth drawing
        rows = []
    by_id = {r["id"]: r for r in rows if r.get("id")}
    plugins = []
    for entry in out["plugins"]:
        row = by_id.get(entry["id"])
        src = (row or {}).get("source") or {}
        plugins.append({**entry, "installed": bool(row),
                        "installed_version": (row or {}).get("version"),
                        "installed_from": src.get("repo") if src.get("kind") == "link"
                        else src.get("kind")})
    return {**out, "plugins": plugins, "repo": repo()}


# ---------------------------------------------------------------------------
# A listing's own page
# ---------------------------------------------------------------------------

class NotListed(LookupError):
    pass


def _entry(pid: str) -> dict:
    if not isinstance(pid, str) or not ID.match(pid):
        raise NotListed(f"{pid!r} is not a plugin id")
    for entry in listing().get("plugins", []):
        if entry["id"] == pid:
            return entry
    raise NotListed(f"the marketplace lists no {pid!r}")


def _picture(folder: Path, rel, pattern, limit: int):
    """A picture inside the plugin's folder, as (bytes, type), or None."""
    import loam_plugins  # noqa: PLC0415
    if not isinstance(rel, str) or not pattern.match(rel):
        return None
    path = (folder / rel)
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return None
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        return None
    ctype = loam_plugins.TYPES.get(path.suffix.lower())
    return (path.read_bytes(), ctype) if ctype and ctype.startswith("image/") else None


def sniff_image(data: bytes) -> str | None:
    """A picture's type from its first bytes, never from what a host says."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    return None


def remote_allowed(url: str) -> bool:
    """Whether a cover's address may be fetched: https, to a host whose
    every address is on the public internet (never this box or its LAN)."""
    import ipaddress  # noqa: PLC0415
    import socket  # noqa: PLC0415
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            return False
    return bool(infos)


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: PLR0913
        if not remote_allowed(newurl):
            raise urllib.error.URLError("a redirect to an address not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _remote_image(url: str):
    """A cover at an https address, as (bytes, type), or None. Fetched by
    the broker so the page never asks another host (and never tells it who
    is looking)."""
    if not remote_allowed(url):
        return None
    opener = urllib.request.build_opener(_CheckedRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "loam-marketplace"})
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            data = resp.read(IMAGE_MAX + 1)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return None
    ctype = sniff_image(data)
    return (data, ctype) if ctype and len(data) <= IMAGE_MAX else None


def _cover(folder: Path, value: str):
    import loam_plugins  # noqa: PLC0415
    if is_url(value):
        return _remote_image(value)
    return _picture(folder, value, loam_plugins.IMAGE, IMAGE_MAX)


# The README (2026-11-18). The plugin folder's README.md at the listed tag,
# or the file the listing's `readme` names in that folder. What the page is
# handed is Markdown with no HTML in it: comments and tags are taken out
# (an <img> or <a> becomes its Markdown form first, so a README written for
# GitHub keeps its pictures and links), relative links point at the file on
# GitHub at the tag, and a picture in the folder is kept for the page to
# load from here. The page's renderer (app/public/markdown.js) builds
# nodes, never markup, and follows only http, https and mailto.
README_MAX = 100_000
README_IMAGES = 16
README_IMAGES_TOTAL = 12 * 1024 * 1024
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
MD_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*<?([^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)>?"
                     r"((?:\s+(?:\"[^\"]*\"|'[^']*'))?)\s*\)")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
HTML_IMG = re.compile(r"<img\b([^>]*)/?>", re.I)
HTML_A = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.I | re.S)
HTML_BR = re.compile(r"<br\s*/?>", re.I)
HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
ATTR = re.compile(r"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")


def _attrs(text: str) -> dict:
    return {m.group(1).lower(): next(g for g in m.groups()[1:] if g is not None)
            for m in ATTR.finditer(text)}


def _resolve(folder_path: str, dest: str) -> str | None:
    """A relative destination in the README as a path from the repository's
    root, or None when it climbs out of the repository."""
    import posixpath  # noqa: PLC0415
    dest = urllib.parse.unquote(dest.split("#", 1)[0].split("?", 1)[0])
    base = "" if dest.startswith("/") else folder_path
    joined = posixpath.normpath(posixpath.join("/", base, dest.lstrip("/")))
    return joined.lstrip("/") if joined != "/" else ""


# What a README says that the listing's page already shows above it
# (2026-11-19): its pictures of the plugin at work, between
# `<!-- loam:gallery -->` and `<!-- /loam:gallery -->` (the gallery, or a
# theme's live preview), and its one-line promise, between `<!-- loam:hero -->`
# and `<!-- /loam:hero -->` (the listing's description). The page is handed
# the README without them; GitHub, and a Loam before this one, show them.
GALLERY_BLOCK = re.compile(r"<!--\s*loam:(gallery|hero)\s*-->.*?<!--\s*/loam:\1\s*-->", re.S)


def readme_markdown(text: str, entry: dict) -> tuple[str, list[str]]:
    """The README as the page is handed it, and the folder's pictures it
    shows (paths inside the plugin's folder), in order."""
    text = GALLERY_BLOCK.sub("", text)
    import html  # noqa: PLC0415
    import loam_plugins  # noqa: PLC0415
    repo_, ref, folder_path = entry["repo"], entry["ref"], entry.get("path") or ""
    blob = f"https://github.com/{repo_}/blob/{ref}/"
    raw = f"https://raw.githubusercontent.com/{repo_}/{ref}/"
    pictures: list[str] = []

    def html_to_md(chunk: str) -> str:
        chunk = HTML_COMMENT.sub("", chunk)

        def img(m):
            a = _attrs(m.group(1))
            return f"![{a.get('alt', '').replace(']', '')}]({a['src']})" if a.get("src") else ""

        def anchor(m):
            a = _attrs(m.group(1))
            inner = HTML_TAG.sub("", HTML_IMG.sub(img, m.group(2))).strip()
            return f"[{inner}]({a['href']})" if a.get("href") and inner else inner

        chunk = HTML_IMG.sub(img, HTML_A.sub(anchor, chunk))
        chunk = HTML_BR.sub("\n", chunk)
        return html.unescape(HTML_TAG.sub("", chunk))

    def link(m):
        bang, label, dest, title = m.groups()
        if not dest or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", dest) or dest.startswith("#"):
            return m.group(0)
        path = _resolve(folder_path, dest)
        if path is None:
            return label if not bang else ""
        inside = folder_path and (path == folder_path or path.startswith(folder_path + "/"))
        rel = path[len(folder_path) + 1:] if folder_path and inside else (path if not folder_path else None)
        if bang and rel is not None and loam_plugins.IMAGE.match(rel):
            if rel not in pictures and len(pictures) < README_IMAGES:
                pictures.append(rel)
            return f"![{label}]({rel})"
        return f"{bang}[{label}]({(raw if bang else blob) + urllib.parse.quote(path)})"

    out, fence, block = [], None, []

    def flush():
        if block:
            chunk = html_to_md("\n".join(block))
            # Inline code is kept as written; links outside it are resolved.
            pieces = re.split(r"(`+[^`]*`+)", chunk)
            out.append("".join(p if p.startswith("`") else MD_LINK.sub(link, p) for p in pieces))
            block.clear()

    for line in text.replace("\r\n", "\n").split("\n"):
        mark = FENCE.match(line)
        if fence:
            out.append(line)
            if mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence):
                fence = None
            continue
        if mark:
            flush()
            fence = mark.group(1)
            out.append(line)
            continue
        block.append(line)
    flush()
    md = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return md, pictures


def _readme(folder: Path, entry: dict) -> tuple[str | None, dict]:
    """The README's Markdown and the pictures it shows, as files to keep."""
    rel = entry.get("readme") or "README.md"
    path = folder / rel
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return None, {}
    if not path.is_file() or path.is_symlink():
        return None, {}
    text = path.read_bytes()[:README_MAX].decode("utf-8", errors="replace")
    md, pictures = readme_markdown(text, entry)
    files, total = {}, 0
    import loam_plugins  # noqa: PLC0415
    for pic in pictures:
        got = _picture(folder, pic, loam_plugins.IMAGE, IMAGE_MAX)
        if got and total + len(got[0]) <= README_IMAGES_TOTAL:
            files[f"readme/{pic}"] = got
            total += len(got[0])
    return md or None, files


def _screenshots(folder: Path, manifest: dict, files: dict) -> list[dict]:
    """The screenshots its manifest names, kept as ``shot/<n>`` (and
    ``shot/<n>-dark``); what the page is told of each: its caption and
    whether it has a dark one."""
    import loam_plugins  # noqa: PLC0415
    out, total = [], 0
    for shot in (manifest.get("screenshots") or [])[:loam_plugins.SCREENSHOTS_MAX]:
        light = _picture(folder, shot.get("src"), loam_plugins.IMAGE, IMAGE_MAX)
        if not light or total + len(light[0]) > SHOTS_TOTAL:
            continue
        dark = _picture(folder, shot.get("src_dark"), loam_plugins.IMAGE, IMAGE_MAX) \
            if shot.get("src_dark") else None
        if dark and total + len(light[0]) + len(dark[0]) > SHOTS_TOTAL:
            dark = None
        n = len(out)
        files[f"shot/{n}"] = light
        total += len(light[0])
        if dark:
            files[f"shot/{n}-dark"] = dark
            total += len(dark[0])
        out.append({"caption": shot.get("caption") or "", "dark": bool(dark)})
    return out


def _theme_fonts(folder: Path, files: dict) -> bool:
    """A listed theme's fonts.css and its font files, kept as ``fonts.css``
    and ``font/<file>``. The app holds the sheet to @font-face rules naming
    files beside it (themeFontsCSS) before the page sees it."""
    sheet = folder / "fonts.css"
    if not sheet.is_file() or sheet.is_symlink() or sheet.stat().st_size > 64 * 1024:
        return False
    kept = 0
    for font in sorted(folder.iterdir()):
        if kept >= FONTS_MAX:
            break
        if FONT_NAME.match(font.name) and font.is_file() and not font.is_symlink() \
                and font.stat().st_size <= FONT_MAX:
            files[f"font/{font.name}"] = (font.read_bytes(), "font/woff2" if
                                          font.suffix == ".woff2" else "font/woff")
            kept += 1
    files["fonts.css"] = (sheet.read_bytes(), "text/css; charset=utf-8")
    return True


def _read_details(entry: dict) -> dict:
    import loam_plugins  # noqa: PLC0415
    # A reviewed listing is read at the commit its review read.
    src = {"repo": entry["repo"], "ref": entry["ref"], "path": entry["path"],
           **(entry.get("pin") or {}), "reviewed": bool(entry.get("pin"))}
    work = Path(tempfile.mkdtemp(prefix="market-", dir=loam_plugins._staging()))
    try:
        got = loam_plugins.fetch(src, work)
        folder = got["folder"]
        try:
            found = loam_plugins.read_folder(folder, None)
        except loam_plugins.ManifestError as exc:
            raise loam_plugins.PluginError(f"{entry['name']} at its link is not a plugin "
                                           f"Loam can read: {exc}", 422) from None
        manifest = found["manifest"]
        if manifest["id"] != entry["id"]:
            raise loam_plugins.PluginError(f"the link holds the plugin {manifest['id']!r}, "
                                           f"not {entry['id']!r}", 422)
        files: dict = {}
        icon = _picture(folder, manifest.get("icon"), loam_plugins.ICON, ICON_MAX)
        if icon:
            files["icon"] = icon
        # The cover: the listing's own, else the plugin's (`cover` or a theme's
        # `image`). The dark one goes with whichever was used.
        own = bool(entry.get("cover"))
        manifest_cover = manifest.get("cover") or manifest.get("image")
        manifest_dark = (manifest.get("cover_dark") if manifest.get("cover")
                         else (manifest.get("cover_dark") or manifest.get("image_dark")))
        for key, listed, fallback in (("cover", entry.get("cover"), manifest_cover),
                                      ("cover-dark", entry.get("cover_dark"),
                                       None if own else manifest_dark)):
            got_cover = _cover(folder, listed) if listed else None
            if not got_cover and fallback and not (key == "cover" and own):
                got_cover = _cover(folder, fallback)
            if got_cover:
                files[key] = got_cover
        if "cover-dark" in files and "cover" not in files:
            files["cover"] = files.pop("cover-dark")
        positions = {k: manifest.get(f"image_position{s}")
                     for k, s in (("cover_position", ""), ("cover_position_dark", "_dark"))
                     if manifest.get(f"image_position{s}")}
        readme, readme_files = _readme(folder, entry)
        files.update(readme_files)
        theme = None
        if "theme" in manifest["kind"]:
            css = folder / "theme.css"
            if css.is_file() and css.stat().st_size <= THEME_MAX:
                files["theme.css"] = (css.read_bytes(), "text/css; charset=utf-8")
                theme = {"options": manifest.get("options") or [],
                         "palette": manifest.get("palette") or [],
                         "fonts": _theme_fonts(folder, files)}
        shots = _screenshots(folder, manifest, files)
        listed_only = [k for k in manifest["kind"] if k in loam_plugins.LISTED_ONLY]
        guide = (found.get("guide") or "").strip()
        body = {
            "id": entry["id"], "listing": entry,
            "name": manifest["name"], "version": manifest["version"],
            "author": manifest["author"], "kind": manifest["kind"],
            "declaration": loam_plugins.declaration(manifest, found["has"]),
            "guide": guide[:GUIDE_MAX] if guide else None,
            "warnings": found["warnings"],
            "installable": not listed_only,
            "why": (f"Loam reads and lists {listed_only[0]} packages and installs none yet"
                    if listed_only else None),
            "source": {**got["source"], "url": entry["link"]},
            "icon": "icon" in files, "cover": "cover" in files,
            "cover_dark": "cover-dark" in files, **positions,
            "readme": readme,
            "readme_images": sorted(k[len("readme/"):] for k in readme_files),
            "theme": theme,
            # 2026-11-19: its promise and its pictures (`words_of`).
            "description": manifest.get("description"),
            "screenshots": shots,
        }
        return {"at": time.time(), "body": body, "files": files}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _loaded(pid: str, refresh: bool = False) -> dict:
    entry = _entry(pid)
    key = entry.get("pinned_link") or entry["link"]
    with _lock:
        gate = _details_locks.setdefault(key, threading.Lock())
    with gate:
        hit = _details.get(key)
        if hit and not refresh and time.time() - hit["at"] < DETAILS_TTL:
            got = hit
        else:
            got = _read_details(entry)
            _details[key] = got
    # The installed marks move with this install, not with the cache.
    return {**got, "body": {**got["body"], "listing": entry}}


def details(pid: str, refresh: bool = False) -> dict:
    """``GET /v1/marketplace/<id>``: the listing and what the plugin at its
    link declares, before anything is installed. Raises NotListed (404) or
    loam_plugins.PluginError (GitHub could not be read, not a plugin)."""
    return _loaded(pid, refresh)["body"]


FILE_NAMES = ("icon", "cover", "cover-dark", "theme.css", "fonts.css")
SHOT_FILE = re.compile(r"^shot/[0-5](?:-dark)?$")


def file(pid: str, name: str) -> tuple[bytes, str]:
    """``GET /v1/marketplace/<id>/<icon|cover|cover-dark|theme.css|fonts.css>``,
    ``readme/<path>`` (a picture the README shows), ``shot/<n>`` and
    ``shot/<n>-dark`` (its screenshots) or ``font/<file>`` (a listed theme's
    face): one of the files ``details`` kept, as (bytes, type). ``image`` is
    the older name of ``cover``."""
    name = "cover" if name == "image" else name
    if name not in FILE_NAMES and not name.startswith(("readme/", "font/")) \
            and not SHOT_FILE.match(name):
        raise NotListed(f"a listing has no file {name!r}")
    got = _loaded(pid)["files"].get(name)
    if not got:
        raise NotListed(f"{pid} has no {name}")
    return got


# ---------------------------------------------------------------------------
# Finding things, for an agent
# ---------------------------------------------------------------------------
#
# The owner, 2026-11-18: "Agents should be able to go navigate the
# Marketplace and create that card in chat to let the user install something
# if they wanted to ... It should just be a capability that the agents have
# access to, and the UI supports it too." `search` is the agent's half
# (bin/loam-market search, the `market` tool of mcp/engineer_server.py); the
# card is app/public/market-card.js and page/market.js.
#
# **One matching rule.** The ranking is the Market page's own: the list is
# handed to app/tools/market-search.mjs, which runs public/market.js's
# `search` in Node (the app's own runtime, on every Loam host). A second
# matcher in Python would drift from the page's the first time either
# changed; app/test/market-agent-search.test.js holds the two answers equal.

SEARCH_LIMIT = 8
SEARCH_SCRIPT = lc.ROOT / "app" / "tools" / "market-search.mjs"


class SearchError(RuntimeError):
    pass


def _node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    return "/usr/bin/node" if Path("/usr/bin/node").is_file() else None


def ranked(entries: list[dict], q: str, kind: str = "all") -> list[str]:
    """The ids of ``entries`` that answer ``q``, in the Market page's order."""
    node = _node()
    if not node or not SEARCH_SCRIPT.is_file():
        raise SearchError("the Market's search needs Node and app/tools/market-search.mjs")
    run = subprocess.run([node, str(SEARCH_SCRIPT)], cwd=str(SEARCH_SCRIPT.parent),
                         input=json.dumps({"entries": entries, "q": q, "kind": kind}),
                         capture_output=True, text=True, timeout=20, check=False)
    try:
        return json.loads(run.stdout)["ids"]
    except (ValueError, KeyError, TypeError):
        raise SearchError(f"the Market's search failed: {run.stderr.strip()[-300:]}") from None


def app_origin() -> str | None:
    """Where the app is, `https://<host>`: the record that serves Loam's
    page at the install's own domain, else the first that serves it, else
    the domain. None without a deploy layer (a test, a bare checkout)."""
    try:
        import loam_deploy  # noqa: PLC0415
        dom = loam_deploy.domain()
        shells = [a for a in loam_deploy.records() if a.app_shell]
    except Exception:  # noqa: BLE001 -- no deploy layer here
        return None
    for app in shells:
        if dom in app.hostnames:
            return f"https://{dom}"
    return f"https://{shells[0].fqdn}" if shells else f"https://{dom}"


def listing_address(pid: str, origin: str | None = None) -> str:
    """A listing's page in the app; the same form app/public/market-card.js
    reads as a card (`listingAddress` there)."""
    origin = origin if origin is not None else (app_origin() or "https://loam.invalid")
    return f"{origin.rstrip('/')}/?modal=market&listing={pid}"


def link_address(link: str, origin: str | None = None) -> str:
    """The app's address that opens the install-from-link sheet with a link
    (public/market-card.js, ``linkAddress``)."""
    return (f"{(origin or app_origin() or '').rstrip('/')}/?modal=market&install="
            f"{urllib.parse.quote(link, safe='')}")


def link_card(name: str, link: str, origin: str | None = None) -> str:
    """The line that is a card for a plugin by its link, in a reply."""
    name = " ".join(str(name).replace("[", "(").replace("]", ")").split())[:120] or "A plugin"
    return f"[{name}]({link_address(link, origin)})"


def read_link(link: str, by: str | None = None) -> dict:
    """``loam market link``: what a link someone pasted holds, read as the
    install sheet reads it (lib/loam_plugins.install's first call: nothing
    is installed), with the card line that offers it in a reply. One plugin
    per repository: a repository holding several plugins raises PluginError."""
    import loam_plugins  # noqa: PLC0415
    out = loam_plugins.install({"url": link}, by)
    keep = ("id", "name", "version", "author", "kind", "description", "declaration",
            "note", "link", "installable", "why", "replaces", "warnings")
    return {**{k: out.get(k) for k in keep}, "repo": out["source"]["repo"],
            "source": out["source"], "card": link_card(out["name"], out["link"])}


def card_line(entry: dict, origin: str | None = None) -> str:
    """The line an agent puts in its reply to show a listing's card: the
    name, linked to its page. Plain Markdown, so the thread record reads it
    as what it is; brackets in a name are dropped so the link stays one."""
    name = re.sub(r"[\[\]\n]", "", entry.get("name") or entry["id"]).strip() or entry["id"]
    return f"[{name}]({listing_address(entry['id'], origin)})"


def search(q: str = "", kind: str = "all", limit: int = SEARCH_LIMIT,
           refresh: bool = False) -> dict:
    """What the Market lists that answers ``q`` (plain words, as a person
    types them in the Market's field), best first, each with what an agent
    needs to choose and explain it and the line that shows its card."""
    kind = (kind or "all").strip().lower()
    if kind not in ("all", *KINDS):
        raise ValueError(f"kind is one of {', '.join(KINDS)} (or empty for everything)")
    q = " ".join(str(q or "").split())[:200]
    out = listing(refresh=refresh)
    entries = out.get("plugins", [])
    base = {"query": q, "kind": kind, "state": out["state"], "results": [], "count": 0,
            "listed": len(entries)}
    if out["state"] == "off":
        return {**base, "say": "This Loam has the Market turned off (marketplace.list "
                "in its config). Nothing can be found there; offer to build it instead."}
    if out["state"] == "unreachable":
        return {**base, "say": f"The Market can't be read just now ({out.get('message')}). "
                "Say so, and offer to build it instead or to look again later."}
    if not entries:
        return {**base, "say": "The Market lists nothing yet. Offer to build it: "
                "you can make it as the owner's own plugin."}
    ids = ranked(entries, q, kind)
    by_id = {e["id"]: e for e in entries}
    import loam_plugins  # noqa: PLC0415
    origin = app_origin()
    results = []
    for pid in ids[:max(1, min(int(limit or SEARCH_LIMIT), 20))]:
        e = by_id[pid]
        listed_only = [k for k in e["kind"] if k in loam_plugins.LISTED_ONLY]
        diffs = ((e.get("review") or {}).get("note") or {}).get("differences") or []
        results.append({
            "id": pid, "name": e["name"], "author": e["author"], "kind": e["kind"],
            **({"downloads": e["downloads"]} if "downloads" in e else {}),
            "creator": e.get("creator") or {"name": e["author"], "links": []},
            "description": e.get("description") or "",
            **({"cover": e["cover_url"]} if e.get("cover_url") else {}),
            **({"differences": diffs} if diffs else {}),
            "installed": bool(e.get("installed")),
            "installable": not listed_only,
            **({"why_not": f"Loam lists {listed_only[0]} packages and installs none yet"}
               if listed_only else {}),
            "card": card_line(e, origin),
        })
    where = f" among {kind}s" if kind != "all" else ""
    if not ids:
        say = (f"Nothing in the Market matches “{q}”{where}. Offer to build it as the "
               "owner's own plugin.")
    else:
        say = (f"{len(ids)} {'listing matches' if len(ids) == 1 else 'listings match'}"
               f"{f' “{q}”' if q else ''}{where}, best first. To offer one, put its `card` "
               "on a line of its own in your reply (one to three); installing is the "
               "owner's tap on the card, never yours.")
    return {**base, "results": results, "count": len(ids), "say": say}


# ---------------------------------------------------------------------------
# Asking to be listed
# ---------------------------------------------------------------------------

ENTRY_FIELDS = ("id", "name", "description", "author", "kind", "version", "link",
                "homepage", "featured", "cover", "cover_dark", "readme")


def _listing_file_url(pid: str, repository: str | None = None) -> str | None:
    """Where ``listings/<pid>.json`` lives for the configured marketplace."""
    if repository and repository != repo():
        return f"https://raw.githubusercontent.com/{repository}/main/listings/{pid}.json"
    url = list_url()
    if not url:
        return None
    if url == DEFAULT_LIST and repo() != DEFAULT_REPO:
        return f"https://raw.githubusercontent.com/{repo()}/main/listings/{pid}.json"
    return urllib.parse.urljoin(url, f"listings/{pid}.json")


def existing_listing(pid: str, repository: str | None = None) -> dict | None:
    """The existing listing for ``pid`` in the marketplace, or None.

    Reads ``listings/<pid>.json`` first (the file on ``main``, even if a
    catalog rebuild dropped or hasn't picked it up yet), then falls back to
    the catalog ``list.json`` when the raw listing file is unavailable.
    """
    if not isinstance(pid, str) or not ID.match(pid):
        return None
    file_url = _listing_file_url(pid, repository)
    if file_url:
        state, text = fetch(file_url)
        if state == "listed" and text:
            try:
                data = json.loads(text)
            except ValueError:
                data = None
            if isinstance(data, dict) and data.get("id", pid) == pid:
                return data
    if repository is None or repository == repo():
        for entry in read().get("plugins", []):
            if entry.get("id") == pid:
                return entry
    return None


def _preserved_author(existing: dict | None, new_name: str) -> str | dict:
    """Keep an existing listing's author links when the author name matches."""
    if not isinstance(existing, dict):
        return new_name
    old_name = author_name(existing)
    if not isinstance(old_name, str) or " ".join(old_name.split()) != " ".join(new_name.split()):
        return new_name
    source = existing.get("author") if isinstance(existing.get("author"), dict) else existing.get("creator")
    raw_links = source.get("links") if isinstance(source, dict) else None
    if not isinstance(raw_links, list) or not raw_links:
        return new_name
    links, seen = [], set()
    for item in raw_links:
        checked = check_link(item)
        if not checked or checked["url"] in seen or len(links) >= LINKS_MAX:
            continue
        seen.add(checked["url"])
        if isinstance(item, dict) and (
            "label" not in item or (isinstance(item.get("label"), str) and not item["label"].strip())
        ):
            links.append({"url": checked["url"]})
        else:
            links.append({"label": checked["label"], "url": checked["url"]})
    return {"name": new_name, "links": links} if links else new_name


def entry_for(preview: dict, link: str, description: str | None = None,
              existing: dict | None = None) -> dict:
    """The listing for a plugin from its install preview (lib/loam_plugins
    ``install`` without ``confirm``). When ``existing`` is given, optional
    listing metadata (cover, cover_dark, readme, homepage, featured, author
    links when the name matches, and description if omitted) is preserved."""
    if description is not None:
        desc = description
    else:
        existing_desc = existing.get("description") if isinstance(existing, dict) else None
        existing_desc = existing_desc if isinstance(existing_desc, str) and existing_desc.strip() else None
        preview_desc = preview.get("description")
        preview_desc = preview_desc if isinstance(preview_desc, str) and preview_desc.strip() else None
        desc = existing_desc or preview_desc
    if not isinstance(desc, str) or not desc.strip():
        raise ValueError("a listing says in one sentence what the plugin does "
                         "(`--description`)")
    author = _preserved_author(existing, preview.get("author") or "")
    entry = {"id": preview["id"], "name": preview.get("name") or preview["id"],
             "description": desc, "author": author,
             "kind": preview.get("kind") or [], "link": link}
    if preview.get("version"):
        entry["version"] = preview["version"]
    if isinstance(existing, dict):
        home = existing.get("homepage")
        if isinstance(home, str) and home.startswith("https://") and len(home) < 300:
            entry["homepage"] = home
        if existing.get("featured") is True:
            entry["featured"] = True
        readme = existing.get("readme")
        if isinstance(readme, str) and is_readme_path(readme):
            entry["readme"] = readme
    existing_cover = (cover_value(existing.get("cover", existing.get("image")))
                      if isinstance(existing, dict) else None)
    existing_dark = (cover_value(existing.get("cover_dark"))
                     if isinstance(existing, dict) else None)
    cover = existing_cover or cover_value(preview.get("cover"))
    cover_dark = existing_dark or (None if existing_cover else cover_value(preview.get("cover_dark")))
    if cover:
        entry["cover"] = cover
    if cover_dark:
        entry["cover_dark"] = cover_dark
    checked, why = check_entry(entry)
    if why:
        raise ValueError(why)
    entry["kind"] = checked["kind"]
    return {k: entry[k] for k in ENTRY_FIELDS if k in entry and k in checked}


def request_url(entry: dict, repository: str | None = None, *, updating: bool = False) -> str:
    """GitHub's new-file page in the marketplace repository with the entry
    filled in as ``listings/<id>.json``, or the edit page for an existing
    listing when ``updating`` is True. For someone who cannot write to the
    repository GitHub forks it and opens a pull request."""
    repo_name = repository or repo()
    if updating:
        return f"https://github.com/{repo_name}/edit/main/listings/{entry['id']}.json"
    text = json.dumps(entry, indent=2, ensure_ascii=False) + "\n"
    query = urllib.parse.urlencode({"filename": f"listings/{entry['id']}.json",
                                    "value": text}, quote_via=urllib.parse.quote)
    return f"https://github.com/{repo_name}/new/main?{query}"


def listing_request(link: str, description: str | None = None, by: str | None = None) -> dict:
    """The entry for the plugin at ``link`` and the link that proposes it."""
    import loam_plugins  # noqa: PLC0415
    # The first call of an install: it fetches and reads, writes nothing,
    # and refuses a branch (a listing must not move under its readers).
    preview = loam_plugins.install({"url": link}, by)
    if preview.get("installed"):
        raise ValueError("the link was installed, not read; this is a bug")
    source_repo = (preview.get("source") or {}).get("repo")
    if source_repo and is_public(source_repo) is False:
        raise ValueError(
            f"{source_repo} is private on GitHub. Make it public on GitHub first "
            f"(Settings › Danger zone › Change visibility) before submitting to the Market."
        )
    existing = existing_listing(preview["id"])
    updating = existing is not None
    # Any link a person would paste is read; the listing carries the one it
    # is pinned at (its tag, or its whole commit), which never moves.
    entry = entry_for(preview, preview.get("link") or link.strip(), description,
                      existing=existing)
    return {"entry": entry, "url": request_url(entry, updating=updating),
            "repo": repo(), "updating": updating,
            "declaration": preview.get("declaration"),
            "commit": (preview.get("source") or {}).get("commit")}


# ---------------------------------------------------------------------------
# Direct Market submission and status
# ---------------------------------------------------------------------------

class SubmitError(Exception):
    pass


def _check_endpoint_url(url: str, label: str) -> str:
    """Validate a Market API endpoint URL: https:// only, except loopback
    (localhost / 127.0.0.1 / ::1) for tests."""
    val = (url or "").strip()
    if not val:
        raise SubmitError(f"Direct Market submission is turned off ({label} is empty).")
    parts = urllib.parse.urlsplit(val)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return val
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return val
    raise SubmitError(f"{label} must be an https:// address (got {val!r}).")


def _normalize_repo(target: str) -> str:
    """Extract ``owner/name`` from any GitHub repo/tag link or ``owner/name``."""
    import loam_plugins  # noqa: PLC0415
    try:
        return loam_plugins.parse_source({"url": target})["repo"]
    except loam_plugins.PluginError as exc:
        raise SubmitError(exc.message) from None


def _repo_of_listing(entry: dict | None) -> str | None:
    """The ``owner/name`` of an existing marketplace listing, or None."""
    if not isinstance(entry, dict):
        return None
    for key in ("link", "pinned_link"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            try:
                return _normalize_repo(val)
            except SubmitError:
                continue
    return None


def _ping_broker_refresh() -> None:
    """Best-effort ping to the local broker's ``GET /v1/marketplace?refresh=1``
    so Settings › Market shows a newly listed plugin right away."""
    try:
        import loam_broker_client  # noqa: PLC0415
        loam_broker_client.get("/v1/marketplace?refresh=1", timeout=3)
    except Exception:  # noqa: BLE001 -- broker may not be running or reachable
        pass


def submit(link: str, by: str | None = None, *, timeout: int = SUBMIT_TIMEOUT) -> dict:
    """Submit a public GitHub plugin repository directly to the Market
    reviewer (``POST <marketplace.submit>``) without opening a pull request.
    Never sends any GitHub, broker, or owner credentials."""
    import loam_plugins  # noqa: PLC0415

    endpoint = _check_endpoint_url(submit_url(), "marketplace.submit")
    try:
        preview = loam_plugins.install({"url": link}, by)
    except loam_plugins.PluginError as exc:
        raise SubmitError(exc.message) from None
    if preview.get("installed"):
        raise SubmitError("the link was installed, not read; this is a bug")

    source = preview.get("source") or {}
    source_repo = source.get("repo")
    if not source_repo:
        raise SubmitError("Could not determine the GitHub repository for that link.")

    # Refuse branch-only repositories with no release tag.
    ref = source.get("ref") or ""
    pinned = preview.get("link") or ""
    if source.get("kind") == "branch" or (
        "/commit/" in pinned and not (ref.startswith("v") and len(ref) > 1)
    ):
        raise SubmitError(
            f"{source_repo} has no release tag yet. Push a version tag "
            f"(e.g. `loam market share {preview['id']} {source_repo}`) first."
        )

    if is_public(source_repo) is False:
        raise SubmitError(
            f"{source_repo} is private on GitHub. Make it public on GitHub first "
            f"(Settings › Danger zone › Change visibility) before submitting to the Market."
        )

    pid = preview["id"]
    existing = existing_listing(pid)
    if existing is not None:
        existing_repo = _repo_of_listing(existing)
        if existing_repo and existing_repo.lower() != source_repo.lower():
            raise SubmitError(
                f"{pid!r} is already listed in the Market from {existing_repo}, "
                f"not {source_repo}."
            )
    else:
        if preview.get("market") is not True:
            raise SubmitError(
                f"{pid!r} is not listed yet and PLUGIN.md does not opt in. "
                f"Add `market: true` to PLUGIN.md and push a new tag with "
                f"`loam market share {pid} {source_repo}`."
            )

    desc = (preview.get("description") or "").strip()
    if not desc and isinstance(existing, dict):
        desc = str(existing.get("description") or "").strip()
    if not desc:
        raise SubmitError(
            f"{pid!r} needs a one-sentence `description` in PLUGIN.md before submitting to the Market."
        )

    payload: dict = {"repo": source_repo}
    if ref and "/tree/" in pinned:
        payload["tag"] = ref

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "loam-marketplace",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 -- validated above
            raw = resp.read(MAX_BYTES).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read(MAX_BYTES).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        msg = None
        try:
            err_data = json.loads(raw)
            if isinstance(err_data, dict) and err_data.get("error"):
                msg = str(err_data["error"])
        except ValueError:
            pass
        raise SubmitError(msg or f"Market submit failed (HTTP {exc.code}).") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise SubmitError(f"Could not reach the Market submit service ({exc}).") from None

    try:
        data = json.loads(raw)
    except ValueError:
        raise SubmitError("Market submit service returned an unreadable response.") from None
    if not isinstance(data, dict):
        raise SubmitError("Market submit service returned an unexpected response.")
    if data.get("state") == "listed":
        read(refresh=True)
        _ping_broker_refresh()
    return data


def submit_status(target: str, *, wait: bool = False,
                  timeout: int = STATUS_WAIT_DEFAULT,
                  poll: int = STATUS_POLL_DEFAULT) -> dict:
    """Query ``GET <marketplace.status>?repo=<owner>/<name>`` for a plugin's
    Market review status. With ``wait=True``, polls while ``state == "reviewing"``.
    Never sends any credentials."""
    endpoint = _check_endpoint_url(status_url(), "marketplace.status")
    repository = _normalize_repo(target)
    sep = "&" if "?" in endpoint else "?"
    url = f"{endpoint}{sep}{urllib.parse.urlencode({'repo': repository})}"

    deadline = time.monotonic() + max(0, int(timeout))
    poll_s = max(1, int(poll))

    while True:
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Accept": "application/json",
                "User-Agent": "loam-marketplace",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=SUBMIT_TIMEOUT) as resp:  # noqa: S310 -- validated above
                raw = resp.read(MAX_BYTES).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read(MAX_BYTES).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            msg = None
            try:
                err_data = json.loads(raw)
                if isinstance(err_data, dict) and err_data.get("error"):
                    msg = str(err_data["error"])
            except ValueError:
                pass
            raise SubmitError(msg or f"Market status check failed (HTTP {exc.code}).") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise SubmitError(f"Could not reach the Market status service ({exc}).") from None

        try:
            data = json.loads(raw)
        except ValueError:
            raise SubmitError("Market status service returned an unreadable response.") from None
        if not isinstance(data, dict):
            raise SubmitError("Market status service returned an unexpected response.")

        state = data.get("state")
        if state == "listed":
            read(refresh=True)
            _ping_broker_refresh()
            return data
        if not wait or state != "reviewing" or time.monotonic() >= deadline:
            return data
        time.sleep(min(poll_s, max(0.1, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# Sharing a plugin by link
# ---------------------------------------------------------------------------
#
# A plugin built here lives in the owner's plugins folder. One plugin lives in
# one repository, at its root: to share it, its files go straight to the root
# of a GitHub repository of the owner's (so PLUGIN.md and README.md are
# top-level), at a tag named by its version. The link is then
# https://github.com/<owner>/<name>/tree/v<version>, which anyone can install
# (docs/plugins.md, "Install from a link"). When the repository does not exist
# yet, Loam creates it on the connected GitHub account through the owner's user
# token (refreshed automatically when near or past its 8-hour expiry): private
# by default, or public only when ``public=True`` (the owner's direct yes). The
# push uses the integration's installation token (lib/loam_github.helper_env:
# minted per push, never written down). A repository holding multiple plugins
# or a different plugin id is refused.

class ShareError(Exception):
    pass


def _share_git(args: list[str], cwd, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=180)


def _share_base() -> str:
    return (os.environ.get("LOAM_SHARE_GIT_BASE") or "https://github.com/").rstrip("/") + "/"


def is_public(repository: str) -> bool | None:
    """Whether GitHub shows the repository to a stranger: True, False, or
    None when GitHub could not be asked."""
    if os.environ.get("LOAM_PLUGIN_GIT_BASE") and not os.environ.get("LOAM_GITHUB_API"):
        return None
    import loam_github  # noqa: PLC0415
    api = (os.environ.get("LOAM_GITHUB_API") or loam_github.API).rstrip("/")
    req = urllib.request.Request(f"{api}/repos/{repository}",
                                 headers={"User-Agent": "loam-marketplace"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT):  # noqa: S310 -- a fixed https host
            return True
    except urllib.error.HTTPError as exc:
        return False if exc.code == 404 else None
    except (urllib.error.URLError, OSError, TimeoutError):
        return None


def _repo_already_exists_error(exc: Exception) -> bool:
    """Whether GitHub's 422 says a repository of this name already exists."""
    if getattr(exc, "status", None) != 422:
        return False
    payload = getattr(exc, "payload", None) or {}
    for err in payload.get("errors") or []:
        if isinstance(err, dict) and "already exists" in str(err.get("message", "")).lower():
            return True
    return "already exists" in str(exc).lower()


def _ensure_share_repo(repository: str, description: str = "", *,
                       public: bool = False) -> tuple[dict | None, bool]:
    """Ensure ``repository`` (owner/name) exists and is reachable through the
    connected GitHub account. Creates it when missing (private unless
    ``public=True``) and adds it to the app installation so the push succeeds.
    Returns ``(repo_info, created)``. Raises ``ShareError`` in plain words
    pointing to Settings › Connections › GitHub when the connection cannot
    reach or create it."""
    import loam_github  # noqa: PLC0415
    import loam_github_app as gh_app  # noqa: PLC0415

    owner, _, name = repository.partition("/")
    try:
        data = gh_app.load()
    except gh_app.IntegrationError as exc:
        raise ShareError(
            f"GitHub's connection could not be read ({exc}): open Settings › "
            f"Connections › GitHub to check it.") from None

    if not data.get("app") and not gh_app.org_apps(data):
        raise ShareError(
            "GitHub is not connected on this install: open Settings › Connections › "
            "GitHub and choose Add account, then try again.")

    try:
        slot, inst = gh_app.route(data, repository)
    except gh_app.IntegrationError:
        connected = [a["account"] for a in gh_app.accounts(data).get("accounts", [])
                     if a.get("account") and a.get("installation")]
        if connected:
            who = ", ".join(connected)
            raise ShareError(
                f"GitHub is connected for {who}, not {owner}: open Settings › "
                f"Connections › GitHub to add {owner}, or share to "
                f"{connected[0]}/{name}.") from None
        raise ShareError(
            "GitHub is not finished connecting: open Settings › Connections › "
            "GitHub and choose Finish connecting, then try again.") from None

    slot_error = ((slot.get("health") or {}).get("last_error")
                  or (inst.get("health") or {}).get("last_error"))
    if slot_error:
        raise ShareError(
            f"GitHub's connection for {owner} needs attention ({slot_error}): "
            f"open Settings › Connections › GitHub and choose Refresh or Reconnect, "
            f"then try again.")

    # An organization's own GitHub App has ORG_PERMISSIONS (no administration)
    # and never creates repositories; existing repositories still push normally.
    if slot.get("org"):
        try:
            gh_app.installation_token(repository)
            return None, False
        except gh_app.IntegrationError:
            raise ShareError(
                f"Loam's GitHub connection for {owner} cannot reach or create "
                f"{repository} (organization GitHub Apps cannot create repositories): "
                f"open Settings › Connections › GitHub to check {owner}'s connection, "
                f"or share to your personal GitHub account.") from None

    # Personal Loam app without user sign-in: can push to an existing reachable
    # repo, but cannot create a missing one.
    if not (slot.get("user") or {}).get("token"):
        try:
            gh_app.installation_token(repository)
            return None, False
        except gh_app.IntegrationError:
            raise ShareError(
                f"GitHub is connected without user sign-in, so Loam cannot create "
                f"{repository}: open Settings › Connections › GitHub and choose "
                f"Finish connecting, then try again.") from None

    # Authorized personal connection: loam_github.get_repo uses user_token(),
    # which refreshes an expired or near-expiry 8-hour token before use (and
    # loam_github.call retries once with force_refresh on 401).
    try:
        existing = loam_github.get_repo(owner, name)
    except loam_github.GitHubError as exc:
        low = str(exc).lower()
        if exc.status == 401 or any(w in low for w in ("authorization", "expired", "token")):
            raise ShareError(
                f"GitHub's saved sign-in could not be refreshed ({exc}): open "
                f"Settings › Connections › GitHub and choose Reconnect, then try again."
            ) from None
        raise ShareError(f"Could not check {repository} on GitHub ({exc}).") from None

    if existing is not None:
        return existing, False

    # Missing (or hidden private repo outside selected repositories): verify
    # the live installation grants repository administration before creating.
    try:
        _, live = gh_app.api("GET", f"/app/installations/{inst['installation_id']}",
                             gh_app._jwt(slot))
    except gh_app.IntegrationError as exc:
        raise ShareError(
            f"Could not check GitHub permissions for {owner} ({exc}): open "
            f"Settings › Connections › GitHub and choose Refresh or Reconnect, "
            f"then try again.") from None
    if (live.get("permissions") or {}).get("administration") != "write":
        raise ShareError(
            f"Loam's GitHub connection for {owner} does not have permission to "
            f"create repositories: open Settings › Connections › GitHub, disconnect "
            f"and add your GitHub account again, then try again.")

    _share_identity(repository)
    try:
        created_repo = loam_github.create_repo(
            owner, name, description=description, private=not public)
    except loam_github.GitHubError as exc:
        if exc.status == 403:
            raise ShareError(
                f"Loam's GitHub connection does not have permission to create "
                f"{repository}: open Settings › Connections › GitHub, disconnect "
                f"and add your GitHub account again, then try again.") from None
        if _repo_already_exists_error(exc):
            raise ShareError(
                f"{repository} already exists on GitHub, but Loam's GitHub "
                f"connection cannot reach it: open Settings › Connections › "
                f"GitHub, open Connection details, and grant access to "
                f"{repository} (or all repositories), then try again.") from None
        if exc.status == 401:
            raise ShareError(
                f"GitHub rejected the saved sign-in: open Settings › Connections › "
                f"GitHub and choose Reconnect, then try again.") from None
        raise ShareError(f"Could not create {repository} on GitHub: {exc}") from None

    try:
        loam_github.add_to_installation(created_repo)
    except loam_github.GitHubError as exc:
        raise ShareError(
            f"Created {repository} on GitHub, but Loam's GitHub connection could "
            f"not reach it yet ({exc}): open Settings › Connections › GitHub, "
            f"open Connection details, and check repository access, then retry sharing."
        ) from None
    return created_repo, True


def _share_identity(repository: str) -> dict:
    """Resolve commit/tag attribution from the connected GitHub token's own
    ``GET /user`` (``name`` and ``<id>+<login>@users.noreply.github.com``).
    Refuses in plain words if that identity cannot be established; never falls
    back to a manifest author or literal address."""
    import loam_git_identity as git_id  # noqa: PLC0415
    import loam_github_app as gh_app  # noqa: PLC0415

    try:
        data = gh_app.load()
    except gh_app.IntegrationError as exc:
        raise ShareError(
            f"Could not establish your GitHub commit identity ({exc}): open "
            f"Settings › Connections › GitHub to check it.") from None
    if not data.get("app") and not gh_app.org_apps(data):
        raise ShareError(
            "Could not establish your GitHub commit identity because GitHub is not "
            "connected: open Settings › Connections › GitHub and choose Add account, "
            "then try again.")
    try:
        slot, _inst = gh_app.route(data, repository)
    except gh_app.IntegrationError as exc:
        raise ShareError(
            f"Could not establish your GitHub commit identity for {repository} "
            f"({exc}): open Settings › Connections › GitHub to check the connection, "
            f"then try again.") from None

    org = slot.get("org")
    if (slot.get("user") or {}).get("token"):
        token_org = org
    elif org and (data.get("user") or {}).get("token"):
        token_org = None
    else:
        raise ShareError(
            "Could not establish your GitHub commit identity because GitHub is "
            "connected without user sign-in: open Settings › Connections › GitHub "
            "and choose Finish connecting, then try again.")

    has_refresh = bool((gh_app._slot(data, token_org).get("user") or {}).get("refresh_token"))
    user = None
    for attempt in range(2):
        try:
            tok = gh_app.user_token(force_refresh=attempt > 0, org=token_org)
            status, payload = gh_app.api("GET", "/user", tok, ok=(200, 401))
        except gh_app.IntegrationError as exc:
            raise ShareError(
                f"Could not read your GitHub account identity ({exc}): open "
                f"Settings › Connections › GitHub and choose Refresh or Reconnect, "
                f"then try again.") from None
        if status == 401:
            if attempt == 0 and has_refresh:
                continue
            raise ShareError(
                "GitHub rejected the saved sign-in while reading your commit identity: "
                "open Settings › Connections › GitHub and choose Reconnect, then try again.")
        user = payload
        break

    try:
        return git_id.from_github(user)
    except git_id.IdentityError as exc:
        raise ShareError(
            f"Could not establish your GitHub commit identity ({exc}): open "
            f"Settings › Connections › GitHub and choose Reconnect, then try again."
        ) from None


def _share_git_env(base_env: dict, identity: dict) -> tuple[list[str], dict]:
    """Pin author, committer and tagger identity in both git ``-c`` flags and
    ``GIT_AUTHOR_*`` / ``GIT_COMMITTER_*`` so ambient env vars cannot override."""
    name, email = identity["name"], identity["email"]
    env = dict(base_env)
    env["GIT_AUTHOR_NAME"] = name
    env["GIT_AUTHOR_EMAIL"] = email
    env["GIT_COMMITTER_NAME"] = name
    env["GIT_COMMITTER_EMAIL"] = email
    return ["-c", f"user.name={name}", "-c", f"user.email={email}"], env


def _check_share_text(pid: str, tag: str, message: str) -> None:
    """Apply ``lib/loam_commit_identity.text_problems`` to share commits and tags."""
    import loam_commit_identity  # noqa: PLC0415

    bad_tag = loam_commit_identity.text_problems(tag)
    if bad_tag:
        raise ShareError(
            f"Refusing to share {pid}: tag {tag!r} carries {', '.join(bad_tag)}.")
    bad_msg = loam_commit_identity.text_problems(message)
    if bad_msg:
        raise ShareError(
            f"Refusing to share {pid}: commit and tag message {message!r} carries "
            f"{', '.join(bad_msg)}.")


def _verify_share_push(repo: Path, tag: str, identity: dict, env: dict) -> None:
    """Verify new commits and the annotated tag right before pushing."""
    import loam_commit_identity  # noqa: PLC0415

    want = (identity["name"], identity["email"].lower())
    sep, end = "\x1f", "\x1e"
    out = _share_git(
        ["log", "--reverse",
         f"--format=%H{sep}%an{sep}%ae{sep}%cn{sep}%ce{sep}%B{end}",
         "HEAD", "--not", "--remotes=origin", "--"],
        repo, env,
    )
    if out.returncode:
        raise ShareError(
            f"Could not inspect commits before pushing: {out.stderr.strip()[-200:]}")
    issues: list[str] = []
    for chunk in out.stdout.split(end):
        chunk = chunk.lstrip("\n")
        if not chunk:
            continue
        sha, an, ae, cn, ce, body = chunk.split(sep, 5)
        short = sha[:10]
        for role, who in (("author", (an, ae)), ("committer", (cn, ce))):
            if (who[0], who[1].lower()) != want:
                issues.append(f"{short}: {role} is {who[0]} <{who[1]}>, not "
                              f"{identity['name']} <{identity['email']}>")
        said = loam_commit_identity.text_problems(body)
        if said:
            issues.append(f"{short}: the message carries {', '.join(said)}")
    tag_info = _share_git(
        ["for-each-ref",
         f"--format=%(taggername){sep}%(taggeremail){sep}%(contents)",
         f"refs/tags/{tag}"],
        repo, env,
    )
    if tag_info.returncode or sep not in tag_info.stdout:
        raise ShareError(f"Could not inspect tag {tag} before pushing.")
    tname, temail, tbody = tag_info.stdout.split(sep, 2)
    temail_bare = temail.strip().lstrip("<").rstrip(">")
    if (tname, temail_bare.lower()) != want:
        issues.append(f"tag {tag}: tagger is {tname} <{temail_bare}>, not "
                      f"{identity['name']} <{identity['email']}>")
    tag_said = loam_commit_identity.text_problems(f"{tag}\n{tbody}")
    if tag_said:
        issues.append(f"tag {tag}: carries {', '.join(tag_said)}")
    if issues:
        raise ShareError("Refusing to push: " + "; ".join(issues[:6]))


def _listed_for_repo(pid: str, repository: str, *, allow_remote: bool = True) -> bool:
    """Whether ``pid`` is listed in the Market catalog for ``repository``."""
    url = list_url()
    if not url:
        return False
    if not allow_remote and url.startswith("https://"):
        return False
    try:
        entries = read().get("plugins", [])
    except Exception:  # noqa: BLE001 -- best-effort catalog lookup
        return False
    want = repository.lower()
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("id") != pid:
            continue
        entry_repo = entry.get("repo") or _repo_of_listing(entry)
        if isinstance(entry_repo, str) and entry_repo.lower() == want:
            return True
    return False


def _clear_cached_update(pid: str, *, isolated_plugins: bool) -> set[str]:
    """Remove any stale cached update entry for ``pid`` in ``updates.json``."""
    import loam_plugin_servers  # noqa: PLC0415
    import loam_plugin_updates  # noqa: PLC0415

    commits: set[str] = set()
    try:
        state_dir = loam_plugin_servers.state_dir().resolve()
        live_state = (lc.install_state_dir() / "plugins").resolve()
        if isolated_plugins and (state_dir == live_state or live_state in state_dir.parents):
            return commits
        path = state_dir / "updates.json"
        if not path.is_file():
            return commits
        with loam_plugin_updates._lock:
            if not path.is_file():
                return commits
            cache = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cache, dict):
                return commits
            changed = False
            plugins_map = cache.get("plugins")
            if isinstance(plugins_map, dict) and pid in plugins_map:
                rec = plugins_map.pop(pid)
                changed = True
                if isinstance(rec, dict):
                    for key in ("commit",):
                        if rec.get(key):
                            commits.add(str(rec[key]))
                    cand_commit = ((rec.get("candidate") or {}).get("source") or {}).get("commit")
                    if cand_commit:
                        commits.add(str(cand_commit))
            errors_map = cache.get("errors")
            if isinstance(errors_map, dict) and pid in errors_map:
                errors_map.pop(pid, None)
                changed = True
            if changed:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(cache), encoding="utf-8")
                os.replace(tmp, path)
    except (OSError, ValueError):
        pass
    return commits


def _record_share_baseline(
    pid: str,
    folder: Path,
    repository: str,
    tag: str,
    commit: str,
    version: str,
    *,
    listed_in_market: bool = False,
    allow_remote_catalog: bool = True,
) -> bool:
    """Advance this install's recorded baseline to the release just published."""
    import loam_attention  # noqa: PLC0415
    import loam_plugin_review as review  # noqa: PLC0415
    import loam_plugin_updates  # noqa: PLC0415
    import loam_plugins  # noqa: PLC0415

    is_copy = folder == loam_plugins.copy_folder(pid)
    repo_lower = repository.lower()
    commits_to_withdraw: set[str] = {commit}
    with loam_plugins.locked():
        data = loam_plugins.load_list()
        previous = data["plugins"].get(pid)
        record = data.get("copies", {}).get(pid)
        prev_repo = ((previous or {}).get("source") or {}).get("repo") if isinstance(previous, dict) else None
        base_repo = (((record or {}).get("base") or {}).get("source") or {}).get("repo") if isinstance(record, dict) else None
        # Sharing a custom fork in _copies/<pid> to a different repo must not
        # overwrite the unrelated upstream tracking record for <pid>.
        if is_copy and (
            (isinstance(prev_repo, str) and prev_repo.lower() != repo_lower)
            or (isinstance(base_repo, str) and base_repo.lower() != repo_lower)
        ):
            return False
        found = loam_plugins.read_folder(folder, pid)
        files = review.snapshot(folder, pid)
        decl = loam_plugins.declaration(found["manifest"], found["has"])
        same_prev_repo = bool(isinstance(prev_repo, str) and prev_repo.lower() == repo_lower)
        same_base_repo = bool(isinstance(base_repo, str) and base_repo.lower() == repo_lower)
        prev_was_market = bool(
            (same_prev_repo and (
                (previous.get("source") or {}).get("via") == "market"
                or previous.get("update_via") == "market"
            ))
            or (same_base_repo and ((record.get("base") or {}).get("source") or {}).get("via") == "market")
        )
        via = (
            "market"
            if (prev_was_market or listed_in_market
                or _listed_for_repo(pid, repository, allow_remote=allow_remote_catalog))
            else "link"
        )
        source = {
            "kind": "link",
            "via": via,
            "repo": repository,
            "path": "",
            "ref": tag,
            "ref_kind": "tag",
            "commit": commit,
            "url": f"https://github.com/{repository}/tree/{commit}",
        }
        line = dict(previous) if isinstance(previous, dict) else {}
        if is_copy and "underlay" not in line:
            line["underlay"] = dict(previous) if isinstance(previous, dict) else {}
        line.pop("confirmed", None)
        line.pop("updates_paused", None)
        line.pop("update_consent", None)
        if via == "market" or not same_prev_repo:
            line.pop("update_via", None)
        if line.get("skipped_versions"):
            if not same_prev_repo:
                line.pop("skipped_versions", None)
            else:
                pub_key = loam_plugin_updates.version_key(version)
                kept = [
                    v for v in line["skipped_versions"]
                    if isinstance(v, str) and pub_key and loam_plugin_updates.version_key(v) > pub_key
                ]
                if kept:
                    line["skipped_versions"] = kept
                else:
                    line.pop("skipped_versions", None)
        line.update(
            source=source,
            version=version,
            files=files,
            declaration=decl,
            auto_update=previous.get("auto_update", True) if isinstance(previous, dict) else True,
        )
        line.setdefault("installed_at", loam_plugins._now())
        line.setdefault("installed_by", lc.OWNER_ID)
        data["plugins"][pid] = line
        if isinstance(previous, dict):
            old_commit = (previous.get("source") or {}).get("commit")
            if old_commit:
                commits_to_withdraw.add(str(old_commit))
        if isinstance(record, dict):
            if record.get("told"):
                commits_to_withdraw.add(str(record["told"]))
            offer_commit = ((record.get("offer") or {}).get("source") or {}).get("commit")
            if offer_commit:
                commits_to_withdraw.add(str(offer_commit))
            base_commit = ((record.get("base") or {}).get("source") or {}).get("commit")
            if base_commit:
                commits_to_withdraw.add(str(base_commit))
            if not is_copy or not base_repo or base_repo.lower() == repo_lower:
                data.get("copies", {}).pop(pid, None)
        loam_plugins._save_list(data)

    isolated_plugins = loam_plugins.yours_root().resolve() != lc.PLUGINS.resolve()
    commits_to_withdraw.update(_clear_cached_update(pid, isolated_plugins=isolated_plugins))
    try:
        if not (isolated_plugins and loam_attention._is_live_state()):
            loam_attention.withdraw_prefix(f"plugin-updates:{pid}-")
            review.withdraw(pid, commits_to_withdraw)
    except Exception:  # noqa: BLE001 -- best-effort cleanup, never fail share
        pass
    return True


def share(pid: str, repository: str, public: bool = False) -> dict:
    """Push the plugin ``pid`` from the owner's plugins folder to the root of
    ``repository`` (owner/name) at the tag ``v<version>``, creating the
    repository when missing (private by default, or public only when
    ``public=True``), and answer its link."""
    import loam_github  # noqa: PLC0415
    import loam_plugins  # noqa: PLC0415
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repository or ""):
        raise ShareError(f"{repository!r} is not a repository: owner/name")
    if not ID.fullmatch(pid or ""):
        raise ShareError(f"{pid!r} is not a plugin id")
    folder = loam_plugins.copy_folder(pid)
    if not folder.is_dir():
        folder = loam_plugins.yours_root() / pid
    if not folder.is_dir():
        raise ShareError(f"there is no plugin {pid!r} in the plugins folder "
                         f"({loam_plugins.yours_root()})")
    try:
        manifest = loam_plugins.read_folder(folder, pid)["manifest"]
    except loam_plugins.ManifestError as exc:
        raise ShareError(f"{pid} is not a plugin yet: {exc}") from None
    version = manifest["version"]
    tag = f"v{version}"
    message = f"{manifest.get('name') or pid} {version}"
    _check_share_text(pid, tag, message)
    desc = " ".join((manifest.get("description") or "").split())[:300]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    repo_info, created = None, False
    local_override = bool(os.environ.get("LOAM_SHARE_GIT_BASE"))
    if not local_override:
        repo_info, created = _ensure_share_repo(repository, description=desc, public=public)
        helper = loam_github.helper_env(repository)
        if not helper:
            raise ShareError("GitHub is not connected on this install: open Settings › "
                             "Connections › GitHub and choose Add account, then try again.")
        env.update(helper)
    identity = _share_identity(repository)
    ident, env = _share_git_env(env, identity)
    remote = f"{_share_base()}{repository}.git"
    work = Path(tempfile.mkdtemp(prefix="loam-share-"))
    try:
        got = _share_git(["clone", "--quiet", remote, str(work / "repo")], None, env)
        if got.returncode:
            hint = ("" if local_override else
                    " (check GitHub access in Settings › Connections › GitHub)")
            raise ShareError(f"{repository} could not be read: "
                             f"{(got.stderr or got.stdout).strip()[-300:]}{hint}")
        repo = work / "repo"
        tags = _share_git(["ls-remote", "--tags", "origin", f"refs/tags/{tag}"], repo, env)
        exists = bool(tags.stdout.strip())
        if not _share_git(["rev-parse", "-q", "--verify", "HEAD"], repo, env).returncode == 0:
            _share_git(["checkout", "-q", "-b", "main"], repo, env)
        if exists:
            done = _share_git(["checkout", "-q", "--detach", f"refs/tags/{tag}"], repo, env)
            if done.returncode:
                raise ShareError(f"Could not read the existing tag {tag}. Retry sharing.")
        existing_plugins = loam_plugins.plugin_folders(repo)
        if len(existing_plugins) > 1:
            shown = ", ".join(existing_plugins[:6]) + ("…" if len(existing_plugins) > 6 else "")
            raise ShareError(
                f"{repository} holds {len(existing_plugins)} plugins ({shown}). "
                f"Loam supports one plugin per repository, at its root; share {pid} "
                "to a repository of its own.")
        if len(existing_plugins) == 1:
            rel = existing_plugins[0]
            try:
                existing_id = loam_plugins.read_folder(
                    repo / rel if rel else repo, None)["manifest"]["id"]
            except loam_plugins.ManifestError:
                existing_id = None
            if existing_id and existing_id != pid:
                raise ShareError(
                    f"{repository} already holds the plugin {existing_id!r}. Loam "
                    f"supports one plugin per repository; share {pid} to a repository "
                    "of its own.")
        for item in list(repo.iterdir()):
            if item.name == ".git":
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        shutil.copytree(folder, repo, dirs_exist_ok=True,
                        ignore=loam_plugins.ignore_managed_venvs(folder, extra=(".git", "__pycache__")))
        if _share_git(["add", "-A"], repo, env).returncode:
            raise ShareError("Could not stage the plugin files for sharing.")
        if _share_git(["diff", "--cached", "--quiet"], repo, env).returncode:
            if exists:
                raise ShareError(f"{repository} already has the tag {tag} with different files: "
                                 "raise the plugin’s version to share these changes")
            done = _share_git([*ident, "commit", "-q", "-m", message], repo, env)
            if done.returncode:
                raise ShareError(f"the commit failed: {done.stderr.strip()[-300:]}")
        if not exists:
            tagged = _share_git([*ident, "tag", "-a", tag, "-m", message], repo, env)
            if tagged.returncode:
                raise ShareError(f"Could not tag {repository} at {tag}.")
            _verify_share_push(repo, tag, identity, env)
            branch = _share_git(["symbolic-ref", "--short", "HEAD"], repo, env).stdout.strip() or "main"
            pushed = _share_git(["push", "--quiet", "origin", f"HEAD:refs/heads/{branch}",
                                 f"refs/tags/{tag}"], repo, env)
            if pushed.returncode:
                raise ShareError(f"the push to {repository} failed: "
                                 f"{(pushed.stderr or pushed.stdout).strip()[-300:]}")
        commit = _share_git(["rev-parse", "HEAD"], repo, env).stdout.strip()
        if not local_override:
            import loam_market_asset
            import loam_github_app
            import http.client
            try:
                loam_market_asset.publish(repository, tag, pid, repo, commit, work)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError, http.client.HTTPException,
                    loam_github.GitHubError, loam_github_app.IntegrationError) as exc:
                raise ShareError(f"The tag {tag} exists. Retry the same share to finish its release "
                                 f"file ({exc}).") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if local_override:
        repo_public = None
    elif isinstance(repo_info, dict) and isinstance(repo_info.get("private"), bool):
        repo_public = not repo_info["private"]
    else:
        repo_public = is_public(repository)
    out = {"id": pid, "version": version, "repo": repository, "tag": tag, "commit": commit,
           "link": f"https://github.com/{repository}/tree/{tag}", "public": repo_public,
           "created": created}
    listed_in_market = False
    if repo_public is True and submit_url():
        try:
            existing = existing_listing(pid)
            existing_repo = _repo_of_listing(existing)
            if existing_repo and existing_repo.lower() == repository.lower():
                listed_in_market = True
                out["market_submit"] = submit(out["link"], timeout=8)
        except Exception as exc:  # noqa: BLE001 -- best-effort, never fail share
            out["market_submit"] = {"state": "unreachable", "error": str(exc)}
    _record_share_baseline(
        pid, folder, repository, tag, commit, version,
        listed_in_market=listed_in_market,
        allow_remote_catalog=not local_override,
    )
    return out
