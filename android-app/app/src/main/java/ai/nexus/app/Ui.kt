package ai.nexus.app
import android.app.Activity
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.*

object Ui {
    val BG = Color.rgb(10, 10, 14)
    val CARD = Color.rgb(26, 26, 34)
    val GOLD = Color.rgb(212, 175, 55)
    val TEXT = Color.rgb(240, 240, 245)
    val MUTED = Color.rgb(150, 150, 165)
    fun bg(a: Activity) = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(BG); setPadding(40, 48, 40, 40) }
    fun title(a: Activity, s: String, size: Float = 22f) = TextView(a).apply { text = s; textSize = size; setTextColor(TEXT); gravity = Gravity.CENTER }
    fun label(a: Activity, s: String, size: Float = 14f, color: Int = MUTED) = TextView(a).apply { text = s; textSize = size; setTextColor(color) }
    fun btn(a: Activity, s: String, primary: Boolean = false) = Button(a).apply {
        text = s; setTextColor(if (primary) Color.BLACK else TEXT)
        background = GradientDrawable().apply { cornerRadius = 48f; setColor(if (primary) GOLD else CARD) }
    }
    fun input(a: Activity, hint: String) = EditText(a).apply {
        this.hint = hint; setTextColor(TEXT); setHintTextColor(MUTED)
        background = GradientDrawable().apply { cornerRadius = 48f; setColor(CARD) }
        setPadding(36, 24, 36, 24)
    }
    fun avatar(a: Activity, sizePx: Int): ImageView {
        val iv = ImageView(a)
        runCatching { a.assets.open("avatar.jpg").use { iv.setImageBitmap(BitmapFactory.decodeStream(it)) } }
        iv.layoutParams = LinearLayout.LayoutParams(sizePx, sizePx).apply { gravity = Gravity.CENTER_HORIZONTAL }
        iv.scaleType = ImageView.ScaleType.CENTER_CROP
        return iv
    }
    fun toast(a: Activity, s: String) = Toast.makeText(a, s, Toast.LENGTH_SHORT).show()
}
