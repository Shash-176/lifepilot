package org.lifepilot.app

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * The conversation on this phone, spoken or written, and what the screens show of it. TalkService runs the spoken
 * part; what you write while no talk is open is answered here.
 */
object Line {
    private val state = MutableStateFlow(TalkView())
    val view: StateFlow<TalkView> = state

    /** Your voice and LifePilot's, for the ring. */
    val mine = Voice()
    val theirs = Voice()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var writing: Job? = null

    /** Calls `on` now, and whenever a talk opens or ends. */
    suspend fun watchOpen(on: suspend (Boolean) -> Unit) = view.map { it.open }.distinctUntilChanged().collect { on(it) }

    fun change(how: (TalkView) -> TalkView) = state.update(how)
    fun show(card: Card) = change { it.show(card) }

    /** Back to the greeting. */
    fun clear() { if (!view.value.open && writing?.isActive != true) change { TalkView() } }

    /** Says something in writing: into the talk if one is open, else as a message. */
    fun write(context: Context, text: String) {
        if (TalkService.say(text) || writing?.isActive == true) return
        val app = context.applicationContext
        writing = scope.launch {
            change { TalkView(phase = Phase.Thinking, you = text) }
            helpWhile(app) {
                try {
                    val entries = withContext(Dispatchers.IO) { Api(app).chat(text, PhoneActions(app).can()) }
                    change { it.written(entries) }
                } catch (e: Exception) {
                    change { it.copy(trouble = Api.words(e, app)) }
                }
            }
            change { if (it.open) it else it.copy(phase = Phase.Idle) }
        }
    }

    /** Your yes or no to a question on the screen. */
    fun answer(context: Context, ask: Card.Ask, yes: Boolean) {
        change { it.without(ask) }
        if (ask.id == TalkView.WRITTEN) write(context, if (yes) "Yes" else "No") else TalkService.answer(ask.id, yes)
    }

    // ------------------------------------------------------------ steps on this phone while something written is answered
    private var needed = 0
    private var helping = false

    /**
     * Carries out what LifePilot wants done on this phone for as long as `block` runs. One helper serves everything that
     * needs one, so a question to the server that's still open when a message is answered picks up the next one's steps.
     */
    suspend fun helpWhile(context: Context, block: suspend () -> Unit) {
        val app = context.applicationContext
        needed++
        if (!helping) scope.launch { help(app) }
        try { block() } finally { needed-- }
    }

    private suspend fun help(app: Context) {
        helping = true
        val api = Api(app)
        val phone = PhoneActions(app, ::show)
        try {
            while (needed > 0) withContext(Dispatchers.IO) {
                val steps = api.nextSteps(waitSeconds = 15)
                for (i in 0 until steps.length()) {
                    val step = steps.getJSONObject(i)
                    val answer = phone.act(step.getString("action"), step.optJSONObject("args") ?: JSONObject())
                    api.stepDone(step.getString("id"), answer)
                    answer.after?.let { scope.launch { Follow.on(app, it) } }
                }
            }
        } catch (_: Exception) {
            // The answer itself says what went wrong.
        } finally { helping = false }
    }
}
