"""Resolve shared provider keys for plugins that declare the provider. A plugin's own
key takes precedence. Store credentials in restricted local state and return only
metadata to settings clients.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import loam_config as lc

# ---------------------------------------------------------------------------
# The providers Loam knows
# ---------------------------------------------------------------------------

# `shown`: drawn in API keys even before any plugin declares it, because a
# person setting up Loam reaches for these first. The rest appear once a
# plugin in either layer declares them or a key is saved.
PROVIDERS: dict[str, dict] = {
    "openai": {"name": "OpenAI", "shown": True, "check": "openai",
               "where": "https://platform.openai.com/api-keys",
               "fields": [{"name": "OPENAI_API_KEY", "label": "API key", "secret": True}]},
    "google": {"name": "Google Gemini", "shown": True, "check": "gemini",
               "where": "https://aistudio.google.com/apikey",
               "fields": [{"name": "GEMINI_API_KEY", "label": "API key", "secret": True}]},
    "fireworks": {"name": "Fireworks AI", "shown": True, "check": "fireworks",
                  "where": "https://app.fireworks.ai/settings/users/api-keys",
                  "fields": [{"name": "FIREWORKS_API_KEY", "label": "API key", "secret": True}],
                  "core_users": [{"id": "opencode", "name": "OpenCode",
                                  "why": "Runs open-source models through OpenCode"}]},
}

PROVIDER_ID = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
FIELD_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
KEYS_MAX = 8                 # providers one plugin may declare
WHY_MAX, LABEL_MAX = 300, 60
VALUE_MAX = 4096
JSON_VALUE_MAX = 8192
FIELD_FORMATS = ("text", "json")
SECRET_JSON_KEY_RE = re.compile(r"secret|private_key|token|password", re.I)
PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")


class KeyError_(Exception):
    """A refusal, said in a sentence for the person or the agent."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# The manifest field: `keys:`
# ---------------------------------------------------------------------------

