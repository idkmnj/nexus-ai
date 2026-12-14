"""Sable skills: local CRUD/import + READ-ONLY link to previous skill indexes.
External sources (never modified, bodies never auto-run):
  1) ~/workspace/tools/registry/skills-index.json  (18 skills, version 1)
  2) ~/workspace/sable-code/bridge/sable_skills_index/shard-*.json (keyword->names)
Classification: explicit blocked/status fields in data win; dangerous-name skills
are blocked_locked forever; registry entries are clean_indexed (scripts_auto_run
false in data); bridge names are indexed_only (name/keywords only, body not in index).
Activation of external skills needs explicit user approval; max 3 active per task."""
import bisect, glob, hashlib, json, os, re, time
from pathlib import Path
from . import db
from .curated import CATALOG as CURATED_CATALOG, BY_NAME as CURATED_BY_NAME

REGISTRY_PATH = Path(os.environ.get("SABLE_SKILLS_REGISTRY",
                     Path.home() / "workspace/tools/registry/skills-index.json"))
BRIDGE_DIR = Path(os.environ.get("SABLE_SKILLS_BRIDGE_DIR",
                  Path.home() / "workspace/sable-code/bridge/sable_skills_index"))
_BLOCKED_WORDS = ("malware", "exploit", "spyware", "keylogger", "credential-theft", "credential_theft",
                  "ransomware", "backdoor", "rootkit", "phishing-kit", "botnet")
_cache = {"external": None, "meta": None, "stamp": None}
_seeded_users = set()  # curated seed check once per user per process

def _external_stamp():
    """Cheap mtime stamp so a changed index is picked up without restart
    (safe cache: never serve a stale skill list forever)."""
    try:
        reg = REGISTRY_PATH.stat().st_mtime if REGISTRY_PATH.exists() else 0
    except OSError:
        reg = 0
    shards = sorted(glob.glob(str(BRIDGE_DIR / "shard-*.json")))
    newest = 0
    for sh in shards:
        try: newest = max(newest, Path(sh).stat().st_mtime)
        except OSError: pass
    return (reg, len(shards), newest)

def _classify(entry):
    raw = str(entry.get("status") or entry.get("scan_status") or entry.get("verdict") or "").lower()
    if entry.get("blocked") or raw in ("blocked", "dangerous", "quarantined", "rejected"):
        return "blocked"
    name = str(entry.get("name", "")).lower()
    if any(w in name for w in _BLOCKED_WORDS):
        return "blocked"
    if raw in ("clean", "verified", "passed"):
        return "clean"
    return None

