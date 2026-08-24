package com.touchguard.sample

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.touchguard.DebugSnapshot
import com.touchguard.TouchContext
import com.touchguard.TouchGuard
import com.touchguard.core.Availability
import com.touchguard.core.TouchClassification
import com.touchguard.describe
import kotlinx.coroutines.delay

/**
 * A live debug dashboard.
 *
 * Two things to try. Scroll and tap by hand and watch it settle on HUMAN with a rising confidence.
 * Then drive it with `adb shell input tap 540 1200` in a loop, or an auto-clicker app, and watch
 * the timing and coordinate signals saturate and the verdict flip.
 *
 * Note there is no TouchGuard call anywhere in this UI's touch handling. The numbers come from
 * observation the SDK set up on its own.
 */
class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Before the SDK's collector attaches (it does so on resume), so the SDK ends up the outer
        // callback and both see every event. See TouchTrace's own documentation for why the raw
        // recorder lives in this app and not in the SDK.
        TouchTrace.attach(window)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Scaffold { padding ->
                    Dashboard(Modifier.padding(padding))
                }
            }
        }
    }
}

@Composable
private fun Dashboard(modifier: Modifier = Modifier) {
    val classification by TouchGuard.observeClassification().collectAsStateWithLifecycle()
    var snapshot by remember { mutableStateOf<DebugSnapshot?>(null) }
    var lastAction by remember { mutableStateOf<String?>(null) }
    var userId by remember { mutableStateOf<String?>(null) }

    // Polled rather than pushed: the snapshot is a debug view of internal state, and the SDK
    // deliberately does not emit a stream of it.
    LaunchedEffect(Unit) {
        while (true) {
            snapshot = TouchGuard.debugSnapshot()
            delay(150)
        }
    }

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item { Spacer(Modifier.height(8.dp)) }
        item { MeasurementCard() }
        item { VerdictCard(classification, snapshot) }
        item { SignalsCard(snapshot) }
        item { IdentityCard(userId, snapshot) }
        item {
            Controls(
                onUser = { id ->
                    TouchGuard.setUserId(id)
                    userId = id
                },
                onEvaluate = {
                    TouchGuard.setContext(TouchContext.PAYMENT)
                    val result = TouchGuard.evaluateAction("PAYMENT_CONFIRM")
                    lastAction = "${result.classification} " +
                        "score=${fmt(result.automationScore)} conf=${fmt(result.confidence)}"
                },
            )
        }
        item { lastAction?.let { Text("evaluateAction → $it", fontFamily = FontFamily.Monospace) } }
        item { PlaygroundHeader() }

        // Something to actually scroll and tap. Feed-style scrolling is the hardest false-positive
        // case in the whole design, so the demo makes it easy to try.
        items(40) { index ->
            Card(Modifier.fillMaxWidth()) {
                Row(
                    Modifier.fillMaxWidth().padding(16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(
                        Modifier
                            .size(36.dp)
                            .background(
                                MaterialTheme.colorScheme.primary,
                                RoundedCornerShape(8.dp),
                            ),
                    )
                    Spacer(Modifier.size(12.dp))
                    Column {
                        Text("Item ${index + 1}", fontWeight = FontWeight.Medium)
                        Text(
                            "scroll, fling, long-press, drag",
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            }
        }
    }
}

/**
 * The finger half of the measurement harness — see `docs/measurement-harness.md`.
 *
 * `tools/measure_android_touches.sh` injects taps into the target below and prints the same report
 * from the instrumentation process. This is where you produce the human baseline the injected
 * numbers are only meaningful against: reset, tap the target a dozen times by hand, read the block.
 */
@Composable
private fun MeasurementCard() {
    var report by remember { mutableStateOf(TouchTrace.report()) }

    LaunchedEffect(Unit) {
        while (true) {
            report = TouchTrace.report()
            delay(250)
        }
    }

    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text("Measurement", fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(8.dp))
            Box(
                Modifier
                    .fillMaxWidth()
                    .height(96.dp)
                    // The content description is how UIAutomator finds this box by name instead of
                    // by hard-coded pixels; the same string is in MeasureTouchesTest.
                    .semantics { contentDescription = TAP_TARGET }
                    .background(MaterialTheme.colorScheme.primary, RoundedCornerShape(8.dp)),
                contentAlignment = Alignment.Center,
            ) {
                Text("TAP TARGET", fontWeight = FontWeight.Bold)
            }
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    TouchTrace.reset("finger")
                    // Rotating the session as well, so the verdict above is about these taps only.
                    TouchGuard.resetSession()
                }) { Text("Reset (finger)") }
                OutlinedButton(onClick = { TouchTrace.reset("unlabelled") }) { Text("Clear trace") }
            }
            Spacer(Modifier.height(8.dp))
            Mono(report)
            Spacer(Modifier.height(8.dp))
            Text(
                "Raw samples, recorded by this app and not by the SDK — the SDK never logs a " +
                    "coordinate, a pressure value or a contact size. Nothing here leaves the device.",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

/** Shared with `MeasureTouchesTest`, which looks the tap target up by this description. */
internal const val TAP_TARGET = "tg-tap-target"

@Composable
private fun VerdictCard(classification: TouchClassification, snapshot: DebugSnapshot?) {
    val color = when (classification) {
        TouchClassification.HUMAN -> Color(0xFF4CAF50)
        TouchClassification.AUTOMATION -> Color(0xFFE53935)
        TouchClassification.UNKNOWN -> Color(0xFFFFB300)
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text(classification.name, color = color, fontSize = 32.sp, fontWeight = FontWeight.Bold)
            val s = snapshot
            if (s == null) {
                Text("waiting for gestures…", style = MaterialTheme.typography.bodyMedium)
            } else {
                Text(s.reason.describe(), style = MaterialTheme.typography.bodyMedium)
                Spacer(Modifier.height(8.dp))
                Mono("automationScore  ${fmt(s.result.automationScore)}   (raw ${fmt(s.rawScore)})")
                Mono("confidence       ${fmt(s.result.confidence)}")
                Mono("gestures         ${s.result.gestureCount} in window, ${s.result.totalGesturesObserved} total")
                Mono("samples          ${s.samplesObserved}")
                Mono("strong signals   ${s.strongSignalCount} (2 required to accuse)")
                Mono("analysis         ${s.analysisDurationMillis} ms")
                if (s.decisiveReplay) Mono("replay override  ACTIVE")
                if (s.result.accessibilityActive) {
                    Mono("accessibility    active → damped toward UNKNOWN")
                }
                if (s.configViolations.isNotEmpty()) {
                    Mono("config           ${s.configViolations.size} value(s) fell back to default")
                }
            }
        }
    }
}

@Composable
private fun SignalsCard(snapshot: DebugSnapshot?) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text("Signals", fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(8.dp))
            val signals = snapshot?.signals
            if (signals == null) {
                Mono("—")
            } else {
                for ((name, reading) in signals) {
                    val value = reading.value
                    val shown = when {
                        reading.availability != Availability.AVAILABLE ->
                            reading.availability.name.lowercase()
                        value == null -> "—"
                        else -> fmt(value) + "  " + bar(value)
                    }
                    Mono(name.padEnd(12) + "w=" + fmt(reading.weight) + "  " + shown)
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    "An unavailable signal is dropped and its weight renormalized away — a missing " +
                        "feature never raises risk.",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}

@Composable
private fun IdentityCard(userId: String?, snapshot: DebugSnapshot?) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text("Identity", fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(8.dp))
            Mono("userId          ${userId ?: "(anonymous)"}")
            Mono("installationId  ${TouchGuard.installationId() ?: "—"}")
            Mono("sessionId       ${TouchGuard.sessionId() ?: "—"}")
            snapshot?.result?.device?.let { d ->
                Mono("device          ${d.manufacturer} ${d.model}, Android ${d.osVersion}")
                Mono("screen          ${d.screenWidth}×${d.screenHeight} @ ${d.screenDensity}")
                Mono("emulator        ${d.isEmulator}  (context only, never risk)")
            }
            Spacer(Modifier.height(8.dp))
            Text(
                "installationId is a random UUID in app-scoped storage. No IMEI, no MAC, no " +
                    "advertising id, no ANDROID_ID — it changes if you reinstall, by design.",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun Controls(onUser: (String?) -> Unit, onEvaluate: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { onUser("usr_f298ab029") }) { Text("Log in") }
            OutlinedButton(onClick = { onUser("usr_other_7712") }) { Text("Switch user") }
            OutlinedButton(onClick = { onUser(null) }) { Text("Log out") }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { TouchGuard.resetSession() }) { Text("Reset session") }
            Button(onClick = onEvaluate) { Text("Confirm payment") }
        }
        Text(
            "Logging in, switching user and resetting all rotate the session and clear the gesture " +
                "history; the installation id stays put.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@Composable
private fun PlaygroundHeader() {
    Column {
        Text("Playground", fontWeight = FontWeight.Bold)
        Text(
            "Scroll and tap normally, then try: adb shell input tap 540 1200 — in a loop.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@Composable
private fun Mono(text: String) {
    Text(text, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
}

private fun fmt(v: Double): String {
    val scaled = kotlin.math.round(v * 1000.0) / 1000.0
    return scaled.toString().padEnd(5, '0')
}

/** A crude bar, because a number moving from 0.31 to 0.94 is easier to feel than to read. */
private fun bar(v: Double): String {
    val filled = (v.coerceIn(0.0, 1.0) * 10).toInt()
    return "█".repeat(filled) + "·".repeat(10 - filled)
}
