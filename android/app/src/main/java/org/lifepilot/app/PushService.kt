package org.lifepilot.app

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.runBlocking
import java.io.IOException

/** With a Firebase key on the laptop, a push wakes the phone: for a call, or to fetch what's new. */
class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        val d = message.data
        when (d["type"]) {
            "call" -> Rings.ring(this, IncomingCall(d["call_id"] ?: return, d["reason"].orEmpty(), d["text"].orEmpty(), d["asked"] == "true"))
            "news" -> runBlocking { try { Reach.ask(this@PushService, 0) } catch (_: IOException) { } }     // this is a worker thread
        }
    }

    override fun onNewToken(token: String) {
        val settings = Settings(this)
        settings.pushToken = token
        if (settings.configured) {
            Thread { try { Api(settings).registerDevice() } catch (_: Exception) { } }.start()
        }
    }
}
