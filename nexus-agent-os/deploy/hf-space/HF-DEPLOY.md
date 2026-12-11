# نشر NEXUS Agent على Hugging Face Spaces 🚀

حزمة Docker Space جاهزة — بلا بطاقة دفع للبدء (الخطة المجانية
CPU). النشر بيد المالك بعد تسجيل دخوله بحسابه.

## 1) أنشئ الـ Space
1. ادخل https://huggingface.co/new-space بحسابك.
2. الاسم: `nexus-agent` — SDK: **Docker** — القالب: Blank.
3. الخصوصية: Public للنشر العام (أو Private للتجربة أولاً).
4. العتاد: CPU basic المجاني يكفي للبدء.

## 2) ارفع الحزمة
المجلد الجاهز: `~/workspace/nexus-agent-hf-space/`
(يُبنى بـ `deploy/hf-space/package.sh` — بلا أسرار وبلا بيانات مستخدمين).

بالويب: Space ← Files ← Add file ← Upload files ← ارفع كل محتويات
المجلد (بما فيها `Dockerfile` و`README.md` و`entrypoint.sh` بالجذر).

أو بـ git:
```bash
git clone https://huggingface.co/spaces/<حسابك>/nexus-agent
cp -a ~/workspace/nexus-agent-hf-space/. nexus-agent/
cd nexus-agent && git add -A && git commit -m "NEXUS Agent" && git push
```
الرابط بعد البناء: `https://<حسابك>-nexus-agent.hf.space`

## 3) الأسرار والمتغيرات (Space ← Settings ← Variables and secrets)
| الاسم | النوع | القيمة |
|---|---|---|
| `NEXUS_MASTER_KEY` | **Secret** | مفتاح تشفير مفاتيح المستخدمين. ولّده: `python3 -c "import secrets,base64;print(base64.b64encode(secrets.token_bytes(32)).decode())"` واحفظ نسخة عندك — فقدانه = مفاتيح المستخدمين المحفوظة لا تُفك |
| `NEXUS_ALLOW_REGISTRATION` | Variable | `1` تسجيل مفتوح / `0` مغلق |
| `NEXUS_BLOCK_PRIVATE_URLS` | Variable | `1` (افتراضي بالحاوية) حماية SSRF |
| `TELEGRAM_BOT_TOKEN` | Secret (اختياري) | بوت المشغّل فقط؛ كل مستخدم يربط بوتَه من اللوحة |

بدون `NEXUS_MASTER_KEY` يولّد الـ entrypoint مفتاحاً داخل مجلد
البيانات ويحذّر بالسجلات — يعمل، لكن ضبطه كـ Secret هو الصحيح.

## 4) التخزين الدائم — حدود صادقة ⚠️
- قرص الـ Space **مؤقت افتراضياً**: إعادة البناء/التشغيل تمسح
  الحسابات والذاكرة والمفاتيح والصور.
- **Persistent Storage** إضافة مدفوعة من إعدادات الـ Space تُركّب
  على `/data` — الـ entrypoint يكتشفها تلقائياً ويربط
  `users/` و`profiles/` بها. بدونها تظهر رسالة
  `WARNING: EPHEMERAL storage` بسجلات الـ Space.
- الخطة المجانية تنام عند الخمول وتستيقظ عند أول زيارة (بطء أول
  فتح)؛ المهام الخلفية/تيليجرام تعمل ما دامت الحاوية حية فقط.
- «محلي فقط» (Ollama) يبقى على جهاز المستخدم عبر المرافق، لا على
  خادم HF. النماذج المجانية الجاهزة ومفاتيح المستخدمين تعمل فوراً.
- bubblewrap (سجن الطرفية) قد يُحظر بقيود namespaces بالحاوية —
  عندها تضعف عزلة الطرفية؛ اختبرها بعد أول نشر.

## 5) فحص بعد النشر
```bash
curl -s https://<حسابك>-nexus-agent.hf.space/healthz   # {"ok": true...}
```
ثم افتح الرابط: سجّل حساباً ← 🧠 المزوّد والنماذج ←
«🆓 ابدأ مجاناً الآن» ← نفّذ مهمة. راقب Space ← Logs لأي تحذير
تخزين/مفتاح رئيسي.
