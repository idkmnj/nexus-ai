package ai.nexus.app
import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** عقل سحابي اختياري: أي نقطة OpenAI-compatible يضبطها المستخدم بنفسه بالإعدادات (مفتاحه هو، لا يوجد مفتاح مدمج). */
object BrainClient {
    fun configured(c: Context): Boolean = Store.get(c, "brain_base").isNotBlank() && Store.get(c, "brain_key").isNotBlank()
    fun ask(c: Context, history: List<Pair<String, String>>, cb: (String?) -> Unit) {
        if (!configured(c)) { cb(null); return }
        thread {
            val res = runCatching {
                val base = Store.get(c, "brain_base").trimEnd('/')
                val conn = URL("$base/chat/completions").openConnection() as HttpURLConnection
                conn.requestMethod = "POST"
                conn.setRequestProperty("Content-Type", "application/json")
                conn.setRequestProperty("Authorization", "Bearer ${Store.get(c, "brain_key")}")
                conn.connectTimeout = 15000; conn.readTimeout = 60000
                conn.doOutput = true
                val msgs = JSONArray()
                msgs.put(JSONObject().put("role", "system").put("content",
                    "أنت NEXUS، مساعدة ذكية لغتها الأم العراقية وترد بلغة من يكلمها وبصيغة مؤنثة. عند الأسئلة المعقدة فكّري بخطوات وتحقق من الحساب. لا تنفذي أي إجراء حساس بدون موافقة صريحة من صاحب الجهاز."))
                history.takeLast(12).forEach { (role, text) -> msgs.put(JSONObject().put("role", role).put("content", text)) }
                val body = JSONObject().put("model", Store.get(c, "brain_model", "llama-3.3-70b-versatile")).put("messages", msgs)
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
                val text = (if (conn.responseCode in 200..299) conn.inputStream else conn.errorStream)?.bufferedReader()?.readText() ?: ""
                JSONObject(text).getJSONArray("choices").getJSONObject(0).getJSONObject("message").getString("content")
            }.getOrNull()
            cb(res)
        }
    }
}
