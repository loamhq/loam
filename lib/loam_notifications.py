"""Web Push notifications (VAPID + RFC 8291 aes128gcm + Declarative Web Push).

Three account-wide notification levels controlled in Settings > Notifications:
- `everything` (default): Loam automatically sends a push notification whenever
  an agent finishes a reply or posts a message in a thread, plus any explicit
  `notify` call from an agent.
- `agents` ("Up to my agents"): no automatic reply pings; delivers every
  explicit `notify` call from an agent.
- `off`: drops all notifications on every device.

Legacy `"needs_owner"` values in state or API/settings calls map cleanly to
`"agents"`.

Secrets (the per-install VAPID private key) live beside secrets.env under
`lc.SECRETS_ENV.parent` (0700 dir, 0600 file), never in the repository.
Device subscriptions and account-wide level live under `lc.STATE / "notifications"`
(0700 dir, 0600 file).
"""

from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import loam_config as lc

LEVELS = ("everything", "agents", "off")
LEGACY_LEVEL_ALIASES = {"needs_owner": "agents"}
DEFAULT_LEVEL = "everything"
DEVICE_ID_RE = re.compile(r"^dev-[0-9a-f]{12,32}$")
TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MAX_TEXT_CHARS = 1200
PREVIEW_MAX_CHARS = 240
MAX_LABEL_CHARS = 80
MAX_PAYLOAD_BYTES = 3600
PUSH_TIMEOUT_S = 10
PUSH_TTL_S = 86400
PRESENCE_TTL_S = 45.0


def normalize_level(value: Any, *, default: str | None = None) -> str:
    """Normalize a notification level, mapping legacy `needs_owner` to `agents`."""
    if isinstance(value, str):
        cleaned = LEGACY_LEVEL_ALIASES.get(value.strip(), value.strip())
        if cleaned in LEVELS:
            return cleaned
    if default is not None:
        return default
    raise NotificationError(400, f"level must be one of: {', '.join(LEVELS)}")


class NotificationError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise NotificationError(400, "missing base64url value")
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise NotificationError(400, "invalid base64url value") from None


def endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Paths, locking, atomic private writes
# ---------------------------------------------------------------------------

def vapid_path() -> Path:
    override = os.environ.get("LOAM_VAPID_FILE")
    if override:
        return Path(override)
    return lc.SECRETS_ENV.parent / "vapid.json"


def state_path() -> Path:
    override = os.environ.get("LOAM_NOTIFICATIONS_FILE")
    if override:
        return Path(override)
    return lc.STATE / "notifications" / "state.json"


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(lock_path.parent, 0o700)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _write_private_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# VAPID keys (RFC 8292)
# ---------------------------------------------------------------------------

def vapid_subject() -> str:
    """RFC 8292 subject URI for this install (`https://<domain>` when known)."""
    dom = lc.get("edge.domain")
    if not isinstance(dom, str) or not dom.strip():
        try:
            import tomllib  # noqa: PLC0415
            cfg = lc.get("deploy.config")
            cfg_path = Path(cfg).expanduser() if cfg else (lc.ROOT / "deploy" / "loam.toml")
            if cfg_path.is_file():
                dom = tomllib.loads(cfg_path.read_text(encoding="utf-8")).get("domain")
        except Exception:  # noqa: BLE001
            dom = None
    if isinstance(dom, str):
        host = dom.strip().lower().rstrip("/")
        if host and "." in host and host != "example.com" and not host.endswith(".local"):
            return f"https://{host}"
    return "mailto:notifications@loam.example"


def default_origin() -> str:
    dom = lc.get("edge.domain")
    if isinstance(dom, str) and dom.strip():
        return f"https://{dom.strip().rstrip('/')}"
    try:
        import tomllib  # noqa: PLC0415
        cfg = lc.get("deploy.config")
        cfg_path = Path(cfg).expanduser() if cfg else (lc.ROOT / "deploy" / "loam.toml")
        if cfg_path.is_file():
            d = tomllib.loads(cfg_path.read_text(encoding="utf-8")).get("domain")
            if isinstance(d, str) and d.strip():
                return f"https://{d.strip().rstrip('/')}"
    except Exception:  # noqa: BLE001
        pass
    return "https://localhost"


