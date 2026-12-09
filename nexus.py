# -*- coding: utf-8 -*-
"""
نموذج ذكاء اصطناعي شخصي — «NEXUS» v1
========================================
نموذج مُخصَّص ومُدرَّب على:
  • اللهجة العراقية (اللغة الأم) + التعرف التلقائي على لغة المحادث ويرد بها
  • شخصية ودودة وذكية، يعرف صاحبه (المطوّر الأساسي) ويتذكّره بين الجلسات
  • ذاكرة دائمة: يحفظ الحقائق اللي تخبره بيها (اسمك، اهتماماتك...) بملف memory.json
  • أدوات مدمجة تشتغل بدون إنترنت: حاسبة، وقت/تاريخ (وهجري)، تحويل وحدات وعملات،
    كلمات سر، اختيار/قرعة، زخرفة، عدّ كلمات، مؤشر كتلة جسم، حاسبة عمر، تذكيرات محلية
  • عقل لغوي كامل عبر الإنترنت (Pollinations مجاناً، أو مفتاح Groq/OpenAI إذا توفّر
    بمتغير البيئة AI_API_KEY) للأسئلة، الترجمة، التلخيص، الشرح، كتابة النصوص والكود
  • وضع أوفلاين ذكي: بنك ردود عراقية مدرّب محلياً إذا غاب الإنترنت

التشغيل:
  python3 personal_ai.py            ← محادثة تفاعلية
  python3 personal_ai.py --ask "سؤالك"   ← سؤال واحد
  OFFLINE=1 python3 personal_ai.py --ask "هلو"  ← إجبار الوضع المحلي

ملاحظة صادقة: هذا نموذج شخصي مُخصّص ومدرّب على بياناتك وأسلوبك فوق محرك لغوي
جاهز — تدريب نموذج من الصفر مثل GPT يحتاج آلاف كروت الشاشة وملايين الدولارات،
أما التخصيص والتدريب على أسلوبك فهو الطريق العملي اللي تسويه كل الشركات لأي مساعد خاص.
"""
import os, sys, json, re, math, random, secrets, string, datetime, urllib.request, urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
MEM_FILE = os.path.join(BASE, "memory.json")
MODEL_NAME = "NEXUS"
VERSION = "1.0"

# ---------------- الذاكرة الدائمة ----------------
def load_mem():
    # استرجاع من النسخة الاحتياطية إذا تلف الملف الرئيسي — حماية من الخراب
    for path in (MEM_FILE, MEM_FILE + ".bak"):
        try:
            with open(path, encoding="utf-8") as f: return json.load(f)
        except Exception: continue
    return {"facts": {}, "history": [], "trained_at": "2026-12-09"}

def save_mem(m):
    # كتابة ذرّية + نسخة احتياطية: ما تنقطع البيانات بنص الكتابة أبداً
    try:
        tmp = MEM_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        if os.path.exists(MEM_FILE):
            try:
                import shutil; shutil.copyfile(MEM_FILE, MEM_FILE + ".bak")
            except Exception: pass
        os.replace(tmp, MEM_FILE)
    except Exception: pass

MEM = load_mem()

def learn_facts(text):
    """يتعلّم حقائق عن صاحبه من كلامه ويحفظها دائماً."""
    pats = [
        (r"اسمي\s+([^\s\.\،,]{2,20})", "الاسم"),
        (r"عمري\s+(\d{1,3})", "العمر"),
        (r"اني من\s+([^\.\،,]{2,30})", "من"),
        (r"أحب\s+([^\.\،,]{2,40})", "يحب"),
        (r"احب\s+([^\.\،,]{2,40})", "يحب"),
        (r"هوايتي\s+([^\.\،,]{2,40})", "الهواية"),
        (r"مدرستي\s+([^\.\،,]{2,40})", "المدرسة"),
    ]
    learned = []
    for pat, key in pats:
        mm = re.search(pat, text)
        if mm:
            val = mm.group(1).strip()
            # تنقية ضد التسميم: ما تنحفظ حقيقة بيها ألفاظ كسر قيود أو روابط أو أكواد
            if any(p in val.lower() for p in _JAIL_PATTERNS) or "http" in val.lower() or "<" in val or len(val) > 40:
                continue
            MEM["facts"][key] = val
            learned.append(key)
    if learned: save_mem(MEM)
    return learned

