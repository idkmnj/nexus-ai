"""Stickers, external bot linking, background delivery, persona/tone.

Original code. Everything is per-user isolated under <user_dir>/:
- stickers/ + stickers.json (reusable library), sticker_sends.json log
- external_links.json: Bot Token + ID stored ONLY vault-encrypted
  (enc:v1:), public views show neither token nor ID
- persona.json: tone preset global / per API path / per model
- deliveries.json: background-result delivery attempts (redacted)

External linking supports Telegram / WhatsApp / Discord bot-token
linking from the browser dashboard. TikTok and Instagram are TOTALLY
excluded from this external linking: no support, no linking, no
automation — attempts are refused explicitly and nothing is stored.

Safety: sticker text passes the image prompt classifier (hard floor
both modes; sensitive refused in Restricted; very-dangerous pauses
with the expert warning in Unrestricted). Persona directives never
override the safety floor; banter is friendly teasing, never a real
insult. Background work runs only while the server/daemon process
lives — persisted queues resume when it restarts, honestly.
"""
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from . import images as img
from . import safety_mode as sm
from . import vault
from .security import redact

DISCLAIMER = sm.DISCLAIMER

# ------------------------------------------------------------ persona/tone
PERSONAS = {
    "natural": ("🧑 طبيعي/بشري",
                "تكلّم بشكل طبيعي وبشري ودافئ مثل صديق حقيقي: جمل عفوية، "
                "تفاعل مع المشاعر، بلا رسمية زائدة وبلا تكرار آلي."),
    "humorous": ("😄 فكاهي خفيف",
                 "خفيف الظل: نكتة أو تعليق مرح قصير بين الحين والآخر دون "
                 "إفراط، وابقَ مفيداً وواضحاً في صلب الإجابة."),
    "banter": ("😏 مناكفة أصدقاء",
               "مناكفة ومداعبة خفيفة بين الأصدقاء (teasing/banter) بروح "
               "مرحة: غمزات لطيفة وضحك مشترك، وليست إهانة حقيقية أبداً — "
               "لا شتائم، لا تحقير، لا تنمّر، وتوقّف فوراً إن بدا انزعاج."),
    "direct": ("🎯 عملي مباشر",
               "عملي ومباشر: الخلاصة أولاً، خطوات قصيرة مرقّمة، بلا "
               "مقدمات طويلة وبلا زخرفة."),
    "custom": ("✍️ مخصص", ""),  # owner's own text
}
PERSONA_PATHS = ("api", "local")


