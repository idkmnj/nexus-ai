"""Free ready models (no API key / no account) + unified fallback chain.

Genuinely keyless route today: Pollinations Classic (anonymous tier).
Verified against its public docs (2026-12): OpenAI-compatible
POST https://text.pollinations.ai/openai, one text model
``openai-fast`` (GPT-OSS 20B; aliases ``openai`` / ``gpt-oss-20b``),
limits per IP: one request at a time, >=45s apart, at most ~100
replies/day, prompt <=16,000 chars, reply <=1,500 tokens, HTTP 402
when the free allowance is exhausted. Best-effort: no uptime or
quality guarantee, and prompts go to that external service — so the
free route is used when the user picks it, or as automatic fallback
from an own-key/local slot ONLY when the user enabled that toggle
(privacy: their data must not silently leave to a free service).

Free images: https://image.pollinations.ai/prompt/{prompt} (keyless,
~1/45s, small logo, cached by URL). Free *video*: no genuinely
keyless AI-video route is claimed — we offer a storyboard of free
image frames (honest slideshow), never fake "AI video".
"""
import re

from .providers import (BaseProvider, Message, ProviderConfig,
                        ProviderError, make_provider)
from .security import redact

FREE_BASE_URL = "https://text.pollinations.ai/openai"
FREE_IMAGE_BASE = "https://image.pollinations.ai"
FREE_PROMPT_CHAR_CAP = 16000
FREE_MAX_TOKENS = 1500

FREE_CHAT_MODELS = [
    {"id": "nexus-free", "label": "🆓 مجاني جاهز — Pollinations (بدون مفتاح/حساب)",
     "provider": "pollinations", "model": "openai-fast",
     "base_url": FREE_BASE_URL, "category": "free", "keyless": True,
     "limits": "طلب واحد كل ~45 ثانية، ~100 رد/يوم لكل IP، "
               "موجه ≤16 ألف حرف ورد ≤1500 توكن؛ جودة/توفر بلا ضمان"},
    {"id": "nexus-free-alt", "label": "🆓 مجاني بديل — Pollinations alias",
     "provider": "pollinations", "model": "gpt-oss-20b",
     "base_url": FREE_BASE_URL, "category": "free", "keyless": True,
     "limits": "نفس خدمة Pollinations المجانية (اسم بديل لنفس النموذج)"},
]
FREE_IMAGE_MODEL = {
    "id": "nexus-free-image", "label": "🆓 صورة مجانية — Pollinations",
    "kind": "free-pollinations", "base_url": FREE_IMAGE_BASE,
    "category": "free", "keyless": True,
    "limits": "صورة كل ~45 ثانية، شعار صغير، تُخزّن مؤقتاً برابطها"}
VIDEO_NOTE = ("لا يوجد مسار فيديو ذكاء اصطناعي مجاني بلا مفتاح ندّعيه؛ "
              "المتاح: ستوري بورد إطارات صور مجانية (عرض شرائح صادق) "
              "أو مزوّد فيديو بمفتاحك/محلي إن ربطته.")

SWITCH_OPTIONS_AR = (
    "يمكنك التبديل فوراً من منتقي النماذج الموحّد داخل نفس مسارك "
    "(🌐 API فقط 🆓 مجاني/🔑 مفتاحك أو 💻 محلي فقط — بلا خلط)، أو تغيير المسار نفسه "
    "من المنتقي — جلستك وذاكرتك لا تنكسران.")


def is_free_provider(name: str) -> bool:
    return (name or "").strip().lower() == "pollinations"


def free_config(model="openai-fast", temperature=0.4, max_tokens=2048,
                timeout=120) -> ProviderConfig:
    return ProviderConfig(
        name="pollinations", model=model or "openai-fast",
        base_url=FREE_BASE_URL, api_key_env="", api_key="",
        temperature=temperature,
        max_tokens=min(int(max_tokens or FREE_MAX_TOKENS), FREE_MAX_TOKENS),
        timeout=timeout)


def cap_free_messages(messages):
    """Keep the free prompt under its documented 16k-char cap.

    System/memory head is preserved first, then the newest turns;
    older middle turns are dropped with a marker (never silently
    pretending the whole context was sent)."""
    total = sum(len(m.content) for m in messages)
    if total <= FREE_PROMPT_CHAR_CAP:
        return list(messages), False
    head = [m for m in messages if m.role == "system"][:2]
    rest = [m for m in messages if m not in head]
    budget = FREE_PROMPT_CHAR_CAP - sum(len(m.content) for m in head) - 120
    kept, used = [], 0
    for m in reversed(rest):
        if used + len(m.content) > budget and kept:
            break
        kept.append(m)
        used += len(m.content)
    kept.reverse()
    marker = Message("system", "[سياق مقصوص لحد النموذج المجاني "
                               "16 ألف حرف — الأحدث محفوظ]")
    return head + [marker] + kept, True