def keys_of(value, warnings: list[str], plugin_id: str | None = None) -> list[dict]:
    """A manifest's ``keys:`` into ``[{provider, name, why, optional,
    fields}]``. A provider Loam knows takes its fields from Loam; another
    must say its own ``name`` and ``fields``. Raises ValueError for anything
    that makes the manifest wrong."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("`keys` is a list of providers, like "
                         "`keys: [{provider: openai, why: makes the images}]`")
    if len(value) > KEYS_MAX:
        raise ValueError(f"`keys` names at most {KEYS_MAX} providers")
    out, seen = [], set()
    for i, raw in enumerate(value, 1):
        if isinstance(raw, str):
            raw = {"provider": raw}
        if not isinstance(raw, dict):
            raise ValueError(f"keys: entry {i} is a mapping with `provider` and `why`")
        pid = raw.get("provider")
        if not isinstance(pid, str) or not PROVIDER_ID.match(pid):
            raise ValueError(f"keys: entry {i}'s `provider` is a short id in lower "
                             f"case, like openai or google")
        if pid in seen:
            raise ValueError(f"keys: {pid} is named twice")
        seen.add(pid)
        why = raw.get("why")
        if why is None:
            warnings.append(f"keys: {pid} says no `why`; the person is shown none")
            why = ""
        if not isinstance(why, str) or len(why) > WHY_MAX:
            raise ValueError(f"keys: {pid}'s `why` is a sentence of at most {WHY_MAX} "
                             f"characters")
        optional = raw.get("optional", False)
        if not isinstance(optional, bool):
            raise ValueError(f"keys: {pid}'s `optional` is true or false")
        known = PROVIDERS.get(pid)
        if known is not None:
            if "fields" in raw or "name" in raw:
                warnings.append(f"keys: {pid} is a provider Loam knows; its own name "
                                f"and fields are used, not the manifest's")
            fields = [dict(f) for f in known["fields"]]
            name = known["name"]
        else:
            name = raw.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > LABEL_MAX:
                raise ValueError(f"keys: {pid} is not a provider Loam knows, so it "
                                 f"needs a `name` (at most {LABEL_MAX} characters) "
                                 f"and its `fields`")
            name = name.strip()
            fields = _fields_of(pid, raw.get("fields"))
        out.append({"provider": pid, "name": name, "why": why.strip(),
                    "optional": optional, "fields": fields})
    return out


def _fields_of(pid: str, value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 4:
        raise ValueError(f"keys: {pid}'s `fields` is a list of 1 to 4 names, like "
                         f"`fields: [{{name: {pid.upper().replace('-', '_')}_API_KEY, "
                         f"label: API key}}]`")
    out = []
    for f in value:
        if isinstance(f, str):
            f = {"name": f}
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) \
                or not FIELD_NAME.match(f["name"]):
            raise ValueError(f"keys: {pid}'s fields are names in capitals, like "
                             f"REPLICATE_API_TOKEN")
        label = f.get("label") or "API key"
        if not isinstance(label, str) or len(label) > LABEL_MAX:
            raise ValueError(f"keys: {pid}'s {f['name']} label is at most {LABEL_MAX} "
                             f"characters")
        secret = f.get("secret", True)
        optional = f.get("optional", False)
        if not isinstance(secret, bool) or not isinstance(optional, bool):
            raise ValueError(f"keys: {pid}'s {f['name']}: `secret` and `optional` "
                             f"are true or false")
        fmt = f.get("format")
        if fmt is not None and (not isinstance(fmt, str) or fmt not in FIELD_FORMATS):
            raise ValueError(f"keys: {pid}'s {f['name']}: `format` must be "
                             f"{' or '.join(FIELD_FORMATS)}")
        row = {"name": f["name"], "label": label, "secret": secret,
               "optional": optional}
        if fmt == "json":
            row["format"] = "json"
        out.append(row)
    names = [f["name"] for f in out]
    if len(set(names)) != len(names):
        raise ValueError(f"keys: {pid} names a field twice")
    return out


def declaration_of(keys: list[dict]) -> list[dict]:
    """What the install question shows: provider, its name, why, optional."""
    return [{"provider": k["provider"], "name": k["name"], "why": k["why"],
             **({"optional": True} if k["optional"] else {})} for k in keys]



def _load_local_providers() -> dict[str, dict]:
    """The host config can register providers for its own plugins."""
    out = {}
    for pid, raw in lc.get("keys.providers", {}).items():
        if pid in PROVIDERS or not PROVIDER_ID.fullmatch(pid):
            raise ValueError(f"keys.providers: invalid or reserved provider {pid}")
        name = raw["name"]
        fields = _fields_of(pid, raw["fields"])
        command = raw.get("check_command")
        if command and (not isinstance(command, list)
                        or not all(isinstance(arg, str) and arg for arg in command)
                        or not Path(command[0]).is_absolute()):
            raise ValueError(f"keys.providers.{pid}: check_command must start with an absolute path")
        projects = raw.get("projects", False)
        if projects and (len(fields) != 1 or fields[0].get("optional")
                         or not fields[0]["secret"]):
            raise ValueError(f"keys.providers.{pid}: project keys require a single secret field")
        note = raw.get("note")
        if note is not None:
            if not isinstance(note, str) or len(note.strip()) > 500:
                raise ValueError(f"keys.providers.{pid}: note must be a string of at most 500 characters")
            note = note.strip() or None
        out[pid] = {"name": name, "fields": fields, "where": raw.get("where"),
                    "note": note, "check_command": command, "projects": projects}
    return out


PROVIDERS.update(_load_local_providers())


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _state() -> Path:
    import loam_plugin_servers  # noqa: PLC0415
    return loam_plugin_servers.state_dir()


def keys_dir() -> Path:
    return _state() / "keys"


def _private(pid: str) -> Path:
    return _state() / "private" / pid


def _read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep and k.strip() and not k.strip().startswith("#"):
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            out[k.strip()] = val
    return out


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _write_env(path: Path, values: dict[str, str], keep_other: bool = True,
               drop: set[str] | None = None) -> None:
    """Rewrite ``path`` with ``values`` set and ``drop`` removed, keeping
    every other line as it was (comments included)."""
    lines: list[str] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            k = line.partition("=")[0].strip()
            if k in values or (drop and k in drop) or not keep_other:
                continue
            lines.append(line)
    except OSError:
        pass
    lines += [f"{k}={v}" for k, v in values.items()]
    if not any(l.strip() and not l.strip().startswith("#") for l in lines):
        try:
            path.unlink()
        except OSError:
            pass
        return
    _write_private(path, "".join(f"{l}\n" for l in lines))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _checks_path() -> Path:
    return keys_dir() / "checks.json"


def _custom_path() -> Path:
    return keys_dir() / "custom.json"


def _custom_providers() -> dict[str, dict]:
    try:
        data = json.loads(_custom_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for pid, raw in data.items():
        if not isinstance(pid, str) or not PROVIDER_ID.fullmatch(pid) or not isinstance(raw, dict):
            continue
        name = raw.get("name")
        fields = raw.get("fields")
        if not isinstance(name, str) or not name.strip() or not isinstance(fields, list) or not fields:
            continue
        clean_fields = [f for f in fields if isinstance(f, dict) and isinstance(f.get("name"), str)
                        and FIELD_NAME.fullmatch(f["name"])]
        if not clean_fields:
            continue
        out[pid] = {
            "id": pid,
            "name": name.strip()[:LABEL_MAX],
            "fields": [{"name": f["name"], "label": str(f.get("label") or "Key")[:LABEL_MAX],
                        "secret": bool(f.get("secret", True)),
                        **({"optional": True} if f.get("optional") else {}),
                        **({"format": f["format"]} if f.get("format") in FIELD_FORMATS else {})}
                       for f in clean_fields],
            "note": raw.get("note") if isinstance(raw.get("note"), str) else "Saved from a thread card.",
            "custom": True,
        }
    return out


def _save_custom_provider(pid: str, entry: dict | None) -> None:
    data = _custom_providers()
    if entry is None:
        if data.pop(pid, None) is None:
            return
    else:
        data[pid] = entry
    if not data:
        try:
            _custom_path().unlink()
        except OSError:
            pass
        return
    _write_private(_custom_path(), json.dumps(data, indent=2, sort_keys=True) + "\n")


def _checks() -> dict:
    try:
        data = json.loads(_checks_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _record(slot: str, rec: dict | None) -> None:
    data = _checks()
    if rec is None:
        if data.pop(slot, None) is None:
            return
    else:
        data[slot] = rec
    _write_private(_checks_path(), json.dumps(data, indent=2, sort_keys=True) + "\n")


def _secrets_env() -> Path:
    return Path(os.environ.get("LOAM_SECRETS_FILE") or lc.SECRETS_ENV)


# ---------------------------------------------------------------------------
# Who declares what
# ---------------------------------------------------------------------------

def _rows() -> list[dict]:
    import loam_plugins  # noqa: PLC0415
    return [r for r in loam_plugins._rows() if r.get("effective") and not r.get("broken")]


def declared_by(rows: list[dict] | None = None) -> dict[str, list[dict]]:
    """``{provider: [{id, name, on, optional, why, fields}]}`` for every
    plugin in force (on or off) that declares it."""
    out: dict[str, list[dict]] = {}
    for row in _rows() if rows is None else rows:
        for k in row.get("keys") or []:
            out.setdefault(k["provider"], []).append(
                {"id": row["id"], "name": row.get("name") or row["id"],
                 "on": bool(row.get("on")), "optional": k["optional"],
                 "why": k["why"], "fields": k["fields"], "provider_name": k["name"]})
    return out


def provider(pid: str, rows: list[dict] | None = None) -> dict:
    """A provider's definition: Loam's own, or the first declaring plugin's."""
    if pid in PROVIDERS:
        p = PROVIDERS[pid]
        return {"id": pid, "name": p["name"], "fields": p["fields"],
                "check": p.get("check"), "check_command": p.get("check_command"),
                "where": p.get("where"), "note": p.get("note"),
                "shown": bool(p.get("shown")),
                "projects": bool(p.get("projects"))}
    users = declared_by(rows).get(pid) or []
    if users:
        return {"id": pid, "name": users[0]["provider_name"], "fields": users[0]["fields"],
                "check": None, "where": None, "shown": False}
    custom = _custom_providers().get(pid)
    if custom:
        return {"id": pid, "name": custom["name"], "fields": custom["fields"],
                "check": None, "where": None, "note": custom.get("note"),
                "shown": False, "custom": True}
    raise KeyError_(f"no provider {pid!r}: Loam knows "
                    f"{', '.join(sorted(PROVIDERS))}, and no plugin here declares "
                    f"another", 404)


