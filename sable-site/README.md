# Sable Agent — وكيل ذكاء اصطناعي بالمتصفح

**Sable Agent © 2026 Rahaf (Redz). All Rights Reserved.**
صانعه: **Rahaf** — تطبيق وكيل ذكاء اصطناعي يعمل من المتصفح على الهاتف والحاسوب، بلا APK وبلا تثبيت معقّد.

> **Sable** is a browser-based AI agent system created by **Rahaf (Redz)**.
> It runs on phone and desktop browsers — no APK, no heavy install.
> Think of it as a Hermes-Agent-class system, designed to be broader and
> stronger as a complete system: a 9-agent team, a large skills/tools
> catalog, 1,000+ selectable models, an Arabic voice call, your own API
> key, and local engines (Ollama / Colab) — all behind a hardened,
> approval-gated security layer. See `docs/SABLE-VS-HERMES-BENCHMARK.md`
> for the comparison notes.

## ⬇️ التنزيل المباشر / Direct download

- **أرشيف ZIP مباشر (المستودع كاملاً، والتطبيق داخل مجلد `sable-site/`):**
  https://github.com/idkmnj/nexus-ai/archive/refs/heads/main.zip
- **مجلد التطبيق على GitHub:**
  https://github.com/idkmnj/nexus-ai/tree/main/sable-site
- **تنزيل مجلد `sable-site` فقط (sparse checkout):**

  ```bash
  git clone --filter=blob:none --sparse https://github.com/idkmnj/nexus-ai.git
  cd nexus-ai && git sparse-checkout set sable-site && cd sable-site
  ```

## شنو يسوي Sable؟ / What does Sable do?

- **9 وكلاء يشتغلون كفريق** — خط أنابيب وكلاء (تخطيط، تنفيذ، مراجعة، إصلاح)
  يشتغل فعلياً على المهمة ويراجع شغله قبل ما يسلّم، مو وكيل واحد يرد وخلاص.
  *A real 9-agent pipeline that plans, executes, reviews and fixes.*
- **مهارات وأدوات** — كتالوج مهارات وأدوات GitHub مربوطة بالمحادثة
  (برمجة، بيانات، أمان، تصميم، وسائط، مستندات…)، كل تشغيل بموافقة
  صريحة مرة واحدة، وحد أقصى 3 مهارات نظيفة للمهمة.
  *Skills + GitHub tools catalog, explicit one-time approval per run.*
- **أكثر من ألف نموذج** — كتالوج حي فيه أكثر من 1,000 نموذج قوي قابل
  للاختيار عبر عشرات المزودين (لقطة 2026-12-14: 1,527 مدخلاً، منها
  1,162 نموذجاً قوياً يفكّر ويدعم الأدوات بسياق ≥128K؛ العدد يتغير مع
  المصادر). بحث سريع وشارات شركة وسياق وسعر منشور.
  *1,000+ strong models across dozens of providers, searchable catalog.*
- **مكالمة صوتية عربية/عراقية** — تتكلم وياه ويرد عليك صوتاً حسب كلامك
  وموضوعك، بوجه/أفاتار متحرك. *Arabic/Iraqi voice call with animated avatar.*
- **API بمفتاحك أنت** — ما فيه أي مفتاح مزروع بالتطبيق أبداً. كل مستخدم
  يدخل مفتاحه وقت الاستخدام، يُحفظ مشفراً بجلسة/خزنة معزولة، ولا يُطبع
  بالسجلات ولا يُشارك. يدعم أي مزود متوافق مع OpenAI (`/v1`) مع
  Endpoints وHeaders وParameters مخصصة بالكامل.
  *Bring your own API key — encrypted, isolated, never planted or logged.*
- **محركات محلية Ollama / Colab** — شغّله على نموذج محلي عبر Ollama، أو
  اربط جلسة Colab (مثل Qwen3-14B على T4) برابطها وتوكنها، مع تبديل
  تلقائي للمحرك المتاح وتنبيه بالحالة إذا انطفأت الجلسة.
  *Local Ollama models or a Colab GPU session, with engine failover.*
- **حماية جدية** — تسجيل دخول مطلوب بالنشر السحابي، عزل كامل بين
  المستخدمين، تشفير المفاتيح والبيانات عند الحفظ، حماية SSRF على كل
  اتصال خارجي، حدود معدل لا تُتجاوز بتدوير الهوية، CSP/CSRF، بوابة
  موافقة ظاهرة قبل أي إجراء حساس أو إرسال خارجي، ورفض افتراضي لما
  لم يُعلن. *Hardened: auth, per-user isolation, encrypted vault, SSRF
  guard, rate limits, CSP/CSRF, visible approval gates, deny-by-default.*