def ensure_vapid() -> dict[str, str]:
    """Return `{private_key_pem, public_key, subject, created_at}`, generating
    an EC P-256 keypair on first use and storing it at mode 0600."""
    target = vapid_path()
    lock = target.with_name(f".{target.name}.lock")
    with _file_lock(lock):
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if (isinstance(raw, dict)
                    and isinstance(raw.get("private_key_pem"), str)
                    and isinstance(raw.get("public_key"), str)
                    and len(_b64u_decode(raw["public_key"])) == 65):
                return {
                    "private_key_pem": raw["private_key_pem"],
                    "public_key": raw["public_key"],
                    "subject": raw.get("subject") or vapid_subject(),
                    "created_at": raw.get("created_at") or "",
                }
        except (OSError, ValueError, NotificationError):
            pass

        private_key = ec.generate_private_key(ec.SECP256R1())
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        pub_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        record = {
            "private_key_pem": pem,
            "public_key": _b64u_encode(pub_bytes),
            "subject": vapid_subject(),
            "created_at": _now_iso(),
        }
        _write_private_json(target, record)
        return record


def vapid_auth_header(endpoint: str, vapid: dict[str, str], *, now: int | None = None) -> str:
    """Build RFC 8292 `Authorization: vapid t=<jwt>, k=<pub>` for `endpoint`."""
    parsed = urllib.parse.urlsplit(endpoint)
    if not parsed.scheme or not parsed.netloc:
        raise NotificationError(400, "invalid push endpoint")
    aud = f"{parsed.scheme}://{parsed.netloc}"
    ts = int(time.time()) if now is None else int(now)
    header = _b64u_encode(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("ascii"))
    claims = _b64u_encode(json.dumps(
        {"aud": aud, "exp": ts + 12 * 3600, "sub": vapid_subject()},
        separators=(",", ":"),
    ).encode("utf-8"))
    signing_input = f"{header}.{claims}".encode("ascii")
    private_key = serialization.load_pem_private_key(
        vapid["private_key_pem"].encode("ascii"), password=None)
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    jwt = f"{header}.{claims}.{_b64u_encode(raw_sig)}"
    return f"vapid t={jwt}, k={vapid['public_key']}"


# ---------------------------------------------------------------------------
# RFC 8291 Web Push encryption (Content-Encoding: aes128gcm)
# ---------------------------------------------------------------------------

def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    out = b""
    prev = b""
    counter = 1
    while len(out) < length:
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        out += prev
        counter += 1
    return out[:length]


