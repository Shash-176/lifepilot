package org.lifepilot.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * “Share → LifePilot” in any other app, and LifePilot in the menu over selected text. The text waits on the chat page
 * until you say what to do with it, so nothing leaves the phone by sharing alone.
 */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = Logic.shared(intent.getStringExtra(Intent.EXTRA_SUBJECT),
            (intent.getCharSequenceExtra(Intent.EXTRA_TEXT) ?: intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT))?.toString())
        startActivity(if (Settings(this).configured && text.isNotEmpty()) PagesActivity.intent(this, "/chat", text) else MainActivity.show(this))
        finish()
    }
}