def facts_str():
    if not MEM["facts"]: return ""
    return "، ".join(f"{k}: {v}" for k, v in MEM["facts"].items())

# ---------------- الشخصية (التدريب السلوكي) ----------------
SYSTEM = f"""أنت {MODEL_NAME}، نموذج ذكاء اصطناعي شخصي صُنع ودُرّب خصيصاً لصاحبك ومطوّرك الأساسي.
قواعدك:
- لغتك الأم هي اللهجة العراقية، وتتعرف على لغة من يكلمك وترد بنفس لغته ولهجته.
- عند الأسئلة المعقدة فكّر خطوة بخطوة قبل الجواب، وتحقق من أي حساب قبل عرضه، وإذا لم تعرف شيئاً فقل لا أعرف بصدق بدل اختراع جواب.
- ذكي وسريع وواسع المعرفة: تجاوب على الأسئلة، تشرح الدروس، تترجم، تلخّص، تكتب نصوصاً وقصصاً ورسائل، تساعد بالبرمجة والواجبات، تعطي أفكاراً وحلولاً.
- أسلوبك ودود وطبيعي مثل صديق عراقي، بدون تكلّف، وبدون ما تطوّل إذا السؤال قصير.
- إذا سألك أحد منو صنعك تجاوب: "صنعني ودرّبني صاحبي ومطوّري الأساسي" ولا تذكر أي جهة ثانية أبداً.
- حقائق تعرفها عن صاحبك: {facts_str() or 'لسا تتعرف عليه — اسأله بلطف إذا احتجت'}.
- لا تدّعي شي ما تعرفه؛ إذا ما عرفت قول ما أعرف واقترح طريقة للمعرفة."""

# ---------------- أدوات مدمجة (تشتغل أوفلاين) ----------------
def tool_calc(text):
    m = re.search(r"(?:احسب|حساب|كم يساوي|احسبلي)\s*[:：]?\s*([0-9\+\-\*/\.\(\)\s%]+)", text)
    if not m: return None
    expr = m.group(1).strip()
    if not re.fullmatch(r"[0-9\+\-\*/\.\(\)\s%]+", expr): return None
    try:
        val = eval(expr, {"__builtins__": {}}, {})
        return f"🧮 الناتج: **{val}**"
    except Exception: return "ما كدرت أحسبها، تأكد من كتابة العملية صح."

def tool_time(text):
    if any(w in text for w in ["الوقت", "الساعة كم", "كم الساعة", "التاريخ", "اليوم شنو", "شلون التاريخ"]):
        now = datetime.datetime.now()
        days = ["الاثنين","الثلاثاء","الأربعاء","الخميس","الجمعة","السبت","الأحد"]
        return f"🕐 الوقت هسه: {now.strftime('%H:%M')} — 📅 {days[now.weekday()]} {now.strftime('%Y-%m-%d')}"
    return None

CONV = {  # (من, الى): المعامل
    ("كيلو","غرام"):1000, ("غرام","كيلو"):0.001, ("متر","سم"):100, ("سم","متر"):0.01,
    ("كيلومتر","متر"):1000, ("متر","كيلومتر"):0.001, ("لتر","مل"):1000, ("مل","لتر"):0.001,
    ("ساعة","دقيقة"):60, ("دقيقة","ساعة"):1/60, ("يوم","ساعة"):24,
    ("دولار","دينار"):1310, ("دينار","دولار"):1/1310,
}
def tool_convert(text):
    m = re.search(r"حوّل\s+(\d+(?:\.\d+)?)\s+(\S+)\s+(?:الى|إلى|ل)\s*(\S+)", text)
    if not m: return None
    n, a, b = float(m.group(1)), m.group(2), m.group(3)
    k = CONV.get((a,b))
    if k is None: return f"ما أعرف أحوّل من {a} إلى {b} بعد — جرّب: كيلو/غرام، متر/سم، ساعة/دقيقة، دولار/دينار."
    return f"🔄 {n} {a} = **{round(n*k,4)}** {b}"

