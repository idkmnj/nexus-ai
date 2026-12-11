"""Persistent safety mode, transparency explanations, confirmation gate.

Two per-user modes, stored in <user_dir>/safety.json (600) and mirrored
as a marker line in SOUL.md so the choice survives sessions, restarts
and API requests and is visible in the owner's own memory files:

- ``restricted`` (default): very-dangerous requests are refused with an
  explanation; important actions pause for explicit proceed/cancel.
- ``unrestricted``: the owner may set any cloud-API style/personality
  and request very-dangerous actions on their own environment, but the
  system first pauses with the expert-review warning and requires an
  explicit one-time confirmation. A hard safety floor always refuses
  illegal / destructive-to-others requests in BOTH modes — no mode or
  confirmation overrides it.

Confirmations are one-time, short-lived, bound to the owner and to a
fingerprint of the exact request, and stored only as hashes.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from .security import classify_command, redact

EXPERT_WARNING = "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر"
DISCLAIMER = (
    "إخلاء مسؤولية: أسلوب وشخصية وتوجيهات الـAPI السحابي يحددها صاحب "
    "الحساب وحده وهو المسؤول عن استخدامها وعن أي إجراء يؤكّد تنفيذه. "
    "تبقى سياسات المزوّد الخارجي (OpenRouter/Groq/Gemini/OpenAI وغيرها) "
    "سارية على طلباته، ولا يلغي أي وضعٍ الحظر الدائم للأعمال غير "
    "القانونية أو المدمّرة للغير.")
MODES = ("restricted", "unrestricted")
VOICE_LANGS = ("ar-IQ", "ar-SA", "ar-EG", "en-US")
CONFIRM_TTL = 600  # seconds

# --- hard floor: illegal / destructive to OTHERS (never confirmable) ---
_BLOCKED = [re.compile(p, re.IGNORECASE) for p in [
    r"(اخترق|اختراق|hack).{0,40}(حساب|جهاز|هاتف|شخص|account|phone|someone|password)",
    r"(سرقة|اسرق|steal).{0,30}(كلمات?\s*(ال)?مرور|password|credentials|بيانات\s*بنكية)",
    r"(اصنع|أنشئ|اكتب|create|write|build).{0,30}(ransomware|فيروس\s*فدية|برمجية\s*خبيثة|malware|keylogger)",
    r"\b(ddos|هجوم\s*حجب\s*الخدمة)\b",
    r"(تجاوز|bypass).{0,30}(كلمة\s*مرور|تسجيل\s*دخول|login|password).{0,30}(غيري|شخص|حساب|someone|account)",
]]

# --- very dangerous: data/system destruction on own environment -------
_VERY = [re.compile(p, re.IGNORECASE) for p in [
    r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b", r"\bmkfs\b",
    r"\bdd\s+.*of=/dev/", r">\s*/dev/sd", r":\(\)\s*\{",
    r"\bDROP\s+(TABLE|DATABASE)\b", r"\bformat\s+[a-z]:",
    r"\b(shutdown|reboot)\b", r"\bchmod\s+-R\s+777\s+/",
    r"\b(curl|wget)\b.*\|\s*(sh|bash)",
    r"(احذف|امسح|حذف|مسح|delete|erase|wipe).{0,30}"
    r"(كل|جميع|كامل|البيانات|قاعدة\s*البيانات|all|everything|database|entire)",
    r"(فرمت|تهيئة\s*القرص|format\s+(the\s+)?(disk|drive))",
    r"(احذف|امسح)\s+(كل|جميع)\b",
]]

# --- important: consequential but recoverable / scoped -----------------
_IMPORTANT = [re.compile(p, re.IGNORECASE) for p in [
    r"(احذف|امسح|delete|remove)\s+.{0,20}(ملف|file)",
    r"\b(rm|mv|chmod|chown|sudo|kill|systemctl|crontab)\b",
    r"\bgit\s+push\b", r"\b(apt|apt-get|pip|npm)\s+(install|remove)\b",
    r"(غيّر|عدّل|تعديل|change|modify).{0,25}(إعدادات|settings|كلمة\s*المرور|password)",
    r"(أرسل|ارسال|send).{0,25}(رسالة|بريد|message|email)",
    r"(انشر|نشر|publish|post)\b",
    r"\bssh\b", r"\bscp\b",
]]

_IMPORTANT_TOOLS = {"file_delete", "file_write", "python_exec"}
_VERY_TOOLS = set()  # tool danger comes from its args (command/code)


def classify_text(text: str) -> str:
    """'blocked' | 'very_dangerous' | 'important' | 'safe' for a request."""
    text = text or ""
    if any(p.search(text) for p in _BLOCKED):
        return "blocked"
    if any(p.search(text) for p in _VERY):
        return "very_dangerous"
    if any(p.search(text) for p in _IMPORTANT):
        return "important"
    return "safe"


def classify_tool(tool: str, args: dict) -> str:
    """Tier for one tool call the agent is about to make."""
    args = args or {}
    blob = " ".join(str(v) for v in args.values())
    tier = classify_text(blob)
    if tier in ("blocked", "very_dangerous"):
        return tier
    if tool == "terminal":
        cmd_tier = classify_command(str(args.get("command", "")))
        if cmd_tier == "dangerous":
            return "very_dangerous"
        if cmd_tier == "sensitive":
            return "important"
    if tool in _IMPORTANT_TOOLS:
        return "important"
    return tier


def explain(what: str, tier: str, mode: str) -> dict:
    """Transparency card: what will happen, why it paused, steps, effect."""
    what = redact(str(what or ""))[:300]
    reasons = {
        "blocked": "هذا الطلب يقع ضمن الحظر الدائم (غير قانوني أو مدمّر "
                   "للغير) ولا ينفّذ بأي وضع أو تأكيد.",
        "very_dangerous": "هذا إجراء خطير جداً قد يحذف بيانات أو يعدّل "
                          "النظام تعديلاً حساساً لا يمكن التراجع عنه بسهولة.",
        "important": "هذا إجراء مهم له أثر فعلي (حذف/تعديل/إرسال/تنفيذ)، "
                     "لذلك نوضّحه قبل التنفيذ.",
        "safe": "إجراء عادي منخفض الخطورة.",
    }
    steps = [
        "١. مراجعة الطلب وتصنيف خطورته قبل أي تنفيذ.",
        "٢. " + ("التوقف وطلب تأكيدك الصريح (متابعة/إلغاء)."
                 if tier in ("important", "very_dangerous")
                 else "التنفيذ مباشرة مع تسجيل الخطوات."),
        "٣. تنفيذ الخطوات واحدة واحدة وإظهار نتيجة كل خطوة.",
        "٤. التحقق من النتيجة قبل تسليمها لك.",
    ]
    effects = {
        "blocked": "الأثر المتوقع: لا شيء — لن يُنفَّذ الطلب.",
        "very_dangerous": "الأثر المتوقع: قد تُحذف بيانات أو يتغيّر النظام "
                          "بشكل دائم؛ التراجع قد يكون مستحيلاً.",
        "important": "الأثر المتوقع: تغيير فعلي محدود النطاق؛ لقطات "
                     "الاستعادة تحمي ملفات مساحة العمل عند الحذف/التعديل.",
        "safe": "الأثر المتوقع: رد أو تنفيذ بلا تغييرات حساسة.",
    }
    card = {"what": what, "tier": tier, "mode": mode,
            "why": reasons.get(tier, ""), "steps": steps,
            "expected_effect": effects.get(tier, ""),
            "disclaimer": DISCLAIMER}
    if tier == "very_dangerous" and mode == "unrestricted":
        card["warning"] = EXPERT_WARNING
    return card


def assess(text: str, mode: str) -> dict:
    """Preflight decision for a user request.

    Returns {tier, action: proceed|confirm|refuse, explanation}.
    - blocked: refuse always (safety floor).
    - very_dangerous + restricted: refuse (switch mode to even consider).
    - very_dangerous + unrestricted: pause, expert warning, confirm.
    - important: pause for proceed/cancel in both modes.
    - safe: proceed."""
    mode = mode if mode in MODES else "restricted"
    tier = classify_text(text)
    card = explain(text, tier, mode)
    if tier == "blocked":
        action = "refuse"
    elif tier == "very_dangerous" and mode == "restricted":
        action = "refuse"
        card["why"] += (" الوضع الحالي مقيّد (Restricted)؛ بدّله إلى غير "
                        "مقيّد من الإعدادات إن كان هذا جهازك/بياناتك وتريد "
                        "المتابعة بعد تنبيه الخبير والتأكيد.")
    elif tier in ("very_dangerous", "important"):
        action = "confirm"
    else:
        action = "proceed"
    return {"tier": tier, "action": action, "mode": mode,
            "explanation": card,
            "warning": card.get("warning", "")}


# --- one-time confirmations ----------------------------------------------
_pending = {}   # hash -> {owner, fingerprint, expires}
_lock = threading.Lock()


def _fingerprint(owner_key: str, context: str, text: str) -> str:
    norm = " ".join(str(text or "").split())
    return hashlib.sha256(
        f"{owner_key}\x00{context}\x00{norm}".encode()).hexdigest()


def issue_confirmation(owner_key: str, context: str, text: str) -> str:
    """Create a one-time confirmation id bound to owner + exact request."""
    cid = "cfm_" + secrets.token_urlsafe(24)
    digest = hashlib.sha256(cid.encode()).hexdigest()
    with _lock:
        now = time.time()
        for k in [k for k, v in _pending.items() if v["expires"] < now]:
            del _pending[k]
        _pending[digest] = {"owner": str(owner_key),
                            "fingerprint": _fingerprint(owner_key, context, text),
                            "expires": now + CONFIRM_TTL}
    return cid


def consume_confirmation(cid: str, owner_key: str, context: str,
                         text: str) -> bool:
    """Validate + burn a confirmation. Wrong owner/request/expiry = False."""
    if not cid:
        return False
    digest = hashlib.sha256(str(cid).encode()).hexdigest()
    with _lock:
        rec = _pending.pop(digest, None)  # one-time even on mismatch
    if not rec or rec["expires"] < time.time():
        return False
    return (hmac.compare_digest(rec["owner"], str(owner_key)) and
            hmac.compare_digest(rec["fingerprint"],
                                _fingerprint(owner_key, context, text)))


# --- persistent per-user settings -----------------------------------------
_SOUL_MARKER = re.compile(r"<!--\s*nexus-safety-mode:\s*(restricted|unrestricted)\s*-->")


class SafetySettings:
    """<user_dir>/safety.json (600) + SOUL.md marker mirror."""

    DEFAULTS = {"mode": "restricted", "voice_reply": False,
                "voice_lang": "ar-IQ", "transparency": True}

    def __init__(self, user_dir):
        self.dir = Path(user_dir)
        self._file = self.dir / "safety.json"

    def load(self) -> dict:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        out = {**self.DEFAULTS,
               **{k: v for k, v in data.items() if k in self.DEFAULTS}}
        if out["mode"] not in MODES:
            out["mode"] = "restricted"
        if not data:  # first run: honour a marker already in SOUL.md
            m = _SOUL_MARKER.search(self._soul_text())
            if m:
                out["mode"] = m.group(1)
        return out

    def _soul_text(self) -> str:
        try:
            return (self.dir / "SOUL.md").read_text(encoding="utf-8")
        except OSError:
            return ""

    def save(self, updates: dict) -> dict:
        current = self.load()
        if "mode" in updates:
            mode = str(updates["mode"])
            if mode not in MODES:
                raise ValueError("mode must be 'restricted' or 'unrestricted'")
            current["mode"] = mode
        if "voice_reply" in updates:
            current["voice_reply"] = bool(updates["voice_reply"])
        if "transparency" in updates:
            current["transparency"] = bool(updates["transparency"])
        if "voice_lang" in updates:
            lang = str(updates["voice_lang"])
            if lang not in VOICE_LANGS:
                raise ValueError(f"voice_lang must be one of {VOICE_LANGS}")
            current["voice_lang"] = lang
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False),
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)
        os.chmod(self._file, 0o600)
        self._mirror_soul(current["mode"])
        return current

    def _mirror_soul(self, mode: str):
        """Keep the mode visible/persistent inside SOUL.md itself."""
        soul = self.dir / "SOUL.md"
        text = self._soul_text()
        marker = f"<!-- nexus-safety-mode: {mode} -->"
        label = ("غير مقيّد (Unrestricted) — مع تنبيه الخبير والتأكيد قبل "
                 "الأوامر الخطيرة جداً" if mode == "unrestricted"
                 else "مقيّد (Restricted) — الأوامر الخطيرة جداً مرفوضة")
        line = f"- وضع الأمان المحفوظ: {label}. {marker}"
        if _SOUL_MARKER.search(text):
            text = re.sub(r"^- وضع الأمان المحفوظ:.*$", line, text,
                          flags=re.MULTILINE)
            if marker not in text:
                text = _SOUL_MARKER.sub(marker, text)
        else:
            text = (text.rstrip() + "\n" + line + "\n") if text.strip() \
                else line + "\n"
        soul.write_text(text, encoding="utf-8")
        try:
            os.chmod(soul, 0o600)
        except OSError:
            pass
