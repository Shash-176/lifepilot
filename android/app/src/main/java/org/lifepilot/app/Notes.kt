package org.lifepilot.app

import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationCompat
import androidx.core.app.RemoteInput
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

/** What LifePilot tells you while you're not looking: reminders, briefs, a deadline getting close. You can answer right there. */
object Notes {
    const val OWN = "own"                        // from the phone itself, for the laptop didn't answer
    private const val TAG = "note"
    private const val TASK = "task"              // one note for each task, so its next step takes the place of the last one
    private const val SHORT = 60                 // a first line up to here is a headline
    private const val LATER_MIN = 10
    private const val SNOOZE_MIN = 30
    private const val SAID = "said"
    private const val ANSWER = "answer"          // LifePilot's answer to what you did with a note, in the same place
    private const val BRIEF_MS = 30_000L         // how long a mere "done" stays

    private fun manager(context: Context) = context.getSystemService(NotificationManager::class.java)

    fun show(context: Context, note: Note, quiet: Boolean = note.quiet, ask: Boolean = false, brief: Boolean = false) {
        val first = note.text.substringBefore('\n').trim()
        val headline = first.length <= SHORT
        val more = if (headline) note.text.substringAfter('\n', "").trim() else note.text
        val open = PendingIntent.getActivity(context, 30, PagesActivity.intent(context, "/chat").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        // in a talk it's said out loud, and on the chat page it's right in front of you
        val hush = quiet || Line.view.value.open || PagesActivity.chatting
        val n = NotificationCompat.Builder(context, if (hush) LifePilotApp.CH_QUIET else LifePilotApp.CH_NOTES)
            .setSmallIcon(R.drawable.ic_ring)
            .setContentTitle(if (headline) first else "LifePilot")
            .setContentText(more.ifEmpty { null })
            .setStyle(NotificationCompat.BigTextStyle().bigText(more.ifEmpty { null }))
            .setCategory(if (note.kind in REMINDERS) NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(if (hush) NotificationCompat.PRIORITY_LOW else NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(open)
        when {
            ask -> { n.addAction(0, "Yes", button(context, SAY, note, "yes")); n.addAction(0, "No", button(context, SAY, note, "no")) }
            note.kind == ANSWER -> n.addExtras(Bundle().apply { putBoolean(ANSWER, true) })
            note.task != null -> { n.addAction(0, "Done", button(context, DONE, note)); n.addAction(0, "Later", button(context, LATER, note)) }
            note.kind in REMINDERS -> n.addAction(0, "In $LATER_MIN minutes", button(context, LATER, note))
        }
        n.addAction(NotificationCompat.Action.Builder(0, "Reply", button(context, REPLY, note))
            .addRemoteInput(RemoteInput.Builder(SAID).setLabel("Tell LifePilot").build()).setAllowGeneratedReplies(true).build())
        if (note.kind == OWN) n.setDeleteIntent(button(context, SEEN, note))
        if (brief) n.setTimeoutAfter(BRIEF_MS)
        manager(context).notify(if (note.task != null) TASK else TAG, id(note.task ?: note.id), n.build())
    }

    private fun id(of: Long) = (of % 1_000_000_000).toInt()

    fun gone(context: Context, note: Long) = manager(context).cancel(TAG, id(note))

    /** You ended the quiet you asked for: tells the laptop, and shows what came in. */
    fun meanwhile(context: Context) = show(context, Note(System.currentTimeMillis(), try {
        Api(context).command("do_not_disturb", JSONObject().put("off", true))
    } catch (e: Exception) { Api.words(e, context) }, kind = ANSWER), quiet = true)

    /** You've seen them, on the chat page. */
    fun seen(context: Context) {
        clear(context) { it.tag == TAG || it.tag == TASK }
        Alarms.seen(context)
    }

    /** These tasks are still open. A note about any other has had its time, unless it's what you were just told about it. */
    fun open(context: Context, tasks: List<Long>) {
        val still = tasks.map(::id).toSet()
        clear(context) { it.tag == TASK && it.id !in still && !it.notification.extras.getBoolean(ANSWER) }
    }

    private fun clear(context: Context, which: (StatusBarNotification) -> Boolean) =
        manager(context).run { activeNotifications.filter(which).forEach { cancel(it.tag, it.id) } }

    private val REMINDERS = setOf("routine", "followup", "chief", OWN)
    private const val DONE = "org.lifepilot.app.NOTE_DONE"
    private const val LATER = "org.lifepilot.app.NOTE_LATER"
    private const val REPLY = "org.lifepilot.app.NOTE_REPLY"
    private const val SAY = "org.lifepilot.app.NOTE_SAY"
    private const val SEEN = "org.lifepilot.app.NOTE_SEEN"

    private fun button(context: Context, what: String, note: Note, words: String = ""): PendingIntent {
        val intent = Intent(context, Buttons::class.java).setAction(what).putExtra("id", note.id).putExtra("text", note.text)
            .putExtra("kind", note.kind).putExtra("keys", note.keys.toTypedArray()).putExtra("task", note.task ?: -1L).putExtra(SAID, words)
        // the words you type are added to the intent, so that one has to be open to changes
        val open = if (what == REPLY) FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE
        return PendingIntent.getBroadcast(context, "$what$words${note.id} ${note.task}".hashCode(), intent, PendingIntent.FLAG_UPDATE_CURRENT or open)
    }

    private val FLAG_MUTABLE = if (android.os.Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0

    /** The buttons under a note, and what you type there. */
    class Buttons : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val app = context.applicationContext
            val done = goAsync()
            val work = Reach.scope.launch { act(app, intent) }
            Reach.scope.launch { withTimeoutOrNull(HOLD_MS) { work.join() }; done.finish() }
        }
    }

    private const val HOLD_MS = 9_000L           // Android wants its receiver back; an answer may take longer than that

    internal fun act(context: Context, intent: Intent) {
        val what = intent.action.orEmpty()
        val note = Note(intent.getLongExtra("id", 0), intent.getStringExtra("text").orEmpty(), kind = intent.getStringExtra("kind").orEmpty(),
            keys = intent.getStringArrayExtra("keys").orEmpty().toList(), task = intent.getLongExtra("task", -1).takeIf { it >= 0 })
        val words = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(SAID)?.toString()?.trim() ?: intent.getStringExtra(SAID).orEmpty()
        Alarms.seen(context, note.keys)
        if (what == SEEN) return
        if (what == LATER && note.task == null) {
            gone(context, note.id)
            return Alarms.putOff(context, note.text, LATER_MIN)
        }
        var ask = false
        var brief = false
        val answer = try {
            when (what) {
                DONE -> Api(context).command("complete_task", JSONObject().put("task_id", note.task).put("confirm", true)).also { brief = true }
                LATER -> Api(context).command("snooze_task", JSONObject().put("task_id", note.task).put("minutes", SNOOZE_MIN)).also { brief = true }
                else -> {
                    if (words.isEmpty()) return
                    show(context, Note(note.id, "You: $words\n…", kind = ANSWER, task = note.task), quiet = true)
                    val entries = Api(context).chat(words, emptyList())
                    val last = entries.getJSONObject(entries.length() - 1)
                    ask = (last.optJSONObject("meta")?.optJSONArray("asked")?.length() ?: 0) > 0
                    last.getString("text")
                }
            }
        } catch (e: Exception) { Api.words(e, context) + "\n" + if (words.isEmpty()) note.text else "Not sent: “$words”" }
        show(context, Note(note.id, answer, kind = ANSWER, task = note.task), quiet = true, ask = ask, brief = brief)
    }
}
