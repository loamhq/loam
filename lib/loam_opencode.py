"""OpenCode provider integration: shared Fireworks AI key, OpenCode Go sign-in,
live model discovery, usage/spend reading, workspace instructions, and SSE
event translation for ``opencode serve``.

Backends are registered in ``BACKENDS`` so a third inference provider can be
added without changing the broker's routes or the web app's Connections page.
OpenCode reads as connected only when at least one backend has a usable
credential (or when ``LOAM_OPENCODE_ALLOW_FREE=1`` is explicitly enabled for
offline/scratch proof runs).

Stdlib only. Never prints or returns secret values.
"""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import loam_broker as cfg
import loam_config as lc
import loam_keys as keys
import loam_provider_usage as usage_store

# The official binary, pinned by lib/loam_pins.py (installed under
# ~/.local/share/opencode/versions/<ver>/opencode and linked from ~/.local/bin/opencode).
OPENCODE = str(lc.OPENCODE_BIN)

# Durable OpenCode state lives under Loam's state dir so it stays on the
# person's data disk (`install.sh --data-dir`) and stays isolated from any
# interactive OpenCode config in the user's home directory.
HOME = cfg.STATE_DIR / "opencode"
DATA_HOME = HOME / "data"
CONFIG_HOME = HOME / "config"
STATE_HOME = HOME / "state"
CACHE_HOME = lc.HOME / ".cache" / "loam" / "opencode"
INSTRUCTIONS_DIR = HOME / "instructions"
GO_AUTH_FILE = HOME / "go-auth.json"
MODELS_FILE = HOME / "models.json"
USAGE_FILE = HOME / "usage.json"
SPEND_FILE = HOME / "spend.json"

# Per-persona workspace config rendered by `bin/provision --opencode`.
CONFIG_FILE = Path(".opencode") / "opencode.json"

PROVIDER_LINE = (
    "You are running on OpenCode through Loam's broker: the box's shell and "
    "OpenCode's own tools, and the MCP tools below; Claude Code's Read, Edit, "
    "Grep, Agent, ToolSearch and Skill are not here under those names."
)

# Custom primary agent declared in each persona's `.opencode/opencode.json` so
# persona conversations, wakes and crons run under a short neutral base prompt
# plus Loam's loaded instructions instead of OpenCode's built-in CLI coding
# prompt. Engineer jobs disable project config and keep OpenCode's coding prompt.
PERSONA_AGENT = "loam-persona"
PERSONA_PROMPT = (
    "You are an AI persona running in Loam. Follow your loaded instructions "
    "and use the tools available to you to help the user."
)

# Foreign LLM keys that OpenCode auto-detects from the process environment.
# Stripped before launching OpenCode so a persona only sees the backends the
# owner explicitly connected for OpenCode.
STRIPPED_ENV = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "GOOGLE_GENERATIVE_AI_API_KEY", "CLOUDFLARE_API_KEY", "GROQ_API_KEY",
    "XAI_API_KEY", "OPENROUTER_API_KEY", "TOGETHER_API_KEY", "DEEPINFRA_API_KEY",
    "MISTRAL_API_KEY", "COHERE_API_KEY", "PERPLEXITY_API_KEY", "CEREBRAS_API_KEY",
    "FIREWORKS_API_KEY", "OPENCODE_API_KEY", "OPENCODE_ZEN_API_KEY",
    "OPENCODE_CONSOLE_TOKEN",
)

# Declarative backend registry. Adding a third inference provider later is one
# entry here plus its live model fetcher; the broker row and Connections page
# render dynamically from this list.
BACKENDS: tuple[dict, ...] = (
    {
        "id": "fireworks",
        "opencode_id": "fireworks-ai",
        "name": "Fireworks AI",
        "short_name": "Fireworks",
        "kind": "shared-key",
        "key_provider": "fireworks",
        "key_field": "FIREWORKS_API_KEY",
        "where": "https://app.fireworks.ai/settings/users/api-keys",
        "description": "Pay-per-token open models, using your own Fireworks AI key.",
    },
    {
        "id": "opencode-go",
        "opencode_id": "opencode-go",
        "name": "OpenCode Go",
        "short_name": "OpenCode Go",
        "kind": "api-key",
        "where": "https://opencode.ai/console",
        "description": "OpenCode’s $10/month plan for open coding models.",
    },
    # Houshcode (claude.flearning.ir) is a third-party reseller, NOT Anthropic or
    # OpenAI. Its models are only ever offered under their own "Houshcode"
    # name, never chosen automatically, and never counted as Claude/ChatGPT.
    {
        "id": "hooshcode",
        "opencode_id": "hooshcode",
        "name": "Houshcode open models",
        "short_name": "Houshcode",
        "kind": "shared-key",
        "unofficial": True,
        "wire": "anthropic",
        "key_provider": "hooshcode-open",
        "key_field": "HOOSHCODE_OPEN_TOKEN",
        "key_label": "Houshcode open-models token",
        "where": "https://claude.flearning.ir",
        "description": "Houshcode, a third-party reseller (not Anthropic): GLM models over its Anthropic-compatible API.",
    },
    {
        "id": "hooshcode-gpt",
        "opencode_id": "hooshcode-gpt",
        "name": "Houshcode GPT models",
        "short_name": "Houshcode",
        "kind": "shared-key",
        "unofficial": True,
        "wire": "responses",
        "key_provider": "hooshcode-codex",
        "key_field": "HOOSHCODE_CODEX_TOKEN",
        "key_label": "Houshcode Codex/GPT token",
        "where": "https://claude.flearning.ir",
        "description": "Houshcode, a third-party reseller (not OpenAI): GPT models over its Responses API.",
    },
)

# Provider-source label for every Houshcode model in a picker group.
HOOSHCODE_SOURCE = "Houshcode"

BACKENDS_BY_ID = {b["id"]: b for b in BACKENDS}

LOGIN_CACHE_S = 60
MODELS_CACHE_S = 300
HTTP_TIMEOUT_S = 20
SPEND_RETENTION_DAYS = 90
USER_AGENT = "Loam/1.0"

# Non-chat / non-tool model slug patterns on Fireworks to exclude from agent pickers.
_NON_CHAT_RE = re.compile(
    r"(embed|embedding|whisper|flux|stable-diffusion|sdxl|sd3|rerank|guard|"
    r"shield|audio|tts|stt|speech|vision-encoder|clip|ocr|nomic-embed|bge-)",
    re.I,
)

# Dynamic default preference order over normalized model slugs (best open-weight
# agentic coding models with strong tool calling and large context first).
_DEFAULT_PREFERENCE = (
    "kimi-k3.1-pro",
    "kimi-k3p1-pro",
    "kimi-latest",
    "glm-5.3",
    "glm-5p3",
    "glm-latest",
    "deepseek-v4.1-flash",
    "deepseek-v4p1-flash-1017",
    "deepseek-v4p1-flash",
    "deepseek-flash-latest",
    "deepseek-v4-pro",
    "qwen4-max",
    "qwen3.8-max",
    "qwen3p8-max",
    "kimi-k3",
    "glm-5.3-flash",
    "glm-5p3-flash",
    "glm-flash-latest",
    "kimi-fast-latest",
)
_SECONDARY_TIER_RE = re.compile(r"-(priority|spot|flex|ultrafast|fast|preview|us)$", re.I)


def _fireworks_base() -> str:
    return (os.environ.get("LOAM_FIREWORKS_URL")
            or "https://api.fireworks.ai/inference/v1").rstrip("/")


def _fireworks_mgmt_base() -> str:
    return (os.environ.get("LOAM_FIREWORKS_MGMT_URL")
            or "https://api.fireworks.ai").rstrip("/")


def _go_base() -> str:
    return (os.environ.get("LOAM_OPENCODE_GO_URL")
            or "https://opencode.ai/inference/go/v1").rstrip("/")


def _hooshcode_base() -> str:
    return (os.environ.get("LOAM_HOOSHCODE_URL")
            or "https://claude.flearning.ir").rstrip("/")


def _hooshcode_codex_client_version() -> str:
    return os.environ.get("LOAM_HOOSHCODE_CODEX_VERSION") or "0.170.0"


def _allow_free() -> bool:
    return os.environ.get("LOAM_OPENCODE_ALLOW_FREE") == "1"


def _write_private_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _mask(secret: str | None) -> str | None:
    if not secret:
        return None
    return f"…{secret[-4:]}" if len(secret) >= 16 else "set"


def _http_json(url: str, headers: dict[str, str] | None = None,
               who: str = "provider", timeout: float = HTTP_TIMEOUT_S) -> tuple[int | None, dict, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = {}
            return r.status, body if isinstance(body, dict) else {}, ""
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read() or b"{}")
        except ValueError:
            body = {}
        return exc.code, body if isinstance(body, dict) else {}, ""
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return None, {}, f"Could not reach {who} ({reason}); try again."


# -- credentials --------------------------------------------------------------

def fireworks_key() -> tuple[str | None, str | None]:
    """The shared Fireworks key from Settings › Connections › API keys."""
    return keys.shared_secret("fireworks", "FIREWORKS_API_KEY")


def _fireworks_key_refused() -> str | None:
    """If the saved Fireworks key failed its last recheck, return why."""
    checks = keys._checks()
    rec = checks.get("fireworks")
    if isinstance(rec, dict) and rec.get("ok") is False:
        return rec.get("why") or "The shared Fireworks API key failed its last check."
    return None


def hooshcode_key(spec: dict) -> tuple[str | None, str | None]:
    """The saved Houshcode token for one of its backends (custom API key)."""
    return keys.shared_secret(spec["key_provider"], spec["key_field"])


