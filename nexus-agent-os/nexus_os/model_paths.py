"""Clear model path: API-only OR Local-only — never mixed.

Hermes-style choice, original implementation. The user picks ONE path
(persisted per user in ``LLM_PATH`` in their own .env):

- ``api``   — API only: genuinely keyless free route (Pollinations)
  plus the initial updatable catalog below (free-named entries and
  provider models). Honest availability: a catalog name is NOT a
  promise of a live keyless endpoint — free-named entries run only
  where a genuinely keyless endpoint is configured, otherwise they
  need the user's own key / custom Base URL for that provider, and
  the provider's own policy/quota decides.
- ``local`` — Local only: Ollama / LM Studio / llama.cpp on the
  user's device; model names are starter names to pull/rename per
  device capability.

Fallback stays INSIDE the chosen path: API pressure/quota switches to
another API model, local failure to another local runtime/model —
never silently across paths (privacy + predictability). Unset path
keeps the legacy unified chain for existing users until they choose.
"""
from .providers import PRESETS

LOCAL_PROVIDERS = ("ollama", "vllm", "lmstudio", "llamacpp")
PATHS = ("api", "local")

PATH_LABELS = {
    "api": "🌐 API فقط (مجاني جاهز أو مفتاحك/مزوّدك)",
    "local": "💻 محلي فقط (على جهازك: Ollama / LM Studio / llama.cpp)",
}
PATH_NOTE = (
    "اختر مساراً واحداً واضحاً: API فقط أو محلي فقط — لا خلط بينهما. "
    "عند الضغط/الفشل يبدّل النظام لبديل داخل نفس المسار فقط ويعلمك. "
    "أسماء الكتالوج قائمة أولية قابلة للتحديث: التوفر الفعلي يعتمد على "
    "المزوّد ومفتاحك/Base URL الذي تضبطه (المجاني بلا مفتاح فقط حيث "
    "توجد نقطة مجانية فعلاً)، والمحلي يعتمد على جهازك والنموذج المنزّل.")

_FREE_NOTE = ("اسم مجاني بالكتالوج الأولي — يعمل بلا مفتاح فقط إن ضبطت "
              "نقطة مجانية فعلية له؛ غير ذلك يحتاج مفتاحك/Base URL "
              "المخصص وسياسة المزوّد وحصته تحكمان التوفر.")
_OWN_NOTE = "بمفتاحك الخاص أو Base URL مخصص؛ التوفر واسم النموذج الدقيق عند المزوّد (عدّل Model Name إن لزم)."
_LOCAL_NOTE = "محلي على جهازك؛ نزّل النموذج أولاً وعدّل الاسم حسب ما عندك وقدرة جهازك."


def _api(id_, label, provider, model, kind, base_url=None, note=None):
    return {"id": id_, "label": label, "path": "api", "kind": kind,
            "provider": provider, "model": model,
            "base_url": base_url if base_url is not None
            else PRESETS.get(provider, {}).get("base_url", ""),
            "keyless": kind == "free-keyless",
            "availability": note or (_FREE_NOTE if kind == "free-catalog"
                                     else _OWN_NOTE)}


def _local(id_, label, provider, model, profile=None):
    entry = {"id": id_, "label": label, "path": "local", "kind": "local",
            "provider": provider, "model": model,
            "base_url": PRESETS[provider]["base_url"],
            "keyless": True, "availability": _LOCAL_NOTE}
    if profile:
        entry.update(profile)
    return entry


# 16GB RAM / Colab T4 (15GB VRAM) profile: Qwen3 14B Q4_K_M (~9GB),
# ctx 8192, exactly one loaded model — headroom for OS + watchdog.
PROFILE_16GB = {"profile": "16gb", "ram_gb": 16, "quant": "Q4_K_M",
                "context_length": 8192, "max_loaded_models": 1,
                "num_parallel": 1}


