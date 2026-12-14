"""n8n-workflows adapter for Sable (2026-12-14) -- original code.

Upstream: Zie619/n8n-workflows (MIT, inspected commit
94007c1445d9258a7da116646b79473e7c7c3282). Its README claims 4,343
workflows / 365 integrations / 15 categories; the inspected tree listed
2,178 files of which 2,061 under workflows/ -- the claim and the tree do
not match, so neither number is presented as verified content here.

An execution-risk check on the downloaded content barred running,
copying or importing it in this environment, so NO upstream workflow
JSON, code or assets are vendored or executed. Instead this original
adapter gives the 9 agents the useful, clean part:
  categories / search_patterns -- original automation pattern catalog
  plan_workflow                -- goal -> DAG plan with risk + approvals
  export_n8n_json              -- original minimal n8n skeleton (manual
                                  trigger + Set notes only; no credentials,
                                  no external nodes, inactive)
  audit_workflow               -- inspect a user-supplied workflow JSON:
                                  flag credentials/webhooks/http/code nodes
                                  and external hosts. Data only, never run.
External execution is refused here: running a workflow in the user's own
n8n needs their instance, their credentials entered there, and explicit
visible approval per run. No keys are accepted or stored by this module.
"""
import json
import re
from urllib.parse import urlparse

UPSTREAM = {
    "repo": "Zie619/n8n-workflows",
    "url": "https://github.com/Zie619/n8n-workflows",
    "license": "MIT (verified from LICENSE text)",
    "inspected_commit": "94007c1445d9258a7da116646b79473e7c7c3282",
    "readme_claims": {"workflows": 4343, "integrations": 365,
                      "nodes": 29445, "categories": 15},
    "tree_observed": {"files": 2178, "workflow_files": 2061},
    "vendored_or_run": False,
    "why_not": ("execution-risk check barred running/copying the "
                "downloaded content here; upstream workflows also carry "
                "third-party service credentials/webhooks that must "
                "never auto-run. Original adapter only."),
}

