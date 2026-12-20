package org.lifepilot.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/** Decline from the ringing notification, or hang up from the ongoing one. */
class CallActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            DECLINE -> {
                CallNotifications.cancelRing(context)
                val id = intent.getStringExtra(CallActivity.EXTRA_ID) ?: return
                val done = goAsync()
                CoroutineScope(Dispatchers.IO).launch {
                    try { Api(context).decline(id) } catch (_: Exception) { } finally { done.finish() }
                }
            }
            HANG_UP -> VoiceCallService.hangUp(context)
        }
    }

    companion object {
        const val DECLINE = "org.lifepilot.app.DECLINE"
        const val HANG_UP = "org.lifepilot.app.HANG_UP"
    }
}
