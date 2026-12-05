"""Share links: who outside Loam may open which vault file, and how they prove it.

Stored in ``LOAM_PLUGIN_PRIVATE/links.json`` (0700 folder, 0600 file), never in
the vault or any repository. Passwords are always required (PBKDF2-SHA256,
200,000 rounds with per-link salt), wrong tries are slowed and blocked, browser
sessions use HMAC-SHA256 signed cookies scoped to ``/s/<token>``, and visitor
agent keys are authenticated by SHA-256 digest and encrypted at rest under the
install's secret so the same visitor sees the same connection on every browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from .store import ShareError, now_iso

MODES = ("view", "comment", "edit")
PBKDF2_ROUNDS = 200_000
DEFAULT_DAYS = 30
MAX_DAYS = 365
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")

FAIL_WINDOW = 15 * 60
FAIL_SLOW_AFTER = 3
FAIL_BLOCK_AT = 10
FAIL_BLOCK_FOR = 15 * 60
LINK_FAIL_WINDOW = 3600
LINK_FAIL_LOCK_AT = 100
LINK_LOCK_FOR = 3600

WRITES_PER_HOUR = 120
WRITES_PER_DAY = 600
MAX_AGENT_KEYS_PER_LINK = 200
AGENT_TOUCH_INTERVAL = 60

# Word list for readable generated passwords (zero real persona or owner names).
WORDS = (
    "amber acorn apple aspen autumn badger basil beacon birch bramble breeze "
    "brook cedar cherry cider clover cobalt comet copper coral cotton crane "
    "cricket daisy dawn delta dune ember fennel fern fig finch flint fog "
    "forest fox garnet ginger glade granite hazel heron honey indigo ivory "
    "ivy jasper juniper kelp kestrel kettle lantern larch lark laurel lemon "
    "lichen lilac linen lotus lumen maple marble meadow mint moss nectar "
    "nutmeg oak oat olive opal orchard otter pebble pepper pine plum poppy "
    "quartz quill rain raven reed river robin rose rowan saffron sage salt "
    "shell sorrel sparrow spruce stone storm sumac sun swift thistle thyme "
    "tide tulip velvet violet walnut wave willow wren yarrow"
).split()


def make_password() -> str:
    return f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.randbelow(90) + 10}"


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    return salt.hex(), digest.hex()


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _scope_of(entry: dict) -> str:
    return entry.get("scope") or "visitor"


def _pick_primary(entries: list[dict]) -> dict:
    return max(
        entries,
        key=lambda a: (bool(a.get("last_used")), a.get("last_used") or "", a.get("created") or ""),
    )


def _encrypt_key(secret: bytes, lid: str, visitor: str, key: str) -> str:
    enc_key = hmac.new(secret, b"loam-sharing:agent-key-enc:v1", hashlib.sha256).digest()
    mac_key = hmac.new(secret, b"loam-sharing:agent-key-mac:v1", hashlib.sha256).digest()
    nonce = secrets.token_bytes(16)
    pt = key.encode("utf-8")
    blocks = (len(pt) + 31) // 32
    ks = b"".join(hmac.new(enc_key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range(blocks))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    aad = f"{lid}:{visitor}".encode("utf-8")
    tag = hmac.new(mac_key, nonce + aad + ct, hashlib.sha256).digest()
    return "v1:" + _b64(nonce + ct + tag)


def _decrypt_key(secret: bytes, lid: str, visitor: str, token: str | None) -> str | None:
    if not isinstance(token, str) or not token.startswith("v1:"):
        return None
    try:
        raw = _unb64(token[3:])
    except ValueError:
        return None
    if len(raw) < 49:
        return None
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    mac_key = hmac.new(secret, b"loam-sharing:agent-key-mac:v1", hashlib.sha256).digest()
    aad = f"{lid}:{visitor}".encode("utf-8")
    want = hmac.new(mac_key, nonce + aad + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        return None
    enc_key = hmac.new(secret, b"loam-sharing:agent-key-enc:v1", hashlib.sha256).digest()
    blocks = (len(ct) + 31) // 32
    ks = b"".join(hmac.new(enc_key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range(blocks))
    try:
        return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")
    except UnicodeDecodeError:
        return None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "guest"


def clean_name(name) -> str:
    if not isinstance(name, str):
        raise ShareError(400, "a name is text")
    name = " ".join(name.split())
    name = "".join(ch for ch in name if ch.isprintable())
    if not 1 <= len(name) <= 60:
        raise ShareError(400, "a name is 1 to 60 characters")
    return name


class Links:
    def __init__(self, folder: str | Path, clock=time.time):
        self.folder = Path(folder)
        self.path = self.folder / "links.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._last_touch: dict[tuple[str, str], float] = {}

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        data.setdefault("secret", secrets.token_hex(32))
        data.setdefault("links", {})
        data.setdefault("fails", {})
        data.setdefault("writes", {})
        data.setdefault("seen", {})
        return data

    def _write(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.folder, 0o700)
        except OSError:
            pass
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)

    def _mutate(self, fn):
        with self._lock:
            data = self._read()
            out = fn(data)
            self._write(data)
            return out

    def create(
        self,
        fid: str,
        mode: str,
        name: str | None = None,
        days: int = DEFAULT_DAYS,
        password: str | None = None,
        allowed_modes: tuple[str, ...] | list[str] = MODES,
    ) -> tuple[dict, str, str]:
        if mode not in allowed_modes:
            raise ShareError(400, f"mode must be one of: {', '.join(allowed_modes)}")
        days = self._days(days)
        name = clean_name(name) if name not in (None, "") else None
        password = self._password(password) if password else make_password()
        token = secrets.token_urlsafe(24)  # 32 chars, 192 bits
        salt, digest = _hash_password(password)
        link = {
            "id": "l-" + secrets.token_hex(5),
            "fid": fid,
            "token": token,
            "mode": mode,
            "name": name,
            "days": days,
            "salt": salt,
            "hash": digest,
            "on": True,
            "gen": 1,
            "created": now_iso(),
            "off_at": None,
            "people": [],
            "agents": [],
            "locked_until": 0,
        }
        self._mutate(lambda d: d["links"].__setitem__(link["id"], link))
        return link, token, password

    @staticmethod
    def _days(days) -> int:
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= MAX_DAYS:
            raise ShareError(400, f"a browser is remembered 1 to {MAX_DAYS} days")
        return days

    @staticmethod
    def _password(password) -> str:
        if not isinstance(password, str) or not 6 <= len(password) <= 100:
            raise ShareError(400, "a password is 6 to 100 characters")
        return password

    def get(self, lid: str) -> dict | None:
        with self._lock:
            return self._read()["links"].get(lid)

    def for_file(self, fid: str) -> list[dict]:
        with self._lock:
            return [l for l in self._read()["links"].values() if l.get("fid") == fid]

    def all(self) -> list[dict]:
        with self._lock:
            return list(self._read()["links"].values())

    def by_token(self, token: str) -> dict | None:
        if not isinstance(token, str) or not TOKEN_RE.match(token):
            return None
        with self._lock:
            for link in self._read()["links"].values():
                if hmac.compare_digest(link["token"], token):
                    return link
        return None

    def update(
        self,
        lid: str,
        *,
        mode=None,
        days=None,
        on=None,
        name=None,
        new_password=None,
        allowed_modes: tuple[str, ...] | list[str] = MODES,
    ):
        made = {}

        def fn(d):
            link = d["links"].get(lid)
            if not link:
                raise ShareError(404, "no such link")
            if mode is not None:
                if mode not in allowed_modes:
                    raise ShareError(400, f"mode must be one of: {', '.join(allowed_modes)}")
                link["mode"] = mode
            if days is not None:
                link["days"] = self._days(days)
            if name is not None:
                link["name"] = clean_name(name) if name else None
            if on is not None:
                link["on"] = bool(on)
                link["off_at"] = None if on else now_iso()
            if new_password is not None:
                pw = make_password() if new_password is True else self._password(new_password)
                link["salt"], link["hash"] = _hash_password(pw)
                link["locked_until"] = 0
                made["password"] = pw
            return dict(link)

        link = self._mutate(fn)
        return link, made.get("password")

    def check_password(self, link: dict, password: str, client: str) -> tuple[bool, float, str | None]:
        now = self.clock()
        key = f"{link['id']}|{client}"
        with self._lock:
            data = self._read()
            live = data["links"].get(link["id"]) or link
            if live.get("locked_until", 0) > now:
                return False, 0, "This link is locked for a while after many wrong passwords."
            fails = [t for t in data["fails"].get(key, []) if now - t < FAIL_WINDOW]
            blocked = [t for t in data["fails"].get(key + "|blocked", []) if now - t < FAIL_BLOCK_FOR]
            if blocked:
                return False, 0, "Too many wrong passwords. Try again in a few minutes."
            ok = isinstance(password, str) and 0 < len(password) <= 200 and hmac.compare_digest(
                _hash_password(password, bytes.fromhex(live["salt"]))[1], live["hash"]
            )
            if ok:
                data["fails"].pop(key, None)
                self._write(data)
                return True, 0, None
            fails.append(now)
            data["fails"][key] = fails
            if len(fails) >= FAIL_BLOCK_AT:
                data["fails"][key + "|blocked"] = [now]
                data["fails"].pop(key, None)
            link_key = f"{link['id']}|*"
            all_fails = [t for t in data["fails"].get(link_key, []) if now - t < LINK_FAIL_WINDOW]
            all_fails.append(now)
            data["fails"][link_key] = all_fails
            if len(all_fails) >= LINK_FAIL_LOCK_AT:
                live["locked_until"] = now + LINK_LOCK_FOR
                data["fails"][link_key] = []
            data["fails"] = {
                k: v for k, v in data["fails"].items()
                if v and now - max(v) < max(FAIL_WINDOW, FAIL_BLOCK_FOR, LINK_FAIL_WINDOW)
            }
            self._write(data)
            n = len(fails)
            wait = 0 if n <= FAIL_SLOW_AFTER else min(8, 2 ** (n - FAIL_SLOW_AFTER))
            return False, wait, None

    def _secret(self) -> bytes:
        with self._lock:
            data = self._read()
            if not self.path.exists():
                self._write(data)
            return bytes.fromhex(data["secret"])

    def session_cookie(self, link: dict, visitor: str | None, vid: str | None = None) -> tuple[str, int]:
        exp = int(self.clock()) + link["days"] * 86400
        s = {"l": link["id"], "g": link["gen"], "v": visitor, "e": exp}
        if vid:
            s["i"] = vid
        body = _b64(json.dumps(s, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self._secret(), body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}", link["days"] * 86400

    def read_session(self, link: dict, value: str | None) -> dict | None:
        if not value or "." not in value or len(value) > 2000:
            return None
        body, sig = value.rsplit(".", 1)
        want = _b64(hmac.new(self._secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, want):
            return None
        try:
            s = json.loads(_unb64(body))
        except ValueError:
            return None
        if s.get("l") != link["id"] or s.get("g") != link["gen"] or s.get("e", 0) < self.clock():
            return None
        if not link["on"]:
            return None
        return s

    def join(self, lid: str, name: str, vid: str | None = None) -> None:
        def fn(d):
            link = d["links"][lid]
            if not any(p["name"] == name and p.get("id") == vid for p in link["people"]):
                link["people"].append({"name": name, "joined": now_iso(), **({"id": vid} if vid else {})})
                link["people"] = link["people"][-200:]
        self._mutate(fn)

    def _trim_agents(self, lid: str, agents: list[dict], keep_entry: dict | None = None) -> list[dict]:
        while len(agents) > MAX_AGENT_KEYS_PER_LINK:
            unused = [(i, a) for i, a in enumerate(agents) if not a.get("last_used") and a is not keep_entry]
            if unused:
                drop_idx = min(unused, key=lambda pair: (pair[1].get("created") or "", pair[0]))[0]
            else:
                others = [(i, a) for i, a in enumerate(agents) if a is not keep_entry]
                drop_idx = min(
                    others,
                    key=lambda pair: (pair[1].get("last_used") or pair[1].get("created") or "", pair[0]),
                )[0]
            dropped = agents.pop(drop_idx)
            self._last_touch.pop((lid, dropped.get("hash", "")), None)
        return agents

    def _collapse_visitor_duplicates(self, lid: str, visitor: str, link: dict) -> tuple[dict | None, bool]:
        agents = list(link.get("agents", []))
        mine = [a for a in agents if a.get("visitor") == visitor and _scope_of(a) == "visitor"]
        if not mine:
            return None, False
        if len(mine) == 1:
            return mine[0], False
        chosen = _pick_primary(mine)
        kept = []
        for a in agents:
            if a.get("visitor") == visitor and _scope_of(a) == "visitor":
                if a is chosen:
                    kept.append(a)
                else:
                    self._last_touch.pop((lid, a.get("hash", "")), None)
            else:
                kept.append(a)
        link["agents"] = kept
        return chosen, True

    def get_visitor_agent_key(self, lid: str, visitor: str) -> dict:
        with self._lock:
            data = self._read()
            link = data["links"].get(lid)
            if not link:
                return {"state": "none", "made": None, "last_used": None, "key": None}
            chosen, changed = self._collapse_visitor_duplicates(lid, visitor, link)
            if changed:
                self._write(data)
            if not chosen:
                return {"state": "none", "made": None, "last_used": None, "key": None}
            secret = bytes.fromhex(data["secret"])
            plaintext = _decrypt_key(secret, lid, visitor, chosen.get("enc")) if chosen.get("enc") else None
            if plaintext:
                return {
                    "state": "active",
                    "made": chosen.get("created"),
                    "last_used": chosen.get("last_used"),
                    "key": plaintext,
                }
            return {
                "state": "legacy",
                "made": chosen.get("created"),
                "last_used": chosen.get("last_used"),
                "key": None,
            }

    def agent_key_made(self, lid: str, vkey: str) -> str | None:
        return self.get_visitor_agent_key(lid, vkey).get("made")

    def ensure_visitor_agent_key(
        self,
        lid: str,
        visitor: str,
        name: str | None = None,
        *,
        replace: bool = False,
    ) -> tuple[str, dict, bool]:
        with self._lock:
            data = self._read()
            link = data["links"].get(lid)
            if not link:
                raise ShareError(404, "no such link")
            secret = bytes.fromhex(data["secret"])
            chosen, changed = self._collapse_visitor_duplicates(lid, visitor, link)
            if not replace and chosen is not None:
                if changed:
                    self._write(data)
                plaintext = _decrypt_key(secret, lid, visitor, chosen.get("enc")) if chosen.get("enc") else None
                if plaintext:
                    return plaintext, {"made": chosen.get("created"), "last_used": chosen.get("last_used")}, False
                raise ShareError(
                    409,
                    "A connection already exists for you on this link. Confirm replacing it to get a new one.",
                )

            had_existing = chosen is not None
            key = "lak_" + secrets.token_urlsafe(32)
            created = now_iso()
            entry = {
                "hash": _key_hash(key),
                "enc": _encrypt_key(secret, lid, visitor, key),
                "visitor": visitor,
                "name": name or visitor,
                "scope": "visitor",
                "created": created,
                "last_used": None,
            }
            agents = []
            for a in link.get("agents", []):
                if a.get("visitor") == visitor and _scope_of(a) == "visitor":
                    self._last_touch.pop((lid, a.get("hash", "")), None)
                else:
                    agents.append(a)
            agents.append(entry)
            link["agents"] = self._trim_agents(lid, agents, keep_entry=entry)
            self._write(data)
            return key, {"made": created, "last_used": None}, had_existing

    def set_loam_agent_key(self, lid: str, visitor: str, name: str | None = None) -> str:
        key = "lak_" + secrets.token_urlsafe(32)
        entry = {
            "hash": _key_hash(key),
            "visitor": visitor,
            "name": name or visitor,
            "scope": "loam",
            "created": now_iso(),
            "last_used": None,
        }

        def fn(d):
            link = d["links"][lid]
            agents = []
            for a in link.get("agents", []):
                if a.get("visitor") == visitor and _scope_of(a) == "loam":
                    self._last_touch.pop((lid, a.get("hash", "")), None)
                else:
                    agents.append(a)
            agents.append(entry)
            link["agents"] = self._trim_agents(lid, agents, keep_entry=entry)

        self._mutate(fn)
        return key

    def new_agent_key(self, lid: str, visitor: str, name: str | None = None) -> str:
        key, _meta, _replaced = self.ensure_visitor_agent_key(lid, visitor, name, replace=True)
        return key

    def _touch_agent(self, lid: str, key_hash: str) -> None:
        now = self.clock()
        tkey = (lid, key_hash)
        with self._lock:
            prev = self._last_touch.get(tkey)
            if prev is not None and now - prev < AGENT_TOUCH_INTERVAL:
                return
            data = self._read()
            live = data["links"].get(lid)
            if not live:
                return
            for a in live.get("agents", []):
                if hmac.compare_digest(a["hash"], key_hash):
                    a["last_used"] = now_iso()
                    self._write(data)
                    self._last_touch[tkey] = now
                    return

    def agent_for(self, link: dict, key: str | None) -> dict | None:
        if not key or not key.startswith("lak_") or len(key) > 200 or not link["on"]:
            return None
        h = _key_hash(key)
        for a in link.get("agents", []):
            if hmac.compare_digest(a["hash"], h):
                self._touch_agent(link["id"], h)
                return {"visitor": a["visitor"], "name": a.get("name") or a["visitor"]}
        return None

    def count_write(self, lid: str) -> None:
        now = self.clock()

        def fn(d):
            ts = [t for t in d["writes"].get(lid, []) if now - t < 86400]
            if len(ts) >= WRITES_PER_DAY or sum(1 for t in ts if now - t < 3600) >= WRITES_PER_HOUR:
                raise ShareError(429, "This link has written a lot today; try again later.")
            ts.append(now)
            d["writes"][lid] = ts
        self._mutate(fn)

    def seen(self, fid: str) -> str | None:
        with self._lock:
            return self._read()["seen"].get(fid)

    def mark_seen(self, fid: str) -> None:
        self._mutate(lambda d: d["seen"].__setitem__(fid, now_iso()))


def public(link: dict) -> dict:
    return {k: link.get(k) for k in ("id", "mode", "name", "days", "on", "created", "off_at")} | {
        "people": [p["name"] for p in link.get("people", [])],
        "agents": len(link.get("agents", [])),
        "locked": link.get("locked_until", 0) > time.time(),
    }
