package org.lifepilot.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException

/** Something LifePilot tells you. `keys` say which of the phone's own alarms it answers. */
data class Note(val id: Long, val text: String, val quiet: Boolean = false, val kind: String = "", val keys: List<String> = emptyList(),
                val task: Long? = null)

/** Something that's coming up, by this phone's clock: a reminder, or a call you asked for. */
data class Coming(val key: String, val at: Long, val text: String, val call: Boolean, val quiet: Boolean = false) {
    fun json(): JSONObject = JSONObject().put("key", key).put("at", at).put("text", text).put("call", call).put("quiet", quiet)

    companion object {
        fun from(o: JSONObject) = Coming(o.getString("key"), o.getLong("at"), o.getString("text"), o.optBoolean("call"), o.optBoolean("quiet"))
    }
}

/**
 * How LifePilot reaches you while the app is closed. The laptop's half is reach.py.
 *
 * The phone keeps one question open to the laptop, which answers the moment there's something: a note, a call, or a
 * change in what's coming up. What's coming up in the next two days is kept here as well, each with an exact alarm, so a
 * reminder comes at its minute even while the laptop sleeps (Alarms.kt). Both carry the same key, and whichever is
 * second is dropped.
 */
object Reach {
    private const val TAG = "LifePilotReach"
    private const val OPEN_S = 240                  // how long one question stays open
    private const val PAUSE_MS = 2_000L
    private const val LONGEST_PAUSE_MS = 300_000L
    private const val THERE_MS = 60_000L            // no failed try to connect takes this long
    private const val STALE_MS = (OPEN_S + 60) * 1000L
    private const val ASK_AT_MOST_MS = 1_000L       // once in this time, whatever the laptop answers

    /** Work that outlives the screen it started on. */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val holders = HashSet<Any>()
    private val taking = Mutex()                    // one answer at a time
    private var loop: Job? = null
    private var heard = 0L                          // when the laptop last answered, on the clock that runs while asleep
    private var watcher: Watcher? = null

    /** The phone's connection changed, so the open question may be hanging in the old one. */
    private class Watcher(val app: Context) : ConnectivityManager.NetworkCallback() {
        private val since = SystemClock.elapsedRealtime()
        override fun onAvailable(network: Network) { if (SystemClock.elapsedRealtime() - since > 1_000) afresh(app) }
    }

    /** Keeps the question open for as long as someone holds it: the app's screen, or the service while it's closed. */
    @Synchronized fun hold(context: Context, who: Any) {
        val app = context.applicationContext
        if (holders.isEmpty()) try {
            watcher = Watcher(app).also { app.getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(it) }
        } catch (e: RuntimeException) { Log.w(TAG, "can't watch the connection", e) }
        holders += who
        if (loop?.isActive != true) begin(app)
    }

    @Synchronized fun letGo(context: Context, who: Any) {
        if (!holders.remove(who) || holders.isNotEmpty()) return
        loop?.cancel(); loop = null
        try { watcher?.let { context.getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(it) } } catch (_: RuntimeException) { }
        watcher = null
    }

    /** Asks anew: there's a connection again, or this phone belongs to another laptop now. */
    @Synchronized fun afresh(context: Context) { if (holders.isNotEmpty()) begin(context.applicationContext) }

    /** Asks anew if the open question has gone quiet: a connection can die without either side noticing. */
    fun check(context: Context) { if (SystemClock.elapsedRealtime() - heard > STALE_MS) afresh(context) }

    private fun begin(app: Context) {
        loop?.cancel()
        loop = scope.launch {
            var pause = PAUSE_MS
            while (Settings(app).configured) {
                val began = SystemClock.elapsedRealtime()
                try {
                    ask(app, OPEN_S)
                    pause = PAUSE_MS
                    delay(maxOf(0, ASK_AT_MOST_MS - (SystemClock.elapsedRealtime() - began)))
                } catch (e: IOException) {
                    Log.i(TAG, "the laptop doesn't answer: ${e.javaClass.simpleName} ${(e as? ApiException)?.code ?: ""}")
                    if (SystemClock.elapsedRealtime() - began > THERE_MS) pause = PAUSE_MS     // it was there until a moment ago
                    if (e is ApiException && e.code in 400..499) pause = LONGEST_PAUSE_MS     // not now, and not in a moment either
                    delay(pause)
                    pause = minOf(pause * 2, LONGEST_PAUSE_MS)
                }
            }
        }
    }

    /** One question. `due`: something here is due this minute, so the laptop looks at its own list right away. */
    suspend fun ask(context: Context, waitSeconds: Int, due: Boolean = false) {
        val got = Api(context).reach(waitSeconds, Rings.known, due)
        heard = SystemClock.elapsedRealtime()
        val awake = context.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "lifepilot:reach")
        awake.acquire(10_000)
        try { taking.withLock { take(context, got) } } finally { if (awake.isHeld) awake.release() }
    }

    private fun take(context: Context, got: JSONObject) {
        val settings = Settings(context)
        val skew = Logic.parseTime(got.getString("now"))?.let { it.toEpochMilli() - System.currentTimeMillis() } ?: 0
        fun at(time: String): Long? = Logic.parseTime(time)?.let { it.toEpochMilli() - skew }                  // by this phone's clock
        got.optJSONArray("ahead")?.let { list ->
            Alarms.set(context, list.objects().mapNotNull {
                Coming(it.getString("key"), at(it.getString("at")) ?: return@mapNotNull null, it.getString("text"), it.optBoolean("call"), it.optBoolean("quiet"))
            })
        }
        if (got.has("quiet")) Quiet.set(context, at(got.getString("quiet")) ?: 0)
        for (n in got.optJSONArray("notices").objects()) {
            val note = Note(n.getLong("id"), n.getString("text"), n.optString("rung") == "silent note", n.optString("kind"),
                n.optJSONArray("keys").strings(), if (n.isNull("task_id")) null else n.optLong("task_id"))
            if (settings.tell(note.keys.ifEmpty { listOf("note:${note.id}") })) Notes.show(context, note)
        }
        got.optJSONArray("open")?.let { tasks -> Notes.open(context, (0 until tasks.length()).map { tasks.getLong(it) }) }
        settings.reached(got.getLong("after"), got.getString("stamp"))
        val calls = got.optJSONArray("calls").objects()
        for (c in calls) {
            val keys = c.optJSONArray("keys").strings()
            val call = IncomingCall(c.getString("id"), c.optString("reason"), c.optString("text"), asked = keys.any { it.startsWith("routine:") })
            if (settings.didItself(keys)) scope.launch { try { Api(context).decline(call.id) } catch (_: IOException) { } }
            else Rings.ring(context, call)
        }
        if (calls.isEmpty()) Rings.gone(context)
    }

    private fun JSONArray?.objects() = if (this == null) emptyList() else (0 until length()).map { getJSONObject(it) }
    private fun JSONArray?.strings() = if (this == null) emptyList() else (0 until length()).map { getString(it) }
}
