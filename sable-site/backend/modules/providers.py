"""Sable providers + smart engine routing.

Order: Colab first (user's own tunnel URL + token, SESSION-ONLY: never written to
disk, never logged; the tunnel is temporary and dies when the Colab session ends),
then Ollama local, then cloud APIs with the user's own keys (encrypted at rest,
mode-600 db, or session-only). No key is ever requested in chat or returned.

Routing order (fixed): 1) API system with the user's own key (the approved brain
first), 2) Colab 14B tunnel, 3) Ollama local (qwen2.5-coder:3b coding /
qwen2.5:1.5b light) as instant fallback, 4) local rules. Every hop and its reason
is recorded in steps. Service never stops because one engine died.
"""
import base64, hashlib, json, os, threading, time, urllib.request, urllib.error, uuid
from . import db
from .security import encrypt, decrypt, redact
from . import prefs as prefs_mod

OLLAMA_BASE = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_LIGHT = os.environ.get("SABLE_OLLAMA_LIGHT", "qwen2.5:1.5b")
OLLAMA_CODER = os.environ.get("SABLE_OLLAMA_CODER", "qwen2.5-coder:3b")
COLAB_NOTE = ("رابط Colab مؤقت: يموت بانقطاع جلسة Colab، وعندها يتحول Sable تلقائياً إلى Ollama المحلي. "
              "التوكن يدخله المستخدم بنفسه في الواجهة فقط، session-only، لا يُحفظ على القرص ولا يُسجَّل، ولا يُطلب بالمحادثة أبداً.")

# Groq catalog checked 2026-12-14 against GroqDocs Supported Models / rate limits.
# 14 models total: 7 general chat, 1 safety, 2 speech-to-text, 2 text-to-speech,
# 2 prompt-safety classifiers. Enterprise/preview access depends on the user's
# own Groq account; selecting a model never grants access by itself.
GROQ_MODELS = [
 {"id": "openai/gpt-oss-120b", "name": "GPT OSS 120B", "category": "chat", "status": "production"},
 {"id": "openai/gpt-oss-20b", "name": "GPT OSS 20B", "category": "chat", "status": "production"},
 {"id": "qwen/qwen3.8-27b", "name": "Qwen3.8 27B", "category": "chat", "status": "preview"},
 {"id": "llama-3.3-70b-versatile", "name": "Llama 3.3 70B", "category": "chat", "status": "enterprise"},
 {"id": "llama-3.1-8b-instant", "name": "Llama 3.1 8B Instant", "category": "chat", "status": "enterprise"},
 {"id": "meta-models/muse-spark-open", "name": "Muse Spark Open", "category": "chat", "status": "enterprise-preview"},
 {"id": "minimaxai/minimax-m2.7", "name": "MiniMax M2.7", "category": "chat", "status": "enterprise-preview"},
 {"id": "openai/gpt-oss-safeguard-20b", "name": "Safety GPT OSS 20B", "category": "safety", "status": "preview"},
 {"id": "whisper-large-v3", "name": "Whisper Large V3", "category": "speech-to-text", "status": "production"},
 {"id": "whisper-large-v3-turbo", "name": "Whisper Large V3 Turbo", "category": "speech-to-text", "status": "production"},
 {"id": "canopylabs/orpheus-v1-english", "name": "Orpheus V1 English", "category": "text-to-speech", "status": "preview"},
 {"id": "canopylabs/orpheus-arabic-saudi", "name": "Orpheus Arabic Saudi", "category": "text-to-speech", "status": "preview"},
 {"id": "meta-llama/llama-prompt-guard-2-86m", "name": "Llama Prompt Guard 2 86M", "category": "prompt-safety", "status": "preview"},
 {"id": "meta-llama/llama-prompt-guard-2-22m", "name": "Llama Prompt Guard 2 22M", "category": "prompt-safety", "status": "preview"},
]
_GROQ_ENDPOINTS = {"chat": "/chat/completions", "safety": "/chat/completions",
                   "prompt-safety": "/chat/completions",
                   "speech-to-text": "/audio/transcriptions",
                   "text-to-speech": "/audio/speech"}
