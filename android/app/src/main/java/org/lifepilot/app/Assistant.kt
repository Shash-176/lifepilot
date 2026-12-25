package org.lifepilot.app

import android.app.role.RoleManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.speech.RecognitionService
import android.speech.SpeechRecognizer

/**
 * LifePilot as the phone's assistant app, once you choose it in Android's settings: hold the power button and talk.
 *
 * Android keeps the assistant's service running. That's also what lets LifePilot open an app while you're in another
 * one, and listen for its name again after the phone restarts. On Android 10 and 11 choosing it would also replace the
 * phone's speech recogniser, so there the assistant is a plain activity (see the manifest).
 */
object Assistant {
    /** It's the assistant, and Android is running its service. */
    fun active(context: Context): Boolean = Build.VERSION.SDK_INT >= 31 &&
        VoiceInteractionService.isActiveService(context, ComponentName(context, AssistantService::class.java))

    fun chosen(context: Context): Boolean = active(context) ||
        context.getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_ASSISTANT)
}

class AssistantService : VoiceInteractionService() {
    override fun onReady() {
        super.onReady()
        TalkService.refresh(this)
    }
}

/** The power button was held: open LifePilot, already listening. */
class AssistantSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession = object : VoiceInteractionSession(this) {
        override fun onPrepareShow(args: Bundle?, showFlags: Int) {
            super.onPrepareShow(args, showFlags)
            setUiEnabled(false)
        }

        override fun onShow(args: Bundle?, showFlags: Int) {
            super.onShow(args, showFlags)
            startAssistantActivity(MainActivity.talk(context))
            finish()
        }
    }
}

/** Android wants an assistant to name a speech recogniser. LifePilot hears you its own way, so this one only declines. */
class NoRecognition : RecognitionService() {
    override fun onStartListening(intent: Intent?, listener: Callback?) { listener?.error(SpeechRecognizer.ERROR_CLIENT) }
    override fun onStopListening(listener: Callback?) {}
    override fun onCancel(listener: Callback?) {}
}
