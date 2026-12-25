package org.lifepilot.app

import android.graphics.Bitmap
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import kotlin.math.PI
import kotlin.math.sin

/** The screens as Android draws them. Each picture is left in app/build/screens to look at. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w393dp-h852dp-xhdpi")
class ScreensTest {
    @get:Rule val rule = createComposeRule()

    private fun draw(name: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false                 // the ring never stops moving
        rule.setContent { LifePilotTheme { content() } }
        rule.mainClock.advanceTimeBy(900)
        shoot(name)
    }

    private fun shoot(name: String) {
        val image = rule.onRoot().captureToImage().asAndroidBitmap()
        File("build/screens").mkdirs()
        File("build/screens/$name.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    /** A voice, near enough: a low note with overtones. */
    private fun Voice.speak() = add(ByteArray(4096).also { pcm ->
        for (i in 0 until 2048) {
            val t = i / 48_000.0
            val v = (1..12).sumOf { n -> sin(2 * PI * 160 * n * t) * 0.09 / (1 + (n - 4) * (n - 4) * 0.2) }
            val s = (v * Short.MAX_VALUE).toInt()
            pcm[2 * i] = s.toByte(); pcm[2 * i + 1] = (s shr 8).toByte()
        }
    }, 48_000, 1)

    private val nobody = object : TalkActs {}
    private val notes = listOf("“Send the lab report” is due at 5:00 pm, and 2 more today" to "")
    private val say = listOf("What should I do next?", "What's on my calendar today?", "How much have I spent this month?", "What can you do?")
    private val hello = "Good morning, Asha"
    private val talk = TalkView(phase = Phase.Speaking, open = true, you = "What's on today, and tell Riya I'll be late",
        me = "Two things: the lab report by five, and dinner with Riya at eight. I've written to her that you'll be late.")

    @Test fun home() {
        var asked = ""
        draw("home") { TalkScreen(TalkView(), object : TalkActs { override fun say(text: String) { asked = text } }, hello,
            notes + ("Set up this phone: 4 left" to "settings"), say) }
        rule.onNodeWithContentDescription("Start talking").assertIsDisplayed()
        rule.onNodeWithText("“What can you do?”").performClick()
        assertEquals("What can you do?", asked)
    }

    @Test @Config(qualifiers = "w320dp-h568dp-xhdpi") fun homeOnASmallPhone() {
        draw("home-small") { TalkScreen(TalkView(), nobody, hello, notes, say) }
        rule.onNodeWithContentDescription("Start talking").assertIsDisplayed()
        rule.onNodeWithText("Type instead").assertIsDisplayed()
    }

    @Test fun homeWithLargeText() {
        RuntimeEnvironment.setFontScale(1.6f)
        draw("home-large-text") { TalkScreen(TalkView(), nobody, hello, notes, say) }
        rule.onNodeWithContentDescription("Start talking").assertIsDisplayed()
        rule.onNodeWithText("Type instead").assertIsDisplayed()
    }

    @Test @Config(qualifiers = "w852dp-h393dp-land-xhdpi") fun homeSideways() {
        draw("home-sideways") { TalkScreen(TalkView(), nobody, hello, notes, say) }
        rule.onNodeWithContentDescription("Start talking").assertIsDisplayed()
    }

    @Test fun talking() {
        Line.theirs.speak()
        draw("talking") { TalkScreen(talk.show(Card.Done("Added “Buy milk”")).show(Card.Tap("WhatsApp to Riya", "Open") {}), nobody, hello, notes, say) }
        rule.onNodeWithContentDescription("End the talk").assertIsDisplayed()
        rule.onNodeWithText("Mute").assertIsDisplayed()
        Line.theirs.clear()
    }

    @Test fun askingFirst() {
        var answer: Boolean? = null
        val ask = Card.Ask("1", "Email Dr. Meera Iyer?", listOf("To" to "meera@example.edu", "Subject" to "Lab report",
            "Message" to "Good morning ma'am, I'm sending the lab report by five today. Asha"))
        draw("asking") { TalkScreen(talk.copy(phase = Phase.Listening, you = "Send it", me = "It says you're sending the lab report by five today. Shall I send it?").show(ask),
            object : TalkActs { override fun answer(ask: Card.Ask, yes: Boolean) { answer = yes } }, hello, notes, say) }
        rule.onNodeWithText("Yes").assertIsDisplayed().performClick()
        assertEquals(true, answer)
    }

    @Test fun working() = draw("working") {
        TalkScreen(talk.copy(phase = Phase.Working, what = "Searching the web", me = "").show(Card.Links("", listOf(Link("Weather in Chennai", "https://weather.example/chennai"),
            Link("Rain likely this evening", "https://news.example/rain")))), nobody, hello, notes, say)
    }

    @Test fun aLongAnswer() = draw("long-answer") {
        TalkScreen(talk.copy(me = (1..14).joinToString(" ") { "This is sentence number $it of a long answer that keeps going." })
            .show(Card.Words("Open tasks", "Lab report · due 5 pm\nBuy milk · quick\nCall the bank · before Friday")), nobody, hello, notes, say)
    }

    @Test fun writing() {
        var wrote = ""
        draw("writing") { TalkScreen(TalkView(), object : TalkActs { override fun write(text: String) { wrote = text } }, hello, notes, say) }
        rule.mainClock.autoAdvance = true                  // at rest the ring stands still
        rule.onNodeWithText("Type instead").performClick()
        rule.onNode(hasSetTextAction()).performTextInput("remind me to call home at 7")
        shoot("writing")
        rule.onNodeWithText("Send").performClick()
        assertEquals("remind me to call home at 7", wrote)
    }

    @Test fun trouble() {
        draw("trouble") { TalkScreen(TalkView(trouble = "LifePilot isn't reachable. Is the laptop on, and Tailscale?"), nobody, hello, emptyList(), say,
            fix = "Open Tailscale" to {}) }
        rule.onNodeWithText("Open Tailscale").assertIsDisplayed()
    }

    @Test fun calling() {
        draw("calling") { TalkScreen(TalkView(phase = Phase.Ringing, call = IncomingCall("c", "The lab report is due in an hour and you haven't started")),
            nobody, hello, emptyList(), emptyList(), bar = false) }
        rule.onNodeWithText("Not now").assertIsDisplayed()
        rule.onNodeWithContentDescription("Answer the call").assertIsDisplayed()
    }

    @Test fun afterACall() {
        draw("after-a-call") { TalkScreen(talk.copy(phase = Phase.Idle, open = false, rate = "c"), nobody, hello, emptyList(), emptyList(), bar = false) }
        rule.onNodeWithText("It was").assertIsDisplayed()
    }

    @Test fun connecting() {
        draw("connecting") { ConnectScreen("https://laptop.tail1234.ts.net", null) { _, _ -> } }
        rule.onNodeWithText("Connect").assertIsDisplayed()
    }

    @Test fun connectingFromALink() {
        draw("connecting-from-a-link") { ConnectScreen("https://laptop.tail5678.ts.net", {}, careful = "A link wants to connect this phone to another LifePilot. " +
            "Do that only if it's your own laptop: whoever runs it could talk with you, and use what LifePilot may do on this phone.") { _, _ -> } }
        rule.onNodeWithText("Cancel").assertIsDisplayed()
    }

    @Test fun unlocking() = draw("unlocking") { UnlockScreen() }

    @Test @Config(qualifiers = "w393dp-h1700dp-xhdpi") fun settings() {
        fun step(title: String, why: String, done: Boolean, button: String = "Allow") = SetUp.Step(title, why, done, button) {}
        val steps = SetUp.steps(RuntimeEnvironment.getApplication()).mapIndexed { i, s -> step(s.title, s.why, i < 3, s.button) }
        var name: Boolean? = null
        draw("settings") { SettingsScreen(SettingsView(steps, whenLocked = true, bank = true, bankNote = "Sent so far: 42.", server = "https://laptop.tail1234.ts.net"),
            object : SettingsActs { override fun wakeWord(on: Boolean) { name = on } }) }
        rule.onNodeWithText("Listen for “Hey Jarvis”").performClick()
        assertEquals(true, name)
    }

    @Test @Config(qualifiers = "w393dp-h1700dp-xhdpi") fun settingsOfTheStandardVersion() {
        draw("settings-standard") { SettingsScreen(SettingsView(full = false, server = "https://laptop.tail1234.ts.net"), object : SettingsActs { }) }
        rule.onNodeWithText("tap Share and choose LifePilot", substring = true).assertIsDisplayed()
        assertTrue(rule.onAllNodesWithText("Read bank payment texts").fetchSemanticsNodes().isEmpty())
    }

    @Test fun whatItsBuiltFrom() {
        val lines = licences(RuntimeEnvironment.getApplication())
        draw("licences") { LicencesScreen(lines) {} }
        rule.onNodeWithText("Under the Apache License 2.0").assertIsDisplayed()
        for (owed in listOf("Mark Borgerding", "Kevin Ahrendt", "The WebRTC project authors", "Open-Meteo.com", "END OF TERMS AND CONDITIONS"))
            assertTrue(owed, lines.any { owed in it })
    }
}
