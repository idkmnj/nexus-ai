"""Sable i18n + timezones: global-ready, stdlib only.

Languages: Arabic (ar, incl. ar-IQ dialect replies) and English (en) are
first-class; any other BCP-47 tag is accepted, stored per user, passed to
the model as a reply-language instruction, and falls back to English UI
strings. Direction (rtl/ltr) is reported so any client can lay out right.

Time: storage is always UTC ISO-8601 (db.now). Display conversion uses
IANA zones via zoneinfo; invalid zones fall back to UTC and say so —
never a silent wrong offset.
"""
import os, re
from datetime import datetime, timezone
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None

DEFAULT_LOCALE = os.environ.get("SABLE_DEFAULT_LOCALE", "ar-IQ")
DEFAULT_TZ = os.environ.get("SABLE_DEFAULT_TZ", "Asia/Baghdad")
RTL_LANGS = {"ar", "he", "fa", "ur", "ps", "sd", "yi", "dv", "ckb"}
SUPPORTED = ["ar-IQ", "ar", "en", "en-US", "en-GB"]

_MESSAGES = {
    "ar": {
        "greeting": "هلا بيك! أنا Sable، شنو نبني اليوم؟",
        "login_required": "سجّل دخولك بالإيميل حتى تكمل.",
        "rate_limited": "طلبات كثيرة — هدّئ شوية وحاول بعد دقيقة.",
        "approval_required": "هذا الإجراء حساس ويحتاج موافقتك الظاهرة داخل التطبيق.",
        "not_found": "غير موجود.",
        "bad_request": "طلب غير صالح.",
        "guest_limited": "وضع الضيف محدود: هذا الإجراء يحتاج حساباً بالإيميل.",
        "internal": "خطأ داخلي، تم تسجيله. حاول مرة ثانية.",
        "payload_too_large": "الطلب أكبر من الحد المسموح.",
    },
    "en": {
        "greeting": "Hey! I'm Sable — what shall we build today?",
        "login_required": "Sign in with your email to continue.",
        "rate_limited": "Too many requests — slow down and retry in a minute.",
        "approval_required": "This sensitive action needs your visible approval in the app.",
        "not_found": "Not found.",
        "bad_request": "Bad request.",
        "guest_limited": "Guest mode is limited: this action needs an email account.",
        "internal": "Internal error, logged. Please retry.",
        "payload_too_large": "Request payload too large.",
    },
}

_LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")

def normalize_locale(value, default=None):
    """BCP-47-ish normalize: 'ar_iq'/'AR-iq' -> 'ar-IQ'; junk -> default."""
    v = str(value or "").strip().replace("_", "-")
    if not _LOCALE_RE.match(v):
        return default or DEFAULT_LOCALE
    parts = v.split("-")
    parts[0] = parts[0].lower()
    if len(parts) > 1 and len(parts[1]) == 2:
        parts[1] = parts[1].upper()
    return "-".join(parts)

def parse_accept_language(header):
    """Best locale from an Accept-Language header (q-values honored)."""
    best, best_q = None, -1.0
    for part in str(header or "").split(","):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        for p in params.split(";"):
            p = p.strip()
            if p.startswith("q="):
                try: q = float(p[2:])
                except ValueError: q = 0.0
        if tag and tag != "*" and q > best_q:
            best, best_q = tag, q
    return normalize_locale(best) if best else None

def lang_of(locale):
    return normalize_locale(locale).split("-")[0]

def direction(locale):
    return "rtl" if lang_of(locale) in RTL_LANGS else "ltr"

def t(key, locale=None):
    lang = lang_of(locale or DEFAULT_LOCALE)
    table = _MESSAGES.get(lang) or _MESSAGES["en"]
    return table.get(key) or _MESSAGES["en"].get(key) or key

def valid_timezone(name):
    if not name or ZoneInfo is None:
        return False
    try:
        ZoneInfo(str(name)); return True
    except Exception:
        return False

def normalize_timezone(name, default=None):
    name = str(name or "").strip()
    if valid_timezone(name):
        return name
    fallback = default or DEFAULT_TZ
    return fallback if valid_timezone(fallback) else "UTC"

def now_in(tz_name=None):
    """Current time in the user's IANA zone + UTC, both ISO-8601 with offset."""
    tz = normalize_timezone(tz_name)
    utc = datetime.now(timezone.utc)
    local = utc.astimezone(ZoneInfo(tz)) if ZoneInfo else utc
    return {"timezone": tz, "utc": utc.isoformat(), "local": local.isoformat(),
            "utc_offset": local.strftime("%z"), "tz_abbrev": local.strftime("%Z")}

def format_in(iso_utc, tz_name=None):
    """Convert a stored UTC ISO timestamp for display; honest on bad input."""
    tz = normalize_timezone(tz_name)
    try:
        dt = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return {"input": iso_utc, "timezone": tz, "local": None, "error": "invalid_iso8601"}
    local = dt.astimezone(ZoneInfo(tz)) if ZoneInfo else dt
    return {"input": iso_utc, "timezone": tz, "local": local.isoformat(),
            "utc_offset": local.strftime("%z")}

def locale_info(locale=None, tz_name=None):
    loc = normalize_locale(locale)
    return {"locale": loc, "language": lang_of(loc), "direction": direction(loc),
            "supported": SUPPORTED, "fallback": "en" if lang_of(loc) not in _MESSAGES else None,
            "messages": {k: t(k, loc) for k in _MESSAGES["en"]},
            "time": now_in(tz_name),
            "note": "Storage is UTC ISO-8601; display converts via IANA timezone. "
                    "التخزين UTC دائماً، والعرض حسب منطقتك الزمنية."}
