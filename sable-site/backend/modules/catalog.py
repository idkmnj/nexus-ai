"""Comprehensive searchable model + tool catalog (lazy, paginated, no lag).

Sources (public catalogs only, no key needed to LIST, no invented names):
- OpenRouter  GET https://openrouter.ai/api/v1/models   (every text model)
- models.dev  GET https://models.dev/api.json           (per-provider lists)
  * native types we already wire: OpenAI, Anthropic, Google/Gemini, Groq
    (our verified list), DeepSeek, Mistral;
  * extra first-party / inference hosts (MD_EXTRA below) ONLY when the
    source itself gives an https OpenAI-compatible ``api`` base ending in
    ``/v1`` -- that is exactly the shape providers.chat() posts
    ``/chat/completions`` to, so selecting one really runs with the user's
    own key (saved as type=openai-compatible, name=<provider id>).
    Providers whose source entry has no api base (xAI, Cohere, Together,
    Cerebras, DeepInfra, Venice...) or a non-/v1 base our chat path would
    mangle (Z.AI /v4, Novita /openai, Sarvam /v2, Upstage /v1/solar) are
    deliberately NOT listed as separate providers; their models are still
    reachable through the OpenRouter entries above.
  * extra-host models are filtered to strong chat models: text output,
    not deprecated in the source, context >= 32k.
- Local: Ollama models actually installed + Colab 14B entry + Groq list.
- Tools: powertools + intelligence tools + skills catalog names.

Entries are provider+model pairs: the same underlying model can appear
under several providers (different key/price/latency) -- counts say so.
Listing never grants access: every cloud entry needs the user's own key,
entered by them in Providers; no key is requested, stored or returned here.

The full list is fetched server-side once, cached on disk (6h TTL,
versioned so an old smaller snapshot is never served after an upgrade)
and in memory with a precomputed lowercase search haystack per entry;
the UI only ever receives one page (default 40, max 60) per request, so
1000+ entries never hit the browser at once and search stays ~1ms.
Selecting a model saves it isolated per user (providers row + prefs
default). Company badges are drawn in our own code (color + glyph);
no copied logo files.
"""
import json, os, subprocess, threading, time, urllib.request
from pathlib import Path
from . import db, providers, powertools, prefs as prefs_mod
from .security import safe_urlopen

TTL = 6 * 3600
VERSION = 5  # v5: company picture (logo key) per model; none -> Sable avatar
_cache = {"at": 0, "data": None}
_build_lock = threading.Lock()
_refreshing = False
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
MODELSDEV_URL = "https://models.dev/api.json"
# models.dev provider id -> our native provider type
MD_PROVIDERS = {"openai": "openai", "anthropic": "anthropic", "google": "gemini",
                "groq": "groq", "deepseek": "deepseek", "mistral": "mistral"}