for _m in GROQ_MODELS:
    _m["endpoint"] = _GROQ_ENDPOINTS[_m["category"]]
    _m["capability"] = {"chat": "محادثة", "safety": "أمان محادثة",
                        "prompt-safety": "فحص سلامة البرومبت",
                        "speech-to-text": "صوت إلى نص",
                        "text-to-speech": "نص إلى صوت"}[_m["category"]]

def groq_model(model_id):
    return next((m for m in GROQ_MODELS if m["id"] == model_id), None)

CATALOG = {
 "colab":             {"base_url": "", "kind": "colab", "example_model": "qwen3:14b", "session_only": True, "note": COLAB_NOTE},
 "ollama":            {"base_url": OLLAMA_BASE, "kind": "ollama", "example_model": OLLAMA_LIGHT},
 "openai":            {"base_url": "https://api.openai.com/v1", "kind": "openai", "example_model": "gpt-4o-mini"},
 "anthropic":         {"base_url": "https://api.anthropic.com/v1", "kind": "anthropic", "example_model": "claude-3-5-haiku-latest"},
 "gemini":            {"base_url": "https://generativelanguage.googleapis.com/v1beta", "kind": "gemini", "example_model": "gemini-1.5-flash"},
 "openrouter":        {"base_url": "https://openrouter.ai/api/v1", "kind": "openai", "example_model": "openai/gpt-4o-mini"},
 "groq":              {"base_url": "https://api.groq.com/openai/v1", "kind": "openai", "example_model": "openai/gpt-oss-120b", "models": GROQ_MODELS, "model_count": len(GROQ_MODELS), "note": "14 نموذجاً عند Groq: 7 محادثة و7 صوت/أمان. يشتغل بمفتاحك، وبعضها preview أو enterprise حسب حسابك."},
 "deepseek":          {"base_url": "https://api.deepseek.com/v1", "kind": "openai", "example_model": "deepseek-chat"},
 "mistral":           {"base_url": "https://api.mistral.ai/v1", "kind": "openai", "example_model": "mistral-small-latest"},
 "openai-compatible": {"base_url": "", "kind": "openai", "example_model": ""},
}
_session_keys = {}       # (user,name)->key session-only
_session_providers = {}  # (user,name)->{type,base_url,model,key}  (Colab lives only here)
_session_seen = {}       # (user,name)->last save ts; session secrets expire
SESSION_TTL = int(os.environ.get("SABLE_SESSION_KEY_TTL", str(12 * 3600)))
MAX_SESSION_PER_USER = 20
_ollama_cache = {"at": 0, "models": None}
# Circuit breaker: a dead engine (expired Colab tunnel, down API) is skipped
# for a cooldown instead of eating a full timeout on every message.
_breaker = {}            # (user,engine)->{fails, open_until}
_breaker_lock = threading.Lock()
BREAKER_COOLDOWN = int(os.environ.get("SABLE_BREAKER_COOLDOWN", "30"))
MAX_RESPONSE_BYTES = 4 * 1024 * 1024

def _prune_sessions(user=None):
    now = time.time()
    for store in (_session_keys, _session_providers):
        for key in [k for k in store
                    if now - _session_seen.get(k, now) > SESSION_TTL
                    and (user is None or k[0] == user)]:
            store.pop(key, None); _session_seen.pop(key, None)
    if user is not None:  # cap per user: oldest session entries die first
        mine = sorted((k for k in _session_seen if k[0] == user),
                      key=lambda k: _session_seen[k])
        for key in mine[:-MAX_SESSION_PER_USER] if len(mine) > MAX_SESSION_PER_USER else []:
            _session_keys.pop(key, None); _session_providers.pop(key, None)
            _session_seen.pop(key, None)

def _breaker_open(user, engine):
    with _breaker_lock:
        st = _breaker.get((user, engine))
        return bool(st and st["open_until"] > time.time())

