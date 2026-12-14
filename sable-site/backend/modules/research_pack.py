"""Sable research pack 2026-12-14: original skills built from open research.

Original Sable code (no copied code/prompts). External pieces actually linked:
- py-fsrs 6.3.4 (MIT) runs only in the isolated intelligence venv via
  intelligence.fsrs_review; this module never imports it.
- KAPLAY 3001.0.19 (MIT, frontend/vendor/kaplay) and KaTeX 0.19.1 (MIT,
  frontend/vendor/katex) are lazy static files, not loaded by the main UI.
Everything else here (curriculum outline, DAG planner, memory-decay score,
site/game scaffolds, practice generator) is original and stdlib-only.
Scaffolds are returned as JSON text; nothing is written or published.
"""
import html
import math
import random
from fractions import Fraction

# Full mathematics path, original outline: arithmetic -> research readiness.
# Each stage: id, Arabic title, English title, prerequisites, topics, mastery gate.
CURRICULUM = [
    ("arith", "الحساب والأعداد", "Arithmetic & numbers", [],
     ["العمليات الأربع", "الكسور والعشريات", "النسب المئوية", "الأسس والجذور", "القيمة المطلقة"],
     "حل 20 مسألة مختلطة بدقة >=90% بدون آلة"),
    ("prealgebra", "ما قبل الجبر", "Pre-algebra", ["arith"],
     ["المتغيرات والتعبيرات", "المعادلات الخطية", "المتباينات", "النسب والتناسب", "الإحداثيات"],
     "حل معادلة ومتباينة وشرح كل خطوة"),
    ("algebra1", "الجبر 1", "Algebra I", ["prealgebra"],
     ["الدوال وتمثيلها", "أنظمة المعادلات", "كثيرات الحدود", "التحليل", "المعادلات التربيعية"],
     "تحليل وحل تربيعي بثلاث طرق والتحقق بالتعويض"),
    ("geometry", "الهندسة", "Geometry", ["algebra1"],
     ["الزوايا والمثلثات", "التطابق والتشابه", "فيثاغورس", "الدائرة", "المساحة والحجم", "البرهان"],
     "برهان هندسي كامل من فرضيات لنتيجة"),
    ("algebra2", "الجبر 2", "Algebra II", ["algebra1"],
     ["الأعداد المركبة", "الدوال الأسية واللوغاريتمية", "المتتاليات والمتسلسلات", "القطوع المخروطية"],
     "حل معادلة أسية ولوغاريتمية مع مجال التعريف"),
    ("trig", "المثلثات وما قبل التفاضل", "Trigonometry & precalculus", ["geometry", "algebra2"],
     ["الدائرة الواحدية", "المتطابقات المثلثية", "النهايات الحدسية", "المتجهات", "المصفوفات"],
     "إثبات متطابقة وحل معادلة مثلثية بكل حلولها"),
    ("calculus1", "التفاضل والتكامل 1", "Calculus I", ["trig"],
     ["النهايات والاتصال", "المشتقة وقواعدها", "التطبيقات: أمثلية ومعدلات", "التكامل المحدد", "النظرية الأساسية"],
     "اشتقاق وتكامل مع تفسير هندسي ووحدات"),
    ("calculus2", "التفاضل والتكامل 2", "Calculus II", ["calculus1"],
     ["تقنيات التكامل", "المتسلسلات والتقارب", "تايلور", "الإحداثيات القطبية", "المعادلات التفاضلية البسيطة"],
     "اختبار تقارب متسلسلة وبناء متسلسلة تايلور"),
    ("linalg", "الجبر الخطي", "Linear algebra", ["algebra2"],
     ["الفضاءات المتجهة", "المصفوفات والمحددات", "القيم الذاتية", "التعامد والإسقاط", "التحليل SVD"],
     "حل نظام خطي وتفسيره هندسيا"),
    ("probability", "الاحتمالات والإحصاء", "Probability & statistics", ["calculus1"],
     ["العد والاحتمال الشرطي", "بايز", "التوزيعات", "التقدير وفترات الثقة", "اختبار الفرضيات", "الانحدار"],
     "مسألة بايز كاملة + تفسير فترة ثقة بلا مبالغة"),
    ("discrete", "الرياضيات المتقطعة", "Discrete mathematics", ["algebra1"],
     ["المنطق والمجموعات", "الاستقراء", "النظرية العددية", "الرسوم البيانية", "الخوارزميات والتعقيد"],
     "برهان بالاستقراء وتحليل تعقيد خوارزمية"),
    ("advanced", "رياضيات متقدمة", "Advanced mathematics", ["calculus2", "linalg", "probability", "discrete"],
     ["التحليل الحقيقي", "الجبر المجرد", "التفاضل متعدد المتغيرات", "المعادلات التفاضلية", "التحسين", "الرياضيات العددية"],
     "اختيار مسار تخصص وبناء مشروع بحثي صغير موثق"),
]


