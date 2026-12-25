package org.lifepilot.app

import android.webkit.WebView
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView

/** Why a page can't be shown, and what may help. */
class PageTrouble(val text: String, val main: Pair<String, () -> Unit>, val other: Pair<String, () -> Unit>? = null)

/** One of LifePilot's pages, clear of the status bar, the navigation bar and the keyboard, or why it isn't there. */
@Composable
fun PageScreen(web: WebView, loaded: Float, trouble: PageTrouble?) = Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
    Box(Modifier.fillMaxSize().safeDrawingPadding()) {
        if (trouble != null) {
            Column(Modifier.align(Alignment.Center).widthIn(max = 420.dp).padding(24.dp), Arrangement.spacedBy(12.dp),
                Alignment.CenterHorizontally) {
                Text(trouble.text, Modifier.padding(bottom = 8.dp).semantics { liveRegion = LiveRegionMode.Assertive }, fontSize = 18.sp,
                    lineHeight = 26.sp, textAlign = TextAlign.Center)
                PrimaryButton(trouble.main.first) { trouble.main.second() }
                if (trouble.other != null) PlainButton(trouble.other.first) { trouble.other.second() }
            }
            return@Box
        }
        AndroidView({ web }, Modifier.fillMaxSize())
        if (loaded < 1f) LinearProgressIndicator({ loaded }, Modifier.fillMaxWidth().height(2.dp).semantics { contentDescription = "Loading" },
            color = Look.accent, trackColor = Color.Transparent, gapSize = 0.dp, drawStopIndicator = {})
    }
}
