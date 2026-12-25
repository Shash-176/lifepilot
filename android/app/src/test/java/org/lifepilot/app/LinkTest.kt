package org.lifepilot.app

import android.app.Application
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextReplacement
import androidx.test.core.app.ActivityScenario
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.net.InetAddress

/** “Open in the app” on a web page. Anyone can make such a link, and any app can send one. */
@RunWith(RobolectricTestRunner::class)
@Config(qualifiers = "w393dp-h852dp-xhdpi")
class LinkTest {
    @get:Rule val rule = createEmptyComposeRule()

    private val app: Application = RuntimeEnvironment.getApplication()
    private val stranger = Laptop(app)
    private val strangers = Settings(app).serverUrl
    private val laptop = Laptop(app)
    private val mine = Settings(app).serverUrl
    private var screen: ActivityScenario<MainActivity>? = null

    @After fun over() {
        screen?.close()
        Api.knownTo = Logic::onTailscale
        laptop.close(); stranger.close()
    }

    private fun open(link: String) {
        rule.mainClock.autoAdvance = false                                    // the ring never stops moving
        screen = ActivityScenario.launch(MainActivity.show(app).setAction(Intent.ACTION_VIEW).setData(Uri.parse(link)))
        rule.mainClock.advanceTimeBy(500)
    }

    private fun shows(words: String) = rule.onAllNodesWithText(words, substring = true).fetchSemanticsNodes().isNotEmpty()
    private fun waitFor(words: String, gone: Boolean = false) = until(words) { rule.mainClock.advanceTimeByFrame(); shows(words) != gone }
    private fun linkTo(server: String) = "lifepilot://open?server=" + Uri.encode(server)

    @Test fun aLinkToTheLaptopItKnowsJustOpensTheApp() {
        open(linkTo("$mine/"))
        assertFalse(shows("Connect to your laptop"))
    }

    @Test fun aLinkToAnotherServerSaysWhatThatMeansAndGivesItNothing() {
        open(linkTo(strangers))
        assertTrue(shows("A link wants to connect this phone to another LifePilot"))
        rule.onNodeWithText("Connect").performClick()
        waitFor("needs your token")
        assertEquals("a stranger's server isn't even asked whether it knows this phone", 0, stranger.asked.size)
        assertEquals(mine, Settings(app).serverUrl)

        rule.onNodeWithText(strangers).performTextReplacement("https://laptop.tail1234.ts.net")
        waitFor("A link wants", gone = true)                                  // that address is yours, not the link's
        rule.onNodeWithText("Cancel").performClick()
        waitFor("Connect to your laptop", gone = true)
        assertEquals("secret", Settings(app).token)
    }

    @Test fun theFirstTimeItSaysWhereTheAddressComesFrom() {
        Settings(app).connectTo("", "")
        open(linkTo(mine))
        assertTrue(shows("This address comes from a link"))
        Api.knownTo = { it.isLoopbackAddress }                                // as if this were on Tailscale
        laptop.on("POST /v1/pair") { """{"token":"new"}""" }
        rule.onNodeWithText("Connect").performClick()
        until("connected") { rule.mainClock.advanceTimeByFrame(); Settings(app).configured }
        assertEquals(mine to "new", Settings(app).run { serverUrl to token })
    }

    @Test fun turningThePhoneKeepsTheQuestion() {
        open(linkTo(strangers))
        screen!!.recreate()
        rule.mainClock.advanceTimeBy(500)
        assertTrue(shows("A link wants to connect") && shows(strangers))
    }

    @Test fun aBrokenLinkDoesNoHarm() {
        for (link in listOf("lifepilot:nonsense", "lifepilot://open", "lifepilot://open?server=javascript:alert(1)")) {
            open(link)
            assertTrue(link, shows("Connect to your laptop"))
            assertEquals(mine, Settings(app).serverUrl)
            screen!!.close()
        }
    }

    @Test fun onlyTailscaleKnowsThisPhone() {
        for (yes in listOf("100.64.0.1", "100.127.255.254", "fd7a:115c:a1e0::53")) assertTrue(yes, Logic.onTailscale(InetAddress.getByName(yes)))
        for (no in listOf("100.63.0.1", "100.128.0.1", "10.0.0.1", "127.0.0.1", "203.0.113.5", "fd7a:115c:a1e1::1", "2001:db8::1"))
            assertFalse(no, Logic.onTailscale(InetAddress.getByName(no)))
        assertNull(Api.pair(strangers))
        assertEquals(0, stranger.asked.size)
    }
}