def _breaker_record(user, engine, ok):
    with _breaker_lock:
        if ok:
            _breaker.pop((user, engine), None)
        else:
            st = _breaker.setdefault((user, engine), {"fails": 0, "open_until": 0})
            st["fails"] += 1
            st["open_until"] = time.time() + BREAKER_COOLDOWN
            if len(_breaker) > 500:  # bounded memory
                oldest = min(_breaker, key=lambda k: _breaker[k]["open_until"])
                _breaker.pop(oldest, None)

class ProviderError(Exception):
    def __init__(self, code, message): super().__init__(message); self.code = code

def _public(r):
    return {"id": r["id"], "type": r["type"], "name": r["name"], "base_url": r["base_url"], "model": r["model"],
            "has_key": bool(r["api_key_enc"]) or (r["user_id"], r["name"]) in _session_keys,
            "session_only": (r["user_id"], r["name"]) in _session_keys and not r["api_key_enc"],
            "usage": {"prompt_tokens": r["usage_prompt_tokens"], "completion_tokens": r["usage_completion_tokens"],
                      "requests": r["usage_requests"]}, "last_error": r["last_error"]}

def list_providers(user):
    configured = [_public(r) for r in db.query("SELECT * FROM providers WHERE user_id=? ORDER BY id", (user,))]
    for (u, name), cfg in _session_providers.items():
        if u == user:
            configured.insert(0, {"id": None, "type": cfg["type"], "name": name, "base_url": cfg["base_url"],
                                  "model": cfg["model"], "has_key": bool(cfg["key"]), "session_only": True,
                                  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "requests": 0},
                                  "last_error": "", "note": COLAB_NOTE if cfg["type"] == "colab" else ""})
    return {"catalog": [{"type": k, **v} for k, v in CATALOG.items()], "configured": configured}

def save(user, body):
    ptype = str(body.get("type") or "openai-compatible").lower()
    if ptype not in CATALOG: raise ValueError(f"unknown provider type: {ptype}")
    name = str(body.get("name") or ptype).strip()
    base = str(body.get("base_url") or CATALOG[ptype]["base_url"]).rstrip("/")
    model = str(body.get("model") or CATALOG[ptype]["example_model"])
    if ptype == "groq" and model not in {m["id"] for m in GROQ_MODELS}:
        raise ValueError(f"unknown Groq model: {model}")
    key = str(body.get("api_key") or body.get("token") or "")
    if ptype == "colab":  # forced session-only: URL+token never touch disk
        if not base: raise ValueError("Colab tunnel base_url required (entered by the user in the UI)")
        _session_providers[(user, name)] = {"type": "colab", "base_url": base, "model": model, "key": key}
        _session_seen[(user, name)] = time.time(); _prune_sessions(user)
        db.audit(user, "provider.save", f"{name} type=colab session_only=True has_token={bool(key)}")
        return {"id": None, "type": "colab", "name": name, "base_url": base, "model": model,
                "has_key": bool(key), "session_only": True, "note": COLAB_NOTE}
    session_only = bool(body.get("session_only"))
    enc = ""
    if key and session_only:
        _session_keys[(user, name)] = key
        _session_seen[(user, name)] = time.time(); _prune_sessions(user)
    elif key:
        enc = encrypt(key); _session_keys.pop((user, name), None)
    else:
        cur = db.query_one("SELECT api_key_enc FROM providers WHERE user_id=? AND name=?", (user, name))
        enc = cur["api_key_enc"] if cur else ""
    db.execute("INSERT INTO providers(user_id,type,name,base_url,model,api_key_enc,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) "
               "ON CONFLICT(user_id,name) DO UPDATE SET type=excluded.type,base_url=excluded.base_url,model=excluded.model,api_key_enc=excluded.api_key_enc,updated_at=excluded.updated_at",
               (user, ptype, name, base, model, enc, db.now(), db.now()))
    db.audit(user, "provider.save", f"{name} type={ptype} session_only={session_only} has_key={bool(key)}")
    return _public(db.query_one("SELECT * FROM providers WHERE user_id=? AND name=?", (user, name)))

