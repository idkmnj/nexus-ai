"""Sable agent brain: the reasoning layer around the 9 agents.

What strong agent systems actually do (and what any agent would wish for),
implemented as deterministic, measurable, stdlib-only machinery -- no model,
no key, no network needed for this layer itself:

1. Understand before acting   analyze_task(): domain, complexity, risk,
   ambiguity, acceptance criteria, unknowns, recorded assumptions, and a
   clarifying question ONLY when ambiguity x risk makes guessing expensive
   (protecting the user's time is a feature, not a failure).
2. Plan as a DAG, not a list  build_plan(): dependencies, parallel groups,
   critical path, per-role exit criteria + context budget, replan triggers.
3. Remember usefully          retrieve(): BM25 over Arabic-normalized tokens
   (diacritics, ة/ه, ى/ي, ال- prefix, light stemming) + importance +
   recency + MMR diversity, with matched-term provenance. Replaces the old
   first-word-only memory search in the pipeline researcher.
4. Know what it doesn't know  contradictions() flags memory items that
   disagree; verify_delivery() scores confidence from EVIDENCE (tests run,
   files exist, criteria checked), never from fluent wording, and refuses
   to call a stub implementation "done" (detect_stub / trivial tests).
5. Spend wisely               route_models(): task-aware choice over the
   whole model catalog (capability fit, context need, price when the
   source publishes it, free/local first for simple work, reasoning/size
   for hard work) with an explainable score breakdown, a Pareto flag, and
   an honest runnable/needs-key split -- a model you have no key for is
   recommended as "needs your key", never silently treated as available.
   Escalation policy: cheapest sufficient first, escalate on verifier
   failure, not by default.
6. Learn from outcomes        lesson_from_outcome() + apply_lessons():
   past QA failures / security findings on similar tasks change the next
   plan (edge-case tests, earlier security scan) instead of being forgotten.
7. Pack context, don't truncate  pack_context(): relevance+diversity
   selection under a hard char budget instead of blind [:3000] cuts.

Honest limits: heuristics here are labeled heuristics. Name-based model
signals (coder/flash/pro/70b) are hints from public catalog metadata, not
benchmarks; prices exist only where the source publishes them (unknown is
reported as unknown, never as zero); BM25 is lexical, not semantic
understanding; the verifier can only check criteria it can observe.
"""
import ast
import math
import re
import time
from collections import Counter

# ---------------------------------------------------------------- text core
_AR_DIACRITICS = re.compile(r"[ً-ٰٟ]")
_STOP = set(
    "في من إلى على أن إن ما لا لم لن هو هي كان كانت يكون هذا هذه ذلك تلك مع عند لدى "
    "بين غير كل أي أيضا قد لقد ثم أو و يا له لها به بها فيه فيها منه منها عليه عليها "
    "the a an and or of to in on for with is are be this that it as at by from "
    "please write make create do i you we my me".split())
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_+\-.]*|[\u0600-\u06FF]+|\d+(?:\.\d+)?")


def normalize(text):
    t = _AR_DIACRITICS.sub("", str(text or "").lower())
    t = (t.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
          .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و")
          .replace("ئ", "ي").replace("ـ", ""))
    return t


def _stem(tok):
    if tok.isascii():
        for suf in ("ing", "edly", "ed", "es", "s"):
            if len(tok) > len(suf) + 3 and tok.endswith(suf):
                return tok[: -len(suf)]
        return tok
    if tok.startswith("ال") and len(tok) > 4:
        tok = tok[2:]
    for suf in ("ات", "ون", "ين", "ان", "ها", "هم", "ه", "ي"):
        if len(tok) > len(suf) + 3 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def tokenize(text, keep_stop=False):
    out = []
    for raw in _TOKEN.findall(normalize(text)):
        tok = _stem(raw.strip(".-"))
        if len(tok) < 2 or (not keep_stop and tok in _STOP):
            continue
        out.append(tok)
    return out


