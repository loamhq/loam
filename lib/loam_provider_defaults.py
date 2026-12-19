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
    return state["connected"], state["reason"]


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


class ChoiceError(Exception):
    """A model or thinking level a provider cannot take."""

    def __init__(self, message: str, status: int = 400, key: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.key = key


def validate_model(provider: str | None, model) -> str | None:
    """Validate ``model`` against ``provider``'s accepted models, or raise ChoiceError."""
    if model is None:
        return None
    if not provider:
        raise ChoiceError(SETUP, 409, key="model")
    if not isinstance(model, str) or not model.strip():
        raise ChoiceError("`model` is a string or null", 400, key="model")
    value = model.strip()
    if provider == "claude-code":
        if not broker.model_ok(value):
            aliases = ", ".join(alias for alias, _ in broker.CLAUDE_CODE_MODELS)
            raise ChoiceError(
                f"model {value!r} is not one this CLI takes: an alias ({aliases}) "
                f"or a full model id like claude-fable-5. GET /v1/providers lists "
                f"them with their names.", 400, key="model")
        return value
    if provider == "codex":
        if not codex.model_ok(value):
            listed = ", ".join(m["id"] for m in codex.read_models())
            raise ChoiceError(
                f"model {value!r} is not one {broker.PROVIDER_NAMES['codex']} lists"
                f"{' (' + listed + ')' if listed else ''}. "
                f"GET /v1/providers lists them with their names.", 400, key="model")
        return value
    if provider == "antigravity":
        listed = [m.get("id") for m in (antigravity.login_state().get("models") or [])
                  if isinstance(m, dict)]
        if value not in listed:
            raise ChoiceError(
                f"model {value!r} is not one Antigravity lists"
                f"{' (' + ', '.join(listed) + ')' if listed else ''}. "
                f"GET /v1/providers lists them.", 400, key="model")
        return value
    if provider == "opencode":
        if not opencode.model_ok(value):
            listed = ", ".join(m["id"] for m in (opencode.login_state().get("models") or [])[:12])
            raise ChoiceError(
                f"model {value!r} is not one OpenCode lists"
                f"{' (' + listed + ')' if listed else ''}. "
                f"GET /v1/providers lists them.", 400, key="model")
        return value
    raise ChoiceError(f"provider {provider!r} does not take a model here.", 400, key="model")


def validate_effort(provider: str | None, effective_model: str | None, effort,
                    *, explicit_model: str | None = None) -> str | None:
    """Validate ``effort`` against ``provider`` + ``effective_model``, or raise ChoiceError.

    When ``explicit_model`` is given on Antigravity and carries its own level suffix
    (e.g. ``gemini-4-neon-xhigh``), pairing it with a different ``effort`` is refused
    so a level-encoded model ID is never silently moved to another level.
    """
    if effort is None:
        return None
    if not provider:
        raise ChoiceError(SETUP, 409, key="effort")
    if not isinstance(effort, str) or not effort.strip():
        raise ChoiceError("`effort` is a string or null", 400, key="effort")
    value = effort.strip()
    if provider == "claude-code":
        if value not in broker.EFFORTS:
            raise ChoiceError(
                f"effort {value!r} is not a level: {', '.join(broker.EFFORTS)}.",
                400, key="effort")
        return value
    if provider == "codex":
        models = codex.read_models()
        target = effective_model or next((m.get("id") for m in models if m.get("default")), None)
        entry = next((m for m in models if m.get("id") == target), None) if target else None
        if entry is not None:
            offered = list(entry.get("efforts") or ())
            if not offered:
                raise ChoiceError(
                    f"effort {value!r} is not offered by {entry.get('name') or target}.",
                    400, key="effort")
            if value not in offered:
                raise ChoiceError(
                    f"effort {value!r} is not a level for {entry.get('name') or target}: "
                    f"{', '.join(offered)}.", 400, key="effort")
            return value
        offered = codex.efforts()
        if not offered:
            raise ChoiceError(
                f"effort {value!r} cannot be honoured: {broker.PROVIDER_NAMES['codex']} "
                f"lists no thinking levels.", 400, key="effort")
        if value not in offered:
            raise ChoiceError(
                f"effort {value!r} is not a {broker.PROVIDER_NAMES['codex']} level: "
                f"{', '.join(offered)}.", 400, key="effort")
        return value
    if provider == "antigravity":
        models = antigravity.login_state().get("models") or []
        offered = antigravity.efforts_for(effective_model, models)
        if not offered:
            raise ChoiceError(
                f"effort {value!r} is not offered by {effective_model or 'this model'}.",
                400, key="effort")
        if value not in offered:
            raise ChoiceError(
                f"effort {value!r} is not a level for {effective_model or 'Antigravity'}: "
                f"{', '.join(offered)}.", 400, key="effort")
        if explicit_model:
            base, own_level = antigravity.split_model(explicit_model)
            norm = antigravity.normalize_level(value)
            if own_level and norm and norm != own_level:
                want_variant = antigravity._variant_map(base, models).get(norm) if base else None
                hint = f" or choose {want_variant!r}" if want_variant else ""
                raise ChoiceError(
                    f"model {explicit_model!r} already carries thinking level {own_level!r} "
                    f"and cannot be paired with effort {value!r}; omit `effort`{hint}.",
                    400, key="effort")
        return value
    if provider == "opencode":
        target = effective_model or opencode.default_model()
        offered = opencode.efforts_for(target)
        if not offered:
            raise ChoiceError(
                f"effort {value!r} is not offered by {target or 'the selected OpenCode model'}.",
                400, key="effort")
        if value not in offered:
            raise ChoiceError(
                f"effort {value!r} is not an OpenCode level: {', '.join(offered)}.",
                400, key="effort")
        return value
    raise ChoiceError(
        f"provider {provider!r} does not support thinking levels.", 400, key="effort")


def configured(card: dict) -> str | None:
    value = card.get("provider")
    return value if value in ORDER else None


def agent_choice(card: dict, provider: str | None) -> dict:
    # Before explicit Claude was stored, a model or effort with no provider
    # was checked against Claude's catalog. Only use it on that provider.
    model_provider = configured(card) or "claude-code"
    model = (card["model"] if provider == model_provider
             and isinstance(card.get("model"), str) and card["model"].strip() else None)
    effort = (card["effort"] if provider == model_provider
              and isinstance(card.get("effort"), str) and card["effort"].strip() else None)
    if provider == "antigravity" and antigravity.carries_level(model):
        effort = None
    return {"provider": provider, "model": model, "effort": effort}
