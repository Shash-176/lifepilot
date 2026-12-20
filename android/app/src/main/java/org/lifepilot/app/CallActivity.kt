package org.lifepilot.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The ringing screen and the in-call screen. */
class CallActivity : ComponentActivity() {
    private var call by mutableStateOf(IncomingCall("", "", ""))
    private var pendingAnswer = false

    private val micPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted && pendingAnswer) VoiceCallService.start(this, call)
        pendingAnswer = false
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handle(intent)
        setContent { MaterialTheme { CallScreen() } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent) {
        call = IncomingCall(
            intent.getStringExtra(EXTRA_ID).orEmpty(),
            intent.getStringExtra(EXTRA_REASON).orEmpty(),
            intent.getStringExtra(EXTRA_TEXT).orEmpty(),
        )
        val idle = VoiceCallService.state.value.let { it is CallState.Idle || it is CallState.Ended }
        if (intent.action in setOf(ACTION_ANSWER, ACTION_TALK) && idle) {
            VoiceCallService.reset()
            answer()
        }
    }

    private fun answer() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            VoiceCallService.start(this, call)
        } else {
            pendingAnswer = true
            micPermission.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    @Composable
    private fun CallScreen() {
        val state by VoiceCallService.state.collectAsState()
        val scope = rememberCoroutineScope()
        var rated by remember { mutableStateOf<String?>(null) }

        Surface(Modifier.fillMaxSize(), color = Color(0xFF0F172A)) {
            Column(
                Modifier.padding(32.dp).fillMaxSize(),
                verticalArrangement = Arrangement.SpaceBetween,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Spacer(Modifier.height(48.dp))
                    Text("LifePilot", color = Color.White, fontSize = 34.sp)
                    Spacer(Modifier.height(12.dp))
                    val subtitle = when (val s = state) {
                        is CallState.Idle -> call.text.ifBlank { call.reason.ifBlank { "Calling you" } }
                        is CallState.Connecting -> "Connecting…"
                        is CallState.Live -> if (s.muted) "On a call · muted" else "On a call. Just talk."
                        is CallState.Ended -> s.message
                    }
                    Text(subtitle, color = Color(0xFFCBD5E1), fontSize = 18.sp, textAlign = TextAlign.Center)
                }

                when (val s = state) {
                    is CallState.Idle -> Row(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
                        Button(
                            onClick = {
                                CallNotifications.cancelRing(this@CallActivity)
                                val id = call.id
                                scope.launch {
                                    withContext(Dispatchers.IO) { try { Api(this@CallActivity).decline(id) } catch (_: Exception) { } }
                                    finish()
                                }
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
                        ) { Text("Decline") }
                        Button(
                            onClick = { answer() },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF16A34A)),
                        ) { Text("Answer") }
                    }

                    is CallState.Connecting, is CallState.Live -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        if (s is CallState.Live) Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                            OutlinedButton(onClick = { VoiceCallService.toggleMute(this@CallActivity) }) {
                                Text(if (s.muted) "Unmute" else "Mute", color = Color.White)
                            }
                            OutlinedButton(onClick = { VoiceCallService.toggleSpeaker(this@CallActivity) }) {
                                Text(if (s.speaker) "Earpiece" else "Speaker", color = Color.White)
                            }
                        }
                        Spacer(Modifier.height(24.dp))
                        Button(
                            onClick = { VoiceCallService.hangUp(this@CallActivity) },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
                        ) { Text("Hang up") }
                    }

                    is CallState.Ended -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        val id = s.callId
                        if (id != null && rated == null) {
                            Text("Was this call worth it?", color = Color.White)
                            Spacer(Modifier.height(12.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                                listOf(true to "Yes", false to "Not really").forEach { (worth, label) ->
                                    OutlinedButton(onClick = {
                                        rated = label
                                        scope.launch(Dispatchers.IO) {
                                            try { Api(this@CallActivity).rate(id, worth) } catch (_: Exception) { }
                                        }
                                    }) { Text(label, color = Color.White) }
                                }
                            }
                        } else if (rated != null) {
                            Text("Thanks, noted.", color = Color(0xFFCBD5E1))
                        }
                        Spacer(Modifier.height(24.dp))
                        Button(onClick = { VoiceCallService.reset(); finish() }) { Text("Close") }
                    }
                }
            }
        }
    }

    companion object {
        const val EXTRA_ID = "id"
        const val EXTRA_REASON = "reason"
        const val EXTRA_TEXT = "text"
        const val ACTION_SHOW = "org.lifepilot.app.SHOW_CALL"
        const val ACTION_ANSWER = "org.lifepilot.app.ANSWER"
        const val ACTION_TALK = "org.lifepilot.app.TALK"

        fun intent(context: Context, call: IncomingCall, action: String): Intent =
            Intent(context, CallActivity::class.java).setAction(action)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(EXTRA_ID, call.id).putExtra(EXTRA_REASON, call.reason).putExtra(EXTRA_TEXT, call.text)
    }
}
