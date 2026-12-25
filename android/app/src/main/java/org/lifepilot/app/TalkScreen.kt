package org.lifepilot.app

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.view.View
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.ripple
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.min
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView

/** What the talk screen can ask for. */
interface TalkActs {
    /** The big button: start talking, answer, or end. */
    fun ring() {}
    /** Starts a talk with these words. */
    fun say(text: String) {}
    fun write(text: String) {}
    fun answer(ask: Card.Ask, yes: Boolean) {}
    fun tap(card: Card.Tap) {}
    fun mute() {}
    fun speaker() {}
    fun decline() {}
    fun rate(worthIt: Boolean) {}
    /** One of LifePilot's own pages, like "/chat", or a web page. */
    fun open(url: String) {}
    fun settings() {}
}

/**
 * The home of the app: a ring to tap and talk, what's being said, and what came of it. `greeting` heads it before
 * anything is said; `notes` are what matters now, some leading to a page. `fix` is a button that may help with trouble.
 */
@Composable
fun TalkScreen(view: TalkView, acts: TalkActs, greeting: String, notes: List<Pair<String, String>>, say: List<String>,
               bar: Boolean = true, fix: Pair<String, () -> Unit>? = null) {
    var typing by rememberSaveable { mutableStateOf(false) }
    Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
        BoxWithConstraints(Modifier.safeDrawingPadding().imePadding(), Alignment.TopCenter) {
            val tall = maxHeight / LocalDensity.current.fontScale
            val fits = when { tall < 520.dp -> 0; tall < 640.dp -> 2; tall < 740.dp -> 3; else -> 4 }
            val ringing = view.phase == Phase.Ringing
            Column(Modifier.widthIn(max = 640.dp).fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                if (bar) Bar(acts) else Spacer(Modifier.height(24.dp))
                if (view.fresh || ringing) {
                    Hello(if (ringing) "LifePilot is calling" else greeting,
                        if (ringing) listOf(view.call?.reason.orEmpty() to "") else if (tall < 480.dp) emptyList() else notes, acts)
                    BoxWithConstraints(Modifier.weight(1f).fillMaxWidth(), Alignment.Center) {
                        RingButton(view, min(min(304.dp, maxWidth * 0.74f), maxHeight), acts)
                    }
                } else {
                    Spacer(Modifier.height(8.dp))
                    RingButton(view, min(min(184.dp, this@BoxWithConstraints.maxWidth * 0.48f), this@BoxWithConstraints.maxHeight * 0.26f), acts)
                    Column(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 20.dp)) {
                        Said(view, Modifier.weight(1f, fill = false))
                        Cards(view.cards, acts, Modifier.heightIn(max = this@BoxWithConstraints.maxHeight * 0.42f))
                    }
                }
                Foot(view, acts, if (typing) emptyList() else say.take(fits), typing, fix) { typing = it }
            }
        }
    }
}

@Composable
private fun Bar(acts: TalkActs) {
    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("LifePilot", Modifier.weight(1f), fontWeight = FontWeight.SemiBold, fontSize = 16.sp, maxLines = 1, softWrap = false,
            overflow = TextOverflow.Ellipsis)
        for (page in listOf("Chat", "Apps", "Money")) QuietButton(page) { acts.open("/" + page.lowercase()) }
        IconButton(acts::settings) { Icon(painterResource(R.drawable.ic_settings), "Settings", tint = Look.dim) }
    }
}

