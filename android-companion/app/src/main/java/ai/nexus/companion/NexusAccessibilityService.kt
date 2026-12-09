package ai.nexus.companion
import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.os.Handler
import android.os.Looper
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/** محرك التنفيذ: يقرأ الشاشة وينفّذ إيماءات — فقط أثناء جلسة فعّالة بدأها المالك. */
class NexusAccessibilityService : AccessibilityService() {
    companion object { var instance: NexusAccessibilityService? = null; var sessionActive = false }
    private val ui = Handler(Looper.getMainLooper())
    override fun onServiceConnected() { instance = this }
    override fun onAccessibilityEvent(e: AccessibilityEvent?) {}
    override fun onInterrupt() {}
    override fun onDestroy() { instance = null; sessionActive = false; super.onDestroy() }

    fun tap(x: Float, y: Float, dur: Long = 80) {
        if (!sessionActive) return
        val p = Path().apply { moveTo(x, y) }
        dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(p, 0, dur)).build(), null, null)
    }
    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, dur: Long = 350) {
        if (!sessionActive) return
        val p = Path().apply { moveTo(x1, y1); lineTo(x2, y2) }
        dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(p, 0, dur)).build(), null, null)
    }
    /** ينقر أول عنصر يطابق نصه (من واجهة اللعبة/النظام إذا كانت مكشوفة لخدمة الوصول). */
    fun tapByText(text: String): Boolean {
        if (!sessionActive) return false
        val root = rootInActiveWindow ?: return false
        val nodes = root.findAccessibilityNodeInfosByText(text)
        if (nodes.isNullOrEmpty()) return false
        var n: AccessibilityNodeInfo? = nodes[0]
        while (n != null && !n.isClickable) n = n.parent
        return n?.performAction(AccessibilityNodeInfo.ACTION_CLICK) ?: false
    }
    /** يشغّل روتين اللعبة خطوة خطوة بإيقاع بشري متغير، ويتوقف فوراً عند إيقاف الجلسة. */
    fun runRoutine(profile: GameProfile, done: () -> Unit) {
        if (!sessionActive) return
        var i = 0
        fun next() {
            if (!sessionActive || i >= profile.steps.size) { done(); return }
            val s = profile.steps[i++]
            when (s.type) {
                "tap" -> tap(s.x, s.y)
                "swipe" -> swipe(s.x, s.y, s.x2, s.y2, s.ms)
                "tapText" -> tapByText(s.text)
                "wait" -> {}
            }
            val jitter = (0..120).random().toLong()
            ui.postDelayed({ next() }, s.ms + jitter)
        }
        next()
    }
}
