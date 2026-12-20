package org.lifepilot.app

import java.net.URI
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId

/** Plain logic with no Android types, so it can be unit tested on the JVM. */
object Logic {

    /**
     * Checks the server address. HTTPS is always fine. Plain HTTP is accepted only for addresses
     * whose traffic never crosses the open internet: the emulator host, home networks and
     * Tailscale (100.64.0.0/10, which WireGuard already encrypts). Returns the cleaned URL or an error.
     */
    fun checkServerUrl(raw: String): Result<String> {
        val text = raw.trim().trimEnd('/')
        if (text.isEmpty()) return Result.failure(IllegalArgumentException("Enter your LifePilot server address."))
        val uri = try { URI(text) } catch (e: Exception) {
            return Result.failure(IllegalArgumentException("That doesn't look like a web address."))
        }
        val host = uri.host ?: return Result.failure(IllegalArgumentException("Include http:// or https:// and the host."))
        return when (uri.scheme?.lowercase()) {
            "https" -> Result.success(text)
            "http" -> if (isPrivateHost(host)) Result.success(text) else Result.failure(
                IllegalArgumentException("Use https:// for a server on the internet. Plain http:// only works on your home network or Tailscale."))
            else -> Result.failure(IllegalArgumentException("Start the address with https:// or http://"))
        }
    }

    fun isPrivateHost(host: String): Boolean {
        if (host == "localhost" || host.endsWith(".local") || host.endsWith(".ts.net")) return true
        val p = host.split(".").mapNotNull { it.toIntOrNull() }
        if (p.size != 4 || p.any { it !in 0..255 }) return false
        return p[0] == 10 || p[0] == 127 ||
            (p[0] == 192 && p[1] == 168) ||
            (p[0] == 172 && p[1] in 16..31) ||
            (p[0] == 100 && p[1] in 64..127)
    }

    /** A follow-up the person agreed to, as the server lists it. */
    data class Followup(val id: Long, val about: String, val due: Instant)

    /** Server times are ISO 8601, with or without an offset; without one they are local time. */
    fun parseTime(text: String, zone: ZoneId = ZoneId.systemDefault()): Instant? = try {
        OffsetDateTime.parse(text).toInstant()
    } catch (_: Exception) {
        try { LocalDateTime.parse(text).atZone(zone).toInstant() } catch (_: Exception) { null }
    }

    /**
     * The phone's backup alarm rings a little after the server's own call would have,
     * and only if the server can't be reached then. Alarms already in the past are skipped.
     */
    const val BACKUP_GRACE_SECONDS = 120L

    fun backupAlarms(followups: List<Followup>, now: Instant, horizonHours: Long = 48): List<Pair<Followup, Instant>> =
        followups.map { it to it.due.plusSeconds(BACKUP_GRACE_SECONDS) }
            .filter { (_, at) -> at.isAfter(now) && at.isBefore(now.plusSeconds(horizonHours * 3600)) }
            .sortedBy { it.second }

    /**
     * The chat page's address. The token rides in the #fragment: the page reads it and clears it,
     * and a fragment is never sent to the server or written to its logs.
     */
    fun chatUrl(server: String, token: String): String =
        server.trimEnd('/') + "/chat" + if (token.isBlank()) "" else "#token=" + java.net.URLEncoder.encode(token, "UTF-8")

    /** "answer=12&reason=Gym%20time" from an address's #fragment, decoded. */
    fun fragmentParams(fragment: String?): Map<String, String> =
        (fragment ?: "").split("&").mapNotNull { part ->
            val i = part.indexOf('=')
            if (i <= 0) null
            else java.net.URLDecoder.decode(part.substring(0, i), "UTF-8") to
                java.net.URLDecoder.decode(part.substring(i + 1), "UTF-8")
        }.toMap()

    private val MOVED = Regex("""\b(debited|credited|spent|sent|paid|received|withdrawn|deducted|transferred|debit|credit)\b""",
        RegexOption.IGNORE_CASE)
    private val ACCOUNT = Regex("""\b(a/?c|acct|account|card|upi|vpa|imps|neft)\b|\b[x*]{1,}\d{3,}|@\w""", RegexOption.IGNORE_CASE)
    private val NUMBER = Regex("""\d""")
    private val CODE_WORD = Regex("""\b(otp|one[- ]time password|verification code|passcode|cvv)\b""", RegexOption.IGNORE_CASE)
    private val SHARE_WARNING = Regex("""\b(never|do not|don't|dont|not to)\s+share\b[^.\n]*""", RegexOption.IGNORE_CASE)

    /**
     * Whether a text message looks like a bank's payment alert. Only these ever leave the phone, so
     * personal messages stay on it. A message about a one-time code never leaves, alert or not;
     * only a "never share your OTP" warning is allowed.
     */
    fun looksLikeBankAlert(body: String): Boolean {
        if (CODE_WORD.containsMatchIn(SHARE_WARNING.replace(body, ""))) return false
        return MOVED.containsMatchIn(body) && ACCOUNT.containsMatchIn(body) && NUMBER.containsMatchIn(body)
    }

    /** The same message seen twice (as it arrived, and again from the inbox) has the same key. */
    fun messageKey(sender: String, body: String, sentAtMillis: Long): String {
        val minute = sentAtMillis / 60_000
        val bytes = java.security.MessageDigest.getInstance("SHA-256")
            .digest("$sender|$minute|${body.trim()}".toByteArray())
        return bytes.take(12).joinToString("") { "%02x".format(it) }
    }
}
