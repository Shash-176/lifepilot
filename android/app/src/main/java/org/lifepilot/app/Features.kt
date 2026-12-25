package org.lifepilot.app

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Sound as a wake-word model hears it: every 10 ms, how strong 40 bands of the voice are, with steady noise taken out.
 *
 * A port of TensorFlow's audio microfrontend (Apache 2.0, © The TensorFlow Authors) and the parts of KISS FFT it uses
 * (BSD 3-Clause, © Mark Borgerding). The models were trained on exactly these whole numbers, so the sums here round
 * and overflow the same way the originals do. Don't tidy them up: FeaturesTest compares the two.
 */
class Features {
    private val heard = ShortArray(WINDOW)
    private var filled = 0
    private val real = IntArray(FFT / 2 + 1)
    private val imag = IntArray(FFT / 2 + 1)
    private val re = IntArray(FFT / 2)
    private val im = IntArray(FFT / 2)
    private val input = IntArray(FFT)
    private val signal = LongArray(BANDS)
    private val noise = LongArray(BANDS)

    fun reset() { filled = 0; noise.fill(0) }

    /** Takes the next STEP samples (16 kHz). Returns the bands, or null until there's enough sound for them. */
    fun add(samples: ShortArray, from: Int = 0): FloatArray? {
        samples.copyInto(heard, filled, from, from + STEP)
        filled += STEP
        if (filled < WINDOW) return null
        val shift = window()
        heard.copyInto(heard, 0, STEP, WINDOW)
        filled -= STEP
        fft()
        bands(shift)
        quieten()
        return FloatArray(BANDS) { min(log(shrink((signal[it] * gain(noise[it])) shr SNR_SHIFT) shl CORRECTION), 0xffff) * SCALE }
    }

    /** Fades both ends of the stretch and makes it as loud as 16 bits hold. Returns by how much, as a shift. */
    private fun window(): Int {
        var most = 0
        for (i in 0 until WINDOW) {
            input[i] = (heard[i] * FADE[i]) shr 12
            most = max(most, abs(input[i]))
        }
        val shift = 15 - bits(most.toLong())
        for (i in 0 until WINDOW) input[i] = (input[i] shl shift).toShort().toInt()
        input.fill(0, WINDOW, FFT)
        return shift
    }

    // ------------------------------------------------------------ the FFT, in 16-bit whole numbers
    private fun fft() {
        val n = FFT / 2                             // the even samples are the real half, the odd ones the imaginary
        work(0, 0, 1, n / 4)
        val r0 = half(re[0])
        val i0 = half(im[0])
        real[0] = short(r0 + i0); imag[0] = 0
        real[n] = short(r0 - i0); imag[n] = 0
        for (k in 1..n / 2) {
            val ar = half(re[k]); val ai = half(im[k])
            val br = half(re[n - k]); val bi = half(short(-im[n - k]))
            val sr = short(ar + br); val si = short(ai + bi)
            val dr = short(ar - br); val di = short(ai - bi)
            val tr = round(dr * SPLIT_R[k - 1] - di * SPLIT_I[k - 1])
            val ti = round(dr * SPLIT_I[k - 1] + di * SPLIT_R[k - 1])
            real[k] = short((sr + tr) shr 1); imag[k] = short((si + ti) shr 1)
            real[n - k] = short((sr - tr) shr 1); imag[n - k] = short((ti - si) shr 1)
        }
    }

    private fun work(out: Int, from: Int, stride: Int, m: Int) {
        for (k in 0 until 4) {
            if (m == 1) { re[out + k] = input[2 * (from + k * stride)]; im[out + k] = input[2 * (from + k * stride) + 1] }
            else work(out + k * m, from + k * stride, stride * 4, m / 4)
        }
        for (k in 0 until m) {
            val a = out + k; val b = a + m; val c = b + m; val d = c + m
            for (i in intArrayOf(a, b, c, d)) { re[i] = quarter(re[i]); im[i] = quarter(im[i]) }
            val t1 = k * stride; val t2 = 2 * t1; val t3 = 3 * t1
            val br = round(re[b] * TURN_R[t1] - im[b] * TURN_I[t1]); val bi = round(re[b] * TURN_I[t1] + im[b] * TURN_R[t1])
            val cr = round(re[c] * TURN_R[t2] - im[c] * TURN_I[t2]); val ci = round(re[c] * TURN_I[t2] + im[c] * TURN_R[t2])
            val dr = round(re[d] * TURN_R[t3] - im[d] * TURN_I[t3]); val di = round(re[d] * TURN_I[t3] + im[d] * TURN_R[t3])
            val er = short(re[a] - cr); val ei = short(im[a] - ci)
            val fr = short(re[a] + cr); val fi = short(im[a] + ci)
            val gr = short(br + dr); val gi = short(bi + di)
            val hr = short(br - dr); val hi = short(bi - di)
            re[a] = short(fr + gr); im[a] = short(fi + gi)
            re[c] = short(fr - gr); im[c] = short(fi - gi)
            re[b] = short(er + hi); im[b] = short(ei - hr)
            re[d] = short(er - hi); im[d] = short(ei + hr)
        }
    }

