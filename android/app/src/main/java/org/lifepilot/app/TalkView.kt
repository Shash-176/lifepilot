package org.lifepilot.app

import android.app.Activity
import org.json.JSONArray
import org.json.JSONObject

/** Where the conversation is, and what the ring says about it. */
enum class Phase(val words: String) {
    Idle("Tap to talk"), Ringing("Tap to answer"), Connecting("Connecting"), Listening("Listening"),
    Thinking("Thinking"), Speaking("Speaking"), Working("Working");

    companion object {
        fun of(name: String): Phase? = entries.firstOrNull { it.name.equals(name, ignoreCase = true) }
    }
}

data class Link(val label: String, val url: String)

/** Something to look at while you talk. */
sealed interface Card {
    data class Done(val text: String) : Card
    data class Note(val text: String) : Card
    data class Words(val title: String, val text: String) : Card
    data class Links(val text: String, val links: List<Link>, val html: String = "") : Card

    /** A question that needs a clear yes, with what exactly it's about. */
    data class Ask(val id: String, val question: String, val details: List<Pair<String, String>>) : Card

    /** Something only a tap can do: allow a permission, open what Android wouldn't open by itself, stop a countdown. */
    class Tap(val text: String, val label: String, val go: (Activity) -> Unit) : Card
}

/** Everything the talk screen shows. The server's messages change it (voice/talk.py lists them). */
data class TalkView(
    val phase: Phase = Phase.Idle,
    val what: String = "",                  // what it's busy with: “Searching the web”
    val open: Boolean = false,              // a line is open, or being opened
    val you: String = "",
    val me: String = "",
    val cards: List<Card> = emptyList(),    // newest first
    val muted: Boolean = false,
    val speaker: Boolean = true,            // rather than held to your ear
    val headset: Boolean = false,           // sound goes there, so there's no speaker to choose
    val trouble: String = "",
    val call: IncomingCall? = null,         // LifePilot called you, rather than the other way round
    val rate: String? = null,               // the call that just ended, to say whether it was worth it
    private val lastSpoke: String = "",
) {
    /** Nothing said or shown yet, so there's room for the greeting. */
    val fresh: Boolean get() = !open && phase == Phase.Idle && you.isEmpty() && me.isEmpty() && cards.isEmpty()

    val label: String get() = when {
        what.isNotEmpty() -> what
        muted && phase == Phase.Listening -> "Muted"
        else -> phase.words
    }

    fun after(m: JSONObject): TalkView = when (m.optString("type")) {
        "state" -> copy(phase = Phase.of(m.optString("state")) ?: phase, what = m.optString("what"))
        "caption" -> caption(m.optString("who"), m.optString("text"), m.optBoolean("done"))
        "card" -> if (m.optString("kind") == "answered") answered(m.optString("id")) else card(m)?.let { show(it) } ?: this
        "bye" -> if (m.optString("why") == "trouble") copy(trouble = m.optString("text")) else this
        else -> this
    }

    fun caption(who: String, text: String, done: Boolean = false): TalkView = when {
        who != "you" -> copy(me = text, lastSpoke = "me")
        done -> copy(you = text)
        else -> copy(you = text, me = if (lastSpoke == "me") "" else me, lastSpoke = "you")    // a new exchange
    }

    fun show(card: Card): TalkView {
        val rest = cards.filterNot { it is Card.Ask && card is Card.Ask && it.id == card.id }
        val (asks, others) = rest.partition { it is Card.Ask }
        return copy(cards = listOf(card) + asks + others.take(KEEP - 1))
    }

    /** The answer to something you wrote: the new entries of the conversation (POST /v1/chat). */
    fun written(entries: JSONArray): TalkView {
        val said = entries.objects().lastOrNull { it.optString("role") == "assistant" && it.optString("kind") == "chat" } ?: return this
        val meta = said.optJSONObject("meta") ?: JSONObject()
        val html = meta.optJSONArray("search_suggestions")?.optString(0).orEmpty()
        val links = links(meta.optJSONArray("links"))
        var view = caption("me", said.optString("text"), done = true)
        if (links.isNotEmpty() || html.isNotEmpty()) view = view.show(Card.Links("", links, html))
        if ((meta.optJSONArray("asked")?.length() ?: 0) > 0) view = view.show(Card.Ask(WRITTEN, "Go ahead?", details(meta.optJSONArray("details"))))
        return view
    }

    fun without(card: Card): TalkView = copy(cards = cards - card)

    fun answered(id: String): TalkView = copy(cards = cards.filterNot { it is Card.Ask && it.id == id })

    companion object {
        private const val KEEP = 6

        /** The id of a question asked in writing, which a written yes answers. */
        const val WRITTEN = "written"

        private fun JSONArray?.objects(): List<JSONObject> =
            if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }

        fun links(from: JSONArray?): List<Link> = from.objects().mapNotNull { l ->
            val url = l.optString("url").ifEmpty { l.optString("path") }
            if (Logic.canLinkTo(url)) Link(l.optString("label").ifEmpty { url }, url) else null
        }

        fun details(from: JSONArray?): List<Pair<String, String>> =
            from.objects().map { it.optString("label") to it.optString("value") }

        fun card(m: JSONObject): Card? {
            val text = m.optString("text")
            return when (m.optString("kind")) {
                "done" -> Card.Done(text)
                "note" -> Card.Note(text)
                "text" -> Card.Words(m.optString("title"), text)
                "links" -> links(m.optJSONArray("links")).takeIf { it.isNotEmpty() }?.let { Card.Links(text, it, m.optString("html")) }
                "confirm" -> Card.Ask(m.optString("id"), text.removeSuffix(" Say yes to confirm."), details(m.optJSONArray("details")))
                else -> null
            }
        }
    }
}
