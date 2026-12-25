package org.lifepilot.app

import android.content.Context
import android.os.PowerManager
import android.os.SystemClock
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/** The call that's ringing on this phone right now, from the first ring until you take it, decline it or miss it. */
object Rings {
    private const val RING_MS = 60_000L
    private const val NEARLY_MS = 50_000L
    private val ringing = MutableStateFlow<IncomingCall?>(null)
    val state: StateFlow<IncomingCall?> = ringing
    private var last = ""                 // a call rings once, however the phone heard of it
    private var since = 0L
    private var end: Job? = null

    /** The laptop's call this phone knows about, until the laptop says it's over. */
    @Volatile var known = ""
        private set

    @Synchronized fun ring(context: Context, call: IncomingCall) {
        if (!call.own) known = call.id
        if (call.id == last || Line.view.value.open) return
        last = call.id
        since = SystemClock.elapsedRealtime()
        ringing.value = call
        val app = context.applicationContext
        CallNotifications.ring(app, call)
        end?.cancel()
        end = Reach.scope.launch {
            val awake = app.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "lifepilot:ring")
            awake.acquire(RING_MS + 5_000)
            try { delay(RING_MS); missed(app, call) } finally { if (awake.isHeld) awake.release() }
        }
    }

    /** You answered or declined it, here. */
    @Synchronized fun taken(context: Context) {
        val own = ringing.value?.own == true
        over(context)
        if (!own) CallNotifications.cancelMissed(context)        // you're in touch again
    }

    private fun over(context: Context) {
        ringing.value = null
        end?.cancel()
        CallNotifications.cancelRing(context)
    }

    /** The laptop says it isn't ringing any more: nobody picked up, or you did somewhere else. */
    @Synchronized fun gone(context: Context) {
        known = ""
        val call = ringing.value?.takeIf { !it.own } ?: return
        if (SystemClock.elapsedRealtime() - since >= NEARLY_MS) missed(context, call) else taken(context)
    }

    @Synchronized private fun missed(context: Context, call: IncomingCall) {
        if (ringing.value != call) return
        over(context)
        if (call.own) Alarms.missed(context, call) else {
            Settings(context).tell(listOf("call:${call.id}"))       // so the laptop's note about it isn't a second one
            CallNotifications.missed(context, call)
        }
    }
}
