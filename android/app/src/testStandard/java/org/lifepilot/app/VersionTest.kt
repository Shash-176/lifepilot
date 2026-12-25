package org.lifepilot.app

import android.app.Application
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/** The version you install with a tap. */
@RunWith(RobolectricTestRunner::class)
class VersionTest {
    private val app: Application = RuntimeEnvironment.getApplication()

    @Test fun hasNothingThatGoogleBlocksInADownload() = assertEquals(emptyList<String>(), blocked(app))

    @Test fun saysWhatItCantDoAndWhatHelps() {
        val answer = PhoneActions(app) { }.act("read_notifications", JSONObject())
        assertFalse(answer.ok)
        assertTrue(answer.message, "Share" in answer.message && "full version" in answer.message)
    }
}
