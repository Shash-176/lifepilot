package org.lifepilot.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/** The buttons on LifePilot's notifications. */
class CallActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            DECLINE -> {
                CallNotifications.cancelRing(context)
                val id = intent.getStringExtra(CallActivity.ID).orEmpty().ifEmpty { return }
                val done = goAsync()
                CoroutineScope(Dispatchers.IO).launch {
                    try { Api(context).decline(id) } catch (_: Exception) { } finally { done.finish() }
                }
            }
            HANG_UP -> TalkService.end()
            STOP_FOLLOW -> { Follow.cancel(); CallNotifications.cancelStoppable(context) }
            STOP_WAITING -> { Settings(context).wakeWord = false; TalkService.refresh(context) }
        }
    }

    companion object {
        const val DECLINE = "org.lifepilot.app.DECLINE"
        const val HANG_UP = "org.lifepilot.app.HANG_UP"
        const val STOP_FOLLOW = "org.lifepilot.app.STOP_FOLLOW"
        const val STOP_WAITING = "org.lifepilot.app.STOP_WAITING"
    }
}
