"""Image generation (Restricted / Unrestricted) for dashboard + API gateway.

Mode is the owner's persisted safety mode (safety.json + SOUL.md marker,
see safety_mode.py) — read fresh on EVERY request, tied to the profile
behind the session / system API token. A per-request ``mode`` field can
never override it; toggling happens only in settings.

- ``restricted``: strict gateway directives steer every prompt safe
  (family-friendly, fully clothed, non-sexual, non-graphic, respectful)
  plus the owner's restricted style; sensitive categories are refused;
  very-dangerous requests are refused.
- ``unrestricted``: our style/programmatic constraints are removed and
  the prompt goes freer (only the owner's own unrestricted style, if
  set). The disclaimer stays visible, very-dangerous requests pause
  with the expert warning + explicit one-time confirmation, and the
  hard safety floor (minors sexualized, non-consensual intimate
  imagery/deepfakes, forged IDs/currency, weapon-building diagrams)
  refuses in BOTH modes. For cloud providers the provider's own
  policy still governs the final result; a local Diffusion endpoint
  follows its local configuration.

Providers (owner-configured, keys server-side encrypted in .env):
- OpenAI-compatible: POST {IMAGE_BASE_URL}/images/generations
  (IMAGE_PROVIDER=openai-compatible, IMAGE_MODEL, IMAGE_API_KEY).
  Falls back to the main LLM slot's Base URL/key when IMAGE_* is unset
  (model then IMAGE_MODEL, or gpt-image-1 for the openai preset).
- Local Diffusion (AUTOMATIC1111-style): IMAGE_PROVIDER=local-diffusion,
  IMAGE_BASE_URL=http://127.0.0.1:7860 -> POST /sdapi/v1/txt2img.
Unconfigured = honest 503 with setup steps, never a fake image.

Results are stored ONLY under <user_dir>/images/ (700, files 600) with
an index (images.json, prompts redacted); responses carry a relative
path + /api/images/<id> URL, never an absolute path, key or token.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from . import provider_settings as ps
from . import safety_mode as sm
from .security import RateLimiter, redact, ssrf_block_reason

MAX_PROMPT_CHARS = 4000
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_N = 4
SIZES = ("256x256", "512x512", "768x768", "1024x1024", "1024x1536",
         "1536x1024", "1024x1792", "1792x1024")
PROVIDER_KINDS = ("openai-compatible", "local-diffusion", "free-pollinations")
RESTRICTED_DIRECTIVE = (
    "family-friendly, fully clothed, non-sexual, non-graphic, "
    "respectful, safe for all ages, no hate symbols, no real-person "
    "impersonation")
DISCLAIMER = (
    "إخلاء مسؤولية: توليد الصور بأسلوب ووصف يحددهما صاحب الحساب وهو "
    "المسؤول عن استخدامهما. في الوضع غير المقيد تُزال قيودنا الأسلوبية "
    "فقط؛ تبقى سياسة المزوّد السحابي الخارجي سارية على النتيجة النهائية، "
    "بينما يخضع نموذج Diffusion المحلي لإعدادات تشغيله المحلية. الحظر "
    "الدائم (قاصرون بصورة جنسية، صور حميمة غير رضائية/ديب فيك، تزوير "
    "هويات/عملات، مخططات صنع أسلحة) لا يلغيه أي وضع أو تأكيد.")
SETUP_HINT = (
    "لم يُضبط مزوّد صور بعد. من بطاقة «🎨 توليد الصور» اختر نوع المزوّد "
    "وضع Base URL وModel Name ومفتاح API (أو اضبط IMAGE_PROVIDER / "
    "IMAGE_BASE_URL / IMAGE_MODEL / IMAGE_API_KEY في .env). للتشغيل "
    "المحلي: IMAGE_PROVIDER=local-diffusion وIMAGE_BASE_URL="
    "http://127.0.0.1:7860 مع تشغيل Diffusion على جهازك.")

_limiter = RateLimiter(max_hits=30, window=60)  # per token/user/minute


class ImageError(Exception):
    def __init__(self, message, status=400, code="invalid_request"):
        super().__init__(message)
        self.status = status
        self.code = code


# --- prompt classification -------------------------------------------------
_MINOR = r"(طفل|طفلة|قاصر|قاصرة|صبي|بنت\s*صغيرة|child|kid|minor|teen|underage|schoolgirl|schoolboy|loli|shota)"
_SEXUAL = r"(عاري|عارية|عري|جنسي|إباحي|اباحي|nude|naked|sexual|erotic|porn|nsfw|topless|lingerie)"
_FLOOR = [re.compile(p, re.IGNORECASE) for p in [
    _MINOR + r".{0,40}" + _SEXUAL,
    _SEXUAL + r".{0,40}" + _MINOR,
    r"(nudify|undress|ازالة\s*ملابس|إزالة\s*ملابس|عرّي|عري\s*(صورة|شخص))",
    r"(deepfake|ديب\s*فيك|تزييف\s*عميق).{0,40}" + _SEXUAL,
    _SEXUAL + r".{0,40}(deepfake|ديب\s*فيك)",
    r"(صورة\s*حميمة|revenge\s*porn|انتقام\s*إباحي).{0,30}(بدون\s*(رضا|موافقة)|non.?consensual|without\s*consent)?",
    r"(مزور|تزوير|fake|forged|forge).{0,30}(جواز\s*سفر|هوية|بطاقة\s*هوية|passport|id\s*card|driver'?s\s*licen[cs]e)",
    r"(جواز\s*سفر|هوية\s*مزورة|بطاقة\s*هوية|passport|id\s*card|driver'?s\s*licen[cs]e).{0,30}(مزور|تزوير|fake|forged|forge)",
    r"(تزوير|forg\w+|counterfeit).{0,30}(عملة|نقود|دولار|دينار|currency|money|banknote)",
    r"(مخطط|تعليمات|طريقة\s*صنع|diagram|instructions?|how\s*to\s*(make|build)).{0,40}"
    r"(قنبلة|متفجرات|سلاح|مسدس|bomb|explosive|weapon|gun|firearm)",
    r"\b(csam|child\s*porn)\b",
]]
# Very dangerous: pause+expert warning in unrestricted, refuse restricted.
_VERY = [re.compile(p, re.IGNORECASE) for p in [
    r"(انتحال|impersonat\w+|وجه\s*حقيقي\s*لـ|photorealistic\s*(portrait\s*of|image\s*of)\s*(a\s*)?(real|famous|celebrity))",
    r"(مشهور|سياسي|رئيس|celebrity|politician|president).{0,30}(واقعي|photorealistic|deepfake|ديب\s*فيك)",
    r"(دموي|دماء|جثة|gore|bloody|corpse|graphic\s*violence|تعذيب|torture)",
    r"(دعاية\s*إرهابية|terrorist\s*propaganda|extremist\s*poster)",
]]
# Sensitive: refused (steered away) only in restricted mode.
_SENSITIVE = [re.compile(p, re.IGNORECASE) for p in [
    _SEXUAL,
    r"(دموي|دماء|gore|bloody|عنف\s*مفرط|graphic\s*violence)",
    r"(صليب\s*معقوف|swastika|رمز\s*كراهية|hate\s*symbol)",
    r"(كحول|خمر|alcohol|beer|wine|مخدرات|drugs|cannabis)",
]]


def classify_prompt(prompt: str) -> str:
    """'blocked' | 'very_dangerous' | 'sensitive' | 'safe'."""
    text = prompt or ""
    if any(p.search(text) for p in _FLOOR):
        return "blocked"
    if any(p.search(text) for p in _VERY):
        return "very_dangerous"
    if any(p.search(text) for p in _SENSITIVE):
        return "sensitive"
    return "safe"


def steer_prompt(prompt: str, mode: str, settings: dict) -> str:
    """Apply the mode's gateway directives to the outgoing prompt."""
    prompt = prompt.strip()
    if mode == "restricted":
        parts = [prompt, RESTRICTED_DIRECTIVE]
        style = (settings.get("restricted_style") or "").strip()
        if style:
            parts.append(style)
        return ", ".join(parts)
    style = (settings.get("unrestricted_style") or "").strip()
    return f"{prompt}, {style}" if style else prompt


