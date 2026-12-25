package org.lifepilot.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.provider.Settings as AndroidSettings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** What LifePilot may do on this phone, the quick ways to start it, bank alerts, and which laptop it belongs to. */
class SettingsActivity : ComponentActivity() {
    private lateinit var prefs: Settings
    private var state by mutableStateOf(SettingsView())
    private var licences by mutableStateOf<List<String>?>(null)

    private val sms = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (BankMessages.permitted(this)) { prefs.bankMessages = true; catchUp() }
        else state = state.copy(bankNote = "Android didn't allow it. ${SetUp.RESTRICTED}")
        look()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dark = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(dark, dark)
        prefs = Settings(this)
        if (BankMessages.on(this)) state = state.copy(bankNote = "Sent so far: ${BankMessages.sentCount(this)}.")
        setContent {
            LifePilotTheme {
                BackHandler(licences != null) { licences = null }
                licences?.let { LicencesScreen(it) { licences = null } } ?: SettingsScreen(state, acts)
            }
        }
    }

    /** Android's questions and its own settings come on top of this screen, so look again when it's back. */
    override fun onResume() { super.onResume(); look(); Quiet.restore(this); TalkService.refresh(this) }

    private fun look() {
        state = state.copy(steps = SetUp.steps(this), reach = prefs.reach, silences = Quiet.allowed(this), silencing = Quiet.permitted(this),
            wakeWord = prefs.wakeWord, whenLocked = prefs.talkWhenLocked, full = SetUp.FULL, bank = BankMessages.on(this), server = prefs.serverUrl,
            tile = Build.VERSION.SDK_INT >= 33)
    }

    private fun catchUp() {
        state = state.copy(bankNote = "Looking for bank alerts from the last 60 days…")
        lifecycleScope.launch {
            val found = withContext(Dispatchers.IO) { try { BankMessages.catchUp(this@SettingsActivity) } catch (_: Exception) { -1 } }
            state = state.copy(bankNote = when {
                found < 0 -> "Couldn't read your messages."
                found == 0 -> "No bank alerts in the last 60 days. New ones are sent as they arrive."
                else -> "Found $found bank alerts. Sent so far: ${BankMessages.sentCount(this@SettingsActivity)}. Check them on the Money page."
            })
        }
    }

    private val acts = object : SettingsActs {
        override fun back() = finish()
        override fun step(step: SetUp.Step) = step.go(this@SettingsActivity)
        override fun appInfo() = SetUp.open(this@SettingsActivity)
        override fun tile() = SetUp.addTile(this@SettingsActivity)
        override fun widget() {
            if (!SetUp.addWidget(this@SettingsActivity)) state = state.copy(startNote = "Your home screen adds widgets by hand: hold an empty spot, then Widgets, LifePilot.")
        }
        override fun reach(on: Boolean) { prefs.reach = on; TalkService.refresh(this@SettingsActivity); look() }
        override fun silences(on: Boolean) {
            prefs.silences = on
            if (on && !Quiet.permitted(this@SettingsActivity)) startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
            Quiet.restore(this@SettingsActivity)
            look()
        }
        override fun wakeWord(on: Boolean) {
            prefs.wakeWord = on
            if (on && !SetUp.mayListen(this@SettingsActivity)) SetUp.ask(Manifest.permission.RECORD_AUDIO)(this@SettingsActivity)
            TalkService.refresh(this@SettingsActivity)
            look()
        }
        override fun whenLocked(on: Boolean) { prefs.talkWhenLocked = on; look() }
        override fun bank(on: Boolean) {
            if (on) sms.launch(arrayOf(Manifest.permission.RECEIVE_SMS, Manifest.permission.READ_SMS))
            else { prefs.bankMessages = false; state = state.copy(bankNote = "") ; look() }
        }
        override fun bankCatchUp() = catchUp()
        override fun connect() = startActivity(MainActivity.connect(this@SettingsActivity))
        override fun later() { prefs.setUpLater = true; finish() }
        override fun licences() { licences = licences(this@SettingsActivity) }
    }
}