    // ------------------------------------------------------------ from tones to bands
    private fun bands(shift: Int) {
        var own = 0L
        for (band in 0..BANDS) {
            var next = 0L                           // what falls between two bands counts partly towards each
            for (k in EDGES[band] until EDGES[band + 1]) {
                val power = (real[k] * real[k] + imag[k] * imag[k]).toLong()
                own += WEIGHT[k] * power
                next += REST[k] * power
            }
            if (band > 0) signal[band - 1] = root(own) shr shift
            own = next
        }
    }

    /** Takes away the noise that's always there. */
    private fun quieten() {
        for (i in 0 until BANDS) {
            val smooth = if (i % 2 == 0) 409L else 983L
            val up = (signal[i] shl SMOOTHING) and 0xffffffffL
            noise[i] = ((up * smooth + noise[i] * (16384 - smooth)) shr 14) and 0xffffffffL
            signal[i] = max((up - min(noise[i], up)) shr SMOOTHING, (signal[i] * 819) shr 14)
        }
    }

    /** The more noise in a band, the less it's turned up. */
    private fun gain(x: Long): Long {
        if (x <= 2) return GAIN[x.toInt()].toLong()
        val size = bits(x)
        val at = 4 * size - 6
        val part = ((if (size < 11) x shl (11 - size) else x shr (size - 11)) and 0x3ff).toInt()
        val curve = (((GAIN[at + 2] * part) shr 5) + (GAIN[at + 1] shl 5)) * part
        return short(((curve + (1 shl 14)) shr 15) + GAIN[at]).toLong()
    }

    private fun shrink(snr: Long): Long {
        val x = snr and 0xffffffffL
        return if (x < 8192) (x * x) shr 20 else (x shr 6) - 64
    }

