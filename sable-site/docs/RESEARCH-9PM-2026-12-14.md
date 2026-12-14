# بحث 9PM — 2026-12-14: أقوى مهارات/أدوات مفتوحة لـSable

بحث مطوّل (GitHub أساساً + ويب/يوتيوب/سوشيال عبر بحث نصي). القاعدة: لا كود مسرب/مقيد،
لا مفاتيح، لا نشر، لا allow مستخدم. يُنزَّل ويُربط فعلياً فقط الخفيف النظيف المرخّص
بعد فحص (رخصة داخل الحزمة + حجم + مسح شبكة/تنفيذ + اختبار)، والباقي: عزل كمرجع/قالب
أو رفض بسبب، أو بناء مكافئ أصلي مختبر.

ملاحظة مصادر: بحث يوتيوب النصي أعاد منهج رياضيات عربياً متسلسلاً (مسار 16 كورس/120 ساعة
من العمليات إلى ما قبل التفاضل، مدفوع — مرجع ترتيب فقط لا نسخ) وفيديوهات مناهج ثانوية.
بحث تيك توك النصي لم يُعد نتائج تيك توك مباشرة؛ أعاد ريلز إنستغرام/فيسبوك تروّج لحزمة
`awesome-gamedev-agent-skills` (79 مهارة ألعاب/12 محرك) — ادعاءات ترويجية غير موثقة،
فلم تُنزَّل ولم تُعتمد (انظر الرفض). أرقام النجوم/الإصدارات من نتائج البحث قد تتغير؛
الأحجام والرخص أدناه للمنزَّل فعلاً مقاسة محلياً.

## ما نُزّل واشتغل فعلياً (بدليل)

| الأداة | الإصدار | الرخصة (داخل الحزمة) | الحجم المقاس | الفحص | الربط |
|---|---|---|---|---|---|
| py-fsrs | 6.3.4 | MIT (Copyright Open Spaced Repetition) | wheel ‏22KB، مثبّت ‏168KB+40KB | sha256 `53c9f3fa…e36b1`؛ مسح كود: لا شبكة/لا subprocess/لا eval؛ تبعية واحدة typing-extensions ‏45KB | venv المعزول فقط، عبر `POST /api/research-pack/fsrs` (بيئة ممسوحة بلا مفاتيح) |
| KAPLAY | 3001.0.19 | MIT (LICENSE.md مضمّنة) | tarball ‏964KB، `dist/kaplay.js` ‏185KB | sha256 tarball `03e17d37…3181`؛ `node --check` ناجح | `frontend/vendor/kaplay/` + رخصتها، lazy للعبة فقط لا للواجهة الرئيسية |
| KaTeX | 0.19.1 | MIT (LICENSE مضمّنة) | tarball ‏1.5MB، js ‏267KB + css ‏25KB + خطوط woff2 ‏296KB | sha256 tarball `24da5a59…4fd`؛ render فعلي في Node ناجح | `frontend/vendor/katex/` + رخصتها، lazy لأسطح الرياضيات |
| SymPy | موجود سلفاً | BSD-3-Clause | — | مستخدم في `math_tools.py` | بقي كما هو (محرك رياضيات دقيق) |

دليل التشغيل: اختبارات `backend/tests/test_research_pack.py` ‏7/7 ناجحة (منها FSRS حقيقي:
بطاقة Good ثم Again)، وخادم حي على منفذ مؤقت: `GET /api/research-pack` ‏200،
المنهج 12 مرحلة، FSRS Easy أعاد استحقاق 2026-12-23، وملفات vendor تُقدَّم ‏200.
مجموع vendor على القرص ‏784KB. لا شيء نُشر.

## ما بُني أصلياً واختُبر (مكافئ أخف من تنزيل الثقيل)

`backend/modules/research_pack.py` (stdlib فقط، كود Sable أصلي):
- منهج رياضيات كامل 12 مرحلة: حساب ← ما قبل جبر ← جبر1 ← هندسة ← جبر2 ← مثلثات/ما قبل
  تفاضل ← تفاضل1/2 ← جبر خطي ← احتمالات/إحصاء ← متقطعة ← متقدمة، بمتطلبات سابقة
  وبوابة إتقان لكل مرحلة + `next_stage`.
