package org.lifepilot.app

import android.Manifest
import android.app.KeyguardManager
import android.app.SearchManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Bundle
import android.provider.AlarmClock
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.MediaStore
import android.provider.Settings as AndroidSettings
import android.telecom.TelecomManager
import android.telephony.PhoneNumberUtils
import android.telephony.TelephonyManager
import android.view.KeyEvent
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.util.Locale
import kotlin.math.roundToInt

/**
 * What LifePilot can do on this phone while you talk or write: open an app, call someone, set an alarm.
 *
 * The server names a step and what it's about (lifepilot/phone.py lists them); this does it with the phone's own
 * permissions and answers in words. People, numbers and notifications are looked up here, and only what the answer
 * needs goes back. A message is written for you to send, a call can be stopped, and nothing here presses buttons in
 * other apps.
 *
 * Call it off the main thread. `show` puts something on the talk screen.
 */
class PhoneActions(private val context: Context, private val show: (Card) -> Unit = {}) {

    /** How a step went. `shown` means the phone's screen already shows it, so it needs no line of its own. */
    class Answer(val ok: Boolean, val message: String, val shown: Boolean = false, val after: After? = null) {
        fun json(): JSONObject = JSONObject().put("ok", ok).put("message", message)
            .put("data", JSONObject().apply { if (shown) put("shown", true) })
    }

    /** What would talk over LifePilot, like music or a call, so it starts when the talk is over. */
    class After(val what: String, val cancellable: Boolean, val run: () -> Unit)

    private val pm: PackageManager = context.packageManager
    private val audio: AudioManager = context.getSystemService(AudioManager::class.java)

    fun can(): List<String> = buildList {
        addAll(listOf("open_app", "open_link", "open_setting", "text_someone", "directions", "play", "media", "phone_status",
            "read_notifications", "answer_notification", "silence"))
        if (pm.hasSystemFeature(PackageManager.FEATURE_TELEPHONY)) add("phone_call")
        if (Intent(AlarmClock.ACTION_SET_ALARM).resolveActivity(pm) != null) add("set_alarm")
        if (pm.hasSystemFeature(PackageManager.FEATURE_CAMERA_FLASH)) add("torch")
    }

    fun act(action: String, args: JSONObject): Answer = try {
        when (action) {
            "open_app" -> openApp(args.getString("name"))
            "open_link" -> openLink(args.getString("url"), args.optString("title"))
            "open_setting" -> openSetting(args.getString("which"))
            "phone_call" -> phoneCall(args.getString("who"))
            "text_someone" -> textSomeone(args.getString("who"), args.getString("text"), args.optString("app") == "sms")
            "set_alarm" -> setAlarm(args)
            "directions" -> directions(args.getString("place"), args.optString("by"))
            "play" -> play(args.getString("what"), args.optString("app"))
            "media" -> media(args.getString("do"), args.optInt("level", -1))
            "torch" -> torch(args.getBoolean("on"))
            "phone_status" -> Answer(true, status())
            "read_notifications" -> readNotifications(args.optString("app"))
            "answer_notification" -> answerNotification(args.getString("who"), args.getString("text"), args.optString("app"))
            "silence" -> silence(args.optString("until"))
            else -> Answer(false, "This phone can't do that.")
        }
    } catch (_: SecurityException) {
        Answer(false, "Android didn't allow that.")
    } catch (_: ActivityNotFoundException) {
        Answer(false, "There's no app on this phone for that.")
    } catch (e: Exception) {
        Answer(false, "That didn't work on the phone: ${e.message}")
    }

    // ------------------------------------------------------------ opening things
    /** Brings something up. When Android won't let this app do that right now, it waits as a notification to tap. */
    private fun open(intent: Intent, label: String, done: String): Answer {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (InFront.mayOpen(context)) {
            context.startActivity(intent)
            val locked = context.getSystemService(KeyguardManager::class.java).isKeyguardLocked
            return Answer(true, if (locked) "$done They have to unlock the phone to see it." else done)
        }
        if (intent.resolveActivity(pm) == null) throw ActivityNotFoundException()
        CallNotifications.toOpen(context, intent, label)
        show(Card.Tap(label, "Open") { it.startActivity(intent) })
        return Answer(true, "It's ready in their notifications as “$label”. They tap it, because Android lets only the " +
            "phone's assistant app open things from the background. LifePilot's settings can make it that.", shown = true)
    }

    data class App(val label: String, val pkg: String, val activity: String)

