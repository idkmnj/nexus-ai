package ai.nexus.app
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.LinearLayout

class SplashActivity : Activity() {
    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        val root = Ui.bg(this)
        root.gravity = android.view.Gravity.CENTER
        root.addView(Ui.avatar(this, 360))
        root.addView(Ui.title(this, "NEXUS", 34f))
        root.addView(Ui.label(this, "يفهمك… وينفّذ بإذنك", 16f, Ui.GOLD))
        setContentView(root)
        Handler(Looper.getMainLooper()).postDelayed({
            val next = if (Store.getBool(this, "onboarded")) MainActivity::class.java else OnboardingActivity::class.java
            startActivity(Intent(this, next)); finish()
        }, 1400)
    }
}
