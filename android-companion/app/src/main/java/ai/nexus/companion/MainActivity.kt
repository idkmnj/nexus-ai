package ai.nexus.companion
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.provider.Settings
import android.widget.*
import org.json.JSONObject
/**
 * شاشة الموافقة والتحكم: صاحب الجهاز يفعّل الصلاحيات بنفسه، يختار اللعبة،
 * يقرّ بتحذير الحظر، ويبدأ/يوقف الجلسة. لا تنفيذ بدون جلسة بدأها المالك.
 */
class MainActivity : Activity() {
    private lateinit var status: TextView
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(48, 64, 48, 48) }
        root.addView(TextView(this).apply { text = "NEXUS Companion — يلعب ويراسل بدلاً منك، بموافقتك"; textSize = 20f })
        status = TextView(this).apply { textSize = 15f }
        root.addView(status)
        root.addView(TextView(this).apply { textSize = 14f
            text = "دليل التفعيل (مرة وحدة بس):\n" +
            "١) اضغط الزر تحت وافتح «إمكانية الوصول ← التطبيقات المثبّتة».\n" +
            "٢) اختر «NEXUS · مساعدة الهاتف» وفعّل المفتاح واضغط «سماح».\n" +
            "٣) إذا طلع لك «تم منع التطبيق من الوصول» (إعداد محظور): اضغط الزر الثاني تحت، ومن معلومات التطبيق اضغط ⋮ أعلى الشاشة واختر «السماح بالإعدادات المحظورة»، ثم ارجع وفعّل من نفس المكان.\n" +
            "أنت تشغّلها بنفسك وتگدر تطفيها بأي وقت من نفس المكان — التطبيق ما يگدر يشغّلها وحدي." })
        root.addView(Button(this).apply { text = "١) افتح إعدادات إمكانية الوصول"
            setOnClickListener { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) } })
        root.addView(Button(this).apply { text = "٢) انمنع التفعيل؟ افتح معلومات التطبيق (للسماح بالإعدادات المحظورة)"
            setOnClickListener { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                android.net.Uri.parse("package:$packageName"))) } })
        val games = listOf("pubg", "freefire", "roblox", "warthunder")
        val spinner = Spinner(this)
        spinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, games)
        root.addView(spinner)
        val ack = CheckBox(this).apply { text = "أفهم أن اللعب الآلي قد يعرّض حساب اللعبة للحظر، وأتحمّل المسؤولية" }
        root.addView(ack)
        root.addView(Button(this).apply { text = "ابدأ الجلسة"
            setOnClickListener {
                if (!ack.isChecked) { toast("لازم تقرّ بالتحذير أولاً"); return@setOnClickListener }
                val svc = NexusAccessibilityService.instance
                if (svc == null) { toast("فعّل خدمة إمكانية الوصول أولاً"); return@setOnClickListener }
                val profile = loadProfile(games[spinner.selectedItemPosition])
                NexusAccessibilityService.sessionActive = true
                startService(Intent(this@MainActivity, SessionService::class.java))
                // افتح اللعبة ثم شغّل روتينها
                packageManager.getLaunchIntentForPackage(profile.pkg)?.let { startActivity(it) }
                svc.runRoutine(profile) { toast("انتهى الروتين") }
                refresh()
            } })
        root.addView(Button(this).apply { text = "إيقاف فوري"
            setOnClickListener { NexusAccessibilityService.sessionActive = false
                startService(Intent(this@MainActivity, SessionService::class.java).setAction("STOP")); refresh() } })
        setContentView(root); refresh()
    }
    private fun loadProfile(id: String): GameProfile {
        val raw = assets.open("profiles/$id.json").bufferedReader().readText()
        return GameProfile.fromJson(JSONObject(raw))
    }
    private fun refresh() { status.text = "حالة الجلسة: " + if (NexusAccessibilityService.sessionActive) "فعّالة ▶" else "متوقفة ⏸" }
    private fun toast(m: String) = Toast.makeText(this, m, Toast.LENGTH_SHORT).show()
}
