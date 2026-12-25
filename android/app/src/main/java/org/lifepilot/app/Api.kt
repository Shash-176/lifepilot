package org.lifepilot.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.net.InetAddress
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resumeWithException

/** The server said no, in words that can be shown. `code` is its HTTP status. `away`: Tailscale answered, and nobody behind it. */
class ApiException(message: String, val code: Int = 0, val away: Boolean = false) : IOException(message)

/** What the home screen shows before you say anything (GET /v1/home). */
class Home(val name: String, val glance: List<Pair<String, String>>, val say: List<String>, val voice: Boolean,
           val voiceNeeds: String, val ice: List<String>, val json: String) {
    companion object {
        fun from(text: String): Home? = try {
            val o = JSONObject(text)
            Home(if (o.isNull("name")) "" else o.optString("name"),
                o.optJSONArray("glance").each { getJSONObject(it) }.map { it.getString("text") to it.optString("page") },
                o.optJSONArray("say").each { getString(it) }, o.optBoolean("voice", true),
                if (o.isNull("voice_needs")) "" else o.optString("voice_needs"),
                o.optJSONArray("ice").each { getString(it) }, text)
        } catch (_: JSONException) { null }
    }
}

private fun <T> JSONArray?.each(at: JSONArray.(Int) -> T): List<T> = if (this == null) emptyList() else (0 until length()).map { at(it) }

/** Talks to the LifePilot server. Every call blocks: run it off the main thread. */
class Api(private val settings: Settings) {

    constructor(context: Context) : this(Settings(context))

    private val json = "application/json".toMediaType()

    private fun send(method: String, path: String, body: JSONObject? = null, http: OkHttpClient = client): String {
        if (!settings.configured) throw ApiException("Connect this phone to LifePilot first.")
        val req = Request.Builder()
            .url(settings.serverUrl + path)
            .header("Authorization", "Bearer " + settings.token)
            .method(method, body?.toString()?.toRequestBody(json) ?: if (method == "POST") "{}".toRequestBody(json) else null)
            .build()
        return read(req, http)
    }

    /** Tells the server this phone exists. Returns whether the server can ring it by push. */
    fun registerDevice(): Boolean {
        val body = JSONObject()
            .put("device", settings.deviceId)
            .put("platform", "android")
            .put("name", Build.MANUFACTURER + " " + Build.MODEL)
        settings.pushToken?.let { body.put("push_token", it) }
        return JSONObject(send("POST", "/v1/devices", body)).optBoolean("can_ring")
    }