# Extra models.dev hosts wired via openai-compatible (see module docstring).
# id -> Arabic benefit shown to the user (why this provider is useful).
MD_EXTRA = {
 "alibaba": "نماذج Qwen الرسمية من Alibaba بمفتاح واحد",
 "fireworks-ai": "استضافة سريعة لنماذج مفتوحة قوية (Kimi/GLM/Qwen)",
 "moonshotai": "نماذج Kimi الرسمية، سياق طويل وكود قوي",
 "nvidia": "نماذج مفتوحة على بنية NVIDIA، بعضها مجاني بالمصدر",
 "huggingface": "أكبر تشكيلة نماذج مفتوحة بمفتاح Hugging Face واحد",
 "sambanova": "استدلال سريع جداً لنماذج كبيرة مفتوحة",
 "siliconflow": "نماذج مفتوحة كثيرة بأسعار منخفضة عادة",
 "ollama-cloud": "نماذج Ollama السحابية الكبيرة بدون جهاز قوي",
 "meta": "نماذج Muse Spark الرسمية من Meta",
 "stepfun-ai": "نماذج StepFun الرسمية متعددة الوسائط",
 "xiaomi": "نماذج MiMo الرسمية من Xiaomi، سياق مليون",
 "arcee": "نماذج Trinity المفتوحة من Arcee",
 "inception": "نماذج Mercury فائقة السرعة (diffusion)",
 "baseten": "استضافة نماذج مفتوحة بأداء إنتاجي",
 "chutes": "نماذج مفتوحة كبيرة بأسعار منخفضة",
 "nebius": "Token Factory: نماذج مفتوحة ببنية سحابية قوية",
 "ovhcloud": "AI Endpoints أوروبية لنماذج مفتوحة",
 "scaleway": "نماذج مفتوحة على سحابة أوروبية",
 "crusoe": "استدلال نماذج مفتوحة بطاقة نظيفة",
 "friendli": "استدلال سريع منخفض التأخير لنماذج مفتوحة",
 "morph": "نماذج متخصصة بالكود وتحرير الملفات",
 "poolside": "نماذج متخصصة بهندسة البرمجيات",
 "digitalocean": "تشكيلة واسعة من النماذج بمفتاح DigitalOcean",
 "nearai": "نماذج مفتوحة بخصوصية وحوسبة سرية",
 "gmicloud": "استضافة GPU لنماذج مفتوحة قوية",
 "wandb": "CoreWeave: نماذج مفتوحة بأداء عالٍ",
 "tinfoil": "استدلال خاص بمحميات سرية (confidential)",
 "synthetic": "نماذج مفتوحة بخصوصية وبدون تسجيل محادثات",
 "poe": "نماذج كثيرة عبر اشتراك/مفتاح Poe واحد",
 "hyper": "بوابة Charm لنماذج قوية مفتوحة ومغلقة",
 "modal": "نماذج مفتوحة كبيرة على بنية Modal",
 "vultr": "استدلال نماذج مفتوحة على سحابة Vultr",
 "io-net": "نماذج مفتوحة على شبكة GPU لامركزية",
 "phala": "نماذج مفتوحة بحوسبة سرية وخصوصية",
 "perplexity-agent": "نماذج Perplexity الرسمية (Sonar) للبحث والإجابة بالمصادر",
 "nova": "نماذج Amazon Nova الرسمية مباشرة",
 "oci": "نماذج قوية على Oracle Cloud (Grok/Llama/GPT-OSS)",
 "huawei-maas": "نماذج على Huawei Cloud MaaS (DeepSeek/GLM/Pangu)",
 "modelscope": "نماذج Qwen وGLM عبر ModelScope من Alibaba",
 "modular": "نماذج مفتوحة على بنية Modular السريعة",
 "tenstorrent": "نماذج مفتوحة على عتاد Tenstorrent",
 "hetzner": "استدلال أوروبي على Hetzner",
 "sakana": "نماذج Sakana اليابانية (Fugu)",
 "reflection": "نموذج Beam المفتوح من Reflection",
 "tencent-tokenhub": "نماذج Tencent TokenHub (Hunyuan وشركاء)",
 "moonshotai-cn": "نماذج Kimi الرسمية عبر الصين، سياق طويل",
 "siliconflow-cn": "نماذج مفتوحة كثيرة عبر SiliconFlow الصين",
 "stepfun": "نماذج StepFun الرسمية عبر الصين",
}
BENEFIT = {
 "openrouter": "مفتاح واحد يفتح مئات النماذج من كل الشركات، وبعضها مجاني",
 "openai": "نماذج GPT الرسمية مباشرة من OpenAI",
 "anthropic": "نماذج Claude الرسمية، قوية بالكود والتحليل الطويل",
 "gemini": "نماذج Gemini الرسمية، سياق ضخم ووسائط متعددة",
 "groq": "أسرع استدلال عملياً، وبعض النماذج صوت/أمان",
 "deepseek": "نماذج DeepSeek الرسمية، قوية ورخيصة بالكود والرياضيات",
 "mistral": "نماذج Mistral الأوروبية الرسمية",
 "ollama": "محلي على جهازك: مجاني وخاص، بدون مفتاح ولا إنترنت",
 "colab": "Qwen3 14B على GPU مجاني بجلسة Colab الخاصة بك",
 **MD_EXTRA,
}
COMPANY = {  # company key -> (display, glyph, gradient) drawn in our code
 "openai": ("OpenAI", "◎", "linear-gradient(135deg,#10a37f,#0b6e57)"),
 "anthropic": ("Anthropic", "A", "linear-gradient(135deg,#d97757,#b3543a)"),
 "google": ("Google", "✦", "linear-gradient(135deg,#4796e3,#9177c7 55%,#d96570)"),
 "gemini": ("Google", "✦", "linear-gradient(135deg,#4796e3,#9177c7 55%,#d96570)"),
 "groq": ("Groq", "⚡", "linear-gradient(135deg,#f55036,#b83a1f)"),
 "deepseek": ("DeepSeek", "D", "linear-gradient(135deg,#4d6bfe,#2f4bd7)"),
 "mistral": ("Mistral AI", "M", "linear-gradient(135deg,#ff7000,#e63900)"),
 "mistralai": ("Mistral AI", "M", "linear-gradient(135deg,#ff7000,#e63900)"),
 "openrouter": ("OpenRouter", "◈", "linear-gradient(135deg,#6467f2,#3b3fd1)"),
 "ollama": ("Ollama", "O", "linear-gradient(135deg,#3a3f4a,#14161b)"),
 "ollama-cloud": ("Ollama Cloud", "O", "linear-gradient(135deg,#3a3f4a,#14161b)"),
 "colab": ("Google Colab", "▷", "linear-gradient(135deg,#f9ab00,#e8710a)"),
 "meta": ("Meta", "∞", "linear-gradient(135deg,#0082fb,#0064d1)"),
 "meta-llama": ("Meta", "∞", "linear-gradient(135deg,#0082fb,#0064d1)"),
 "qwen": ("Qwen", "Q", "linear-gradient(135deg,#6c3ce9,#4a1fb8)"),
 "alibaba": ("Alibaba", "Q", "linear-gradient(135deg,#ff6a00,#c2410c)"),
 "x-ai": ("xAI", "𝕏", "linear-gradient(135deg,#3a3a3a,#000)"),
 "microsoft": ("Microsoft", "⊞", "linear-gradient(135deg,#00adef,#0078d4)"),
 "nvidia": ("NVIDIA", "◉", "linear-gradient(135deg,#76b900,#4a7a00)"),
 "amazon": ("Amazon", "a", "linear-gradient(135deg,#ff9900,#e47911)"),
 "cohere": ("Cohere", "C", "linear-gradient(135deg,#ff7759,#d94f30)"),
 "perplexity": ("Perplexity", "✳", "linear-gradient(135deg,#20808d,#13343b)"),
 "moonshotai": ("Moonshot AI", "☾", "linear-gradient(135deg,#1a1a2e,#16213e)"),
 "z-ai": ("Z.ai", "Z", "linear-gradient(135deg,#3859ff,#1e2fb8)"),
 "minimax": ("MiniMax", "M", "linear-gradient(135deg,#e63b2e,#a81f14)"),
 "minimaxai": ("MiniMax", "M", "linear-gradient(135deg,#e63b2e,#a81f14)"),
 "huggingface": ("Hugging Face", "H", "linear-gradient(135deg,#ffcc4d,#e8930c)"),
 "fireworks-ai": ("Fireworks AI", "✸", "linear-gradient(135deg,#7c3aed,#4c1d95)"),
 "sambanova": ("SambaNova", "S", "linear-gradient(135deg,#e31837,#8f0f22)"),
 "siliconflow": ("SiliconFlow", "Si", "linear-gradient(135deg,#0ea5e9,#075985)"),
 "stepfun-ai": ("StepFun", "S", "linear-gradient(135deg,#2563eb,#1e3a8a)"),
 "xiaomi": ("Xiaomi", "Mi", "linear-gradient(135deg,#ff6900,#cc4a00)"),
 "arcee": ("Arcee AI", "A", "linear-gradient(135deg,#06b6d4,#155e75)"),
 "inception": ("Inception", "◐", "linear-gradient(135deg,#a855f7,#581c87)"),
 "baseten": ("Baseten", "B", "linear-gradient(135deg,#22c55e,#14532d)"),
 "chutes": ("Chutes", "C", "linear-gradient(135deg,#f43f5e,#881337)"),
 "nebius": ("Nebius", "N", "linear-gradient(135deg,#84cc16,#365314)"),
 "ovhcloud": ("OVHcloud", "O", "linear-gradient(135deg,#000e9c,#001b6e)"),
 "scaleway": ("Scaleway", "S", "linear-gradient(135deg,#4f0599,#2a0360)"),
 "crusoe": ("Crusoe", "C", "linear-gradient(135deg,#10b981,#064e3b)"),
 "friendli": ("FriendliAI", "F", "linear-gradient(135deg,#ec4899,#831843)"),
 "morph": ("Morph", "M", "linear-gradient(135deg,#6366f1,#312e81)"),
 "poolside": ("Poolside", "P", "linear-gradient(135deg,#0891b2,#164e63)"),
 "digitalocean": ("DigitalOcean", "◍", "linear-gradient(135deg,#0080ff,#0048b3)"),
 "nearai": ("NEAR AI", "N", "linear-gradient(135deg,#00ec97,#047857)"),
 "gmicloud": ("GMI Cloud", "G", "linear-gradient(135deg,#f97316,#7c2d12)"),
 "wandb": ("CoreWeave", "W", "linear-gradient(135deg,#eab308,#713f12)"),
 "tinfoil": ("Tinfoil", "T", "linear-gradient(135deg,#94a3b8,#334155)"),
 "synthetic": ("Synthetic", "S", "linear-gradient(135deg,#14b8a6,#134e4a)"),
 "poe": ("Poe", "P", "linear-gradient(135deg,#5d5fef,#2e2ea6)"),
 "hyper": ("Charm Hyper", "H", "linear-gradient(135deg,#db2777,#500724)"),
 "modal": ("Modal", "M", "linear-gradient(135deg,#7fee64,#166534)"),
 "vultr": ("Vultr", "V", "linear-gradient(135deg,#007bfc,#003a75)"),
 "io-net": ("IO.NET", "io", "linear-gradient(135deg,#00d4ff,#075985)"),
 "phala": ("Phala", "P", "linear-gradient(135deg,#d6ff4b,#3f6212)"),
 "sable": ("Sable", "◆", "linear-gradient(135deg,#f5b301,#b8860b)"),
 "perplexity-agent": ("Perplexity", "✳", "linear-gradient(135deg,#20808d,#13343b)"),
 "nova": ("Amazon Nova", "a", "linear-gradient(135deg,#ff9900,#e47911)"),
 "oci": ("Oracle Cloud", "O", "linear-gradient(135deg,#c74634,#7a1f14)"),
 "huawei-maas": ("Huawei Cloud", "H", "linear-gradient(135deg,#cf0a2c,#7a061a)"),
 "modelscope": ("ModelScope", "MS", "linear-gradient(135deg,#624aff,#3b1fd1)"),
 "modular": ("Modular", "M", "linear-gradient(135deg,#0ea5e9,#075985)"),
 "tenstorrent": ("Tenstorrent", "T", "linear-gradient(135deg,#7c3aed,#3b1470)"),
 "hetzner": ("Hetzner", "H", "linear-gradient(135deg,#d50c2d,#7a061a)"),
 "sakana": ("Sakana AI", "S", "linear-gradient(135deg,#f59e0b,#92400e)"),
 "reflection": ("Reflection", "R", "linear-gradient(135deg,#334155,#0f172a)"),
 "tencent-tokenhub": ("Tencent", "T", "linear-gradient(135deg,#0052d9,#002a73)"),
 "moonshotai-cn": ("Moonshot AI", "☾", "linear-gradient(135deg,#1a1a2e,#16213e)"),
 "siliconflow-cn": ("SiliconFlow", "Si", "linear-gradient(135deg,#0ea5e9,#075985)"),
 "stepfun": ("StepFun", "S", "linear-gradient(135deg,#2563eb,#1e3a8a)"),
}
_PALETTE = ["linear-gradient(135deg,#5b6472,#2c313a)",
            "linear-gradient(135deg,#0ea5e9,#1e3a8a)",
            "linear-gradient(135deg,#a855f7,#4c1d95)",
            "linear-gradient(135deg,#f43f5e,#881337)",
            "linear-gradient(135deg,#10b981,#064e3b)",
            "linear-gradient(135deg,#f59e0b,#92400e)"]

