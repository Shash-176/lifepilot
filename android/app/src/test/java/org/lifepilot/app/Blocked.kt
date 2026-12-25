package org.lifepilot.app

import android.app.Application
import android.content.pm.PackageManager

/**
 * What this version has of the four things that make Google Play Protect block a downloaded app in India and some other
 * countries (developers.google.com/android/play-protect/warning-dev-guidance).
 */
fun blocked(app: Application): List<String> {
    val all = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS or PackageManager.GET_SERVICES)
    val has = all.requestedPermissions.orEmpty().toList() + all.services.orEmpty().mapNotNull { it.permission }
    return listOf("BIND_ACCESSIBILITY_SERVICE", "BIND_NOTIFICATION_LISTENER_SERVICE", "READ_SMS", "RECEIVE_SMS")
        .map { "android.permission.$it" }.filter { it in has }
}
