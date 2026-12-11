# الجسر والمصنع والمتصفح الآمن

## المسارات (جلسة المستخدم)
- `POST /api/miracle` — خط المصنع/المعجزة (مخطط/تنفيذ/فحص/ترقية) بمهارات مختارة وقواعد متعلمة وذاكرة أخطاء صاحب الحساب فقط. إصلاح LLM بمفتاح المستخدم الخاص فقط، بلا مفتاح مشغّل.
- `GET /api/miracle/metrics` — عدّادات وزمن استجابة بلا نصوص/مفاتيح.
- `POST /api/browser/fetch {url, mode?}` — جلب آمن SSRF (عناوين عامة فقط، ربط IP، منافذ 80/443، بلا بيانات اعتماد، إعادة توجيه يعاد التحقق منها، TikTok/Instagram مستبعدة). `render` يحتاج Chromium عبر Playwright وإلا يرد `render_unavailable` بصراحة.
- `POST /api/python/run {code}` — سجن bubblewrap إلزامي؛ غيابه = رفض 503، لا تنفيذ خام.
- `POST /api/tools/call {tool,args,approval_id?}` — أدوات مساحة عمل معزولة لكل مستخدم، بلا shell خام. الكتابة/الحذف/بايثون تحتاج موافقة مرة واحدة مرتبطة بالمستخدم والأداة والوسائط (409 ثم إعادة إرسال).
- `POST /api/skills/seed` + `GET /api/skills/seed` — 18 مهارة أصلية، إدخال idempotent لكل مستخدم.
- `POST /api/skills/select {prompt}` — اختيار المهارات المناسبة.
- `GET /api/errors/memory` + `POST /api/errors/memory/clear` — ذاكرة أخطاء صاحب الحساب.

## الجسر الخاص (BRIDGE_API_KEY من البيئة فقط، ≥32)
`GET status|doc|metrics` و`POST ask|chat|factory|miracle|browser|python|test`
تحت `/api/private/bridge/`. بلا مفتاح قوي = 503 دائماً، لا ينفتح أبداً.
لا ذاكرة/مهارات أي حساب؛ مهارات بذرة مختارة فقط.

## بوت تيليجرام
`TELEGRAM_BRIDGE_ENABLED=1` + `TELEGRAM_BOT_TOKEN` + `TELEGRAM_OWNER_IDS`
من بيئة الخادم فقط. مالكون مسموحون في محادثات خاصة فقط؛ غيرهم يُتجاهل بصمت.
الأوامر: `/ask /factory /status /browser /python /test /help`.

## MCP
`MCP_ALLOWLIST` (مضيفات دقيقة أو `*.suffix`) + `MCP_AUTH_TOKEN` اختياري من
البيئة. تحقق SSRF كامل وربط IP وبلا إعادة توجيه؛ TikTok/Instagram مستبعدة
حتى لو أُدرجت.

## Playwright/Chromium
`playwright-core` مثبّت. تنزيل Chromium فشل في هذه البيئة والكروم النظامي
محجوب بسياسة المضيف، لذا render غير متاح هنا بصراحة وfetch يعمل.
على خادم آخر: `npx playwright-core install chromium` أو ضبط `CHROMIUM_PATH`.

## التحقق
`npm run verify` — JSON كامل (15 فحصاً). `npm run test:factory` و
`python3 -m unittest tests.test_factory_browser_tools`.

## Media, health, PM2, proof

- `POST /api/media/generate` (session): policy check → SSRF-safe
  binary fetch (public-only pinned IP, image content-types, magic
  sniff) → saved in caller's `workspace/media`; `GET /api/media`
  and `GET /api/media/:id` own-user only. Provider template env
  `MEDIA_IMAGE_URL_TEMPLATE` ({prompt}) or free Pollinations.
  Python: `/api/media/generate`, `/api/media/storyboard` aliases;
  provider-returned image URLs fetched through the same SSRF path.
- `GET /api/health/snapshot` (session), `GET /readyz` (public,
  no secrets), `npm run readiness` JSON report.
- `ecosystem.config.cjs`: PM2 apps `nexus-agent-os` (Python) and
  `nexus-engine-node` (Node); production via `--env production`.
  Verified locally: PM2 online, `/healthz` + `/readyz` ok.
- `npm run proof` live HTTP proof (14 checks), `npm run verify`
  (15 checks), `npm run test:full` exact JSON counts,
  `node scripts/first-factory-job.mjs` first factory job JSON.
