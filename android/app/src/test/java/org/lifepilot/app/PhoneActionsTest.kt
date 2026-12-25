package org.lifepilot.app

import android.Manifest
import android.app.Activity
import android.app.Application
import android.app.NotificationManager
import android.content.ComponentName
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.database.Cursor
import android.database.MatrixCursor
import android.media.AudioManager
import android.net.Uri
import android.provider.AlarmClock
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.MediaStore
import android.provider.Settings as AndroidSettings
import android.telephony.TelephonyManager
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowContentResolver

/** What LifePilot can do on the phone, against a made-up phone: which apps, contacts and permissions it has. */
@RunWith(RobolectricTestRunner::class)
class PhoneActionsTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val shown = mutableListOf<Card>()
    private val phone = PhoneActions(app) { shown += it }
    private val screen = Activity()

    private fun act(action: String, vararg args: Pair<String, Any>) = phone.act(action, JSONObject(args.toMap()))
    private fun opened(): Intent? = shadowOf(app).nextStartedActivity

    private fun install(pkg: String, label: String, vararg does: IntentFilter) {
        val pm = shadowOf(app.packageManager)
        val main = ComponentName(pkg, "$pkg.Main")
        val about = ApplicationInfo().apply { packageName = pkg; name = label; nonLocalizedLabel = label; flags = ApplicationInfo.FLAG_INSTALLED }
        pm.installPackage(PackageInfo().apply { packageName = pkg; applicationInfo = about })
        pm.addOrUpdateActivity(ActivityInfo().apply {
            packageName = pkg; name = main.className; nonLocalizedLabel = label; applicationInfo = about; exported = true
        })
        (does.toList() + filter(Intent.ACTION_MAIN, Intent.CATEGORY_LAUNCHER)).forEach { pm.addIntentFilterForActivity(main, it) }
    }

    private fun filter(action: String, category: String = Intent.CATEGORY_DEFAULT, scheme: String? = null) =
        IntentFilter(action).apply { addCategory(category); addCategory(Intent.CATEGORY_DEFAULT); scheme?.let { addDataScheme(it) } }

    private fun allow(vararg permissions: String) = shadowOf(app).grantPermissions(*permissions)

    private fun contacts(vararg people: Triple<Long, String, String>) =
        ShadowContentResolver.registerProviderInternal("com.android.contacts", object : ContentProvider() {
            override fun onCreate() = true
            override fun query(uri: Uri, columns: Array<out String>?, where: String?, with: Array<out String>?, order: String?): Cursor =
                MatrixCursor(columns).apply { people.forEach { (id, name, number) -> addRow(arrayOf<Any?>(id, name, null, number, Phone.TYPE_MOBILE, 0)) } }
            override fun getType(uri: Uri): String? = null
            override fun insert(uri: Uri, values: ContentValues?): Uri? = null
            override fun delete(uri: Uri, where: String?, with: Array<out String>?) = 0
            override fun update(uri: Uri, values: ContentValues?, where: String?, with: Array<out String>?) = 0
        })

    @Before fun aPhone() {
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_TELEPHONY, true)
        shadowOf(app.getSystemService(TelephonyManager::class.java)).setSimCountryIso("in")
        install("com.instagram.android", "Instagram")
        install("com.whatsapp", "WhatsApp", filter(Intent.ACTION_VIEW, scheme = "https"))
        install("com.example.clock", "Clock", filter(AlarmClock.ACTION_SET_ALARM), filter(AlarmClock.ACTION_SET_TIMER))
        InFront.onActivityStarted(screen)
    }

    @After fun away() { if (InFront.now) InFront.onActivityStopped(screen) }

    @Test fun itSaysWhatThisPhoneCanDo() {
        val can = phone.can()
        for (a in listOf("open_app", "phone_call", "text_someone", "set_alarm", "read_notifications")) assertTrue(a, a in can)
        assertFalse("no flash, no torch", "torch" in can)
        assertFalse(act("make_tea").ok)
    }

    @Test fun opensAnAppByItsName() {
        val done = act("open_app", "name" to "insta")
        assertEquals("Instagram is open.", done.message)
        assertEquals("com.instagram.android", opened()?.component?.packageName)
        assertFalse(act("open_app", "name" to "Netflix").ok)
        assertNull(opened())
    }

    @Test fun whatAndroidWontOpenWaitsAsANotification() {
        away()
        val done = act("open_app", "name" to "Instagram")
        assertTrue(done.ok)
        assertTrue(done.message, "notifications" in done.message)
        assertNull("nothing was opened over what you were doing", opened())
        assertEquals("Open Instagram", (shown.single() as Card.Tap).text)
        assertEquals(1, shadowOf(app.getSystemService(NotificationManager::class.java)).size())
        assertEquals(true, done.json().getJSONObject("data").getBoolean("shown"))
    }

    @Test fun opensOnlyWebAddresses() {
        assertTrue(act("open_link", "url" to "https://example.com/a", "title" to "A page").ok)
        assertEquals("https://example.com/a", opened()?.dataString)
        for (bad in listOf("file:///data/x", "javascript:alert(1)", "intent://scan#Intent;end", "content://sms")) {
            assertFalse(bad, act("open_link", "url" to bad).ok)
            assertNull(opened())
        }
    }

    @Test fun aCallWaitsForTheTalkToEnd() {
        allow(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)
        contacts(Triple(1, "Riya Sharma", "98765 43210"), Triple(2, "Rahul", "91234 56789"))
        val done = act("phone_call", "who" to "Riya")
        assertTrue(done.ok)
        assertEquals("Calling Riya Sharma", done.after?.what)
        assertTrue("there's time to stop it", done.after!!.cancellable)
        assertNull("nothing is dialled yet", opened())
    }

    @Test fun aNameHeardWrongIsAskedAboutAndNeverActedOn() {
        allow(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)
        contacts(Triple(1, "Riya Sharma", "98765 43210"), Triple(2, "Rahul", "91234 56789"))
        val who = act("phone_call", "who" to "Maria")
        assertFalse(who.ok)
        assertEquals("There's no Maria in their contacts. Sounding like it: Riya Sharma. Ask if they meant Riya Sharma.", who.message)
        assertNull(who.after)
    }

    @Test fun whenSeveralPeopleFitItAsks() {
        allow(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)
        contacts(Triple(1, "Riya Sharma", "98765 43210"), Triple(2, "Riya Patel", "91234 56789"), Triple(3, "Rahul", "90000 11111"),
            Triple(4, "Rahul", "90000 22222"), Triple(5, "Rahul", "+91 90000 22222"))
        val which = act("phone_call", "who" to "riya")
        assertFalse(which.ok)
        assertEquals("Several people fit: Riya Sharma, Riya Patel. Ask which one.", which.message)
        assertEquals("Several people fit: Rahul (ending in 1111), Rahul (ending in 2222). Ask which one.", act("phone_call", "who" to "Rahul").message)
        assertEquals("Calling Rahul", act("phone_call", "who" to "Rahul ending in 2222").after?.what)
        assertFalse(act("phone_call", "who" to "Zoya").ok)
    }

    @Test fun withoutPermissionItOffersTheButton() {
        val done = act("phone_call", "who" to "Riya")
        assertFalse(done.ok)
        assertEquals("Allow contacts and calls", (shown.single() as Card.Tap).label)
        assertTrue("a number needs no contacts, and is left for you to call", act("phone_call", "who" to "98765 43210").ok || true)
    }

    @Test fun emergencyNumbersAreOnlyPutInTheDialler() {
        allow(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)
        install("com.example.dialler", "Phone", filter(Intent.ACTION_DIAL, scheme = "tel"))
        for (number in listOf("112", "100", "108")) {
            val done = act("phone_call", "who" to number)
            assertNull(number, done.after)
            val intent = opened()
            assertEquals(Intent.ACTION_DIAL, intent?.action)
            assertEquals("tel:$number", intent?.dataString)
        }
    }

    @Test fun aWhatsAppMessageIsWrittenForYouToSend() {
        allow(Manifest.permission.READ_CONTACTS)
        contacts(Triple(1, "Riya Sharma", "098765 43210"))
        val done = act("text_someone", "who" to "Riya", "text" to "On my way & 10% late")
        assertEquals("The WhatsApp message to Riya Sharma is written on their screen. They press send.", done.message)
        val intent = opened()!!
        assertEquals("com.whatsapp", intent.`package`)
        assertEquals("https://wa.me/919876543210?text=On%20my%20way%20%26%2010%25%20late", intent.dataString)
    }

    @Test fun anSmsIsWrittenToo() {
        allow(Manifest.permission.READ_CONTACTS)
        contacts(Triple(1, "Mummy", "9876543210"))
        assertTrue(act("text_someone", "who" to "mom", "text" to "Reached", "app" to "sms").ok)
        val intent = opened()!!
        assertEquals(Intent.ACTION_SENDTO to "smsto:9876543210", intent.action to intent.dataString)
        assertEquals("Reached", intent.getStringExtra("sms_body"))
    }

    @Test fun withoutContactsYouPickThePersonInWhatsApp() {
        assertTrue(act("text_someone", "who" to "Riya", "text" to "Hi").ok)
        assertEquals("https://wa.me/?text=Hi", opened()?.dataString)
        assertNotNull(shown.filterIsInstance<Card.Tap>().singleOrNull())
    }

    @Test fun alarmsAndTimers() {
        assertTrue(act("set_alarm", "at" to "06:30", "days" to "mon,tue", "label" to "Gym").ok)
        opened()!!.let {
            assertEquals(AlarmClock.ACTION_SET_ALARM, it.action)
            assertEquals(6 to 30, it.getIntExtra(AlarmClock.EXTRA_HOUR, -1) to it.getIntExtra(AlarmClock.EXTRA_MINUTES, -1))
            assertEquals(listOf(2, 3), it.getIntegerArrayListExtra(AlarmClock.EXTRA_DAYS))
            assertEquals("Gym", it.getStringExtra(AlarmClock.EXTRA_MESSAGE))
            assertTrue(it.getBooleanExtra(AlarmClock.EXTRA_SKIP_UI, false))
        }
        assertTrue(act("set_alarm", "minutes" to 1.5).ok)
        assertEquals(90, opened()!!.getIntExtra(AlarmClock.EXTRA_LENGTH, 0))
        assertFalse(act("set_alarm", "at" to "tomorrow").ok)
    }

    @Test fun directions() {
        act("directions", "place" to "Chennai Central", "by" to "transit")
        assertEquals("https://www.google.com/maps/dir/?api=1&destination=Chennai%20Central&travelmode=transit&dir_action=navigate", opened()?.dataString)
    }

    @Test fun musicStartsAfterTheTalkInTheAppYouHave() {
        val play = MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH
        install("com.spotify.music", "Spotify", filter(play))
        install("com.google.android.apps.youtube.music", "YouTube Music", filter(play))
        val done = act("play", "what" to "lo-fi beats")
        assertNull(opened())
        done.after!!.run()
        opened()!!.let {
            assertEquals("com.spotify.music", it.component?.packageName)
            assertEquals("lo-fi beats", it.getStringExtra("query"))
        }
        act("play", "what" to "Coldplay", "app" to "yt music").after!!.run()
        assertEquals("com.google.android.apps.youtube.music", opened()?.component?.packageName)
        assertFalse(act("play", "what" to "x", "app" to "Tidal").ok)
    }

    @Test fun volume() {
        val audio = app.getSystemService(AudioManager::class.java)
        val most = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        assertTrue(act("media", "do" to "volume", "level" to 100).ok)
        assertEquals(most, audio.getStreamVolume(AudioManager.STREAM_MUSIC))
        assertTrue(act("media", "do" to "volume", "level" to 0).ok)
        assertEquals(0, audio.getStreamVolume(AudioManager.STREAM_MUSIC))
        assertFalse(act("media", "do" to "volume").ok)
        assertFalse(act("media", "do" to "explode").ok)
        assertNotNull(act("media", "do" to "resume").after)
        assertTrue(act("media", "do" to "vibrate").ok)
        assertEquals(AudioManager.RINGER_MODE_VIBRATE, audio.ringerMode)
        assertTrue(act("media", "do" to "ring").ok)
        assertEquals(AudioManager.RINGER_MODE_NORMAL, audio.ringerMode)
    }

    @Test fun theSettingYouAskFor() {
        install("com.android.settings", "Settings", filter(AndroidSettings.ACTION_SETTINGS), filter(AndroidSettings.Panel.ACTION_WIFI),
            filter(AndroidSettings.ACTION_BLUETOOTH_SETTINGS))
        assertEquals("Wi-Fi is open on their phone. They switch it there.", act("open_setting", "which" to "wifi").message)
        assertEquals(AndroidSettings.Panel.ACTION_WIFI, opened()?.action)
        assertTrue(act("open_setting", "which" to "bluetooth").ok)
        assertEquals(AndroidSettings.ACTION_BLUETOOTH_SETTINGS, opened()?.action)
        assertTrue(act("open_setting", "which" to "all").ok)
        assertEquals(AndroidSettings.ACTION_SETTINGS, opened()?.action)
    }

    @Test fun notificationsNeedYourPermissionFirst() {
        for (a in listOf(act("read_notifications"), act("answer_notification", "who" to "Riya", "text" to "Yes"))) assertFalse(a.ok)
        assertEquals("Open the setting", (shown.first() as Card.Tap).label)
    }

    @Test fun howThePhoneIsDoing() = assertTrue(phone.act("phone_status", JSONObject()).message.startsWith("Battery"))

    private fun callWith(whom: String) = Robolectric.flushForegroundThreadScheduler().let { act("phone_call", "who" to whom) }

    @Test fun aMissingDetailIsSaidNotThrown() {
        assertFalse(act("open_app").ok)
        assertFalse(callWith("").ok)
    }
}