data class SettingsView(val steps: List<SetUp.Step> = emptyList(), val reach: Boolean = true, val silences: Boolean = false,
                        val silencing: Boolean = false, val wakeWord: Boolean = false, val whenLocked: Boolean = false, val tile: Boolean = true, val startNote: String = "",
                        val full: Boolean = true, val bank: Boolean = false, val bankNote: String = "", val server: String = "")

interface SettingsActs {
    fun back() {}
    fun step(step: SetUp.Step) {}
    fun appInfo() {}
    fun tile() {}
    fun widget() {}
    fun reach(on: Boolean) {}
    fun silences(on: Boolean) {}
    fun wakeWord(on: Boolean) {}
    fun whenLocked(on: Boolean) {}
    fun bank(on: Boolean) {}
    fun bankCatchUp() {}
    fun connect() {}
    fun later() {}
    fun licences() {}
}

@Composable
fun SettingsScreen(view: SettingsView, acts: SettingsActs) = Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
    Box(Modifier.safeDrawingPadding(), Alignment.TopCenter) {
        Column(Modifier.widthIn(max = 640.dp).fillMaxSize()) {
            Top("Settings", acts::back)
            Column(Modifier.verticalScroll(rememberScrollState()).padding(start = 20.dp, end = 20.dp, bottom = 32.dp)) {
                Steps(view, acts)
                Section("Reaching you") {
                    Choice("Reach me while the app is closed", "Reminders and calls arrive the minute they're due. The phone stays in touch with your " +
                        "laptop, and knows the next two days by heart in case the laptop sleeps. Android shows a small notification for it.", view.reach) { acts.reach(it) }
                    Choice("Silence the whole phone when I ask for quiet", "“Don't disturb me until five” then turns on the phone's Do Not Disturb as well, " +
                        "until that time.${if (view.silencing) "" else " Android asks you to allow this on the next screen."}", view.silences) { acts.silences(it) }
                }
                Starting(view, acts)
                if (view.full) Bank(view, acts) else Handing()
                Section("Your laptop") {
                    Words(view.server.removePrefix("https://"), Look.ink)
                    Buttons { PlainButton("Connect to another address") { acts.connect() } }
                    Words("LifePilot for Android ${BuildConfig.VERSION_NAME}${if (view.full) ", the full version" else ""}", Look.faint)
                    Buttons { QuietButton("What it's built from") { acts.licences() } }
                }
            }
        }
    }
}

@Composable
private fun Top(title: String, back: () -> Unit) = Row(Modifier.fillMaxWidth().heightIn(min = 56.dp), verticalAlignment = Alignment.CenterVertically) {
    IconButton(back) { Icon(painterResource(R.drawable.ic_back), "Back", tint = Look.dim) }
    Text(title, Modifier.semantics { heading() }, Look.ink, fontSize = 20.sp, fontWeight = FontWeight.SemiBold)
}

/** A line for each paragraph of assets/licences.txt. Headings start with #. */
fun licences(context: Context): List<String> =
    context.assets.open("licences.txt").bufferedReader().useLines { lines -> lines.filter { it.isNotBlank() }.toList() }

