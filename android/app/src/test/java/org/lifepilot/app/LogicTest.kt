package org.lifepilot.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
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

    @Test fun aServerAddressCanBePastedOrTypedShort() {
        assertEquals("https://pc.tail1.ts.net", Logic.checkServerUrl("pc.tail1.ts.net").getOrThrow())
        assertEquals("https://pc.tail1.ts.net", Logic.checkServerUrl("https://PC.tail1.ts.net/talk").getOrThrow())
        assertEquals("http://192.168.1.20:8787", Logic.checkServerUrl("http://192.168.1.20:8787/").getOrThrow())
        assertFalse(Logic.checkServerUrl("laptop").isSuccess)
        assertFalse(Logic.checkServerUrl("my laptop").isSuccess)
    }

    @Test fun pageAddressesCarryWhatThePageNeedsInTheFragmentOnly() {
        assertEquals("https://pc.tail.ts.net/chat#token=abc-_1", Logic.pageUrl("https://pc.tail.ts.net/", "/chat", "abc-_1"))
        assertEquals("https://pc.tail.ts.net/chat", Logic.pageUrl("https://pc.tail.ts.net", "chat", ""))
        assertEquals("https://pc.tail.ts.net/apps#google&token=t&device=android-1&can=open_app%2Cplay",
            Logic.pageUrl("https://pc.tail.ts.net", "/apps#google", "t", "android-1", listOf("open_app", "play")))
    }

    @Test fun onlyWebPagesAndOwnPagesAreLinkedTo() {
        for (good in listOf("https://a.example", "http://a.example", "/chat")) assertTrue(good, Logic.canLinkTo(good))
        for (bad in listOf("javascript:alert(1)", "//evil.example", "file:///sdcard/x", "intent://x", "")) assertFalse(bad, Logic.canLinkTo(bad))
    }

    @Test fun readsTheRingingCallFromTheFragment() {
        val p = Logic.fragmentParams("answer=call-7&reason=Gym%20at%206%20%26%20water")
        assertEquals("call-7", p["answer"])
        assertEquals("Gym at 6 & water", p["reason"])
        assertTrue(Logic.fragmentParams(null).isEmpty())
        assertTrue(Logic.fragmentParams("=x&junk").isEmpty())
    }

    @Test fun onlyBankAlertsLeaveThePhone() {
        listOf(
            "Sent Rs.55.00\nFrom HDFC Bank A/C *5678\nTo RAJU TEA\nOn 20/12/26\nRef 434512345111\nNot You? Call 18002586161",
            "Dear UPI user A/C X1234 debited by 240.0 on date 18Dec26 trf to SHARMA KIRANA Refno 434512345678 -SBI",
            "Rs 250.00 spent on HDFC Bank Card XX1234 at SWIGGY on 2026-12-20:13:05:11. Never share your OTP.",
            "ICICI Bank Acct XX123 debited for Rs 240.00 on 18-Dec-26; SHARMA credited. UPI:434512345678.",
            "Credit Alert! Rs.500.00 credited to HDFC Bank A/c XX5678 on 20-12-26 from VPA asha@okaxis",
        ).forEach { assertTrue(it, Logic.looksLikeBankAlert(it)) }
        listOf(
            "123456 is your OTP for a transaction of Rs 500 at AMAZON on card XX1234",
            "OTP for txn of Rs 500 at AMAZON on card XX1234 is 482913. Never share it.",
            "Your verification code is 4821. Rs 1 will be debited from your account to check it",
            "See you at 5? I paid for the tickets",
            "Mom: send the 500 when you can",
            "Flat 50% off today only!",
        ).forEach { assertFalse(it, Logic.looksLikeBankAlert(it)) }
    }

    @Test fun theSameMessageHasTheSameKey() {
        val at = 1_766_219_400_000L
        val a = Logic.messageKey("AD-HDFCBK", "Sent Rs.55.00 To RAJU TEA", at)
        assertEquals(a, Logic.messageKey("AD-HDFCBK", "Sent Rs.55.00 To RAJU TEA ", at + 20_000))
        assertNotEquals(a, Logic.messageKey("AD-HDFCBK", "Sent Rs.55.00 To RAJU TEA", at + 5 * 60_000))
        assertNotEquals(a, Logic.messageKey("AD-HDFCBK", "Sent Rs.56.00 To RAJU TEA", at))
    }
}