def _badge(company_key, display=None):
    """Company picture fields: known companies get a logo key the UI draws
    as an original SVG picture in our code; unknown companies get
    logo=None and the UI shows our Sable avatar instead."""
    if company_key in COMPANY:
        name, glyph, bg = COMPANY[company_key]
        return {"company": display or name, "glyph": glyph, "bg": bg,
                "company_key": company_key, "logo": company_key}
    name = display or company_key.replace("-", " ").title()
    return {"company": name, "glyph": (name[:1] or "?").upper(),
            "bg": _PALETTE[sum(company_key.encode()) % len(_PALETTE)],
            "company_key": company_key, "logo": None}

def _score(m):
    """Browse order: strong first (reasoning/tools/context), deprecated last."""
    s = (2.0 if m.get("reasoning") else 0) + (2.0 if m.get("tool_call") else 0)
    s += min(m.get("context") or 0, 1_000_000) / 500_000
    if m.get("free"):
        s += 0.5
    if m.get("status") == "deprecated":
        s -= 3.0
    return round(s, 3)

def _fetch(url, timeout=30):
    last = None
    for _ in range(3):  # public catalogs occasionally truncate a chunked reply
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "sable-catalog/1.0", "Accept": "application/json",
                "Accept-Encoding": "identity", "Connection": "close"})
            with safe_urlopen(req, timeout=timeout, block_private=True) as r:
                raw = r.read(32 * 1024 * 1024 + 1)
                if len(raw) > 32 * 1024 * 1024:
                    raise ValueError("catalog response too large (32MB cap)")
                return json.loads(raw.decode())
        except Exception as e:
            last = e
    # Some proxies truncate chunked urllib replies; curl handles them.
    # URL is one of our two fixed public catalog endpoints, never user input.
    if url in (OPENROUTER_URL, MODELSDEV_URL):
        out = subprocess.run(["curl", "-s", "--fail", "--max-time", "40",
                              "--max-filesize", str(32 * 1024 * 1024), url],
                             capture_output=True, timeout=50)
        if out.returncode == 0 and out.stdout:
            return json.loads(out.stdout.decode())
    raise last

