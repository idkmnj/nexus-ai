package ai.nexus.app
import android.app.Activity
import android.os.Bundle
import org.json.JSONObject
import kotlin.concurrent.thread

class AboutActivity : Activity() {
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = Ui.bg(this)
        root.addView(Ui.avatar(this, 220))
        root.addView(Ui.title(this, "عن التطبيق", 22f))
        root.addView(Ui.label(this, "الإصدار الحالي: 1.0.14 (15)", 15f, Ui.TEXT))
        val status = Ui.label(this, "مصدر التحديثات: مستودع GitHub الخاص بالمشروع (update.json)", 13f)
        root.addView(Ui.btn(this, "التحقق من التحديثات", true).apply { setOnClickListener {
            status.text = "جارٍ التحقق…"
            thread { val note = runCatching {
                val j = JSONObject(assets.open("update.json").bufferedReader().readText())
                if (j.getInt("latestVersionCode") > 15) "يتوفر إصدار جديد: ${j.getString("latestVersionName")} — ${j.getString("notes")}" else "أنت على أحدث إصدار ✅"
            }.getOrDefault("تعذّر التحقق — تحقق من الإنترنت")
                runOnUiThread { status.text = note } } } })
        root.addView(status)
        val auto = android.widget.Switch(this).apply { text = "التحقق التلقائي مرة باليوم"; isChecked = Store.getBool(this@AboutActivity, "auto_check", true)
            setOnCheckedChangeListener { _, v -> Store.putBool(this@AboutActivity, "auto_check", v) } }
        val wifi = android.widget.Switch(this).apply { text = "التنزيل على Wi-Fi فقط"; isChecked = Store.getBool(this@AboutActivity, "wifi_only", true)
            setOnCheckedChangeListener { _, v -> Store.putBool(this@AboutActivity, "wifi_only", v) } }
        root.addView(auto); root.addView(wifi)
        root.addView(Ui.label(this, "شروط الاستخدام وسياسة الخصوصية: راجع PRIVACY.md بمستودع المشروع.", 12f))
        setContentView(root)
    }
}