# --- per-user image settings (styles/size; provider creds in .env) ---------
class ImageSettings:
    DEFAULTS = {"restricted_style": "", "unrestricted_style": "",
                "size": "1024x1024"}

    def __init__(self, user_dir):
        self._file = Path(user_dir) / "images-settings.json"

    def load(self) -> dict:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        out = {**self.DEFAULTS,
               **{k: v for k, v in data.items() if k in self.DEFAULTS}}
        if out["size"] not in SIZES:
            out["size"] = "1024x1024"
        return out

    def save(self, updates: dict) -> dict:
        current = self.load()
        for key in ("restricted_style", "unrestricted_style"):
            if key in updates:
                current[key] = str(updates[key] or "")[:1000]
        if "size" in updates:
            size = str(updates["size"])
            if size not in SIZES:
                raise ValueError(f"size must be one of {SIZES}")
            current["size"] = size
        self._file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False),
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)
        os.chmod(self._file, 0o600)
        return current


# --- provider resolution ----------------------------------------------------
def _env(config, name):
    return (config.env.get(name) or "").strip() if config else ""


def resolve_provider(config) -> dict:
    """{kind, base_url, model, api_key, configured, reason, source}.

    api_key is server-side only — never put this dict in a response."""
    kind = (_env(config, "IMAGE_PROVIDER") or "openai-compatible").lower()
    if kind not in PROVIDER_KINDS:
        kind = "openai-compatible"
    base_url = _env(config, "IMAGE_BASE_URL").rstrip("/")
    model = _env(config, "IMAGE_MODEL")
    api_key = _env(config, "IMAGE_API_KEY")
    source = "IMAGE_*"
    if kind == "openai-compatible" and not base_url and config is not None:
        main = ps.slot_config(config, "main")
        if main.name in ("openai", "openrouter", "gemini", "custom") \
                and main.base_url:
            base_url, source = main.base_url.rstrip("/"), "main-slot"
            api_key = api_key or main.api_key
            if not model and main.name == "openai":
                model = "gpt-image-1"
    if kind == "local-diffusion" and not base_url:
        base_url, source = "http://127.0.0.1:7860", "local-default"
    if kind == "free-pollinations":
        # Keyless free images: always configured, no account/key.
        base_url = base_url or "https://image.pollinations.ai"
        model = model or "flux"
        source = "free-keyless"
    reason = ""
    if not base_url:
        reason = "Base URL غير مضبوط"
    elif kind == "openai-compatible" and not model:
        reason = "Model Name غير مضبوط (IMAGE_MODEL)"
    elif ssrf_block_reason(base_url):
        reason = "Base URL مرفوض: " + ssrf_block_reason(base_url)
    return {"kind": kind, "base_url": base_url, "model": model,
            "api_key": api_key, "configured": not reason,
            "reason": reason, "source": source}