def _key_refused(provider: str) -> str | None:
    rec = keys._checks().get(provider)
    if isinstance(rec, dict) and rec.get("ok") is False:
        return rec.get("why") or "The saved key failed its last check."
    return None


def go_auth_record() -> dict | None:
    return _read_json(GO_AUTH_FILE)


def go_key() -> str | None:
    rec = go_auth_record()
    val = rec.get("api_key") if isinstance(rec, dict) else None
    return val if isinstance(val, str) and val.strip() else None


def check_go_key(api_key: str) -> tuple[bool, str, dict | None]:
    """Validate an OpenCode Go API key live against the Go usage endpoint.
    Returns ``(ok, sentence, raw_usage_payload)``. Proves both key validity and
    an active Go subscription (403 returns ``EntitlementError``)."""
    code, body, down = _http_json(
        f"{_go_base()}/usage",
        {"Authorization": f"Bearer {api_key}"},
        "OpenCode Go",
    )
    if code is None:
        return False, down, None
    if code < 300:
        return True, "OpenCode Go accepted the key.", body
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    msg = str(err.get("message") or body.get("message") or "").split("\n")[0][:220]
    if code == 401:
        return False, "OpenCode says this is not a valid API key. Check that it was pasted whole.", None
    if code == 403:
        if msg:
            return False, msg, None
        return False, "This OpenCode key does not have an active OpenCode Go subscription.", None
    if code == 429:
        return True, "OpenCode Go accepted the key, and says it is at its rate limit for now.", None
    return False, f"OpenCode Go answered {code} when checking the key; try again.", None


def save_go_key(raw_key: str) -> dict:
    """Check and save an OpenCode Go API key. Raises ValueError on refusal."""
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise ValueError("Paste your OpenCode Go API key first.")
    key = raw_key.strip()
    if len(key) > keys.VALUE_MAX or any(ord(c) < 32 or c in "\"'" for c in key):
        raise ValueError("That does not look like an API key: it is too long or has an invalid character.")
    ok, why, raw_usage = check_go_key(key)
    if not ok:
        raise ValueError(why)
    rec = {
        "api_key": key,
        "saved_at": cfg.now_iso(),
        "checked": {"at": cfg.now_iso(), "ok": True, "why": why},
    }
    _write_private_json(GO_AUTH_FILE, rec)
    if isinstance(raw_usage, dict):
        parsed = usage_from_go_payload(raw_usage)
        if parsed:
            _save_combined_usage(go_usage=parsed)
    invalidate_cache()
    state = login_state(fresh=True)
    return {"ok": True, "message": why, "state": state}


def sign_out_go() -> dict:
    """Remove the OpenCode Go credential from the box. Never touches the shared
    Fireworks key (which belongs to API keys)."""
    removed = False
    try:
        GO_AUTH_FILE.unlink()
        removed = True
    except FileNotFoundError:
        pass
    # Drop Go windows from cached usage while preserving Fireworks spend if any.
    existing = read_usage()
    if existing:
        if existing.get("spend") and fireworks_key()[0]:
            cleaned = {
                "provider": "opencode",
                "seen_at": cfg.now_iso(),
                "source": existing.get("source") or "event",
                "spend": existing["spend"],
            }
            usage_store.write_json(USAGE_FILE, cleaned)
        else:
            try:
                USAGE_FILE.unlink()
            except FileNotFoundError:
                pass
    invalidate_cache()
    state = login_state(fresh=True)
    return {"removed": removed, "login": row_login(state)}


# -- OpenCode built-in catalog enrichment -------------------------------------

def _opencode_models_cache() -> dict:
    """Read OpenCode's local models.dev cache if present (used only to enrich
    live Fireworks model names, reasoning variants, and per-token pricing)."""
    candidates = [
        CACHE_HOME / "opencode" / "models.json",
        lc.HOME / ".cache" / "opencode" / "models.json",
    ]
    for path in candidates:
        data = _read_json(path)
        if data:
            return data
    return {}


def _slug_to_name(raw_id: str) -> str:
    """Turn a Fireworks slug like ``accounts/fireworks/models/deepseek-v4p1-flash``
    into a readable label when OpenCode's catalog does not name it."""
    tail = raw_id.rsplit("/", 1)[-1]
    tail = re.sub(r"(\d)p(\d)", r"\1.\2", tail)
    parts = [p for p in re.split(r"[-_]+", tail) if p]
    out = []
    upper = {"glm", "us", "vl", "ai", "oss", "gpt", "fp8", "nvfp4"}
    for p in parts:
        low = p.lower()
        if low in upper:
            out.append(low.upper())
        elif low == "deepseek":
            out.append("DeepSeek")
        elif low == "qwen":
            out.append("Qwen")
        elif low == "minimax":
            out.append("MiniMax")
        elif low == "mimo":
            out.append("MiMo")
        elif re.match(r"^v\d", low):
            out.append("V" + p[1:])
        else:
            out.append(p[:1].upper() + p[1:])
    return " ".join(out) or raw_id


# -- live model discovery -----------------------------------------------------

def _fetch_fireworks_models(api_key: str) -> tuple[list[dict], str | None]:
    """Read live models from Fireworks ``GET /inference/v1/models`` and enrich
    with OpenCode's catalog metadata (display name, variants, pricing)."""
    code, body, down = _http_json(
        f"{_fireworks_base()}/models",
        {"Authorization": f"Bearer {api_key}"},
        "Fireworks",
    )
    if code is None:
        return [], down
    if code == 401:
        return [], "Fireworks says the shared API key is not valid."
    if code == 403:
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        msg = str(err.get("message") or body.get("message") or "")[:200]
        return [], f"Fireworks refused the shared API key{': ' + msg if msg else '.'}"
    if code >= 300:
        return [], f"Fireworks answered {code} when listing models."

    raw_list = body.get("data") if isinstance(body.get("data"), list) else []
    catalog = (_opencode_models_cache().get("fireworks-ai") or {}).get("models") or {}

    models: list[dict] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            continue
        raw_id = raw_id.strip()
        if raw_id in seen:
            continue
        # Respect explicit capability flags from Fireworks when present.
        if item.get("supports_tools") is False:
            continue
        kind = str(item.get("kind") or "").lower()
        if kind and any(w in kind for w in ("embed", "image", "audio", "whisper", "rerank")):
            continue
        if item.get("supports_tools") is not True and _NON_CHAT_RE.search(raw_id):
            continue

        cat = catalog.get(raw_id) if isinstance(catalog, dict) else None
        if isinstance(cat, dict) and cat.get("status") == "deprecated":
            continue
        if isinstance(cat, dict) and cat.get("tool_call") is False:
            continue

        seen.add(raw_id)
        name = (cat.get("name") if isinstance(cat, dict) and isinstance(cat.get("name"), str)
                else None) or _slug_to_name(raw_id)
        ctx = item.get("context_length")
        if not isinstance(ctx, int) or ctx <= 0:
            ctx = ((cat.get("limit") or {}).get("context") if isinstance(cat, dict) else None)
            if not isinstance(ctx, int) or ctx <= 0:
                ctx = None
        variants = list((cat.get("variants") or {}).keys()) if isinstance(cat, dict) and isinstance(cat.get("variants"), dict) else []
        cost = cat.get("cost") if isinstance(cat, dict) and isinstance(cat.get("cost"), dict) else None
        models.append({
            "id": f"fireworks-ai/{raw_id}",
            "raw_id": raw_id,
            "name": name,
            "backend": "fireworks",
            "opencode_provider": "fireworks-ai",
            "source": "Fireworks",
            "efforts": variants,
            "context_window": ctx,
            "open_weights": True,
            **({"cost": cost} if cost else {}),
            "in_catalog": isinstance(cat, dict),
        })

    models.sort(key=_model_sort_key)
    return models, None


def _fetch_go_models() -> tuple[list[dict], str | None]:
    """Read live chat models from OpenCode Go ``GET /inference/go/v1/models``."""
    code, body, down = _http_json(f"{_go_base()}/models", {}, "OpenCode Go")
    if code is None:
        return [], down
    if code >= 300:
        return [], f"OpenCode Go answered {code} when listing models."
    raw_list = body.get("data") if isinstance(body.get("data"), list) else []
    models: list[dict] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip() or raw_id in seen:
            continue
        if item.get("type") and item.get("type") != "chat":
            continue
        caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        tools_cap = caps.get("tools")
        if isinstance(tools_cap, dict) and tools_cap.get("supported") is False:
            continue
        seen.add(raw_id)
        reasoning = caps.get("reasoning") if isinstance(caps.get("reasoning"), dict) else {}
        efforts = reasoning.get("effort")
        efforts = [str(e) for e in efforts if isinstance(e, str) and e] if isinstance(efforts, list) else []
        limit = item.get("limit") if isinstance(item.get("limit"), dict) else {}
        ctx = limit.get("context")
        ctx = int(ctx) if isinstance(ctx, (int, float)) and not isinstance(ctx, bool) and ctx > 0 else None
        go_meta = item.get("go") if isinstance(item.get("go"), dict) else {}
        models.append({
            "id": f"opencode-go/{raw_id}",
            "raw_id": raw_id,
            "name": item.get("name") or raw_id,
            "backend": "opencode-go",
            "opencode_provider": "opencode-go",
            "source": "OpenCode Go",
            "efforts": efforts,
            "context_window": ctx,
            "featured": bool(go_meta.get("featured")),
            "open_weights": bool(item.get("open_weights")),
            "limited_regions": bool(go_meta.get("limited_regions")),
            "training": bool(go_meta.get("training")),
            "in_catalog": True,
        })
    models.sort(key=_model_sort_key)
    return models, None


