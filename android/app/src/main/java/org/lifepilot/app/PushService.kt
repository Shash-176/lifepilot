package org.lifepilot.app

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/** The server's ring arrives as a high-priority data message; this turns it into a ringing call. */
class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        val d = message.data
        if (d["type"] != "call") return
        val id = d["call_id"] ?: return
        CallNotifications.ring(this, IncomingCall(id, d["reason"].orEmpty(), d["text"].orEmpty()))
    }

    override fun onNewToken(token: String) {
        val settings = Settings(this)
        settings.pushToken = token
        if (settings.configured) {
            Thread { try { Api(settings).registerDevice() } catch (_: Exception) { } }.start()
        }
    }
}
