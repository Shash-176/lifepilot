package org.lifepilot.app

import android.content.Context
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import org.webrtc.AudioTrack
import org.webrtc.DataChannel
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.RtpReceiver
import org.webrtc.RtpTransceiver
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.audio.JavaAudioDeviceModule
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.coroutines.suspendCoroutine

/**
 * One voice call to the LifePilot server, the same way the browser test phone does it:
 * send an offer with all ICE candidates gathered, get the answer back, then just talk.
 */
class WebRtcCall(
    context: Context,
    private val iceServers: List<String> = listOf("stun:stun.l.google.com:19302"),
    private val onState: (PeerConnection.PeerConnectionState) -> Unit,
) {
    private val app = context.applicationContext
    private var factory: PeerConnectionFactory? = null
    private var adm: JavaAudioDeviceModule? = null
    private var pc: PeerConnection? = null
    private var mic: AudioTrack? = null
    private val gathered = CompletableDeferred<Unit>()

    suspend fun connect(sendOffer: suspend (String) -> Pair<String, String>) {
        ensureInit(app)
        adm = JavaAudioDeviceModule.builder(app)
            .setUseHardwareAcousticEchoCanceler(true)
            .setUseHardwareNoiseSuppressor(true)
            .createAudioDeviceModule()
        val f = PeerConnectionFactory.builder().setAudioDeviceModule(adm).createPeerConnectionFactory()
        factory = f

        val config = PeerConnection.RTCConfiguration(
            iceServers.map { PeerConnection.IceServer.builder(it).createIceServer() }).apply {
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
        }
        val conn = f.createPeerConnection(config, observer) ?: error("Couldn't start the call.")
        pc = conn

        val audioConstraints = MediaConstraints().apply {
            mandatory.add(MediaConstraints.KeyValuePair("googEchoCancellation", "true"))
            mandatory.add(MediaConstraints.KeyValuePair("googNoiseSuppression", "true"))
        }
        val track = f.createAudioTrack("mic", f.createAudioSource(audioConstraints))
        mic = track
        conn.addTransceiver(track, RtpTransceiver.RtpTransceiverInit(RtpTransceiver.RtpTransceiverDirection.SEND_RECV))
        conn.createDataChannel("lifepilot", DataChannel.Init())

        val offer = sdp { conn.createOffer(it, MediaConstraints()) }
        unit { conn.setLocalDescription(it, offer) }
        withTimeoutOrNull(3_000) { gathered.await() }   // like the browser: send what we have after 3 s

        val (answerSdp, answerType) = sendOffer(conn.localDescription.description)
        val answer = SessionDescription(SessionDescription.Type.fromCanonicalForm(answerType), answerSdp)
        unit { conn.setRemoteDescription(it, answer) }
    }

    fun setMuted(muted: Boolean) { mic?.setEnabled(!muted) }

    fun close() {
        pc?.close(); pc?.dispose(); pc = null
        mic?.dispose(); mic = null
        factory?.dispose(); factory = null
        adm?.release(); adm = null
    }

    private val observer = object : PeerConnection.Observer {
        override fun onIceGatheringChange(state: PeerConnection.IceGatheringState) {
            if (state == PeerConnection.IceGatheringState.COMPLETE) gathered.complete(Unit)
        }
        override fun onConnectionChange(newState: PeerConnection.PeerConnectionState) = onState(newState)
        override fun onSignalingChange(state: PeerConnection.SignalingState) {}
        override fun onIceConnectionChange(state: PeerConnection.IceConnectionState) {}
        override fun onIceConnectionReceivingChange(receiving: Boolean) {}
        override fun onIceCandidate(candidate: IceCandidate) {}
        override fun onIceCandidatesRemoved(candidates: Array<out IceCandidate>) {}
        override fun onAddStream(stream: MediaStream) {}
        override fun onRemoveStream(stream: MediaStream) {}
        override fun onDataChannel(channel: DataChannel) {}
        override fun onRenegotiationNeeded() {}
        override fun onAddTrack(receiver: RtpReceiver, streams: Array<out MediaStream>) {}
    }

    private suspend fun sdp(start: (SdpObserver) -> Unit): SessionDescription = suspendCoroutine { cont ->
        start(object : SdpObserver {
            override fun onCreateSuccess(desc: SessionDescription) = cont.resume(desc)
            override fun onCreateFailure(error: String) = cont.resumeWithException(IllegalStateException(error))
            override fun onSetSuccess() {}
            override fun onSetFailure(error: String) {}
        })
    }

    private suspend fun unit(start: (SdpObserver) -> Unit): Unit = suspendCoroutine { cont ->
        start(object : SdpObserver {
            override fun onCreateSuccess(desc: SessionDescription) {}
            override fun onCreateFailure(error: String) {}
            override fun onSetSuccess() = cont.resume(Unit)
            override fun onSetFailure(error: String) = cont.resumeWithException(IllegalStateException(error))
        })
    }

    companion object {
        @Volatile private var initialized = false
        private fun ensureInit(context: Context) {
            if (initialized) return
            synchronized(this) {
                if (!initialized) {
                    PeerConnectionFactory.initialize(
                        PeerConnectionFactory.InitializationOptions.builder(context).createInitializationOptions())
                    initialized = true
                }
            }
        }
    }
}
