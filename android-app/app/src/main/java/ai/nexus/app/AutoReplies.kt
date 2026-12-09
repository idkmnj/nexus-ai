package ai.nexus.app

/** ردود تلقائية محلية تشتغل بدون إنترنت: تحيات، حساب، تحويلات، عواصم، هوية، نكت. */
object AutoReplies {
    private val capitals = mapOf("العراق" to "بغداد", "اليابان" to "طوكيو", "فرنسا" to "باريس", "مصر" to "القاهرة",
        "السعودية" to "الرياض", "تركيا" to "أنقرة", "المانيا" to "برلين", "بريطانيا" to "لندن", "امريكا" to "واشنطن",
        "الصين" to "بكين", "الهند" to "نيودلهي", "روسيا" to "موسكو", "ايطاليا" to "روما", "اسبانيا" to "مدريد")
    private val jokes = listOf(
        "واحد راح للدكتور قاله: دكتور كل ما أشرب قهوة توجعني عيني. قاله: جرّب تشيل الملعقة من الكوب!",
        "ليش الكمبيوتر راح للدكتور؟ لأن بيه فيروس!",
        "واحد سأل صديقه: تعرف تسبح؟ قاله: لا. قاله: أحسن، لأن القارب غرقان!")

    fun reply(raw: String): String? {
        val t = raw.trim()
        val low = t.lowercase()
        when {
            t in listOf("هلو", "هلا", "مرحبا", "السلام عليكم", "صباح الخير", "مساء الخير", "شلونك") ->
                return "هلا بيك 🌸 أني NEXUS، مساعدتك الذكية. شلون أگدر أساعدك اليوم؟"
            low.contains("منو انت") || low.contains("من انت") || low.contains("عرف بنفسك") ->
                return "أني NEXUS، ذكاء اصطناعي شخصي صنعني ودرّبني صاحبي ومطوّري الأساسي. أتذكّر أشيائك الثابتة، وأرد تلقائياً حتى بدون نت، وأطلب إذنك قبل أي خطوة حساسة."
            low.contains("شكرا") || low.contains("ممنون") -> return "العفو، تدلّل 🌹 أي وقت تحتاجني أني حاضرة."
            low.contains("نكتة") || low.contains("ضحكني") -> return jokes.random()
            low.contains("شلونك") || low.contains("اخبارك") -> return "تمام وبخير دامك بخير 😊 إنت شلونك؟"
        }
        // حاسبة: أرقام وعمليات فقط
        if (t.matches(Regex("""[\d\s+\-*/().%×÷]+""")) && t.any { it.isDigit() }) {
            eval(t.replace("×", "*").replace("÷", "/"))?.let { return "الناتج: ${fmt(it)}" }
        }
        if (low.startsWith("احسب ")) {
            val expr = t.removePrefix("احسب ").replace("×", "*").replace("÷", "/").replace("في", "*").replace("زائد", "+").replace("ناقص", "-")
            if (expr.matches(Regex("""[\d\s+\-*/().%]+"""))) eval(expr)?.let { return "الناتج: ${fmt(it)}" }
        }
        // عواصم
        for ((country, cap) in capitals) if (low.contains("عاصمة") && low.contains(country)) return "عاصمة $country هي $cap."
        // تحويلات بسيطة
        Regex("""(\d+(?:\.\d+)?)\s*(كم|كيلومتر)\s*(بالمتر|متر|م)""").find(t)?.let {
            val v = it.groupValues[1].toDouble(); return "$v كيلومتر = ${fmt(v * 1000)} متر." }
        Regex("""(\d+(?:\.\d+)?)\s*(دولار|$)""").find(t)?.let {
            val v = it.groupValues[1].toDouble(); return "$v دولار ≈ ${fmt(v * 1310)} دينار عراقي (سعر تقريبي)." }
        return null
    }
    private fun fmt(d: Double): String = if (d == d.toLong().toDouble()) d.toLong().toString() else String.format("%.2f", d)
    /** مقيّم تعابير آمن: أرقام وعمليات وأقواس فقط (تم التحقق منها قبل النداء). */
    private fun eval(s: String): Double? = runCatching {
        val p = Parser(s); val v = p.expr(); if (p.pos != s.length) null else v
    }.getOrNull()
    private class Parser(val s: String) {
        var pos = 0
        fun expr(): Double { var v = term(); while (pos < s.length && (s[pos] == '+' || s[pos] == '-')) { val op = s[pos++]; val r = term(); v = if (op == '+') v + r else v - r }; return v }
        fun term(): Double { var v = factor(); while (pos < s.length && (s[pos] == '*' || s[pos] == '/' || s[pos] == '%')) { val op = s[pos++]; val r = factor(); v = when (op) { '*' -> v * r; '/' -> v / r; else -> v % r } }; return v }
        fun factor(): Double { if (pos < s.length && s[pos] == '(') { pos++; val v = expr(); if (pos < s.length && s[pos] == ')') pos++; return v }
            var start = pos; while (pos < s.length && (s[pos].isDigit() || s[pos] == '.')) pos++
            return s.substring(start, pos).toDouble() }
    }
}
