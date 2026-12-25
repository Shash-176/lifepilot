package org.lifepilot.app

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** LifePilot calling you: the ringing screen and the talk that follows, over the lock screen like any phone call. */
class CallActivity : TalkActivity() {
    private var call by mutableStateOf(IncomingCall("", ""))

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        take(intent)
        setContent {
            val view by Line.view.collectAsState()
            val ringing = call.id.isNotEmpty() && !view.open
            LifePilotTheme {
                TalkScreen(if (ringing) TalkView(phase = Phase.Ringing, call = call, trouble = view.trouble) else view, this, "LifePilot",
                    emptyList(), emptyList(), bar = false)
            }
        }
        // Once it's over and rated there's nothing left to see here.
        lifecycleScope.launch { Line.view.collect { if (call.id.isEmpty() && !it.open && it.rate == null && it.trouble.isEmpty()) finish() } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        take(intent)
    }

    private fun take(intent: Intent) {
        if (Line.view.value.open) return
        call = IncomingCall(intent.getStringExtra(ID).orEmpty(), intent.getStringExtra(REASON).orEmpty())
        Line.clear()
        if (intent.action == ANSWER) ring()
    }

    override fun ring() {
        val answering = call
        when {
            Line.view.value.open -> TalkService.end()
            answering.id.isNotEmpty() -> listening { call = IncomingCall("", ""); TalkService.answer(this, answering) }
            else -> super.ring()
        }
    }

    override fun decline() {
        CallNotifications.cancelRing(this)
        val id = call.id
        val api = Api(this)
        lifecycleScope.launch {
            withContext(Dispatchers.IO) { try { api.decline(id) } catch (_: Exception) { } }
            finish()
        }
    }

    companion object {
        const val ID = "id"
        private const val REASON = "reason"
        const val SHOW = "org.lifepilot.app.SHOW_CALL"
        const val ANSWER = "org.lifepilot.app.ANSWER"

        fun intent(context: Context, call: IncomingCall, action: String): Intent =
            Intent(context, CallActivity::class.java).setAction(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(ID, call.id).putExtra(REASON, call.reason)
    }
}
