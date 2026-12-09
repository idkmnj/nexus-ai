package ai.nexus.app
import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.widget.*

class MainActivity : Activity() {
    private lateinit var messages: LinearLayout
    private lateinit var input: EditText
    private lateinit var drawer: LinearLayout
    private val history = mutableListOf<Pair<String, String>>()
    private val examples = listOf("مثال: صورة لبغداد ليلاً…", "مثال: احسب 25 × 4 + 10", "مثال: لخّص لي هذا الموقع…", "مثال: ذكّرني بعد ساعة…", "مثال: شنو عاصمة اليابان؟")
    private var exIdx = 0
    private val models = listOf("NEXUS 1.0 Series", "NEXUS 1.0 Super", "NEXUS 1.0 Lite", "NEXUS 1.0 Flash")

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = FrameLayout(this).apply { setBackgroundColor(Ui.BG) }
        val col = Ui.bg(this)
        // شريط علوي
        val top = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        top.addView(Ui.btn(this, "☰").apply { setOnClickListener { drawer.visibility = View.VISIBLE } })
        val modelBtn = Ui.btn(this, models[0] + " ▾")
        modelBtn.setOnClickListener {
            val p = PopupMenu(this, it); models.forEach { m -> p.menu.add(m) }
            p.setOnMenuItemClickListener { item -> modelBtn.text = item.title.toString() + " ▾"; true }; p.show() }
        top.addView(modelBtn)
        top.addView(Ui.btn(this, "📞").apply { setOnClickListener { startActivity(Intent(this@MainActivity, CallActivity::class.java)) } })
        col.addView(top)
        // منطقة التحية/المحادثة
        val scroll = ScrollView(this); messages = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        messages.addView(Ui.avatar(this, 300))
        messages.addView(Ui.title(this, "كيف أقدر أساعدك؟", 24f))
        scroll.addView(messages); col.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        // شرائح سريعة
        val chips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        listOf("🖼 صورة", "🎬 فيديو", "🌐 موقع أو تطبيق").forEach { c -> chips.addView(Ui.btn(this, c).apply { setOnClickListener { input.setText(c.removeRange(0, 2) + ": ") } }) }
        col.addView(chips)
        // شريط الإدخال
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        input = Ui.input(this, examples[0])
        bar.addView(input, LinearLayout.LayoutParams(0, -2, 1f))
        bar.addView(Ui.btn(this, "🎙").apply { setOnClickListener { startActivity(Intent(this@MainActivity, CallActivity::class.java)) } })
        bar.addView(Ui.btn(this, "➤", true).apply { setOnClickListener { send() } })
        col.addView(bar)
        root.addView(col)
        // القائمة الجانبية
        drawer = buildDrawer(); drawer.visibility = View.GONE
        root.addView(drawer)
        setContentView(root)
        // أمثلة دوّارة
        val h = Handler(Looper.getMainLooper())
        h.post(object : Runnable { override fun run() { if (input.text.isEmpty()) { exIdx = (exIdx + 1) % examples.size; input.hint = examples[exIdx] }; h.postDelayed(this, 3000) } })
    }

    private fun buildDrawer(): LinearLayout {
        val d = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Ui.CARD); setPadding(32, 48, 32, 32)
            layoutParams = FrameLayout.LayoutParams(620, -1) }
        d.addView(Ui.input(this, "ابحث في المحادثات"))
        d.addView(Ui.btn(this, "✏️ محادثة جديدة").apply { setOnClickListener { messages.removeAllViews(); history.clear(); drawer.visibility = View.GONE } })
        val items = listOf("⚡ مهامي", "🧠 الذاكرة", "⏰ التذكيرات", "📁 المشاريع", "🖼 المعرض", "🧩 التطبيقات", "💻 الحواسيب", "📱 التحكم بالهاتف", "🗓 المهام المجدولة", "🔐 الصلاحيات", "⚙️ الإعدادات", "ℹ️ عن التطبيق")
        items.forEach { name -> d.addView(Ui.btn(this, name).apply { setOnClickListener {
            when {
                name.contains("الإعدادات") -> startActivity(Intent(this@MainActivity, SettingsActivity::class.java))
                name.contains("عن التطبيق") -> startActivity(Intent(this@MainActivity, AboutActivity::class.java))
                name.contains("الصلاحيات") || name.contains("التحكم بالهاتف") -> startActivity(Intent(this@MainActivity, PermissionsActivity::class.java))
                name.contains("الذاكرة") -> { val f = Store.facts(this@MainActivity); bubble("🧠 ذاكرتي:\n" + if (f.length() == 0) "بعد ما تعلّمت شي — گلي «اسمي…» أو «أحب…» وأتذكّره." else f.toString(2)) }
                name.contains("التذكيرات") -> { val r = Store.reminders(this@MainActivity); bubble("⏰ تذكيراتي: " + if (r.length() == 0) "لا يوجد شيء بعد." else r.toString()) }
                else -> bubble("$name — هذا القسم يفتح من نسخة التطبيق الكاملة، ووظيفته الأساسية مربوطة من هنا تدريجياً.")
            }
            drawer.visibility = View.GONE } } }) }
        val f = Store.facts(this); val who = if (f.has("name")) f.getString("name") else "صاحب الجهاز"
        d.addView(Ui.label(this, "👤 $who — مجاني", 14f, Ui.GOLD))
        return d
    }

    private fun bubble(text: String, mine: Boolean = false) {
        val tv = TextView(this).apply { this.text = text; textSize = 15f; setTextColor(Ui.TEXT); setPadding(28, 20, 28, 20)
            background = GradientDrawable().apply { cornerRadius = 36f; setColor(if (mine) Color.rgb(45, 45, 70) else Ui.CARD) } }
        messages.addView(tv)
    }

    private fun send() {
        val text = input.text.toString().trim(); if (text.isEmpty()) return
        input.setText("")
        if (messages.childCount > 2) { /* بعد أول رسالة نخفي التحية تدريجياً */ }
        bubble(text, true); history.add("user" to text)
        Store.addChatTitle(this, text.take(30))
        learnFact(text)
        val local = AutoReplies.reply(text)
        if (local != null) { bubble(local); history.add("assistant" to local); return }
        bubble("NEXUS يفكّر…")
        val thinking = messages.getChildAt(messages.childCount - 1) as TextView
        BrainClient.ask(this, history) { ans ->
            runOnUiThread {
                val reply = ans ?: "هذا السؤال يحتاج العقل السحابي — فعّله من الإعدادات بمفتاحك الخاص، أو اسألني شيئاً من ردودي المحلية (حساب، عواصم، تحويلات، نكت)."
                thinking.text = reply; history.add("assistant" to reply)
            }
        }
    }

    private fun learnFact(t: String) {
        Regex("""اسمي\s+(\S+)""").find(t)?.let { Store.setFact(this, "name", it.groupValues[1]) }
        Regex("""أحب\s+(.+)""").find(t)?.let { Store.setFact(this, "likes", it.groupValues[1]) }
        Regex("""اشتغل\s+(.+)""").find(t)?.let { Store.setFact(this, "job", it.groupValues[1]) }
        Regex("""ذكّرني\s+(.+?)\s+بعد\s+(\d+)\s*(دقيقة|دقائق|ساعة|ساعات)""").find(t)?.let {
            Store.addReminder(this, it.groupValues[1], "بعد ${it.groupValues[2]} ${it.groupValues[3]}") }
    }
}
