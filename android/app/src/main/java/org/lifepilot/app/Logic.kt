package org.lifepilot.app

import java.net.InetAddress
import java.net.URI
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId

/** Plain logic with no Android types, so it can be unit tested on the JVM. */
object Logic {

    /**
     * Checks the server address. HTTPS is always fine, and is assumed when you leave it out. Plain HTTP is accepted
     * only for addresses whose traffic never crosses the open internet: the emulator host, home networks and
     * Tailscale (100.64.0.0/10, which WireGuard already encrypts). Returns the cleaned address or an error.
     */
    fun checkServerUrl(raw: String): Result<String> {
        fun no(why: String) = Result.failure<String>(IllegalArgumentException(why))
        val typed = raw.trim()
        if (typed.isEmpty()) return no("Enter your LifePilot address.")
        val text = if ("://" in typed) typed else "https://$typed"
        val uri = try { URI(text) } catch (_: Exception) { return no("That doesn't look like a web address.") }
        val host = uri.host ?: return no("That doesn't look like a web address.")
        if ("." !in host && host != "localhost") return no("That doesn't look like a whole address.")
        val scheme = uri.scheme.lowercase()
        val clean = scheme + "://" + host.lowercase() + if (uri.port > 0) ":${uri.port}" else ""   // a pasted page's path isn't part of it
        return when {
            scheme == "https" || scheme == "http" && isPrivateHost(host) -> Result.success(clean)
            scheme == "http" -> no("Use https:// for a server on the internet. Plain http:// only works on your home network or Tailscale.")
            else -> no("Start the address with https:// or http://")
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

    /** One of the addresses Tailscale gives out: 100.64.0.0/10 and fd7a:115c:a1e0::/48. Only devices you let in have one. */
    fun onTailscale(address: InetAddress): Boolean = address.address.map { it.toInt() and 0xff }.let { b ->
        if (b.size == 4) b[0] == 100 && b[1] in 64..127 else b.take(6) == listOf(0xfd, 0x7a, 0x11, 0x5c, 0xa1, 0xe0)
    }

    /** Server times are ISO 8601, with or without an offset; without one they are local time. */
    fun parseTime(text: String, zone: ZoneId = ZoneId.systemDefault()): Instant? = try {
        OffsetDateTime.parse(text).toInstant()
    } catch (_: Exception) {
        try { LocalDateTime.parse(text).atZone(zone).toInstant() } catch (_: Exception) { null }
    }

    /**
     * One of the server's pages (chat, apps, money) for showing inside the app. What the page needs rides in the
     * #fragment, which it reads and clears: a fragment is never sent to the server or written to its logs. `device`
     * and `can` tell the page that this app carries out what LifePilot does on the phone, and `shared` is a text from
     * another app.
     */
    fun pageUrl(server: String, page: String, token: String, device: String = "", can: List<String> = emptyList(), shared: String = ""): String {
        val path = "/" + page.trimStart('/').substringBefore('#')
        val with = listOf("token" to token, "device" to device, "can" to can.joinToString(","), "shared" to shared)
            .filter { it.second.isNotBlank() }.joinToString("&") { (k, v) -> k + "=" + java.net.URLEncoder.encode(v, "UTF-8") }
        return listOf(server.trimEnd('/') + path, page.substringAfter('#', ""), with).filter { it.isNotEmpty() }
            .let { parts -> if (parts.size == 1) parts[0] else parts[0] + "#" + parts.drop(1).joinToString("&") }
    }

    /** What another app shares: a page's title and its address, or only a text. */
    fun shared(subject: String?, text: String?): String {
        val body = text.orEmpty().trim()
        val title = subject.orEmpty().trim().takeUnless { it.isEmpty() || it in body }
        return listOfNotNull(title, body).filter { it.isNotEmpty() }.joinToString("\n").take(MOST_SHARED)
    }

    private const val MOST_SHARED = 10_000

    /** Only web pages and this server's own pages may be linked to. */
    fun canLinkTo(url: String): Boolean =
        url.startsWith("https://") || url.startsWith("http://") || url.startsWith("/") && !url.startsWith("//")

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
     *
     * Banks text from a name (VM-HDFCBK-S) or a short number. "Rs 5,000 credited to your account" from an ordinary
     * phone number is a person, and often one who wants that money "back".
     */
    fun looksLikeBankAlert(sender: String, body: String): Boolean {
        val business = '@' !in sender && (sender.any { it.isLetter() } || sender.count { it.isDigit() } in 3..8)
        if (!business || CODE_WORD.containsMatchIn(SHARE_WARNING.replace(body, ""))) return false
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
