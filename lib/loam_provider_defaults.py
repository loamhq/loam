"""Provider readiness and automatic selection shared by Loam's entry points."""

from __future__ import annotations

import shutil

import loam_broker as broker
import loam_codex as codex
import loam_antigravity as antigravity
import loam_opencode as opencode


ORDER = broker.WIRED_PROVIDERS
SETUP = "Connect a provider in Settings › Connections to start a reply."


def available(provider: str, login: dict | None = None) -> tuple[bool, str | None]:
    """A CLI must be installed and have a usable login for automatic routing."""
    binary, read = {
        "claude-code": (broker.CLAUDE, broker.login_state),
        "codex": (codex.CODEX, codex.login_state),
        "antigravity": (antigravity.AGY, antigravity.login_state),
        "opencode": (opencode.OPENCODE, opencode.login_state),
    }[provider]
    if not shutil.which(binary):
        return False, "the CLI is not installed"
    state = read() if login is None else login
    # OpenCode counts for automatic routing only through its official sources;
    # an unofficial one (Houshcode) is used when picked, never chosen for you.
    return state.get("auto_connected", state["connected"]), state["reason"]


def picked_available(provider: str) -> tuple[bool, str | None]:
    """Usable when the owner explicitly picked it: any connected login counts,
    including an unofficial OpenCode source that automatic routing skips."""
    if available(provider)[0]:
        return True, None
    if provider != "opencode" or not shutil.which(opencode.OPENCODE):
        return False, None
    state = opencode.login_state()
    return bool(state["connected"]), state["reason"]


def automatic(eligible: tuple[str, ...] = ORDER) -> str | None:
    """Pick the first usable provider in the lane's existing preference order."""
    return next((provider for provider in eligible if available(provider)[0]), None)


def native_image_providers() -> list[str]:
    """Connected persona CLIs with a subscription-backed image tool."""
    return [broker.PROVIDER_NAMES[provider] for provider in ("codex", "antigravity")
            if available(provider)[0]]


def compatible_defaults(provider: str | None, model: str | None,
                        effort: str | None) -> tuple[str | None, str | None]:
    """Use the CLI's own defaults when its catalog cannot take a built-in."""
    if provider == "codex":
        entry = next((row for row in codex.read_models() if row["id"] == model), None)
        return (model, effort if effort in entry["efforts"] else None) if entry else (None, None)
    if provider == "antigravity":
        listed = antigravity.read_models()
        return (model if any(row.get("id") == model for row in listed) else None), None
    if provider == "opencode":
        listed = opencode.read_models() or (opencode.login_state().get("models") or [])
        entry = next((row for row in listed if row.get("id") == model), None)
        if not entry:
            return None, None
        efforts = entry.get("efforts") or ()
        return model, (effort if effort in efforts else None)
    return model, effort


def efforts_for(provider: str | None, model: str | None = None) -> list[str]:
    """Return the thinking levels ``provider`` offers for ``model`` (or its
    default model / union when ``model`` is unset)."""
    if provider == "claude-code":
        return list(broker.EFFORTS)
    if provider == "codex":
        models = codex.read_models()
        target = model or next((row.get("id") for row in models if row.get("default")), None)
        if target:
            entry = next((row for row in models if row.get("id") == target), None)
            if entry is not None:
                return list(entry.get("efforts") or ())
        return list(codex.efforts())
    if provider == "antigravity":
        return antigravity.efforts_for(model)
    if provider == "opencode":
        target = model or opencode.default_model()
        return list(opencode.efforts_for(target))
    return []


def effort_fits(provider: str | None, model: str | None, effort: str | None) -> bool:
    """Whether ``effort`` is supported by ``provider`` + ``model``."""
    if effort is None:
        return True
    if not provider:
        return False
    offered = efforts_for(provider, model)
    if provider == "codex" and not offered and not model:
        return True
    return effort in offered


def configured(card: dict) -> str | None:
    value = card.get("provider")
    return value if value in ORDER else None


def agent_choice(card: dict, provider: str | None) -> dict:
    # Before explicit Claude was stored, a model or effort with no provider
    # was checked against Claude's catalog. Only use it on that provider.
    model_provider = configured(card) or "claude-code"
    choice = {"provider": provider,
              **{k: (card[k] if provider == model_provider
                     and isinstance(card.get(k), str) and card[k].strip() else None)
                 for k in ("model", "effort")}}
    # A work-only model is never a default (lib/loam_work_scope.py): a card
    # that holds one from before runs on its provider's own model in every
    # lane, and the work model is where it belongs.
    import loam_work_scope as work_scope  # noqa: PLC0415
    if work_scope.work_only(provider, choice["model"]):
        choice["model"] = None
    return choice
