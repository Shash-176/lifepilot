package org.lifepilot.app

import android.Manifest
import android.app.KeyguardManager
import android.app.Notification
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.webrtc.PeerConnection.PeerConnectionState

/**
 * Runs a talk: a foreground service that holds the microphone, so the talk goes on while you look at another app.
 *
 * A talk you start opens at once, quiets your music and gives it back afterwards. A call from LifePilot is also
 * registered with Android's call system (Core-Telecom), so the phone treats it like any other call.
 *
 * Between talks the service stays, so that LifePilot can reach you while the app is closed (Reach.kt). With "Hey Jarvis"
 * turned on it also listens for that name, on the phone itself.
 *
 * Everything here runs on the main thread, except what waits for the network or the phone.
 */
class TalkService : Service() {

    /** One talk, from the tap to the last word. */
    private class Talk(val call: IncomingCall?, val byName: Boolean) {
        var id = ""                                // what the laptop calls it
        var heard = false                          // LifePilot is there and listening
        var over = false                           // LifePilot said goodbye
        var spoken = false                         // you said something
        var after: PhoneActions.After? = null      // what starts when it's over
        var spokeSince = false                     // it said something after that was agreed
        var leave: Job? = null
        var lost: Job? = null                      // a dropped line may come back by itself. If it doesn't,
        var again: Job? = null                     // this gets a new one
        var brokeAt = 0L                           // since when there's none
        var redials = 0                            // since somebody last said something
        var before: Pair<Phase, String>? = null    // what the screen said when it dropped
        val unsent = mutableListOf<JSONObject>()
        var known: KnownCall? = null
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val steps = Mutex()                    // one step on the phone at a time
    private lateinit var settings: Settings
    private lateinit var phone: PhoneActions
    private lateinit var sound: Sound
    private var talk: Talk? = null
    private var line: Wire? = null
    private var wake: WakeWord? = null
    private var ears = false                       // Android lets this service use the microphone while you're elsewhere
    private var second = false                     // it was started in place of one that Android refused the microphone

    override fun onCreate() {
        super.onCreate()
        settings = Settings(this)
        phone = PhoneActions(this, Line::show)
        sound = Sound(this) { end() }
        now = this
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        second = intent?.getBooleanExtra(SECOND, false) == true
        when (intent?.action) {
            TALK -> begin(null, intent.getStringExtra(SAY))
            ANSWER -> begin(IncomingCall(intent.getStringExtra(ID).orEmpty(), intent.getStringExtra(REASON).orEmpty()), null)
            else -> if (talk == null) rest()
        }
        return if (Settings(this).reach) START_STICKY else START_NOT_STICKY
    }