- مولّد تمارين مزروع البذرة بإجابات دقيقة معاد حسابها (int/Fraction/hypot).
- مخطط DAG بشري: ترتيب طوبولوجي + كشف دورات + مسار حرج (بديل خفيف عن LangGraph).
- درجة ذاكرة: اضمحلال مع العمر + تعزيز بالاسترجاع (ترتيب فقط؛ الجدولة الحقيقية FSRS).
- مولّد موقع vanilla (HTML/CSS/JS، RTL، داكن، بلا مكتبات، هروب XSS مختبر).
- مولّد لعبة KAPLAY أصلية (حركة/قفز/تصادم/نقاط/لمس) — صياغة JS مختبرة بـ`node --check`.
- مهارات curated جديدة قابلة للاختيار (≤3/مهمة): `fsrs-spaced-repetition`،
  `kaplay-game-builder`، `katex-math-rendering`، `sable-dag-planner`.
- نقاط API: `GET /api/research-pack[/curriculum]`،
  `POST /api/research-pack/{practice,plan,site,game,fsrs}` — حساب/JSON فقط، لا كتابة ولا نشر.

## 1) تعلم رياضيات كاملة

| الاسم | الرابط | الرخصة | الحجم/الوزن | الفائدة | القرار وسبب |
|---|---|---|---|---|---|
| SymPy | https://github.com/sympy/sympy | BSD-3-Clause | مكتبة Python نقية | CAS كامل: جبر/تفاضل/تكامل/معادلات | **ربط (موجود)** — الأقوى الخفيف |
| py-fsrs (FSRS-6) | https://github.com/open-spaced-repetition/py-fsrs | MIT | wheel ‏22KB | جدولة تكرار متباعد بعلم ذاكرة (R/S/D)، مدمج في Anki | **ربط فعلي** — أخف وأنظف |
| KaTeX | https://registry.npmjs.org/katex/-/katex-0.19.1.tgz | MIT | js ‏267KB | عرض LaTeX سريع بالمتصفح | **ربط فعلي lazy** |
| OpenStax رياضيات | https://educonnect.study/courses/ | CC BY 4.0 لمعظمها (Calculus ثلاثي CC BY-NC-SA) | كتب PDF كبيرة | منهج جامعي موثوق: جبر/مثلثات/إحصاء | **عزل/رابط** — يُشار إليه لا يُنسخ؛ NC يقيّد التجاري |
| Khan Academy | https://Re-quest.net/guides/free-math-learning-resources/ | CC BY-NC-SA غالباً | منصة | فيديو+تدريب من الأساس للتفاضل | **عزل/رابط** — NC-SA ومنصة مقفلة بلا API حر |
| SageMath | — | GPL | ضخم (GB) | رياضيات بحثية شاملة | **رفض تنزيل** — GPL+ثقل على رام 7.8GB |
| GeoGebra/Desmos | — | مقيدة/تجارية جزئياً | منصة | رسم تفاعلي | **رفض نسخ** — مرجع فكرة فقط؛ الرسم عندنا بـKaTeX+canvas |
| Anki | — | AGPL | تطبيق كامل | بطاقات+FSRS | **رفض كود** — أخذنا FSRS الـMIT بدل AGPL |
| مسار عربي يوتيوب (مدفوع) | https://mohamedmaher.me/ | مدفوع | 120 ساعة | ترتيب منهج عربي من الصفر | **مرجع ترتيب فقط** — لا نسخ محتوى مدفوع |

## 2) مواقع وتطبيقات وواجهات

| الاسم | الرابط | الرخصة | الحجم | الفائدة | القرار وسبب |
|---|---|---|---|---|---|
| Vanilla + مولّد Sable | داخلي | أصلي | ~2KB/موقع | أسرع على هاتف ضعيف، offline، RTL | **بناء أصلي** — الافتراضي |
| shadcn/ui + Radix + Tailwind | https://we.inc/guides/react-ui-libraries-compared | MIT كلها | نسخ مكوّنات عند الحاجة | واجهات React احترافية قابلة للملكية | **عزل/قالب** — يحتاج React؛ لا يُفرض على واجهة Sable الحالية |
| Tauri | https://v1.tauri.app/ | MIT/Apache-2.0 | تطبيق <600KB | سطح مكتب/جوال بلا Chromium مضمّن | **عزل** — عند طلب تطبيق صراحة فقط (قاعدة المستخدم) |
| Electron | — | MIT | ‏85–150MB+ | سطح مكتب | **رفض** — ثقيل جداً مقابل Tauri |
| Astro/Capacitor | — | MIT | متوسط | مواقع ثابتة/تغليف جوال | **عزل** — لا حاجة حالية |
| MUI X Pro/Premium | — | تجاري | — | جداول متقدمة | **رفض** — مدفوع؛ الأساسي MIT عند الحاجة |

