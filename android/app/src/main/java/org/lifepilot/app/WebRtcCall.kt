package org.lifepilot.app

import android.content.Context
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONException
import org.json.JSONObject
import org.webrtc.AudioSource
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
import java.nio.ByteBuffer
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.coroutines.suspendCoroutine

/** One line to the LifePilot server: your voice there, its voice back, and small messages both ways for the screen. */
interface Wire {
    /** `sendOffer` takes this phone's offer to the server and brings back the answer: its text and its type. */
    suspend fun connect(muted: Boolean, sendOffer: suspend (String) -> Pair<String, String>)

    /** Sends a message, or keeps it until the line is open. */
    fun send(message: JSONObject)
    fun setMuted(muted: Boolean)
    fun close()
}

/**
 * The line over WebRTC. It connects the same way the talk page does: an offer with its addresses in it, the answer
 * back, then just talk.
 *
 * Use it from the main thread. `onState` and `onMessage` arrive on WebRTC's own thread.
 */
class WebRtcCall(
    context: Context,
    private val iceServers: List<String>,
    private val mine: Voice,
    private val theirs: Voice,
    private val onState: (PeerConnection.PeerConnectionState) -> Unit,
    private val onMessage: (JSONObject) -> Unit,
) : Wire {
    private val app = context.applicationContext
    private var factory: PeerConnectionFactory? = null
    private var adm: JavaAudioDeviceModule? = null
    private var pc: PeerConnection? = null
    private var source: AudioSource? = null
    private var mic: AudioTrack? = null
    private var channel: DataChannel? = null
    private val waiting = ArrayDeque<JSONObject>()        // said before the line was open
    private val gathered = CompletableDeferred<Unit>()

    override suspend fun connect(muted: Boolean, sendOffer: suspend (String) -> Pair<String, String>) {
        warmUp(app)
        adm = JavaAudioDeviceModule.builder(app)
            .setUseHardwareAcousticEchoCanceler(true)
            .setUseHardwareNoiseSuppressor(true)
            .setSamplesReadyCallback { mine.add(it.data, it.sampleRate, it.channelCount) }
            .setPlaybackSamplesReadyCallback { theirs.add(it.data, it.sampleRate, it.channelCount) }
            .createAudioDeviceModule()
        val f = PeerConnectionFactory.builder().setAudioDeviceModule(adm).createPeerConnectionFactory()
        factory = f
        val config = PeerConnection.RTCConfiguration(
            iceServers.map { PeerConnection.IceServer.builder(it).createIceServer() }).apply {
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
        }
        val conn = f.createPeerConnection(config, observer) ?: error("The phone couldn't start a voice line.")
        pc = conn

        val constraints = MediaConstraints().apply {
            mandatory.add(MediaConstraints.KeyValuePair("googEchoCancellation", "true"))
            mandatory.add(MediaConstraints.KeyValuePair("googNoiseSuppression", "true"))
        }
        source = f.createAudioSource(constraints)
        mic = f.createAudioTrack("mic", source).also { it.setEnabled(!muted) }
        conn.addTransceiver(mic, RtpTransceiver.RtpTransceiverInit(RtpTransceiver.RtpTransceiverDirection.SEND_RECV))
        channel = conn.createDataChannel("lifepilot", DataChannel.Init()).also { it.registerObserver(messages(it)) }

        val offer = sdp { conn.createOffer(it, MediaConstraints()) }
        unit { conn.setLocalDescription(it, offer) }
        withTimeoutOrNull(if (iceServers.isEmpty()) 500 else 2_000) { gathered.await() }

        val (answer, type) = sendOffer(conn.localDescription.description)
        if (pc == null) return                             // hung up while the server was answering
        unit { conn.setRemoteDescription(it, SessionDescription(SessionDescription.Type.fromCanonicalForm(type), answer)) }
    }

    override fun setMuted(muted: Boolean) { mic?.setEnabled(!muted) }

    @Synchronized
    override fun send(message: JSONObject) {
        val c = channel
        if (c != null && c.state() == DataChannel.State.OPEN) {
            c.send(DataChannel.Buffer(ByteBuffer.wrap(message.toString().toByteArray()), false))
        } else waiting.addLast(message)
    }

    @Synchronized
    private fun flush() {
        while (waiting.isNotEmpty()) send(waiting.removeFirst())
    }

    override fun close() {
        val c = synchronized(this) { channel.also { channel = null } }
        c?.unregisterObserver(); c?.dispose()
        pc?.let { pc = null; it.close(); it.dispose() }
        mic?.dispose(); mic = null
        source?.dispose(); source = null
        factory?.dispose(); factory = null
        adm?.release(); adm = null
    }

    private fun messages(on: DataChannel) = object : DataChannel.Observer {
        override fun onBufferedAmountChange(previous: Long) {}
        override fun onStateChange() { if (on.state() == DataChannel.State.OPEN) flush() }
        override fun onMessage(buffer: DataChannel.Buffer) {
            if (buffer.binary) return
            val bytes = ByteArray(buffer.data.remaining()).also { buffer.data.get(it) }
            val message = try { JSONObject(String(bytes)) } catch (_: JSONException) { return }
            onMessage(message)
        }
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
        @Volatile private var ready = false

        /** Loads the voice library, which takes a moment the first time. Do it early and the first tap is quick. */
        fun warmUp(context: Context) {
            if (ready) return
            synchronized(this) {
                if (ready) return
                PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions
                    .builder(context.applicationContext).createInitializationOptions())
                ready = true
            }
        }
    }
}
