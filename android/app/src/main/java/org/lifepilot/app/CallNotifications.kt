package org.lifepilot.app

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.Person

/** The ringing notification: a CallStyle one, which Android shows like a real incoming call. */
object CallNotifications {
    const val RING_ID = 1001
    const val LIVE_ID = 1002
    private const val RING_TIMEOUT_MS = 60_000L

    private val caller = Person.Builder().setName("LifePilot").setImportant(true).build()

    fun ring(context: Context, call: IncomingCall) {
        val answer = CallActivity.intent(context, call, CallActivity.ACTION_ANSWER)
        val show = CallActivity.intent(context, call, CallActivity.ACTION_SHOW)
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val answerPi = PendingIntent.getActivity(context, 1, answer, flags)
        val showPi = PendingIntent.getActivity(context, 2, show, flags)
        val declinePi = PendingIntent.getBroadcast(context, 3,
            Intent(context, CallActionReceiver::class.java).setAction(CallActionReceiver.DECLINE)
                .putExtra(CallActivity.EXTRA_ID, call.id), flags)

        val n = NotificationCompat.Builder(context, LifePilotApp.CH_RING)
            .setSmallIcon(R.drawable.ic_call)
            .setContentTitle("LifePilot is calling")
            .setContentText(call.text.ifBlank { call.reason })
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .setAutoCancel(true)
            .setTimeoutAfter(RING_TIMEOUT_MS)
            .setContentIntent(showPi)
            .setFullScreenIntent(showPi, true)
            .setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, declinePi, answerPi))
            .build()
        n.flags = n.flags or Notification.FLAG_INSISTENT
        context.getSystemService(NotificationManager::class.java).notify(RING_ID, n)
    }

    fun ongoing(context: Context, call: IncomingCall): Notification {
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val show = PendingIntent.getActivity(context, 4, CallActivity.intent(context, call, CallActivity.ACTION_SHOW), flags)
        val hangUp = PendingIntent.getBroadcast(context, 5,
            Intent(context, CallActionReceiver::class.java).setAction(CallActionReceiver.HANG_UP), flags)
        return NotificationCompat.Builder(context, LifePilotApp.CH_LIVE)
            .setSmallIcon(R.drawable.ic_call)
            .setContentTitle("On a call with LifePilot")
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setOngoing(true)
            .setContentIntent(show)
            .setStyle(NotificationCompat.CallStyle.forOngoingCall(caller, hangUp))
            .build()
    }

    fun cancelRing(context: Context) =
        context.getSystemService(NotificationManager::class.java).cancel(RING_ID)
}
