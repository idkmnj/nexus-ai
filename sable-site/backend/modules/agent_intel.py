"""Sable agent intelligence (batch 8): what every AI wishes it had, built
deterministically and honestly — no fake "smarter model" claim.

Nine agents think better together when the *coordination* is engineered:
  route_task   — which of the 9 lead/support/skip for THIS task, with
                 reasons (Arabic+English signals), effort + risk estimate.
  consensus    — weighted vote over agent proposals; agreement score,
                 dissent preserved (never silently dropped), contradiction
                 flags (negation pairs ar/en), confidence calibrated by
                 evidence, not by how confident the text sounds.
  debate       — propose -> critique (rubric: evidence/specificity/risk/
                 testability) -> revise hints -> winner + merged checks.
  plan_quality — DAG audit: cycles, missing deps/owners/checks, score.
  self_check   — claim audit of an answer: numbers/dates/citations that
                 carry no evidence marker are flagged unverified.

All pure functions over caller-supplied text: no network, no keys, no
execution, nothing runs without the user's visible approval elsewhere.
"""
import re
from . import agent_brain

ROLES = ["planner", "researcher", "executor", "programmer", "code_reviewer",
         "security_auditor", "qa_tester", "memory_skills", "coordinator"]
ROLE_AR = {"planner": "المخطط", "researcher": "الباحث", "executor": "المنفذ",
           "programmer": "المبرمج", "code_reviewer": "مراجع الكود",
           "security_auditor": "مدقق الأمان", "qa_tester": "المختبر",
           "memory_skills": "الذاكرة والمهارات", "coordinator": "المنسق"}

# Signal words per role (ar+en). A role "leads" only on real signal;
# planner+coordinator always frame, security/qa always guard code-ish work.
_SIGNALS = {
    "researcher": ["ابحث", "بحث", "مصادر", "قارن", "research", "compare",
                   "sources", "investigate", "دراسة", "أخبار", "news",
                   "firecrawl", "posthog", "تحليلات", "funnel"],
    "programmer": ["كود", "برمج", "دالة", "bug", "code", "function", "python",
                   "javascript", "api", "تطبيق", "موقع", "script", "fix"],
    "code_reviewer": ["راجع الكود", "review", "refactor", "نظف الكود"],
    "security_auditor": ["أمان", "حماية", "تشفير", "اختراق", "security",
                         "encrypt", "auth", "تسجيل الدخول", "password",
                         "tfsec", "sbom", "cyclonedx", "webhook", "ويبهوك",
                         "composio", "مفاتيح"],
    "qa_tester": ["اختبر", "اختبار", "test", "تحقق", "verify", "هجمات"],
    "executor": ["نفذ", "شغل", "ابن", "build", "run", "deploy", "انشر",
                   "اصنع", "موشن", "فيديو", "رندر", "openmotion", "motion",
                   "render", "ريلز", "لقطات", "n8n", "أتمتة", "automation",
                   "playwright", "firecrawl", "composio", "posthog",
                   "kustomize", "marp", "avif"],
    "memory_skills": ["تذكر", "ذاكرة", "مهارة", "memory", "skill", "تعلم"],
    "planner": ["خطة", "خطط", "plan", "صمم", "design", "استراتيجية",
                  "لقطات", "motion.md", "هوية"],
}
_RISK = ["احذف", "delete", "انشر", "deploy", "ادفع", "pay", "أرسل", "send",
         "production", "إنتاج", "كلمة السر", "password", "مفتاح", "key"]


def _recommended_tool(text):
    """Auto-linked GitHub/adapter tool for this task, or None.
    Suggestion only: execution still needs visible approval."""
    try:
        from . import github_tools
        return github_tools.intent_for(text)
    except Exception:
        return None


