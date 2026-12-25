package org.lifepilot.app

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.ComponentName
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.os.Process
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationCompat
import androidx.core.app.Person
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ServiceController

/** Reading and answering notifications, once you allowed it. */
@RunWith(RobolectricTestRunner::class)
class NoticesTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val phone = PhoneActions(app) { }
    private lateinit var listener: ServiceController<Notices>

    @Before fun allowed() {
        shadowOf(app.getSystemService(NotificationManager::class.java))
            .setNotificationListenerAccessGranted(ComponentName(app, Notices::class.java), true)
        listener = Robolectric.buildService(Notices::class.java).create()
        listener.get().onListenerConnected()
    }

    @After fun off() { listener.get().onListenerDisconnected(); listener.destroy() }

    private fun act(action: String, vararg args: Pair<String, Any>) = phone.act(action, JSONObject(args.toMap()))

    private fun posted(pkg: String, label: String, note: Notification, at: Long) {
        shadowOf(app.packageManager).installPackage(PackageInfo().apply {
            packageName = pkg; applicationInfo = ApplicationInfo().apply { packageName = pkg; name = label; nonLocalizedLabel = label }
        })
        note.`when` = at
        @Suppress("DEPRECATION")
        shadowOf(listener.get()).addActiveNotification(StatusBarNotification(pkg, pkg, at.toInt(), null, 1, 1, 0, note, Process.myUserHandle(), at))
    }

    private fun builder() = NotificationCompat.Builder(app, "x").setSmallIcon(R.drawable.ic_ring)

    private fun answer(name: String) = NotificationCompat.Action.Builder(0, "Reply", PendingIntent.getBroadcast(app, name.hashCode(),
        Intent("answer.$name"), PendingIntent.FLAG_MUTABLE)).addRemoteInput(androidx.core.app.RemoteInput.Builder("words").build()).build()

    private fun chats() {
        val riya = Person.Builder().setName("Riya Sharma").build()
        val style = NotificationCompat.MessagingStyle(Person.Builder().setName("You").build())
            .addMessage("Are you coming?", 1, riya).addMessage("Bring the charger", 2, riya)
        posted("com.whatsapp", "WhatsApp", builder().setStyle(style).addAction(answer("riya")).build(), 3_000)
        posted("com.bank", "Bank", builder().setContentTitle("Login").setContentText("Your OTP is 482913. Do not share it.").build(), 2_000)
        posted("com.shop", "Shop", builder().setContentTitle("Sale").setContentText("Half price today").build(), 1_000)
        posted("com.player", "Player", builder().setContentTitle("Song").setContentText("Artist").setOngoing(true).build(), 4_000)
    }

    @Test fun readsWhatIsWaitingWithoutCodes() {
        chats()
        val done = act("read_notifications")
        assertTrue(done.message, done.ok)
        val text = done.message
        assertTrue(text, "Riya Sharma" in text && "Bring the charger" in text && "Half price today" in text)
        assertFalse("a one-time code never leaves the phone", "482913" in text)
        assertFalse("what's playing isn't a message", "Artist" in text)
        assertTrue("newest first", text.indexOf("Riya") < text.indexOf("Sale"))
        assertFalse("Half price" in act("read_notifications", "app" to "whatsapp").message)
    }

    @Test fun answersTheRightPerson() {
        chats()
        val done = act("answer_notification", "who" to "Riya", "text" to "Yes, at 8")
        assertTrue(done.message, done.ok)
        val sent = shadowOf(app).broadcastIntents.last { it.action == "answer.riya" }
        assertEquals("Yes, at 8", RemoteInput.getResultsFromIntent(sent).getCharSequence("words").toString())
        assertFalse(act("answer_notification", "who" to "Zoya", "text" to "Hi").ok)
        assertFalse("a sale can't be answered", act("answer_notification", "who" to "Sale", "text" to "Hi").ok)
    }

    @Test fun nothingWaiting() = assertTrue(act("read_notifications").ok)
}
