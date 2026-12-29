"""Interactive thread cards and the plugin pending-card seam (2026-12-04).

Two kinds of live cards share one lifecycle, sandbox contract, and Settings queue:
  1. Inline thread cards written by an agent in a fenced ```card block inside
     a thread message (id ``<message_id>:<index>``). Kept verbatim in the
     thread record; runtime status (open / closed / answered / waiting) lives
     in ``<state>/cards/inline.json`` (0600).
  2. Plugin-raised pending cards created through ``POST /v1/cards`` (id
     ``pc-<hex>``), kept in ``<state>/cards/pending.json`` (0600). The same
     record shows in the thread (when ``thread_id`` is given) and in Settings;
     answering or resolving either side clears both.

Secrets saved through ``save_key_for_card`` go directly to ``loam_keys``
(``<state>/plugins/keys/*.env``, 0600) and are scrubbed from every summary,
error sentence, thread message, and agent prompt.

Outbound ``loam.send()`` requests to hosts outside this Loam are authorised
strictly against the stored card's declared ``send=`` hosts, never carry Loam
cookies or broker tokens, and refuse redirects to undeclared hosts.
"""

from __future__ import annotations

import contextlib
import fcntl
import html as html_lib
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import loam_config as lc
import loam_keys

DEFAULT_TTL_S = 7 * 24 * 3600
MAX_TTL_S = 30 * 24 * 3600
MAX_PENDING_CARDS = 200
MAX_HTML_BYTES = 128 * 1024
MAX_DATA_BYTES = 64 * 1024
MAX_SEND_BODY_BYTES = 256 * 1024
MAX_SEND_RESP_BYTES = 256 * 1024
SEND_TIMEOUT_S = 20
MAX_REDIRECTS = 5
ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"})

_STRIP_REQ_HEADERS = frozenset({
    "host", "connection", "keep-alive", "transfer-encoding", "te", "trailer",
    "upgrade", "content-length", "cookie", "proxy-authorization",
    "proxy-connection", "remote-user", "remote-groups", "remote-name",
    "remote-email", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
    "forwarded",
})

_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INFO_TOKEN_RE = re.compile(r'(send|report|topic)=(?:"([^"]*)"|\'([^\']*)\'|(\S+))|\S+', re.IGNORECASE)
_REPORT_ID_RE = re.compile(r"^[0-9a-f]{8,32}$", re.IGNORECASE)
_HOST_TOKEN_RE = re.compile(
    r"^(?:\[[0-9a-f:]+\]|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*)(?::\d{1,5})?$",
    re.IGNORECASE,
)
_INLINE_ID_RE = re.compile(r"^(m\d+):(\d{1,3})$")
_PENDING_ID_RE = re.compile(r"^pc-[a-f0-9]{12,32}$")
_PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")

_TITLE_PATTERNS = (
    re.compile(
        r'<[a-z0-9-]+\b[^>]*class\s*=\s*(?:"[^"]*\bask\b[^"]*"|\'[^\']*\bask\b[^\']*\')[^>]*>'
        r"([\s\S]*?)</[a-z0-9-]+\s*>",
        re.IGNORECASE,
    ),
    re.compile(r"<h[1-4]\b[^>]*>([\s\S]*?)</h[1-4]\s*>", re.IGNORECASE),
    re.compile(r"<legend\b[^>]*>([\s\S]*?)</legend\s*>", re.IGNORECASE),
    re.compile(r'\baria-label\s*=\s*"([^"]{2,100})"', re.IGNORECASE),
    re.compile(r"\baria-label\s*=\s*'([^']{2,100})'", re.IGNORECASE),
)


class CardError(Exception):
    """A plain-English refusal with an HTTP status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Pure fence parsing & host classification (mirrors app/public/card-doc.js)
# ---------------------------------------------------------------------------

def is_card_lang(lang: str | None) -> bool:
    parts = (lang or "").strip().split(None, 1)
    return bool(parts) and parts[0].lower() == "card"


def normalize_host(raw: str | None) -> str:
    s = str(raw or "").strip().strip("'\"").strip()
    if not s or any(ord(c) <= 32 or ord(c) == 127 or c in "*\\" for c in s):
        return ""
    has_scheme = bool(re.match(r"^[a-z][a-z0-9+.-]*://", s, re.IGNORECASE))
    try:
        u = urlsplit(s if has_scheme else f"https://{s}")
    except ValueError:
        return ""
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https"):
        return ""
    if u.username is not None or u.password is not None:
        return ""
    hostname = (u.hostname or "").lower().rstrip(".")
    if not hostname or "*" in hostname:
        return ""
    try:
        port = u.port
    except ValueError:
        return ""
    if port is not None and not (1 <= port <= 65535):
        return ""
    is_default = port is None or (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    formatted = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    out = formatted if is_default else f"{formatted}:{port}"
    return out if _HOST_TOKEN_RE.fullmatch(out) else ""


def _split_host_port(host: str) -> tuple[str, int | None]:
    s = (host or "").strip().lower()
    if not s:
        return "", None
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            return "", None
        hn = s[: end + 1]
        rest = s[end + 1 :]
        if rest.startswith(":") and rest[1:].isdigit():
            return hn, int(rest[1:])
        return hn, None
    if ":" in s:
        hn, _, p = s.rpartition(":")
        if p.isdigit():
            return hn, int(p)
    return s, None


def normalize_report_id(raw: str | None) -> str:
    s = str(raw or "").strip().strip("'\"").strip().lower()
    return s if _REPORT_ID_RE.fullmatch(s) else ""


def normalize_report_topic(raw: str | None) -> str:
    s = str(raw or "").strip().strip("'\"").strip()
    if not s or len(s) > 200 or any(ord(c) < 32 or ord(c) == 127 or c == "`" for c in s):
        return ""
    return s


def parse_card_info(lang: str | None) -> dict[str, Any]:
    trimmed = (lang or "").strip()
    if not is_card_lang(trimmed):
        return {"title": "", "hosts": [], "report": "", "topic": ""}
    rest = trimmed[4:].strip()
    if not rest:
        return {"title": "", "hosts": [], "report": "", "topic": ""}
    hosts: list[str] = []
    seen: set[str] = set()
    title_parts: list[str] = []
    report_id = ""
    report_topic = ""
    for m in _INFO_TOKEN_RE.finditer(rest):
        key = (m.group(1) or "").lower()
        val = m.group(2) if m.group(2) is not None else (
            m.group(3) if m.group(3) is not None else m.group(4)
        )
        if key == "send" and val is not None:
            for piece in val.split(","):
                h = normalize_host(piece)
                if h and h not in seen:
                    seen.add(h)
                    hosts.append(h)
        elif key == "report" and val is not None:
            rid = normalize_report_id(val)
            if rid and not report_id:
                report_id = rid
        elif key == "topic" and val is not None:
            t = normalize_report_topic(val)
            if t and not report_topic:
                report_topic = t
        else:
            title_parts.append(m.group(0))
    title = " ".join(title_parts).strip()[:120]
    return {"title": title, "hosts": hosts, "report": report_id, "topic": report_topic}


def card_title(lang: str | None, html: str = "") -> str:
    info = parse_card_info(lang)
    if info["title"]:
        return info["title"]
    if info["report"]:
        return "Report to Loam’s makers"
    src = html or ""
    if not src:
        return ""
    for rx in _TITLE_PATTERNS:
        m = rx.search(src)
        if m:
            raw = re.sub(r"<[^>]*>", " ", m.group(1))
            clean = " ".join(html_lib.unescape(raw).split()).strip()[:100]
            if clean:
                return clean
    return ""


def card_fallback_line(lang: str | None, html: str = "") -> str:
    title = card_title(lang, html)
    return f"Card: {title}" if title else "Card"


def parse_card_blocks(text: str | None) -> list[dict[str, Any]]:
    """Extract all closed fenced ```card blocks from Markdown text in order."""
    if not text or ("```" not in text and "~~~" not in text):
        return []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            ch, length = m.group(1)[0], len(m.group(1))
            lang = m.group(2).strip()
            close_re = re.compile(rf"^ {{0,3}}{re.escape(ch)}{{{length},}}\s*$")
            body: list[str] = []
            i += 1
            while i < len(lines) and not close_re.match(lines[i]):
                body.append(lines[i])
                i += 1
            closed = i < len(lines)
            if closed:
                i += 1
            if closed and is_card_lang(lang):
                html = "\n".join(body)
                info = parse_card_info(lang)
                out.append({
                    "index": len(out),
                    "lang": lang,
                    "title": card_title(lang, html),
                    "hosts": info["hosts"],
                    "report": info["report"],
                    "topic": info["topic"],
                    "html": html,
                })
            continue
        i += 1
    return out