def load_external(force=False):
    stamp = _external_stamp()
    if _cache["external"] is not None and not force and _cache.get("stamp") == stamp:
        return _cache["external"], _cache["meta"]
    external, meta = [], {"registry_path": str(REGISTRY_PATH), "bridge_dir": str(BRIDGE_DIR),
                          "registry_found": REGISTRY_PATH.exists(), "bridge_shards": 0,
                          "note": "Read-only link. Blocked skills are locked permanently; activation needs user approval; max 3 per task."}
    if REGISTRY_PATH.exists() and REGISTRY_PATH.stat().st_size <= 64 * 1024 * 1024:
        try:
            data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            meta["registry_version"] = data.get("version"); meta["registry_count"] = data.get("count")
            for s in data.get("skills", []):
                cls = _classify(s) or "clean_indexed"
                external.append({"name": s.get("name"), "description": s.get("description", ""),
                                 "source": f"external:registry/{s.get('source','')}", "external": True,
                                 "scan_status": cls, "blocked": cls == "blocked", "locked": cls == "blocked",
                                 "scripts_auto_run": bool(s.get("scripts_auto_run", False)),
                                 "keywords": s.get("keywords", []), "enabled": False})
        except Exception as e:
            meta["registry_error"] = str(e)[:200]
    shards = sorted(glob.glob(str(BRIDGE_DIR / "shard-*.json")))
    meta["bridge_shards"] = len(shards)
    keywords_by_name = {}
    for shard in shards[:256]:
        try:
            if Path(shard).stat().st_size > 64 * 1024 * 1024:
                continue
            index = json.loads(Path(shard).read_text(encoding="utf-8"))
            for keyword, names in index.items():
                for n in names:
                    keywords_by_name.setdefault(n, []).append(keyword)
        except Exception:
            continue
    known = {e["name"] for e in external}
    for name in sorted(keywords_by_name):
        if name in known: continue
        cls = _classify({"name": name}) or "indexed_only"
        external.append({"name": name, "description": "", "source": "external:bridge-index",
                         "external": True, "scan_status": cls, "blocked": cls == "blocked",
                         "locked": cls == "blocked", "scripts_auto_run": False,
                         "keywords": keywords_by_name[name][:20], "enabled": False})
    # One registration per name: a duplicate inside the registry itself
    # (or a case-variant from the bridge) must not eat two selection
    # slots or shadow the first entry. First registration wins.
    _seen_names, _deduped = set(), []
    for _e in external:
        _key = str(_e.get("name") or "").lower()
        if not _key or _key in _seen_names:
            continue
        _seen_names.add(_key); _deduped.append(_e)
    external = _deduped[:200000]  # hard bound on index size in memory
    meta["external_total"] = len(external)
    meta["blocked_total"] = sum(1 for e in external if e["blocked"])
    index = {}
    for i, e in enumerate(external):  # precompute once, not per request
        e["_hay"] = (str(e.get("name", "")) + " " + str(e.get("description", "")) + " "
                     + " ".join(str(k) for k in e.get("keywords", []))).lower()
        e["_name_parts"] = set(re.split(r"[-_\s]+", str(e.get("name", "")).lower()))
        e["_keywords"] = {str(k).lower() for k in e.get("keywords", [])}
        tokens = set(e["_name_parts"]) | e["_keywords"]
        tokens |= set(re.findall(r"[A-Za-z0-9_\-]{3,}|[\u0600-\u06FF]{3,}", e["_hay"]))
        for tok in tokens:
            index.setdefault(tok, []).append(i)
    _cache.update(external=external, meta=meta, stamp=stamp, index=index,
                  index_keys=sorted(index))
    return external, meta

def _external_candidates(words_expanded):
    """Skill indexes that can score >0 for these words, via inverted index
    (exact token + prefix-of-token), instead of scanning every skill."""
    external, _ = load_external()
    index = _cache.get("index") or {}
    hits = set()
    for w in words_expanded:
        hits.update(index.get(w, ()))
        if len(w) >= 3:  # "video" should still find "videos"/"video-gen"
            keys = _cache.get("index_keys") or []
            i = bisect.bisect_left(keys, w)
            while i < len(keys) and keys[i].startswith(w):
                hits.update(index[keys[i]]); i += 1
    return [external[i] for i in hits]

def _row(r):
    r = dict(r); r["tools"] = json.loads(r.get("tools") or "[]"); r["enabled"] = bool(r["enabled"])
    r["external"] = False; r["scan_status"] = "local"; r["blocked"] = False
    curated = CURATED_BY_NAME.get(r["name"])
    if curated:
        r.update({
            "scan_status": "curated_inspected",
            "keywords": curated["keywords"],
            "roles": curated["roles"],
            "license": curated["license"],
            "version": curated["version"],
            "source_url": curated["source"],
        })
    return r

def _configs(user):
    out={}
    for r in db.query("SELECT key,value FROM settings WHERE user_id=? AND key LIKE 'skill_config:%'",(user,)):
        try: out[r["key"].split(":",1)[1]]=json.loads(r["value"])
        except Exception: out[r["key"].split(":",1)[1]]={}
    return out

def set_config(user, body):
    name=str(body.get("name") or "").strip()
    if not name: raise ValueError("skill name required")
    external,_=load_external()
    entry=next((e for e in external if e["name"]==name),None)
    local=db.query_one("SELECT * FROM skills WHERE user_id=? AND name=?",(user,name))
    if entry and entry["blocked"]:
        db.audit(user,"skill.config.blocked_attempt",name)
        raise PermissionError("blocked skill is locked permanently")
    if not entry and not local: raise ValueError(f"skill not found: {name}")
    if not body.get("approved"):
        raise PermissionError("approval_required: skill customization needs explicit approval (approved=true)")
    cfg=body.get("config") or {}
    if not isinstance(cfg,dict): raise ValueError("config must be an object")
    clean={str(k)[:60]:v for k,v in cfg.items() if not any(w in str(k).lower() for w in ("key","token","secret","password"))}
    if len(json.dumps(clean, ensure_ascii=False)) > 8192:
        raise ValueError("skill config too large (8KB max)")
    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
               (user,"skill_config:"+name,json.dumps(clean,ensure_ascii=False)))
    db.audit(user,"skill.config",name)
    return {"name":name,"config":clean}