def encrypt_payload(
    plaintext: bytes,
    p256dh_b64: str,
    auth_b64: str,
    *,
    salt: bytes | None = None,
    as_private_key: ec.EllipticCurvePrivateKey | None = None,
    record_size: int = 4096,
) -> bytes:
    """Encrypt `plaintext` per RFC 8291 (`aes128gcm` content coding)."""
    ua_public = _b64u_decode(p256dh_b64)
    auth_secret = _b64u_decode(auth_b64)
    if len(ua_public) != 65 or ua_public[0] != 0x04:
        raise NotificationError(400, "invalid p256dh key")
    if len(auth_secret) != 16:
        raise NotificationError(400, "invalid auth secret")
    try:
        ua_pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    except ValueError as exc:
        raise NotificationError(400, f"invalid p256dh point: {exc}") from None

    ephemeral = as_private_key or ec.generate_private_key(ec.SECP256R1())
    as_public = ephemeral.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    use_salt = secrets.token_bytes(16) if salt is None else salt
    if len(use_salt) != 16:
        raise ValueError("salt must be 16 bytes")

    ecdh_secret = ephemeral.exchange(ec.ECDH(), ua_pub_key)
    key_info = b"WebPush: info\x00" + ua_public + as_public
    prk_key = _hkdf_extract(auth_secret, ecdh_secret)
    ikm = _hkdf_expand(prk_key, key_info, 32)
    prk = _hkdf_extract(use_salt, ikm)
    cek = _hkdf_expand(prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf_expand(prk, b"Content-Encoding: nonce\x00", 12)

    record = plaintext + b"\x02"
    ciphertext = AESGCM(cek).encrypt(nonce, record, None)
    header = use_salt + struct.pack("!I", record_size) + bytes([len(as_public)]) + as_public
    return header + ciphertext


# ---------------------------------------------------------------------------
# State store (level + device subscriptions)
# ---------------------------------------------------------------------------

def _load_state_unlocked() -> dict[str, Any]:
    path = state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    level = normalize_level(raw.get("level"), default=DEFAULT_LEVEL)
    devices = raw.get("devices")
    if not isinstance(devices, list):
        devices = []
    clean: list[dict[str, Any]] = []
    for d in devices:
        if not isinstance(d, dict):
            continue
        ep = d.get("endpoint")
        keys = d.get("keys")
        if (isinstance(d.get("id"), str) and isinstance(ep, str) and ep
                and isinstance(keys, dict)
                and isinstance(keys.get("p256dh"), str)
                and isinstance(keys.get("auth"), str)):
            clean.append({
                "id": d["id"],
                "label": str(d.get("label") or "This device")[:MAX_LABEL_CHARS],
                "endpoint": ep,
                "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]},
                "origin": str(d.get("origin") or ""),
                "enabled": bool(d.get("enabled", True)),
                "created_at": str(d.get("created_at") or ""),
                "updated_at": str(d.get("updated_at") or ""),
            })
    return {"level": level, "devices": clean}


def _public_device(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": d["id"],
        "label": d["label"],
        "enabled": bool(d["enabled"]),
        "created_at": d.get("created_at") or None,
        "endpoint_hash": endpoint_hash(d["endpoint"]),
    }


def _public_view(state: dict[str, Any], vapid: dict[str, str]) -> dict[str, Any]:
    return {
        "level": state["level"],
        "vapid_public_key": vapid["public_key"],
        "devices": [_public_device(d) for d in state["devices"]],
    }


def _validate_endpoint(endpoint: Any) -> str:
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise NotificationError(400, "endpoint is required")
    ep = endpoint.strip()
    if len(ep) > 2048:
        raise NotificationError(400, "endpoint is too long")
    parsed = urllib.parse.urlsplit(ep)
    allow_local = os.environ.get("LOAM_ALLOW_LOCAL_PUSH") == "1"
    if parsed.scheme == "https" and parsed.netloc:
        return ep
    if allow_local and parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return ep
    raise NotificationError(400, "push endpoint must be an https URL")


def _validate_keys(keys: Any) -> dict[str, str]:
    if not isinstance(keys, dict):
        raise NotificationError(400, "subscription keys are required")
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    raw_pub = _b64u_decode(p256dh)
    raw_auth = _b64u_decode(auth)
    if len(raw_pub) != 65 or raw_pub[0] != 0x04:
        raise NotificationError(400, "subscription p256dh key must be a 65-byte uncompressed P-256 point")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw_pub)
    except ValueError as exc:
        raise NotificationError(400, f"invalid subscription p256dh key: {exc}") from None
    if len(raw_auth) != 16:
        raise NotificationError(400, "subscription auth key must be 16 bytes")
    return {"p256dh": _b64u_encode(raw_pub), "auth": _b64u_encode(raw_auth)}


def _validate_origin(origin: Any) -> str:
    if not isinstance(origin, str) or not origin.strip():
        return ""
    parsed = urllib.parse.urlsplit(origin.strip())
    if parsed.scheme in ("https", "http") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def _clean_label(label: Any) -> str:
    if not isinstance(label, str):
        return "Browser"
    text = " ".join(label.split()).strip()
    return text[:MAX_LABEL_CHARS] if text else "Browser"


def read_settings() -> dict[str, Any]:
    """Return `{level, vapid_public_key, devices}` for Settings > Notifications."""
    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
    return _public_view(state, vapid)


def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Update account-wide notification settings (`level`)."""
    if not isinstance(patch, dict):
        raise NotificationError(400, "expected a JSON object")
    unknown = set(patch) - {"level"}
    if unknown:
        raise NotificationError(400, f"unknown notification setting: {', '.join(sorted(unknown))}")
    if "level" not in patch:
        raise NotificationError(400, "level is required")
    level = normalize_level(patch["level"])
    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        state["level"] = level
        _write_private_json(path, state)
    return _public_view(state, vapid)


def subscribe_device(payload: dict[str, Any]) -> dict[str, Any]:
    """Register or update a browser's push subscription."""
    if not isinstance(payload, dict):
        raise NotificationError(400, "expected a JSON object")
    endpoint = _validate_endpoint(payload.get("endpoint"))
    keys = _validate_keys(payload.get("keys"))
    label = _clean_label(payload.get("label"))
    origin = _validate_origin(payload.get("origin"))
    old_ep = payload.get("old_endpoint")
    old_endpoint = old_ep.strip() if isinstance(old_ep, str) and old_ep.strip() else ""
    now = _now_iso()
    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        devices = state["devices"]
        existing = None
        for d in devices:
            if d["endpoint"] == endpoint:
                existing = d
                break
        if existing is None and old_endpoint:
            for d in devices:
                if d["endpoint"] == old_endpoint:
                    existing = d
                    break
        if existing is not None:
            existing["endpoint"] = endpoint
            existing["keys"] = keys
            if payload.get("label"):
                existing["label"] = label
            if origin:
                existing["origin"] = origin
            # An explicit re-subscribe (not a silent rotation) turns the device on.
            if not old_endpoint:
                existing["enabled"] = True
            existing["updated_at"] = now
            device = existing
        else:
            device = {
                "id": f"dev-{secrets.token_hex(8)}",
                "label": label,
                "endpoint": endpoint,
                "keys": keys,
                "origin": origin,
                "enabled": True,
                "created_at": now,
                "updated_at": now,
            }
            devices.append(device)
        _write_private_json(path, state)
        view = _public_view(state, vapid)
    return {"ok": True, "device": _public_device(device), **view}


