package org.lifepilot.app

import android.content.ComponentName
import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.os.OutcomeReceiver
import android.telecom.CallAttributes
import android.telecom.CallControl
import android.telecom.CallControlCallback
import android.telecom.CallEndpoint
import android.telecom.CallEventCallback
import android.telecom.CallException
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import androidx.annotation.RequiresApi
import java.util.function.Consumer

/**
 * A call from LifePilot that Android knows to be a call: music waits, your headset, watch or car can hang it up, and it
 * makes way for a phone call that you take. Before Android 14 it holds the sound by itself instead, like a talk.
 *
 * `unknown` is called when Android won't have it, `ended` when it's over for Android, with what to say about it.
 *
 * Google's own library for this (core-telecom 1.1.0) stops waiting for a slow phone after five seconds, and Android then
 * goes on believing that LifePilot is ringing.
 */
@RequiresApi(34)
class KnownCall(context: Context, private val unknown: () -> Unit, private val ended: (String) -> Unit) {
    private val main = context.mainExecutor
    private var control: CallControl? = null
    private var over = false

    /** What the headset, the car or another call wants from this one. */
    private val asks = object : CallControlCallback {
        override fun onSetActive(done: Consumer<Boolean>) = done.accept(true)
        override fun onAnswer(videoState: Int, done: Consumer<Boolean>) = done.accept(true)
        override fun onCallStreamingStarted(done: Consumer<Boolean>) = done.accept(false)
        override fun onSetInactive(done: Consumer<Boolean>) { done.accept(true); ended("Ended for another call.") }
        override fun onDisconnect(cause: DisconnectCause, done: Consumer<Boolean>) { done.accept(true); ended("") }
    }

    private val news = object : CallEventCallback {
        override fun onCallEndpointChanged(now: CallEndpoint) {}
        override fun onAvailableCallEndpointsChanged(now: List<CallEndpoint>) {}
        override fun onMuteStateChanged(muted: Boolean) {}
        override fun onCallStreamingFailed(reason: Int) {}
        override fun onEvent(event: String, extras: Bundle) {}
    }

    init {
        try {
            val telecom = context.getSystemService(TelecomManager::class.java)
            val account = PhoneAccountHandle(ComponentName(context, TalkService::class.java), "lifepilot")
            telecom.registerPhoneAccount(PhoneAccount.builder(account, "LifePilot")
                .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED or PhoneAccount.CAPABILITY_SUPPORTS_TRANSACTIONAL_OPERATIONS)
                .setExtras(Bundle().apply { putBoolean("lifepilot", true) })          // some phones can't do without any
                .build())
            val about = CallAttributes.Builder(account, CallAttributes.DIRECTION_INCOMING, "LifePilot", Uri.parse("lifepilot:assistant"))
                .setCallType(CallAttributes.AUDIO_CALL).setCallCapabilities(CallAttributes.SUPPORTS_SET_INACTIVE).build()
            telecom.addCall(about, main, object : OutcomeReceiver<CallControl, CallException> {
                override fun onResult(c: CallControl) {
                    control = c
                    if (over) end() else c.answer(CallAttributes.AUDIO_CALL, main, orElse { unknown() })
                }
                override fun onError(e: CallException) = failed(e)
            }, asks, news)
        } catch (e: Exception) { failed(e) }
    }

    /** It's over here. If Android hasn't taken note of the call yet, it ends there as soon as it has. */
    fun end() {
        over = true
        control?.disconnect(DisconnectCause(DisconnectCause.LOCAL), main, orElse { })
    }

    private fun failed(e: Exception) {
        Log.w(TAG, "Android doesn't know of this call", e)
        if (!over) unknown()
    }

    private fun orElse(failed: () -> Unit) = object : OutcomeReceiver<Void, CallException> {
        override fun onResult(done: Void?) {}
        override fun onError(e: CallException) = failed()
    }

    private companion object { const val TAG = "LifePilotTalk" }
}
