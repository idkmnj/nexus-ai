package ai.nexus.app
import android.app.Activity
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.widget.LinearLayout
import java.util.Locale

/** شاشة مكالمة: أفاتار، عدّاد، إنهاء — ونطق عربي أنثوي بأصوات الجهاز. */
class CallActivity : Activity(), TextToSpeech.OnInitListener {
    private var tts: TextToSpeech? = null
    private var secs = 0
    private val h = Handler(Looper.getMainLooper())
    private lateinit var timer: android.widget.TextView
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = Ui.bg(this); root.gravity = android.view.Gravity.CENTER
        root.addView(Ui.avatar(this, 380))
        root.addView(Ui.title(this, "NEXUS 1.0 Series", 20f))
        timer = Ui.label(this, "00:00", 18f, Ui.GOLD); root.addView(timer)
        root.addView(Ui.btn(this, "إنهاء المكالمة").apply { setBackgroundColor(android.graphics.Color.rgb(160, 30, 30)); setOnClickListener { finish() } })
        setContentView(root)
        tts = TextToSpeech(this, this)
        h.post(object : Runnable { override fun run() { secs++; timer.text = String.format("%02d:%02d", secs / 60, secs % 60); h.postDelayed(this, 1000) } })
    }
    override fun onInit(status: Int) {
        if (status != TextToSpeech.SUCCESS) return
        val voices = tts?.voices ?: emptySet()
        val female = voices.firstOrNull { it.locale.language == "ar" && (it.name.contains("salma", true) || it.name.contains("amira", true) || it.name.contains("layla", true) || it.name.contains("female", true)) }
            ?: voices.firstOrNull { it.locale.language == "ar" }
        if (female != null) tts?.voice = female
        tts?.language = Locale("ar")
        tts?.setPitch(1.05f)
        tts?.speak("هلا بيك، أني NEXUS. شلون أگدر أساعدك؟", TextToSpeech.QUEUE_FLUSH, null, "hi")
    }
    override fun onDestroy() { tts?.shutdown(); h.removeCallbacksAndMessages(null); super.onDestroy() }
}
