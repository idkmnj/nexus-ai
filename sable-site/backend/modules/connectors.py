"""Sable connectors: Telegram / Discord / Slack / WhatsApp.
Tokens live only in the backend (encrypted at rest), never returned to clients.
Without a token the status is honest: configured=false, sending disabled.
With a token, replies are really sent via each platform's official API."""
import json, urllib.request, urllib.error
from . import db
from .security import encrypt, decrypt, redact

NAMES = ("telegram", "discord", "slack", "whatsapp")
_ctx = {}

def init(chat_fn): _ctx["chat_fn"] = chat_fn

def _row(user, name):
    return db.query_one("SELECT * FROM connectors WHERE user_id=? AND name=?", (user, name))

def status(user, name):
    if name not in NAMES: raise ValueError(f"unknown connector: {name}")
    row = _row(user, name)
    cfg = json.loads(decrypt(row["config_enc"]) or "{}") if row else {}
    has_token = bool(cfg.get("token") or cfg.get("webhook_url"))
    return {"name": name, "configured": has_token, "enabled": bool(row["enabled"]) if row else False,
            "allowed_ids": json.loads(row["allowed_ids"]) if row else [],
            "status": "ready" if has_token else "no_token",
            "note": "Token stored encrypted in backend only." if has_token else
                    "No token configured: webhook commands are recorded but no messages can be sent. Add your own bot token to enable sending."}

def save(user, name, body):
    if name not in NAMES: raise ValueError(f"unknown connector: {name}")
    cur = _row(user, name)
    cfg = json.loads(decrypt(cur["config_enc"]) or "{}") if cur else {}
    for field in ("token", "webhook_url", "phone_number_id"):
        if body.get(field): cfg[field] = str(body[field])
    allowed = body.get("allowed_ids")
    if allowed is None: allowed = json.loads(cur["allowed_ids"]) if cur else []
    allowed = [str(x) for x in allowed]
    db.execute("INSERT INTO connectors(user_id,name,config_enc,allowed_ids,enabled,updated_at) VALUES(?,?,?,?,?,?) "
               "ON CONFLICT(user_id,name) DO UPDATE SET config_enc=excluded.config_enc,allowed_ids=excluded.allowed_ids,enabled=excluded.enabled,updated_at=excluded.updated_at",
               (user, name, encrypt(json.dumps(cfg)), json.dumps(allowed),
                1 if body.get("enabled", True) else 0, db.now()))
    db.audit(user, "connector.save", f"{name} has_token={bool(cfg.get('token') or cfg.get('webhook_url'))} allowed={len(allowed)}")
    return status(user, name)

def _send(user, name, target, text):
    """Real send when a token/webhook exists; honest 'not_sent_no_token' otherwise."""
    row = _row(user, name)
    cfg = json.loads(decrypt(row["config_enc"]) or "{}") if row else {}
    try:
        if name == "telegram" and cfg.get("token"):
            _post(f"https://api.telegram.org/bot{cfg['token']}/sendMessage", {"chat_id": target, "text": text})
        elif name in ("discord", "slack") and cfg.get("webhook_url"):
            _post(cfg["webhook_url"], {"content": text} if name == "discord" else {"text": text})
        elif name == "whatsapp" and cfg.get("token") and cfg.get("phone_number_id"):
            _post(f"https://graph.facebook.com/v20.0/{cfg['phone_number_id']}/messages",
                  {"messaging_product": "whatsapp", "to": str(target), "type": "text", "text": {"body": text}},
                  {"Authorization": f"Bearer {cfg['token']}"})
        else:
            return "not_sent_no_token"
        return "sent"
    except Exception as e:
        db.audit(user, "connector.send_error", f"{name}: {redact(str(e))[:200]}")
        return f"send_failed: {redact(str(e))[:200]}"

def _post(url, payload, headers=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status

def _parse(name, body):
    """Return (sender_id, chat_target, text) for each platform's webhook shape."""
    if name == "telegram":
        msg = body.get("message") or body.get("edited_message") or {}
        return str((msg.get("from") or {}).get("id", "")), (msg.get("chat") or {}).get("id"), str(msg.get("text") or "")
    if name == "discord":
        return str((body.get("author") or {}).get("id", body.get("user_id", ""))), body.get("channel_id"), str(body.get("content") or "")
    if name == "slack":
        ev = body.get("event") or body
        return str(ev.get("user", "")), ev.get("channel"), str(ev.get("text") or "")
    # whatsapp cloud api
    try:
        value = body["entry"][0]["changes"][0]["value"]; msg = value["messages"][0]
        return str(msg.get("from", "")), msg.get("from"), str((msg.get("text") or {}).get("body") or "")
    except Exception:
        return str(body.get("from", "")), body.get("from"), str(body.get("text") or "")

def handle_webhook(user, name, body):
    if name not in NAMES: raise ValueError(f"unknown connector: {name}")
    if name == "slack" and body.get("type") == "url_verification":
        return {"challenge": body.get("challenge", "")}
    sender, target, text = _parse(name, body)
    row = _row(user, name)
    allowed = json.loads(row["allowed_ids"]) if row else []
    if allowed and sender not in allowed:
        db.audit(user, "connector.webhook_denied", f"{name} sender={sender}")
        return {"ok": False, "ignored": True, "reason": "sender not in allowed_ids"}
    cmd = text.strip().split()[0].lower() if text.strip() else ""
    if cmd == "/start":
        reply = "Sable Agent V2 connected. Commands: /status /stop /newtask <text>"
    elif cmd == "/status":
        reply = f"Sable status: connector={name} " + json.dumps(status(user, name), ensure_ascii=False)
    elif cmd == "/stop":
        reply = "Sable: stopped current connector session. Send /start to resume."
        db.audit(user, "connector.stop", name)
    elif cmd == "/newtask":
        task_text = text.strip()[len("/newtask"):].strip()
        from . import runtime
        task = runtime.submit(user, {"type": "chat", "payload": {"message": task_text or "hello"}})
        reply = f"Sable: task #{task['id']} queued ({task['status']})."
    elif text.strip():
        result = _ctx["chat_fn"](user, {"message": text}) if _ctx.get("chat_fn") else {}
        reply = str(result.get("reply") or "Sable received your message.")
    else:
        return {"ok": True, "ignored": True, "reason": "empty message"}
    sent = _send(user, name, target, reply) if target is not None else "not_sent_no_target"
    db.audit(user, "connector.webhook", f"{name} cmd={cmd or 'chat'} sent={sent}")
    return {"ok": True, "command": cmd or None, "reply": reply, "delivery": sent}