# Original pattern catalog (generic automation shapes, not upstream data).
PATTERNS = [
    {"id": "lead-capture", "category": "sales", "name_ar": "التقاط عميل محتمل وفرزه",
     "trigger": "webhook/form", "steps": ["استقبال", "تنظيف وتحقق", "تصنيف", "حفظ CRM", "تنبيه فريق"],
     "services": ["forms", "crm", "chat"], "risk": "medium",
     "benefit_ar": "لا يضيع عميل بين النماذج والرسائل؛ فرز فوري وتنبيه"},
    {"id": "invoice-reminder", "category": "finance", "name_ar": "تذكير فواتير مستحقة",
     "trigger": "schedule", "steps": ["قراءة فواتير", "فلترة مستحق", "رسالة مهذبة", "تسجيل"],
     "services": ["accounting", "email"], "risk": "high",
     "benefit_ar": "تحصيل أسرع بلا مطاردة يدوية؛ الإرسال بموافقة"},
    {"id": "support-triage", "category": "support", "name_ar": "فرز تذاكر الدعم",
     "trigger": "email/chat", "steps": ["استقبال", "تصنيف نية/أولوية", "رد مقترح", "تصعيد بشري"],
     "services": ["helpdesk", "ai", "chat"], "risk": "medium",
     "benefit_ar": "رد أسرع وأولوية واضحة، والبشري يقرر الحساس"},
    {"id": "content-pipeline", "category": "marketing", "name_ar": "خط محتوى ونشر مجدول",
     "trigger": "schedule/manual", "steps": ["فكرة", "مسودة", "مراجعة", "جدولة نشر", "قياس"],
     "services": ["ai", "social", "analytics"], "risk": "medium",
     "benefit_ar": "محتوى منتظم بمراجعة قبل أي نشر خارجي"},
    {"id": "devops-alert", "category": "devops", "name_ar": "تنبيه أعطال ونشر",
     "trigger": "webhook/monitor", "steps": ["حدث", "تجميع سياق", "تنبيه", "فتح مهمة"],
     "services": ["monitoring", "chat", "issues"], "risk": "medium",
     "benefit_ar": "العطل يوصل للفريق بسياقه بدل ضياعه بالسجلات"},
    {"id": "backup-verify", "category": "protection", "name_ar": "نسخ احتياطي وتحقق",
     "trigger": "schedule", "steps": ["نسخ", "هاش تحقق", "تقرير", "تنبيه عند فشل"],
     "services": ["storage", "chat"], "risk": "high",
     "benefit_ar": "نسخة موجودة فعلاً ومُتحقق منها، لا افتراض"},
    {"id": "report-digest", "category": "data", "name_ar": "ملخص تقارير دوري",
     "trigger": "schedule", "steps": ["جمع مصادر", "تجميع", "ملخص عربي", "إرسال"],
     "services": ["sheets", "database", "email"], "risk": "low",
     "benefit_ar": "أرقام الأسبوع بصفحة واحدة بدل خمسة أنظمة"},
    {"id": "doc-approval", "category": "documents", "name_ar": "اعتماد مستندات",
     "trigger": "form/upload", "steps": ["استقبال", "فحص اكتمال", "موافقة بشرية", "أرشفة"],
     "services": ["drive", "forms", "chat"], "risk": "medium",
     "benefit_ar": "لا مستند يمر بلا عين بشرية ومسار واضح"},
    {"id": "inventory-watch", "category": "operations", "name_ar": "مراقبة مخزون",
     "trigger": "schedule", "steps": ["قراءة مخزون", "حد أدنى", "طلب مقترح", "موافقة شراء"],
     "services": ["inventory", "email"], "risk": "high",
     "benefit_ar": "تنبيه قبل النفاد؛ الشراء لا يتم وحده أبداً"},
    {"id": "meeting-followup", "category": "productivity", "name_ar": "متابعة اجتماعات",
     "trigger": "calendar", "steps": ["انتهاء اجتماع", "مهام وقرارات", "تذكير مالكين"],
     "services": ["calendar", "tasks", "chat"], "risk": "low",
     "benefit_ar": "القرارات تتحول لمهام بمالك وموعد"},
    {"id": "ai-inbox", "category": "ai", "name_ar": "مساعد بريد بمسودة فقط",
     "trigger": "email", "steps": ["قراءة", "تلخيص", "مسودة رد", "اعتماد بشري"],
     "services": ["email", "ai"], "risk": "high",
     "benefit_ar": "وقت أقل بالبريد؛ لا إرسال بلا اعتمادك"},
    {"id": "webhook-guard", "category": "security", "name_ar": "حارس ويبهوك",
     "trigger": "webhook", "steps": ["تحقق توقيع", "حد معدل", "تنقية", "تمرير/رفض"],
     "services": ["webhook", "chat"], "risk": "high",
     "benefit_ar": "مدخل خارجي لا يثق بأحد افتراضياً"},
]

CATEGORIES = sorted({p["category"] for p in PATTERNS})
_RISK_WORDS = {
    "high": ["ادفع", "شراء", "احذف", "أرسل للعملاء", "pay", "purchase",
             "delete", "send to customers", "password", "كلمة السر"],
    "medium": ["انشر", "publish", "webhook", "api", "crm", "email", "بريد"],
}


def status():
    return {
        "name": "n8n-workflows", "upstream": UPSTREAM,
        "adapter": "original Sable pattern/planner/audit adapter "
                   "(no upstream workflows, code or assets copied)",
        "benefit_ar": ("أتمتة أعمال جاهزة كأنماط آمنة: اختر نمطاً، خطط "
                       "خطواته ومخاطره وموافقاته، صدّر هيكل n8n نظيفاً "
                       "بلا مفاتيح، ودقق أي workflow قبل تشغيله"),
        "patterns": len(PATTERNS), "categories": CATEGORIES,
        "ops": ["status", "categories", "search_patterns", "plan_workflow",
                "export_n8n_json", "audit_workflow"],
        "rules": {"auto_allow": False, "keys_required": False,
                  "keys_accepted": False, "external_execution": False,
                  "approval_per_external_run": True,
                  "note_ar": "لا تشغيل workflows خارجية هنا؛ التنفيذ عندك "
                             "في n8n الخاص بك وبموافقتك الظاهرة لكل مرة"},
    }


