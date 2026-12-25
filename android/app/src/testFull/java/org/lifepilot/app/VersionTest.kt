package org.lifepilot.app

import android.app.Application
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** The version that is installed from a computer. */
@RunWith(RobolectricTestRunner::class)
class VersionTest {
    private val app: Application = RuntimeEnvironment.getApplication()

    @Test fun readsTextsAndNotificationsAndNothingMore() = assertEquals(
        listOf("android.permission.BIND_NOTIFICATION_LISTENER_SERVICE", "android.permission.READ_SMS", "android.permission.RECEIVE_SMS"), blocked(app))

    @Test fun notificationsNeedYourPermissionFirst() {
        val shown = mutableListOf<Card>()
        val phone = PhoneActions(app) { shown += it }
        for (a in listOf("read_notifications", "answer_notification")) assertFalse(phone.act(a, JSONObject(mapOf("who" to "Riya", "text" to "Yes"))).ok)
        assertEquals("Open the setting", (shown.first() as Card.Tap).label)
    }
}
