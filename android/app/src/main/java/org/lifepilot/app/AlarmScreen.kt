package org.lifepilot.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** A call you asked for at a time the laptop doesn't answer: the phone rings by itself, and says what it's about. */
@Composable
fun AlarmScreen(text: String, why: String, ok: () -> Unit, later: () -> Unit) = Surface(Modifier.fillMaxSize(), color = Look.bg, contentColor = Look.ink) {
    Box(Modifier.safeDrawingPadding(), Alignment.TopCenter) {
        Column(Modifier.widthIn(max = 640.dp).fillMaxSize().padding(horizontal = 24.dp, vertical = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), Arrangement.spacedBy(14.dp, Alignment.CenterVertically), Alignment.CenterHorizontally) {
                Text(text, Modifier.semantics { heading() }, fontSize = 32.sp, lineHeight = 40.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
                Text(why, color = Look.dim, fontSize = 15.sp, lineHeight = 21.sp, textAlign = TextAlign.Center)
            }
            PrimaryButton("OK", Modifier.fillMaxWidth().padding(top = 16.dp).heightIn(min = 64.dp), onClick = ok)
            PlainButton("In 10 minutes", Modifier.fillMaxWidth().padding(top = 12.dp).heightIn(min = 56.dp), onClick = later)
        }
    }
}