    private val mic = if (Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0
    private val micAndCall = if (Build.VERSION.SDK_INT >= 30) mic or ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL else 0
    private val inTouch = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0

    /** Stays in the foreground as the first of these kinds that Android allows. */
    private fun foreground(note: Notification, vararg kinds: Int): Boolean {
        for (kind in kinds) {
            try {
                ServiceCompat.startForeground(this, CallNotifications.LIVE_ID, note, kind)
                return true
            } catch (e: Exception) { Log.w(TAG, "foreground service type $kind refused", e) }
        }
        return false
    }

    /**
     * Android 15 and newer never gives the microphone to a service that began when the phone started, however long ago that
     * was. This one does begin then, to stay in touch with the laptop. So it makes way for a new one, which gets it.
     * False when this is the new one already, and it was refused as well.
     */
    private fun makeWay(intent: Intent): Boolean {
        if (second) return false
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
        if (!send(this, intent.putExtra(SECOND, true))) return false
        talk = null                                // it's the new one's
        return true
    }

    // ------------------------------------------------------------ a talk
    private fun begin(call: IncomingCall?, say: String?, byName: Boolean = false) {
        if (talk != null) { say?.let { send(JSONObject().put("type", "text").put("text", it)) }; return }
        wake?.stop(); wake = null                  // one microphone, and it's yours now
        val t = Talk(call, byName)
        talk = t
        Line.mine.clear(); Line.theirs.clear()
        Line.change { TalkView(phase = Phase.Connecting, open = true, call = call) }
        if (!(if (call != null) foreground(CallNotifications.talking(this), micAndCall, mic) else foreground(CallNotifications.talking(this), mic))) {
            if (makeWay(if (call != null) answering(this, call) else talking(this, say))) return
            return end("Android didn't let LifePilot use the microphone. Open LifePilot and tap the ring.")
        }
        scope.launch {
            try { open(t, say) } catch (e: Exception) {
                Log.w(TAG, "couldn't open the line", e)
                if (talk === t) end(Api.words(e, this@TalkService))
            }
        }
    }

    private suspend fun open(t: Talk, say: String?) {
        val known = t.call != null && Build.VERSION.SDK_INT >= 34
        sound.start(alone = !known)
        if (known) t.known = KnownCall(this, unknown = { if (talk === t) sound.hold() }) { why -> if (talk === t) end(why) }
        say?.let { t.unsent += JSONObject().put("type", "text").put("text", it) }
        connect(t) { api, offer -> if (t.call == null) api.talk(offer, phone.can()) else api.answer(t.call.id, offer, phone.can()) }
    }

    /** Gets the line itself. `ask` hands the phone's offer to the laptop. */
    private suspend fun connect(t: Talk, ask: (Api, String) -> JSONObject) {
        val api = Api(settings)
        var c: Wire? = null
        c = dial(this, settings.home?.ice.orEmpty(), Line.mine, Line.theirs,
            { s -> scope.launch { if (line === c) changed(t, s) } }, { m -> scope.launch { if (line === c) take(t, m) } })
        line = c
        t.unsent.forEach(c::send); t.unsent.clear()
        c.connect(muted = Line.view.value.muted) { offer ->
            withContext(Dispatchers.IO) {
                val answer = ask(api, offer)
                t.id = answer.optString("call_id", t.call?.id.orEmpty())
                answer.getString("sdp") to answer.optString("type", "answer")
            }
        }
    }

    private fun changed(t: Talk, s: PeerConnectionState) {
        if (talk !== t) return
        Log.i(TAG, "the line is $s")
        t.lost?.cancel()
        when (s) {
            PeerConnectionState.FAILED -> redial(t)
            PeerConnectionState.CLOSED -> end()
            PeerConnectionState.DISCONNECTED -> {
                t.before = Line.view.value.run { phase to what }
                Line.change { it.copy(phase = Phase.Connecting, what = BACK) }
                t.lost = scope.launch { delay(LOST_MS); redial(t) }
            }
            PeerConnectionState.CONNECTED -> t.before?.let { (phase, what) ->
                t.before = null
                Line.change { if (it.phase == Phase.Connecting) it.copy(phase = phase, what = what) else it }
            }
            else -> {}
        }
    }

    /** The line is gone and nobody hung up: gets a new one. LifePilot goes on where you were. */
    private fun redial(t: Talk) {
        if (talk !== t) return
        if (t.over || t.after != null) return end()              // it was about to end anyway
        if (!t.heard || t.redials++ == MOST_REDIALS) return end(DROPPED)
        if (t.brokeAt == 0L) t.brokeAt = SystemClock.elapsedRealtime()
        t.before = null
        Line.change { v -> v.copy(phase = Phase.Connecting, what = BACK, cards = v.cards.filterNot { it is Card.Ask }) }
        hangUp()
        t.again?.cancel()
        t.again = scope.launch {
            var pause = 500L
            while (SystemClock.elapsedRealtime() - t.brokeAt < REDIAL_MS) {
                try {
                    return@launch connect(t) { api, offer -> api.talk(offer, phone.can(), again = t.id) }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {                         // the laptop or the network is away for a moment
                    Log.i(TAG, "no line yet: $e")
                    hangUp()
                    if (e is ApiException && !e.away) return@launch end(if (e.code == 409) "" else Api.words(e, this@TalkService))
                }
                delay(pause)
                pause = minOf(pause * 2, 4_000)
            }
            end(DROPPED)
        }
    }

    /** Something from LifePilot over the open line. */
    private fun take(t: Talk, m: JSONObject) {
        if (talk !== t) return
        when (m.optString("type")) {
            "do" -> scope.launch { carryOut(t, m) }
            "signalling" -> if (m.optJSONObject("message")?.optString("type") == "peerLeft") redial(t)     // or it was goodbye
            "state" -> {
                if (!t.heard || t.brokeAt != 0L) Sound.chime(listening = true)
                if (!t.heard && t.byName) scope.launch { delay(NOBODY_MS); if (talk === t && !t.spoken) end() }
                t.heard = true; t.brokeAt = 0L; t.before = null
                Line.change { it.after(m) }
                if (t.after != null) when (Line.view.value.phase) {
                    Phase.Speaking -> { t.spokeSince = true; leaveIn(t, LAST_WORDS_MS) }
                    Phase.Listening -> if (t.spokeSince) leaveIn(t, BREATH_MS)
                    else -> {}
                }
            }
            else -> {
                when (m.optString("type")) {
                    "caption" -> { t.redials = 0; if (m.optString("who") == "you") t.spoken = true }
                    "bye" -> t.over = true
                }
                Line.change { it.after(m) }
            }
        }
    }

    private suspend fun carryOut(t: Talk, m: JSONObject) {
        val answer = steps.withLock {
            withContext(Dispatchers.IO) { phone.act(m.optString("action"), m.optJSONObject("args") ?: JSONObject()) }
        }
        if (talk !== t) return
        line?.send(answer.json().put("type", "did").put("id", m.optString("id")))
        if (answer.after != null) { t.after = answer.after; t.spokeSince = false; leaveIn(t, LAST_WORDS_MS) }
    }

    /** Music or a phone call is waiting for this talk to end, so it ends once LifePilot has said its last words. */
    private fun leaveIn(t: Talk, ms: Long) {
        t.leave?.cancel()
        t.leave = scope.launch { delay(ms); if (talk === t) end() }
    }

    private fun send(m: JSONObject) { line?.send(m) ?: talk?.unsent?.add(m) }

    private fun hangUp() { line?.close(); line = null }

    private fun mute() {
        val muted = !Line.view.value.muted
        line?.setMuted(muted)
        if (muted) Line.mine.clear()
        Line.change { it.copy(muted = muted) }
    }

    private fun end(why: String = "") {
        val t = talk ?: return
        talk = null
        t.leave?.cancel(); t.lost?.cancel(); t.again?.cancel()
        hangUp()
        if (Build.VERSION.SDK_INT >= 34) t.known?.end()
        sound.stop()
        if (t.heard) Sound.chime(listening = false)
        Line.change { v -> v.copy(phase = Phase.Idle, what = "", open = false, muted = false, call = null,
            cards = v.cards.filterNot { it is Card.Ask }, trouble = why.ifEmpty { v.trouble },
            rate = t.call?.id.takeIf { t.heard }) }
        val after = t.after
        if (after == null) rest() else scope.launch {
            delay(HANDOVER_MS)                      // so what starts next finds the sound free
            Follow.on(this@TalkService, after)
            if (talk == null) rest()
        }
    }

    // ------------------------------------------------------------ between talks
    /** Listens for its name when you turned that on, stays in touch with the laptop, or goes away when it needn't do either. */
    private fun rest() {
        val wanted = settings.wakeWord && settings.configured &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        // Android gives the microphone to a service that began in front of you, or that belongs to your assistant app. After
        // a restart it's neither, and would only hear silence.
        ears = ears || InFront.now || Assistant.active(this)
        val listens = wanted && ears && foreground(CallNotifications.waiting(this), mic)
        if (wanted && ears && !listens && makeWay(of(this, REST))) return
        if (listens) { if (wake == null) wake = listen(this) { scope.launch { called() } }.also { it.start() } }
        else { wake?.stop(); wake = null }

        val deaf = wanted && !listens
        val staysInTouch = settings.reach && settings.configured && !settings.pushed
        if (listens || staysInTouch && foreground(CallNotifications.inTouch(this), inTouch)) {
            if (staysInTouch) Reach.hold(this, this) else Reach.letGo(this, this)
            Alarms.check(this, staysInTouch)
            if (deaf) CallNotifications.listenAgain(this) else CallNotifications.cancelListenAgain(this)
            return
        }
        if (deaf) CallNotifications.listenAgain(this)
        Reach.letGo(this, this)
        Alarms.check(this, false)
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    /** Someone said its name. */
    private fun called() {
        if (talk != null || wake == null) return
        val locked = getSystemService(KeyguardManager::class.java).isKeyguardLocked
        if (locked && !settings.talkWhenLocked) { CallNotifications.unlockToTalk(this); return }
        begin(null, null, byName = true)
        if (InFront.mayOpen(this)) startActivity(MainActivity.show(this))
    }

    override fun onDestroy() {
        end()
        wake?.stop(); wake = null
        Reach.letGo(this, this)
        scope.cancel()
        now = null
        super.onDestroy()
    }

    companion object {
        private const val TAG = "LifePilotTalk"
        private const val TALK = "talk"
        private const val ANSWER = "answer"
        private const val REST = "rest"
        private const val SAY = "say"
        private const val ID = "id"
        private const val REASON = "reason"
        private const val SECOND = "second"
        private const val DROPPED = "The line dropped. Tap to pick it up again."
        private const val BACK = "Getting the line back"
        private const val LOST_MS = 5_000L          // how long a dropped line may take to come back by itself,
        private const val REDIAL_MS = 30_000L       // and a new one to be got
        private const val MOST_REDIALS = 5
        private const val LAST_WORDS_MS = 8_000L
        private const val BREATH_MS = 900L          // it pauses between sentences
        private const val HANDOVER_MS = 300L
        private const val NOBODY_MS = 8_000L        // its name was only mentioned, or said on TV

        private var now: TalkService? = null

        /** How a line is opened and how it listens for its name. Tests put stand-ins here, for they have no microphone. */
        internal var dial: (Context, List<String>, Voice, Voice, (PeerConnectionState) -> Unit, (JSONObject) -> Unit) -> Wire = ::WebRtcCall
        internal var listen: (Context, () -> Unit) -> WakeWord = ::WakeWord

        private fun send(context: Context, intent: Intent): Boolean {
            try { context.startService(intent) } catch (_: IllegalStateException) {
                try { ContextCompat.startForegroundService(context, intent) } catch (e: Exception) {
                    Log.w(TAG, "Android didn't let ${intent.action} start", e)
                    if (intent.action != REST) Line.change { it.copy(trouble = "Android didn't let that start. Open LifePilot and tap the ring.") }
                    return false
                }
            }
            return true
        }

        private fun of(context: Context, action: String) = Intent(context, TalkService::class.java).setAction(action)
        private fun talking(context: Context, say: String?) = of(context, TALK).putExtra(SAY, say)
        private fun answering(context: Context, call: IncomingCall) = of(context, ANSWER).putExtra(ID, call.id).putExtra(REASON, call.reason)

        /** Starts a talk, or says something in the one that's open. The microphone has to be allowed already. */
        fun talk(context: Context, say: String? = null) { send(context, talking(context, say)) }

        /** Answers LifePilot's call. */
        fun answer(context: Context, call: IncomingCall) {
            Rings.taken(context)
            send(context, answering(context, call))
        }

        /** Stays, listens for its name, or goes: whichever your settings say now. */
        fun refresh(context: Context) {
            val stays = Settings(context).run { configured && (wakeWord || reach && !pushed) }
            if (now != null || stays) send(context, of(context, REST))
        }

        fun end() { now?.end() }
        fun toggleMute() { now?.takeIf { it.talk != null }?.mute() }
        fun toggleSpeaker() { now?.takeIf { it.talk != null }?.sound?.speaker(!Line.view.value.speaker) }

        /** Puts typed words into the open talk. False when there's none. */
        fun say(text: String): Boolean {
            val here = now?.takeIf { it.talk != null } ?: return false
            here.send(JSONObject().put("type", "text").put("text", text))
            return true
        }

        fun answer(ask: String, yes: Boolean) { now?.send(JSONObject().put("type", "answer").put("id", ask).put("yes", yes)) }
    }
}
