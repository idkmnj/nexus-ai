"""Persistent LLM provider settings — one store for dashboard AND .env.

The dashboard writes the same `.env` file the owner can edit by hand, so a
change made in either place persists permanently and survives restarts:

    LLM_PROVIDER / LLM_BASE_URL / LLM_MODEL / LLM_API_KEY      (all slots)
    LLM_MAIN_PROVIDER / LLM_MAIN_BASE_URL / ...                (per slot)
    LLM_SUBAGENT_* / LLM_SUMMARIZER_*                          (per slot)
    OPENROUTER_API_KEY / GROQ_API_KEY / GEMINI_API_KEY /
    OPENAI_API_KEY / ANTHROPIC_API_KEY                         (preset keys)

Precedence per slot: LLM_<SLOT>_* > LLM_* > config.yaml models.<slot> >
preset defaults. API keys live only in `.env` (chmod 600) and server
memory — public views expose `has_key` only, never the value.
"""
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from .providers import PRESETS, ProviderConfig, make_provider, normalize_provider

SLOTS = ("main", "subagent", "summarizer")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_value(value: str) -> str:
    value = str(value or "").strip()
    if "\n" in value or "\r" in value:
        raise ValueError("value must be a single line")
    return value


def write_env(path: Path, updates: dict) -> None:
    """Atomically update keys in .env, preserving other lines/comments.

    A value of None removes the key. File is chmod 600 and secret-named
    values (API keys/tokens) are stored encrypted (vault enc:v1:), so a
    leaked .env alone exposes no key. In-memory env keeps plaintext.
    """
    from .vault import encrypt, is_secret_name
    updates = {k: (encrypt(v) if v and is_secret_name(k) else v)
               for k, v in updates.items()}
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(updates)
    out = []
    for line in lines:
        stripped = line.strip()
        key = stripped.split("=", 1)[0].strip() if "=" in stripped else ""
        if key in remaining and not stripped.startswith("#"):
            value = remaining.pop(key)
            if value is not None:
                out.append(f"{key}={_validate_value(value)}")
            # None -> drop the line entirely
        else:
            out.append(line)
    for key, value in remaining.items():
        if value is not None:
            if not _ENV_NAME.match(key):
                raise ValueError(f"bad env name {key!r}")
            out.append(f"{key}={_validate_value(value)}")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _env(config, *names):
    for name in names:
        value = config.env.get(name)
        if value:
            return value
    return ""


def slot_config(config, slot: str, temperature=None, max_tokens=None) -> ProviderConfig:
    """Resolve one slot (main/subagent/summarizer) to a ProviderConfig."""
    if slot not in SLOTS:
        raise ValueError(f"unknown slot {slot!r}")
    up = slot.upper()
    yaml = lambda field, default="": config.get(f"models.{slot}.{field}", default) or default
    provider = normalize_provider(
        _env(config, f"LLM_{up}_PROVIDER", "LLM_PROVIDER")
        or yaml("provider", config.get("models.main.provider", "mock")))
    preset = PRESETS.get(provider, {})
    base_url = (_env(config, f"LLM_{up}_BASE_URL", "LLM_BASE_URL")
                or yaml("base_url") or preset.get("base_url", ""))
    model = (_env(config, f"LLM_{up}_MODEL", "LLM_MODEL")
             or yaml("model", config.get("models.main.model", ""))
             or preset.get("model", ""))
    api_key_env = yaml("api_key_env") or preset.get("api_key_env", "")
    # Key lookup: per-slot, generic, then the preset's own variable.
    bound = _env(config, f"LLM_{up}_KEY_PROVIDER")
    bound_host = _env(config, f"LLM_{up}_KEY_HOST")
    host = urlparse(base_url).hostname or ""
    key_ok = provider not in ("pollinations", "mock") and (
        not bound or (bound == provider and (not bound_host or bound_host == host)))
    api_key = ""
    if provider not in ("pollinations", "mock"):
        if key_ok:
            api_key = _env(config, f"LLM_{up}_API_KEY", "LLM_API_KEY")
        if not api_key:
            api_key = _env(config, preset.get("api_key_env", ""), api_key_env)
    return ProviderConfig(
        name=provider, model=model, base_url=base_url,
        api_key_env=api_key_env, api_key=api_key,
        temperature=float(config.get("agent.temperature", 0.4)
                          if temperature is None else temperature),
        max_tokens=int(config.get("agent.max_tokens", 2048)
                       if max_tokens is None else max_tokens))