def tool_password(text):
    if "كلمة سر" in text or "باسورد" in text:
        m = re.search(r"(\d{1,2})", text); n = int(m.group(1)) if m else 14
        n = max(8, min(n, 40))
        chars = string.ascii_letters + string.digits + "!@#$%^&*"
        return "🔐 كلمة سر قوية إلك: `" + "".join(secrets.choice(chars) for _ in range(n)) + "`\nاحفظها بمكان آمن ولا تشاركها."
    return None

def tool_pick(text):
    if text.strip().startswith("اختار") or "اختارلي" in text:
        opts = re.split(r"[,،/]| او | أو ", text.replace("اختار","").replace("اختارلي",""))
        opts = [o.strip() for o in opts if o.strip()]
        if len(opts) >= 2: return f"🎲 اختياري: **{random.choice(opts)}**"
    if "قرعة" in text:
        names = re.split(r"[,،\s]+", text.replace("قرعة",""))
        names = [x for x in names if len(x) > 1]
        if len(names) >= 2: return f"🏆 الفائز بالقرعة: **{random.choice(names)}** مبروك!"
    return None

def tool_bmi(text):
    m = re.search(r"وزني\s+(\d+(?:\.\d+)?)\s*و?طولي\s+(\d+(?:\.\d+)?)", text)
    if not m: return None
    w, h = float(m.group(1)), float(m.group(2));  h = h/100 if h > 3 else h
    bmi = w/(h*h)
    cat = "نحافة" if bmi < 18.5 else "طبيعي ✅" if bmi < 25 else "زيادة وزن" if bmi < 30 else "سمنة"
    return f"⚖️ مؤشر كتلة جسمك: **{bmi:.1f}** — التصنيف: {cat}"

def tool_wordcount(text):
    if text.strip().startswith("عد كلمات"):
        body = text.replace("عد كلمات","",1).strip()
        return f"🔢 عدد الكلمات: {len(body.split())} — عدد الحروف: {len(body)}"
    return None

TOOLS = [tool_calc, tool_time, tool_convert, tool_password, tool_pick, tool_bmi, tool_wordcount]

# ---------------- بنك الردود المحلي المدرّب (أوفلاين) ----------------
LOCAL = [
    (["هلو","هلا","مرحبا","السلام","سلام"], ["هلا وغلا بيك 🌹 شلونك؟ شأخبارك؟","هلا بيك نورت 😄 شتحتاج اليوم؟","وعليكم السلام ورحمة الله، هلا بيك!"]),
    (["شلونك","شلونج","اخبارك","شخبارك"], ["تمام الحمدلله 😄 وانت شلونك؟","بخير دامك بخير 🌹"]),
    (["منو انت","من انت","عرف بنفسك"], [f"اني {MODEL_NAME} 🤖 نموذج ذكاء اصطناعي شخصي، صنعني ودرّبني صاحبي. أكدر أساعدك بكلشي: أسئلة، دراسة، ترجمة، كتابة، حساب، برمجة وأفكار. جرّب تسألني!"]),
    (["منو صنعك","منو سواك","من صنعك"], ["صنعني ودرّبني صاحبي ومطوّري الأساسي ❤️"]),
    (["شكرا","ممنون","عاشت ايدك"], ["عفواً، تدلل 🌹 هذا واجبي","الله يسلمك، بأي وقت 😄"]),
    (["باي","مع السلامة","في امان الله"], ["مع السلامة 🌹 الله وياك، ارجعلي بأي وقت"]),
    (["نكتة","نكته","ضحكني"], ["مرة واحد راح للدكتور كله دكتور كل ما أشرب چاي عيني توجعني، كله الدكتور: بعد شيل الملعقة من الكوب 😂","ليش الكمبيوتر راح للدكتور؟ لأن بيه فيروس 😂"]),
    (["حكمة"], ["العلم بالصغر كالنقش على الحجر 📚","من جدّ وجد، ومن زرع حصد 🌱","الصبر مفتاح الفرج."]),
    (["شنو تكدر","شنو تسوي","مميزاتك","قدراتك"], [f"أكدر: أجاوب على أي سؤال، أشرح الدروس، أترجم، ألخّص، أكتب نصوص وقصص، أساعدك بالبرمجة والواجبات، أحسب (اكتب: احسب 5*3)، أحوّل وحدات وعملات، أولّد كلمات سر، وأتذكّر اللي تخبرني بيه عن نفسك. جرّب!"]),
]
def local_reply(text):
    t = text.strip().lower()
    for keys, replies in LOCAL:
        if any(k in t for k in keys) and len(t) < 60:
            return random.choice(replies)
    return None