def _seed_curated(user):
    """Seed inspected local skills once per user; never re-enable a disabled skill."""
    if (db._generation, user) in _seeded_users:
        return
    existing = {r["name"] for r in db.query("SELECT name FROM skills WHERE user_id=?", (user,))}
    rows = [(user, item["name"], item["description"], item["instructions"],
             json.dumps(item["tools"]), 1 if item.get("enabled", True) else 0,
             f"curated:{item['source']}", db.now(), db.now())
            for item in CURATED_CATALOG if item["name"] not in existing]
    if rows:
        db.execute_many(
            "INSERT INTO skills(user_id,name,description,instructions,tools,enabled,source,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)", rows)
        db.audit(user, "skill.curated.seed", f"{len(rows)} skills")
    if len(_seeded_users) > 10000:
        _seeded_users.clear()
    _seeded_users.add((db._generation, user))

def list_skills(user, limit=None, offset=0, q=""):
    """Local skills always in full (small). External index is paginated
    when limit is given (HTTP defaults to 200): the index can hold 100k+
    entries and serializing all of them per request is the audit finding.
    limit=None keeps the legacy full listing for internal callers/tests;
    q filters external by name/description/keywords before slicing."""
    _seed_curated(user)
    cfgs=_configs(user)
    local = [_row(r) for r in db.query("SELECT * FROM skills WHERE user_id=? ORDER BY id", (user,))]
    for it in local: it["config"]=cfgs.get(it["name"],{})
    external, meta = load_external()
    activations = {r["skill_name"]: r for r in db.query(
        "SELECT * FROM external_skill_activations WHERE user_id=?", (user,))}
    # A local (curated/user) skill shadows an external entry of the same
    # name everywhere, not only in find/select: listing both copies made
    # the same skill appear twice and let the shadow copy be "activated"
    # while selection kept using the local one.
    local_names = {s["name"].lower() for s in local}
    pool = [e for e in external if str(e["name"]).lower() not in local_names]
    needle = str(q or "").strip().lower()
    if needle:
        pool = [e for e in pool if needle in e.get("_hay", "")]
    total = len(pool)
    if limit is None:
        page, offset = pool, 0
    else:
        limit = max(0, min(1000, int(limit)))
        offset = max(0, int(offset or 0))
        page = pool[offset:offset + limit]
    ext_out = []
    for e in page:
        item = {k: v for k, v in e.items() if not k.startswith("_")}
        act = activations.get(e["name"])
        item["enabled"] = bool(act and act["enabled"] and act["approved"]) and not e["blocked"]
        item["approved"] = bool(act and act["approved"]); item["config"]=cfgs.get(e["name"],{})
        ext_out.append(item)
    returned = len(ext_out)
    return {"skills": local + ext_out, "local": local, "external": ext_out,
            "external_meta": meta,
            "pagination": {"limit": limit, "offset": offset, "q": needle,
                           "total_external": total,
                           "returned_external": returned,
                           "has_more": offset + returned < total,
                           "next_offset": (offset + returned
                                           if offset + returned < total else None)},
            "rules": {"blocked_locked": True, "activation_requires_approval": True, "max_active_per_task": 3}}