def _hooshcode_name(raw_id: str, display: str | None = None) -> str:
    label = display or re.sub(r"^(glm|gpt)", lambda m: m.group(1).upper(), raw_id, flags=re.I)
    return f"Houshcode · {label}"


def _fetch_hooshcode_models(spec: dict, api_key: str) -> tuple[list[dict], str | None]:
    """Live models from Houshcode: ``GET /v1/models`` (Anthropic wire) or the
    Codex catalog (Responses wire). Every entry is named Houshcode."""
    if spec["wire"] == "anthropic":
        code, body, down = _http_json(
            f"{_hooshcode_base()}/v1/models",
            {"x-api-key": api_key, "anthropic-version": "2023-06-01"}, "Houshcode")
        rows = body.get("data") if isinstance(body.get("data"), list) else []
        field = "id"
    else:
        code, body, down = _http_json(
            f"{_hooshcode_base()}/backend-api/codex/models"
            f"?client_version={_hooshcode_codex_client_version()}",
            {"Authorization": f"Bearer {api_key}",
             "x-openai-actor-authorization": "enabled"}, "Houshcode")
        rows = body.get("models") if isinstance(body.get("models"), list) else []
        field = "slug"
    if code is None:
        return [], down
    if code in (401, 403):
        return [], "Houshcode refused the saved token."
    if code >= 300:
        return [], f"Houshcode answered {code} when listing models."
    models: list[dict] = []
    seen: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        raw_id = item.get(field)
        if not isinstance(raw_id, str) or not raw_id.strip() or raw_id in seen:
            continue
        raw_id = raw_id.strip()
        if spec["wire"] == "responses":
            # Listed chat models only: no image models, no hidden internals.
            if item.get("visibility") != "list" or "image" in raw_id:
                continue
        seen.add(raw_id)
        efforts: list[str] = []
        ctx = None
        if spec["wire"] == "responses":
            lv = item.get("supported_reasoning_levels")
            if isinstance(lv, list):
                efforts = [str(x.get("effort")) for x in lv
                           if isinstance(x, dict) and x.get("effort")]
            c = item.get("context_window")
            ctx = int(c) if isinstance(c, int) and c > 0 else None
        inputs = item.get("input_modalities")
        models.append({
            "id": f"{spec['opencode_id']}/{raw_id}",
            "raw_id": raw_id,
            "name": _hooshcode_name(raw_id, item.get("display_name")
                                    if isinstance(item.get("display_name"), str) else None),
            "backend": spec["id"],
            "opencode_provider": spec["opencode_id"],
            "source": HOOSHCODE_SOURCE,
            "unofficial": True,
            "efforts": efforts,
            "context_window": ctx,
            **({"input_modalities": inputs} if isinstance(inputs, list) else {}),
            "open_weights": False,
            "in_catalog": False,
        })
    models.sort(key=lambda m: m["name"].lower())
    return models, None


