package org.lifepilot.app

import android.content.Context
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** Starts what had to wait until LifePilot stopped talking: music, or a phone call you can still stop. */
object Follow {
    private const val TIME_TO_STOP_MS = 3_500L
    private var stop: CompletableDeferred<Unit>? = null

    suspend fun on(context: Context, after: PhoneActions.After) {
        if (after.cancellable) {
            val stopped = CompletableDeferred<Unit>().also { stop = it }
            val card = Card.Tap(after.what + "…", "Cancel") { cancel() }
            Line.show(card)
            if (!InFront.now) CallNotifications.stoppable(context, after.what)
            val cancelled = withTimeoutOrNull(TIME_TO_STOP_MS) { stopped.await() } != null
            stop = null
            CallNotifications.cancelStoppable(context)
            Line.change { it.without(card) }
            if (cancelled) return Line.show(Card.Note("Stopped. ${after.what} didn't happen."))
        }
        try {
            withContext(Dispatchers.IO) { after.run() }
            if (after.cancellable) Line.show(Card.Done(after.what))
        } catch (e: Exception) {
            Line.change { it.copy(trouble = "That didn't work on the phone: ${e.message}") }
        }
    }

    fun cancel() { stop?.complete(Unit) }
}