def create(user, body, source="created"):
    if isinstance(body.get("import"), dict): body, source = body["import"], "imported"
    if isinstance(body.get("skill"), dict): body = body["skill"]
    name = str(body.get("name") or "").strip()[:120]
    if not name: raise ValueError("skill name required")
    if any(w in name.lower() for w in _BLOCKED_WORDS):
        db.audit(user, "skill.create.blocked_attempt", name)
        raise ValueError("blocked skill name: locked permanently")
    tools = body.get("tools") or []
    if not isinstance(tools, list) or len(tools) > 50:
        raise ValueError("tools must be a list of at most 50")
    tools = [str(t)[:80] for t in tools]
    # Registration conflict guard: create/import must never hijack a
    # curated or power-tool registration (the upsert below used to
    # silently replace its instructions/source while _row kept labelling
    # it curated_inspected), nor create a case-variant twin that would
    # compete for the same selection slots. Updating your OWN created
    # skill under its exact name stays allowed.
    if name in CURATED_BY_NAME or name.lower().startswith("power:"):
        raise ValueError(f"skill name is reserved by a curated/power registration: {name}")
    _existing = db.query_one(
        "SELECT name,source FROM skills WHERE user_id=? AND lower(name)=lower(?)",
        (user, name))
    if _existing and _existing["name"] != name:
        raise ValueError(f"skill name already exists (case variant): {_existing['name']}")
    if _existing and (str(_existing["source"]).startswith("curated:")
                      or _existing["source"] == "powertool"):
        raise ValueError(f"skill name is reserved by a curated/power registration: {name}")
    if not db.query_one("SELECT id FROM skills WHERE user_id=? AND name=?",
                        (user, name)):
        db.check_guest_quota(
            user, "skills",
            "SELECT COUNT(*) c FROM skills WHERE user_id=? "
            "AND source NOT LIKE 'curated:%'", (user,))
    db.execute("INSERT INTO skills(user_id,name,description,instructions,tools,enabled,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT(user_id,name) DO UPDATE SET description=excluded.description,instructions=excluded.instructions,tools=excluded.tools,enabled=excluded.enabled,source=excluded.source,updated_at=excluded.updated_at",
               (user, name, str(body.get("description", ""))[:2000],
                str(body.get("instructions", ""))[:20000],
                json.dumps(tools), 1 if body.get("enabled", True) else 0, source, db.now(), db.now()))
    db.audit(user, "skill." + source, name)
    return _row(db.query_one("SELECT * FROM skills WHERE user_id=? AND name=?", (user, name)))

def update(user, sid, body):
    cur = db.query_one("SELECT * FROM skills WHERE id=? AND user_id=?", (sid, user))
    if not cur: return None
    new_name = str(body.get("name", cur["name"]))[:120]
    if any(w in new_name.lower() for w in _BLOCKED_WORDS):
        db.audit(user, "skill.update.blocked_attempt", new_name)
        raise PermissionError("blocked skill name: locked permanently")
    if new_name != cur["name"] and (new_name in CURATED_BY_NAME
                                     or new_name.lower().startswith("power:")):
        raise ValueError(f"skill name is reserved by a curated/power registration: {new_name}")
    if new_name != cur["name"] and db.query_one(
            "SELECT id FROM skills WHERE user_id=? AND lower(name)=lower(?) AND id!=?",
            (user, new_name, sid)):
        raise ValueError(f"skill name already exists: {new_name}")
    db.execute("UPDATE skills SET name=?,description=?,instructions=?,tools=?,enabled=?,updated_at=? WHERE id=? AND user_id=?",
               (new_name, str(body.get("description", cur["description"]))[:2000],
                str(body.get("instructions", cur["instructions"]))[:20000],
                json.dumps(body["tools"]) if isinstance(body.get("tools"), list) else cur["tools"],
                1 if body.get("enabled", bool(cur["enabled"])) else 0, db.now(), sid, user))
    return _row(db.query_one("SELECT * FROM skills WHERE id=? AND user_id=?", (sid, user)))

def delete(user, sid):
    if not db.query_one("SELECT id FROM skills WHERE id=? AND user_id=?", (sid, user)): return False
    db.execute("DELETE FROM skills WHERE id=? AND user_id=?", (sid, user))
    db.audit(user, "skill.delete", f"id={sid}")
    return True

