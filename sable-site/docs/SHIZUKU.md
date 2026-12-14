# Shizuku والتطبيق المرافق / Shizuku & the Android Companion

## الفكرة بصدق / The honest idea

الويب لا يتحكم بالهاتف مباشرة، ولا يستطيع. المسار الوحيد هنا:

```
Backend ──أمر معلق──► (الهاتف يجلب polling) ──► عرض النص على المستخدم
        ◄──نتيجة────  تنفيذ عبر Shizuku فقط بعد موافقة صريحة + سجل على الجهاز
```

Shizuku تطبيق مرافق مستقل يشغّل عملية بصلاحية shell (uid 2000،
كصلاحيات ADB) أو root (uid 0) إن شغّله المستخدم بـroot، ويمنح
التطبيقات المصرّح لها الوصول عبر API رسمية. بدون Shizuku مثبّتاً
ومشغّلاً ومصرّحاً، لا تنفيذ على الهاتف إطلاقاً.

The web never controls the phone directly. The phone polls the backend,
shows each command to the user, and runs it through Shizuku only after
explicit approval, logging every decision on-device. Without Shizuku
installed, running, and authorized, nothing executes on the phone.

## الإعداد على الهاتف / Phone setup

1. ثبّت Shizuku من موقعه الرسمي: https://shizuku.rikka.app/download/
2. شغّل خادمه بإحدى الطرق الرسمية:
   - **Wireless ADB** (أندرويد 11+): من داخل تطبيق Shizuku عبر
     «تصحيح لاسلكي» في خيارات المطور — بلا كمبيوتر.
   - **ADB من كمبيوتر**: أمر التشغيل الذي يعرضه تطبيق Shizuku.
   - **Root**: إن كان الجهاز مروّتاً أصلاً.
   غالباً يجب إعادة تشغيل خادم Shizuku بعد كل إعادة إقلاع للهاتف
   (ما لم يكن root/إعدادات خاصة).
3. ثبّت Sable Companion (انظر البناء أدناه)، افتحه، واضغط
   «طلب صلاحية Shizuku» — تظهر نافذة Shizuku الرسمية للموافقة.
   لا تُطلب الصلاحية تلقائياً أبداً.
4. أدخل رابط الباك-إند وتوكن الربط (إن فعّله الباك-إند)، احفظ،
   ثم «بدء جلب الأوامر المعلقة».

## حالات الاتصال في التطبيق / Connection states

| الحالة | المعنى | فعل المستخدم |
|---|---|---|
| `NOT_INSTALLED` | تطبيق Shizuku غير موجود | تثبيته من الموقع الرسمي |
| `NOT_RUNNING` | مثبّت والخادم متوقف | تشغيل الخادم (Wireless ADB/ADB/root) |
| `NOT_AUTHORIZED` | الخادم يعمل ولم تُمنح الصلاحية | زر طلب الصلاحية ثم موافقة Shizuku |
| `READY` | جاهز (يعرض uid: ‏2000 shell أو 0 root) | لا شيء؛ الأوامر تنتظر موافقتك |

## عقد الباك-إند / Backend contract

الهاتف يبدأ الاتصال دائماً (polling كل 15 ثانية أثناء فتح الشاشة،
أو جلب يدوي). الترويسات: `Authorization: Bearer <pairing token>`
عند ضبط توكن، و`X-Device-Id: <uuid>`.

```http
GET /api/android/pending?device_id=<uuid>
→ 200 {"commands":[
    {"id":"…","command":"getprop ro.product.model","reason":"…",
     "created_at":"2026-…Z","expires_at":"2026-…Z"}]}
   (يُقبل أيضاً مصفوفة JSON مباشرة بنفس العناصر)

POST /api/android/result
← {"id":"…","device_id":"<uuid>","status":"executed|failed|rejected|expired",
   "exit_code":0,"output":"…","finished_at":"2026-…Z"}

POST /api/android/register        (اختياري؛ 404 مقبول)
← {"device_id":"…","manufacturer":"…","model":"…","android_version":"…",
   "api_level":34,"abi":"arm64-v8a","battery_pct":80,
   "app_version":"1.0.0","shizuku_ready":true}
```

على الباك-إند: التحقق من التوكن، ربط الأوامر بجهازها، انتهاء صلاحية
الأوامر القديمة، وعدم اعتبار الأمر منفّذاً إلا بوصول نتيجته.
**الحالة الصادقة**: العميل (الأندرويد) منفّذ لهذا العقد؛ تنفيذ
الباك-إند له والتحقق الحي من الطرفين خطوة لازمة قبل ادعاء الربط الكامل.

## الأمان في التطبيق / In-app safety

- كل أمر يُعرض حرفياً (مع سببه وتحذيرات مخاطر آلية مثل `rm` الواسع،
  `reboot`، حذف التطبيقات، `curl | sh`) قبل أي تنفيذ؛ الرفض متاح دائماً
  ويُبلَّغ للباك-إند.
- لا موافقة تلقائية ولا «وضع بلا قيود».
- سجل على الجهاز لكل قرار (منفّذ/فشل/مرفوض) مع الوقت وكود الخروج
  ومعاينة المخرجات، قابل للمسح من التطبيق.
- معلومات الجهاز آمنة فقط: موديل/إصدار/بطارية. لا IMEI/سيريال/موقع/جهات اتصال.
- توكن الربط مشفّر بـAndroidKeyStore، وHTTP الصريح للـloopback فقط؛
  أي باك-إند بعيد يجب أن يكون HTTPS.
- مهلة تنفيذ 60 ثانية ثم قتل العملية، وسقف مخرجات 64KB.

## البناء / Build

المتطلبات: JDK 17 + Android SDK 34 + Gradle 8.7 (أو Android Studio).
لا Java/Gradle في بيئة التطوير الحالية، فلم يُبنَ APK هنا ولم يُختبر
على جهاز — أول بناء وتشغيل حقيقيان خطوة تحقق مطلوبة.

```bash
cd android
gradle wrapper --gradle-version 8.7     # مرة واحدة لتوليد gradlew
echo "sdk.dir=$HOME/Android/Sdk" > local.properties
./gradlew :app:assembleDebug            # app/build/outputs/apk/debug/app-debug.apk
./gradlew :app:installDebug             # على جهاز موصول ومفعّل تصحيحه
```

- الحزمة: `com.sable.agent.companion`، minSdk 26، targetSdk 34.
- اعتماديات Shizuku الرسمية: `dev.rikka.shizuku:api:13.1.5` و`:provider:13.1.5`.
- التنفيذ عبر Shizuku UserService ‏(`ShellUserService` + AIDL ‏`IShellService`)
  وهو المسار المدعوم رسمياً، لا APIs مخفية.
- Release يحتاج keystore المستخدم؛ لا تنشر APK موقّعاً بمفتاح debug،
  وتوقّع تحذير تثبيت جانبي (sideload) على أندرويد — طبيعي خارج المتجر.
