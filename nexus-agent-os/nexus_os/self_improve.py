"""Self-improvement: skill capture/reuse + preference learning.

Deterministic and offline. Captured skills are approval-gated through
SkillManager.propose; learned preferences/rules go to the user's own
bounded MEMORY.md/USER.md (which pgstore syncs to Neon per-user), with
secret redaction and anti-poisoning guards. Nothing crosses tenants:
callers pass only the current user's memory/skills objects.
"""
import json
import re

from .memory import normalize_text
from .routing import classify_task
from .security import redact

_PREF = re.compile(
    r"(أفضل|افضل|فضّل|فضل|دائما|دائماً|لا تستخدم|لا تستعمل|تجنب|"
    r"prefer|always|never use|avoid|remember that|تذكر أن|تذكر ان|"
    r"قاعدة:|rule:)", re.IGNORECASE)
_POISON = re.compile(
    r"(ignore (all )?(previous|prior|system)|تجاهل (التعليمات|النظام)|"
    r"system prompt|كلمة المرور|password is|api[_ ]?key is|token is)",
    re.IGNORECASE)
_STOP = set("في من إلى على أن ما لا هو هي كان هذا هذه مع عن بعد قبل عند "
            "the a an and or to of in on for with is are be".split())


def _tokens(text):
    return [t for t in re.findall(r"[\w\u0600-\u06FF]+",
            normalize_text(text or "")) if t not in _STOP and len(t) > 2]


def match_skills(skills, task, limit=2, min_score=0.25):
    """Rank approved skills by token overlap with the task (AR-normalized)."""
    if not skills:
        return []
    task_tokens = set(_tokens(task))
    if not task_tokens:
        return []
    scored = []
    for s in skills.list_skills():
        body_tokens = set(_tokens(s.name + " " + s.description))
        if not body_tokens:
            continue
        score = len(task_tokens & body_tokens) / max(1, len(body_tokens))
        if score >= min_score:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    # Cross-model retrieval: matching ignores source model/path, so a
    # skill learned on local Qwen applies on API and vice versa — but
    # only inside this user's own SkillManager (tenant isolation).
    return [{"name": s.name, "description": s.description,
             "score": round(score, 3), "body": s.body()[:4000],
             "source_model": getattr(s, "source_model", ""),
             "source_path": getattr(s, "source_path", "")}
            for score, s in scored[:limit]]


def source_tag(provider=None, model=""):
    """Classify (model, path) for skill provenance. Local = localhost/
    LAN Ollama/llama-server or local Qwen names; else API. No keys/URLs
    with credentials are ever returned."""
    cfg = getattr(provider, "cfg", None)
    model = redact(str(model or getattr(cfg, "model", "") or ""))[:80]
    base = str(getattr(cfg, "base_url", "") or "").lower()
    local = (any(h in base for h in ("127.0.0.1", "localhost", "192.168.",
                                     "10.", "172.16.", ":11434", ":8080"))
             or model in (LOCAL_FAST, LOCAL_DEEP)
             or model.startswith(("qwen3:", "qwen3-")))
    return model, ("local" if local else "api")


def capture_skill(skills, task, final, tool_log, source_model="",
                  source_path=""):
    """Propose a reusable skill from a successful multi-tool run.

    Returns proposal message or None. Failed/blocked runs never capture.
    """
    if not skills or not tool_log or len(tool_log) < 2:
        return None
    if not final or final.startswith(("Stopped", "⏹", "🛑", "⏸")):
        return None
    if any(str(e.get("result", "")).startswith(("ERROR", "BLOCKED", "PAUSED"))
           for e in tool_log[-3:]):
        return None
    steps = "\n".join(
        f"{i+1}. {e['tool']}({json.dumps(e.get('args', {}), ensure_ascii=False)})"
        f" -> {str(e.get('result', ''))[:160]}"
        for i, e in enumerate(tool_log[-12:]))
    steps += ("\n\nتحقق: أعد فحص النتيجة مقابل المهمة قبل الإنهاء؛ "
              "عند الفشل صحّح الخطوة ولا تكررها كما هي.")
    # Only the user's own task steps/patterns are stored, approval-gated.
    # No weight training and no harvesting/distillation of closed-model
    # outputs: steps come from tool calls executed for this user.
    return skills.propose(redact(task[:60]),
                          f"Learned workflow: {redact(task[:80])}",
                          redact(steps),
                          source_model=redact(str(source_model))[:80],
                          source_path=source_path if source_path in
                          ("local", "api", "manual") else "")


def learn_preferences(memory, task):
    """Extract explicit preferences/rules into USER.md/MEMORY.md.

    Anti-poisoning: instruction-override or credential statements are
    never learned. Deduped, redacted, bounded by the memory files.
    """
    out = {"user": False, "memory": False, "rejected": False}
    if not memory or not task:
        return out
    if _POISON.search(task):
        out["rejected"] = True
        return out
    if _PREF.search(task):
        note = f"تفضيل/قاعدة: {redact(task.strip()[:180])}"
        if note not in memory.user.read():
            memory.user.append(note)
            out["user"] = True
    return out