def activate_external(user, body):
    name = str(body.get("name") or "").strip()
    external, _ = load_external()
    entry = next((e for e in external if e["name"] == name), None)
    if not entry: raise ValueError(f"external skill not found: {name}")
    _seed_curated(user)
    if db.query_one("SELECT id FROM skills WHERE user_id=? AND lower(name)=lower(?)",
                    (user, name)):
        raise ValueError(f"skill '{name}' is registered locally and shadows the "
                         "external entry; enable/disable the local skill instead")
    if entry["blocked"]:
        db.audit(user, "skill.external.blocked_attempt", name)
        raise PermissionError("blocked skill is locked permanently and can never be activated")
    enabled = bool(body.get("enabled", True))
    if enabled and not body.get("approved"):
        raise PermissionError("approval_required: external skill activation needs explicit user approval (approved=true)")
    db.execute("INSERT INTO external_skill_activations(user_id,skill_name,source,enabled,approved,updated_at) VALUES(?,?,?,?,?,?) "
               "ON CONFLICT(user_id,skill_name) DO UPDATE SET enabled=excluded.enabled,approved=excluded.approved,updated_at=excluded.updated_at",
               (user, name, entry["source"], 1 if enabled else 0, 1 if body.get("approved") else 0, db.now()))
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "skill.external.activate", name, 1 if body.get("approved") else 0, db.now()))
    db.audit(user, "skill.external.activate", f"{name} enabled={enabled}")
    return {"name": name, "enabled": enabled, "source": entry["source"], "scan_status": entry["scan_status"]}

# Arabic <-> English synonyms so a request in either language finds the skill.
_SYNONYMS = {
    "فيديو": ["video", "mp4", "animation", "hyperframes"], "مقطع": ["video", "mp4"],
    "متصفح": ["browser", "playwright", "web"], "لقطة": ["screenshot", "browser"],
    "واجهة": ["ui", "browser", "frontend", "design"], "تصميم": ["design", "ui", "frontend"],
    "كود": ["code", "python", "programming"], "برمجة": ["code", "programming", "python"],
    "مراجعة": ["review", "lint", "code"], "اختبار": ["test", "qa", "testing"],
    "بحث": ["research", "web", "search", "article"], "مقال": ["article", "research", "extract"],
    "ذاكرة": ["memory", "recall", "context"], "تذكر": ["memory", "recall"],
    "أمان": ["security", "audit"], "حماية": ["security", "audit"],
    "مهارة": ["skill", "skills"], "مهارات": ["skills", "skill"],
    "تحليل": ["analyse", "analyze", "reverse"], "تطبيق": ["app", "android", "mobile"],
    "أندرويد": ["android", "mobile"], "هاتف": ["android", "mobile"],
    "قاعدة": ["database", "sql", "sqlite"], "بيانات": ["database", "data", "sql"],
    "خطة": ["plan", "planning"], "تخطيط": ["plan", "planning"],
    "video": ["فيديو"], "browser": ["متصفح"], "code": ["كود"], "test": ["اختبار"],
    "research": ["بحث"], "memory": ["ذاكرة"], "security": ["أمان"], "design": ["تصميم"],
    "هوية": ["identity", "brand", "theme", "palette"], "شعار": ["logo", "brand", "identity"],
    "ألوان": ["palette", "color", "theme"], "ثيم": ["theme", "palette"],
    "حركة": ["motion", "animation", "gsap"], "أنيميشن": ["animation", "motion", "gsap"],
    "موشن": ["motion", "gsap", "animation"], "خطوط": ["typography", "frontend-design"],
    "تدقيق": ["audit", "guidelines", "accessibility"], "تباين": ["contrast", "accessibility"],
    "identity": ["هوية", "brand"], "brand": ["هوية", "شعار"], "motion": ["حركة"],
    "animation": ["حركة", "gsap"], "theme": ["ثيم", "هوية"], "gsap": ["حركة", "motion"],
    # Power pack (power_skills.py): distinctive Arabic terms -> the English
    # name-parts/keywords of the intended skill, so Arabic requests rank it
    # above generic matches (e.g. بيانات -> database).
    "خوارزميات": ["algorithms", "complexity"], "خوارزمية": ["algorithms", "complexity"],
    "تفاوض": ["negotiation", "batna"], "إنتاجية": ["productivity", "blocking"],
    "كوارث": ["disaster", "preparedness"], "كارثة": ["disaster", "preparedness"],
    "بلاغة": ["rhetoric", "balagha"], "عروض": ["prosody", "poetry"],
    "سيناريو": ["screenwriting", "dialogue"], "حوكمة": ["governance", "board"],
    "مشتريات": ["procurement", "vendor"], "عقار": ["estate", "rental"],
    "تأمين": ["insurance", "deductible"], "ضريبة": ["tax", "withholding"],
    "خصوصية": ["privacy", "consent"], "تهديدات": ["threat", "modeling"],
    "تزامن": ["concurrency", "async"], "تبعيات": ["dependency", "audit"],
    "استرجاع": ["retrieval", "rag"], "تنبؤ": ["forecasting", "series"],
    "توصية": ["recommender", "ranking"], "مصفوفات": ["matrix", "eigenvalues"],
    "إنتروبيا": ["entropy", "thermodynamics"], "موائع": ["fluid", "bernoulli"],
    "تسعير": ["pricing", "value"], "منهج": ["curriculum", "outcomes"],
    "امتحان": ["exam", "preparation"], "مفردات": ["vocabulary", "acquisition"],
}