def _cache_path():
    base = Path(os.environ.get("SABLE_DATA_DIR",
                Path(__file__).resolve().parent.parent / "data"))
    return base / "catalog_cache.json"

def _md_entry(ptype, md_id, display, mid, m, base_url=None):
    m = m or {}
    cost = m.get("cost") or {}
    entry = {"provider": ptype, "model": mid,
             "name": m.get("name") or mid, "kind": "model",
             "context": (m.get("limit") or {}).get("context"),
             "reasoning": bool(m.get("reasoning")),
             "tool_call": bool(m.get("tool_call")),
             "status": m.get("status"),
             "free": cost.get("input") == 0 and cost.get("output") == 0,
             # Published price per 1M tokens where the source gives it;
             # absent stays absent (unknown), never invented as zero.
             **({"price_in": cost["input"], "price_out": cost["output"]}
                if isinstance(cost.get("input"), (int, float))
                and isinstance(cost.get("output"), (int, float)) else {}),
             "key_required": True, "source": "models.dev",
             **_badge(md_id, display)}
    if base_url:
        entry["base_url"] = base_url
        entry["via"] = "openai-compatible"
    entry["score"] = _score(entry)
    return entry

def _build():
    models, sources = [], {}
    # --- OpenRouter: every text model in the public catalog ---
    try:
        data = _fetch(OPENROUTER_URL).get("data", [])
        for m in data:
            mid = m.get("id") or ""
            if not mid:
                continue
            out_mods = (m.get("architecture") or {}).get("output_modalities") or []
            if out_mods and "text" not in out_mods:
                continue
            author = (mid.split("/")[0] if "/" in mid else "openrouter").lstrip("~")
            pricing = m.get("pricing") or {}
            free = mid.endswith(":free") or (str(pricing.get("prompt")) == "0"
                                             and str(pricing.get("completion")) == "0")
            params = m.get("supported_parameters") or []
            entry = {"provider": "openrouter", "model": mid,
                     "name": m.get("name") or mid, "kind": "model",
                     "context": m.get("context_length"),
                     "reasoning": "reasoning" in params,
                     "tool_call": "tools" in params,
                     "free": bool(free), "key_required": True,
                     "source": "openrouter", **_badge(author)}
            try:  # OpenRouter prices are per token; store per 1M
                entry["price_in"] = round(float(pricing["prompt"]) * 1e6, 4)
                entry["price_out"] = round(float(pricing["completion"]) * 1e6, 4)
            except (KeyError, TypeError, ValueError):
                pass
            entry["score"] = _score(entry)
            models.append(entry)
        sources["openrouter"] = sum(1 for m in models if m["provider"] == "openrouter")
    except Exception as e:
        sources["openrouter_error"] = str(e)[:160]
    # --- models.dev: native providers + extra OpenAI-compatible hosts ---
    try:
        md = _fetch(MODELSDEV_URL)
        for md_id, ptype in MD_PROVIDERS.items():
            prov = md.get(md_id) or {}
            count = 0
            for mid, m in (prov.get("models") or {}).items():
                if ptype == "groq":
                    continue  # our verified Groq list below is authoritative
                if "text" not in ((m or {}).get("modalities") or {}).get("output", ["text"]):
                    continue  # chat catalog: no image/audio-only entries
                models.append(_md_entry(ptype, md_id, prov.get("name"), mid, m))
                count += 1
            sources[ptype] = count
        for md_id in MD_EXTRA:
            prov = md.get(md_id) or {}
            api = str(prov.get("api") or "").rstrip("/")
            # Only wire what providers.chat() can really call: an https
            # OpenAI-compatible base ending /v1, taken from the source
            # itself -- never invented, never user-supplied here.
            if not (api.startswith("https://") and api.endswith("/v1")
                    and "${" not in api):
                sources[md_id + "_skipped"] = "no usable https /v1 api in source"
                continue
            count = 0
            for mid, m in (prov.get("models") or {}).items():
                m = m or {}
                if "text" not in (m.get("modalities") or {}).get("output", []):
                    continue
                if m.get("status") == "deprecated":
                    continue
                if ((m.get("limit") or {}).get("context") or 0) < 32768:
                    continue  # strong models only from the extra hosts
                models.append(_md_entry(md_id, md_id, prov.get("name"),
                                        mid, m, base_url=api))
                count += 1
            sources[md_id] = count
    except Exception as e:
        sources["modelsdev_error"] = str(e)[:160]
    # --- Groq verified list + local engines ---
    for m in providers.GROQ_MODELS:
        entry = {"provider": "groq", "model": m["id"], "name": m["name"],
                 "kind": "model", "category": m["category"],
                 "status": m["status"], "free": False, "key_required": True,
                 "source": "groq-docs", **_badge("groq")}
        entry["score"] = _score(entry)
        models.append(entry)
    sources["groq"] = len(providers.GROQ_MODELS)
    for mid in (providers.ollama_models() or [providers.OLLAMA_CODER, providers.OLLAMA_LIGHT]):
        entry = {"provider": "ollama", "model": mid, "name": mid, "kind": "model",
                 "free": True, "key_required": False, "status": "local",
                 "source": "ollama-local", **_badge("ollama")}
        entry["score"] = _score(entry)
        models.append(entry)
    entry = {"provider": "colab", "model": "qwen3:14b", "name": "Qwen3 14B (Colab)",
             "kind": "model", "free": True, "key_required": True,
             "status": "session", "source": "sable", **_badge("colab")}
    entry["score"] = _score(entry)
    models.append(entry)
    # Dedup provider+model, strongest first for browsing.
    seen, unique = set(), []
    for m in models:
        key = (m["provider"], m["model"])
        if key not in seen:
            seen.add(key)
            unique.append(m)
    unique.sort(key=lambda m: (-(m.get("score") or 0), m["name"].lower()))
    # --- Tools: everything we actually have ---
    tools = []
    for name, (desc, _fn) in sorted(powertools.TOOLS.items()):
        tools.append({"provider": "sable", "model": "power:" + name, "name": name,
                      "kind": "tool", "description": desc, "free": True,
                      "key_required": False, **_badge("sable")})
    for name, desc in [("ruff-code-review", "مراجعة كود Python وأمان"),
                       ("hypothesis-property-testing", "اختبار خصائص وحالات طرفية"),
                       ("trafilatura-research-extraction", "استخراج نص مقالات نظيف"),
                       ("sqlite-vec-memory", "استرجاع ذاكرة محلي"),
                       ("find-skills", "اختيار المهارة المناسبة حسب الطلب"),
                       ("gstack", "أدوار فريق هندسي: مراجعة وQA وشحن"),
                       ("rea-reverse-engineering", "تحليل بنية التطبيقات المشروع"),
                       ("playwright-browser", "متصفح حقيقي: نقر وفحص ولقطات"),
                       ("hyperframes-video", "فيديو من HTML/CSS فريم بفريم")]:
        tools.append({"provider": "sable", "model": name, "name": name, "kind": "tool",
                      "description": desc, "free": True, "key_required": False,
                      **_badge("sable")})
    sources["tools"] = len(tools)
    return {"version": VERSION, "built_at": int(time.time()),
            "sources": sources, "models": unique, "tools": tools}