def message_card_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract closed ```card blocks across all text segments and final text of
    a thread message, assigning sequential 0-based indices matching render order."""
    parts: list[str] = []
    for seg in msg.get("segments") or []:
        if isinstance(seg, dict) and isinstance(seg.get("text"), str) and seg["text"].strip():
            parts.append(seg["text"])
    text = msg.get("text") or ""
    if text:
        # Mirrors app/public/thread-record.js `messageSegments`: final `text` is
        # appended after stored segments.
        parts.append(text)
    blocks: list[dict[str, Any]] = []
    for part in parts:
        for b in parse_card_blocks(part):
            blocks.append({**b, "index": len(blocks)})
    return blocks


def strip_card_blocks(text: str) -> str:
    if not text or ("```" not in text and "~~~" not in text):
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            ch, length = m.group(1)[0], len(m.group(1))
            lang = m.group(2).strip()
            close_re = re.compile(rf"^ {{0,3}}{re.escape(ch)}{{{length},}}\s*$")
            if is_card_lang(lang):
                body: list[str] = []
                i += 1
                while i < len(lines) and not close_re.match(lines[i]):
                    body.append(lines[i])
                    i += 1
                if i < len(lines):
                    i += 1
                out.append(card_fallback_line(lang, "\n".join(body)))
                continue
            out.append(lines[i])
            i += 1
            while i < len(lines) and not close_re.match(lines[i]):
                out.append(lines[i])
                i += 1
            if i < len(lines):
                out.append(lines[i])
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def default_apps_domain() -> str:
    try:
        import loam_deploy  # noqa: PLC0415
        d = (loam_deploy.read_domain() or "").strip().lower()
        if d and d != "example.com":
            return d
    except Exception:  # noqa: BLE001
        pass
    env = (os.environ.get("APPS_DOMAIN") or "").strip().lower()
    if env and env != "example.com":
        return env
    raw = str(lc.get("edge.domain", "") or lc.get("deploy.domain", "") or "").strip().lower()
    return "" if raw == "example.com" else raw


def is_inside_host(host: str, *, apps_domain: str = "", app_host: str = "") -> bool:
    norm = normalize_host(host)
    if not norm:
        return False
    norm_app = normalize_host(app_host)
    if norm_app and norm == norm_app:
        return True
    domain = (apps_domain or "").strip().lower().strip(".")
    if not domain:
        return False
    hn, port = _split_host_port(norm)
    if port is not None and port != 443:
        return False
    if hn == domain:
        return True
    if hn.endswith(f".{domain}"):
        if hn in (f"auth.{domain}", f"loam-ui-content.{domain}"):
            return False
        return True
    return False


def outside_hosts(declared: list[str] | tuple[str, ...], *,
                  apps_domain: str = "", app_host: str = "") -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in declared or []:
        h = normalize_host(raw)
        if not h or h in seen:
            continue
        if is_inside_host(h, apps_domain=apps_domain, app_host=app_host):
            continue
        seen.add(h)
        out.append(h)
    return out


def _safe_plugin_path(raw: str) -> bool:
    if not isinstance(raw, str) or not raw.startswith("/x/") or raw.startswith("//"):
        return False
    if any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in raw):
        return False
    path_only = re.split(r"[?#]", raw, maxsplit=1)[0]
    if "//" in path_only:
        return False
    return all(seg not in (".", "..") for seg in path_only.split("/"))


def classify_url(raw_url: str, *, apps_domain: str = "", app_host: str = "") -> dict[str, str]:
    s = str(raw_url or "").strip()
    if not s or any(ord(c) < 32 or ord(c) == 127 for c in s):
        raise CardError("Endpoint URL is empty or invalid.", 400)
    if s.startswith("/"):
        if _safe_plugin_path(s):
            return {"kind": "plugin", "url": s, "host": normalize_host(app_host)}
        raise CardError(
            "Relative Loam endpoints must start with /x/. Use loam.reply, "
            "loam.submit, or loam.saveKey for thread actions.", 403)
    try:
        u = urlsplit(s)
    except ValueError:
        raise CardError("Endpoint URL could not be parsed.", 400) from None
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise CardError("Only http and https endpoints are supported.", 400)
    if u.username is not None or u.password is not None:
        raise CardError("Endpoint URLs cannot include embedded credentials.", 400)
    host = normalize_host(s)
    if not host:
        raise CardError("Endpoint host is invalid.", 400)
    norm_app = normalize_host(app_host)
    if norm_app and host == norm_app:
        rel = u.path + (f"?{u.query}" if u.query else "")
        if _safe_plugin_path(rel):
            return {"kind": "plugin", "url": rel, "host": host}
        raise CardError(
            "Core Loam routes cannot be called with loam.send(); use loam.reply, "
            "loam.submit, or loam.saveKey.", 403)
    domain = (apps_domain or "").strip().lower().strip(".")
    hn = (u.hostname or "").lower().rstrip(".")
    try:
        port = u.port
    except ValueError:
        port = None
    if domain and scheme == "https" and port in (None, 443):
        if hn in (f"auth.{domain}", f"loam-ui-content.{domain}"):
            raise CardError("That host cannot be called from a card.", 403)
        if hn == domain:
            rel = u.path + (f"?{u.query}" if u.query else "")
            if _safe_plugin_path(rel):
                return {"kind": "plugin", "url": rel, "host": host}
            raise CardError(
                "Core Loam routes cannot be called with loam.send(); use loam.reply, "
                "loam.submit, or loam.saveKey.", 403)
        if hn.endswith(f".{domain}"):
            return {"kind": "app", "url": s, "host": hn}
    return {"kind": "outside", "url": s, "host": host}


# ---------------------------------------------------------------------------
# Private state files (<state>/cards/, mode 0700 / 0600)
# ---------------------------------------------------------------------------

def cards_dir() -> Path:
    return Path(os.environ.get("LOAM_CARDS_STATE") or (lc.STATE / "cards"))


def _inline_path() -> Path:
    return cards_dir() / "inline.json"


def _pending_path() -> Path:
    return cards_dir() / "pending.json"


def _data_path(thread_id: str, message_id: str) -> Path:
    safe_t = re.sub(r"[^A-Za-z0-9_.-]", "_", str(thread_id or ""))
    safe_m = re.sub(r"[^A-Za-z0-9_.-]", "_", str(message_id or ""))
    return cards_dir() / "data" / safe_t / f"{safe_m}.json"