# ------------------------------------------------------------- task analysis
_DOMAINS = {
    "coding": "python code function دالة كود برمج سكربت bug خطأ برمجي api تطبيق موقع",
    "math": "احسب حساب رياضيات معادلة جذر تكامل مشتقة factorial مضروب نسبة",
    "research": "ابحث بحث قارن مصادر دراسة تحليل السوق research compare sources",
    "writing": "اكتب مقال نص رسالة ترجم لخص صياغة write essay translate summarize",
    "data": "بيانات جدول csv excel إحصاء رسم بياني data chart statistics",
    "security": "أمان ثغرة حماية تشفير كلمة سر security vulnerability encrypt",
    "design": "تصميم واجهة ألوان شعار design ui ux logo",
    "planning": "خطة خطط مشروع جدول مهام plan roadmap schedule",
}
_RISK = ("احذف حذف امسح انشر نشر أرسل ارسل ادفع شراء اشتري كلمة السر مفتاح "
         "delete remove publish send pay buy password secret token deploy").split()
_VAGUE = ("حسن حسّن افضل أفضل شيء شي هذا ذاك بسرعة قوي جميل improve better "
          "something nice good fast").split()


def analyze_task(task):
    task = str(task or "").strip()
    toks = tokenize(task)
    low = " " + normalize(task) + " "
    domains = {}
    for name, keys in _DOMAINS.items():
        hits = sum(1 for k in keys.split() if _stem(normalize(k)) in toks
                   or normalize(k) in low)
        if hits:
            domains[name] = hits
    domain = max(domains, key=domains.get) if domains else "general"
    criteria = []
    m = re.search(r"def\s+([A-Za-z_]\w*)", task)
    if m:
        criteria.append({"kind": "function", "value": m.group(1),
                         "text": f"توجد دالة {m.group(1)} وتعمل"})
    for f in re.findall(r"[\w\-]+\.(?:py|md|json|html|js|css|txt|csv)\b", task):
        criteria.append({"kind": "file", "value": f, "text": f"يوجد ملف {f}"})
    for q in re.findall(r"[\"'«]([^\"'»]{2,80})[\"'»]", task):
        criteria.append({"kind": "literal", "value": q, "text": f"يظهر النص: {q}"})
    for n in re.findall(r"\b\d+(?:\.\d+)?\b", task):
        criteria.append({"kind": "number", "value": n,
                         "text": f"الرقم {n} مُراعى/مُتحقق منه"})
    for kw in ("يجب", "بدون", "لا تستخدم", "فقط", "must", "without", "only"):
        if kw in low:
            seg = task[max(0, low.find(kw) - 1):][:90].strip()
            criteria.append({"kind": "constraint", "value": kw,
                             "text": f"قيد صريح: {seg}"})
    # de-dup criteria
    seen, crit = set(), []
    for c in criteria:
        k = (c["kind"], c["value"])
        if k not in seen:
            seen.add(k); crit.append(c)
    risk_hits = [r for r in _RISK if normalize(r) in low]
    vague_hits = [v for v in _VAGUE if _stem(normalize(v)) in toks]
    complexity = 1
    complexity += 1 if len(toks) > 18 else 0
    complexity += 1 if len(domains) >= 2 else 0
    complexity += 1 if len(crit) >= 3 else 0
    complexity += 1 if any(k in low for k in (" و ", " ثم ", " and ", " then ",
                                                "بعدها", "أيضا", "also")) and len(toks) > 12 else 0
    complexity += 1 if len(domains) >= 3 else 0
    complexity += 1 if any(k in low for k in ("معقد", "صعب", "متقدم", "complex",
                                                "advanced", "طرفية", "edge")) else 0
    complexity = max(1, min(5, complexity))
    ambiguity = round(min(1.0, 0.18 * len(vague_hits)
                          + (0.35 if len(toks) <= 4 else 0)
                          + (0.2 if not crit and complexity >= 3 else 0)), 2)
    risk = "high" if risk_hits else ("medium" if complexity >= 4 else "low")
    needs = {
        "coding": domain == "coding" or bool(m),
        "reasoning": (complexity >= 3 or len(domains) >= 3
                      or domain in ("math", "research", "security")),
        "arabic": bool(re.search(r"[\u0600-\u06FF]", task)),
        "tools": domain in ("coding", "data", "research"),
        "long_context": len(task) > 6000,
    }
    est_tokens = int(len(task) / 3) + 800 * complexity
    unknowns, assumptions = [], []
    if ambiguity >= 0.35:
        unknowns.append("معيار النجاح/النطاق غير محدد بدقة")
    if needs["coding"] and not m:
        assumptions.append("اسم الدالة/الواجهة من اختيار الوكيل ما لم يُذكر")
    if not crit:
        assumptions.append("لا معايير قبول صريحة؛ سيُتحقق من وجود الناتج واختباره فقط")
    # Ask only when guessing is expensive: high ambiguity AND (risk or big job)
    question = None
    if ambiguity >= 0.5 and (risk == "high" or complexity >= 4):
        question = ("قبل التنفيذ: ما النتيجة الدقيقة المطلوبة ومعيار نجاحها؟ "
                    "(المهمة غامضة والمخاطرة/الحجم عالٍ، فالتخمين مكلف)")
    return {"task": task, "domain": domain, "domains": domains,
            "complexity": complexity, "ambiguity": ambiguity, "risk": risk,
            "risk_signals": risk_hits, "needs": needs,
            "est_context_tokens": est_tokens, "criteria": crit,
            "unknowns": unknowns, "assumptions": assumptions,
            "clarifying_question": question,
            "budget_chars": 1200 + 900 * complexity}