def classify_failure(error_text: str) -> str:
    """'quota' (402/429/rate) | 'pressure' (5xx/timeout) | 'error'."""
    t = str(error_text or "").lower()
    if re.search(r"\b(402|429)\b|rate.?limit|quota|too many|payment required"
                 r"|exhaust|allowance", t):
        return "quota"
    if re.search(r"\b(500|502|503|504)\b|timeout|timed out|overload"
                 r"|unavailable|connection|eof|reset", t):
        return "pressure"
    return "error"


class FallbackProvider(BaseProvider):
    """Try candidates in order; record attempts + a clear Arabic notice.

    candidates: [(label, provider)]. Used by agent loop (tools/skills/
    tasks/team/remote all ride slot providers) and the API gateway, so
    one chain serves every surface with the same session/secrets."""

    def __init__(self, candidates):
        if not candidates:
            raise ProviderError("no provider candidates")
        self.candidates = list(candidates)
        self.cfg = self.candidates[0][1].cfg
        self.attempts = []
        self.notice = ""
        self.used_label = ""

    def chat(self, messages, tools=None) -> str:
        self.attempts, self.notice, self.used_label = [], "", ""
        errors = []
        for i, (label, provider) in enumerate(self.candidates):
            msgs = messages
            if is_free_provider(getattr(provider.cfg, "name", "")):
                msgs, trimmed = cap_free_messages(messages)
            else:
                trimmed = False
            try:
                answer = provider.chat(msgs, tools=tools)
                self.used_label = label
                self.attempts.append({"label": label, "ok": True,
                                      "trimmed": trimmed})
                if i > 0:
                    first = errors[0]
                    self.notice = (
                        f"⚠️ النموذج الأول ({self.candidates[0][0]}) "
                        f"{'انتهت حصته/مضغوط' if first['kind'] in ('quota', 'pressure') else 'فشل'}"
                        f" ({first['error'][:160]}) — بدّلت تلقائياً إلى "
                        f"{label} وأكملت دون كسر الجلسة. "
                        + SWITCH_OPTIONS_AR)
                elif trimmed:
                    self.notice = ("ℹ️ قُصّ السياق لحد النموذج المجاني "
                                   "(16 ألف حرف) مع حفظ الأحدث.")
                return answer
            except Exception as e:  # try next candidate
                kind = classify_failure(str(e))
                rec = {"label": label, "ok": False, "kind": kind,
                       "error": redact(str(e))[:300]}
                self.attempts.append(rec)
                errors.append(rec)
        kinds = {e["kind"] for e in errors}
        why = ("انتهت حصة النماذج المجانية/المضغوطة الآن"
               if kinds & {"quota", "pressure"} else "فشلت كل النماذج المتاحة")
        detail = "؛ ".join(f"{e['label']}: {e['error'][:140]}"
                           for e in errors)
        raise ProviderError(
            f"{why}. {SWITCH_OPTIONS_AR} التفاصيل: {detail}")

    def test_connection(self) -> dict:
        return self.candidates[0][1].test_connection()


class _UnavailableProvider(BaseProvider):
    """Path chosen but no model configured inside it yet: construction
    must not crash the dashboard/hot-swap; chat fails clearly."""

    def __init__(self, cfg, message):
        self.cfg = cfg
        self.message = message
        self.attempts = []
        self.notice = ""
        self.used_label = ""

    def chat(self, messages, tools=None) -> str:
        raise ProviderError(self.message)


def _label(cfg) -> str:
    if is_free_provider(cfg.name):
        return f"🆓 مجاني {cfg.model}"
    if cfg.name in ("ollama", "vllm", "lmstudio", "llamacpp"):
        return f"💻 محلي {cfg.name}/{cfg.model}"
    if cfg.name == "mock":
        return "تجريبي mock"
    return f"🔑 {cfg.name}/{cfg.model}"