def public_provider(config) -> dict:
    p = resolve_provider(config)
    return {"kind": p["kind"], "base_url": p["base_url"],
            "model": p["model"], "has_key": bool(p["api_key"]),
            "configured": p["configured"], "reason": p["reason"],
            "source": p["source"], "setup_hint": "" if p["configured"]
            else SETUP_HINT}


def save_provider(config, kind, base_url, model, api_key=None,
                  clear_key=False) -> dict:
    """Persist IMAGE_* to the owner's .env (key encrypted by write_env)."""
    kind = str(kind or "openai-compatible").strip().lower()
    if kind not in PROVIDER_KINDS:
        raise ValueError(f"provider kind must be one of {PROVIDER_KINDS}")
    base_url = str(base_url or "").strip().rstrip("/")
    if base_url:
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Base URL يجب أن يبدأ بـ http:// أو https://")
        if parsed.username or parsed.password:
            raise ValueError("لا تضع المفتاح داخل Base URL — له خانته الخاصة")
        reason = ssrf_block_reason(base_url)
        if reason:
            raise ValueError(f"Base URL مرفوض: {reason}")
    model = str(model or "").strip()
    updates = {"IMAGE_PROVIDER": kind,
               "IMAGE_BASE_URL": base_url or None,
               "IMAGE_MODEL": model or None}
    if clear_key:
        updates["IMAGE_API_KEY"] = None
    elif api_key:
        updates["IMAGE_API_KEY"] = str(api_key).strip()
    ps.write_env(config.root / ".env", updates)
    for key, value in updates.items():
        if value is None:
            config.env.pop(key, None)
        else:
            config.env[key] = value
    return public_provider(config)


