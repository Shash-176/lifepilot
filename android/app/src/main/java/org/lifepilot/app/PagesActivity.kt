package org.lifepilot.app

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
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
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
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
    private lateinit var web: WebView
    private var chosen: ValueCallback<Array<Uri>>? = null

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
                view.loadDataWithBaseURL(null, UNREACHABLE, "text/html", "utf-8", null)
            }

            /** Android may stop the page to free memory. Unless that's handled here, it stops the whole app, talk and all. */
            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                if (detail.didCrash()) finish() else recreate()
                return true
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(view: WebView, done: ValueCallback<Array<Uri>>, wants: FileChooserParams): Boolean {
                chosen?.onReceiveValue(null)
                chosen = done
                // Files from a bank often come without a proper type, so any file can be picked.
                choose.launch(Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"))
                return true
            }
        }
        ViewCompat.setOnApplyWindowInsetsListener(web) { v, insets ->
            val edge = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(edge.left, edge.top, edge.right, edge.bottom)
            WindowInsetsCompat.CONSUMED
        }
        window.decorView.setBackgroundColor(android.graphics.Color.rgb(0x0a, 0x0e, 0x14))
        setContentView(web)
        if (savedInstanceState == null) load(intent) else web.restoreState(savedInstanceState)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() { if (web.canGoBack()) web.goBack() else finish() }
        })
        lifecycleScope.launch {      // what you write on the chat page may need something done on the phone
            repeatOnLifecycle(Lifecycle.State.STARTED) { Line.helpWhile(this@PagesActivity) { awaitCancellation() } }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        load(intent)
    }

    private fun load(intent: Intent) {
        val prefs = Settings(this)
        web.loadUrl(Logic.pageUrl(prefs.serverUrl, intent.getStringExtra(PAGE) ?: "/chat", prefs.token, prefs.deviceId, PhoneActions(this).can()))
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
        private val TALKING = setOf("/", "/talk", "/call")
        private const val UNREACHABLE = """<body style="background:#0a0e14;color:#e8eef6;font:18px/1.5 sans-serif;padding:2rem">
            <p>LifePilot isn't reachable. Is the laptop on, and Tailscale?</p></body>"""

        fun intent(context: Context, page: String): Intent = Intent(context, PagesActivity::class.java).putExtra(PAGE, page)
    }
}
