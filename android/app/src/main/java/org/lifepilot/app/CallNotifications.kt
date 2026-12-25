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
    private const val MISSED_ID = 1006
    private const val LISTEN_ID = 1007
    private const val RING_TIMEOUT_MS = 60_000L
    private const val STANDING = "standing"      // what's there all the time, so that it isn't mixed with what LifePilot tells you
    private const val FLAGS = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE

    private val caller = Person.Builder().setName("LifePilot").setImportant(true).build()

    private fun manager(context: Context) = context.getSystemService(NotificationManager::class.java)

    private fun screen(context: Context, code: Int, intent: Intent) = PendingIntent.getActivity(context, code, intent, FLAGS)

    private fun action(context: Context, code: Int, what: String, call: String = "") = PendingIntent.getBroadcast(context, code,
        Intent(context, CallActionReceiver::class.java).setAction(what).putExtra(CallActivity.ID, call), FLAGS)

    /** Rings.kt decides when. */
    fun ring(context: Context, call: IncomingCall) {
        val show = screen(context, 2, CallActivity.intent(context, call, CallActivity.SHOW))
        val n = NotificationCompat.Builder(context, if (call.asked) LifePilotApp.CH_ASKED else LifePilotApp.CH_RING)
            .setSmallIcon(R.drawable.ic_call)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .setAutoCancel(true)
            .setTimeoutAfter(RING_TIMEOUT_MS)
            .setContentIntent(show)
            .setFullScreenIntent(show, true)
        if (call.own) n.setContentTitle(call.reason).setContentText(call.text).setCategory(NotificationCompat.CATEGORY_ALARM)
            .addAction(0, "OK", action(context, 10, CallActionReceiver.STOP_RING))
            .addAction(0, "In 10 minutes", action(context, 11, CallActionReceiver.RING_LATER))
        else n.setContentTitle("LifePilot is calling").setContentText(call.about).setCategory(NotificationCompat.CATEGORY_CALL)
            .setStyle(NotificationCompat.CallStyle.forIncomingCall(caller, action(context, 3, CallActionReceiver.DECLINE, call.id),
                screen(context, 1, CallActivity.intent(context, call, CallActivity.ANSWER))))
        manager(context).notify(RING_ID, n.build().apply { flags = flags or Notification.FLAG_INSISTENT })
    }

    fun cancelRing(context: Context) = manager(context).cancel(RING_ID)

    fun missed(context: Context, call: IncomingCall) = manager(context).notify(MISSED_ID,
        NotificationCompat.Builder(context, LifePilotApp.CH_NOTES).setSmallIcon(R.drawable.ic_call).setContentTitle("LifePilot called")
            .setContentText(call.about).setStyle(NotificationCompat.BigTextStyle().bigText(call.about))
            .setCategory(NotificationCompat.CATEGORY_MISSED_CALL).setPriority(NotificationCompat.PRIORITY_HIGH).setAutoCancel(true)
            .setContentIntent(screen(context, 4, MainActivity.show(context)))
            .addAction(0, "Call back", screen(context, 12, MainActivity.talk(context))).build())

    fun cancelMissed(context: Context) = manager(context).cancel(MISSED_ID)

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
        .setGroup(STANDING)
        .setContentText("Listening for that on this phone only.")
        .setOngoing(true)
        .setContentIntent(screen(context, 4, MainActivity.show(context)))
        .quiet(context, "Say “Hey Jarvis” if you need something.")
        .addAction(0, "Stop listening", action(context, 6, CallActionReceiver.STOP_WAITING))
        .build()

    /** While it stays in touch with the laptop, so that it can reach you. */
    fun inTouch(context: Context): Notification = NotificationCompat.Builder(context, LifePilotApp.CH_IN_TOUCH)
        .setSmallIcon(R.drawable.ic_ring)
        .setContentTitle("LifePilot can reach you")
        .setGroup(STANDING)
        .setContentText("Reminders and calls come through while the app is closed.")
        .setOngoing(true)
        .setContentIntent(screen(context, 4, MainActivity.show(context)))
        .quiet(context, "Only a call you asked for will ring.")
        .build()

    /** While you asked for quiet, the standing notification says so, and ends it. */
    private fun NotificationCompat.Builder.quiet(context: Context, text: String): NotificationCompat.Builder {
        val until = Quiet.words(context).ifEmpty { return this }
        return setContentTitle("Quiet until $until").setContentText(text).addAction(0, "End it", action(context, 13, CallActionReceiver.END_QUIET))
    }

    /** After a restart Android gives the microphone back only once you've opened the app. */
    fun listenAgain(context: Context) = manager(context).notify(LISTEN_ID,
        NotificationCompat.Builder(context, LifePilotApp.CH_QUIET).setSmallIcon(R.drawable.ic_ring).setGroup(STANDING)
            .setContentTitle("“Hey Jarvis” is off since the restart")
            .setContentText("Tap to turn it on again. As your assistant app, LifePilot does that by itself.").setAutoCancel(true)
            .setStyle(NotificationCompat.BigTextStyle().bigText("Tap to turn it on again. As your assistant app, LifePilot does that by itself."))
            .setContentIntent(screen(context, 4, MainActivity.show(context))).build())

    fun cancelListenAgain(context: Context) = manager(context).cancel(LISTEN_ID)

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