def search_patterns(query="", category=""):
    q = str(query or "").lower()
    out = []
    for p in PATTERNS:
        if category and p["category"] != category:
            continue
        hay = (p["id"] + p["category"] + p["name_ar"] + p["benefit_ar"]
               + " ".join(p["services"] + p["steps"])).lower()
        if q and not any(w in hay for w in q.split()):
            continue
        out.append(p)
    return {"patterns": out, "count": len(out)}


def plan_workflow(goal, pattern_id=""):
    goal = str(goal or "").strip()[:500]
    if not goal and not pattern_id:
        raise ValueError("goal or pattern_id required")
    pat = next((p for p in PATTERNS if p["id"] == pattern_id), None)
    if pat is None and goal:
        found = search_patterns(goal)["patterns"]
        pat = found[0] if found else None
    low = goal.lower()
    risk = "low"
    for level in ("high", "medium"):
        if any(w in low for w in _RISK_WORDS[level]):
            risk = level
            break
    if pat and pat["risk"] == "high":
        risk = "high"
    elif pat and pat["risk"] == "medium" and risk == "low":
        risk = "medium"
    steps_src = pat["steps"] if pat else ["تحديد مدخل", "معالجة",
                                          "مراجعة بشرية", "مخرج"]
    roles = ["planner", "executor", "security_auditor", "qa_tester",
             "coordinator"]
    steps = []
    for i, s in enumerate(steps_src):
        external = any(w in s for w in ("إرسال", "نشر", "تنبيه", "حفظ",
                                         "أرشفة", "شراء"))
        steps.append({
            "id": f"s{i+1}", "step": s,
            "owner": roles[min(i, len(roles) - 1)],
            "depends_on": [f"s{i}"] if i else [],
            "check": "مخرج قابل للملاحظة + سجل بلا أسرار",
            "approval_required": bool(external or risk == "high"),
            "external": bool(external),
        })
    return {"goal": goal, "pattern": pat, "risk": risk, "steps": steps,
            "agents": ["planner", "executor", "security_auditor",
                       "qa_tester", "coordinator"],
            "approval_note": ("كل خطوة خارجية بموافقة ظاهرة لمرة واحدة؛ "
                              "لا allow دائم، والمفاتيح تُدخل في n8n "
                              "الخاص بالمستخدم لا هنا")}


def export_n8n_json(goal="", pattern_id=""):
    """Original minimal skeleton: manual trigger + Set note nodes only."""
    plan = plan_workflow(goal, pattern_id)
    nodes, conns = [], {}
    nodes.append({"parameters": {}, "id": "sable-trigger",
                  "name": "Manual Trigger (Sable)",
                  "type": "n8n-nodes-base.manualTrigger",
                  "typeVersion": 1, "position": [0, 0]})
    prev = "Manual Trigger (Sable)"
    for i, s in enumerate(plan["steps"]):
        name = f"{i+1}. {s['step']}"[:60]
        nodes.append({
            "parameters": {"assignments": {"assignments": [
                {"id": f"a{i}", "name": "sable_step",
                 "value": s["step"], "type": "string"},
                {"id": f"b{i}", "name": "approval_required",
                 "value": s["approval_required"], "type": "boolean"}]}},
            "id": f"sable-step-{i+1}", "name": name,
            "type": "n8n-nodes-base.set", "typeVersion": 3.4,
            "position": [220 * (i + 1), 0],
            "notes": "Sable skeleton: replace with your own node + your "
                     "credentials inside your n8n. Approval gate first."
                     if s["approval_required"] else
                     "Sable skeleton step."})
        conns[prev] = {"main": [[{"node": name, "type": "main",
                                   "index": 0}]]}
        prev = name
    wf = {"name": f"Sable plan: {(goal or pattern_id)[:80]}",
          "nodes": nodes, "connections": conns, "active": False,
          "settings": {"executionOrder": "v1"},
          "meta": {"source": "Sable original adapter; no upstream "
                             "workflow copied; no credentials"}}
    return {"workflow": wf, "plan": plan, "active": False,
            "credentials_included": False,
            "note_ar": "هيكل خامل بلا مفاتيح ولا عقد خارجية؛ استورده "
                       "في n8n الخاص بك وأضف عقدك ومفاتيحك هناك"}


