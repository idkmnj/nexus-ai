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
from .security import (encrypt, decrypt, redact, assert_public_url,
                       assert_https_or_local, safe_urlopen)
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
_session_keys = {}       # (user,name)->ENCRYPTED key, session-only (never plaintext)
_session_providers = {}  # (user,name)->{type,base_url,model,key=ENCRYPTED} (Colab only here)
_session_seen = {}       # (user,name)->last save ts; session secrets expire
_session_lock = threading.Lock()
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
    with _session_lock:
        _prune_sessions_locked(user)

def _prune_sessions_locked(user=None):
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

BREAKER_THRESHOLD = int(os.environ.get("SABLE_BREAKER_THRESHOLD", "3"))
BREAKER_MAX_COOLDOWN = int(os.environ.get("SABLE_BREAKER_MAX_COOLDOWN", "300"))
def _breaker_record(user, engine, ok, hard=False):
    """Circuit breaker: connection-level (hard) failures — dead Colab
    tunnel, unreachable API — open instantly so no message eats a full
    timeout; HTTP/soft failures need BREAKER_THRESHOLD consecutive fails.
    Cooldown doubles per consecutive open (30s -> 300s cap); after it
    expires the next attempt is the half-open probe, success resets."""
    with _breaker_lock:
        if ok:
            _breaker.pop((user, engine), None); return
        st = _breaker.setdefault((user, engine),
                                 {"fails": 0, "open_until": 0, "opens": 0})
        st["fails"] += 1
        if hard or st["fails"] >= BREAKER_THRESHOLD:
            st["opens"] += 1
            cooldown = min(BREAKER_COOLDOWN * (2 ** (st["opens"] - 1)),
                           BREAKER_MAX_COOLDOWN)
            st["open_until"] = time.time() + cooldown
            st["fails"] = 0
        if len(_breaker) > 500:  # bounded memory
            oldest = min(_breaker, key=lambda k: _breaker[k]["open_until"])
            _breaker.pop(oldest, None)

def breaker_state(user, engine):
    with _breaker_lock:
        st = _breaker.get((user, engine))
        if not st: return {"state": "closed", "fails": 0}
        remaining = max(0, round(st["open_until"] - time.time(), 1))
        return {"state": "open" if remaining else "half_open",
                "fails": st["fails"], "opens": st["opens"],
                "retry_in_seconds": remaining}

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

def _validate_base_url(ptype, base):
    """Outbound SSRF guard for provider endpoints. The server-configured
    Ollama address is the only private target allowed in cloud mode;
    user-supplied private/loopback/metadata URLs are refused there."""
    if not base:
        return
    allow_private = (ptype == "ollama" and base.rstrip("/") == OLLAMA_BASE)
    try:
        assert_public_url(base, allow_private=allow_private)
        # https-only for credential-bearing endpoints; http survives only
        # for local/LAN endpoints in local mode (or the server's Ollama).
        if not allow_private:
            assert_https_or_local(base)
    except PermissionError as e:
        raise ProviderError("ssrf_blocked", str(e))
    except ValueError as e:
        raise ProviderError("https_required", str(e))

