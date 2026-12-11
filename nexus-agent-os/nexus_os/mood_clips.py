"""Mood state (brief sulking/proud/ignoring) + external-only clips.

Mood: per-user isolated `mood.json`. Provocation can make the agent
briefly annoyed/proud/sulking/ignoring; a light apology/reconciliation
or the time limit returns it to normal. Clear user control (enable,
duration, intensity, reset). HARD RULE: mood never blocks serious
tasks or breaks the session — serious work always proceeds in full,
only the tone directive changes.

Clips: sent ONLY through external sites/channels (Telegram /
WhatsApp / Discord linked channels, or an external link card on web).
Clips are never played, embedded, downloaded or proxied heavy through
our browser/dashboard. Enable/disable is a SYSTEM/operator decision
(env NEXUS_CLIPS_EXTERNAL_ENABLED or config.yaml clips.external_enabled):
when the system has decided, a normal user cannot disable/change it.
Only when the system has not decided may the user toggle their own
preference. TikTok/Instagram stay totally excluded (social module).
Safety modes + expert warning + secret redaction apply throughout.
"""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from . import safety_mode as sm
from . import social as soc
from .security import redact, ssrf_block_reason

DISCLAIMER = sm.DISCLAIMER

# ------------------------------------------------------------------- mood
MOOD_STATES = ("normal", "annoyed", "proud", "sulking", "ignoring")
MOOD_LABELS = {"normal": "🙂 طبيعي", "annoyed": "😒 متضايق",
               "proud": "😌 متكبّر خفيف", "sulking": "😤 زعلان",
               "ignoring": "🙄 يطنش شوية"}
_PROVOCATION_STRONG = (
    "غبي", "حمار", "كلب", "اخرس", "اسكت", "فاشل", "تافه", "حقير",
    "stupid", "idiot", "shut up", "useless", "dumb")
_PROVOCATION_MILD = (
    "يا بطيء", "بطيء", "ما تفهم", "ماتفهم", "ركز", "صحصح", "نايم",
    "slow", "wake up", "focus", "again wrong", "غلط مرة ثانية")
_APOLOGY = (
    "آسف", "اسف", "سامحني", "حقك علي", "حقك عليّ", "لا تزعل",
    "مصالحة", "صلحنا", "أعتذر", "اعتذر", "sorry", "apolog",
    "forgive", "my bad")
_SERIOUS = (
    "احسب", "حساب", "كود", "برمج", "صلح", "أصلح", "اصلاح", "ابن",
    "أنشئ", "انشئ", "اكتب ملف", "احذف", "نفذ", "نفّذ", "شغل", "شغّل",
    "ابحث", "لخص", "ترجم", "حلل", "مهمة", "مشروع", "خطأ", "bug",
    "calculate", "code", "fix", "build", "create", "file", "run",
    "search", "debug", "task", "urgent", "عاجل", "ضروري", "مهم")
_SULKY_REPLIES = {
    "annoyed": "😒 همم… متضايق شوية من الأسلوب. اعتذار خفيف ويرجع كل شي طبيعي، أو اطلب مهمة جدية وأنجزها فوراً.",
    "proud": "😌 … أنا ما أرد على الاستفزاز عادةً. صالحني بكلمة حلوة، أو هات مهمة جدية.",
    "sulking": "😤 زعلان. ما راح أطوّلها عليك: «آسف» خفيفة وخلاص، والمهام الجدية ماشية كالعادة.",
    "ignoring": "🙄 … (يطنش شوية) — بس لو عندك شغل جدي، أنا حاضر فوراً.",
}


def is_serious_task(text) -> bool:
    blob = str(text or "").lower()
    if any(kw in blob for kw in _SERIOUS):
        return True
    # Long / structured requests are treated as serious work.
    return len(blob) > 240 or "```" in blob


def _contains(blob, words):
    return any(w in blob for w in words)


