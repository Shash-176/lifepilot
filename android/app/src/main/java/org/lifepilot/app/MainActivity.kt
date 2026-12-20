package org.lifepilot.app

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings as AndroidSettings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.firebase.messaging.FirebaseMessaging
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.coroutines.resume
import kotlin.coroutines.suspendCoroutine

/** Setup, a talk button, and a check for calls that rang while push wasn't available. */
class MainActivity : ComponentActivity() {
    private lateinit var settings: Settings

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = Settings(this)
        val wanted = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
            if (Build.VERSION.SDK_INT >= 31) add(Manifest.permission.BLUETOOTH_CONNECT)
        }
        permissions.launch(wanted.toTypedArray())
        setContent { MaterialTheme { Home() } }
    }

    /** Registers this phone, refreshes backup alarms, and rings any call that is still waiting. */
    private suspend fun connect(): String = withContext(Dispatchers.IO) {
        if (BuildConfig.HAS_FIREBASE) settings.pushToken = fcmToken() ?: settings.pushToken
        val api = Api(settings)
        val canRing = api.registerDevice()
        val alarms = try { BackupAlarms.sync(this@MainActivity) } catch (_: Exception) { -1 }
        val waiting = api.pendingCalls().lastOrNull()
        if (waiting != null) CallNotifications.ring(this@MainActivity, waiting)
        buildString {
            append("Connected. ")
            append(if (canRing) "LifePilot can ring this phone." else
                "Push isn't set up, so LifePilot can only reach you when you open the app (see docs/android.md).")
            if (alarms >= 0) append(" Backup alarms set: $alarms.")
            if (waiting != null) append(" A call is waiting for you.")
        }
    }

    private suspend fun fcmToken(): String? = suspendCoroutine { cont ->
        try {
            FirebaseMessaging.getInstance().token.addOnCompleteListener { t ->
                cont.resume(if (t.isSuccessful) t.result else null)
            }
        } catch (_: Exception) { cont.resume(null) }
    }

    @Composable
    private fun Home() {
        val scope = rememberCoroutineScope()
        var server by remember { mutableStateOf(settings.serverUrl) }
        var token by remember { mutableStateOf(settings.token) }
        var status by remember { mutableStateOf(if (settings.configured) "Checking the server…" else
            "Enter your LifePilot server address and API token.") }
        var busy by remember { mutableStateOf(false) }

        fun refresh() {
            busy = true
            scope.launch {
                status = try { connect() } catch (e: Exception) { "Couldn't reach the server: ${e.message}" }
                busy = false
            }
        }

        LaunchedEffect(Unit) { if (settings.configured) refresh() }

        Surface(Modifier.fillMaxSize()) {
            Column(
                Modifier.padding(24.dp).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("LifePilot", fontSize = 30.sp)
                Text("Your assistant calls you when something needs you. You can call it too.")
                Spacer(Modifier.height(8.dp))

                Button(
                    onClick = {
                        startActivity(CallActivity.intent(this@MainActivity, IncomingCall("", "you called", ""),
                            CallActivity.ACTION_TALK))
                    },
                    enabled = settings.configured && !busy,
                    modifier = Modifier.fillMaxWidth().height(64.dp),
                ) { Text("Talk to LifePilot", fontSize = 18.sp) }
                OutlinedButton(
                    onClick = { startActivity(Intent(this@MainActivity, ChatActivity::class.java)) },
                    enabled = settings.configured,
                    modifier = Modifier.fillMaxWidth().height(56.dp),
                ) { Text("Open chat, memory and routines", fontSize = 16.sp) }

                Text(status)
                Spacer(Modifier.height(16.dp))

                Text("Server", fontSize = 20.sp)
                OutlinedTextField(server, { server = it }, label = { Text("Server address") },
                    placeholder = { Text("https://lifepilot.your-tailnet.ts.net") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), modifier = Modifier.fillMaxWidth())
                OutlinedTextField(token, { token = it }, label = { Text("API token (LIFEPILOT_API_TOKEN)") },
                    singleLine = true, visualTransformation = PasswordVisualTransformation(),
                    modifier = Modifier.fillMaxWidth())
                Button(onClick = {
                    Logic.checkServerUrl(server).fold(
                        onSuccess = { url ->
                            settings.serverUrl = url; settings.token = token.trim(); server = url
                            refresh()
                        },
                        onFailure = { status = it.message ?: "Check the address." },
                    )
                }, enabled = !busy) { Text("Save and connect") }

                Spacer(Modifier.height(16.dp))
                Text("So calls always get through", fontSize = 20.sp)
                Permissions()
            }
        }
    }

    @Composable
    private fun Permissions() {
        val nm = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 34 && !nm.canUseFullScreenIntent()) {
            OutlinedButton(onClick = {
                startActivity(Intent(AndroidSettings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT,
                    Uri.parse("package:$packageName")))
            }) { Text("Allow full-screen calls (to ring over the lock screen)") }
        }
        val am = getSystemService(AlarmManager::class.java)
        if (Build.VERSION.SDK_INT >= 31 && !am.canScheduleExactAlarms()) {
            OutlinedButton(onClick = {
                startActivity(Intent(AndroidSettings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                    Uri.parse("package:$packageName")))
            }) { Text("Allow exact backup alarms") }
        }
        OutlinedButton(onClick = {
            startActivity(Intent(AndroidSettings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }) { Text("Battery: set LifePilot to Unrestricted") }
    }
}
