"""Sable layered memory (Hermes-style, Sable identity): SQLite, per-user isolated.
Layers: working (current session) -> episodic (events) -> semantic (facts) -> procedural (how-to/skills).
Consolidation promotes working items to episodic."""
import json, re
from . import db
from .security import redact

LAYERS = ("working", "episodic", "semantic", "procedural")
MAX_CONTENT, MAX_TITLE, MAX_TAGS = 20000, 200, 500

def _clamp_importance(v):
    try: return max(0, min(5, int(v)))
    except (TypeError, ValueError): return 1

def list_memory(user, q="", layer="", limit=None, offset=0):
    """Bounded listing: LIMIT pushed into SQL (never fetch-all-then-slice).
    limit=None reserved for export/compress/clear which truly need all."""
    sql, params = "SELECT * FROM memory_items WHERE user_id=?", [user]
    if layer in LAYERS: sql += " AND layer=?"; params.append(layer)
    if q:
        esc = str(q).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        sql += " AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')"
        params += [f"%{esc}%"] * 3
    sql += " ORDER BY importance DESC, id DESC"
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [max(1, min(1000, int(limit))), max(0, int(offset))]
    return db.query(sql, params)

def create(user, body):
    content = str(body.get("content") or "").strip()
    if not content: raise ValueError("content required")
    layer = body.get("layer") if body.get("layer") in LAYERS else "semantic"
    mid = db.execute("INSERT INTO memory_items(user_id,title,content,tags,layer,importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (user, str(body.get("title", ""))[:MAX_TITLE], content[:MAX_CONTENT],
                      str(body.get("tags", ""))[:MAX_TAGS], layer,
                      _clamp_importance(body.get("importance", 1)), db.now(), db.now()))
    db.audit(user, "memory.create", f"id={mid} layer={layer}")
    return db.query_one("SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user))

def update(user, mid, body):
    cur = db.query_one("SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user))
    if not cur: return None
    db.execute("UPDATE memory_items SET title=?,content=?,tags=?,layer=?,importance=?,updated_at=? WHERE id=? AND user_id=?",
               (str(body.get("title", cur["title"]))[:MAX_TITLE],
                str(body.get("content", cur["content"]))[:MAX_CONTENT],
                str(body.get("tags", cur["tags"]))[:MAX_TAGS],
                body["layer"] if body.get("layer") in LAYERS else cur["layer"],
                _clamp_importance(body.get("importance", cur["importance"])), db.now(), mid, user))
    return db.query_one("SELECT * FROM memory_items WHERE id=? AND user_id=?", (mid, user))

def delete(user, mid):
    if not db.query_one("SELECT id FROM memory_items WHERE id=? AND user_id=?", (mid, user)): return False
    db.execute("DELETE FROM memory_items WHERE id=? AND user_id=?", (mid, user))
    db.audit(user, "memory.delete", f"id={mid}")
    return True

def search(user, q, limit=5):
    return list_memory(user, q, limit=max(1, min(50, int(limit or 5))))

def consolidate(user):
    """Promote working memory to episodic (end-of-session consolidation)."""
    rows = db.query("SELECT id FROM memory_items WHERE user_id=? AND layer='working'", (user,))
    db.execute("UPDATE memory_items SET layer='episodic',updated_at=? WHERE user_id=? AND layer='working'", (db.now(), user))
    db.audit(user, "memory.consolidate", f"promoted={len(rows)}")
    return {"promoted_working_to_episodic": len(rows)}

def layer_counts(user):
    counts = {l: 0 for l in LAYERS}
    for r in db.query("SELECT layer, COUNT(*) c FROM memory_items WHERE user_id=? GROUP BY layer", (user,)):
        if r["layer"] in counts: counts[r["layer"]] = r["c"]
    return counts

def compress(user, body):
    """Hermes-style compression: fold working+episodic into one semantic summary."""
    if not body.get("approved"):
        raise PermissionError("approval_required: memory compression rewrites memory; needs explicit approval (approved=true)")
    rows=db.query("SELECT * FROM memory_items WHERE user_id=? AND layer IN ('working','episodic') ORDER BY importance DESC,id",(user,))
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
                   (user,"compressed summary",text,"compressed","semantic",3,db.now(),db.now()))
    db.execute("DELETE FROM memory_items WHERE user_id=? AND layer IN ('working','episodic')",(user,))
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
        for f in facts:
            content=f"{f['kind']}: {f['value']}"
            if not db.query_one("SELECT id FROM memory_items WHERE user_id=? AND content=?",(user,content)):
                create(user,{"title":f["kind"],"content":content,"layer":"semantic","tags":"fact,"+f["kind"],"importance":2})
                saved+=1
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
    n=0
    for i in items:
        if isinstance(i,dict) and str(i.get("content") or "").strip():
            create(user,{"title":str(i.get("title",""))[:120],"content":redact(i["content"])[:4000],
                         "tags":str(i.get("tags",""))[:200],
                         "layer":i.get("layer") if i.get("layer") in LAYERS else "semantic",
                         "importance":_clamp_importance(i.get("importance",1))})
            n+=1
    db.audit(user,"memory.import",f"items={n}")
    return {"imported":n}