- **عربي/إنجليزي** — واجهة ثنائية اللغة مع RTL/LTR، افتراضي عربي عراقي.
  *Bilingual EN/AR UI with RTL support.*

## التشغيل / Run it

المتطلبات: Python 3.12 فقط (المكتبة القياسية، بلا تبعيات خارجية).

```bash
cd sable-site
python3 backend/server.py --port 8765
# افتح المتصفح على: http://127.0.0.1:8765
```

أول مرة: أنشئ حسابك، اختر نموذجاً من الكتالوج، والصق مفتاح API مالك
بالحقل الآمن — أو اربط Ollama محلياً (`OLLAMA_HOST=http://127.0.0.1:11434`)
أو جلسة Colab من الإعدادات. بلا مفتاح يشتغل بوضع محلي محدود.

**Docker / Railway:**

```bash
docker build -t sable .
docker run -p 8765:8765 sable
```

صورة Docker تفعّل `SABLE_REQUIRE_AUTH=1` تلقائياً (دخول إجباري وحماية
SSRF كاملة)؛ على Railway يكفي نشر هذا المجلد وسيأخذ `PORT` وHTTPS منه.
متغيرات البيئة موثقة في `backend/.env.example` — ولا تضع فيها مفتاح
API أبداً؛ المفاتيح تُدخل من الواجهة فقط.

**أدوات GitHub المحلية (اختياري):** الثنائيات لا تُشحن بالمستودع؛
ثبّتها محلياً بمثبّت مثبّت الهاشات:

```bash
python3 tools/install_github_tools.py
```

## بنية المشروع / Layout

| المجلد | شنو فيه |
|---|---|
| `frontend/` | واجهة المتصفح (هاتف + حاسوب، PWA) |
| `backend/` | الخادم Python stdlib + وحدات الوكلاء/المهارات/الأمان |
| `docs/` | التوثيق والتقارير (معمارية، أمان، مقارنة Hermes…) |
| `tools/` | مثبّت أدوات GitHub وبياناتها الوصفية ورخصها (بلا ثنائيات) |
| `training/` | تدريب الموجّه الصغير وسكربتات Colab |

## الأمان والخصوصية / Security & privacy

- لا مفاتيح ولا بيانات مستخدمين ولا قواعد بيانات داخل هذا المستودع —
  `data/` و`.env` والأسرار مستثناة بـ`.gitignore`/`.dockerignore`،
  والحزمة مفحوصة قبل النشر.
- كل إجراء حساس أو إرسال خارجي يحتاج موافقتك الظاهرة؛ لا جمع خفي
  ولا إرسال صامت.
- الترخيص: Sable Agent © 2026 Rahaf (Redz). All Rights Reserved.
  أي مكوّنات أصلية مفتوحة المصدر تبقى برخصها وإشعارات حقوقها كما هي.

---

## ملاحظات تقنية وسجل الدفعات / Technical notes & batch log

# Sable Agent — Browser Site

Sable Agent © 2026 Redz. All Rights Reserved.

Deploy on Railway from this folder (Dockerfile). Environment: `SABLE_REQUIRE_AUTH=1` is set in the image; Railway provides `PORT` and HTTPS. No API keys are planted — each user enters their own key in their isolated session. Local Ollama/Colab engines are not inside the cloud image; cloud chat uses the user's API key, with local rules fallback.

Sable Next tools (ast-grep, Repomix, OpenSpec, Schemathesis) are integrated in the backend as approval-gated agent skills (max 3 per role/task) via the local router `~/workspace/tools/sable-next/bin/sable-next-tools.py`. That router is a local-machine tool and is not inside the cloud image: on Railway the tools report `installed=false` and runs fail closed. No user data or keys are shipped in this package (`data/` is git/docker-ignored).

## Hardening batch (2026-12-14)

- SSRF guard on every outbound path (providers/Colab, connectors webhook,
  MCP HTTP, web fetch): private/loopback/link-local/metadata targets are
  refused in cloud mode (`SABLE_REQUIRE_AUTH=1`); redirects are re-checked
  and credential headers are stripped cross-host. The server-configured
  Ollama address is the only private exception. Local single-user mode may
  still use the user's own loopback endpoints (LM Studio/mocks).
- Rate limits cannot be bypassed by rotating `X-Sable-User` (anonymous
  bucket per IP; stricter 30/min auth bucket). Concurrency cap, 60s socket
  timeout, chunked bodies refused, oversized bodies get a delivered 413.
- Guest mode cannot run the 9-agent pipeline/team, runtime tasks,
  intelligence exec tools, subagent worktrees, settings, or webhooks.
  Webhooks fail closed with an empty allowlist; webhook senders can never
  carry `approved=true`. Chat file writes need visible approval (or
  acceptEdits/auto mode); the UI confirms and resends.