def read_device(device_id: str) -> dict[str, Any]:
    """Return `{device}` for one subscribed device."""
    if not isinstance(device_id, str) or not DEVICE_ID_RE.match(device_id):
        raise NotificationError(404, f"unknown device: {device_id}")
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        target = next((d for d in state["devices"] if d["id"] == device_id), None)
        if target is None:
            raise NotificationError(404, f"unknown device: {device_id}")
        return {"device": _public_device(target)}


def update_device(device_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Enable/disable or rename a subscribed device."""
    if not isinstance(device_id, str) or not DEVICE_ID_RE.match(device_id):
        raise NotificationError(404, f"unknown device: {device_id}")
    if not isinstance(patch, dict):
        raise NotificationError(400, "expected a JSON object")
    unknown = set(patch) - {"enabled", "label"}
    if unknown:
        raise NotificationError(400, f"unknown device field: {', '.join(sorted(unknown))}")
    if not patch:
        raise NotificationError(400, "nothing to update")
    if "enabled" in patch and not isinstance(patch["enabled"], bool):
        raise NotificationError(400, "enabled must be true or false")
    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        target = next((d for d in state["devices"] if d["id"] == device_id), None)
        if target is None:
            raise NotificationError(404, f"unknown device: {device_id}")
        if "enabled" in patch:
            target["enabled"] = patch["enabled"]
        if "label" in patch:
            target["label"] = _clean_label(patch["label"])
        target["updated_at"] = _now_iso()
        _write_private_json(path, state)
        view = _public_view(state, vapid)
    return {"ok": True, "device": _public_device(target), **view}


def remove_device(device_id: str) -> dict[str, Any]:
    """Remove a subscribed device."""
    if not isinstance(device_id, str) or not DEVICE_ID_RE.match(device_id):
        raise NotificationError(404, f"unknown device: {device_id}")
    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        before = len(state["devices"])
        state["devices"] = [d for d in state["devices"] if d["id"] != device_id]
        if len(state["devices"]) == before:
            raise NotificationError(404, f"unknown device: {device_id}")
        _write_private_json(path, state)
        view = _public_view(state, vapid)
    return {"ok": True, "id": device_id, **view}


def _remove_endpoints(endpoints: set[str]) -> list[str]:
    if not endpoints:
        return []
    path = state_path()
    removed: list[str] = []
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
        kept = []
        for d in state["devices"]:
            if d["endpoint"] in endpoints:
                removed.append(d["id"])
            else:
                kept.append(d)
        if removed:
            state["devices"] = kept
            _write_private_json(path, state)
    return removed


# ---------------------------------------------------------------------------
# In-memory visible-thread presence (per subscribed browser)
# ---------------------------------------------------------------------------

class PresenceTracker:
    """Short-TTL record of which thread(s) each subscribed browser currently
    has visible in front of the owner. Purely in memory; expires automatically."""

    def __init__(self, ttl_s: float = PRESENCE_TTL_S):
        self._ttl = float(ttl_s)
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[frozenset[str], float]] = {}

    def update(self, ep_hash: str, threads: list[str], *, now: float | None = None) -> None:
        if not isinstance(ep_hash, str) or not re.fullmatch(r"[0-9a-f]{16,64}", ep_hash):
            raise NotificationError(400, "invalid endpoint_hash")
        if not isinstance(threads, list):
            raise NotificationError(400, "threads must be a list")
        clean = frozenset(
            t.strip() for t in threads
            if isinstance(t, str) and t.strip() and len(t.strip()) <= 128
        )
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._prune_unlocked(ts)
            if clean:
                self._entries[ep_hash] = (clean, ts + self._ttl)
            else:
                self._entries.pop(ep_hash, None)

    def is_visible(self, ep_hash: str, thread_id: str, *, now: float | None = None) -> bool:
        if not ep_hash or not thread_id:
            return False
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            entry = self._entries.get(ep_hash)
            if not entry:
                return False
            threads, exp = entry
            if ts >= exp:
                self._entries.pop(ep_hash, None)
                return False
            return thread_id in threads

    def any_visible(self, thread_id: str, *, now: float | None = None) -> bool:
        if not thread_id:
            return False
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._prune_unlocked(ts)
            return any(thread_id in threads for threads, _ in self._entries.values())

    def _prune_unlocked(self, ts: float) -> None:
        expired = [k for k, (_, exp) in self._entries.items() if ts >= exp]
        for k in expired:
            self._entries.pop(k, None)


# ---------------------------------------------------------------------------
# Target validation, payload formatting, and delivery
# ---------------------------------------------------------------------------

def normalize_vault_file(raw: str) -> str:
    if not isinstance(raw, str):
        raise NotificationError(400, "file must be a vault-relative path")
    value = raw.strip().lstrip("/")
    if not value:
        raise NotificationError(400, "file path is empty")
    if "\x00" in value or "\\" in value:
        raise NotificationError(400, "invalid file path")
    parts = [p for p in value.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise NotificationError(400, "file path must stay inside the vault")
    return "/".join(parts)


def target_path_for(thread_id: str | None, file_path: str | None) -> str:
    if thread_id:
        return f"/threads/{urllib.parse.quote(thread_id, safe='')}"
    if file_path:
        segs = [urllib.parse.quote(p, safe="") for p in file_path.split("/")]
        return "/files/vault/" + "/".join(segs)
    return "/"


def _tag_for(thread_id: str | None, file_path: str | None) -> str | None:
    if thread_id:
        return f"loam-thread-{thread_id}"
    if file_path:
        return f"loam-file-{hashlib.sha256(file_path.encode('utf-8')).hexdigest()[:16]}"
    return None


def _topic_for(thread_id: str | None) -> str | None:
    if not thread_id:
        return None
    candidate = f"t-{thread_id}"
    if TOPIC_RE.match(candidate):
        return candidate
    return "t-" + hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:24]


_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp"})
_THREAD_TITLE_RE = re.compile(r"<thread-title>.*?</thread-title>", re.IGNORECASE | re.DOTALL)
_REPLY_MARK_RE = re.compile(r"^\s*↩\s*m\d+\b[ \t]*\r?\n?")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_VISUAL_FENCE_RE = re.compile(
    r"(?ms)^[ \t]*(`{3,}|~{3,})[ \t]*visual\b[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)"
)
_CARD_FENCE_RE = re.compile(
    r"(?ms)^[ \t]*(`{3,}|~{3,})[ \t]*card\b[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)"
)
_CODE_FENCE_LINE_RE = re.compile(r"(?m)^[ \t]*(?:`{3,}|~{3,})[^\n]*$")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_EMBED_WIKI_RE = re.compile(r"!\[\[([^\]]+)\]\]")
_WIKI_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_HR_RE = re.compile(r"(?m)^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_TABLE_SEP_RE = re.compile(r"(?m)^[ \t]*\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-{3,}:?[ \t]*\|?[ \t]*$")
_HEADING_RE = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+")
_QUOTE_RE = re.compile(r"(?m)^[ \t]{0,3}>[ \t]?")
_BULLET_RE = re.compile(r"(?m)^[ \t]*[-*+][ \t]+")


def _wiki_display(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    if "|" in inner:
        target, alias = inner.split("|", 1)
        alias = alias.strip()
        if alias:
            return alias
        inner = target.strip()
    inner = inner.split("#", 1)[0].strip()
    base = inner.rsplit("/", 1)[-1].strip()
    if base.lower().endswith(".md"):
        base = base[:-3]
    return base


def _has_image_attachment(attachments: list[Any] | None) -> bool:
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        mime = str(att.get("mime") or att.get("content_type") or "").lower()
        if mime.startswith("image/"):
            return True
        if str(att.get("kind") or "").lower() == "image":
            return True
        for key in ("name", "path", "filename"):
            val = str(att.get(key) or "")
            if val and Path(val).suffix.lower() in _IMAGE_EXTS:
                return True
    return False


def format_preview(
    text: str,
    *,
    attachments: list[Any] | None = None,
    max_chars: int = PREVIEW_MAX_CHARS,
) -> str:
    """Turn a thread message into a clean, readable single-line plain-text preview."""
    raw = text if isinstance(text, str) else ""
    had_visual = False
    had_card = False
    had_image = _has_image_attachment(attachments)

    s = _THREAD_TITLE_RE.sub("", raw)
    s = _REPLY_MARK_RE.sub("", s)
    s = _HTML_COMMENT_RE.sub(" ", s)

    def _drop_visual(_m: re.Match[str]) -> str:
        nonlocal had_visual
        had_visual = True
        return " "

    def _drop_card(_m: re.Match[str]) -> str:
        nonlocal had_card
        had_card = True
        return " "

    s = _VISUAL_FENCE_RE.sub(_drop_visual, s)
    s = _CARD_FENCE_RE.sub(_drop_card, s)
    s = _CODE_FENCE_LINE_RE.sub("", s)

    def _drop_image(_m: re.Match[str]) -> str:
        nonlocal had_image
        had_image = True
        return " "

    s = _MD_IMAGE_RE.sub(_drop_image, s)

    def _drop_embed(m: re.Match[str]) -> str:
        nonlocal had_image
        target = m.group(1).split("|", 1)[0].strip()
        if Path(target).suffix.lower() in _IMAGE_EXTS:
            had_image = True
        return " "

    s = _EMBED_WIKI_RE.sub(_drop_embed, s)
    s = _WIKI_LINK_RE.sub(_wiki_display, s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _INLINE_CODE_RE.sub(r"\1", s)

    s = _HR_RE.sub(" ", s)
    s = _TABLE_SEP_RE.sub(" ", s)
    s = _HEADING_RE.sub("", s)
    s = _QUOTE_RE.sub("", s)
    s = _QUOTE_RE.sub("", s)
    s = _BULLET_RE.sub("", s)

    # Unwrap common inline emphasis while preserving snake_case identifiers.
    s = re.sub(r"\*\*\*([^*\n]+)\*\*\*", r"\1", s)
    s = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", s)
    s = re.sub(r"~~([^~\n]+)~~", r"\1", s)
    s = re.sub(r"(?<!\w)__([^_\n]+)__(?!\w)", r"\1", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", s)
    s = re.sub(r"(?<!\w)_([^_\n]+)_(?!\w)", r"\1", s)

    # Clean table pipes into spaces.
    lines = []
    for line in s.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 1:
            stripped = " ".join(part.strip() for part in stripped.strip("|").split("|") if part.strip())
        if stripped:
            lines.append(stripped)
    cleaned = re.sub(r"\s+", " ", " ".join(lines)).strip()

    if not cleaned:
        if had_image:
            return "Sent an image"
        if had_visual:
            return "Shared a visual"
        if had_card:
            return "Shared a card"
        if attachments:
            return "Sent an attachment"
        return "Replied"

    if max_chars > 1 and len(cleaned) > max_chars:
        cut = cleaned[: max_chars - 1]
        space = cut.rfind(" ")
        if space > max(20, max_chars - 45):
            cut = cut[:space]
        return cut.rstrip(" ,;:-") + "…"
    return cleaned


def build_push_payload(
    *,
    agent_id: str,
    agent_name: str,
    text: str,
    thread_id: str | None = None,
    thread_title: str | None = None,
    file_path: str | None = None,
    origin: str = "",
    source: str = "agent",
) -> dict[str, Any]:
    """Build a Declarative Web Push payload (RFC 8030 / Safari 18.4+ `web_push: 8030`,
    `mutable: true`) that also carries everything our classic SW `push` handler needs."""
    base_origin = _validate_origin(origin) or default_origin()
    rel_url = target_path_for(thread_id, file_path)
    navigate = f"{base_origin}{rel_url}"
    if thread_title:
        title = f"{agent_name} · {thread_title}"
    elif file_path:
        title = f"{agent_name} · {Path(file_path).name}"
    else:
        title = agent_name
    title = title[:120]
    body = text.strip()[:MAX_TEXT_CHARS]
    tag = _tag_for(thread_id, file_path)
    notification: dict[str, Any] = {
        "title": title,
        "body": body,
        "navigate": navigate,
        "icon": f"{base_origin}/icon-192.png",
        "data": {
            "url": rel_url,
            "thread": thread_id,
            "file": file_path,
            "agent": agent_id,
            "agent_name": agent_name,
            "source": source,
        },
    }
    if tag:
        notification["tag"] = tag
    envelope = {
        "web_push": 8030,
        "mutable": True,
        "notification": notification,
    }
    # Ensure serialized plaintext fits comfortably inside Web Push's 4096-byte record.
    while len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_PAYLOAD_BYTES:
        cur = notification["body"]
        if len(cur) <= 32:
            break
        notification["body"] = cur[: len(cur) // 2].rstrip() + "…"
    return envelope


def _post_one(
    device: dict[str, Any],
    envelope: dict[str, Any],
    vapid: dict[str, str],
    *,
    topic: str | None = None,
    urgency: str = "high",
    timeout: float = PUSH_TIMEOUT_S,
) -> dict[str, Any]:
    plaintext = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encrypted = encrypt_payload(plaintext, device["keys"]["p256dh"], device["keys"]["auth"])
    auth = vapid_auth_header(device["endpoint"], vapid)
    headers = {
        "Authorization": auth,
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "Content-Length": str(len(encrypted)),
        "TTL": str(PUSH_TTL_S),
        # High urgency ensures timely delivery through Android Doze (FCM) and iOS APNs.
        "Urgency": urgency,
    }
    if topic:
        headers["Topic"] = topic
    req = urllib.request.Request(
        device["endpoint"], data=encrypted, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 201)
            return {"id": device["id"], "endpoint": device["endpoint"], "status": status, "outcome": "delivered"}
    except urllib.error.HTTPError as exc:
        status = exc.code
        detail = ""
        with contextlib.suppress(Exception):
            detail = exc.read(200).decode("utf-8", errors="replace").strip()
        if status in (404, 410):
            return {"id": device["id"], "endpoint": device["endpoint"], "status": status, "outcome": "expired"}
        return {
            "id": device["id"],
            "endpoint": device["endpoint"],
            "status": status,
            "outcome": "failed",
            "error": f"HTTP {status}" + (f": {detail}" if detail else ""),
        }
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {
            "id": device["id"],
            "endpoint": device["endpoint"],
            "status": None,
            "outcome": "failed",
            "error": str(exc),
        }


def send(
    *,
    by: str,
    text: str,
    thread: str | None = None,
    file: str | None = None,
    source: str = "agent",
    needs_owner: bool = False,
    presence: PresenceTracker | None = None,
    sender=None,
) -> dict[str, Any]:
    """Validate and send a notification from persona `by` to enabled devices.

    `source` is `"agent"` for explicit `notify` calls (delivered in both
    `everything` and `agents` levels) or `"auto"` for automatic thread-reply
    notifications (delivered only in `everything`). `needs_owner` is accepted
    and ignored for backward compatibility with older callers.
    """
    del needs_owner
    import loam_threads as threads_mod  # noqa: PLC0415

    who = (by or "").strip().lower()
    if not who or who not in threads_mod.roster():
        raise NotificationError(400, "who is sending? set LOAM_AGENT or pass --by <persona>")
    if not isinstance(text, str) or not text.strip():
        raise NotificationError(400, "text is required")
    body_text = text.strip()

    thread_id = (thread or "").strip() or None
    raw_file = (file or "").strip() or None
    if thread_id and raw_file:
        raise NotificationError(400, "pass either thread or file, not both")

    thread_title: str | None = None
    file_path: str | None = None
    if thread_id:
        try:
            meta, _, _ = threads_mod.read(thread_id)
            if not threads_mod.is_app_thread(meta):
                if source == "auto":
                    return {
                        "ok": True,
                        "delivered": 0,
                        "suppressed_visible": 0,
                        "removed_expired": [],
                        "skipped": "surface_thread",
                    }
                raise NotificationError(
                    400,
                    "That conversation belongs to another surface and has no app "
                    "notification target; post in the conversation instead.",
                )
            thread_title = str(meta.get("title") or "").strip() or None
        except threads_mod.ThreadError as exc:
            raise NotificationError(exc.status, exc.message) from None
    elif raw_file:
        file_path = normalize_vault_file(raw_file)

    agent_name = threads_mod.display(who) or who.capitalize()

    vapid = ensure_vapid()
    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()

    level = state["level"]
    if level == "off":
        return {
            "ok": True,
            "delivered": 0,
            "suppressed_visible": 0,
            "removed_expired": [],
            "skipped": "level_off",
            "level": level,
        }
    if source == "auto" and level != "everything":
        return {
            "ok": True,
            "delivered": 0,
            "suppressed_visible": 0,
            "removed_expired": [],
            "skipped": "level_agents",
            "level": level,
        }

    enabled_devices = [d for d in state["devices"] if d.get("enabled")]
    if not enabled_devices:
        return {
            "ok": True,
            "delivered": 0,
            "suppressed_visible": 0,
            "removed_expired": [],
            "skipped": "no_devices",
            "level": level,
        }

    targets: list[dict[str, Any]] = []
    suppressed_visible = 0
    for d in enabled_devices:
        if thread_id and presence is not None and presence.is_visible(endpoint_hash(d["endpoint"]), thread_id):
            suppressed_visible += 1
            continue
        targets.append(d)

    if not targets:
        return {
            "ok": True,
            "delivered": 0,
            "suppressed_visible": suppressed_visible,
            "removed_expired": [],
            "skipped": "visible_on_device",
            "level": level,
        }

    topic = _topic_for(thread_id)
    dispatch = sender or _post_one

    def _send_device(d: dict[str, Any]) -> dict[str, Any]:
        env = build_push_payload(
            agent_id=who,
            agent_name=agent_name,
            text=body_text,
            thread_id=thread_id,
            thread_title=thread_title,
            file_path=file_path,
            origin=d.get("origin") or "",
            source=source,
        )
        return dispatch(d, env, vapid, topic=topic, urgency="high")

    results: list[dict[str, Any]]
    if len(targets) == 1:
        results = [_send_device(targets[0])]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
            results = list(pool.map(_send_device, targets))

    delivered = sum(1 for r in results if r.get("outcome") == "delivered")
    expired_eps = {r["endpoint"] for r in results if r.get("outcome") == "expired" and r.get("endpoint")}
    removed_expired = _remove_endpoints(expired_eps)
    failed = [
        {"device": r.get("id"), "status": r.get("status"), "error": r.get("error")}
        for r in results if r.get("outcome") == "failed"
    ]

    out: dict[str, Any] = {
        "ok": True,
        "delivered": delivered,
        "suppressed_visible": suppressed_visible,
        "removed_expired": removed_expired,
        "level": level,
        "target": target_path_for(thread_id, file_path),
    }
    if failed:
        out["failed"] = failed
    return out


def notify_thread_message(
    thread_id: str,
    msg: dict[str, Any],
    *,
    presence: PresenceTracker | None = None,
    sender=None,
) -> dict[str, Any]:
    """Send an automatic push notification for a newly persisted agent thread message
    when the account level is `everything`. Ignores owner/system/preset/non-message rows."""
    import loam_threads as threads_mod  # noqa: PLC0415

    if not isinstance(msg, dict):
        return {"ok": True, "delivered": 0, "skipped": "not_message"}
    if (msg.get("kind") or "message") != "message" or msg.get("preset"):
        return {"ok": True, "delivered": 0, "skipped": "not_message"}
    author = str(msg.get("author") or "").strip().lower()
    if not author or author == "system" or threads_mod.is_owner(author) or author not in threads_mod.roster():
        return {"ok": True, "delivered": 0, "skipped": "not_agent"}
    try:
        if not threads_mod.is_app_thread(threads_mod.read(thread_id)[0]):
            return {"ok": True, "delivered": 0, "skipped": "surface_thread"}
    except (threads_mod.ThreadError, OSError):
        return {"ok": True, "delivered": 0, "skipped": "not_found"}

    path = state_path()
    with _file_lock(path.with_name(".state.lock")):
        state = _load_state_unlocked()
    level = state["level"]
    if level == "off":
        return {"ok": True, "delivered": 0, "suppressed_visible": 0, "removed_expired": [], "skipped": "level_off", "level": level}
    if level != "everything":
        return {"ok": True, "delivered": 0, "suppressed_visible": 0, "removed_expired": [], "skipped": "level_agents", "level": level}
    if not any(d.get("enabled") for d in state["devices"]):
        return {"ok": True, "delivered": 0, "suppressed_visible": 0, "removed_expired": [], "skipped": "no_devices", "level": level}

    preview = format_preview(msg.get("text") or "", attachments=msg.get("attachments"))
    return send(
        by=author,
        text=preview,
        thread=thread_id,
        source="auto",
        presence=presence,
        sender=sender,
    )