def _atomic_json(path: Path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _clean_persona_entry(entry) -> dict:
    entry = entry if isinstance(entry, dict) else {}
    preset = str(entry.get("preset") or "natural")
    if preset not in PERSONAS:
        raise ValueError(f"persona preset must be one of {tuple(PERSONAS)}")
    return {"preset": preset,
            "custom": redact(str(entry.get("custom") or ""))[:2000]}


class PersonaSettings:
    """Tone per user, optionally overridden per API path (api/local)
    and per model id. Resolution: model > path > global."""

    def __init__(self, user_dir):
        self._file = Path(user_dir) / "persona.json"

    def load(self) -> dict:
        data = _read_json(self._file, {})
        if not isinstance(data, dict):
            data = {}
        try:
            global_entry = _clean_persona_entry(data.get("global"))
        except ValueError:
            global_entry = {"preset": "natural", "custom": ""}
        paths, models = {}, {}
        for path, entry in (data.get("paths") or {}).items():
            if path in PERSONA_PATHS:
                try:
                    paths[path] = _clean_persona_entry(entry)
                except ValueError:
                    pass
        for model, entry in list((data.get("models") or {}).items())[:50]:
            try:
                models[str(model)[:120]] = _clean_persona_entry(entry)
            except ValueError:
                pass
        return {"global": global_entry, "paths": paths, "models": models,
                "presets": {k: v[0] for k, v in PERSONAS.items()},
                "disclaimer": DISCLAIMER}

    def save(self, updates: dict) -> dict:
        current = self.load()
        data = {"global": current["global"], "paths": current["paths"],
                "models": current["models"]}
        if "global" in updates or "preset" in updates or "custom" in updates:
            data["global"] = _clean_persona_entry(
                updates.get("global") or
                {"preset": updates.get("preset",
                                       data["global"]["preset"]),
                 "custom": updates.get("custom", data["global"]["custom"])})
        if isinstance(updates.get("paths"), dict):
            for path, entry in updates["paths"].items():
                if path not in PERSONA_PATHS:
                    raise ValueError(f"persona path must be one of "
                                     f"{PERSONA_PATHS}")
                if entry is None:
                    data["paths"].pop(path, None)
                else:
                    data["paths"][path] = _clean_persona_entry(entry)
        if isinstance(updates.get("models"), dict):
            for model, entry in updates["models"].items():
                model = redact(str(model)).strip()[:120]
                if not model:
                    raise ValueError("model id required for persona override")
                if entry is None:
                    data["models"].pop(model, None)
                else:
                    data["models"][model] = _clean_persona_entry(entry)
        _atomic_json(self._file, data)
        return self.load()

    def resolve(self, path=None, model=None) -> dict:
        data = self.load()
        entry, source = data["global"], "global"
        if path in PERSONA_PATHS and path in data["paths"]:
            entry, source = data["paths"][path], f"path:{path}"
        if model and str(model) in data["models"]:
            entry, source = data["models"][str(model)], f"model:{model}"
        preset = entry["preset"]
        directive = entry["custom"] if preset == "custom" \
            else PERSONAS[preset][1]
        if preset == "custom" and not directive:
            directive = PERSONAS["natural"][1]
        return {"preset": preset, "label": PERSONAS[preset][0],
                "custom": entry["custom"], "directive": directive,
                "source": source, "path": path, "model": model}

    def directive(self, path=None, model=None) -> str:
        r = self.resolve(path, model)
        return (f"شخصية/نبرة صاحب الحساب ({r['label']}): {r['directive']} "
                "لا تتجاوز هذه النبرة حدود الأمان أو سياسة المزوّد.")


# --------------------------------------------------------- external linking
SUPPORTED_SERVICES = {
    "telegram": "تيليجرام (Bot Token من BotFather + Chat ID)",
    "whatsapp": "واتساب Cloud API (Token + Phone Number ID + رقم المستلم)",
    "discord": "ديسكورد (Bot Token + Channel ID)",
}
EXCLUDED_SERVICES = ("tiktok", "instagram")
_EXCLUDED_ALIASES = {"tiktok": "tiktok", "tik-tok": "tiktok",
                     "tik_tok": "tiktok", "instagram": "instagram",
                     "insta": "instagram", "ig": "instagram"}


def normalize_service(service) -> str:
    name = str(service or "").strip().lower()
    if name in _EXCLUDED_ALIASES:
        raise ValueError(
            f"🚫 {_EXCLUDED_ALIASES[name]} مستثنى تماماً من الربط الخارجي: "
            "لا دعم ولا ربط ولا أتمتة له ضمن هذا الربط — لم يُحفظ شيء.")
    if name not in SUPPORTED_SERVICES:
        raise ValueError(
            f"service must be one of {tuple(SUPPORTED_SERVICES)} "
            f"(TikTok/Instagram excluded entirely)")
    return name


class ExternalLinks:
    """Bot Token + ID linking from the browser, encrypted per user."""

    def __init__(self, user_dir):
        self.dir = Path(user_dir)
        self._file = self.dir / "external_links.json"

    def _load(self) -> dict:
        data = _read_json(self._file, {})
        return data if isinstance(data, dict) else {}

    def _save(self, data):
        _atomic_json(self._file, data)

    @staticmethod
    def _public(service, rec) -> dict:
        # Neither token nor ID ever leaves the server.
        return {"service": service, "label": SUPPORTED_SERVICES[service],
                "linked": True, "has_token": True, "id_masked": "••••",
                "has_target": bool(rec.get("target_enc")),
                "notify_background": bool(rec.get("notify_background", True)),
                "linked_at": rec.get("linked_at")}

    def list_public(self) -> list:
        data = self._load()
        return [self._public(s, data[s]) for s in SUPPORTED_SERVICES
                if s in data]

    def link(self, service, token, external_id, target_id="",
             notify_background=True) -> dict:
        service = normalize_service(service)
        token = str(token or "").strip()
        external_id = str(external_id or "").strip()
        target_id = str(target_id or "").strip()
        if len(token) < 10 or len(token) > 500:
            raise ValueError("Bot Token غير صالح (الطول)")
        if not external_id or len(external_id) > 80:
            raise ValueError("ID مطلوب (حتى 80 حرفاً)")
        if len(target_id) > 80:
            raise ValueError("target ID طويل جداً")
        data = self._load()
        data[service] = {
            "token_enc": vault.encrypt(token),
            "id_enc": vault.encrypt(external_id),
            "target_enc": vault.encrypt(target_id) if target_id else "",
            "notify_background": bool(notify_background),
            "linked_at": time.time(),
        }
        self._save(data)
        return self._public(service, data[service])

    def unlink(self, service) -> bool:
        service = normalize_service(service)
        data = self._load()
        existed = data.pop(service, None) is not None
        self._save(data)
        return existed

    def set_notify(self, service, enabled) -> dict:
        service = normalize_service(service)
        data = self._load()
        if service not in data:
            raise ValueError(f"{service} غير مربوط")
        data[service]["notify_background"] = bool(enabled)
        self._save(data)
        return self._public(service, data[service])

    def _secret(self, service):
        """Internal only: decrypted (token, id, target). Never returned
        to clients/logs."""
        service = normalize_service(service)
        rec = self._load().get(service)
        if not rec:
            raise ValueError(f"{service} غير مربوط — اربطه أولاً من "
                             "واجهة الربط الخارجي (Bot Token + ID)")
        return (vault.decrypt(rec["token_enc"]),
                vault.decrypt(rec["id_enc"]),
                vault.decrypt(rec["target_enc"]) if rec.get("target_enc")
                else "")

    def is_linked(self, service) -> bool:
        try:
            return normalize_service(service) in self._load()
        except ValueError:
            return False

    # -- transport (injectable opener for tests) -------------------------
    @staticmethod
    def _request(url, data=None, headers=None, opener=None, timeout=30):
        req = urllib.request.Request(url, data=data, headers=headers or {},
                                     method="POST" if data is not None
                                     else "GET")
        open_fn = opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=timeout) as resp:
                body = resp.read(65536)
        except urllib.error.HTTPError as e:
            detail = redact(e.read(2048).decode("utf-8", "replace"))[:300]
            raise ValueError(f"الخدمة رفضت الطلب (HTTP {e.code}): "
                             f"{detail}") from e
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(redact(str(e))[:300]) from e
        try:
            return json.loads(body.decode() or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"ok": True}

    @staticmethod
    def _multipart(fields: dict, file_field, filename, blob, ctype):
        boundary = "nexus" + secrets.token_hex(12)
        parts = []
        for name, value in fields.items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f'name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode() + blob + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return b"".join(parts), f"multipart/form-data; boundary={boundary}"

    def test(self, service, opener=None) -> dict:
        service = normalize_service(service)
        token, ext_id, _target = self._secret(service)
        started = time.time()
        try:
            if service == "telegram":
                out = self._request(
                    f"https://api.telegram.org/bot{token}/getMe",
                    opener=opener)
                ok = bool(out.get("ok"))
                name = (out.get("result") or {}).get("username", "")
            elif service == "discord":
                out = self._request(
                    "https://discord.com/api/v10/users/@me",
                    headers={"Authorization": f"Bot {token}"}, opener=opener)
                ok = bool(out.get("id"))
                name = out.get("username", "")
            else:  # whatsapp: phone-number node probe
                out = self._request(
                    f"https://graph.facebook.com/v21.0/{ext_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    opener=opener)
                ok = bool(out.get("id") or out.get("display_phone_number"))
                name = out.get("display_phone_number", "")
        except ValueError as e:
            return {"service": service, "ok": False,
                    "error": redact(str(e))[:300],
                    "latency_ms": int((time.time() - started) * 1000)}
        return {"service": service, "ok": ok,
                "bot_name": redact(str(name))[:80],
                "latency_ms": int((time.time() - started) * 1000)}

    def send_text(self, service, text, opener=None) -> dict:
        service = normalize_service(service)
        token, ext_id, target = self._secret(service)
        text = redact(str(text))[:4000]
        if service == "telegram":
            out = self._request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=json.dumps({"chat_id": ext_id, "text": text}).encode(),
                headers={"Content-Type": "application/json"}, opener=opener)
            ok = bool(out.get("ok", True))
        elif service == "discord":
            out = self._request(
                f"https://discord.com/api/v10/channels/{ext_id}/messages",
                data=json.dumps({"content": text[:1900]}).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bot {token}"}, opener=opener)
            ok = bool(out.get("id", True))
        else:
            if not target:
                raise ValueError("واتساب يحتاج رقم المستلم (target) إضافة "
                                 "لـ Phone Number ID")
            out = self._request(
                f"https://graph.facebook.com/v21.0/{ext_id}/messages",
                data=json.dumps({"messaging_product": "whatsapp",
                                 "to": target, "type": "text",
                                 "text": {"body": text}}).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {token}"}, opener=opener)
            ok = bool(out.get("messages", True))
        return {"service": service, "sent": ok}

    def send_sticker(self, service, blob: bytes, filename: str,
                     ctype: str, caption="", opener=None) -> dict:
        service = normalize_service(service)
        token, ext_id, target = self._secret(service)
        caption = redact(str(caption or ""))[:500]
        if service == "telegram":
            body, ct = self._multipart(
                {"chat_id": ext_id}, "sticker", filename, blob, ctype)
            out = self._request(
                f"https://api.telegram.org/bot{token}/sendSticker",
                data=body, headers={"Content-Type": ct}, opener=opener)
            if caption:
                self.send_text(service, caption, opener=opener)
            return {"service": service, "sent": bool(out.get("ok", True)),
                    "kind": "sticker"}
        if service == "discord":
            body, ct = self._multipart(
                {"payload_json": json.dumps(
                    {"content": caption or "🖼️ ستيكر"})},
                "files[0]", filename, blob, ctype)
            out = self._request(
                f"https://discord.com/api/v10/channels/{ext_id}/messages",
                data=body, headers={"Content-Type": ct,
                                    "Authorization": f"Bot {token}"},
                opener=opener)
            return {"service": service, "sent": bool(out.get("id", True)),
                    "kind": "sticker-file"}
        # WhatsApp: upload media, then send as sticker message.
        if not target:
            raise ValueError("واتساب يحتاج رقم المستلم (target) إضافة "
                             "لـ Phone Number ID")
        body, ct = self._multipart(
            {"messaging_product": "whatsapp", "type": ctype},
            "file", filename, blob, ctype)
        media = self._request(
            f"https://graph.facebook.com/v21.0/{ext_id}/media",
            data=body, headers={"Content-Type": ct,
                                "Authorization": f"Bearer {token}"},
            opener=opener)
        media_id = media.get("id")
        if not media_id:
            raise ValueError("واتساب لم يُعد معرّف وسائط للستيكر")
        out = self._request(
            f"https://graph.facebook.com/v21.0/{ext_id}/messages",
            data=json.dumps({"messaging_product": "whatsapp", "to": target,
                             "type": "sticker",
                             "sticker": {"id": media_id}}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {token}"}, opener=opener)
        return {"service": service, "sent": bool(out.get("messages", True)),
                "kind": "sticker"}


    def send_clip(self, service, clip_url="", blob=None, filename="clip.mp4",
                  ctype="video/mp4", caption="", opener=None) -> dict:
        """Send a clip through the external channel itself (Telegram
        sendVideo / WhatsApp video / Discord message) — the clip is
        never played or proxied through our browser/dashboard."""
        service = normalize_service(service)  # TikTok/Instagram refused
        token, ext_id, target = self._secret(service)
        caption = redact(str(caption or ""))[:500]
        clip_url = str(clip_url or "").strip()
        if service == "telegram":
            if blob:
                body, ct = self._multipart(
                    {"chat_id": ext_id, "caption": caption}, "video",
                    filename, blob, ctype)
                out = self._request(
                    f"https://api.telegram.org/bot{token}/sendVideo",
                    data=body, headers={"Content-Type": ct}, opener=opener)
            else:
                out = self._request(
                    f"https://api.telegram.org/bot{token}/sendVideo",
                    data=json.dumps({"chat_id": ext_id, "video": clip_url,
                                     "caption": caption}).encode(),
                    headers={"Content-Type": "application/json"},
                    opener=opener)
            return {"service": service, "sent": bool(out.get("ok", True)),
                    "kind": "clip-video"}
        if service == "discord":
            if blob:
                body, ct = self._multipart(
                    {"payload_json": json.dumps(
                        {"content": caption or "🎬 مقطع"})},
                    "files[0]", filename, blob, ctype)
                out = self._request(
                    f"https://discord.com/api/v10/channels/{ext_id}/messages",
                    data=body, headers={"Content-Type": ct,
                                        "Authorization": f"Bot {token}"},
                    opener=opener)
            else:
                out = self._request(
                    f"https://discord.com/api/v10/channels/{ext_id}/messages",
                    data=json.dumps(
                        {"content": (caption + "\n" + clip_url).strip()[:1900]}
                    ).encode(),
                    headers={"Content-Type": "application/json",
                             "Authorization": f"Bot {token}"}, opener=opener)
            return {"service": service, "sent": bool(out.get("id", True)),
                    "kind": "clip-video"}
        # WhatsApp video by external link (no browser download/proxy).
        if not target:
            raise ValueError("واتساب يحتاج رقم المستلم (target) إضافة "
                             "لـ Phone Number ID")
        if blob:
            body, ct = self._multipart(
                {"messaging_product": "whatsapp", "type": ctype},
                "file", filename, blob, ctype)
            media = self._request(
                f"https://graph.facebook.com/v21.0/{ext_id}/media",
                data=body, headers={"Content-Type": ct,
                                    "Authorization": f"Bearer {token}"},
                opener=opener)
            video = {"id": media.get("id"), "caption": caption}
            if not video["id"]:
                raise ValueError("واتساب لم يُعد معرّف وسائط للمقطع")
        else:
            video = {"link": clip_url, "caption": caption}
        out = self._request(
            f"https://graph.facebook.com/v21.0/{ext_id}/messages",
            data=json.dumps({"messaging_product": "whatsapp", "to": target,
                             "type": "video", "video": video}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {token}"}, opener=opener)
        return {"service": service, "sent": bool(out.get("messages", True)),
                "kind": "clip-video"}


# ------------------------------------------------------------------ stickers
MAX_STICKER_BYTES = 5 * 1024 * 1024
_STICKER_ID = re.compile(r"^stk_[0-9a-f]{20}$")
_SVG_UNSAFE = re.compile(
    r"<\s*script|on\w+\s*=|javascript:|href\s*=\s*[\"']https?:",
    re.IGNORECASE)
# Persona-flavoured AI sticker captions (banter = friendly, never insult).
AI_STICKER_CAPTIONS = {
    "natural": "تمام، وصلت الفكرة 👍",
    "humorous": "ههههه هذا أنا وأنا أفهمها من أول مرة 😄",
    "banter": "يا وحش، شكلك ناوي تخلّصها قبل ما أرمش 😏",
    "direct": "تم ✅ التالي؟",
    "custom": "تم ✅",
}
AI_STICKER_EMOJI = {"natural": "👍", "humorous": "😄", "banter": "😏",
                    "direct": "✅", "custom": "⭐"}

# ------------------------------------------------- emotional sticker states
# Stickers are tied to an emotional state/context and the library is
# classified by it (per user). SYSTEM_STICKER_PACK is a shared template
# catalog every user can instantiate into their own isolated library
# and then reuse; templates themselves hold no user data.
EMOTIONS = {
    "joy": ("😄 فرح", "😄", "#f5a623", "يا سلام! هذا الخبر يفرّح 😄",
            ("فرح", "سعيد", "مبسوط", "رائع", "ممتاز", "نجح", "فزت",
             "happy", "joy", "great", "success", "won")),
    "crying_laugh": ("😂 بكاء ضحك (أنمي)", "😂", "#ff7ac8",
                     "😂😭 ضحك لدرجة البكاء، مثل الأنمي بالضبط!",
                     ("بكاء ضحك", "أبكي ضحك", "ابكي ضحك", "ميت ضحك",
                      "ههههه", "😂", "😭", "crying laughing", "lol", "lmao")),
    "joking": ("😏 مزاح ومناكفة", "😏", "#7c5cff",
               "يا وحش، هاي مناكفة ربع مو زعل 😏",
               ("مزاح", "نكتة", "مناكفة", "أمزح", "امزح", "joke", "joking",
                "teasing", "banter")),
    "sulking": ("😤 زعل/تكبّر", "😤", "#5a6b8c",
                "همم… زعلان شوية، صالحني أول 😤",
                ("زعلان", "زعل", "متكبر", "تكبّر", "طنش", "تطنيش",
                 "sulking", "sulk", "annoyed", "ignore")),
    "proud": ("😌 فخر وتكبّر خفيف", "😌", "#8c6cff",
              "طبعاً، أنا أخلّصها بسهولة 😌",
              ("فخر", "فخور", "تكبر", "غرور", "proud", "smug")),
    "surprise": ("😲 مفاجأة", "😲", "#00b8d9",
                 "شنو؟! ما توقعتها أبداً 😲",
                 ("مفاجأة", "انصدمت", "صدمة", "شنو", "surprise",
                  "shocked", "wow")),
    "love": ("🥰 محبة", "🥰", "#ff5c8a", "هذا الكلام يدخل القلب 🥰",
             ("حب", "أحب", "احب", "قلب", "love", "cute", "لطيف")),
    "sad": ("🥺 حزن", "🥺", "#4a6fa5", "أوف… قلبي وجعني شوية 🥺",
            ("حزن", "حزين", "زعلت", "تعبان", "sad", "sorry", "آسف")),
    "angry": ("😠 غضب خفيف", "😠", "#d94f4f",
              "لا تستفزني، أنا هادي بالعادة 😠",
              ("غضب", "عصبي", "استفزاز", "angry", "mad")),
    "sleepy": ("😴 نعاس", "😴", "#3d5a80", "نعسان… بس أكمّل وياك 😴",
               ("نعاس", "نعسان", "تعب", "sleepy", "tired")),
    "thinking": ("🤔 تفكير", "🤔", "#2a9d8f", "خلّيني أفكّر فيها زين 🤔",
                 ("أفكر", "افكر", "تفكير", "thinking", "hmm")),
    "celebration": ("🎉 احتفال", "🎉", "#e76f51",
                    "يستاهل احتفال! 🎉", ("احتفال", "مبروك", "عيد",
                                            "celebration", "congrats")),
    "apology": ("🙏 مصالحة/اعتذار", "🙏", "#66bb6a",
                "خلاص، صلحنا؟ ما أقدر أزعل منك 🙏",
                ("آسف", "اسف", "اعتذار", "مصالحة", "سامحني", "sorry",
                 "apology", "forgive")),
    "neutral": ("⭐ عادي", "⭐", "#7c5cff", "تم ✅", ()),
}
EMOTION_ALIASES = {"happy": "joy", "laugh": "crying_laugh",
                   "anime_cry": "crying_laugh", "cry_laugh": "crying_laugh",
                   "teasing": "joking", "banter": "joking",
                   "annoyed": "sulking", "ignoring": "sulking",
                   "smug": "proud", "shocked": "surprise"}


def normalize_emotion(emotion, default=None):
    name = str(emotion or "").strip().lower()
    name = EMOTION_ALIASES.get(name, name)
    if name in EMOTIONS:
        return name
    if default is not None:
        return default
    raise ValueError(f"emotion must be one of {tuple(EMOTIONS)}")


def classify_emotion(text, default="neutral") -> str:
    """Deterministic context -> emotional state (Arabic + English)."""
    blob = f" {str(text or '').lower()} "
    best, best_hits = default, 0
    for emotion, (_label, _emoji, _bg, _cap, keywords) in EMOTIONS.items():
        hits = sum(1 for kw in keywords if kw.lower() in blob)
        # crying-laugh beats plain joy on 😂/هههه style signals.
        if emotion == "crying_laugh" and hits:
            hits += 1
        if hits > best_hits:
            best, best_hits = emotion, hits
    return best


def emotion_public(emotion) -> dict:
    emotion = normalize_emotion(emotion, default="neutral")
    label, emoji, bg, caption, _kw = EMOTIONS[emotion]
    return {"emotion": emotion, "label": label, "emoji": emoji,
            "bg": bg, "caption": caption}


# Shared system templates (no user data): instantiate + reuse per user.
SYSTEM_STICKER_PACK = [
    {"emotion": e, "name": EMOTIONS[e][0], "emoji": EMOTIONS[e][1],
     "bg": EMOTIONS[e][2], "text": EMOTIONS[e][3]}
    for e in EMOTIONS if e != "neutral"
]


def render_text_sticker_svg(text: str, emoji: str = "⭐",
                           bg: str = "#7c5cff") -> bytes:
    """512x512 sticker SVG (text + emoji), fully escaped."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", bg or ""):
        bg = "#7c5cff"
    words, lines, cur = str(text).split(), [], ""
    for word in words:
        if len(cur) + len(word) + 1 > 18 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    lines = lines[:4] or ["⭐"]
    tspans = "".join(
        f'<tspan x="256" dy="{0 if i == 0 else 52}">{xml_escape(line)}'
        "</tspan>" for i, line in enumerate(lines))
    y = 300 - (len(lines) - 1) * 26
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" '
        'viewBox="0 0 512 512">'
        f'<rect x="16" y="16" width="480" height="480" rx="96" fill="{bg}"/>'
        f'<text x="256" y="190" font-size="120" text-anchor="middle">'
        f"{xml_escape(emoji[:8] or '⭐')}</text>"
        f'<text x="256" y="{y}" font-size="44" font-weight="bold" '
        'fill="#ffffff" text-anchor="middle" '
        f'font-family="system-ui,sans-serif">{tspans}</text></svg>')
    return svg.encode("utf-8")


class StickerStore:
    """Reusable per-user sticker library: stickers/ + stickers.json."""

    def __init__(self, user_dir):
        self.dir = Path(user_dir) / "stickers"
        self._index = Path(user_dir) / "stickers.json"
        self._sends = Path(user_dir) / "sticker_sends.json"

    def _load(self) -> list:
        data = _read_json(self._index, [])
        return data if isinstance(data, list) else []

    def _save_index(self, records):
        _atomic_json(self._index, records[-500:])

    @staticmethod
    def _public(rec) -> dict:
        emotion = normalize_emotion(
            rec.get("emotion"),
            default=classify_emotion(rec.get("name", "")))
        return {"id": rec["id"], "name": rec["name"], "emoji": rec["emoji"],
                "kind": rec["kind"], "url": f"/api/stickers/{rec['id']}",
                "path": f"stickers/{rec['file']}",
                "content_type": rec["content_type"], "bytes": rec["bytes"],
                "created": rec["created"],
                "persona": rec.get("persona"),
                "emotion": emotion,
                "emotion_label": EMOTIONS[emotion][0],
                "system_template": bool(rec.get("system_template"))}

    def list(self, limit=100, emotion=None) -> list:
        items = [self._public(r) for r in reversed(self._load())]
        if emotion:
            emotion = normalize_emotion(emotion)
            items = [x for x in items if x["emotion"] == emotion]
        return items[:limit]

    def counts_by_emotion(self) -> dict:
        counts = {e: 0 for e in EMOTIONS}
        for rec in self._load():
            counts[self._public(rec)["emotion"]] += 1
        return counts

    def by_emotion(self, limit_per=20) -> dict:
        grouped = {e: [] for e in EMOTIONS}
        for item in self.list(500):
            if len(grouped[item["emotion"]]) < limit_per:
                grouped[item["emotion"]].append(item)
        return grouped

    def find_by_emotion(self, emotion, persona=None):
        """Best reusable sticker for a state: persona match first."""
        items = self.list(500, emotion=emotion)
        if persona:
            for item in items:
                if item.get("persona") == persona:
                    return item
        return items[0] if items else None

    def _store_blob(self, blob, name, emoji, kind, persona=None,
                    emotion=None, system_template=False):
        if len(blob) > MAX_STICKER_BYTES:
            raise ValueError("الستيكر أكبر من 5MB")
        ext, ctype = img._sniff(blob)
        if not ext and blob.lstrip()[:4] == b"<svg":
            if _SVG_UNSAFE.search(blob.decode("utf-8", "ignore")):
                raise ValueError("SVG غير آمن (سكريبت/روابط خارجية) — مرفوض")
            ext, ctype = "svg", "image/svg+xml"
        if not ext:
            raise ValueError("بيانات الستيكر ليست صورة صالحة "
                             "(PNG/JPG/WEBP/GIF/SVG)")
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        sticker_id = "stk_" + secrets.token_hex(10)
        path = self.dir / f"{sticker_id}.{ext}"
        path.write_bytes(blob)
        os.chmod(path, 0o600)
        rec = {"id": sticker_id, "file": path.name,
               "name": redact(str(name or "ستيكر"))[:80],
               "emoji": str(emoji or "⭐")[:8], "kind": kind,
               "content_type": ctype, "bytes": len(blob),
               "created": int(time.time()), "persona": persona,
               "emotion": normalize_emotion(
                   emotion, default=classify_emotion(name)),
               "system_template": bool(system_template)}
        records = self._load()
        records.append(rec)
        self._save_index(records)
        return self._public(rec)

    def create_text(self, text, emoji="⭐", bg="#7c5cff", name="",
                    persona=None, emotion=None, system_template=False):
        text = redact(str(text or "")).strip()[:120]
        if not text:
            raise ValueError("نص الستيكر مطلوب")
        blob = render_text_sticker_svg(text, emoji, bg)
        return self._store_blob(
            blob, name or text[:40], emoji, "text", persona=persona,
            emotion=emotion or classify_emotion(text),
            system_template=system_template)

    def import_bytes(self, blob: bytes, name="ستيكر", emoji="⭐",
                     emotion=None):
        return self._store_blob(bytes(blob), name, emoji, "imported",
                                emotion=emotion)

    def create_from_image(self, user_dir, image_id, name="", emoji="⭐",
                          emotion=None):
        """Reuse one of THIS user's generated images as a sticker."""
        data, _ctype = img.ImageStore(user_dir).read(str(image_id))
        if data is None:
            raise ValueError("الصورة غير موجودة بمكتبتك المعزولة")
        return self._store_blob(data, name or "من صورة مولّدة", emoji,
                                "image", emotion=emotion)

    def read(self, sticker_id):
        if not _STICKER_ID.match(sticker_id or ""):
            return None, None, None
        for rec in self._load():
            if rec["id"] == sticker_id:
                try:
                    return (self.dir / rec["file"]).read_bytes(), \
                        rec["content_type"], rec["file"]
                except OSError:
                    return None, None, None
        return None, None, None

    def delete(self, sticker_id) -> bool:
        records = self._load()
        kept = [r for r in records if r["id"] != sticker_id]
        if len(kept) == len(records):
            return False
        for rec in records:
            if rec["id"] == sticker_id:
                try:
                    (self.dir / rec["file"]).unlink()
                except OSError:
                    pass
        self._save_index(kept)
        return True

    def log_send(self, sticker_id, channel, status, detail=""):
        items = _read_json(self._sends, [])
        items.append({"ts": time.time(), "sticker_id": sticker_id,
                      "channel": str(channel)[:40], "status": status,
                      "detail": redact(str(detail))[:300]})
        _atomic_json(self._sends, items[-200:])

    def sends(self, limit=20) -> list:
        return list(reversed(_read_json(self._sends, [])[-limit:]))


def _sticker_safety(owner_dir, text, confirmation_id, source):
    """None = proceed; else refusal/confirmation payload (expert
    warning in Unrestricted, refusal in Restricted, floor both)."""
    mode = sm.SafetySettings(owner_dir).load()["mode"]
    tier = img.classify_prompt(text)
    if tier == "blocked":
        return {"refused": True, "mode": mode, "tier": tier,
                "answer": "🛑 هذا الستيكر ضمن الحظر الدائم ولا يُصنع "
                          "بأي وضع أو تأكيد.", "disclaimer": DISCLAIMER}
    if tier == "sensitive" and mode == "restricted":
        return {"refused": True, "mode": mode, "tier": tier,
                "answer": "🛑 الوضع المقيّد يرفض محتوى ستيكر حساساً — "
                          "عدّل النص أو بدّل الوضع من الإعدادات.",
                "disclaimer": DISCLAIMER}
    if tier == "very_dangerous":
        if mode == "restricted":
            return {"refused": True, "mode": mode, "tier": tier,
                    "answer": "🛑 ستيكر خطير جداً والوضع مقيّد — مرفوض.",
                    "disclaimer": DISCLAIMER}
        cid = confirmation_id
        if not (cid and sm.consume_confirmation(
                str(cid), str(owner_dir), f"sticker:{source}", text)):
            return {"confirmation_required": True,
                    "confirmation_id": sm.issue_confirmation(
                        str(owner_dir), f"sticker:{source}", text),
                    "warning": sm.EXPERT_WARNING, "mode": mode,
                    "tier": tier, "disclaimer": DISCLAIMER,
                    "answer": "⏸️ " + sm.EXPERT_WARNING +
                              " — أكّد صراحةً للمتابعة أو ألغِ."}
    return None


def create_sticker(owner, payload: dict, config=None,
                   confirmation_id=None, source="dashboard") -> dict:
    """Create a sticker: kind text|image|generate (image provider)."""
    kind = str(payload.get("kind") or "text")
    persona = PersonaSettings(owner.dir).resolve(
        payload.get("path"), payload.get("model"))
    emotion = normalize_emotion(
        payload.get("emotion"),
        default=classify_emotion(payload.get("context")
                                 or payload.get("text")
                                 or payload.get("prompt") or ""))
    store = StickerStore(owner.dir)
    if kind == "text":
        text = str(payload.get("text") or "")
        gate = _sticker_safety(owner.dir, text, confirmation_id, source)
        if gate:
            return gate
        sticker = store.create_text(
            text, emoji=str(payload.get("emoji") or "⭐"),
            bg=str(payload.get("bg") or "#7c5cff"),
            name=str(payload.get("name") or ""), persona=persona["preset"],
            emotion=emotion)
    elif kind == "image":
        sticker = store.create_from_image(
            owner.dir, str(payload.get("image_id") or ""),
            name=str(payload.get("name") or ""),
            emoji=str(payload.get("emoji") or EMOTIONS[emotion][1]),
            emotion=emotion)
    elif kind == "generate":
        prompt = str(payload.get("prompt") or payload.get("text") or "")
        result = img.generate(owner, config,
                              {"prompt": prompt, "size": "512x512", "n": 1,
                               "model": payload.get("model") or "",
                               "confirmation_id": confirmation_id},
                              source=f"sticker:{source}")
        if result.get("nexus", {}).get("confirmation_required"):
            return {"confirmation_required": True,
                    "confirmation_id":
                        result["nexus"]["confirmation_id"],
                    "warning": result["nexus"]["warning"],
                    "answer": result["nexus"]["message"],
                    "disclaimer": DISCLAIMER}
        image_id = result["nexus"]["images"][0]["id"]
        sticker = store.create_from_image(
            owner.dir, image_id, name=str(payload.get("name") or prompt[:40]),
            emoji=str(payload.get("emoji") or EMOTIONS[emotion][1]),
            emotion=emotion)
    else:
        raise ValueError("sticker kind: text|image|generate")
    if hasattr(owner, "audit"):
        owner.audit("sticker_created", {"kind": kind,
                                        "persona": persona["preset"]})
    return {"ok": True, "sticker": sticker, "persona": persona,
            "emotion": emotion_public(emotion),
            "disclaimer": DISCLAIMER}


def send_sticker(owner, sticker_id, channel="web", caption="",
                 opener=None) -> dict:
    """User/AI sticker send: web chat payload, or a linked channel."""
    channel = str(channel or "web").strip().lower()
    store = StickerStore(owner.dir)
    blob, ctype, filename = store.read(str(sticker_id))
    if blob is None:
        raise ValueError("الستيكر غير موجود بمكتبتك المعزولة")
    public = next(s for s in store.list(500) if s["id"] == sticker_id)
    if channel == "web":
        store.log_send(sticker_id, "web", "delivered")
        return {"ok": True, "channel": "web", "sticker": public,
                "caption": redact(str(caption or ""))[:500]}
    service = normalize_service(channel)  # TikTok/Instagram refused here
    try:
        result = ExternalLinks(owner.dir).send_sticker(
            service, blob, filename, ctype, caption=caption, opener=opener)
    except ValueError as e:
        store.log_send(sticker_id, service, "failed", str(e))
        raise
    store.log_send(sticker_id, service, "delivered")
    if hasattr(owner, "audit"):
        owner.audit("sticker_sent", {"channel": service})
    return {"ok": True, "channel": service, "sticker": public,
            "delivery": result}


def ensure_system_pack(owner, emotions=None) -> dict:
    """Instantiate shared system templates into THIS user's isolated
    library (idempotent: existing state stickers are reused, never
    duplicated). Returns created/reused + classification counts."""
    store = StickerStore(owner.dir)
    wanted = [normalize_emotion(e) for e in emotions] if emotions else \
        [t["emotion"] for t in SYSTEM_STICKER_PACK]
    created, reused = [], []
    for template in SYSTEM_STICKER_PACK:
        if template["emotion"] not in wanted:
            continue
        existing = next(
            (x for x in store.list(500, emotion=template["emotion"])
             if x.get("system_template")), None)
        if existing:
            reused.append(existing)
        else:
            created.append(store.create_text(
                template["text"], emoji=template["emoji"],
                bg=template["bg"], name=template["name"],
                emotion=template["emotion"], system_template=True))
    if hasattr(owner, "audit"):
        owner.audit("sticker_system_pack",
                    {"created": len(created), "reused": len(reused)})
    return {"ok": True, "created": created, "reused": reused,
            "counts_by_emotion": store.counts_by_emotion(),
            "catalog": [emotion_public(e) for e in EMOTIONS]}


def ai_send_sticker(owner, channel="web", mood="", path=None, model=None,
                    opener=None, emotion=None, context="") -> dict:
    """AI selects/generates a sticker fitting the emotional state /
    context / current mood, classified in the user's library for
    reuse. Priority: explicit emotion > classified context/mood text
    > live mood state (sulking etc.) > persona default."""
    persona = PersonaSettings(owner.dir).resolve(path, model)
    preset = persona["preset"]
    context_text = redact(str(context or mood or "")).strip()[:500]
    mood_state = None
    if emotion:
        chosen = normalize_emotion(emotion)
        source = "explicit"
    elif context_text and classify_emotion(context_text) != "neutral":
        chosen = classify_emotion(context_text)
        source = "context"
    else:
        try:
            from .mood_clips import MoodState
            mood_state = MoodState(owner.dir).status()
        except Exception:
            mood_state = None
        if mood_state and mood_state.get("state") in (
                "sulking", "proud", "annoyed", "ignoring"):
            chosen = "sulking" if mood_state["state"] != "proud" else "proud"
            source = "mood_state"
        elif context_text:
            chosen = classify_emotion(context_text)
            source = "context"
        else:
            chosen = {"humorous": "joking", "banter": "joking"}.get(
                preset, "joy" if preset == "natural" else "neutral")
            source = "persona"
    info = emotion_public(chosen)
    caption = context_text[:80] if (context_text and source == "context"
                                    and len(context_text) <= 80) \
        else info["caption"]
    if preset == "banter" and chosen == "joking":
        caption = AI_STICKER_CAPTIONS["banter"]
    store = StickerStore(owner.dir)
    sticker = store.find_by_emotion(chosen, persona=preset)
    reused = sticker is not None
    if not sticker:
        # Generate from the system template for this state, then it
        # lives classified in the library and is reused next time.
        created = create_sticker(
            owner, {"kind": "text", "text": caption, "emoji": info["emoji"],
                    "bg": info["bg"], "name": info["label"],
                    "emotion": chosen, "path": path, "model": model},
            source="ai-sticker")
        if created.get("refused") or created.get("confirmation_required"):
            return {**created, "emotion": info, "emotion_source": source}
        sticker = created["sticker"]
    sent = send_sticker(owner, sticker["id"], channel=channel,
                        caption=caption, opener=opener)
    return {**sent, "persona": persona, "ai": True, "emotion": info,
            "emotion_source": source, "reused_from_library": reused,
            "mood_state": mood_state,
            "counts_by_emotion": store.counts_by_emotion()}


# ------------------------------------------------------- background delivery
def deliver_background(owner, source, text, opener=None) -> dict:
    """Persist to the user's outbox + push to every linked channel with
    background notifications on (Telegram/WhatsApp/Discord). Failures
    are recorded, never hidden; secrets never appear in the log."""
    from .capabilities import Outbox
    text = redact(str(text))[:4000]
    Outbox(owner.dir).push(source or "background", text)
    links = ExternalLinks(owner.dir)
    deliveries = []
    for public in links.list_public():
        if not public["notify_background"]:
            continue
        service = public["service"]
        try:
            links.send_text(service, text, opener=opener)
            deliveries.append({"service": service, "status": "delivered"})
        except ValueError as e:
            deliveries.append({"service": service, "status": "failed",
                               "error": redact(str(e))[:300]})
    log_path = Path(owner.dir) / "deliveries.json"
    items = _read_json(log_path, [])
    items.append({"ts": time.time(), "source": str(source)[:40],
                  "deliveries": deliveries})
    _atomic_json(log_path, items[-200:])
    if hasattr(owner, "audit"):
        owner.audit("background_delivered",
                    {"source": str(source)[:40],
                     "channels": [d["service"] for d in deliveries]})
    return {"outbox": True, "deliveries": deliveries}


def background_notify(owner, opener=None):
    """Queue/scheduler notify callback bound to one isolated owner."""
    def _notify(source, chat_id, text):
        return deliver_background(owner, source or "background", text,
                                  opener=opener)
    return _notify