def plugin_keys(plugin_id: str, rows: list[dict] | None = None) -> list[dict]:
    """The providers ``plugin_id`` declared (its manifest's ``keys``)."""
    for row in _rows() if rows is None else rows:
        if row["id"] == plugin_id:
            return row.get("keys") or []
    raise KeyError_(f"no plugin {plugin_id!r} on this box", 404)


def _required(fields: list[dict]) -> list[str]:
    return [f["name"] for f in fields if not f.get("optional")]


def _complete(values: dict[str, str], fields: list[dict]) -> bool:
    return all(values.get(n) for n in _required(fields))


def _pick(values: dict[str, str], fields: list[dict]) -> dict[str, str]:
    return {f["name"]: values[f["name"]] for f in fields if values.get(f["name"])}


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def shared_values(pid: str, fields: list[dict]) -> dict[str, str]:
    return _pick(_read_env(keys_dir() / f"{pid}.env"), fields)


def own_values(plugin_id: str, fields: list[dict]) -> dict[str, str]:
    return _pick(_read_env(_private(plugin_id) / "secrets.env"), fields)


def box_values(fields: list[dict]) -> dict[str, str]:
    return _pick(_read_env(_secrets_env()), fields)


def shared_source(pid: str, fields: list[dict]) -> str | None:
    """``saved`` (API keys), ``box`` (the box's own secrets file), or None."""
    if _complete(shared_values(pid, fields), fields):
        return "saved"
    if _complete(box_values(fields), fields):
        return "box"
    return None


def shared_secret(pid: str, field: str | None = None) -> tuple[str | None, str | None]:
    """The shared secret value for a known or custom saved provider ``pid``, and
    its source (``saved``, ``box``, or None). Never raises for a missing key."""
    prov = PROVIDERS.get(pid) or _custom_providers().get(pid)
    if not prov:
        return None, None
    fields = prov["fields"]
    name = field or fields[0]["name"]
    source = shared_source(pid, fields)
    if source == "saved":
        return shared_values(pid, fields).get(name), "saved"
    if source == "box":
        return box_values(fields).get(name), "box"
    return None, None


def _shared_only(provider_id: str) -> bool:
    return bool(PROVIDERS.get(provider_id, {}).get("projects"))


def resolve(plugin_id: str, pid: str, fields: list[dict]) -> tuple[dict[str, str], str | None]:
    """The values ``plugin_id`` gets for provider ``pid``, and where they come
    from: ``own``, ``saved`` (shared), ``box``, or nothing."""
    own = {} if _shared_only(pid) else own_values(plugin_id, fields)
    if _complete(own, fields):
        return own, "own"
    shared = shared_values(pid, fields)
    if _complete(shared, fields):
        return shared, "saved"
    if _shared_only(pid):
        return {}, None
    box = box_values(fields)
    if _complete(box, fields):
        return box, "box"
    return {}, None