## 3) صنع ألعاب

| الاسم | الرابط | الرخصة | الحجم | الفائدة | القرار وسبب |
|---|---|---|---|---|---|
| KAPLAY | https://github.com/kaplayjs/kaplay | MIT | dist ‏185KB | 2D ويب سريع التعلم، خلف Kaboom | **ربط فعلي** — الأخف الكافي |
| Phaser | https://github.com/phaserjs/phaser | MIT | min ‏1.49MB (gzip ‏401KB)، حزمة npm مفكوكة ‏121MB | 2D ويب الأكمل (فيزياء/خرائط/جسيمات) | **عزل/ترقية** — لا تنزيل افتراضي لثقل الحزمة |
| Godot | https://app.cinevva.com/guides/open-source-game-engines-2026 | MIT | تصدير ويب ~9MB gzip+، قوالب ~1.3GB | محرك 2D/3D كامل بلا رسوم | **عزل** — مشروع مستقل عند الطلب، لا داخل Sable |
| Three.js | — | MIT | ~150KB أساسي | 3D ويب | **عزل** — عند لعبة 3D فعلية |
| Babylon.js | — | Apache-2.0 | أكبر | 3D/VR كامل | **عزل** |
| Unity/Unreal | — | تجارية/رسوم | ضخمة | AAA | **رفض** — ليست مفتوحة حرة |
| awesome-gamedev-agent-skills | ريلز سوشيال (بحث نصي) | غير موثقة هنا | 79 مهارة مدعاة | مهارات وكيل ألعاب | **رفض تنزيل** — ترويج سوشيال بلا فحص رخصة/محتوى؛ لا npx أعمى |
| pygame | — | LGPL | متوسط | 2D بايثون سطح مكتب | **رفض** — LGPL+لا يناسب متصفح الهاتف |

## 4) نظام بشري أذكى (ذاكرة/تعلم/تخطيط)

| الاسم | الرابط | الرخصة | الحجم | الفائدة | القرار وسبب |
|---|---|---|---|---|---|
| py-fsrs | أعلاه | MIT | ‏22KB | تعلم/نسيان مجدول علمياً | **ربط فعلي** |
| Mem0 | https://kxdevelopers.com/blogs/best-ai-agent-memory-libraries-2026 | Apache-2.0 | خدمة+SDK | استخراج حقائق من محادثة | **عزل** — يحتاج LLM/مفاتيح غالباً؛ ذاكرة Sable الطبقية+sqlite-vec موجودة |
| Letta (MemGPT) | https://lucagattoni.github.io/knowledge-graph-tutorial/projects/letta/ | Apache-2.0 | runtime كامل | ذاكرة يحررها الوكيل بنفسه | **عزل/فكرة** — runtime منافس لا مكتبة؛ أخذنا فكرة الكتل/التوطيد بذاكرتنا |
| Graphiti/Zep | https://zeroraised.com/blog/best-memory-api-for-ai-agents | Apache-2.0 (المحرك) / سحابة تجارية | متوسط-ثقيل | رسم معرفة زمني | **عزل** — ثقيل؛ عند حقائق متغيرة كثيرة |
| Cognee/Supermemory | https://kxdevelopers.com/blogs/best-ai-agent-memory-libraries-2026 | Apache-2.0/MIT | منصات | ذاكرة رسومية/محلية | **عزل** — تداخل مع الموجود |
| LangGraph | https://github.com/yonk-labs/pg-synapse/blob/HEAD/docs/research/_commercial-landscape.md | MIT | إطار+تبعيات | تخطيط حالة/نقاط حفظ/HITL | **رفض تنزيل، بناء مكافئ** — DAG أصلي + pipeline القائم |
| DSPy | نفس المصدر | MIT | إطار | تحسين برومبتات بقياس | **عزل** — مفيد لاحقاً ببيانات تقييم، لا الآن |
| Vestige (FSRS) | https://github.com/franzferdinan51/duckbot-rag-memory/blob/HEAD/docs/RESEARCH.md | AGPL-3.0 | — | ذاكرة+FSRS | **رفض كود** — AGPL؛ الخوارزمية MIT عند مصدرها |
| ReAct/Reflexion/ToT | https://www.ijisae.org/index.php/IJISAE/article/download/8451/7437/14094 | أنماط بحثية | — | تخطيط/نقد ذاتي/بحث شجري | **تطبيق نمط** — موجود جزئياً بالـpipeline (مراجعة/إصلاح) |

