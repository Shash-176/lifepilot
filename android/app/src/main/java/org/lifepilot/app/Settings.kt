package org.lifepilot.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONException
import java.util.UUID

/** Where the server is, how to reach it, and what you turned on. All of it stays on this phone. */
class Settings(context: Context) {
    private val prefs = context.getSharedPreferences("lifepilot", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString("server", "") ?: ""
        set(v) = prefs.edit().putString("server", v).apply()

    var token: String
        get() = prefs.getString("token", "") ?: ""
        set(v) = prefs.edit().putString("token", v).apply()

    var pushToken: String?
        get() = prefs.getString("push_token", null)
        set(v) = prefs.edit().putString("push_token", v).apply()

    /** Stable per install, so the server knows this phone across restarts. */
    val deviceId: String
        get() = prefs.getString("device", null) ?: ("android-" + UUID.randomUUID().toString().take(12)).also {
            prefs.edit().putString("device", it).apply()
        }

    /** Whether the phone stays in touch with the laptop while the app is closed (Reach.kt). */
    var reach: Boolean
        get() = prefs.getBoolean("reach", true)
        set(v) = prefs.edit().putBoolean("reach", v).apply()

    /** The laptop can wake this phone through Firebase, so it needn't stay in touch by itself. */
    var pushed: Boolean
        get() = prefs.getBoolean("pushed", false)
        set(v) = prefs.edit().putBoolean("pushed", v).apply()

    /** The last thing the laptop told this phone, or null when it hasn't yet. */
    val reachedUpTo: Long? get() = prefs.getLong("reached", -1).takeIf { it >= 0 }
    val aheadStamp: String get() = prefs.getString("ahead_stamp", "") ?: ""

    fun reached(upTo: Long, stamp: String) = prefs.edit().putLong("reached", upTo).putString("ahead_stamp", stamp).apply()

    /** What's coming up as the laptop knew it, and what you put off on this phone. */
    var ahead: List<Coming>
        get() = coming("ahead")
        set(v) = prefs.edit().putString("ahead", JSONArray(v.map { it.json() }).toString()).apply()
    var putOff: List<Coming>
        get() = coming("put_off")
        set(v) = prefs.edit().putString("put_off", JSONArray(v.map { it.json() }).toString()).apply()

    private fun coming(name: String): List<Coming> = try {
        JSONArray(prefs.getString(name, "[]")).let { list -> (0 until list.length()).map { Coming.from(list.getJSONObject(it)) } }
    } catch (_: JSONException) { emptyList() }

    /** Until when you asked for quiet, by this phone's clock, or 0. Whether that may silence the whole phone, and whether it did. */
    var quietUntil: Long
        get() = prefs.getLong("quiet_until", 0)
        set(v) = prefs.edit().putLong("quiet_until", v).apply()
    var silences: Boolean
        get() = prefs.getBoolean("silences", false)
        set(v) = prefs.edit().putBoolean("silences", v).apply()
    var silenced: Boolean
        get() = prefs.getBoolean("silenced", false)
        set(v) = prefs.edit().putBoolean("silenced", v).apply()

    /** Notes these keys as told, and says whether any of them is new. `itself`: the phone did it, without the laptop. */
    fun tell(keys: List<String>, itself: Boolean = false): Boolean = synchronized(LOCK) {
        val told = told()
        val new = keys.any { it !in told }
        val more = keys + if (itself) keys.map { ITSELF + it } else emptyList()
        prefs.edit().putString("told", (told - more.toSet() + more).takeLast(KEEP).joinToString("\n")).apply()
        new
    }

    fun wasTold(key: String): Boolean = key in told()

    /** Whether the phone already rang for all of this by itself, while the laptop slept. */
    fun didItself(keys: List<String>): Boolean = keys.isNotEmpty() && told().let { told -> keys.all { ITSELF + it in told } }

    private fun told(): List<String> = prefs.getString("told", "").orEmpty().split("\n").filter { it.isNotEmpty() }

    /** Whether you turned on reading your bank's payment alerts. */
    var bankMessages: Boolean
        get() = prefs.getBoolean("bank_messages", false)
        set(v) = prefs.edit().putBoolean("bank_messages", v).apply()

    /** Whether it listens for "Hey Jarvis" while the phone is doing something else. */
    var wakeWord: Boolean
        get() = prefs.getBoolean("wake_word", false)
        set(v) = prefs.edit().putBoolean("wake_word", v).apply()

    /** Whether you can talk to it without unlocking the phone. Anyone near the phone could, too. */
    var talkWhenLocked: Boolean
        get() = prefs.getBoolean("talk_when_locked", false)
        set(v) = prefs.edit().putBoolean("talk_when_locked", v).apply()

    /** What the home screen last showed, so it's there at once and a talk needn't ask how to connect. */
    var home: Home?
        get() = prefs.getString("home", null)?.let { Home.from(it) }
        set(v) = prefs.edit().putString("home", v?.json).apply()

    /** Permissions Android has asked you about already. */
    var askedFor: Set<String>
        get() = prefs.getStringSet("asked_for", emptySet()) ?: emptySet()
        set(v) = prefs.edit().putStringSet("asked_for", v).apply()

    /** The set-up list was put away with things still undone, so home stops mentioning it. */
    var setUpLater: Boolean
        get() = prefs.getBoolean("set_up_later", false)
        set(v) = prefs.edit().putBoolean("set_up_later", v).apply()

    /** This phone now belongs to that LifePilot. What the last one showed is forgotten. */
    fun connectTo(server: String, token: String) =
        prefs.edit().putString("server", server).putString("token", token).remove("home").remove("reached").remove("ahead_stamp").apply()

    val configured: Boolean get() = serverUrl.isNotBlank() && token.isNotBlank()

    private companion object {
        val LOCK = Any()
        const val KEEP = 300
        const val ITSELF = "itself "
    }
}