    /** The open question (Reach.kt): answered as soon as the laptop has something, or after `wait` seconds. */
    suspend fun reach(wait: Int, ringing: String, due: Boolean): JSONObject {
        if (!settings.configured) throw ApiException("Connect this phone to LifePilot first.")
        val url = (settings.serverUrl + "/v1/reach").toHttpUrl().newBuilder().addQueryParameter("device", settings.deviceId)
            .addQueryParameter("stamp", settings.aheadStamp).addQueryParameter("wait", wait.toString())
            .addQueryParameter("ringing", ringing).addQueryParameter("due", due.toString())
        settings.reachedUpTo?.let { url.addQueryParameter("after", it.toString()) }
        val call = client.newBuilder().readTimeout(wait + 30L, TimeUnit.SECONDS).build()
            .newCall(Request.Builder().url(url.build()).header("Authorization", "Bearer " + settings.token).build())
        return suspendCancellableCoroutine { cont ->
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = cont.resumeWithException(e)
                override fun onResponse(call: Call, response: Response) = cont.resumeWith(runCatching {
                    try { JSONObject(read(response)) } catch (_: JSONException) { throw IOException("not LifePilot's answer") } })
            })
        }
    }

    /** One of LifePilot's commands, done by you with a tap. Returns what it says. */
    fun command(name: String, args: JSONObject): String =
        JSONObject(send("POST", "/v1/commands/$name", JSONObject().put("args", args).put("source", "app"))).getString("message")

    /** The greeting, what matters now and how to connect. Also kept for next time. */
    fun home(): Home {
        val home = Home.from(send("GET", "/v1/home")) ?: throw ApiException("LifePilot's answer didn't make sense.")
        settings.home = home
        return home
    }

    /**
     * Opens a line for a talk you start: the phone's WebRTC offer goes out, the server's answer comes back. `again`: the
     * talk whose line broke, to go on with that one.
     */
    fun talk(sdp: String, can: List<String>, again: String = ""): JSONObject = JSONObject(
        if (again.isEmpty()) send("POST", "/v1/talk", mine(sdp, can)) else send("POST", "/v1/talk", mine(sdp, can).put("again", again), brisk))

    private fun mine(sdp: String, can: List<String>) = offer(sdp, can).put("device", settings.deviceId)

    private fun offer(sdp: String, can: List<String>) =
        JSONObject().put("sdp", sdp).put("type", "offer").put("can", JSONArray(can))

    /** Says something in writing. Returns the new entries of the conversation. */
    fun chat(text: String, can: List<String>): JSONArray = JSONObject(send("POST", "/v1/chat",
        JSONObject().put("text", text).put("door", "app").put("device", settings.deviceId).put("can", JSONArray(can)),
        patient)).getJSONArray("messages")

    /** The next step LifePilot wants done on this phone while it answers something written, waiting a while for one. */
    fun nextSteps(waitSeconds: Int): JSONArray =
        JSONArray(send("GET", "/v1/phone/do?device=${settings.deviceId}&wait=$waitSeconds", null, patient))

    fun stepDone(id: String, answer: PhoneActions.Answer) {
        send("POST", "/v1/phone/did", answer.json().put("device", settings.deviceId).put("id", id))
    }

    fun decline(callId: String) { send("POST", "/v1/calls/$callId/decline") }

    fun rate(callId: String, worthIt: Boolean) { send("POST", "/v1/calls/$callId/rate", JSONObject().put("worth_it", worthIt)) }

    /** Answers a call from LifePilot, the same way. */
    fun answer(callId: String, sdp: String, can: List<String>): JSONObject =
        JSONObject(send("POST", "/v1/calls/$callId/webrtc", offer(sdp, can)))

    /** Bank alerts, as {"text", "received"} objects. The server answers new, duplicate, ignored and so on. */
    fun sendBankMessages(messages: JSONArray): List<String> {
        val res = JSONObject(send("POST", "/v1/finance/sms", JSONObject().put("messages", messages))).getJSONArray("results")
        return (0 until res.length()).map { res.getString(it) }
    }

    companion object {
        val client: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()

        /** For a question that's asked again soon if it isn't answered. */
        private val brisk: OkHttpClient by lazy { client.newBuilder().callTimeout(8, TimeUnit.SECONDS).build() }

        /** For answers that take the model a while. */
        private val patient: OkHttpClient by lazy { client.newBuilder().readTimeout(180, TimeUnit.SECONDS).build() }

        private fun read(req: Request, http: OkHttpClient = client): String = read(http.newCall(req).execute())

        private fun read(answer: Response): String = answer.use { res ->
            val text = res.body.string()
            if (!res.isSuccessful) {
                val detail = try { JSONObject(text).optString("detail") } catch (_: JSONException) { "" }
                val away = detail.isBlank() && res.code in 502..504
                throw ApiException(detail.ifBlank { if (away) "LifePilot isn't running on the laptop right now. If it's just starting, " +
                    "try again in a minute." else "That didn't work (${res.code})." }, res.code, away)
            }
            text
        }

        /**
         * Asks a server to let this phone in without a token. It says yes to devices signed in to its owner's own
         * Tailscale account (pair.py on the server). Returns the token, or null when it wants you to give one.
         *
         * Only a server that Tailscale leads to is asked, for no other can know this phone. A stranger's would gladly say
         * yes, and then this phone would be theirs to talk with.
         */
        fun pair(server: String): String? {
            if (InetAddress.getAllByName(server.toHttpUrl().host).none(knownTo)) return null
            return try {
                JSONObject(read(Request.Builder().url("$server/v1/pair").header("X-LifePilot", "pair")
                    .post(ByteArray(0).toRequestBody()).build())).getString("token")
            } catch (e: ApiException) {
                if (e.code in listOf(401, 403, 404, 405)) null else throw e
            }
        }

        /** Where a server may be that can know this phone. Tests have theirs elsewhere. */
        internal var knownTo: (InetAddress) -> Boolean = Logic::onTailscale

        /** Whether the server lets this token in. */
        fun accepts(server: String, token: String): Boolean = try {
            read(Request.Builder().url("$server/v1/home").header("Authorization", "Bearer $token").build())
            true
        } catch (e: ApiException) { if (e.code == 401) false else throw e }

        /** What went wrong, for a person. */
        fun words(e: Throwable, context: Context): String = when {
            e is ApiException && e.code == 404 -> "LifePilot on the laptop is an older version. Update it, then try again."
            e is ApiException && e.code == 401 -> "LifePilot doesn't accept this phone any more. Connect it again."
            e is ApiException -> e.message ?: "That didn't work."
            e is IOException -> unreachable(context)
            else -> e.message ?: "Something went wrong."
        }

        fun unreachable(context: Context): String =
            if (online(context)) "LifePilot isn't reachable. Is the laptop on, and Tailscale?" else "This phone has no internet connection right now."

        /** Whether the phone itself has a connection. Tailscale's own doesn't count: it needs another one to work. */
        fun online(context: Context): Boolean {
            val net = context.getSystemService(ConnectivityManager::class.java)
            val has = net.getNetworkCapabilities(net.activeNetwork) ?: return false
            return listOf(NetworkCapabilities.TRANSPORT_WIFI, NetworkCapabilities.TRANSPORT_CELLULAR, NetworkCapabilities.TRANSPORT_ETHERNET,
                NetworkCapabilities.TRANSPORT_BLUETOOTH).any(has::hasTransport)
        }
    }
}

/**
 * LifePilot calling you: which call, and why. `own`: this phone rings by itself, for the laptop doesn't answer. `asked`:
 * you wanted to be called then, so it rings like an alarm you set.
 */
data class IncomingCall(val id: String, val reason: String, val text: String = "", val asked: Boolean = false) {
    val own: Boolean get() = id.startsWith(OWN)

    /** What it's about, in the words it would open with. */
    val about: String get() = text.ifBlank { reason }

    companion object { const val OWN = "own:" }
}
