package org.lifepilot.app

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Telephony
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.temporal.ChronoUnit

/**
 * Your bank's payment alerts, sent to LifePilot so you don't have to type what you spent.
 *
 * Only messages from a business that look like a debit or credit alert leave the phone (Logic.looksLikeBankAlert); the
 * server keeps the payment and drops the message. Alerts wait here, in the app's private storage, until the
 * server can be reached, and each one is sent once. Off until you turn it on.
 */
object BankMessages {
    private const val PREFS = "lifepilot_bank"
    private const val BATCH = 200
    private const val REMEMBER = 3000

    data class Alert(val key: String, val text: String, val sentAt: Long)

    fun permitted(context: Context): Boolean = listOf(Manifest.permission.RECEIVE_SMS, Manifest.permission.READ_SMS)
        .all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }

    fun on(context: Context): Boolean = Settings(context).bankMessages && permitted(context)

    fun sentCount(context: Context): Int = prefs(context).getInt("sent_total", 0)

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Queues the alerts not seen before. Returns how many were new. */
    @Synchronized
    fun enqueue(context: Context, alerts: List<Alert>): Int {
        val p = prefs(context)
        val seen = keys(p.getString("seen", "[]")).toMutableSet()
        val queue = JSONArray(p.getString("queue", "[]"))
        var added = 0
        for (a in alerts) {
            if (!seen.add(a.key)) continue
            queue.put(JSONObject().put("key", a.key).put("text", a.text.take(2000)).put("at", a.sentAt))
            added++
        }
        val keep = seen.toList().takeLast(REMEMBER)
        p.edit().putString("queue", queue.toString()).putString("seen", JSONArray(keep).toString()).apply()
        return added
    }

    /** Sends what is waiting. Returns how many the server took; what fails stays queued for next time. */
    @Synchronized
    fun flush(context: Context): Int {
        val settings = Settings(context)
        if (!settings.configured) return 0
        val p = prefs(context)
        var queue = JSONArray(p.getString("queue", "[]"))
        var sent = 0
        while (queue.length() > 0) {
            val n = minOf(BATCH, queue.length())
            val batch = JSONArray()
            for (i in 0 until n) {
                val o = queue.getJSONObject(i)
                batch.put(JSONObject().put("text", o.getString("text")).put("received", iso(o.getLong("at"))))
            }
            try {
                Api(settings).sendBankMessages(batch)
            } catch (_: Exception) {
                break
            }
            val rest = JSONArray()
            for (i in n until queue.length()) rest.put(queue.get(i))
            queue = rest
            sent += n
            p.edit().putString("queue", queue.toString()).putInt("sent_total", p.getInt("sent_total", 0) + n).apply()
        }
        return sent
    }

    /** Reads the inbox for alerts from the last `days` days, so payments before you turned this on count too. */
    fun catchUp(context: Context, days: Long = 60): Int {
        if (!permitted(context)) return 0
        val since = Instant.now().minus(days, ChronoUnit.DAYS).toEpochMilli()
        val found = mutableListOf<Alert>()
        context.contentResolver.query(
            Telephony.Sms.Inbox.CONTENT_URI,
            arrayOf(Telephony.Sms.ADDRESS, Telephony.Sms.BODY, Telephony.Sms.DATE, Telephony.Sms.DATE_SENT),
            "${Telephony.Sms.DATE} >= ?", arrayOf(since.toString()), "${Telephony.Sms.DATE} ASC",
        )?.use { c ->
            while (c.moveToNext()) {
                val sender = c.getString(0).orEmpty()
                val body = c.getString(1) ?: continue
                val sentAt = c.getLong(3).takeIf { it > 0 } ?: c.getLong(2)
                if (Logic.looksLikeBankAlert(sender, body)) found += Alert(Logic.messageKey(sender, body, sentAt), body, sentAt)
            }
        }
        enqueue(context, found)
        flush(context)
        return found.size
    }

    private fun keys(json: String?): List<String> {
        val a = JSONArray(json ?: "[]")
        return (0 until a.length()).map { a.getString(it) }
    }

    private fun iso(millis: Long): String =
        OffsetDateTime.ofInstant(Instant.ofEpochMilli(millis).truncatedTo(ChronoUnit.SECONDS), ZoneId.systemDefault())
            .toString()

    /** A new text message. Bank alerts are queued and sent; everything else is left alone. */
    class Receiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION || !on(context)) return
            val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
            val alerts = parts.groupBy { it.displayOriginatingAddress.orEmpty() }.mapNotNull { (sender, pieces) ->
                val body = pieces.joinToString("") { it.displayMessageBody.orEmpty() }
                val sentAt = pieces.first().timestampMillis
                if (Logic.looksLikeBankAlert(sender, body)) Alert(Logic.messageKey(sender, body, sentAt), body, sentAt) else null
            }
            if (alerts.isEmpty()) return
            val done = goAsync()
            CoroutineScope(Dispatchers.IO).launch {
                try {
                    enqueue(context, alerts)
                    flush(context)
                } catch (_: Exception) {
                } finally { done.finish() }
            }
        }
    }
}
