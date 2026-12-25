package org.lifepilot.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MatchTest {
    private fun best(said: String, vararg all: String) = Match.best(said, all.toList()) { it }

    @Test fun aFirstNameFindsThePerson() {
        assertEquals(listOf("Riya Sharma"), best("Riya", "Riya Sharma", "Priya Nair", "Rahul"))
        assertEquals(listOf("Dr. Meera Iyer"), best("doctor Meera".removePrefix("doctor "), "Dr. Meera Iyer", "Meena"))
        assertEquals(listOf("José Álvarez"), best("jose alvarez", "José Álvarez", "Joseph"))
        assertEquals(listOf("रिया शर्मा"), best("रिया", "रिया शर्मा", "राहुल"))
    }

    @Test fun severalPeopleWithTheNameAreAllReturned() {
        assertEquals(listOf("Riya Sharma", "Riya Patel"), best("riya", "Riya Sharma", "Riya Patel", "Priya"))
        assertEquals("the exact name wins", listOf("Riya"), best("riya", "Riya Sharma", "Riya", "Riya Patel"))
        assertEquals(listOf("Riya Office"), best("Riya from office", "Riya", "Riya Office"))
    }

    @Test fun namesThatSoundAlikeAreFound() {
        for ((said, name) in listOf("Shriya" to "Shreya Rao", "Wivek" to "Vivek", "Rohit" to "Rohith K", "Aisha" to "Ayesha Khan",
            "Puja" to "Pooja", "Lakshmi" to "Laxmi aunty", "Gautam" to "Gowtham", "Siddharth" to "Sidharth", "Deepak" to "Dipak")) {
            assertEquals("$said for $name", listOf(name), best(said, name, "Zubin", "Anil Kumar"))
        }
    }

    @Test fun aSpellingSlipIsForgivenButAnotherNameIsNot() {
        assertEquals(listOf("Muhammad Ali"), best("Mohammed", "Muhammad Ali", "Manish"))
        for ((said, name) in listOf("Riya" to "Priya", "Ram" to "Rao", "Anil" to "Sunil", "Asha" to "Usha")) {
            assertEquals("$said is not $name", emptyList<String>(), best(said, name))
        }
        assertEquals(emptyList<String>(), best("", "Riya"))
        assertEquals(emptyList<String>(), best("Riya"))
    }

    @Test fun familyWordsFindWhatYouCallThem() {
        assertEquals(listOf("Mummy ❤️"), best("mom", "Mummy ❤️", "Mohan", "Papa"))
        assertEquals(listOf("Papa"), best("my dad", "Mummy", "Papa"))
        assertEquals(listOf("Amma New"), best("mom", "Amma New", "Sam"))
    }

    @Test fun appsAreFoundTheWayPeopleSayThem() {
        val apps = arrayOf("YouTube", "YouTube Music", "Maps", "Instagram", "WhatsApp", "WhatsApp Business", "GPay", "Clock", "Play Store", "Photos")
        assertEquals(listOf("YouTube"), best("you tube", *apps))
        assertEquals(listOf("YouTube Music"), best("yt music", *apps))
        assertEquals(listOf("Maps"), best("Google Maps", *apps))
        assertEquals(listOf("Instagram"), best("insta", *apps))
        assertEquals(listOf("WhatsApp"), best("whatsapp", *apps))
        assertEquals(listOf("GPay"), best("Google Pay", *apps))
        assertEquals(listOf("Photos"), best("gallery", *apps))
        assertEquals(listOf("Clock"), best("the clock app", *apps))
        assertEquals(emptyList<String>(), best("Netflix", *apps))
    }

    @Test fun numbersAreToldFromNames() {
        for (n in listOf("+91 98765 43210", "9876543210", "080-1234 5678", "112")) assertTrue(n, Match.isNumber(n))
        for (n in listOf("Riya", "Rahul 2", "2", "")) assertFalse(n, Match.isNumber(n))
        assertEquals("+919876543210", Match.digits("+91 98765-43210"))
    }

    @Test fun aNameHeardWrongHasAFewNearOnes() {
        val people = listOf("Mom", "Riya Sharma", "Riya Patel", "Arjun Mehta", "Dr Rao", "Zoya", "Vikram")
        fun alike(said: String) = Match.alike(said, people) { it }
        assertEquals(listOf("Riya Sharma", "Riya Patel"), alike("Maria"))
        assertEquals(listOf("Arjun Mehta"), alike("Arjan"))
        assertEquals(listOf("Vikram"), alike("Wickrum"))
        assertEquals(emptyList<String>(), alike("Zubin"))
        assertEquals(emptyList<String>(), alike("the electrician"))
    }

    @Test fun alarmTimesAndDays() {
        assertEquals(6 to 30, Match.time("06:30"))
        assertEquals(21 to 5, Match.time("21:05"))
        for (bad in listOf("25:00", "6", "", "6:3", "half six")) assertNull(bad, Match.time(bad))
        assertEquals(listOf(2, 3), Match.days("mon,tue"))
        assertEquals(listOf(1, 7), Match.days("Saturday and Sunday"))
        assertEquals((2..6).toList(), Match.days("weekdays"))
        assertEquals((1..7).toList(), Match.days("every day"))
        assertEquals(emptyList<Int>(), Match.days(""))
    }

    @Test fun oneTimeCodesStayOnThePhone() {
        for (secret in listOf("123456 is your OTP for login", "Your verification code is 4821", "Use code 992211 to sign in",
            "G-483920 is your Google verification code", "4821 is your Slack code", "Your one-time password: 77-12")) {
            assertFalse(secret, Match.withoutCodes(secret).any { it.isDigit() })
        }
        for (fine in listOf("See you at 8?", "Meet at gate 1204", "The dress code is formal", "Rs 500 debited from A/c XX1234")) {
            assertEquals(fine, Match.withoutCodes(fine))
        }
    }

    @Test fun howLongAgo() {
        assertEquals("just now", Match.ago(30_000))
        assertEquals("12 min ago", Match.ago(12 * 60_000L))
        assertEquals("3 h ago", Match.ago(3 * 3_600_000L + 5))
        assertEquals("3 days ago", Match.ago(75 * 3_600_000L))
    }
}
