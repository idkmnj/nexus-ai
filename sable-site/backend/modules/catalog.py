"""Comprehensive searchable model + tool catalog (lazy, paginated, no lag).

Sources (public catalogs, no key needed to list):
- OpenRouter  GET https://openrouter.ai/api/v1/models            (all text models)
- models.dev  GET https://models.dev/api.json                    (per-provider lists:
  OpenAI, Anthropic, Google/Gemini, Groq, DeepSeek, Mistral, ...)
- Local: Ollama models actually installed + Colab 14B entry + our Groq list.
- Tools: powertools (17) + intelligence tools + skills catalog names.

The full list is fetched server-side once, cached on disk (6h TTL) and in
memory; the UI only ever receives one page (default 40) per request, so
~1000+ entries never hit the browser at once. Selecting a model saves it
isolated per user (providers row + prefs default) and it runs with the
user's own key; listing never grants access by itself.

Company badges are drawn in our own code (color + glyph per company);
no copied logo files.
"""
import json, os, subprocess, time, urllib.request
from pathlib import Path
from . import db, providers, powertools, prefs as prefs_mod

TTL = 6 * 3600
_cache = {"at": 0, "data": None}
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
MODELSDEV_URL = "https://models.dev/api.json"
# models.dev provider id -> our provider type
MD_PROVIDERS = {"openai": "openai", "anthropic": "anthropic", "google": "gemini",
                "groq": "groq", "deepseek": "deepseek", "mistral": "mistral"}
COMPANY = {  # company key -> (display, glyph, gradient) drawn in our code
 "openai": ("OpenAI", "◎", "linear-gradient(135deg,#10a37f,#0b6e57)"),
 "anthropic": ("Anthropic", "A", "linear-gradient(135deg,#d97757,#b3543a)"),
 "google": ("Google", "✦", "linear-gradient(135deg,#4796e3,#9177c7 55%,#d96570)"),
 "gemini": ("Google", "✦", "linear-gradient(135deg,#4796e3,#9177c7 55%,#d96570)"),
 "groq": ("Groq", "⚡", "linear-gradient(135deg,#f55036,#b83a1f)"),
 "deepseek": ("DeepSeek", "🐋", "linear-gradient(135deg,#4d6bfe,#2f4bd7)"),
 "mistral": ("Mistral AI", "M", "linear-gradient(135deg,#ff7000,#e63900)"),
 "mistralai": ("Mistral AI", "M", "linear-gradient(135deg,#ff7000,#e63900)"),
 "openrouter": ("OpenRouter", "◈", "linear-gradient(135deg,#6467f2,#3b3fd1)"),
 "ollama": ("Ollama", "🦙", "linear-gradient(135deg,#3a3f4a,#14161b)"),
 "colab": ("Google Colab", "▷", "linear-gradient(135deg,#f9ab00,#e8710a)"),
 "meta": ("Meta", "∞", "linear-gradient(135deg,#0082fb,#0064d1)"),
 "meta-llama": ("Meta", "∞", "linear-gradient(135deg,#0082fb,#0064d1)"),
 "qwen": ("Qwen", "Q", "linear-gradient(135deg,#6c3ce9,#4a1fb8)"),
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
 "sable": ("Sable", "◆", "linear-gradient(135deg,#f5b301,#b8860b)"),
}

def _badge(company_key):
    name, glyph, bg = COMPANY.get(company_key, (company_key.replace("-", " ").title(),
                                  (company_key[:1] or "?").upper(),
                                  "linear-gradient(135deg,#5b6472,#2c313a)"))
    return {"company": name, "glyph": glyph, "bg": bg}

def _fetch(url, timeout=30):
    last = None
    for _ in range(3):  # public catalogs occasionally truncate a chunked reply
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "sable-catalog/1.0", "Accept": "application/json",
                "Accept-Encoding": "identity", "Connection": "close"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            last = e
    # Some proxies truncate chunked urllib replies; curl handles them.
    # URL is one of our two fixed public catalog endpoints, never user input.
    if url in (OPENROUTER_URL, MODELSDEV_URL):
        out = subprocess.run(["curl", "-s", "--fail", "--max-time", "40", url],
                             capture_output=True, timeout=50)
        if out.returncode == 0 and out.stdout:
            return json.loads(out.stdout.decode())
    raise last

def _cache_path():
    base = Path(os.environ.get("SABLE_DATA_DIR",
                Path(__file__).resolve().parent.parent / "data"))
    return base / "catalog_cache.json"

