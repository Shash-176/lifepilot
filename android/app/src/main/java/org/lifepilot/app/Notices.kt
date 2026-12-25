package org.lifepilot.app

import android.app.Activity
import android.app.Notification
import android.app.NotificationManager
import android.app.RemoteInput
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.provider.Settings as AndroidSettings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationCompat

/**
 * Your notifications, for when you ask "any messages?" or "tell Riya I'm on my way".
 *
 * Off until you allow it in Android's settings. They're only looked at when you ask: nothing is stored, and nothing
 * leaves the phone by itself.
 */
class Notices : NotificationListenerService() {
    override fun onListenerConnected() { connected = this }
    override fun onListenerDisconnected() { connected = null }

    /** One waiting notification. `reply` answers it without opening its app, when it takes an answer. */
    class Notice(val app: String, val from: String, val text: String, val at: Long, val reply: ((String) -> Unit)?)

    private fun read(n: StatusBarNotification): Notice? {
        val note = n.notification
        val skip = Notification.FLAG_GROUP_SUMMARY or Notification.FLAG_FOREGROUND_SERVICE or Notification.FLAG_ONGOING_EVENT
        if (n.packageName == packageName || note.flags and skip != 0) return null
        val x = note.extras
        val chat = NotificationCompat.MessagingStyle.extractMessagingStyleFromNotification(note)
        val text = chat?.messages?.takeLast(LINES)?.joinToString("\n") { m ->
            val by = m.person?.name
            if (chat.isGroupConversation && by != null) "$by: ${m.text}" else m.text.toString()
        } ?: (x.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: x.getCharSequence(Notification.EXTRA_TEXT))?.toString()
        val from = (chat?.conversationTitle ?: x.getCharSequence(Notification.EXTRA_TITLE))?.toString().orEmpty()
        if (text.isNullOrBlank() && from.isBlank()) return null
        val app = try {
            packageManager.getApplicationLabel(packageManager.getApplicationInfo(n.packageName, 0)).toString()
        } catch (_: Exception) { n.packageName }
        return Notice(app, from.ifBlank { app }, text.orEmpty().take(MOST_CHARS), n.postTime, replyTo(note))
    }

    private fun replyTo(note: Notification): ((String) -> Unit)? {
        val actions = note.actions.orEmpty().toList() + Notification.WearableExtender(note).actions
        val action = actions.firstOrNull { a -> a.remoteInputs?.any { it.allowFreeFormInput } == true } ?: return null
        return { text ->
            val answer = Intent().addFlags(Intent.FLAG_RECEIVER_FOREGROUND)
            val filled = Bundle().apply { action.remoteInputs.filter { it.allowFreeFormInput }.forEach { putCharSequence(it.resultKey, text) } }
            RemoteInput.addResultsToIntent(action.remoteInputs, answer, filled)
            action.actionIntent.send(this, 0, answer)
        }
    }

    companion object {
        private const val LINES = 5
        private const val MOST_CHARS = 700
        @Volatile private var connected: Notices? = null

        fun on(context: Context): Boolean = context.getSystemService(NotificationManager::class.java)
            .isNotificationListenerAccessGranted(ComponentName(context, Notices::class.java))

        /** What's waiting, newest first, or null while Android hasn't connected this app to them yet. */
        fun waiting(context: Context): List<Notice>? {
            val here = connected
            if (here == null) {
                requestRebind(ComponentName(context, Notices::class.java))
                return null
            }
            return here.activeNotifications.orEmpty().sortedByDescending { it.postTime }.mapNotNull { here.read(it) }
        }

        fun openSetting(from: Activity) {
            val name = ComponentName(from, Notices::class.java).flattenToString()
            val here = Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                .putExtra(AndroidSettings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, name)
            val all = Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
            try { from.startActivity(if (Build.VERSION.SDK_INT >= 30) here else all) } catch (_: Exception) { from.startActivity(all) }
        }
    }
}
