package org.lifepilot.app

import android.Manifest
import android.app.Application
import android.content.Intent
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.shadows.ShadowChoreographer
import java.time.Duration

/** The screen of a call: from the ring, or straight from "Answer" on the notification, until the talk is over. */
@RunWith(RobolectricTestRunner::class)
class CallScreenTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val call = IncomingCall("c-screen", "Leave for the airport")

    @Before fun ready() { shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO) }

    @After fun over() {
        screens.forEach { it.pause().stop().destroy() }                       // or the app would still count as being in front
        Rings.taken(app)
        Line.change { TalkView() }
    }

    private val screens = mutableListOf<ActivityController<CallActivity>>()
    private fun screen(action: String) =
        Robolectric.buildActivity(CallActivity::class.java, CallActivity.intent(app, call, action)).also { screens += it }

    /** The ring never stops moving, so it gets a picture every 15 ms of the test's own time instead of as many as fit. */
    private fun settle() {
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(15))
        ShadowChoreographer.setPaused(true)
        shadowOf(app.mainLooper).idleFor(Duration.ofMillis(150))
        ShadowChoreographer.setPaused(false)
    }

    private fun service(): Intent? = shadowOf(app).nextStartedService

    @Test fun answeringOnTheNotificationKeepsItsScreenUntilTheTalkIsOver() {
        val c = screen(CallActivity.ANSWER).setup()
        settle()
        assertEquals("org.lifepilot.app.TalkService", service()?.component?.className)
        assertFalse("the line isn't open yet, and it waits for it", c.get().isFinishing)
        Line.change { TalkView(phase = Phase.Connecting, open = true, call = call) }
        settle()
        c.recreate()                                                          // the phone is turned
        settle()
        assertNull("not answered twice", service())
        assertFalse(c.get().isFinishing)
        Line.change { TalkView(rate = call.id) }
        settle()
        assertFalse("was it worth the call?", c.get().isFinishing)
        Line.change { it.copy(rate = null) }
        settle()
        assertTrue(c.get().isFinishing)
    }

    @Test fun aCallThatCouldntOpenSaysWhy() {
        val c = screen(CallActivity.ANSWER).setup()
        Line.change { TalkView(phase = Phase.Connecting, open = true, call = call) }
        settle()
        Line.change { TalkView(trouble = "Can't reach LifePilot on your laptop.") }
        settle()
        assertFalse(c.get().isFinishing)
    }

    @Test fun theRingingScreenGoesWhenItStopsRinging() {
        Rings.ring(app, call)
        val c = screen(CallActivity.SHOW).setup()
        settle()
        c.recreate()
        settle()
        assertFalse(c.get().isFinishing)
        Rings.gone(app)                                                       // picked up on the laptop
        settle()
        assertTrue(c.get().isFinishing)
    }
}