def _request_words(text):
    words = set(re.findall(r"[A-Za-z][A-Za-z_\-]{2,}|[\u0600-\u06FF]{3,}", str(text).lower()))
    # Strip common Arabic prefixes (ال/بال/لل/و) so بالمتصفح matches متصفح.
    stripped = set()
    for w in words:
        for prefix in ("بال", "وال", "ال", "لل", "ب", "ل", "و"):
            if w.startswith(prefix) and len(w) - len(prefix) >= 3:
                stripped.add(w[len(prefix):]); break
    words |= stripped
    expanded = set(words)
    for w in words:
        expanded.update(_SYNONYMS.get(w, []))
    return words, expanded

def _score_skill(skill, words, expanded, with_reasons=True):
    name = str(skill.get("name", "")).lower()
    name_parts = skill.get("_name_parts") or set(re.split(r"[-_\s]+", name))
    keywords = skill.get("_keywords") or {str(k).lower() for k in skill.get("keywords", [])}
    hay = skill.get("_hay")
    if hay is None:
        hay = (name + " " + str(skill.get("description", "")) + " "
               + str(skill.get("instructions", "")) + " " + " ".join(keywords)).lower()
    score, reasons = 0, []
    for w in expanded:
        if w in name_parts or w == name:
            score += 5
            if with_reasons: reasons.append(f"الاسم يطابق «{w}»")
        elif w in keywords:
            score += 4
            if with_reasons: reasons.append(f"كلمة مفتاحية «{w}»")
        elif w in hay:
            score += 1
            if with_reasons: reasons.append(f"يذكر «{w}»")
    if score > 0 and skill.get("scan_status") == "curated_inspected":
        score += 2  # trust bonus only for actual matches, never a baseline
    return score, reasons[:4]


def _light_candidates(user, expanded):
    """Local skills (full rows) + only external skills that can match,
    with per-user activation state. Avoids copying the whole external
    index on every chat/find (the index can hold 100k+ entries)."""
    _seed_curated(user)
    local = [_row(r) for r in db.query("SELECT * FROM skills WHERE user_id=? ORDER BY id", (user,))]
    activations = {r["skill_name"]: r for r in db.query(
        "SELECT * FROM external_skill_activations WHERE user_id=?", (user,))}
    # References into the shared index (no per-request copies); per-user
    # activation state travels in enabled_map, never mutated on the index.
    external = _external_candidates(expanded)
    enabled_map = {}
    for e in external:
        act = activations.get(e["name"])
        if act:
            enabled_map[e["name"]] = bool(act["enabled"] and act["approved"]) and not e["blocked"]
    _, meta = load_external()
    return local, external, meta, enabled_map

def _is_enabled(skill, enabled_map):
    if skill.get("external"):
        return enabled_map.get(skill["name"], False)
    return bool(skill.get("enabled"))

def _attach_haystacks(skills_list):
    """Re-attach precomputed external haystacks for scoring (not serialized:
    find/select return explicit fields only)."""
    external, _ = load_external()
    by_name = {e["name"]: e for e in external}
    for s in skills_list:
        e = by_name.get(s.get("name"))
        if e and s.get("external"):
            s["_hay"], s["_name_parts"] = e.get("_hay"), e.get("_name_parts")