# ------------------------------------------------------------------- planner
_ROLE_GOALS = {
    "planner": ("خطة ومعايير قبول وافتراضات مسجلة", "معايير قابلة للفحص"),
    "researcher": ("استرجاع ذاكرة/مهارات ذات صلة فعلاً", "مصادر مذكورة أو لا شيء صراحة"),
    "executor": ("قرار تنفيذ مبني على البحث", "طريقة محددة لا وعد عام"),
    "programmer": ("ملفات حقيقية مكتوبة", "ملفات موجودة على القرص"),
    "code_reviewer": ("فحص AST/محتوى وإصلاح", "لا stub ولا خطأ نحوي"),
    "security_auditor": ("فحص أنماط خطرة وأسرار", "لا نتائج أو تحذير صريح"),
    "qa_tester": ("تشغيل اختبار فعلي", "exit=0 باختبار غير تافه"),
    "memory_skills": ("حفظ درس/ملخص قابل للاسترجاع", "درس محفوظ بمعرّف"),
    "coordinator": ("حكم نهائي بالأدلة", "verdict صادق: done/partial/blocked"),
}
_ROLE_DEPS = {
    "planner": [], "researcher": ["planner"], "executor": ["researcher"],
    "programmer": ["executor"], "code_reviewer": ["programmer"],
    "security_auditor": ["code_reviewer"], "qa_tester": ["security_auditor"],
    "memory_skills": ["qa_tester"], "coordinator": ["memory_skills"],
}


def build_plan(analysis, roles, lessons=None):
    lessons = lessons or []
    extra_checks = []
    for les in lessons:
        for adj in les.get("adjustments", []):
            if adj not in extra_checks:
                extra_checks.append(adj)
    nodes = []
    for role in roles:
        goal, exit_c = _ROLE_GOALS.get(role, (role, "مخرجات قابلة للفحص"))
        checks = []
        if role == "qa_tester" and "edge_case_tests" in extra_checks:
            checks.append("اختبارات حالات طرفية (درس من فشل سابق مشابه)")
        if role == "security_auditor" and "early_security_scan" in extra_checks:
            checks.append("فحص أمان مبكر وموسّع (درس سابق)")
        if role == "code_reviewer":
            checks.append("كشف stub/تنفيذ وهمي")
        nodes.append({"role": role, "goal": goal, "exit_criteria": exit_c,
                      "depends_on": list(_ROLE_DEPS.get(role, [])),
                      "budget_chars": analysis["budget_chars"],
                      "extra_checks": checks})
    # parallel groups = topo levels; critical path = longest dep chain
    levels, placed = [], set()
    remaining = {n["role"]: set(n["depends_on"]) for n in nodes}
    while remaining:
        ready = [r for r, d in remaining.items() if d <= placed]
        if not ready:
            break  # cycle: validate_plan() will report it
        levels.append(sorted(ready))
        placed.update(ready)
        for r in ready:
            del remaining[r]
    depth = {}
    for n in nodes:
        depth[n["role"]] = 1 + max([depth.get(d, 0) for d in n["depends_on"]]
                                   or [0])
    return {"nodes": nodes, "parallel_groups": levels,
            "critical_path_length": max(depth.values() or [0]),
            "criteria": analysis["criteria"],
            "assumptions": analysis["assumptions"],
            "unknowns": analysis["unknowns"],
            "clarifying_question": analysis["clarifying_question"],
            "replan_triggers": ["فشل QA", "اكتشاف stub", "نتيجة أمان",
                                "تناقض ذاكرة", "نموذج غير متاح"],
            "extra_checks_from_lessons": extra_checks}


