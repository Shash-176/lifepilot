package org.lifepilot.app

import android.app.NotificationManager
import android.app.NotificationManager.INTERRUPTION_FILTER_ALL
import android.app.NotificationManager.INTERRUPTION_FILTER_PRIORITY
import android.content.Context
import android.text.format.DateFormat
import java.util.Date

/**
 * "Don't disturb me until five." The laptop keeps quiet until then by itself (quiet.py). With your permission this turns
 * on the phone's own Do Not Disturb with it, so that nothing else makes a sound either. The phone ends it by its own
 * clock, also while the laptop sleeps.
 */
object Quiet {
    private fun manager(context: Context) = context.getSystemService(NotificationManager::class.java)

    /** Whether you let LifePilot silence the whole phone. */
    fun allowed(context: Context): Boolean = manager(context).isNotificationPolicyAccessGranted

    /** Until that moment by this phone's clock. 0 or a time gone by: it's over. */
    @Synchronized fun set(context: Context, until: Long) {
        val settings = Settings(context)
        val end = if (until > System.currentTimeMillis()) until else 0
        val news = end != settings.quietUntil
        settings.quietUntil = end
        Alarms.quietOver(context, end)
        silence(context, settings, end > 0)
        if (news) TalkService.refresh(context)                 // its notification says so
    }

    /** After a restart, or once you allowed it. */
    fun restore(context: Context) = set(context, Settings(context).quietUntil)

    private fun silence(context: Context, settings: Settings, on: Boolean) {
        val nm = manager(context)
        if (!nm.isNotificationPolicyAccessGranted || on == settings.silenced) return
        if (on && nm.currentInterruptionFilter != INTERRUPTION_FILTER_ALL) return       // you did that yourself, so you'll end it, too
        nm.setInterruptionFilter(if (on) INTERRUPTION_FILTER_PRIORITY else INTERRUPTION_FILTER_ALL)
        settings.silenced = on
    }

    /** "5:00 pm", or nothing when it isn't quiet. */
    fun words(context: Context): String = Settings(context).quietUntil.takeIf { it > System.currentTimeMillis() }
        ?.let { DateFormat.getTimeFormat(context).format(Date(it + 30_000)) }.orEmpty()       // to the nearest minute
}
