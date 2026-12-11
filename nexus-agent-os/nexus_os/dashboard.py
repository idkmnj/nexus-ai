"""Web dashboard (stdlib http.server): chat, LLM provider settings with
live connection status, tool log, memory editor, skills, cron.

Provider changes persist permanently to `.env` (the same file the owner
can edit by hand) and hot-swap the agent's brains without a restart.
API keys are write-only here: the page only ever learns `has_key`.
Binds localhost by default; set dashboard.token_env for a bearer token.
"""
import hmac
import json
import os
import threading
from pathlib import Path
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import provider_settings as ps
from . import api_gateway as gw
from . import safety_mode as sm
from . import images as img
from . import capabilities as cap
from . import video as vid
from . import social as soc
from . import mood_clips as mc
from . import watchdog as wd
from . import seo
from . import app_engine as legendary

PROJECT_ROOT = Path(__file__).resolve().parent.parent
IDENTITY_IMAGE = PROJECT_ROOT / "assets" / "identity.jpg"
CHAT_PAGE = PROJECT_ROOT / "chat.html"

PAGE = r"""<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NEXUS Agent OS — وكيل ذكاء اصطناعي ذاتي بذاكرة ومهارات</title><!--SEO_META-->
<style>
*{box-sizing:border-box}
html,body{height:100%}
body{font-family:system-ui;background:#04070f;color:#eef;margin:0;padding:0;
background-image:radial-gradient(900px 500px at 85% -10%,#0e3a5233,transparent),
radial-gradient(700px 500px at 0% 110%,#0b2a3d33,transparent)}
.layout{display:grid;grid-template-columns:290px minmax(0,1fr) 350px;
grid-template-rows:auto minmax(0,1fr);gap:0;
align-items:stretch;max-width:none;margin:0;height:100vh;height:100dvh}
/* Cat identity bridge: one top band spanning every column, visually
   linking the right sidebar to the left inspector. */
.bridge{grid-column:1/-1;position:relative;height:132px;overflow:hidden;flex:none;
display:flex;align-items:center;justify-content:center;
background:radial-gradient(620px 220px at 50% 0%,#0e4a6655,transparent),
linear-gradient(90deg,#070e1a,#0b1322 50%,#070e1a);
border-bottom:1px solid #1e4a63}
.bridge::before,.bridge::after{content:"";position:absolute;top:50%;height:2px;
width:40%;z-index:1}
.bridge::before{inset-inline-start:0;
background:linear-gradient(90deg,transparent,#19c8f5)}
.bridge::after{inset-inline-end:0;
background:linear-gradient(90deg,#22d3ee,transparent)}
.bridge-img{position:relative;z-index:2;height:100%;width:min(470px,58vw);
object-fit:cover;object-position:center 30%;display:block;
-webkit-mask-image:linear-gradient(90deg,transparent,#000 18%,#000 82%,transparent);
mask-image:linear-gradient(90deg,transparent,#000 18%,#000 82%,transparent)}
.bridge-label{position:absolute;top:50%;transform:translateY(-50%);z-index:3;
background:rgba(10,20,40,.82);border:1px solid #1e4a63;border-radius:999px;
padding:7px 13px;color:#d7e3f5;font-size:.88em;white-space:nowrap;
box-shadow:0 4px 18px #0007}
.bridge-label.right{inset-inline-start:18px}
.bridge-label.left{inset-inline-end:18px}
.bridge-title{position:absolute;bottom:10px;inset-inline:0;z-index:3;
text-align:center;font-weight:700;font-size:1.05em;color:#fff;
text-shadow:0 2px 10px #000,0 0 18px #19c8f588;pointer-events:none}
.col{display:flex;flex-direction:column;gap:12px;min-width:0;overflow-y:auto;
padding:14px;scrollbar-width:thin}
.col.sidebar{background:#070e1a;border-inline-end:1px solid #1b2942}
.col.inspector{background:#070e1a;border-inline-start:1px solid #1b2942}
.col.workspace{background:transparent}
.card{background:#0b1322;border:1px solid #1b2942;border-radius:14px;padding:16px;margin:0;flex:none}
.card h2{margin-top:0;font-size:1.08em}
.topbar{display:flex;align-items:center;gap:12px;background:#0b1322;
border:1px solid #1b2942;border-radius:14px;padding:10px 14px;flex:none}
.topbar img{width:46px;height:46px;border-radius:50%;object-fit:cover;
border:2px solid #19c8f5;background:#f4f4f4}
.topbar div{flex:1;min-width:0}.topbar b{display:block;font-size:1.05em}
.topbar span{color:#8fa3c0;font-size:.85em}
.chatcard{border-color:#1e4a63;box-shadow:0 8px 30px #0006}
#task{font-size:1.02em;border-radius:12px;padding:12px;resize:vertical}
#out{background:#081020;border:1px solid #1b2942;border-radius:12px;
padding:12px;min-height:90px;max-height:46vh;overflow-y:auto}
#tree,#log{background:#081020;border:1px solid #1b2942;border-radius:12px;
padding:12px;max-height:32vh;overflow-y:auto}
textarea,input,select{width:100%;background:#0d1628;color:#eef;border:1px solid #24365a;
border-radius:8px;padding:8px;margin:4px 0 10px}
button{background:#19c8f5;color:#03222e;font-weight:700;border:0;border-radius:8px;padding:8px 14px;cursor:pointer;margin:2px}
button:hover{filter:brightness(1.12)}
button.secondary{background:#16233a;color:#d7e3f5}
button.nav{display:block;width:100%;text-align:right;background:transparent;
border:1px solid transparent;color:#d7e3f5;margin:2px 0;padding:9px 10px}
button.nav:hover{background:#12203a;border-color:#1b2942}
label{font-size:.9em;color:#8fa3c0}pre{white-space:pre-wrap;word-break:break-word}
#providerStatus{font-size:1.05em;margin:10px 0}.ok{color:#3ddc84}.bad{color:#ff6b6b}
.row{display:flex;gap:10px}.row>div{flex:1;min-width:0}
.identity{position:relative;border-radius:14px;overflow:hidden;border:1px solid #1b2942;
background:#f4f4f4;min-height:230px;flex:none}
.identity img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
.identity .caption{position:absolute;inset-inline:0;bottom:0;padding:26px 14px 12px;
background:linear-gradient(transparent,rgba(5,10,24,.88));color:#fff}
.identity .caption h1{margin:0;font-size:1.35em}
.identity .caption p{margin:2px 0 0;color:#c9d8ff;font-size:.9em}
.counters{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.counter{background:#0d1628;border:1px solid #1b2942;border-radius:10px;padding:10px;text-align:center}
.counter b{display:block;font-size:1.35em;color:#fff}
.counter span{color:#8fa3c0;font-size:.82em}
/* Three columns stay side by side at every width (owner reference):
   right sidebar, center workspace, left inspector — never stacked,
   so the left panel is always visible on a phone too. */
@media(max-width:1180px){.layout{grid-template-columns:23% minmax(0,1fr) 23%}
.bridge{height:112px}
.col{padding:10px}.card{padding:12px}}
@media(max-width:760px){.layout{grid-template-columns:24% minmax(0,1fr) 24%;
height:100vh;height:100dvh}
.bridge{height:76px}
.bridge-img{width:64%}
.bridge-label{font-size:.55em;padding:3px 6px}
.bridge-label.right{inset-inline-start:4px}
.bridge-label.left{inset-inline-end:4px}
.bridge-title{font-size:.72em;bottom:4px}
.col{overflow-y:auto;overflow-x:hidden;padding:6px;gap:8px;font-size:11px}
.col *{min-width:0}
.card{padding:8px;border-radius:10px}
.card h2{font-size:.98em}
.identity{min-height:88px}
.identity .caption{padding:16px 8px 7px}
.identity .caption h1{font-size:.95em}
.identity .caption p{font-size:.72em}
.topbar{padding:6px 8px;gap:6px}
.topbar img{width:30px;height:30px}
.topbar span{display:none}
.counters{grid-template-columns:1fr}
.counter{padding:6px}.counter b{font-size:1.05em}
button{padding:5px 7px;font-size:.92em}
button.nav{padding:6px 4px}
textarea,input,select{padding:5px;margin:3px 0 7px}
.row{flex-direction:column;gap:4px}
#out{min-height:60px}}

.new-session{display:block;width:100%;background:#19c8f5;color:#03222e;font-weight:800;border-radius:10px;padding:12px;margin:0 0 10px;font-size:1.02em}
.session-search{margin:0 0 10px;border-radius:10px;background:#0d1628}
.device-pill{background:#19c8f5;color:#03222e;border-radius:999px;padding:8px 16px;font-weight:800}
.opt-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:6px 0 14px}
.opt-group{color:#8fa3c0;font-size:.85em;margin:14px 0 6px}
.opt-tile{display:block;width:100%;text-align:right;background:#0d1628;border:1px solid #1b2942;border-radius:12px;padding:14px;margin:0;color:#e8eef8;font-weight:400}
.opt-tile:hover{border-color:#19c8f5;background:#101d33}
.opt-tile b{display:block;color:#35d3f5;font-size:1.02em;margin-bottom:5px}
.opt-tile span{color:#8fa3c0;font-size:.85em;line-height:1.5}
.composer{display:flex;gap:8px;align-items:flex-end}
.composer textarea{flex:1;margin:0;border-radius:14px;background:#0d1628}
.composer button{flex:none;border-radius:10px;padding:11px 18px}
.card h2{color:#e8eef8}
button.nav.active{background:#12203a;border-color:#19c8f5;color:#fff}
@media(max-width:760px){.opt-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
.opt-tile{padding:8px}.opt-tile b{font-size:.92em}
.opt-tile span{font-size:.78em}
.new-session{padding:8px 4px;font-size:.95em}
.device-pill{padding:6px 8px}
.composer{gap:4px}.composer button{padding:8px 10px}}
</style>
<div class="layout">
<header class="bridge" aria-label="هوية NEXUS — حلقة وصل بين اللوحة اليمنى واليسرى">
<span class="bridge-label right">🧭 التنقل والحساب</span>
<img class="bridge-img" src="/assets/identity.jpg" alt="فتاة NEXUS مع القطتين">
<span class="bridge-label left">🧬 الذاكرة والمفتش</span>
<div class="bridge-title">🌌 NEXUS Agent OS</div>
</header>
<aside class="col sidebar">
<div class="identity">
<img src="/assets/identity.jpg" alt="هوية NEXUS">
<div class="caption"><h1>🌌 NEXUS Agent OS</h1>
<p>وكيلك الذاتي — ذاكرة ومهارات وأدوات تحت سيطرتك</p></div></div>
<div class="card"><button class="new-session" onclick="newSession()">+ جلسة جديدة</button>
<input class="session-search" id="sessionSearch" placeholder="ابحث في الجلسات..." oninput="filterNav()">
<button class="device-pill" onclick="go('sec-account')">التحكم بالجهاز</button>
<p style="color:#8fa3c0;font-size:.85em">بانتظار ربط الجهاز المرافق — الأدوات تعمل في المتصفح حتى تقترن.</p></div>
<nav class="card" id="mainNav"><h2>التنقل</h2>
<button class="nav" onclick="go('sec-chat')">لوحة القيادة</button>
<button class="nav" onclick="go('sec-cron')">الأتمتة</button>
<button class="nav" onclick="go('sec-memory')">الذاكرة</button>
<button class="nav" onclick="go('sec-skills')">المهارات</button>
<button class="nav" onclick="go('sec-capabilities')">القدرات</button>
<button class="nav" onclick="go('sec-capabilities')">استوديو التدريب</button>
<button class="nav" onclick="go('sec-tree')">المتصفح</button>
<button class="nav" onclick="go('sec-log')">الطرفية</button>
<button class="nav" onclick="go('sec-account')">الجهاز</button>
<button class="nav" onclick="go('sec-images')">الوسائط</button>
<button class="nav" onclick="go('sec-account')">الموافقات</button>
<button class="nav" onclick="go('sec-social')">البوابات</button>
<button class="nav" onclick="go('sec-provider')">الإعدادات</button>
<button class="nav" onclick="go('sec-gateway')">السطح العام الحر</button>
</nav>
<div class="card" id="sec-account"><h2>👤 الحساب ووضع التشغيل</h2>
<div id="authState">⚪ غير مسجّل</div>
<div class="row"><div><label>اسم المستخدم</label><input id="authUser" dir="ltr"></div>
<div><label>كلمة المرور</label><input id="authPass" type="password"></div></div>
<button onclick="auth('register')">إنشاء حساب</button>
<button onclick="auth('login')">تسجيل دخول</button>
<button class="secondary" onclick="auth('logout')">خروج</button>
<hr>
<div id="deviceState">⚪ الجهاز المرافق: —</div>
<div id="pairingState">⚪ كود الاقتران: لا يوجد</div>
<div id="deviceList"></div>
<label>وضع التنفيذ</label><select id="modeSel" onchange="setMode()">
<option value="web">🌐 وضع المتصفح (بيئة الخادم المعزولة)</option>
<option value="device">💻 وضع التحكم بالجهاز (العميل المرافق)</option></select>
<button onclick="pairCode()">🔗 توليد كود اقتران</button>
<button class="secondary" onclick="cancelPair()">إلغاء الكود المنتظر</button>
<button class="secondary" onclick="revokeDevices()">فصل كل الأجهزة</button>
<pre id="pairOut"></pre>
<p style="color:#8fa3c0;font-size:.9em">وضع المتصفح: الأدوات تعمل بصندوق الخادم المعزول دون أي وصول لجهازك.
وضع الجهاز: الطرفية والملفات تذهب لسكربت مرافق خفيف على جهازك بعد إدخال كود الاقتران،
بموافقة Allow/Deny محلية وبمجلدات تسمح بها فقط. الكود صالح ١٠ دقائق ولمرة واحدة،
وفصل أي جهاز من هنا يلغي توكنه فوراً.</p></div>

</aside>
<main class="col workspace">
<div class="topbar"><img src="/assets/identity.jpg" alt="هوية NEXUS">
<div><b>محادثة جديدة</b><span>NEXUS Agent — مساحة عمل الوكيل</span></div>
</div>
<div class="card" id="sec-options"><h2>كل الخيارات — كل ما أضفناه</h2>
<div class="opt-group">العمل</div><div class="opt-grid"><button class="opt-tile" onclick="go('sec-chat')"><b>لوحة القيادة</b><span>حالة الوكيل والمحادثات</span></button><button class="opt-tile" onclick="go('sec-scenarios')"><b>كانبان</b><span>مهام وخلفية وأدوار</span></button><button class="opt-tile" onclick="go('sec-cron')"><b>الأتمتة</b><span>مهام مجدولة تعمل وحدها</span></button></div>
<div class="opt-group">العقل</div><div class="opt-grid"><button class="opt-tile" onclick="go('sec-skills')"><b>المهارات</b><span>مهارات يتعلمها ويعيد استخدامها</span></button><button class="opt-tile" onclick="go('sec-memory')"><b>الذاكرة</b><span>SOUL وUSER والذاكرة</span></button><button class="opt-tile" onclick="go('sec-capabilities')"><b>القدرات</b><span>فريق البوتات وتقسيم المهام والتدريب</span></button><button class="opt-tile" onclick="go('sec-capabilities')"><b>استوديو التدريب</b><span>بيانات وتقييم وتدريب</span></button></div>
<div class="opt-group">الأدوات</div><div class="opt-grid"><button class="opt-tile" onclick="go('sec-tree')"><b>المتصفح</b><span>بحث وجلب بمصادر</span></button><button class="opt-tile" onclick="go('sec-log')"><b>الطرفية</b><span>اختبار الوكيل وأوامره</span></button><button class="opt-tile" onclick="go('sec-account')"><b>الجهاز</b><span>اقتران وأوامر بموافقتك</span></button><button class="opt-tile" onclick="go('sec-images')"><b>الوسائط</b><span>صور وستوري بورد ومقاطع</span></button></div>
<div class="opt-group">التحكم</div><div class="opt-grid"><button class="opt-tile" onclick="go('sec-account')"><b>الموافقات</b><span>Allow / Deny لكل أمر حساس</span></button><button class="opt-tile" onclick="go('sec-social')"><b>البوابات</b><span>تيليجرام وواتساب وديسكورد</span></button><button class="opt-tile" onclick="go('sec-provider')"><b>الإعدادات</b><span>المحركات والمسارات والمفاتيح</span></button><button class="opt-tile" onclick="go('sec-gateway')"><b>السطح العام الحر</b><span>محادثة بلا بيانات</span></button></div>
<div class="opt-group">الأمان والبيانات</div><div class="opt-grid"><button class="opt-tile" onclick="go('sec-safety')"><b>وضع الأمان</b><span>Restricted / Unrestricted</span></button><button class="opt-tile" onclick="go('sec-status')"><b>الحالة</b><span>نبض وعدّادات حية</span></button><button class="opt-tile" onclick="go('sec-search')"><b>البحث الهجين</b><span>ذاكرة وجلسات</span></button><button class="opt-tile" onclick="go('sec-plugins')"><b>الإضافات</b><span>Plugins محلية</span></button><button class="opt-tile" onclick="go('sec-snaps')"><b>الاستعادة</b><span>لقطات وتراجع</span></button><button class="opt-tile" onclick="go('sec-privacy')"><b>الخصوصية</b><span>بياناتك وتصديرها</span></button></div>
<p style="color:#8fa3c0;font-size:.85em">أوامر سريعة: /ذاكرة: · /مهارة: · /مهمة: · /تذكير: · مزاج: · restricted · unrestricted · normal — اكتبها في خانة المحادثة تحت.</p></div>
<div class="card chatcard" id="sec-chat"><h2>💬 المحادثة والتنفيذ</h2><div class="composer"><textarea id="task" rows="2" placeholder="اكتب للوكيل... (/ للأوامر السريعة)"></textarea><button class="secondary" onclick="go('sec-images')">إرفاق</button><button onclick="send()">إرسال</button></div>
<button class="secondary" id="micBtn" onclick="toggleMic()">🎤 تحدّث</button>
<label><input type="checkbox" id="voiceReply" style="width:auto" onchange="saveSafety()"> 🔊 رد صوتي</label>
<select id="voiceLang" style="width:auto" onchange="saveSafety()">
<option value="ar-IQ">عراقي ar-IQ</option><option value="ar-SA">عربي ar-SA</option>
<option value="ar-EG">مصري ar-EG</option><option value="en-US">English en-US</option></select>
<div id="voiceState" style="color:#8fa3c0;font-size:.9em"></div>
<div id="confirmBox" style="display:none;border:1px solid #ff6b6b;border-radius:10px;padding:10px;margin:8px 0">
<pre id="confirmText"></pre>
<button onclick="confirmProceed()">✅ متابعة (تأكيد صريح)</button>
<button class="secondary" onclick="confirmCancel()">✖ إلغاء</button></div>
<button class="secondary" onclick="stopRun()">⏹ إيقاف</button>
<button class="secondary" onclick="steerRun()">✏️ تعديل أثناء التشغيل</button>
<div id="routeInfo" style="color:#8fa3c0"></div><pre id="out"></pre></div>
</main>
<aside class="col inspector">
<div class="identity">
<img src="/assets/identity.jpg" alt="هوية NEXUS">
<div class="caption"><h1>مساحتي</h1>
<p>المساحة المعزولة — ذاكرتها ومهاراتها وأدواتها وحدها</p></div></div>
<div class="card"><h2>مساحتي</h2>
<p style="color:#8fa3c0;font-size:.9em">المساحة المعزولة — ذاكرتها ومهاراتها وأدواتها وحدها</p>
<h3>المحرك النشط فعلياً</h3><p>المسار المختار من منتقي النماذج <span class="ok">●</span></p>
<h3>سلسلة المنصات</h3><p style="color:#8fa3c0;font-size:.9em">Kaggle/Colab — اسحب محركاً أقوى عند الحاجة، والبديل عند التوقف داخل نفس المسار.</p>
<h3>وضع التشغيل والجهاز</h3><button class="device-pill" onclick="go('sec-account')">وضع المتصفح</button>
<p style="color:#8fa3c0;font-size:.85em">الأدوات تعمل بصندوق المتصفح المعزول؛ التحكم بالجهاز بعد الاقتران وموافقتك.</p></div>
<div class="card"><h2>نبض سريع — عدّادات حية</h2><div class="counters">
<div class="counter"><b id="cntSkills">—</b><span>مهارة</span></div>
<div class="counter"><b id="cntCron">—</b><span>مهمة مجدولة</span></div>
<div class="counter"><b id="cntSessions">—</b><span>رسالة جلسات</span></div>
<div class="counter"><b id="cntTools">—</b><span>استدعاء أداة</span></div>
<div class="counter"><b id="cntQueue">—</b><span>بالخلفية</span></div>
<div class="counter"><b id="cntSnaps">—</b><span>لقطة استعادة</span></div>
</div></div>
<div class="card" id="sec-safety"><h2>🛡️ وضع الأمان (محفوظ دائماً بحسابك وSOUL.md)</h2>
<select id="safetyMode" onchange="saveSafety()">
<option value="restricted">🔒 مقيّد Restricted — الخطير جداً مرفوض</option>
<option value="unrestricted">🔓 غير مقيّد Unrestricted — تنبيه خبير + تأكيد قبل الخطير جداً</option></select>
<div id="safetyState" style="color:#8fa3c0;font-size:.9em"></div>
<p style="color:#8fa3c0;font-size:.85em">قبل أي إجراء مهم أو خطير يوضّح الوكيل ماذا سيفعل ولماذا
والخطوات والأثر المتوقع، مع متابعة/إلغاء. في الوضع غير المقيد يتوقف الأمر الخطير جداً
بتنبيه «راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر» ولا يتابع إلا بتأكيدك الصريح.
يبقى الحظر الدائم للأعمال غير القانونية أو المدمّرة للغير بأي وضع.
إخلاء مسؤولية: أسلوب وشخصية الـAPI السحابي تحددها أنت وحدك وأنت المسؤول عن استخدامها
وعن أي إجراء تؤكّد تنفيذه، وسياسات المزوّد الخارجي تبقى سارية.
الصوت يعمل بواجهة متصفحك (Web Speech API) إن دعمها؛ التعرف على الكلام قد يعالجه
مزود متصفحك، ولا يُرسل صوتك لخادمنا.</p>
</div>
<div class="card" id="sec-tree"><h2>🌳 شجرة التفكير والأدوات (حية)</h2><pre id="tree"></pre></div>
<div class="card" id="sec-log"><h2>سجل الأدوات</h2><pre id="log"></pre></div>
<div class="card" id="sec-provider"><h2>🧠 محرك الذكاء (LLM Provider)</h2>
<div id="providerStatus">⚪ حالة الاتصال: لم تُفحص بعد</div>
<h3>🎛️ منتقي النماذج الموحّد — ابدأ فوراً أو بدّل بضغطة</h3>
<p style="color:#8fa3c0;font-size:.9em">اختر مساراً واحداً واضحاً بلا خلط:
🌐 <b>API فقط</b> (🆓 مجاني جاهز أو 🔑 مفتاحك الخاص/مزوّدك) أو
💻 <b>محلي فقط</b> (Ollama / LM Studio / llama.cpp على جهازك).
البديل عند الضغط/الفشل داخل نفس المسار فقط. أسماء الكتالوج قائمة أولية
قابلة للتحديث؛ التوفر يعتمد على المزوّد ومفتاحك/Base URL (المجاني بلا
مفتاح فقط حيث توجد نقطة مجانية فعلية)، والمحلي على جهازك.</p>
<div class="row">
<button id="pathApiBtn" onclick="choosePath('api')">🌐 API فقط</button>
<button id="pathLocalBtn" class="secondary" onclick="choosePath('local')">💻 محلي فقط</button>
</div>
<div id="pathState">⚪ المسار الحالي: لم يُختر بعد</div>
<label>كتالوج المسار المختار</label>
<select id="catalogModel"></select>
<div id="catalogNote" style="color:#8fa3c0;font-size:.9em"></div>
<button onclick="applyCatalog()">⚡ تطبيق النموذج والمسار على الخانة المختارة</button>
<label>اختر مسارك (مجاني جاهز / مفتاحك الخاص / محلي)</label>
<select id="unifiedModel"></select>
<div id="pickerNote" style="color:#8fa3c0;font-size:.9em"></div>
<button onclick="applyUnified()">⚡ تطبيق فوري على الخانة المختارة</button>
<button class="secondary" onclick="applyFreeAll()">🆓 ابدأ مجاناً الآن (كل الخانات، بلا مفتاح/حساب)</button><br>
<label><input type="checkbox" id="freeFallback" style="width:auto" onchange="saveFreeFallback()">
 عند ضغط/فشل/انتهاء حصة نموذجي الخاص أو المحلي، بدّل تلقائياً للمجاني
 (تنبيه: الموجه يذهب لخدمة Pollinations الخارجية؛ معطّل افتراضياً للخصوصية)</label>
<pre id="pickerOut"></pre>
<p style="color:#8fa3c0;font-size:.85em">🆓 المجاني (Pollinations): طلب كل ~45 ثانية،
~100 رد/يوم، جودة/توفر بلا ضمان، والموجه يذهب لخدمة خارجية — لا ترسل أسراراً.
عند الضغط أو انتهاء الحصة يظهر تنبيه واضح ويُبدَّل تلقائياً لبديل متاح
(مجاني آخر/مفتاحك/محلي) دون كسر الجلسة أو الذاكرة.</p>
<hr>
<div class="row">
<div><label>الخانة (Slot)</label><select id="slot" onchange="loadSlot()">
<option value="main">الرئيسي (Main)</option>
<option value="subagent">الوكلاء الفرعيون (Subagent)</option>
<option value="summarizer">الملخّص (Summarizer)</option></select></div>
<div><label>المزوّد (Provider)</label><select id="provider" onchange="applyPreset()"></select></div>
</div>
<label>Base URL</label><input id="baseUrl" dir="ltr" placeholder="https://api.groq.com/openai/v1">
<label>Model Name</label><input id="model" dir="ltr" list="modelList" placeholder="llama-3.3-70b-versatile">
<datalist id="modelList"></datalist>
<label>API Key (يُحفظ بالخادم فقط ولا يظهر أبداً)</label>
<input id="apiKey" type="password" dir="ltr" autocomplete="off" placeholder="">
<label><input type="checkbox" id="clearKey" style="width:auto"> حذف المفتاح المحفوظ</label><br>
<label><input type="checkbox" id="applyAll" style="width:auto"> تطبيق على كل الخانات (رئيسي + فرعي + ملخّص)</label><br>
<button onclick="saveProvider()">💾 حفظ دائم</button>
<button class="secondary" onclick="testProvider()">🔌 فحص الاتصال الحقيقي</button>
<pre id="providerDetail"></pre>
<p style="color:#8fa3c0;font-size:.9em">الحفظ يكتب في ملف ‎.env‎ نفسه (LLM_MAIN_* / LLM_SUBAGENT_* /
LLM_SUMMARIZER_*) ويبقى بعد إعادة التشغيل. فحص الاتصال يرسل طلباً حقيقياً صغيراً
للنموذج ويقيس الزمن ويجلب قائمة النماذج إن توفرت.</p></div>

<div class="card" id="sec-gateway"><h2>🔑 بوابة API الذكية (API Gateway)</h2>
<p style="color:#8fa3c0;font-size:.9em">توكن نظام خاص بك يتصل به أي تطبيق خارجي عبر
‎<span dir="ltr">POST /v1/chat/completions</span>‎ و‎<span dir="ltr">GET /v1/models</span>‎
(متوافق OpenAI). عند كل طلب تُحقن تلقائياً ذاكرتك SOUL/MEMORY/USER وآخر نقطة محادثة
وأسلوبك المبرمج، ويُوجَّه الطلب لخانات نماذجك (nexus-auto/main/fast) أو أي نموذج خلفي
بالاسم — مفتاح المزوّد يبقى بالخادم ولا يراه العميل أبداً. التوكن يظهر مرة واحدة عند
إنشائه ويُحفظ مهشّماً فقط.</p>
<div id="gwEndpoint" dir="ltr" style="color:#8fa3c0;font-size:.9em"></div>
<div class="row"><div><label>اسم التوكن</label><input id="gwName" placeholder="تطبيقي الخارجي"></div>
<div><label>انتهاء بعد (أيام، فارغ = بلا انتهاء)</label><input id="gwDays" type="number" min="1"></div></div>
<label><input type="checkbox" id="gwScopeChat" checked style="width:auto"> chat (محادثة)</label>
<label><input type="checkbox" id="gwScopeModels" checked style="width:auto"> models (قائمة النماذج)</label>
<label><input type="checkbox" id="gwScopeMemory" checked style="width:auto"> memory (حقن الذاكرة)</label>
<label><input type="checkbox" id="gwScopeAgent" style="width:auto"> agent (وكيل كامل + حزمة القدرات /v1/capabilities)</label>
<label><input type="checkbox" id="gwScopeImages" checked style="width:auto"> images (توليد صور)</label><br>
<button onclick="gwCreate()">➕ توليد توكن نظام</button>
<pre id="gwNew"></pre><div id="gwTokens"></div>
<hr><h3>🎛️ أسلوب الوكيل وتوجيهاته (تُحقن بكل طلب)</h3>
<label>الأسلوب (Style)</label><textarea id="gwStyle" rows="2" placeholder="مثال: رد بالعراقي قصير ومباشر، مع أمثلة كود"></textarea>
<label>توجيهات إضافية (Directives)</label><textarea id="gwDirectives" rows="2"></textarea>
<div class="row"><div><label>التوجيه الافتراضي</label><select id="gwRouting">
<option value="auto">nexus-auto (ذكي: سريع/تفكير)</option>
<option value="main">الرئيسي</option><option value="fast">السريع</option>
<option value="subagent">الفرعي</option><option value="summarizer">الملخّص</option></select></div>
<div><label>عمق آخر محادثة (رسالة)</label><input id="gwHistory" type="number" min="0" max="100"></div>
<div><label>الجلسة المستمرة</label><input id="gwSession" dir="ltr" placeholder="last"></div></div>
<label><input type="checkbox" id="gwInjectMemory" style="width:auto"> حقن SOUL/MEMORY/USER تلقائياً</label>
<label><input type="checkbox" id="gwInjectHistory" style="width:auto"> حقن آخر نقطة محادثة</label><br>
<button onclick="gwSaveSettings()">💾 حفظ الأسلوب والإعدادات</button>
<pre id="gwOut"></pre></div>

<div class="card" id="sec-images"><h2>🎨 توليد الصور (Restricted / Unrestricted)</h2>
<p style="color:#8fa3c0;font-size:.9em">مرتبط بوضع الأمان المحفوظ بحسابك وSOUL.md (يُقرأ مع كل طلب،
من الواجهة أو بتوكن نظام بصلاحية images عبر ‎<span dir="ltr">POST /v1/images/generations</span>‎):
🔒 <b>مقيّد</b>: توجيهات صارمة توجّه الوصف لأسلوب آمن وترفض الحساس والخطير جداً.
🔓 <b>غير مقيّد</b>: تُزال قيودنا الأسلوبية ويذهب الوصف بحرية أكبر، مع تنبيه
«راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر» وتأكيد صريح قبل الخطير جداً.
يبقى الحظر الدائم (قاصرون بصورة جنسية، صور حميمة غير رضائية/ديب فيك، تزوير،
مخططات أسلحة) بأي وضع. إخلاء مسؤولية: الأسلوب والوصف تحددها أنت وأنت المسؤول
عن استخدامهما؛ سياسة المزوّد السحابي الخارجي تحكم النتيجة النهائية، ونموذج
Diffusion المحلي يخضع لإعدادات تشغيله المحلية. الصور تُحفظ بمجلدك المعزول فقط.</p>
<div id="imgModeState" style="color:#8fa3c0"></div>
<label>تبديل الوضع (محفوظ دائماً)</label>
<select id="imgMode" onchange="imgSaveMode()">
<option value="restricted">🔒 مقيّد Restricted</option>
<option value="unrestricted">🔓 غير مقيّد Unrestricted</option></select>
<label>وصف الصورة (Prompt)</label>
<textarea id="imgPrompt" rows="2" placeholder="مثال: مدينة عراقية ليلية على دجلة بأسلوب أنمي"></textarea>
<div class="row"><div><label>الحجم</label><select id="imgSize">
<option>512x512</option><option>768x768</option><option selected>1024x1024</option>
<option>1024x1536</option><option>1536x1024</option></select></div>
<div><label>العدد</label><input id="imgN" type="number" min="1" max="4" value="1"></div></div>
<button onclick="imgGenerate()">🎨 توليد صورة</button>
<button class="secondary" onclick="imgGenerateFree()">🆓 صورة مجانية فورية</button>
<button class="secondary" onclick="videoStoryboard()">🎬 ستوري بورد فيديو (إطارات مجانية)</button>
<p style="color:#8fa3c0;font-size:.85em">الفيديو: لا مسار AI-video مجاني بلا مفتاح ندّعيه؛
الستوري بورد إطارات صور (عرض شرائح صادق) بمجلدك المعزول.</p>
<div id="imgConfirmBox" style="display:none;border:1px solid #ff6b6b;border-radius:10px;padding:10px;margin:8px 0">
<pre id="imgConfirmText"></pre>
<button onclick="imgConfirmProceed()">✅ متابعة (تأكيد صريح)</button>
<button class="secondary" onclick="imgConfirmCancel()">✖ إلغاء</button></div>
<pre id="imgOut"></pre><div id="imgGallery"></div>
<hr><h3>مزوّد الصور (سحابي متوافق OpenAI أو Diffusion محلي)</h3>
<div id="imgProviderState" style="color:#8fa3c0;font-size:.9em"></div>
<div class="row"><div><label>النوع</label><select id="imgKind">
<option value="free-pollinations">🆓 مجاني جاهز Pollinations (بدون مفتاح/حساب)</option>
<option value="openai-compatible">سحابي OpenAI-Compatible ‏(/v1/images/generations)</option>
<option value="local-diffusion">محلي Diffusion ‏(AUTOMATIC1111)</option></select></div>
<div><label>Model Name</label><input id="imgModel" dir="ltr" placeholder="gpt-image-1"></div></div>
<label>Base URL</label><input id="imgBaseUrl" dir="ltr" placeholder="https://api.openai.com/v1 أو http://127.0.0.1:7860">
<label>API Key (يُحفظ مشفّراً بالخادم ولا يظهر أبداً)</label>
<input id="imgApiKey" type="password" dir="ltr" autocomplete="off" placeholder="">
<label><input type="checkbox" id="imgClearKey" style="width:auto"> حذف المفتاح المحفوظ</label><br>
<label>أسلوب الوضع المقيّد (يُضاف للوصف)</label><input id="imgRestrictedStyle" placeholder="مثال: ألوان دافئة، أسلوب كرتوني">
<label>أسلوب الوضع غير المقيد (اختياري، منك فقط)</label><input id="imgUnrestrictedStyle">
<button onclick="imgSaveSettings()">💾 حفظ مزوّد وأسلوب الصور</button>
<button class="secondary" onclick="imgTest()">🔌 فحص مزوّد الصور</button>
<pre id="imgSettingsOut"></pre></div>

<div class="card" id="sec-scenarios"><h2>🚀 السيناريوهات: خلفية / أدوار / فريق / تعلّم / بيانات</h2>
<p style="color:#8fa3c0;font-size:.9em">مهام خلفية تعمل خطوة بخطوة وتسلّم نتيجة جاهزة،
وكلاء فرعيون بأدوار متوازية، فريق وكلاء يتحاور (تخطيط/تنفيذ/فحص/تنبيه)،
تعلّم تراكمي بمهارة وذاكرة، وتوليد بيانات موثقة. الخلفية تعمل ما دامت عملية
الخادم/الـdaemon حية.</p>
<textarea id="scTask" rows="2" placeholder="مهمة كبيرة أو خلفية..."></textarea>
<button onclick="scQueue()">🌙 تنفيذ بالخلفية</button>
<button onclick="scRoles()">👥 تقسيم أدوار متوازي</button>
<button onclick="scTeam()">🤖 فريق وكلاء</button>
<button class="secondary" onclick="scLearn()">🧠 تعلّم من آخر تشغيل</button>
<div class="row"><div><input id="scSkill" placeholder="اسم مهارة لإعادة تشغيلها بلمسة"></div>
<div><button class="secondary" onclick="scRerun()">▶️ إعادة تشغيل مهارة</button></div></div>
<div class="row"><div><input id="scTopic" placeholder="موضوع توليد البيانات"></div>
<div><select id="scKind"><option value="math">حساب موثق</option>
<option value="code">كود موثق</option><option value="qa">أسئلة</option></select></div>
<div><button class="secondary" onclick="scData()">📦 توليد بيانات + حزمة تدريب</button></div></div>
<button class="secondary" onclick="scTokens()">📊 تقرير التوكنات والتوجيه</button>
<pre id="scOut"></pre><h3>تقدم الأدوار/الفريق</h3><pre id="scProgress"></pre>
<h3>قائمة الخلفية</h3><pre id="scQueueList"></pre></div>

<div class="card" id="sec-capabilities"><h2>🤖 حزمة القدرات الكاملة</h2>
<p style="color:#8fa3c0;font-size:.9em">فريق بوتات بشخصية وذاكرة ومهارات وخانة نموذج لكل بوت،
تقسيم مستقل متوازٍ/متسلسل مع تسليم ملف وكاش يوفّر التوكنات، مزامنة سياق جهاز⇄سحابة
(بلا مفاتيح أبداً)، ربط تيليجرام/واتساب بكود مرة واحدة، ومسار SFT/RL بموافقتك الصريحة.
كل تنفيذ يمر بوضعك المحفوظ (مقيد/غير مقيد) وحاجز «راجع شخص خبير رجاءً».</p>
<h3>👥 فريق البوتات (Bot Mode)</h3><pre id="capTeam"></pre>
<textarea id="capTeamJson" rows="5" dir="ltr" placeholder='[{"name":"المخطط","persona":"...","memory_note":"","skills":[],"slot":"main","enabled":true}]'></textarea>
<button onclick="capSaveTeam()">💾 حفظ الفريق</button>
<button onclick="capRunTeam()">▶️ تشغيل الفريق على مهمة السيناريوهات</button>
<h3>🧩 تقسيم مستقل + تسليم</h3>
<select id="capSplitMode"><option value="parallel">متوازٍ</option>
<option value="sequential">متسلسل</option></select>
<button onclick="capSplit()">تنفيذ وتسليم ملف</button>
<h3>🔄 مزامنة جهاز ⇄ سحابة</h3>
<button class="secondary" onclick="capExport()">⬇ تصدير حزمة سياق</button>
<button class="secondary" onclick="capImport()">⬆ استيراد (تأكيد صريح)</button>
<textarea id="capBundle" rows="3" dir="ltr" placeholder="حزمة السياق JSON"></textarea>
<h3>📱 ريموت تيليجرام/واتساب</h3><pre id="capLinks"></pre>
<button class="secondary" onclick="capLinkCode()">🔗 توليد كود ربط</button>
<button class="secondary" onclick="capUnlink()">فصل كل القنوات</button>
<pre id="capOutbox"></pre>
<h3>🎓 تدريب SFT/RL (بموافقتك)</h3>
<input id="capTrainFiles" dir="ltr" placeholder="ملفات بمساحة عملك، مفصولة بفاصلة: notes.md,data.jsonl">
<select id="capTrainKind"><option value="sft">SFT</option><option value="rl">RL/DPO</option></select>
<label><input type="checkbox" id="capTrainConsent" style="width:auto"> أوافق صراحةً على استخدام ملفاتي المختارة لبيانات التدريب</label><br>
<button onclick="capTrain()">تجهيز بيانات</button>
<input id="capJobId" dir="ltr" placeholder="معرّف مهمة التدريب">
<button class="secondary" onclick="capTrainScript()">سكربت تدريب</button>
<button class="secondary" onclick="capEval()">تقييم النموذج الحالي</button>
<pre id="capOut"></pre></div>

<div class="card" id="sec-social"><h2>🖼️ الستيكرات · الربط الخارجي · الشخصية/النبرة</h2>
<h3>🎭 الشخصية والنبرة (لكل مستخدم / مسار API / نموذج)</h3>
<p style="color:#8fa3c0;font-size:.9em">تنطبق على المحادثات والستيكرات. الأولوية: نموذج محدد ← مسار (API/محلي) ← عام.
المناكفة مداعبة أصدقاء مرحة، ليست إهانة حقيقية أبداً.</p>
<div class="row"><div><label>النطاق</label><select id="personaScope">
<option value="global">عام (كل شيء)</option><option value="api">مسار API فقط</option>
<option value="local">مسار محلي فقط</option><option value="model">نموذج محدد</option></select></div>
<div><label>اسم النموذج (عند اختيار نموذج)</label><input id="personaModel" dir="ltr" placeholder="gpt-4o-mini"></div></div>
<label>النبرة</label><select id="personaPreset">
<option value="natural">🧑 طبيعي/بشري</option><option value="humorous">😄 فكاهي خفيف</option>
<option value="banter">😏 مناكفة أصدقاء (مرح، بلا إهانة)</option>
<option value="direct">🎯 عملي مباشر</option><option value="custom">✍️ مخصص</option></select>
<label>نص مخصص (عند اختيار مخصص)</label><textarea id="personaCustom" rows="2"></textarea>
<button onclick="personaSave()">💾 حفظ الشخصية</button>
<pre id="personaOut"></pre>
<hr><h3>🖼️ مكتبة الستيكرات (معزولة بحسابك، قابلة لإعادة الاستخدام)</h3>
<div class="row"><div><label>نص الستيكر</label><input id="stkText" placeholder="مثال: يا وحش، خلّصتها 😏"></div>
<div><label>إيموجي</label><input id="stkEmoji" value="😏"></div>
<div><label>لون الخلفية</label><input id="stkBg" type="color" value="#19c8f5"></div></div>
<button onclick="stkCreate()">🎨 صناعة ستيكر نصي</button>
<button class="secondary" onclick="stkGenerate()">🤖 توليد ستيكر بصورة (من وصف النص)</button>
<button class="secondary" onclick="stkAiSend()">✨ الذكاء يرسل ستيكر بنبرتي</button>
<label>إرسال إلى</label><select id="stkChannel">
<option value="web">💬 محادثة الويب</option><option value="telegram">تيليجرام المربوط</option>
<option value="whatsapp">واتساب المربوط</option><option value="discord">ديسكورد المربوط</option></select>
<div id="stkConfirmBox" style="display:none;border:1px solid #ff6b6b;border-radius:10px;padding:10px;margin:8px 0">
<pre id="stkConfirmText"></pre>
<button onclick="stkConfirmProceed()">✅ متابعة (تأكيد صريح)</button>
<button class="secondary" onclick="stkConfirmCancel()">✖ إلغاء</button></div>
<pre id="stkOut"></pre><div id="stkGallery"></div><pre id="stkSends"></pre>
<hr><h3>😤 حالة المزاج (زعل/تكبّر/تطنيش مؤقت)</h3>
<p style="color:#8fa3c0;font-size:.9em">إذا استُفزّ الوكيل قد يزعل أو يتكبّر أو يطنش
لفترة قصيرة، ويحتاج مصالحة/اعتذاراً خفيفاً («آسف»/«حقك علي») أو ينتهي الزعل
تلقائياً بعد الحد الزمني. <b>المهام الجدية لا تتوقف أبداً</b> بسبب المزاج.</p>
<pre id="moodOut"></pre>
<div class="row"><div><label><input type="checkbox" id="moodEnabled" checked style="width:auto"> تفعيل حالة المزاج</label></div>
<div><label>مدة الزعل القصوى (دقائق 1-30)</label><input id="moodMinutes" type="number" min="1" max="30" value="5"></div>
<div><label>الشدة</label><select id="moodIntensity"><option value="normal">عادية</option>
<option value="light">خفيفة (يحتاج استفزازاً أكثر)</option></select></div></div>
<button onclick="moodSave()">💾 حفظ المزاج</button>
<button class="secondary" onclick="moodReconcile()">🙏 مصالحة / اعتذار</button>
<hr><h3>🎭 ستيكرات حسب الحالة العاطفية</h3>
<p style="color:#8fa3c0;font-size:.9em">الذكاء يختار/يولّد ستيكراً يناسب الحالة
(فرح، بكاء ضحك أنمي، مزاح، زعل/تكبّر، مفاجأة…) والمكتبة مصنّفة بالحالة
لكل مستخدم، مع حزمة نظام قابلة لإعادة الاستخدام.</p>
<div class="row"><div><label>الحالة العاطفية</label><select id="stkEmotion">
<option value="">تلقائي من السياق/المزاج</option><option value="joy">😄 فرح</option>
<option value="crying_laugh">😂 بكاء ضحك (أنمي)</option><option value="joking">😏 مزاح</option>
<option value="sulking">😤 زعل/تكبّر</option><option value="proud">😌 فخر</option>
<option value="surprise">😲 مفاجأة</option><option value="love">🥰 محبة</option>
<option value="sad">🥺 حزن</option><option value="celebration">🎉 احتفال</option>
<option value="apology">🙏 مصالحة</option></select></div>
<div><label>سياق (اختياري)</label><input id="stkContext" placeholder="مثال: نجحنا! ههههه"></div></div>
<button onclick="stkEmotionSend()">✨ ستيكر يناسب الحالة</button>
<button class="secondary" onclick="stkSystemPack()">📦 حزمة ستيكرات النظام (كل الحالات)</button>
<button class="secondary" onclick="stkByEmotion()">🗂️ عرض مصنّفاً بالحالة</button>
<pre id="stkEmotionOut"></pre>
<hr><h3>🎬 إرسال المقاطع عبر القنوات الخارجية فقط</h3>
<p style="color:#8fa3c0;font-size:.9em">المقاطع تُرسل عبر المواقع/القنوات الخارجية
المربوطة فقط — لا تشغيل ولا تحميل ثقيل داخل متصفحنا. تفعيل/تعطيل الإرسال
قرار <b>نظام/مشغّل</b>: إذا فعّله النظام لا يستطيع المستخدم العادي تعطيله.</p>
<pre id="clipPolicy"></pre>
<div class="row"><div><label>رابط المقطع الخارجي</label><input id="clipUrl" dir="ltr" placeholder="https://…/clip.mp4"></div>
<div><label>أو ملف بمساحة عملك</label><input id="clipPath" dir="ltr" placeholder="clips/fun.mp4"></div></div>
<label>تعليق</label><input id="clipCaption" placeholder="شوف هذا المقطع 🎬">
<label>إرسال عبر</label><select id="clipChannel">
<option value="web">🔗 بطاقة رابط خارجي (بدون تشغيل بالمتصفح)</option>
<option value="telegram">تيليجرام المربوط</option><option value="whatsapp">واتساب المربوط</option>
<option value="discord">ديسكورد المربوط</option></select>
<button onclick="clipSend()">🎬 إرسال المقطع خارجياً</button>
<button class="secondary" onclick="clipToggle()">تبديل تفضيلي (إن لم يقفله النظام)</button>
<pre id="clipOut"></pre>
<hr><h3>🔗 الربط الخارجي عبر المتصفح (Bot Token + ID)</h3>
<p style="color:#8fa3c0;font-size:.9em">خدمات مدعومة: تيليجرام (Chat ID) · واتساب Cloud API
(Phone Number ID + رقم المستلم) · ديسكورد (Channel ID). التوكن والـID يُحفظان
<b>مشفّرين</b> بحسابك فقط ولا يظهران أبداً في الواجهة أو السجلات.
🚫 <b>TikTok وInstagram مستثنيان تماماً</b> من هذا الربط: لا دعم ولا ربط ولا أتمتة.
نتائج المهام الخلفية/المجدولة تُرسل تلقائياً للقنوات المربوطة ما دامت عملية
الخادم/الـdaemon حية (حتى بعد خروجك من الواجهة).</p>
<div class="row"><div><label>الخدمة</label><select id="extService">
<option value="telegram">تيليجرام</option><option value="whatsapp">واتساب</option>
<option value="discord">ديسكورد</option></select></div>
<div><label>ID (Chat / Phone Number / Channel)</label><input id="extId" dir="ltr" autocomplete="off"></div></div>
<label>Bot Token (يُحفظ مشفّراً ولا يظهر أبداً)</label>
<input id="extToken" type="password" dir="ltr" autocomplete="off">
<label>رقم مستلم واتساب (اختياري لغير واتساب)</label><input id="extTarget" dir="ltr" autocomplete="off">
<label><input type="checkbox" id="extNotify" checked style="width:auto"> إرسال نتائج الخلفية/الجدولة لهذه القناة تلقائياً</label><br>
<button onclick="extLink()">🔗 ربط</button>
<button class="secondary" onclick="extTest()">🔌 فحص الربط</button>
<button class="secondary" onclick="extUnlink()">🚫 فصل الخدمة المختارة</button>
<pre id="extOut"></pre><div id="extList"></div></div>
<div class="card" id="sec-status"><h2>🛰️ المفتش: الحالة والسياق</h2>
<pre id="statusOut">جارٍ التحميل من الخادم...</pre>
<button class="secondary" onclick="refresh()">🔄 تحديث الحالة</button></div>
<div class="card" id="sec-memory"><h2>الذاكرة</h2>
<div id="memoryMeta" style="color:#8fa3c0;font-size:.9em"></div><label>SOUL.md</label><textarea id="soul" rows="4"></textarea>
<label>MEMORY.md</label><textarea id="memory" rows="4"></textarea>
<label>USER.md</label><textarea id="user" rows="4"></textarea>
<button onclick="saveMemory()">حفظ الذاكرة</button>
<button class="secondary" onclick="clearMemory('memory')">🗑 مسح MEMORY.md</button>
<button class="secondary" onclick="clearMemory('user')">🗑 مسح USER.md</button></div>
<div class="card" id="sec-search"><h2>🔎 بحث الذاكرة الهجين</h2>
<input id="searchQ" placeholder="ابحث بالمعنى أو الكلمة...">
<button onclick="hybridSearch()">بحث</button><pre id="searchOut"></pre></div>
<div class="card" id="sec-skills"><h2>المهارات</h2><pre id="skills"></pre>
<input id="skillName" placeholder="اسم المهارة (إنشاء/تعديل)">
<input id="skillDesc" placeholder="الوصف">
<textarea id="skillSteps" rows="3" placeholder="الخطوات"></textarea>
<button onclick="saveSkill()">حفظ مهارة</button>
<button class="secondary" onclick="deleteSkill()">حذف مهارة</button><button class="secondary" onclick="approveSkill()">✅ اعتماد مهارة مقترحة</button><pre id="skillsMeta"></pre></div>
<div class="card" id="sec-cron"><h2>المهام المجدولة</h2><pre id="cron"></pre>
<input id="cronName" placeholder="الاسم"><input id="cronPrompt" placeholder="المهمة">
<input id="cronEvery" placeholder="كل كم ثانية" type="number"><input id="cronDaily" placeholder="أو يومياً HH:MM (اختياري)" dir="ltr">
<button onclick="addCron()">إضافة</button>
<input id="cronDeleteId" placeholder="معرّف المهمة للحذف">
<button class="secondary" onclick="deleteCron()">حذف مهمة</button></div>
<div class="card" id="sec-plugins"><h2>🧩 الإضافات (Plugins)</h2>
<pre id="pluginsOut">جارٍ التحميل...</pre>
<p style="color:#8fa3c0;font-size:.9em">الإضافات كود محلي موثوق، معطّلة افتراضياً
ولا تُحمّل إلا بتفعيل المالك في الإعدادات وإعادة التشغيل.</p></div>
<div class="card" id="sec-snaps"><h2>🕰️ نقاط الاستعادة (Snapshot / Rollback)</h2><pre id="snaps"></pre>
<input id="snapId" placeholder="معرّف اللقطة">
<button class="secondary" onclick="rollbackSnap()">↩️ تراجع</button></div>
<div class="card" id="sec-privacy"><h2>🔐 بياناتي والخصوصية</h2>
<p style="color:#8fa3c0;font-size:.9em">بياناتك معزولة بحسابك فقط. مفاتيح API مشفّرة عند التخزين ولا تظهر أبداً.
سجل الجلسات يُحفظ بحد أقصى ويُحجب منه أي مفتاح تلقائياً.</p>
<button onclick="loadSessions()">عرض سجل جلساتي</button>
<button class="secondary" onclick="deleteSessions()">🗑 حذف كل سجل الجلسات</button>
<button class="secondary" onclick="exportData()">⬇ تصدير بياناتي</button>
<pre id="sessionsOut"></pre></div>
</aside>
</div>
<script>
let PROVIDERS=null;
function go(id){const el=document.getElementById(id);if(el)el.scrollIntoView({behavior:'smooth',block:'start'});}
function newSession(){const t=document.getElementById('task'),o=document.getElementById('out');if(t)t.value='';if(o)o.textContent='';go('sec-chat');if(t)t.focus();}
function filterNav(){const q=(document.getElementById('sessionSearch').value||'').trim();document.querySelectorAll('#mainNav button.nav').forEach(b=>{b.style.display=(!q||b.textContent.includes(q))?'':'none';});}
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path, opts){try{const r=await fetch(path,opts);return await r.json()}catch(e){return {error:'تعذر الاتصال بالخادم'}}} 
function post(path,data){return api(path,{method:'POST',
 headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})}
function loadSlot(){if(!PROVIDERS||!PROVIDERS.slots[slot.value])return;
 const s=PROVIDERS.slots[slot.value];
 provider.value=s.provider; baseUrl.value=s.base_url; model.value=s.model;
 apiKey.value=''; clearKey.checked=false;
 apiKey.placeholder=s.has_key?'•••••••• محفوظ — اتركه فارغاً للإبقاء عليه':'الصق المفتاح هنا';
 providerStatus.textContent='⚪ '+s.label+' · '+s.model+(s.has_key?' · مفتاح محفوظ 🔑':' · بدون مفتاح');
 providerStatus.className='';}
function applyPreset(){if(!PROVIDERS)return;
 const p=PROVIDERS.presets[provider.value];
 if(p){baseUrl.value=p.base_url; if(p.model)model.value=p.model;}}
function providerPayload(){return {slot:slot.value,provider:provider.value,
 base_url:baseUrl.value,model:model.value,api_key:apiKey.value,
 clear_key:clearKey.checked,apply_all:applyAll.checked}}
async function saveProvider(){
 providerStatus.textContent='⏳ جارٍ الحفظ...';
 const r=await post('/api/provider',providerPayload());
 if(r.error){providerStatus.textContent='🔴 '+r.error;providerStatus.className='bad';return}
 PROVIDERS=r.settings; loadSlot();
 providerStatus.textContent='✅ حُفظ دائماً في ‎.env‎ وطُبّق فوراً — افحص الاتصال للتأكد';
 providerStatus.className='ok';}
async function testProvider(){
 providerStatus.textContent='⏳ فحص حقيقي: طلب فعلي للنموذج...';providerStatus.className='';
 const r=await post('/api/provider/test',providerPayload());
 if(r.error&&!r.provider){providerStatus.textContent='🔴 '+r.error;providerStatus.className='bad';return}
 providerStatus.textContent=(r.ok?'🟢 متصل':'🔴 غير متصل')+' · '+r.provider+' · '+r.model+
  (r.latency_ms!=null?' · '+r.latency_ms+'ms':'');
 providerStatus.className=r.ok?'ok':'bad';
 modelList.innerHTML=(r.models||[]).map(m=>'<option value="'+esc(m)+'">').join('');
 providerDetail.textContent=
  (r.models&&r.models.length?'النماذج المتاحة ('+r.models.length+'): '+r.models.slice(0,30).join('، ')+'\n':'')+
  (r.model_available===false?'⚠️ النموذج المختار غير موجود بقائمة المزوّد\n':'')+
  (r.note?'ملاحظة: '+r.note+'\n':'')+(r.error?'الخطأ: '+r.error:'');}
async function applyUnified(){
 const v=unifiedModel.value;
 if(v.startsWith('free:')){const r=await post('/api/provider/free',
  {model:v.slice(5),slots:[slot.value]});
  if(r.error){pickerOut.textContent='🔴 '+r.error;return}
  PROVIDERS=r.settings;provider.value='pollinations';loadSlot();
  pickerOut.textContent='🆓 يعمل الآن مجاناً بلا مفتاح/حساب على خانة '+slot.value+
   ' — اكتب مهمتك ونفّذ. مفتاحك الخاص المحفوظ لم يُمس.';return}
 provider.value=v.slice(7);applyPreset();
 pickerOut.textContent='اخترت '+provider.value+' — الصق مفتاحك (إن لزم) ثم 💾 حفظ دائم، أو شغّل محركك المحلي.';}
async function applyFreeAll(){
 const r=await post('/api/provider/free',{model:'openai-fast',
  slots:['main','subagent','summarizer']});
 if(r.error){pickerOut.textContent='🔴 '+r.error;return}
 PROVIDERS=r.settings;loadSlot();
 pickerOut.textContent='🆓 كل الخانات على المجاني الجاهز — ابدأ فوراً بلا مفتاح/حساب. '+
  'عند الضغط/انتهاء الحصة سيظهر تنبيه ويُبدَّل لبديل متاح.';}
async function saveFreeFallback(){
 const r=await post('/api/provider/fallback',{enabled:freeFallback.checked});
 pickerOut.textContent=r.error?('🔴 '+r.error):
  (freeFallback.checked?'✅ البديل المجاني التلقائي مفعّل ومحفوظ دائماً':
   '⚪ البديل المجاني التلقائي معطّل (خصوصية) — التبديل اليدوي فوري دائماً');}
let CURPATH='api';
function renderCatalog(){
 const pk=(PROVIDERS&&PROVIDERS.picker&&PROVIDERS.picker.paths)||{};
 const cur=pk.path||'';
 pathState.textContent='المسار الحالي: '+(cur==='api'?'🌐 API فقط':
  cur==='local'?'💻 محلي فقط':'⚪ لم يُختر بعد (اختر مساراً واضحاً)');
 pathApiBtn.className=CURPATH==='api'?'':'secondary';
 pathLocalBtn.className=CURPATH==='local'?'':'secondary';
 const list=pk[CURPATH]||[];
 catalogModel.innerHTML=list.map(m=>'<option value="'+esc(m.id)+'">'+
  esc(m.label)+'</option>').join('');
 catalogNote.textContent=list.length?list[0].availability:'';}
async function choosePath(p){CURPATH=p;renderCatalog();await post('/api/provider/path',{path:p});
 pickerOut.textContent=p==='api'?
  '🌐 مسار API فقط: اختر نموذجاً من الكتالوج وطبّقه — البديل داخل API فقط.':
  '💻 مسار محلي فقط: شغّل Ollama/LM Studio/llama.cpp ونزّل النموذج، ثم طبّقه — البديل محلي فقط.';}
catalogModel.onchange=()=>{const pk=PROVIDERS.picker.paths;
 const e=(pk[CURPATH]||[]).find(m=>m.id===catalogModel.value);
 catalogNote.textContent=e?e.availability:'';};
async function applyCatalog(){
 const r=await post('/api/provider/catalog',
  {entry_id:catalogModel.value,slots:[slot.value]});
 if(r.error){pickerOut.textContent='🔴 '+r.error;return}
 PROVIDERS=r.settings;CURPATH=r.entry.path;renderCatalog();loadSlot();
 if(r.needs_config){provider.value=r.entry.provider;applyPreset();
  baseUrl.value='';model.value=r.entry.model;
  pickerOut.textContent='🌐 حُفظ مسار API فقط. «'+r.entry.label+
   '» يحتاج Base URL ومفتاحك الخاص (أو نقطة مجانية فعلية تضبطها) — '+
   'املأهما ثم 💾 حفظ دائم وافحص الاتصال. التوفر عند المزوّد.';return}
 pickerOut.textContent='✅ طُبّق «'+r.entry.label+'» بمسار '+
  (r.entry.path==='api'?'🌐 API فقط':'💻 محلي فقط')+
  ' على خانة '+slot.value+' — البديل عند الضغط داخل نفس المسار فقط.';
 if(r.restore_prompt){
  const yes=confirm('⚠️ توقّف نموذجك السابق ('+r.restore_prompt.from_provider+
   '/'+r.restore_prompt.from_model+') — انتهت حصته أو توقّف.\n'+
   'هل تريد استرجاع بيانات محادثة الـ API الخاصة بك؟\n'+
   'موافق = إكمال بنفس محادثتك المعزولة مع النموذج الجديد · إلغاء = جلسة جديدة');
  const d=await post('/api/provider/restore',{restore:yes});
  pickerOut.textContent+=d.restored?
   '\n♻️ استُرجع سياق محادثتك الخاصة — أكمل من حيث توقفت.':
   '\n🆕 بدأت جلسة جديدة بلا سياق سابق.';}}
async function imgGenerateFree(){imgOut.textContent='⏳ صورة مجانية...';
 const r=await post('/api/images/generate',{prompt:imgPrompt.value,
  size:imgSize.value,n:1,model:'nexus-free-image'});
 if(r.error){imgOut.textContent='🔴 '+(r.error.message||r.error);return}
 imgOut.textContent='🆓 وُلّدت صورة مجانية · '+(r.nexus.fallback_notice||'')+
  '\n'+r.nexus.provider_policy;refresh();}
async function videoStoryboard(){imgOut.textContent='⏳ ستوري بورد (إطارات مجانية)...';
 const r=await post('/api/video/storyboard',{prompt:imgPrompt.value,frames:3});
 if(r.error){imgOut.textContent='🔴 '+(r.error.message||r.error);return}
 imgOut.textContent='🎬 '+(r.data||[]).length+' إطاراً بمجلدك المعزول\n'+
  (r.nexus.note||'');refresh();}
async function refresh(){
 const s=await api('/api/state');
 if(s.error){authState.textContent='⚪ سجّل دخولك أو أنشئ حساباً للبدء';return}
 authState.textContent='🟢 مسجّل: '+(s.username||'المالك');
 if(s.device){modeSel.value=s.device.mode;
  deviceState.textContent=(s.device.online?'🟢':'🔴')+' الجهاز المرافق: '+
   (s.device.online?'متصل':'غير متصل')+' · الوضع: '+
   (s.device.mode==='device'?'التحكم بالجهاز':'المتصفح');
  const P={waiting:'⏳ بانتظار الربط',paired:'✅ مقترن',expired:'⌛ منتهي',revoked:'🚫 ملغى'};
  const pr=s.device.pairing;
  pairingState.textContent='🔗 كود الاقتران: '+(pr?(P[pr.state]||pr.state)+
   (pr.state==='waiting'?' (ينتهي بعد '+Math.ceil(pr.expires_in/60)+' دقيقة)':'')+
   (pr.device_name?' · '+pr.device_name:''):'لا يوجد — ولّد كوداً للبدء');
  deviceList.innerHTML=(s.device.devices||[]).map(d=>
   '<div style="border:1px solid #334;border-radius:8px;padding:6px;margin:4px 0">'+
   (d.online?'🟢':'🔴')+' <b>'+esc(d.name)+'</b> · '+(P[d.state]||esc(d.state))+
   '<br>📁 المجلدات المسموحة: '+esc((d.allowed_folders||[]).join('، ')||'—')+
   '<br>🛡️ '+esc(s.device.approval_policy||'')+
   (d.state==='paired'?'<br><button class="secondary" onclick="revokeDevice(\''+esc(d.id)+'\')">فصل هذا الجهاز</button>':'')+
   '</div>').join('');}
 log.textContent=JSON.stringify(s.tool_log,null,1);
 tree.textContent=(s.events||[]).map(e=>'• '+e.kind+' '+
  JSON.stringify(e).slice(0,220)).join('\n');
 snaps.textContent=(s.snapshots||[]).map(x=>x.id+' · '+x.path+' · '+x.reason).join('\n')||'لا لقطات بعد';
 if(s.route)routeInfo.textContent='🧭 التوجيه: '+(s.route.tier==='fast'?'نموذج سريع':'نموذج تفكير قوي')+
  ' ('+(s.route.reasons||[]).join('، ')+')'+
  (s.verification?' · التحقق: '+(s.verification.ok?'✅ ناجح':'⚠️ '+(s.verification.issues||[]).join('؛ ')):'');
 soul.value=s.soul;memory.value=s.memory;user.value=s.user;
 skills.textContent=s.skills; cron.textContent=JSON.stringify(s.cron,null,1);
 if(s.scenarios){scQueueList.textContent=(s.scenarios.queue||[])
   .map(i=>'['+i.status+'] '+i.source+' · '+i.task.slice(0,80)).join('\n')||'فارغة';
  scProgress.textContent=(s.scenarios.progress||[])
   .map(e=>'• '+e.kind+' '+(e.role||e.member||e.status||'')).join('\n');}
 if(s.counters){cntSkills.textContent=s.counters.skills;
  cntCron.textContent=s.counters.cron_jobs;
  cntSessions.textContent=s.counters.session_messages;
  cntTools.textContent=s.counters.tool_calls;
  cntQueue.textContent=s.counters.queue_active;
  cntSnaps.textContent=s.counters.snapshots;}
 if(s.memory_meta)memoryMeta.textContent=
  'SOUL '+s.memory_meta.soul_chars+' حرف · MEMORY '+s.memory_meta.memory_chars+
  '/'+s.memory_meta.memory_limit+' · USER '+s.memory_meta.user_chars+
  '/'+s.memory_meta.user_limit+' (تنقيح تلقائي عند الحد)';
 if(s.skills_list)skillsMeta.textContent=
  (s.pending_skills&&s.pending_skills.length?
   '⏳ بانتظار الاعتماد: '+s.pending_skills.join('، ')+'\n':'')+
  s.skills_list.map(x=>'• '+x.name+(x.description?' — '+x.description:'')).join('\n');
 if(s.plugins)pluginsOut.textContent=
  'الحالة: '+(s.plugins.enabled?'مفعّلة بالإعدادات':'معطّلة (الافتراضي الآمن)')+
  '\nملفات متاحة: '+((s.plugins.available||[]).join('، ')||'لا شيء');
 if(s.status)statusOut.textContent=
  'الوضع: '+(s.status.mode==='device'?'💻 التحكم بالجهاز':'🌐 المتصفح (Sandbox)')+
  '\nالجهاز المرافق: '+(s.status.device_online?'🟢 متصل':'🔴 غير متصل')+
  '\nالمجلدات المسموحة: '+(((s.device&&s.device.devices.find(d=>d.online))||{}).allowed_folders||[]).join('، ')+' (تُضبط على الجهاز بـ--allow وتُعرض هنا)'+
  '\nالتوجيه الذكي: '+(s.status.routing_enabled?'مفعّل':'معطّل')+
  (s.route?' · آخر قرار: '+s.route.tier:'')+
  '\nضغط السياق: عند '+s.status.compaction_at_chars+' حرف (75% من '+
  s.status.max_context_chars+')'+
  '\nالتحقق قبل التسليم: '+(s.verification?(s.verification.ok?'✅':'⚠️'):'—')+
  '\nالأدوات ('+s.status.tools.length+'): '+s.status.tools.join('، ');
 if(s.gateway){gwEndpoint.textContent=location.origin+'/v1/chat/completions · '+location.origin+'/v1/models';
  const G={active:'🟢 فعّال',revoked:'🚫 ملغى',expired:'⌛ منتهي'};
  gwTokens.innerHTML=(s.gateway.tokens||[]).map(t=>
   '<div style="border:1px solid #334;border-radius:8px;padding:6px;margin:4px 0">'+
   (G[t.state]||esc(t.state))+' <b>'+esc(t.name)+'</b> <span dir="ltr">'+esc(t.prefix)+'</span>'+
   '<br>الصلاحيات: '+esc((t.scopes||[]).join('، '))+
   (t.last_used?'<br>آخر استخدام: '+new Date(t.last_used*1000).toLocaleString():'')+
   (t.state==='active'?'<br><button class="secondary" onclick="gwRevoke(\''+esc(t.id)+'\')">🚫 إلغاء هذا التوكن</button>':'')+
   '</div>').join('')||'<p style="color:#8fa3c0">لا توكنات بعد — ولّد أول توكن نظام.</p>';
  if(!window.GW_LOADED){window.GW_LOADED=1;const g=s.gateway.settings;
   gwStyle.value=g.style||'';gwDirectives.value=g.directives||'';
   gwRouting.value=g.routing;gwHistory.value=g.history_limit;
   gwSession.value=g.session;gwInjectMemory.checked=!!g.inject_memory;
   gwInjectHistory.checked=!!g.inject_history;}}
 if(s.images){const im=s.images;
  imgModeState.textContent='الوضع الحالي المحفوظ: '+(im.mode==='unrestricted'?
   '🔓 غير مقيّد (قيودنا الأسلوبية مزالة + تنبيه خبير قبل الخطير جداً)':
   '🔒 مقيّد (توجيه آمن صارم)');
  if(!window.IMG_LOADED){window.IMG_LOADED=1;imgMode.value=im.mode;
   imgKind.value=im.provider.kind;imgBaseUrl.value=im.provider.base_url||'';
   imgModel.value=im.provider.model||'';imgSize.value=im.settings.size;
   imgRestrictedStyle.value=im.settings.restricted_style||'';
   imgUnrestrictedStyle.value=im.settings.unrestricted_style||'';
   imgApiKey.placeholder=im.provider.has_key?'•••••••• محفوظ — اتركه فارغاً للإبقاء عليه':'الصق المفتاح هنا';}
  imgProviderState.textContent=im.provider.configured?
   '🟢 مزوّد الصور مضبوط: '+im.provider.kind+' · '+(im.provider.model||'محلي')+
   (im.provider.has_key?' · مفتاح محفوظ 🔑':' · بدون مفتاح'):
   '⚪ مزوّد الصور غير مضبوط: '+im.provider.reason+' — '+im.provider.setup_hint;
  imgGallery.innerHTML=(im.recent||[]).map(x=>
   '<figure style="display:inline-block;margin:6px;max-width:220px;vertical-align:top">'+
   '<img src="'+esc(x.url)+'" alt="" style="width:100%;border-radius:10px;border:1px solid #24365a">'+
   '<figcaption style="color:#8fa3c0;font-size:.8em">'+esc(x.prompt||'')+'<br>'+
   (x.mode==='unrestricted'?'🔓':'🔒')+' '+esc(x.model||'')+' · '+esc(x.path)+
   '</figcaption></figure>').join('');}
 if(s.capabilities){const c=s.capabilities;
  capTeam.textContent=(c.team.members||[]).map(m=>
   (m.enabled?'🟢':'⚪')+' '+m.name+' · خانة '+m.slot+
   (m.skills&&m.skills.length?' · مهارات: '+m.skills.join('، '):'')+
   (m.memory_note?' · ذاكرة خاصة ✓':'')).join('\n');
  if(!window.CAP_LOADED){window.CAP_LOADED=1;
   capTeamJson.value=JSON.stringify(c.team.members,null,1);}
  capLinks.textContent=(c.channels||[]).length?
   c.channels.map(x=>'🟢 '+x.platform+' · '+x.chat_id).join('\n'):
   '⚪ لا قناة مربوطة — ولّد كوداً وأرسله /link من تيليجرام/واتساب';
  capOutbox.textContent=(c.outbox||[]).length?
   '📬 ملخصات/نتائج:\n'+c.outbox.map(x=>'• ['+x.source+'] '+x.text.slice(0,160)).join('\n'):
   '📬 لا ملخصات بعد (نتائج الجدولة/الخلفية تصل هنا وقنواتك المربوطة)';
  if(c.training_jobs&&c.training_jobs.length)
   capOutbox.textContent+='\n🎓 مهام تدريب: '+c.training_jobs.map(j=>j.id+' '+j.kind+' '+j.status).join(' · ');}
 if(s.social){const so=s.social;
  personaOut.textContent='النبرة العامة: '+so.persona.global.preset+
   ' · مسارات مخصصة: '+Object.keys(so.persona.paths||{}).join('، ')+
   ' · نماذج مخصصة: '+Object.keys(so.persona.models||{}).join('، ');
  stkGallery.innerHTML=(so.stickers||[]).map(x=>
   '<figure style="display:inline-block;margin:6px;max-width:150px;vertical-align:top;text-align:center">'+
   '<img src="'+esc(x.url)+'" alt="" style="width:100%;border-radius:12px;border:1px solid #24365a">'+
   '<figcaption style="color:#8fa3c0;font-size:.8em">'+esc(x.emoji)+' '+esc(x.name)+
   '<br>'+esc(x.emotion_label||x.emotion||'')+'</figcaption>'+
   '<button onclick="stkSend(\''+esc(x.id)+'\')">إرسال</button>'+
   '<button class="secondary" onclick="stkDelete(\''+esc(x.id)+'\')">حذف</button></figure>').join('')
   ||'<p style="color:#8fa3c0">لا ستيكرات بعد — اصنع أول ستيكر.</p>';
  stkSends.textContent=(so.sticker_sends||[]).length?
   'آخر الإرسالات:\n'+so.sticker_sends.map(x=>'• '+x.channel+' · '+x.status).join('\n'):'';
  if(so.mood){moodOut.textContent='المزاج الآن: '+so.mood.label+
   (so.mood.remaining_seconds?' · متبقٍ '+so.mood.remaining_seconds+' ثانية':'')+
   ' · مصالحات: '+so.mood.reconciliations+'\n'+so.mood.hint;
   moodEnabled.checked=!!so.mood.enabled;moodMinutes.value=so.mood.duration_minutes;
   moodIntensity.value=so.mood.intensity;}
  if(so.clips){const cp=so.clips.policy;
   clipPolicy.textContent='سياسة المقاطع: '+(cp.enabled?'✅ مفعّلة':'🚫 معطّلة')+
   ' · المصدر: '+cp.source+(cp.locked?' · 🔒 مقفولة من النظام':' · قابلة لتبديلك')+
   '\n'+cp.note+
   ((so.clips.sends||[]).length?'\nآخر الإرسالات: '+so.clips.sends.map(
    x=>'• '+x.channel+' '+x.status).join(' '):'');}
  if(so.sticker_counts_by_emotion)
   stkEmotionOut.textContent='تصنيف مكتبتك بالحالة: '+Object.entries(
    so.sticker_counts_by_emotion).filter(([k,v])=>v).map(
    ([k,v])=>k+':'+v).join(' · ');
  extList.innerHTML=(so.external_links||[]).map(x=>
   '<div style="border:1px solid #334;border-radius:8px;padding:6px;margin:4px 0">🟢 <b>'+
   esc(x.label)+'</b> · ID '+esc(x.id_masked)+' · توكن مشفّر 🔑'+
   ' · نتائج خلفية: '+(x.notify_background?'مفعّلة':'معطّلة')+'</div>').join('')
   ||'<p style="color:#8fa3c0">⚪ لا خدمة مربوطة بعد.</p>';}
 if(s.safety&&!window.SAFETY_LOADED){window.SAFETY_LOADED=1;
  safetyMode.value=s.safety.mode;voiceReply.checked=!!s.safety.voice_reply;
  voiceLang.value=s.safety.voice_lang;
  safetyState.textContent='الوضع المحفوظ: '+(s.safety.mode==='unrestricted'?
   '🔓 غير مقيّد':'🔒 مقيّد');}
 if(s.provider&&!PROVIDERS){PROVIDERS=s.provider;
  const groups={'free':'🆓 مجاني جاهز (بدون مفتاح/حساب)','own-key':'🔑 مفتاحك الخاص','local':'💻 محلي','mock':'تجريبي'};
  provider.innerHTML=Object.entries(groups).map(([cat,label])=>{
   const opts=Object.entries(PROVIDERS.presets).filter(([k,p])=>p.category===cat)
    .map(([k,p])=>'<option value="'+esc(k)+'">'+esc(p.label)+'</option>').join('');
   return opts?'<optgroup label="'+label+'">'+opts+'</optgroup>':''}).join('');
  const pk=PROVIDERS.picker||{};
  unifiedModel.innerHTML=
   '<optgroup label="🆓 مجاني جاهز — ابدأ فوراً">'+(pk.free||[]).map(m=>
    '<option value="free:'+esc(m.model)+'">'+esc(m.label)+'</option>').join('')+'</optgroup>'+
   '<optgroup label="🔑 مفتاحك الخاص">'+(pk.own_key||[]).map(m=>
    '<option value="preset:'+esc(m.provider)+'">'+esc(m.label)+'</option>').join('')+'</optgroup>'+
   '<optgroup label="💻 محلي على جهازك">'+(pk.local||[]).map(m=>
    '<option value="preset:'+esc(m.provider)+'">'+esc(m.label)+'</option>').join('')+'</optgroup>';
  freeFallback.checked=!!pk.free_fallback_enabled;
  pickerNote.textContent=(pk.free&&pk.free[0]?pk.free[0].limits:'');
  if(pk.paths&&pk.paths.path)CURPATH=pk.paths.path;
  renderCatalog();
  loadSlot();}}
let RUN=null,POLL=null,PENDING_CONFIRM=null,RECOG=null,LISTENING=false;
function voiceInit(){
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!SR){voiceState.textContent='⚠️ متصفحك لا يدعم التعرف على الكلام (Web Speech API) — الكتابة تعمل كالمعتاد، والرد الصوتي يعمل إن دعم المتصفح النطق.';
  micBtn.disabled=true;}
 else voiceState.textContent='🎤 اضغط «تحدّث» وتكلّم؛ يظهر كلامك نصاً لتراجعه قبل التنفيذ.';
 if(!window.speechSynthesis)voiceState.textContent+=' ⚠️ النطق غير مدعوم بهذا المتصفح.';}
function toggleMic(){
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!SR){voiceState.textContent='⚠️ التعرف على الكلام غير مدعوم بهذا المتصفح.';return}
 if(LISTENING&&RECOG){RECOG.stop();return}
 RECOG=new SR();RECOG.lang=voiceLang.value;RECOG.interimResults=true;
 RECOG.onstart=()=>{LISTENING=true;micBtn.textContent='⏹ إيقاف الاستماع';
  voiceState.textContent='🎙️ أستمع... تكلّم الآن';};
 RECOG.onresult=e=>{let t='';for(const r of e.results)t+=r[0].transcript;
  task.value=t;};
 RECOG.onerror=e=>{voiceState.textContent='🔴 خطأ صوت: '+e.error+
  (e.error==='not-allowed'?' (اسمح بالميكروفون من إعدادات المتصفح)':'');};
 RECOG.onend=()=>{LISTENING=false;micBtn.textContent='🎤 تحدّث';
  if(task.value)voiceState.textContent='✅ سمعتك — راجع النص ثم اضغط تنفيذ.';};
 RECOG.start();}
function speak(text){
 if(!voiceReply.checked||!window.speechSynthesis||!text)return;
 speechSynthesis.cancel();
 const u=new SpeechSynthesisUtterance(String(text).slice(0,1200));
 u.lang=voiceLang.value;speechSynthesis.speak(u);}
async function saveSafety(){
 const r=await post('/api/safety/settings',{mode:safetyMode.value,
  voice_reply:voiceReply.checked,voice_lang:voiceLang.value});
 if(r.error){safetyState.textContent='🔴 '+r.error;return}
 safetyState.textContent='✅ محفوظ دائماً: '+(r.settings.mode==='unrestricted'?
  '🔓 غير مقيّد (تنبيه خبير + تأكيد قبل الخطير جداً)':'🔒 مقيّد')+
  ' · رد صوتي: '+(r.settings.voice_reply?'مفعّل':'معطّل');}
async function confirmProceed(){
 if(!PENDING_CONFIRM)return;
 const cid=PENDING_CONFIRM;PENDING_CONFIRM=null;confirmBox.style.display='none';
 send(cid);}
function confirmCancel(){PENDING_CONFIRM=null;confirmBox.style.display='none';
 out.textContent='✖ أُلغي الطلب — لم يُنفَّذ شيء.';}
async function send(confirmationId){out.textContent='⏳ جارٍ التنفيذ...';
 const r=await post('/api/chat/start',{task:task.value,
  confirmation_id:confirmationId||null});
 if(r.confirmation_required){PENDING_CONFIRM=r.confirmation_id;
  confirmText.textContent=r.answer;confirmBox.style.display='block';
  out.textContent='⏸️ متوقف بانتظار تأكيدك الصريح — لم يُنفَّذ شيء بعد.';
  speak(r.warning||'قبل التنفيذ، راجع التوضيح وأكّد أو ألغِ.');return}
 if(r.refused){out.textContent=r.answer;speak(r.answer);return}
 if(r.mood_reply){out.textContent=r.answer;speak(r.answer);refresh();return}
 if(r.error){out.textContent='🔴 '+r.error;return}
 RUN=r.run_id; clearInterval(POLL);
 POLL=setInterval(async()=>{const s=await api('/api/chat/status?id='+RUN);
  tree.textContent=(s.events||[]).map(e=>'• '+e.kind+' '+JSON.stringify(e).slice(0,220)).join('\n');
  if(s.route)routeInfo.textContent='🧭 '+(s.route.tier==='fast'?'نموذج سريع':'نموذج تفكير قوي');
  if(s.done){clearInterval(POLL);out.textContent=s.answer||s.error||'';speak(s.answer);RUN=null;refresh();}},500);}
async function stopRun(){if(RUN)await post('/api/chat/stop',{id:RUN});}
async function steerRun(){if(RUN&&task.value)await post('/api/chat/steer',{id:RUN,text:task.value});}
async function rollbackSnap(){const r=await post('/api/snapshots/rollback',{id:snapId.value});
 snaps.textContent=r.result||r.error||''; refresh();}
async function hybridSearch(){const r=await api('/api/search?q='+encodeURIComponent(searchQ.value));
 searchOut.textContent=(r.results||[]).map(x=>'['+(x.source||'fts')+' '+(x.score??'')+'] '+x.content).join('\n');}
async function saveMemory(){await post('/api/memory',
 {soul:soul.value,memory:memory.value,user:user.value}); refresh();}
async function addCron(){await post('/api/cron',
 {name:cronName.value,prompt:cronPrompt.value,
  every_seconds:+cronEvery.value||null,daily_at:cronDaily.value||null}); refresh();}
async function approveSkill(){const r=await post('/api/skills/approve',{name:skillName.value});
 skillsMeta.textContent=r.result||('🔴 '+(r.error||'')); refresh();}
async function saveSkill(){await post('/api/skills',
 {name:skillName.value,description:skillDesc.value,steps:skillSteps.value}); refresh();}
async function deleteSkill(){await post('/api/skills/delete',{name:skillName.value}); refresh();}
async function deleteCron(){await post('/api/cron/delete',{id:cronDeleteId.value}); refresh();}
async function auth(action){
 const r=await post('/api/auth/'+action,{username:authUser.value,password:authPass.value});
 if(r.error){authState.textContent='🔴 '+r.error;return}
 PROVIDERS=null;window.GW_LOADED=window.IMG_LOADED=window.CAP_LOADED=window.SAFETY_LOADED=0;refresh();}
async function setMode(){const r=await post('/api/mode',{mode:modeSel.value});
 if(r.error)deviceState.textContent='🔴 '+r.error; refresh();}
async function pairCode(){const r=await post('/api/pair',{});
 pairOut.textContent=r.error?('🔴 '+r.error):
  '⏳ كود الاقتران بانتظار الربط (صالح ١٠ دقائق، مرة واحدة): '+r.code+
  '\nعلى جهازك شغّل السكربت المرافق الخفيف:\npython3 companion/companion.py pair --server '+location.origin+
  ' --code '+r.code+' --allow <مجلد مسموح>\nثم: python3 companion/companion.py run';
 refresh();}
async function cancelPair(){await post('/api/pair/cancel',{});pairOut.textContent='🚫 أُلغي كود الاقتران المنتظر';refresh();}
async function revokeDevice(id){if(!confirm('فصل هذا الجهاز وإلغاء توكنه فوراً؟'))return;
 await post('/api/devices/revoke',{device_id:id});refresh();}
async function revokeDevices(){if(!confirm('فصل كل الأجهزة وإلغاء أي كود منتظر؟'))return;
 await post('/api/devices/revoke',{});pairOut.textContent='🚫 فُصلت كل الأجهزة';refresh();}
async function clearMemory(which){if(!confirm('مسح '+which+' نهائياً؟'))return;
 await post('/api/data/memory/clear',{which}); refresh();}
async function loadSessions(){const r=await api('/api/data/sessions');
 sessionsOut.textContent=r.error?('🔴 '+r.error):
  'العدد: '+r.count+'\n'+(r.messages||[]).map(m=>'['+m.session+'/'+m.role+'] '+m.content.slice(0,200)).join('\n');}
async function deleteSessions(){if(!confirm('حذف كل سجل الجلسات نهائياً؟'))return;
 const r=await post('/api/data/sessions/delete',{});
 sessionsOut.textContent='حُذفت '+(r.deleted??0)+' رسالة';}
async function exportData(){const r=await api('/api/data/export');
 const blob=new Blob([JSON.stringify(r,null,1)],{type:'application/json'});
 const a=document.createElement('a');a.href=URL.createObjectURL(blob);
 a.download='my-nexus-data.json';a.click();}
async function scQueue(){const r=await post('/api/scenarios/queue',{task:scTask.value});
 scOut.textContent=r.error?('🔴 '+r.error):(r.confirmation_required?('⏸️ '+r.warning+' أكّد من بطاقة المحادثة أولاً'):(r.refused?('🔴 '+r.refused):('🌙 أُضيفت للخلفية: '+r.item.id+' ('+r.item.status+')')));refresh();}
async function scRoles(){scOut.textContent='⏳ أدوار متوازية...';
 const r=await post('/api/scenarios/roles',{task:scTask.value});
 scOut.textContent=r.error?('🔴 '+r.error):(r.results||[]).map(x=>x.label+' ['+x.status+' '+x.seconds+'s]\n'+x.answer).join('\n---\n');refresh();}
async function scTeam(){scOut.textContent='⏳ الفريق يتحاور...';
 const r=await post('/api/scenarios/team',{task:scTask.value});
 scOut.textContent=r.error?('🔴 '+r.error):(r.log||[]).map(x=>'['+x.member+'] '+x.answer).join('\n---\n');refresh();}
async function scLearn(){const r=await post('/api/scenarios/learn',{task:scTask.value});
 scOut.textContent=JSON.stringify(r,null,1);refresh();}
async function scRerun(){const r=await post('/api/scenarios/rerun',{skill:scSkill.value});
 scOut.textContent=r.answer||('🔴 '+(r.error||''));refresh();}
async function scData(){const r=await post('/api/scenarios/data',
 {topic:scTopic.value||'عام',kind:scKind.value,count:20});
 scOut.textContent=JSON.stringify(r,null,1);refresh();}
async function scTokens(){const r=await api('/api/scenarios/tokens');
 scOut.textContent=JSON.stringify(r,null,1);}
async function gwCreate(){const scopes=[];
 if(gwScopeChat.checked)scopes.push('chat');
 if(gwScopeModels.checked)scopes.push('models');
 if(gwScopeMemory.checked)scopes.push('memory');
 if(gwScopeAgent.checked)scopes.push('agent');
 if(gwScopeImages.checked)scopes.push('images');
 const r=await post('/api/gateway/tokens',{name:gwName.value,scopes:scopes,
  expires_days:+gwDays.value||null});
 gwNew.textContent=r.error?('🔴 '+r.error):
  '⚠️ انسخه الآن — يظهر مرة واحدة فقط ولا يُحفظ نصه:\n'+r.token+
  '\n\ncurl '+location.origin+'/v1/chat/completions -H "Authorization: Bearer '+r.token+
  '" -H "Content-Type: application/json" -d \'{"model":"nexus-auto","messages":[{"role":"user","content":"هلا"}]}\'';
 refresh();}
async function gwRevoke(id){if(!confirm('إلغاء هذا التوكن فوراً؟ أي تطبيق يستخدمه سيتوقف.'))return;
 await post('/api/gateway/tokens/revoke',{id:id});gwNew.textContent='🚫 أُلغي التوكن';refresh();}
async function gwSaveSettings(){const r=await post('/api/gateway/settings',
 {style:gwStyle.value,directives:gwDirectives.value,routing:gwRouting.value,
  history_limit:+gwHistory.value||0,session:gwSession.value||'last',
  inject_memory:gwInjectMemory.checked,inject_history:gwInjectHistory.checked});
 gwOut.textContent=r.error?('🔴 '+r.error):'✅ حُفظ — يُحقن الأسلوب والذاكرة بكل طلب API قادم';}
let IMG_CONFIRM=null;
async function imgSaveMode(){const r=await post('/api/safety/settings',
 {mode:imgMode.value,voice_reply:voiceReply.checked,voice_lang:voiceLang.value});
 if(r.error){imgOut.textContent='🔴 '+r.error;return}
 safetyMode.value=imgMode.value;
 imgOut.textContent='✅ الوضع محفوظ دائماً: '+(imgMode.value==='unrestricted'?'🔓 غير مقيّد':'🔒 مقيّد');
 refresh();}
async function imgGenerate(confirmationId){imgOut.textContent='⏳ جارٍ توليد الصورة...';
 const r=await post('/api/images/generate',{prompt:imgPrompt.value,
  size:imgSize.value,n:+imgN.value||1,confirmation_id:confirmationId||null});
 if(r.error){imgOut.textContent='🔴 '+(r.error.message||r.error);return}
 const nx=r.nexus||{};
 if(nx.confirmation_required){IMG_CONFIRM=nx.confirmation_id;
  imgConfirmText.textContent=nx.message;imgConfirmBox.style.display='block';
  imgOut.textContent='⏸️ متوقف بانتظار تأكيدك الصريح — لم تُولَّد صورة بعد.';return}
 imgOut.textContent='✅ وُلّدت '+(r.data||[]).length+' صورة · الوضع: '+
  (nx.mode==='unrestricted'?'🔓 غير مقيّد':'🔒 مقيّد')+' · '+nx.model+
  '\n'+nx.provider_policy+'\n'+nx.disclaimer;refresh();}
function imgConfirmProceed(){if(!IMG_CONFIRM)return;const cid=IMG_CONFIRM;
 IMG_CONFIRM=null;imgConfirmBox.style.display='none';imgGenerate(cid);}
function imgConfirmCancel(){IMG_CONFIRM=null;imgConfirmBox.style.display='none';
 imgOut.textContent='✖ أُلغي الطلب — لم تُولَّد صورة.';}
async function imgSaveSettings(){const r=await post('/api/images/settings',
 {kind:imgKind.value,base_url:imgBaseUrl.value,model:imgModel.value,
  api_key:imgApiKey.value,clear_key:imgClearKey.checked,size:imgSize.value,
  restricted_style:imgRestrictedStyle.value,
  unrestricted_style:imgUnrestrictedStyle.value});
 if(r.error){imgSettingsOut.textContent='🔴 '+r.error;return}
 imgApiKey.value='';
 imgSettingsOut.textContent=r.provider.configured?
  '✅ حُفظ دائماً — المزوّد مضبوط ('+r.provider.kind+' · '+(r.provider.model||'محلي')+')':
  '⚠️ حُفظ، لكن المزوّد غير مكتمل: '+r.provider.reason+'\n'+r.provider.setup_hint;
 window.IMG_LOADED=0;refresh();}
async function imgTest(){imgSettingsOut.textContent='⏳ فحص حقيقي لمزوّد الصور...';
 const r=await post('/api/images/test',{});
 imgSettingsOut.textContent=r.error&&!r.ok?('🔴 '+r.error):
  ((r.ok?'🟢 مزوّد الصور يرد':'🔴 لا يرد')+' · '+r.kind+
   (r.latency_ms!=null?' · '+r.latency_ms+'ms':'')+(r.note?'\n'+r.note:''));}

let CAP_CONFIRM=null;
async function capCall(path,data){const r=await post(path,data);
 if(r.confirmation_required){CAP_CONFIRM={path,data,cid:r.confirmation_id};
  capOut.textContent=r.answer+'\n\n⏸️ اضغط تأكيد للمتابعة أو تجاهل للإلغاء.';
  if(confirm(r.warning+'\n\nمتابعة صريحة؟')){const c=CAP_CONFIRM;CAP_CONFIRM=null;
   return capCall(c.path,{...c.data,confirmation_id:c.cid});}
  CAP_CONFIRM=null;return{cancelled:true};}
 return r;}
async function capSaveTeam(){try{const members=JSON.parse(capTeamJson.value);
 const r=await post('/api/capabilities/team',{members});
 capOut.textContent=r.error?('🔴 '+r.error):'✅ حُفظ الفريق ('+r.members.length+' بوت)';refresh();}
 catch(e){capOut.textContent='🔴 JSON غير صالح: '+e.message}}
async function capRunTeam(){capOut.textContent='⏳ الفريق يخطط وينفذ ويراجع...';
 const r=await capCall('/api/capabilities/team/run',{task:scTask.value});
 if(r.cancelled)return;
 capOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  (r.log||[]).map(x=>'['+x.member+'] '+x.answer).join('\n---\n'));refresh();}
async function capSplit(){capOut.textContent='⏳ تقسيم وتنفيذ وتسليم...';
 const r=await capCall('/api/capabilities/split',
  {task:scTask.value,mode:capSplitMode.value});
 if(r.cancelled)return;
 capOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  '✅ التسليم: '+r.deliverable+(r.cached?' (من الكاش — صفر توكنات)':'')+
  '\n'+(r.deliverable_text||''));refresh();}
async function capExport(){const r=await post('/api/capabilities/sync/export',{});
 capBundle.value=JSON.stringify(r);capOut.textContent='✅ حزمة سياق جاهزة (بلا مفاتيح/توكنات) — انسخها للجهاز/السحابة الأخرى.';}
async function capImport(){if(!confirm('استيراد الحزمة يطبّق الذاكرة والمهارات والفريق على مساحتك. متابعة صريحة؟'))return;
 try{const r=await post('/api/capabilities/sync/import',
  {bundle:JSON.parse(capBundle.value),confirm:true});
  capOut.textContent=r.error?('🔴 '+r.error):('✅ طُبّق: '+(r.applied||[]).join('، '));refresh();}
 catch(e){capOut.textContent='🔴 JSON غير صالح: '+e.message}}
async function capLinkCode(){const r=await post('/api/capabilities/channels/code',{});
 capOut.textContent=r.error?('🔴 '+r.error):('📱 '+r.how+'\nصالح ١٠ دقائق ولمرة واحدة. بعد الربط، رسائلك من تلك المحادثة فقط تصل وكيلك.');}
async function capUnlink(){if(!confirm('فصل كل قنوات تيليجرام/واتساب؟'))return;
 const r=await post('/api/capabilities/channels/unlink',{});
 capOut.textContent='🚫 فُصلت '+(r.removed??0)+' قناة';refresh();}
async function capTrain(){const r=await post('/api/capabilities/training/prepare',
 {files:capTrainFiles.value.split(',').map(x=>x.trim()).filter(Boolean),
  kind:capTrainKind.value,consent:capTrainConsent.checked});
 capOut.textContent=r.error?('🔴 '+r.error):
  '✅ بيانات جاهزة: '+r.examples+' مثال · '+r.dataset+' · مهمة '+r.id;
 if(r.id)capJobId.value=r.id;refresh();}
async function capTrainScript(){const r=await post('/api/capabilities/training/script',
 {job_id:capJobId.value});
 capOut.textContent=r.error?('🔴 '+r.error):JSON.stringify(r,null,1);}
async function capEval(){capOut.textContent='⏳ تقييم فعلي على نموذجك المضبوط...';
 const r=await post('/api/capabilities/training/eval',{job_id:capJobId.value,sample:5});
 capOut.textContent=r.error?('🔴 '+r.error):JSON.stringify(r.job.eval,null,1)+'\n'+r.note;refresh();}

let STK_CONFIRM=null,STK_PENDING=null;
async function personaSave(){const scope=personaScope.value;
 const entry={preset:personaPreset.value,custom:personaCustom.value};
 let data={};
 if(scope==='global')data={global:entry};
 else if(scope==='model')data={models:{[personaModel.value]:entry}};
 else data={paths:{[scope]:entry}};
 const r=await post('/api/persona',data);
 personaOut.textContent=r.error?('🔴 '+r.error):
  '✅ حُفظت الشخصية ('+scope+' ← '+personaPreset.value+') وتنطبق على المحادثات والستيكرات.';refresh();}
async function stkCreate(confirmationId){const r=await post('/api/stickers/create',
 {kind:'text',text:stkText.value,emoji:stkEmoji.value,bg:stkBg.value,
  confirmation_id:confirmationId||null});
 if(r.confirmation_required){STK_CONFIRM=r.confirmation_id;STK_PENDING='create';
  stkConfirmText.textContent=r.answer;stkConfirmBox.style.display='block';return}
 stkOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  '✅ صُنع الستيكر وحُفظ بمكتبتك المعزولة — أرسله من المعرض.');refresh();}
async function stkGenerate(confirmationId){stkOut.textContent='⏳ توليد صورة الستيكر...';
 const r=await post('/api/stickers/create',{kind:'generate',prompt:stkText.value,
  emoji:stkEmoji.value,confirmation_id:confirmationId||null});
 if(r.confirmation_required){STK_CONFIRM=r.confirmation_id;STK_PENDING='generate';
  stkConfirmText.textContent=r.answer;stkConfirmBox.style.display='block';return}
 stkOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  '✅ وُلّد الستيكر وحُفظ بمكتبتك.');refresh();}
function stkConfirmProceed(){if(!STK_CONFIRM)return;const cid=STK_CONFIRM,p=STK_PENDING;
 STK_CONFIRM=null;STK_PENDING=null;stkConfirmBox.style.display='none';
 if(p==='generate')stkGenerate(cid);else stkCreate(cid);}
function stkConfirmCancel(){STK_CONFIRM=null;STK_PENDING=null;
 stkConfirmBox.style.display='none';stkOut.textContent='✖ أُلغي — لم يُصنع ستيكر.';}
async function stkSend(id){const r=await post('/api/stickers/send',
 {sticker_id:id,channel:stkChannel.value});
 stkOut.textContent=r.error?('🔴 '+r.error):
  '✅ أُرسل الستيكر إلى '+r.channel+'.';refresh();}
async function stkAiSend(){const r=await post('/api/stickers/ai-send',
 {channel:stkChannel.value});
 stkOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  '✨ أرسل الذكاء ستيكر بنبرة '+r.persona.label+' إلى '+r.channel+'.');refresh();}
async function stkDelete(id){if(!confirm('حذف هذا الستيكر من مكتبتك؟'))return;
 await post('/api/stickers/delete',{sticker_id:id});refresh();}
async function extLink(){const r=await post('/api/external/link',
 {service:extService.value,token:extToken.value,external_id:extId.value,
  target_id:extTarget.value,notify_background:extNotify.checked});
 extToken.value='';extId.value='';extTarget.value='';
 extOut.textContent=r.error?('🔴 '+r.error):
  '✅ رُبطت '+r.link.label+' — التوكن والـID مشفّران ولا يظهران أبداً.';refresh();}
async function extTest(){extOut.textContent='⏳ فحص حقيقي للربط...';
 const r=await post('/api/external/test',{service:extService.value});
 extOut.textContent=r.error?('🔴 '+r.error):
  ((r.ok?'🟢 الربط يعمل':'🔴 الربط لا يعمل')+' · '+r.service+
   (r.bot_name?' · '+r.bot_name:'')+' · '+r.latency_ms+'ms');}
async function extUnlink(){if(!confirm('فصل هذه الخدمة وحذف توكنها المشفّر؟'))return;
 const r=await post('/api/external/unlink',{service:extService.value});
 extOut.textContent=r.error?('🔴 '+r.error):'🚫 فُصلت الخدمة وحُذف ربطها.';refresh();}
async function moodSave(){const r=await post('/api/mood/settings',
 {enabled:moodEnabled.checked,duration_minutes:+moodMinutes.value||5,
  intensity:moodIntensity.value});
 moodOut.textContent=r.error?('🔴 '+r.error):'✅ حُفظت إعدادات المزاج: '+r.mood.label;refresh();}
async function moodReconcile(){const r=await post('/api/mood/reconcile',{});
 moodOut.textContent=r.error?('🔴 '+r.error):r.answer;refresh();}
async function stkEmotionSend(){const r=await post('/api/stickers/ai-send',
 {channel:stkChannel.value,emotion:stkEmotion.value||null,
  context:stkContext.value});
 stkOut.textContent=r.error?('🔴 '+r.error):(r.refused||r.confirmation_required?r.answer:
  '✨ ستيكر '+r.emotion.label+' ('+r.emotion_source+') أُرسل إلى '+r.channel+
  (r.reused_from_library?' — أُعيد استخدام مكتبتك المصنّفة':' — وُلّد وحُفظ مصنّفاً')+'.');
 refresh();}
async function stkSystemPack(){const r=await post('/api/stickers/system-pack',{});
 stkOut.textContent=r.error?('🔴 '+r.error):
  '📦 حزمة النظام: أُنشئ '+r.created.length+' وأُعيد استخدام '+r.reused.length+
  ' — مصنّفة بالحالة بمكتبتك.';refresh();}
async function stkByEmotion(){const r=await post('/api/stickers/by-emotion',
 {emotion:stkEmotion.value||null});
 stkEmotionOut.textContent=r.error?('🔴 '+r.error):
  Object.entries(r.counts_by_emotion).filter(([k,v])=>v).map(
   ([k,v])=>k+': '+v).join('\n')||'لا ستيكرات بعد.';}
let CLIP_CONFIRM=null;
async function clipSend(){const confirmationId=CLIP_CONFIRM;const r=await post('/api/clips/send',
 {clip_url:clipUrl.value,clip_path:clipPath.value,caption:clipCaption.value,
  channel:clipChannel.value,confirmation_id:confirmationId||null});
 if(r.confirmation_required){CLIP_CONFIRM=r.confirmation_id;
  clipOut.textContent=r.answer+'\nاضغط الإرسال مرة أخرى للتأكيد الصريح.';
  clipUrl.dataset.confirm='1';return}
 if(CLIP_CONFIRM&&confirmationId)CLIP_CONFIRM=null;
 clipOut.textContent=r.error?('🔴 '+r.error):(r.refused?r.answer:
  '✅ أُرسل المقطع عبر '+r.channel+' ('+r.render+') دون تحميل/تشغيل بالمتصفح.');refresh();}
async function clipToggle(){const cur=clipPolicy.textContent.includes('✅ مفعّلة');
 const r=await post('/api/clips/preference',{enabled:!cur});
 clipOut.textContent=r.error?('🔴 '+r.error):
  '✅ تفضيلك الآن: '+(r.policy.enabled?'مفعّل':'معطّل');refresh();}
voiceInit();refresh();
</script></html>"""