def _resolve(user, body):
    ref = body.get("provider") or body.get("provider_id") or body.get("name")
    if ref is not None and (user, str(ref)) in _session_providers:
        cfg = dict(_session_providers[(user, str(ref))]); cfg["name"] = str(ref)
        if body.get("model"): cfg["model"] = body["model"]
        return cfg
    if str(body.get("type") or "").lower() == "colab" or str(ref or "").lower() == "colab":
        for (u, name), cfg in _session_providers.items():
            if u == user and cfg["type"] == "colab":
                out = dict(cfg); out["name"] = name
                if body.get("model"): out["model"] = body["model"]
                return out
        return {"type": "colab", "base_url": str(body.get("base_url") or "").rstrip("/"),
                "model": body.get("model") or "qwen3:14b", "key": str(body.get("api_key") or body.get("token") or ""), "name": "colab"}
    row = None
    if ref is not None:
        row = db.query_one("SELECT * FROM providers WHERE user_id=? AND (name=? OR id=?)",
                           (user, str(ref), ref if str(ref).isdigit() else -1))
    if row:
        key = _session_keys.get((user, row["name"])) or decrypt(row["api_key_enc"])
        return {"type": row["type"], "base_url": row["base_url"], "model": body.get("model") or row["model"],
                "key": body.get("api_key") or key, "name": row["name"]}
    ptype = str(body.get("type") or "openai-compatible").lower()
    if ptype not in CATALOG: raise ValueError(f"unknown provider type: {ptype}")
    return {"type": ptype, "base_url": str(body.get("base_url") or CATALOG[ptype]["base_url"]).rstrip("/"),
            "model": body.get("model") or CATALOG[ptype]["example_model"],
            "key": str(body.get("api_key") or ""), "name": str(body.get("name") or ptype)}

def colab_configured(user):
    _prune_sessions(user)
    return any(u == user and c["type"] == "colab" and c["base_url"] and c["key"]
               for (u, _), c in _session_providers.items())

def api_providers(user):
    """Saved/session API providers holding a user key (the first-choice brain)."""
    _prune_sessions(user)
    out = [r["name"] for r in db.query(
        "SELECT name FROM providers WHERE user_id=? AND type NOT IN ('ollama','colab') AND api_key_enc!='' ORDER BY id", (user,))]
    out += [name for (u, name) in _session_keys if u == user and name not in out]
    return out

def _http(method, url, payload=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("response_too_large", "provider response exceeded 4MB cap")
        raw = raw.decode(errors="replace")
        return resp.status, (json.loads(raw) if raw.strip() else {})

def ollama_models(force=False):
    if not force and time.time() - _ollama_cache["at"] < 5:
        return _ollama_cache["models"]
    try:
        _, data = _http("GET", OLLAMA_BASE + "/api/tags", timeout=2)
        models = [m.get("name") for m in data.get("models", [])]
    except Exception:
        models = None
    _ollama_cache.update(at=time.time(), models=models)
    return models

def _colab_probe(cfg, timeout=5):
    """Real check: GET /models (then /v1/models, /health) with Bearer token."""
    base = cfg["base_url"].rstrip("/")
    headers = {"Authorization": f"Bearer {cfg['key']}"} if cfg["key"] else {}
    last = None
    for suffix in ("/models", "/v1/models", "/health"):
        try:
            status, data = _http("GET", base + suffix, headers=headers, timeout=timeout)
            return {"ok": True, "endpoint": suffix, "status": status,
                    "models": [m.get("id") for m in data.get("data", [])][:20] if isinstance(data, dict) else []}
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} on {suffix}"
            if e.code in (401, 403): break
        except Exception as e:
            last = redact(str(e))[:200]; break
    return {"ok": False, "error": last or "unreachable"}

_colab_probe_cache = {}  # sha256(url+token) -> (at, probe); token never stored
def _probe_key(cfg):
    return hashlib.sha256((cfg["base_url"] + "\x00" + cfg.get("key", "")).encode()).hexdigest()
def _colab_probe_cached(cfg):
    key = _probe_key(cfg)
    hit = _colab_probe_cache.get(key)
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    probe = _colab_probe(cfg, timeout=4)
    if len(_colab_probe_cache) > 100:
        _colab_probe_cache.clear()
    _colab_probe_cache[key] = (time.time(), probe)
    return probe