def save(user, body):
    ptype = str(body.get("type") or "openai-compatible").lower()
    if ptype not in CATALOG: raise ValueError(f"unknown provider type: {ptype}")
    name = str(body.get("name") or ptype).strip()[:80]
    if "::" in name:
        raise ValueError("provider name must not contain '::' (reserved as the "
                         "provider::model separator in /v1/models)")
    base = str(body.get("base_url") or CATALOG[ptype]["base_url"]).rstrip("/")
    model = str(body.get("model") or CATALOG[ptype]["example_model"])[:200]
    if ptype == "groq" and model not in {m["id"] for m in GROQ_MODELS}:
        raise ValueError(f"unknown Groq model: {model}")
    _validate_base_url(ptype, base)
    key = str(body.get("api_key") or body.get("token") or "")[:4096]
    # Registration conflicts: one name = one provider. A session-only
    # Colab entry must not shadow a saved provider of the same name (and
    # vice versa: list/resolve would show/pick two different engines
    # under one name), and re-typing a saved provider without supplying
    # a new key must not silently reuse the old key at a new endpoint.
    _existing = db.query_one(
        "SELECT type,base_url FROM providers WHERE user_id=? AND name=?",
        (user, name))
    if (_existing and _existing["type"] == ptype and not body.get("base_url")
            and _existing["base_url"]):
        # A model-only re-selection (catalog/select flow, no base_url in
        # the request) must not silently reset a custom endpoint while
        # keeping its key: preserve the registered base_url.
        base = _existing["base_url"].rstrip("/")
    if ptype == "colab" and _existing:
        raise ValueError(f"provider name '{name}' is already a saved "
                         f"{_existing['type']} provider; choose another name for Colab")
    if ptype != "colab" and (user, name) in _session_providers:
        raise ValueError(f"provider name '{name}' is a live Colab session; "
                         "choose another name for the saved provider")
    if _existing and _existing["type"] != ptype and not key:
        raise ValueError(f"provider '{name}' is registered as {_existing['type']}; "
                         f"changing it to {ptype} needs its own key "
                         "(the old key is never reused at a new endpoint)")
    if ptype == "colab":  # forced session-only: URL+token never touch disk
        if not base: raise ValueError("Colab tunnel base_url required (entered by the user in the UI)")
        # Token encrypted even in RAM: decrypted only inside _resolve, at
        # call time, server-side. Never returned to the UI, never logged.
        _session_providers[(user, name)] = {"type": "colab", "base_url": base, "model": model,
                                           "key": encrypt(user, "session-key", key, name) if key else ""}
        _session_seen[(user, name)] = time.time(); _prune_sessions(user)
        db.audit(user, "provider.save", f"{name} type=colab session_only=True has_token={bool(key)}")
        return {"id": None, "type": "colab", "name": name, "base_url": base, "model": model,
                "has_key": bool(key), "session_only": True, "note": COLAB_NOTE}
    session_only = bool(body.get("session_only"))
    enc = ""
    if key and session_only:
        _session_keys[(user, name)] = encrypt(user, "session-key", key, name)  # sealed in RAM too
        _session_seen[(user, name)] = time.time(); _prune_sessions(user)
    elif key:
        enc = encrypt(user, "provider-key", key, name); _session_keys.pop((user, name), None)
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
        cfg["key"] = decrypt(user, "session-key", cfg.get("key") or "", str(ref))
        if body.get("model"): cfg["model"] = body["model"]
        return cfg
    if str(body.get("type") or "").lower() == "colab" or str(ref or "").lower() == "colab":
        for (u, name), cfg in _session_providers.items():
            if u == user and cfg["type"] == "colab":
                out = dict(cfg); out["name"] = name
                out["key"] = decrypt(user, "session-key", out.get("key") or "", name)
                if body.get("model"): out["model"] = body["model"]
                return out
        return {"type": "colab", "base_url": str(body.get("base_url") or "").rstrip("/"),
                "model": body.get("model") or "qwen3:14b", "key": str(body.get("api_key") or body.get("token") or ""), "name": "colab"}
    row = None
    if ref is not None:
        row = db.query_one("SELECT * FROM providers WHERE user_id=? AND (name=? OR id=?)",
                           (user, str(ref), ref if str(ref).isdigit() else -1))
    if row:
        key = (decrypt(user, "session-key", _session_keys.get((user, row["name"])) or "", row["name"])
               or decrypt(user, "provider-key", row["api_key_enc"], row["name"]))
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
    allow_private = url.startswith(OLLAMA_BASE + "/") or url == OLLAMA_BASE
    with safe_urlopen(req, timeout=timeout, allow_private=allow_private) as resp:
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
    try:
        _max_tokens = int(body.get("max_tokens") or (_prefs["max_tokens"] if _prefs["api_mode"] == "limited" else 4096))
    except (TypeError, ValueError):
        raise ProviderError("bad_request", "max_tokens must be an integer")
    _max_tokens = max(1, min(16384, _max_tokens))
    try:
        _temp = float(body.get("temperature", _prefs["temperature"]))
    except (TypeError, ValueError):
        raise ProviderError("bad_request", "temperature must be a number")
    _temp = max(0.0, min(2.0, _temp))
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
    _validate_base_url(cfg["type"], cfg["base_url"])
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
    if body.get("voice_call"):
        # Voice call is NOT local-only anymore: it uses the same routed
        # brain as chat — API with the user's server-side key first, then
        # Colab, then Ollama, then local rules (chat() fallback). Stale
        # clients sending provider=ollama/local_only/no_api cannot pin the
        # call to local; only the user's own routing preference can.
        body = {k: v for k, v in body.items()
                if k not in ("local_only", "no_api", "provider", "type")}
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
        # Only reachable when the user's own routing preference is
        # local_only (voice_call strips client-sent flags above).
        attempts = [(ollama_body, "user routing preference local_only: Ollama, then rules")]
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
            _breaker_record(user, str(label), ok=False,
                            hard=e.code in ("unreachable", "colab_not_configured",
                                            "ssrf_blocked"))
            last_error = e
            steps.append({"engine": label, "status": "failed", "routing_reason": reason,
                          "error_code": e.code, "error": str(e)[:300]})
    raise ProviderError(last_error.code if last_error else "no_engine",
                        (str(last_error) if last_error else "no engine available") + f" | routing: {json.dumps(steps, ensure_ascii=False)}")

