package org.lifepilot.app

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** The "Hey Jarvis" model on a real phone or emulator, with two of Flite's free voices saying it, and other words. */
@RunWith(AndroidJUnit4::class)
class EarTest {
    private val here = InstrumentationRegistry.getInstrumentation()

    /** How often it hears its name in a recording with two quiet seconds around it. */
    private fun heard(name: String): Int {
        val bytes = here.context.assets.open("$name.pcm").use { it.readBytes() }
        val spoken = ShortArray(bytes.size / 2).also { ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(it) }
        val sound = ShortArray((spoken.size / 1600 + 41) * 1600).also { spoken.copyInto(it, 32_000) }
        return Ear(Ear.model(here.targetContext)).use { ear ->
            (sound.indices step 1600).count { ear.hears(sound.copyOfRange(it, it + 1600)) }
        }
    }

    @Test fun hearsItsNameOnce() {
        assertEquals(1, heard("hey_jarvis_slt"))
        assertEquals(1, heard("hey_jarvis_rms"))
    }

    @Test fun ignoresOtherWords() = assertEquals(0, heard("other_words"))
}