@Composable
private fun Hello(greeting: String, notes: List<Pair<String, String>>, acts: TalkActs) {
    Column(Modifier.fillMaxWidth().padding(start = 24.dp, end = 24.dp, top = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(greeting, Modifier.semantics { heading() }, fontSize = 25.sp, lineHeight = 31.sp, fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center)
        for ((text, page) in notes) {
            if (text.isEmpty()) continue
            val link = if (page.isEmpty()) Modifier else Modifier.clip(RoundedCornerShape(8.dp)).clickable(role = Role.Button) { acts.open(page) }
            Text(text, link.padding(horizontal = 8.dp, vertical = 5.dp), color = if (page.isEmpty()) Look.dim else Look.ink,
                fontSize = 16.sp, lineHeight = 22.sp, textAlign = TextAlign.Center,
                textDecoration = if (page.isEmpty()) null else TextDecoration.Underline)
        }
    }
}

@Composable
private fun RingButton(view: TalkView, size: Dp, acts: TalkActs) {
    val does = when { view.open -> "End the talk"; view.phase == Phase.Ringing -> "Answer the call"; else -> "Start talking" }
    val big = size > 190.dp
    Box(Modifier.size(size).clip(CircleShape).clickable(remember { MutableInteractionSource() }, ripple(color = Look.ice),
            onClickLabel = does, role = Role.Button, onClick = acts::ring).semantics { contentDescription = does }, Alignment.Center) {
        Ring(view.phase, view.muted, Modifier.fillMaxSize())
        Text(view.label, Modifier.padding(size * 0.23f).semantics { liveRegion = LiveRegionMode.Polite }, textAlign = TextAlign.Center,
            fontWeight = FontWeight.Medium, fontSize = if (big) 19.sp else 15.sp, lineHeight = if (big) 24.sp else 19.sp,
            color = if (big) Look.ink else Look.dim)
    }
}

/** What was just said, yours above and LifePilot's large. The newest words stay in sight. */
@Composable
private fun Said(view: TalkView, modifier: Modifier) {
    if (view.you.isEmpty() && view.me.isEmpty()) return
    val scroll = rememberScrollState()
    LaunchedEffect(scroll) { snapshotFlow { scroll.maxValue }.collect { if (it < Int.MAX_VALUE) scroll.scrollTo(it) } }
    // A screen reader reads written answers out. In a talk, LifePilot's own voice does that.
    val read = if (view.open) Modifier else Modifier.semantics { liveRegion = LiveRegionMode.Polite }
    Column(modifier.fillMaxWidth().padding(top = 14.dp, bottom = 8.dp).verticalScroll(scroll), Arrangement.spacedBy(8.dp)) {
        if (view.you.isNotEmpty()) Text(view.you, color = Look.dim, fontSize = 16.sp, lineHeight = 23.sp)
        if (view.me.isNotEmpty()) Text(view.me, read, fontSize = 22.sp, lineHeight = 30.sp)
    }
}

@Composable
private fun Cards(cards: List<Card>, acts: TalkActs, modifier: Modifier) {
    if (cards.isEmpty()) return
    Column(modifier.fillMaxWidth().padding(vertical = 4.dp).verticalScroll(rememberScrollState()), Arrangement.spacedBy(10.dp)) {
        for (card in cards) when (card) {
            is Card.Done -> Text("✓ " + card.text, color = Look.good, fontSize = 15.sp, lineHeight = 21.sp)
            is Card.Note -> Text(card.text, color = Look.dim, fontSize = 15.sp, lineHeight = 21.sp)
            is Card.Words -> Panel {
                if (card.title.isNotEmpty()) Title(card.title)
                Text(card.text, color = Look.dim, fontSize = 15.sp, lineHeight = 22.sp)
            }
            is Card.Links -> Links(card, acts)
            is Card.Ask -> Panel(ask = true) {
                Title(card.question)
                for ((label, value) in card.details) {
                    Text(label, Modifier.padding(top = 6.dp), color = Look.faint, fontSize = 14.sp)
                    Text(value, fontSize = 16.sp, lineHeight = 22.sp)
                }
                Buttons { PrimaryButton("Yes") { acts.answer(card, true) }; PlainButton("No") { acts.answer(card, false) } }
            }
            is Card.Tap -> Panel {
                Text(card.text, fontSize = 16.sp, lineHeight = 22.sp)
                Buttons { PrimaryButton(card.label) { acts.tap(card) } }
            }
        }
    }
}

@Composable
private fun Panel(ask: Boolean = false, content: @Composable ColumnScope.() -> Unit) = Surface(Modifier.fillMaxWidth(), Look.round, Look.raise,
    Look.ink, border = BorderStroke(1.dp, if (ask) Look.amber else Look.line)) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), content = content)
}

@Composable
private fun Title(text: String) = Text(text, Modifier.padding(bottom = 6.dp), fontSize = 17.sp, lineHeight = 23.sp, fontWeight = FontWeight.SemiBold)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Buttons(content: @Composable () -> Unit) =
    FlowRow(Modifier.padding(top = 12.dp), Arrangement.spacedBy(10.dp), Arrangement.spacedBy(6.dp)) { content() }

