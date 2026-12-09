package ai.nexus.app
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.LinearLayout

class OnboardingActivity : Activity() {
    private val pages = listOf(
        "أتذكّرك" to "ألتقط الأشياء الثابتة من حچيك (اسمك، شغلك، شنو تحب) وأرجّعها بمحادثة جديدة. وتگدر تفتح «محادثة مؤقتة» ما تنحفظ.",
        "أطلب إذنك دائماً" to "أي خطوة حساسة — إرسال، حذف، تفعيل، تشغيل — ما تصير إلا بموافقتك الصريحة، وتگدر توقفني بأي لحظة.",
        "ألعب وأشتغل بدالك" to "من «التحكم بالهاتف» أفعّل مساعدة الهاتف بجهازك وبجلسة تبديها إنت، وأتنقل وألعب ضمن اللي تحدده.")
    private var i = 0
    private lateinit var root: LinearLayout
    override fun onCreate(b: Bundle?) { super.onCreate(b); show() }
    private fun show() {
        root = Ui.bg(this)
        root.addView(Ui.btn(this, "تخطي").apply { setOnClickListener { done() } })
        root.addView(Ui.avatar(this, 300))
        root.addView(Ui.title(this, pages[i].first, 26f))
        root.addView(Ui.label(this, pages[i].second, 16f, Ui.TEXT))
        root.addView(Ui.btn(this, if (i == pages.size - 1) "ابدأ" else "التالي", true).apply {
            setOnClickListener { if (i == pages.size - 1) done() else { i++; show() } } })
        setContentView(root)
    }
    private fun done() { Store.putBool(this, "onboarded", true); startActivity(Intent(this, MainActivity::class.java)); finish() }
}
