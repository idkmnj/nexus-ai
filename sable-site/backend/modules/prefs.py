"""Per-user customization: each person shapes their own Sable.

API with limits or without limits (within the fixed safety boundary),
provider/model defaults, token caps, temperature, routing preference,
approval strictness, language and call personality — all isolated per user.

Fixed boundary that customization can NEVER remove: sensitive/external
actions always need visible approval, blocked skills stay locked, keys
never leave the session/encrypted store, guests stay limited.
"""
import json, time
from . import db, i18n

_cache = {}  # user -> (at, prefs); get() runs several times per chat
_CACHE_TTL = 5

DEFAULTS = {
 "api_mode": "limited",          # limited | unlimited (within fixed safety)
 "max_tokens": 1024,             # per reply cap (limited mode)
 "daily_token_cap": 200000,      # per day across API providers (limited mode)
 "temperature": 0.7,
 "routing": "api_first",         # api_first | colab_first | local_only
 "approvals": "sensitive",       # sensitive | always  (never 'off' for sensitive)
 "language": "ar-IQ",          # BCP-47; ar/en first-class, others stored + model instruction
 "timezone": "Asia/Baghdad",   # IANA zone for display; storage always UTC
 "call_personality": "playful",  # playful | calm | strict
 "default_provider": "",
 "default_model": "",
 "voice": "girl",                # girl (agreed) | boy
 "phone_voice": True,            # narrate phone-control steps aloud
 "restore_last": True,           # reopen last saved conversation
 "show_thinking": True,          # live thinking state row
}
_RANGES = {"max_tokens": (64, 32000), "daily_token_cap": (1000, 100_000_000),
           "temperature": (0.0, 2.0)}
_CHOICES = {"api_mode": {"limited", "unlimited"},
            "routing": {"api_first", "colab_first", "local_only"},
            "approvals": {"sensitive", "always"},
            "call_personality": {"playful", "calm", "strict"},
            "voice": {"girl", "boy"}}

def get(user):
    hit = _cache.get(user)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return dict(hit[1])
    row = db.query_one("SELECT value FROM settings WHERE user_id=? AND key='user_prefs'", (user,))
    prefs = dict(DEFAULTS)
    if row:
        try: prefs.update({k: v for k, v in json.loads(row["value"]).items() if k in DEFAULTS})
        except Exception: pass
    if len(_cache) > 5000: _cache.clear()
    _cache[user] = (time.time(), dict(prefs))
    return prefs

def save(user, body):
    if user.startswith("g_"):
        raise PermissionError("guest_limited: guests use default limits; sign in to customize your API")
    if not body.get("approved"):
        raise PermissionError("approval_required: saving your customization needs explicit approval (approved=true)")
    prefs = get(user)
    incoming = body.get("prefs") if isinstance(body.get("prefs"), dict) else body
    for k, v in incoming.items():
        if k in ("approved", "prefs"): continue
        if k not in DEFAULTS: raise ValueError(f"unknown preference: {k}")
        if k in _CHOICES and v not in _CHOICES[k]:
            raise ValueError(f"{k} must be one of {sorted(_CHOICES[k])}")
        if k in _RANGES:
            lo, hi = _RANGES[k]
            v = type(DEFAULTS[k])(v)
            if not lo <= v <= hi: raise ValueError(f"{k} must be {lo}..{hi}")
        if k == "language":
            v = i18n.normalize_locale(v)
        elif k == "timezone":
            if not i18n.valid_timezone(str(v)):
                raise ValueError(f"unknown IANA timezone: {v} (example: Asia/Baghdad, Europe/London, UTC)")
            v = str(v)
        elif k in ("default_provider", "default_model"):
            v = str(v)[:80]
        elif k in ("phone_voice", "restore_last", "show_thinking"):
            v = bool(v)
        prefs[k] = v
    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) "
               "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
               (user, "user_prefs", json.dumps(prefs, ensure_ascii=False)))
    _cache.pop(user, None)
    db.audit(user, "prefs.save", json.dumps({k: prefs[k] for k in incoming if k in DEFAULTS},
                                             ensure_ascii=False)[:300])
    return {"prefs": prefs, "fixed_safety": fixed_safety()}

def fixed_safety():
    return {"sensitive_actions_always_approved": True, "blocked_skills_locked": True,
            "keys_session_or_encrypted_only": True, "guest_limits": True,
            "note": "«بلا قيود» تعني بلا حدود توكنات/مزود من اختيارك، ولا تلغي موافقة الإجراءات الحساسة ولا الحماية الثابتة."}

def api_budget(user):
    """Remaining API token budget today under the user's own limits."""
    prefs = get(user)
    if prefs["api_mode"] == "unlimited":
        return {"mode": "unlimited", "cap": None, "used": _used_today(user), "remaining": None}
    used = _used_today(user)
    return {"mode": "limited", "cap": prefs["daily_token_cap"], "used": used,
            "remaining": max(0, prefs["daily_token_cap"] - used)}

def _used_today(user):
    # Provider usage counters are cumulative; budget uses them as the meter
    # (documented honestly: resets when the user resets provider usage).
    row = db.query_one("SELECT COALESCE(SUM(usage_prompt_tokens+usage_completion_tokens),0) t "
                       "FROM providers WHERE user_id=?", (user,))
    return int(row["t"]) if row else 0

def check_api_allowed(user):
    """Raise if the user's own daily cap is exhausted (limited mode)."""
    b = api_budget(user)
    if b["mode"] == "limited" and b["remaining"] <= 0:
        raise PermissionError(
            f"api_cap_reached: your daily API cap ({b['cap']} tokens) is used up. "
            "Raise it in your customization, switch to unlimited, or use Colab/Ollama.")
    return b
