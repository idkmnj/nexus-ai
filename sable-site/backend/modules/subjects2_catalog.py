"""Subjects batch 2 curated skills (2026-12-14): GitHub-only, licensed,
inspected and tested locally; activation needs explicit approval
(enabled=False), selection capped at 3 per task like every curated skill.
Execution: POST /api/subjects2/run {tool, approved: true, ...} (local,
no keys, no network). Details: ~/workspace/tools/sable-subjects2/RESEARCH.md
"""

SUBJECTS2_CATALOG = [
    {
        "name": "subjects2-science-math",
        "description": "Tested local science/math engines: NetworkX graphs, periodictable chemistry, uncertainties error propagation, fluids engineering, GeographicLib geodesy.",
        "instructions": (
            "Compute, never guess: graphs via {tool: networkx, edges, source, target}, "
            "elements/formula molar mass via {tool: periodictable, symbol|formula}, "
            "measurement error via {tool: uncertainties, a, a_err, b, b_err, op}, "
            "Reynolds/friction via {tool: fluids, op, ...}, WGS84 distance via "
            "{tool: geographiclib, lat1, lon1, lat2, lon2}; all through "
            "POST /api/subjects2/run with approved: true. Show units and the "
            "verification (path length, regime, std_dev) with the answer."
        ),
        "tools": ["subjects2_networkx", "subjects2_periodictable",
                  "subjects2_uncertainties", "subjects2_fluids",
                  "subjects2_geographiclib"],
        "roles": ["planner", "researcher", "executor", "qa_tester"],
        "keywords": ["networkx", "graph", "chemistry", "periodic", "element",
                     "uncertainty", "error", "fluids", "reynolds", "geodesic",
                     "science", "math", "physics", "engineering",
                     "علوم", "رياضيات", "كيمياء", "فيزياء", "هندسة", "رسم بياني",
                     "عنصر", "مولي", "خطأ قياس", "مسافة", "جغرافيا"],
        "source": "https://github.com/networkx/networkx + pkienzle/periodictable + lmfit/uncertainties + CalebBell/fluids + geographiclib/geographiclib-python",
        "license": "BSD-3-Clause / Public domain / MIT",
        "version": "subjects2-2026-12-14",
        "enabled": False,
    },
    {
        "name": "subjects2-education",
        "description": "Education output engines: genanki Anki deck generation and Typst Arabic/math lesson PDF typesetting, both workspace-confined.",
        "instructions": (
            "Generate flashcards via POST /api/subjects2/run {tool: genanki, title, "
            "cards: [[front, back]], out_path: 'subjects2/deck.apkg', approved: true} "
            "and pair with FSRS scheduling; typeset lessons via {tool: typst, "
            "source_path: 'lesson.typ', out_path: 'subjects2/lesson.pdf', "
            "approved: true} with Noto Sans Arabic + rtl for Arabic. Verify the "
            "returned file/bytes before claiming delivery; never publish."
        ),
        "tools": ["subjects2_genanki", "subjects2_typst"],
        "roles": ["planner", "researcher", "executor", "coordinator"],
        "keywords": ["anki", "flashcard", "deck", "typst", "pdf", "lesson",
                     "education", "study", "typeset", "math",
                     "بطاقات", "تعليم", "درس", "مذاكرة", "ملف", "طباعة", "رياضيات"],
        "source": "https://github.com/kerrickstaley/genanki + https://github.com/typst/typst",
        "license": "MIT / Apache-2.0",
        "version": "genanki 0.13.1, typst 0.15.1",
        "enabled": False,
    },
    {
        "name": "subjects2-arabic-language",
        "description": "Arabic/language tools: arabic-reshaper presentation forms, langdetect language ID, anyascii lossy transliteration.",
        "instructions": (
            "Identify language via POST /api/subjects2/run {tool: langdetect, text, "
            "approved: true} before choosing reply language on mixed input; reshape "
            "Arabic via {tool: arabic-reshaper, text} ONLY for renderers without "
            "Arabic shaping (PDF/image), never store reshaped text; transliterate "
            "via {tool: anyascii, text} only as a lossy slug/search fallback and "
            "say Arabic vowels are dropped."
        ),
        "tools": ["subjects2_arabic_reshaper", "subjects2_langdetect",
                  "subjects2_anyascii"],
        "roles": ["researcher", "coordinator", "executor"],
        "keywords": ["arabic", "reshaper", "language", "detect", "transliteration",
                     "ascii", "slug", "rtl",
                     "عربي", "عربية", "لغة", "تشكيل", "حروف", "ترجمة صوتية", "لهجة"],
        "source": "https://github.com/mpcabd/python-arabic-reshaper + mimino666/langdetect + anyascii/anyascii",
        "license": "MIT / Apache-2.0 / ISC",
        "version": "reshaper 3.1.0, langdetect 1.0.9, anyascii 0.4.0.dev0",
        "enabled": False,
    },
]
