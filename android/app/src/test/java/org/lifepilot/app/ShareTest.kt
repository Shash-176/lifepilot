package org.lifepilot.app

import android.app.Application
import android.content.ComponentName
import android.content.Intent
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf

/** Handing LifePilot a text from another app. */
@RunWith(RobolectricTestRunner::class)
class ShareTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private var laptop: Laptop? = null

    @After fun over() { laptop?.close() }

    private fun share(intent: Intent): Intent {
        val activity = Robolectric.buildActivity(ShareActivity::class.java, intent).create().get()
        assertTrue("it's never on the screen itself", activity.isFinishing)
        return shadowOf(app).nextStartedActivity
    }

    private fun sent(text: String, subject: String? = null) =
        Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text).putExtra(Intent.EXTRA_SUBJECT, subject)

    @Test fun itIsOfferedWhereTextIsSharedOrSelected() {
        for (action in listOf(Intent.ACTION_SEND, Intent.ACTION_PROCESS_TEXT)) {
            val offered = app.packageManager.queryIntentActivities(Intent(action).setType("text/plain"), 0).map { it.activityInfo.name }
            assertTrue(action, ShareActivity::class.java.name in offered)
        }
    }

    @Test fun theTextWaitsOnTheChatPage() {
        laptop = Laptop(app)
        for (intent in listOf(sent("Dinner at 8?"), Intent(Intent.ACTION_PROCESS_TEXT).putExtra(Intent.EXTRA_PROCESS_TEXT, "Dinner at 8?" as CharSequence))) {
            val next = share(intent)
            assertEquals(ComponentName(app, PagesActivity::class.java), next.component)
            assertEquals("/chat", next.getStringExtra("page"))
            assertEquals("Dinner at 8?", next.getStringExtra("shared"))
        }
    }

    @Test fun beforeItKnowsYourLaptopTheAppJustOpens() {
        assertEquals(ComponentName(app, MainActivity::class.java), share(sent("Dinner at 8?")).component)
    }

    @Test fun aPageComesWithItsTitleOnce() {
        assertEquals("Best thalis in Pune\nhttps://example.com/a", Logic.shared("Best thalis in Pune", " https://example.com/a "))
        assertEquals("Best thalis: https://example.com/a", Logic.shared("Best thalis", "Best thalis: https://example.com/a"))
        assertEquals("Hello", Logic.shared(null, "Hello"))
        assertEquals("", Logic.shared("", null))
        assertEquals(10_000, Logic.shared(null, "x".repeat(50_000)).length)
    }
}