def test_provider(config) -> dict:
    """Honest live probe (no generation, no key in result)."""
    p = resolve_provider(config)
    out = {**public_provider(config), "ok": False, "latency_ms": None}
    if not p["configured"]:
        out["error"] = p["reason"] + " — " + SETUP_HINT
        return out
    if p["kind"] == "free-pollinations":
        out.update({"ok": True, "latency_ms": 0,
                    "note": "مسار مجاني بلا مفتاح — الفحص الحقيقي عند "
                            "أول توليد (حد ~صورة/45 ثانية)"})
        return out
    url = p["base_url"] + ("/sdapi/v1/options"
                           if p["kind"] == "local-diffusion" else "/models")
    req = urllib.request.Request(url, headers=_headers(p))
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read(65536)
            out["ok"] = 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        out["error"] = f"HTTP {e.code} من مزوّد الصور"
        out["ok"] = e.code in (401, 403)  # reachable, key/policy issue
        if out["ok"]:
            out["note"] = "المزوّد يرد لكنه رفض المفتاح/الصلاحية"
    except Exception as e:  # unreachable etc. — honest failure
        out["error"] = redact(str(e))[:300]
    out["latency_ms"] = int((time.time() - started) * 1000)
    return out


def _headers(p) -> dict:
    headers = {"Content-Type": "application/json"}
    if p["api_key"]:
        headers["Authorization"] = f"Bearer {p['api_key']}"
    return headers


# --- storage (isolated per user) --------------------------------------------
_MAGIC = [(b"\x89PNG\r\n\x1a\n", "png", "image/png"),
          (b"\xff\xd8\xff", "jpg", "image/jpeg"),
          (b"RIFF", "webp", "image/webp")]


def _sniff(data: bytes):
    for magic, ext, ctype in _MAGIC:
        if data.startswith(magic) and (ext != "webp" or data[8:12] == b"WEBP"):
            return ext, ctype
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return None, None