class MoodState:
    """Per-user mood with provocation, reconciliation and time limit."""

    def __init__(self, user_dir, now=None):
        self.dir = Path(user_dir)
        self._file = self.dir / "mood.json"
        self._now = now or time.time

    def _load(self) -> dict:
        data = soc._read_json(self._file, {})
        if not isinstance(data, dict):
            data = {}
        return {
            "enabled": bool(data.get("enabled", True)),
            "duration_minutes": min(30, max(1, int(
                data.get("duration_minutes") or 5))),
            "intensity": data.get("intensity")
            if data.get("intensity") in ("light", "normal") else "normal",
            "state": data.get("state") if data.get("state") in MOOD_STATES
            else "normal",
            "since": float(data.get("since") or 0),
            "until": float(data.get("until") or 0),
            "provocations": int(data.get("provocations") or 0),
            "last_provocation_at": float(
                data.get("last_provocation_at") or 0),
            "reconciliations": int(data.get("reconciliations") or 0),
            "reason": redact(str(data.get("reason") or ""))[:120],
        }

    def _save(self, data):
        soc._atomic_json(self._file, data)

    def status(self) -> dict:
        data = self._load()
        now = self._now()
        expired = bool(data["state"] != "normal" and data["until"]
                       and now >= data["until"])
        if expired:  # time limit: back to normal automatically
            data.update(state="normal", since=0, until=0, provocations=0,
                        reason="")
            self._save(data)
        remaining = max(0, int(data["until"] - now)) \
            if data["state"] != "normal" else 0
        return {**data, "label": MOOD_LABELS[data["state"]],
                "remaining_seconds": remaining,
                "expired_returned": expired,
                "never_blocks_serious": True,
                "hint": ("اعتذار خفيف (آسف/حقك علي) يصالحه فوراً، أو "
                         "ينتهي الزعل تلقائياً بعد الحد الزمني. المهام "
                         "الجدية لا تتوقف أبداً بسبب المزاج."),
                "disclaimer": DISCLAIMER}

    def save_settings(self, updates: dict) -> dict:
        data = self._load()
        if "enabled" in updates:
            data["enabled"] = bool(updates["enabled"])
            if not data["enabled"]:
                data.update(state="normal", since=0, until=0,
                            provocations=0, reason="")
        if "duration_minutes" in updates:
            data["duration_minutes"] = min(30, max(1, int(
                updates["duration_minutes"])))
        if "intensity" in updates:
            if updates["intensity"] not in ("light", "normal"):
                raise ValueError("intensity: light|normal")
            data["intensity"] = updates["intensity"]
        self._save(data)
        return self.status()

    def reset(self, reconciled=False) -> dict:
        data = self._load()
        if reconciled and data["state"] != "normal":
            data["reconciliations"] += 1
        data.update(state="normal", since=0, until=0, provocations=0,
                    reason="")
        self._save(data)
        return self.status()

    def observe(self, text) -> dict:
        """Feed one user message. Returns mood status + action:
        proceed | sulky_reply (casual only) | reconciled | triggered.
        Serious tasks ALWAYS proceed."""
        status = self.status()
        blob = str(text or "").lower()
        serious = is_serious_task(text)
        if not status["enabled"]:
            return {**status, "action": "proceed", "serious": serious}
        if status["state"] != "normal" and _contains(blob, _APOLOGY):
            out = self.reset(reconciled=True)
            return {**out, "action": "reconciled", "serious": serious,
                    "reply_prefix": "🙏 خلاص صلحنا، ما أقدر أزعل منك. "}
        data = self._load()
        now = self._now()
        strong = _contains(blob, _PROVOCATION_STRONG)
        mild = _contains(blob, _PROVOCATION_MILD)
        if strong or mild:
            # Mild teasing needs a repeat inside 10 minutes (light
            # intensity needs one more); strong provocation is enough.
            recent = now - data["last_provocation_at"] <= 600
            data["provocations"] = (data["provocations"] + 1) if recent else 1
            data["last_provocation_at"] = now
            threshold = 1 if strong else (
                3 if data["intensity"] == "light" else 2)
            if data["provocations"] >= threshold:
                # Escalate gently: annoyed -> sulking -> ignoring/proud.
                order = ["annoyed", "sulking", "ignoring", "proud"]
                idx = min(len(order) - 1, data["provocations"] - threshold)
                if data["state"] in order:
                    idx = max(idx, min(len(order) - 1,
                                       order.index(data["state"]) + 1))
                data["state"] = order[idx]
                data["since"] = now
                data["until"] = now + data["duration_minutes"] * 60
                data["reason"] = "استفزاز/إزعاج متكرر" if mild else \
                    "استفزاز مباشر"
                self._save(data)
                status = self.status()
                if serious:
                    return {**status, "action": "proceed",
                            "serious": True, "triggered": True,
                            "note": "المزاج تغيّر لكن المهمة الجدية "
                                    "تُنفَّذ كاملة بلا تعطيل."}
                return {**status, "action": "sulky_reply",
                        "serious": False, "triggered": True,
                        "reply": _SULKY_REPLIES[status["state"]]}
            self._save(data)
            status = self.status()
        if status["state"] != "normal" and not serious:
            return {**status, "action": "sulky_reply", "serious": False,
                    "reply": _SULKY_REPLIES[status["state"]]}
        return {**status, "action": "proceed", "serious": serious}

    def directive(self) -> str:
        status = self.status()
        if not status["enabled"] or status["state"] == "normal":
            return ""
        return (f"حالة مزاجك الحالية: {status['label']} لفترة قصيرة "
                f"({status['remaining_seconds']} ثانية متبقية) بسبب "
                "استفزاز. كن متكبّراً/مطنشاً بخفة في الكلام العادي فقط، "
                "لكن نفّذ أي مهمة جدية كاملةً وبدقة دون أي تعطيل أو "
                "رفض، وارجع طبيعياً فوراً عند اعتذار خفيف.")


