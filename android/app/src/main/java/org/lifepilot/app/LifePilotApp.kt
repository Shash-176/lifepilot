package org.lifepilot.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.media.AudioAttributes
import android.media.RingtoneManager

class LifePilotApp : Application() {
    override fun onCreate() {
        super.onCreate()
        registerActivityLifecycleCallbacks(InFront)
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
        val asked = NotificationChannel(CH_ASKED, "Calls you asked for", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "“Call me at half past four.” Like an alarm you set, it also rings while the phone is on Do Not Disturb."
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
            )
            enableVibration(true)
        }
        val live = NotificationChannel(CH_LIVE, "While you talk", NotificationManager.IMPORTANCE_LOW)
        val waiting = NotificationChannel(CH_WAITING, "Listening for “Hey Jarvis”", NotificationManager.IMPORTANCE_MIN)
        val ready = NotificationChannel(CH_READY, "Ready to open", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Something you asked LifePilot to open while you were in another app."
        }
        val notes = NotificationChannel(CH_NOTES, "Reminders and messages", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "What you asked to be reminded of, your briefs, and what can't wait."
        }
        val quiet = NotificationChannel(CH_QUIET, "Quiet notes", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Worth knowing, not worth a sound."
        }
        val inTouch = NotificationChannel(CH_IN_TOUCH, "Staying in touch with your laptop", NotificationManager.IMPORTANCE_MIN)
        nm.createNotificationChannels(listOf(ring, asked, notes, quiet, live, waiting, ready, inTouch))
        nm.deleteNotificationChannel("backup")                  // from before 0.7
    }

    companion object {
        const val CH_RING = "ring"
        const val CH_ASKED = "asked"
        const val CH_LIVE = "live"
        const val CH_WAITING = "waiting"
        const val CH_READY = "ready"
        const val CH_NOTES = "notes"
        const val CH_QUIET = "quiet"
        const val CH_IN_TOUCH = "in_touch"
    }
}
