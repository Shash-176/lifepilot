package org.lifepilot.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

/** The port of the feature front end against the original's own numbers (pymicro-features 2.0.2, on the same sound). */
class FeaturesTest {
    /** A second of noise and a rising tone, now loud, now quiet. */
    private fun sound(): ShortArray {
        var x = 1L
        return ShortArray(16_000) { i ->
            x = (x * 1103515245 + 12345) % 2147483648
            val t = i / 16000.0
            val loud = if ((i / 4000) % 3 != 0) 9000 else 300
            ((x shr 16) % 2001 - 1000 + loud * sin(2 * PI * (200 + 1500 * t) * t)).toInt().toShort()
        }
    }

    @Test fun theSameNumbersAsTheOriginal() {
        val expected = javaClass.getResource("/features.txt")!!.readText().trim().lines()
        val sound = sound()
        val features = Features()
        val got = (0 until 100).mapNotNull { features.add(sound, it * Features.STEP) }.map { row -> row.map { (it / 0.0390625f).toInt() } }
        assertEquals(expected.size, got.size)
        expected.forEachIndexed { i, line -> assertEquals("at ${i * 10} ms", line, got[i].joinToString(" ")) }
    }

    @Test fun startingOver() {
        val sound = sound()
        val features = Features()
        val first = (0 until 10).map { features.add(sound, it * Features.STEP)?.toList() }
        assertNull("30 ms have to come in first", first[1])
        features.reset()
        assertEquals(first, (0 until 10).map { features.add(sound, it * Features.STEP)?.toList() })
    }
}