def validate_plan(plan):
    roles = [n["role"] for n in plan["nodes"]]
    errors = []
    if len(roles) != len(set(roles)):
        errors.append("duplicate roles")
    known = set(roles)
    for n in plan["nodes"]:
        for d in n["depends_on"]:
            if d not in known:
                errors.append(f"{n['role']} depends on unknown {d}")
            if d == n["role"]:
                errors.append(f"{n['role']} self-dependency")
    placed = sum(len(g) for g in plan["parallel_groups"])
    if placed != len(roles):
        errors.append("dependency cycle or unreachable nodes")
    return {"valid": not errors, "errors": errors}


# ------------------------------------------------------------- memory recall
def _doc_text(item):
    return " ".join(str(item.get(k) or "") for k in ("title", "content", "tags"))


_TOKEN_CACHE = {}


def _tokens_cached(item):
    text = _doc_text(item)
    key = (item.get("id"), len(text), hash(text))
    hit = _TOKEN_CACHE.get(key)
    if hit is None:
        if len(_TOKEN_CACHE) > 20000:
            _TOKEN_CACHE.clear()
        hit = tokenize(text)
        _TOKEN_CACHE[key] = hit
    return hit


def retrieve(query, items, limit=5, now=None):
    """BM25 + importance + recency, then MMR diversity. Returns copies with
    _score and _matched (provenance: which query terms actually hit)."""
    items = list(items or [])
    q = tokenize(query)
    if not q or not items:
        return []
    docs = [_tokens_cached(i) for i in items]
    n = len(docs)
    avg_len = sum(len(d) for d in docs) / max(1, n) or 1
    df = Counter()
    for d in docs:
        df.update(set(d))
    now = now or time.time()
    scored = []
    for item, doc in zip(items, docs):
        tf = Counter(doc)
        score, matched = 0.0, []
        for term in set(q):
            if term not in tf:
                continue
            matched.append(term)
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf[term] + 1.5 * (0.25 + 0.75 * len(doc) / avg_len)
            score += idf * (tf[term] * 2.5) / denom
        if not matched:
            continue
        score *= 0.7 + 0.3 * (len(matched) / len(set(q)))   # coverage
        score += 0.15 * float(item.get("importance") or 0)
        ts = item.get("created_at") or item.get("updated_at")
        if isinstance(ts, (int, float)) and ts > 0:
            age_days = max(0.0, (now - ts) / 86400)
            score += 0.3 * math.exp(-age_days / 90)
        scored.append((score, item, matched, set(doc)))
    scored.sort(key=lambda x: -x[0])
    picked = []  # MMR: relevance minus redundancy with already-picked
    pool = scored[: max(limit * 4, limit)]
    while pool and len(picked) < limit:
        best, best_val = None, -1e9
        for cand in pool:
            red = 0.0
            for p in picked:
                union = cand[3] | p[3]
                red = max(red, len(cand[3] & p[3]) / len(union) if union else 0)
            val = cand[0] - 0.8 * red * (picked[0][0] if picked else 1)
            if val > best_val:
                best, best_val = cand, val
        picked.append(best)
        pool.remove(best)
    return [dict(item, _score=round(score, 3), _matched=sorted(matched))
            for score, item, matched, _ in picked]


_NEG = ("لا", "ليس", "ليست", "غير", "أبدا", "ابدا", "not", "never", "no")


def contradictions(items):
    """Pairs sharing rare content tokens but opposite polarity -- the agent
    should surface disagreement instead of averaging it away."""
    docs = [(i, set(tokenize(_doc_text(i))),
             any(w in normalize(_doc_text(i)).split() for w in _NEG))
            for i in items or []]
    out = []
    for a in range(len(docs)):
        for b in range(a + 1, len(docs)):
            ia, ta, na = docs[a]
            ib, tb, nb = docs[b]
            shared = ta & tb
            if len(shared) >= 3 and na != nb:
                out.append({"a_id": ia.get("id"), "b_id": ib.get("id"),
                            "shared_terms": sorted(shared)[:6],
                            "note": "عنصرا ذاكرة متعارضان محتملان؛ يحتاج حسم مصدر"})
    return out[:10]