def warm_local():
    """Preload the light local model so the first chat has no load lag.
    Fire-and-forget; failure is silent (rules/API still answer)."""
    try:
        _http("POST", OLLAMA_BASE + "/api/chat",
              {"model": OLLAMA_LIGHT, "stream": False, "keep_alive": "30m",
               "options": {"num_ctx": 2048, "num_predict": 1},
               "messages": [{"role": "user", "content": "hi"}]}, {}, timeout=120)
        return True
    except Exception:
        return False

def engine_status(user):
    colab = {"configured": colab_configured(user), "state": "not_configured", "note": COLAB_NOTE}
    if colab["configured"]:
        cfg = _resolve(user, {"provider": "colab"})
        probe = _colab_probe_cached(cfg)
        colab.update(state="alive" if probe["ok"] else "dead", model=cfg["model"],
                     probe={k: v for k, v in probe.items() if k != "models"})
    models = ollama_models()  # 5s cache: status polls must never probe-storm
    ollama = {"running": models is not None, "base_url": OLLAMA_BASE, "models": models or [],
              "light_model": OLLAMA_LIGHT, "coder_model": OLLAMA_CODER}
    apis = api_providers(user)
    active = ("api:" + apis[0]) if apis else ("colab" if colab["state"] == "alive"
             else ("ollama" if ollama["running"] else "local-rules"))
    return {"api": {"configured": bool(apis), "providers": apis,
                    "note": "نظام API بمفتاح المستخدم هو العقل المعتمد أولاً عند توفر المفتاح."},
            "colab": colab, "ollama": ollama, "active_engine": active,
            "routing_order": ["api (user key)", "colab 14B", "ollama local", "local-rules"],
            "routing": "1) API بمفتاح المستخدم أولاً 2) Colab 14B 3) Ollama المحلي احتياطاً فورياً 4) قواعد محلية"}