    companion object {
        /** Samples in 10 ms at 16 kHz. */
        const val STEP = 160
        const val BANDS = 40
        private const val WINDOW = 480
        private const val FFT = 512
        private const val SMOOTHING = 10
        private const val CORRECTION = 3
        private const val SNR_SHIFT = 6
        private const val SCALE = 0.0390625f

        private fun short(x: Int) = x.toShort().toInt()
        private fun round(x: Int) = short((x + (1 shl 14)) shr 15)
        private fun half(x: Int) = round(x * (32767 / 2))
        private fun quarter(x: Int) = round(x * (32767 / 4))
        private fun bits(x: Long) = 64 - x.countLeadingZeroBits()

        private val FADE = IntArray(WINDOW) {
            floor((0.5f - 0.5f * cos(PI.toFloat() * 2f / WINDOW * (it + 0.5f))) * 4096 + 0.5f).toInt()
        }

        private fun turn(phase: Double, of: (Double) -> Double) = short(floor(0.5 + 32767 * of(phase)).toInt())
        private val TURN_R = IntArray(FFT / 2) { turn(-2 * PI * it / (FFT / 2), ::cos) }
        private val TURN_I = IntArray(FFT / 2) { turn(-2 * PI * it / (FFT / 2), ::sin) }
        private val SPLIT_R = IntArray(FFT / 4) { turn(-PI * ((it + 1.0) / (FFT / 2) + 0.5), ::cos) }
        private val SPLIT_I = IntArray(FFT / 4) { turn(-PI * ((it + 1.0) / (FFT / 2) + 0.5), ::sin) }

        // Bands are spaced the way ears hear them, from 125 to 7500 Hz.
        private const val HZ_PER_TONE = 31.25f
        private fun mel(hz: Float) = 1127f * ln(1.0 + hz / 700f).toFloat()
        private val CENTRE = FloatArray(BANDS + 1) { mel(125f) + (mel(7500f) - mel(125f)) / (BANDS + 1) * (it + 1) }
        private val EDGES = IntArray(BANDS + 2).also {
            it[0] = (1.5f + 125f / HZ_PER_TONE).toInt()
            for (band in 0..BANDS) {
                var k = it[band]
                while (mel(k * HZ_PER_TONE) <= CENTRE[band]) k++
                it[band + 1] = k
            }
        }
        private val SHARE = FloatArray(FFT / 2 + 1).also {
            for (band in 0..BANDS) for (k in EDGES[band] until EDGES[band + 1]) {
                it[k] = (CENTRE[band] - mel(k * HZ_PER_TONE)) / (CENTRE[band] - if (band == 0) mel(125f) else CENTRE[band - 1])
            }
        }
        private val WEIGHT = LongArray(FFT / 2 + 1) { floor(SHARE[it] * 4096 + 0.5f).toLong() }
        private val REST = LongArray(FFT / 2 + 1) { floor((1f - SHARE[it]) * 4096 + 0.5f).toLong() }

        private val GAIN = IntArray(4 * 32 - 3).also {
            fun at(x: Long) = min(2097152f * (x.toFloat() / 128 + 80f).pow(-0.95f) + 0.5f, 32767f).toInt()
            it[0] = at(0); it[1] = at(1)
            for (size in 2..32) {
                val x = 1L shl (size - 1)
                val low = at(x)
                val middle = at(x + x / 2) - low
                val high = at(if (size == 32) 2 * x - 1 else 2 * x) - low
                val slope = 4 * middle - high
                it[4 * size - 6] = low; it[4 * size - 5] = short(slope); it[4 * size - 4] = short(high - slope)
            }
        }

        /** The nearest whole square root. */
        private fun root(x: Long): Long {
            var r = sqrt(x.toDouble()).toLong()
            while (r * r > x) r--
            while ((r + 1) * (r + 1) <= x) r++
            return if (x - r * r > r && !(x ushr 32 == 0L && r == 0xffffL)) r + 1 else r
        }

        /** 64 times the natural logarithm. */
        private fun log(value: Long): Int {
            val x = value and 0xffffffffL
            if (x <= 1) return 0
            val whole = bits(x) - 1
            val past = x - (1L shl whole)
            val part = (if (whole < 16) past shl (16 - whole) else past shr (whole - 16)).toInt()
            val at = part shr 9
            val log2 = (whole.toLong() shl 16) + part + CURVE[at] + (((CURVE[at + 1] - CURVE[at]) * (part - (at shl 9))) shr 16)
            val natural = (45426L * log2 + 32768) shr 16
            return (((natural shl 6) + 32768) shr 16).toInt()
        }

        private val CURVE = intArrayOf(
            0, 224, 442, 654, 861, 1063, 1259, 1450, 1636, 1817, 1992, 2163, 2329, 2490, 2646, 2797, 2944, 3087, 3224, 3358,
            3487, 3611, 3732, 3848, 3960, 4068, 4172, 4272, 4368, 4460, 4549, 4633, 4714, 4791, 4864, 4934, 5001, 5063, 5123,
            5178, 5231, 5280, 5326, 5368, 5408, 5444, 5477, 5507, 5533, 5557, 5578, 5595, 5610, 5622, 5631, 5637, 5640, 5641,
            5638, 5633, 5626, 5615, 5602, 5586, 5568, 5547, 5524, 5498, 5470, 5439, 5406, 5370, 5332, 5291, 5249, 5203, 5156,
            5106, 5054, 5000, 4944, 4885, 4825, 4762, 4697, 4630, 4561, 4490, 4416, 4341, 4264, 4184, 4103, 4020, 3935, 3848,
            3759, 3668, 3575, 3481, 3384, 3286, 3186, 3084, 2981, 2875, 2768, 2659, 2549, 2437, 2323, 2207, 2090, 1971, 1851,
            1729, 1605, 1480, 1353, 1224, 1094, 963, 830, 695, 559, 421, 282, 142, 0, 0)
    }
}
