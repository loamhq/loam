"""App-icon shortcut choices and ordering for Loam's PWA manifest.

Android launchers show up to 4 shortcuts when long-pressing an installed app's
icon; desktop Chromium (Windows Jump Lists, macOS Dock, Linux) supports up to
10. With no saved choice, Loam fills up to 4 slots automatically: Loam's own
shortcuts first (core + shipped built-ins), then non-app extensions, then
installable app plugins (which always carry their own shortcuts on their own
installed app icons).

State lives at ``<state>/broker/shortcuts.json`` beside ``appearance.json``.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from loam_appearance import path as appearance_path

PHONE_LIMIT = 4
DESKTOP_LIMIT = 10
KEY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[a-z][a-z0-9-]{0,30}$")

CORE_SHORTCUTS: tuple[dict, ...] = (
    {
        "key": "loam.new-thread",
        "source": "loam",
        "source_name": "Loam",
        "id": "new-thread",
        "name": "New thread",
        "short_name": "New thread",
        "description": "Start a new chat",
        "url": "/?shortcut=loam.new-thread",
        "icon_base": "/shortcut-icons/loam/new-thread",
        "is_app": False,
    },
)


def path() -> Path:
    return appearance_path().with_name("shortcuts.json")


def read_config() -> dict:
    """Read raw persisted shortcut configuration.

    Returns ``{"enabled": None}`` when no custom selection has been saved
    (automatic default), or ``{"enabled": [<key>, ...]}`` when customized.
    """
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {"enabled": None}
    if not isinstance(raw, dict):
        return {"enabled": None}
    enabled = raw.get("enabled")
    if enabled is None:
        return {"enabled": None}
    if not isinstance(enabled, list):
        return {"enabled": None}
    clean: list[str] = []
    seen: set[str] = set()
    for item in enabled:
        if isinstance(item, str) and KEY_RE.match(item) and item not in seen:
            seen.add(item)
            clean.append(item)
            if len(clean) >= DESKTOP_LIMIT:
                break
    return {"enabled": clean}


def _tier(plugin: dict) -> int:
    if plugin.get("layer") == "shipped":
        return 1
    kind = plugin.get("kind") or []
    if "app" in kind:
        return 3
    return 2


def _loam_shortcut_url(plugin: dict, entry: dict) -> str:
    pid = plugin["id"]
    sid = entry["id"]
    if entry.get("url"):
        return entry["url"]
    kind = plugin.get("kind") or []
    has = plugin.get("has") or {}
    if "app" in kind and not has.get("page_main"):
        return f"/x/{pid}/?shortcut={pid}.{sid}"
    return f"/?shortcut={pid}.{sid}"


def available(plugins: list[dict] | None = None) -> list[dict]:
    """Every shortcut currently available for Loam's icon, in default priority order."""
    import loam_contributions as contrib  # noqa: PLC0415
    import loam_plugins  # noqa: PLC0415

    if plugins is None:
        plugins = loam_plugins.listing().get("plugins") or []

    out = [dict(item) for item in CORE_SHORTCUTS]
    candidates = [
        row for row in plugins
        if isinstance(row, dict)
        and isinstance(row.get("id"), str)
        and row.get("effective") is True
        and row.get("on") is True
        and not row.get("broken")
        and ((row.get("contributes") or {}).get("web.shortcut"))
    ]
    candidates.sort(key=lambda r: (_tier(r), r["id"]))

    seen_keys = {item["key"] for item in out}
    for row in candidates:
        pid = row["id"]
        entries = row.get("active_shortcuts")
        if entries is None:
            entries = contrib.active_shortcuts(row)
        kind = row.get("kind") or []
        is_app = "app" in kind
        source_name = row.get("name") or pid
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            sid = entry.get("id")
            name = entry.get("name")
            if not isinstance(sid, str) or not isinstance(name, str) or not name.strip():
                continue
            key = f"{pid}.{sid}"
            if key in seen_keys or not KEY_RE.match(key):
                continue
            seen_keys.add(key)
            item = {
                "key": key,
                "source": pid,
                "source_name": source_name,
                "id": sid,
                "name": name.strip(),
                "url": _loam_shortcut_url(row, entry),
                "icon_base": f"/shortcut-icons/plugin/{pid}/{sid}",
                "is_app": is_app,
            }
            if entry.get("short_name"):
                item["short_name"] = entry["short_name"]
            if entry.get("description"):
                item["description"] = entry["description"]
            out.append(item)
    return out


def read(plugins: list[dict] | None = None) -> dict:
    """Resolved shortcuts state for Settings › Shortcuts and /manifest.webmanifest."""
    avail = available(plugins)
    cfg = read_config()
    enabled = cfg["enabled"]

    if enabled is None:
        customized = False
        active_keys = [item["key"] for item in avail[:PHONE_LIMIT]]
    else:
        customized = True
        avail_map = {item["key"]: item for item in avail}
        active_keys = [k for k in enabled if k in avail_map][:DESKTOP_LIMIT]

    active_set = set(active_keys)
    by_key = {item["key"]: item for item in avail}
    ordered: list[dict] = []
    for idx, key in enumerate(active_keys, start=1):
        ordered.append({**by_key[key], "on": True, "rank": idx})
    for item in avail:
        if item["key"] not in active_set:
            ordered.append({**item, "on": False, "rank": None})

    return {
        "customized": customized,
        "enabled": list(enabled) if enabled is not None else None,
        "active": active_keys,
        "limits": {"phone": PHONE_LIMIT, "desktop": DESKTOP_LIMIT},
        "shortcuts": ordered,
    }


def update(patch: dict, plugins: list[dict] | None = None) -> dict:
    """Persist ``{"enabled": null | [<key>, ...]}`` and return the resolved state."""
    if not isinstance(patch, dict) or set(patch.keys()) != {"enabled"}:
        raise ValueError("Provide only `enabled` (null for defaults, or a list of shortcut keys).")
    raw = patch["enabled"]
    target = path()
    if raw is None:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        return read(plugins)

    if not isinstance(raw, list):
        raise ValueError("`enabled` must be null or a list of shortcut keys.")
    clean: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not KEY_RE.match(item):
            raise ValueError(f"Invalid shortcut key: {item!r}.")
        if item not in seen:
            seen.add(item)
            clean.append(item)
    if len(clean) > DESKTOP_LIMIT:
        raise ValueError(f"At most {DESKTOP_LIMIT} shortcuts can be enabled.")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                     prefix=".shortcuts-", delete=False) as fh:
        temporary = fh.name
        try:
            fh.write(json.dumps({"enabled": clean}, indent=2) + "\n")
            fh.close()
            os.replace(temporary, target)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    return read(plugins)
