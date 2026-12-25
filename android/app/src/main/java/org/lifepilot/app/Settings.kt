package org.lifepilot.app

import android.content.Context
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

    var alarmIds: Set<String>
        get() = prefs.getStringSet("alarms", emptySet()) ?: emptySet()
        set(v) = prefs.edit().putStringSet("alarms", v).apply()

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
        prefs.edit().putString("server", server).putString("token", token).remove("home").apply()

    val configured: Boolean get() = serverUrl.isNotBlank() && token.isNotBlank()
}
