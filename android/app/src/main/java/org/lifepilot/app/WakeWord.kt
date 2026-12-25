package org.lifepilot.app

import android.content.Context

class WakeWord(context: Context, private val heard: () -> Unit) {
    fun start() {}
    fun stop() {}
}