def public_slot(config, slot: str) -> dict:
    """Dashboard-safe view of a slot: has_key only, never the key itself."""
    cfg = slot_config(config, slot)
    return {
        "slot": slot,
        "provider": cfg.name,
        "label": PRESETS.get(cfg.name, {}).get("label", cfg.name),
        "base_url": cfg.base_url,
        "model": cfg.model,
        "api_key_env": cfg.api_key_env,
        "has_key": bool(cfg.api_key),
    }


def public_settings(config) -> dict:
    from . import free_models as fm
    from . import model_paths as mp
    return {
        "path": mp.current_path(config),
        "slots": {slot: public_slot(config, slot) for slot in SLOTS},
        "presets": {name: {"label": p["label"], "base_url": p["base_url"],
                           "model": p["model"], "api_key_env": p["api_key_env"],
                           "category": p.get("category", "own-key")}
                    for name, p in PRESETS.items()},
        # Unified picker: free (keyless) + own-key + local in one list.
        "picker": fm.catalog(config),
    }


def set_path(config, path: str) -> dict:
    """Persist the clear path choice (api|local) in the user's .env."""
    from . import model_paths as mp
    path = _validate_value(path).lower()
    if path not in mp.PATHS:
        raise ValueError("المسار يجب أن يكون api أو local")
    write_env(config.root / ".env", {"LLM_PATH": path})
    config.env["LLM_PATH"] = path
    if path == "api" and slot_config(config, "main").name == "mock":
        apply_free_model(config, "openai-fast", ("main",))
    return public_settings(config)


def apply_catalog_entry(config, entry_id: str, slots=("main",),
                        api_key=None, base_url=None) -> dict:
    """Apply one catalog entry + its path to slot(s), permanently.

    Free-named API entries without a configured endpoint are NOT
    faked as keyless: path is saved and ``needs_config`` tells the UI
    to collect Base URL / own key before the slot can run. Stored
    keys are never deleted or returned."""
    from . import model_paths as mp
    entry = mp.find_entry(entry_id)
    if entry is None:
        raise ValueError(f"unknown catalog entry {entry_id!r}")
    effective_base = _validate_value(base_url) if base_url else entry["base_url"]
    needs_config = not effective_base or not entry["model"]
    if not needs_config:
        for slot in slots:
            if slot in SLOTS:
                update_slot(config, slot, entry["provider"],
                            effective_base, entry["model"],
                            api_key=api_key)
    set_path(config, entry["path"])
    return {"entry": entry, "needs_config": needs_config,
            "settings": public_settings(config)}


def apply_free_model(config, model="openai-fast", slots=("main",)) -> dict:
    """One-click free start: point slot(s) at the keyless route.

    No key/account needed; any stored own key is left untouched in
    .env so switching back is instant and secrets never move."""
    from . import free_models as fm
    valid = {m["model"] for m in fm.FREE_CHAT_MODELS} | {"openai"}
    model = _validate_value(model) or "openai-fast"
    if model not in valid:
        raise ValueError(f"free model must be one of {sorted(valid)}")
    for slot in slots:
        update_slot(config, slot, "pollinations", fm.FREE_BASE_URL, model)
    return public_settings(config)


def set_free_fallback(config, enabled: bool) -> dict:
    """Persist opt-in: own-key/local failure may fall back to free.

    Default off for privacy (prompts would go to the free external
    service); free-primary slots always fall back among free/configured
    alternatives. Persisted in .env, survives restarts."""
    write_env(config.root / ".env",
              {"LLM_FREE_FALLBACK": "1" if enabled else "0"})
    config.env["LLM_FREE_FALLBACK"] = "1" if enabled else "0"
    return public_settings(config)