def _fetch_free_models() -> list[dict]:
    """Proof-only free models from OpenCode's built-in ``opencode`` provider
    (only active when ``LOAM_OPENCODE_ALLOW_FREE=1``)."""
    def _from_cache() -> list[dict]:
        cat = (_opencode_models_cache().get("opencode") or {}).get("models") or {}
        found: list[dict] = []
        if not isinstance(cat, dict):
            return found
        for raw_id, info in cat.items():
            if not isinstance(info, dict):
                continue
            cost = info.get("cost") if isinstance(info.get("cost"), dict) else {}
            if (cost.get("input") or 0) > 0 or (cost.get("output") or 0) > 0:
                continue
            if info.get("tool_call") is False or info.get("status") == "deprecated":
                continue
            variants = list((info.get("variants") or {}).keys()) if isinstance(info.get("variants"), dict) else []
            ctx = (info.get("limit") or {}).get("context") if isinstance(info.get("limit"), dict) else None
            found.append({
                "id": f"opencode/{raw_id}",
                "raw_id": raw_id,
                "name": info.get("name") or raw_id,
                "backend": "opencode-free",
                "opencode_provider": "opencode",
                "source": "OpenCode Free",
                "efforts": variants,
                "context_window": int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                "open_weights": True,
                "in_catalog": True,
            })
        return found

    models = _from_cache()
    if not models and os.access(OPENCODE, os.X_OK):
        # Never call env() here: env() calls login_state() -> _probe() -> here.
        probe_env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
        probe_env.update({
            "XDG_DATA_HOME": str(DATA_HOME),
            "XDG_CONFIG_HOME": str(CONFIG_HOME),
            "XDG_STATE_HOME": str(STATE_HOME),
            "XDG_CACHE_HOME": str(CACHE_HOME),
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
        })
        try:
            proc = subprocess.run(
                [OPENCODE, "models", "opencode"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=20, env=probe_env,
            )
            models = _from_cache()
            if not models and proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    line = line.strip()
                    if line.startswith("opencode/"):
                        raw_id = line.split("/", 1)[1]
                        if raw_id.endswith("-free") or raw_id == "big-pickle":
                            models.append({
                                "id": line, "raw_id": raw_id, "name": _slug_to_name(raw_id),
                                "backend": "opencode-free", "opencode_provider": "opencode",
                                "source": "OpenCode Free", "efforts": [], "context_window": None,
                                "open_weights": True, "in_catalog": True,
                            })
        except (OSError, subprocess.SubprocessError):
            pass
    models.sort(key=_model_sort_key)
    return models


def _pref_rank(raw_id: str) -> int:
    slug = raw_id.rsplit("/", 1)[-1].lower()
    for idx, token in enumerate(_DEFAULT_PREFERENCE):
        if slug == token:
            return idx
    for idx, token in enumerate(_DEFAULT_PREFERENCE):
        if token in slug and not _SECONDARY_TIER_RE.search(slug):
            return idx + len(_DEFAULT_PREFERENCE)
    for idx, token in enumerate(_DEFAULT_PREFERENCE):
        if token in slug:
            return idx + 2 * len(_DEFAULT_PREFERENCE)
    return 9999


def _model_sort_key(m: dict) -> tuple:
    raw_id = m.get("raw_id") or m.get("id") or ""
    slug = raw_id.rsplit("/", 1)[-1].lower()
    secondary = 1 if _SECONDARY_TIER_RE.search(slug) else 0
    return (
        _pref_rank(raw_id),
        0 if m.get("featured") else 1,
        0 if m.get("open_weights") else 1,
        secondary,
        (m.get("name") or raw_id).lower(),
    )


def choose_default_model(models: list[dict]) -> str | None:
    """Choose a sensible default dynamically from whatever live models the
    connected backend(s) offer. Never returns an ID not present in ``models``."""
    models = [m for m in models if not m.get("unofficial")]
    if not models:
        return None
    # Prefer open-weight models that do not require opt-in privacy/region settings.
    safe = [m for m in models if not m.get("limited_regions") and not m.get("training")]
    pool = safe or models
    best = min(pool, key=lambda m: (
        _pref_rank(m.get("raw_id") or m["id"]),
        0 if m.get("open_weights") else 1,
        0 if m.get("featured") else 1,
        1 if _SECONDARY_TIER_RE.search((m.get("raw_id") or m["id"]).rsplit("/", 1)[-1]) else 0,
        -(m.get("context_window") or 0),
    ))
    return best["id"]


def keep_models(models: list[dict], default_id: str | None) -> None:
    try:
        payload = {"at": cfg.now_iso(), "default_model": default_id, "models": models}
        existing = _read_json(MODELS_FILE)
        if existing and existing.get("models") == models and existing.get("default_model") == default_id:
            return
        MODELS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = MODELS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(MODELS_FILE)
    except (OSError, ValueError):
        pass


def read_models() -> list[dict]:
    data = _read_json(MODELS_FILE)
    models = data.get("models") if isinstance(data, dict) else None
    return models if isinstance(models, list) else []


def default_model() -> str | None:
    state = login_state()
    if state.get("default_model"):
        return state["default_model"]
    data = _read_json(MODELS_FILE)
    if isinstance(data, dict) and isinstance(data.get("default_model"), str):
        return data["default_model"]
    models = read_models()
    return choose_default_model(models)


def model_ok(model: str) -> bool:
    """Accept any model currently listed by connected backends, or a well-formed
    ``<provider>/<model>`` for a connected backend."""
    if not isinstance(model, str) or not model.strip():
        return False
    models = login_state().get("models") or read_models()
    if any(m.get("id") == model for m in models):
        return True
    # Allow explicit Fireworks/Go model IDs when the live cache hasn't refreshed yet.
    if "/" in model:
        prov, rest = model.split("/", 1)
        if prov in connected_opencode_providers() and bool(rest.strip()):
            return True
    return False


def efforts_for(model: str | None = None) -> list[str]:
    models = login_state().get("models") or read_models()
    if model:
        entry = next((m for m in models if m.get("id") == model), None)
        if entry is not None:
            return list(entry.get("efforts") or [])
    seen: list[str] = []
    for m in models:
        for e in m.get("efforts") or ():
            if e not in seen:
                seen.append(e)
    return seen


def split_model(model: str | None) -> tuple[str, str] | None:
    """Split ``providerID/modelID`` into ``(providerID, modelID)``. A modelID
    may itself contain slashes (``accounts/fireworks/models/...``)."""
    chosen = model or default_model()
    if not chosen or "/" not in chosen:
        return None
    prov, mid = chosen.split("/", 1)
    if not prov.strip() or not mid.strip():
        return None
    return prov.strip(), mid.strip()


# -- login state & probing ----------------------------------------------------

_login_cache: tuple[float, tuple, dict] | None = None
_refreshing = threading.Lock()


def invalidate_cache() -> None:
    global _login_cache
    _login_cache = None


def _sig(path: Path):
    try:
        st = path.stat()
        return st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _login_key() -> tuple:
    return (
        _sig(keys.keys_dir() / "fireworks.env"),
        _sig(keys.keys_dir() / "checks.json"),
        _sig(keys._secrets_env()),
        _sig(GO_AUTH_FILE),
        tuple(_sig(keys.keys_dir() / f"{b['key_provider']}.env")
              for b in BACKENDS if b.get("unofficial")),
        os.environ.get("LOAM_HOOSHCODE_URL", ""),
        _allow_free(),
        os.environ.get("LOAM_FIREWORKS_URL", ""),
        os.environ.get("LOAM_OPENCODE_GO_URL", ""),
    )


def _probe() -> dict:
    cli_ok = os.access(OPENCODE, os.X_OK)
    fw_key, fw_source = fireworks_key()
    go_secret = go_key()
    go_rec = go_auth_record() or {}

    backends: list[dict] = []
    all_models: list[dict] = []
    connected_names: list[str] = []
    connected_oc_ids: list[str] = []

    # 1. Fireworks AI (shared Loam key)
    fw_spec = BACKENDS_BY_ID["fireworks"]
    fw_models: list[dict] = []
    fw_connected = False
    fw_reason: str | None = None
    if not cli_ok:
        fw_reason = "opencode is not installed on the box"
    elif not fw_key:
        fw_reason = "Add a Fireworks API key in API keys to use Fireworks models."
    else:
        refused = _fireworks_key_refused()
        if refused:
            fw_reason = refused
        else:
            fetched, err = _fetch_fireworks_models(fw_key)
            if err:
                # Fall back to cached Fireworks models only on transient network error
                cached_fw = [m for m in read_models() if m.get("backend") == "fireworks"]
                if "Could not reach" in err and cached_fw:
                    fw_models = cached_fw
                    fw_connected = True
                else:
                    fw_reason = err
            else:
                fw_models = fetched
                fw_connected = True
    if fw_connected:
        connected_names.append("Fireworks")
        connected_oc_ids.append("fireworks-ai")
        all_models.extend(fw_models)
    backends.append({
        "id": fw_spec["id"],
        "opencode_id": fw_spec["opencode_id"],
        "name": fw_spec["name"],
        "short_name": fw_spec["short_name"],
        "kind": fw_spec["kind"],
        "key_provider": fw_spec["key_provider"],
        "key_field": fw_spec["key_field"],
        "where": fw_spec["where"],
        "description": fw_spec["description"],
        "connected": fw_connected,
        "reason": fw_reason,
        "source": fw_source,
        "shown": _mask(fw_key) if fw_key else None,
        "fire_pass": bool(fw_key and fw_key.startswith("fpk_")),
        "models_count": len(fw_models),
    })

    # 2. OpenCode Go (its own API key)
    go_spec = BACKENDS_BY_ID["opencode-go"]
    go_models: list[dict] = []
    go_connected = False
    go_reason: str | None = None
    if not cli_ok:
        go_reason = "opencode is not installed on the box"
    elif not go_secret:
        go_reason = "Connect OpenCode Go with your OpenCode API key."
    else:
        ok, why, raw_usage = check_go_key(go_secret)
        if not ok:
            if "Could not reach" in why:
                cached_go = [m for m in read_models() if m.get("backend") == "opencode-go"]
                if cached_go:
                    go_models = cached_go
                    go_connected = True
                else:
                    go_reason = why
            else:
                go_reason = why
        else:
            if isinstance(raw_usage, dict):
                parsed = usage_from_go_payload(raw_usage)
                if parsed:
                    _save_combined_usage(go_usage=parsed)
            fetched, err = _fetch_go_models()
            if err:
                cached_go = [m for m in read_models() if m.get("backend") == "opencode-go"]
                if cached_go:
                    go_models = cached_go
                    go_connected = True
                else:
                    go_reason = err
            else:
                go_models = fetched
                go_connected = True
    if go_connected:
        connected_names.append("OpenCode Go")
        connected_oc_ids.append("opencode-go")
        all_models.extend(go_models)
    backends.append({
        "id": go_spec["id"],
        "opencode_id": go_spec["opencode_id"],
        "name": go_spec["name"],
        "short_name": go_spec["short_name"],
        "kind": go_spec["kind"],
        "where": go_spec["where"],
        "description": go_spec["description"],
        "connected": go_connected,
        "reason": go_reason,
        "shown": _mask(go_secret) if go_secret else None,
        "checked": go_rec.get("checked") if go_secret else None,
        "models_count": len(go_models),
    })

    # 3. Houshcode (unofficial reseller; its own saved tokens, never automatic)
    unofficial_ids: set[str] = set()
    for spec in BACKENDS:
        if not spec.get("unofficial"):
            continue
        key, source = hooshcode_key(spec)
        h_models: list[dict] = []
        h_connected = False
        h_reason: str | None = None
        if not cli_ok:
            h_reason = "opencode is not installed on the box"
        elif not key:
            h_reason = f"Add a {spec['key_label']} in API keys to use these Houshcode models."
        elif _key_refused(spec["key_provider"]):
            h_reason = _key_refused(spec["key_provider"])
        else:
            fetched, err = _fetch_hooshcode_models(spec, key)
            if err:
                cached = [m for m in read_models() if m.get("backend") == spec["id"]]
                if "Could not reach" in err and cached:
                    h_models, h_connected = cached, True
                else:
                    h_reason = err
            else:
                h_models, h_connected = fetched, True
        if h_connected:
            connected_names.append("Houshcode")
            connected_oc_ids.append(spec["opencode_id"])
            unofficial_ids.add(spec["opencode_id"])
            all_models.extend(h_models)
        backends.append({
            "id": spec["id"], "opencode_id": spec["opencode_id"],
            "name": spec["name"], "short_name": spec["short_name"],
            "kind": spec["kind"], "unofficial": True,
            "key_provider": spec["key_provider"], "key_field": spec["key_field"],
            "key_label": spec["key_label"], "where": spec["where"],
            "description": spec["description"],
            "connected": h_connected, "reason": h_reason, "source": source,
            "shown": _mask(key) if key else None,
            "models_count": len(h_models),
        })

    # Proof-only free tier when explicitly enabled via LOAM_OPENCODE_ALLOW_FREE=1.
    if cli_ok and _allow_free() and not connected_oc_ids:
        free_models = _fetch_free_models()
        if free_models:
            connected_names.append("OpenCode Free")
            connected_oc_ids.append("opencode")
            all_models.extend(free_models)

    connected = bool(cli_ok and connected_oc_ids)
    # Automatic routing and the default model only ever consider the official
    # OpenCode backends: Houshcode is used when it is picked, never otherwise.
    auto_connected = bool(cli_ok and set(connected_oc_ids) - unofficial_ids)
    default_id = (choose_default_model([m for m in all_models if not m.get("unofficial")])
                  if auto_connected else None)
    for m in all_models:
        m["default"] = (m["id"] == default_id)
    if connected:
        keep_models(all_models, default_id)

    if not cli_ok:
        reason = "opencode is not installed on the box"
    elif connected:
        reason = None
    else:
        # Surface an invalid key reason if the user attempted one, else calm guidance.
        bad = [b["reason"] for b in backends if b.get("shown") and b.get("reason")]
        reason = bad[0] if bad else "Add a Fireworks API key or connect OpenCode Go"

    source = (
        "+".join(b["id"] for b in backends if b["connected"])
        or ("opencode-free" if connected else "none")
    )
    account = " & ".join(connected_names) if connected_names else None
    plan = " & ".join(connected_names) if connected_names else None

    return {
        "source": source,
        "connected": connected,
        "auto_connected": auto_connected,
        "reason": reason,
        "account": account,
        "plan": plan,
        "expires_at": None,
        "days_left": None,
        "backends": backends,
        "opencode_providers": connected_oc_ids,
        "models": all_models,
        "default_model": default_id,
    }


def _refresh() -> dict:
    global _login_cache
    key = _login_key()
    state = _probe()
    _login_cache = (time.monotonic(), key, state)
    return state


def login_state(fresh: bool = False) -> dict:
    """Probe connected backends on first read or credential change; refresh in
    background after ``LOGIN_CACHE_S`` so ``GET /v1/providers`` stays fast."""
    now = time.monotonic()
    if fresh or not _login_cache or _login_cache[1] != _login_key():
        return _refresh()
    if now - _login_cache[0] >= LOGIN_CACHE_S and _refreshing.acquire(blocking=False):
        def run():
            try:
                _refresh()
            finally:
                _refreshing.release()
        threading.Thread(target=run, name="opencode-login", daemon=True).start()
    return _login_cache[2]


def connected_opencode_providers() -> list[str]:
    return list(login_state().get("opencode_providers") or [])


def row_login(state: dict | None = None) -> dict:
    state = login_state() if state is None else state
    return {
        "expires_at": None,
        "days_left": None,
        "source": state.get("source"),
        "account": state.get("account"),
        "plan": state.get("plan"),
        "status": None,
    }


# -- usage & spend ------------------------------------------------------------

def usage_from_go_payload(body: dict) -> dict | None:
    """Translate ``GET /inference/go/v1/usage`` into Loam's standard windows
    shape: ``rolling`` -> ``five_hour``, ``weekly`` -> ``seven_day``,
    ``monthly`` -> ``monthly``."""
    raw = body.get("usage") if isinstance(body.get("usage"), dict) else None
    if not raw:
        return None
    mapping = (("rolling", "five_hour"), ("weekly", "seven_day"), ("monthly", "monthly"))
    out: dict = {
        "provider": "opencode",
        "seen_at": cfg.now_iso(),
        "source": "read",
        "session_id": None,
        "status": "ok",
        "is_using_overage": False,
        "planType": "OpenCode Go",
        "credits": None,
    }
    any_window = False
    for src_key, dst_key in mapping:
        w = raw.get(src_key)
        if not isinstance(w, dict):
            continue
        pct = w.get("percent")
        if pct is None:
            pct = w.get("usagePercent")
        util = None
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            util = round(min(1.0, max(0.0, float(pct) / 100.0)), 6)
        resets_at = w.get("resetsAt")
        if resets_at is None and isinstance(w.get("resetInSec"), (int, float)) and not isinstance(w.get("resetInSec"), bool):
            resets_at = int(time.time() + float(w["resetInSec"]))
        iso, epoch = cfg._iso_epoch(resets_at)
        st = w.get("status") if isinstance(w.get("status"), str) else None
        if st == "rate-limited":
            out["status"] = "rate-limited"
        out[dst_key] = {
            "utilization": util,
            "resets_at": iso,
            "resets_at_epoch": epoch,
            **({"status": st} if st else {}),
        }
        any_window = True
    return out if any_window else None


def _parse_google_money(obj) -> float | None:
    if not isinstance(obj, dict):
        return None
    units = obj.get("units")
    nanos = obj.get("nanos")
    try:
        u = float(units or 0)
        n = float(nanos or 0) / 1e9
        return round(u + n, 6)
    except (TypeError, ValueError):
        return None


def read_fireworks_billing(api_key: str) -> dict | None:
    """Best-effort read of rated Fireworks account spend when the key has
    management/billing permissions. Returns None silently for inference-only
    keys (such as Fire Pass ``fpk_...`` or restricted keys)."""
    if api_key.startswith("fpk_"):
        return None
    base = _fireworks_mgmt_base()
    code, body, _ = _http_json(
        f"{base}/v1/accounts",
        {"Authorization": f"Bearer {api_key}"},
        "Fireworks",
        timeout=10,
    )
    if code is None or code >= 300:
        return None
    accounts = body.get("accounts") if isinstance(body.get("accounts"), list) else []
    if not accounts:
        return None
    first = accounts[0] if isinstance(accounts[0], dict) else {}
    name = first.get("name") or first.get("accountId") or first.get("id")
    if not isinstance(name, str) or not name:
        return None
    account_id = name.rsplit("/", 1)[-1]
    code2, summary, _ = _http_json(
        f"{base}/v1/accounts/{account_id}/billing/summary",
        {"Authorization": f"Bearer {api_key}"},
        "Fireworks",
        timeout=10,
    )
    if code2 is None or code2 >= 300:
        return None
    total = _parse_google_money(summary.get("totalCost"))
    if total is None and isinstance(summary.get("lineItems"), list):
        vals = [_parse_google_money(li.get("totalCost")) for li in summary["lineItems"] if isinstance(li, dict)]
        vals = [v for v in vals if v is not None]
        if vals:
            total = round(sum(vals), 6)
    if total is None:
        return None
    return {
        "provider": "fireworks",
        "source": "fireworks-billing",
        "label": "Fireworks spend",
        "period": "Current billing period",
        "amount_usd": round(total, 4),
        "current_month_usd": round(total, 4),
    }


def _estimate_cost_usd(model_id: str | None, usage: dict | None) -> float | None:
    if not model_id or not isinstance(usage, dict):
        return None
    models = read_models()
    entry = next((m for m in models if m.get("id") == model_id), None)
    cost = entry.get("cost") if isinstance(entry, dict) else None
    if not isinstance(cost, dict):
        return None
    inp = float(usage.get("input_tokens") or 0)
    out = float(usage.get("output_tokens") or 0)
    cache_read = float(usage.get("cache_read_input_tokens") or 0)
    cache_write = float(usage.get("cache_creation_input_tokens") or 0)
    cache_cfg = cost.get("cache") if isinstance(cost.get("cache"), dict) else {}
    cache_r_rate = float(cache_cfg.get("read") if cache_cfg.get("read") is not None else (cost.get("cache_read") or 0))
    cache_w_rate = float(cache_cfg.get("write") if cache_cfg.get("write") is not None else (cost.get("cache_write") or 0))
    total = (
        inp * float(cost.get("input") or 0)
        + out * float(cost.get("output") or 0)
        + cache_read * cache_r_rate
        + cache_write * cache_w_rate
    ) / 1_000_000.0
    return round(total, 6) if total > 0 else 0.0


def record_spend(model_id: str | None, cost_usd: float | None,
                 usage: dict | None = None, *,
                 session_id: str | None = None) -> None:
    """Append a completed Fireworks turn's USD cost to the bounded local ledger
    so pay-per-token spend can be shown honestly without inventing a quota bar."""
    if not model_id or not model_id.startswith("fireworks-ai/"):
        return
    amount = cost_usd if isinstance(cost_usd, (int, float)) and not isinstance(cost_usd, bool) and cost_usd > 0 else None
    if amount is None:
        amount = _estimate_cost_usd(model_id, usage)
    if amount is None:
        return
    data = _read_json(SPEND_FILE) or {}
    entries = data.get("entries") if isinstance(data.get("entries"), list) else []
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SPEND_RETENTION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries = [e for e in entries if isinstance(e, dict) and str(e.get("at") or "") >= cutoff]
    entry = {
        "at": cfg.now_iso(),
        "model": model_id,
        "cost_usd": round(float(amount), 6),
        "input_tokens": int((usage or {}).get("input_tokens") or 0),
        "output_tokens": int((usage or {}).get("output_tokens") or 0),
    }
    if session_id:
        entry["session_id"] = session_id
    entries.append(entry)
    usage_store.write_json(SPEND_FILE, {"entries": entries})
    _save_combined_usage()


def spend_summary() -> dict | None:
    """Summarize locally tracked Fireworks spend from turns run on Loam."""
    data = _read_json(SPEND_FILE)
    entries = data.get("entries") if isinstance(data, dict) and isinstance(data.get("entries"), list) else []
    if not entries:
        return None
    now = datetime.now(timezone.utc)
    today_prefix = now.strftime("%Y-%m-%d")
    cut_7d = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_30d = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    today = sum(float(e.get("cost_usd") or 0) for e in entries if str(e.get("at") or "").startswith(today_prefix))
    d7 = sum(float(e.get("cost_usd") or 0) for e in entries if str(e.get("at") or "") >= cut_7d)
    d30 = sum(float(e.get("cost_usd") or 0) for e in entries if str(e.get("at") or "") >= cut_30d)
    turns_30d = sum(1 for e in entries if str(e.get("at") or "") >= cut_30d)
    return {
        "provider": "fireworks",
        "source": "loam-turns",
        "label": "Fireworks spend",
        "period": "Last 30 days",
        "amount_usd": round(d30, 4),
        "last_30d_usd": round(d30, 4),
        "today_usd": round(today, 4),
        "seven_day_usd": round(d7, 4),
        "turns": turns_30d,
        "turns_30d": turns_30d,
        "note": "Estimated from OpenCode turns run on this Loam.",
    }


def read_usage() -> dict | None:
    return _read_json(USAGE_FILE)


def _save_combined_usage(go_usage: dict | None = None,
                         fw_billing: dict | None = None) -> dict | None:
    existing = read_usage() or {}
    out: dict = {
        "provider": "opencode",
        "seen_at": cfg.now_iso(),
        "source": "read",
    }
    if go_usage is not None:
        out.update(go_usage)
    elif go_key():
        for k in ("five_hour", "seven_day", "monthly", "status", "is_using_overage", "planType"):
            if k in existing:
                out[k] = existing[k]
        if existing.get("seen_at"):
            out["seen_at"] = existing["seen_at"]
    spend = fw_billing or spend_summary()
    if spend and fireworks_key()[0]:
        out["spend"] = spend
    elif not go_key() and not spend:
        return None
    if not any(k in out for k in ("five_hour", "seven_day", "monthly", "spend")):
        return None
    usage_store.write_json(USAGE_FILE, out)
    return out


def read_usage_live() -> dict | None:
    """On-demand usage refresh: OpenCode Go quota windows and/or Fireworks
    billing spend."""
    state = login_state()
    if not state.get("connected"):
        return None
    go_usage = None
    gkey = go_key()
    if gkey:
        ok, _, raw = check_go_key(gkey)
        if ok and isinstance(raw, dict):
            go_usage = usage_from_go_payload(raw)
    fw_billing = None
    fkey, _ = fireworks_key()
    if fkey:
        fw_billing = read_fireworks_billing(fkey)
    return _save_combined_usage(go_usage=go_usage, fw_billing=fw_billing)


def row_usage() -> dict | None:
    state = login_state()
    if not state.get("connected"):
        return None
    usage = read_usage()
    spend = spend_summary() if fireworks_key()[0] else None
    if usage is None:
        if spend:
            return {"provider": "opencode", "seen_at": cfg.now_iso(), "source": "event", "spend": spend}
        return None
    # Strip Go windows if Go is no longer connected.
    if not go_key():
        cleaned = {k: v for k, v in usage.items()
                   if k not in ("five_hour", "seven_day", "monthly", "planType", "is_using_overage")}
        if spend and "spend" not in cleaned:
            cleaned["spend"] = spend
        return cleaned if cleaned.get("spend") else None
    if spend and "spend" not in usage:
        return {**usage, "spend": spend}
    return usage


def reader() -> usage_store.Reader:
    return usage_store.Reader(
        "opencode",
        observe=lambda _event: None,
        kept=row_usage,
        read=read_usage_live,
    )


# -- runtime environment & config overlay -------------------------------------

def _hooshcode_provider_config(spec: dict, state: dict) -> dict:
    """A custom OpenCode provider for one Houshcode backend. The token is read
    from the child's environment, never written into the config."""
    models: dict = {}
    for m in state.get("models") or []:
        if m.get("opencode_provider") != spec["opencode_id"]:
            continue
        entry: dict = {"name": m["name"], "tool_call": True,
                       "limit": {"context": m.get("context_window") or 128000,
                                 "output": 32768}}
        if m.get("efforts"):
            entry["reasoning"] = True
        inputs = m.get("input_modalities")
        # Older Responses catalogs omit modalities. These GPT chat families
        # take images, but a custom provider inherits no OpenAI capabilities.
        has_vision = ("image" in inputs if isinstance(inputs, list) else
                      spec["wire"] == "responses" and
                      re.match(r"^gpt-[56](?:[.-]|$)", m["raw_id"]) is not None)
        if has_vision:
            entry.update(attachment=True, modalities={"input": ["text", "image"]})
        models[m["raw_id"]] = entry
    if spec["wire"] == "anthropic":
        return {
            "npm": "@ai-sdk/anthropic", "name": HOOSHCODE_SOURCE,
            "options": {"baseURL": f"{_hooshcode_base()}/v1",
                        "apiKey": "{env:" + spec["key_field"] + "}"},
            "models": models,
        }
    return {
        "npm": "@ai-sdk/openai", "name": HOOSHCODE_SOURCE,
        "options": {"baseURL": f"{_hooshcode_base()}/backend-api/codex",
                    "apiKey": "{env:" + spec["key_field"] + "}",
                    "headers": {"x-openai-actor-authorization": "enabled"}},
        "models": models,
    }


def _runtime_config_overlay(extra_config: dict | None = None) -> dict:
    """Build ``OPENCODE_CONFIG_CONTENT`` for a launched ``opencode`` process:
    restrict active providers strictly to connected Loam backends and register
    any live Fireworks models missing from OpenCode's bundled catalog."""
    state = login_state()
    enabled = list(state.get("opencode_providers") or [])
    if _allow_free() and "opencode" not in enabled:
        enabled.append("opencode")

    overlay: dict = {
        "update": "disable",
        "share": "disabled",
        "snapshots": False,
    }
    if enabled:
        overlay["enabled_providers"] = enabled

    providers_cfg: dict = {}
    fw_custom_models: dict = {}
    for m in state.get("models") or []:
        if m.get("opencode_provider") == "fireworks-ai" and not m.get("in_catalog"):
            raw_id = m.get("raw_id") or m["id"].split("/", 1)[1]
            spec: dict = {"name": m.get("name") or raw_id, "tool_call": True}
            if m.get("context_window"):
                spec["limit"] = {"context": m["context_window"], "output": 32768}
            fw_custom_models[raw_id] = spec

    fw_override = os.environ.get("LOAM_FIREWORKS_URL")
    if fw_custom_models or fw_override:
        fw_entry: dict = {}
        if fw_override:
            fw_entry["options"] = {"baseURL": _fireworks_base()}
        if fw_custom_models:
            fw_entry["models"] = fw_custom_models
        providers_cfg["fireworks-ai"] = fw_entry

    go_override = os.environ.get("LOAM_OPENCODE_GO_URL")
    if go_override:
        providers_cfg["opencode-go"] = {"options": {"baseURL": _go_base()}}

    for spec in BACKENDS:
        if spec.get("unofficial") and spec["opencode_id"] in enabled:
            providers_cfg[spec["opencode_id"]] = _hooshcode_provider_config(spec, state)

    if providers_cfg:
        overlay["provider"] = providers_cfg

    if isinstance(extra_config, dict):
        for k, v in extra_config.items():
            if isinstance(v, dict) and isinstance(overlay.get(k), dict):
                overlay[k] = {**overlay[k], **v}
            else:
                overlay[k] = v
    return overlay


def env(base: dict | None = None, *, extra_config: dict | None = None,
        server_password: str | None = None) -> dict:
    """Environment for an ``opencode`` child process. Strips foreign LLM keys,
    injects only connected Loam backend keys, isolates XDG paths under Loam's
    state directory, and disables auto-update and raw CLAUDE.md loading."""
    out = dict(os.environ if base is None else base)
    for name in STRIPPED_ENV:
        out.pop(name, None)
    # OpenCode's CLI prefers $PWD over process.cwd() when --dir is omitted.
    out.pop("PWD", None)

    fkey, _ = fireworks_key()
    if fkey and not _fireworks_key_refused():
        out["FIREWORKS_API_KEY"] = fkey
    gkey = go_key()
    if gkey:
        out["OPENCODE_API_KEY"] = gkey
    for spec in BACKENDS:
        if spec.get("unofficial"):
            hkey, _ = hooshcode_key(spec)
            if hkey and not _key_refused(spec["key_provider"]):
                out[spec["key_field"]] = hkey

    for d in (DATA_HOME, CONFIG_HOME, STATE_HOME, CACHE_HOME):
        d.mkdir(parents=True, exist_ok=True)
    out["XDG_DATA_HOME"] = str(DATA_HOME)
    out["XDG_CONFIG_HOME"] = str(CONFIG_HOME)
    out["XDG_STATE_HOME"] = str(STATE_HOME)
    out["XDG_CACHE_HOME"] = str(CACHE_HOME)
    out["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
    out["OPENCODE_DISABLE_CLAUDE_CODE_PROMPT"] = "1"
    out["OPENCODE_DISABLE_CLAUDE_CODE_SKILLS"] = "1"
    out["OPENCODE_DISABLE_LSP_DOWNLOAD"] = "1"
    out["OPENCODE_DISABLE_DEFAULT_PLUGINS"] = "1"
    out["OPENCODE_EXPERIMENTAL_DISABLE_FILEWATCHER"] = "1"
    out["OPENCODE_ENABLE_QUESTION_TOOL"] = "1"
    if server_password:
        out["OPENCODE_SERVER_PASSWORD"] = server_password
    out["OPENCODE_CONFIG_CONTENT"] = json.dumps(_runtime_config_overlay(extra_config))
    return out


def basic_auth_header(password: str, username: str = "opencode") -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def pick_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def serve_argv(port: int) -> list[str]:
    return [OPENCODE, "serve", "--hostname", "127.0.0.1", "--port", str(port), "--pure"]


# OpenCode 1.19.6 measures its image limit on the base64 data. Give its
# strict decoder a bounded, freshly encoded JPEG or PNG. Loam already
# installs ffmpeg, which can recover a JPEG missing its end marker.
_IMAGE_EDGE = 2000
_IMAGE_RAW_LIMIT = 5 * 1024 * 1024 // 4 * 3
_IMAGE_CODECS = {"image/jpeg": ("jpeg_pipe", "mjpeg"), "image/png": ("png_pipe", "png")}


def inline_image(item: dict) -> dict | None:
    path = Path(item["path"])
    mime = item["type"]
    try:
        if mime in _IMAGE_CODECS:
            demuxer, encoder = _IMAGE_CODECS[mime]
            cmd = [
                "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-f", demuxer, "-max_pixels", "64000000", "-threads", "1", "-i", str(path),
                "-map_metadata", "-1", "-filter_threads", "1",
                "-vf", (f"scale=w='min(iw,{_IMAGE_EDGE})':h='min(ih,{_IMAGE_EDGE})'"
                        ":force_original_aspect_ratio=decrease"),
                "-frames:v", "1", "-threads", "1", "-f", "image2pipe",
            ]
            codecs = [(mime, encoder)] + ([("image/jpeg", "mjpeg")] if encoder == "png" else [])
            for mime, encoder in codecs:
                quality = ["-q:v", "3", "-pix_fmt", "yuvj444p"] if encoder == "mjpeg" else []
                raw = subprocess.run(
                    [*cmd, "-c:v", encoder, *quality, "pipe:1"], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, check=True, timeout=10,
                ).stdout
                if 0 < len(raw) <= _IMAGE_RAW_LIMIT:
                    break
        else:
            with path.open("rb") as image:
                raw = image.read(_IMAGE_RAW_LIMIT + 1)
    except (OSError, subprocess.SubprocessError):
        return None
    if 0 < len(raw) <= _IMAGE_RAW_LIMIT:
        encoded = base64.b64encode(raw).decode("ascii")
        return {"type": "file", "mime": mime, "filename": item.get("name") or path.name,
                "url": f"data:{mime};base64,{encoded}"}
    return None


# -- persona instructions -----------------------------------------------------

def instructions(workspace: Path, provider_line: str = PROVIDER_LINE) -> str:
    """The same loading files Codex and Antigravity receive, under OpenCode's
    provider line."""
    import loam_codex as codex  # noqa: PLC0415
    return codex.instructions(workspace, provider_line)


def instructions_path(agent: str) -> Path:
    return INSTRUCTIONS_DIR / f"{agent}.md"


def has_instructions(agent: str) -> bool:
    return instructions_path(agent).is_file()


def write_instructions(agent: str, workspace: Path) -> Path:
    path = instructions_path(agent)
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = instructions(workspace)
    try:
        if path.read_text(encoding="utf-8") == rendered:
            return path
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(rendered)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return path


# -- SSE event translation ----------------------------------------------------

def _usage_from_tokens(tokens) -> dict | None:
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    inp = int(tokens.get("input") or 0)
    out = int(tokens.get("output") or 0)
    reasoning = int(tokens.get("reasoning") or 0)
    cache_read = int(cache.get("read") or 0)
    cache_write = int(cache.get("write") or 0)
    if not any((inp, out, reasoning, cache_read, cache_write)):
        return None
    return {
        "input_tokens": inp,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "output_tokens": out + reasoning,
    }


def _add_usage(total: dict, step: dict | None) -> None:
    if not isinstance(step, dict):
        return
    for key in ("input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens", "output_tokens"):
        total[key] = total.get(key, 0) + int(step.get(key) or 0)


def _model_context_window(model_id: str | None) -> int | None:
    if not model_id:
        return None
    for m in read_models():
        if m.get("id") == model_id and isinstance(m.get("context_window"), int):
            return m["context_window"]
    return None


class Translator:
    """Translate ``opencode serve`` SSE events for one root turn into Loam's
    broker event stream.

    Subagent isolation: child sessions (``sessionID != root_session_id``) are
    tracked via ``session.created`` / ``session.updated`` ``parentID`` and via
    the root ``task`` tool call's metadata. Child events never emit root
    ``stream_event`` deltas and carry ``parent_tool_use_id`` so a subagent's
    text never posts as the persona's reply while its tool activity nests under
    the spawning ``Agent`` step.
    """

    def __init__(self, session_id: str, root_session_id: str | None = None) -> None:
        self.session_id = session_id
        self.root_session_id = root_session_id
        self.model: str | None = None
        self.done = False
        self.turn_started = False
        self._started_at: float | None = None
        self._init_emitted = False
        self._msg_roles: dict[str, str] = {}           # messageID -> role
        self._msg_sessions: dict[str, str] = {}        # messageID -> sessionID
        self._part_types: dict[str, str] = {}          # partID -> part.type
        self._part_text: dict[str, str] = {}           # partID -> text streamed so far
        self._part_open: set[str] = set()              # open root text partIDs
        self._part_closed: set[str] = set()            # closed partIDs
        self._pending_deltas: dict[str, list[str]] = {}  # deltas before part.type known
        self._ignored_parts: set[str] = set()          # synthetic/ignored text partIDs
        self._tool_started: set[str] = set()           # callIDs whose tool_use was emitted
        self._tool_done: set[str] = set()              # callIDs whose tool_result was emitted
        self._child_parents: dict[str, str] = {}       # child_sid -> parent_sid
        self._child_calls: dict[str, str] = {}         # child_sid -> spawning task callID
        self._last_task_call: str | None = None
        self._usage_total: dict = {
            "input_tokens": 0, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0, "output_tokens": 0,
        }
        self._last_step_usage: dict | None = None
        self._cost_total: float = 0.0
        self._seen_step_finishes: set[str] = set()
        self._num_steps: int = 0
        self._last_text: str = ""
        self._error: str | None = None
        self._aborted: bool = False
        self._stale_idle_kind: str | None = None
        self._saw_turn_activity: bool = False

    def reset_turn(self, model: str | None = None) -> list[dict]:
        """Begin a new root turn on the same OpenCode session."""
        if model:
            self.model = model
        self.done = False
        self.turn_started = True
        self._saw_turn_activity = False
        self._started_at = time.monotonic()
        self._init_emitted = True
        self._part_text.clear()
        self._part_open.clear()
        self._part_closed.clear()
        self._pending_deltas.clear()
        self._ignored_parts.clear()
        self._tool_started.clear()
        self._tool_done.clear()
        self._usage_total = {
            "input_tokens": 0, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0, "output_tokens": 0,
        }
        self._last_step_usage = None
        self._cost_total = 0.0
        self._seen_step_finishes.clear()
        self._num_steps = 0
        self._last_text = ""
        self._error = None
        self._aborted = False
        return [self._base("system", subtype="init", provider="opencode",
                           model=self.model)]

    def _base(self, kind: str, **rest) -> dict:
        return {"type": kind, "session_id": self.session_id, **rest}

    def _stream(self, event: dict) -> dict:
        return self._base("stream_event", event=event, parent_tool_use_id=None)

    def _belongs_to_tree(self, sid: str | None) -> bool:
        if not sid or not self.root_session_id:
            return False
        cur = sid
        seen = set()
        while cur and cur not in seen:
            if cur == self.root_session_id:
                return True
            seen.add(cur)
            cur = self._child_parents.get(cur)
        return False

    def _parent_for(self, sid: str | None) -> str | None:
        if not sid or sid == self.root_session_id:
            return None
        cur = sid
        seen = set()
        while cur and cur not in seen:
            if cur in self._child_calls:
                return self._child_calls[cur]
            seen.add(cur)
            parent = self._child_parents.get(cur)
            if parent == self.root_session_id:
                return self._child_calls.get(cur) or self._last_task_call or f"opencode-sub-{cur}"
            cur = parent
        return f"opencode-sub-{sid}"

    def _close_open_root_parts(self) -> list[dict]:
        out: list[dict] = []
        for pid in list(self._part_open):
            self._part_open.discard(pid)
            self._part_closed.add(pid)
            text = self._part_text.get(pid, "")
            if text:
                self._last_text = text
            out += [
                self._stream({"type": "content_block_stop", "index": 0}),
                self._stream({"type": "message_stop"}),
                self._base("assistant", parent_tool_use_id=None,
                           message={"id": pid, "role": "assistant", "model": self.model,
                                    "content": [{"type": "text", "text": text}],
                                    "usage": self._last_step_usage}),
            ]
        return out

    def feed(self, obj: dict) -> list[dict]:
        if not isinstance(obj, dict):
            return []
        kind = obj.get("type")
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}

        if kind in ("session.created", "session.updated"):
            info = props.get("info") if isinstance(props.get("info"), dict) else {}
            sid = info.get("id") or props.get("sessionID")
            parent_id = info.get("parentID")
            if isinstance(sid, str) and isinstance(parent_id, str) and parent_id:
                self._child_parents[sid] = parent_id
                if parent_id == self.root_session_id and self._last_task_call and sid not in self._child_calls:
                    self._child_calls[sid] = self._last_task_call
            return []

        if not self.turn_started or self.done:
            if kind == "session.idle" and props.get("sessionID") == self.root_session_id:
                if self._stale_idle_kind == "session.idle":
                    self._stale_idle_kind = None
            elif kind == "session.status" and props.get("sessionID") == self.root_session_id:
                status = props.get("status") if isinstance(props.get("status"), dict) else {}
                if status.get("type") == "idle" and self._stale_idle_kind == "session.status":
                    self._stale_idle_kind = None
            return []

        if kind == "message.updated":
            info = props.get("info") if isinstance(props.get("info"), dict) else {}
            sid = info.get("sessionID") or props.get("sessionID")
            if not self._belongs_to_tree(sid):
                return []
            self._saw_turn_activity = True
            self._stale_idle_kind = None
            mid = info.get("id")
            role = info.get("role")
            if isinstance(mid, str) and isinstance(role, str):
                self._msg_roles[mid] = role
                if isinstance(sid, str):
                    self._msg_sessions[mid] = sid
            if sid == self.root_session_id and role == "assistant":
                prov_id = info.get("providerID")
                mod_id = info.get("modelID")
                if isinstance(prov_id, str) and isinstance(mod_id, str) and prov_id and mod_id:
                    self.model = f"{prov_id}/{mod_id}"
                err = info.get("error")
                if isinstance(err, dict):
                    err_name = str(err.get("name") or "")
                    err_data = err.get("data") if isinstance(err.get("data"), dict) else {}
                    err_msg = err_data.get("message") or err.get("message") or err_name
                    if "Abort" in err_name:
                        self._aborted = True
                    elif err_msg:
                        self._error = str(err_msg)
            return []

        if kind == "message.part.delta":
            sid = props.get("sessionID")
            if sid != self.root_session_id:
                return []
            self._saw_turn_activity = True
            self._stale_idle_kind = None
            mid = props.get("messageID")
            if mid and self._msg_roles.get(mid) == "user":
                return []
            pid = props.get("partID")
            field = props.get("field")
            delta = props.get("delta")
            # Strictly only stream assistant text parts (never reasoning deltas!).
            if (field != "text" or not isinstance(delta, str) or not delta
                    or not isinstance(pid, str) or pid in self._ignored_parts):
                return []
            ptype = self._part_types.get(pid)
            if ptype is None:
                # Hold until message.part.updated declares the part type so
                # reasoning deltas can never leak on out-of-order SSE frames.
                self._pending_deltas.setdefault(pid, []).append(delta)
                return []
            if ptype != "text":
                return []
            out: list[dict] = []
            if pid not in self._part_open and pid not in self._part_closed:
                if self._part_open:
                    out.extend(self._close_open_root_parts())
                self._part_open.add(pid)
                self._part_text.setdefault(pid, "")
                out += [
                    self._stream({"type": "message_start",
                                  "message": {"id": pid, "role": "assistant",
                                              "model": self.model, "content": []}}),
                    self._stream({"type": "content_block_start", "index": 0,
                                  "content_block": {"type": "text", "text": ""}}),
                ]
            self._part_text[pid] = self._part_text.get(pid, "") + delta
            out.append(self._stream({"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": delta}}))
            return out

        if kind == "message.part.updated":
            part = props.get("part") if isinstance(props.get("part"), dict) else {}
            sid = part.get("sessionID") or props.get("sessionID")
            if not self._belongs_to_tree(sid):
                return []
            self._saw_turn_activity = True
            self._stale_idle_kind = None
            mid = part.get("messageID")
            if mid and self._msg_roles.get(mid) == "user":
                return []
            pid = part.get("id")
            ptype = part.get("type")
            if isinstance(pid, str) and isinstance(ptype, str):
                self._part_types[pid] = ptype
                if ptype != "text":
                    self._pending_deltas.pop(pid, None)
            parent = self._parent_for(sid)

            if ptype == "text":
                if part.get("synthetic") is True or part.get("ignored") is True:
                    if isinstance(pid, str):
                        self._ignored_parts.add(pid)
                        self._pending_deltas.pop(pid, None)
                    return []
                raw_text = part.get("text") if isinstance(part.get("text"), str) else ""
                buffered = "".join(self._pending_deltas.pop(pid, ())) if isinstance(pid, str) else ""
                text = raw_text if len(raw_text) >= len(buffered) else buffered
                timing = part.get("time") if isinstance(part.get("time"), dict) else {}
                ended = timing.get("end") is not None
                if parent is None:
                    out = []
                    if text and isinstance(pid, str) and pid not in self._part_open and pid not in self._part_closed:
                        if self._part_open:
                            out.extend(self._close_open_root_parts())
                        self._part_open.add(pid)
                        self._part_text[pid] = ""
                        out += [
                            self._stream({"type": "message_start",
                                          "message": {"id": pid, "role": "assistant",
                                                      "model": self.model, "content": []}}),
                            self._stream({"type": "content_block_start", "index": 0,
                                          "content_block": {"type": "text", "text": ""}}),
                        ]
                    if isinstance(pid, str) and text and len(text) > len(self._part_text.get(pid, "")):
                        prev = self._part_text.get(pid, "")
                        if text.startswith(prev):
                            extra = text[len(prev):]
                            self._part_text[pid] = text
                            if extra and pid in self._part_open:
                                out.append(self._stream({"type": "content_block_delta", "index": 0,
                                                         "delta": {"type": "text_delta", "text": extra}}))
                        else:
                            self._part_text[pid] = text
                    if ended and text:
                        self._last_text = text
                    # Hold closing until step-finish (which carries this step's
                    # exact token usage) or the next tool call / turn finish.
                    return out
                # Child subagent text: never streamed to root, only logged nested.
                if ended and text and isinstance(pid, str) and pid not in self._part_closed:
                    self._part_closed.add(pid)
                    return [self._base("assistant", parent_tool_use_id=parent,
                                       message={"id": pid, "role": "assistant",
                                                "model": self.model,
                                                "content": [{"type": "text", "text": text}]})]
                return []

            if ptype == "tool":
                tool_name = part.get("tool") or "tool"
                call_id = part.get("callID") or pid or f"oc-tool-{len(self._tool_started)}"
                state = part.get("state") if isinstance(part.get("state"), dict) else {}
                status = state.get("status")
                tool_input = state.get("input") if isinstance(state.get("input"), dict) else {}
                meta = state.get("metadata") if isinstance(state.get("metadata"), dict) else {}
                display_name = "Agent" if tool_name == "task" else tool_name
                if parent is None and tool_name == "task":
                    self._last_task_call = call_id
                    child_sid = meta.get("sessionId") or meta.get("sessionID")
                    if isinstance(child_sid, str) and child_sid:
                        self._child_calls[child_sid] = call_id
                        if self.root_session_id:
                            self._child_parents[child_sid] = self.root_session_id
                out = []
                if parent is None and self._part_open:
                    out.extend(self._close_open_root_parts())
                if call_id not in self._tool_started and status in ("running", "completed", "error"):
                    self._tool_started.add(call_id)
                    out.append(self._base(
                        "assistant", parent_tool_use_id=parent,
                        message={"id": call_id, "role": "assistant", "model": self.model,
                                 "content": [{"type": "tool_use", "id": call_id,
                                              "name": display_name, "input": tool_input}]}))
                if call_id not in self._tool_done and status in ("completed", "error"):
                    self._tool_done.add(call_id)
                    content = state.get("output") if status == "completed" else (state.get("error") or state.get("output") or "")
                    if not isinstance(content, str):
                        content = json.dumps(content)
                    out.append(self._base(
                        "user", parent_tool_use_id=parent,
                        message={"role": "user", "content": [{
                            "type": "tool_result", "tool_use_id": call_id,
                            "content": content,
                            **({"is_error": True} if status == "error" else {}),
                        }]}))
                return out

            if ptype == "step-finish":
                if isinstance(pid, str) and pid in self._seen_step_finishes:
                    return []
                if isinstance(pid, str):
                    self._seen_step_finishes.add(pid)
                step_usage = _usage_from_tokens(part.get("tokens"))
                _add_usage(self._usage_total, step_usage)
                if parent is None and step_usage:
                    self._last_step_usage = step_usage
                    self._num_steps += 1
                step_cost = part.get("cost")
                if isinstance(step_cost, (int, float)) and not isinstance(step_cost, bool):
                    self._cost_total += float(step_cost)
                # Flush any open root text part at step-finish so multi-step turns
                # emit clean message boundaries before the next tool step.
                if parent is None and self._part_open:
                    return self._close_open_root_parts()
                return []

            return []

        if kind == "session.error":
            sid = props.get("sessionID")
            if sid and sid != self.root_session_id:
                return []
            self._saw_turn_activity = True
            self._stale_idle_kind = None
            err = props.get("error") if isinstance(props.get("error"), dict) else {}
            name = str(err.get("name") or "")
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            msg = data.get("message") or err.get("message") or name or "OpenCode turn failed"
            status_code = data.get("statusCode")
            if isinstance(status_code, int):
                msg = f"HTTP {status_code}: {msg}"
            if "Abort" in name:
                self._aborted = True
            else:
                self._error = str(msg)
            return []

        if kind == "session.idle":
            sid = props.get("sessionID")
            if sid == self.root_session_id:
                if self._stale_idle_kind == "session.idle" and not self._saw_turn_activity:
                    self._stale_idle_kind = None
                    return []
                self._stale_idle_kind = "session.status"
                return self.finish()
            return []

        if kind == "session.status":
            sid = props.get("sessionID")
            status = props.get("status") if isinstance(props.get("status"), dict) else {}
            if sid == self.root_session_id:
                if status.get("type") == "idle":
                    if self._stale_idle_kind == "session.status" and not self._saw_turn_activity:
                        self._stale_idle_kind = None
                        return []
                    self._stale_idle_kind = "session.idle"
                    return self.finish()
                self._saw_turn_activity = True
                self._stale_idle_kind = None
            return []

        return []

    def finish(self, *, error: str | None = None, interrupted: bool = False) -> list[dict]:
        """Close the open turn and return its final broker events including
        ``result``."""
        if self.done:
            return []
        self.done = True
        self.turn_started = False
        out = self._close_open_root_parts()
        if error:
            self._error = error
        if interrupted:
            self._aborted = True
        ok = not self._error and not self._aborted
        subtype = "success" if ok else (
            "error_interrupted" if self._aborted else "error_during_execution"
        )
        dur_ms = int((time.monotonic() - self._started_at) * 1000) if self._started_at else None
        usage = dict(self._usage_total) if any(self._usage_total.values()) else None
        cost = round(self._cost_total, 6) if self._cost_total > 0 else None
        if cost is None and self.model and self.model.startswith("fireworks-ai/") and usage:
            est = _estimate_cost_usd(self.model, usage)
            if est is not None and est > 0:
                cost = est
        ctx_win = _model_context_window(self.model)
        model_usage = ({self.model: {"contextWindow": ctx_win}}
                       if self.model and ctx_win else {})
        out.append(self._base(
            "result",
            subtype=subtype,
            is_error=not ok,
            duration_ms=dur_ms,
            num_turns=self._num_steps or 1,
            total_cost_usd=cost,
            usage=usage,
            modelUsage=model_usage,
            result=self._last_text if ok else (self._error or "Interrupted"),
            provider="opencode",
            opencode_session_id=self.root_session_id,
        ))
        return out