def _norm(text):
    return "".join(ch if ch.isalnum() else " " for ch in str(text).lower())

def _index(data):
    """In-memory only: search haystacks + per-provider counts/meta."""
    counts = {}
    for i in data["models"] + data["tools"]:
        raw = (i["name"] + " " + i["model"] + " " + i["company"] + " "
               + i["provider"] + " " + str(i.get("description") or ""))
        # Normalized haystack: "qwen coder" / "llama 70b" match ids like
        # qwen3-coder-30b / llama-3.3-70b (separators become spaces).
        i["_q"] = _norm(raw) + " " + raw.lower()
    for i in data["models"]:
        counts[i["provider"]] = counts.get(i["provider"], 0) + 1
    meta = []
    for prov, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        sample = next(i for i in data["models"] if i["provider"] == prov)
        meta.append({"provider": prov, "count": count,
                     "company": sample["company"], "glyph": sample["glyph"],
                     "bg": sample["bg"], "benefit": BENEFIT.get(prov, ""),
                     "key_required": sample.get("key_required", True),
                     "base_url": sample.get("base_url")
                     or (providers.CATALOG.get(prov) or {}).get("base_url", "")})
    data["_counts"], data["_providers"] = counts, meta
    data["_strong"] = sum(1 for i in data["models"] if i.get("reasoning")
                          and i.get("tool_call")
                          and (i.get("context") or 0) >= 131072
                          and i.get("status") != "deprecated")
    return data

