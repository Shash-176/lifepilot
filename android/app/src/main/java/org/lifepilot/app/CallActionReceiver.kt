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
                Rings.taken(context)
                val id = intent.getStringExtra(CallActivity.ID).orEmpty().ifEmpty { return }
                val done = goAsync()
                CoroutineScope(Dispatchers.IO).launch {
                    try { Api(context).decline(id) } catch (_: Exception) { } finally { done.finish() }
                }
            }
            STOP_RING -> Rings.taken(context)
            RING_LATER -> later(context)
            HANG_UP -> TalkService.end()
            END_QUIET -> {
                val app = context.applicationContext
                Quiet.set(app, 0)
                val done = goAsync()
                Reach.scope.launch { try { Notes.meanwhile(app) } finally { done.finish() } }
            }
            STOP_FOLLOW -> { Follow.cancel(); CallNotifications.cancelStoppable(context) }
            STOP_WAITING -> { Settings(context).wakeWord = false; TalkService.refresh(context) }
        }
    }

    companion object {
        /** The phone's own ring, put off. */
        fun later(context: Context) {
            val call = Rings.state.value ?: return
            Rings.taken(context)
            Alarms.putOff(context, call.reason, 10, call = true)
        }

        const val STOP_RING = "org.lifepilot.app.STOP_RING"
        const val RING_LATER = "org.lifepilot.app.RING_LATER"
        const val DECLINE = "org.lifepilot.app.DECLINE"
        const val HANG_UP = "org.lifepilot.app.HANG_UP"
        const val STOP_FOLLOW = "org.lifepilot.app.STOP_FOLLOW"
        const val STOP_WAITING = "org.lifepilot.app.STOP_WAITING"
        const val END_QUIET = "org.lifepilot.app.END_QUIET"
    }
}