def pack_context(chunks, query, budget_chars):
    """Select the most relevant, non-redundant chunks that fit the budget.
    chunks: list of strings or dicts with content/text. Never exceeds budget
    (except a single chunk larger than budget is truncated and flagged)."""
    norm = []
    for c in chunks or []:
        text = c if isinstance(c, str) else str(
            c.get("content") or c.get("text") or "")
        if text.strip():
            norm.append({"content": text,
                         "importance": (c.get("importance", 1)
                                        if isinstance(c, dict) else 1),
                         "title": c.get("title", "") if isinstance(c, dict) else ""})
    ranked = retrieve(query, norm, limit=len(norm)) if norm else []
    seen_ids = {id(r) for r in ranked}
    rest = [c for c in norm if all(c["content"] != r["content"] for r in ranked)]
    ordered = ranked + rest
    used, kept, dropped = 0, [], 0
    for c in ordered:
        text = c["content"]
        if used + len(text) + 1 <= budget_chars:
            kept.append(text); used += len(text) + 1
        elif not kept and len(text) > budget_chars:
            kept.append(text[:budget_chars]); used = budget_chars
            dropped += 1
        else:
            dropped += 1
    return {"text": "\n".join(kept), "used_chars": used,
            "budget_chars": budget_chars, "kept": len(kept),
            "dropped": dropped, "truncated_single": bool(
                kept and len(kept[0]) == budget_chars and dropped)}


# --------------------------------------------------------- self-verification
def detect_stub(source):
    """A function that only returns its argument / a constant / pass /
    NotImplemented is not an implementation, however green its test is."""
    try:
        tree = ast.parse(source or "")
    except SyntaxError as e:
        return {"stub": False, "syntax_error": f"line {e.lineno}: {e.msg}",
                "functions": []}
    funcs, stubs = [], []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        funcs.append(node.name)
        body = [s for s in node.body
                if not (isinstance(s, ast.Expr)
                        and isinstance(s.value, ast.Constant)
                        and isinstance(s.value.value, str))]
        args = {a.arg for a in node.args.args}
        is_stub = False
        if len(body) == 1:
            s = body[0]
            if isinstance(s, ast.Pass):
                is_stub = True
            elif isinstance(s, ast.Return):
                v = s.value
                if v is None or isinstance(v, ast.Constant):
                    is_stub = True
                elif isinstance(v, ast.Name) and v.id in args:
                    is_stub = True
            elif isinstance(s, ast.Raise):
                is_stub = True
        if is_stub:
            stubs.append(node.name)
    return {"stub": bool(stubs), "stub_functions": stubs, "functions": funcs}


def test_strength(test_source):
    """Count real asserts; assert True / f(1)==1 identity checks are weak."""
    try:
        tree = ast.parse(test_source or "")
    except SyntaxError:
        return {"asserts": 0, "weak": True, "reason": "test does not parse"}
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    trivial = 0
    for a in asserts:
        if isinstance(a.test, ast.Constant):
            trivial += 1
    return {"asserts": len(asserts), "trivial_asserts": trivial,
            "weak": len(asserts) <= 1 or trivial == len(asserts),
            "reason": ("اختبار واحد/تافه لا يثبت صحة التنفيذ"
                       if len(asserts) <= 1 else "اختبارات متعددة")}


_STRONG_TESTS = {
    "factorial": ["assert factorial(0) == 1", "assert factorial(1) == 1",
                  "assert factorial(5) == 120", "assert factorial(10) == 3628800"],
    "fibonacci": ["assert fibonacci(0) == 0", "assert fibonacci(1) == 1",
                  "assert fibonacci(10) == 55", "assert fibonacci(20) == 6765"],
    "is_prime": ["assert not is_prime(0)", "assert not is_prime(1)",
                 "assert is_prime(2)", "assert is_prime(97)",
                 "assert not is_prime(91)"],
    "is_palindrome": ["assert is_palindrome('')", "assert is_palindrome('Racecar')",
                      "assert not is_palindrome('hello')",
                      "assert is_palindrome('A man a plan a canal Panama')"],
    "reverse_text": ["assert reverse_text('') == ''",
                     "assert reverse_text('abc') == 'cba'",
                     "assert reverse_text('a') == 'a'"],
    "add": ["assert add(2, 3) == 5", "assert add(-1, 1) == 0",
            "assert add(0, 0) == 0", "assert add(1.5, 2.5) == 4.0"],
}


