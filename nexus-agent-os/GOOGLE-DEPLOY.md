# NEXUS Agent OS on Google Cloud — deployment package ☁️

## الاختيار: Cloud Run (لا Firebase Hosting وحده)
التطبيق خادم بايثون حي (جلسات، خلفية/Cron، بوابة API، ويب هوك) —
Firebase Hosting وحده يستضيف ملفات ثابتة فقط، فيصلح كواجهة نطاق
أمام Cloud Run (انظر `firebase.json`) لا بديلاً عنه.

## الحالة الآن (بصدق)
الحزمة جاهزة ومختبَرة محلياً (151/151)، لكن **النشر الفعلي لم يحدث
بعد**: بيئة البناء الحالية بلا `gcloud`/`firebase` وبلا حساب Google
مُصادق. النشر يحتاج يد المالك مرة واحدة (حساب + مشروع بفوترة).

## خطوات المالك (مرة واحدة)
```bash
# 1) ثبّت gcloud وسجّل دخولك بحسابك
gcloud auth login
gcloud projects create nexus-agent-XXXX   # أو مشروع موجود بفوترة مفعّلة

# 2) انشر (ينشئ Secret Manager + حاويتَي تخزين + خدمة Cloud Run)
cd nexus-agent-os
export PROJECT_ID=nexus-agent-XXXX REGION=me-central1
./deploy/cloud-run/deploy.sh
# يطبع رابط https://nexus-agent-....run.app

# 3) تحقق
curl -s https://<الرابط>/healthz        # {"status":"ok",...}
```
بديل يدوي مكافئ: `cloudbuild.yaml` في الجذر لبناء الصورة عبر
Cloud Build، أو `deploy/cloud-run/service.yaml` (Knative) مع استبدال
`PROJECT_ID/REGION/BUCKETS`.

## كيف تُحفظ البيانات والأسرار على Google
- **المفتاح الرئيسي**: Secret Manager (`nexus-master-key`) يُحقن
  متغير بيئة وقت التشغيل فقط — لا داخل الصورة ولا المستودع.
  ⚠️ انسخه احتياطياً منفصلاً؛ فقدانه = مفاتيح المستخدمين لا تُفك.
- **بيانات المستخدمين**: حاويتا Cloud Storage تُركَّبان على
  `/app/users` و`/app/profiles` فتبقى بعد كل نشر/إعادة تشغيل
  (قرص Cloud Run نفسه مؤقت ويُمسح). عزل كل مستخدم بمجلده كما هو.
- **نسخة واحدة دائمة** (`min=max=1` + CPU بلا خنق): الخلفية/Cron/
  تيليجرام وحدود المعدل بالذاكرة وحالة الملفات تفترض كاتباً واحداً.
  هذا يعني كلفة نسخة تعمل دائماً (ليست صفراً عند الخمول).

## حدود صادقة على Cloud Run
- **GCS FUSE ليس قرصاً محلياً**: قفل SQLite/الكتابة المتزامنة أضعف؛
  مع نسخة واحدة يعمل، لكن للتوسع الحقيقي الخطوة التالية نقل الحالة
  إلى Cloud SQL/Firestore (تعديل كود، غير منجز بعد).
- **bubblewrap**: قد لا يعمل داخل بيئة Cloud Run (user namespaces)؛
  عندها طرفية وضع المتصفح ترجع لعزل أضعف (بيئة منظفة + حظر أنماط).
  اختبره بعد النشر؛ إن فشل، فكّر بتعطيل الطرفية للمستأجرين أو
  الانتقال لـCompute Engine/GKE حيث السجن كامل.
- **المحلي فقط (Ollama)**: لا يعمل على خادم Google للمستخدم؛ يبقى
  عبر جهازه/مرافقه. مسار API فقط هو الأساسي سحابياً.
- حدود المعدل بالذاكرة تتصفر بإعادة التشغيل.

## Firebase Hosting كواجهة (اختياري)
`firebase.json` يحوّل كل الطلبات لخدمة Cloud Run نفسها (نطاق
`*.web.app` أو نطاقك الخاص بشهادة تلقائية):
```bash
npm i -g firebase-tools && firebase login
# عدّل .firebaserc بمشروعك ومنطقة الخدمة في firebase.json
firebase deploy --only hosting
```

## فحص ما بعد النشر ✔️
- [ ] `curl /healthz` ناجح وHTTPS يعمل
- [ ] إنشاء حسابين: لا يرى أحدهما بيانات/مفاتيح/ستيكرات الآخر
- [ ] مسارا API/محلي، سؤال الاسترجاع نعم/لا، مزاج/ستيكرات/مقاطع
- [ ] مهمة خلفية تصل تيليجرام، وربط Token+ID (TikTok/Instagram مرفوض)
- [ ] إعادة نشر نسخة جديدة: الحسابات والبيانات باقية (الحاويتان)
- [ ] المفتاح الرئيسي منسوخ احتياطياً بمكان منفصل