def curriculum():
    return {"stages": [
        {"id": i, "title_ar": ar, "title_en": en, "prerequisites": pre,
         "topics": topics, "mastery_gate": gate}
        for i, ar, en, pre, topics, gate in CURRICULUM],
        "note": "مسار أصلي من Sable؛ المراجع المفتوحة (OpenStax CC BY لمعظم كتب الرياضيات) تُربط كروابط لا تُنسخ."}


def next_stage(done):
    done = set(done or [])
    for i, ar, en, pre, topics, gate in CURRICULUM:
        if i not in done and all(p in done for p in pre):
            return {"next": i, "title_ar": ar, "topics": topics, "mastery_gate": gate}
    return {"next": None, "note": "كل المراحل مكتملة أو متطلبات ناقصة"}


def practice(stage_id, seed=7, count=5):
    """Seeded, self-verified practice items for early stages (exact answers)."""
    rng = random.Random(f"{stage_id}:{seed}")
    count = max(1, min(int(count or 5), 20))
    items = []
    for _ in range(count):
        if stage_id in ("arith", "prealgebra"):
            a, b = rng.randint(2, 99), rng.randint(2, 99)
            items.append({"q": f"{a} + {b} × {rng.randint(2,9)} = ؟",
                          "a": None})  # filled below with the same multiplier
            m = int(items[-1]["q"].split("×")[1].split("=")[0])
            items[-1]["a"] = a + b * m
        elif stage_id in ("algebra1", "algebra2"):
            x, a, b = rng.randint(-9, 9), rng.randint(2, 9), rng.randint(-20, 20)
            items.append({"q": f"حل: {a}x + {b} = {a*x+b}", "a": x,
                          "check": f"{a}×({x})+{b}={a*x+b}"})
        elif stage_id == "geometry":
            a, b = rng.randint(3, 30), rng.randint(3, 30)
            items.append({"q": f"مثلث قائم ساقاه {a} و{b}، ما الوتر؟",
                          "a": round(math.hypot(a, b), 4)})
        else:
            a, b = Fraction(rng.randint(1, 20), rng.randint(2, 12)), Fraction(rng.randint(1, 20), rng.randint(2, 12))
            items.append({"q": f"{a} + {b} = ؟ (كسر مبسط)", "a": str(a + b)})
    return {"stage": stage_id, "items": items, "verified": "answers recomputed exactly (int/Fraction/hypot)"}


def plan_dag(tasks):
    """Human-style planning: topological order + critical path + cycle report.

    tasks: [{id, title, minutes, depends_on:[ids]}] (bounded, original code).
    """
    tasks = list(tasks or [])[:200]
    by_id = {}
    for t in tasks:
        tid = str(t.get("id") or "").strip()
        if not tid or tid in by_id:
            raise ValueError("each task needs a unique non-empty id")
        by_id[tid] = {"id": tid, "title": str(t.get("title") or tid)[:200],
                      "minutes": max(0, min(int(t.get("minutes") or 0), 100000)),
                      "depends_on": [str(d) for d in (t.get("depends_on") or [])][:50]}
    for t in by_id.values():
        missing = [d for d in t["depends_on"] if d not in by_id]
        if missing:
            raise ValueError(f"task {t['id']} depends on unknown: {missing}")
    order, state, stack = [], {}, []

    def visit(tid):
        state[tid] = 1
        stack.append(tid)
        for dep in by_id[tid]["depends_on"]:
            if state.get(dep) == 1:
                raise ValueError("cycle: " + " -> ".join(stack[stack.index(dep):] + [dep]))
            if not state.get(dep):
                visit(dep)
        stack.pop()
        state[tid] = 2
        order.append(tid)

    for tid in by_id:
        if not state.get(tid):
            visit(tid)
    finish, pred = {}, {}
    for tid in order:
        deps = by_id[tid]["depends_on"]
        best = max(deps, key=lambda d: finish[d]) if deps else None
        pred[tid] = best
        finish[tid] = (finish[best] if best else 0) + by_id[tid]["minutes"]
    end = max(finish, key=finish.get) if finish else None
    critical = []
    while end:
        critical.append(end)
        end = pred[end]
    return {"order": [by_id[t] for t in order],
            "critical_path": list(reversed(critical)),
            "total_minutes_critical": max(finish.values()) if finish else 0,
            "parallel_hint": "مهام بلا اعتماد مشترك يمكن تنفيذها بالتوازي"}


def memory_score(importance, age_days, recalls):
    """Original decay+reinforcement score for ranking recalled memories.

    Not FSRS (that runs in the venv); this only ranks existing memory rows:
    importance (1..5) decays with age, each successful recall reinforces.
    """
    importance = max(1, min(int(importance or 1), 5))
    age = max(0.0, float(age_days or 0))
    recalls = max(0, min(int(recalls or 0), 100))
    stability = 1.0 + recalls * 1.7          # days; grows with recall
    retrievability = math.exp(-age / (stability * 7.0))
    return {"score": round(importance * retrievability * (1 + 0.15 * recalls), 4),
            "retrievability": round(retrievability, 4),
            "stability_days": round(stability, 2)}