def route_task(task):
    """Decide lead/support/skip for the 9, with reasons. Deterministic."""
    text = str(task or "")[:4000]
    low = text.lower()
    analysis = agent_brain.analyze_task(text)
    scores, reasons = {}, {}
    for role, words in _SIGNALS.items():
        hits = [w for w in words if w in low]
        scores[role] = len(hits)
        if hits:
            reasons[role] = hits[:4]
    scores["planner"] = scores.get("planner", 0) + 1
    scores["coordinator"] = 1
    reasons.setdefault("planner", ["تأطير المهمة دائماً"])
    reasons["coordinator"] = ["دمج وتسليم دائماً"]
    coding = scores.get("programmer", 0) > 0 or analysis.get("coding")
    if coding:  # code work is never unreviewed/untested/unsecured
        for guard in ("code_reviewer", "qa_tester", "security_auditor"):
            scores[guard] = max(scores.get(guard, 0), 1)
            reasons.setdefault(guard, ["حراسة إلزامية لعمل الكود"])
    ranked = sorted(ROLES, key=lambda r: (-scores.get(r, 0), ROLES.index(r)))
    lead = [r for r in ranked if scores.get(r, 0) >= 2][:3]
    if not lead:
        lead = [ranked[0]] if ranked[0] not in ("planner", "coordinator") \
            else ["executor"]
    support = [r for r in ranked if r not in lead and scores.get(r, 0) >= 1]
    skip = [r for r in ROLES if r not in lead and r not in support]
    risk_hits = [w for w in _RISK if w in low]
    return {
        "task": text[:300], "analysis": analysis,
        "lead": [{"role": r, "name_ar": ROLE_AR[r], "why": reasons.get(r, [])}
                 for r in lead],
        "support": [{"role": r, "name_ar": ROLE_AR[r],
                     "why": reasons.get(r, [])} for r in support],
        "skip": [{"role": r, "name_ar": ROLE_AR[r],
                  "why": "لا إشارة لهذه المهمة — توفير وقت وسياق"}
                 for r in skip],
        "agents_used": len(lead) + len(support), "agents_total": 9,
        "risk": {"level": "high" if len(risk_hits) >= 2 else
                 "medium" if risk_hits else "low", "signals": risk_hits},
        "approval_note": ("أي تنفيذ حساس يحتاج موافقة ظاهرة لمرة واحدة؛ "
                          "لا allow دائم أبداً."),
        "recommended_tool": _recommended_tool(text),
    }


_NEG = re.compile(r"\b(not|never|no|لا|ليس|ممنوع|أبداً|بدون)\b", re.I)
_EVIDENCE = re.compile(
    r"(test|اختبار|passed|ناجح|verified|تحقق|http|evidence|دليل|exit|"
    r"\d+\s*/\s*\d+|sha256|hash)", re.I)


def _norm_claim(s):
    return " ".join(agent_brain.tokenize(str(s or ""), keep_stop=True))[:300]


