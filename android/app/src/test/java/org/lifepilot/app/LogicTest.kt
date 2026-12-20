package org.lifepilot.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.ZoneId

class LogicTest {
    @Test fun httpsIsAlwaysAccepted() {
        assertEquals("https://lp.example.ts.net", Logic.checkServerUrl(" https://lp.example.ts.net/ ").getOrThrow())
    }

    @Test fun plainHttpOnlyOnPrivateAndTailscaleAddresses() {
        assertTrue(Logic.checkServerUrl("http://192.168.1.20:8787").isSuccess)
        assertTrue(Logic.checkServerUrl("http://100.101.102.103:8787").isSuccess)
        assertTrue(Logic.checkServerUrl("http://10.0.2.2:8787").isSuccess)
        assertFalse(Logic.checkServerUrl("http://203.0.113.5:8787").isSuccess)
        assertFalse(Logic.checkServerUrl("http://lifepilot.example.com").isSuccess)
        assertFalse(Logic.checkServerUrl("ftp://192.168.1.2").isSuccess)
        assertFalse(Logic.checkServerUrl("").isSuccess)
    }

    @Test fun parsesServerTimesWithAndWithoutOffset() {
        val ist = ZoneId.of("Asia/Kolkata")
        assertEquals(Instant.parse("2026-12-20T04:30:00Z"), Logic.parseTime("2026-12-20T10:00:00", ist))
        assertEquals(Instant.parse("2026-12-20T04:30:00Z"), Logic.parseTime("2026-12-20T10:00:00+05:30", ist))
        assertNull(Logic.parseTime("soon", ist))
    }

    @Test fun backupAlarmsRingAfterTheServerAndSkipThePast() {
        val now = Instant.parse("2026-12-20T10:00:00Z")
        val plan = Logic.backupAlarms(listOf(
            Logic.Followup(1, "late", now.plusSeconds(3600)),
            Logic.Followup(2, "past", now.minusSeconds(600)),
            Logic.Followup(3, "soon", now.plusSeconds(60)),
            Logic.Followup(4, "next week", now.plusSeconds(7 * 86400)),
        ), now)
        assertEquals(listOf(3L, 1L), plan.map { it.first.id })
        assertEquals(now.plusSeconds(60 + Logic.BACKUP_GRACE_SECONDS), plan[0].second)
    }
}
