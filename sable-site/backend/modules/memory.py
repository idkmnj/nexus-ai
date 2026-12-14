"""Sable layered memory (Hermes-style, Sable identity): SQLite, per-user isolated.
Layers: working (current session) -> episodic (events) -> semantic (facts) -> procedural (how-to/skills).
Consolidation promotes working items to episodic.

At rest, title/content/tags are sealed per user (modules/vault.py, purpose
"memory", context=field name): a DB leak shows no conversation text, and
another user's key cannot open them. Search therefore decrypts in-process
over a bounded scan (SEARCH_SCAN_CAP newest/most-important rows) instead of
SQL LIKE over plaintext -- the honest cost of encryption at rest."""
import json, re
from . import agent_brain, db
from .security import redact, encrypt, decrypt

SEARCH_SCAN_CAP = 5000
_FIELDS = ("title", "content", "tags")

def _enc(user, field, value):
    return encrypt(user, "memory", value, field)

def _dec_row(user, row):
    if row is None:
        return None
    row = dict(row)
    for f in _FIELDS:
        if row.get(f):
            plain = decrypt(user, "memory", row[f], f)
            if not plain:
                row["_decrypt_failed"] = True
            row[f] = plain
    return row

def _dec_rows(user, rows):
    return [_dec_row(user, r) for r in rows]

LAYERS = ("working", "episodic", "semantic", "procedural")
MAX_CONTENT, MAX_TITLE, MAX_TAGS = 20000, 200, 500

def _clamp_importance(v):
    try: return max(0, min(5, int(v)))
    except (TypeError, ValueError): return 1

def list_memory(user, q="", layer="", limit=None, offset=0):
    """Bounded listing. Without q, LIMIT is pushed into SQL and only the
    returned page is decrypted. With q, ciphertext cannot be LIKE-matched,
    so a bounded scan (SEARCH_SCAN_CAP) is decrypted and filtered."""
    sql, params = "SELECT * FROM memory_items WHERE user_id=?", [user]
    if layer in LAYERS: sql += " AND layer=?"; params.append(layer)
    sql += " ORDER BY importance DESC, id DESC"
    if q:
        rows = _dec_rows(user, db.query(sql + " LIMIT ?", params + [SEARCH_SCAN_CAP]))
        needle = str(q).lower()
        rows = [r for r in rows if needle in (r["title"] + "\n" + r["content"]
                                              + "\n" + r["tags"]).lower()]
        if limit is not None:
            start = max(0, int(offset))
            rows = rows[start:start + max(1, min(1000, int(limit)))]
        return rows
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [max(1, min(1000, int(limit))), max(0, int(offset))]
    return _dec_rows(user, db.query(sql, params))