def scaffold_site(title, lang="ar"):
    t = html.escape(str(title or "موقعي")[:120])
    rtl = ' dir="rtl" lang="ar"' if lang == "ar" else ' lang="en"'
    index = f"""<!doctype html>
<html{rtl}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t}</title><link rel="stylesheet" href="styles.css"></head>
<body><header><h1>{t}</h1><nav aria-label="main"><a href="#about">حول</a> <a href="#contact">تواصل</a></nav></header>
<main><section id="about"><h2>حول</h2><p>صفحة أصلية من مولّد Sable: خفيفة، متجاوبة، بلا مكتبات.</p></section>
<section id="contact"><h2>تواصل</h2><button id="cta" type="button">ابدأ</button><p id="msg" role="status"></p></section></main>
<script src="app.js"></script></body></html>
"""
    css = ("*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0;line-height:1.7}"
           "header,main{max-width:60rem;margin:auto;padding:1rem}button{padding:.6rem 1.2rem;border-radius:.6rem}"
           "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}a{color:#8ab4ff}}\n")
    js = ("document.getElementById('cta').addEventListener('click',()=>{"
          "document.getElementById('msg').textContent='يعمل! عدّل app.js لبناء تطبيقك.';});\n")
    return {"files": {"index.html": index, "styles.css": css, "app.js": js},
            "stack": "vanilla HTML/CSS/JS (no dependency, works offline, RTL-ready)",
            "upgrade_path": "React+shadcn/ui (MIT) أو Tauri (MIT/Apache-2.0) عند الحاجة فقط"}


def scaffold_game(title):
    t = html.escape(str(title or "لعبة Sable")[:120])
    index = f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t}</title><style>body{{margin:0;background:#0b0b12;color:#fff;font-family:system-ui}}</style></head>
<body><p style="padding:.5rem">الأسهم أو اللمس للحركة — اجمع العملات. محرك KAPLAY (MIT) محلي.</p>
<script src="/vendor/kaplay/kaplay.js"></script>
<script>
// Original Sable mini-game on the MIT-licensed KAPLAY library.
kaplay({{ background: [11,11,18], width: 640, height: 400, letterbox: true }});
let score = 0;
const label = add([text("النقاط: 0", {{ size: 24 }}), pos(12, 12), fixed()]);
const player = add([rect(28, 28), pos(80, 320), area(), body(), color(80, 200, 255)]);
add([rect(width(), 24), pos(0, height() - 24), area(), body({{ isStatic: true }}), color(60, 60, 80)]);
for (let i = 0; i < 5; i++) {{
  const coin = add([circle(10), pos(140 + i * 100, 300 - (i % 2) * 70), area(), color(255, 210, 60), "coin"]);
}}
player.onCollide("coin", (coin) => {{ destroy(coin); score++; label.text = "النقاط: " + score; }});
onKeyDown("left", () => player.move(-240, 0));
onKeyDown("right", () => player.move(240, 0));
onKeyPress("space", () => {{ if (player.isGrounded()) player.jump(520); }});
onTouchStart((p) => {{ player.pos.x = p.x; if (player.isGrounded()) player.jump(520); }});
</script></body></html>
"""
    return {"files": {"index.html": index},
            "engine": "KAPLAY 3001.0.19 (MIT) vendored at /vendor/kaplay/kaplay.js (185KB)",
            "upgrade_path": "Phaser (MIT) للألعاب الأكبر، Godot (MIT) لـ2D/3D كامل — لا يُنزّلان افتراضيا لثقلهما"}


def status():
    return {
        "pack": "research-9pm-2026-12-14",
        "linked": [
            {"name": "py-fsrs", "version": "6.3.4", "license": "MIT",
             "where": "isolated intelligence venv", "endpoint": "POST /api/research-pack/fsrs"},
            {"name": "KAPLAY", "version": "3001.0.19", "license": "MIT",
             "where": "frontend/vendor/kaplay/kaplay.js (lazy, game scaffold only)"},
            {"name": "KaTeX", "version": "0.19.1", "license": "MIT",
             "where": "frontend/vendor/katex/ (lazy, math rendering)"},
            {"name": "SymPy", "version": "system", "license": "BSD-3-Clause",
             "where": "existing backend/modules/math_tools.py"},
        ],
        "original": ["math curriculum (12 stages)", "practice generator",
                     "DAG planner + critical path", "memory decay ranking",
                     "vanilla site scaffold", "KAPLAY mini-game scaffold"],
        "endpoints": ["GET /api/research-pack", "GET /api/research-pack/curriculum",
                      "POST /api/research-pack/practice", "POST /api/research-pack/plan",
                      "POST /api/research-pack/site", "POST /api/research-pack/game",
                      "POST /api/research-pack/fsrs"],
    }