def chat(user, body, system, message, timeout=60):
    _prefs = prefs_mod.get(user)
    _max_tokens = int(body.get("max_tokens") or (_prefs["max_tokens"] if _prefs["api_mode"] == "limited" else 4096))
    _temp = float(body.get("temperature", _prefs["temperature"]))
    cfg = _resolve(user, body)
    if cfg["type"] == "groq":
        gm = groq_model(cfg["model"])
        if gm and gm["category"] not in ("chat", "safety", "prompt-safety"):
            raise ProviderError("wrong_capability",
                f"{gm['name']} نموذج {gm['capability']}، شغّله من POST /api/providers/groq/invoke مو من المحادثة.")
    kind = CATALOG[cfg["type"]]["kind"]
    if kind == "colab" and not cfg["base_url"]:
        raise ProviderError("colab_not_configured", "Colab غير مربوط: أدخل رابط النفق والتوكن بنفسك في إعدادات المزودين. " + COLAB_NOTE)
    if kind not in ("ollama",) and not cfg["key"]:
        raise ProviderError("no_key", f"No API key/token configured for '{cfg['name']}'. The user enters their own key in Providers; it is never requested in chat.")
    if not cfg["base_url"]:
        raise ProviderError("no_base_url", "base_url required")
    try:
        if kind in ("openai", "colab"):
            base = cfg["base_url"] if cfg["base_url"].endswith("/v1") else cfg["base_url"] + "/v1"
            _, data = _http("POST", base + "/chat/completions",
                {"model": cfg["model"], "max_tokens": _max_tokens, "temperature": _temp, "messages": [{"role": "system", "content": system}, {"role": "user", "content": message}]},
                {"Authorization": f"Bearer {cfg['key']}"}, timeout=timeout)
            text = data["choices"][0]["message"]["content"]; usage = data.get("usage") or {}
            pt, ct = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        elif kind == "anthropic":
            _, data = _http("POST", cfg["base_url"] + "/messages",
                {"model": cfg["model"], "max_tokens": _max_tokens, "temperature": _temp, "system": system, "messages": [{"role": "user", "content": message}]},
                {"x-api-key": cfg["key"], "anthropic-version": "2023-06-01"}, timeout=timeout)
            text = "".join(b.get("text", "") for b in data.get("content", [])); usage = data.get("usage") or {}
            pt, ct = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        elif kind == "gemini":
            _, data = _http("POST", f"{cfg['base_url']}/models/{cfg['model']}:generateContent",
                {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"parts": [{"text": message}]}]},
                {"x-goog-api-key": cfg["key"]}, timeout=timeout)
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            usage = data.get("usageMetadata") or {}; pt, ct = usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)
        else:
            # Local engine speed: keep the model resident (no reload lag),
            # small context (faster prompt eval), capped generation so a
            # small CPU model never rambles for a minute. Explicit
            # max_tokens from the user still wins.
            local_cap = int(body.get("max_tokens") or (384 if "coder" in cfg["model"] else 256))
            _, data = _http("POST", cfg["base_url"] + "/api/chat",
                {"model": cfg["model"], "stream": False, "keep_alive": "30m",
                 "options": {"num_ctx": 2048, "num_predict": local_cap,
                             "temperature": _temp, "num_thread": 3},
                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": message}]}, {}, timeout=timeout)
            text = data["message"]["content"]; pt, ct = data.get("prompt_eval_count", 0), data.get("eval_count", 0)
    except urllib.error.HTTPError as e:
        detail = redact(e.read().decode(errors="replace"))[:300] if e.fp else ""
        _record(user, cfg["name"], 0, 0, f"HTTP {e.code}: {detail}")
        raise ProviderError("http_error", f"Provider '{cfg['name']}' returned HTTP {e.code}: {detail}")
    except ProviderError:
        raise
    except Exception as e:
        _record(user, cfg["name"], 0, 0, redact(str(e))[:300])
        raise ProviderError("unreachable", f"Provider '{cfg['name']}' unreachable: {redact(str(e))[:200]}")
    if not str(text or "").strip():
        _record(user, cfg["name"], pt, ct, "empty_response")
        raise ProviderError("empty_response",
                            f"Provider '{cfg['name']}' returned an empty reply; falling back.")
    _record(user, cfg["name"], pt, ct, "")
    return str(text), {"prompt_tokens": pt, "completion_tokens": ct, "provider": cfg["name"],
                  "type": cfg["type"], "model": cfg["model"]}

def _record(user, name, pt, ct, error):
    db.execute("UPDATE providers SET usage_prompt_tokens=usage_prompt_tokens+?,usage_completion_tokens=usage_completion_tokens+?,"
               "usage_requests=usage_requests+1,last_error=?,updated_at=? WHERE user_id=? AND name=?",
               (pt, ct, error, db.now(), user, name))

def routed_chat(user, body, system, message, heavy=False, coding=False):
    """Smart routing with instant fallback. Returns (text, usage, routing_steps).
    Raises ProviderError only when every engine failed (caller falls back to rules)."""
    steps = []
    explicit = body.get("provider") or body.get("type")
    # One resident local model = no swap/load lag (measured 7-17s per swap
    # under load). Coder 3B only for explicitly heavy work.
    ollama_body = {"type": "ollama", "model": OLLAMA_CODER if (coding and heavy) else OLLAMA_LIGHT}
    chain = []
    _prefs=prefs_mod.get(user)
    if body.get("local_only") or body.get("no_api") or _prefs["routing"]=="local_only":
        body={**body,"local_only":True}
    _apis=api_providers(user); _d=_prefs.get("default_provider") or default_provider(user)
    if _d in _apis: _apis=[_d]+[n for n in _apis if n!=_d]
    for name in _apis:
        chain.append(({"provider": name}, "1) API system with user key = approved brain first"))
    if colab_configured(user):
        colab_hop=({"provider": "colab"}, "2) Colab 14B tunnel (session-only token)")
        if _prefs["routing"]=="colab_first" and not explicit:
            chain.insert(0, colab_hop)
        else:
            chain.append(colab_hop)
    chain.append((ollama_body, "3) Ollama local instant fallback"))
    if body.get("local_only") or body.get("no_api"):
        # Voice-call mode: zero API consumption. Ollama local only, then rules.
        attempts = [(ollama_body, "local-only voice call: Ollama, no API consumption")]
    elif explicit:
        attempts = [(dict(body), f"explicit provider requested: {explicit}")]
        attempts += [(b, r + " (fallback after explicit failure)") for b, r in chain
                     if str(b.get("provider") or b.get("type")).lower() != str(explicit).lower()]
    else:
        attempts = chain
    last_error = None
    for attempt_body, reason in attempts:
        label = attempt_body.get("provider") or attempt_body.get("type")
        if not explicit and _breaker_open(user, str(label)):
            steps.append({"engine": label, "status": "skipped_circuit_open",
                          "routing_reason": f"engine failed recently; cooldown {BREAKER_COOLDOWN}s, instant fallback"})
            continue
        if str(label).lower() not in ("ollama", "colab"):
            try: prefs_mod.check_api_allowed(user)
            except PermissionError as e:
                steps.append({"engine": label, "status": "skipped_cap", "error": str(e)[:200]})
                continue
        try:
            text, usage = chat(user, attempt_body, system, message)
            _breaker_record(user, str(label), ok=True)
            steps.append({"engine": label, "model": usage["model"], "status": "ok", "routing_reason": reason})
            return text, usage, steps
        except ProviderError as e:
            _breaker_record(user, str(label), ok=False)
            last_error = e
            steps.append({"engine": label, "status": "failed", "routing_reason": reason,
                          "error_code": e.code, "error": str(e)[:300]})
    raise ProviderError(last_error.code if last_error else "no_engine",
                        (str(last_error) if last_error else "no engine available") + f" | routing: {json.dumps(steps, ensure_ascii=False)}")

def _http_bytes(url, payload, headers, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(25 * 1024 * 1024 + 1)
        if len(data) > 25 * 1024 * 1024:
            raise ProviderError("response_too_large", "provider audio exceeded 25MB cap")
        return resp.status, resp.headers.get_content_type(), data

def _http_multipart(url, fields, filename, data, headers, timeout=60):
    boundary = "sable-" + uuid.uuid4().hex
    chunks = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode())
    chunks.append(data); chunks.append(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(url, data=b"".join(chunks), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("response_too_large", "provider response exceeded 4MB cap")
        raw = raw.decode(errors="replace")
        return resp.status, (json.loads(raw) if raw.strip() else {})

def invoke_groq(user, body):
    """Run any of the 14 Groq models by category with the user's own key.
    chat/safety/prompt-safety -> chat completions; speech-to-text ->
    transcriptions (audio_base64 in); text-to-speech -> speech (audio_base64 out)."""
    cfg = _resolve(user, {**body, "type": "groq", "name": body.get("name") or "groq"})
    gm = groq_model(cfg["model"])
    if not gm:
        raise ValueError(f"unknown Groq model: {cfg['model']}")
    if not cfg["key"]:
        raise ProviderError("no_key", "Groq يحتاج مفتاحك أنت بالمزودين، ولا يُطلب بالمحادثة.")
    base = cfg["base_url"].rstrip("/")
    if not base.endswith("/v1"): base += "/v1"
    headers = {"Authorization": f"Bearer {cfg['key']}"}
    cat = gm["category"]
    try:
        if cat in ("chat", "safety", "prompt-safety"):
            text = str(body.get("input") or body.get("message") or "")
            if not text: raise ValueError("input text required")
            _, data = _http("POST", base + gm["endpoint"],
                {"model": gm["id"], "messages": [{"role": "user", "content": text}]},
                headers, timeout=60)
            out = {"text": data["choices"][0]["message"]["content"],
                   "usage": data.get("usage") or {}}
        elif cat == "speech-to-text":
            raw = base64.b64decode(str(body.get("audio_base64") or ""), validate=True)
            if not raw: raise ValueError("audio_base64 required")
            fields = {"model": gm["id"], "response_format": str(body.get("response_format") or "json")}
            if body.get("language"): fields["language"] = str(body["language"])
            _, data = _http_multipart(base + gm["endpoint"], fields,
                str(body.get("filename") or "audio.wav"), raw, headers)
            out = {"text": data.get("text", ""), "raw": data}
        else:  # text-to-speech
            text = str(body.get("input") or body.get("message") or "")
            if not text: raise ValueError("input text required")
            _, ctype, raw = _http_bytes(base + gm["endpoint"],
                {"model": gm["id"], "input": text,
                 "voice": str(body.get("voice") or "austin"),
                 "response_format": str(body.get("response_format") or "wav")}, headers)
            out = {"audio_base64": base64.b64encode(raw).decode(),
                   "content_type": ctype, "bytes": len(raw)}
    except urllib.error.HTTPError as e:
        detail = redact(e.read().decode(errors="replace"))[:300] if e.fp else ""
        _record(user, cfg["name"], 0, 0, f"HTTP {e.code}: {detail}")
        raise ProviderError("http_error", f"Groq {gm['name']} returned HTTP {e.code}: {detail}")
    _record(user, cfg["name"], 0, 0, "")
    db.audit(user, "groq.invoke", f"{gm['id']} category={cat}")
    return {"ok": True, "provider": "groq", "model": gm["id"], "name": gm["name"],
            "category": cat, "capability": gm["capability"], "endpoint": gm["endpoint"], **out}


def test_provider(user, body):
    cfg = _resolve(user, body)
    if cfg["type"] == "colab":
        if not cfg["base_url"]:
            return {"ok": False, "error_code": "colab_not_configured",
                    "error": "Colab غير مربوط: أدخل رابط النفق والتوكن بنفسك في الواجهة. " + COLAB_NOTE, "note": COLAB_NOTE}
        if not cfg["key"]:
            return {"ok": False, "error_code": "no_token",
                    "error": "Colab token missing: the user enters it in the UI (session-only), never in chat.", "note": COLAB_NOTE}
        probe = _colab_probe(cfg)
        _colab_probe_cache[_probe_key(cfg)] = (time.time(), probe)  # explicit test refreshes status cache
        return {**probe, "provider": "colab", "model": cfg["model"], "note": COLAB_NOTE,
                **({} if probe["ok"] else {"error_code": "colab_dead",
                    "error": f"Colab tunnel unreachable ({probe.get('error')}). الرابط مؤقت ويموت بانقطاع جلسة Colab؛ أعد تشغيل الخلية والصق الرابط والتوكن الجديدين بنفسك. Ollama المحلي يعمل احتياطياً."})}
    if cfg["type"] == "ollama":
        models = ollama_models()  # 5s cache: status polls must never probe-storm
        if models is None:
            return {"ok": False, "error_code": "ollama_down", "error": f"Ollama not reachable at {OLLAMA_BASE}"}
        return {"ok": True, "provider": "ollama", "models": models, "model": cfg["model"]}
    try:
        text, usage = chat(user, body, "You are Sable. Reply with: OK", "Reply with: OK")
        return {"ok": True, "reply": text[:200], "usage": usage}
    except ProviderError as e:
        return {"ok": False, "error_code": e.code, "error": str(e)}

def delete_provider(user, name, approved):
    if not approved:
        raise PermissionError("approval_required: deleting your API provider needs explicit approval (approved=true)")
    _session_keys.pop((user,name),None); _session_providers.pop((user,name),None)
    _session_seen.pop((user,name),None)
    cur=db.query_one("SELECT id FROM providers WHERE user_id=? AND name=?",(user,name))
    if cur: db.execute("DELETE FROM providers WHERE user_id=? AND name=?",(user,name))
    db.audit(user,"provider.delete",name)
    return {"deleted":name,"existed":bool(cur)}

def set_default(user, body):
    if not body.get("approved"):
        raise PermissionError("approval_required: choosing your default model/API needs explicit approval (approved=true)")
    name=str(body.get("name") or "").strip()
    known=[p["name"] for p in list_providers(user)["configured"]]
    if name not in known: raise ValueError(f"provider not configured for this user: {name}")
    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
               (user,"default_provider",json.dumps(name)))
    db.audit(user,"provider.default",name)
    return {"default_provider":name}

def default_provider(user):
    r=db.query_one("SELECT value FROM settings WHERE user_id=? AND key='default_provider'",(user,))
    if not r: return ""
    try: return json.loads(r["value"])
    except Exception: return r["value"]