def _now_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@contextlib.contextmanager
def _locked(name: str = ".cards.lock"):
    root = cards_dir()
    root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    lp = root / name
    fd = os.open(lp, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _read_json(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Structured submission payload storage (never shown in visible thread text)
# ---------------------------------------------------------------------------

def save_submission_data(thread_id: str, message_id: str, card_id: str, data: Any) -> int:
    try:
        encoded = json.dumps({"card_id": card_id, "data": data}, ensure_ascii=False)
    except (TypeError, ValueError):
        raise CardError("Card submission data must be JSON-serialisable.", 400) from None
    size = len(encoded.encode("utf-8"))
    if size > MAX_DATA_BYTES:
        raise CardError(f"Card data is too large (limit {MAX_DATA_BYTES // 1024} KB).", 413)
    path = _data_path(thread_id, message_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(encoded + "\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return size


def read_submission_data(thread_id: str | None, message_id: str | None) -> dict[str, Any] | None:
    if not thread_id or not message_id:
        return None
    doc = _read_json(_data_path(thread_id, message_id), {})
    if "data" not in doc:
        return None
    return doc


def save_card_note(thread_id: str, message_id: str, card_id: str, note: str) -> None:
    """Persist a private agent continuation note beside a card receipt message.

    Never written to the thread Markdown record; injected into the agent's
    transcript prompt by ``loam_threads.transcript()``.
    """
    clean = str(note or "").strip()[:4000]
    if not clean:
        return
    path = _data_path(thread_id, message_id)
    doc = _read_json(path, {})
    doc["card_id"] = card_id
    doc["note"] = clean
    _write_json(path, doc)


def read_card_note(thread_id: str | None, message_id: str | None) -> dict[str, Any] | None:
    if not thread_id or not message_id:
        return None
    doc = _read_json(_data_path(thread_id, message_id), {})
    if not isinstance(doc.get("note"), str) or not doc["note"].strip():
        return None
    return doc


def default_submit_summary(data: Any) -> str:
    if isinstance(data, list) and data and all(isinstance(x, (str, int, float)) for x in data):
        text = ", ".join(str(x).strip() for x in data if str(x).strip())
        if text:
            return text[:140]
    if isinstance(data, dict):
        if len(data) == 1:
            k, v = next(iter(data.items()))
            if isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
                joined = ", ".join(str(x).strip() for x in v if str(x).strip())
                if joined:
                    return f"{k}: {joined}"[:140]
            if isinstance(v, (str, int, float, bool)):
                return f"{k}: {v}"[:140]
        parts = []
        for k, v in list(data.items())[:4]:
            if isinstance(v, (str, int, float, bool)):
                parts.append(f"{k}: {v}")
        if parts:
            return " · ".join(parts)[:140]
    if isinstance(data, (str, int, float, bool)) and str(data).strip():
        return str(data).strip()[:140]
    return "Submitted card response"


def format_receipt_text(summary: str) -> str:
    clean = " ".join(str(summary or "").split()).strip()
    clean = re.sub(r"^✓\s*", "", clean).strip()
    if not clean:
        clean = "Answered"
    clean = clean[:400]
    return f"✓ {clean}"


# ---------------------------------------------------------------------------
# Inline card lifecycle
# ---------------------------------------------------------------------------

def card_source_message_id(msg: dict[str, Any] | None) -> str | None:
    """Return the source message id (e.g. ``m2``) when ``msg`` is a card
    receipt answering an inline card, else ``None``."""
    if not isinstance(msg, dict):
        return None
    receipt = msg.get("card_receipt")
    if not isinstance(receipt, dict):
        return None
    cid = str(receipt.get("card_id") or "").strip()
    m = _INLINE_ID_RE.fullmatch(cid)
    return m.group(1) if m else None


def has_agent_moved_on(msgs: list[dict[str, Any]], message_id: str, author: str) -> bool:
    """True when ``author`` has a later completed non-system message after
    ``message_id`` that is not simply a response to a card in ``message_id``."""
    seen = False
    for m in msgs:
        if m.get("id") == message_id:
            seen = True
            continue
        if not seen:
            continue
        if m.get("kind") == "system" or m.get("streaming"):
            continue
        if m.get("author") == author:
            if m.get("card_reply_to") == message_id:
                continue
            return True
    return False


def find_inline_card(thread_id: str, card_id: str, *,
                     apps_domain: str | None = None,
                     app_host: str = "") -> dict[str, Any]:
    import loam_threads as threads  # noqa: PLC0415

    m = _INLINE_ID_RE.fullmatch(str(card_id or "").strip())
    if not m:
        raise CardError("Invalid card id.", 400)
    msg_id, idx = m.group(1), int(m.group(2))
    meta, msgs, _ = threads.read(thread_id)
    target = next((row for row in msgs if row.get("id") == msg_id), None)
    if target is None:
        raise CardError(f"Message {msg_id} was not found in this thread.", 404)
    if threads.is_owner(target.get("author")) or target.get("kind") == "system":
        raise CardError("Only agent messages carry interactive cards.", 404)
    blocks = message_card_blocks(target)
    if idx >= len(blocks):
        raise CardError(f"Card {card_id} was not found in message {msg_id}.", 404)
    block = blocks[idx]
    domain = default_apps_domain() if apps_domain is None else apps_domain
    moved_on = has_agent_moved_on(msgs, msg_id, target.get("author") or "")
    with _locked():
        all_states = _read_json(_inline_path(), {})
        state = dict((all_states.get(thread_id) or {}).get(card_id) or {})
    status = state.get("status") or "open"
    return {
        "kind": "inline",
        "id": card_id,
        "thread_id": thread_id,
        "thread_title": meta.get("title") or thread_id,
        "message_id": msg_id,
        "index": idx,
        "persona": target.get("author") or "",
        "at": target.get("at") or "",
        "lang": block["lang"],
        "title": block["title"],
        "report": block.get("report") or "",
        "topic": block.get("topic") or "",
        "html": block["html"],
        "declared_hosts": list(block["hosts"]),
        "outside_hosts": outside_hosts(block["hosts"], apps_domain=domain, app_host=app_host),
        "moved_on": moved_on,
        "status": status,
        "state": state,
    }


def require_inline_active(card: dict[str, Any]) -> None:
    if card["status"] == "answered":
        raise CardError("This card has already been answered.", 409)
    if card["moved_on"]:
        raise CardError("This card is no longer waiting for an answer.", 409)


def thread_card_states(thread_id: str, msgs: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    with _locked():
        all_states = _read_json(_inline_path(), {})
        raw = dict(all_states.get(thread_id) or {})
    out: dict[str, dict[str, Any]] = {}
    for cid, st in raw.items():
        if not isinstance(st, dict):
            continue
        entry = {
            "status": st.get("status") or "open",
            **({"kind": st["kind"]} if st.get("kind") else {}),
            **({"summary": st["summary"]} if st.get("summary") else {}),
            **({"message_id": st["message_id"]} if st.get("message_id") else {}),
            **({"key_id": st["key_id"]} if st.get("key_id") else {}),
            **({"key_label": st["key_label"]} if st.get("key_label") else {}),
            **({"report_id": st["report_id"]} if st.get("report_id") else {}),
            **({"issue_url": st["issue_url"]} if st.get("issue_url") else {}),
            **({"issue_number": st["issue_number"]} if st.get("issue_number") else {}),
            **({"pr_url": st["pr_url"]} if st.get("pr_url") else {}),
            **({"pr_number": st["pr_number"]} if st.get("pr_number") else {}),
            **({"pr_state": st["pr_state"]} if st.get("pr_state") else {}),
            **({"updated": True} if st.get("updated") else {}),
            **({"reply": st["reply"]} if isinstance(st.get("reply"), dict) else {}),
            **({"repo": st["repo"]} if st.get("repo") else {}),
            **({"report_title": st["report_title"]} if st.get("report_title") else {}),
            **({"report_kind": st["report_kind"]} if st.get("report_kind") else {}),
            **({"topic": st["topic"]} if st.get("topic") else {}),
            **({"waiting": True} if st.get("waiting") else {}),
            **({"updated_at": st["updated_at"]} if st.get("updated_at") else {}),
        }
        out[cid] = entry
    return out


def set_inline_closed(thread_id: str, card_id: str, closed: bool) -> dict[str, Any]:
    card = find_inline_card(thread_id, card_id)
    if card["status"] == "answered":
        raise CardError("This card has already been answered.", 409)
    if not closed and card["moved_on"] and not card.get("report"):
        raise CardError("This card can no longer be reopened because the agent has moved on.", 409)
    now = _now_iso()
    with _locked():
        all_states = _read_json(_inline_path(), {})
        tmap = all_states.setdefault(thread_id, {})
        cur = dict(tmap.get(card_id) or {})
        cur["status"] = "closed" if closed else "open"
        if closed:
            cur["waiting"] = False
        cur["updated_at"] = now
        tmap[card_id] = cur
        _write_json(_inline_path(), all_states)
    return cur


def mark_inline_answered(thread_id: str, card_id: str, *, kind: str,
                         summary: str = "", message_id: str | None = None,
                         key_id: str | None = None, key_label: str | None = None,
                         extra: dict[str, Any] | None = None) -> dict[str, Any]:
    now = _now_iso()
    with _locked():
        all_states = _read_json(_inline_path(), {})
        tmap = all_states.setdefault(thread_id, {})
        cur = dict(tmap.get(card_id) or {})
        cur.update({
            "status": "answered",
            "waiting": False,
            "kind": kind,
            "summary": summary[:400],
            "updated_at": now,
        })
        if message_id:
            cur["message_id"] = message_id
        if key_id:
            cur["key_id"] = key_id
        if key_label:
            cur["key_label"] = key_label
        if isinstance(extra, dict):
            for ek in ("report_id", "issue_url", "issue_number", "pr_url", "pr_number",
                       "pr_state", "updated", "reply", "repo", "report_title", "report_kind", "topic"):
                if extra.get(ek) is not None and extra.get(ek) != "":
                    cur[ek] = extra[ek]
        tmap[card_id] = cur
        _write_json(_inline_path(), all_states)
    return cur


def register_message_cards(thread_id: str, msg: dict[str, Any], *,
                           unattended: bool = False) -> dict[str, Any]:
    """Track inline cards on a newly persisted agent message.

    - Clears ``waiting`` on any earlier inline card authored by ``msg['author']``
      in ``thread_id`` (the agent has moved on).
    - When ``unattended`` is True (wake/cron bulletin, external post, or no one
      is actively viewing the thread), marks new cards as ``waiting`` in
      Settings and returns those that have not been notified yet.
    """
    author = str(msg.get("author") or "").strip()
    msg_id = str(msg.get("id") or "").strip()
    if not author or not msg_id or msg.get("kind") == "system":
        return {"changed": False, "to_notify": []}
    blocks = message_card_blocks(msg)
    now = _now_iso()
    changed = False
    to_notify: list[dict[str, Any]] = []
    card_reply_to = str(msg.get("card_reply_to") or "").strip()
    with _locked():
        all_states = _read_json(_inline_path(), {})
        tmap = dict(all_states.get(thread_id) or {})
        # Clear waiting flag on earlier unanswered cards from the same author,
        # except sibling cards in the message this turn is answering.
        for cid, st in list(tmap.items()):
            if not isinstance(st, dict) or not st.get("waiting"):
                continue
            if st.get("persona") == author and not cid.startswith(f"{msg_id}:"):
                if card_reply_to and cid.startswith(f"{card_reply_to}:"):
                    continue
                updated = dict(st)
                updated["waiting"] = False
                updated["updated_at"] = now
                tmap[cid] = updated
                changed = True
        if unattended and blocks:
            for b in blocks:
                cid = f"{msg_id}:{b['index']}"
                cur = dict(tmap.get(cid) or {})
                if cur.get("status") == "answered":
                    continue
                cur.setdefault("status", "open")
                cur["waiting"] = True
                cur["persona"] = author
                cur["title"] = b["title"]
                cur["created_at"] = cur.get("created_at") or (msg.get("at") or now)
                cur["updated_at"] = now
                if not cur.get("notified"):
                    cur["notified"] = True
                    to_notify.append({
                        "card_id": cid,
                        "thread_id": thread_id,
                        "persona": author,
                        "title": b["title"],
                    })
                tmap[cid] = cur
                changed = True
        if changed:
            all_states[thread_id] = tmap
            _write_json(_inline_path(), all_states)
    return {"changed": changed, "to_notify": to_notify}


def forget_thread(thread_id: str) -> None:
    """Drop stored card state for a deleted thread."""
    with _locked():
        all_states = _read_json(_inline_path(), {})
        if thread_id in all_states:
            del all_states[thread_id]
            _write_json(_inline_path(), all_states)
        pending = _read_json(_pending_path(), [])
        kept = [p for p in pending if p.get("thread_id") != thread_id]
        if len(kept) != len(pending):
            _write_json(_pending_path(), kept)


# ---------------------------------------------------------------------------
# Secret saving (never returns, logs, or writes secret into thread/prompt)
# ---------------------------------------------------------------------------

def _slug_for_key(raw: str) -> tuple[str, str]:
    orig = str(raw or "").strip()
    if not orig:
        raise CardError("Key name is required.", 400)
    if loam_keys.PROVIDER_ID.fullmatch(orig):
        return orig, ""
    slug = re.sub(r"[^a-z0-9]+", "-", orig.lower()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"key-{slug}" if slug else ""
    slug = slug[:40].rstrip("-")
    if not slug or not loam_keys.PROVIDER_ID.fullmatch(slug):
        raise CardError("Key name must include letters or digits.", 400)
    return slug, orig[: loam_keys.LABEL_MAX]


def _collect_secret_strings(payload: dict[str, Any]) -> dict[str, str]:
    secrets_map: dict[str, str] = {}
    val = payload.get("value")
    if isinstance(val, str) and val.strip():
        secrets_map["_value"] = val.strip()
    vals = payload.get("values")
    if isinstance(vals, dict):
        for k, v in vals.items():
            if isinstance(v, str) and v.strip():
                secrets_map[str(k)] = v.strip()
    return secrets_map


def scrub_secret_text(text: str, secret_values: dict[str, str]) -> str:
    if not text or not secret_values:
        return text
    return loam_keys._redact_values(text, secret_values)


def save_key_for_card(payload: dict[str, Any], *, by: str | None = None) -> dict[str, Any]:
    """Save a secret into Loam's shared/plugin/project/custom key store.

    Returns ONLY safe metadata (never raw key material) and scrubs the secret
    out of any error or caller-supplied summary.
    """
    if not isinstance(payload, dict):
        raise CardError("Send key payload as JSON.", 400)
    secret_values = _collect_secret_strings(payload)
    if not secret_values:
        raise CardError("Paste the key first.", 400)
    pid, derived_label = _slug_for_key(payload.get("name") or payload.get("provider") or "")
    label = (str(payload.get("label") or "").strip()[: loam_keys.LABEL_MAX]) or derived_label
    field = str(payload.get("field") or "").strip() or None
    plugin = str(payload.get("plugin") or "").strip() or None
    project = str(payload.get("project") or "").strip() or None
    body: dict[str, Any] = {}
    if isinstance(payload.get("values"), dict):
        body["values"] = payload["values"]
    elif "value" in payload:
        body["value"] = payload["value"]
    try:
        if plugin:
            saved = loam_keys.set_own(pid, plugin, body, by=by)
        elif project:
            saved = loam_keys.set_project(pid, project, body, by=by)
        else:
            saved = loam_keys.set_custom(pid, body, label=label or None, field=field, by=by)
    except loam_keys.KeyError_ as exc:
        raise CardError(scrub_secret_text(str(exc), secret_values), exc.status) from None

    display_name = label or saved.get("name") or pid
    fields = saved.get("fields") or []
    field_name = field.upper() if field else (fields[0]["name"] if fields else "")
    raw_summary = str(payload.get("summary") or "").strip()
    if raw_summary:
        summary = scrub_secret_text(raw_summary, secret_values)
    else:
        summary = f"Saved {display_name}"
    return {
        "id": saved.get("id") or pid,
        "name": display_name,
        "field": field_name,
        "checked": saved.get("checked"),
        "summary": summary[:300],
    }


# ---------------------------------------------------------------------------
# Outbound endpoint sends (strictly enforces declared outside hosts)
# ---------------------------------------------------------------------------

def _clean_headers(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if not isinstance(k, str):
            continue
        name = k.strip()
        if not name or not re.fullmatch(r"[A-Za-z0-9-]+", name):
            continue
        if name.lower() in _STRIP_REQ_HEADERS:
            continue
        val = str(v if v is not None else "")
        if "\r" in val or "\n" in val or len(val) > 4096:
            continue
        out[name] = val
    return out


class _HostCheckedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str], broker_host: str):
        self._allowed = allowed_hosts
        self._broker = broker_host
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise CardError("Too many redirects from endpoint.", 502)
        resolved = urljoin(req.full_url, newurl)
        host = normalize_host(resolved)
        if not host or (self._broker and host == self._broker):
            raise CardError("Endpoint redirected to a disallowed address.", 403)
        if host not in self._allowed:
            raise CardError(
                f"Blocked redirect to undeclared outside host {host}.", 403)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def prepare_send(payload: dict[str, Any], *,
                 declared_hosts: list[str],
                 apps_domain: str = "",
                 app_host: str = "",
                 broker_host: str = "") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise CardError("Send request must be a JSON object.", 400)
    method = str(payload.get("method") or ("POST" if "body" in payload else "GET")).upper()
    if method not in ALLOWED_METHODS:
        raise CardError(f"Unsupported HTTP method {method!r}.", 400)
    info = classify_url(payload.get("url") or "", apps_domain=apps_domain, app_host=app_host)
    norm_broker = normalize_host(broker_host)
    if norm_broker and info["host"] == norm_broker:
        raise CardError("The internal session broker cannot be called from a card.", 403)
    allowed_outside = set(outside_hosts(declared_hosts, apps_domain=apps_domain, app_host=app_host))
    if info["kind"] == "outside" and info["host"] not in allowed_outside:
        raise CardError(
            f"This card did not declare {info['host']} in its send list.", 403)
    headers = _clean_headers(payload.get("headers"))
    body_bytes: bytes | None = None
    if method not in ("GET", "HEAD") and "body" in payload and payload["body"] is not None:
        raw_body = payload["body"]
        if isinstance(raw_body, str):
            body_bytes = raw_body.encode("utf-8")
        else:
            try:
                body_bytes = json.dumps(raw_body, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError):
                raise CardError("Request body must be text or JSON.", 400) from None
            if not any(k.lower() == "content-type" for k in headers):
                headers["Content-Type"] = "application/json"
        if payload.get("jsonBody") and not any(k.lower() == "content-type" for k in headers):
            headers["Content-Type"] = "application/json"
        if len(body_bytes) > MAX_SEND_BODY_BYTES:
            raise CardError(f"Request body exceeds {MAX_SEND_BODY_BYTES // 1024} KB.", 413)
    headers.setdefault("User-Agent", "Loam-Card/1")
    return {
        "kind": info["kind"],
        "url": info["url"],
        "host": info["host"],
        "method": method,
        "headers": headers,
        "body_bytes": body_bytes,
        "allowed_outside": allowed_outside,
        "broker_host": norm_broker,
    }


def execute_outside_send(spec: dict[str, Any]) -> dict[str, Any]:
    if spec["kind"] != "outside":
        raise CardError("Expected an outside endpoint.", 400)
    req = urllib.request.Request(
        spec["url"],
        data=spec["body_bytes"],
        headers=spec["headers"],
        method=spec["method"],
    )
    opener = urllib.request.build_opener(
        _HostCheckedRedirect(spec["allowed_outside"], spec["broker_host"])
    )
    try:
        with opener.open(req, timeout=SEND_TIMEOUT_S) as resp:
            status = int(resp.status)
            ctype = resp.headers.get("Content-Type") or ""
            raw = resp.read(MAX_SEND_RESP_BYTES + 1)
    except CardError:
        raise
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        ctype = exc.headers.get("Content-Type") if exc.headers else ""
        try:
            raw = exc.read(MAX_SEND_RESP_BYTES + 1)
        except OSError:
            raw = b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise CardError(f"Could not reach {spec['host']}: {reason}", 502) from None
    truncated = len(raw) > MAX_SEND_RESP_BYTES
    if truncated:
        raw = raw[:MAX_SEND_RESP_BYTES]
    text = raw.decode("utf-8", errors="replace")
    parsed: Any = None
    if "json" in ctype.lower() or text.lstrip().startswith(("{", "[")):
        with contextlib.suppress(ValueError):
            parsed = json.loads(text)
    return {
        "ok": 200 <= status < 300,
        "status": status,
        "host": spec["host"],
        "content_type": ctype,
        "text": text,
        "data": parsed,
        **({"truncated": True} if truncated else {}),
    }


# ---------------------------------------------------------------------------
# Plugin-raised pending cards (the shared thread <-> Settings seam)
# ---------------------------------------------------------------------------

def _public_pending(item: dict[str, Any], *, apps_domain: str = "", app_host: str = "") -> dict[str, Any]:
    declared = list(item.get("send") or [])
    out_hosts = outside_hosts(declared, apps_domain=apps_domain, app_host=app_host)
    labels = item.get("send_labels") if isinstance(item.get("send_labels"), dict) else {}
    clean_labels = {h: str(labels[h])[:80] for h in out_hosts if isinstance(labels.get(h), str) and labels[h].strip()}
    return {
        "id": item["id"],
        "source": "plugin",
        "plugin": item.get("plugin") or "",
        **({"external_id": item["external_id"]} if item.get("external_id") else {}),
        **({"thread_id": item["thread_id"]} if item.get("thread_id") else {}),
        **({"message_id": item["message_id"]} if item.get("message_id") else {}),
        **({"persona": item["persona"]} if item.get("persona") else {}),
        "title": item.get("title") or "",
        **({"kicker": item["kicker"]} if item.get("kicker") else {}),
        "html": item.get("html") or "",
        "send": declared,
        "outside_hosts": out_hosts,
        **({"send_labels": clean_labels} if clean_labels else {}),
        **({"settings_path": item["settings_path"]} if item.get("settings_path") else {}),
        **({"has_resume": True} if item.get("resume") else {}),
        "status": item.get("status") or "pending",
        "closed": bool(item.get("closed")),
        "created_at": item.get("created_at") or "",
        **({"expires_at": item["expires_at"]} if item.get("expires_at") else {}),
        **({"resolved_at": item["resolved_at"]} if item.get("resolved_at") else {}),
        **({"resolution": item["resolution"]} if item.get("resolution") else {}),
    }


def _prune_expired(items: list[dict[str, Any]], now_ts: float) -> bool:
    changed = False
    for item in items:
        if item.get("status") == "pending" and float(item.get("expires_ts") or 0) <= now_ts:
            item["status"] = "expired"
            item["resolved_at"] = _now_iso(now_ts)
            changed = True
    # Keep resolved entries for 48 hours so late polls / idempotent calls see them.
    cutoff = now_ts - 48 * 3600
    before = len(items)
    items[:] = [
        item for item in items
        if item.get("status") == "pending" or float(item.get("updated_ts") or item.get("expires_ts") or now_ts) >= cutoff
    ]
    if len(items) != before:
        changed = True
    return changed


def _clean_send_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.split(",") if p.strip()]
    if not isinstance(raw, list):
        raise CardError("`send` must be a list of hostnames.", 400)
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        h = normalize_host(str(entry or ""))
        if not h:
            raise CardError(f"Invalid host in `send`: {entry!r}", 400)
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def _clean_send_labels(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        h = normalize_host(str(k or ""))
        if h and isinstance(v, str) and v.strip():
            out[h] = " ".join(v.split())[:80]
    return out


_RESUME_STATUSES = ("answered", "cancelled", "expired")
_PERSONA_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


def clean_resume(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize optional ``resume`` continuation intent on a
    pending plugin card (used on create, patch, and resolve)."""
    if raw is None or raw is False:
        return None
    if raw is True:
        return {"wake": True, "post_receipt": True, "on_statuses": ["answered"]}
    if not isinstance(raw, dict):
        raise CardError("`resume` must be an object or boolean.", 400)
    out: dict[str, Any] = {
        "wake": raw.get("wake", True) is not False,
        "post_receipt": raw.get("post_receipt", True) is not False,
    }
    persona = str(raw.get("persona") or "").strip().lower()
    if persona:
        if not _PERSONA_SLUG_RE.fullmatch(persona):
            raise CardError("`resume.persona` must be a valid persona id.", 400)
        out["persona"] = persona
    prompt = raw.get("prompt")
    if prompt is not None:
        if not isinstance(prompt, str):
            raise CardError("`resume.prompt` must be a string.", 400)
        clean_prompt = prompt.strip()[:4000]
        if clean_prompt:
            out["prompt"] = clean_prompt
    summary = raw.get("summary")
    if summary is not None:
        if not isinstance(summary, str):
            raise CardError("`resume.summary` must be a string.", 400)
        clean_summary = " ".join(summary.split()).strip()[:300]
        if clean_summary:
            out["summary"] = clean_summary
    raw_statuses = raw.get("on_statuses")
    if raw_statuses is None:
        out["on_statuses"] = ["answered"]
    else:
        if isinstance(raw_statuses, str):
            raw_statuses = [raw_statuses]
        if not isinstance(raw_statuses, list) or not raw_statuses:
            raise CardError("`resume.on_statuses` must be a non-empty list.", 400)
        statuses: list[str] = []
        for s in raw_statuses:
            st = str(s or "").strip().lower()
            if st not in _RESUME_STATUSES:
                raise CardError(
                    "`resume.on_statuses` entries must be answered, cancelled, or expired.", 400
                )
            if st not in statuses:
                statuses.append(st)
        out["on_statuses"] = statuses
    return out


def _check_scope(item_plugin: str | None, scope_plugin: str | None) -> None:
    if scope_plugin and (item_plugin or "").strip().lower() != scope_plugin:
        raise CardError("That card belongs to another plugin.", 403)


def _check_scoped_callback(callback_url: str | None, scope_plugin: str | None) -> None:
    if not callback_url or not scope_plugin:
        return
    if not (callback_url == f"/x/{scope_plugin}" or callback_url.startswith(f"/x/{scope_plugin}/")):
        raise CardError(
            f"`callback_url` must be under /x/{scope_plugin}/ for this plugin.", 403
        )


def create_pending_card(payload: dict[str, Any], *,
                        scope_plugin: str | None = None,
                        apps_domain: str | None = None,
                        app_host: str = "") -> tuple[dict[str, Any], bool]:
    """Raise (or update by ``dedupe_key`` / ``(plugin, external_id)``) a plugin card.

    Returns ``(public_card, should_notify)``.
    """
    if not isinstance(payload, dict):
        raise CardError("Card payload must be a JSON object.", 400)
    raw_plugin = str(payload.get("plugin") or "").strip().lower()
    if scope_plugin:
        if raw_plugin and raw_plugin != scope_plugin:
            raise CardError(
                f"Plugin mismatch: this endpoint is scoped to {scope_plugin!r}.", 403
            )
        plugin = scope_plugin
    else:
        plugin = raw_plugin
    if not plugin or not _PLUGIN_ID_RE.fullmatch(plugin):
        raise CardError("`plugin` must be a lowercase plugin id.", 400)
    html = payload.get("html")
    if not isinstance(html, str) or not html.strip():
        raise CardError("`html` is required for a card.", 400)
    if len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise CardError(f"Card `html` exceeds {MAX_HTML_BYTES // 1024} KB.", 413)
    title = " ".join(str(payload.get("title") or "").split()).strip()[:140] or card_title("card", html)
    kicker = " ".join(str(payload.get("kicker") or "").split()).strip()[:120]
    send = _clean_send_list(payload.get("send"))
    send_labels = _clean_send_labels(payload.get("send_labels"))
    thread_id = str(payload.get("thread_id") or "").strip() or None
    message_id = str(payload.get("message_id") or "").strip() or None
    persona = str(payload.get("persona") or "").strip().lower() or None
    external_id = str(payload.get("external_id") or "").strip()[:120] or None
    dedupe_key = str(payload.get("dedupe_key") or "").strip()[:200] or None
    settings_path = str(payload.get("settings_path") or "").strip()[:120] or None
    callback_url = str(payload.get("callback_url") or "").strip() or None
    if callback_url is not None and not _safe_plugin_path(callback_url):
        raise CardError("`callback_url` must be a relative plugin route under /x/<plugin>/.", 400)
    _check_scoped_callback(callback_url, scope_plugin)
    has_resume_field = "resume" in payload
    resume_cfg = clean_resume(payload.get("resume")) if has_resume_field else None
    raw_ttl = payload.get("ttl_seconds", DEFAULT_TTL_S)
    try:
        ttl = int(raw_ttl)
    except (TypeError, ValueError):
        raise CardError("`ttl_seconds` must be an integer.", 400) from None
    ttl = max(60, min(MAX_TTL_S, ttl))
    want_notify = payload.get("notify", True) is not False

    now_ts = time.time()
    now_iso = _now_iso(now_ts)
    exp_ts = now_ts + ttl
    exp_iso = _now_iso(exp_ts)
    domain = default_apps_domain() if apps_domain is None else apps_domain
    thread_surface: str | None = None
    if thread_id:
        try:
            import loam_threads as threads_mod  # noqa: PLC0415
            tmeta, _, _ = threads_mod.read(thread_id)
            if not threads_mod.is_app_thread(tmeta):
                thread_surface = tmeta.get("surface")
        except Exception:  # noqa: BLE001
            thread_surface = None

    with _locked():
        items = _read_json(_pending_path(), [])
        _prune_expired(items, now_ts)
        match = None
        for item in items:
            if item.get("status") != "pending" or item.get("plugin") != plugin:
                continue
            if external_id and item.get("external_id") == external_id:
                match = item
                break
            if dedupe_key and item.get("dedupe_key") == dedupe_key:
                match = item
                break
        if match is not None:
            match.update({
                "title": title,
                "kicker": kicker,
                "html": html,
                "send": send,
                "send_labels": send_labels,
                "thread_id": thread_id if thread_id is not None else match.get("thread_id"),
                **({"thread_surface": thread_surface} if thread_surface else {}),
                "message_id": message_id if message_id is not None else match.get("message_id"),
                "persona": persona if persona is not None else match.get("persona"),
                "callback_url": callback_url if callback_url is not None else match.get("callback_url"),
                "settings_path": settings_path if settings_path is not None else match.get("settings_path"),
                "resume": resume_cfg if has_resume_field else match.get("resume"),
                "expires_ts": exp_ts,
                "expires_at": exp_iso,
                "updated_ts": now_ts,
            })
            should_notify = False
            saved = dict(match)
        else:
            open_count = sum(1 for item in items if item.get("status") == "pending")
            if open_count >= MAX_PENDING_CARDS:
                raise CardError("Too many pending cards waiting for the owner.", 429)
            record = {
                "id": f"pc-{secrets.token_hex(8)}",
                "plugin": plugin,
                "external_id": external_id,
                "dedupe_key": dedupe_key,
                "thread_id": thread_id,
                **({"thread_surface": thread_surface} if thread_surface else {}),
                "message_id": message_id,
                "persona": persona,
                "title": title,
                "kicker": kicker,
                "html": html,
                "send": send,
                "send_labels": send_labels,
                "callback_url": callback_url,
                "settings_path": settings_path,
                "resume": resume_cfg,
                "status": "pending",
                "closed": False,
                "created_at": now_iso,
                "created_ts": now_ts,
                "updated_ts": now_ts,
                "expires_ts": exp_ts,
                "expires_at": exp_iso,
                "notified": bool(want_notify),
            }
            items.append(record)
            should_notify = bool(want_notify)
            saved = dict(record)
        _write_json(_pending_path(), items)

    return _public_pending(saved, apps_domain=domain, app_host=app_host), should_notify


def get_pending_card(card_id: str, *, include_internal: bool = False,
                     scope_plugin: str | None = None,
                     apps_domain: str | None = None, app_host: str = "") -> dict[str, Any]:
    if not _PENDING_ID_RE.fullmatch(str(card_id or "").strip()):
        raise CardError("Invalid pending card id.", 404)
    now_ts = time.time()
    domain = default_apps_domain() if apps_domain is None else apps_domain
    with _locked():
        items = _read_json(_pending_path(), [])
        changed = _prune_expired(items, now_ts)
        found = next((dict(item) for item in items if item.get("id") == card_id), None)
        if changed:
            _write_json(_pending_path(), items)
    if found is None:
        raise CardError(f"No pending card {card_id!r}.", 404)
    _check_scope(found.get("plugin"), scope_plugin)
    if include_internal:
        return found
    return _public_pending(found, apps_domain=domain, app_host=app_host)


def update_pending_card(card_id: str, payload: dict[str, Any], *,
                        scope_plugin: str | None = None,
                        apps_domain: str | None = None, app_host: str = "") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise CardError("Patch payload must be a JSON object.", 400)
    if scope_plugin and payload.get("plugin") and str(payload.get("plugin")).strip().lower() != scope_plugin:
        raise CardError(f"Plugin mismatch: this endpoint is scoped to {scope_plugin!r}.", 403)
    now_ts = time.time()
    domain = default_apps_domain() if apps_domain is None else apps_domain
    with _locked():
        items = _read_json(_pending_path(), [])
        _prune_expired(items, now_ts)
        item = next((r for r in items if r.get("id") == card_id), None)
        if item is None:
            raise CardError(f"No pending card {card_id!r}.", 404)
        _check_scope(item.get("plugin"), scope_plugin)
        if item.get("status") != "pending":
            raise CardError("That card is already resolved.", 409)
        if "html" in payload:
            html = payload["html"]
            if not isinstance(html, str) or not html.strip():
                raise CardError("`html` must be a non-empty string.", 400)
            if len(html.encode("utf-8")) > MAX_HTML_BYTES:
                raise CardError(f"Card `html` exceeds {MAX_HTML_BYTES // 1024} KB.", 413)
            item["html"] = html
        if "title" in payload:
            item["title"] = " ".join(str(payload["title"] or "").split()).strip()[:140]
        if "kicker" in payload:
            item["kicker"] = " ".join(str(payload["kicker"] or "").split()).strip()[:120]
        if "send" in payload:
            item["send"] = _clean_send_list(payload["send"])
        if "send_labels" in payload:
            item["send_labels"] = _clean_send_labels(payload["send_labels"])
        if "callback_url" in payload:
            cb = str(payload["callback_url"] or "").strip() or None
            if cb is not None and not _safe_plugin_path(cb):
                raise CardError("`callback_url` must start with /x/.", 400)
            _check_scoped_callback(cb, scope_plugin)
            item["callback_url"] = cb
        if "resume" in payload:
            item["resume"] = clean_resume(payload["resume"])
        if "ttl_seconds" in payload:
            try:
                ttl = max(60, min(MAX_TTL_S, int(payload["ttl_seconds"])))
            except (TypeError, ValueError):
                raise CardError("`ttl_seconds` must be an integer.", 400) from None
            item["expires_ts"] = now_ts + ttl
            item["expires_at"] = _now_iso(now_ts + ttl)
        item["updated_ts"] = now_ts
        saved = dict(item)
        _write_json(_pending_path(), items)
    return _public_pending(saved, apps_domain=domain, app_host=app_host)


def set_pending_closed(card_id: str, closed: bool, *,
                       scope_plugin: str | None = None,
                       apps_domain: str | None = None, app_host: str = "") -> dict[str, Any]:
    now_ts = time.time()
    domain = default_apps_domain() if apps_domain is None else apps_domain
    with _locked():
        items = _read_json(_pending_path(), [])
        _prune_expired(items, now_ts)
        item = next((r for r in items if r.get("id") == card_id), None)
        if item is None:
            raise CardError(f"No pending card {card_id!r}.", 404)
        _check_scope(item.get("plugin"), scope_plugin)
        if item.get("status") != "pending":
            raise CardError("That card is already resolved.", 409)
        item["closed"] = bool(closed)
        item["updated_ts"] = now_ts
        saved = dict(item)
        _write_json(_pending_path(), items)
    return _public_pending(saved, apps_domain=domain, app_host=app_host)


def resolve_pending_card(card_id: str, *,
                         status: str = "answered",
                         summary: str = "",
                         kind: str = "",
                         by: str | None = None,
                         message_id: str | None = None,
                         key_id: str | None = None,
                         key_label: str | None = None,
                         scope_plugin: str | None = None,
                         apps_domain: str | None = None,
                         app_host: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve a pending plugin card atomically. Returns ``(public_card, internal_record)``."""
    if status not in ("answered", "cancelled", "expired"):
        raise CardError("`status` must be answered, cancelled, or expired.", 400)
    now_ts = time.time()
    now_iso = _now_iso(now_ts)
    domain = default_apps_domain() if apps_domain is None else apps_domain
    with _locked():
        items = _read_json(_pending_path(), [])
        _prune_expired(items, now_ts)
        item = next((r for r in items if r.get("id") == card_id), None)
        if item is None:
            raise CardError(f"No pending card {card_id!r}.", 404)
        _check_scope(item.get("plugin"), scope_plugin)
        if item.get("status") != "pending":
            raise CardError("This card has already been resolved.", 409)
        item["status"] = status
        item["closed"] = False
        item["resolved_at"] = now_iso
        item["updated_ts"] = now_ts
        res: dict[str, Any] = {"status": status, "at": now_iso}
        if summary:
            res["summary"] = str(summary)[:400]
        if kind:
            res["kind"] = kind
        if by:
            res["by"] = by
        if message_id:
            res["message_id"] = message_id
        if key_id:
            res["key_id"] = key_id
        if key_label:
            res["key_label"] = key_label
        item["resolution"] = res
        saved = dict(item)
        _write_json(_pending_path(), items)
    return _public_pending(saved, apps_domain=domain, app_host=app_host), saved


def attach_resolution_message(card_id: str, message_id: str, *,
                              summary: str | None = None,
                              apps_domain: str | None = None,
                              app_host: str = "") -> dict[str, Any] | None:
    """Record ``message_id`` on an already-resolved card after the receipt posts."""
    if not message_id:
        return None
    domain = default_apps_domain() if apps_domain is None else apps_domain
    with _locked():
        items = _read_json(_pending_path(), [])
        item = next((r for r in items if r.get("id") == card_id), None)
        if item is None:
            return None
        res = dict(item.get("resolution") or {})
        res["message_id"] = message_id
        if summary:
            res["summary"] = str(summary)[:400]
        item["resolution"] = res
        saved = dict(item)
        _write_json(_pending_path(), items)
    return _public_pending(saved, apps_domain=domain, app_host=app_host)


def delete_pending_card(card_id: str, *, scope_plugin: str | None = None) -> dict[str, Any]:
    now_ts = time.time()
    with _locked():
        items = _read_json(_pending_path(), [])
        _prune_expired(items, now_ts)
        found = next((dict(r) for r in items if r.get("id") == card_id), None)
        if found is None:
            raise CardError(f"No pending card {card_id!r}.", 404)
        _check_scope(found.get("plugin"), scope_plugin)
        items[:] = [r for r in items if r.get("id") != card_id]
        _write_json(_pending_path(), items)
    return found


def list_pending_cards(*, thread_id: str | None = None,
                       plugin: str | None = None,
                       status: str = "pending",
                       include_inline: bool = True,
                       apps_domain: str | None = None,
                       app_host: str = "") -> list[dict[str, Any]]:
    """Return pending cards for a thread or for Settings' unified waiting queue."""
    import loam_threads as threads  # noqa: PLC0415

    now_ts = time.time()
    domain = default_apps_domain() if apps_domain is None else apps_domain
    out: list[dict[str, Any]] = []
    with _locked():
        items = _read_json(_pending_path(), [])
        changed = _prune_expired(items, now_ts)
        if changed:
            _write_json(_pending_path(), items)
        inline_all = _read_json(_inline_path(), {}) if include_inline else {}
        plugin_snap = [dict(r) for r in items]

    app_thread_cache: dict[str, bool] = {}

    def _is_app_tid(tid: str | None) -> bool:
        if not tid:
            return True
        if tid in app_thread_cache:
            return app_thread_cache[tid]
        try:
            meta, _, _ = threads.read(tid)
            res = threads.is_app_thread(meta)
        except Exception:  # noqa: BLE001
            # Fail closed on deleted/unreadable threads so orphaned surface
            # cards can never leak into the app's Waiting on you queue.
            res = False
        app_thread_cache[tid] = res
        return res

    for item in plugin_snap:
        if status != "all" and item.get("status") != status:
            continue
        if thread_id and item.get("thread_id") != thread_id:
            continue
        if plugin and item.get("plugin") != plugin:
            continue
        if not thread_id and not plugin:
            tsurf = item.get("thread_surface")
            if tsurf and tsurf != "app":
                continue
            if item.get("thread_id") and not _is_app_tid(item.get("thread_id")):
                continue
        out.append(_public_pending(item, apps_domain=domain, app_host=app_host))

    if include_inline and status in ("pending", "all") and not plugin:
        stale_keys: list[tuple[str, str]] = []
        for tid, tmap in inline_all.items():
            if thread_id and tid != thread_id:
                continue
            if not isinstance(tmap, dict):
                continue
            waiting_ids = [
                cid for cid, st in tmap.items()
                if isinstance(st, dict) and st.get("waiting") and st.get("status", "open") == "open"
            ]
            if not waiting_ids:
                continue
            try:
                meta, msgs, _ = threads.read(tid)
            except Exception:  # noqa: BLE001
                for cid in waiting_ids:
                    stale_keys.append((tid, cid))
                continue
            if not thread_id and not threads.is_app_thread(meta):
                continue
            by_id = {m.get("id"): m for m in msgs}
            for cid in waiting_ids:
                m_id = _INLINE_ID_RE.fullmatch(cid)
                if not m_id:
                    stale_keys.append((tid, cid))
                    continue
                msg_id, idx = m_id.group(1), int(m_id.group(2))
                msg = by_id.get(msg_id)
                if not msg or has_agent_moved_on(msgs, msg_id, msg.get("author") or ""):
                    stale_keys.append((tid, cid))
                    continue
                blocks = message_card_blocks(msg)
                if idx >= len(blocks):
                    stale_keys.append((tid, cid))
                    continue
                block = blocks[idx]
                st = tmap[cid]
                declared = list(block["hosts"])
                title = block["title"]
                report_id = block.get("report") or ""
                report_topic = block.get("topic") or ""
                if report_id:
                    try:
                        import loam_report_delivery as report_delivery  # noqa: PLC0415
                        rstat = report_delivery.status_for_card(report_id, report_topic or None)
                        if rstat["state"] not in ("open", "pushed"):
                            stale_keys.append((tid, cid))
                            continue
                        if rstat.get("relay_host") and rstat["relay_host"] not in declared:
                            declared.append(rstat["relay_host"])
                        if rstat.get("outside_host") and rstat["outside_host"] not in declared:
                            declared.append(rstat["outside_host"])
                        rtitle = (rstat.get("report") or {}).get("title") or ""
                        if rtitle:
                            title = rtitle
                        if rstat.get("topic") and not report_topic:
                            report_topic = rstat["topic"]
                    except Exception:  # noqa: BLE001
                        pass
                out_hosts = outside_hosts(declared, apps_domain=domain, app_host=app_host)
                out.append({
                    "id": f"inline:{tid}:{cid}",
                    "card_id": cid,
                    "source": "inline",
                    "thread_id": tid,
                    "thread_title": meta.get("title") or tid,
                    "message_id": msg_id,
                    "persona": msg.get("author") or "",
                    "lang": block["lang"],
                    "title": title,
                    **({"report": report_id} if report_id else {}),
                    **({"topic": report_topic} if report_topic else {}),
                    "html": block["html"],
                    "send": declared,
                    "outside_hosts": out_hosts,
                    "status": "pending",
                    "closed": False,
                    "created_at": st.get("created_at") or msg.get("at") or "",
                })
        if stale_keys:
            with _locked():
                cur_all = _read_json(_inline_path(), {})
                dirty = False
                for tid, cid in stale_keys:
                    entry = (cur_all.get(tid) or {}).get(cid)
                    if isinstance(entry, dict) and entry.get("waiting"):
                        entry["waiting"] = False
                        dirty = True
                if dirty:
                    _write_json(_inline_path(), cur_all)

    out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return out


def dispatch_plugin_callback(record: dict[str, Any], resolution: dict[str, Any],
                             *, data: Any = None) -> None:
    """Best-effort loopback POST to a plugin's declared ``callback_url`` when
    its pending card is answered from the thread or Settings."""
    cb = record.get("callback_url")
    if not cb or not _safe_plugin_path(cb):
        return
    m = re.match(r"^/x/([a-z][a-z0-9-]*)(/.*)$", cb)
    if not m:
        return
    pid, subpath = m.group(1), m.group(2)
    try:
        import loam_plugin_servers  # noqa: PLC0415
        port = loam_plugin_servers.read_ports().get(pid)
    except Exception:  # noqa: BLE001
        port = None
    if not port:
        return
    body = json.dumps({
        "card_id": record["id"],
        "external_id": record.get("external_id"),
        "plugin": record.get("plugin"),
        "thread_id": record.get("thread_id"),
        "message_id": record.get("message_id"),
        "resolution": resolution,
        **({"data": data} if data is not None else {}),
    }, ensure_ascii=False).encode("utf-8")
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=5)
        conn.request("POST", subpath, body=body, headers={
            "Content-Type": "application/json",
            "X-Loam-Card-Callback": "1",
        })
        resp = conn.getresponse()
        resp.read(4096)
        conn.close()
    except OSError as exc:
        print(f"cards: callback {cb} failed: {exc}", file=sys.stderr, flush=True)


def notify_waiting_card(*, persona: str | None, title: str,
                        thread_id: str | None = None,
                        plugin: str | None = None,
                        presence=None,
                        sender=None) -> dict[str, Any]:
    """Send ONE push notification for a card waiting on the owner."""
    import loam_notifications  # noqa: PLC0415
    import loam_threads as threads  # noqa: PLC0415

    roster = threads.roster()
    who = (persona or "").strip().lower()
    if who not in roster:
        who = roster[0] if roster else ""
    if not who:
        return {"ok": True, "delivered": 0, "skipped": "no_persona"}
    label = " ".join(str(title or "").split()).strip()
    if label:
        text = f"Waiting for you: {label[:140]}"
    elif plugin:
        text = f"Waiting for you ({plugin})"
    else:
        text = "A card is waiting for your answer"
    try:
        return loam_notifications.send(
            by=who,
            text=text,
            thread=thread_id,
            source="agent",
            presence=presence,
            sender=sender,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Account-level dismissal of the Chats "Waiting on you" banner
# ---------------------------------------------------------------------------

def _banner_path() -> Path:
    return cards_dir() / "banner.json"


def waiting_banner_dismissed() -> list[str]:
    """Return the waiting item IDs acknowledged by closing the Chats banner."""
    doc = _read_json(_banner_path(), {})
    raw = doc.get("dismissed_ids") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            clean = item.strip()
            if clean and len(clean) <= 160 and clean not in seen:
                seen.add(clean)
                out.append(clean)
        if len(out) >= MAX_PENDING_CARDS:
            break
    return out


def dismiss_waiting_banner(ids: Any) -> list[str]:
    """Persist the set of waiting item IDs dismissed from the Chats banner."""
    if not isinstance(ids, list):
        raise CardError("`ids` must be a list of waiting item IDs.", 400)
    clean_ids: list[str] = []
    seen: set[str] = set()
    for item in ids:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 160:
            raise CardError("Each waiting item ID must be a short non-empty string.", 400)
        val = item.strip()
        if val not in seen:
            seen.add(val)
            clean_ids.append(val)
        if len(clean_ids) >= MAX_PENDING_CARDS:
            break
    with _locked():
        _write_json(_banner_path(), {
            "dismissed_ids": clean_ids,
            "updated_at": _now_iso(),
        })
    return clean_ids
