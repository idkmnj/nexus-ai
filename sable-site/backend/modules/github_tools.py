"""Sable GitHub tools -- unified auto-linked registry (2026-12-14).

Auto-linking means: any installed batch (tools/github-batchN with a
manifest) is discovered at import, merged into one catalog grouped by
domain, exposed to the chat brain as intents, and listed in the UI --
with zero manual wiring per tool. It does NOT mean auto-allow: every
single run still needs explicit per-call approval (approved=true),
guests and cloud multi-user exec are refused, and no permission rule
can turn that off. No keys are required or accepted here.
"""
import re

from . import (github_batch1, github_batch2, github_batch3,
               github_batches4567, n8n_workflows, integrations)

_BATCHES = [github_batch1, github_batch2, github_batch3, github_batches4567]

# Arabic/English intent keywords -> (tool, op, arg-builder hint).
# The brain suggests the tool and asks for approval; it never runs it alone.
INTENTS = [
    (r"ruff|فحص بايثون|lint python", "ruff", "lint_python"),
    (r"ripgrep|بحث نصي سريع|search text fast", "ripgrep", "search_text"),
    (r"\bjq\b|استعلام json", "jq", "query"),
    (r"typst|تنضيد|مستند pdf", "typst", "compile_pdf"),
    (r"pastel|لوحة ألوان|تحويل لون", "pastel", "color"),
    (r"oxipng|ضغط png|ضغط صورة", "oxipng", "optimize_png"),
    (r"resvg|svg إلى png|svg to png", "resvg", "svg_to_png"),
    (r"zola|موقع ثابت|static site", "zola", "build_site"),
    (r"\bxh\b|معاينة طلب api|offline request", "xh", "offline_request"),
    (r"vale|تدقيق أسلوب|lint prose", "vale", "lint_text"),
    (r"minisign|توقيع ملف|sign file", "minisign", "sign_verify"),
    (r"restic|نسخ احتياطي مشفر|encrypted backup", "restic", "backup_text"),
    (r"syft|sbom|جرد مكونات", "syft", "sbom_files"),
    (r"\bd2\b|مخطط معمارية|diagram svg", "d2", "diagram_svg"),
    (r"piper|صوت بنت محلي|local female voice", "piper", "speak_female"),
    (r"godot|gdscript|فحص سكربت لعبة", "godot", "check_script"),
    (r"\buv\b|مدير حزم بايثون", "uv", "python_list"),
    (r"duckdb|sql على csv|sql over csv", "duckdb", "sql_csv"),
    (r"gitleaks|كشف أسرار|scan secrets", "gitleaks", "scan_text"),
    (r"zizmor|تدقيق github actions|audit workflow", "zizmor", "audit_workflow"),
    (r"\bage\b|تشفير نص|encrypt text", "age", "encrypt"),
    (r"hyperfine|قياس أداء|benchmark", "hyperfine", "benchmark_python"),
    (r"\bdelta\b|عرض فروقات|format diff", "delta", "format_diff"),
    (r"\bfd\b|بحث ملفات سريع|find files fast", "fd", "find_names"),
    (r"lychee|روابط مكسورة|broken links", "lychee", "check_offline"),
    (r"pdfcpu|فحص pdf|validate pdf", "pdfcpu", "validate_pdf"),
    (r"\bscc\b|عد أسطر الكود|count code lines", "scc", "count_code"),
    (r"gron|تسطيح json|flatten json", "gron", "flatten_json"),
    (r"\bsd\b|استبدال نص ثابت|replace fixed text", "sd", "replace_text"),
    (r"htmlq|استخراج من html|query html", "htmlq", "query_html"),
    # batches 4-7
    (r"\bbat\b|عرض كود ملون|highlight code", "bat", "highlight"),
    (r"shfmt|تنسيق shell|format shell", "shfmt", "format_shell"),
    (r"taplo|تنسيق toml|format toml", "taplo", "format_toml"),
    (r"actionlint|تدقيق actions|lint workflow", "actionlint", "lint_workflow"),
    (r"\bcue\b|تحقق إعدادات|vet config", "cue", "vet"),
    (r"dasel|استعلام yaml|query yaml", "dasel", "query"),
    (r"minify|تصغير html|تصغير css", "minify", "minify"),
    (r"\bglow\b|عرض markdown", "glow", "render_markdown"),
    (r"marp|شرائح عرض|slides", "marp", "slides_html"),
    (r"caddy|تنسيق caddyfile", "caddy", "format_caddyfile"),
    (r"\bouch\b|ضغط أرشيف|compress archive", "ouch", "compress_text"),
    (r"\beza\b|شجرة ملفات|file tree", "eza", "tree"),
    (r"fend|حاسبة وحدات|unit calculator", "fend", "calc"),
    (r"gltfpack|ضغط gltf|نموذج ثلاثي", "gltfpack", "pack_gltf"),
    (r"pmtiles|mbtiles|خرائط", "pmtiles", "show"),
    (r"typos|أخطاء إملائية|spellcheck", "typos", "check_text"),
    (r"biome|تنسيق javascript|lint js", "biome", "lint_code"),
    (r"avif|ترميز صورة|encode image", "avifenc", "encode_png"),
    (r"cyclonedx|sbom|التحقق من sbom", "cyclonedx", "validate_sbom"),
    (r"tfsec|فحص terraform|scan terraform", "tfsec", "scan_tf"),
    (r"revive|تدقيق go|lint go", "revive", "lint_go"),
    (r"opentofu|\btofu\b|تنسيق hcl", "tofu", "format_hcl"),
    (r"kustomize|kubernetes manifests", "kustomize", "build"),
    (r"litestream|نسخ sqlite|backup sqlite", "litestream", "backup_restore_sqlite"),
    # adapters (original, approval-gated external)
    (r"n8n|أتمتة أعمال|workflow automation", "n8n-workflows", "plan_workflow"),
    (r"firecrawl|زحف ويب|scrape url|markdown من موقع", "firecrawl", "html_to_markdown"),
    (r"posthog|تحليلات منتج|قمع تحويل|funnel", "posthog", "funnel"),
    (r"playwright|فحص متصفح|لقطة موقع|browser check", "playwright", "check_html"),
    (r"composio|أدوات تطبيقات|toolkits", "composio", "search_toolkits"),
]



