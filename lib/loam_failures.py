"""One failure classifier and auth-refusal state shared across all four providers
(Claude Code, Codex, Antigravity, OpenCode) and all entry points (chat turns,
wakes, crons, engineer jobs, nightly reviewer, Activity, and loam-check).

Pure stdlib + ``loam_config``. Provider modules are imported lazily only when
reading cached usage or connected-provider availability, so importing this
module never triggers CLI probes or circular imports.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import loam_config as lc

KINDS = (
    "network",
    "signin",
    "limit",
    "bad_attachment",
    "provider_error",
    "no_room",
    "killed",
    "empty",
    "identity_check",
)

PROVIDER_NAMES = {
    "claude-code": "Claude",
    "claude": "Claude",
    "codex": "ChatGPT",
    "antigravity": "Gemini",
    "agy": "Gemini",
    "opencode": "OpenCode",
}

CANONICAL_PROVIDERS = {
    "claude": "claude-code",
    "claude-code": "claude-code",
    "codex": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "opencode": "opencode",
}

# Structured error categories emitted by provider CLIs (Claude stream-json
# api_retry / transcript, Codex codexErrorInfo, OpenCode error.type).
ACCOUNT_ERRORS = frozenset({
    "billing_error",
    "rate_limit",
    "authentication_failed",
    "account_on_hold",
})
AUTH_CATEGORIES = frozenset({
    "authentication_failed",
    "oauth_org_not_allowed",
    "account_on_hold",
    "providerautherror",
    "provider.go-access",
    "autherror",
    "unauthenticated",
})
LIMIT_CATEGORIES = frozenset({
    "rate_limit",
    "billing_error",
    "usagelimitexceeded",
    "resource_exhausted",
    "insufficient_quota",
})
NETWORK_CATEGORIES = frozenset({
    "server_error",
    "overloaded_error",
    "api_connection_error",
    "connection_error",
    "network_error",
    "timeout",
    "deadline_exceeded",
    "unavailable",
    "provider.transport",
})

AUTH_STATUS_CODES = frozenset({401, 403})
QUOTA_STATUS_CODES = frozenset({402, 429})
TRANSIENT_STATUS_CODES = frozenset({408, 500, 502, 503, 504, 520, 522, 524, 529})

# Quiet retry schedules before giving up (pre-tool transient failures only).
CHAT_RETRY_DELAYS: tuple[float, ...] = (5.0, 15.0, 35.0)
UNATTENDED_RETRY_DELAYS: tuple[float, ...] = (15.0, 45.0, 120.0)

# Strict multi-word phrases safe to run over free-form model prose (such as an
# identity preflight reply) without false-matching ordinary agent speech about
# "billing" or "limits".
PROSE_REFUSAL_RE = re.compile(
    r"spend limit"
    r"|usage credits"
    r"|\brate_limit\b"
    r"|out of usage"
    r"|out of credits?"
    r"|hit your (?:usage |monthly spend )?limit"
    r"|usage limit reached"
    r"|usage exceeded"
    r"|credit balance is too low"
    r"|\b(?:billing_error|account_on_hold|authentication_failed)\b"
    r"|account (?:is )?on hold"
    r"|invalid api key"
    r"|incorrect api key"
    r"|oauth (?:token|session) (?:has )?expired"
    r"|failed to authenticate"
    r"|please run /login"
    r"|exhausted your capacity"
    r"|resource_exhausted",
    re.IGNORECASE,
)

# Error-path matchers (applied to actual error strings, non-zero exits, RPC
# errors, and HTTP >= 400 responses — never to successful assistant prose).
TEXT_ONLY_IMAGE_RE = re.compile(
    r"(?:does not|doesn't|do not|cannot|can't) support (?:image|vision|multimodal)"
    r"|image(?:s|_url)? (?:is |are )?not supported"
    r"|vision (?:is )?not supported"
    r"|model (?:accepts|reads|supports) text only"
    r"|text[- ]only model",
    re.IGNORECASE,
)

BAD_ATTACHMENT_RE = re.compile(
    r"invalid[_ ]image"
    r"|could not process image"
    r"|unable to (?:decode|process|load|open|read) (?:the )?image"
    r"|failed to (?:decode|load|open|parse|process|read) (?:the )?image"
    r"|error (?:decoding|loading|processing|reading) (?:the )?image"
    r"|cannot identify image file"
    r"|image file is truncated"
    r"|unsupported (?:image|media|mime|file) (?:type|format)"
    r"|corrupt(?:ed)? (?:image|attachment|file)"
    r"|image (?:is )?(?:too large|exceeds|cannot be decoded|invalid|corrupt)"
    r"|attachment (?:is )?(?:too large|invalid|corrupt|unreadable)"
    r"|cannot read (?:image|attachment)"
    r"|(?:does not|doesn't|do not|cannot|can't) support (?:image|vision|multimodal)"
    r"|image(?:s|_url)? (?:is |are )?not supported"
    r"|vision (?:is )?not supported",
    re.IGNORECASE,
)

AUTH_RE = re.compile(
    r"\b(?:401|403)\b"
    r"|unauthori[sz]ed"
    r"|unauthenticated"
    r"|authenticat(?:ion|e)\b"
    r"|\boauth\b"
    r"|(?:oauth|token|session|login|credential|auth|api[_ ]?key)[^.\n]{0,30}expired"
    r"|expired[^.\n]{0,20}(?:oauth|token|session|login|credential|auth|api[_ ]?key)"
    r"|invalid api key"
    r"|incorrect api key"
    r"|api[_ ]?key\s+(?:is\s+)?(?:missing|invalid|revoked|expired|rejected)"
    r"|not (?:logged|signed) in"
    r"|(?:opencode|codex|gemini|antigravity|claude) is not connected"
    r"|log ?in again"
    r"|sign ?in again"
    r"|sign in to\b"
    r"|please run /login"
    r"|please (?:log|sign) in"
    r"|re-?authenticate"
    r"|credential(?:s)?\s+(?:missing|invalid|expired|revoked|not found)"
    r"|account (?:is )?on hold"
    r"|account_on_hold"
    r"|your organization has disabled Claude subscription access for Claude Code\b"
    r"|forbidden"
    r"|providerautherror"
    r"|provider\.go-access"
    r"|go-access"
    r"|autherror"
    r"|no active [^\n.]{0,40}subscription",
    re.IGNORECASE,
)

LIMIT_RE = re.compile(
    r"\b(?:402|429)\b"
    r"|rate[_ -]?limit"
    r"|usage[_ -]?limit"
    r"|usagelimitexceeded"
    r"|spend limit"
    r"|usage credits"
    r"|out of usage"
    r"|out of credits?"
    r"|hit your (?:usage |monthly spend )?limit"
    r"|usage exceeded"
    r"|insufficient_quota"
    r"|insufficient\s+(?:credits?|balance|funds)"
    r"|credit balance"
    r"|payment required"
    r"|\bquota\b"
    r"|resource_exhausted"
    r"|exhausted your capacity"
    r"|billing_error"
    r"|\bbilling\b"
    r"|subscribe to go",
    re.IGNORECASE,
)

# Narrow quota phrases that still mean "limit" even when paired with 403.
_HARD_LIMIT_ON_403_RE = re.compile(
    r"usage exceeded|usage limit|credit balance|out of credits?|insufficient_quota",
    re.IGNORECASE,
)

NETWORK_RE = re.compile(
    r"\b(?:408|500|502|503|504|520|522|524|529)\b"
    r"|overloaded"
    r"|service unavailable"
    r"|temporarily unavailable"
    r"|no capacity available"
    r"|bad gateway"
    r"|gateway timeout"
    r"|internal server error"
    r"|\bunavailable\b"
    r"|deadline[_ ]exceeded"
    r"|connection (?:reset|refused|closed|aborted|lost|dropped|timed out|error)"
    r"|econnreset|econnrefused|etimedout|enotfound|eai_again|ehostunreach|enetunreach|epipe"
    r"|broken pipe"
    r"|unexpected eof"
    r"|eof occurred"
    r"|socket hang up"
    r"|stream (?:closed|ended|disconnected|interrupted|dropped|error)"
    r"|network (?:error|failure|unreachable|reset|dropped|timeout|interrupted)"
    r"|fetch failed"
    r"|dns lookup"
    r"|tls handshake"
    r"|ssl(?::| error)"
    r"|timed out"
    r"|\btimeout\b",
    re.IGNORECASE,
)

# Credit / pay-per-token exhaustion phrases (vs timed subscription window).
_CREDIT_EXHAUSTED_RE = re.compile(
    r"\b402\b|payment required|credit balance|out of credits?|insufficient\s+(?:credits?|balance|funds)",
    re.IGNORECASE,
)

# Auth-refusal file: records live server-side sign-in expiries across chat,
# wake, cron, engineer jobs, and reviewer runs so `loam-check` /
# `/v1/agent-availability` reflects them immediately without waiting for two
# failed wakes.
AUTH_REFUSALS_FILENAME = "provider-auth-refusals.json"


def canonical_provider(provider: str | None) -> str | None:
    if not isinstance(provider, str) or not provider.strip():
        return None
    low = provider.strip().lower()
    return CANONICAL_PROVIDERS.get(low, low)


def provider_display(provider: str | None) -> str | None:
    canon = canonical_provider(provider)
    if not canon:
        return None
    return PROVIDER_NAMES.get(canon, canon)


def infer_backend(provider: str | None, *, model: str | None = None,
                  text: str | None = None) -> str | None:
    """Identify the OpenCode backend (``fireworks``, ``opencode-go``, or
    ``opencode-free``) when known; None for non-OpenCode providers."""
    if canonical_provider(provider) != "opencode":
        return None
    m = (model or "").strip().lower()
    if m.startswith("fireworks-ai/"):
        return "fireworks"
    if m.startswith("opencode-go/"):
        return "opencode-go"
    if m.startswith("opencode/"):
        return "opencode-free"
    low = (text or "").lower()
    has_fw = "fireworks" in low
    has_go = "go-access" in low or "opencode go" in low or "subscribe to go" in low
    if has_fw and not has_go:
        return "fireworks"
    if has_go and not has_fw:
        return "opencode-go"
    if "free usage exceeded" in low:
        return "opencode-free"
    return None


def _status_is_limited(status: Any) -> bool:
    if not isinstance(status, str):
        return False
    low = status.strip().lower()
    return bool(low) and low not in ("allowed", "allowed_warning", "ok", "none")


def _epoch_iso(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _window_reset(window: Any) -> tuple[float | None, str | None]:
    """Return ``(epoch, iso_utc)`` for a usage/rate-limit window, or ``(None, None)``."""
    if not isinstance(window, dict):
        return None, None
    for key in ("resets_at_epoch", "resetsAt"):
        val = window.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            iso = window.get("resets_at")
            if not isinstance(iso, str) or not iso.strip():
                iso = _epoch_iso(val)
            return float(val), iso
    raw_iso = window.get("resets_at")
    if isinstance(raw_iso, str) and raw_iso.strip():
        try:
            dt = datetime.fromisoformat(raw_iso.strip().replace("Z", "+00:00"))
            return dt.timestamp(), raw_iso.strip()
        except ValueError:
            return None, None
    return None, None


def _agy_pool_matches(model: str | None, bucket_id: str, bucket: dict) -> bool:
    """Match an Antigravity model id to its quota pool (Gemini vs Claude/GPT)."""
    if not model or not isinstance(model, str):
        return True
    m = model.strip().lower()
    label = f"{bucket_id} {bucket.get('limit_name') or ''}".lower()
    if not label.strip():
        return True
    if "gemini" in m:
        return "gemini" in label
    if any(tok in m for tok in ("claude", "opus", "sonnet", "haiku", "gpt", "o1", "o3", "o4")):
        return any(tok in label for tok in ("claude", "gpt", "openai", "anthropic"))
    return True


def _windows_from_usage(info: dict | None, *, provider: str | None = None,
                        model: str | None = None) -> list[dict]:
    if not isinstance(info, dict):
        return []
    unified = info.get("unifiedWindows")
    if isinstance(unified, dict):
        return [w for w in unified.values() if isinstance(w, dict)]
    out: list[dict] = []
    for key, val in info.items():
        if key in ("buckets", "credits", "spend") or not isinstance(val, dict):
            continue
        if ("utilization" in val or "resets_at" in val
                or "resets_at_epoch" in val or "resetsAt" in val):
            out.append(val)
    buckets = info.get("buckets")
    if isinstance(buckets, dict):
        canon = canonical_provider(provider)
        matched: list[dict] = []
        all_buckets: list[dict] = []
        for bid, val in buckets.items():
            if not isinstance(val, dict):
                continue
            all_buckets.append(val)
            if canon == "antigravity" and model:
                if _agy_pool_matches(model, str(bid), val):
                    matched.append(val)
            else:
                matched.append(val)
        out.extend(matched if matched else all_buckets)
    return out


def usage_indicates_limit(info: dict | None, *, provider: str | None = None,
                          model: str | None = None) -> bool:
    if not isinstance(info, dict):
        return False
    if _status_is_limited(info.get("status")):
        return True
    for win in _windows_from_usage(info, provider=provider, model=model):
        util = win.get("utilization")
        if isinstance(util, (int, float)) and not isinstance(util, bool) and util >= 0.995:
            return True
    return False


def pick_reset_iso(info: dict | None, *, now: float, require_future: bool,
                   provider: str | None = None,
                   model: str | None = None) -> str | None:
    """Select an honest reset ISO timestamp from live or cached usage.

    Only uses windows that are actually exhausted (utilization >= 0.995) or an
    explicitly limited top-level status, so stale non-exhausted cache entries
    never invent a false reset time.
    """
    if not isinstance(info, dict):
        return None
    windows = _windows_from_usage(info, provider=provider, model=model)
    exhausted: list[tuple[float, str]] = []
    other_future: list[tuple[float, str]] = []
    for win in windows:
        epoch, iso = _window_reset(win)
        if epoch is None or not iso:
            continue
        if require_future and epoch <= now:
            continue
        util = win.get("utilization")
        if isinstance(util, (int, float)) and not isinstance(util, bool) and util >= 0.995:
            exhausted.append((epoch, iso))
        elif epoch > now:
            other_future.append((epoch, iso))
    if exhausted:
        # When multiple windows are at 100%, the latest reset unblocks replies.
        return max(exhausted, key=lambda item: item[0])[1]
    top_epoch, top_iso = _window_reset(info)
    if top_epoch is not None and top_iso and (not require_future or top_epoch > now):
        return top_iso
    if _status_is_limited(info.get("status")) and other_future:
        return min(other_future, key=lambda item: item[0])[1]
    return None


def plan_from_usage(info: dict | None) -> str | None:
    if not isinstance(info, dict):
        return None
    for key in ("planType", "subscription_type", "plan"):
        val = info.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def stored_provider_usage(provider: str | None) -> dict | None:
    """Read a provider's cached usage file without spawning any subprocess."""
    canon = canonical_provider(provider)
    try:
        if canon == "codex":
            import loam_codex  # noqa: PLC0415
            return loam_codex.row_usage()
        if canon == "claude-code":
            import loam_broker  # noqa: PLC0415
            return loam_broker.read_usage()
        if canon == "antigravity":
            import loam_antigravity  # noqa: PLC0415
            return loam_antigravity.read_usage()
        if canon == "opencode":
            import loam_opencode  # noqa: PLC0415
            return loam_opencode.row_usage()
    except Exception:  # noqa: BLE001 -- best-effort enrichment only
        return None
    return None