def secret_for(plugin_id: str, name: str, rows: list[dict] | None = None) -> str | None:
    """One field's value for a plugin, or None when it declared no provider
    with that field. Used by loam_contributions.secret_for."""
    try:
        keys = plugin_keys(plugin_id, rows)
    except KeyError_:
        return None
    for k in keys:
        if any(f["name"] == name for f in k["fields"]):
            values, _ = resolve(plugin_id, k["provider"], k["fields"])
            return values.get(name)
    return None


def declares_field(plugin_id: str, name: str, rows: list[dict] | None = None) -> bool:
    try:
        return any(f["name"] == name for k in plugin_keys(plugin_id, rows)
                   for f in k["fields"])
    except KeyError_:
        return False


# ---------------------------------------------------------------------------
# What a plugin's process reads: <private>/keys.env
# ---------------------------------------------------------------------------

def keys_file(plugin_id: str) -> Path:
    return _private(plugin_id) / "keys.env"


def _broken_ids() -> set[str]:
    import loam_plugins  # noqa: PLC0415
    return {r["id"] for r in loam_plugins._rows() if r.get("broken")}


def sync(rows: list[dict] | None = None) -> list[str]:
    """Write each declaring plugin's ``keys.env`` from what is in force now,
    and remove the file of a plugin that declares none. A plugin still
    installed whose manifest is broken keeps its existing file until it
    parses again. Answers the ids whose file changed. Cheap, idempotent:
    run after any change and on reconcile."""
    if rows is None:
        import loam_plugins  # noqa: PLC0415
        all_rows = loam_plugins._rows()
        rows = [r for r in all_rows if r.get("effective") and not r.get("broken")]
        broken = {r["id"] for r in all_rows if r.get("broken")}
    else:
        broken = _broken_ids()
    changed = []
    seen = set()
    for row in rows:
        seen.add(row["id"])
        path = keys_file(row["id"])
        keys = row.get("keys") or []
        if not keys:
            if path.exists():
                path.unlink()
                changed.append(row["id"])
            continue
        lines = [f"# Written by Loam for {row['id']}: the keys it declared (keys: in "
                 f"its PLUGIN.md), resolved. Rewritten on every change; do not edit."]
        for k in keys:
            values, source = resolve(row["id"], k["provider"], k["fields"])
            lines.append(f"# {k['provider']}: {source or 'no key'}")
            lines += [f"{n}={v}" for n, v in values.items()]
        text = "".join(f"{l}\n" for l in lines)
        try:
            if path.read_text(encoding="utf-8") == text:
                continue
        except OSError:
            pass
        _write_private(path, text)
        changed.append(row["id"])
    # A plugin removed from both layers leaves no keys behind it; one still
    # installed with a broken manifest keeps its keys.env until it parses again.
    private = _state() / "private"
    try:
        for folder in private.iterdir():
            if (folder.name not in seen and folder.name not in broken
                    and (folder / "keys.env").exists()):
                (folder / "keys.env").unlink()
                changed.append(folder.name)
    except OSError:
        pass
    return changed


def adopt(rows: list[dict] | None = None) -> list[str]:
    """Plugins that kept a key of their own before shared keys: when a
    provider has no shared key yet, the first such key becomes the shared
    one and leaves the plugin; a plugin's own key equal to the shared one is
    dropped as a duplicate. A different one stays, as that plugin's own.
    Answers what it did, in sentences for the log. Idempotent."""
    rows = _rows() if rows is None else rows
    did = []
    checks = _checks()
    for pid, users in sorted(declared_by(rows).items()):
        fields = users[0]["fields"] if pid not in PROVIDERS else PROVIDERS[pid]["fields"]
        if _shared_only(pid):
            continue
        for u in users:
            own = own_values(u["id"], fields)
            # A key given through "use a different key" is a choice, never
            # adopted: only a key from before shared keys has no record.
            if not _complete(own, fields) or f"{pid}@{u['id']}" in checks:
                continue
            shared = shared_values(pid, fields)
            if not _complete(shared, fields):
                _write_env(keys_dir() / f"{pid}.env", own)
                _write_env(_private(u["id"]) / "secrets.env", {}, drop=set(own))
                did.append(f"{u['id']}'s own {pid} key became the shared one")
            elif shared == own:
                _write_env(_private(u["id"]) / "secrets.env", {}, drop=set(own))
                did.append(f"{u['id']}'s own {pid} key was the shared one; dropped")
    return did


# ---------------------------------------------------------------------------
# What API keys shows
# ---------------------------------------------------------------------------

def _shown_values(fields: list[dict], values: dict[str, str]) -> dict[str, str]:
    """A field that is not secret (an account email, a token's id) may be
    shown; a secret one is shown as its last four characters at most."""
    out = {}
    for f in fields:
        v = values.get(f["name"])
        if not v:
            continue
        if not f.get("secret", True):
            out[f["name"]] = v
        elif f.get("format") == "json":
            out[f["name"]] = "set"
        else:
            out[f["name"]] = f"…{v[-4:]}" if len(v) >= 16 else "set"
    return out