def strong_tests_for(name):
    return list(_STRONG_TESTS.get(name, []))


_DANGEROUS_CALLS = {"eval", "exec", "compile", "__import__", "input"}
_DANGEROUS_ATTRS = {("os", "system"), ("os", "popen"), ("subprocess", "run"),
                    ("subprocess", "Popen"), ("socket", "socket"),
                    ("shutil", "rmtree"), ("os", "remove"), ("os", "unlink")}


def dangerous_ast(source):
    """AST-precise danger scan: real calls only, so the word 'eval(' inside
    a comment/string no longer false-alarms, and obfuscated spacing no
    longer slips past a substring scan."""
    try:
        tree = ast.parse(source or "")
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in _DANGEROUS_CALLS:
                out.append(f"{f.id}() at line {node.lineno}")
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                if (f.value.id, f.attr) in _DANGEROUS_ATTRS:
                    out.append(f"{f.value.id}.{f.attr}() at line {node.lineno}")
    return out


def verify_delivery(analysis, qa_status, files_exist, code_source="",
                    test_source="", security_findings=None, math_verified=None,
                    final_text=""):
    checks = []
    stub = detect_stub(code_source) if code_source else {"stub": False}
    strength = test_strength(test_source) if test_source else None
    if code_source:
        checks.append({"check": "implementation_not_stub",
                       "pass": not stub["stub"],
                       "evidence": (f"stub: {stub.get('stub_functions')}"
                                    if stub["stub"] else
                                    f"functions={stub.get('functions')}")})
    if strength:
        checks.append({"check": "test_strength", "pass": not strength["weak"],
                       "evidence": f"asserts={strength['asserts']}"})
    checks.append({"check": "qa_executed", "pass": qa_status == "done",
                   "evidence": f"qa_status={qa_status}"})
    checks.append({"check": "files_exist", "pass": bool(files_exist),
                   "evidence": f"files_exist={bool(files_exist)}"})
    if security_findings is not None:
        checks.append({"check": "security_clean",
                       "pass": not security_findings,
                       "evidence": str(security_findings)[:200]})
    if math_verified is not None:
        checks.append({"check": "math_verified", "pass": bool(math_verified),
                       "evidence": f"verified={math_verified}"})
    for c in analysis.get("criteria", []):
        if c["kind"] == "function":
            ok = c["value"] in (stub.get("functions") or [])
            checks.append({"check": f"criterion:{c['text']}", "pass": ok,
                           "evidence": "AST function list"})
        elif c["kind"] == "literal":
            ok = c["value"] in (final_text or "") or c["value"] in code_source
            checks.append({"check": f"criterion:{c['text']}", "pass": ok,
                           "evidence": "literal search in output/code"})
    # unsupported numbers: figures in the final text that appear nowhere in
    # the task -- a cheap hallucination tripwire, labeled as such.
    task_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", analysis.get("task", "")))
    out_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", final_text or ""))
    unsupported = sorted(out_nums - task_nums - {"9", "3", "0", "1"})
    passed = sum(1 for c in checks if c["pass"])
    confidence = round(passed / len(checks), 2) if checks else 0.0
    if stub["stub"] or qa_status == "failed":
        verdict = "partial"
    elif passed == len(checks):
        verdict = "done"
    elif passed >= max(1, len(checks) - 1):
        verdict = "done_with_warnings"
    else:
        verdict = "partial"
    return {"verdict": verdict, "confidence_from_evidence": confidence,
            "checks": checks, "passed": passed, "total": len(checks),
            "stub": stub, "test_strength": strength,
            "unsupported_numbers": unsupported[:10],
            "note": "الثقة من الأدلة المنفذة لا من صياغة الرد"}


# ------------------------------------------------------------ model routing
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b\b", re.I)
_CODER_HINTS = ("coder", "code", "devstral", "codestral", "starcoder",
                "deepseek-coder", "qwen-coder", "morph", "poolside")
_FAST_HINTS = ("flash", "mini", "small", "lite", "nano", "turbo", "haiku",
               "instant", "8b", "3b", "1.5b", "7b")
_STRONG_HINTS = ("opus", "ultra", "max", "pro", "large", "405b", "671b",
                 "235b", "120b", "70b", "72b", "32b", "30b", "14b")


