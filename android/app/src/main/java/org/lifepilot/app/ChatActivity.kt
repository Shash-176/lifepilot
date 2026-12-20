package org.lifepilot.app

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback

/**
 * The conversation, memory, routines and outputs: the server's /chat page, inside the app.
 *
 * One page serves the browser and the app, so every screen stays in step with the server. The token
 * goes in the address's #fragment, which the page reads and never sends anywhere. Calls stay native:
 * the page's Call link and its "LifePilot is calling" Answer button open CallActivity. Links to other
 * sites open in your browser.
 */
class ChatActivity : ComponentActivity() {
    private lateinit var web: WebView

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = Settings(this)
        if (!prefs.configured) { finish(); return }
        val server = Uri.parse(prefs.serverUrl)

        web = WebView(this)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.allowFileAccess = false
        web.settings.allowContentAccess = false
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                if (url.host != server.host || url.port != server.port) {
                    if (url.scheme == "https" || url.scheme == "http") {
                        startActivity(Intent(Intent.ACTION_VIEW, url))
                    }
                    return true
                }
                if (url.path == "/call") {
                    openCall(Logic.fragmentParams(url.fragment))
                    return true
                }
                return false
            }
        }
        setContentView(web)
        if (savedInstanceState == null) {
            web.loadUrl(Logic.chatUrl(prefs.serverUrl, prefs.token))
        } else {
            web.restoreState(savedInstanceState)
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else finish()
            }
        })
    }

    private fun openCall(params: Map<String, String>) {
        val ringing = params["answer"]
        val intent = if (ringing != null) {
            CallActivity.intent(this, IncomingCall(ringing, params["reason"] ?: "LifePilot is calling", ""),
                CallActivity.ACTION_ANSWER)
        } else {
            CallActivity.intent(this, IncomingCall("", "you called", ""), CallActivity.ACTION_TALK)
        }
        startActivity(intent)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        if (::web.isInitialized) web.saveState(outState)
    }

    override fun onDestroy() {
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }
}