def consensus(proposals):
    """Weighted vote. proposals: [{agent, claim, evidence?, weight?}].
    Same normalized claim = same vote. Dissent is returned, not hidden."""
    props = [p for p in (proposals or []) if isinstance(p, dict)
             and str(p.get("claim") or "").strip()][:50]
    if not props:
        return {"verdict": None, "agreement": 0.0, "votes": [],
                "dissent": [], "contradictions": [],
                "confidence": 0.0, "note": "لا مقترحات"}
    groups = {}
    for p in props:
        key = _norm_claim(p["claim"])
        w = p.get("weight")
        w = float(w) if isinstance(w, (int, float)) and 0 < w <= 5 else 1.0
        ev = 1.0 if _EVIDENCE.search(str(p.get("evidence") or "")) else 0.0
        g = groups.setdefault(key, {"claim": str(p["claim"])[:500],
                                    "agents": [], "weight": 0.0,
                                    "evidence": 0.0})
        g["agents"].append(str(p.get("agent") or "?")[:40])
        g["weight"] += w
        g["evidence"] += ev
    total_w = sum(g["weight"] for g in groups.values())
    ranked = sorted(groups.values(), key=lambda g: -g["weight"])
    top = ranked[0]
    agreement = round(top["weight"] / total_w, 3) if total_w else 0.0
    # Contradiction: two claims sharing most tokens, one negated.
    contradictions = []
    claims = [g["claim"] for g in ranked]
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            a = set(agent_brain.tokenize(claims[i], keep_stop=True))
            b = set(agent_brain.tokenize(claims[j], keep_stop=True))
            if a and b and len(a & b) / max(len(a | b), 1) >= 0.5 and \
                    bool(_NEG.search(claims[i])) != bool(_NEG.search(claims[j])):
                contradictions.append({"a": claims[i][:200],
                                       "b": claims[j][:200]})
    # Confidence from evidence + agreement, capped: text alone never = 1.
    ev_ratio = min(1.0, top["evidence"] / max(len(top["agents"]), 1))
    confidence = round(min(0.95, 0.25 + 0.4 * agreement + 0.3 * ev_ratio), 3)
    if contradictions:
        confidence = round(confidence * 0.6, 3)
    return {"verdict": top["claim"], "agreement": agreement,
            "votes": [{"claim": g["claim"], "agents": g["agents"],
                       "weight": g["weight"]} for g in ranked],
            "dissent": [{"claim": g["claim"], "agents": g["agents"]}
                        for g in ranked[1:]],
            "contradictions": contradictions, "confidence": confidence,
            "note": ("الثقة من الأدلة والاتفاق، لا من نبرة النص؛ "
                     "المعارضة محفوظة ولا تُحذف.")}


def _rubric(text):
    t = str(text or "")
    return {
        "evidence": 1 if _EVIDENCE.search(t) else 0,
        "specificity": 1 if re.search(r"\d|/|::|\.py|\.js|api/", t) else 0,
        "risk_named": 1 if re.search(
            r"(risk|خطر|حدود|limit|fail|فشل|rollback|تراجع)", t, re.I) else 0,
        "testable": 1 if re.search(
            r"(test|اختبار|assert|تحقق|verify|check|فحص)", t, re.I) else 0,
    }


def debate(task, proposals):
    """Critique round over proposals; winner by rubric, losers' checks merged."""
    props = [p for p in (proposals or []) if isinstance(p, dict)
             and str(p.get("claim") or "").strip()][:20]
    scored = []
    for p in props:
        r = _rubric(str(p["claim"]) + " " + str(p.get("evidence") or ""))
        missing = [k for k, v in r.items() if not v]
        scored.append({"agent": str(p.get("agent") or "?")[:40],
                       "claim": str(p["claim"])[:500], "rubric": r,
                       "score": sum(r.values()),
                       "critique": ("ينقصه: " + ", ".join(missing))
                       if missing else "مكتمل الأركان الأربعة"})
    scored.sort(key=lambda s: -s["score"])
    checks = []
    for s in scored:
        if not s["rubric"]["testable"]:
            checks.append(f"أضف اختباراً قابلاً للتشغيل لمقترح {s['agent']}")
        if not s["rubric"]["evidence"]:
            checks.append(f"اطلب دليلاً (نتيجة/رابط/هاش) من {s['agent']}")
    return {"task": str(task or "")[:300], "ranked": scored,
            "winner": scored[0] if scored else None,
            "merged_checks": list(dict.fromkeys(checks))[:10],
            "consensus": consensus(props)}


