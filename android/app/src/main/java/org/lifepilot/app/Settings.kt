package org.lifepilot.app

import android.content.Context
import java.util.UUID

/** Where the server is and how to reach it. The token stays on this phone. */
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

    val configured: Boolean get() = serverUrl.isNotBlank() && token.isNotBlank()
}
