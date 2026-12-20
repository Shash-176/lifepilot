package org.lifepilot.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.media.AudioAttributes
import android.media.RingtoneManager

class LifePilotApp : Application() {
    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NotificationManager::class.java)
        val ring = NotificationChannel(CH_RING, "Calls from LifePilot", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "LifePilot rings like a phone call when something needs you."
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
            )
            enableVibration(true)
        }
        val live = NotificationChannel(CH_LIVE, "Ongoing call", NotificationManager.IMPORTANCE_LOW)
        val backup = NotificationChannel(CH_BACKUP, "Backup reminders", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Used when the server can't be reached at a time you agreed on."
        }
        nm.createNotificationChannels(listOf(ring, live, backup))
    }

    companion object {
        const val CH_RING = "ring"
        const val CH_LIVE = "live"
        const val CH_BACKUP = "backup"
    }
}