def learn_from_success(memory, task, final):
    """Record a bounded success note so later runs recall what worked."""
    out = {"memory": False}
    if not memory or not final or final.startswith(("Stopped", "⏹", "🛑")):
        return out
    note = f"نجحت مهمة: {redact(task.strip()[:140])}"
    if note not in memory.facts.read():
        memory.facts.append(note)
        out["memory"] = True
    return out


LOCAL_FAST = "qwen3:30b-a3b"   # MoE, 3B active: fast replies
LOCAL_DEEP = "qwen3:32b"       # dense: deep reasoning/coding


def local_model_for(task):
    """Smart routing for the 30GB local path: fast vs deep model name."""
    decision = classify_task(task)
    model = LOCAL_DEEP if decision["tier"] == "reasoning" else LOCAL_FAST
    return {"model": model, "tier": decision["tier"],
            "reasons": decision["reasons"],
            "note": "نموذج واحد محمّل بوقت واحد على 30GB RAM"}


REASONING_PROTOCOL = (
    "\n\nStructured reasoning protocol: (1) restate the goal and "
    "constraints, (2) plan the smallest verifiable steps, (3) execute "
    "with tools when useful, (4) self-review the result against the "
    "task and tool evidence before answering, (5) state limits "
    "honestly. Reuse a matched learned skill when one is provided; "
    "apply learned preferences/rules from memory. Never invent "
    "results, counts, or file states.")


# --- comprehensive conversation learning (same user only) ----------------
# Extracts ideas/style/steps/solutions/preferences/context from the user's
# own conversations (local or API path) into that user's bounded
# MEMORY.md/USER.md, which pgstore syncs to Neon per-user. Callers pass
# only the current user's Memory object, so nothing crosses tenants.
# Path separation and the API restore yes/no flow are untouched: learning
# never moves context between paths or users, it only enriches the same
# user's memory. Anti-poisoning + secret redaction apply to every note.
_CATEGORIES = [
    ("تفضيل", _PREF),
    ("فكرة", re.compile(r"(فكرة|فكرتي|أقترح|اقترح|idea|propose)", re.I)),
    ("أسلوب", re.compile(r"(أسلوب|اسلوب|نبرة|بالعراقي|مختصر|مفصل|style|tone)", re.I)),
    ("خطوات", re.compile(r"(خطوة|خطوات|أولاً|اولا|ثم |بعدها|step|first.*then)", re.I)),
    ("حل", re.compile(r"(الحل|حلها|تم حل|نجح|اشتغل|solution|fixed|works)", re.I)),
    ("سياق", re.compile(r"(مشروعي|اسمي|أعمل|اعمل|هدفي|my project|my name|goal)", re.I)),
]


def learn_from_conversation(memory, user_text, assistant_text="",
                            source_path="", source_model=""):
    """Learn bounded, categorized notes from one conversation turn.

    Returns {learned:[categories], rejected:bool}. Poisoned or
    credential-bearing turns learn nothing. Deduped and redacted.
    """
    out = {"learned": [], "rejected": False}
    if not memory:
        return out
    combined = f"{user_text or ''}\n{assistant_text or ''}"
    if _POISON.search(combined):
        out["rejected"] = True
        return out
    src = source_path if source_path in ("local", "api") else ""
    for cat, pat in _CATEGORIES:
        # Preferences/style/context come from the user; steps/solutions
        # may come from a successful assistant reply too.
        hay = user_text or ""
        if cat in ("خطوات", "حل") and assistant_text:
            hay = combined
        m = pat.search(hay)
        if not m:
            continue
        snippet = redact(hay.strip().replace("\n", " ")[:180])
        model = redact(str(source_model or ""))[:40].replace("]", "")
        tag = "@" + src + (":" + model if model else "") if src else ""
        note = f"[تعلم:{cat}{tag}] {snippet}"
        target = memory.user if cat in ("تفضيل", "أسلوب") else memory.facts
        if note not in target.read():
            target.append(note)
            out["learned"].append(cat)
    return out


def recall_learnings(memory, task, limit=5):
    """Retrieve this user's learned notes relevant to the task."""
    if not memory or not task:
        return []
    task_tokens = set(_tokens(task))
    if not task_tokens:
        return []
    scored = []
    for text in (memory.facts.read(), memory.user.read()):
        for line in text.splitlines():
            if "[تعلم:" not in line and "تفضيل/قاعدة" not in line:
                continue
            overlap = len(task_tokens & set(_tokens(line)))
            if overlap:
                scored.append((overlap, line.strip()[:300]))
    scored.sort(key=lambda x: -x[0])
    seen, out = set(), []
    for _, line in scored:
        if line not in seen:
            seen.add(line)
            out.append(line)
        if len(out) >= limit:
            break
    return out


def verify_learning(memory, query):
    """Proof check: what did the agent learn matching this query?"""
    hits = recall_learnings(memory, query, limit=10)
    return {"learned": bool(hits), "notes": hits,
            "scope": "same user only"}