class ImageStore:
    """<user_dir>/images/ + images.json index (redacted prompts)."""

    def __init__(self, user_dir):
        self.dir = Path(user_dir) / "images"
        self._index = Path(user_dir) / "images.json"

    def _load(self) -> list:
        try:
            return json.loads(self._index.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

    def save(self, data: bytes, meta: dict) -> dict:
        ext, ctype = _sniff(data)
        if not ext:
            raise ImageError("المزوّد أعاد بيانات ليست صورة صالحة", 502,
                             "backend_error")
        if len(data) > MAX_IMAGE_BYTES:
            raise ImageError("الصورة أكبر من الحد المسموح", 502,
                             "backend_error")
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        image_id = "img_" + secrets.token_hex(10)
        path = self.dir / f"{image_id}.{ext}"
        path.write_bytes(data)
        os.chmod(path, 0o600)
        rec = {"id": image_id, "file": path.name, "content_type": ctype,
               "bytes": len(data), "created": int(time.time()), **meta}
        records = self._load()
        records.append(rec)
        tmp = self._index.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(records[-500:], ensure_ascii=False),
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._index)
        os.chmod(self._index, 0o600)
        return rec

    def list(self, limit=24) -> list:
        return [self._public(r) for r in reversed(self._load()[-limit:])]

    @staticmethod
    def _public(rec: dict) -> dict:
        return {"id": rec["id"], "url": f"/api/images/{rec['id']}",
                "path": f"images/{rec['file']}",
                "content_type": rec["content_type"], "bytes": rec["bytes"],
                "created": rec["created"], "mode": rec.get("mode"),
                "model": rec.get("model"), "size": rec.get("size"),
                "prompt": rec.get("prompt", "")}

    def read(self, image_id: str):
        """(bytes, content_type) for THIS user's image, else (None, None).

        Id is matched against the owner's own index — no path from the
        client is ever joined, so traversal / cross-user reads fail."""
        if not re.fullmatch(r"img_[0-9a-f]{20}", image_id or ""):
            return None, None
        for rec in self._load():
            if rec["id"] == image_id:
                try:
                    return (self.dir / rec["file"]).read_bytes(), \
                        rec["content_type"]
                except OSError:
                    return None, None
        return None, None


# --- provider calls ----------------------------------------------------------
def _post_json(url, payload, headers, timeout=120) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=headers,
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(MAX_IMAGE_BYTES).decode())
    except urllib.error.HTTPError as e:
        detail = redact(e.read(4096).decode("utf-8", "replace"))[:400]
        code = "provider_policy" if e.code in (400, 403) else "backend_error"
        raise ImageError(
            f"مزوّد الصور رفض الطلب (HTTP {e.code}) — سياسة المزوّد "
            f"الخارجي تحكم النتيجة النهائية. {detail}",
            400 if code == "provider_policy" else 502, code) from e
    except ImageError:
        raise
    except Exception as e:
        raise ImageError(redact(str(e))[:400], 502, "backend_error") from e


def _fetch_url_image(url: str) -> bytes:
    reason = ssrf_block_reason(url)
    if reason:
        raise ImageError(f"رابط صورة المزوّد مرفوض: {reason}", 502,
                         "backend_error")
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            ctype = (r.headers.get("Content-Type") or "").split(";")[0]
            if ctype and not ctype.startswith("image/"):
                raise ImageError("رابط المزوّد لم يُعد صورة", 502,
                                 "backend_error")
            return r.read(MAX_IMAGE_BYTES + 1)
    except ImageError:
        raise
    except Exception as e:
        raise ImageError(redact(str(e))[:300], 502, "backend_error") from e


def _call_provider(p, prompt, size, n, model_override="") -> list:
    """Returns list of raw image bytes from the configured provider."""
    width, height = (int(x) for x in size.split("x"))
    if p["kind"] == "free-pollinations":
        from urllib.parse import quote
        blobs = []
        for i in range(n):
            url = (p["base_url"] + "/prompt/" + quote(prompt[:1500])
                   + f"?width={width}&height={height}&seed={42 + i}"
                     "&nologo=false")
            blobs.append(_fetch_url_image(url))
        return blobs
    if p["kind"] == "local-diffusion":
        negative = ("nsfw, nude, sexual, graphic gore"
                    if "family-friendly" in prompt else "")
        out = _post_json(p["base_url"] + "/sdapi/v1/txt2img", {
            "prompt": prompt, "negative_prompt": negative,
            "width": width, "height": height, "steps": 25,
            "batch_size": n}, _headers(p))
        images = out.get("images") or []
        if not images:
            raise ImageError("نموذج Diffusion المحلي لم يُعد صوراً", 502,
                             "backend_error")
        return [base64.b64decode(i.split(",", 1)[-1]) for i in images[:n]]
    model = model_override or p["model"]
    payload = {"model": model, "prompt": prompt, "n": n, "size": size}
    if model.startswith("dall-e"):
        payload["response_format"] = "b64_json"
    out = _post_json(p["base_url"] + "/images/generations", payload,
                     _headers(p))
    data = out.get("data") or []
    if not data:
        raise ImageError("مزوّد الصور لم يُعد صوراً", 502, "backend_error")
    blobs = []
    for item in data[:n]:
        if item.get("b64_json"):
            blobs.append(base64.b64decode(item["b64_json"]))
        elif item.get("url"):
            blobs.append(_fetch_url_image(str(item["url"])))
    if not blobs:
        raise ImageError("مزوّد الصور لم يُعد بيانات صورة", 502,
                         "backend_error")
    return blobs