def listing(*, include: str | None = None) -> dict:
    """``GET /v1/keys``: every provider worth drawing, its key's state, and
    the plugins that use it. Never a whole secret value."""
    rows = _rows()
    adopt(rows)
    users = declared_by(rows)
    checks = _checks()
    ids = [p for p, d in PROVIDERS.items() if d.get("shown")]
    custom = _custom_providers()
    saved_providers = {f.stem for f in keys_dir().glob("*.env")}
    if include:
        saved_providers.add(include)
    saved_providers.update(pid for pid, prov in PROVIDERS.items()
                           if prov.get("projects") and _project_dir(pid).is_dir())
    ids += sorted(p for p in set(users) | saved_providers | set(custom)
                  if p not in ids and (p in PROVIDERS or p in users or p in custom))
    out = []
    for pid in ids:
        prov = provider(pid, rows)
        fields = prov["fields"]
        source = shared_source(pid, fields)
        values = (shared_values(pid, fields) if source == "saved"
                  else box_values(fields) if source == "box" else {})
        plugins = []
        for u in users.get(pid, []):
            _, used = resolve(u["id"], pid, fields)
            plugins.append({"id": u["id"], "name": u["name"], "on": u["on"],
                            "why": u["why"], "optional": u["optional"],
                            "uses": "own" if used == "own" else "shared",
                            "has_key": used is not None,
                            "checked": checks.get(f"{pid}@{u['id']}"),
                            **({"shared_only": True} if _shared_only(pid) else {})})
        core_users = [dict(u) for u in (PROVIDERS.get(pid, {}).get("core_users") or ())]
        out.append({"id": pid, "name": prov["name"], "where": prov["where"],
                    **({"note": prov["note"]} if prov.get("note") else {}),
                    "checks": bool(prov["check"] or prov.get("check_command")),
                    "fields": [{k: f[k] for k in ("name", "label", "secret")}
                               | ({"optional": True} if f.get("optional") else {})
                               | ({"format": f["format"]} if f.get("format") else {})
                               for f in fields],
                    "set": source is not None, "source": source,
                    "shown": _shown_values(fields, values) if not prov.get("projects") else {},
                    "checked": checks.get(pid) if source else None,
                    "refused": checks.get(f"{pid}:refused"),
                    "plugins": plugins,
                    **({"core_users": core_users} if core_users else {}),
                    **({"projects": _projects(pid)} if prov.get("projects") else {})})
    return {"providers": out}


def one(pid: str) -> dict:
    for p in listing(include=pid)["providers"]:
        if p["id"] == pid:
            return p
    provider(pid)          # raises the 404 sentence
    raise KeyError_(f"no provider {pid!r}", 404)


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------

def _clean(fields: list[dict], body) -> dict[str, str]:
    """A pasted key, as ``{"value": …}`` for a one-field provider or
    ``{"values": {NAME: …}}``, into the field values. Raises with a sentence."""
    if not isinstance(body, dict):
        raise KeyError_("send the key as {\"value\": \"…\"}")
    raw = body.get("values")
    if raw is None and "value" in body:
        secret_fields = [f for f in fields if f.get("secret", True)]
        if len(fields) == 1 or len(secret_fields) == 1 and not _required(
                [f for f in fields if f is not secret_fields[0]]):
            raw = {(fields[0] if len(fields) == 1 else secret_fields[0])["name"]: body["value"]}
    if not isinstance(raw, dict):
        names = ", ".join(f["name"] for f in fields)
        raise KeyError_(f"this provider takes {names}: send {{\"values\": {{…}}}}")
    names = {f["name"]: f for f in fields}
    out = {}
    for n, v in raw.items():
        if n not in names:
            raise KeyError_(f"{n} is not one of this provider's fields "
                            f"({', '.join(names)})")
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if not isinstance(v, str):
            raise KeyError_(f"{names[n]['label']} is text")
        v = v.strip()
        if names[n].get("format") == "json":
            if len(v.encode("utf-8")) > JSON_VALUE_MAX * 4:
                raise KeyError_(f"that {names[n]['label']} is too large "
                                f"(at most {JSON_VALUE_MAX} bytes)")
            try:
                parsed = json.loads(v)
            except json.JSONDecodeError:
                raise KeyError_(f"that does not look like valid JSON for "
                                f"{names[n]['label']}") from None
            if not isinstance(parsed, dict):
                raise KeyError_(f"{names[n]['label']} must be a JSON object")
            compact = json.dumps(parsed, separators=(",", ":"), ensure_ascii=True)
            if len(compact.encode("utf-8")) > JSON_VALUE_MAX:
                raise KeyError_(f"that {names[n]['label']} is too large "
                                f"(at most {JSON_VALUE_MAX} bytes)")
            out[n] = compact
            continue
        if len(v) > VALUE_MAX or any(ord(c) < 32 or c in "\"'" for c in v):
            raise KeyError_(f"that does not look like a {names[n]['label']}: it is too "
                            f"long or has a character no key has")
        out[n] = v
    if not out:
        raise KeyError_("paste the key itself")
    return out


def _json_secret_fragments(obj) -> list[str]:
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and len(v) >= 6 and SECRET_JSON_KEY_RE.search(str(k)):
                out.append(v)
            else:
                out.extend(_json_secret_fragments(v))
    elif isinstance(obj, list):
        for item in obj:
            out.extend(_json_secret_fragments(item))
    return out


def _redact_values(text: str, values: dict[str, str]) -> str:
    for value in values.values():
        if not value:
            continue
        text = text.replace(value, "[redacted]")
        if value.startswith("{"):
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            for secret in _json_secret_fragments(parsed):
                text = text.replace(secret, "[redacted]")
    return text


