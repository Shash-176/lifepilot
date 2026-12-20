package org.lifepilot.app

import android.content.Context
import android.os.Build
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

class ApiException(message: String) : IOException(message)

/** Talks to the LifePilot server. Every call blocks: run it off the main thread. */
class Api(private val settings: Settings) {

    constructor(context: Context) : this(Settings(context))

    private val json = "application/json".toMediaType()

    private fun send(method: String, path: String, body: JSONObject? = null): String {
        if (!settings.configured) throw ApiException("Set the server address and token first.")
        val req = Request.Builder()
            .url(settings.serverUrl + path)
            .header("Authorization", "Bearer " + settings.token)
            .method(method, body?.toString()?.toRequestBody(json) ?: if (method == "POST") "{}".toRequestBody(json) else null)
            .build()
        client.newCall(req).execute().use { res ->
            val text = res.body.string()
            if (!res.isSuccessful) {
                val detail = try { JSONObject(text).optString("detail", res.message) } catch (_: Exception) { res.message }
                throw ApiException("${res.code}: $detail")
            }
            return text
        }
    }

    fun health(): Boolean = try {
        client.newCall(Request.Builder().url(settings.serverUrl + "/health").build()).execute().use { it.isSuccessful }
    } catch (_: IOException) { false }

    /** Tells the server this phone exists. Returns whether the server can ring it by push. */
    fun registerDevice(): Boolean {
        val body = JSONObject()
            .put("device", settings.deviceId)
            .put("platform", "android")
            .put("name", Build.MANUFACTURER + " " + Build.MODEL)
        settings.pushToken?.let { body.put("push_token", it) }
        return JSONObject(send("POST", "/v1/devices", body)).optBoolean("can_ring")
    }

    fun pendingCalls(): List<IncomingCall> {
        val arr = JSONArray(send("GET", "/v1/calls/pending"))
        return (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            IncomingCall(o.getString("id"), o.optString("reason"), "")
        }
    }

    fun startCall(reason: String? = null, about: String? = null): String {
        val body = JSONObject()
        reason?.let { body.put("reason", it) }
        about?.let { body.put("about", it) }
        return JSONObject(send("POST", "/v1/calls", body)).getString("call_id")
    }

    fun decline(callId: String) { send("POST", "/v1/calls/$callId/decline") }

    fun rate(callId: String, worthIt: Boolean) { send("POST", "/v1/calls/$callId/rate", JSONObject().put("worth_it", worthIt)) }

    /** Sends the phone's WebRTC offer; the reply is the server's answer (sdp, type). */
    fun webrtcOffer(callId: String, sdp: String): JSONObject =
        JSONObject(send("POST", "/v1/calls/$callId/webrtc", JSONObject().put("sdp", sdp).put("type", "offer")))

    fun followups(): List<Logic.Followup> {
        val arr = JSONArray(send("GET", "/v1/followups"))
        return (0 until arr.length()).mapNotNull { i ->
            val o = arr.getJSONObject(i)
            Logic.parseTime(o.getString("due"))?.let { Logic.Followup(o.getLong("id"), o.getString("about"), it) }
        }
    }

    /** Bank alerts, as {"text", "received"} objects. The server answers new, duplicate, ignored and so on. */
    fun sendBankMessages(messages: JSONArray): List<String> {
        val res = JSONObject(send("POST", "/v1/finance/sms", JSONObject().put("messages", messages))).getJSONArray("results")
        return (0 until res.length()).map { res.getString(it) }
    }

    fun followupStatus(id: Long): String = JSONObject(send("GET", "/v1/followups/$id")).getString("status")

    companion object {
        val client: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()
    }
}

/** A call that is ringing, or that the person is starting. */
data class IncomingCall(val id: String, val reason: String, val text: String)