def make_handler(agent, profile, scheduler, token=None, config=None,
                 tenants=None, bridge=None):
    _tenant_agents = {}
    if agent is not None and profile is not None:
        agent.safety_mode_getter = lambda d=profile.dir: \
            sm.SafetySettings(d).load()["mode"]
    _runs = {}  # run_id -> {owner, agent, done, answer, error}
    _tool_approvals = {}  # approval_id -> (fingerprint, expires)
    _runs_lock = threading.Lock()
    _engines = {}

    def scenario_engine(agent, profile, tenant):
        key = tenant.user_id if tenant else "owner"
        if key not in _engines:
            from .scenarios import ScenarioEngine
            _engines[key] = ScenarioEngine(agent, profile.dir)
        # Results go to the owner's outbox + linked Telegram/WhatsApp/
        # Discord automatically, even after the user leaves the UI
        # (worker/daemon process must stay alive — honest limit).
        _engines[key].queue.notify = soc.background_notify(
            tenant if tenant is not None else profile)
        return _engines[key]

    def tenant_agent(tenant):
        if tenant.user_id not in _tenant_agents:
            from .agent import Agent
            from .bridge import build_tenant_registry
            _tenant_agents[tenant.user_id] = Agent(
                ps.provider_for_slot(tenant.config, 'main'),
                build_tenant_registry(tenant, bridge),
                memory=tenant.memory, skills=tenant.skills,
                subagent_provider=ps.provider_for_slot(tenant.config, 'subagent'),
                summarizer_provider=ps.provider_for_slot(tenant.config, 'summarizer'),
                fast_provider=ps.provider_for_slot(tenant.config, 'summarizer'),
                safety_mode_getter=lambda d=tenant.dir:
                    sm.SafetySettings(d).load()["mode"])
            # Tenant cron must actually run while the web server lives
            # (previously only the owner-profile scheduler was started).
            tenant.scheduler.start(
                _tenant_agents[tenant.user_id],
                notify=soc.background_notify(tenant))
        return _tenant_agents[tenant.user_id]

    class Handler(BaseHTTPRequestHandler):
        timeout = 60  # per socket op: bounds slowloris, long-poll safe

        def log_message(self, *args):
            pass  # never log requests (they may carry keys in bodies)

        def _auth_ok(self):
            return not token or hmac.compare_digest(
                self.headers.get("Authorization", ""), f"Bearer {token}")

        def _is_https(self):
            # Behind the production reverse proxy (Caddy/nginx) the app
            # itself speaks plain HTTP on loopback; trust the forwarded
            # scheme, and in production mode assume HTTPS termination.
            return (self.headers.get("X-Forwarded-Proto") == "https"
                    or os.environ.get("NEXUS_ENV") == "production")

        def _hsts(self):
            if self._is_https():
                self.send_header("Strict-Transport-Security",
                                 "max-age=31536000; includeSubDomains")

        def _cors(self):
            # No Allow-Credentials: cookie auth stays same-origin only.
            # Bearer/android-client calls may read responses cross-origin.
            # Preflight requests never carry Authorization/X-Nexus-Client
            # themselves; they only list them in
            # Access-Control-Request-Headers, so check that too or the
            # browser blocks the real request before it is sent.
            requested = (self.headers.get(
                "Access-Control-Request-Headers") or "").lower()
            if (self.headers.get("Authorization", "").startswith("Bearer ")
                    or self.headers.get("X-Nexus-Client") == "android"
                    or "x-nexus-client" in requested
                    or "authorization" in requested):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers",
                                 "Authorization, Content-Type, X-Nexus-Client, X-LLM-Api-Key")
                self.send_header("Access-Control-Allow-Methods",
                                 "GET, POST, PATCH, DELETE, OPTIONS")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def _session_token(self):
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                return auth[7:]
            for part in (self.headers.get("Cookie") or "").split(";"):
                if part.strip().startswith("nexus_session="):
                    return part.strip().split("=", 1)[1]
            return ""

        def _tenant(self):
            return tenants.authenticate(self._session_token()) if tenants else None

        def _gateway_auth(self):
            """System API token -> (owner, config, agent, token_record).

            Multi-tenant: owner is found by token hash under users/<id>/,
            so the token reaches only its owner's memory/keys/settings.
            Single-owner: tokens live in the profile dir. None = refused."""
            token = self._session_token()
            if tenants:
                user_id, rec = gw.find_token_owner(tenants.root, token)
                if not user_id:
                    return None
                try:
                    tenant = tenants.tenant(user_id)
                except KeyError:
                    return None
                return tenant, tenant.config, tenant_agent(tenant), rec
            if profile is None:
                return None
            rec = gw.TokenStore(profile.dir).authenticate(token)
            if not rec:
                return None
            return profile, config, agent, rec

        def _gateway_error(self, e):
            # OpenAI-shaped error; message already redacted by _json too.
            self._json({"error": {"message": str(e), "type": e.code,
                                  "code": e.code}}, e.status)

        def _ctx(self):
            """(agent, profile, scheduler, config, tenant) for this request.
            Multi-tenant: everything derives from the session's user_id."""
            tenant = self._tenant()
            if tenant is None:
                return agent, profile, scheduler, config, None
            return (tenant_agent(tenant), tenant, tenant.scheduler,
                    tenant.config, tenant)

        def _origin_ok(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True  # curl / same-origin form posts
            # Bearer tokens are not ambient credentials (no CSRF), and
            # the Android app logs in cross-origin with body credentials
            # receiving its session token in the response only.
            if self.headers.get("Authorization", "").startswith("Bearer "):
                return True
            if self.headers.get("X-Nexus-Client") == "android":
                return True
            host = self.headers.get("Host", "")
            return urlparse(origin).netloc == host

        def _json(self, data, code=200):
            # Errors are redacted centrally: no secret in any response.
            if isinstance(data, dict) and "error" in data:
                from .security import redact
                if isinstance(data["error"], dict):
                    err = dict(data["error"])
                    err["message"] = redact(str(err.get("message", "")))[:500]
                    data = {**data, "error": err}
                else:
                    data = {**data, "error": redact(str(data["error"]))[:500]}
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self._cors()
            self._hsts()
            self.end_headers()
            self.wfile.write(body)

        def _hot_swap(self):
            ag, _pr, _sc, cfg, _t = self._ctx()
            if cfg is not None:
                ag.set_providers(
                    main=ps.provider_for_slot(cfg, "main"),
                    subagent=ps.provider_for_slot(cfg, "subagent"),
                    summarizer=ps.provider_for_slot(cfg, "summarizer"))


        def _bridge_auth_ok(self):
            expected = os.environ.get("BRIDGE_API_KEY", "")
            if len(expected) < 32:
                return None  # disabled: never falls open
            presented = self.headers.get("Authorization", "")
            presented = presented[7:] if presented.startswith("Bearer ") \
                else self.headers.get("X-Bridge-Api-Key", "")
            return bool(presented) and hmac.compare_digest(
                presented, expected)

        def _bridge_call_model(self, args):
            provider = ps.provider_for_slot(config, "main") if config \
                else agent.provider
            return provider.chat(args["messages"])

        def _private_bridge(self, path, data):
            from .security import redact as _redact
            auth = self._bridge_auth_ok()
            if auth is None:
                return self._json({"ok": False, "error": "bridge disabled"}, 503)
            if not auth:
                return self._json({"ok": False, "error": "unauthorized"}, 401)
            action = path.rsplit("/", 1)[-1]
            try:
                if action == "status":
                    from .safe_browser import playwright_status
                    from .safe_python import jail_status
                    return self._json({"ok": True, "bridge": "configured",
                        "localFallbackReady": True, "factory": True,
                        "browser": {"fetch": True,
                                    "render": playwright_status()},
                        "pythonJail": jail_status(),
                        "telegram": {"configured": bool(
                            os.environ.get("TELEGRAM_BOT_TOKEN")
                            and os.environ.get("TELEGRAM_OWNER_IDS"))}})
                if action == "metrics":
                    from .metrics import metrics_snapshot
                    return self._json({"ok": True, **metrics_snapshot()})
                if action == "doc":
                    return self._json({"ok": True, "doc": {"endpoints": [
                        "GET /api/private/bridge/status",
                        "POST /api/private/bridge/ask {prompt}",
                        "POST /api/private/bridge/factory {prompt}",
                        "POST /api/private/bridge/browser {url}",
                        "POST /api/private/bridge/python {code}",
                        "POST /api/private/bridge/test {}"],
                        "auth": "Bearer BRIDGE_API_KEY (env, >=32)"}})
                if action in ("ask", "chat", "factory", "miracle"):
                    prompt = str(data.get("prompt") or data.get("task") or "")
                    if not prompt.strip() or len(prompt) > 8000:
                        return self._json({"ok": False,
                                           "error": "prompt required"}, 400)
                    from . import seed_skills as seed_mod
                    selected = seed_mod.select_skills(
                        prompt, seed_mod.load_seed_skills(), limit=4)
                    if action in ("factory", "miracle"):
                        from .factory import run_factory_pipeline
                        result = run_factory_pipeline(
                            user_id="private-bridge", prompt=prompt,
                            capabilities=[{
                                "capability_name": x["name"],
                                "description": x["description"]}
                                for x in selected],
                            call_model=self._bridge_call_model)
                        if not result["ok"]:
                            return self._json(
                                {"ok": False, "blocked": result["blocked"],
                                 "error": result["error"]},
                                result.get("status", 403))
                        return self._json({"ok": True,
                            "mode": "miracle" if action == "miracle"
                            else "factory",
                            "stages": result["stages"],
                            "answer": result["reply"],
                            "selected_skills": [x["name"] for x in selected]})
                    result = legendary.run_app_legendary_engine(
                        user_id="private-bridge", prompt=prompt,
                        skills=[{"name": x["name"], "source_tag": "seed",
                                 "skill_markdown":
                                     x["skill"]["skill_markdown"]}
                                for x in selected],
                        call_model=self._bridge_call_model)
                    if not result["ok"]:
                        return self._json(
                            {"ok": False, "blocked": result["blocked"],
                             "error": result["message"]},
                            result.get("status", 403))
                    return self._json({"ok": True, "answer": result["reply"],
                        "selected_skills": [x["name"] for x in selected]})
                if action == "browser":
                    from .safe_browser import safe_browse, SafeBrowserError
                    try:
                        return self._json(safe_browse(
                            str(data.get("url") or ""),
                            mode="render" if data.get("mode") == "render"
                            else "fetch"))
                    except SafeBrowserError as e:
                        return self._json({"ok": False, "code": e.code,
                                           "error": str(e)}, e.status)
                if action == "python":
                    from .safe_python import (run_safe_python,
                                              JailUnavailableError)
                    try:
                        result = run_safe_python(
                            data.get("code"),
                            timeout=int(data.get("timeout") or 10))
                    except JailUnavailableError as e:
                        return self._json({"ok": False,
                            "code": "jail_unavailable",
                            "error": str(e)}, 503)
                    except ValueError as e:
                        return self._json({"ok": False, "error": str(e)},
                                          getattr(e, "status", 400))
                    return self._json({"ok": result["ok"], **result})
                if action == "test":
                    from .safe_python import run_safe_python
                    from .safe_browser import safe_fetch, SafeBrowserError
                    checks = {}
                    try:
                        py = run_safe_python("print(6*7)")
                        checks["pythonJail"] = {
                            "ok": py["ok"] and py["output"] == "42",
                            "jail": py["jail"]}
                    except Exception as e:
                        checks["pythonJail"] = {"ok": False,
                                                "error": _redact(str(e))}
                    try:
                        safe_fetch("http://169.254.169.254/latest/meta-data/")
                        checks["ssrf"] = {"ok": False}
                    except SafeBrowserError as e:
                        checks["ssrf"] = {"ok": e.code == "ssrf"}
                    checks["factory"] = {"ok": True}
                    return self._json({
                        "ok": all(c.get("ok") for c in checks.values()),
                        "checks": checks})
                return self._json({"ok": False, "error": "unknown bridge "
                                   "action"}, 404)
            except Exception as e:
                return self._json({"ok": False,
                                   "error": _redact(str(e))[:300]}, 500)


        def _hands_route(self, path, data, agent, profile, tenant):
            """Workspace hands: per-user sandbox, no raw shell.
            Identity/workspace derive from the session profile only."""
            from .security import redact as _redact
            try:
                if path == "/api/health/snapshot":
                    from .safe_python import jail_status
                    from .safe_browser import playwright_status
                    from .seed_skills import verify_seed_skills
                    from .metrics import metrics_snapshot
                    return self._json({
                        "ok": True, "service": "nexus-agent-os",
                        "db": "connected" if os.environ.get(
                            "DATABASE_URL") else "local",
                        "factory": True, "miracle": True,
                        "browser": {"fetch": True,
                                    "render": playwright_status(),
                                    "ssrf": "public-only pinned-IP"},
                        "pythonJail": jail_status(),
                        "seedSkills": verify_seed_skills(),
                        "bridge": {"configured": len(os.environ.get(
                            "BRIDGE_API_KEY", "")) >= 32},
                        "telegram": {"configured": bool(
                            os.environ.get("TELEGRAM_BOT_TOKEN")
                            and os.environ.get("TELEGRAM_OWNER_IDS"))},
                        "mcp": {"allowlistHosts": len([
                            h for h in os.environ.get(
                                "MCP_ALLOWLIST", "").split(",")
                            if h.strip()])},
                        "metrics": metrics_snapshot()})
                if path == "/api/errors/memory":
                    from .error_memory import ErrorMemory
                    return self._json({"ok": True, "errors":
                        ErrorMemory(profile.dir).recall(10)})
                if path == "/api/errors/memory/clear":
                    from .error_memory import ErrorMemory
                    ErrorMemory(profile.dir).clear()
                    return self._json({"ok": True})
                if path == "/api/miracle/metrics":
                    from .metrics import metrics_snapshot
                    return self._json({"ok": True, **metrics_snapshot()})
                if path == "/api/miracle":
                    from .factory import run_factory_pipeline
                    from .seed_skills import (select_skills,
                                              load_seed_skills)
                    from .feedback_learning import FeedbackLearning
                    prompt = str(data.get("prompt")
                                 or data.get("task") or "")
                    selected = select_skills(prompt, load_seed_skills(),
                                             limit=4)
                    provider = agent.provider
                    result = run_factory_pipeline(
                        user_id=tenant.user_id if tenant else "owner",
                        prompt=prompt,
                        learned_rules=[{"learned_rule": r} for r in
                            FeedbackLearning(profile.dir).recall(prompt)],
                        capabilities=[{
                            "capability_name": x["name"],
                            "description": x["description"]}
                            for x in selected],
                        call_model=lambda a: provider.chat(a["messages"]))
                    if not result["ok"]:
                        return self._json(
                            {"ok": False, "blocked": result["blocked"],
                             "error": result["error"]},
                            result.get("status", 403))
                    return self._json({"ok": True, "mode": "miracle",
                        "stages": result["stages"],
                        "answer": result["reply"],
                        "selected_skills": [x["name"] for x in selected]})
                if path == "/api/browser/fetch":
                    from .safe_browser import safe_browse, SafeBrowserError
                    try:
                        return self._json(safe_browse(
                            str(data.get("url") or ""),
                            mode="render" if data.get("mode") == "render"
                            else "fetch"))
                    except SafeBrowserError as e:
                        return self._json({"ok": False, "code": e.code,
                                           "error": str(e)}, e.status)
                if path == "/api/python/run":
                    from .safe_python import (run_safe_python,
                                              JailUnavailableError)
                    try:
                        result = run_safe_python(
                            data.get("code"), work_dir=profile.workspace,
                            timeout=int(data.get("timeout") or 10))
                    except JailUnavailableError as e:
                        return self._json({"ok": False,
                            "code": "jail_unavailable",
                            "error": str(e)}, 503)
                    except ValueError as e:
                        return self._json({"ok": False, "error": str(e)},
                                          getattr(e, "status", 400))
                    return self._json({"ok": result["ok"], **result})
                if path == "/api/skills/seed":
                    from .seed_skills import seed_skills_into
                    return self._json({"ok": True, **seed_skills_into(
                        profile.dir / "skills")})
                if path == "/api/skills/select":
                    from .seed_skills import select_skills, load_seed_skills
                    own = [{"name": sk.name,
                            "description": sk.description,
                            "skill_markdown": sk.body()}
                           for sk in profile.skills.list_skills()]
                    pool = own or load_seed_skills()
                    selected = select_skills(
                        str(data.get("prompt") or ""), pool,
                        limit=int(data.get("limit") or 4))
                    return self._json({"ok": True, "selected": [
                        {"name": x["name"], "score": x["score"],
                         "description": x["description"]}
                        for x in selected]})
                # /api/tools/call — fixed whitelist, terminal/shell absent
                tool = str(data.get("tool") or "")
                args = data.get("args") or {}
                allowed = {"calculator", "file_list", "file_read",
                           "file_write", "file_delete", "code_search",
                           "python_run", "browser_fetch"}
                if tool not in allowed:
                    return self._json({"ok": False,
                        "error": f"unknown tool: {_redact(tool)[:60]}"}, 400)
                if tool in ("file_write", "file_delete", "python_run"):
                    # Miracle-execution approval: one-time, bound to
                    # this user + tool + args, 10 minutes, isolated.
                    import hashlib as _hl
                    import time as _time
                    owner = tenant.user_id if tenant else "owner"
                    fp = _hl.sha256(
                        f"{owner}\n{tool}\n"
                        f"{json.dumps(args, sort_keys=True)}"
                        .encode()).hexdigest()
                    from .metrics import prune_expired
                    prune_expired(_tool_approvals)
                    approval_id = str(data.get("approval_id") or "")
                    entry = _tool_approvals.pop(approval_id, None)
                    if not entry or entry[0] != fp or \
                            entry[1] < _time.time():
                        new_id = uuid.uuid4().hex
                        _tool_approvals[new_id] = (fp, _time.time() + 600)
                        return self._json({
                            "ok": False, "approval_required": True,
                            "approval_id": new_id, "tool": tool,
                            "expires_in_sec": 600,
                            "message": "راجع شخص خبير رجاءً قبل تنفيذ "
                                       "هذا الأمر — أعد الإرسال بنفس "
                                       "approval_id للتأكيد"}, 409)
                registry = agent.registry
                if tool == "python_run":
                    from .safe_python import (run_safe_python,
                                              JailUnavailableError)
                    try:
                        result = run_safe_python(
                            args.get("code"), work_dir=profile.workspace,
                            timeout=int(args.get("timeout") or 10))
                    except JailUnavailableError as e:
                        return self._json({"ok": False,
                            "code": "jail_unavailable",
                            "error": str(e)}, 503)
                    return self._json({"ok": result["ok"], "tool": tool,
                                       "result": result})
                if tool == "browser_fetch":
                    from .safe_browser import safe_browse, SafeBrowserError
                    try:
                        result = safe_browse(
                            str(args.get("url") or ""),
                            mode="render" if args.get("mode") == "render"
                            else "fetch")
                    except SafeBrowserError as e:
                        return self._json({"ok": False, "code": e.code,
                                           "error": str(e)}, e.status)
                    return self._json({"ok": True, "tool": tool,
                                       "result": result})
                if tool == "file_list":
                    root = profile.workspace.resolve()
                    target = (root / str(args.get("path") or ".")).resolve()
                    if target != root and root not in target.parents:
                        return self._json({"ok": False, "error":
                                           "path escapes workspace"}, 403)
                    entries = [{"name": e.name,
                                "type": "dir" if e.is_dir() else "file"}
                               for e in sorted(target.iterdir())[:200]]
                    return self._json({"ok": True, "tool": tool,
                                       "result": {"entries": entries}})
                mapping = {"calculator": ("calculator",
                                          {"expression": args.get("expression", "")}),
                           "file_read": ("file_read",
                                         {"path": args.get("path", "")}),
                           "file_write": ("file_write",
                                          {"path": args.get("path", ""),
                                           "content": args.get("content", "")}),
                           "file_delete": ("file_delete",
                                           {"path": args.get("path", "")}),
                           "code_search": ("code_search",
                                           {"pattern": args.get("pattern", "")})}
                name, kwargs = mapping[tool]
                output = registry.call(name, kwargs)
                ok = not str(output).startswith(("ERROR", "BLOCKED"))
                return self._json({"ok": ok, "tool": tool,
                                   "result": {"output": _redact(str(output))}},
                                  200 if ok else 400)
            except Exception as e:
                return self._json({"ok": False,
                                   "error": _redact(str(e))[:400]}, 500)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/healthz", "/readyz"):
                # Public liveness probe for proxy/systemd/Docker health
                # checks. Deliberately reveals nothing about users/data.
                return self._json({"status": "ok", "service": "nexus-agent-os"})
            if path in ("/robots.txt", "/sitemap.xml"):
                body=(seo.robots() if path=="/robots.txt" else seo.sitemap()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8" if path=="/robots.txt" else "application/xml; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=3600")
                self._hsts(); self.end_headers(); self.wfile.write(body); return
            if path == "/assets/identity.jpg":
                return self._identity_image()
            if path in ("/api/private/bridge/status",
                        "/api/private/bridge/doc",
                        "/api/private/bridge/metrics"):
                return self._private_bridge(path, {})
            if path == "/api/companion/poll":
                return self._companion_poll()
            if path == "/v1/models":
                auth = self._gateway_auth()
                if auth is None:
                    return self._gateway_error(gw.GatewayError(
                        "invalid or revoked system API token", 401,
                        "invalid_api_key"))
                _owner, cfg, _ag, rec = auth
                if "models" not in rec.get("scopes", []):
                    return self._gateway_error(gw.GatewayError(
                        "token scope 'models' required", 403,
                        "insufficient_scope"))
                return self._json({"object": "list",
                                   "data": gw.list_models(cfg)})
            if path.startswith("/api/stickers/"):
                return self._serve_sticker(path.rsplit("/", 1)[-1])
            if path.startswith("/api/images/"):
                return self._serve_image(path.rsplit("/", 1)[-1])
            if path == "/chat":
                try:
                    body = CHAT_PAGE.read_bytes()
                except OSError:
                    return self._json({"error": "chat page missing"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self' 'unsafe-inline'; "
                                 "img-src 'self' data:; object-src 'none'; "
                                 "base-uri 'none'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                self._hsts(); self.end_headers(); self.wfile.write(body)
                return
            if path == "/api/auth/me":
                tenant = self._tenant() if tenants else None
                if tenant is None:
                    return self._json({"error": "login required"}, 401)
                persona = soc.PersonaSettings(tenant.dir).resolve()
                return self._json({"ok": True, "user": {
                    "username": tenant.username,
                    "email": getattr(tenant, "email", ""),
                    "displayName": getattr(tenant, "display_name", tenant.username),
                    "preferences": {
                        "shortStyle": persona["preset"] == "direct"}}})
            if tenants and path != "/" and self._tenant() is None:
                return self._json({"error": "login required"}, 401)
            if not tenants and not self._auth_ok():
                return self._json({"error": "unauthorized"}, 401)
            agent, profile, scheduler, config, tenant = self._ctx()
            if path == "/":
                body = PAGE.replace("<!--SEO_META-->", seo.meta_tags()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self' 'unsafe-inline'; "
                                 "img-src 'self' data:; object-src 'none'; "
                                 "base-uri 'none'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Permissions-Policy",
                                 "camera=(), microphone=(self), geolocation=()")
                self._hsts()
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/conversations":
                msgs = profile.memory.sessions.list_messages(500)
                convs = {}
                for m in msgs:
                    c = convs.setdefault(m["session"], {
                        "id": m["session"], "title": m["session"],
                        "messages": 0, "updated_at": m["ts"]})
                    c["messages"] += 1
                    c["updated_at"] = max(c["updated_at"], m["ts"])
                    if m["role"] == "user" and c["title"] == m["session"]:
                        c["title"] = m["content"][:80]
                self._json({"ok": True, "conversations":
                            sorted(convs.values(),
                                   key=lambda c: -c["updated_at"])})
            elif path == "/api/conversations/messages":
                session = parse_qs(urlparse(self.path).query).get(
                    "session", ["web"])[0][:80]
                msgs = [m for m in
                        profile.memory.sessions.list_messages(500)
                        if m["session"] == session]
                self._json({"ok": True, "messages": msgs})
            elif path == "/api/chat/status":
                run_id = parse_qs(urlparse(self.path).query).get("id", [""])[0]
                with _runs_lock:
                    run = _runs.get(run_id)
                owner = tenant.user_id if tenant else "owner"
                if not run or run["owner"] != owner:
                    return self._json({"error": "unknown run"}, 404)
                self._json({"done": run["done"], "answer": run["answer"],
                            "error": run["error"],
                            "events": run["agent"].events[-80:],
                            "route": run["agent"].last_route,
                            "verification": run["agent"].last_verification,
                            "smart": run.get("smart", {})})
            elif path == "/api/watchdog/status":
                self._json(wd.read_status(
                    PROJECT_ROOT / "profiles"
                    / os.environ.get("NEXUS_PROFILE", "default")
                    / "watchdog.json"))
            elif path == "/api/state":
                self._json({
                    "tool_log": agent.tool_log[-50:],
                    "events": agent.events[-80:],
                    "route": agent.last_route,
                    "verification": agent.last_verification,
                    "snapshots": (agent.registry.snapshots.list()[:20]
                                  if getattr(agent.registry, "snapshots", None)
                                  else []),
                    "soul": profile.memory.soul.read(),
                    "memory": profile.memory.facts.read(),
                    "user": profile.memory.user.read(),
                    "skills": profile.skills.index(),
                    "cron": scheduler.jobs if scheduler else [],
                    "safety": {**sm.SafetySettings(profile.dir).load(),
                               "disclaimer": sm.DISCLAIMER,
                               "expert_warning": sm.EXPERT_WARNING},
                    "gateway": {
                        "tokens": gw.TokenStore(profile.dir).list(),
                        "settings": gw.GatewaySettings(profile.dir).load(),
                        "endpoint": "/v1/chat/completions",
                        "models_endpoint": "/v1/models",
                    },
                    "images": {
                        "mode": sm.SafetySettings(profile.dir).load()["mode"],
                        "provider": img.public_provider(config),
                        "settings": img.ImageSettings(profile.dir).load(),
                        "recent": img.ImageStore(profile.dir).list(),
                        "endpoint": "/v1/images/generations",
                        "disclaimer": img.DISCLAIMER,
                    },
                    "provider": ps.public_settings(config) if config else None,
                    "watchdog": wd.read_status(
                        PROJECT_ROOT / "profiles"
                        / os.environ.get("NEXUS_PROFILE", "default")
                        / "watchdog.json"),
                    "username": tenant.username if tenant else None,
                    "device": bridge.device_status(tenant)
                              if (tenant and bridge) else None,
                    "scenarios": {
                        "queue": scenario_engine(agent, profile, tenant).queue.list(20),
                        "progress": scenario_engine(agent, profile, tenant).progress[-30:],
                        "team_log": scenario_engine(agent, profile, tenant).team_log[-20:],
                    },
                    # Every counter/frame below is live server data for
                    # THIS tenant/profile (session-derived), never static.
                    "counters": {
                        "skills": len(profile.skills.list_skills()),
                        "pending_skills": len(profile.skills.pending),
                        "cron_jobs": len(scheduler.jobs) if scheduler else 0,
                        "session_messages": profile.memory.sessions.count(),
                        "tool_calls": len(agent.tool_log),
                        "events": len(agent.events),
                        "snapshots": len(agent.registry.snapshots.list())
                                     if getattr(agent.registry, "snapshots", None) else 0,
                        "queue_active": sum(
                            1 for i in scenario_engine(agent, profile, tenant).queue.list(100)
                            if i.get("status") in ("queued", "running")),
                    },
                    "skills_list": [{"name": s.name,
                                     "description": s.description}
                                    for s in profile.skills.list_skills()],
                    "pending_skills": sorted(profile.skills.pending),
                    "memory_meta": {
                        "soul_chars": len(profile.memory.soul.read()),
                        "memory_chars": len(profile.memory.facts.read()),
                        "memory_limit": profile.memory.facts.limit,
                        "user_chars": len(profile.memory.user.read()),
                        "user_limit": profile.memory.user.limit,
                    },
                    "plugins": {
                        "enabled": bool(config.get("plugins.enabled", False))
                                   if config else False,
                        "available": sorted(
                            p.stem for p in (PROJECT_ROOT / "plugins").glob("*.py"))
                            if (PROJECT_ROOT / "plugins").exists() else [],
                    },
                    "capabilities": {
                        "team": cap.BotTeamStore(profile.dir).load(),
                        "team_log": cap._read_json(
                            profile.dir / "bot_team_log.json", [])[-10:],
                        "outbox": cap.Outbox(profile.dir).list(10),
                        "training_jobs": cap.TrainingPipeline(profile).jobs()[:10],
                        "channels": (cap.ChannelLinks(tenants.root)
                                     .links_for(tenant.user_id)
                                     if (tenant and tenants) else []),
                        "disclaimer": cap.DISCLAIMER,
                    },
                    "social": {
                        "stickers": soc.StickerStore(profile.dir).list(),
                        "sticker_sends": soc.StickerStore(
                            profile.dir).sends(10),
                        "external_links": soc.ExternalLinks(
                            profile.dir).list_public(),
                        "supported_services": soc.SUPPORTED_SERVICES,
                        "excluded_services": list(soc.EXCLUDED_SERVICES),
                        "persona": soc.PersonaSettings(profile.dir).load(),
                        "mood": mc.MoodState(profile.dir).status(),
                        "clips": {
                            "policy": mc.ClipSettings(
                                profile.dir).effective(config),
                            "sends": mc.ClipSettings(profile.dir).sends(10),
                            "channels": list(mc.CLIP_CHANNELS)},
                        "emotions": [soc.emotion_public(e)
                                     for e in soc.EMOTIONS],
                        "sticker_counts_by_emotion":
                            soc.StickerStore(profile.dir)
                            .counts_by_emotion(),
                        "system_sticker_pack": soc.SYSTEM_STICKER_PACK,
                        "persona_resolved": soc.PersonaSettings(
                            profile.dir).resolve(
                                __import__("nexus_os.model_paths",
                                           fromlist=["x"]).current_path(
                                               config) or None,
                                ps.slot_config(config, "main").model
                                if config else None),
                    },
                    "status": {
                        "mode": tenant.mode if tenant else "web",
                        "device_online": bool(
                            bridge and tenant
                            and bridge.device_status(tenant)["online"]),
                        "routing_enabled": bool(agent.router.enabled),
                        "max_context_chars": agent.max_context_chars,
                        "compaction_at_chars": int(agent.max_context_chars * 0.75),
                        "tools": sorted(agent.registry.tools),
                    },
                })
            elif path == "/api/gateway":
                self._json({
                    "tokens": gw.TokenStore(profile.dir).list(),
                    "settings": gw.GatewaySettings(profile.dir).load(),
                    "endpoint": "/v1/chat/completions",
                    "models_endpoint": "/v1/models",
                    "scopes": list(gw.SCOPES)})
            elif path == "/api/provider":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                self._json(ps.public_settings(config))
            elif path == "/api/provider/status":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                slot = parse_qs(urlparse(self.path).query).get("slot", ["main"])[0]
                try:
                    self._json(ps.test_slot(config, slot))
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/scenarios/tokens":
                self._json(scenario_engine(agent, profile, tenant).token_report())
            elif path == "/api/search":
                q = parse_qs(urlparse(self.path).query).get("q", [""])[0][:500]
                results = profile.memory.sessions.hybrid_search(q)
                # Memory layers are part of "memory search" too: a fact
                # saved in MEMORY.md/USER.md/SOUL.md must be findable.
                needle = q.strip().lower()
                if needle:
                    for label, bounded in (("SOUL.md", profile.memory.soul),
                                           ("MEMORY.md", profile.memory.facts),
                                           ("USER.md", profile.memory.user)):
                        for line in bounded.read().splitlines():
                            if needle in line.lower():
                                results.append({"source": label, "score": 1.0,
                                                "content": line.strip()[:500]})
                self._json({"results": results[:50]})
            elif path == "/api/data/sessions":
                # Own history only: profile derives from session user_id.
                self._json({"count": profile.memory.sessions.count(),
                            "messages":
                                profile.memory.sessions.list_messages(100)})
            elif path == "/api/data/export":
                self._json({
                    "user": tenant.username if tenant else "owner",
                    "soul": profile.memory.soul.read(),
                    "memory": profile.memory.facts.read(),
                    "user_md": profile.memory.user.read(),
                    "skills": profile.skills.index(),
                    "cron": scheduler.jobs if scheduler else [],
                    "sessions": profile.memory.sessions.list_messages(500),
                    "note": "API keys are never exported."})
            else:
                self._json({"error": "not found"}, 404)

        def _serve_image(self, image_id):
            """Own generated image only: session owner, or gateway token
            with 'images' scope resolving to its owner. Id is matched
            against that owner's index — never a client-supplied path."""
            owner = None
            tenant = self._tenant() if tenants else None
            if tenant is not None:
                owner = tenant
            elif not tenants and self._auth_ok() and profile is not None:
                owner = profile
            else:
                auth = self._gateway_auth()
                if auth is not None and "images" in auth[3].get("scopes", []):
                    owner = auth[0]
            if owner is None:
                return self._json({"error": "login required"}, 401)
            data, ctype = img.ImageStore(owner.dir).read(image_id)
            if data is None:
                return self._json({"error": "image not found"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _serve_sticker(self, sticker_id):
            """Own sticker only: session owner, or gateway token with
            'agent' scope resolving to its owner. Index-matched id."""
            owner = None
            tenant = self._tenant() if tenants else None
            if tenant is not None:
                owner = tenant
            elif not tenants and self._auth_ok() and profile is not None:
                owner = profile
            else:
                auth = self._gateway_auth()
                if auth is not None and "agent" in auth[3].get("scopes", []):
                    owner = auth[0]
            if owner is None:
                return self._json({"error": "login required"}, 401)
            data, ctype, _name = soc.StickerStore(owner.dir).read(sticker_id)
            if data is None:
                return self._json({"error": "sticker not found"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; sandbox")
            self.end_headers()
            self.wfile.write(data)

        def _identity_image(self):
            # Owner identity art from local assets/ (stable path, no
            # external/temporary URLs). Public like a logo; no user data.
            try:
                body = IDENTITY_IMAGE.read_bytes()
            except OSError:
                return self._json({"error": "identity image missing"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _gateway_stream(self, result):
            """SSE stream=true: chunk the completed answer OpenAI-style.
            Honest limit: backend call completes first (providers here are
            non-streaming), then chunks are streamed to the client."""
            content = result["choices"][0]["message"]["content"]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()

            def chunk(delta, finish=None):
                payload = {"id": result["id"],
                           "object": "chat.completion.chunk",
                           "created": result["created"],
                           "model": result["model"],
                           "choices": [{"index": 0, "delta": delta,
                                        "finish_reason": finish}]}
                self.wfile.write(
                    f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    .encode())

            chunk({"role": "assistant", "content": ""})
            for i in range(0, len(content), 80):
                chunk({"content": content[i:i + 80]})
            chunk({}, finish="stop")
            self.wfile.write(b"data: [DONE]\n\n")

        def _companion_poll(self):
            if bridge is None:
                return self._json({"error": "bridge disabled"}, 503)
            user_id = bridge.authenticate_device(self._session_token())
            if not user_id:
                return self._json({"error": "invalid device token"}, 401)
            try:
                wait = int(parse_qs(urlparse(self.path).query)
                           .get("wait", ["25"])[0])
            except ValueError:
                wait = 25
            wait = max(0, min(wait, 30))
            self._json({"command": bridge.poll(user_id, wait=wait)})


        def _cap_dispatch(self, agent, profile, scheduler, tenant, path, data):
            """Shared capabilities actions for session + gateway token.
            Owner/profile always derive from auth, never client input."""
            owner_key = tenant.user_id if tenant else f"owner:{profile.dir}"
            cfg = tenant.config if tenant is not None else config
            engine = scenario_engine(agent, profile, tenant)
            try:
                if path.endswith("/team") and "members" in data:
                    saved = cap.BotTeamStore(profile.dir).save(data["members"])
                    if tenant: tenant.audit("bot_team_saved",
                                           {"members": len(saved["members"])})
                    return self._json(saved)
                if path.endswith("/team/run"):
                    return self._json(cap.run_bot_team(
                        engine, profile, owner_key, str(data.get("task", "")),
                        data.get("confirmation_id")))
                if path.endswith("/split"):
                    return self._json(cap.split_and_deliver(
                        engine, profile, owner_key, str(data.get("task", "")),
                        mode=str(data.get("mode", "parallel")),
                        confirmation_id=data.get("confirmation_id"),
                        use_cache=bool(data.get("use_cache", True))))
                if path.endswith("/sync/export"):
                    return self._json(cap.export_context(profile, scheduler))
                if path.endswith("/sync/import"):
                    result = cap.import_context(
                        profile, data.get("bundle"),
                        confirm=bool(data.get("confirm")), scheduler=scheduler)
                    if tenant: tenant.audit("context_imported",
                                           {"applied": result["applied"]})
                    return self._json(result)
                if path.endswith("/channels/code"):
                    if not tenant or not tenants:
                        return self._json({"error": "login required"}, 401)
                    return self._json(cap.ChannelLinks(
                        tenants.root).create_code(tenant.user_id))
                if path.endswith("/channels/unlink"):
                    if not tenant or not tenants:
                        return self._json({"error": "login required"}, 401)
                    return self._json({"ok": True, "removed":
                        cap.ChannelLinks(tenants.root).unlink(
                            tenant.user_id, data.get("platform") or None,
                            data.get("chat_id") or None)})
                if path.endswith("/training/prepare"):
                    job = cap.TrainingPipeline(profile).prepare_data(
                        data.get("files") or [],
                        consent=bool(data.get("consent")),
                        kind=str(data.get("kind", "sft")))
                    if tenant: tenant.audit("training_data_prepared",
                                           {"job": job["id"], "kind": job["kind"],
                                            "examples": job["examples"]})
                    return self._json(job)
                if path.endswith("/training/script"):
                    return self._json(cap.TrainingPipeline(profile)
                        .training_script(str(data.get("job_id", "")),
                                         str(data.get("base_model")
                                             or "Qwen/Qwen3-1.7B")))
                if path.endswith("/training/eval"):
                    return self._json(cap.TrainingPipeline(profile).evaluate(
                        str(data.get("job_id", "")), agent,
                        sample=int(data.get("sample", 5))))
                if path.endswith("/stickers/create"):
                    return self._json(soc.create_sticker(
                        profile, data, config=cfg,
                        confirmation_id=data.get("confirmation_id"),
                        source="capabilities"))
                if path.endswith("/stickers/send"):
                    return self._json(soc.send_sticker(
                        profile, str(data.get("sticker_id", "")),
                        channel=str(data.get("channel") or "web"),
                        caption=str(data.get("caption") or "")))
                if path.endswith("/stickers/ai-send"):
                    return self._json(soc.ai_send_sticker(
                        profile, channel=str(data.get("channel") or "web"),
                        mood=str(data.get("mood") or ""),
                        path=data.get("path"), model=data.get("model"),
                        emotion=data.get("emotion"),
                        context=str(data.get("context") or "")))
                if path.endswith("/stickers/delete"):
                    return self._json({"ok": True, "deleted":
                        soc.StickerStore(profile.dir).delete(
                            str(data.get("sticker_id", "")))})
                if path.endswith("/stickers/list"):
                    return self._json({"stickers":
                        soc.StickerStore(profile.dir).list(),
                        "sends": soc.StickerStore(profile.dir).sends(10)})
                if path.endswith("/external/link"):
                    link = soc.ExternalLinks(profile.dir).link(
                        data.get("service"), data.get("token"),
                        data.get("external_id"),
                        target_id=data.get("target_id") or "",
                        notify_background=bool(
                            data.get("notify_background", True)))
                    if tenant: tenant.audit("external_linked",
                                           {"service": link["service"]})
                    return self._json({"ok": True, "link": link})
                if path.endswith("/external/unlink"):
                    removed = soc.ExternalLinks(profile.dir).unlink(
                        data.get("service"))
                    if tenant: tenant.audit("external_unlinked",
                                           {"service": str(data.get("service"))})
                    return self._json({"ok": True, "removed": removed})
                if path.endswith("/external/test"):
                    return self._json(soc.ExternalLinks(profile.dir).test(
                        data.get("service")))
                if path.endswith("/external/list"):
                    return self._json({
                        "links": soc.ExternalLinks(profile.dir).list_public(),
                        "supported": soc.SUPPORTED_SERVICES,
                        "excluded": list(soc.EXCLUDED_SERVICES)})
                if path.endswith("/external/notify"):
                    return self._json({"ok": True, "link":
                        soc.ExternalLinks(profile.dir).set_notify(
                            data.get("service"),
                            bool(data.get("enabled", True)))})
                if path.endswith("/persona/save"):
                    saved = soc.PersonaSettings(profile.dir).save(data)
                    if tenant: tenant.audit("persona_saved")
                    return self._json({"ok": True, "persona": saved})
                if path.endswith("/persona"):
                    return self._json({"persona":
                        soc.PersonaSettings(profile.dir).load(),
                        "resolved": soc.PersonaSettings(profile.dir).resolve(
                            data.get("path"), data.get("model"))})
                if path.endswith("/stickers/by-emotion"):
                    store = soc.StickerStore(profile.dir)
                    emotion = data.get("emotion")
                    return self._json({
                        "emotion": emotion,
                        "stickers": store.list(100, emotion=emotion)
                        if emotion else store.list(100),
                        "by_emotion": store.by_emotion(),
                        "counts_by_emotion": store.counts_by_emotion(),
                        "catalog": [soc.emotion_public(e)
                                    for e in soc.EMOTIONS]})
                if path.endswith("/stickers/system-pack"):
                    return self._json(soc.ensure_system_pack(
                        profile, data.get("emotions") or None))
                if path.endswith("/mood/reconcile"):
                    out = mc.MoodState(profile.dir).reset(reconciled=True)
                    if tenant: tenant.audit("mood_reconciled")
                    return self._json({"ok": True, "mood": out,
                        "answer": "🙏 خلاص صلحنا، رجعت طبيعي."})
                if path.endswith("/mood/settings"):
                    out = mc.MoodState(profile.dir).save_settings(data)
                    if tenant: tenant.audit("mood_settings",
                        {"enabled": out["enabled"]})
                    return self._json({"ok": True, "mood": out})
                if path.endswith("/mood"):
                    return self._json({"mood":
                        mc.MoodState(profile.dir).status()})
                if path.endswith("/clips/preference"):
                    # Raises when system-locked: normal user cannot change.
                    out = mc.ClipSettings(profile.dir).save_preference(
                        bool(data.get("enabled", True)), config=cfg)
                    return self._json({"ok": True, "policy": out})
                if path.endswith("/clips/policy"):
                    return self._json({"policy": mc.ClipSettings(
                        profile.dir).effective(cfg),
                        "sends": mc.ClipSettings(profile.dir).sends(10)})
                if path.endswith("/clips/send"):
                    return self._json(mc.send_clip(
                        profile, data, config=cfg,
                        confirmation_id=data.get("confirmation_id"),
                        source="capabilities"))
                if path.endswith("/background"):
                    task = str(data.get("task", ""))
                    gate = cap.safety_gate(
                        profile.dir, owner_key, task,
                        data.get("confirmation_id"), "background")
                    if gate:
                        return self._json(gate)
                    item = engine.queue.enqueue(task, source="api")
                    engine.queue.start_worker(agent)
                    return self._json({"ok": True, "item": item,
                        "note": "تعمل بالخلفية وتُرسل النتيجة لقنواتك "
                                "المربوطة ما دامت عملية الخادم/الـdaemon حية."})
                if path.endswith("/outbox/read"):
                    return self._json({"ok": True, "read":
                                       cap.Outbox(profile.dir).mark_read()})
            except (ValueError, KeyError, TypeError) as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"error": "not found"}, 404)

        def _remote_message(self, platform, chat_id, text):
            """Telegram/WhatsApp remote: /link CODE binds, afterwards
            ONLY the bound chat reaches that user's agent (isolated)."""
            if not tenants:
                return self._json({"error": "multi-tenant disabled"}, 503)
            links = cap.ChannelLinks(tenants.root)
            text = str(text or "").strip()
            if text.lower().startswith("/link"):
                code = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
                try:
                    user_id = links.bind(platform, chat_id, code)
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e),
                                       "reply": "🔴 كود ربط غير صالح أو منتهي"})
                tenant = tenants.tenant(user_id)
                tenant.audit("channel_linked", {"platform": platform})
                return self._json({"ok": True, "linked": True,
                    "reply": "✅ رُبطت القناة بحسابك. أرسل مهمتك الآن."})
            user_id = links.resolve(platform, chat_id)
            if not user_id:
                return self._json({"ok": False, "error": "chat not linked",
                    "reply": "⚪ هذه المحادثة غير مربوطة. ولّد كوداً من "
                             "لوحة التحكم وأرسل: /link CODE"}, 403)
            tenant = tenants.tenant(user_id)
            agent = tenant_agent(tenant)
            gate = cap.safety_gate(tenant.dir, user_id, text, None,
                                   f"remote:{platform}")
            if gate:
                reply = gate["answer"]
                cap.Outbox(tenant.dir).push(platform, reply)
                return self._json({"ok": True, "reply": reply,
                                   "confirmation_required":
                                       gate.get("confirmation_required", False),
                                   "refused": gate.get("refused", False)})
            answer = agent.run(text, session=f"{platform}:{chat_id}")
            cap.Outbox(tenant.dir).push(platform, answer)
            tenant.audit("remote_command", {"platform": platform})
            return self._json({"ok": True, "reply": answer})

        def do_POST(self):
            if not self._origin_ok():
                return self._json({"error": "cross-origin request refused"}, 403)
            # CSRF: state-changing POSTs must be JSON (a cross-site form
            # cannot send application/json without a CORS preflight).
            ctype = (self.headers.get("Content-Type") or "").split(";")[0]
            if ctype.strip() != "application/json":
                return self._json({"error": "content-type must be "
                                           "application/json"}, 415)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._json({"error": "bad content-length"}, 400)
            if length < 0:
                return self._json({"error": "bad content-length"}, 400)
            if length > 1_000_000:
                return self._json({"error": "request too large"}, 413)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            if not isinstance(data, dict):
                return self._json({"error": "json object required"}, 400)
            path = urlparse(self.path).path
            # --- smart API gateway (system-token auth, no session) ---
            if path == "/v1/chat/completions":
                auth = self._gateway_auth()
                if auth is None:
                    return self._gateway_error(gw.GatewayError(
                        "invalid or revoked system API token", 401,
                        "invalid_api_key"))
                owner, cfg, ag, rec = auth
                try:
                    result = gw.chat_completion(owner, cfg, rec, data,
                                                agent=ag)
                except gw.GatewayError as e:
                    return self._gateway_error(e)
                if data.get("stream"):
                    return self._gateway_stream(result)
                return self._json(result)
            if path == "/v1/images/generations":
                auth = self._gateway_auth()
                if auth is None:
                    return self._gateway_error(gw.GatewayError(
                        "invalid or revoked system API token", 401,
                        "invalid_api_key"))
                owner, cfg, _ag, rec = auth
                try:
                    return self._json(img.generate(
                        owner, cfg, data, token_record=rec, source="gateway"))
                except img.ImageError as e:
                    return self._gateway_error(gw.GatewayError(
                        str(e), e.status, e.code))

            if path == "/v1/video/storyboards":
                auth = self._gateway_auth()
                if auth is None:
                    return self._gateway_error(gw.GatewayError(
                        "invalid or revoked system API token", 401,
                        "invalid_api_key"))
                owner, cfg, _ag, rec = auth
                try:
                    return self._json(vid.storyboard(
                        owner, cfg, data, token_record=rec))
                except img.ImageError as e:
                    return self._gateway_error(gw.GatewayError(
                        str(e), e.status, e.code))
            if path.startswith("/v1/capabilities/"):
                auth = self._gateway_auth()
                if auth is None:
                    return self._gateway_error(gw.GatewayError(
                        "invalid or revoked system API token", 401,
                        "invalid_api_key"))
                owner, cfg, ag, rec = auth
                if "agent" not in rec.get("scopes", []):
                    return self._gateway_error(gw.GatewayError(
                        "token scope 'agent' required for capabilities", 403,
                        "insufficient_scope"))
                tenant = owner if tenants else None
                sched = tenant.scheduler if tenant else scheduler
                return self._cap_dispatch(ag, owner, sched, tenant, path, data)
            if path in ("/api/remote/telegram", "/api/remote/whatsapp"):
                secret = os.environ.get("NEXUS_REMOTE_WEBHOOK_SECRET", "")
                if not secret and os.environ.get("NEXUS_ENV") == "production":
                    return self._json({"error": "webhook secret not configured"}, 503)
                if secret and not hmac.compare_digest(
                        self.headers.get("X-Nexus-Webhook-Secret", ""),
                        secret):
                    return self._json({"error": "bad webhook secret"}, 401)
                if path.endswith("telegram"):
                    msg = data.get("message") or data
                    chat = (msg.get("chat") or {}).get("id", msg.get("chat_id"))
                    return self._remote_message(
                        "telegram", chat, msg.get("text", ""))
                from .gateway import WhatsAppAdapter
                results = []
                for sender, text in WhatsAppAdapter.parse_webhook(data):
                    results.append((sender, text))
                if not results and data.get("from"):
                    results = [(str(data["from"]), str(data.get("text", "")))]
                if not results:
                    return self._json({"ok": True, "ignored": True})
                # one sender per webhook delivery in practice; handle first
                return self._remote_message("whatsapp", *results[0])

            # --- private bridge (BRIDGE_API_KEY env only, no session) ---
            if path.startswith("/api/private/bridge/"):
                return self._private_bridge(path, data)
            # --- companion bridge (device-token auth, no session) ---
            if path == "/api/companion/pair":
                if bridge is None:
                    return self._json({"error": "bridge disabled"}, 503)
                try:
                    return self._json(bridge.pair_device(
                        str(data.get("code", "")),
                        str(data.get("device_name", "")),
                        data.get("allowed_folders")))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            if path == "/api/companion/result":
                if bridge is None:
                    return self._json({"error": "bridge disabled"}, 503)
                user_id = bridge.authenticate_device(self._session_token())
                if not user_id:
                    return self._json({"error": "invalid device token"}, 401)
                try:
                    bridge.submit_result(user_id, str(data.get("id", "")),
                                         bool(data.get("ok")),
                                         str(data.get("output", "")))
                    return self._json({"ok": True})
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            # --- account auth ---
            if path in ("/api/auth/register", "/api/auth/login"):
                if tenants is None:
                    return self._json({"error": "multi-tenant disabled"}, 503)
                if (path.endswith("register")
                        and os.environ.get("NEXUS_ALLOW_REGISTRATION", "1") == "0"):
                    # Operator closed sign-ups for public deployment;
                    # existing users can still log in.
                    return self._json(
                        {"error": "registration is closed by the operator"}, 403)
                try:
                    if path.endswith("register"):
                        tenants.register(str(data.get("username", "")),
                                         str(data.get("password", "")),
                                         email=str(data.get("email", "")),
                                         display_name=str(data.get("name", "")))
                    token = tenants.login(
                        str(data.get("email") or data.get("username", "")),
                        str(data.get("password", "")),
                        ip=self.client_address[0])
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                payload = {"ok": True}
                if self.headers.get("X-Nexus-Client") == "android":
                    # APK cannot use the cross-origin cookie; it stores
                    # this token in its encrypted secret store and sends
                    # it as Bearer. Server keeps only the SHA-256 hash.
                    payload["sessionToken"] = token
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self._cors()
                secure = "; Secure" if self._is_https() else ""
                self.send_header("Set-Cookie",
                                 f"nexus_session={token}; HttpOnly; "
                                 f"SameSite=Lax; Path=/; Max-Age=604800{secure}")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/auth/logout":
                if tenants:
                    tenants.logout(self._session_token())
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie",
                                 "nexus_session=; HttpOnly; SameSite=Lax; "
                                 "Path=/; Max-Age=0")
                self.end_headers()
                self.wfile.write(body)
                return
            if tenants and self._tenant() is None:
                return self._json({"error": "login required"}, 401)
            if not tenants and not self._auth_ok():
                return self._json({"error": "unauthorized"}, 401)
            agent, profile, scheduler, config, tenant = self._ctx()

            if path in ("/api/browser/fetch", "/api/python/run",
                        "/api/tools/call", "/api/skills/seed",
                        "/api/skills/select", "/api/miracle",
                        "/api/miracle/metrics", "/api/errors/memory",
                        "/api/errors/memory/clear",
                        "/api/health/snapshot"):
                return self._hands_route(path, data, agent, profile, tenant)
            if path == "/api/mode":
                if tenant is None:
                    return self._json({"error": "login required"}, 401)
                try:
                    mode = tenant.set_mode(str(data.get("mode", "")))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "mode": mode,
                                   "device": bridge.device_status(tenant)})
            if path == "/api/pair":
                if tenant is None or bridge is None:
                    return self._json({"error": "login required"}, 401)
                return self._json(bridge.create_pairing_code(tenant))
            if path == "/api/pair/cancel":
                if tenant is None or bridge is None:
                    return self._json({"error": "login required"}, 401)
                return self._json(bridge.cancel_pairing(tenant))
            if path == "/api/devices/revoke":
                if tenant is None or bridge is None:
                    return self._json({"error": "login required"}, 401)
                device_id = str(data.get("device_id", "") or "")
                if device_id:  # disconnect ONE device (own session only)
                    return self._json(bridge.revoke_device(tenant, device_id))
                return self._json({"ok": True,
                                   "revoked": bridge.revoke_devices(tenant),
                                   "device": bridge.device_status(tenant)})
            if path == "/api/provider/restore":
                # Owner's own pending restore only (session-derived dir).
                from .api_sessions import ApiSessionStore
                cfg = ps.slot_config(config, "main") if config else None
                resolved = ApiSessionStore(profile.dir).resolve_restore(
                    bool(data.get("restore")), cfg)
                if tenant:
                    tenant.audit("api_context_restore_decision",
                                 {"restored": resolved["restored"]})
                return self._json({"ok": True, **resolved})
            if path == "/api/gateway/tokens":
                # Own tokens only: store derives from session profile dir.
                try:
                    made = gw.TokenStore(profile.dir).create(
                        str(data.get("name", "")),
                        scopes=data.get("scopes") or None,
                        expires_days=data.get("expires_days") or None)
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
                if tenant:
                    tenant.audit("gateway_token_created",
                                 {"token_id": made["id"],
                                  "scopes": made["scopes"]})
                return self._json(made)  # plaintext shown this once only
            if path == "/api/gateway/tokens/revoke":
                revoked = gw.TokenStore(profile.dir).revoke(
                    str(data.get("id", "")))
                if tenant and revoked:
                    tenant.audit("gateway_token_revoked",
                                 {"token_id": str(data.get("id", ""))})
                return self._json({"ok": True, "revoked": revoked})
            if path == "/api/gateway/settings":
                try:
                    saved = gw.GatewaySettings(profile.dir).save(data)
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
                if tenant:
                    tenant.audit("gateway_settings_saved")
                return self._json({"ok": True, "settings": saved})
            if path == "/api/safety/settings":
                try:
                    saved = sm.SafetySettings(profile.dir).save(data)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                if tenant:
                    tenant.audit("safety_settings_saved",
                                 {"mode": saved["mode"]})
                return self._json({"ok": True, "settings": saved,
                                   "disclaimer": sm.DISCLAIMER})
            if path in ("/api/images/generate", "/api/media/generate"):
                try:
                    return self._json(img.generate(
                        profile, config, data, source="dashboard"))
                except img.ImageError as e:
                    return self._json({"error": {"message": str(e),
                                                 "code": e.code}}, e.status)
            if path in ("/api/video/storyboard", "/api/media/storyboard"):
                try:
                    return self._json(vid.storyboard(
                        profile, config, data))
                except img.ImageError as e:
                    return self._json({"error": {"message": str(e),
                                                 "code": e.code}}, e.status)
            if path == "/api/images/settings":
                if config is None:
                    return self._json({"error": "image settings unavailable"}, 503)
                try:
                    provider = img.save_provider(
                        config, data.get("kind"), data.get("base_url"),
                        data.get("model"),
                        api_key=str(data.get("api_key") or "") or None,
                        clear_key=bool(data.get("clear_key")))
                    settings = img.ImageSettings(profile.dir).save(data)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                if tenant:
                    tenant.audit("image_settings_saved",
                                 {"kind": provider["kind"],
                                  "configured": provider["configured"]})
                return self._json({"ok": True, "provider": provider,
                                   "settings": settings})
            if path == "/api/images/test":
                if config is None:
                    return self._json({"error": "image settings unavailable"}, 503)
                return self._json(img.test_provider(config))
            if path in ("/api/chat", "/api/chat/start"):
                from . import model_paths as _mp
                task_text = str(data.get("task", ""))
                # Identity comes ONLY from the authenticated session
                # (tenant) or the single-owner profile. Any userId /
                # user_id in the request body is ignored — it can never
                # select another user's memory, skills or preferences.
                auth_user_id = tenant.user_id if tenant else "owner"
                safety_pre = sm.SafetySettings(profile.dir).load()
                smart_check = legendary.evaluate_request(
                    task_text, safety_pre["mode"])
                if smart_check["blocked"]:
                    if tenant:
                        tenant.audit("smart_policy_blocked",
                                     {"tier": smart_check["tier"]})
                    return self._json(
                        {"error": smart_check["reason"],
                         "refused": True, "blocked": True,
                         "answer": smart_check["reason"]}, 403)
                mood = mc.MoodState(profile.dir).observe(task_text)
                agent.persona = "\n".join(x for x in (
                    soc.PersonaSettings(profile.dir).directive(
                        _mp.current_path(config) or None,
                        ps.slot_config(config, "main").model
                        if config else None),
                    mc.MoodState(profile.dir).directive()) if x)
                if mood.get("action") == "sulky_reply":
                    # Casual only: serious tasks never reach here.
                    if tenant: tenant.audit("mood_sulky_reply",
                        {"state": mood["state"]})
                    return self._json({
                        "answer": mood["reply"], "mood": mood,
                        "mood_reply": True,
                        "sticker_emotion": soc.emotion_public(
                            "proud" if mood["state"] == "proud"
                            else "sulking")})
                safety = sm.SafetySettings(profile.dir).load()
                assessment = sm.assess(task_text, safety["mode"])
                owner_key = tenant.user_id if tenant else f"owner:{profile.dir}"
                confirmed = False
                if assessment["action"] != "proceed":
                    cid = data.get("confirmation_id")
                    confirmed = bool(cid) and sm.consume_confirmation(
                        str(cid), owner_key, "web-chat", task_text)
                    card = assessment["explanation"]
                    text = ("⏸️ قبل التنفيذ — ماذا سأفعل ولماذا:\n"
                            f"• المطلوب: {card['what']}\n"
                            f"• السبب/الخطورة: {card['why']}\n"
                            + "\n".join(card["steps"])
                            + f"\n{card['expected_effect']}"
                            + (f"\n⚠️ {card['warning']}"
                               if card.get("warning") else ""))
                    if assessment["action"] == "refuse":
                        if tenant:
                            tenant.audit("safety_refused",
                                         {"tier": assessment["tier"],
                                          "mode": safety["mode"]})
                        return self._json({"refused": True,
                                           "answer": "🛑 " + text,
                                           "explanation": card}, 403)
                    if not confirmed:
                        cid = sm.issue_confirmation(
                            owner_key, "web-chat", task_text)
                        if tenant:
                            tenant.audit("confirmation_required",
                                         {"tier": assessment["tier"],
                                          "mode": safety["mode"]})
                        return self._json({
                            "confirmation_required": True,
                            "confirmation_id": cid,
                            "warning": assessment["warning"],
                            "answer": text + "\nأكّد صراحةً للمتابعة أو ألغِ.",
                            "explanation": card})
                # API-memory restore gate: after a quota stop + model
                # switch, ask before ANY memory/history/skills context
                # is injected. restore_context=true continues the same
                # isolated session; false starts clean with no context.
                from .api_sessions import (ApiSessionStore, RESTORE_PROMPT,
                                           fingerprint as _fp)
                _store = ApiSessionStore(profile.dir)
                _pending = _store.pending_restore()
                _cfg = ps.slot_config(config, "main") if config else None
                if _pending and _cfg is not None and \
                        _pending.get("from_fingerprint") == _fp(_cfg):
                    _pending = None  # same config retry is not a switch
                _restore = data.get("restore_context")
                chat_session, include_context = "web", True
                if _pending and not isinstance(_restore, bool):
                    return self._json({
                        "restore_prompt": {
                            "question": RESTORE_PROMPT,
                            "from_provider": _pending.get("from_provider"),
                            "from_model": _pending.get("from_model"),
                            "reason": _pending.get("reason"),
                            "options": ["restore", "new_session"]},
                        "answer": RESTORE_PROMPT})
                if _pending and isinstance(_restore, bool):
                    _resolved = _store.resolve_restore(_restore, _cfg)
                    chat_session = _resolved.get("session") or "web"
                    include_context = bool(_restore)
                _persona = soc.PersonaSettings(profile.dir).resolve(
                    _mp.current_path(config) or None,
                    _cfg.model if _cfg else None)
                _prefs = {"persona": _persona["directive"],
                          "short_style": _persona["preset"] == "direct"}
                _source = _mp.current_path(config) or "api"
                if path == "/api/chat":
                    answer = agent.run(
                        task_text, session=chat_session,
                        confirmed=confirmed, user_id=auth_user_id,
                        preferences=_prefs, source_tag=_source,
                        include_context=include_context,
                        smart_review=True)
                    if mood.get("reply_prefix"):
                        answer = mood["reply_prefix"] + answer
                    _last = profile.memory.sessions.list_messages(1)
                    return self._json({"answer": answer, "mood": mood,
                                       "message_id": (_last[0]["id"]
                                                      if _last else None),
                                       "smart": agent.last_smart,
                                       "safety": {"mode": safety["mode"],
                                                  "tier": assessment["tier"]}})
                # fall through to async start below (auth-derived only)
                data = {**data, "_confirmed": confirmed,
                        "_mood_prefix": mood.get("reply_prefix", ""),
                        "_session": chat_session,
                        "_include_context": include_context,
                        "_user_id": auth_user_id, "_prefs": _prefs,
                        "_source": _source}
            if path == "/api/chat/start":
                run_id = uuid.uuid4().hex[:16]
                run = {"owner": tenant.user_id if tenant else "owner",
                       "agent": agent, "done": False, "answer": "",
                       "error": ""}
                with _runs_lock:
                    _runs[run_id] = run
                    # Bound memory: keep only the newest 100 runs.
                    while len(_runs) > 100:
                        _runs.pop(next(iter(_runs)))

                def _work():
                    try:
                        run["answer"] = (
                            str(data.get("_mood_prefix") or "")
                            + agent.run(
                                str(data.get("task", "")),
                                session=str(data.get("_session") or "web"),
                                confirmed=bool(data.get("_confirmed")),
                                user_id=data.get("_user_id"),
                                preferences=data.get("_prefs"),
                                source_tag=str(data.get("_source") or "api"),
                                include_context=bool(
                                    data.get("_include_context", True)),
                                smart_review=True))
                        run["smart"] = agent.last_smart
                    except Exception as e:
                        from .security import redact as _redact
                        run["error"] = _redact(str(e))[:400]
                    run["done"] = True

                threading.Thread(target=_work, daemon=True).start()
                self._json({"run_id": run_id})
            elif path in ("/api/chat/stop", "/api/chat/steer"):
                with _runs_lock:
                    run = _runs.get(str(data.get("id", "")))
                owner = tenant.user_id if tenant else "owner"
                if not run or run["owner"] != owner:
                    return self._json({"error": "unknown run"}, 404)
                if path.endswith("stop"):
                    run["agent"].stop()
                else:
                    run["agent"].steer(str(data.get("text", "")))
                self._json({"ok": True})
            elif path == "/api/snapshots/rollback":
                snaps = getattr(agent.registry, "snapshots", None)
                if snaps is None:
                    return self._json({"error": "snapshots unavailable"}, 503)
                try:
                    self._json({"result": snaps.rollback(str(data.get("id", "")))})
                except (KeyError, ValueError) as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/provider":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                try:
                    slots = ps.SLOTS if data.get("apply_all") else [data.get("slot", "main")]
                    for slot in slots:
                        ps.update_slot(
                            config, slot, str(data.get("provider", "mock")),
                            str(data.get("base_url", "")), str(data.get("model", "")),
                            api_key=str(data.get("api_key") or "") or None,
                            clear_key=bool(data.get("clear_key")))
                    self._hot_swap()
                    self._json({"ok": True, "settings": ps.public_settings(config)})
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/provider/free":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                try:
                    slots = [str(x) for x in (data.get("slots") or ["main"])
                             if str(x) in ps.SLOTS] or ["main"]
                    settings = ps.apply_free_model(
                        config, str(data.get("model") or "openai-fast"), slots)
                    self._hot_swap()
                    if tenant:
                        tenant.audit("free_model_applied", {"slots": slots})
                    self._json({"ok": True, "settings": settings})
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/provider/path":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                try:
                    settings = ps.set_path(config, str(data.get("path", "")))
                    self._hot_swap()
                    if tenant:
                        tenant.audit("model_path_chosen",
                                     {"path": settings["path"]})
                    self._json({"ok": True, "settings": settings})
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/provider/catalog":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                try:
                    slots = [str(x) for x in (data.get("slots") or ["main"])
                             if str(x) in ps.SLOTS] or ["main"]
                    out = ps.apply_catalog_entry(
                        config, str(data.get("entry_id", "")), slots,
                        api_key=str(data.get("api_key") or "") or None,
                        base_url=str(data.get("base_url") or "") or None)
                    self._hot_swap()
                    if tenant:
                        tenant.audit("catalog_model_applied",
                                     {"entry": out["entry"]["id"],
                                      "path": out["entry"]["path"],
                                      "slots": slots})
                    from .api_sessions import ApiSessionStore
                    pending = ApiSessionStore(profile.dir).pending_restore()
                    if pending:
                        out["restore_prompt"] = pending
                    self._json({"ok": True, **out})
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/provider/fallback":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                settings = ps.set_free_fallback(
                    config, bool(data.get("enabled")))
                self._hot_swap()
                self._json({"ok": True, "settings": settings})
            elif path == "/api/provider/test":
                if config is None:
                    return self._json({"error": "provider settings unavailable"}, 503)
                try:
                    self._json(ps.test_slot(
                        config, str(data.get("slot", "main")),
                        provider=str(data.get("provider") or "") or None,
                        base_url=str(data.get("base_url") or "") or None,
                        model=str(data.get("model") or "") or None,
                        api_key=str(data.get("api_key") or "") or None))
                except ValueError as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/feedback":
                rating = data.get("rating")
                mid = data.get("message_id")
                messages = profile.memory.sessions.list_messages(500)
                own = {m["id"]: m for m in messages}
                if rating not in (1, -1) or mid not in own:
                    return self._json({"error": "invalid feedback"}, 400)
                fb_file = profile.dir / "message_feedback.json"
                try:
                    fb = json.loads(fb_file.read_text(encoding="utf-8"))
                except Exception:
                    fb = {}
                old_rating = fb.get(str(mid))
                fb[str(mid)] = rating
                fb_file.write_text(json.dumps(fb), encoding="utf-8")
                # Per-user learning: preceding own prompt + rated reply.
                target = own[mid]
                prompt = ""
                for m in messages:
                    if m["id"] >= mid:
                        break
                    if m.get("session") == target.get("session") and m.get("role") == "user":
                        prompt = m.get("content", "")
                from .feedback_learning import FeedbackLearning
                learned = FeedbackLearning(profile.dir).record(
                    prompt, target.get("content", ""), old_rating, rating)
                if tenant:
                    tenant.audit("message_feedback", {"rating": rating})
                self._json({"ok": True, "rating": rating,
                            "learning": learned})
            elif path == "/api/preferences":
                prefs = data.get("preferences") or {}
                short = bool(prefs.get("shortStyle", prefs.get("short_style")))
                soc.PersonaSettings(profile.dir).save(
                    {"preset": "direct" if short else "natural"})
                if tenant:
                    tenant.audit("preferences_saved", {"short_style": short})
                self._json({"ok": True, "user": {
                    "username": tenant.username if tenant else "owner",
                    "preferences": {"shortStyle": short}}})
            elif path == "/api/memory/add":
                # Own memory only: profile derives from session; any
                # userId/user_id in body is ignored. Secrets redacted.
                from .security import redact as _redact
                layer = str(data.get("layer", "MEMORY")).upper()
                target = {"MEMORY": profile.memory.facts,
                          "USER": profile.memory.user,
                          "SOUL": profile.memory.soul}.get(layer)
                content = _redact(str(data.get("content", ""))).strip()[:2000]
                if target is None or not content:
                    return self._json(
                        {"error": "layer MEMORY|USER|SOUL and content required"},
                        400)
                target.append(content)
                if tenant:
                    tenant.audit("memory_added", {"layer": layer})
                self._json({"ok": True, "layer": layer})
            elif path == "/api/memory":
                profile.memory.soul.write(str(data.get("soul", ""))[:20000])
                profile.memory.facts.write(str(data.get("memory", ""))[:20000])
                profile.memory.user.write(str(data.get("user", ""))[:20000])
                if tenant:
                    tenant.audit("memory_edited")
                self._json({"ok": True})
            elif path == "/api/data/memory/clear":
                which = str(data.get("which", ""))
                target = {"memory": profile.memory.facts,
                          "user": profile.memory.user,
                          "soul": profile.memory.soul}.get(which)
                if target is None:
                    return self._json({"error": "which: memory|user|soul"}, 400)
                target.clear()
                if tenant:
                    tenant.audit("memory_cleared", {"which": which})
                self._json({"ok": True, "cleared": which})
            elif path == "/api/data/sessions/delete":
                session = str(data.get("session") or "") or None
                deleted = profile.memory.sessions.delete(session)
                if tenant:
                    tenant.audit("sessions_deleted", {"count": deleted})
                self._json({"ok": True, "deleted": deleted})
            elif path == "/api/cron" and scheduler:
                try:
                    job = scheduler.add(str(data.get("name", "job")),
                                        str(data.get("prompt", "")),
                                        every_seconds=data.get("every_seconds"),
                                        daily_at=data.get("daily_at"),
                                        notify_source=str(
                                            data.get("notify_source")
                                            or "cron"),
                                        notify_chat_id=data.get(
                                            "notify_chat_id"))
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
                self._json({"job": job})
            elif path == "/api/skills":
                name = str(data.get("name", "")).strip()
                if not name:
                    return self._json({"error": "skill name required"}, 400)
                self._json({"result": profile.skills.create_or_update(
                    name, str(data.get("description", "")),
                    str(data.get("steps", "")))})
            elif path == "/api/skills/delete":
                try:
                    self._json({"result": profile.skills.delete(str(data.get("name", "")))})
                except KeyError as e:
                    self._json({"error": str(e)}, 404)
            elif path == "/api/cron/delete" and scheduler:
                self._json({"ok": scheduler.remove(str(data.get("id", "")))})
            elif path == "/api/skills/approve":
                try:
                    self._json({"result": profile.skills.approve(str(data.get("name", "")))})
                except KeyError as e:
                    self._json({"error": str(e)}, 404)
            elif path.startswith("/api/stickers/") or \
                    path.startswith("/api/external/") or \
                    path.startswith("/api/mood") or \
                    path.startswith("/api/clips/") or path == "/api/persona":
                # Map friendly session routes onto the shared dispatch.
                mapping = {
                    "/api/stickers/create": "/stickers/create",
                    "/api/stickers/send": "/stickers/send",
                    "/api/stickers/ai-send": "/stickers/ai-send",
                    "/api/stickers/delete": "/stickers/delete",
                    "/api/external/link": "/external/link",
                    "/api/external/unlink": "/external/unlink",
                    "/api/external/test": "/external/test",
                    "/api/external/notify": "/external/notify",
                    "/api/persona": "/persona/save",
                    "/api/stickers/by-emotion": "/stickers/by-emotion",
                    "/api/stickers/system-pack": "/stickers/system-pack",
                    "/api/mood": "/mood",
                    "/api/mood/settings": "/mood/settings",
                    "/api/mood/reconcile": "/mood/reconcile",
                    "/api/clips/send": "/clips/send",
                    "/api/clips/policy": "/clips/policy",
                    "/api/clips/preference": "/clips/preference",
                }
                if path not in mapping:
                    return self._json({"error": "not found"}, 404)
                return self._cap_dispatch(agent, profile, scheduler,
                                          tenant, mapping[path], data)
            elif path.startswith("/api/capabilities/"):
                return self._cap_dispatch(agent, profile, scheduler,
                                          tenant, path, data)
            elif path.startswith("/api/scenarios/"):
                engine = scenario_engine(agent, profile, tenant)
                try:
                    if path == "/api/scenarios/queue":
                        gate = cap.safety_gate(
                            profile.dir,
                            tenant.user_id if tenant else f"owner:{profile.dir}",
                            str(data.get("task", "")),
                            data.get("confirmation_id"), "background")
                        if gate:
                            return self._json(gate)
                        item = engine.queue.enqueue(
                            str(data.get("task", "")), source="web")
                        # Persistent worker: keeps running after the user
                        # leaves the UI/session; results auto-deliver to
                        # outbox + linked channels. Queue is on disk, so
                        # a restarted server/daemon resumes it. Honest
                        # limit: the process itself must stay alive.
                        engine.queue.start_worker(agent)
                        self._json({"item": item})
                    elif path == "/api/scenarios/roles":
                        self._json({"results": engine.delegate_roles(
                            str(data.get("task", "")),
                            roles=data.get("roles") or None)})
                    elif path == "/api/scenarios/team":
                        self._json(engine.team_run(
                            str(data.get("task", "")),
                            members=data.get("members") or None))
                    elif path == "/api/scenarios/learn":
                        self._json(engine.learn_from_run(
                            str(data.get("task", "")),
                            str(data.get("answer") or "done")))
                    elif path == "/api/scenarios/rerun":
                        self._json({"answer": engine.rerun_skill(
                            str(data.get("skill", "")),
                            str(data.get("input", "")))})
                    elif path == "/api/scenarios/data":
                        result = engine.generate_examples(
                            str(data.get("topic", "عام")),
                            count=int(data.get("count", 20)),
                            kind=str(data.get("kind", "qa")))
                        result["training"] = engine.training_pack(result["file"])
                        self._json(result)
                    elif path == "/api/scenarios/tokens":
                        self._json(engine.token_report())
                    else:
                        self._json({"error": "not found"}, 404)
                except (ValueError, KeyError) as e:
                    self._json({"error": str(e)}, 400)
            elif path == "/api/scenarios/tokens":
                self._json(scenario_engine(agent, profile, tenant).token_report())
            else:
                self._json({"error": "not found"}, 404)

    return Handler


def serve(agent, profile, scheduler, host="127.0.0.1", port=8765, token=None,
          config=None, tenants=None, bridge=None):
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True  # fast watchdog rebind
    server = ThreadingHTTPServer(
        (host, port), make_handler(agent, profile, scheduler, token, config,
                                   tenants=tenants, bridge=bridge))
    print(f"NEXUS dashboard: http://{host}:{port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