# Initial updatable catalog (owner-supplied names, 2026-12-11).
API_CATALOG = [
    _api("api-pollinations-free", "🆓 Pollinations Free (مجاني جاهز فعلياً بلا مفتاح/حساب)",
         "pollinations", "openai-fast", "free-keyless",
         note="مجاني بلا مفتاح فعلياً: طلب كل ~45 ثانية، ~100 رد/يوم لكل IP، جودة/توفر بلا ضمان."),
    _api("api-x-preview-f-free", "X Preview F Free", "custom", "x-preview-f-free", "free-catalog", ""),
    _api("api-hy3-free", "Hy3 Free", "custom", "hy3-free", "free-catalog", ""),
    _api("api-laguna-s-2-1-free", "Laguna S 2.1 Free", "custom", "laguna-s-2.1-free", "free-catalog", ""),
    _api("api-nemotron-3-ultra-free", "Nemotron 3 Ultra Free", "custom", "nemotron-3-ultra-free", "free-catalog", ""),
    _api("api-nemotron-3-5-lightning-free", "Nemotron 3.5 Lightning Free", "custom", "nemotron-3.5-lightning-free", "free-catalog", ""),
    _api("api-muse-spark-1-2-contributor-free", "Muse Spark 1.2 Contributor Free", "custom", "muse-spark-1.2-contributor-free", "free-catalog", ""),
    _api("api-deepseek-v4", "DeepSeek V4", "deepseek", "deepseek-v4", "own-key"),
    _api("api-deepseek-v4-1-flash", "DeepSeek V4.1 Flash", "deepseek", "deepseek-v4.1-flash", "own-key"),
    _api("api-glm-5-3", "GLM-5.3", "glm", "glm-5.3", "own-key"),
    _api("api-glm-5-3-flash", "GLM-5.3 Flash", "glm", "glm-5.3-flash", "own-key"),
    _api("api-minimax-m3", "MiniMax M3", "minimax", "minimax-m3", "own-key"),
    _api("api-kimi-k3", "Kimi K3", "kimi", "kimi-k3", "own-key"),
    _api("api-gemma-4", "Gemma 4 (API)", "gemini", "gemma-4", "own-key"),
    _api("api-claude", "Claude", "anthropic", "claude-sonnet-4-5", "own-key"),
    _api("api-gpt", "GPT", "openai", "gpt-4o-mini", "own-key"),
    _api("api-gemini", "Gemini", "gemini", "gemini-2.0-flash", "own-key"),
    _api("api-grok", "Grok", "grok", "grok-4", "own-key"),
    _api("api-openrouter", "OpenRouter (نماذج متعددة بمفتاحك)", "openrouter", "openai/gpt-4o-mini", "own-key"),
    _api("api-groq", "Groq", "groq", "llama-3.3-70b-versatile", "own-key"),
    _api("api-custom", "مخصص (Base URL + مفتاحك)", "custom", "", "own-key", ""),
]

LOCAL_CATALOG = [
    _local("local-ollama-qwen3-14b-16gb", "Qwen3 14B Q4_K_M — Ollama (16GB RAM/Colab T4)", "ollama", "qwen3:14b", PROFILE_16GB),
    _local("local-llamacpp-qwen3-14b-16gb", "Qwen3 14B Q4_K_M GGUF — llama-server (16GB RAM/Colab T4)", "llamacpp", "qwen3:14b", PROFILE_16GB),
    _local("local-ollama-qwen3-30b-a3b", "Qwen3 30B-A3B سريع — Ollama (30GB RAM/Kaggle)", "ollama", "qwen3:30b-a3b"),
    _local("local-ollama-qwen3-32b", "Qwen3 32B عميق — Ollama (30GB RAM/Kaggle)", "ollama", "qwen3:32b"),
    _local("local-llamacpp-qwen3-32b", "Qwen3 32B GGUF — llama-server", "llamacpp", "qwen3:32b"),
    _local("local-ollama-gemma4-e2b", "Gemma 4 E2B — Ollama", "ollama", "gemma4:e2b"),
    _local("local-ollama-gemma4-12b", "Gemma 4 12B — Ollama", "ollama", "gemma4:12b"),
    _local("local-ollama-gemma4-31b", "Gemma 4 31B — Ollama", "ollama", "gemma4:31b"),
    _local("local-ollama-qwen-tools", "Qwen داعم للأدوات — Ollama", "ollama", "qwen3.5:4b"),
    _local("local-ollama-qwen-coder", "Qwen Coder داعم للأدوات — Ollama", "ollama", "qwen2.5-coder:7b"),
    _local("local-ollama-nemotron-3-5-lightning", "Nemotron 3.5 Lightning — Ollama", "ollama", "nemotron-3.5-lightning"),
    _local("local-lmstudio-gemma4-12b", "Gemma 4 12B — LM Studio", "lmstudio", "gemma-4-12b"),
    _local("local-lmstudio-qwen-tools", "Qwen داعم للأدوات — LM Studio", "lmstudio", "qwen3.5-4b"),
    _local("local-llamacpp-gemma4-e2b", "Gemma 4 E2B — llama.cpp", "llamacpp", "gemma-4-e2b"),
    _local("local-llamacpp-qwen-tools", "Qwen داعم للأدوات — llama.cpp", "llamacpp", "qwen3.5-4b"),
    _local("local-vllm-qwen-tools", "Qwen داعم للأدوات — vLLM", "vllm", "qwen3.5-4b"),
]

CATALOG = API_CATALOG + LOCAL_CATALOG


def find_entry(entry_id: str):
    entry_id = (entry_id or "").strip()
    return next((e for e in CATALOG if e["id"] == entry_id), None)


def provider_path(provider: str) -> str:
    """'local' for on-device runtimes, 'api' for everything remote."""
    return "local" if (provider or "").strip().lower() in LOCAL_PROVIDERS else "api"


def current_path(config) -> str:
    """Persisted choice: 'api' | 'local' | '' (unset = legacy unified)."""
    value = str((config.env if config else {}).get("LLM_PATH", "")).strip().lower()
    return value if value in PATHS else ""


def catalog(config=None) -> dict:
    return {
        "path": current_path(config),
        "path_labels": PATH_LABELS,
        "path_note": PATH_NOTE,
        "api": API_CATALOG,
        "local": LOCAL_CATALOG,
    }