def catalog(force=False):
    now = time.time()
    if not force and _cache["data"] and now - _cache["at"] < TTL:
        return _cache["data"]
    if not force and _cache["data"]:
        # Stale-while-revalidate: serve the snapshot instantly, refresh in
        # the background once — a catalog poll never eats a 30s fetch.
        global _refreshing
        with _build_lock:
            if not _refreshing:
                _refreshing = True
                threading.Thread(target=_refresh_bg, daemon=True,
                                 name="sable-catalog-refresh").start()
        return _cache["data"]
    with _build_lock:
        return _catalog_locked(force)

def _refresh_bg():
    global _refreshing
    try:
        with _build_lock:
            _catalog_locked(True)
    except Exception:
        pass
    finally:
        _refreshing = False

def _catalog_locked(force=False):
    now = time.time()
    if not force and _cache["data"] and now - _cache["at"] < TTL:
        return _cache["data"]
    path = _cache_path()
    stale = None
    if path.is_file():
        try:
            stale = json.loads(path.read_text())
        except Exception:
            stale = None
    if (not force and stale and stale.get("version", 0) >= VERSION
            and now - path.stat().st_mtime < TTL):
        data = _index(stale)
        _cache.update(at=now, data=data)
        return data
    try:
        data = _build()
        if len(data["models"]) < 50 and stale:  # offline: keep stale snapshot
            data = stale
        else:
            clean = {k: v for k, v in data.items() if not k.startswith("_")}
            for section in ("models", "tools"):
                clean[section] = [{k: v for k, v in i.items()
                                   if not k.startswith("_")}
                                  for i in data[section]]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(clean, ensure_ascii=False))
    except Exception:
        if stale:
            data = stale
        else:
            raise
    data = _index(data)
    _cache.update(at=now, data=data)
    return data