- Circuit breaker: connection failures open instantly, HTTP failures after
  3, cooldown doubles 30s→300s, half-open probe resets.
- Context compression dedupes lines before head/tail folding; long model
  replies are no longer truncated at 2000 chars by secret redaction.
- Runtime terminal tasks run in the per-user workspace (was shared root);
  task/schedule payloads are secret-stripped before storage; MCP env is
  encrypted at rest; Android device re-registration cannot steal pairing;
  intelligence runner no longer inherits server env secrets.
- Subprocess output is capped via temp files with CPU/file-size rlimits;
  terminal/hooks block `python3 -c`, `find -exec`, `grep -f`.
- Skills find/select use an inverted index (no full-index copy per chat);
  catalog refresh is stale-while-revalidate; static files serve cached
  precompressed gzip with ETag/304.
- Non-loopback bind forces `SABLE_REQUIRE_AUTH=1` unless
  `SABLE_ALLOW_OPEN=1` (trusted private network only).
- Verified locally: full test suite + live `SABLE_REQUIRE_AUTH=1` probe
  (see backend/tests/test_hardening.py). Not pushed/deployed from here.

## Global UI + CSP/CSRF batch (2026-12-14)
Language toggle EN/عربي (RTL<->LTR, persisted, locale header), CSP +
COOP headers, foreign-Origin CSRF guard (403). Verified live in
require-auth mode; 74/74 unit tests. No keys/data shipped.

## Training batch (2026-12-14)

- Tiny agent-router retrained with dim=16384 hashed features + IDF
  (selected by grouped 4-fold CV on train templates: 0.754 vs 0.715):
  held-out accuracy 0.586 -> **0.641** (82/128, 95% CI 0.55-0.72),
  macro-F1 0.584 -> 0.636, vs untrained/majority baseline 0.125.
  Report: `training/results/tiny_router_report.json` (includes
  before/after); reproduce: `python3 training/cli.py tiny --save training/results`.
- Dataset manifest now carries a `dataset_sha256` fingerprint + quality
  stats (length percentiles, Arabic ratio); eval reports Wilson/bootstrap
  95% CIs. PII redaction no longer eats ISO dates as phone numbers.
- Colab SFT script: TRL version-guarded config (`max_length`/
  `max_seq_length`, `assistant_only_loss` when supported), `--resume`
  from checkpoint, dataset SHA-256 fingerprints printed at start.
  Lawful distillation only (open teacher + documented provenance);
  no Claude/Groq/Gemini/GPT outputs as training data.
- Package re-synced from sable-code-full (backend/docs/training +
  frontend assets; the standalone Agent `frontend/index.html` is newer
  than the Code UI and was preserved). Verified: no SQLite/database
  files (a stray empty `backend/None` DB was removed), no real keys
  (only obvious fake keys inside tests), no user data.

## GitHub tools batches 1-3 (2026-12-14 evening)

33 medium/light, key-free tools across every domain (batch 3 adds delta,
fd, lychee offline, pdfcpu, scc, gron, sd, htmlq; CLI-Anything linked as
an approval-gated skill contract only, generator/hub not run; zola is
EUPL-1.2 and d2 MPL-2.0, corrected). Voice call is Arabic/Iraqi only for
now (foreign-language call support cancelled; UI language toggle stays).
Full batch-3 report: `docs/GITHUB-BATCH3-2026-12-14.md`.
(programming, data, security, design, media, web, writing, protection,
diagrams, speech, games, documents, search), auto-linked into the catalog,
chat intents (`/github-tools`) and a UI panel. Every run needs explicit
one-time approval — there is no auto-allow and no keys. Binaries are
local-only and excluded from the cloud image (cloud multi-user exec stays
disabled); install/verify them locally with
`python3 tools/install_github_tools.py` (pinned SHA-256 manifest + licenses
under `tools/github-batch*/`). Female voice is the call default; the
cancelled crab logo is removed everywhere. Full report:
`docs/BATCH-2026-12-14-UNTIL-9PM.md`.

## Batches 4-7 + n8n + integrations + avatar (2026-12-14, until 20:00 Baghdad)
24 more medium GitHub tools (batches 4-7, every domain, hash-pinned,
approval per run, binaries local-only) bring the auto-linked registry to
62/62 present across 31 domains (57 binaries + 5 original adapters:
n8n-workflows, Firecrawl, PostHog, Playwright, Composio). Upstream
servers/content that are AGPL/heavy/hosted or barred by an execution-risk
check were inspected, not vendored or run; Playwright-core 1.57.0 is
installed locally and really screenshots. User avatar sits above the
writing interface (Muse-style) and on the local model. Call stays
Arabic/Iraqi only, girl voice default + boy option, white site, UI as-is.
Full report: `docs/BATCH-2026-12-14-UNTIL-8PM.md`. Not pushed/deployed.
