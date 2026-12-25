package org.lifepilot.app

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/** What the home screen and the call screen share: the buttons of the talk screen, and asking for the microphone first. */
abstract class TalkActivity : ComponentActivity(), TalkActs {
    private var onceAllowed: (() -> Unit)? = null

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        val go = onceAllowed.also { onceAllowed = null }
        if (SetUp.mayListen(this)) go?.invoke()
        else Line.show(Card.Tap("LifePilot can't hear you yet. Allow the microphone in App info, under Permissions.", "Open App info") { SetUp.open(it) })
    }

    /** Does `go` once the microphone is allowed. The first time, Android asks. */
    protected fun listening(go: () -> Unit) {
        if (SetUp.mayListen(this)) return go()
        onceAllowed = go
        permissions.launch(buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)      // shows that a talk is open
        }.toTypedArray())
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dark = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(dark, dark)
        lifecycleScope.launch {
            Line.watchOpen { open ->
                if (open) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
        }
    }

    override fun ring() = if (Line.view.value.open) TalkService.end() else listening { TalkService.talk(this) }
    override fun say(text: String) = listening { TalkService.talk(this, text) }
    override fun write(text: String) = Line.write(this, text)
    override fun answer(ask: Card.Ask, yes: Boolean) = Line.answer(this, ask, yes)
    override fun mute() = TalkService.toggleMute()
    override fun speaker() = TalkService.toggleSpeaker()
    override fun settings() = startActivity(Intent(this, SettingsActivity::class.java))

    override fun tap(card: Card.Tap) {
        Line.change { it.without(card) }
        try { card.go(this) } catch (e: Exception) { Line.change { it.copy(trouble = "That didn't open: ${e.message}") } }
    }

    override fun rate(worthIt: Boolean) {
        val call = Line.view.value.rate ?: return
        Line.change { it.copy(rate = null) }
        val api = Api(this)
        lifecycleScope.launch(Dispatchers.IO) { try { api.rate(call, worthIt) } catch (_: Exception) { } }
    }

    /** LifePilot's pages open inside the app. An app's sign-in, and other sites, belong in your browser. */
    override fun open(url: String) {
        when {
            url.startsWith("/connect/") -> browse(Settings(this).serverUrl + url)
            url.startsWith("/") -> startActivity(PagesActivity.intent(this, url))
            else -> browse(url)
        }
    }

    private fun browse(url: String) {
        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (_: Exception) {
            Line.change { it.copy(trouble = "There's no browser on this phone to open that.") }
        }
    }
}