_ADAPTERS = {
    "n8n-workflows": {"domain": "automation", "license": "MIT (upstream); original adapter",
                      "tag": "adapter", "batch": "n8n-adapter",
                      "benefit_ar": n8n_workflows.status()["benefit_ar"],
                      "ops": n8n_workflows.status()["ops"], "present": True},
}
for _svc, _meta in integrations.SERVICES.items():
    _ADAPTERS[_svc] = {
        "domain": {"firecrawl": "web-data", "posthog": "analytics",
                   "playwright": "browser", "composio": "integrations"}[_svc],
        "license": _meta["license"], "tag": "adapter",
        "batch": f"{_svc}-adapter", "benefit_ar": _meta["benefit_ar"],
        "ops": _meta["ops"],
        "present": integrations.status()["services"][_svc]["present"]}


def _batch_of(tool):
    for mod in _BATCHES:
        if tool in mod.TOOLS:
            return mod
    return None


def status():
    batches = [mod.status() for mod in _BATCHES]
    tools = []
    for b in batches:
        for t in b["tools"]:
            batch = t.get("batch")
            tools.append({**t, "batch": f"github-{batch}"
                          if isinstance(batch, int) else b["batch"]})
    for name, meta in _ADAPTERS.items():
        tools.append({"name": name, **meta})
    domains = {}
    for t in tools:
        domains.setdefault(t["domain"], []).append(t["name"])
    return {
        "tools": tools,
        "domains": {k: sorted(v) for k, v in sorted(domains.items())},
        "total": len(tools),
        "present": sum(1 for t in tools if t["present"]),
        "batches": [{"batch": b["batch"], "tools": len(b["tools"]),
                     "rejected": b["rejected"]} for b in batches],
        "rules": {"auto_allow": False, "approval_per_run": True,
                  "keys_required": False, "auto_linked": True,
                  "note_ar": "مربوطة تلقائياً بالكتالوج والمحادثة والواجهة، "
                             "لكن كل تشغيل يحتاج موافقتك الصريحة؛ لا allow ولا مفاتيح"},
    }


def run(user, body):
    """Dispatch to the owning batch; its gates (approval/guest/cloud) apply."""
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    tool = str(body.get("tool") or "")
    if tool in _ADAPTERS:
        if body.get("approved") is not True:
            raise PermissionError(
                "approval_required: adapters run only with explicit "
                "visible approval per call; there is no auto-allow")
        if str(user).startswith("g_"):
            raise PermissionError("guest_limited: adapters need a real account")
        args = body.get("args") or {}
        if tool == "n8n-workflows":
            return {"tool": tool, "op": args.get("op") or "status",
                    "result": n8n_workflows.run(args)}
        return {"tool": tool, "op": args.get("op") or "status",
                "result": integrations.run(
                    user, {"service": tool, "approved": True,
                           "args": args})}
    mod = _batch_of(tool)
    if mod is None:
        raise ValueError(f"unknown github tool: {tool}")
    return mod.run(user, body)


def intent_for(message):
    """Deterministic brain intent: returns {tool, op, benefit_ar, present}
    or None. Suggestion only -- execution needs visible approval."""
    low = str(message or "").lower()
    for pattern, tool, op in INTENTS:
        if re.search(pattern, low):
            if tool in _ADAPTERS:
                meta = _ADAPTERS[tool]
                return {"tool": tool, "op": op, "domain": meta["domain"],
                        "benefit_ar": meta["benefit_ar"],
                        "present": meta["present"],
                        "approval_required": True}
            mod = _batch_of(tool)
            meta = mod.TOOLS[tool]
            if hasattr(mod, "BIN"):
                present = (mod.BIN / meta["bin"]).exists()
            else:
                present = (mod._root(meta["batch"]) / "bin"
                           / meta["bin"]).exists()
            return {"tool": tool, "op": op, "domain": meta["domain"],
                    "benefit_ar": meta["benefit_ar"], "present": present,
                    "approval_required": True}
    return None


def catalog_entries():
    """Entries merged into the power-tools catalog (auto-link)."""
    entries = []
    for mod in _BATCHES:
        for name, meta in sorted(mod.TOOLS.items()):
            entries.append({
                "name": f"github:{name}",
                "description": meta["benefit_ar"],
                "domain": meta["domain"], "license": meta["license"],
                "present": ((mod.BIN / meta["bin"]).exists()
                            if hasattr(mod, "BIN") else
                            (mod._root(meta["batch"]) / "bin"
                             / meta["bin"]).exists()),
                "cost": "local binary, approval per run, no keys, no auto-allow",
                "enabled": False,
            })
    for name, meta in sorted(_ADAPTERS.items()):
        entries.append({
            "name": f"github:{name}", "description": meta["benefit_ar"],
            "domain": meta["domain"], "license": meta["license"],
            "present": meta["present"],
            "cost": "original adapter, approval per external call, "
                    "user key only, no auto-allow",
            "enabled": False})
    return entries