/** The open-source work inside the app, and its licences. */
@Composable
fun LicencesScreen(lines: List<String>, back: () -> Unit) = Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.dim) {
    Column(Modifier.safeDrawingPadding().fillMaxSize()) {
        Top("What it's built from", back)
        LazyColumn(contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 32.dp)) {
            items(lines) {
                if (it.startsWith("#")) Text(it.trimStart('#', ' '), Modifier.padding(top = 20.dp, bottom = 8.dp).semantics { heading() }, Look.ink,
                    fontSize = if (it.startsWith("##")) 15.sp else 18.sp, fontWeight = FontWeight.SemiBold)
                else Text(it, Modifier.padding(bottom = 8.dp), fontSize = 13.sp, lineHeight = 18.sp)
            }
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    Text(title, Modifier.padding(top = 28.dp, bottom = 10.dp).semantics { heading() }, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
    Column(verticalArrangement = Arrangement.spacedBy(10.dp), content = content)
}

@Composable
private fun Words(text: String, colour: androidx.compose.ui.graphics.Color = Look.dim) = Text(text, color = colour, fontSize = 15.sp, lineHeight = 21.sp)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Buttons(content: @Composable () -> Unit) =
    FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) { content() }

@Composable
private fun Steps(view: SettingsView, acts: SettingsActs) = Section("What it may do on this phone") {
    val (done, open) = view.steps.partition { it.done }
    for (step in open) {
        Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(14.dp), Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(step.title, fontSize = 16.sp, lineHeight = 22.sp, fontWeight = FontWeight.Medium)
                Words(step.why)
            }
            PlainButton(step.button) { acts.step(step) }
        }
        HorizontalDivider(color = Look.line)
    }
    if (done.isNotEmpty()) Text("✓ " + done.joinToString(", ") { it.title.replaceFirstChar(Char::lowercase) }.replaceFirstChar(Char::uppercase),
        color = Look.good, fontSize = 15.sp, lineHeight = 21.sp)
    if (open.isNotEmpty()) {
        Words(SetUp.RESTRICTED)
        Buttons { QuietButton("Open App info") { acts.appInfo() }; QuietButton("Stop reminding me on the home screen") { acts.later() } }
    }
}

@Composable
private fun Starting(view: SettingsView, acts: SettingsActs) = Section("Quick ways to start") {
    Choice("Listen for “Hey Jarvis”", "Say it from across the room, and talk after the chime. The phone itself listens for those words, and nothing " +
        "is sent anywhere until it hears them. Android shows the microphone as in use, and it uses some battery.", view.wakeWord) { acts.wakeWord(it) }
    Choice("Talk while the phone is locked", "Handy, but anyone near your phone could ask about your day, messages and money too.",
        view.whenLocked) { acts.whenLocked(it) }
    Buttons {
        if (view.tile) PlainButton("Add to quick settings") { acts.tile() }
        PlainButton("Add to home screen") { acts.widget() }
    }
    if (view.startNote.isNotEmpty()) Words(view.startNote)
}

@Composable
private fun Bank(view: SettingsView, acts: SettingsActs) = Section("Money") {
    Choice("Read bank payment texts", "So what you spend counts without typing it. Only debit and credit alerts leave this phone. One-time codes, personal " +
        "texts and anything from an ordinary phone number never do. LifePilot can't move money.", view.bank) { acts.bank(it) }
    if (view.bankNote.isNotEmpty()) Words(view.bankNote, Look.ink)
    if (view.bank) Buttons { PlainButton("Look at the last 60 days again") { acts.bankCatchUp() } }
}

/** What the standard version can't do, and what to do instead. */
@Composable
private fun Handing() = Section("Messages and bank texts") {
    Words("In any app, tap Share and choose LifePilot to hand it a message. From your bank's text, it counts the payment.")
    Words("LifePilot's full version sees notifications and bank texts by itself. Google blocks downloaded apps that can, because thieves use " +
        "such apps to get at one-time codes, so it's installed from your laptop. The guide there, docs/android.md, shows how.")
}

@Composable
private fun Choice(title: String, why: String, on: Boolean, change: (Boolean) -> Unit) =
    Row(Modifier.fillMaxWidth().toggleable(on, role = Role.Switch, onValueChange = change), Arrangement.spacedBy(14.dp), Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, fontSize = 16.sp, lineHeight = 22.sp, fontWeight = FontWeight.Medium)
            Words(why)
        }
        Switch(on, null, colors = SwitchDefaults.colors(checkedThumbColor = Look.onAccent, checkedTrackColor = Look.accent,
            uncheckedThumbColor = Look.dim, uncheckedTrackColor = Look.raise, uncheckedBorderColor = Look.faint))
    }
