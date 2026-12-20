package org.lifepilot.app

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.telecom.DisconnectCause
import android.util.Log
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.core.telecom.CallAttributesCompat
import androidx.core.telecom.CallControlScope
import androidx.core.telecom.CallsManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.webrtc.PeerConnection

/** What the call screen shows. */
sealed interface CallState {
    data object Idle : CallState
    data class Connecting(val call: IncomingCall) : CallState
    data class Live(val call: IncomingCall, val muted: Boolean = false, val speaker: Boolean = true) : CallState
    data class Ended(val callId: String?, val message: String) : CallState
}

/**
 * Runs one call: a foreground service holding the microphone, registered with Android's
 * call system (Core-Telecom) so the phone treats it like a call for audio focus,
 * Bluetooth headsets and interruptions. Only started from something the person tapped.
 */
class VoiceCallService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var rtc: WebRtcCall? = null
    private var telecom: CallControlScope? = null
    private var current: IncomingCall? = null
    private var ending = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_HANG_UP -> { end("Call ended."); return START_NOT_STICKY }
            ACTION_MUTE -> { toggleMute(); return START_NOT_STICKY }
            ACTION_SPEAKER -> { toggleSpeaker(); return START_NOT_STICKY }
        }
        if (current != null) return START_NOT_STICKY   // one call at a time
        val call = IncomingCall(
            intent?.getStringExtra(EXTRA_ID).orEmpty(),
            intent?.getStringExtra(EXTRA_REASON).orEmpty(),
            intent?.getStringExtra(EXTRA_ABOUT).orEmpty(),
        )
        val incoming = call.id.isNotEmpty()
        current = call
        goForeground(call)
        _state.value = CallState.Connecting(call)
        scope.launch { run(call, incoming) }
        return START_NOT_STICKY
    }

    private fun goForeground(call: IncomingCall) {
        val n = CallNotifications.ongoing(this, call)
        val type = if (Build.VERSION.SDK_INT >= 30)
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL else 0
        try {
            ServiceCompat.startForeground(this, CallNotifications.LIVE_ID, n, type)
        } catch (e: Exception) {
            Log.w(TAG, "phone-call service type refused, using microphone only", e)
            ServiceCompat.startForeground(this, CallNotifications.LIVE_ID, n,
                if (Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
        }
    }

    private suspend fun run(start: IncomingCall, incoming: Boolean) {
        val api = Api(this)
        try {
            val call = if (incoming) start else start.copy(
                id = withContext(Dispatchers.IO) { api.startCall(start.reason.ifBlank { null }, start.text.ifBlank { null }) })
            current = call
            _state.value = CallState.Connecting(call)
            registerWithTelecom(incoming)
            audio(speaker = true)
            val c = WebRtcCall(this, onState = { s -> scope.launch { onRtc(call, s) } })
            rtc = c
            c.connect { offerSdp ->
                withContext(Dispatchers.IO) {
                    val answer = api.webrtcOffer(call.id, offerSdp)
                    answer.getString("sdp") to answer.optString("type", "answer")
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "call failed", e)
            end("Couldn't connect: ${e.message}")
        }
    }

    private fun onRtc(call: IncomingCall, s: PeerConnection.PeerConnectionState) {
        when (s) {
            PeerConnection.PeerConnectionState.CONNECTED -> _state.value = CallState.Live(call)
            PeerConnection.PeerConnectionState.FAILED -> end("The connection dropped.")
            PeerConnection.PeerConnectionState.DISCONNECTED,
            PeerConnection.PeerConnectionState.CLOSED -> end("Call ended.")
            else -> {}
        }
    }

    private fun registerWithTelecom(incoming: Boolean) {
        try {
            val cm = CallsManager(this)
            cm.registerAppWithTelecom(CallsManager.CAPABILITY_BASELINE)
            val attrs = CallAttributesCompat(
                displayName = "LifePilot",
                address = Uri.parse("lifepilot:assistant"),
                direction = if (incoming) CallAttributesCompat.DIRECTION_INCOMING else CallAttributesCompat.DIRECTION_OUTGOING,
                callType = CallAttributesCompat.CALL_TYPE_AUDIO_CALL,
            )
            scope.launch {
                try {
                    cm.addCall(attrs,
                        onAnswer = { },
                        onDisconnect = { _ -> scope.launch { end("Call ended.") } },
                        onSetActive = { },
                        onSetInactive = { scope.launch { end("Call ended for another call.") } },
                    ) {
                        telecom = this
                        launch { if (incoming) answer(CallAttributesCompat.CALL_TYPE_AUDIO_CALL) else setActive() }
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "Telecom unavailable, carrying on without it", e)
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Telecom unavailable, carrying on without it", e)
        }
    }

    private fun audio(speaker: Boolean) {
        val am = getSystemService(AudioManager::class.java)
        am.mode = AudioManager.MODE_IN_COMMUNICATION
        if (Build.VERSION.SDK_INT >= 31) {
            val want = if (speaker) AudioDeviceInfo.TYPE_BUILTIN_SPEAKER else AudioDeviceInfo.TYPE_BUILTIN_EARPIECE
            am.availableCommunicationDevices.firstOrNull { it.type == want }?.let { am.setCommunicationDevice(it) }
        } else {
            @Suppress("DEPRECATION")
            am.isSpeakerphoneOn = speaker
        }
    }

    private fun toggleMute() {
        val s = _state.value as? CallState.Live ?: return
        rtc?.setMuted(!s.muted)
        _state.value = s.copy(muted = !s.muted)
    }

    private fun toggleSpeaker() {
        val s = _state.value as? CallState.Live ?: return
        audio(!s.speaker)
        _state.value = s.copy(speaker = !s.speaker)
    }

    private fun end(message: String) {
        if (ending) return
        ending = true
        val id = current?.id?.ifBlank { null }
        rtc?.close(); rtc = null
        telecom?.let { t -> CoroutineScope(Dispatchers.Main).launch {
            try { t.disconnect(DisconnectCause(DisconnectCause.LOCAL)) } catch (_: Exception) { }
        } }
        telecom = null
        val am = getSystemService(AudioManager::class.java)
        if (Build.VERSION.SDK_INT >= 31) am.clearCommunicationDevice()
        am.mode = AudioManager.MODE_NORMAL
        _state.value = CallState.Ended(id, message)
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        if (!ending) end("Call ended.")
        scope.cancel()
        current = null
        super.onDestroy()
    }

    companion object {
        private const val TAG = "LifePilotCall"
        const val EXTRA_ID = "id"
        const val EXTRA_REASON = "reason"
        const val EXTRA_ABOUT = "about"
        private const val ACTION_HANG_UP = "hang_up"
        private const val ACTION_MUTE = "mute"
        private const val ACTION_SPEAKER = "speaker"

        private val _state = MutableStateFlow<CallState>(CallState.Idle)
        val state: StateFlow<CallState> = _state

        /** Answer a ringing call (id set) or start one yourself (id empty). Call from a foreground activity. */
        fun start(context: Context, call: IncomingCall) {
            CallNotifications.cancelRing(context)
            ContextCompat.startForegroundService(context, Intent(context, VoiceCallService::class.java)
                .putExtra(EXTRA_ID, call.id).putExtra(EXTRA_REASON, call.reason).putExtra(EXTRA_ABOUT, call.text))
        }

        fun hangUp(context: Context) = send(context, ACTION_HANG_UP)
        fun toggleMute(context: Context) = send(context, ACTION_MUTE)
        fun toggleSpeaker(context: Context) = send(context, ACTION_SPEAKER)
        fun reset() { if (_state.value is CallState.Ended) _state.value = CallState.Idle }

        private fun send(context: Context, action: String) {
            if (_state.value is CallState.Idle || _state.value is CallState.Ended) return
            context.startService(Intent(context, VoiceCallService::class.java).setAction(action))
        }
    }
}