def _build():
    models, sources = [], {}
    # --- OpenRouter: every text model in the public catalog ---
    try:
        data = _fetch(OPENROUTER_URL).get("data", [])
        for m in data:
            mid = m.get("id") or ""
            author = (mid.split("/")[0] if "/" in mid else "openrouter").lstrip("~")
            pricing = m.get("pricing") or {}
            free = mid.endswith(":free") or (str(pricing.get("prompt")) == "0"
                                             and str(pricing.get("completion")) == "0")
            models.append({"provider": "openrouter", "model": mid,
                           "name": m.get("name") or mid, "kind": "model",
                           "context": m.get("context_length"),
                           "free": bool(free), "key_required": True,
                           **_badge(author)})
        sources["openrouter"] = len(data)
    except Exception as e:
        sources["openrouter_error"] = str(e)[:160]
    # --- models.dev: per-provider catalogs for our API providers ---
    try:
        md = _fetch(MODELSDEV_URL)
        for md_id, ptype in MD_PROVIDERS.items():
            prov = md.get(md_id) or {}
            count = 0
            for mid, m in (prov.get("models") or {}).items():
                if ptype == "groq":
                    continue  # our verified Groq list below is authoritative
                models.append({"provider": ptype, "model": mid,
                               "name": (m or {}).get("name") or mid, "kind": "model",
                               "context": ((m or {}).get("limit") or {}).get("context"),
                               "free": False, "key_required": True,
                               **_badge(md_id)})
                count += 1
            sources[ptype] = count
    except Exception as e:
        sources["modelsdev_error"] = str(e)[:160]
    # --- Groq verified list + local engines ---
    for m in providers.GROQ_MODELS:
        models.append({"provider": "groq", "model": m["id"], "name": m["name"],
                       "kind": "model", "category": m["category"],
                       "status": m["status"], "free": False, "key_required": True,
                       **_badge("groq")})
    sources["groq"] = len(providers.GROQ_MODELS)
    for mid in (providers.ollama_models() or [providers.OLLAMA_CODER, providers.OLLAMA_LIGHT]):
        models.append({"provider": "ollama", "model": mid, "name": mid, "kind": "model",
                       "free": True, "key_required": False, "status": "local",
                       **_badge("ollama")})
    models.append({"provider": "colab", "model": "qwen3:14b", "name": "Qwen3 14B (Colab)",
                   "kind": "model", "free": True, "key_required": True,
                   "status": "session", **_badge("colab")})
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
    return {"built_at": int(time.time()), "sources": sources,
            "models": models, "tools": tools}

def catalog(force=False):
    now = time.time()
    if not force and _cache["data"] and now - _cache["at"] < TTL:
        return _cache["data"]
    path = _cache_path()
    if not force and path.is_file() and now - path.stat().st_mtime < TTL:
        try:
            data = json.loads(path.read_text())
            _cache.update(at=now, data=data)
            return data
        except Exception:
            pass
    try:
        data = _build()
        if len(data["models"]) < 50 and path.is_file():  # offline: keep stale snapshot
            data = json.loads(path.read_text())
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False))
    except Exception:
        if path.is_file():
            data = json.loads(path.read_text())
        else:
            raise
    _cache.update(at=now, data=data)
    return data

def search(user, qs):
    """One lazy page. q, provider, kind=models|tools|all, page, per_page<=60."""
    data = catalog()
    kind = (qs.get("kind") or "models").lower()
    items = (data["models"] if kind == "models" else
             data["tools"] if kind == "tools" else data["models"] + data["tools"])
    q = (qs.get("q") or "").strip().lower()
    prov = (qs.get("provider") or "").strip().lower()
    if prov:
        items = [i for i in items if i["provider"] == prov]
    if q:
        items = [i for i in items if q in (i["name"] + " " + i["model"] + " " +
                                           i["company"] + " " + i["provider"]).lower()]
    per = max(1, min(60, int(qs.get("per_page") or 40)))
    page = max(1, int(qs.get("page") or 1))
    total = len(items)
    chunk = items[(page - 1) * per: page * per]
    counts = {}
    for i in data["models"]:
        counts[i["provider"]] = counts.get(i["provider"], 0) + 1
    return {"items": chunk, "total": total, "page": page, "per_page": per,
            "pages": (total + per - 1) // per, "counts": counts,
            "tools_total": len(data["tools"]), "models_total": len(data["models"]),
            "sources": data["sources"], "built_at": data["built_at"]}

def select(user, body):
    """Save chosen model isolated per user; runs with the user's own key."""
    if user.startswith("g_"):
        raise PermissionError("guest_limited: sign in to save a model/API choice")
    ptype = str(body.get("provider") or "").lower()
    model = str(body.get("model") or "").strip()
    if ptype not in providers.CATALOG or not model:
        raise ValueError("provider (known type) and model are required")
    if ptype == "colab":
        raise ValueError("Colab needs your tunnel URL+token in Providers (session-only)")
    saved = providers.save(user, {"type": ptype, "name": ptype, "model": model})
    prefs_mod.save(user, {"approved": True,
                          "prefs": {"default_provider": ptype, "default_model": model}})
    db.audit(user, "catalog.select", f"{ptype}:{model}")
    return {"selected": {"provider": ptype, "model": model},
            "has_key": saved.get("has_key", False),
            "note": "انحفظ اختيارك معزولاً. يشتغل بمفتاحك أنت متى حطيته بالمزودين."}
