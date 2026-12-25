package org.lifepilot.app

import android.Manifest
import android.app.Activity
import android.app.Application
import android.app.ForegroundServiceStartNotAllowedException
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationManager
import android.media.AudioManager
import android.os.SystemClock
import android.telecom.TelecomManager
import kotlinx.coroutines.CompletableDeferred
import org.json.JSONObject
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
import org.robolectric.android.controller.ServiceController
import org.webrtc.PeerConnection.PeerConnectionState

/** A talk from the first tap to the last word, with a stand-in for the voice line and for the laptop. */
@RunWith(RobolectricTestRunner::class)
class TalkServiceTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val laptop = Laptop(app)
    private val screen = Activity()
    private lateinit var service: ServiceController<TalkService>
    private val wires = mutableListOf<Fake>()

    private inner class Fake(val state: (PeerConnectionState) -> Unit, val message: (JSONObject) -> Unit) : Wire {
        val sent = mutableListOf<JSONObject>()
        val answered = CompletableDeferred<Pair<String, String>>()
        var quiet = false
        var closed = false
        override suspend fun connect(muted: Boolean, sendOffer: suspend (String) -> Pair<String, String>) {
            quiet = muted
            answered.complete(sendOffer("my offer"))
        }
        override fun send(message: JSONObject) { sent += message }
        override fun setMuted(muted: Boolean) { quiet = muted }
        override fun close() { closed = true }
        fun says(vararg m: Pair<String, Any>) = message(JSONObject(m.toMap()))
    }

    private inner class Ears(val called: () -> Unit) : WakeWord(app, called) {
        var listening = false
        override fun start() { listening = true }
        override fun stop() { listening = false }
    }

    private val ears = mutableListOf<Ears>()
    private val wire get() = wires.last()
    private val view get() = Line.view.value

    @Before fun ready() {
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        TalkService.dial = { _, _, _, _, state, message -> Fake(state, message).also { wires += it } }
        TalkService.listen = { _, called -> Ears(called).also { ears += it } }
        laptop.on("POST /v1/talk") { """{"call_id":"t1","sdp":"its answer","type":"answer"}""" }
        Settings(app).reach = false                // staying in touch between talks has tests of its own, below
        InFront.onActivityStarted(screen)
        service = Robolectric.buildService(TalkService::class.java).create()
    }

    @After fun over() {
        service.destroy()
        InFront.onActivityStopped(screen)
        Line.change { TalkView() }
        laptop.close()
    }

    /** Robolectric only records that a service was started, so hand the service what it was started with. */
    private fun deliver() {
        while (true) service.get().onStartCommand(shadowOf(app).nextStartedService ?: return, 0, 1)
    }

    private fun talk(say: String? = null) {
        TalkService.talk(app, say); deliver()
        until("the laptop's answer") { wire.answered.isCompleted }
        wire.state(PeerConnectionState.CONNECTED)
        wire.says("type" to "state", "state" to "listening")
        until("listening") { view.phase == Phase.Listening }
    }

    @Test fun aTalkOpensAndCloses() {
        TalkService.talk(app); deliver()
        assertEquals(Phase.Connecting to true, view.phase to view.open)
        talk()
        assertEquals("one line, however often it's tapped", 1, wires.size)
        val asked = laptop.asked.single()
        assertEquals("POST /v1/talk", asked.method + " " + asked.path)
        assertEquals("my offer", asked.body.getString("sdp"))
        assertTrue("open_app" in asked.body.getJSONArray("can").toString())
        assertEquals("its answer" to "answer", wire.answered.getCompleted())
        assertEquals(AudioManager.MODE_IN_COMMUNICATION, app.getSystemService(AudioManager::class.java).mode)
        assertEquals(Notification.CATEGORY_CALL, shadowOf(service.get()).lastForegroundNotification.category)

        TalkService.end()
        assertTrue(wire.closed)
        assertEquals(Phase.Idle to false, view.phase to view.open)
        assertEquals("", view.trouble)
        assertEquals(AudioManager.MODE_NORMAL, app.getSystemService(AudioManager::class.java).mode)
        assertTrue("nothing keeps running", shadowOf(service.get()).isStoppedBySelf)
    }

    @Test fun whatIsSaidIsShown() {
        talk("What's next?")
        assertEquals("What's next?", wire.sent.single().getString("text"))
        wire.says("type" to "caption", "who" to "me", "text" to "The lab report, by five.")
        until("the caption") { view.me == "The lab report, by five." }
        assertTrue(TalkService.say("Move it to six"))
        assertEquals("Move it to six", wire.sent.last().getString("text"))
        TalkService.end()
        assertEquals("the last answer stays on the screen", "The lab report, by five.", view.me)
        assertFalse("nothing is open to type into", TalkService.say("hello?"))
    }

    @Test fun muting() {
        talk()
        TalkService.toggleMute()
        assertTrue(wire.quiet && view.muted)
        assertEquals("Muted", view.label)
        TalkService.toggleMute()
        assertFalse(wire.quiet || view.muted)
    }

    @Test fun aQuestionIsAnsweredWithATap() {
        talk()
        wire.says("type" to "card", "kind" to "confirm", "id" to "a1", "text" to "Send it to Riya? Say yes to confirm.")
        until("the question") { view.cards.any { it is Card.Ask } }
        val ask = view.cards.single() as Card.Ask
        assertEquals("Send it to Riya?", ask.question)
        Line.answer(app, ask, yes = true)
        assertTrue(view.cards.isEmpty())
        assertEquals("""{"id":"a1","type":"answer","yes":true}""", JSONObject(wire.sent.single().toString()).let { a ->
            JSONObject().put("id", a.getString("id")).put("type", a.getString("type")).put("yes", a.getBoolean("yes")).toString() })
    }

    @Test fun aStepOnThePhoneIsDoneAndReported() {
        talk()
        wire.says("type" to "do", "id" to "s1", "action" to "open_link", "args" to JSONObject().put("url", "https://example.com"))
        until("the report") { wire.sent.isNotEmpty() }
        val did = wire.sent.single()
        assertEquals("did" to "s1", did.getString("type") to did.getString("id"))
        assertTrue(did.getBoolean("ok"))
        assertEquals("https://example.com", generateSequence { shadowOf(app).nextStartedActivity }.first().dataString)
        assertTrue("the talk goes on", view.open)
    }

    @Test fun aPhoneCallStartsAfterTheGoodbyeWithTimeToStopIt() {
        shadowOf(app).grantPermissions(Manifest.permission.CALL_PHONE)
        fun call() {
            talk()
            wire.says("type" to "do", "id" to "s1", "action" to "phone_call", "args" to JSONObject().put("who", "98765 43210"))
            until("the report") { wire.sent.isNotEmpty() }
            assertTrue("it hasn't said so yet, so the talk is still open", view.open)
            wire.says("type" to "state", "state" to "speaking")
            wire.says("type" to "state", "state" to "listening")
            pass(200); assertTrue("a pause between sentences isn't the end", view.open)
            pass(1_000); assertFalse(view.open)
            until("the countdown") { view.cards.any { it is Card.Tap } }
        }
        call()
        Follow.cancel()
        until("word that it stopped") { view.cards.any { it is Card.Note } }
        pass(5_000)
        assertTrue(dialled().isEmpty())

        call()
        pass(4_000)
        until("the call") { dialled() == listOf("tel:9876543210") }
    }

    private fun dialled() = shadowOf(app.getSystemService(TelecomManager::class.java)).allOutgoingCalls.map { it.address.toString() }

    @Test fun aLineThatComesBackGoesOn() {
        talk()
        wire.state(PeerConnectionState.DISCONNECTED); pass(3_000)
        assertEquals("Getting the line back", view.label)
        wire.state(PeerConnectionState.CONNECTED); pass(10_000)
        assertEquals("Listening" to 1, view.label to wires.size)
    }

    /** Out of the Wi-Fi's reach, or the laptop restarted: the talk goes on by itself, without a tap. */
    @Test fun aLineThatDroppedIsDialledAgain() {
        talk("What should I cook?")
        wire.says("type" to "caption", "who" to "me", "text" to "How about dal?")
        wire.says("type" to "card", "kind" to "confirm", "id" to "a1", "text" to "Add lentils? Say yes to confirm.")
        until("the question") { view.cards.isNotEmpty() }
        laptop.on("POST /v1/talk") { """{"call_id":"t2","sdp":"its answer","type":"answer"}""" }
        wire.state(PeerConnectionState.DISCONNECTED); pass(5_100)
        until("a second line") { wires.size == 2 && wire.answered.isCompleted }
        assertTrue(wires[0].closed)
        assertEquals("t1", laptop.asked.last().body.getString("again"))
        assertEquals("Getting the line back", view.label)
        assertEquals("what was said stays, and the open question goes", "How about dal?" to 0, view.me to view.cards.size)
        wires[0].state(PeerConnectionState.CLOSED); pass(100)
        assertTrue("the old line has no say any more", view.open)
        wire.state(PeerConnectionState.CONNECTED)
        wire.says("type" to "state", "state" to "listening")
        until("listening again") { view.label == "Listening" }

        laptop.on("POST /v1/talk") { """{"call_id":"t3","sdp":"its answer","type":"answer"}""" }
        wire.state(PeerConnectionState.FAILED); pass(100)
        until("a third line") { wires.size == 3 && wire.answered.isCompleted }
        assertEquals("t2", laptop.asked.last().body.getString("again"))
        TalkService.end()
        assertEquals("", view.trouble)
    }

    private fun lose() { wire.state(PeerConnectionState.FAILED); pass(100) }

    @Test fun aLaptopThatStaysAwayIsGivenUp() {
        talk()
        laptop.on("POST /v1/talk", code = 502) { "" }              // Tailscale answers, and LifePilot isn't there
        val from = SystemClock.elapsedRealtime()
        lose()
        until("the end") { pass(100); !view.open }
        val tried = SystemClock.elapsedRealtime() - from
        assertTrue("for half a minute, and not $tried ms", tried in 30_000..36_000)
        assertTrue("${wires.size} lines", wires.size in 8..14 && wires.all { it.closed })
        assertEquals("The line dropped. Tap to pick it up again.", view.trouble)
        laptop.on("POST /v1/talk") { """{"call_id":"t2","sdp":"its answer","type":"answer"}""" }
        talk()
        assertEquals("trouble is forgotten once it works again", "", view.trouble)
        assertFalse("and it's a talk of its own", laptop.asked.last().body.has("again"))
    }

    @Test fun whatYouTypeWhileTheresNoLineIsSentAfterwards() {
        talk()
        laptop.on("POST /v1/talk", code = 502) { "" }
        lose()
        until("no line") { wires.size > 1 && wire.closed }
        assertTrue(TalkService.say("And milk."))
        laptop.on("POST /v1/talk") { """{"call_id":"t2","sdp":"its answer","type":"answer"}""" }
        until("the line") { pass(500); wire.answered.isCompleted && !wire.closed }
        assertTrue(wires.any { w -> w.sent.any { it.getString("text") == "And milk." } })
    }

    @Test fun aTalkThatWentOnElsewhereJustEnds() {
        talk()
        laptop.on("POST /v1/talk", code = 409) { """{"detail":"The talk went on somewhere else."}""" }
        lose()
        until("the end") { !view.open }
        assertEquals("", view.trouble)
    }

    @Test fun afterAGoodbyeNobodyDialsAgain() {
        talk()
        wire.says("type" to "bye", "why" to "moved", "text" to "")
        lose()
        until("the end") { !view.open }
        assertEquals(1 to "", wires.size to view.trouble)
    }

    /** The laptop restarts LifePilot, say for an update, and closes its lines properly first. */
    @Test fun aLineTheLaptopClosedWithoutAGoodbyeIsDialledAgain() {
        talk()
        fun leaves() = wire.says("type" to "signalling", "message" to JSONObject().put("type", "peerLeft"))
        repeat(5) { n ->
            leaves()
            until("line ${n + 2}") { wires.size == n + 2 && wire.answered.isCompleted }
            wire.says("type" to "state", "state" to "listening")
            until("listening again") { view.label == "Listening" }
        }
        leaves()
        until("the end, because this leads nowhere") { !view.open }
        assertEquals("The line dropped. Tap to pick it up again.", view.trouble)
    }

    @Test fun lifePilotHangsUp() {
        talk()
        wire.says("type" to "bye", "why" to "done", "text" to "")
        wire.says("type" to "signalling", "message" to JSONObject().put("type", "peerLeft"))
        until("the end") { !view.open }
        assertEquals("", view.trouble)
    }

    @Test fun whatTheLaptopSaysIsWrongIsShown() {
        laptop.on("POST /v1/talk", code = 503) { """{"detail":"Voice needs a Gemini key on the laptop."}""" }
        TalkService.talk(app); deliver()
        until("the reason") { view.trouble.isNotEmpty() }
        assertEquals("Voice needs a Gemini key on the laptop.", view.trouble)
        assertFalse(view.open)
        assertTrue(wire.closed)
    }

    @Test fun answeringLifePilotsCall() {
        laptop.on("POST /v1/calls/c7/webrtc") { """{"sdp":"its answer","type":"answer"}""" }
        TalkService.answer(app, IncomingCall("c7", "Gym time")); deliver()
        until("the laptop's answer") { wire.answered.isCompleted }
        assertEquals("/v1/calls/c7/webrtc", laptop.asked.single().path)
        assertEquals("c7", view.call?.id)
        wire.says("type" to "state", "state" to "speaking")
        until("its voice") { view.phase == Phase.Speaking }
        TalkService.end()
        assertEquals("you can say whether it was worth it", "c7", view.rate)
        assertNull(view.call)
    }

    private fun callByName() {
        val before = wires.size
        ears.last().called()
        until("a talk") { wires.size > before && wire.answered.isCompleted }
        wire.says("type" to "state", "state" to "listening")
        until("listening") { view.phase == Phase.Listening }
    }

    @Test fun itsNameStartsATalk() {
        Settings(app).wakeWord = true
        TalkService.refresh(app); deliver()
        assertTrue(ears.single().listening)
        callByName()
        assertFalse("the microphone is yours now", ears.single().listening)
        wire.says("type" to "caption", "who" to "you", "text" to "What's next?")
        until("your words") { view.you == "What's next?" }
        pass(20_000)
        assertTrue(view.open)
        TalkService.end()
        assertTrue("it listens for its name again", ears.size == 2 && ears.last().listening)

        callByName()
        pass(10_000)
        assertFalse("nobody said anything, so it was only mentioned", view.open)

        Settings(app).wakeWord = false
        TalkService.refresh(app); deliver()
        assertFalse(ears.last().listening)
        assertTrue(shadowOf(service.get()).isStoppedBySelf)
    }

    @Test fun aLockedPhoneAsksToBeUnlockedFirst() {
        Settings(app).wakeWord = true
        shadowOf(app.getSystemService(KeyguardManager::class.java)).setKeyguardLocked(true)
        TalkService.refresh(app); deliver()
        ears.last().called(); pass(100)
        assertTrue(wires.isEmpty())
        assertTrue("it keeps listening", ears.single().listening)
        val asked = app.getSystemService(NotificationManager::class.java).activeNotifications.map { shadowOf(it.notification).contentTitle.toString() }
        assertTrue(asked.toString(), "Unlock to talk" in asked)

        Settings(app).talkWhenLocked = true
        callByName()
        assertTrue(view.open)
    }

    private fun notes() = app.getSystemService(NotificationManager::class.java).activeNotifications
        .map { shadowOf(it.notification).contentTitle.toString() }

    @Test fun itStaysInTouchBetweenTalks() {
        laptop.on("GET /v1/reach") { """{"now":"2026-12-25T10:00:00Z","after":1,"stamp":"a","notices":[],"calls":[]}""" }
        Settings(app).reach = true
        TalkService.refresh(app); deliver()
        assertEquals("LifePilot can reach you", shadowOf(shadowOf(service.get()).lastForegroundNotification).contentTitle.toString())
        until("its question") { laptop.asked.any { it.path.startsWith("/v1/reach") } }
        laptop.asked.removeIf { it.path.startsWith("/v1/reach") }
        TalkService.talk(app); deliver()
        TalkService.end()
        assertFalse("it's still there", shadowOf(service.get()).isStoppedBySelf)
        assertEquals("LifePilot can reach you", shadowOf(shadowOf(service.get()).lastForegroundNotification).contentTitle.toString())

        Settings(app).reach = false
        TalkService.refresh(app); deliver()
        assertTrue("and goes when you don't want that", shadowOf(service.get()).isStoppedBySelf)
    }

    @Test fun afterARestartItSaysThatItCantHearItsName() {
        laptop.on("GET /v1/reach") { """{"now":"2026-12-25T10:00:00Z","after":1,"stamp":"a","notices":[],"calls":[]}""" }
        Settings(app).run { reach = true; wakeWord = true }
        InFront.onActivityStopped(screen)          // the phone restarted, and nobody has opened the app
        TalkService.refresh(app); deliver()
        assertTrue("Android would only give it silence", ears.isEmpty())
        assertTrue(notes().toString(), "“Hey Jarvis” is off since the restart" in notes() && "LifePilot can reach you" in notes())

        InFront.onActivityStarted(screen)
        TalkService.refresh(app); deliver()
        assertTrue(ears.single().listening)
        assertEquals(listOf("Say “Hey Jarvis”"), notes())
    }

    /** Android 15 refuses the microphone to a service that began with the phone, even long after. */
    private fun began() = shadowOf(service.get()).setThrowInStartForeground(
        ForegroundServiceStartNotAllowedException("FGS type microphone not allowed to start from BOOT_COMPLETED!"))

    /** What Android does when a service stops itself and asks for a new one. */
    private fun anotherService() {
        assertTrue("it made way", shadowOf(service.get()).isStoppedBySelf)
        val intent = shadowOf(app).nextStartedService
        service.destroy()
        service = Robolectric.buildService(TalkService::class.java).create()
        service.get().onStartCommand(intent, 0, 2)
    }

    @Test fun aServiceThatBeganWithThePhoneMakesWayForOneThatMayListen() {
        began()
        TalkService.talk(app, "What's next?"); service.get().onStartCommand(shadowOf(app).nextStartedService, 0, 1)
        assertEquals(Phase.Connecting to true, view.phase to view.open)
        anotherService()
        until("the laptop's answer") { wire.answered.isCompleted }
        assertEquals("What's next?", wire.sent.single().getString("text"))
        assertEquals("", view.trouble)
        assertEquals("one line", 1, wires.size)
    }

    @Test fun soDoCallsAndItsName() {
        laptop.on("POST /v1/calls/c7/webrtc") { """{"sdp":"its answer","type":"answer"}""" }
        began()
        TalkService.answer(app, IncomingCall("c7", "Gym time")); service.get().onStartCommand(shadowOf(app).nextStartedService, 0, 1)
        anotherService()
        until("the laptop's answer") { wire.answered.isCompleted }
        assertEquals("/v1/calls/c7/webrtc", laptop.asked.single().path)
        assertEquals("Gym time", view.call?.reason)
        TalkService.end()

        Settings(app).wakeWord = true
        began()
        TalkService.refresh(app); service.get().onStartCommand(shadowOf(app).nextStartedService, 0, 3)
        assertTrue(ears.isEmpty())
        anotherService()
        assertTrue(ears.single().listening)
    }

    @Test fun ifTheNewOneIsRefusedTooItSaysSo() {
        began()
        TalkService.talk(app); service.get().onStartCommand(shadowOf(app).nextStartedService, 0, 1)
        val intent = shadowOf(app).nextStartedService
        service.destroy()
        service = Robolectric.buildService(TalkService::class.java).create()
        began()
        service.get().onStartCommand(intent, 0, 2)
        assertNull("it doesn't try for ever", shadowOf(app).nextStartedService)
        assertEquals("Android didn't let LifePilot use the microphone. Open LifePilot and tap the ring.", view.trouble)
        assertEquals(Phase.Idle to false, view.phase to view.open)
    }

    @Test fun anUnansweredTalkCanBeStopped() {
        laptop.on("POST /v1/talk") { Thread.sleep(300); """{"sdp":"its answer","type":"answer"}""" }
        TalkService.talk(app); deliver()
        until("the line") { wires.isNotEmpty() }
        TalkService.end()
        assertFalse(view.open)
        Thread.sleep(400); pass(1_000)
        assertFalse("the late answer changes nothing", view.open)
        assertEquals("", view.trouble)
        assertEquals(0, app.getSystemService(NotificationManager::class.java).activeNotifications.size)
    }
}
