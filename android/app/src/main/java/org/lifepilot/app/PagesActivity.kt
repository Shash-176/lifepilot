package org.lifepilot.app

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.ViewGroup
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.launch

/**
 * LifePilot's other pages inside the app: the conversation, your apps, your money.
 *
 * The browser and the app show the same pages, so they never differ. The token goes in the address's #fragment, which
 * the page reads and never sends anywhere. Talking stays native, what LifePilot does on the phone is done by the app,
 * and an app's sign-in opens in your browser, where you may be signed in already.
 */
class PagesActivity : ComponentActivity() {
    internal lateinit var web: WebView
        private set
    private var chosen: ValueCallback<Array<Uri>>? = null
    private var loaded by mutableFloatStateOf(0f)             // how far the page is, from 0 to 1
    private var trouble by mutableStateOf<PageTrouble?>(null)
    private var page = ""
    private var shared = ""

    /** A bank statement to import, for example. */
    private val choose = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        chosen?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(it.resultCode, it.data))
        chosen = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dark = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(dark, dark)
        val prefs = Settings(this)
        if (!prefs.configured) { finish(); return }
        val server = Uri.parse(prefs.serverUrl)

        web = WebView(this)
        web.layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)   // or a page can't tell its height
        web.setBackgroundColor(android.graphics.Color.rgb(0x0a, 0x0e, 0x14))
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.allowFileAccess = false
        web.settings.allowContentAccess = false
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                val here = url.scheme == server.scheme && url.host == server.host && url.port == server.port
                if (!here || url.path.orEmpty().startsWith("/connect/")) { browse(url); return true }
                if (url.path in TALKING) { talk(Logic.fragmentParams(url.fragment)); return true }
                return false
            }

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (!request.isForMainFrame) return
                val fix = SetUp.forReaching(this@PagesActivity)
                trouble = PageTrouble(Api.unreachable(this@PagesActivity), "Try again" to { trouble = null; view.reload() }, fix)
            }

            /** Android may stop the page to free memory. Unless that's handled here, it stops the whole app, talk and all. */
            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                val page = view.url?.substringBefore('#')
                if (!detail.didCrash()) recreate()
                else trouble = PageTrouble("This page stopped working.", "Try again" to { recreate() },
                    page?.let { "Open in the browser" to { browse(Uri.parse(it)); finish() } })
                return true
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView, percent: Int) { loaded = percent / 100f }

            override fun onShowFileChooser(view: WebView, done: ValueCallback<Array<Uri>>, wants: FileChooserParams): Boolean {
                chosen?.onReceiveValue(null)
                chosen = done
                // Files from a bank often come without a proper type, so any file can be picked.
                choose.launch(Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"))
                return true
            }
        }
        window.decorView.setBackgroundColor(android.graphics.Color.rgb(0x0a, 0x0e, 0x14))
        setContent { LifePilotTheme { PageScreen(web, loaded, trouble) } }
        look(intent)
        // A page that stopped before it showed anything leaves nothing to go back to.
        if (savedInstanceState == null || (web.restoreState(savedInstanceState)?.size ?: 0) == 0) load()
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (trouble == null && web.canGoBack()) return web.goBack()
                if (isTaskRoot) startActivity(MainActivity.show(this@PagesActivity))    // opened from a notification
                finish()
            }
        })
        lifecycleScope.launch {      // what you write on the chat page may need something done on the phone
            repeatOnLifecycle(Lifecycle.State.STARTED) { Line.helpWhile(this@PagesActivity) { awaitCancellation() } }
        }
        lifecycleScope.launch {      // and LifePilot can ring here, too
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                Reach.hold(this@PagesActivity, this@PagesActivity)
                try { awaitCancellation() } finally { Reach.letGo(this@PagesActivity, this@PagesActivity) }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        look(intent)
        load()
    }

    private fun look(intent: Intent) {
        page = intent.getStringExtra(PAGE) ?: "/chat"
        shared = intent.getStringExtra(SHARED).orEmpty()
    }

    /** What's in the notifications is on the chat page as well. After a new intent this runs, too. */
    override fun onResume() {
        super.onResume()
        chatting = page == "/chat"
        if (chatting) Notes.seen(this)
    }

    override fun onPause() { super.onPause(); chatting = false }

    private fun load() {
        val prefs = Settings(this)
        trouble = null
        web.loadUrl(Logic.pageUrl(prefs.serverUrl, page, prefs.token, prefs.deviceId, PhoneActions(this).can(), shared))
    }

    private fun browse(url: Uri) {
        if (url.scheme != "https" && url.scheme != "http") return
        try { startActivity(Intent(Intent.ACTION_VIEW, url)) } catch (_: Exception) { }
    }

    /** The page's Talk link, or its Answer button while LifePilot is calling. */
    private fun talk(params: Map<String, String>) {
        val ringing = params["answer"]
        if (ringing != null) startActivity(CallActivity.intent(this, IncomingCall(ringing, params["reason"].orEmpty()), CallActivity.ANSWER))
        else startActivity(MainActivity.show(this).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        if (::web.isInitialized) web.saveState(outState)
    }

    override fun onDestroy() {
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }

    companion object {
        private const val PAGE = "page"
        private const val SHARED = "shared"
        /** The conversation is on the screen right now. */
        var chatting = false
            private set
        private val TALKING = setOf("/", "/talk", "/call")

        fun intent(context: Context, page: String, shared: String = ""): Intent =
            Intent(context, PagesActivity::class.java).putExtra(PAGE, page).putExtra(SHARED, shared)
    }
}
