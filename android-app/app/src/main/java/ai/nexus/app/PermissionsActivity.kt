package ai.nexus.app
import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.provider.Settings

/** مركز الصلاحيات: كل قدرة تُطلب من صاحب الجهاز نفسه وبموافقته، وبأزرار تفتح إعدادات النظام الرسمية. */
class PermissionsActivity : Activity() {
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = Ui.bg(this)
        root.addView(Ui.title(this, "الصلاحيات والتحكم بالهاتف", 20f))
        root.addView(Ui.label(this, "NEXUS ما يفعّل شيئاً وحده — أنت تفعّل من إعدادات جهازك وتگدر تطفي بأي وقت.", 13f, Ui.GOLD))
        root.addView(Ui.btn(this, "🎙 طلب صلاحية المايك (للمكالمات الصوتية)").apply { setOnClickListener { requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1) } })
        root.addView(Ui.btn(this, "🔔 طلب صلاحية الإشعارات (للتذكيرات)").apply { setOnClickListener { if (android.os.Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 2) else Ui.toast(this@PermissionsActivity, "الإشعارات مفعّلة افتراضياً بنسختك") } })
        root.addView(Ui.btn(this, "📷 طلب صلاحية الكاميرا").apply { setOnClickListener { requestPermissions(arrayOf(Manifest.permission.CAMERA), 3) } })
        root.addView(Ui.label(this, "— التحكم بالهاتف (مساعدة الهاتف) —", 14f, Ui.GOLD))
        root.addView(Ui.label(this, "١) افتح إمكانية الوصول ← التطبيقات المثبّتة ← «NEXUS · مساعدة الهاتف» وفعّلها واضغط سماح.\n٢) إذا طلع «تم منع التطبيق من الوصول»: معلومات التطبيق ← ⋮ ← «السماح بالإعدادات المحظورة» ثم ارجع وفعّل.\n٣) الجلسة تبدأ من التطبيق المرافق وبإشعار دائم وزر إيقاف فوري.", 13f, Ui.TEXT))
        root.addView(Ui.btn(this, "📱 افتح إعدادات إمكانية الوصول", true).apply { setOnClickListener { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) } })
        root.addView(Ui.btn(this, "ℹ️ افتح معلومات التطبيق (للإعدادات المحظورة)").apply { setOnClickListener {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:$packageName"))) } })
        setContentView(root)
    }
    override fun onRequestPermissionsResult(rc: Int, perms: Array<String>, res: IntArray) {
        Ui.toast(this, if (res.isNotEmpty() && res[0] == PackageManager.PERMISSION_GRANTED) "انمنحت الصلاحية ✅" else "انرفضت — تبقى الميزة مطفأة")
    }
}