def _check_base_url(provider: str, base_url: str) -> str:
    base_url = _validate_value(base_url).rstrip("/")
    if provider == "mock":
        return ""
    if not base_url:
        base_url = PRESETS.get(provider, {}).get("base_url", "")
    if not base_url:
        raise ValueError("Base URL مطلوب لهذا المزوّد")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Base URL يجب أن يبدأ بـ http:// أو https://")
    if parsed.username or parsed.password:
        raise ValueError("لا تضع المفتاح داخل Base URL — له خانته الخاصة")
    from .security import ssrf_block_reason
    reason = ssrf_block_reason(base_url)
    if reason:
        raise ValueError(f"Base URL مرفوض: {reason}")
    return base_url


def update_slot(config, slot: str, provider: str, base_url: str, model: str,
                api_key=None, clear_key: bool = False) -> dict:
    """Persist one slot to .env (permanent) and refresh in-memory env.

    api_key=None/"" keeps the stored key; clear_key removes it. The key is
    written only to .env (600) and never returned.
    """
    if slot not in SLOTS:
        raise ValueError(f"unknown slot {slot!r}")
    provider = normalize_provider(_validate_value(provider))
    if provider not in PRESETS:
        raise ValueError(f"unknown provider {provider!r}")
    base_url = _check_base_url(provider, base_url)
    model = _validate_value(model) or PRESETS[provider]["model"]
    if provider != "mock" and not model:
        raise ValueError("Model Name مطلوب")
    up = slot.upper()
    from . import model_paths as mp
    old = slot_config(config, slot)
    updates = {
        f"LLM_{up}_PROVIDER": provider,
        f"LLM_{up}_BASE_URL": base_url,
        f"LLM_{up}_MODEL": model,
    }
    if provider != "mock":
        # Saving a model is choosing its path — clear, no mixing.
        updates["LLM_PATH"] = mp.provider_path(provider)
    if clear_key:
        updates[f"LLM_{up}_API_KEY"] = None
        updates[f"LLM_{up}_KEY_PROVIDER"] = None
        updates[f"LLM_{up}_KEY_HOST"] = None
    elif api_key:
        updates[f"LLM_{up}_API_KEY"] = _validate_value(api_key)
        updates[f"LLM_{up}_KEY_PROVIDER"] = provider
        updates[f"LLM_{up}_KEY_HOST"] = urlparse(base_url).hostname or ""
    elif not _env(config, f"LLM_{up}_KEY_PROVIDER"):
        # Legacy stored key binds to the provider it was used with,
        # so switching provider never sends it to the new endpoint.
        updates[f"LLM_{up}_KEY_PROVIDER"] = old.name
        updates[f"LLM_{up}_KEY_HOST"] = urlparse(old.base_url).hostname or ""
    write_env(config.root / ".env", updates)
    for key, value in updates.items():
        if value is None:
            config.env.pop(key, None)
        else:
            config.env[key] = value
    return public_slot(config, slot)


def provider_for_slot(config, slot: str):
    """Slot provider wrapped in the unified fallback chain.

    Agent loop, tools, skills, tasks, team, sync and remote all ride
    slot providers, so pressure/quota/failure switches model without
    breaking the session on every surface at once."""
    from . import free_models as fm
    return fm.build_chain(config, slot_config(config, slot))


def test_slot(config, slot: str, provider=None, base_url=None, model=None,
              api_key=None) -> dict:
    """Live-test a slot (optionally with unsaved dashboard values).

    Blank api_key reuses the stored key server-side; the key itself is
    never included in the result.
    """
    current = slot_config(config, slot)
    cfg = ProviderConfig(
        name=normalize_provider(provider) if provider else current.name,
        model=_validate_value(model) if model else current.model,
        base_url=_check_base_url(
            normalize_provider(provider) if provider else current.name,
            base_url if base_url is not None else current.base_url),
        api_key=_validate_value(api_key) if api_key else current.api_key,
        temperature=0, max_tokens=8,
        timeout=int(config.get("agent.provider_timeout", 30)))
    result = make_provider(cfg, config).test_connection()
    result["slot"] = slot
    result["has_key"] = bool(cfg.api_key)
    return result
