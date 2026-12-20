package org.lifepilot.app

import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.time.Instant

/**
 * Local alarms for the check-ins you agreed on, so a time you set still reaches you
 * when the server, the network or push is down. They ring a little after the server's
 * own call would have, and stay quiet when the server is reachable.
 */
object BackupAlarms {

    /** Fetches agreed follow-ups and (re)sets alarms for the next two days. Blocking. */
    fun sync(context: Context): Int {
        val settings = Settings(context)
        val plan = Logic.backupAlarms(Api(settings).followups(), Instant.now())
        val am = context.getSystemService(AlarmManager::class.java)
        settings.alarmIds.forEach { id -> am.cancel(pending(context, id.toLong(), "")) }
        val exact = Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()
        for ((f, at) in plan) {
            val pi = pending(context, f.id, f.about)
            if (exact) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at.toEpochMilli(), pi)
            else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at.toEpochMilli(), pi)
        }
        settings.alarmIds = plan.map { it.first.id.toString() }.toSet()
        return plan.size
    }

    private fun pending(context: Context, id: Long, about: String): PendingIntent =
        PendingIntent.getBroadcast(context, id.toInt(),
            Intent(context, Receiver::class.java).putExtra("id", id).putExtra("about", about),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    class Receiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val id = intent.getLongExtra("id", -1)
            val about = intent.getStringExtra("about").orEmpty()
            val done = goAsync()
            CoroutineScope(Dispatchers.IO).launch {
                try {
                    val serverHandled = try {
                        Api(context).followupStatus(id) != "pending" || Api(context).health()
                    } catch (_: Exception) { false }
                    if (!serverHandled) remind(context, id, about)
                } finally { done.finish() }
            }
        }
    }

    /** Resets alarms after a restart, since Android forgets them. */
    class BootReceiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != Intent.ACTION_BOOT_COMPLETED || !Settings(context).configured) return
            val done = goAsync()
            CoroutineScope(Dispatchers.IO).launch {
                try { sync(context) } catch (_: Exception) { } finally { done.finish() }
            }
        }
    }

    private fun remind(context: Context, id: Long, about: String) {
        val open = PendingIntent.getActivity(context, 10,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(context, LifePilotApp.CH_BACKUP)
            .setSmallIcon(R.drawable.ic_call)
            .setContentTitle("Checking in like we agreed")
            .setContentText(about.ifBlank { "You asked me to check back now." })
            .setStyle(NotificationCompat.BigTextStyle().bigText(
                (about.ifBlank { "You asked me to check back now." }) +
                    "\nI can't reach the LifePilot server, so this is the phone's backup reminder."))
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(open)
            .build()
        context.getSystemService(NotificationManager::class.java).notify(2000 + id.toInt(), n)
    }
}
