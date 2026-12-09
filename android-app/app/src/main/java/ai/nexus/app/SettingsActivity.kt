package ai.nexus.app
import android.app.Activity
import android.os.Bundle

class SettingsActivity : Activity() {
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = Ui.bg(this)
        root.addView(Ui.title(this, "الإعدادات", 22f))
        root.addView(Ui.label(this, "العقل السحابي (اختياري — مفتاحك أنت، يُحفظ بجهازك فقط ولا يوجد أي مفتاح مدمج)", 13f, Ui.GOLD))
        val base = Ui.input(this, "رابط النقطة (مثال: https://api.groq.com/openai/v1)"); base.setText(Store.get(this, "brain_base"))
        val key = Ui.input(this, "مفتاح API الخاص بك"); key.setText(Store.get(this, "brain_key"))
        val model = Ui.input(this, "النموذج"); model.setText(Store.get(this, "brain_model", "llama-3.3-70b-versatile"))
        root.addView(base); root.addView(key); root.addView(model)
        root.addView(Ui.btn(this, "حفظ", true).apply { setOnClickListener {
            Store.put(this@SettingsActivity, "brain_base", base.text.toString().trim())
            Store.put(this@SettingsActivity, "brain_key", key.text.toString().trim())
            Store.put(this@SettingsActivity, "brain_model", model.text.toString().trim())
            Ui.toast(this@SettingsActivity, "انحفظ — العقل السحابي صار مفعّلاً") } })
        root.addView(Ui.label(this, "بدون مفتاح، يشتغل NEXUS بردوده المحلية الذكية (حساب/عواصم/تحويلات/ذاكرة) بدون إنترنت.", 13f))
        setContentView(root)
    }
}
