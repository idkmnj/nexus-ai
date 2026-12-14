# الموصلات / Connectors — Telegram · Discord · Slack · WhatsApp

كل موصل يعمل **بحساب وبوت المستخدم نفسه** وباعتماداته هو. لا توكنات
مضمّنة في المشروع، ولا تُدخل الاعتمادات إلا في إعدادات الباك-إند المحلية
(متغيرات بيئة/ملف خارج Git) — أبداً في الكود أو المحادثة.

Every connector runs on **the user's own account/bot and credentials**.
No tokens are bundled; enter credentials only in the backend's local
config (env vars / file outside Git) — never in code or chat.

## متطلب مشترك: رابط عام HTTPS / Shared requirement: public HTTPS URL

الـwebhooks تحتاج أن تصل المنصة إلى الباك-إند عبر HTTPS عام، مثلاً
`https://your-domain.example/webhooks/telegram`. على شبكة محلية فقط
لن تصل أي webhook. الخيارات: خادم/استضافة للمستخدم، أو نفق HTTPS
(رابطه المؤقت يموت بانقطاع الجلسة فيجب تحديث الـwebhook عندها).
بديل بلا رابط عام: polling حيث تدعمه المنصة (Telegram يدعمه).

Webhooks require the platform to reach your backend over public HTTPS.
LAN-only backends receive nothing. Options: your own server/hosting, or
an HTTPS tunnel (temporary URLs die with the session — re-register the
webhook then). Polling is the no-public-URL alternative where supported
(Telegram supports it).

## Telegram

1. أنشئ بوتاً عبر [@BotFather](https://t.me/BotFather) واحصل على التوكن.
2. ضع التوكن في إعدادات الباك-إند محلياً (مثال اسم متغير: `TELEGRAM_BOT_TOKEN`).
3. اختر وضعاً:
   - **Polling** (الأبسط محلياً): الباك-إند يجلب التحديثات بـ`getUpdates`؛
     لا رابط عام لازم.
   - **Webhook**: `setWebhook` إلى `https://…/webhooks/telegram` مع
     `secret_token`، والباك-إند يتحقق من ترويسة
     `X-Telegram-Bot-Api-Secret-Token` في كل طلب.
4. قيّد من يستطيع مخاطبة البوت (قائمة معرّفات مستخدمين مسموحة) قبل أي تنفيذ.

## Discord

1. أنشئ تطبيقاً وبوتاً في
   [Discord Developer Portal](https://discord.com/developers/applications)،
   واحصل على Bot Token وApplication ID وPublic Key.
2. ضعها في إعدادات الباك-إند محلياً (`DISCORD_BOT_TOKEN` إلخ).
3. للتفاعلات (slash commands): اضبط Interactions Endpoint URL إلى
   `https://…/webhooks/discord`؛ يجب التحقق من توقيع Ed25519
   (`X-Signature-Ed25519` + `X-Signature-Timestamp`) بالمفتاح العام،
   وإلا رفضت Discord الرابط.
4. للرسائل العادية يحتاج البوت اتصال Gateway (WebSocket) وIntent
   ‏`MESSAGE_CONTENT` المفعّل من البوابة — هذا مسار مختلف عن الـwebhook.
5. ادعُ البوت لخادمك بصلاحيات ضيقة (أقل ما يكفي).

## Slack

1. أنشئ تطبيقاً في [api.slack.com/apps](https://api.slack.com/apps)،
   فعّل Event Subscriptions و/أو Slash Commands.
2. احصل على Bot User OAuth Token (`xoxb-…`) وSigning Secret،
   وضعهما في إعدادات الباك-إند محلياً.
3. اضبط Request URL إلى `https://…/webhooks/slack`؛ Slack ترسل
   `url_verification` challenge يجب الرد عليه، وكل طلب يُتحقق من
   توقيعه (`X-Slack-Signature` + `X-Slack-Request-Timestamp`، ورفض
   الطلبات الأقدم من 5 دقائق).
4. بديل بلا رابط عام: Socket Mode بتوكن `xapp-…`.
5. اطلب scopes ضيقة فقط (مثل `chat:write` وقراءة القنوات اللازمة).

## WhatsApp

واتساب لا يعمل ببوت شخصي حر؛ المسار الرسمي هو
[WhatsApp Business Platform / Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api)
عبر Meta:

1. حساب Meta Business + تطبيق + رقم واتساب أعمال مخصص
   (لا يصلح رقمك الشخصي نفسه غالباً).
2. احصل على Access Token وPhone Number ID وWABA ID،
   وضعها في إعدادات الباك-إند محلياً.
3. اضبط Webhook إلى `https://…/webhooks/whatsapp` مع Verify Token
   تختاره أنت؛ Meta تتحقق بـGET challenge ثم ترسل الأحداث POST،
   ويُتحقق من توقيع `X-Hub-Signature-256` بسر التطبيق.
4. حدود صريحة: نافذة 24 ساعة للرد الحر، وبعدها قوالب رسائل معتمدة؛
   التسعير والتحقق من النشاط التجاري بيد Meta. لا أتمتة لحساب شخصي
   عبر مكتبات غير رسمية — تعرّض الرقم للحظر.

## قواعد عامة / General rules

- التحقق من توقيع/سر كل webhook قبل معالجة أي محتوى.
- قائمة سماح للمستخدمين/القنوات؛ الغرباء لا يصلون للوكيل.
- أي تنفيذ حساس قادم من موصل يخضع لنفس بوابة الموافقة الظاهرة.
- جدّد أي توكن ظهر في صورة/محادثة فوراً؛ اعتبره محروقاً.
- الحالة الصادقة: هذه الوثيقة إعداد وتشغيل؛ كل موصل يحتاج حساب
  المستخدم واختباراً حياً قبل ادعاء أنه يعمل.