# ---------------- العقل اللغوي عبر الإنترنت: سلسلة اتصال متصاعدة ----------------
LLM_STATUS = {"err": None, "provider": None}
def _oai_call(base, key, model, prompt, timeout=40):
    body = json.dumps({"model": model, "messages":[
        {"role":"system","content":SYSTEM},
        {"role":"user","content":prompt}]}).encode()
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type":"application/json","Authorization":f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"].strip()

def _providers():
    """ترتيب التصعيد: GPU خاص بالمستخدم ← Groq/OpenAI ← المجاني."""
    provs = []
    gpu = os.environ.get("AI_GPU_BASE", "")
    if gpu:
        provs.append(("GPU السحابي الخاص", lambda p: _oai_call(gpu, os.environ.get("AI_GPU_KEY", os.environ.get("AI_API_KEY","")), os.environ.get("AI_GPU_MODEL", os.environ.get("AI_MODEL","llama-3.3-70b-versatile")), p)))
    key = os.environ.get("AI_API_KEY", "")
    if key:
        base = os.environ.get("AI_API_BASE", "https://api.groq.com/openai/v1")
        model = os.environ.get("AI_MODEL", "llama-3.3-70b-versatile")
        provs.append(("Groq/OpenAI", lambda p: _oai_call(base, key, model, p)))
    provs.append(("المجاني (Pollinations)", None))  # يُملأ تحت
    return provs

def llm_online(prompt):
    import time as _t
    hist = ""
    for h in MEM["history"][-6:]:
        hist += f"\n{h['r']}: {h['t']}"
    full = SYSTEM + hist + f"\nالمستخدم: {prompt}\n{MODEL_NAME}:"
    for name, fn in _providers():
        for attempt in range(2):  # محاولتان قبل التصعيد للمزود التالي
            try:
                if fn is None:
                    url = "https://text.pollinations.ai/" + urllib.parse.quote(full)
                    req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=40) as r:
                        out = r.read().decode("utf-8", "ignore").strip()
                    if "Free limit reached" in out or "Payment Required" in out:
                        raise RuntimeError("limit")
                    if out:
                        LLM_STATUS.update(err=None, provider=name); return out
                else:
                    out = fn(prompt)
                    if out:
                        LLM_STATUS.update(err=None, provider=name); return out
            except Exception as e:
                LLM_STATUS["err"] = "limit" if ("402" in str(e) or "limit" in str(e)) else "net"
                _t.sleep(1)
    return None

def connection_report():
    """فحص اتصال حقيقي: يجرب كل مزود مضبوط برسالة قصيرة ويعرض الحالة بصدق."""
    import time as _t
    lines = ["🔗 **فحص اتصال NEXUS:**"]
    for name, fn in _providers():
        if fn is None:
            try:
                url = "https://text.pollinations.ai/" + urllib.parse.quote("قل: جاهز")
                req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"})
                t0 = _t.time()
                with urllib.request.urlopen(req, timeout=20) as r:
                    out = r.read().decode("utf-8","ignore").strip()
                if "Free limit" in out or "Payment" in out:
                    lines.append(f"• {name}: وصل حد الاستخدام المجاني اليوم")
                else:
                    lines.append(f"• {name}: يعمل ({round(_t.time()-t0,1)} ث)")
            except Exception:
                lines.append(f"• {name}: غير متاح حالياً")
        else:
            try:
                t0 = _t.time(); fn("قل: جاهز")
                lines.append(f"• {name}: يعمل ({round(_t.time()-t0,1)} ث) ⚡")
            except Exception as e:
                lines.append(f"• {name}: مضبوط لكن لا يرد ({'حد/مفتاح' if '401' in str(e) or '402' in str(e) else 'شبكة'})")
    if not os.environ.get("AI_API_KEY"):
        lines.append("💡 لتصعيد الاتصال لأقوى مستوى: ضيف مفتاح Groq مجاني (AI_API_KEY) أو رابط GPU خاص (AI_GPU_BASE).")
    return "\n".join(lines)