_TERMINAL_RETRY_WORDS = (
    "usage exceeded", "subscribe", "entitlement", "insufficient_quota",
    "credit balance", "billing", "invalid api key", "incorrect api key",
    "unauthorized", "authentication", "forbidden", "401", "403",
)

def is_account_error(message: str) -> bool:
    flat = message.lower()
    return any(re.search(rf"\b{word}\b", flat) if word.isdecimal() else word in flat
               for word in _TERMINAL_RETRY_WORDS)


_NETWORK_ERROR = re.compile(
    r"\b(?:econnreset|econnrefused|econnaborted|enetunreach|ehostunreach|"
    r"etimedout|enotfound|eai_again|epipe|fetch failed|failed to fetch|"
    r"could not reach|cannot connect|could not connect|unable to connect|"
    r"connection (?:error|reset|refused|closed|lost|aborted)|"
    r"socket (?:closed|hang up|connection was closed)|remote end closed connection|"
    r"connection_error|network[-_ ]error|network unreachable|"
    r"dns (?:error|failure|lookup failed|resolution failed)|getaddrinfo|"
    r"name or service not known|temporary failure in name resolution|"
    r"timed out|timeout|502|503|504|bad gateway|service unavailable|"
    r"temporarily unavailable|provider is overloaded|gateway timeout)\b",
    re.IGNORECASE,
)


def is_network_error(message: str) -> bool:
    return bool(_NETWORK_ERROR.search(message)) and not is_account_error(message)


def is_terminal_retry(status: dict | None, *, account_only: bool = False) -> str | None:
    """When OpenCode enters ``session.status`` ``type == 'retry'`` on a
    non-transient account/quota error (or after repeated failed retries),
    return its message so Loam aborts instead of spinning in backoff."""
    if not isinstance(status, dict) or status.get("type") != "retry":
        return None
    msg = str(status.get("message") or "").strip()
    attempt = status.get("attempt")
    if is_account_error(msg):
        return msg or "Provider quota or authentication error"
    if not account_only and isinstance(attempt, int) and attempt >= 4:
        return msg or f"OpenCode failed after {attempt} retries"
    return None
