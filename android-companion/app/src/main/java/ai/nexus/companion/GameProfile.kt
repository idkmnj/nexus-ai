package ai.nexus.companion
import org.json.JSONObject
/** ملف تعريف لعبة: بيانات فقط (حزمة + روتينات خطوات) — تعديله ما يحتاج تغيير كود. */
data class Step(val type: String, val x: Float = 0f, val y: Float = 0f,
                val x2: Float = 0f, val y2: Float = 0f, val ms: Long = 300,
                val text: String = "")
data class GameProfile(val id: String, val titleAr: String, val pkg: String,
                       val banRiskAr: String, val steps: List<Step>) {
    companion object {
        fun fromJson(j: JSONObject): GameProfile {
            val arr = j.getJSONArray("steps"); val steps = mutableListOf<Step>()
            for (i in 0 until arr.length()) { val s = arr.getJSONObject(i)
                steps += Step(s.optString("type"), s.optDouble("x",0.0).toFloat(), s.optDouble("y",0.0).toFloat(),
                    s.optDouble("x2",0.0).toFloat(), s.optDouble("y2",0.0).toFloat(),
                    s.optLong("ms",300), s.optString("text")) }
            return GameProfile(j.getString("id"), j.getString("title_ar"), j.getString("package"),
                j.optString("ban_risk_ar"), steps) }
    }
}