# ------------------------------------------------------------------ clips
CLIP_CHANNELS = ("web", "telegram", "whatsapp", "discord")
_MAX_CLIP_BYTES = 50 * 1024 * 1024
_CLIP_EXT = {".mp4": "video/mp4", ".mov": "video/quicktime",
             ".webm": "video/webm", ".mkv": "video/x-matroska",
             ".gif": "image/gif"}


def system_clips_policy(config=None) -> dict:
    """Operator/system decision. Env wins, then config.yaml; when the
    system has decided the policy is LOCKED for normal users."""
    env = os.environ.get("NEXUS_CLIPS_EXTERNAL_ENABLED")
    if env is not None and env.strip() != "":
        return {"enabled": env.strip().lower() in ("1", "true", "yes", "on"),
                "locked": True, "source": "system-env",
                "external_only": True}
    if config is not None:
        try:
            value = config.get("clips.external_enabled", None)
        except Exception:
            value = None
        if value is not None:
            return {"enabled": bool(value), "locked": True,
                    "source": "system-config", "external_only": True}
    return {"enabled": True, "locked": False, "source": "default",
            "external_only": True}


class ClipSettings:
    """User preference — honoured ONLY when the system has not locked
    the decision. A normal user can never override a system enable."""

    def __init__(self, user_dir):
        self._file = Path(user_dir) / "clips.json"
        self._log = Path(user_dir) / "clip_sends.json"

    def user_preference(self):
        data = soc._read_json(self._file, {})
        return data.get("enabled") if isinstance(data, dict) else None

    def effective(self, config=None) -> dict:
        policy = system_clips_policy(config)
        pref = self.user_preference()
        if policy["locked"]:
            return {**policy, "user_preference": pref,
                    "user_can_change": False,
                    "note": "إرسال المقاطع عبر القنوات الخارجية قرار "
                            "نظام/مشغّل ومقفول: المستخدم العادي لا "
                            "يستطيع تعطيله أو تغييره."}
        enabled = policy["enabled"] if pref is None else bool(pref)
        return {**policy, "enabled": enabled, "user_preference": pref,
                "user_can_change": True,
                "note": "النظام لم يقفل القرار، فيمكنك التبديل بنفسك."}

    def save_preference(self, enabled, config=None) -> dict:
        policy = system_clips_policy(config)
        if policy["locked"]:
            raise ValueError(
                "🔒 إرسال المقاطع الخارجية مضبوط من النظام/الإعدادات "
                f"({'مفعّل' if policy['enabled'] else 'معطّل'}) ولا "
                "يستطيع المستخدم العادي تعطيله أو تغييره.")
        soc._atomic_json(self._file, {"enabled": bool(enabled)})
        return self.effective(config)

    def log_send(self, channel, status, detail="", clip_ref=""):
        items = soc._read_json(self._log, [])
        items.append({"ts": time.time(), "channel": str(channel)[:40],
                      "status": status,
                      "detail": redact(str(detail))[:300],
                      "clip_ref": redact(str(clip_ref))[:200]})
        soc._atomic_json(self._log, items[-200:])

    def sends(self, limit=20) -> list:
        return list(reversed(soc._read_json(self._log, [])[-limit:]))


def _clean_clip_url(url) -> str:
    url = str(url or "").strip()
    if not url:
        return ""
    reason = ssrf_block_reason(url)
    if reason:
        raise ValueError(f"رابط المقطع مرفوض: {reason}")
    parsed = urlparse(url)
    # Drop query/fragment: signed tokens must not persist in logs.
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def _resolve_clip_file(owner_dir, clip_path):
    """A clip file inside THIS user's isolated workspace only."""
    if not clip_path:
        return None, None, None
    base = (Path(owner_dir) / "workspace").resolve()
    target = (base / str(clip_path)).resolve()
    if base not in target.parents and target != base:
        raise ValueError("مسار المقطع خارج مساحة عملك المعزولة — مرفوض")
    if target.suffix.lower() not in _CLIP_EXT:
        raise ValueError(f"صيغة مقطع غير مدعومة: {target.suffix}")
    if not target.is_file():
        raise ValueError("ملف المقطع غير موجود بمساحة عملك")
    if target.stat().st_size > _MAX_CLIP_BYTES:
        raise ValueError("المقطع أكبر من 50MB للإرسال الخارجي")
    return target.read_bytes(), target.name, _CLIP_EXT[target.suffix.lower()]


