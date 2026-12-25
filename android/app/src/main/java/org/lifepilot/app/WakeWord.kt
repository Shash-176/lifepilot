package org.lifepilot.app

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import org.tensorflow.lite.Interpreter
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread
import kotlin.math.max
import kotlin.math.round

/**
 * Listens for "Hey Jarvis". Sound goes through a small model on this phone and is gone again: nothing is kept or sent.
 *
 * `heard` is called from the listening thread. One object listens once: start it, stop it, and make a new one for the
 * next time.
 */
open class WakeWord(private val context: Context, private val heard: () -> Unit) {
    @Volatile private var on = true

    open fun start() {
        thread(name = "wake-word") {
            while (on) try { listen() } catch (e: Exception) {
                Log.w(TAG, "the microphone stopped, trying again shortly", e)
                for (i in 0 until 50) if (on) Thread.sleep(100)
            }
        }
    }

    open fun stop() { on = false }

    @SuppressLint("MissingPermission")          // TalkService only starts this once the microphone is allowed
    private fun listen() {
        val least = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val mic = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, max(least, RATE))
        try {
            Ear(Ear.model(context)).use { ear ->
                mic.startRecording()
                val sound = ShortArray(RATE / 10)
                while (on) {
                    val got = mic.read(sound, 0, sound.size)
                    if (got < 0) error("AudioRecord said $got")
                    if (got == sound.size && ear.hears(sound) && on) heard()
                }
            }
        } finally { mic.release() }
    }

    private companion object {
        const val TAG = "LifePilotWake"
        const val RATE = 16_000
    }
}

/**
 * Knows "Hey Jarvis" when it hears it. The model is microWakeWord's hey_jarvis, version 2 (Apache 2.0, © Kevin Ahrendt).
 * It's made for little smart speakers, so a phone hardly notices it.
 */
class Ear(model: ByteBuffer) : AutoCloseable {
    private val net = Interpreter(model, Interpreter.Options().setNumThreads(1))
    private val features = Features()
    private val takes = net.getInputTensor(0).quantizationParams()
    private val gives = net.getOutputTensor(0).quantizationParams()
    private val input = ByteBuffer.allocateDirect(net.getInputTensor(0).numBytes())
    private val output = ByteBuffer.allocateDirect(1)
    private val likely = FloatArray(LAST)
    private var at = 0
    private var skip = SETTLE

    /** Takes sound at 16 kHz, in whole steps of 10 ms. True when the name was just said. */
    fun hears(sound: ShortArray): Boolean {
        var yes = false
        for (from in 0..sound.size - Features.STEP step Features.STEP) {
            val bands = features.add(sound, from) ?: continue
            for (b in bands) input.put(round(b / takes.scale + takes.zeroPoint).toInt().coerceIn(-128, 127).toByte())
            if (input.hasRemaining()) continue
            input.rewind(); output.rewind()
            net.run(input, output)
            input.clear()
            likely[at] = ((output.get(0).toInt() and 0xff) - gives.zeroPoint) * gives.scale
            at = (at + 1) % LAST
            if (skip > 0) { skip--; continue }
            if (likely.average() > SURE) { yes = true; likely.fill(0f); skip = SETTLE }
        }
        return yes
    }

    override fun close() = net.close()

    companion object {
        private const val LAST = 5                  // how many answers in a row count together
        private const val SURE = 0.97               // the cut-off its maker chose
        private const val SETTLE = 33               // ignore the first second, and the second after it heard the name

        fun model(context: Context): ByteBuffer = context.assets.open("hey_jarvis.tflite").use { it.readBytes() }
            .let { ByteBuffer.allocateDirect(it.size).order(ByteOrder.nativeOrder()).apply { put(it); rewind() } }
    }
}