@Composable
private fun Links(card: Card.Links, acts: TalkActs) = Panel {
    if (card.text.isNotEmpty()) Text(card.text, Modifier.padding(bottom = 6.dp), fontSize = 16.sp, lineHeight = 22.sp)
    if (card.links.size == 1 && card.html.isEmpty()) PrimaryButton(card.links[0].label, Modifier.padding(top = 4.dp)) { acts.open(card.links[0].url) }
    else for (link in card.links) {
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).clickable(role = Role.Button) { acts.open(link.url) }.padding(vertical = 6.dp)) {
            Text(link.label, color = Look.accent, fontSize = 16.sp, lineHeight = 22.sp)
            Text(Uri.parse(link.url).host?.removePrefix("www.") ?: "LifePilot", color = Look.faint, fontSize = 13.sp)
        }
    }
    if (card.html.isNotEmpty()) Suggestions(card.html)
}

/** Google asks for its search suggestions to be shown, as it sends them, next to what it found. */
@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun Suggestions(html: String) = AndroidView(factory = { context ->
    WebView(context).apply {
        setBackgroundColor(android.graphics.Color.TRANSPARENT)
        webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (request.url.scheme == "https") context.startActivity(Intent(Intent.ACTION_VIEW, request.url).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                return true
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                view.visibility = View.GONE              // unhandled, this would stop the whole app
                return true
            }
        }
    }
}, modifier = Modifier.fillMaxWidth().height(64.dp).padding(top = 8.dp), update = { it.loadDataWithBaseURL(null, html, "text/html", "utf-8", null) })

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Foot(view: TalkView, acts: TalkActs, say: List<String>, typing: Boolean, fix: Pair<String, () -> Unit>?,
                 setTyping: (Boolean) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        if (view.trouble.isNotEmpty()) Text(view.trouble, Modifier.padding(bottom = 10.dp).semantics { liveRegion = LiveRegionMode.Assertive },
            color = Look.bad, fontSize = 15.sp, lineHeight = 21.sp, textAlign = TextAlign.Center)
        if (fix != null && view.trouble.isNotEmpty()) PlainButton(fix.first, Modifier.padding(bottom = 8.dp)) { fix.second() }
        if (view.phase == Phase.Ringing) { QuietButton("Not now") { acts.decline() }; return }
        if (view.fresh && say.isNotEmpty() && view.trouble.isEmpty()) {
            Text("Try saying", color = Look.faint, fontSize = 14.sp)
            for (words in say) QuietButton("“$words”") { acts.say(words) }
            Spacer(Modifier.height(6.dp))
        }
        if (view.rate != null) Text("Was that call worth it?", Modifier.padding(bottom = 8.dp), color = Look.dim, fontSize = 16.sp)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally)) {
            when {
                view.open -> {
                    PlainButton(if (view.muted) "Unmute" else "Mute") { acts.mute() }
                    if (view.call != null && !view.headset) PlainButton(if (view.speaker) "Earpiece" else "Speaker") { acts.speaker() }
                    PlainButton("End") { acts.ring() }
                    if (!typing) QuietButton("Type") { setTyping(true) }
                }
                view.rate != null -> { PlainButton("It was") { acts.rate(true) }; PlainButton("Not really") { acts.rate(false) } }
                !typing -> QuietButton("Type instead") { setTyping(true) }
            }
        }
        if (typing && view.rate == null) TypeBox(view, acts)
    }
}

@Composable
private fun TypeBox(view: TalkView, acts: TalkActs) {
    var text by rememberSaveable { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    val busy = !view.open && view.phase != Phase.Idle
    fun send() { val words = text.trim(); if (words.isNotEmpty() && !busy) { text = ""; acts.write(words) } }
    LaunchedEffect(Unit) { focus.requestFocus() }
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        OutlinedTextField(text, { text = it }, Modifier.weight(1f).focusRequester(focus), maxLines = 4, shape = RoundedCornerShape(12.dp),
            placeholder = { Text("Ask or tell LifePilot anything", maxLines = 1, overflow = TextOverflow.Ellipsis) },
            colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Look.raise, unfocusedContainerColor = Look.raise,
                unfocusedPlaceholderColor = Look.faint, focusedPlaceholderColor = Look.faint),
            keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences, imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { send() }))
        PrimaryButton("Send", enabled = !busy) { send() }
    }
}