def create(user, body):
    content = str(body.get("content") or "").strip()
    if not content: raise ValueError("content required")
    layer = body.get("layer") if body.get("layer") in LAYERS else "semantic"
    if layer != "working":
        db.check_guest_quota(
            user, "memory",
            "SELECT COUNT(*) c FROM memory_items WHERE user_id=? AND layer!='working'",
            (user,))
    mid = db.execute("INSERT INTO memory_items(user_id,title,content,tags,layer,importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (user, _enc(user, "title", str(body.get("title", ""))[:MAX_TITLE]),
                      _enc(user, "content", content[:MAX_CONTENT]),
                      _enc(user, "tags", str(body.get("tags", ""))[:MAX_TAGS]), layer,
                      _clamp_importance(body.get("importance", 1)), db.now(), db.now()))
    db.audit(user, "memory.create", f"id={mid} layer={layer}")
    if layer == "working" and mid % 50 == 0:
        # Bound growth: chat appends a working item per message; keep the
        # newest 500 working items per user (semantic facts untouched).
        db.execute("DELETE FROM memory_items WHERE user_id=? AND layer='working' "
                   "AND id NOT IN (SELECT id FROM memory_items WHERE user_id=? "
                   "AND layer='working' ORDER BY id DESC LIMIT 500)", (user, user))
    return _dec_row(user, db.query_one(
        "SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user)))

def update(user, mid, body):
    cur = _dec_row(user, db.query_one(
        "SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user)))
    if not cur: return None
    db.execute("UPDATE memory_items SET title=?,content=?,tags=?,layer=?,importance=?,updated_at=? WHERE id=? AND user_id=?",
               (_enc(user, "title", str(body.get("title", cur["title"]))[:MAX_TITLE]),
                _enc(user, "content", str(body.get("content", cur["content"]))[:MAX_CONTENT]),
                _enc(user, "tags", str(body.get("tags", cur["tags"]))[:MAX_TAGS]),
                body["layer"] if body.get("layer") in LAYERS else cur["layer"],
                _clamp_importance(body.get("importance", cur["importance"])), db.now(), mid, user))
    return _dec_row(user, db.query_one(
        "SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user)))

def delete(user, mid):
    if not db.query_one("SELECT id FROM memory_items WHERE id=? AND user_id=?", (mid, user)): return False
    db.execute("DELETE FROM memory_items WHERE id=? AND user_id=?", (mid, user))
    db.audit(user, "memory.delete", f"id={mid}")
    return True

def search(user, q, limit=5):
    """Recall search over decrypted rows (bounded scan): exact phrase OR
    any significant token, ranked by token hits, importance, recency."""
    limit = max(1, min(50, int(limit or 5)))
    q = str(q or "").strip()
    if not q:
        return list_memory(user, "", limit=limit)
    tokens = []
    for tok in re.findall(r"[A-Za-z0-9_\-]{3,}|[\u0600-\u06FF]{3,}", q.lower()):
        if tok not in tokens:
            tokens.append(tok)
        if len(tokens) >= 6:
            break
    rows = _dec_rows(user, db.query(
        "SELECT * FROM memory_items WHERE user_id=? "
        "ORDER BY importance DESC, id DESC LIMIT ?", (user, SEARCH_SCAN_CAP)))
    # BM25 over Arabic-normalized tokens (ة/ه, ى/ي, ال-, light stemming)
    # + importance/recency + diversity; substring logic below is fallback
    # for exact phrases BM25 tokenization would miss.
    hits = agent_brain.retrieve(q, rows, limit=limit)
    if hits:
        return hits
    def hay(r):
        return (r["title"] + "\n" + r["content"] + "\n" + r["tags"]).lower()
    if len(tokens) <= 1:
        needle = q.lower()
        return [r for r in rows if needle in hay(r)][:limit]
    scored = []
    for r in rows:
        h = hay(r)
        hits = sum(1 for t in tokens if t in h)
        if hits:
            scored.append((hits, r["importance"], r["id"], r))
    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [r for _, _, _, r in scored[:limit]]

def consolidate(user):
    """Promote working memory to episodic (end-of-session consolidation).
    Rowcount from the UPDATE itself: no fetch-all-ids pass first."""
    n = db.execute_count("UPDATE memory_items SET layer='episodic',updated_at=? WHERE user_id=? AND layer='working'", (db.now(), user))
    db.audit(user, "memory.consolidate", f"promoted={n}")
    return {"promoted_working_to_episodic": n}

def layer_counts(user):
    counts = {l: 0 for l in LAYERS}
    for r in db.query("SELECT layer, COUNT(*) c FROM memory_items WHERE user_id=? GROUP BY layer", (user,)):
        if r["layer"] in counts: counts[r["layer"]] = r["c"]
    return counts

def compress(user, body):
    """Hermes-style compression: fold working+episodic into one semantic summary."""
    if not body.get("approved"):
        raise PermissionError("approval_required: memory compression rewrites memory; needs explicit approval (approved=true)")
    rows=_dec_rows(user, db.query("SELECT * FROM memory_items WHERE user_id=? AND layer IN ('working','episodic') ORDER BY importance DESC,id LIMIT 1000",(user,)))
    if not rows: return {"compressed":0,"summary_id":None,"note":"nothing to compress"}
    budget=max(500,min(20000,int(body.get("budget_chars") or 6000)))
    chars_before=sum(len(r["content"]) for r in rows)
    # Extractive compression: highest-importance first, condensed head per
    # item, whole items until budget spent — no blind mid-sentence cut.
    lines, used, kept = [], 0, 0
    for r in rows:
        head=" ".join(str(r["content"]).split())[:400]
        line=f"- [{r['layer']}] {r['title']}: {head}" if r["title"] else f"- [{r['layer']}] {head}"
        if used+len(line)+1>budget and kept: break
        lines.append(line); used+=len(line)+1; kept+=1
    if kept<len(rows):
        lines.append(f"[{len(rows)-kept} lower-importance items folded by count only]")
    text="\n".join(lines)[:budget]
    mid=db.execute("INSERT INTO memory_items(user_id,title,content,tags,layer,importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                   (user,_enc(user,"title","compressed summary"),
                    _enc(user,"content",text),_enc(user,"tags","compressed"),
                    "semantic",3,db.now(),db.now()))
    # Delete only the rows actually folded (<=1000); anything beyond the
    # cap stays untouched instead of being silently wiped unsummarised.
    ids=[r["id"] for r in rows]
    db.execute("DELETE FROM memory_items WHERE user_id=? AND id IN (%s)" % ",".join("?"*len(ids)),(user,*ids))
    db.audit(user,"memory.compress",f"folded={len(rows)} kept={kept} chars={chars_before}->{len(text)} summary={mid}")
    return {"compressed":len(rows),"summary_id":mid,"layer":"semantic","kept_items":kept,
            "chars_before":chars_before,"chars_after":len(text)}

_FACT_PATTERNS=[
 (r"(?:اسمي|my name is)\s+([^.,،\n]{2,40})","name"),
 (r"(?:أفضل|افضل|أحب|احب|i prefer|i like)\s+([^.,،\n]{2,80})","preference"),
 (r"(?:مشروعي|مشروعنا|my project is)\s+([^.,،\n]{2,80})","project"),
 (r"(?:أعمل على|اعمل على|working on)\s+([^.,،\n]{2,80})","work"),
 (r"(?:تذكر أن|تذكر ان|remember that)\s+([^\n]{3,160})","fact"),
]
def extract_facts(user, text, save=True):
    facts=[]
    for pat,kind in _FACT_PATTERNS:
        for m in re.finditer(pat,str(text or ""),re.I):
            val=redact(m.group(1).strip())[:160]
            if kind in ("name","preference"):
                val=re.split(r"\s+و(?=[\u0600-\u06FF]{3,})",val)[0].strip()
            if val and val not in [f["value"] for f in facts]:
                facts.append({"kind":kind,"value":val})
    saved=0
    if save:
        # Dedup against decrypted semantic memory (ciphertext equality in
        # SQL is meaningless: every seal uses a fresh nonce).
        existing = {r["content"] for r in list_memory(user, "", "semantic", limit=1000)}
        for f in facts:
            content=f"{f['kind']}: {f['value']}"
            if content not in existing:
                try:
                    create(user,{"title":f["kind"],"content":content,"layer":"semantic","tags":"fact,"+f["kind"],"importance":2})
                    saved+=1
                except PermissionError:
                    pass  # guest quota full: chat reply must still go out
    if facts: db.audit(user,"memory.extract_facts",f"facts={len(facts)} saved={saved}")
    return {"facts":facts,"saved":saved}

def export_memory(user):
    items=list_memory(user)
    db.audit(user,"memory.export",f"items={len(items)}")
    return {"format":"sable-memory-v1","user":user,"items":[
        {k:i[k] for k in ("title","content","tags","layer","importance")} for i in items]}

def import_memory(user, body):
    if not body.get("approved"):
        raise PermissionError("approval_required: importing memory needs explicit approval (approved=true)")
    items=body.get("items") or (body.get("data") or {}).get("items") or []
    if not isinstance(items,list) or len(items)>500:
        raise ValueError("items must be a list of at most 500")
    # One transaction for the whole import (was insert+audit+select and
    # two commits per item). Same clamps/redaction as create() applied.
    now = db.now()
    rows = [(user, _enc(user, "title", str(i.get("title", ""))[:120]),
             _enc(user, "content", redact(str(i["content"]).strip())[:4000]),
             _enc(user, "tags", str(i.get("tags", ""))[:200]),
             i.get("layer") if i.get("layer") in LAYERS else "semantic",
             _clamp_importance(i.get("importance", 1)), now, now)
            for i in items
            if isinstance(i, dict) and str(i.get("content") or "").strip()]
    if str(user).startswith("g_") and rows:
        # Batch insert bypasses create(), so enforce the guest quota here
        # for the whole batch before inserting any of it.
        cur = db.query_one(
            "SELECT COUNT(*) c FROM memory_items WHERE user_id=? "
            "AND layer!='working'", (user,))
        if cur and cur["c"] + len(rows) > db.GUEST_LIMITS["memory"]:
            raise PermissionError(
                "guest_limited: guest memory quota reached "
                f"({db.GUEST_LIMITS['memory']}); sign in with email for more.")
    if rows:
        db.execute_many(
            "INSERT INTO memory_items(user_id,title,content,tags,layer,importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            rows)
    db.audit(user, "memory.import", f"items={len(rows)}")
    return {"imported": len(rows)}
