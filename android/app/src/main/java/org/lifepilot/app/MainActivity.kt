package org.lifepilot.app

import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.firebase.messaging.FirebaseMessaging
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.time.LocalTime
import kotlin.coroutines.resume
import kotlin.coroutines.suspendCoroutine

/** The home of the app: tap the ring and talk. Before that, connecting to your laptop. */
class MainActivity : TalkActivity() {
    private lateinit var settings: Settings
    private var home by mutableStateOf<Home?>(null)
    private var trouble by mutableStateOf<Exception?>(null)  // why the laptop didn't answer, if it didn't
    private var greeted = 0L                                 // when it was last asked
    private var left by mutableStateOf(0)                    // things not yet allowed on this phone
    private var connecting by mutableStateOf<String?>(null)  // the address being connected to, or null when it's done
    private var linked by mutableStateOf(false)             // that address came from a link, which anyone can make
    private var unlocking by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = Settings(this)
        home = settings.home
        connecting = savedInstanceState?.getString("connecting") ?: settings.serverUrl.takeIf { !settings.configured }
        linked = savedInstanceState?.getBoolean("linked") ?: false
        setContent { LifePilotTheme { Screen() } }
        if (savedInstanceState == null) take(intent)
        lifecycleScope.launch(Dispatchers.IO) { try { WebRtcCall.warmUp(this@MainActivity) } catch (_: Throwable) { } }
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch { Line.watchOpen { if (!it) greet() } }
                launch { while (true) { delay(RETRY_MS); if (!Line.view.value.open && stale()) greet() } }
                launch { withContext(Dispatchers.IO) { keepUp() } }
                Reach.hold(this@MainActivity, this@MainActivity)
                try { awaitCancellation() } finally { Reach.letGo(this@MainActivity, this@MainActivity) }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString("connecting", connecting)
        outState.putBoolean("linked", linked)
    }

    private fun take(intent: Intent) {
        val link = intent.data
        when {
            link?.scheme == "lifepilot" -> {
                val asked = if (link.isHierarchical) link.getQueryParameter("server").orEmpty() else ""
                val here = settings.configured && Logic.checkServerUrl(asked).getOrNull() == settings.serverUrl
                connecting = asked.takeIf { !here }
                linked = !here
            }
            intent.action == CONNECT -> { connecting = settings.serverUrl; linked = false }
            intent.action in TALKS && settings.configured && !Line.view.value.open -> talkNow()
        }
    }

    // ------------------------------------------------------------ starting by voice, also from a locked phone
    private fun talkNow() {
        val locked = getSystemService(KeyguardManager::class.java).isKeyguardLocked
        if (locked) { setShowWhenLocked(true); setTurnScreenOn(true) }
        if (locked && !settings.talkWhenLocked) unlocking = true else listening { TalkService.talk(this) }
    }

    override fun onResume() {
        super.onResume()
        left = if (settings.setUpLater) 0 else SetUp.steps(this).count { !it.done }
        TalkService.refresh(this)
        if (unlocking) window.decorView.post { unlock() }
    }

    private fun unlock() {
        val keyguard = getSystemService(KeyguardManager::class.java)
        fun over(talk: Boolean) {
            if (!unlocking) return
            unlocking = false
            setShowWhenLocked(false)
            if (talk) listening { TalkService.talk(this) } else moveTaskToBack(true)
        }
        if (!keyguard.isKeyguardLocked) return over(true)
        keyguard.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() = over(true)
            override fun onDismissCancelled() = over(false)
            override fun onDismissError() = over(false)
        })
    }

    override fun onStop() {
        super.onStop()
        if (!unlocking) setShowWhenLocked(false)
    }

    // ------------------------------------------------------------ keeping up with the laptop
    private suspend fun greet() {
        if (!settings.configured) return
        greeted = SystemClock.elapsedRealtime()
        try {
            home = withContext(Dispatchers.IO) { Api(settings).home() }
            trouble = null
        } catch (e: Exception) { trouble = e }
    }

    /** What's due moves on while you look at the screen, and a laptop that was away comes back. */
    private fun stale() = trouble != null || SystemClock.elapsedRealtime() - greeted >= FRESH_MS

    /** Lets the laptop know this phone, and sends bank alerts that are still waiting. */
    private suspend fun keepUp() {
        if (!settings.configured) return
        try {
            if (BuildConfig.HAS_FIREBASE) settings.pushToken = pushToken() ?: settings.pushToken
            settings.pushed = Api(settings).registerDevice()
            if (BankMessages.on(this)) BankMessages.flush(this)
        } catch (_: Exception) { }                            // greet() says when the laptop can't be reached
    }

    private suspend fun pushToken(): String? = suspendCoroutine { cont ->
        try {
            FirebaseMessaging.getInstance().token.addOnCompleteListener { cont.resume(if (it.isSuccessful) it.result else null) }
        } catch (_: Exception) { cont.resume(null) }
    }

    // ------------------------------------------------------------ the screen
    @Composable
    private fun Screen() {
        val view by Line.view.collectAsState()
        val at = connecting
        BackHandler(enabled = at == null && !view.fresh && !view.open) { Line.clear() }
        when {
            unlocking -> UnlockScreen()
            at != null -> ConnectScreen(at, cancel = if (settings.configured) ({ connecting = null }) else null, careful = when {
                !linked -> ""
                settings.configured -> "A link wants to connect this phone to another LifePilot. Do that only if it's your own laptop: " +
                    "whoever runs it could talk with you, and use what LifePilot may do on this phone."
                else -> "This address comes from a link. Connect only if it's your own laptop."
            }) { server, token ->
                settings.connectTo(server, token)
                connecting = null
                home = null
                Reach.afresh(this)
                TalkService.refresh(this)
                lifecycleScope.launch { greet(); withContext(Dispatchers.IO) { keepUp() } }
            }
            else -> {
                val said = home
                val notes = said?.glance.orEmpty() + if (left > 0) listOf("Set up this phone: $left left" to SETTINGS) else emptyList()
                val why = trouble.takeIf { !view.open }                // first of all it has to reach the laptop
                TalkScreen(view.copy(trouble = why?.let { Api.words(it, this) } ?: view.trouble), this,
                    hello(said?.name.orEmpty()), notes, said?.say.orEmpty(), fix = why?.let { fix(it) })
            }
        }
    }

    /** The button that goes with a trouble: connect again when the phone isn't let in, the connection when nothing answers. */
    private fun fix(why: Exception): Pair<String, () -> Unit>? = when {
        why is ApiException && why.code == 401 -> "Connect again" to { connecting = settings.serverUrl }
        why is IOException && why !is ApiException -> SetUp.forReaching(this)
        else -> null
    }

    override fun ring() {
        if (home?.voice == false && !Line.view.value.open) Line.change { it.copy(trouble = "Voice isn't set up on the laptop yet, so type instead.") }
        else super.ring()
    }

    override fun open(url: String) = if (url == SETTINGS) settings() else super.open(url)

    companion object {
        private const val TALK = "org.lifepilot.app.TALK"
        private const val CONNECT = "org.lifepilot.app.CONNECT"
        private const val SETTINGS = "settings"
        private const val RETRY_MS = 5_000L
        private const val FRESH_MS = 60_000L
        private val TALKS = setOf(TALK, Intent.ACTION_ASSIST, Intent.ACTION_VOICE_COMMAND)

        /** Opens the app with a talk already starting. */
        fun talk(context: Context): Intent = show(context).setAction(TALK)

        /** Opens the app to connect to another address. */
        fun connect(context: Context): Intent = show(context).setAction(CONNECT).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)

        fun show(context: Context): Intent = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        fun hello(name: String, hour: Int = LocalTime.now().hour): String {
            val words = when { hour < 5 -> "Still up"; hour < 12 -> "Good morning"; hour < 17 -> "Good afternoon"; else -> "Good evening" }
            return if (name.isEmpty()) words else "$words, $name"
        }
    }
}