def _clean_check_extra(answer: dict, values: dict[str, str]) -> dict:
    """Extract optional safe display metadata (``subject`` and ``link``) from a
    ``check_command`` result, redacting any secret values and validating URLs."""
    extra: dict = {}
    subject = answer.get("subject")
    if isinstance(subject, str) and subject.strip():
        cleaned = _redact_values(subject.strip(), values)[:120]
        if cleaned:
            extra["subject"] = cleaned
    link = answer.get("link")
    if isinstance(link, dict):
        label = link.get("label")
        href = link.get("href")
        if (isinstance(label, str) and label.strip()
                and isinstance(href, str) and href.strip()):
            clean_label = _redact_values(label.strip(), values)[:120]
            raw_href = href.strip()
            clean_href = _redact_values(raw_href, values)
            parsed = urlsplit(clean_href)
            if (clean_label and clean_href == raw_href and len(clean_href) <= 1000
                    and parsed.scheme == "https" and parsed.netloc
                    and not any(ord(c) <= 32 or ord(c) >= 127 for c in clean_href)):
                extra["link"] = {"label": clean_label, "href": clean_href}
    return extra


def _merge_check(pid: str, prov: dict, values: dict[str, str],
                 before: dict[str, str]) -> tuple[dict[str, str], bool, str, dict]:
    """Fill a partial paste from what was there (an email kept while a key is
    replaced), then check it."""
    merged = {**before, **values}
    missing = [f["label"] for f in prov["fields"] if not f.get("optional")
               and not merged.get(f["name"])]
    if missing:
        raise KeyError_(f"{prov['name']} needs its {' and '.join(missing)} too")
    ok, why, extra = _check_values_full(prov, merged)
    return merged, ok, why, extra


def _check_values_full(prov: dict, values: dict[str, str]) -> tuple[bool, str, dict]:
    name = prov.get("check")
    if command := prov.get("check_command"):
        try:
            result = subprocess.run(command, input=json.dumps(values), text=True,
                                    capture_output=True, timeout=20, check=True)
            answer = json.loads(result.stdout)
            ok, why = answer["ok"], answer["why"]
            if not isinstance(ok, bool) or not isinstance(why, str):
                raise ValueError("invalid key check response")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return False, f"Could not run the key check for {prov['name']}. Try again.", {}
        why = _redact_values(why, values)
        extra = _clean_check_extra(answer, values) if ok else {}
        return ok, why[:300], extra
    if not name:
        return True, f"Saved. Loam has no check for a {prov['name']} key, so it was not tried.", {}
    ok, why = check(name, values if len(prov["fields"]) > 1 else
                    values[prov["fields"][0]["name"]])
    return ok, why, {}


def check_values(prov: dict, values: dict[str, str]) -> tuple[bool, str]:
    ok, why, _ = _check_values_full(prov, values)
    return ok, why


def set_shared(pid: str, body, by: str | None = None) -> dict:
    """Check a pasted key and, only if it is good, keep it as the shared key
    of ``pid``. A refusal keeps nothing and raises with the check's sentence."""
    prov = provider(pid)
    values = _clean(prov["fields"], body)
    merged, ok, why, extra = _merge_check(pid, prov, values, shared_values(pid, prov["fields"]))
    if not ok:
        _record(f"{pid}:refused", {"at": _now(), "ok": False, "why": why, "by": by})
        raise KeyError_(why, 422)
    _write_env(keys_dir() / f"{pid}.env", merged, keep_other=False)
    _record(pid, {"at": _now(), "ok": True, "why": why, "by": by, **extra})
    _record(f"{pid}:refused", None)
    if pid == "fireworks":
        try:
            import loam_failures  # noqa: PLC0415
            loam_failures.clear_auth_refusal("opencode")
        except Exception:  # noqa: BLE001
            pass
    sync()
    return one(pid)


def set_custom(pid: str, body, *, label: str | None = None,
               field: str | None = None, by: str | None = None) -> dict:
    """Save an owner-provided secret under an arbitrary named slot when ``pid``
    is not already a known or plugin-declared provider (e.g. from a thread card).
    If ``pid`` is already known or declared by a plugin, delegates to ``set_shared``
    so provider checks still run. Never returns the raw secret."""
    if not isinstance(pid, str) or not PROVIDER_ID.fullmatch(pid):
        raise KeyError_("Key name must be lowercase letters, digits, or dashes (starting with a letter, up to 40 chars).")
    rows = _rows()
    if pid in PROVIDERS or pid in declared_by(rows):
        return set_shared(pid, body, by=by)
    existing = _custom_providers().get(pid)
    display_name = (label or "").strip()[:LABEL_MAX] or (existing["name"] if existing else pid.replace("-", " ").title()[:LABEL_MAX])
    if field is not None and str(field).strip():
        fname = str(field).strip().upper()
        if not FIELD_NAME.fullmatch(fname):
            raise KeyError_("Key field must be uppercase letters, digits, or underscores (like SYNC_API_KEY).")
    elif existing:
        fname = existing["fields"][0]["name"]
    else:
        base = re.sub(r"[^A-Z0-9]+", "_", pid.upper()).strip("_") or "CUSTOM"
        if not base[0].isalpha():
            base = f"K_{base}"
        fname = base if base.endswith(("_KEY", "_TOKEN", "_SECRET")) else f"{base}_KEY"
        fname = fname[:64]
    fields = [{"name": fname, "label": "Key", "secret": True}]
    values = _clean(fields, body)
    _save_custom_provider(pid, {
        "name": display_name,
        "fields": fields,
        "note": "Saved from a thread card.",
        "custom": True,
    })
    _write_env(keys_dir() / f"{pid}.env", values, keep_other=False)
    _record(pid, {"at": _now(), "ok": True,
                  "why": "Saved from a thread card.", "by": by})
    _record(f"{pid}:refused", None)
    sync(rows)
    return one(pid)