def find_skills(user, body):
    """find-skills: search every linked clean skill, rank for the request, and
    apply at most 3. Local enabled skills apply immediately; external skills
    need explicit approval (approved=true) before activation. Blocked skills
    are locked permanently and never appear as candidates."""
    request = str(body.get("request") or body.get("task") or "").strip()
    if not request: raise ValueError("request required")
    limit = max(1, min(3, int(body.get("limit") or 3)))
    approved = bool(body.get("approved"))
    words, expanded = _request_words(request)
    local, external, meta, enabled_map = _light_candidates(user, expanded)
    local_names = {s["name"] for s in local}
    # A curated local skill shadows an external index entry of the same
    # name, so one skill never eats two of the 3 task slots.
    all_skills = local + [e for e in external if e["name"] not in local_names]
    scored = []
    for s in all_skills:
        if s.get("blocked"): continue
        score, _ = _score_skill(s, words, expanded, with_reasons=False)
        if score > 0:
            scored.append((score, s))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    # Reasons only for the displayed top candidates (not all 20k scored).
    scored = [(score, _score_skill(s, words, expanded)[1], s)
              for score, s in scored[:max(limit, 6)]]
    candidates, applied = [], []
    for score, reasons, s in scored:
        external = bool(s.get("external"))
        enabled = _is_enabled(s, enabled_map)
        needs_approval = external and not enabled
        item = {"name": s["name"], "score": score, "reasons": reasons,
                "source": s.get("source", "local"), "external": external,
                "scan_status": s.get("scan_status"), "enabled": enabled,
                "needs_approval": needs_approval,
                "description": s.get("description", ""),
                "body_in_index": bool(s.get("instructions"))}
        candidates.append(item)
        if len(applied) >= limit or score <= 2:
            continue  # weak/no match: show as candidate, never auto-apply
        if external:
            if enabled:
                applied.append({**item, "applied": True,
                                "instructions": s.get("description", "")})
            elif approved:
                activate_external(user, {"name": s["name"], "enabled": True, "approved": True})
                applied.append({**item, "applied": True, "enabled": True,
                                "needs_approval": False,
                                "instructions": s.get("description", "")})
        elif enabled:
            applied.append({**item, "applied": True,
                            "instructions": s.get("instructions", ""),
                            "tools": s.get("tools", []), "roles": s.get("roles", [])})
        elif approved:
            db.execute("UPDATE skills SET enabled=1,updated_at=? WHERE user_id=? AND name=?",
                       (db.now(), user, s["name"]))
            db.audit(user, "skill.find.enable", s["name"])
            applied.append({**item, "applied": True, "enabled": True,
                            "instructions": s.get("instructions", ""),
                            "tools": s.get("tools", []), "roles": s.get("roles", [])})
    db.audit(user, "skill.find", f"request_sha256={hashlib.sha256(request.encode()).hexdigest()[:16]} applied={[a['name'] for a in applied]}")
    return {"request": request, "candidates": candidates, "applied": applied,
            "max_per_task": 3, "approved": approved,
            "approval_required": any(c["needs_approval"] for c in candidates[:limit]) and not approved,
            "linked": {"local": len(local), "external": meta.get("external_total", 0),
                       "blocked_locked": meta.get("blocked_total", 0),
                       "total": len(local) + meta.get("external_total", 0)},
            "note": "المحظور مقفل نهائياً ولا يظهر. الخارجية تحتاج موافقة صريحة، والحد 3 للمهمة."}

def select_for_task(user, task, limit=3):
    """At most 3 enabled+approved (external) or enabled (local) skills matching
    the task, ranked by find-skills scoring. Blocked never."""
    words, expanded = _request_words(task)
    local, external, _meta, enabled_map = _light_candidates(user, expanded)
    local_names = {s["name"] for s in local}
    scored = []
    for s in local + [e for e in external if e["name"] not in local_names]:
        if s.get("blocked") or not _is_enabled(s, enabled_map): continue
        score, _ = _score_skill(s, words, expanded, with_reasons=False)
        if score > 2: scored.append((score, s))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [{"name": s["name"], "source": s.get("source", "local"),
             "scan_status": s.get("scan_status"),
             "instructions": s.get("instructions") or s.get("description", ""),
             "tools": s.get("tools", []), "roles": s.get("roles", [])}
            for _, s in scored[:limit]]

def enabled_instructions(user):
    return [s for s in list_skills(user, limit=0)["local"] if s["enabled"]]