def _http_bytes(url, payload, headers, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with safe_urlopen(req, timeout=timeout) as resp:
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
    with safe_urlopen(req, timeout=timeout) as resp:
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
    _validate_base_url(cfg["type"], cfg["base_url"])
    base = cfg["base_url"].rstrip("/")
    if not base.endswith("/v1"): base += "/v1"
    headers = {"Authorization": f"Bearer {cfg['key']}"}
    cat = gm["category"]
    try:
        if cat in ("chat", "safety", "prompt-safety"):
            text = str(body.get("input") or body.get("message") or "")[:32000]
            if not text: raise ValueError("input text required")
            _, data = _http("POST", base + gm["endpoint"],
                {"model": gm["id"], "messages": [{"role": "user", "content": text}]},
                headers, timeout=60)
            out = {"text": data["choices"][0]["message"]["content"],
                   "usage": data.get("usage") or {}}
        elif cat == "speech-to-text":
            raw = base64.b64decode(str(body.get("audio_base64") or ""), validate=True)
            if not raw: raise ValueError("audio_base64 required")
            if len(raw) > 25 * 1024 * 1024: raise ValueError("audio too large (25MB max)")
            fields = {"model": gm["id"], "response_format": str(body.get("response_format") or "json")}
            if body.get("language"): fields["language"] = str(body["language"])
            _, data = _http_multipart(base + gm["endpoint"], fields,
                "".join(c for c in str(body.get("filename") or "audio.wav")
                        if c.isalnum() or c in "._-")[:80] or "audio.wav", raw, headers)
            out = {"text": data.get("text", ""), "raw": data}
        else:  # text-to-speech
            text = str(body.get("input") or body.get("message") or "")[:4000]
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
        text, usage = chat(user, body, "You are Sable. Reply with: OK", "Reply with: OK", timeout=20)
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


# ---------- select-in-chat setup flow ----------
# Clicking a model/provider in the UI calls select_provider(): the agent
# immediately asks (Arabic + English) for exactly what that provider needs,
# in a secure field in the chat -- never as plain chat text. setup_provider()
# validates, stores the secret sealed in the per-user vault (or session-only
# RAM, still sealed), activates it as the default, and really tests the
# connection. Nothing here ever returns or logs the secret itself; success
# is only claimed for what was actually verified.
_PROVIDER_NAMES = {"ollama": "Ollama", "colab": "Google Colab", "openai": "OpenAI",
                   "anthropic": "Anthropic", "gemini": "Gemini", "groq": "Groq",
                   "openrouter": "OpenRouter", "deepseek": "DeepSeek",
                   "mistral": "Mistral", "openai-compatible": "Custom API"}
_ENCRYPTION_NOTE = ("ChaCha20 + HMAC-SHA256 encrypt-then-MAC, HKDF key separation, "
                    "per-user envelope DEK wrapped under a master-derived KEK, "
                    "AAD bound to user+purpose+provider (modules/vault.py)")

def _norm_type(raw):
    ptype = str(raw or "").strip().lower()
    return "openai-compatible" if ptype in ("custom", "custom-api") else ptype

def key_field():
    return {"field": "api_key", "secret": True, "required": True,
            "label_ar": "مفتاح API الخاص بك", "label_en": "Your API key",
            "placeholder": "••••••••••••"}

def _catalog_entry(ptype, model):
    """Real catalog entry for an extra host (openai-compatible), or None.
    Lazy import: catalog imports providers, so no module-level cycle.
    The base_url always comes from the public source entry, never from
    the request, so catalog selection cannot inject an arbitrary URL."""
    if ptype in CATALOG or not model:
        return None
    try:
        from . import catalog as _catalog
        entry = _catalog.entry_for(ptype, model)
    except Exception:
        return None
    return entry if entry and entry.get("base_url") else None

def setup_requirements(ptype):
    """Fields the user must supply for this provider type (empty = ready)."""
    key_field_ = key_field()
    if ptype == "ollama":
        return []
    if ptype == "colab":
        return [{"field": "base_url", "secret": False, "required": True,
                 "label_ar": "رابط نفق Colab", "label_en": "Colab tunnel URL",
                 "placeholder": "https://…"},
                {"field": "token", "secret": True, "required": True,
                 "label_ar": "توكن Colab", "label_en": "Colab token",
                 "placeholder": "••••••••••••"}]
    if ptype == "openai-compatible":
        return [{"field": "base_url", "secret": False, "required": True,
                 "label_ar": "رابط الأساس (Base URL)", "label_en": "Base URL",
                 "placeholder": "https://api.example.com/v1"},
                {"field": "model", "secret": False, "required": True,
                 "label_ar": "اسم النموذج", "label_en": "Model name",
                 "placeholder": "model-name"},
                key_field_]
    return [key_field_]

def _has_credentials(user, ptype, name):
    _prune_sessions(user)
    if ptype == "colab":
        cfg = _session_providers.get((user, name))
        return bool(cfg and cfg["base_url"] and cfg["key"])
    if (user, name) in _session_keys:
        return True
    row = db.query_one("SELECT api_key_enc FROM providers WHERE user_id=? AND name=?",
                       (user, name))
    return bool(row and row["api_key_enc"])

def _activate(user, name, model):
    """Make this provider the user's default (their click/submit is the
    visible approval). Returns True only if both writes succeeded."""
    set_default(user, {"name": name, "approved": True})
    prefs_mod.save(user, {"approved": True, "prefs": {
        "default_provider": name, "default_model": model}})
    return True

def _select_payload(ptype, name, model, needs, has_key, activated, test,
                    message_ar, message_en, display=None):
    return {"provider": ptype, "name": name,
            "display_name": display or _PROVIDER_NAMES.get(ptype, ptype),
            "model": model, "needs": needs, "has_key": has_key,
            "activated": activated, "test": test,
            "message_ar": message_ar, "message_en": message_en,
            "encryption": _ENCRYPTION_NOTE}

def select_provider(user, body):
    """Step 1 of the chat flow: user clicked a model/provider.
    Ready providers (Ollama, or a key already sealed) are activated and
    connection-tested immediately; the rest return the exact fields to ask
    for, with activated=False -- no fake success."""
    if user.startswith("g_"):
        raise PermissionError("guest_limited: sign in with email to link a model/API; "
                              "guests chat with the local engine")
    ptype = _norm_type(body.get("type") or body.get("provider"))
    model = str(body.get("model") or "").strip()[:200]
    entry = _catalog_entry(ptype, model) if ptype not in CATALOG else None
    if ptype not in CATALOG and entry is None:
        raise ValueError(f"unknown provider type: {ptype}")
    name = str(body.get("name") or ptype).strip()[:80] or ptype
    if entry is not None:
        name = ptype  # one row per catalog host; key sealed under this name
    model = model or CATALOG[ptype]["example_model"]
    if ptype == "groq" and model not in {m["id"] for m in GROQ_MODELS}:
        raise ValueError(f"unknown Groq model: {model}")
    display = (entry or {}).get("company") or _PROVIDER_NAMES.get(ptype, ptype)
    needs = [key_field()] if entry is not None else setup_requirements(ptype)
    has_key = _has_credentials(user, ptype, name)
    if ptype == "ollama" or has_key:
        # Record the chosen model without touching any sealed key, then
        # activate and really test before claiming anything.
        if ptype == "colab":
            cfg = _session_providers[(user, name)]; cfg["model"] = model
            _session_seen[(user, name)] = time.time()
        elif entry is not None:
            save(user, {"type": "openai-compatible", "name": name,
                        "model": model, "base_url": entry["base_url"]})
        else:
            save(user, {"type": ptype, "name": name, "model": model})
        activated = _activate(user, name, model)
        test = test_provider(user, {"type": ptype, "name": name, "model": model})
        ok = bool(test.get("ok"))
        if ptype == "ollama":
            ar = (f"اخترت {display} ({model}) — محلي وبلا مفتاح. فعّلته الآن، "
                  + ("واختبار الاتصال نجح: Ollama شغال." if ok else
                     f"لكن اختبار الاتصال فشل: {test.get('error', 'غير متاح')}. ما أقدر أأكد إنه يشتغل هسه."))
            en = (f"You picked {display} ({model}) — local, no key needed. Activated now, "
                  + ("and the connection test passed: Ollama is running." if ok else
                     f"but the connection test failed: {test.get('error', 'unreachable')}. I can't confirm it works right now."))
        else:
            ar = (f"اخترت {display} · {model}. مفتاحك محفوظ مشفراً من قبل وما يظهر أبداً. فعّلته الآن، "
                  + ("واختبار الاتصال نجح." if ok else
                     f"لكن اختبار الاتصال فشل: {test.get('error', 'خطأ غير معروف')}. الاختيار محفوظ، بس ما أأكد إن المفتاح يشتغل."))
            en = (f"You picked {display} · {model}. Your key is already stored encrypted and never shown. Activated now, "
                  + ("and the connection test passed." if ok else
                     f"but the connection test failed: {test.get('error', 'unknown error')}. The choice is saved, but I can't confirm the key works."))
        return _select_payload(ptype, name, model, [], has_key, activated, test, ar, en, display)
    # Needs credentials: record the model choice (no key, not activated yet).
    if entry is not None:
        save(user, {"type": "openai-compatible", "name": name,
                    "model": model, "base_url": entry["base_url"]})
    elif ptype != "colab":
        save(user, {"type": ptype, "name": name, "model": model})
    wants_ar = " و".join(f["label_ar"] for f in needs)
    wants_en = " and ".join(f["label_en"].lower() for f in needs)
    session_note_ar = (" رابط وتوكن Colab يبقون بجلسة الخادم فقط، مشفرين بالرام، ولا ينكتبون على القرص أبداً."
                       if ptype == "colab" else
                       " ينحفظ مشفراً بخزنة خاصة بيك (ChaCha20+HMAC) ولا يظهر بالواجهة ولا بالسجلات أبداً.")
    session_note_en = (" The Colab URL and token stay session-only, sealed in RAM, never written to disk."
                       if ptype == "colab" else
                       " It is stored encrypted in your per-user vault (ChaCha20+HMAC) and never shown in the UI or logs.")
    shown = f"{display} · {model}" if model else display
    ar = (f"اخترت {shown}. حتى يشتغل أحتاج {wants_ar} — حطّه بالحقل الآمن جوّه، "
          f"مو كنص بالمحادثة.{session_note_ar} بعدها أفعّله فوراً وأختبر الاتصال وأگولك النتيجة بصدق.")
    en = (f"You picked {shown}. To run it I need {wants_en} — enter it in the secure field below, "
          f"never as plain chat text.{session_note_en} Then I'll activate it immediately, test the connection, and report the honest result.")
    return _select_payload(ptype, name, model, needs, False, False, None, ar, en, display)

def _validate_secret(value, label):
    secret = str(value or "").strip()
    if not secret:
        raise ValueError(f"{label} is required / مطلوب")
    if len(secret) < 8 or len(secret) > 4096 or any(c.isspace() or ord(c) < 32 for c in secret):
        raise ValueError(f"{label} format looks wrong (8-4096 chars, no spaces) / "
                         "صيغة غير صحيحة — تأكد أنك نسخته كاملاً بلا فراغات")
    return secret

def setup_provider(user, body):
    """Step 2: user submitted the secure field(s). Validate, seal, activate,
    test. The secret is never echoed back or logged; a failed test is
    reported as failed even though the sealed save succeeded."""
    if user.startswith("g_"):
        raise PermissionError("guest_limited: sign in with email to link a model/API")
    ptype = _norm_type(body.get("type") or body.get("provider"))
    model = str(body.get("model") or "").strip()[:200]
    entry = _catalog_entry(ptype, model) if ptype not in CATALOG else None
    if ptype not in CATALOG and entry is None:
        raise ValueError(f"unknown provider type: {ptype}")
    name = str(body.get("name") or ptype).strip()[:80] or ptype
    if entry is not None:
        name = ptype
    model = model or CATALOG[ptype]["example_model"]
    needs = ({"api_key"} if entry is not None
             else {f["field"] for f in setup_requirements(ptype)})
    payload = {"type": "openai-compatible" if entry is not None else ptype,
               "name": name, "model": model,
               "session_only": bool(body.get("session_only")) or ptype == "colab"}
    if entry is not None:
        # Base URL from the public catalog source only; any base_url in
        # the request is ignored for catalog hosts (no URL injection).
        payload["base_url"] = entry["base_url"]
    if "base_url" in needs:
        base = str(body.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise ValueError("base_url is required / رابط الأساس مطلوب")
        payload["base_url"] = base
    if "model" in needs and not model:
        raise ValueError("model is required / اسم النموذج مطلوب")
    if "api_key" in needs:
        payload["api_key"] = _validate_secret(body.get("api_key"), "API key")
    if "token" in needs:
        payload["api_key"] = _validate_secret(body.get("token") or body.get("api_key"),
                                              "Colab token")
    if ptype == "groq" and model not in {m["id"] for m in GROQ_MODELS}:
        raise ValueError(f"unknown Groq model: {model}")
    saved = save(user, payload)  # seals the secret; audit logs has_key only
    activated = _activate(user, name, model)
    test = test_provider(user, {"type": ptype, "name": name, "model": model})
    ok = bool(test.get("ok"))
    display = (entry or {}).get("company") or _PROVIDER_NAMES.get(ptype, ptype)
    where_ar = "بجلسة الخادم فقط (مشفر بالرام، بلا قرص)" if payload["session_only"] else "بخزنتك المشفرة"
    where_en = "session-only (sealed in RAM, never on disk)" if payload["session_only"] else "in your encrypted vault"
    if ok:
        ar = (f"✓ انحفظ {display} · {model} {where_ar}، وفعّلته فوراً، واختبار الاتصال نجح. "
              "المفتاح ما يظهر بالواجهة ولا بالسجلات.")
        en = (f"✓ {display} · {model} saved {where_en}, activated immediately, and the connection test passed. "
              "The key never appears in the UI or logs.")
    else:
        ar = (f"انحفظ {display} · {model} {where_ar} وانختار كمفعّل، لكن اختبار الاتصال فشل: "
              f"{test.get('error', 'خطأ غير معروف')}. ما أقدر أأكد إنه يشتغل — راجع المفتاح/الرابط وحاول مرة ثانية. "
              "المحادثة راح تتحول تلقائياً لمحرك ثاني لحد ما يتصلح.")
        en = (f"{display} · {model} was saved {where_en} and selected, but the connection test failed: "
              f"{test.get('error', 'unknown error')}. I can't confirm it works — check the key/URL and try again. "
              "Chat will fall back to another engine until it's fixed.")
    return {"provider": ptype, "name": name, "display_name": display, "model": model,
            "saved": True, "encrypted": True, "session_only": payload["session_only"],
            "has_key": bool(saved.get("has_key")), "activated": activated,
            "test": test, "message_ar": ar, "message_en": en,
            "encryption": _ENCRYPTION_NOTE}