def forget_shared(pid: str, by: str | None = None) -> dict:
    prov = provider(pid)
    path = keys_dir() / f"{pid}.env"
    if not path.exists():
        if prov.get("custom"):
            _save_custom_provider(pid, None)
            _record(pid, None)
            return {"id": pid, "name": prov["name"], "where": None,
                    "checks": False, "fields": prov["fields"],
                    "set": False, "source": None, "shown": {},
                    "checked": None, "refused": None, "plugins": []}
        raise KeyError_(f"no {prov['name']} key is saved in API keys, in Settings › Connections" + (
            "; the one in use is in this box's own secrets file, which Loam does "
            "not change" if shared_source(pid, prov["fields"]) == "box" else ""), 404)
    path.unlink()
    _record(pid, None)
    if prov.get("custom") and pid not in PROVIDERS and pid not in declared_by():
        _save_custom_provider(pid, None)
        sync()
        return {"id": pid, "name": prov["name"], "where": None,
                "checks": False, "fields": prov["fields"],
                "set": False, "source": None, "shown": {},
                "checked": None, "refused": None, "plugins": []}
    sync()
    return one(pid)


def recheck(pid: str, by: str | None = None) -> dict:
    prov = provider(pid)
    source = shared_source(pid, prov["fields"])
    if source is None:
        raise KeyError_(f"no {prov['name']} key is set", 404)
    values = shared_values(pid, prov["fields"]) if source == "saved" else box_values(prov["fields"])
    ok, why, extra = _check_values_full(prov, values)
    _record(pid, {"at": _now(), "ok": ok, "why": why, "by": by, "source": source, **extra})
    return one(pid)


def _user(pid: str, plugin_id: str) -> dict:
    prov = provider(pid)
    if not any(k["provider"] == pid for k in plugin_keys(plugin_id)):
        raise KeyError_(f"{plugin_id} does not declare a {prov['name']} key, so it "
                        f"is never given one", 409)
    if _shared_only(pid):
        raise KeyError_(f"{prov['name']} uses the shared token for personal. "
                        "Add a project token in API keys to connect another project.", 409)
    return prov


def set_own(pid: str, plugin_id: str, body, by: str | None = None) -> dict:
    """"Use a different key": ``plugin_id``'s own key for ``pid``, checked
    like a shared one, kept in its private ``secrets.env``."""
    prov = _user(pid, plugin_id)
    values = _clean(prov["fields"], body)
    merged, ok, why, extra = _merge_check(pid, prov, values, own_values(plugin_id, prov["fields"]))
    if not ok:
        _record(f"{pid}@{plugin_id}:refused", {"at": _now(), "ok": False, "why": why})
        raise KeyError_(why, 422)
    _write_env(_private(plugin_id) / "secrets.env", merged)
    _record(f"{pid}@{plugin_id}", {"at": _now(), "ok": True, "why": why, "by": by, **extra})
    sync()
    return one(pid)


def use_shared(pid: str, plugin_id: str, by: str | None = None) -> dict:
    """Back to the shared key: forget ``plugin_id``'s own key for ``pid``."""
    prov = _user(pid, plugin_id)
    names = {f["name"] for f in prov["fields"]}
    _write_env(_private(plugin_id) / "secrets.env", {}, drop=names)
    _record(f"{pid}@{plugin_id}", None)
    sync()
    return one(pid)


# ---- Named project tokens --------------------------------------------------

def _project_id(project: str) -> str:
    name = project.strip().lower()
    if not PROJECT_ID.fullmatch(name):
        raise KeyError_("Use a project name of 1 to 48 letters, digits or dashes, "
                        "starting with a letter or digit.")
    return name


def _project_provider(pid: str) -> dict:
    prov = provider(pid)
    if not prov.get("projects"):
        raise KeyError_(f"{prov['name']} does not support project keys.", 404)
    return prov


def _project_dir(pid: str) -> Path:
    return keys_dir() / f"{pid}-projects"