def build_chain(config, primary_cfg, slot_configs=None):
    """Ordered unique candidates for one slot.

    Path rule (model_paths): when the user chose API-only or
    Local-only (LLM_PATH), candidates stay INSIDE that path — fast
    fallback never crosses to the other path. Unset keeps the legacy
    unified chain: primary, free aliases (if primary is free), other
    configured own-key/local slots, free last resort only if primary
    is free or user enabled LLM_FREE_FALLBACK=1."""
    from . import model_paths as mp
    from . import provider_settings as ps
    path = mp.current_path(config)
    seen, chain = set(), []

    def add(cfg):
        if path and cfg.name != "mock" \
                and mp.provider_path(cfg.name) != path:
            return  # no mixing: other path is never a fallback
        key = (cfg.name, cfg.base_url, cfg.model)
        if key in seen or cfg.name == "mock":
            return
        seen.add(key)
        try:
            chain.append((_label(cfg), make_provider(cfg, config)))
        except ProviderError:
            pass

    add(primary_cfg)
    if path == "api" and not is_free_provider(primary_cfg.name) \
            and not primary_cfg.api_key and primary_cfg.name != "mock":
        for m in FREE_CHAT_MODELS:
            add(free_config(m["model"], primary_cfg.temperature,
                            primary_cfg.max_tokens, primary_cfg.timeout))
    free_fallback = str(config.env.get("LLM_FREE_FALLBACK", "")).strip() \
        in ("1", "true", "yes")
    if is_free_provider(primary_cfg.name):
        for m in FREE_CHAT_MODELS:
            add(free_config(m["model"], primary_cfg.temperature,
                            primary_cfg.max_tokens, primary_cfg.timeout))
    slots = slot_configs or {}
    for slot in ("main", "subagent", "summarizer"):
        cfg = slots.get(slot) or ps.slot_config(config, slot)
        # Only genuinely usable alternatives: own key present, local
        # engine, or free. Never an own-key preset without its key.
        if cfg.name in mp.LOCAL_PROVIDERS or cfg.api_key \
                or is_free_provider(cfg.name):
            add(cfg)
    # Path set to API but slot still mock / own-key without key:
    # free keyless is the working default inside that path.
    if path == "api" and not chain:
        for m in FREE_CHAT_MODELS:
            add(free_config(m["model"], primary_cfg.temperature,
                            primary_cfg.max_tokens, primary_cfg.timeout))
    if free_fallback and not is_free_provider(primary_cfg.name):
        for m in FREE_CHAT_MODELS:
            add(free_config(m["model"], primary_cfg.temperature,
                            primary_cfg.max_tokens, primary_cfg.timeout))
    if path == "local":
        # Fast in-path fallback: other catalog models on the same
        # local runtime (honest: only answers if actually downloaded).
        for e in mp.LOCAL_CATALOG:
            if e["provider"] == primary_cfg.name:
                add(ProviderConfig(
                    name=e["provider"], model=e["model"],
                    base_url=primary_cfg.base_url or e["base_url"],
                    temperature=primary_cfg.temperature,
                    max_tokens=primary_cfg.max_tokens,
                    timeout=primary_cfg.timeout))
    if not chain:
        if path:
            return _UnavailableProvider(
                primary_cfg,
                f"مسارك الحالي «{mp.PATH_LABELS[path]}» ولا يوجد نموذج "
                f"مضبوط داخله بعد — اختر نموذجاً من نفس المسار بالمنتقي "
                f"أو غيّر المسار. {SWITCH_OPTIONS_AR}")
        # e.g. mock primary: keep exact old behaviour
        chain = [(_label(primary_cfg), make_provider(primary_cfg, config))]
    return FallbackProvider(chain)


def catalog(config=None) -> dict:
    """Unified picker data: free / own-key / local, one clear list."""
    from .providers import PRESETS
    own, local = [], []
    for name, p in PRESETS.items():
        if name in ("pollinations", "mock", "custom"):
            continue
        entry = {"id": name, "label": p["label"], "provider": name,
                 "model": p["model"], "base_url": p["base_url"],
                 "category": p.get("category", "own-key"),
                 "keyless": not p["api_key_env"]}
        (local if entry["category"] == "local" else own).append(entry)
    own.append({"id": "custom", "label": PRESETS["custom"]["label"],
                "provider": "custom", "model": "", "base_url": "",
                "category": "own-key", "keyless": False})
    from . import model_paths as mp
    return {
        # Clear path choice first: API-only vs Local-only, no mixing.
        "paths": mp.catalog(config),
        "free": FREE_CHAT_MODELS, "own_key": own, "local": local,
        "free_image": FREE_IMAGE_MODEL, "video_note": VIDEO_NOTE,
        "free_fallback_enabled": bool(config) and str(
            config.env.get("LLM_FREE_FALLBACK", "")).strip()
            in ("1", "true", "yes"),
        "switch_options": SWITCH_OPTIONS_AR,
    }
