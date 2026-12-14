"""Saved conversations: per-user isolated, guest-safe with quotas.

Titles come from the first user message. Every read/write is scoped by
user_id, so one account (or guest) can never see another's chats.
"""
import json
from . import db

MAX_CONTENT = 20000
GUEST_MAX_CONV, GUEST_MAX_MSGS = 50, 500
USER_MAX_CONV, USER_MAX_MSGS = 500, 5000

def _caps(user):
    return (GUEST_MAX_CONV, GUEST_MAX_MSGS) if str(user).startswith("g_") else (USER_MAX_CONV, USER_MAX_MSGS)

def list_conversations(user, limit=50):
    limit = max(1, min(int(limit or 50), 200))
    rows = db.query(
        "SELECT c.id,c.title,c.created_at,c.updated_at,"
        "(SELECT COUNT(*) FROM conversation_messages m WHERE m.conversation_id=c.id) AS messages "
        "FROM conversations c WHERE c.user_id=? ORDER BY c.updated_at DESC,c.id DESC LIMIT ?",
        (user, limit))
    return {"conversations": rows, "total": len(rows)}

def create(user, body=None):
    body = body or {}
    max_conv, _ = _caps(user)
    row = db.query_one("SELECT COUNT(*) n FROM conversations WHERE user_id=?", (user,))
    if row and row["n"] >= max_conv:
        raise PermissionError("conversation_quota: وصلت حد المحادثات المحفوظة، احذف قديمة أولاً")
    title = str(body.get("title") or "")[:80]
    cid = db.execute(
        "INSERT INTO conversations(user_id,title,created_at,updated_at) VALUES(?,?,?,?)",
        (user, title, db.now(), db.now()))
    return {"id": cid, "title": title}

def _own(user, cid):
    row = db.query_one("SELECT * FROM conversations WHERE id=? AND user_id=?", (int(cid), user))
    if not row:
        raise KeyError("conversation_not_found")
    return row

def get(user, cid):
    conv = _own(user, cid)
    msgs = db.query(
        "SELECT id,role,content,who,created_at FROM conversation_messages "
        "WHERE conversation_id=? AND user_id=? ORDER BY id", (conv["id"], user))
    for m in msgs:
        try: m["who"] = json.loads(m["who"]) if m["who"] else None
        except Exception: m["who"] = None
    return {"conversation": conv, "messages": msgs}

def append(user, cid, body):
    conv = _own(user, cid)
    _, max_msgs = _caps(user)
    row = db.query_one("SELECT COUNT(*) n FROM conversation_messages WHERE conversation_id=?", (conv["id"],))
    if row and row["n"] >= max_msgs:
        raise PermissionError("conversation_quota: المحادثة طويلة جداً، ابدأ محادثة جديدة")
    role = str(body.get("role") or "")
    if role not in ("me", "ai", "user", "assistant"):
        raise ValueError("role must be me/ai")
    role = "me" if role in ("me", "user") else "ai"
    content = str(body.get("content") or "")[:MAX_CONTENT]
    if not content.strip():
        raise ValueError("empty message")
    who = body.get("who") if isinstance(body.get("who"), dict) else None
    mid = db.execute(
        "INSERT INTO conversation_messages(conversation_id,user_id,role,content,who,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (conv["id"], user, role, content,
         json.dumps(who, ensure_ascii=False)[:300] if who else "", db.now()))
    title = conv["title"]
    if role == "me" and not title:
        title = " ".join(content.split())[:60]
    db.execute("UPDATE conversations SET title=?,updated_at=? WHERE id=? AND user_id=?",
               (title, db.now(), conv["id"], user))
    return {"id": mid, "conversation_id": conv["id"], "title": title}

def delete(user, cid):
    conv = _own(user, cid)
    db.execute("DELETE FROM conversation_messages WHERE conversation_id=? AND user_id=?", (conv["id"], user))
    db.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (conv["id"], user))
    db.audit(user, "conversation.delete", str(conv["id"]))
    return {"ok": True, "deleted": conv["id"]}

def delete_all(user):
    db.execute("DELETE FROM conversation_messages WHERE user_id=?", (user,))
    n = db.execute_count("DELETE FROM conversations WHERE user_id=?", (user,))
    db.audit(user, "conversation.delete_all", str(n))
    return {"ok": True, "deleted": n}
