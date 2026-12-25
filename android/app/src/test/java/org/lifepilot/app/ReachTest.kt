package org.lifepilot.app

import android.app.AlarmManager
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.RemoteInput
import android.content.Intent
import android.media.AudioAttributes
import android.net.Uri
import android.os.Bundle
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowAlarmManager
import org.robolectric.shadows.ShadowSystemClock
import java.time.Duration
import java.time.Instant

/** How LifePilot reaches you with the app closed: told by the laptop, or by the phone itself while the laptop sleeps. */
@RunWith(RobolectricTestRunner::class)
class ReachTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val laptop = Laptop(app)
    private val settings = Settings(app)
    private val nm = app.getSystemService(NotificationManager::class.java)
    private val am = shadowOf(app.getSystemService(AlarmManager::class.java))
    private val now get() = System.currentTimeMillis()

    private val shown: List<Notification> get() = shadowOf(nm).allNotifications
    private fun title(n: Notification) = n.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()
    private fun text(n: Notification) = n.extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()
    private fun buttons(n: Notification) = n.actions.orEmpty().map { it.title.toString() }

    @Before fun ready() {
        ShadowAlarmManager.setCanScheduleExactAlarms(true)
        answers(after = 10, stamp = "a")
    }

    @After fun over() {
        Rings.taken(app)
        laptop.close()
    }

    private fun answers(after: Long, stamp: String, notices: List<JSONObject> = emptyList(), calls: List<JSONObject> = emptyList(),
                        ahead: List<JSONObject>? = null, clock: Long = 0) = laptop.on("GET /v1/reach") {
        JSONObject().put("now", iso(now + clock)).put("after", after).put("stamp", stamp).put("notices", JSONArray(notices))
            .put("calls", JSONArray(calls)).apply { ahead?.let { put("ahead", JSONArray(it)) } }.toString()
    }

    private fun iso(ms: Long) = Instant.ofEpochMilli(ms).toString()
    private fun note(id: Long, text: String, vararg keys: String, task: Long? = null, rung: String = "banner", kind: String = "routine") =
        JSONObject().put("id", id).put("text", text).put("rung", rung).put("kind", kind).put("keys", JSONArray(keys)).put("task_id", task ?: JSONObject.NULL)
    private fun coming(key: String, at: Long, text: String, call: Boolean = false) =
        JSONObject().put("key", key).put("at", iso(at)).put("text", text).put("call", call)
    private fun ask() = runBlocking { Reach.ask(app, 0) }
    private fun due(key: String) = runBlocking { Alarms.due(app, key) }
    private fun alarms() = am.scheduledAlarms.associate { shadowOf(it.operation).savedIntent.data!!.schemeSpecificPart to it }

    // ------------------------------------------------------------ told by the laptop
    @Test fun aNoteIsShownOnceAndTheQuestionSaysHowFarItGot() {
        answers(12, "a", listOf(note(12, "⏰ Call Mom", "routine:3:2026-12-25T19:00")))
        ask()
        assertEquals("⏰ Call Mom", title(shown.single()))
        assertEquals(LifePilotApp.CH_NOTES, shown.single().channelId)
        assertEquals(listOf("In 10 minutes", "Reply"), buttons(shown.single()))
        assertFalse("after=" in laptop.asked.last().path)

        nm.cancelAll()
        ask()
        assertTrue("the same thing isn't told twice", shown.isEmpty())
        assertTrue("after=12&" in laptop.asked.last().path + "&" && "stamp=a" in laptop.asked.last().path)
    }

    @Test fun aBriefHasItsFirstLineAsTheHeadlineAndAQuietNoteMakesNoSound() {
        answers(12, "a", listOf(note(12, "☀️ Good morning, Asha. Friday 25 December.\nOn today (1):\n  • Dentist", rung = "silent note")))
        ask()
        assertEquals("☀️ Good morning, Asha. Friday 25 December.", title(shown.single()))
        assertEquals("On today (1):\n  • Dentist", text(shown.single()))
        assertEquals(LifePilotApp.CH_QUIET, shown.single().channelId)
    }

    @Test fun whatIsComingUpGetsAnExactAlarmByThePhonesClock() {
        val at = now + 3_600_000
        answers(12, "b", ahead = listOf(coming("routine:1:x", at, "⏰ Call Mom"), coming("routine:2:x", at, "Leave now", call = true),
            coming("routine:3:x", now - 60_000, "over")), clock = 120_000)                          // the laptop is two minutes ahead
        ask()
        assertEquals(setOf("routine:1:x", "routine:2:x"), alarms().keys)
        val mom = alarms().getValue("routine:1:x")
        assertTrue("two minutes earlier here, a second after the minute", mom.triggerAtMs - (at - 119_000) in -1_500..1_500)
        val clock = app.getSystemService(AlarmManager::class.java).nextAlarmClock
        assertEquals("a call you asked for is an alarm clock", alarms().getValue("routine:2:x").triggerAtMs, clock?.triggerTime)

        answers(12, "c", ahead = listOf(coming("routine:2:x", at, "Leave now", call = true)))
        ask()
        assertEquals("what's gone from the list won't go off", setOf("routine:2:x"), alarms().keys)
    }

    // ------------------------------------------------------------ the laptop sleeps
    private fun comingUp(key: String, text: String, call: Boolean = false) {
        answers(12, "b", ahead = listOf(coming(key, now + 40, text, call)))
        ask()
        Thread.sleep(80)
    }

    @Test fun thePhoneRemindsYouByItselfAndTheLaptopDoesntRepeatIt() {
        comingUp("routine:1:x", "⏰ Call Mom")
        laptop.on("GET /v1/reach", 502) { "{}" }
        due("routine:1:x")
        assertEquals("⏰ Call Mom", title(shown.single()))
        nm.cancelAll()
        answers(13, "c", listOf(note(13, "⏰ Call Mom", "routine:1:x")), ahead = emptyList())     // it woke up
        ask()
        due("routine:1:x")
        assertTrue(shown.isEmpty())
    }

    @Test fun aCallYouAskedForRingsWithoutTheLaptop() {
        comingUp("routine:2:x", "Take the medicine", call = true)
        laptop.on("GET /v1/reach", 502) { "{}" }
        due("routine:2:x")
        val ring = shown.single()
        assertEquals("Take the medicine" to LifePilotApp.CH_ASKED, title(ring) to ring.channelId)
        assertEquals(listOf("OK", "In 10 minutes"), buttons(ring))
        assertNotNull("over the lock screen", ring.fullScreenIntent)
        assertEquals("the laptop is asked about its own calls only", "", Rings.known)

        CallActionReceiver().onReceive(app, Intent(CallActionReceiver.RING_LATER))
        assertTrue(shown.isEmpty() && Rings.state.value == null)
        val again = alarms().entries.single { it.key.startsWith("put-off:") }
        assertTrue(again.value.triggerAtMs - now in 590_000..602_000)
        due(again.key)                                                         // ten minutes later, from the phone alone
        assertEquals("Take the medicine", title(shown.single()))

        // the laptop wakes up and wants to ring for it too
        answers(14, "c", calls = listOf(JSONObject().put("id", "c1").put("reason", "Take the medicine").put("keys", JSONArray(listOf("routine:2:x")))))
        laptop.on("POST /v1/calls/c1/decline") { "{}" }
        Rings.taken(app)
        ask()
        until("it's told not to") { laptop.asked.any { it.path == "/v1/calls/c1/decline" } }
        assertNull(Rings.state.value)
    }

    @Test fun aRingNobodyStopsComesOnceMoreAndStaysAsANote() {
        Alarms.missed(app, IncomingCall("own:routine:2:x", "Take the medicine"))
        assertEquals("Take the medicine" to LifePilotApp.CH_NOTES, title(shown.single()) to shown.single().channelId)
        val again = alarms().entries.single()
        assertTrue(again.value.triggerAtMs - now in 230_000..242_000)
        due(again.key)
        assertEquals("it rings instead of the note", LifePilotApp.CH_ASKED, shown.single().channelId)
        alarms().values.forEach { app.getSystemService(AlarmManager::class.java).cancel(it.operation!!) }
        Rings.taken(app)
        Alarms.missed(app, IncomingCall("own:${again.key}", "Take the medicine"))
        assertTrue("twice is enough", alarms().isEmpty())
        assertEquals("Take the medicine" to LifePilotApp.CH_NOTES, title(shown.single()) to shown.single().channelId)
    }

    @Test fun onceYouSawTheNoteItDoesntRingAgain() {
        Alarms.missed(app, IncomingCall("own:routine:2:x", "Take the medicine"))
        Notes.act(app, shadowOf(shown.single().deleteIntent).savedIntent)                          // swiped away
        assertTrue(alarms().isEmpty() && settings.putOff.isEmpty())
        nm.cancelAll()

        Alarms.missed(app, IncomingCall("own:routine:3:x", "Leave now"))
        press(shown.single(), "In 10 minutes")
        assertEquals("only what you asked for", listOf("put-off:"), alarms().keys.map { it.substringBefore(":") + ":" })

        Alarms.missed(app, IncomingCall("own:routine:4:x", "Call Ravi"))
        Notes.seen(app)                                                                              // on the chat page
        assertEquals(1, alarms().size)
        assertTrue(shown.isEmpty())
    }

    @Test fun nothingRingsIntoATalk() {
        comingUp("routine:2:x", "Take the medicine", call = true)
        laptop.on("GET /v1/reach", 502) { "{}" }
        Line.change { it.copy(open = true) }
        try {
            due("routine:2:x")
            assertEquals("Take the medicine" to LifePilotApp.CH_QUIET, title(shown.single()) to shown.single().channelId)
        } finally { Line.change { TalkView() } }
    }

    @Test fun aCheckInWithoutTheLaptopIsOnlyANote() {
        comingUp("followup:4", "Checking in like we agreed: the essay. How's it going?", call = true)
        laptop.on("GET /v1/reach", 502) { "{}" }
        due("followup:4")
        assertEquals(LifePilotApp.CH_NOTES, shown.single().channelId)
    }

    @Test fun whenTheAlarmGoesOffTheLaptopHasTheLastWord() {
        comingUp("task:7:x:3", "“Essay” is due at 5 pm. Shall we start now?", call = true)
        answers(12, "c", ahead = emptyList())                                                       // it's done already
        due("task:7:x:3")
        assertTrue(shown.isEmpty())
        assertTrue("due=true" in laptop.asked.last().path)

        comingUp("routine:2:x", "Leave now", call = true)
        answers(15, "e", calls = listOf(JSONObject().put("id", "c2").put("reason", "Leave now").put("keys", JSONArray(listOf("routine:2:x")))),
            ahead = emptyList())
        due("routine:2:x")
        assertEquals("a real call, and no ring of its own", "c2", Rings.state.value?.id)
        assertEquals(1, shown.size)
    }

    // ------------------------------------------------------------ calls
    private fun rings(id: String, reason: String) = answers(12, "a", calls = listOf(JSONObject().put("id", id).put("reason", reason)))

    @Test fun aCallRingsOnceUntilTheLaptopSaysItsOver() {
        rings("c1", "deadline at risk")
        ask(); ask()
        assertEquals(1, shown.size)
        assertEquals(Notification.CATEGORY_CALL, shown.single().category)
        assertTrue("ringing=c1" in laptop.asked.last().path)
        answers(12, "a")
        ask()                                                                  // picked up on the laptop
        assertTrue(shown.isEmpty() && Rings.known == "")
    }

    @Test fun aCallNobodyPicksUpLeavesANoteWithCallBack() {
        rings("c9", "deadline at risk")
        ask()
        ShadowSystemClock.advanceBy(Duration.ofSeconds(61))
        answers(12, "a")
        ask()
        assertEquals("LifePilot called" to "deadline at risk", title(shown.single()) to text(shown.single()))
        assertEquals(listOf("Call back"), buttons(shown.single()))
        // the laptop's own note about it, after the second try, isn't one more
        answers(14, "a", listOf(note(14, "📞 You missed my call: deadline at risk", "call:c9", kind = "missed")))
        ask()
        assertEquals(1, shown.size)

        Rings.ring(app, IncomingCall("own:routine:8:x", "Take the medicine"))                     // the phone's own, about something else
        Rings.taken(app)
        assertEquals("LifePilot called", title(shown.single()))
        rings("c10", "deadline at risk")
        ask()
        Rings.taken(app)                                                       // now you've picked up
        assertTrue(shown.isEmpty())
    }

    // ------------------------------------------------------------ answering a note
    private fun press(n: Notification, button: String, words: String? = null) {
        val action = n.actions.first { it.title == button }
        val intent = Intent(shadowOf(action.actionIntent).savedIntent)
        if (words != null) RemoteInput.addResultsToIntent(action.remoteInputs, intent, Bundle().apply { putCharSequence(action.remoteInputs[0].resultKey, words) })
        Notes.act(app, intent)
    }

    @Test fun aDeadlineCanBeDoneOrPutOffRightThere() {
        val essay = "“Submit the history essay” is due at 5 pm, in 1 h, and needs about 1 h. Shall we start now?"
        answers(12, "a", listOf(note(12, essay, "task:7:x:2", task = 7, kind = "chief")))
        ask()
        assertEquals("LifePilot" to essay, title(shown.single()) to text(shown.single()))
        assertEquals(listOf("Done", "Later", "Reply"), buttons(shown.single()))
        laptop.on("POST /v1/commands/snooze_task") { """{"ok":true,"message":"Snoozed “Submit the history essay” for 30 min."}""" }
        press(shown.single(), "Later")
        assertEquals("""{"task_id":7,"minutes":30}""", laptop.asked.last().body.getJSONObject("args").toString())
        assertEquals("Snoozed “Submit the history essay” for 30 min.", title(shown.single()))
        assertEquals(LifePilotApp.CH_QUIET, shown.single().channelId)
    }

    @Test fun aTasksNextStepReplacesTheLastAndItsNoteGoesOnceItsDone() {
        val open = { tasks: List<Long> -> JSONObject().put("now", iso(now)).put("after", 13).put("stamp", "a").put("open", JSONArray(tasks)).toString() }
        answers(12, "a", listOf(note(12, "“Essay” is due at 5 pm, in 3 h.", "task:7:x:1", task = 7, kind = "chief")))
        ask()
        answers(13, "a", listOf(note(13, "“Essay” is due at 5 pm, in 1 h. Shall we start now?", "task:7:x:2", task = 7, kind = "chief")))
        ask()
        assertEquals("“Essay” is due at 5 pm, in 1 h. Shall we start now?", title(shown.single()))
        laptop.on("GET /v1/reach") { open(listOf(3, 7)) }
        ask()
        assertEquals(1, shown.size)
        laptop.on("GET /v1/reach") { open(listOf(3)) }                       // you told it by voice
        ask()
        assertTrue(shown.isEmpty())

        answers(14, "a", listOf(note(14, "“Report” is due at 6 pm.", "task:8:x:1", task = 8, kind = "chief")))
        ask()
        laptop.on("POST /v1/commands/complete_task") { """{"ok":true,"message":"Done: “Report”. Nice."}""" }
        press(shown.single(), "Done")
        laptop.on("GET /v1/reach") { open(listOf(3)) }
        ask()
        assertEquals("what it said about it may still be read", "Done: “Report”. Nice.", title(shown.single()))
        assertEquals(30_000L, shown.single().timeoutAfter)
        assertEquals(listOf("Reply"), buttons(shown.single()))
    }

    @Test fun aReplyIsAMessageAndItsAnswerComesBackHere() {
        answers(12, "a", listOf(note(12, "⏰ Call the electrician", "routine:1:x")))
        ask()
        laptop.on("POST /v1/chat") { """{"messages":[{"text":"drop it"},{"text":"Drop “Call the electrician” for good?","meta":{"asked":["drop_task"]}}]}""" }
        press(shown.single(), "Reply", "drop it")
        assertEquals("drop it", laptop.asked.last().body.getString("text"))
        assertEquals("Drop “Call the electrician” for good?", title(shown.single()))
        assertEquals(listOf("Yes", "No", "Reply"), buttons(shown.single()))
        laptop.on("POST /v1/chat") { """{"messages":[{"text":"yes"},{"text":"Dropped.","meta":{}}]}""" }
        press(shown.single(), "Yes")
        assertEquals("yes", laptop.asked.last().body.getString("text"))
        assertEquals("Dropped.", title(shown.single()))

        laptop.on("POST /v1/chat", 503) { """{"detail":"The laptop is busy."}""" }
        press(shown.single(), "Reply", "and call Ravi")
        assertEquals("The laptop is busy." to "Not sent: “and call Ravi”", title(shown.single()) to text(shown.single()))
    }

    // ------------------------------------------------------------ don't disturb me until five
    private fun quiet(until: Long, ahead: List<JSONObject> = emptyList(), clock: Long = 0) = laptop.on("GET /v1/reach") {
        JSONObject().put("now", iso(now + clock)).put("after", 12).put("stamp", "q$until").put("ahead", JSONArray(ahead))
            .put("quiet", if (until > 0) iso(until + clock) else "").toString()
    }

    @Test fun quietSilencesThePhoneUntilThen() {
        shadowOf(nm).setNotificationPolicyAccessGranted(true)
        settings.silences = true
        val five = now + 3_600_000
        quiet(five, clock = 120_000)                                             // the laptop is two minutes ahead
        ask()
        assertEquals(NotificationManager.INTERRUPTION_FILTER_PRIORITY, nm.currentInterruptionFilter)
        assertTrue(alarms().getValue("quiet-over").triggerAtMs - five in -1_500..1_500)
        assertEquals("Quiet until ${Quiet.words(app)}", title(CallNotifications.inTouch(app)))
        assertEquals(listOf("End it"), buttons(CallNotifications.inTouch(app)))

        Alarms.Receiver().onReceive(app, Intent().setData(Uri.parse("lifepilot-alarm:quiet-over")))      // from the phone alone
        assertEquals(NotificationManager.INTERRUPTION_FILTER_ALL, nm.currentInterruptionFilter)
        assertEquals("LifePilot can reach you", title(CallNotifications.inTouch(app)))
    }

    @Test fun withoutPermissionOnlyLifePilotIsQuietAndYourOwnSilenceStays() {
        quiet(now + 3_600_000)
        ask()
        assertEquals(NotificationManager.INTERRUPTION_FILTER_ALL, nm.currentInterruptionFilter)
        assertTrue(Quiet.words(app).isNotEmpty())
        shadowOf(nm).setNotificationPolicyAccessGranted(true)                    // Android gives this to whoever may read notifications
        Quiet.restore(app)
        assertEquals("you haven't asked for that", NotificationManager.INTERRUPTION_FILTER_ALL, nm.currentInterruptionFilter)
        for ((wanted, filter) in listOf(true to NotificationManager.INTERRUPTION_FILTER_PRIORITY, false to NotificationManager.INTERRUPTION_FILTER_ALL,
            true to NotificationManager.INTERRUPTION_FILTER_PRIORITY)) {
            settings.silences = wanted                                           // changed while it's on
            Quiet.restore(app)
            assertEquals(filter, nm.currentInterruptionFilter)
        }
        quiet(0); ask()
        assertEquals(NotificationManager.INTERRUPTION_FILTER_ALL, nm.currentInterruptionFilter)

        nm.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_NONE)   // your own doing
        quiet(now + 3_600_000); ask(); quiet(0); ask()
        assertEquals(NotificationManager.INTERRUPTION_FILTER_NONE, nm.currentInterruptionFilter)
    }

    @Test fun duringQuietAReminderIsSilentAndACallYouAskedForRingsLikeAnAlarm() {
        quiet(now + 3_600_000, listOf(coming("routine:1:x", now + 40, "⏰ Call Mom").put("quiet", true), coming("routine:2:x", now + 40, "Leave now", call = true)))
        ask()
        Thread.sleep(80)
        laptop.on("GET /v1/reach", 502) { "{}" }
        due("routine:1:x")
        assertEquals(LifePilotApp.CH_QUIET, shown.single().channelId)
        nm.cancelAll()
        due("routine:2:x")
        assertEquals(LifePilotApp.CH_ASKED, shown.single().channelId)
        assertEquals(AudioAttributes.USAGE_ALARM, nm.getNotificationChannel(LifePilotApp.CH_ASKED).audioAttributes.usage)
    }

    @Test fun endingItOnTheNotificationShowsWhatCameIn() {
        quiet(now + 3_600_000); ask()
        laptop.on("POST /v1/commands/do_not_disturb") { """{"ok":true,"message":"While you weren't to be disturbed, this came in:\n• 4 pm: ⏰ Call Mom"}""" }
        CallActionReceiver().onReceive(app, Intent(CallActionReceiver.END_QUIET))
        assertEquals("", Quiet.words(app))
        until("what came in") { shown.isNotEmpty() }
        assertEquals("""{"off":true}""", laptop.asked.last().body.getJSONObject("args").toString())
        assertEquals("While you weren't to be disturbed, this came in:" to "• 4 pm: ⏰ Call Mom", title(shown.single()) to text(shown.single()))
    }

    @Test fun aPhoneThatRestartsStaysQuiet() {
        shadowOf(nm).setNotificationPolicyAccessGranted(true)
        settings.silences = true
        settings.quietUntil = now + 3_600_000
        Alarms.Boot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertTrue("quiet-over" in alarms())
        settings.quietUntil = now - 60_000                                        // it ended while the phone was off
        Alarms.Boot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertEquals(NotificationManager.INTERRUPTION_FILTER_ALL, nm.currentInterruptionFilter)
        assertFalse(settings.silenced)
    }

    // ------------------------------------------------------------ after a restart
    @Test fun aRestartedPhoneSetsItsAlarmsAgainAndGetsBackInTouch() {
        answers(12, "b", ahead = listOf(coming("routine:1:x", now + 3_600_000, "⏰ Call Mom")))
        ask()
        alarms().values.forEach { app.getSystemService(AlarmManager::class.java).cancel(it.operation!!) }
        assertTrue(alarms().isEmpty())
        Alarms.Boot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertEquals(setOf("routine:1:x"), alarms().keys)
        assertEquals(TalkService::class.java.name, shadowOf(app).nextStartedService.component!!.className)
    }

    @Test fun whatCameUpWhileThePhoneWasOffIsSaidOnceItsBack() {
        settings.ahead = listOf(Coming("routine:1:x", now - 3_600_000, "⏰ Call Mom", false), Coming("routine:2:x", now - 60_000, "Leave now", true),
            Coming("routine:3:x", now - 1_800_000, "Take the medicine", true))
        laptop.on("GET /v1/reach", 502) { "{}" }
        Alarms.Boot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        until("all three") { shown.size == 3 }
        assertEquals("only what's just now is worth a ring", mapOf("⏰ Call Mom" to LifePilotApp.CH_NOTES, "Leave now" to LifePilotApp.CH_ASKED,
            "Take the medicine" to LifePilotApp.CH_NOTES), shown.associate { title(it) to it.channelId })
    }

    @Test fun connectingToAnotherLaptopStartsOver() {
        answers(12, "b", ahead = emptyList())
        ask()
        assertEquals(12L to "b", settings.reachedUpTo to settings.aheadStamp)
        settings.connectTo("https://other.example.ts.net", "t")
        assertEquals(null to "", settings.reachedUpTo to settings.aheadStamp)
    }
}
