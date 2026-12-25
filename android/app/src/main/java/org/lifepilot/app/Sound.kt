package org.lifepilot.app

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Build
import android.os.Handler
import android.os.Looper
import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.min
import kotlin.math.sin

/**
 * The phone's sound while you talk: music waits, your headset is used when one is connected and the loudspeaker when
 * not. `taken` is called when something else needs the sound, like a phone call.
 */
class Sound(context: Context, private val taken: () -> Unit) {
    private val am = context.getSystemService(AudioManager::class.java)
    private var focus: AudioFocusRequest? = null
    private var speaker = true
    private var on = false

    private val changes = object : AudioDeviceCallback() {        // a headset was put on, or taken off
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) = route()
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = route()
    }

    /** `alone`: unless this is a call that Android knows of (KnownCall.kt), which quiets the rest itself. */
    fun start(alone: Boolean) {
        on = true
        speaker = true
        if (alone) hold()
        am.mode = AudioManager.MODE_IN_COMMUNICATION
        am.registerAudioDeviceCallback(changes, Handler(Looper.getMainLooper()))
        route()
    }

    fun hold() {
        if (!on || focus != null) return
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener({
                if (it == AudioManager.AUDIOFOCUS_LOSS || it == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) taken()
            }, Handler(Looper.getMainLooper())).build()
        am.requestAudioFocus(request)
        focus = request
    }

    fun speaker(loud: Boolean) { speaker = loud; route() }

    private fun route() {
        if (!on) return
        val headset: Boolean
        if (Build.VERSION.SDK_INT >= 31) {
            val all = am.availableCommunicationDevices
            val worn = all.firstOrNull { it.type in HEADSETS }
            headset = worn != null
            val built = if (speaker) AudioDeviceInfo.TYPE_BUILTIN_SPEAKER else AudioDeviceInfo.TYPE_BUILTIN_EARPIECE
            (worn ?: all.firstOrNull { it.type == built })?.let { if (am.communicationDevice?.id != it.id) am.setCommunicationDevice(it) }
        } else {
            val types = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).map { it.type }
            val wireless = AudioDeviceInfo.TYPE_BLUETOOTH_SCO in types && am.isBluetoothScoAvailableOffCall
            headset = wireless || types.any { it in HEADSETS }
            @Suppress("DEPRECATION")
            if (wireless && !am.isBluetoothScoOn) { am.startBluetoothSco(); am.isBluetoothScoOn = true }
            @Suppress("DEPRECATION")
            am.isSpeakerphoneOn = speaker && !headset
        }
        Line.change { it.copy(headset = headset, speaker = speaker) }
    }

    fun stop() {
        if (!on) return
        on = false
        am.unregisterAudioDeviceCallback(changes)
        if (Build.VERSION.SDK_INT >= 31) am.clearCommunicationDevice()
        else {
            @Suppress("DEPRECATION")
            if (am.isBluetoothScoOn) { am.isBluetoothScoOn = false; am.stopBluetoothSco() }
            @Suppress("DEPRECATION")
            am.isSpeakerphoneOn = false
        }
        am.mode = AudioManager.MODE_NORMAL
        focus?.let { am.abandonAudioFocusRequest(it) }
        focus = null
    }

    companion object {
        private val HEADSETS = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_WIRED_HEADSET,
            AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID,
            26 /* TYPE_BLE_HEADSET, from Android 12 */)
        private const val RATE = 44_100

        /** Two soft notes when it can hear you, and two when it stops, so you needn't look. Quiet on a silent phone. */
        fun chime(listening: Boolean) = try { play(if (listening) listOf(494, 660) else listOf(660, 494)) } catch (_: Exception) { }

        private fun play(notes: List<Int>) {
            val gap = RATE * 9 / 100
            val long = RATE * 18 / 100
            val sound = ShortArray(gap * (notes.size - 1) + long)
            notes.forEachIndexed { n, hz ->
                for (i in 0 until long) {
                    val t = i / RATE.toDouble()
                    val loud = 0.11 * min(1.0, t / 0.012) * exp(-t * 22)
                    val at = n * gap + i
                    sound[at] = (sound[at] + sin(2 * PI * hz * t) * loud * Short.MAX_VALUE).toInt().toShort()
                }
            }
            val track = AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(sound.size * 2).build()
            track.write(sound, 0, sound.size)
            track.play()
            Handler(Looper.getMainLooper()).postDelayed({ track.release() }, 600)
        }
    }
}