def _price(entry):
    """USD per 1M tokens (in+out)/2 when the source published it; free=0;
    otherwise None = unknown, never invented."""
    if entry.get("free"):
        return 0.0
    pin, pout = entry.get("price_in"), entry.get("price_out")
    vals = [v for v in (pin, pout) if isinstance(v, (int, float))]
    return round(sum(vals) / len(vals), 4) if vals else None


def route_models(analysis, entries, configured_providers=(), prefer="balanced",
                 limit=5):
    configured = {str(p).lower() for p in configured_providers or ()}
    needs, cx = analysis["needs"], analysis["complexity"]
    simple = cx <= 2 and not needs["reasoning"]
    scored = []
    for e in entries or []:
        if e.get("kind") not in (None, "model"):
            continue
        if e.get("status") == "deprecated":
            continue
        name = (str(e.get("model") or "") + " " + str(e.get("name") or "")).lower()
        price = _price(e)
        ctx = e.get("context") or 0
        reasons, score = [], 0.0
        # capability fit (metadata + labeled name heuristics)
        if e.get("reasoning"):
            score += 3.0 if needs["reasoning"] else 0.5
            if needs["reasoning"]:
                reasons.append("reasoning")
        if e.get("tool_call") and needs["tools"]:
            score += 1.5; reasons.append("tool_call")
        if needs["coding"] and any(h in name for h in _CODER_HINTS):
            score += 3.0; reasons.append("coder-hint(name)")
        size = _SIZE_RE.search(name)
        size_b = float(size.group(1)) if size else None
        if size_b:
            score += min(size_b, 100) / 50 if not simple else -min(size_b, 100) / 100
            reasons.append(f"size~{size_b:g}B(name)")
        if any(h in name for h in _STRONG_HINTS) and not simple:
            score += 1.0; reasons.append("strong-tier-hint(name)")
        if any(h in name for h in _FAST_HINTS) and simple:
            score += 1.5; reasons.append("fast-tier-hint(name)")
        # context adequacy: enough is enough, huge is not automatically best
        need_ctx = max(8192, analysis["est_context_tokens"] * 2)
        if ctx >= need_ctx:
            score += 1.0 + min(ctx, 1_000_000) / 1_000_000
            reasons.append(f"context {ctx}>={need_ctx}")
        elif ctx:
            score -= 2.0; reasons.append(f"context {ctx}<{need_ctx}")
        # cost: known price penalized by preference; unknown = small penalty
        if price is None:
            score -= 0.3; reasons.append("price unknown")
        elif price == 0:
            score += 2.0 if (simple or prefer == "free") else 0.7
            reasons.append("free")
        else:
            w = {"free": 2.5, "balanced": 1.0, "quality": 0.3}.get(prefer, 1.0)
            score -= w * math.log10(1 + max(price, 0))  # catalog may carry -1 = unknown
            reasons.append(f"~${price}/1M")
        runnable = (not e.get("key_required")
                    or str(e.get("provider") or "").lower() in configured)
        if runnable:
            score += 1.0; reasons.append("runnable now")
        quality = score  # pre-cost-ish proxy kept for Pareto display
        scored.append({"provider": e.get("provider"), "model": e.get("model"),
                       "name": e.get("name"), "score": round(score, 2),
                       "quality_proxy": round(quality, 2),
                       "price_per_1m": price, "context": ctx or None,
                       "free": bool(e.get("free")),
                       "runnable": runnable,
                       "needs_key": bool(e.get("key_required")) and not runnable,
                       "reasons": reasons})
    scored.sort(key=lambda x: -x["score"])
    # Pareto (known price only): sort by price, an entry is dominated if a
    # cheaper-or-equal entry already seen has >= quality. O(n log n).
    best_quality_at_price = -1e9
    priced = sorted((s for s in scored if s["price_per_1m"] is not None),
                    key=lambda s: (s["price_per_1m"], -s["quality_proxy"]))
    i = 0
    while i < len(priced):
        j = i
        while j < len(priced) and priced[j]["price_per_1m"] == priced[i]["price_per_1m"]:
            j += 1
        group_best = max(s["quality_proxy"] for s in priced[i:j])
        for s in priced[i:j]:
            s["pareto"] = (s["quality_proxy"] == group_best
                           and s["quality_proxy"] > best_quality_at_price)
        best_quality_at_price = max(
            best_quality_at_price,
            max(s["quality_proxy"] for s in priced[i:j]))
        i = j
    for s in scored:
        s.setdefault("pareto", False)
    def _diverse(seq, n):
        # Same underlying model via 3 providers is one choice, not three.
        out, seen = [], set()
        for s in seq:
            key = str(s["model"] or "").lower().split("/")[-1]
            if key in seen:
                continue
            seen.add(key); out.append(s)
            if len(out) >= n:
                break
        return out
    runnable_chain = _diverse([s for s in scored if s["runnable"]], 3)
    return {"task_domain": analysis["domain"], "complexity": cx,
            "simple": simple, "prefer": prefer,
            "considered": len(scored),
            "top": _diverse(scored, limit),
            "fallback_chain_runnable": runnable_chain,
            "best_needing_key": next((s for s in scored if s["needs_key"]), None),
            "policy": ("أرخص كافٍ أولاً؛ صعّد فقط عند فشل التحقق الذاتي "
                       "(verifier) لا افتراضياً"),
            "honest_limits": ("إشارات الاسم/الحجم تلميحات كتالوج لا بنشمارك؛ "
                              "السعر معروف فقط حيث نشره المصدر")}


