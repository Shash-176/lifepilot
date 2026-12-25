package org.lifepilot.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.NotificationManager
import android.app.StatusBarManager
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings as AndroidSettings
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/** What you can allow on this phone, each with why, whether it's done, and the one tap that does it. */
object SetUp {
    class Step(val title: String, val why: String, val done: Boolean, val button: String, val go: (Activity) -> Unit)

    /** Whether this is the full version, which can read notifications and bank texts. The manifest in src/full lets it. */
    const val FULL = BuildConfig.FLAVOR == "full"

    private fun granted(context: Context, vararg permissions: String) =
        permissions.all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }

    /** Asks for permissions. After two refusals Android stops showing its question, and only App info can change it. */
    fun ask(vararg permissions: String): (Activity) -> Unit = { from ->
        val prefs = Settings(from)
        val missing = permissions.filterNot { granted(from, it) }
        if (missing.any { it in prefs.askedFor && !ActivityCompat.shouldShowRequestPermissionRationale(from, it) }) open(from)
        else { prefs.askedFor += missing; ActivityCompat.requestPermissions(from, missing.toTypedArray(), 1) }
    }

    private fun ours(action: String): (Activity) -> Unit = { open(it, Intent(action, Uri.parse("package:${it.packageName}"))) }

    /** Opens a page of Android's settings. Phones differ in which they have, so there's always one to fall back on. */
    fun open(from: Activity, vararg pages: Intent) {
        for (page in pages.toList() + Intent(AndroidSettings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${from.packageName}"))) {
            try { return from.startActivity(page) } catch (_: Exception) { }
        }
    }

    fun mayListen(context: Context) = granted(context, Manifest.permission.RECORD_AUDIO)

    @SuppressLint("BatteryLife")       // it has to be able to ring at the time you agreed on
    fun steps(context: Context): List<Step> = buildList {
        add(Step("Microphone", "So it can hear you.", mayListen(context), "Allow", ask(Manifest.permission.RECORD_AUDIO)))
        val notify = Build.VERSION.SDK_INT < 33 || granted(context, Manifest.permission.POST_NOTIFICATIONS)
        val full = Build.VERSION.SDK_INT < 34 || context.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()
        add(Step("Ring like a phone call", "So LifePilot can call you when something matters, on the lock screen too.", notify && full,
            "Allow", if (!notify) ask(Manifest.permission.POST_NOTIFICATIONS) else ours(AndroidSettings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT)))
        add(Step("Stay awake in the background", "Without this, battery saving can hold a call back for hours.",
            context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName), "Allow",
            ours(AndroidSettings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)))
        add(Step("Your assistant app", "Hold the power button, or swipe up from a corner, and talk. It also lets LifePilot open apps " +
            "while you're in another one.", Assistant.chosen(context), "Choose") {
            open(it, Intent(AndroidSettings.ACTION_VOICE_INPUT_SETTINGS), Intent(AndroidSettings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS)) })
        if (context.packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY)) {
            add(Step("Contacts and calls", "“Call Mom.” “Tell Riya I'm running late.” Names are looked up here and stay on the phone.",
                granted(context, Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE), "Allow",
                ask(Manifest.permission.READ_CONTACTS, Manifest.permission.CALL_PHONE)))
        }
        if (FULL) add(Step("Notifications", "“Any messages?” “Answer Riya: yes, at 8.” Looked at only when you ask. One-time codes are left out.",
            Notices.on(context), "Allow") { Notices.openSetting(it) })
    }

    /** The button that may help when the laptop can't be reached: the phone's own connection first, then Tailscale. */
    fun forReaching(from: Activity): Pair<String, () -> Unit> {
        if (!Api.online(from)) return "Internet settings" to {
            open(from, Intent(AndroidSettings.Panel.ACTION_INTERNET_CONNECTIVITY), Intent(AndroidSettings.ACTION_WIRELESS_SETTINGS)) }
        val app = from.packageManager.getLaunchIntentForPackage(TAILSCALE)
        val store = Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$TAILSCALE"))
        return (if (app != null) "Open Tailscale" else "Get Tailscale") to { open(from, app ?: store) }
    }

    private const val TAILSCALE = "com.tailscale.ipn"

    /** The app was installed from a file, so Android may hold back some settings until you say it's fine. */
    const val RESTRICTED = "If Android says a setting is restricted: open App info, tap ⋮ at the top, then Allow restricted settings, and try again."

    /** Asks Android to add the Talk button to the quick settings panel. */
    fun addTile(from: Activity) {
        if (Build.VERSION.SDK_INT < 33) return
        from.getSystemService(StatusBarManager::class.java).requestAddTileService(ComponentName(from, TalkTile::class.java),
            from.getString(R.string.app_name), Icon.createWithResource(from, R.drawable.ic_ring), from.mainExecutor) { }
    }

    /** Asks your home screen to add the Talk button. False when it can't. */
    fun addWidget(from: Activity): Boolean {
        val widgets = AppWidgetManager.getInstance(from)
        return widgets.isRequestPinAppWidgetSupported && widgets.requestPinAppWidget(ComponentName(from, TalkWidget::class.java), null, null)
    }
}