    private fun apps(which: Intent): List<App> = pm.queryIntentActivities(which, 0)
        .map { App(it.loadLabel(pm).toString(), it.activityInfo.packageName, it.activityInfo.name) }.distinctBy { it.pkg }

    private fun openApp(name: String): Answer {
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val found = Match.best(name, apps(launcher)) { it.label }
        if (found.isEmpty()) return Answer(false, "There's no app called $name on this phone.")
        if (found.size > 1) return Answer(false, "Several apps fit: ${found.joinToString(limit = 5) { it.label }}. Ask which one.")
        val app = found.single()
        return open(Intent(launcher).setClassName(app.pkg, app.activity)
            .addFlags(Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED), "Open ${app.label}", "${app.label} is open.")
    }

    private fun openLink(url: String, title: String): Answer {
        if (!Regex("https?://.+", RegexOption.IGNORE_CASE).matches(url)) return Answer(false, "That isn't a web address.")
        val to = Uri.parse(url)
        return open(Intent(Intent.ACTION_VIEW, to), "Open " + title.ifBlank { to.host.orEmpty() }, "It's open on their phone.")
    }

    private fun openSetting(which: String): Answer {
        val name = if (which == "all") "Settings" else SETTING_NAMES[which] ?: which.replaceFirstChar { it.uppercase() }
        val done = "$name is open on their phone. They switch it there."
        SETTINGS[which]?.let { return open(Intent(it), name, done) }
        return open(Intent(AndroidSettings.ACTION_SETTINGS), "Settings", "The phone's settings are open.")
    }

    private fun directions(place: String, by: String): Answer {
        val mode = mapOf("walking" to "walking", "cycling" to "bicycling", "transit" to "transit")[by] ?: "driving"
        val url = "https://www.google.com/maps/dir/?api=1&destination=${Uri.encode(place)}&travelmode=$mode&dir_action=navigate"
        return open(Intent(Intent.ACTION_VIEW, Uri.parse(url)), "Directions to $place", "Directions to $place are open in Maps.")
    }

    // ------------------------------------------------------------ people
    private data class Person(val id: Long, val name: String, val number: String, val rank: Int)
    private sealed interface Found {
        class One(val name: String, val number: String) : Found
        class Not(val answer: Answer) : Found
    }

    private fun granted(permission: String) =
        ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

    private fun offerContacts() = show(Card.Tap("LifePilot finds people in your contacts, here on the phone.", "Allow contacts and calls",
        SetUp.ask(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)))

    private fun find(who: String): Found {
        if (Match.isNumber(who)) return Found.One(who.trim(), Match.digits(who))
        if (!granted(Manifest.permission.READ_CONTACTS)) {
            offerContacts()
            return Found.Not(Answer(false, "LifePilot can't look in their contacts yet. The button to allow that is on " +
                "their screen now: they tap it, then you try again. Or they say the number."))
        }
        var fits = Match.best(who, contacts()) { it.name }
        val tail = who.filter { it.isDigit() }                       // “the Rahul ending in 5678”
        if (tail.length in 2..6) fits = fits.filter { Match.digits(it.number).endsWith(tail) }.ifEmpty { fits }
        // The same person saved twice, or with one number written two ways, is still one person.
        val people = fits.groupBy { it.id }.values.map { numbers -> numbers.minBy { it.rank } }
            .distinctBy { Match.digits(it.number).takeLast(10) }
        return when (people.size) {
            0 -> Found.Not(Answer(false, "There's no $who in their contacts. " +
                Match.alike(who, contacts()) { it.name }.map { it.name }.distinct().let { near ->
                    if (near.isEmpty()) "Ask how it's saved, or for the number."
                    else "Sounding like it: ${near.joinToString(", ")}. Ask if they meant ${if (near.size > 1) "one of them" else near[0]}." }))
            1 -> Found.One(people[0].name, people[0].number)
            else -> {
                val same = people.distinctBy { Match.plain(it.name) }.size < people.size
                val names = people.joinToString(limit = 5) {
                    if (same) "${it.name} (ending in ${Match.digits(it.number).takeLast(4)})" else it.name }
                Found.Not(Answer(false, "Several people fit: $names. Ask which one."))
            }
        }
    }

