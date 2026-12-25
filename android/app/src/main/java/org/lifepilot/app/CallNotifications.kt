package org.lifepilot.app

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.Person

/** LifePilot's notifications: its calls, which Android shows like real ones, and what goes on while you're elsewhere. */
object CallNotifications {
    const val LIVE_ID = 1002
    private const val RING_ID = 1001
    private const val OPEN_ID = 1003
    private const val STOP_ID = 1004
    private const val UNLOCK_ID = 1005
    private const val RING_TIMEOUT_MS = 60_000L
    private const val FLAGS = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE

    private val caller = Person.Builder().setName("LifePilot").setImportant(true).build()

    private fun manager(context: Context) = context.getSystemService(NotificationManager::class.java)

    private fun screen(context: Context, code: Int, intent: Intent) = PendingIntent.getActivity(context, code, intent, FLAGS)

    private fun action(context: Context, code: Int, what: String, call: String = "") = PendingIntent.getBroadcast(context, code,
        Intent(context, CallActionReceiver::class.java).setAction(what).putExtra(CallActivity.ID, call), FLAGS)

    fun ring(context: Context, call: IncomingCall) {
        val show = screen(context, 2, CallActivity.intent(context, call, CallActivity.SHOW))
        val answer = screen(context, 1, CallActivity.intent(context, call, CallActivity.ANSWER))
        val n = NotificationCompat.Builder(context, LifePilotApp.CH_RING)
            .setSmallIcon(R.drawable.ic_call)
            .setContentTitle("LifePilot is calling")
            .setContentText(call.text.ifBlank { call.reason })
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .setAutoCancel(true)
            .setTimeoutAfter(RING_TIMEOUT_MS)
            .setContentIntent(show)
            .setFullScreenIntent(show, true)
            .setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, action(context, 3, CallActionReceiver.DECLINE, call.id), answer))
            .build()
        n.flags = n.flags or Notification.FLAG_INSISTENT
        manager(context).notify(RING_ID, n)
    }

    fun cancelRing(context: Context) = manager(context).cancel(RING_ID)

    /** While a talk is open, wherever you are on the phone. */
    fun talking(context: Context): Notification = NotificationCompat.Builder(context, LifePilotApp.CH_LIVE)
        .setSmallIcon(R.drawable.ic_ring)
        .setContentTitle("Talking with LifePilot")
        .setCategory(NotificationCompat.CATEGORY_CALL)
        .setOngoing(true)
        .setContentIntent(screen(context, 4, MainActivity.show(context)))
        .setStyle(NotificationCompat.CallStyle.forOngoingCall(caller, action(context, 5, CallActionReceiver.HANG_UP)))
        .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
        .build()

    /** While it listens for its name. */
    fun waiting(context: Context): Notification = NotificationCompat.Builder(context, LifePilotApp.CH_WAITING)
        .setSmallIcon(R.drawable.ic_ring)
        .setContentTitle("Say “Hey Jarvis”")
        .setContentText("Listening for that on this phone only.")
        .setOngoing(true)
        .setContentIntent(screen(context, 4, MainActivity.show(context)))
        .addAction(0, "Stop listening", action(context, 6, CallActionReceiver.STOP_WAITING))
        .build()

    /** Something LifePilot was asked to open while Android didn't let it. */
    fun toOpen(context: Context, intent: Intent, label: String) = manager(context).notify(OPEN_ID,
        NotificationCompat.Builder(context, LifePilotApp.CH_READY).setSmallIcon(R.drawable.ic_ring).setContentTitle(label)
            .setContentText("Tap to open").setPriority(NotificationCompat.PRIORITY_HIGH).setAutoCancel(true)
            .setContentIntent(screen(context, 7, intent)).build())

    /** A phone call that's about to start, with a moment to stop it. */
    fun stoppable(context: Context, what: String) = manager(context).notify(STOP_ID,
        NotificationCompat.Builder(context, LifePilotApp.CH_READY).setSmallIcon(R.drawable.ic_call).setContentTitle("$what…")
            .setPriority(NotificationCompat.PRIORITY_HIGH).addAction(0, "Cancel", action(context, 8, CallActionReceiver.STOP_FOLLOW)).build())

    fun cancelStoppable(context: Context) = manager(context).cancel(STOP_ID)

    /** Its name was said while the phone was locked. */
    fun unlockToTalk(context: Context) = manager(context).notify(UNLOCK_ID,
        NotificationCompat.Builder(context, LifePilotApp.CH_READY).setSmallIcon(R.drawable.ic_ring).setContentTitle("Unlock to talk")
            .setContentText("Tap here, or allow talking while locked in LifePilot's settings.").setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true).setTimeoutAfter(20_000).setContentIntent(screen(context, 9, MainActivity.talk(context))).build())
}