def _project_record(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _projects(pid: str) -> list[dict]:
    projects = []
    for path in sorted(_project_dir(pid).glob("*.json")):
        if PROJECT_ID.fullmatch(path.stem) and path.stem != "personal":
            record = _project_record(path)
            if record.get("token"):
                projects.append({"id": path.stem, "checked": record.get("checked")})
    return projects


def project_token(pid: str, project: str) -> str | None:
    fields = _project_provider(pid)["fields"]
    name = _project_id(project)
    if name == "personal":
        return shared_values(pid, fields).get(fields[0]["name"])
    return _project_record(_project_dir(pid) / f"{name}.json").get("token")


def _named_project_path(pid: str, project: str) -> Path:
    name = _project_id(project)
    if name == "personal":
        raise KeyError_("Use the shared key for the personal project.")
    return _project_dir(pid) / f"{name}.json"


def set_project(pid: str, project: str, body, by: str | None = None) -> dict:
    prov = _project_provider(pid)
    path = _named_project_path(pid, project)
    values = _clean(prov["fields"], body)
    token = values[prov["fields"][0]["name"]]
    ok, why, extra = _check_values_full(prov, values)
    if not ok:
        raise KeyError_(why, 422)
    checked = {"at": _now(), "ok": True, "why": why, "by": by, **extra}
    _write_private(path, json.dumps({"token": token, "checked": checked}) + "\n")
    return one(pid)


def forget_project(pid: str, project: str) -> dict:
    _project_provider(pid)
    path = _named_project_path(pid, project)
    try:
        path.unlink()
    except FileNotFoundError:
        raise KeyError_("There is no saved key for that project.", 404) from None
    return one(pid)


# ---------------------------------------------------------------------------
# Checks: the cheapest call that proves a key, costing nothing
# ---------------------------------------------------------------------------

def _base(env: str, default: str) -> str:
    return (os.environ.get(env) or default).rstrip("/")


def _gemini_base() -> str:
    # The same knob the app reads (GEMINI_API_URL), so a test points both at
    # one fake.
    return (os.environ.get("LOAM_GEMINI_URL") or os.environ.get("GEMINI_API_URL")
            or "https://generativelanguage.googleapis.com").rstrip("/")


def _get(url: str, headers: dict, who: str) -> tuple[int | None, dict, str]:
    """(status, json body, network failure sentence)."""
    req = urllib.request.Request(url, headers={**headers, "User-Agent": "Loam"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            try:
                return r.status, json.loads(r.read() or b"{}"), ""
            except ValueError:
                return r.status, {}, ""
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read() or b"{}")
        except ValueError:
            body = {}
        return exc.code, body if isinstance(body, dict) else {}, ""
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return None, {}, f"Could not reach {who} to check the key ({reason}); try again."


def gemini(key: str) -> tuple[bool, str]:
    """Lists the models the key may use."""
    code, body, down = _get(f"{_gemini_base()}/v1beta/models?pageSize=1",
                            {"x-goog-api-key": key}, "Google")
    if code is None:
        return False, down
    if code < 300:
        return True, "Google accepted the key."
    err = body.get("error") or {}
    reasons = {d.get("reason") for d in err.get("details") or [] if isinstance(d, dict)}
    if code == 429:
        return True, ("Google accepted the key, and says its quota is used up "
                      "for now; it will work again when the quota resets.")
    if "API_KEY_INVALID" in reasons or code == 400:
        return False, "Google says this is not a valid API key. Check that it was pasted whole."
    if code == 403:
        said = (err.get("message") or "").split("\n")[0][:200]
        return False, ("Google refused this key" + (f": {said}" if said else "")
                       + ". It may need the Generative Language API turned on.")
    return False, f"Google answered {code} when the key was checked; try again."


def openai(key: str) -> tuple[bool, str]:
    """Lists the models: free, and refused for a bad key."""
    code, body, down = _get(f"{_base('LOAM_OPENAI_URL', 'https://api.openai.com/v1')}/models",
                            {"Authorization": f"Bearer {key}"}, "OpenAI")
    if code is None:
        return False, down
    if code < 300:
        return True, "OpenAI accepted the key."
    if code == 401:
        return False, "OpenAI says this is not a valid API key. Check that it was pasted whole."
    if code == 429:
        return True, "OpenAI accepted the key, and says it is over its rate limit for now."
    if code == 403:
        said = ((body.get("error") or {}).get("message") or "")[:200]
        return False, "OpenAI refused this key" + (f": {said}" if said else ".")
    return False, f"OpenAI answered {code} when the key was checked; try again."


def fireworks(key: str) -> tuple[bool, str]:
    """Lists the models this Fireworks key (standard ``fw_...`` or Fire Pass
    ``fpk_...``) may call: free, and refused for a bad key."""
    base = _base("LOAM_FIREWORKS_URL", "https://api.fireworks.ai/inference/v1")
    code, body, down = _get(f"{base}/models",
                            {"Authorization": f"Bearer {key}"}, "Fireworks")
    if code is None:
        return False, down
    if code < 300:
        if key.startswith("fpk_"):
            return True, "Fireworks accepted the Fire Pass key."
        return True, "Fireworks accepted the key."
    if code == 401:
        return False, "Fireworks says this is not a valid API key. Check that it was pasted whole."
    if code == 429:
        return True, "Fireworks accepted the key, and says it is over its rate limit for now."
    if code == 403:
        said = ((body.get("error") or {}).get("message") if isinstance(body.get("error"), dict)
                else body.get("message") or "")
        said = str(said).split("\n")[0][:200]
        return False, "Fireworks refused this key" + (f": {said}" if said else ".")
    return False, f"Fireworks answered {code} when the key was checked; try again."


CHECKS = {"gemini": gemini, "openai": openai, "fireworks": fireworks}


def check(name: str, value) -> tuple[bool, str]:
    fn = CHECKS.get(name)
    if fn is None:
        return False, f"the host has no check named {name!r}"
    if isinstance(value, dict):
        value = next(iter(value.values()), "")
    return fn(value)