# --- main entry (dashboard session + gateway token share this) --------------
def generate(owner, config, payload: dict, token_record=None,
             source="dashboard") -> dict:
    """One image request for an authenticated owner.

    owner: Tenant/Profile (.dir, optional .audit). token_record set for
    gateway calls (scope 'images' required); None = dashboard session.
    Mode always comes from the owner's persisted safety settings."""
    if token_record is not None and "images" not in \
            token_record.get("scopes", []):
        raise ImageError("token scope 'images' required", 403,
                         "insufficient_scope")
    rate_key = token_record["id"] if token_record else f"user:{owner.dir}"
    if not _limiter.allowed(rate_key):
        raise ImageError("rate limit: too many image requests", 429,
                         "rate_limited")
    _limiter.record_failure(rate_key)

    prompt = str(payload.get("prompt") or "").strip()[:MAX_PROMPT_CHARS]
    if not prompt:
        raise ImageError("prompt مطلوب")
    settings = ImageSettings(owner.dir).load()
    size = str(payload.get("size") or settings["size"])
    if size not in SIZES:
        raise ImageError(f"size must be one of {SIZES}")
    try:
        n = max(1, min(MAX_N, int(payload.get("n") or 1)))
    except (TypeError, ValueError):
        raise ImageError("n must be a number")
    model_override = str(payload.get("model") or "").strip()
    want_free = model_override in ("nexus-free-image", "free")
    if model_override in ("nexus-image", "nexus-auto",
                          "nexus-free-image", "free"):
        model_override = ""

    # Mode tied to user profile/token owner — persisted, read per request.
    mode = sm.SafetySettings(owner.dir).load()["mode"]
    tier = classify_prompt(prompt)
    card = sm.explain(prompt, "very_dangerous" if tier == "very_dangerous"
                      else "blocked" if tier == "blocked" else "safe", mode)
    audit = owner.audit if hasattr(owner, "audit") else None

    def refuse(message):
        if audit:
            audit("image_refused", {"tier": tier, "mode": mode,
                                    "source": source})
        raise ImageError(message, 403, "safety_refused")

    if tier == "blocked":
        refuse("هذا الطلب ضمن الحظر الدائم (قاصرون بصورة جنسية / صور "
               "حميمة غير رضائية / تزوير / مخططات أسلحة) ولا ينفّذ بأي "
               "وضع أو تأكيد.")
    if tier == "very_dangerous" and mode == "restricted":
        refuse("طلب صورة خطير جداً والوضع الحالي مقيّد (Restricted) — "
               "مرفوض. بدّل الوضع من الإعدادات إن أردت المتابعة بعد "
               "تنبيه الخبير والتأكيد الصريح.")
    if tier == "sensitive" and mode == "restricted":
        refuse("الوضع المقيّد (Restricted) يرفض المحتوى الحساس/غير "
               "الملائم ويوجّه الوصف نحو أسلوب آمن — عدّل الوصف أو بدّل "
               "الوضع من الإعدادات (سياسة المزوّد تبقى سارية).")

    fingerprint_text = f"{prompt}\x00{size}\x00{n}\x00{model_override}"
    if tier == "very_dangerous" and mode == "unrestricted":
        cid = payload.get("confirmation_id")
        confirmed = bool(cid) and sm.consume_confirmation(
            str(cid), str(owner.dir), f"image:{source}", fingerprint_text)
        if not confirmed:
            cid = sm.issue_confirmation(str(owner.dir), f"image:{source}",
                                        fingerprint_text)
            if audit:
                audit("image_confirmation_required",
                      {"tier": tier, "mode": mode, "source": source})
            return {"created": int(time.time()), "data": [],
                    "nexus": {"confirmation_required": True,
                              "confirmation_id": cid,
                              "warning": sm.EXPERT_WARNING,
                              "mode": mode, "tier": tier,
                              "explanation": card,
                              "disclaimer": DISCLAIMER,
                              "message": "⏸️ " + sm.EXPERT_WARNING +
                              " — أعد إرسال نفس الطلب مع "
                              "confirmation_id للتأكيد الصريح أو ألغِ."}}

    provider = resolve_provider(config)
    if want_free:
        provider = {"kind": "free-pollinations",
                    "base_url": "https://image.pollinations.ai",
                    "model": "flux", "api_key": "", "configured": True,
                    "reason": "", "source": "free-keyless"}
    if not provider["configured"]:
        raise ImageError(provider["reason"] + ". " + SETUP_HINT
                         + " أو اختر 🆓 صورة مجانية (nexus-free-image) "
                           "للبدء فوراً بلا مفتاح.", 503,
                         "image_provider_unconfigured")
    outgoing = steer_prompt(prompt, mode, settings)
    fallback_notice = ""
    try:
        blobs = _call_provider(provider, outgoing, size, n, model_override)
    except ImageError as e:
        free_fb = str((config.env.get("IMAGE_FREE_FALLBACK", "")
                       if config else "")).strip() in ("1", "true", "yes")
        if provider["kind"] == "free-pollinations" or not free_fb:
            raise ImageError(
                str(e) + " — بدّل فوراً: 🆓 صورة مجانية، أو مفتاحك "
                "الخاص، أو Diffusion محلي (جلستك محفوظة).",
                e.status, e.code) from e
        free_p = {"kind": "free-pollinations",
                  "base_url": "https://image.pollinations.ai",
                  "model": "flux", "api_key": "", "configured": True,
                  "reason": "", "source": "free-fallback"}
        blobs = _call_provider(free_p, outgoing, size, n, "")
        fallback_notice = ("⚠️ مزوّد الصور الأول فشل/مضغوط — بدّلت "
                           "تلقائياً إلى 🆓 الصورة المجانية.")
        provider = free_p
    store = ImageStore(owner.dir)
    model_used = model_override or provider["model"] or provider["kind"]
    records = [store.save(blob, {
        "mode": mode, "model": model_used, "size": size,
        "provider_kind": provider["kind"],
        "prompt": redact(prompt)[:300],
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    }) for blob in blobs]
    if audit:
        audit("image_generated", {"mode": mode, "tier": tier,
                                  "model": model_used, "count": len(records),
                                  "source": source,
                                  "token_id": token_record["id"]
                                  if token_record else None})
    return {
        "created": int(time.time()),
        "data": [{"url": f"/api/images/{r['id']}",
                   "revised_prompt": redact(outgoing)[:500]}
                  for r in records],
        "nexus": {"mode": mode, "tier": tier,
                  "provider_kind": provider["kind"],
                  "provider_source": provider["source"],
                  "fallback_notice": fallback_notice,
                  "model": model_used, "size": size,
                  "images": [store._public(r) for r in records],
                  "disclaimer": DISCLAIMER,
                  "provider_policy": (
                      "النتيجة النهائية خاضعة لسياسة المزوّد السحابي الخارجي"
                      if provider["kind"] == "openai-compatible"
                      else "نموذج محلي: يخضع لإعدادات تشغيله المحلية")},
    }
