package org.lifepilot.app

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * How loud each part of a voice is right now, for the ring on the talk screen.
 *
 * The sound thread only drops samples in. The sums are done when the screen draws, so nothing is worked out while
 * nobody is looking.
 */
class Voice {
    private val recent = FloatArray(SIZE)
    private var at = 0
    private var rate = 48_000
    private val re = FloatArray(SIZE)
    private val im = FloatArray(SIZE)
    private val power = FloatArray(SIZE / 2)

    /** 16-bit sound as it's recorded or played. */
    @Synchronized
    fun add(pcm: ByteArray, sampleRate: Int, channels: Int) {
        rate = sampleRate
        var i = 0
        while (i + 1 < pcm.size) {
            recent[at] = ((pcm[i].toInt() and 0xff) or (pcm[i + 1].toInt() shl 8)) / 32768f
            at = (at + 1) % SIZE
            i += 2 * max(1, channels)
        }
    }

    @Synchronized
    fun clear() { recent.fill(0f) }

    @Synchronized
    private fun latest(into: FloatArray) { for (i in 0 until SIZE) into[i] = recent[(at + i) % SIZE] }

    /** Moves `level` (low notes first, 0 to 1) towards what's heard now: quick to rise, slow to fall. */
    fun into(level: FloatArray) {
        latest(re)                                  // the sums come after, so the sound never waits for the screen
        for (i in 0 until SIZE) { re[i] *= WINDOW[i]; im[i] = 0f }
        fft(re, im)
        for (k in power.indices) power[k] = power[k] * 0.6f + sqrt(re[k] * re[k] + im[k] * im[k]) / SIZE * 0.4f
        val hz = rate.toFloat() / SIZE
        for (i in level.indices) {
            val f = LOW * (HIGH / LOW).pow(i / (level.size - 1f)) / hz
            val k = min(floor(f).toInt(), power.size - 2)
            val here = power[k] + (power[k + 1] - power[k]) * (f - k)
            val loud = max(0f, (min(1f, max(0f, (20 * log10(here + 1e-9f) + 100) / 70)) - 0.22f) / 0.78f)
            level[i] += (loud - level[i]) * if (loud > level[i]) 0.5f else 0.16f
        }
    }

    companion object {
        private const val SIZE = 1024
        private const val LOW = 90f
        private const val HIGH = 3600f
        private val WINDOW = FloatArray(SIZE) {
            (0.42 - 0.5 * cos(2 * PI * it / SIZE) + 0.08 * cos(4 * PI * it / SIZE)).toFloat()
        }

        /** In place, for a power of two. */
        fun fft(re: FloatArray, im: FloatArray) {
            val n = re.size
            var j = 0
            for (i in 1 until n) {
                var bit = n shr 1
                while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
                j = j xor bit
                if (i < j) { val r = re[i]; re[i] = re[j]; re[j] = r; val m = im[i]; im[i] = im[j]; im[j] = m }
            }
            var len = 2
            while (len <= n) {
                val angle = -2 * PI / len
                for (k in 0 until len / 2) {
                    val c = cos(angle * k).toFloat()
                    val s = sin(angle * k).toFloat()
                    var i = k
                    while (i < n) {
                        val o = i + len / 2
                        val r = re[o] * c - im[o] * s
                        val m = re[o] * s + im[o] * c
                        re[o] = re[i] - r; im[o] = im[i] - m
                        re[i] += r; im[i] += m
                        i += len
                    }
                }
                len *= 2
            }
        }
    }
}