_SECRET_KEY = re.compile(r"(api[_-]?key|token|secret|password|credential|"
                         r"authorization)", re.I)
_URL = re.compile(r"https?://[^\s\"'<>]+")
_DANGEROUS_TYPES = ("executeCommand", "code", "function", "httpRequest",
                    "webhook", "ssh", "ftp", "emailSend", "gmail",
                    "slack", "telegram", "whatsApp")


def audit_workflow(workflow):
    """Inspect supplied workflow JSON as data. Never executes anything."""
    if isinstance(workflow, str):
        if len(workflow) > 2_000_000:
            raise ValueError("workflow too large (max 2MB)")
        try:
            workflow = json.loads(workflow)
        except Exception:
            raise ValueError("workflow is not valid JSON")
    if not isinstance(workflow, dict):
        raise ValueError("workflow must be a JSON object")
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("workflow.nodes must be a list")
    findings, hosts, types = [], set(), {}
    for n in nodes[:500]:
        if not isinstance(n, dict):
            continue
        t = str(n.get("type") or "")
        types[t] = types.get(t, 0) + 1
        name = str(n.get("name") or "?")[:80]
        if n.get("credentials"):
            findings.append({"node": name, "kind": "credentials_ref",
                             "detail": "مرجع مفاتيح موجود — تأكد أنه حسابك"})
        if any(d.lower() in t.lower() for d in _DANGEROUS_TYPES):
            findings.append({"node": name, "kind": "external_or_code_node",
                             "detail": t})
        blob = json.dumps(n.get("parameters") or {}, ensure_ascii=False)
        if _SECRET_KEY.search(blob):
            findings.append({"node": name, "kind": "secret_like_param",
                             "detail": "معامل يشبه مفتاح/سر — لا تشاركه"})
        for u in _URL.findall(blob):
            host = urlparse(u).hostname
            if host:
                hosts.add(host)
    risk = ("high" if any(f["kind"] in ("secret_like_param",
                                        "external_or_code_node")
                          for f in findings)
            else "medium" if findings or hosts else "low")
    return {"name": str(workflow.get("name") or "")[:120],
            "active": bool(workflow.get("active")),
            "nodes": len(nodes), "node_types": types,
            "external_hosts": sorted(hosts)[:50],
            "findings": findings[:100], "risk": risk,
            "executed": False,
            "verdict_ar": ("لا تشغّله قبل مراجعة العقد الخارجية/الكود "
                           "والمفاتيح، وبموافقة ظاهرة لكل تشغيل"
                           if risk != "low" else
                           "لا عقد خارجية ظاهرة؛ راجعه ثم شغّله بموافقتك")}


def run(args):
    args = args if isinstance(args, dict) else {}
    op = str(args.get("op") or "status")
    if op in ("execute_workflow", "run_workflow", "activate"):
        raise PermissionError(
            "external_execution_refused: Sable never runs n8n workflows; "
            "export the skeleton and run it in your own n8n with your "
            "credentials and explicit visible approval per run")
    if op == "status":
        return status()
    if op == "categories":
        return {"categories": CATEGORIES, "patterns": len(PATTERNS)}
    if op == "search_patterns":
        return search_patterns(args.get("query", ""),
                               args.get("category", ""))
    if op == "plan_workflow":
        return plan_workflow(args.get("goal", ""),
                             args.get("pattern_id", ""))
    if op == "export_n8n_json":
        return export_n8n_json(args.get("goal", ""),
                               args.get("pattern_id", ""))
    if op == "audit_workflow":
        return audit_workflow(args.get("workflow"))
    raise ValueError(f"unknown n8n op: {op}")
