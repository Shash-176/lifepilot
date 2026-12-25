package org.lifepilot.app

import android.app.Application
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.test.core.app.ActivityScenario
import org.junit.After
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/** What stands around the ring before you say anything. */
@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w393dp-h852dp-xhdpi")
class FirstScreenTest {
    @get:Rule val rule = createEmptyComposeRule()

    private val app: Application = RuntimeEnvironment.getApplication()
    private val laptop = Laptop(app)
    private var screen: ActivityScenario<MainActivity>? = null

    @After fun over() { screen?.close(); laptop.close() }

    private fun waitFor(words: String, gone: Boolean = false) = until(words) {
        rule.mainClock.advanceTimeByFrame()
        rule.onAllNodesWithText(words, substring = true).fetchSemanticsNodes().isEmpty() == gone
    }

    private fun home(due: String) { laptop.on("GET /v1/home") { """{"name":"Asha","glance":[{"text":"$due","page":""}],"say":[],"voice":true}""" } }

    @Test fun itKeepsUpWithTheLaptopWhileYouLookAtIt() {
        laptop.on("GET /v1/home", code = 502) { "" }
        rule.mainClock.autoAdvance = false                                    // the ring never stops moving
        screen = ActivityScenario.launch(MainActivity.show(app))
        waitFor("LifePilot isn't running on the laptop right now")
        home("The essay is due at 6")
        pass(5_000)
        waitFor("Asha"); waitFor("The essay is due at 6"); waitFor("isn't running", gone = true)
        home("The essay is due in ten minutes")
        pass(60_000)
        waitFor("in ten minutes")
    }
}