# ------------------------------------------------------------------ lessons
def lesson_from_outcome(task, analysis, qa_status, fixes, verdict,
                        security_findings=None):
    adjustments = []
    if qa_status == "failed" or verdict == "partial":
        adjustments.append("edge_case_tests")
    if security_findings:
        adjustments.append("early_security_scan")
    if any("stub" in str(f) for f in fixes or []):
        adjustments.append("edge_case_tests")
    return {"task": str(task)[:200], "domain": analysis["domain"],
            "complexity": analysis["complexity"], "qa_status": qa_status,
            "verdict": verdict, "fixes": list(fixes or [])[:10],
            "adjustments": sorted(set(adjustments)),
            "signature_terms": tokenize(task)[:12]}


def similar_lessons(task, lesson_items, limit=3):
    """lesson_items: memory dicts whose content is a lesson JSON or text."""
    import json as _json
    parsed = []
    for it in lesson_items or []:
        content = str(it.get("content") or "")
        try:
            data = _json.loads(content[content.index("{"):])
            if isinstance(data, dict) and "adjustments" in data:
                parsed.append(dict(it, content=content, _lesson=data))
                continue
        except Exception:
            pass
    hits = retrieve(task, parsed, limit=limit)
    return [h["_lesson"] for h in hits]


WISHES = [
    {"wish": "أعرف حدودي قبل ما أبدأ", "mechanism": "analyze_task: غموض/مخاطرة/مجهولات",
     "limit": "تقدير heuristic لا فهم كامل لقصد المستخدم"},
    {"wish": "ما أضيّع وقت المستخدم بأسئلة", "mechanism": "سؤال فقط عند غموض×مخاطرة عالٍ",
     "limit": "قد يخطئ التقدير أحياناً"},
    {"wish": "أتذكر أخطائي وما أكررها", "mechanism": "دروس نتائج تغيّر خطة المهمة المشابهة",
     "limit": "يعتمد على تشابه لفظي BM25"},
    {"wish": "ما أدّعي نجاح ما تحققت منه", "mechanism": "verifier بالأدلة + كشف stub",
     "limit": "يفحص ما يمكن ملاحظته فقط"},
    {"wish": "أصرف أقل ما يكفي", "mechanism": "router: أرخص كافٍ + تصعيد عند فشل التحقق",
     "limit": "بلا بنشمارك حي لكل نموذج"},
    {"wish": "أحمي سياقي من الحشو", "mechanism": "pack_context بميزانية وتنوع MMR",
     "limit": "اختيار لفظي لا دلالي عميق"},
    {"wish": "أعرف أي أداة تناسب المهمة قبل ما أخمّن",
     "mechanism": "سجل أدوات موحد 62 أداة/محولاً + recommended_tool بتوجيه التسعة",
     "limit": "الاقتراح لفظي؛ التنفيذ بموافقة ظاهرة دائماً"},
    {"wish": "ما أرسل شيئاً للخارج ولا ألمس مفاتيح أحد",
     "mechanism": "بوابات موافقة لكل خارجي + مفتاح المستخدم لكل استدعاء بلا تخزين",
     "limit": "الخدمات الخارجية نفسها خارج سيطرتنا بعد الإرسال الموافق عليه"},
]
