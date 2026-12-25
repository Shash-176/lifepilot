package org.lifepilot.app

import android.animation.ValueAnimator
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

private const val TICKS = 120
private const val HALF = TICKS / 2
private const val ROUND = (2 * PI).toFloat()

private val SWEEPS = setOf(Phase.Connecting, Phase.Thinking, Phase.Working, Phase.Ringing)

private fun colour(phase: Phase): Color = when (phase) {
    Phase.Idle, Phase.Speaking -> Look.accent
    Phase.Connecting, Phase.Listening -> Look.ice
    Phase.Thinking, Phase.Working -> Look.amber
    Phase.Ringing -> Look.good
}

/**
 * The ring: ticks around a circle that follow your voice while it listens and its own while it speaks, and go round
 * while it's busy. At rest nothing moves and nothing runs.
 */
@Composable
fun Ring(phase: Phase, muted: Boolean, modifier: Modifier = Modifier) {
    val level = remember { FloatArray(HALF + 1) }
    val calm = remember { !ValueAnimator.areAnimatorsEnabled() }
    val angle = remember { FloatArray(1) }
    var frame by remember { mutableLongStateOf(0L) }
    val sweeping = phase in SWEEPS
    LaunchedEffect(phase, muted) {
        if (phase == Phase.Idle || calm && sweeping) { level.fill(0f); frame++; return@LaunchedEffect }
        var before = 0L
        while (true) withFrameNanos { at ->
            val dt = if (before == 0L) 0f else min(0.05f, (at - before) / 1e9f)
            before = at
            angle[0] += dt * when (phase) { Phase.Ringing -> 3.2f; Phase.Working -> 1.6f; else -> 2.4f }
            when {
                sweeping || phase == Phase.Listening && muted -> for (i in level.indices) level[i] *= 0.84f
                phase == Phase.Speaking -> Line.theirs.into(level)
                else -> Line.mine.into(level)
            }
            frame = at
        }
    }
    Canvas(modifier) {
        @Suppress("UNUSED_EXPRESSION") frame              // drawn again with every frame
        ring(phase, level, if (calm) null else angle[0])
    }
}

private fun DrawScope.ring(phase: Phase, level: FloatArray, turn: Float?) {
    val colour = colour(phase)
    val c = min(size.width, size.height) / 2
    val middle = Offset(size.width / 2, size.height / 2)
    val r = c * 0.76f
    val reach = c * 0.22f
    val sweeping = phase in SWEEPS
    val loud = min(1f, level.average().toFloat() * 2.2f)
    val glow = if (phase == Phase.Idle) 0.08f else 0.07f + 0.24f * loud
    drawCircle(Brush.radialGradient(0.19f to colour.copy(alpha = glow), 1f to colour.copy(alpha = 0f), center = middle, radius = r * 1.05f),
        r * 1.05f, middle)
    drawCircle(colour, r * 0.93f, middle, alpha = 0.3f, style = Stroke(max(1f, c * 0.008f)))
    val heads = when (phase) { Phase.Connecting -> 1; Phase.Ringing -> 3; else -> 2 }
    val apart = ROUND / heads
    for (i in 0 until TICKS) {
        val a = i * ROUND / TICKS - ROUND / 4
        val v = level[if (i <= HALF) i else TICKS - i]
        val bright: Float
        val long: Float
        if (sweeping) {
            val behind = if (turn == null) 0.2f else (((turn - a) % apart + apart) % apart) / apart
            val near = (1 - behind).pow(3)
            bright = 0.16f + 0.84f * near
            long = c * (0.03f + 0.045f * near)
        } else {
            bright = 0.42f + 0.58f * v
            long = c * 0.035f + reach * v * (0.35f + 0.65f * v)
        }
        val out = Offset(cos(a), sin(a))
        drawLine(colour, middle + out * r, middle + out * (r + long), max(1.5f, c * 0.016f), StrokeCap.Round, alpha = bright)
    }
}
