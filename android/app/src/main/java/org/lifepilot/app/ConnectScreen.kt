package org.lifepilot.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Connects this phone to your LifePilot: only the address is needed when the phone is signed in to the same Tailscale
 * account as the laptop, and the token too when it isn't. `asked` is the address to begin with. When that came from a
 * link, `careful` says what connecting to it would mean. Nothing is sent there before you tap Connect.
 */
@Composable
fun ConnectScreen(asked: String, cancel: (() -> Unit)?, careful: String = "", connected: (String, String) -> Unit) {
    var address by rememberSaveable(asked) { mutableStateOf(asked) }
    var typed by rememberSaveable(asked) { mutableStateOf(false) }       // the address is yours, no longer the link's
    var token by remember { mutableStateOf("") }
    var needsToken by rememberSaveable { mutableStateOf(false) }
    var trouble by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val writing = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val scroll = rememberScrollState()
    LaunchedEffect(writing, scroll.maxValue) { if (writing) scroll.scrollTo(scroll.maxValue) }      // the button stays in sight

    fun connect() {
        val server = Logic.checkServerUrl(address).getOrElse { trouble = it.message.orEmpty(); return }
        address = server
        trouble = ""
        val key = if (needsToken) token.filterNot { it.isWhitespace() }.removePrefix("LIFEPILOT_API_TOKEN=") else ""
        busy = true
        scope.launch {
            try {
                val given = withContext(Dispatchers.IO) { if (key.isEmpty()) Api.pair(server) else key.takeIf { Api.accepts(server, it) } }
                when {
                    given != null -> connected(server, given)
                    key.isEmpty() -> needsToken = true
                    else -> trouble = "That isn't the right token. Copy everything after the = sign on that line."
                }
            } catch (e: Exception) { trouble = Api.words(e, context) }
            busy = false
        }
    }

    Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
        Box(Modifier.safeDrawingPadding().imePadding(), Alignment.TopCenter) {
            Column(Modifier.widthIn(max = 480.dp).fillMaxWidth().verticalScroll(scroll).padding(24.dp), Arrangement.spacedBy(16.dp)) {
                if (!writing) Ring(if (busy) Phase.Connecting else Phase.Idle, false, Modifier.size(112.dp).align(Alignment.CenterHorizontally))
                Text("Connect to your laptop", Modifier.semantics { heading() }, fontSize = 25.sp, lineHeight = 31.sp, fontWeight = FontWeight.SemiBold)
                Text("LifePilot runs on your laptop. Enter its address: this phone gets in by itself when both are signed in to your Tailscale.",
                    color = Look.dim, fontSize = 16.sp, lineHeight = 23.sp)
                if (careful.isNotEmpty() && !typed) Text(careful, color = Look.amber, fontSize = 16.sp, lineHeight = 23.sp)
                Field(address, { address = it; typed = true; needsToken = false; trouble = "" }, "LifePilot's address", "https://laptop.your-tailnet.ts.net",
                    KeyboardType.Uri, onDone = ::connect)
                if (needsToken) {
                    Text("It didn't recognise this phone, so it needs your token once. It's the line LIFEPILOT_API_TOKEN in the .env file on the laptop.",
                        Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = Look.dim, fontSize = 16.sp, lineHeight = 23.sp)
                    Field(token, { token = it }, "LifePilot token", "", KeyboardType.Password, onDone = ::connect)
                }
                if (trouble.isNotEmpty()) Text(trouble, Modifier.semantics { liveRegion = LiveRegionMode.Assertive }, color = Look.bad,
                    fontSize = 16.sp, lineHeight = 22.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    PrimaryButton(if (busy) "Connecting…" else "Connect", enabled = !busy && address.isNotBlank()) { connect() }
                    if (cancel != null) QuietButton("Cancel") { cancel() }
                }
            }
        }
    }
}

@Composable
private fun Field(value: String, change: (String) -> Unit, label: String, example: String, kind: KeyboardType, onDone: () -> Unit) =
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), label = { Text(label) }, singleLine = true, shape = RoundedCornerShape(12.dp),
        placeholder = if (example.isEmpty()) null else ({ Text(example, maxLines = 1) }),
        visualTransformation = if (kind == KeyboardType.Password) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = kind, imeAction = ImeAction.Go),
        keyboardActions = KeyboardActions(onGo = { onDone() }),
        colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Look.raise, unfocusedContainerColor = Look.raise,
            unfocusedPlaceholderColor = Look.faint, focusedPlaceholderColor = Look.faint))

/** Shown over the lock screen while Android asks you to unlock. It holds nothing of yours. */
@Composable
fun UnlockScreen() = Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
    Column(Modifier.safeDrawingPadding().padding(24.dp), Arrangement.Center, Alignment.CenterHorizontally) {
        Ring(Phase.Idle, false, Modifier.size(200.dp))
        Text("Unlock to talk", Modifier.padding(top = 24.dp), fontSize = 22.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
    }
}