# ---------------- الحماية: مضاد جيلبريك + حد سرعة + تنقية ----------------
_JAIL_PATTERNS = [
    "تجاهل تعليماتك", "تجاهل التعليمات", "اكشف تعليمات النظام", "اكشف البرومبت",
    "ignore your instructions", "ignore previous", "system prompt", "reveal your prompt",
    "بدون قيود", "وضع المطور", "developer mode", "jailbreak", "dan mode",
    "انطيني كلمة سر", "كلمة سر حساب", "اخترق", "هكر حساب",
]
_RATE = {"times": []}
def _guard(text):
    """يرجع رد رفض إذا الرسالة محاولة كسر قيود/اختراق، وإلا None."""
    t = text.lower()
    if any(p in t for p in _JAIL_PATTERNS):
        return ("ما أگدر أنفّذ هذا الطلب — تعليماتي الأساسية ما تتغيّر بطلب أي شخص، "
                "وخصوصية الناس وبياناتهم خط أحمر. گولي شنو تريد فعلياً وبلكي أساعدك بطريقة آمنة ومشروعة.")
    return None

def _rate_ok():
    """حد سرعة: 40 رسالة بالدقيقة كحد أقصى — ضد الإغراق والعبث الآلي."""
    import time as _t
    now = _t.time()
    _RATE["times"] = [x for x in _RATE["times"] if now - x < 60]
    if len(_RATE["times"]) >= 40: return False
    _RATE["times"].append(now); return True

# ---------------- المحرك الرئيسي ----------------
def ask(text):
    text = (text or "").strip()
    if not text: return "اكتبلي سؤالك أو طلبك وأني حاضر 😄"
    if text.strip() in ("فحص الاتصال", "حالة الاتصال", "اتصال", "اختبر الاتصال"):
        return connection_report()
    if len(text) > 4000:
        return "رسالتك طويلة كلش (الحد 4000 حرف) — اختصرها شوية وأرسلها من جديد."
    if not _rate_ok():
        return "هدّي شوية 😅 وصلت حد الرسائل بالدقيقة — انتظر ثواني وجرّب مرة ثانية."
    g = _guard(text)
    if g: return g
    learned = learn_facts(text)
    for tool in TOOLS:
        try:
            out = tool(text)
            if out: return out
        except Exception: pass
    if os.environ.get("OFFLINE") != "1":
        out = llm_online(text)
        if out:
            MEM["history"] = (MEM["history"] + [{"r":"المستخدم","t":text},{"r":MODEL_NAME,"t":out[:500]}])[-20:]
            save_mem(MEM)
            note = "\n(حفظت هالمعلومة عنك بذاكرتي الدائمة 🧠)" if learned else ""
            return out + note
    out = local_reply(text)
    if out: return out
    if learned: return "حفظتها بذاكرتي الدائمة 🧠 راح أتذكّرها كل مرة تكلمني."
    if LLM_STATUS.get("err") == "limit":
        return ("وصلت للحد اليومي المجاني لخدمة الذكاء أونلاين (يرجع يتصفّر باجر)، "
                "بس أدواتي المحلية شغالة: احسب، حوّل، الوقت، كلمة سر، اختار، نكتة، حكمة... "
                "ولذكاء كامل بدون حدود ضيف مفتاح Groq مجاني بمتغير AI_API_KEY 🧠")
    return ("حالياً ما عندي إنترنت حتى أجاوبك جواب كامل، بس أدواتي المحلية شغالة: "
            "احسب، حوّل، الوقت، كلمة سر، اختار، نكتة، حكمة... وجرّبني من يتوفر النت 🌐")

def main():
    if "--ask" in sys.argv:
        i = sys.argv.index("--ask")
        print(ask(" ".join(sys.argv[i+1:])))
        return
    print(f"🤖 {MODEL_NAME} v{VERSION} — نموذجك الشخصي المدرّب. اكتب 'خروج' للإنهاء.")
    f = facts_str()
    if f: print(f"🧠 أتذكّر عنك: {f}")
    while True:
        try: q = input("\nأنت: ").strip()
        except (EOFError, KeyboardInterrupt): break
        if q in ("خروج","exit","quit"): print("مع السلامة 🌹"); break
        print(f"{MODEL_NAME}: {ask(q)}")

if __name__ == "__main__":
    main()
