package org.lifepilot.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** The same colours as LifePilot's pages (lifepilot/static/app.css), so the app and the pages read as one. */
object Look {
    val bg = Color(0xFF0A0E14)
    val raise = Color(0xFF121A25)
    val line = Color(0xFF243245)
    val ink = Color(0xFFE8EEF6)
    val dim = Color(0xFF9AA8BA)
    val faint = Color(0xFF7D8B9F)
    val ice = Color(0xFFBFE9F5)
    val accent = Color(0xFF58C4DC)
    val onAccent = Color(0xFF04212A)
    val amber = Color(0xFFFFB454)
    val good = Color(0xFF6FD39A)
    val bad = Color(0xFFFF8A80)
    val round = RoundedCornerShape(14.dp)
}

private val scheme = darkColorScheme(
    primary = Look.accent, onPrimary = Look.onAccent, background = Look.bg, onBackground = Look.ink, surface = Look.bg,
    onSurface = Look.ink, surfaceVariant = Look.raise, onSurfaceVariant = Look.dim, outline = Look.line,
    outlineVariant = Look.line, error = Look.bad, surfaceContainerHighest = Look.raise,
)

private val type = Typography().run {
    copy(bodyLarge = bodyLarge.copy(letterSpacing = 0.sp), labelLarge = labelLarge.copy(letterSpacing = 0.sp))
}

@Composable
fun LifePilotTheme(content: @Composable () -> Unit) = MaterialTheme(colorScheme = scheme, typography = type, content = content)

private val shape = RoundedCornerShape(12.dp)
private val inside = PaddingValues(horizontal = 18.dp, vertical = 10.dp)

/** The one thing to do. */
@Composable
fun PrimaryButton(label: String, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) =
    Button(onClick, modifier.heightIn(min = 48.dp), enabled, shape, contentPadding = inside) {
        Text(label, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
    }

/** Another thing you can do. */
@Composable
fun PlainButton(label: String, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) =
    OutlinedButton(onClick, modifier.heightIn(min = 48.dp), enabled, shape,
        ButtonDefaults.outlinedButtonColors(contentColor = Look.ink), border = BorderStroke(1.dp, Look.line),
        contentPadding = inside) { Text(label, fontSize = 16.sp, textAlign = TextAlign.Center) }

/** Something that shouldn't stand out. */
@Composable
fun QuietButton(label: String, modifier: Modifier = Modifier, colour: Color = Look.dim, onClick: () -> Unit) =
    TextButton(onClick, modifier.heightIn(min = 44.dp), shape = shape, contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp)) {
        Text(label, fontSize = 16.sp, color = colour, textAlign = TextAlign.Center)
    }
