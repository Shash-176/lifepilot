package org.lifepilot.app

import android.content.Context
import android.os.Looper
import com.sun.net.httpserver.HttpServer
import org.json.JSONObject
import org.robolectric.Shadows.shadowOf
import java.net.InetSocketAddress
import java.time.Duration
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors

/** A stand-in for the laptop: answers what a test tells it to and keeps what it was asked. */
class Laptop(context: Context) : AutoCloseable {
    class Asked(val method: String, val path: String, val body: JSONObject)

    val asked = CopyOnWriteArrayList<Asked>()
    private val answers = HashMap<String, () -> Pair<Int, String>>()
    private val threads = Executors.newCachedThreadPool()
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
        executor = threads
        createContext("/") { x ->
            val body = x.requestBody.readBytes().decodeToString()
            val path = x.requestURI.path
            asked += Asked(x.requestMethod, x.requestURI.toString(), if (body.startsWith("{")) JSONObject(body) else JSONObject())
            val (code, text) = if (path != "/v1/pair" && x.requestHeaders.getFirst("Authorization") != "Bearer secret") 401 to "{}"
                else synchronized(answers) { answers["${x.requestMethod} $path"] }?.invoke() ?: (404 to """{"detail":"Not found"}""")
            val out = text.toByteArray()
            x.responseHeaders.add("Content-Type", "application/json")
            x.sendResponseHeaders(code, out.size.toLong())
            x.responseBody.use { it.write(out) }
        }
        start()
    }

    init { Settings(context).connectTo("http://127.0.0.1:${server.address.port}", "secret") }

    fun on(what: String, code: Int = 200, answer: () -> String) = synchronized(answers) { answers[what] = { code to answer() } }

    override fun close() { server.stop(0); threads.shutdownNow() }
}

/** Lets the app's main thread run until `it` holds, for at most a few seconds of real time. */
fun until(what: String, it: () -> Boolean) {
    val end = System.nanoTime() + 5_000_000_000
    while (true) {
        shadowOf(Looper.getMainLooper()).idle()
        if (it()) return
        check(System.nanoTime() < end) { "Waited in vain for: $what" }
        Thread.sleep(5)
    }
}

/** Lets time pass on the phone. */
fun pass(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