def format_reset_phrase(resets_at: str | None, *, now: float | None = None,
                        tz_name: str | None = None) -> str | None:
    """Format an ISO reset timestamp as a compact local phrase like ``3pm`` or
    ``tomorrow at 2:34am`` in the install timezone. Returns None if already
    passed or invalid."""
    if not isinstance(resets_at, str) or not resets_at.strip():
        return None
    try:
        target_utc = datetime.fromisoformat(resets_at.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    now_epoch = time.time() if now is None else float(now)
    if target_utc.timestamp() <= now_epoch:
        return None
    try:
        zone = ZoneInfo(tz_name or lc.TIMEZONE)
    except Exception:  # noqa: BLE001
        zone = timezone.utc
    now_local = datetime.fromtimestamp(now_epoch, zone)
    target_local = target_utc.astimezone(zone)
    hour12 = target_local.hour % 12 or 12
    ampm = "am" if target_local.hour < 12 else "pm"
    clock = f"{hour12}{ampm}" if target_local.minute == 0 else f"{hour12}:{target_local.minute:02d}{ampm}"
    day_diff = (target_local.date() - now_local.date()).days
    if day_diff <= 0:
        return clock
    if day_diff == 1:
        return f"tomorrow at {clock}"
    if day_diff < 7:
        return f"{target_local.strftime('%a')} at {clock}"
    return f"{target_local.strftime('%b')} {target_local.day} at {clock}"


def format_back_phrase(resets_at: str | None, *, now: float | None = None,
                       tz_name: str | None = None) -> str | None:
    """Short local return-time phrase for the in-thread failure capsule
    (e.g. ``9:40 PM``, ``Thu 9:40 PM``, ``Nov 29``). Uses short weekday for
    days 1..6 ahead so the capsule stays single-line on 390px phones.
    Returns None if already passed or invalid."""
    if not isinstance(resets_at, str) or not resets_at.strip():
        return None
    try:
        target_utc = datetime.fromisoformat(resets_at.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    now_epoch = time.time() if now is None else float(now)
    if target_utc.timestamp() <= now_epoch:
        return None
    try:
        zone = ZoneInfo(tz_name or lc.TIMEZONE)
    except Exception:  # noqa: BLE001
        zone = timezone.utc
    now_local = datetime.fromtimestamp(now_epoch, zone)
    target_local = target_utc.astimezone(zone)
    hour12 = target_local.hour % 12 or 12
    ampm = "AM" if target_local.hour < 12 else "PM"
    clock = f"{hour12}:{target_local.minute:02d} {ampm}"
    day_diff = (target_local.date() - now_local.date()).days
    if day_diff <= 0:
        return clock
    if day_diff < 7:
        return f"{target_local.strftime('%a')} {clock}"
    return f"{target_local.strftime('%b')} {target_local.day}"


def _fast_opencode_backends() -> set[str]:
    """Read connected OpenCode backend ids from in-memory cache or local files
    only — never spawns CLI subprocesses or makes network calls."""
    try:
        import loam_opencode as oc  # noqa: PLC0415
        if not shutil.which(oc.OPENCODE):
            return set()
        cached = getattr(oc, "_login_cache", None)
        if cached and isinstance(cached[2], dict):
            return {str(p) for p in (cached[2].get("opencode_providers") or []) if p}
        provs: set[str] = set()
        fw_val, _ = oc.fireworks_key()
        if fw_val and not oc._fireworks_key_refused():
            provs.add("fireworks-ai")
        if oc.go_key():
            provs.add("opencode-go")
        return provs
    except Exception:  # noqa: BLE001
        return set()


def _fast_connected_providers() -> set[str]:
    """Fast, strictly zero-subprocess, zero-network check of which providers
    appear connected right now (excluding any with an active live auth refusal)."""
    refused = set(active_auth_refusals())
    connected: set[str] = set()
    try:
        import loam_broker as br  # noqa: PLC0415
        if "claude-code" not in refused and shutil.which(br.CLAUDE) and br.login_state().get("connected"):
            connected.add("claude-code")
    except Exception:  # noqa: BLE001
        pass
    try:
        import loam_codex as cx  # noqa: PLC0415
        if "codex" not in refused and shutil.which(cx.CODEX) and cx.login_state().get("connected"):
            connected.add("codex")
    except Exception:  # noqa: BLE001
        pass
    try:
        import loam_antigravity as ag  # noqa: PLC0415
        if "antigravity" not in refused and shutil.which(ag.AGY):
            cached = getattr(ag, "_login_cache", None)
            if cached and isinstance(cached[2], dict):
                if cached[2].get("connected"):
                    connected.add("antigravity")
            elif ag.TOKEN_FILE.is_file() or ag.ACCOUNT_FILE.is_file():
                connected.add("antigravity")
    except Exception:  # noqa: BLE001
        pass
    if "opencode" not in refused and _fast_opencode_backends():
        connected.add("opencode")
    return connected


def has_alternative_model_target(
    provider: str | None,
    *,
    model: str | None = None,
    backend: str | None = None,
    stored_usage: dict | None = None,
    connected_providers: set[str] | None = None,
) -> bool:
    """Whether switching model or provider can actually escape a usage limit.

    Never spawns CLI probes or makes HTTP calls so chat failure classification
    returns immediately without blocking the broker event loop.
    """
    canon = canonical_provider(provider)
    if connected_providers is not None:
        if any(p != canon for p in connected_providers):
            return True
    else:
        if any(p != canon for p in _fast_connected_providers()):
            return True

    if canon == "antigravity":
        usage = stored_usage if stored_usage is not None else stored_provider_usage("antigravity")
        buckets = (usage or {}).get("buckets") if isinstance(usage, dict) else None
        if isinstance(buckets, dict) and model:
            for bid, b in buckets.items():
                if not isinstance(b, dict):
                    continue
                if not _agy_pool_matches(model, str(bid), b):
                    util = b.get("utilization")
                    if util is None or (isinstance(util, (int, float)) and util < 0.995):
                        return True
    elif canon == "opencode":
        if len(_fast_opencode_backends()) > 1:
            return True
    return False


def raw_error_text(result_event: dict | None = None,
                   provider_error: str | None = None,
                   synthetic_text: str | None = None,
                   fallback: str = "provider error") -> str:
    candidates: list[str] = []
    if isinstance(result_event, dict):
        res = result_event.get("result")
        if isinstance(res, str) and res.strip():
            candidates.append(res.strip())
        errs = result_event.get("errors")
        if isinstance(errs, list):
            joined = "; ".join(str(e).strip() for e in errs if str(e).strip())
            if joined:
                candidates.append(joined)
    if isinstance(provider_error, str) and provider_error.strip():
        candidates.append(provider_error.strip())
    if isinstance(synthetic_text, str) and synthetic_text.strip():
        candidates.append(synthetic_text.strip())
    if candidates:
        return candidates[0]
    if isinstance(result_event, dict):
        sub = result_event.get("subtype")
        if isinstance(sub, str) and sub.strip() and sub != "success":
            return sub.strip()
    return fallback


def is_prose_refusal(text: str | None) -> bool:
    """True when free-form text (e.g. an identity probe reply) contains an
    unmistakable provider account refusal phrase."""
    return bool(text) and bool(PROSE_REFUSAL_RE.search(text))


def is_auth_error(text: str | None, *, category: str | None = None,
                  status_code: int | None = None) -> bool:
    cat = (category or "").strip().lower()
    if cat in AUTH_CATEGORIES:
        return True
    if status_code in AUTH_STATUS_CODES:
        if text and _HARD_LIMIT_ON_403_RE.search(text):
            return False
        return True
    if not text:
        return False
    if AUTH_RE.search(text):
        # 403 paired with explicit quota/credit text is a limit, not sign-in.
        if _HARD_LIMIT_ON_403_RE.search(text) and not re.search(
            r"invalid api key|incorrect api key|unauthorized|401|oauth|please run /login|go-access",
            text, re.IGNORECASE,
        ):
            return False
        return True
    return False


def is_quota_error(text: str | None, *, category: str | None = None,
                   status_code: int | None = None,
                   rate_limit: dict | None = None) -> bool:
    if usage_indicates_limit(rate_limit):
        return True
    cat = (category or "").strip().lower()
    if cat in LIMIT_CATEGORIES:
        return True
    if status_code in QUOTA_STATUS_CODES:
        return True
    if not text:
        return False
    # Auth errors take precedence over quota words (e.g. OpenCode go-access
    # 403 mentioning "subscribe").
    if is_auth_error(text, category=category, status_code=status_code):
        return False
    return bool(LIMIT_RE.search(text))


def is_bad_attachment_error(text: str | None) -> bool:
    return bool(text) and bool(BAD_ATTACHMENT_RE.search(text))


def is_text_only_image_error(text: str | None) -> bool:
    return bool(text) and bool(TEXT_ONLY_IMAGE_RE.search(text))


def is_network_error(text: str | None, *, category: str | None = None,
                     status_code: int | None = None) -> bool:
    cat = (category or "").strip().lower()
    if cat in NETWORK_CATEGORIES:
        return True
    if status_code in TRANSIENT_STATUS_CODES:
        return True
    if not text:
        return False
    if is_auth_error(text, category=category, status_code=status_code):
        return False
    if is_quota_error(text, category=category, status_code=status_code):
        return False
    if is_bad_attachment_error(text):
        return False
    return bool(NETWORK_RE.search(text))


def is_account_refusal(text: str | None, *, category: str | None = None,
                       status_code: int | None = None,
                       prose: bool = False) -> bool:
    """True when an error or refusal string means the provider account (auth,
    entitlement, quota, billing) refused the run rather than a transient or
    agent defect."""
    cat = (category or "").strip().lower()
    if cat in ACCOUNT_ERRORS or cat in AUTH_CATEGORIES or cat in LIMIT_CATEGORIES:
        return True
    if prose:
        return is_prose_refusal(text)
    return (is_auth_error(text, category=category, status_code=status_code)
            or is_quota_error(text, category=category, status_code=status_code))


@dataclass
class Failure:
    kind: str
    summary: str
    raw: str
    reason: str = ""
    provider: str | None = None
    provider_name: str | None = None
    backend: str | None = None
    model: str | None = None
    plan: str | None = None
    resets_at: str | None = None
    retryable: bool = False
    auto_retryable: bool = False
    owner_action_needed: bool = False
    button: str | None = None
    button_label: str | None = None
    button_target: dict[str, str] | None = None
    attempts: int = 1
    source: str | None = None
    message_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "reason": self.reason or self.summary,
            "summary": self.summary,
            "raw": self.raw,
            "provider": self.provider,
            "provider_name": self.provider_name,
            "backend": self.backend,
            "model": self.model,
            "plan": self.plan,
            "resets_at": self.resets_at,
            "retryable": self.retryable,
            "auto_retryable": self.auto_retryable,
            "owner_action_needed": self.owner_action_needed,
            "button": self.button,
            "button_label": self.button_label,
            "button_target": self.button_target,
            "attempts": self.attempts,
            "source": self.source,
            "message_id": self.message_id,
        }
        return {k: v for k, v in out.items() if v is not None}

    def mark_extra(self) -> dict[str, Any]:
        """Fields persisted onto a thread mark row (backward-compatible with
        older clients while supplying the failure capsule's complete server-side
        contract)."""
        extra: dict[str, Any] = {
            "kind": self.kind,
            "provider": self.provider,
            "backend": self.backend,
            "model": self.model,
            "error": self.raw,
            "plan": self.plan,
            "resets_at": self.resets_at,
            "message_id": self.message_id,
            "source": self.source,
            "retryable": True if self.retryable else None,
            "reason": self.reason or self.summary,
            "summary": self.summary,
            "button": self.button,
            "button_label": self.button_label,
            "button_target": self.button_target,
            "owner_action_needed": self.owner_action_needed,
            "attempts": self.attempts if self.attempts > 1 else None,
        }
        return {k: v for k, v in extra.items() if v is not None}

    def activity_dict(self) -> dict[str, Any]:
        """Compact failure record written to wake logs, result.json, reviewer
        logs, and served by Activity."""
        out: dict[str, Any] = {
            "kind": self.kind,
            "summary": self.summary,
            "provider": self.provider,
            "backend": self.backend,
            "model": self.model,
            "resets_at": self.resets_at,
            "owner_action_needed": self.owner_action_needed,
            "button": self.button,
            "button_label": self.button_label,
            "button_target": self.button_target,
            "raw": self.raw[:500] if self.raw else None,
        }
        return {k: v for k, v in out.items() if v is not None}

    def attention_fact(self, subject: str, *, detail: str | None = None) -> str:
        """One-line factual handoff for the Settings > Agents attention persona:
        what failed, why, and whether only the owner can fix it. Never names a
        board or sets a speech rule."""
        fix_note = (
            "Only the owner can fix this."
            if self.owner_action_needed
            else "No owner sign-in or account action is required."
        )
        raw_clean = " ".join((detail or self.raw or "").split())[:220]
        parts = [f"{subject} failed: {self.summary}."]
        if raw_clean and raw_clean.lower() not in self.summary.lower():
            parts.append(f"Detail: {raw_clean}.")
        parts.append(fix_note)
        return " ".join(parts)


def _button_for(
    kind: str,
    provider: str | None,
    backend: str | None,
    *,
    retryable: bool,
    can_switch_model: bool,
) -> tuple[str | None, str | None, dict[str, str] | None]:
    if kind == "signin":
        if provider == "opencode":
            target = (
                {"page": "api-key", "provider": "fireworks"}
                if backend == "fireworks"
                else {"page": "provider", "provider": "opencode"}
            )
            return "check_key", "Check key", target
        target = (
            {"page": "provider", "provider": provider}
            if provider
            else {"page": "providers"}
        )
        return "signin", "Sign in", target
    if kind == "limit":
        if can_switch_model:
            return "switch_model", "Switch model", None
        if retryable:
            return "retry", "Try again", None
        return None, None, None
    if kind in ("bad_attachment", "identity_check"):
        return None, None, None
    if retryable:
        return "retry", "Try again", None
    return None, None, None


def _summary_for(
    kind: str,
    provider: str | None,
    provider_name: str | None,
    backend: str | None,
    raw: str,
    *,
    who: str | None,
    resets_at: str | None,
    oom: bool,
    now: float,
) -> str:
    if kind == "network":
        return "Lost the connection"
    if kind == "signin":
        if provider == "opencode":
            return "OpenCode needs a valid key"
        if provider_name:
            return f"{provider_name} needs you to sign in again"
        return "You need to sign in again"
    if kind == "limit":
        when = format_reset_phrase(resets_at, now=now)
        if when:
            return f"You've hit your limit until {when}"
        if backend == "fireworks" and _CREDIT_EXHAUSTED_RE.search(raw):
            return "You're out of credit on Fireworks AI"
        if provider_name:
            return f"You've hit your {provider_name} limit"
        return "You've hit your limit"
    if kind == "bad_attachment":
        return (f"{provider_name} couldn't read the attachment"
                if provider_name else "Couldn't read the attachment")
    if kind == "no_room":
        return f"Loam ran out of room for {who}" if who else "Loam ran out of room"
    if kind == "killed":
        if oom:
            return "Ran out of memory"
        if "broker restarted" in raw.lower() or "loam restarted" in raw.lower():
            return "Loam restarted"
        return f"{who} couldn't finish" if who else "Stopped unexpectedly"
    if kind == "empty":
        return f"{who} ended without a reply" if who else "Ended without a reply"
    if kind == "identity_check":
        return "Pre-run identity check stopped the run; task did not run"
    # provider_error fallback
    if provider_name:
        return f"{provider_name} couldn't answer"
    return f"{who} couldn't finish" if who else "Couldn't finish"


def _reason_for(
    kind: str,
    provider: str | None,
    provider_name: str | None,
    backend: str | None,
    raw: str,
    *,
    resets_at: str | None,
    oom: bool,
    now: float,
) -> str:
    """Short, single-line failure capsule reason (single source of wording on
    the server; fits on one line beside the action on a 390 px phone)."""
    if kind == "network":
        return "Lost the connection"
    if kind == "signin":
        if provider == "opencode":
            return "OpenCode key needed"
        if provider_name:
            return f"{provider_name} signed you out"
        return "Signed out"
    if kind == "limit":
        back = format_back_phrase(resets_at, now=now)
        if back:
            return f"Limit reached · back {back}"
        if backend == "fireworks" and _CREDIT_EXHAUSTED_RE.search(raw):
            return "Out of Fireworks credit"
        return "Limit reached"
    if kind == "bad_attachment":
        return "Couldn\u2019t read the attachment"
    if kind == "no_room":
        return "Loam ran out of room"
    if kind == "killed":
        if oom:
            return "Ran out of memory"
        if "broker restarted" in raw.lower() or "loam restarted" in raw.lower():
            return "Loam restarted"
        return "Stopped unexpectedly"
    if kind == "empty":
        return "Ended without a reply"
    if kind == "identity_check":
        return "Stopped by identity check; task didn\u2019t run"
    if provider_name:
        return f"{provider_name} didn\u2019t answer"
    return "Didn\u2019t finish"


def classify(
    provider: str | None = None,
    *,
    raw_error: str | None = None,
    result_event: dict | None = None,
    rate_limit: dict | None = None,
    error_category: str | None = None,
    synthetic_text: str | None = None,
    status_code: int | None = None,
    model: str | None = None,
    stored_usage: dict | None = None,
    explicit_kind: str | None = None,
    oom: bool = False,
    who: str | None = None,
    retryable: bool = False,
    can_switch_model: bool | None = None,
    source: str | None = None,
    message_id: str | None = None,
    attempts: int = 1,
    now: float | None = None,
) -> Failure:
    """Classify any chat or non-chat failure into the single canonical ``Failure``."""
    at_now = time.time() if now is None else float(now)
    canon = canonical_provider(provider)
    pname = provider_display(canon)
    raw = raw_error_text(result_event, raw_error, synthetic_text,
                         fallback=explicit_kind or "provider error")
    backend = infer_backend(canon, model=model, text=raw)
    cat = (error_category or "").strip().lower()
    if not cat and (result_event or {}).get("api_error_category") == "oauth_org_not_allowed":
        cat = "oauth_org_not_allowed"

    if explicit_kind in ("no_room", "killed", "empty", "identity_check"):
        kind = explicit_kind
    elif usage_indicates_limit(rate_limit, provider=canon, model=model) or cat in LIMIT_CATEGORIES:
        kind = "limit"
    elif is_auth_error(raw, category=cat, status_code=status_code):
        kind = "signin"
    elif is_quota_error(raw, category=cat, status_code=status_code, rate_limit=rate_limit):
        kind = "limit"
    elif is_bad_attachment_error(raw):
        kind = "bad_attachment"
    elif is_network_error(raw, category=cat, status_code=status_code):
        kind = "network"
    else:
        kind = "provider_error"

    resets_at = None
    plan = None
    if kind == "limit":
        # OpenCode Fireworks / Free have no timed quota window; don't borrow Go's.
        use_stored = stored_usage
        if canon == "opencode" and backend in ("fireworks", "opencode-free"):
            use_stored = None
        resets_at = pick_reset_iso(rate_limit, now=at_now, require_future=False,
                                   provider=canon, model=model)
        if resets_at is None:
            resets_at = pick_reset_iso(use_stored, now=at_now, require_future=True,
                                       provider=canon, model=model)
        plan = plan_from_usage(rate_limit) or plan_from_usage(use_stored)

    effective_retryable = bool(retryable)
    if source in ("job", "background") and not message_id:
        effective_retryable = False
    if kind in ("bad_attachment", "identity_check"):
        effective_retryable = False

    switchable = False
    if kind == "limit":
        if can_switch_model is not None:
            switchable = bool(can_switch_model)
        else:
            switchable = has_alternative_model_target(
                canon, model=model, backend=backend, stored_usage=stored_usage,
            )

    button, button_label, button_target = _button_for(
        kind, canon, backend,
        retryable=effective_retryable,
        can_switch_model=switchable,
    )
    summary = _summary_for(
        kind, canon, pname, backend, raw,
        who=who, resets_at=resets_at, oom=oom, now=at_now,
    )
    reason = _reason_for(
        kind, canon, pname, backend, raw,
        resets_at=resets_at, oom=oom, now=at_now,
    )
    auto_retryable = kind == "network"
    owner_action_needed = kind in ("signin", "limit")

    return Failure(
        kind=kind,
        summary=summary,
        reason=reason,
        raw=raw,
        provider=canon,
        provider_name=pname,
        backend=backend,
        model=model,
        plan=plan,
        resets_at=resets_at,
        retryable=effective_retryable,
        auto_retryable=auto_retryable,
        owner_action_needed=owner_action_needed,
        button=button,
        button_label=button_label,
        button_target=button_target,
        attempts=max(1, int(attempts)),
        source=source,
        message_id=message_id,
    )


# ---------------------------------------------------------------------------
# Live server-side sign-in refusal store (Issue #18)
# ---------------------------------------------------------------------------

def auth_refusals_path() -> Path:
    override = os.environ.get("LOAM_AUTH_REFUSALS_FILE")
    if override:
        return Path(override)
    return lc.STATE / AUTH_REFUSALS_FILENAME


def _cred_mtime(provider: str) -> float | None:
    """Best-effort mtime of the provider's local credential file(s), so an SSH
    re-login or out-of-band key write automatically clears a recorded refusal."""
    try:
        if provider == "claude-code":
            import loam_broker  # noqa: PLC0415
            p = loam_broker.CREDENTIALS_PATH
            return p.stat().st_mtime if p.is_file() else None
        if provider == "codex":
            import loam_codex  # noqa: PLC0415
            p = loam_codex.AUTH_PATH
            return p.stat().st_mtime if p.is_file() else None
        if provider == "antigravity":
            import loam_antigravity  # noqa: PLC0415
            p = loam_antigravity.TOKEN_FILE
            return p.stat().st_mtime if p.is_file() else None
        if provider == "opencode":
            import loam_keys  # noqa: PLC0415
            import loam_opencode  # noqa: PLC0415
            paths = [loam_opencode.GO_AUTH_FILE, loam_keys.keys_dir() / "fireworks.env"]
            mtimes = [p.stat().st_mtime for p in paths if p and p.is_file()]
            return max(mtimes) if mtimes else None
    except Exception:  # noqa: BLE001
        return None
    return None


def _load_auth_refusals() -> dict[str, dict]:
    try:
        data = json.loads(auth_refusals_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_auth_refusals(data: dict[str, dict]) -> None:
    path = auth_refusals_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def record_auth_refusal(provider: str | None, reason: str = "", *,
                        source: str = "", at: float | None = None) -> None:
    """Record a verified live sign-in / credential refusal for ``provider`` so
    ``loam-check`` / ``/v1/agent-availability`` reflects it immediately."""
    canon = canonical_provider(provider)
    if not canon:
        return
    now_s = time.time() if at is None else float(at)
    data = _load_auth_refusals()
    data[canon] = {
        "at": _epoch_iso(now_s),
        "at_epoch": now_s,
        "reason": " ".join((reason or "").split())[:240],
        "source": source,
        "cred_mtime": _cred_mtime(canon),
    }
    _save_auth_refusals(data)


def clear_auth_refusal(provider: str | None) -> bool:
    """Clear any recorded sign-in refusal for ``provider`` (called on sign-in,
    key save, or any successful run on that provider). Fast no-op when clean."""
    canon = canonical_provider(provider)
    if not canon:
        return False
    path = auth_refusals_path()
    if not path.is_file():
        return False
    data = _load_auth_refusals()
    if canon not in data:
        return False
    data.pop(canon, None)
    _save_auth_refusals(data)
    return True


def active_auth_refusals(at: float | None = None) -> dict[str, dict]:
    """Currently active server-side sign-in refusals keyed by canonical provider.

    Automatically drops an entry if the provider's credential file was replaced
    after the refusal was recorded (e.g. an out-of-band CLI login)."""
    del at
    data = _load_auth_refusals()
    if not data:
        return {}
    active: dict[str, dict] = {}
    changed = False
    for prov, rec in list(data.items()):
        if not isinstance(rec, dict):
            changed = True
            continue
        old_mtime = rec.get("cred_mtime")
        if isinstance(old_mtime, (int, float)):
            cur_mtime = _cred_mtime(prov)
            if cur_mtime is not None and cur_mtime > old_mtime + 0.5:
                changed = True
                continue
        active[prov] = rec
    if changed:
        with contextlib.suppress(OSError):
            _save_auth_refusals(active)
    return active