def plan_quality(plan):
    """Audit a plan DAG: [{id, owner/agent, check, depends_on[]}]."""
    steps = [s for s in (plan or []) if isinstance(s, dict)][:200]
    ids = [str(s.get("id") or i) for i, s in enumerate(steps)]
    idset, problems = set(ids), []
    if len(idset) != len(ids):
        problems.append("معرفات خطوات مكررة")
    graph = {}
    for s, sid in zip(steps, ids):
        deps = [str(d) for d in (s.get("depends_on") or [])]
        graph[sid] = deps
        for d in deps:
            if d not in idset:
                problems.append(f"خطوة {sid}: اعتماد مفقود {d}")
        if not (s.get("owner") or s.get("agent")):
            problems.append(f"خطوة {sid}: بلا مالك")
        if not (s.get("check") or s.get("verify")):
            problems.append(f"خطوة {sid}: بلا فحص نجاح/فشل")
    # Cycle detection (iterative DFS colors).
    color = {}

    def visit(n, stack):
        color[n] = 1
        for d in graph.get(n, []):
            if d not in idset:
                continue
            if color.get(d) == 1:
                problems.append(f"دورة اعتماد: {'->'.join(stack + [n, d])}")
            elif not color.get(d):
                visit(d, stack + [n])
        color[n] = 2

    for n in ids:
        if not color.get(n):
            visit(n, [])
    score = 1.0
    if steps:
        score = round(max(0.0, 1 - len(problems) / (3 * len(steps))), 3)
    return {"steps": len(steps), "valid": not problems, "score": score,
            "problems": problems[:30]}


_CLAIM_NUM = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|ms|ثانية|MB|GB|توكن)?\b")
_CITE = re.compile(r"(https?://|المصدر|source:|وفق|حسب)", re.I)


def self_check(answer, evidence=""):
    """Flag numbers/citations in an answer that no evidence backs."""
    text = str(answer or "")[:20000]
    ev = str(evidence or "")
    nums = _CLAIM_NUM.findall(text)
    unverified = [n for n in nums if n.strip() not in ev][:20]
    has_cite = bool(_CITE.search(text))
    flags = []
    if unverified:
        flags.append(f"{len(unverified)} رقماً بلا دليل مرفق: {unverified[:6]}")
    if re.search(r"(دائماً|أبداً|always|never|guaranteed|مضمون)", text, re.I):
        flags.append("لغة مطلقة (دائماً/مضمون) — تحتاج تخفيفاً أو دليلاً")
    if not has_cite and len(text) > 400:
        flags.append("نص طويل بلا مصدر مذكور")
    return {"numbers_found": len(nums), "unverified_numbers": unverified,
            "has_citation": has_cite, "flags": flags,
            "verdict": "clean" if not flags else "needs_evidence"}


_WISH_EVIDENCE = [
    "analyze_task + route_task risk (tests: agent_brain/batch8)",
    "clarify only on high ambiguity x risk (agent_brain)",
    "similar_lessons from memory change the plan (agent_brain)",
    "verifier + self_check flags unverified claims (agent_intel)",
    "route_models cheapest-sufficient + escalation (agent_brain)",
    "pack_context budget + MMR diversity (agent_brain)",
    "62-tool registry + recommended_tool in route_task (live 62/62)",
    "approval gates + per-call user keys, never stored (integrations)",
]


def wishes_status():
    """Every AI wish we agreed on, with mechanism, evidence and limit.
    Honest: heuristic mechanisms, not a smarter-model claim."""
    wishes = []
    for i, w in enumerate(agent_brain.WISHES):
        wishes.append({**w,
                       "evidence": _WISH_EVIDENCE[i]
                       if i < len(_WISH_EVIDENCE) else "unverified",
                       "status": "implemented-heuristic"})
    return {"wishes": wishes, "count": len(wishes),
            "note_ar": "آليات حتمية مختبرة، لا ادعاء نموذج أذكى؛ "
                       "كل أمنية بحدّها الصريح"}


def intel(body):
    """Single entry for POST /api/agents/intel. Read-only analysis."""
    body = body if isinstance(body, dict) else {}
    action = str(body.get("action") or "route")
    if action == "route":
        return {"action": action, **route_task(body.get("task") or "")}
    if action == "consensus":
        return {"action": action, **consensus(body.get("proposals"))}
    if action == "debate":
        return {"action": action,
                **debate(body.get("task") or "", body.get("proposals"))}
    if action == "plan":
        return {"action": action, **plan_quality(body.get("plan"))}
    if action == "wishes":
        return {"action": action, **wishes_status()}
    if action == "selfcheck":
        return {"action": action,
                **self_check(body.get("answer"), body.get("evidence"))}
    raise ValueError("action must be route|consensus|debate|plan|selfcheck|wishes")