## 5) نماذج (أوزان مفتوحة) — بلا تنزيل أوزان في هذه الدفعة

القيود: محلي رام ‏7.8GB، Colab ‏T4 ‏15GB/رام ‏12.67GB. لا نموذج نُزّل هنا (الأوزان GB
وتحتاج قرار حجم/مكان)؛ القرار ترشيح مرخّص نظيف فقط.

| النموذج | الرابط | الرخصة | الحجم | الفائدة | القرار وسبب |
|---|---|---|---|---|---|
| Qwen3-4B (Q4_K_M) | https://studiotvai.com/vram-requirements/qwen3-4b | Apache-2.0 | ‏2.33GiB أوزان (+KV) | عام/رياضيات/أدوات، سياق 32K | **مرشح أول محلي/Colab** عند طلب تنزيل صريح |
| Qwen3-1.7B / 0.6B | https://selfhost.directory/models/lgai-exaone/exaone-deep-2.4b/alternatives?page=5 | Apache-2.0 | أصغر | هاتف/سرعة | **مرشح خفيف** |
| Qwen3-14B Q4 | ذاكرة المشروع | Apache-2.0 | ~11.4GB | أقوى على Colab T4 | **موجود كمسار Colab** — لا محلي |
| Qwen2.5-Coder-3B | https://huggingface.co/bartowski/Qwen2.5-Coder-3B-GGUF/blob/main/README.md | Qwen Research (مقيدة) | Q4 ‏1.93GB | كود قوي صغير | **رفض اعتماد** — رخصة بحثية لا Apache (1.5B Apache بديل) |
| DeepSeek V3/R1 | https://www.bearplex.com/best/open-source-llm | MIT | مئات GB | استدلال حدودي | **API/سحابة فقط** — مستحيل محلياً |
| Llama 4 | نفس المصدر | رخصة مجتمع مقيدة | ضخم | عام | **رفض** — ليست OSI + ثقل |
| GLM/Gemma/Mistral كبار | نفس المصدر | MIT/Apache لبعضها | عشرات-مئات GB | بدائل قوية | **عزل/API** |
| نماذج abliterated/منزوعة قيود | — | مشبوهة المصدر | — | — | **رفض ثابت** |

## الخلاصة والخطوة التالية

- اشتغل فعلياً: FSRS + KAPLAY + KaTeX (MIT، مجموع vendor ‏784KB) + 6 مهارات أصلية
  مختبرة 7/7 + خادم حي مؤكد. لا نشر، لا مفاتيح، لا allow.
- عزل كقوالب/ترقية: Phaser، Godot، Three.js، shadcn/ui، Tauri، Mem0، Letta، DSPy.
- رفض: AGPL/GPL للنسخ (Anki/Vestige/Sage)، تجاري/مقيد (Unity، MUI X Pro،
  Qwen2.5-Coder-3B، Llama)، ثقيل (Electron، أوزان حدودية محلياً)،
  وترويج سوشيال غير مفحوص (awesome-gamedev-agent-skills).
- يحتاج قرار مستخدم لاحقاً فقط إن أراد: تنزيل Qwen3-4B Q4 ‏(~2.4GB) محلياً/Colab،
  أو مشروع Godot/Phaser مستقل، أو تطبيق Tauri — لم يُنفذ أيٌّ منها هنا.
