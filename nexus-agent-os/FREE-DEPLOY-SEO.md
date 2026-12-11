# النشر المجاني بدون بطاقة + SEO وGoogle Search Console

## الخطة الأساسية: Northflank Sandbox (مجاني، بلا بطاقة حسب صفحة التسعير)
1. سجّل في Northflank بـ GitHub/Google (يد المالك). إن طلب بطاقة عند إنشاء الموارد توقّف وانتقل لبديل أدناه — لا تدخل بطاقة.
2. أنشئ Project ثم Service من GitHub: المستودع `idkmnj/nexus-ai`، فرع `main`.
3. البناء: Dockerfile بمسار `nexus-agent-os/Dockerfile` وسياق بناء `nexus-agent-os`.
4. المنفذ: اترك المنصة تحقن `PORT` (التطبيق يربطه تلقائياً)، وفعّل HTTPS العام للخدمة.
5. متغيرات البيئة (بلا أي سر بالمستودع/المحادثة):
   `NEXUS_ENV=production`، `NEXUS_HOST=0.0.0.0`، `NEXUS_BLOCK_PRIVATE_URLS=1`،
   `NEXUS_ALLOW_REGISTRATION=1`، `NEXUS_MASTER_KEY` (عشوائي طويل، لا تغيّره بعد الإطلاق)،
   `DATABASE_URL` (رابط Neon المجمّع Pooled من لوحة Neon مباشرة)،
   `SITE_URL=https://<رابط-الخدمة-العام>` (بلا شرطة أخيرة).
6. Health check على `/healthz`. أعد النشر بعد ضبط `SITE_URL` حتى تظهر canonical/OG وSitemap بالرابط الصحيح.

## Keep-Alive / Auto-Restart
- داخل الحاوية: `run.py --web` يعمل تحت watchdog يعيد تشغيل الخادم عند الانهيار/التعليق (فحص `/healthz`) بتراجع تدريجي.
- Docker `HEALTHCHECK` على `/healthz` كل 30 ثانية؛ فعّل Restart policy/Always-on بخدمة المنصة إن توفرت بالمجاني.
- البيانات الدائمة في Neon Postgres (`DATABASE_URL`) فإعادة التشغيل/النشر لا تمسح الحسابات والذاكرة (مزامنة مشفّرة كل ~15 ثانية).
- حدّ بصدق: المجاني قد ينام/يُقيّد بالحصص؛ الخلفية وتيليجرام تعمل والحاوية مستيقظة فقط، ولا يُقدَّم على أنه 24/7 مضمون. لا تستخدم ping خارجياً لمخالفة شروط المنصة.

## بدائل بلا بطاقة (تتحقق لحظة التسجيل، الشروط تتغير)
- Render Free: مهيأ (`render.yaml`) لكنه طلب بطاقة تحقق عند إنشاء الخدمة بحساب المالك، وينام بعد خمول.
- Railway Free/Trial، Zeabur، Back4App: حصص صغيرة/نوم؛ نفس Dockerfile والمتغيرات أعلاه.
- Hugging Face Docker Spaces: صار مدفوعاً بحساب المالك. Google Cloud Run: يحتاج فوترة/بطاقة.
- أي بديل: نفس المتغيرات + `DATABASE_URL` Neon + `SITE_URL`، فلا تضيع البيانات عند الانتقال.

## SEO المدمج
- `/robots.txt`: يسمح بالصفحة الرئيسية فقط ويحظر `/api/` و`/v1/` و`/assets/` وفحوص الصحة، ويشير للـSitemap عند ضبط `SITE_URL`.
- `/sitemap.xml`: الصفحة العامة `/` فقط — لا حسابات ولا جلسات ولا توكنات ولا بيانات مستخدم.
- الصفحة الرئيسية: title/description عربية، canonical وOpen Graph/Twitter من `SITE_URL`.
- كل ردود JSON الخاصة تحمل `X-Robots-Tag: noindex, nofollow` و`Cache-Control: no-store`.

## Google Search Console (بعد ما يصير الرابط العام شغالاً)
1. افتح Search Console وأضف Property من نوع URL-prefix برابط `SITE_URL` بالضبط.
2. التحقق: اختر HTML tag وانسخ قيمة `content` فقط وأعطها للمطوّر لإضافتها كـmeta، أو تحقق بـDNS إن عندك دومين خاص (الأفضل للدومين).
3. بعد التحقق: Sitemaps ← أضف `sitemap.xml` ← Submit.
4. URL Inspection على الرابط الرئيسي ← Test live URL ← Request indexing.
5. راقب Coverage/Pages: المطلوب فهرسة `/` فقط؛ ظهور `/api/` أو `/v1/` يعني خطأ يجب إصلاحه فوراً.
6. الفهرسة ليست فورية ولا مضمونة الترتيب؛ حدّث `SITE_URL` عند أي تغيير دومين وأعد إرسال الـSitemap.

## الحفاظ على المزايا والأمان
لم يتغير أي منطق: عزل المستخدمين، مسارا API/محلي، سؤال استرجاع محادثة API، الشخصية/المزاج/الستيكرات، المقاطع الخارجية بقرار النظام، الخلفية/تيليجرام، الربط بالتوكن+ID مع استثناء TikTok/Instagram، وحاجز «راجع شخص خبير رجاءً» — كلها كما هي وتغطيها الاختبارات.