    private fun contacts(): List<Person> {
        val out = mutableListOf<Person>()
        context.contentResolver.query(Phone.CONTENT_URI, arrayOf(Phone.CONTACT_ID, Phone.DISPLAY_NAME_PRIMARY,
            Phone.NORMALIZED_NUMBER, Phone.NUMBER, Phone.TYPE, Phone.IS_SUPER_PRIMARY), null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val name = c.getString(1) ?: continue
                val number = c.getString(2) ?: c.getString(3) ?: continue
                val rank = if (c.getInt(5) != 0) 0 else if (c.getInt(4) == Phone.TYPE_MOBILE) 1 else 2
                out += Person(c.getLong(0), name, number, rank)
            }
        }
        return out
    }

    private fun phoneCall(who: String): Answer {
        val to = when (val found = find(who)) { is Found.One -> found; is Found.Not -> return found.answer }
        val tel = Uri.fromParts("tel", to.number, null)
        if (emergency(to.number) || !granted(Manifest.permission.CALL_PHONE)) {
            if (!emergency(to.number)) offerContacts()
            return open(Intent(Intent.ACTION_DIAL, tel), "Call ${to.name}", "${to.name} is in the dialler. They press call.")
        }
        return Answer(true, "The call to ${to.name} starts as soon as you stop talking. Say only “Calling ${to.name}”.",
            after = After("Calling ${to.name}", cancellable = true) {
                @Suppress("MissingPermission")
                context.getSystemService(TelecomManager::class.java).placeCall(tel, Bundle())
            })
    }

    /** Emergency numbers are only ever put in the dialler, for a person to press. */
    private fun emergency(number: String): Boolean = Match.digits(number) in EMERGENCY ||
        try { context.getSystemService(TelephonyManager::class.java).isEmergencyNumber(number) } catch (_: Exception) { false }

    private fun textSomeone(who: String, text: String, sms: Boolean): Answer {
        val whatsApp = WHATSAPP.firstOrNull { pm.getLaunchIntentForPackage(it) != null }
        if (!sms && whatsApp == null) return Answer(false, "WhatsApp isn't on this phone. Offer to write an SMS instead.")
        if (!sms && !Match.isNumber(who) && !granted(Manifest.permission.READ_CONTACTS)) {
            offerContacts()
            return open(whatsAppTo("", text, whatsApp), "WhatsApp to $who", "The message is in WhatsApp. LifePilot can't see " +
                "their contacts yet, so they pick $who and send it. A button to allow contacts is in LifePilot.")
        }
        val to = when (val found = find(who)) { is Found.One -> found; is Found.Not -> return found.answer }
        if (sms) {
            return open(Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", to.number, null)).putExtra("sms_body", text),
                "SMS to ${to.name}", "The SMS to ${to.name} is written on their screen. They press send.")
        }
        return open(whatsAppTo(international(to.number), text, whatsApp), "WhatsApp to ${to.name}",
            "The WhatsApp message to ${to.name} is written on their screen. They press send.")
    }

    private fun whatsAppTo(number: String, text: String, app: String?) =
        Intent(Intent.ACTION_VIEW, Uri.parse("https://wa.me/$number?text=${Uri.encode(text)}")).setPackage(app)

    /** The number with its country code and nothing else, which is what WhatsApp wants. */
    private fun international(number: String): String {
        val tm = context.getSystemService(TelephonyManager::class.java)
        val country = listOf(tm?.simCountryIso, tm?.networkCountryIso, Locale.getDefault().country)
            .firstOrNull { !it.isNullOrBlank() }.orEmpty().uppercase(Locale.ROOT)
        return (PhoneNumberUtils.formatNumberToE164(number, country) ?: number).filter { it.isDigit() }
    }

    // ------------------------------------------------------------ clock
    private fun setAlarm(args: JSONObject): Answer {
        val label = args.optString("label")
        val minutes = args.optDouble("minutes")
        val intent: Intent
        val done: String
        if (!minutes.isNaN()) {
            val seconds = (minutes * 60).roundToInt().coerceIn(1, 24 * 3600)
            intent = Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, seconds)
            done = "The timer is running."
        } else {
            val (hour, minute) = Match.time(args.optString("at")) ?: return Answer(false, "Which time? Give it like 06:30.")
            val days = Match.days(args.optString("days"))
            intent = Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, hour).putExtra(AlarmClock.EXTRA_MINUTES, minute)
            if (days.isNotEmpty()) intent.putIntegerArrayListExtra(AlarmClock.EXTRA_DAYS, ArrayList(days))
            done = "The alarm is set for ${args.optString("at")}."
        }
        if (label.isNotBlank()) intent.putExtra(AlarmClock.EXTRA_MESSAGE, label)
        return open(intent.putExtra(AlarmClock.EXTRA_SKIP_UI, true), "Set it in the clock", done)
    }

    // ------------------------------------------------------------ sound and light
    private fun play(what: String, app: String): Answer {
        val search = Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
            .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*").putExtra(SearchManager.QUERY, what)
        val players = apps(search)
        val wanted = if (app.isBlank()) PLAYERS.firstNotNullOfOrNull { p -> players.find { it.pkg == p } } ?: players.firstOrNull()
            else Match.best(app, players) { it.label }.firstOrNull()
        val video = Intent(Intent.ACTION_SEARCH).setPackage(YOUTUBE).putExtra(SearchManager.QUERY, what)
        val (intent, where) = when {
            wanted != null -> Intent(search).setClassName(wanted.pkg, wanted.activity) to wanted.label
            app.isNotBlank() && Match.score(app, "YouTube") == 0 -> return Answer(false,
                "$app isn't on this phone, or can't be started by voice. " +
                    if (players.isEmpty()) "YouTube works." else "These work: ${players.joinToString { it.label }}.")
            video.resolveActivity(pm) != null -> video to "YouTube"
            else -> Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=${Uri.encode(what)}")) to "YouTube"
        }
        return Answer(true, "$what starts in $where as soon as you stop talking, so say two or three words at most.",
            after = After("Play $what", cancellable = false) { open(intent, "Play $what in $where", "") })
    }

    private fun media(what: String, level: Int): Answer {
        fun key(code: Int) = listOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP).forEach { audio.dispatchMediaKeyEvent(KeyEvent(it, code)) }
        fun turn(how: Int, steps: Int = 1) = repeat(steps) {
            audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, how, AudioManager.FLAG_SHOW_UI)
            if (Line.view.value.open) audio.adjustStreamVolume(AudioManager.STREAM_VOICE_CALL, how, 0)     // LifePilot's own voice
        }
        when (what) {
            "pause" -> key(KeyEvent.KEYCODE_MEDIA_PAUSE)
            "next" -> key(KeyEvent.KEYCODE_MEDIA_NEXT)
            "previous" -> key(KeyEvent.KEYCODE_MEDIA_PREVIOUS)
            "resume" -> return Answer(true, "It goes on playing as soon as you stop talking, so say two or three words at most.",
                after = After("Go on playing", cancellable = false) { key(KeyEvent.KEYCODE_MEDIA_PLAY) })
            "louder" -> turn(AudioManager.ADJUST_RAISE, 2)
            "quieter" -> turn(AudioManager.ADJUST_LOWER, 2)
            "mute" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_MUTE, AudioManager.FLAG_SHOW_UI)
            "unmute" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_UNMUTE, AudioManager.FLAG_SHOW_UI)
            "volume" -> {
                if (level !in 0..100) return Answer(false, "How loud, from 0 to 100?")
                val most = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, (level / 100f * most).roundToInt(), AudioManager.FLAG_SHOW_UI)
            }
            "vibrate" -> audio.ringerMode = AudioManager.RINGER_MODE_VIBRATE
            "ring" -> audio.ringerMode = AudioManager.RINGER_MODE_NORMAL
            else -> return Answer(false, "This phone can't do that.")
        }
        return Answer(true, "Done.")
    }

    /** A part of "don't disturb me until five". Its answer goes with what LifePilot says about the rest. */
    private fun silence(until: String): Answer {
        Quiet.set(context, Logic.parseTime(until)?.toEpochMilli() ?: 0)
        return when {
            until.isEmpty() -> Answer(true, "The phone makes sounds again.")
            Quiet.allowed(context) -> Answer(true, "The rest of your phone is silent until then, too.")
            else -> Answer(false, "Other apps can still make a sound. To silence the whole phone with this, allow it once in LifePilot's settings.")
        }
    }

    private fun torch(on: Boolean): Answer {
        val cameras = context.getSystemService(CameraManager::class.java)
        val id = cameras.cameraIdList.firstOrNull {
            cameras.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        } ?: return Answer(false, "This phone has no torch.")
        cameras.setTorchMode(id, on)
        return Answer(true, if (on) "The torch is on." else "The torch is off.")
    }

    private fun status(): String {
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = battery?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val plugged = (battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        val network = context.getSystemService(ConnectivityManager::class.java).let { it.getNetworkCapabilities(it.activeNetwork) }
        val sound = when (audio.ringerMode) {
            AudioManager.RINGER_MODE_SILENT -> "silent"
            AudioManager.RINGER_MODE_VIBRATE -> "on vibrate"
            else -> "ringing out loud"
        }
        val over = when {
            network == null -> "no network"
            network.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "on Wi-Fi"
            network.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "on mobile data"
            else -> "online"
        }
        val charge = if (level < 0) "Battery unknown" else "Battery ${level * 100 / scale}%${if (plugged) ", charging" else ""}"
        return "$charge. The phone is $sound, and $over."
    }

    // ------------------------------------------------------------ notifications
    private fun offerNotifications(): Answer {
        if (!SetUp.FULL) return Answer(false, "This version of the app can't see notifications: Google blocks downloaded apps that can. They can hand " +
            "over a message instead, with Share and then LifePilot. The app's settings say how to get the full version.")
        show(Card.Tap("Let LifePilot read your notifications and answer messages when you ask. If Android calls the " +
            "setting restricted, open App info, tap ⋮, then Allow restricted settings.", "Open the setting") { Notices.openSetting(it) })
        return Answer(false, "They haven't let LifePilot see notifications yet. The button for it is on their screen now.")
    }

    private fun readNotifications(app: String): Answer {
        if (!Notices.on(context)) return offerNotifications()
        val all = Notices.waiting(context) ?: return NOT_YET
        val chosen = if (app.isBlank()) all else Match.best(app, all) { it.app }
        if (chosen.isEmpty()) return Answer(true, if (app.isBlank()) "No notifications are waiting." else "Nothing from $app is waiting.")
        val now = System.currentTimeMillis()
        val lines = chosen.take(MOST).map { "${it.app}, ${it.from}: ${Match.withoutCodes(it.text)} (${Match.ago(now - it.at)})" }
        return Answer(true, lines.joinToString("\n") + if (chosen.size > MOST) "\n…and ${chosen.size - MOST} more." else "")
    }

    private fun answerNotification(who: String, text: String, app: String): Answer {
        if (!Notices.on(context)) return offerNotifications()
        val all = Notices.waiting(context) ?: return NOT_YET
        val open = all.filter { it.reply != null && (app.isBlank() || Match.score(app, it.app) > 0) }
        val fits = Match.best(who, open) { it.from }
        val to = fits.firstOrNull() ?: return Answer(false, "There's no message from $who to answer in the notifications.")
        if (fits.distinctBy { it.app to it.from }.size > 1) {
            return Answer(false, "Several fit: ${fits.joinToString(limit = 5) { "${it.from} in ${it.app}" }}. Ask which one.")
        }
        to.reply?.invoke(text)
        return Answer(true, "Sent to ${to.from} in ${to.app}.")
    }

    companion object {
        private val NOT_YET = Answer(false, "Android is still handing LifePilot the notifications. Try again in a few seconds.")
        private const val MOST = 12
        private const val YOUTUBE = "com.google.android.youtube"
        private val WHATSAPP = listOf("com.whatsapp", "com.whatsapp.w4b")
        private val PLAYERS = listOf("com.spotify.music", "com.google.android.apps.youtube.music", "com.jio.media.jiobeats",
            "com.gaana", "com.apple.android.music", "com.amazon.mp3", YOUTUBE)
        private val SETTING_NAMES = mapOf("wifi" to "Wi-Fi")
        private val SETTINGS = mapOf(
            "wifi" to AndroidSettings.Panel.ACTION_WIFI, "mobile data" to AndroidSettings.Panel.ACTION_INTERNET_CONNECTIVITY,
            "bluetooth" to AndroidSettings.ACTION_BLUETOOTH_SETTINGS, "hotspot" to "android.settings.TETHER_SETTINGS",
            "airplane mode" to AndroidSettings.ACTION_AIRPLANE_MODE_SETTINGS,
            "do not disturb" to AndroidSettings.ACTION_ZEN_MODE_PRIORITY_SETTINGS, "battery" to Intent.ACTION_POWER_USAGE_SUMMARY,
            "display" to AndroidSettings.ACTION_DISPLAY_SETTINGS, "sound" to AndroidSettings.ACTION_SOUND_SETTINGS,
            "location" to AndroidSettings.ACTION_LOCATION_SOURCE_SETTINGS, "apps" to AndroidSettings.ACTION_APPLICATION_SETTINGS,
            "storage" to AndroidSettings.ACTION_INTERNAL_STORAGE_SETTINGS)
        private val EMERGENCY = setOf("100", "101", "102", "108", "112", "181", "911", "999", "1091", "1098")
    }
}
