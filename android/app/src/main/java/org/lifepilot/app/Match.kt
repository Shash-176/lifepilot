package org.lifepilot.app

import java.text.Normalizer

/**
 * Finds who or what you meant from how you said it: "riya" for Riya Sharma, "insta" for Instagram, "mom" for Mummy.
 * Speech gives a spelling of its own ("Shriya" for "Shreya"), so names that sound alike count too, after closer ones.
 */
object Match {
    private val MARKS = Regex("""[\u0300-\u036f]""")          // accents on Latin letters, not vowel signs in Hindi
    private val NOT_WORD = Regex("""[^\p{L}\p{M}\p{N}]+""")
    private val TITLES = setOf("mr", "mrs", "ms", "dr", "my", "the", "app")
    private val SAME = listOf(
        setOf("mom", "mum", "mummy", "mommy", "mother", "maa", "ma", "amma", "mumma"),
        setOf("dad", "daddy", "papa", "father", "appa", "baba", "pappa"),
        setOf("gpay", "google pay"), setOf("youtube music", "yt music"), setOf("playstore", "play store"),
        setOf("gallery", "photos"), setOf("dialer", "phone"),
    )

    fun plain(text: String): String =
        MARKS.replace(Normalizer.normalize(text, Normalizer.Form.NFKD), "").lowercase()
            .replace(NOT_WORD, " ").trim()

    private fun words(text: String): List<String> {
        val all = plain(text).split(" ").filter { it.isNotEmpty() }
        return all.filterNot { it in TITLES }.ifEmpty { all }
    }

    /** One spelling for names that sound the same: Shreya and Shriya, Vivek and Wivek, Sneha and Snehaa. */
    fun sound(word: String): String = word
        .replace("ph", "f").replace("ck", "k").replace("x", "ksh").replace("ee", "i").replace("oo", "u")
        .replace("ya", "ia").replace("ey", "i").replace("ay", "e").replace("ai", "e")
        .replace("au", "o").replace("ou", "o").replace("ow", "o")
        .replace(Regex("(?<=[bcdgjkpt])h"), "")
        .replace('w', 'v').replace('z', 'j').replace('q', 'k').replace('y', 'i').replace('e', 'i')
        .replace(Regex("(.)\\1+"), "$1")

    /** How well `said` fits `name`: 0 is not at all, 100 is the same words. */
    fun score(said: String, name: String): Int {
        val s = words(said)
        val n = words(name)
        if (s.isEmpty() || n.isEmpty()) return 0
        if (s == n || plain(said) == plain(name)) return 100
        if (s.joinToString("") == n.joinToString("")) return 98                       // "you tube"
        if (SAME.any { group -> s.joinToString(" ") in group && n.joinToString(" ") in group }) return 95
        if (inOrder(s, n) { a, b -> a == b }) return 90
        if (SAME.any { group -> s.joinToString(" ") in group && n.any { it in group } }) return 85
        if (inOrder(s, n) { a, b -> a == b || a.length >= 3 && b.startsWith(a) }) return 80
        if (inOrder(n, s) { a, b -> a == b } && n.joinToString("").length >= 3) return 74 + minOf(n.size, 4)   // "google maps" for Maps
        if (inOrder(s, n) { a, b -> a == b || a.length >= 3 && sound(a) == sound(b) }) return 70
        if (inOrder(s, n) { a, b -> a == b || close(a, b) }) return 60
        return 0
    }

    /** Everything that fits best, or nothing. More than one means you have to say which. */
    fun <T> best(said: String, all: Iterable<T>, name: (T) -> String): List<T> {
        val scored = all.map { it to score(said, name(it)) }.filter { it.second > 0 }
        val top = scored.maxOfOrNull { it.second } ?: return emptyList()
        return scored.filter { it.second == top }.map { it.first }
    }

    /**
     * The few names nearest to one that isn't there, for it may have been heard wrong: "Maria" for Riya. Only good for
     * asking "did you mean…?", never for acting on.
     */
    fun <T> alike(said: String, all: Iterable<T>, name: (T) -> String): List<T> {
        fun apart(name: String): Double = words(said).map(::sound).filter { it.length > 2 }.minOfOrNull { s ->
            words(name).map(::sound).filter { it.length > 2 }.minOfOrNull { distance(s, it).toDouble() / maxOf(s.length, it.length) } ?: 1.0 } ?: 1.0
        return all.map { it to apart(name(it)) }.filter { it.second <= 0.4 }.sortedBy { it.second }.take(3).map { it.first }
    }

    private fun inOrder(small: List<String>, big: List<String>, same: (String, String) -> Boolean): Boolean {
        var i = 0
        for (w in big) if (i < small.size && same(small[i], w)) i++
        return i == small.size
    }

    private fun close(a: String, b: String): Boolean {
        val allowed = when (minOf(a.length, b.length)) { in 0..3 -> 0; in 4..6 -> 1; else -> 2 }
        return allowed > 0 && a[0] == b[0] && distance(a, b) <= allowed
    }

    private fun distance(a: String, b: String): Int {
        var row = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            val next = IntArray(b.length + 1)
            next[0] = i
            for (j in 1..b.length) next[j] = minOf(row[j] + 1, next[j - 1] + 1, row[j - 1] + if (a[i - 1] == b[j - 1]) 0 else 1)
            row = next
        }
        return row[b.length]
    }

    private val NUMBER = Regex("""\+?[\d\s().-]{3,}""")

    /** Whether you said a phone number rather than a name. */
    fun isNumber(who: String): Boolean = NUMBER.matches(who.trim()) && who.count { it.isDigit() } >= 3

    fun digits(number: String): String = number.filter { it.isDigit() || it == '+' }

    // ------------------------------------------------------------ alarms
    private val DAYS = listOf("sun", "mon", "tue", "wed", "thu", "fri", "sat")

    /** "06:30" as hour and minute. */
    fun time(at: String): Pair<Int, Int>? {
        val m = Regex("""(\d{1,2}):(\d{2})""").matchEntire(at.trim()) ?: return null
        val (h, min) = m.destructured.let { (h, min) -> h.toInt() to min.toInt() }
        return if (h in 0..23 && min in 0..59) h to min else null
    }

    /** "mon,tue" or "weekdays" as java.util.Calendar's day numbers (Sunday is 1). */
    fun days(text: String): List<Int> {
        val t = text.lowercase()
        val named = DAYS.indices.filter { DAYS[it] in t }.map { it + 1 }
        return when {
            named.isNotEmpty() -> named
            "weekday" in t -> (2..6).toList()
            "weekend" in t -> listOf(1, 7)
            "every" in t || "daily" in t -> (1..7).toList()
            else -> emptyList()
        }
    }

    // ------------------------------------------------------------ notifications
    private val CODE = Regex(
        """\b(otp|one[- ]time (password|code|pin)|verification code|security code|login code|passcode|cvv|2fa)\b|\bcode\b(?=.{0,40}\d{4,8})|\b\d{4,8}\b(?=.{0,30}\bcode\b)""",
        setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))

    /** A notification's words as LifePilot may see them: a one-time code never leaves the phone. */
    fun withoutCodes(text: String): String = if (CODE.containsMatchIn(text)) "(a one-time code, kept on the phone)" else text

    fun ago(ms: Long): String {
        val min = ms / 60_000
        return when {
            min < 1 -> "just now"
            min < 60 -> "$min min ago"
            min < 48 * 60 -> "${min / 60} h ago"
            else -> "${min / (24 * 60)} days ago"
        }
    }
}