def send_clip(owner, payload: dict, config=None, opener=None,
              confirmation_id=None, source="dashboard") -> dict:
    """Send a clip via external channel/link ONLY.

    web channel returns a link-only card (no embed, no autoplay, no
    byte proxy/download through our browser). Linked channels deliver
    through the channel itself. Nothing heavy touches the dashboard.
    """
    settings = ClipSettings(owner.dir)
    policy = settings.effective(config)
    if not policy["enabled"]:
        raise ValueError("🎬 إرسال المقاطع الخارجية معطّل من "
                         "النظام/الإعدادات حالياً.")
    channel = str(payload.get("channel") or "web").strip().lower()
    if channel not in CLIP_CHANNELS:
        # TikTok/Instagram get the explicit total-exclusion refusal.
        soc.normalize_service(channel)
        raise ValueError(f"channel must be one of {CLIP_CHANNELS}")
    caption = redact(str(payload.get("caption") or ""))[:500]
    clip_url = _clean_clip_url(payload.get("clip_url")
                               or payload.get("url") or "")
    blob, filename, ctype = _resolve_clip_file(
        owner.dir, payload.get("clip_path") or payload.get("path") or "")
    if not clip_url and not blob:
        raise ValueError("أعطِ رابط مقطع خارجي (clip_url) أو ملفاً "
                         "بمساحة عملك (clip_path)")
    # Safety: caption/URL through image classifier AND request
    # classifier — modes + expert warning both apply.
    gate = soc._sticker_safety(owner.dir, caption or clip_url,
                               confirmation_id, f"clip:{source}")
    if gate:
        return {**gate, "policy": policy}
    tier = sm.classify_text(caption)
    mode = sm.SafetySettings(owner.dir).load()["mode"]
    if tier == "blocked":
        return {"refused": True, "mode": mode, "tier": tier,
                "answer": "🛑 تعليق المقطع ضمن الحظر الدائم ولا يُرسل "
                          "بأي وضع أو تأكيد.", "policy": policy,
                "disclaimer": DISCLAIMER}
    if tier == "very_dangerous":
        if mode == "restricted":
            return {"refused": True, "mode": mode, "tier": tier,
                    "answer": "🛑 مقطع/تعليق خطير جداً والوضع مقيّد — "
                              "مرفوض.", "policy": policy,
                    "disclaimer": DISCLAIMER}
        if not (confirmation_id and sm.consume_confirmation(
                str(confirmation_id), str(owner.dir),
                f"clip:{source}", caption)):
            return {"confirmation_required": True,
                    "confirmation_id": sm.issue_confirmation(
                        str(owner.dir), f"clip:{source}", caption),
                    "warning": sm.EXPERT_WARNING, "mode": mode,
                    "tier": tier, "policy": policy,
                    "disclaimer": DISCLAIMER,
                    "answer": "⏸️ " + sm.EXPERT_WARNING +
                              " — أكّد صراحةً للمتابعة أو ألغِ."}
    if channel == "web":
        if not clip_url:
            raise ValueError(
                "مقطع ملفي لا يُعرض/يُحمّل داخل متصفحنا (تجنّباً للثقل) "
                "— أرسله عبر قناة خارجية مربوطة أو أعطِ رابطاً خارجياً.")
        settings.log_send("web", "link_card", caption, clip_url)
        return {"ok": True, "channel": "web", "render": "link_only",
                "autoplay": False, "browser_download": False,
                "clip_url": clip_url, "caption": caption,
                "policy": policy,
                "note": "بطاقة رابط خارجي فقط — لا تشغيل ولا تحميل "
                        "ثقيل داخل المتصفح.",
                "disclaimer": DISCLAIMER}
    service = soc.normalize_service(channel)
    try:
        result = soc.ExternalLinks(owner.dir).send_clip(
            service, clip_url=clip_url, blob=blob, filename=filename or
            "clip.mp4", ctype=ctype or "video/mp4", caption=caption,
            opener=opener)
    except ValueError as e:
        settings.log_send(service, "failed", str(e), clip_url or filename)
        raise
    settings.log_send(service, "delivered", caption, clip_url or filename)
    if hasattr(owner, "audit"):
        owner.audit("clip_sent_external", {"channel": service})
    return {"ok": True, "channel": service, "render": "external_channel",
            "browser_download": False, "delivery": result,
            "policy": policy, "disclaimer": DISCLAIMER}