def cached_models():
    """Model entries from memory/disk cache ONLY -- never fetches. The
    agent router uses this so planning a task cannot eat a 30s catalog
    download; empty list means 'no snapshot yet', reported honestly."""
    if _cache["data"]:
        return list(_cache["data"].get("models") or [])
    path = _cache_path()
    if path.is_file():
        try:
            return list(json.loads(path.read_text()).get("models") or [])
        except Exception:
            return []
    return []

def search(user, qs):
    """One lazy page. q, provider, kind=models|tools|all, page, per_page<=60,
    plus optional filters: free=1, reasoning=1, tool_call=1, min_context=N."""
    data = catalog()
    kind = (qs.get("kind") or "models").lower()
    items = (data["models"] if kind == "models" else
             data["tools"] if kind == "tools" else data["models"] + data["tools"])
    q = (qs.get("q") or "").strip().lower()
    tokens = _norm(q).split()
    prov = (qs.get("provider") or "").strip().lower()
    if prov:
        items = [i for i in items if i["provider"] == prov]
    if tokens:  # every word must match: fast AND over precomputed haystack
        items = [i for i in items
                 if all(t in i.get("_q", "") for t in tokens)]
    if str(qs.get("free") or "") in ("1", "true"):
        items = [i for i in items if i.get("free")]
    if str(qs.get("reasoning") or "") in ("1", "true"):
        items = [i for i in items if i.get("reasoning")]
    if str(qs.get("tool_call") or "") in ("1", "true"):
        items = [i for i in items if i.get("tool_call")]
    try:
        min_ctx = int(qs.get("min_context") or 0)
    except (TypeError, ValueError):
        min_ctx = 0
    if min_ctx:
        items = [i for i in items if (i.get("context") or 0) >= min_ctx]
    try:
        per = max(1, min(60, int(qs.get("per_page") or 40)))
    except (TypeError, ValueError):
        per = 40
    try:
        page = max(1, int(qs.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    total = len(items)
    try:
        sel_prefs = prefs_mod.get(user) if user else {}
    except Exception:
        sel_prefs = {}  # catalog browsing never breaks on prefs storage
    selected = {"provider": sel_prefs.get("default_provider") or "",
                "model": sel_prefs.get("default_model") or ""}
    chunk = []
    for i in items[(page - 1) * per: page * per]:
        row = {k: v for k, v in i.items() if not k.startswith("_")}
        # Answer avatar + thinking mark, drawn by the UI from these fields
        # (our glyph/gradient, no copied logo files).
        row["avatar"] = {"company": i["company"], "glyph": i["glyph"],
                         "bg": i["bg"], "logo": i.get("logo"),
                         "company_key": i.get("company_key")}
        row["thinking"] = {"supported": bool(i.get("reasoning")),
                           "label_ar": "يفكّر" if i.get("reasoning") else "",
                           "label_en": "Thinks" if i.get("reasoning") else ""}
        row["benefit"] = BENEFIT.get(i["provider"], "")
        row["selected"] = bool(selected["provider"] == i["provider"]
                               and selected["model"] == i["model"])
        chunk.append(row)
    strong = data.get("_strong", 0)
    return {"items": chunk, "total": total, "page": page, "per_page": per,
            "pages": (total + per - 1) // per, "counts": data["_counts"],
            "providers": data["_providers"], "selected": selected,
            "tools_total": len(data["tools"]), "models_total": len(data["models"]),
            "strong_total": strong,
            "sources": data["sources"], "built_at": data["built_at"]}

def select(user, body):
    """Save chosen model isolated per user; runs with the user's own key.

    Native provider types save as before. Extra catalog hosts save as
    type=openai-compatible with name=<provider id> and the base_url taken
    from the public source entry itself (never from the request), so an
    arbitrary URL cannot be injected through catalog selection; the SSRF
    guard in providers.save still applies. No key is accepted or stored
    here -- the user enters theirs in Providers."""
    if user.startswith("g_"):
        raise PermissionError("guest_limited: sign in to save a model/API choice")
    ptype = str(body.get("provider") or "").lower()
    model = str(body.get("model") or "").strip()[:200]
    if not ptype or not model:
        raise ValueError("provider and model are required")
    if ptype == "colab":
        # Same chat setup card as every provider: asks URL+token in secure
        # fields, session-only sealed. No dead end, no key in chat text.
        return providers.select_provider(user, {"type": "colab", "model": model})
    if ptype in providers.CATALOG:
        saved = providers.save(user, {"type": ptype, "name": ptype, "model": model})
    else:
        entry = next((i for i in catalog()["models"]
                      if i["provider"] == ptype and i["model"] == model
                      and i.get("base_url")), None)
        if entry is None:
            raise ValueError(f"unknown catalog provider/model: {ptype}:{model}")
        saved = providers.save(user, {"type": "openai-compatible",
                                      "name": ptype, "model": model,
                                      "base_url": entry["base_url"]})
    prefs_mod.save(user, {"approved": True,
                          "prefs": {"default_provider": ptype, "default_model": model}})
    db.audit(user, "catalog.select", f"{ptype}:{model}")
    entry = next((i for i in catalog()["models"]
                  if i["provider"] == ptype and i["model"] == model), None)
    has_key = bool(saved.get("has_key"))
    key_required = bool(entry.get("key_required", True)) if entry else ptype != "ollama"
    chat_ready = has_key or not key_required
    needs = [] if chat_ready else [providers.key_field()]
    company = entry["company"] if entry else ptype
    return {"selected": {"provider": ptype, "model": model},
            "provider": ptype, "name": ptype, "display_name": company,
            "model": model, "has_key": has_key, "needs": needs,
            "activated": chat_ready, "chat_ready": chat_ready,
            "avatar": {"company": company,
                       "glyph": entry["glyph"] if entry else "?",
                       "bg": entry["bg"] if entry else "",
                       "logo": entry.get("logo") if entry else None,
                       "company_key": entry.get("company_key") if entry else None},
            "thinking": {"supported": bool(entry and entry.get("reasoning")),
                         "label_ar": "يفكّر" if entry and entry.get("reasoning") else "",
                         "label_en": "Thinks" if entry and entry.get("reasoning") else ""},
            "benefit": BENEFIT.get(ptype, ""),
            "message_ar": (f"اخترت {company} · {model}. مفعّل ويرد بالشات هسه."
                           if chat_ready else
                           f"اخترت {company} · {model}. حط مفتاحك بالحقل الآمن "
                           "حتى ينحفظ مشفراً ويتفعّل ويرد بالشات."),
            "message_en": (f"You picked {company} · {model}. Active and answering in chat now."
                           if chat_ready else
                           f"You picked {company} · {model}. Enter your key in the secure "
                           "field to store it encrypted, activate it, and chat."),
            "note": "انحفظ اختيارك معزولاً. يشتغل بمفتاحك أنت، محفوظ مشفراً."}


def entry_for(provider, model):
    """Catalog entry for provider+model from the cached snapshot (fetches
    only if no snapshot exists yet). None = not a real catalog entry, so
    invented provider/model pairs are rejected, never wired."""
    for i in catalog()["models"]:
        if i["provider"] == provider and i["model"] == model:
            return {k: v for k, v in i.items() if not k.startswith("_")}
    return None
