package org.lifepilot.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The messages the server sends while you talk (lifepilot/voice/talk.py), and what the screen makes of them. */
class TalkViewTest {
    private fun TalkView.after(json: String) = after(JSONObject(json))
    private val open = TalkView(phase = Phase.Connecting, open = true)

    @Test fun statesShowWhatItIsDoing() {
        assertEquals("Listening", open.after("""{"type":"state","state":"listening","what":""}""").label)
        val busy = open.after("""{"type":"state","state":"working","what":"Searching the web"}""")
        assertEquals(Phase.Working, busy.phase)
        assertEquals("Searching the web", busy.label)
        assertEquals("an unknown state changes nothing", busy.phase, busy.after("""{"type":"state","state":"dancing"}""").phase)
        assertEquals("Muted", open.copy(phase = Phase.Listening, muted = true).label)
    }

    @Test fun captionsStartOverWithEachExchange() {
        var v = open.after("""{"type":"caption","who":"you","text":"What's on","done":false}""")
            .after("""{"type":"caption","who":"you","text":"What's on today?","done":true}""")
            .after("""{"type":"caption","who":"me","text":"Two things.","done":true}""")
        assertEquals("What's on today?" to "Two things.", v.you to v.me)
        v = v.after("""{"type":"caption","who":"you","text":"What's on today, please?","done":true}""")
        assertEquals("a late correction of yours keeps the answer", "Two things.", v.me)
        v = v.after("""{"type":"caption","who":"you","text":"Thanks","done":false}""")
        assertEquals("Thanks" to "", v.you to v.me)
    }

    @Test fun aQuestionStaysUntilItIsAnswered() {
        val ask = """{"type":"card","kind":"confirm","id":"a1","text":"Send it to Riya? Say yes to confirm.","details":[{"label":"Message","value":"Late"}]}"""
        var v = open.after(ask)
        repeat(8) { v = v.after("""{"type":"card","kind":"done","text":"Did $it"}""") }
        val card = v.cards.filterIsInstance<Card.Ask>().single()
        assertEquals("Send it to Riya?", card.question)
        assertEquals(listOf("Message" to "Late"), card.details)
        assertEquals("the newest line is first, and old ones go", "Did 7", (v.cards.first() as Card.Done).text)
        assertTrue(v.cards.size <= 7)
        assertTrue(v.after("""{"type":"card","kind":"answered","id":"a1"}""").cards.none { it is Card.Ask })
    }

    @Test fun onlyRealLinksBecomeLinks() {
        val v = open.after("""{"type":"card","kind":"links","text":"Sign in","links":[{"label":"Notion","path":"/connect/abc"},
            {"label":"Bad","url":"javascript:alert(1)"},{"label":"","url":"https://news.example/a"}]}""")
        val links = (v.cards.single() as Card.Links).links
        assertEquals(listOf(Link("Notion", "/connect/abc"), Link("https://news.example/a", "https://news.example/a")), links)
        assertTrue(open.after("""{"type":"card","kind":"links","links":[{"label":"Bad","url":"file:///x"}]}""").cards.isEmpty())
    }

    @Test fun troubleIsKeptAndOtherGoodbyesAreNot() {
        assertEquals("The voice model stopped.", open.after("""{"type":"bye","why":"trouble","text":"The voice model stopped."}""").trouble)
        assertEquals("", open.after("""{"type":"bye","why":"done","text":""}""").trouble)
        assertEquals(open, open.after("""{"type":"something new"}"""))
    }

    @Test fun aWrittenAnswerShowsItsWordsLinksAndQuestion() {
        val v = TalkView(phase = Phase.Thinking, you = "delete it").written(JSONArray("""[
            {"role":"you","kind":"chat","text":"delete it","meta":{}},
            {"role":"assistant","kind":"notice","text":"Something else","meta":{}},
            {"role":"assistant","kind":"chat","text":"Delete “Dentist”?","meta":{"asked":["delete_event"],
             "details":[{"label":"When","value":"Friday 5 pm"}],"links":[{"label":"Open","url":"https://cal.example"}]}}]"""))
        assertEquals("Delete “Dentist”?", v.me)
        assertEquals(TalkView.WRITTEN, v.cards.filterIsInstance<Card.Ask>().single().id)
        assertEquals("Open", v.cards.filterIsInstance<Card.Links>().single().links.single().label)
        assertEquals("no answer, no change", TalkView(), TalkView().written(JSONArray("[]")))
    }

    @Test fun theGreetingShowsOnlyBeforeAnythingIsSaid() {
        assertTrue(TalkView().fresh)
        assertFalse(open.fresh)
        assertFalse(TalkView(you = "hi").fresh)
        assertFalse(TalkView().show(Card.Note("x")).fresh)
        assertTrue("trouble alone keeps the greeting", TalkView(trouble = "The line dropped.").fresh)
    }

    @Test fun theHomeAnswerIsRead() {
        val h = Home.from("""{"name":"Asha","glance":[{"text":"One task","page":"/chat"},{"text":"Working"}],"say":["What next?"],
            "voice":false,"voice_needs":"set GOOGLE_API_KEY","ice":["stun:stun.example:3478"]}""")!!
        assertEquals(listOf("One task" to "/chat", "Working" to ""), h.glance)
        assertEquals(listOf("stun:stun.example:3478"), h.ice)
        assertFalse(h.voice)
        assertEquals("", Home.from("""{"name":null,"glance":[],"say":[],"voice":true,"voice_needs":null,"ice":[]}""")!!.let { it.name + it.voiceNeeds })
        assertEquals(null, Home.from("<html>"))
    }
}
