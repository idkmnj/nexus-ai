"""Smart memory-preserving API Gateway / Proxy (OpenAI-compatible).

External clients connect with a per-user *system API token*
(``nx_live_...``) instead of the user's provider key. On every request
the gateway, server-side only:

1. authenticates the token (SHA-256 hash at rest, scopes, expiry,
   revocation — the plaintext is shown exactly once at creation and
   never stored or logged),
2. resolves the owning tenant/profile from the token alone (isolation:
   a token can only ever reach its owner's memory, keys and settings),
3. auto-injects the owner's SOUL.md / MEMORY.md / USER.md snapshot,
   programmable style/directives, and the last conversation state
   (most recent session history) into the backend request,
4. routes to the unified multi-model provider layer: ``nexus-auto``
   (smart routing fast vs reasoning), ``nexus-main`` / ``nexus-fast`` /
   ``nexus-subagent`` / ``nexus-summarizer`` slots, or any explicit
   backend model name on the main slot's provider (Base URL + key stay
   server-side; the client never sees them),
5. stores the turn back into the owner's session archive (secrets
   redacted before storage, as everywhere) so the next call — from any
   client — continues from the last point.

Endpoints (wired in dashboard.py): POST /v1/chat/completions,
GET /v1/models. Management (session-authenticated dashboard):
GET /api/gateway, POST /api/gateway/tokens,
POST /api/gateway/tokens/revoke, POST /api/gateway/settings.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

from . import provider_settings as ps
from .providers import Message, make_provider
from .routing import classify_task
from .security import RateLimiter, redact
from . import safety_mode as sm

SCOPES = ("chat", "models", "memory", "agent", "images")
DEFAULT_SCOPES = ["chat", "models", "memory"]
TOKEN_PREFIX = "nx_live_"
VIRTUAL_MODELS = {
    "nexus-auto": "auto",        # smart routing: fast vs reasoning
    "nexus-main": "main",
    "nexus-fast": "summarizer",  # fast/cheap slot
    "nexus-subagent": "subagent",
    "nexus-summarizer": "summarizer",
    "nexus-agent": "agent",      # full agent loop (needs agent scope)
    "nexus-free": "free",        # keyless Pollinations, no account
    "nexus-free-alt": "free-alt",
}
MAX_STYLE_CHARS = 4000
MAX_MESSAGES = 100
MAX_MESSAGE_CHARS = 100_000

# Per-token abuse brake (in-memory): 120 gateway calls / minute / token.
_call_limiter = RateLimiter(max_hits=120, window=60)


class GatewayError(Exception):
    def __init__(self, message, status=400, code="invalid_request"):
        super().__init__(message)
        self.status = status
        self.code = code


def _hash(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


class TokenStore:
    """Per-user system API tokens in <user_dir>/api_tokens.json (600).

    Only the SHA-256 hash + a short display prefix are stored; the
    plaintext token exists once in the create response."""

    def __init__(self, user_dir: Path):
        self.dir = Path(user_dir)
        self._file = self.dir / "api_tokens.json"
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"tokens": []}

    def _save(self, data: dict):
        _atomic_write_json(self._file, data)

    @staticmethod
    def _public(rec: dict) -> dict:
        now = time.time()
        state = ("revoked" if rec.get("revoked")
                 else "expired" if rec.get("expires") and rec["expires"] < now
                 else "active")
        return {"id": rec["id"], "name": rec.get("name", ""),
                "prefix": rec.get("prefix", ""), "scopes": rec.get("scopes", []),
                "created": rec.get("created"), "last_used": rec.get("last_used"),
                "expires": rec.get("expires"), "state": state}

    def create(self, name: str = "", scopes=None, expires_days=None) -> dict:
        scopes = [s for s in (scopes or DEFAULT_SCOPES) if s in SCOPES]
        if not scopes:
            raise ValueError(f"scopes must include one of {SCOPES}")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        rec = {"id": "tok_" + uuid.uuid4().hex[:12],
               "name": str(name or "api-token")[:80],
               "hash": _hash(token), "prefix": token[:12] + "…",
               "scopes": scopes, "created": time.time(), "last_used": None,
               "expires": (time.time() + float(expires_days) * 86400
                           if expires_days else None),
               "revoked": False}
        with self._lock:
            data = self._load()
            data["tokens"].append(rec)
            self._save(data)
        # Plaintext returned ONCE here; never persisted anywhere.
        return {**self._public(rec), "token": token}

    def list(self) -> list:
        return [self._public(r) for r in self._load()["tokens"]]

    def revoke(self, token_id: str) -> int:
        """Revoke one of THIS user's tokens (other users' ids: no-op 0)."""
        with self._lock:
            data = self._load()
            n = 0
            for rec in data["tokens"]:
                if rec["id"] == token_id and not rec.get("revoked"):
                    rec["revoked"] = True
                    n += 1
            if n:
                self._save(data)
            return n

    def authenticate(self, token: str):
        """Plaintext token -> public record (with scopes) or None."""
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        digest = _hash(token)
        with self._lock:
            data = self._load()
            for rec in data["tokens"]:
                if hmac.compare_digest(rec.get("hash", ""), digest):
                    if rec.get("revoked"):
                        return None
                    if rec.get("expires") and rec["expires"] < time.time():
                        return None
                    rec["last_used"] = time.time()
                    self._save(data)
                    return self._public(rec)
        return None


def find_token_owner(root: Path, token: str):
    """Multi-tenant lookup: scan users/*/api_tokens.json for the hash.

    Returns (user_id, public_record) or (None, None). The user_id comes
    from the directory the hash was found in — never from client input,
    so a token cannot be pointed at another user's space."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None, None
    base = Path(root) / "users"
    if not base.exists():
        return None, None
    for user_dir in sorted(base.iterdir()):
        if not user_dir.is_dir() or user_dir.name.startswith("_"):
            continue
        rec = TokenStore(user_dir).authenticate(token)
        if rec:
            return user_dir.name, rec
    return None, None


class GatewaySettings:
    """Programmable per-user gateway style/directives.

    Stored in <user_dir>/gateway.json (600): style + directives text
    injected as system guidance, memory/history injection toggles,
    history depth, default routing, and which session to continue."""

    DEFAULTS = {"style": "", "directives": "", "inject_memory": True,
                "inject_history": True, "history_limit": 20,
                "routing": "auto", "session": "last"}

    def __init__(self, user_dir: Path):
        self._file = Path(user_dir) / "gateway.json"

    def load(self) -> dict:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        return {**self.DEFAULTS, **{k: v for k, v in data.items()
                                     if k in self.DEFAULTS}}

    def save(self, updates: dict) -> dict:
        current = self.load()
        for key in ("style", "directives"):
            if key in updates:
                current[key] = str(updates[key] or "")[:MAX_STYLE_CHARS]
        for key in ("inject_memory", "inject_history"):
            if key in updates:
                current[key] = bool(updates[key])
        if "history_limit" in updates:
            current["history_limit"] = max(
                0, min(100, int(updates["history_limit"])))
        if "routing" in updates:
            routing = str(updates["routing"])
            if routing not in ("auto", "main", "fast", "subagent",
                               "summarizer"):
                raise ValueError("routing: auto|main|fast|subagent|summarizer")
            current["routing"] = routing
        if "session" in updates:
            session = str(updates["session"] or "last")[:80]
            current["session"] = session or "last"
        _atomic_write_json(self._file, current)
        return current


def _content_text(content) -> str:
    """OpenAI message content: string, or list of parts (text extracted)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(p.get("text", "")) for p in content
                 if isinstance(p, dict) and p.get("type") in ("text", None)]
        return "\n".join(p for p in parts if p)
    return ""


def parse_client_messages(raw) -> list:
    if not isinstance(raw, list) or not raw:
        raise GatewayError("messages: non-empty list required")
    if len(raw) > MAX_MESSAGES:
        raise GatewayError(f"messages: at most {MAX_MESSAGES}")
    out = []
    for item in raw:
        if not isinstance(item, dict):
            raise GatewayError("each message must be an object")
        role = str(item.get("role", ""))
        if role not in ("system", "user", "assistant"):
            raise GatewayError(f"unsupported role {role!r} "
                               "(system|user|assistant)")
        text = _content_text(item.get("content"))[:MAX_MESSAGE_CHARS]
        if text.strip():
            out.append(Message(role, text))
    if not any(m.role == "user" for m in out):
        raise GatewayError("at least one user message required")
    return out


def resolve_session(memory, settings: dict, requested=None) -> str:
    """Which stored session this call continues (last point by default)."""
    wanted = str(requested or settings.get("session") or "last")[:80]
    if wanted != "last":
        return wanted
    latest = memory.sessions.latest_session()
    return latest or "api"


def build_messages(owner, settings: dict, client_messages: list,
                   scopes, session: str):
    """Inject style/directives + SOUL/MEMORY/USER + last conversation.

    Returns (messages, meta). Injection happens only with the 'memory'
    scope and the user's toggles on; meta reports what was injected so
    the response/audit can prove it without leaking contents."""
    injected = []
    meta = {"injected_memory_chars": 0, "injected_history": 0,
            "style_applied": False, "session": session}
    style = "\n".join(p for p in (settings.get("style", "").strip(),
                                  settings.get("directives", "").strip())
                      if p)
    if style:
        injected.append(Message(
            "system",
            "أسلوب وتوجيهات صاحب الحساب (Programmable agent style — "
            "the owner freely sets style/personality/directives; follow "
            "unless it conflicts with the hard safety floor or the "
            f"external provider's policies):\n{style}\n{sm.DISCLAIMER}"))
        meta["style_applied"] = True
    if "memory" in scopes and settings.get("inject_memory", True):
        snapshot = owner.memory.snapshot()
        if snapshot.strip():
            injected.append(Message(
                "system",
                "ذاكرة صاحب الحساب المحفوظة (SOUL/MEMORY/USER — use it, "
                "it is the owner's own context):\n" + snapshot))
            meta["injected_memory_chars"] = len(snapshot)
    history = []
    if "memory" in scopes and settings.get("inject_history", True):
        limit = int(settings.get("history_limit", 20))
        if limit > 0:
            rows = owner.memory.sessions.history(session, limit=limit)
            # Don't duplicate turns the client already sent verbatim.
            sent = {(m.role, m.content) for m in client_messages}
            history = [Message(role, content) for role, content in rows
                       if role in ("user", "assistant")
                       and (role, content) not in sent]
            meta["injected_history"] = len(history)
    return injected + history + client_messages, meta


def _resolve_provider(config, requested_model: str, settings: dict,
                      last_user_text: str, temperature=None,
                      max_tokens=None):
    """Unified multi-model routing -> (provider, actual_model, route).

    Virtual nexus-* names pick a configured slot; nexus-auto smart-routes
    by task complexity; any other name is an explicit backend model on
    the main slot's provider (same Base URL/key, model swapped)."""
    model = (requested_model or "").strip()
    slot = VIRTUAL_MODELS.get(model)
    from . import model_paths as mp
    path = mp.current_path(config)
    route = {"requested_model": model or "nexus-auto", "path": path or "unified"}
    entry = mp.find_entry(model)
    if entry is not None:
        if path and entry["path"] != path:
            raise GatewayError(
                f"النموذج «{entry['label']}» من مسار آخر ومسارك الحالي "
                f"«{mp.PATH_LABELS[path]}» — لا خلط بين المسارين؛ "
                "غيّر المسار من المنتقي أولاً.", 400, "path_mismatch")
        if not entry["base_url"] or not entry["model"]:
            raise GatewayError(
                f"«{entry['label']}» بالكتالوج الأولي ويحتاج ضبط Base URL "
                "ومفتاحك الخاص (أو نقطة مجانية فعلية) من لوحة التحكم "
                "قبل التشغيل — التوفر يعتمد على المزوّد.", 400,
                "catalog_needs_config")
        from .providers import PRESETS, ProviderConfig
        key_env = PRESETS.get(entry["provider"], {}).get("api_key_env", "")
        main_cfg = ps.slot_config(config, "main")
        api_key = config.env.get(key_env, "") if key_env else ""
        if not api_key and main_cfg.name == entry["provider"]:
            api_key = main_cfg.api_key
        cfg = ProviderConfig(name=entry["provider"], model=entry["model"],
                             base_url=entry["base_url"], api_key=api_key)
        route.update({"slot": "catalog", "catalog_id": entry["id"],
                      "category": entry["kind"]})
    elif slot == "auto" or (not model and settings.get("routing") == "auto"):
        decision = classify_task(last_user_text)
        slot = "summarizer" if decision["tier"] == "fast" else "main"
        route.update({"tier": decision["tier"], "reasons": decision["reasons"]})
    elif not model:
        slot = {"fast": "summarizer"}.get(settings.get("routing"),
                                           settings.get("routing", "main"))
    if entry is not None:
        pass  # cfg resolved from catalog above
    elif slot in ("free", "free-alt"):
        if path == "local":
            raise GatewayError(
                "مسارك الحالي «💻 محلي فقط» والنموذج المجاني من مسار "
                "API — لا خلط بين المسارين؛ غيّر المسار من المنتقي "
                "أو اطلب نموذجاً محلياً.", 400, "path_mismatch")
        from . import free_models as fm
        cfg = fm.free_config(
            "openai-fast" if slot == "free" else "gpt-oss-20b")
        route["slot"] = slot
        route["category"] = "free"
    elif slot in ("main", "subagent", "summarizer"):
        cfg = ps.slot_config(config, slot)
        route["slot"] = slot
    else:  # explicit backend model name on the main provider
        cfg = replace(ps.slot_config(config, "main"), model=model)
        route["slot"] = "main"
        route["explicit_model"] = True
    if temperature is not None:
        cfg = replace(cfg, temperature=max(0.0, min(2.0, float(temperature))))
    if max_tokens:
        cfg = replace(cfg, max_tokens=max(1, min(32768, int(max_tokens))))
    route["provider"] = cfg.name
    route["model"] = cfg.model
    route.setdefault("category",
                     __import__("nexus_os.providers", fromlist=["PRESETS"])
                     .PRESETS.get(cfg.name, {}).get("category", "own-key"))
    # Fallback chain stays inside the chosen path (API-only or
    # Local-only) when one is set; unset keeps the legacy unified chain.
    from . import free_models as fm
    return fm.build_chain(config, cfg), cfg.model, route, cfg


def list_models(config) -> list:
    """OpenAI-shaped model list: virtual nexus-* + configured slot models."""
    out, seen = [], set()
    for name in VIRTUAL_MODELS:
        out.append({"id": name, "object": "model", "owned_by": "nexus"})
        seen.add(name)
    from . import free_models as fm
    for m in fm.FREE_CHAT_MODELS:
        if m["id"] not in seen:
            out.append({"id": m["id"], "object": "model",
                        "owned_by": "pollinations-free",
                        "category": "free", "keyless": True,
                        "limits": m["limits"]})
            seen.add(m["id"])
    out.append({"id": fm.FREE_IMAGE_MODEL["id"], "object": "model",
                "owned_by": "pollinations-free", "category": "free",
                "keyless": True, "limits": fm.FREE_IMAGE_MODEL["limits"]})
    from . import model_paths as mp
    for e in mp.CATALOG:
        if e["id"] not in seen:
            out.append({"id": e["id"], "object": "model",
                        "owned_by": e["provider"], "path": e["path"],
                        "kind": e["kind"], "keyless": e["keyless"],
                        "label": e["label"],
                        "availability": e["availability"]})
            seen.add(e["id"])
    for slot in ps.SLOTS:
        cfg = ps.slot_config(config, slot)
        if cfg.model and cfg.model not in seen:
            out.append({"id": cfg.model, "object": "model",
                        "owned_by": cfg.name})
            seen.add(cfg.model)
    return out


def chat_completion(owner, config, token_record: dict, payload: dict,
                    agent=None) -> dict:
    """One gateway call for an authenticated token owner.

    owner: Tenant or Profile (has .dir, .memory; Tenant also .audit).
    config: that owner's Config (own .env keys only for tenants).
    Returns an OpenAI-compatible chat.completion dict (+ nexus meta)."""
    scopes = token_record.get("scopes", [])
    if "chat" not in scopes:
        raise GatewayError("token scope 'chat' required", 403,
                           "insufficient_scope")
    if not _call_limiter.allowed(token_record["id"]):
        raise GatewayError("rate limit: too many gateway calls", 429,
                           "rate_limited")
    _call_limiter.record_failure(token_record["id"])  # count the call

    settings = GatewaySettings(owner.dir).load()
    client_messages = parse_client_messages(payload.get("messages"))
    requested_model = str(payload.get("model") or "")
    metadata = payload.get("metadata")
    session = resolve_session(
        owner.memory, settings,
        payload.get("session")
        or (metadata.get("session") if isinstance(metadata, dict) else None))
    last_user = [m.content for m in client_messages if m.role == "user"][-1]

    agent_mode = bool(payload.get("agent")) or requested_model == "nexus-agent"
    # --- safety mode + transparency preflight (before any backend) ---
    safety = sm.SafetySettings(owner.dir).load()
    assessment = sm.assess(last_user, safety["mode"])
    owner_key = str(owner.dir)
    context = f"api:{requested_model}:{agent_mode}"
    confirmed = False
    if assessment["action"] != "proceed":
        cid = payload.get("confirmation_id") or (
            metadata.get("confirmation_id") if isinstance(metadata, dict) else None)
        confirmed = bool(cid) and sm.consume_confirmation(
            str(cid), owner_key, context, last_user)
        if assessment["action"] == "refuse":
            if hasattr(owner, "audit"):
                owner.audit("gateway_safety_refused",
                            {"tier": assessment["tier"], "mode": safety["mode"]})
            raise GatewayError(assessment["explanation"]["why"], 403,
                               "safety_refused")
        if not confirmed:
            cid = sm.issue_confirmation(owner_key, context, last_user)
            card = assessment["explanation"]
            text = ("⏸️ قبل التنفيذ — ماذا سأفعل ولماذا:\n"
                    f"• المطلوب: {card['what']}\n• السبب/الخطورة: {card['why']}\n"
                    + "\n".join(card["steps"])
                    + f"\n{card['expected_effect']}"
                    + (f"\n⚠️ {card['warning']}" if card.get("warning") else "")
                    + "\nللمتابعة أعد إرسال نفس الطلب مع "
                      "confirmation_id المرفق (تأكيد صريح، مرة واحدة، "
                      "١٠ دقائق) أو ألغِ الطلب.")
            if hasattr(owner, "audit"):
                owner.audit("gateway_confirmation_required",
                            {"tier": assessment["tier"], "mode": safety["mode"]})
            return {
                "id": "chatcmpl-" + uuid.uuid4().hex[:24],
                "object": "chat.completion", "created": int(time.time()),
                "model": requested_model or "nexus-auto",
                "choices": [{"index": 0, "message": {"role": "assistant",
                             "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                          "total_tokens": 0, "estimated": True},
                "nexus": {"confirmation_required": True,
                          "confirmation_id": cid,
                          "warning": assessment["warning"],
                          "safety": {"mode": safety["mode"],
                                     "tier": assessment["tier"],
                                     "explanation": card},
                          "disclaimer": sm.DISCLAIMER, "session": session}}
    if agent_mode:
        if "agent" not in scopes:
            raise GatewayError("token scope 'agent' required for agent mode",
                               403, "insufficient_scope")
        if agent is None:
            raise GatewayError("agent mode unavailable", 503, "unavailable")
        # The agent loop injects memory/history itself; style rides along
        # as an explicit owner directive prefix.
        from . import social as _soc
        from .mood_clips import MoodState as _Mood
        _mood = _Mood(owner.dir).observe(last_user)
        persona = _soc.PersonaSettings(owner.dir).resolve()
        style = "\n".join(x for x in (settings.get("style", "").strip(),
                                       persona["directive"],
                                       _Mood(owner.dir).directive()) if x)
        task = f"[أسلوب/شخصية المالك: {style}]\n{last_user}"
        answer = agent.run(task, session=session, confirmed=confirmed)
        route = {"requested_model": requested_model or "nexus-agent",
                 "slot": "agent", "model": "nexus-agent"}
        meta = {"injected_memory_chars": len(owner.memory.snapshot()),
                "injected_history": 0, "style_applied": bool(style),
                "mood": {"state": _mood["state"], "label": _mood["label"],
                         "action": _mood["action"]},
                "session": session}
        prompt_chars = len(task)
    else:
        provider, actual_model, route, cfg = _resolve_provider(
            config, requested_model, settings, last_user,
            temperature=payload.get("temperature"),
            max_tokens=payload.get("max_tokens"))
        # --- per-API-config conversation binding + restore prompt ---
        from .api_sessions import (RESTORE_PROMPT, ApiSessionStore,
                                   fingerprint)
        from . import free_models as fm
        store = ApiSessionStore(owner.dir)
        explicit_session = bool(
            payload.get("session")
            or (isinstance(metadata, dict) and metadata.get("session"))
            or (settings.get("session") or "last") != "last")
        restore_choice = payload.get("restore_context")
        if restore_choice is None and isinstance(metadata, dict):
            restore_choice = metadata.get("restore_context")
        pending = store.pending_restore()
        # Prompt only on an actual switch: retrying the same API
        # config (e.g. after enabling fallback) is not a switch.
        if pending and pending.get("from_fingerprint") == fingerprint(cfg):
            pending = None
        restore_meta = None
        if pending and not explicit_session and restore_choice is None:
            # Quota stopped on the previous API config and the user
            # switched model: ask BEFORE any backend call / context move.
            turns = len(owner.memory.sessions.history(
                pending["session"], limit=1000))
            text = (f"⚠️ توقّف نموذجك السابق ({pending['from_provider']}/"
                    f"{pending['from_model']}) — انتهت حصته أو توقّف. "
                    f"{RESTORE_PROMPT}\n"
                    f"• تأكيد الاسترجاع: أكمل بنفس محادثتك المعزولة "
                    f"({turns} رسالة محفوظة عندك فقط) مع النموذج الجديد.\n"
                    "• جلسة جديدة: ابدأ محادثة نظيفة بلا سياق سابق.\n"
                    "أعد إرسال طلبك مع restore_context=true للاسترجاع "
                    "أو restore_context=false لجلسة جديدة.")
            if hasattr(owner, "audit"):
                owner.audit("gateway_restore_prompt",
                            {"from_model": pending["from_model"],
                             "session": pending["session"]})
            return {
                "id": "chatcmpl-" + uuid.uuid4().hex[:24],
                "object": "chat.completion", "created": int(time.time()),
                "model": route.get("model", requested_model or "nexus-auto"),
                "choices": [{"index": 0, "message": {
                    "role": "assistant", "content": text},
                    "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                          "total_tokens": 0, "estimated": True},
                "nexus": {"restore_prompt": {
                              "question": RESTORE_PROMPT,
                              "from_provider": pending["from_provider"],
                              "from_model": pending["from_model"],
                              "reason": pending["reason"],
                              "stored_messages": turns,
                              "options": ["restore", "new_session"]},
                          "route": route, "session": pending["session"],
                          "disclaimer": sm.DISCLAIMER}}
        if pending and not explicit_session and restore_choice is not None:
            resolved = store.resolve_restore(bool(restore_choice), cfg)
            session = resolved["session"]
            restore_meta = {"restored": resolved["restored"],
                            "from_model": pending["from_model"]}
        elif not explicit_session:
            # Continue this API config's own bound record if it has one.
            session = store.bound_session(cfg) or session
        from . import social as _soc
        from .mood_clips import MoodState as _Mood
        _mood = _Mood(owner.dir).observe(last_user)
        persona = _soc.PersonaSettings(owner.dir).resolve(
            route.get("path") if route.get("path") in ("api", "local")
            else None, actual_model)
        settings = {**settings, "style": "\n".join(
            x for x in (settings.get("style", "").strip(),
                        persona["directive"],
                        _Mood(owner.dir).directive()) if x)}
        messages, meta = build_messages(owner, settings, client_messages,
                                        scopes, session)
        meta["persona"] = {"preset": persona["preset"],
                           "label": persona["label"],
                           "source": persona["source"]}
        meta["mood"] = {"state": _mood["state"], "label": _mood["label"],
                        "action": _mood["action"],
                        "never_blocks_serious": True}
        if restore_meta:
            meta["restore"] = restore_meta
        try:
            answer = provider.chat(messages)
        except Exception as e:  # all candidates failed: clear options
            kind = fm.classify_failure(str(e))
            extra = ""
            if kind in ("quota", "pressure"):
                store.mark_quota_stopped(cfg, session, kind)
                extra = (f"\n⚠️ انتهت حصة هذا الـ API أو توقّف. بدّل "
                         f"النموذج من المنتقي، وعندها سأسألك: "
                         f"{RESTORE_PROMPT}")
            raise GatewayError(redact(str(e))[:900] + extra, 503,
                               "model_unavailable") from e
        route["attempts"] = getattr(provider, "attempts", [])
        route["used"] = getattr(provider, "used_label", "")
        # Bind this API config/key (fingerprint only) to the owner's
        # own conversation record; quota fallback arms restore prompt.
        binding = store.bind(cfg, session)
        route["api_binding"] = binding
        failed_kinds = {x.get("kind") for x in route["attempts"]
                        if not x.get("ok")}
        if failed_kinds & {"quota", "pressure"}:
            pending = store.mark_quota_stopped(
                cfg, session, sorted(failed_kinds & {"quota", "pressure"})[0])
            route["restore_prompt"] = {
                "question": RESTORE_PROMPT,
                "from_provider": pending["from_provider"],
                "from_model": pending["from_model"],
                "reason": pending["reason"],
                "options": ["restore", "new_session"]}
        notice = getattr(provider, "notice", "")
        if notice:
            route["notice"] = notice
            answer = f"{answer}\n\n{notice}"
        prompt_chars = sum(len(m.content) for m in messages)

    answer = redact(str(answer or ""))
    # Preserve continuity: store the turn (redacted before storage) so
    # the next call from any client resumes from this point.
    owner.memory.sessions.add(session, "user", last_user)
    owner.memory.sessions.add(session, "assistant", answer)
    if hasattr(owner, "audit"):
        owner.audit("gateway_call", {
            "token_id": token_record["id"], "model": route.get("model"),
            "slot": route.get("slot"), "session": session,
            "injected_memory_chars": meta["injected_memory_chars"],
            "injected_history": meta["injected_history"]})

    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:24],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": route.get("model", requested_model or "nexus-auto"),
        "choices": [{"index": 0,
                     "message": {"role": "assistant", "content": answer},
                     "finish_reason": "stop"}],
        # Approximate usage (chars/4): backends vary, never claimed exact.
        "usage": {"prompt_tokens": prompt_chars // 4,
                  "completion_tokens": len(answer) // 4,
                  "total_tokens": (prompt_chars + len(answer)) // 4,
                  "estimated": True},
        "nexus": {**meta, "route": route,
                  "safety": {"mode": safety["mode"],
                             "tier": assessment["tier"],
                             "explanation": assessment["explanation"]},
                  "disclaimer": sm.DISCLAIMER,
                  "scopes": scopes, "token_prefix": token_record.get("prefix")},
    }
