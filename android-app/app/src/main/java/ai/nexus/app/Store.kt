package ai.nexus.app
import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** تخزين محلي بجهاز المستخدم فقط: حقائق، إعدادات، تذكيرات، محادثات. */
object Store {
    private fun prefs(c: Context) = c.getSharedPreferences("nexus", Context.MODE_PRIVATE)
    fun get(c: Context, k: String, def: String = ""): String = prefs(c).getString(k, def) ?: def
    fun put(c: Context, k: String, v: String) = prefs(c).edit().putString(k, v).apply()
    fun getBool(c: Context, k: String, def: Boolean = false) = prefs(c).getBoolean(k, def)
    fun putBool(c: Context, k: String, v: Boolean) = prefs(c).edit().putBoolean(k, v).apply()

    fun facts(c: Context): JSONObject = runCatching { JSONObject(get(c, "facts", "{}")) }.getOrDefault(JSONObject())
    fun setFact(c: Context, k: String, v: String) { val f = facts(c); f.put(k, v); put(c, "facts", f.toString()) }

    fun reminders(c: Context): JSONArray = runCatching { JSONArray(get(c, "reminders", "[]")) }.getOrDefault(JSONArray())
    fun addReminder(c: Context, text: String, at: String) { val r = reminders(c); r.put(JSONObject().put("text", text).put("at", at)); put(c, "reminders", r.toString()) }

    fun chats(c: Context): JSONArray = runCatching { JSONArray(get(c, "chats", "[]")) }.getOrDefault(JSONArray())
    fun addChatTitle(c: Context, title: String) { val a = chats(c); a.put(title); while (a.length() > 30) a.remove(0); put(c, "chats", a.toString()) }
}
