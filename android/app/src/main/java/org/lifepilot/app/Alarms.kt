package org.lifepilot.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException

/**
 * The phone's own alarms for what's coming up, so that it comes at its minute even when the laptop sleeps or there's no
 * connection. When one goes off the laptop is asked first, for it may ring properly or know that it's settled by now. If
 * it doesn't answer, the phone says it by itself.
 */
object Alarms {
    private const val ASK_MS = 6_000L
    private const val AFTER_MS = 1_000L          // the laptop goes by its own clock, so give it the minute's first second
    private const val AGAIN_MIN = 4
    private const val LATE_MS = 5 * 60_000L      // after that a ring is too late, and only a note
    private const val CHECK_MS = 15 * 60_000L
    private const val PUT_OFF = "put-off:"
    private const val AGAIN = "again:"           // a ring nobody stopped, for the second time
    private const val CHECK = "check"
    private const val QUIET_OVER = "quiet-over"

    private fun manager(context: Context) = context.getSystemService(AlarmManager::class.java)

    private fun intent(context: Context, key: String) = PendingIntent.getBroadcast(context, 0,
        Intent(context, Receiver::class.java).setData(Uri.fromParts("lifepilot-alarm", key, null)),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    /** The laptop's list as it is now. What's no longer on it won't go off. */
    @Synchronized fun set(context: Context, plan: List<Coming>) {
        val settings = Settings(context)
        val keys = plan.map { it.key }.toSet()
        for (old in settings.ahead) if (old.key !in keys) manager(context).cancel(intent(context, old.key))
        settings.ahead = plan
        for (c in plan) if (!settings.wasTold(c.key)) set(context, c)
    }

    private fun set(context: Context, c: Coming) {
        val at = c.at + AFTER_MS
        if (at <= System.currentTimeMillis()) return
        val am = manager(context)
        val go = intent(context, c.key)
        val exact = Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()
        when {
            !exact -> am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, go)
            // a call you asked for is an alarm clock: nothing holds those back, however deep the phone sleeps
            c.call && (c.key.startsWith("routine:") || ours(c.key)) ->
                am.setAlarmClock(AlarmManager.AlarmClockInfo(at, PendingIntent.getActivity(context, 0, MainActivity.show(context),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)), go)
            else -> am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, go)
        }
    }

    /** Set by this phone, so the laptop doesn't know of it. */
    private fun ours(key: String) = key.startsWith(PUT_OFF) || key.startsWith(AGAIN)

    /** Once more in a few minutes, from this phone alone. */
    fun putOff(context: Context, text: String, minutes: Int, call: Boolean = false) { later(context, PUT_OFF, text, minutes, call) }

    @Synchronized private fun later(context: Context, kind: String, text: String, minutes: Int, call: Boolean): Coming {
        val settings = Settings(context)
        val now = System.currentTimeMillis()
        val c = Coming("$kind$now", now + minutes * 60_000L, text, call)
        settings.putOff = settings.putOff.filter { it.at > now } + c
        set(context, c)
        return c
    }

    /** You saw the note about a ring you missed (these, or any), so it needn't ring for that again. */
    @Synchronized fun seen(context: Context, keys: List<String>? = null) {
        val settings = Settings(context)
        val (over, rest) = settings.putOff.partition { it.key.startsWith(AGAIN) && (keys == null || it.key in keys) }
        if (over.isEmpty()) return
        over.forEach { manager(context).cancel(intent(context, it.key)) }
        settings.putOff = rest
    }

    /** Android forgets alarms when the phone restarts, and what came up while it was off is due right now. */
    private fun restore(context: Context) = Settings(context).run {
        val now = System.currentTimeMillis()
        for (c in (ahead + putOff).filter { !wasTold(it.key) })
            if (c.at + AFTER_MS > now) set(context, c) else Reach.scope.launch { due(context, c.key) }
    }

    /** Looks in every quarter of an hour that the phone is still in touch, for as long as it should be. */
    fun check(context: Context, on: Boolean) {
        val go = intent(context, CHECK)
        if (on) manager(context).setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + CHECK_MS, go)
        else manager(context).cancel(go)
    }

    /** When the quiet you asked for ends, or 0 when there's none. */
    fun quietOver(context: Context, at: Long) {
        val go = intent(context, QUIET_OVER)
        val am = manager(context)
        if (at == 0L) am.cancel(go)
        else if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, go)
        else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, go)
    }

    internal suspend fun due(context: Context, key: String) {
        val settings = Settings(context)
        if (ours(key)) {
            val it = settings.putOff.firstOrNull { it.key == key } ?: return
            settings.putOff = settings.putOff.filter { it.key != key }
            if (key.startsWith(AGAIN)) Notes.gone(context, it.at)
            return say(context, it)
        }
        if (settings.wasTold(key)) return
        withTimeoutOrNull(ASK_MS) { try { Reach.ask(context, 0, due = true) } catch (_: IOException) { } }
        // Whatever the laptop answered, it brought the list up to date: told, rung for, moved or settled.
        val still = settings.ahead.firstOrNull { it.key == key && it.at <= System.currentTimeMillis() } ?: return
        if (settings.tell(listOf(key), itself = true)) say(context, still)
    }

    private fun say(context: Context, c: Coming) {
        // a check-in is a talk, which takes the laptop, so without it that's only a note; and nothing rings into a talk
        val rings = c.call && !c.key.startsWith("followup:") && !Line.view.value.open && System.currentTimeMillis() - c.at < LATE_MS
        if (rings) Rings.ring(context, IncomingCall(IncomingCall.OWN + c.key, c.text, when {
            c.key.startsWith(AGAIN) -> "Your phone rang for this a few minutes ago."
            c.key.startsWith(PUT_OFF) -> "You put this off a few minutes ago."
            else -> "The laptop doesn't answer right now, so your phone rings by itself."
        }, asked = !c.key.startsWith("task:")))
        else Notes.show(context, Note(c.at, c.text, c.quiet, Notes.OWN, listOf(c.key)))
    }

    /** Nobody stopped the phone's own ring: that's left as a note, and rings once more in a few minutes if you don't see it. */
    fun missed(context: Context, call: IncomingCall) {
        val again = if (call.id.startsWith(IncomingCall.OWN + AGAIN)) null else later(context, AGAIN, call.reason, AGAIN_MIN, call = true)
        Notes.show(context, Note(again?.at ?: System.currentTimeMillis(), call.reason, kind = Notes.OWN, keys = listOfNotNull(again?.key)))
    }

    class Receiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val key = intent.data?.schemeSpecificPart ?: return
            if (key == CHECK) { TalkService.refresh(context); Reach.check(context); return }
            if (key == QUIET_OVER) return Quiet.set(context, 0)
            val done = goAsync()
            Reach.scope.launch { try { due(context.applicationContext, key) } finally { done.finish() } }
        }
    }

    /** The phone restarted, or the app was updated. */
    class Boot : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
            if (!Settings(context).configured) return
            restore(context.applicationContext)
            Quiet.restore(context)
            TalkService.refresh(context)
        }
    }
}
