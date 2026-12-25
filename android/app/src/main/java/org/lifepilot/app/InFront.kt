package org.lifepilot.app

import android.app.Activity
import android.app.Application
import android.content.Context
import android.os.Bundle
import android.provider.Settings as AndroidSettings

/** Whether LifePilot is on the screen, which decides what Android lets it open. */
object InFront : Application.ActivityLifecycleCallbacks {
    private var started = 0
    val now: Boolean get() = started > 0

    /**
     * Android stops apps from opening things over what you're doing, except the one on the screen, your assistant app
     * and those you allowed to draw over others. It gives no error when it does, so ask here first.
     */
    fun mayOpen(context: Context): Boolean = now || Assistant.active(context) || AndroidSettings.canDrawOverlays(context)

    override fun onActivityStarted(activity: Activity) { started++ }
    override fun onActivityStopped(activity: Activity) { started-- }
    override fun onActivityCreated(activity: Activity, state: Bundle?) {}
    override fun onActivityResumed(activity: Activity) {}
    override fun onActivityPaused(activity: Activity) {}
    override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) {}
    override fun onActivityDestroyed(activity: Activity) {}
}
