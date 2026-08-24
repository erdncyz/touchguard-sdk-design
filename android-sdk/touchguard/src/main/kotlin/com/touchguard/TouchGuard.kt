package com.touchguard

import android.app.Application
import android.content.ComponentCallbacks2
import android.content.Context
import android.content.res.Configuration
import com.touchguard.core.AnalysisResult
import com.touchguard.core.Availability
import com.touchguard.core.ClassificationReason
import com.touchguard.core.DetectionConfig
import com.touchguard.core.ScreenGeometry
import com.touchguard.core.TouchClassification
import com.touchguard.internal.AccessibilityProbe
import com.touchguard.internal.AndroidKeyValueStore
import com.touchguard.internal.Analyzer
import com.touchguard.internal.Clock
import com.touchguard.internal.DeviceInfoProvider
import com.touchguard.internal.GestureHistory
import com.touchguard.internal.InstallationStore
import com.touchguard.internal.Log
import com.touchguard.internal.SessionManager
import com.touchguard.internal.SystemClockSource
import com.touchguard.internal.TouchCollector
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * TouchGuard — the whole public surface.
 *
 * ```kotlin
 * TouchGuard.initialize(applicationContext)
 * TouchGuard.setUserId("usr_f298ab029")
 * TouchGuard.start()
 * val verdict = TouchGuard.getClassification()   // HUMAN | AUTOMATION | UNKNOWN
 * ```
 *
 * Three things to understand before relying on it:
 *
 * **`UNKNOWN` is an answer.** It means the evidence does not support a verdict — too few gestures,
 * damped accessibility input, signals that disagree. It is returned freely and by design, and
 * treating it as "probably a bot" would defeat the entire false-positive posture.
 *
 * **This is a signal, not an authority.** The client can be tampered with (see docs/threat-model.md
 * T12, T13). Combine it with server-side evidence for anything that matters; do not gate a payment
 * on it alone.
 *
 * **No method here throws.** Every entry point catches everything and degrades — to `UNKNOWN`, to
 * a no-op, to a stale result. An SDK that crashes the host app has failed at something more
 * important than detection.
 */
public object TouchGuard {

    private val lock = Any()

    private var application: Application? = null
    private var config: TouchGuardConfig = TouchGuardConfig()
    private var detectionConfig: DetectionConfig = DetectionConfig()
    private var configViolations: List<DetectionConfig.Violation> = emptyList()

    private var clock: Clock = SystemClockSource
    private var installations: InstallationStore? = null
    private var sessions: SessionManager? = null
    private var devices: DeviceInfoProvider? = null
    private var accessibility: AccessibilityProbe? = null
    private var history: GestureHistory? = null
    private var analyzer: Analyzer? = null
    private var collector: TouchCollector? = null
    private var scope: CoroutineScope? = null

    @Volatile
    private var transport: TelemetryTransport = NoOpTransport

    @Volatile
    private var userId: String? = null

    @Volatile
    private var context: TouchContext = TouchContext.NONE

    @Volatile
    private var initialized = false

    @Volatile
    private var running = false

    private val classificationState = MutableStateFlow(TouchClassification.UNKNOWN)

    /**
     * Prepare the SDK. Idempotent — calling it twice with the same config does nothing the second
     * time; calling it with a new config applies the new config without losing the installation id
     * or the current session.
     *
     * Pass an application context. An activity context would be captured for the process lifetime,
     * which is a leak.
     */
    @JvmStatic
    @JvmOverloads
    public fun initialize(context: Context, config: TouchGuardConfig = TouchGuardConfig()) {
        try {
            synchronized(lock) {
                val app = context.applicationContext as? Application
                if (app == null) {

                    Log.w("initialize() needs an Application context; TouchGuard stays disabled")
                    return
                }
                applyConfig(config)

                if (initialized && application === app) {
                    Log.d("re-initialized with a new configuration")
                    history?.capacity = detectionConfig.maxGestureHistory
                    sessions?.timeoutMillis = timeoutMillis(this.config)
                    return
                }

                application = app
                val store = AndroidKeyValueStore(app)
                installations = InstallationStore(store)
                val historyBuffer = GestureHistory(detectionConfig.maxGestureHistory)
                history = historyBuffer
                val deviceProvider = DeviceInfoProvider(app)
                devices = deviceProvider
                accessibility = AccessibilityProbe(app)
                analyzer = Analyzer(historyBuffer, clock)
                sessions = SessionManager(
                    clock = clock,
                    timeoutMillis = timeoutMillis(this.config),
                    onRotate = { onSessionRotated() },
                )
                scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
                collector = TouchCollector(
                    application = app,
                    history = historyBuffer,
                    sessions = sessions!!,
                    devices = deviceProvider,
                    clock = clock,
                    onGesture = { onGestureCompleted() },
                )
                app.registerComponentCallbacks(componentCallbacks)
                initialized = true

                installations?.installationId()
                Log.d("initialized")
            }
        } catch (t: Throwable) {
            Log.w("initialize failed; TouchGuard stays disabled", t)
        }
    }

    /** Begin observing touches. Starts a fresh session; safe to call more than once. */
    @JvmStatic
    public fun start() {
        try {
            synchronized(lock) {
                if (!initialized) {
                    Log.w("start() before initialize(); ignored")
                    return
                }
                if (running) return
                accessibility?.start()

                sessions?.rotate()
                collector?.start()
                running = true
            }
        } catch (t: Throwable) {
            Log.w("start failed", t)
        }
    }

    /** Stop observing. The installation id survives; the gesture history does not. */
    @JvmStatic
    public fun stop() {
        try {
            synchronized(lock) {
                if (!running) return
                running = false
                collector?.stop()
                accessibility?.stop()
                history?.clear()
                analyzer?.reset()
                classificationState.value = TouchClassification.UNKNOWN
            }
        } catch (t: Throwable) {
            Log.w("stop failed", t)
        }
    }

    /**
     * Attach a host-owned identifier to subsequent results.
     *
     * Must be an opaque internal id (`usr_f298ab029`) — not an email address, a phone number or a
     * name. The SDK cannot verify that, and it never derives an identity of its own, so the only
     * personal data present here is data the caller chose to put in.
     *
     * Changing to a different user rotates the session and clears history: person A's behavior must
     * never become evidence about person B.
     *
     * It also reports immediately, if reporting is enabled. A login is not something the server can
     * infer from behavior, and the next ordinary report may be a long way off — the history was just
     * cleared, so it waits on a gesture that a person who signs in and then reads a screen never
     * makes. Without this the device stays attributed to whoever the last report named.
     */
    @JvmStatic
    public fun setUserId(userId: String?) {
        try {
            val trimmed = userId?.trim()?.takeIf { it.isNotEmpty() }
            warnIfIdentifiable(trimmed)
            synchronized(lock) {
                if (this.userId == trimmed) return
                this.userId = trimmed
                sessions?.rotate()
            }
            reportIdentityChange()
        } catch (t: Throwable) {
            Log.w("setUserId failed", t)
        }
    }

    /** Log out. Clears the user, rotates the session, keeps the installation id. */
    @JvmStatic
    public fun clearUser() {
        setUserId(null)
    }

    /** New session id, empty history, same installation. */
    @JvmStatic
    public fun resetSession() {
        try {
            synchronized(lock) { sessions?.rotate() }
        } catch (t: Throwable) {
            Log.w("resetSession failed", t)
        }
    }

    /** Where the user is in the app. Reported with results; never affects the analysis. */
    @JvmStatic
    public fun setContext(context: TouchContext) {
        this.context = context
    }

    /** Inject the host's authenticated network path. Nothing is sent until one is set. */
    @JvmStatic
    public fun setTransport(transport: TelemetryTransport) {
        this.transport = transport
    }

    /** The stable per-install identifier, or null before `initialize()`. */
    @JvmStatic
    public fun installationId(): String? = try {
        installations?.installationId()
    } catch (t: Throwable) {
        Log.w("installationId failed", t)
        null
    }

    /** The current session id, rotating first if the app has been idle past the timeout. */
    @JvmStatic
    public fun sessionId(): String? = try {
        sessions?.sessionId()
    } catch (t: Throwable) {
        Log.w("sessionId failed", t)
        null
    }

    /** The most recent verdict. Cheap: returns the cached value, never computes. */
    @JvmStatic
    public fun getClassification(): TouchClassification = try {
        analyzer?.latest?.classification ?: TouchClassification.UNKNOWN
    } catch (t: Throwable) {
        Log.w("getClassification failed", t)
        TouchClassification.UNKNOWN
    }

    /** The most recent full result, or an `UNKNOWN` placeholder if nothing has been analyzed. */
    @JvmStatic
    public fun getResult(): TouchGuardResult = try {
        val latest = analyzer?.latest
        if (latest == null) unknownResult(null) else toResult(latest, null)
    } catch (t: Throwable) {
        Log.w("getResult failed", t)
        unknownResult(null)
    }

    /**
     * Evaluate right now and label the result with [action].
     *
     * This is the call for the moment that matters — the tap on "Confirm payment" — so it runs the
     * engine synchronously on the calling thread rather than returning the cached verdict from up
     * to a quarter-second ago. The work is bounded (≤ `maxGestureHistory` gestures, pairwise
     * comparison over a 20-gesture window) and measured in single-digit milliseconds. Use
     * [getResult] on the touch path; use this one at a decision point.
     *
     * The verdict is also reported, if reporting is enabled, so the backend sees the decision
     * points and not just a stream of ambient scores.
     */
    @JvmStatic
    public fun evaluateAction(action: String): TouchGuardResult = try {
        val fresh = analyzer?.evaluateNow(
            screen = currentGeometry(),
            config = detectionConfig,
            accessibilityActive = accessibility?.isActive() ?: false,
        )
        val result = if (fresh == null) unknownResult(action) else toResult(fresh, action)
        classificationState.value = result.classification
        if (fresh != null) report(result, fresh)
        result
    } catch (t: Throwable) {
        Log.w("evaluateAction failed", t)
        unknownResult(action)
    }

    /** Verdict changes, for a UI that wants to react. Conflates repeats; never replays history. */
    @JvmStatic
    public fun observeClassification(): StateFlow<TouchClassification> =
        classificationState.asStateFlow()

    /**
     * Everything the engine computed, including its sub-features.
     *
     * Returns null unless `debugLogging` is enabled in the config, because this bag *is* the
     * behavioral detail: it is never transmitted, never persisted, and should not be reachable in a
     * release build by accident.
     */
    @JvmStatic
    public fun debugSnapshot(): DebugSnapshot? = try {
        if (!config.debugLogging) {
            null
        } else {
            val latest = analyzer?.latest
            if (latest == null) {
                null
            } else {
                DebugSnapshot(
                    result = toResult(latest, null),
                    reason = latest.reason,
                    rawScore = latest.rawScore,
                    signals = readings(latest),
                    gestureTypes = latest.gestureTypes,
                    details = latest.details.mapValues { (_, d) -> d.numbers().toMap() },
                    strongSignalCount = latest.strongSignalCount,
                    decisiveReplay = latest.decisiveReplay,
                    decisiveFixedHold = latest.decisiveFixedHold,
                    configViolations = configViolations,
                    samplesObserved = history?.totalSamples ?: 0,
                    analysisDurationMillis = analyzer?.lastAnalysisDurationMillis ?: 0,
                )
            }
        }
    } catch (t: Throwable) {
        Log.w("debugSnapshot failed", t)
        null
    }

    private val componentCallbacks = object : ComponentCallbacks2 {
        override fun onConfigurationChanged(newConfig: Configuration) {

            try {
                collector?.onConfigurationChanged()
            } catch (t: Throwable) {
                Log.w("configuration change handling failed", t)
            }
        }

        @Deprecated("Required by ComponentCallbacks2 below API 34")
        override fun onLowMemory() {

            try {
                history?.clear()
            } catch (t: Throwable) {
                Log.w("low-memory handling failed", t)
            }
        }

        @Suppress("DEPRECATION")
        override fun onTrimMemory(level: Int) {
            if (level >= ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW) {
                try {
                    history?.clear()
                } catch (t: Throwable) {
                    Log.w("trim-memory handling failed", t)
                }
            }
        }
    }

    private fun applyConfig(incoming: TouchGuardConfig) {
        val (validated, problems) = incoming.detection.validated()
        if (problems.isNotEmpty()) {

            for (p in problems) Log.w("config: ${p.field} ${p.message}")
        }
        config = incoming
        detectionConfig = validated
        configViolations = problems
        Log.verbose = incoming.debugLogging
    }

    private fun timeoutMillis(c: TouchGuardConfig): Long =
        if (c.sessionTimeoutMinutes <= 0) 0L else c.sessionTimeoutMinutes * 60_000L

    /** Called from SessionManager on every rotation, however it was triggered. */
    private fun onSessionRotated() {
        try {
            history?.clear()
            analyzer?.reset()
            collector?.onSessionRotated()
            classificationState.value = TouchClassification.UNKNOWN
            Log.d("session rotated")
        } catch (t: Throwable) {
            Log.w("session rotation handling failed", t)
        }
    }

    /** UI thread, once per completed gesture. Does no analysis itself. */
    private fun onGestureCompleted() {
        val a = analyzer ?: return
        if (!a.isDue(config.analysisMinIntervalMillis)) return
        val s = scope ?: return
        s.launch {
            val screen = currentGeometry()
            val accessibilityActive = accessibility?.isActive() ?: false
            val result = a.evaluateNow(screen, detectionConfig, accessibilityActive) ?: return@launch
            classificationState.value = result.classification
            report(toResult(result, null), result)
        }
    }

    /**
     * Reports who is on the device now, rather than waiting for the next gesture to mention it.
     *
     * The analysis is whatever the engine can say about a history that was just cleared — an
     * `UNKNOWN` verdict, most likely. That is not the point of the report; the identity is.
     */
    private fun reportIdentityChange() {
        val a = analyzer ?: return
        val s = scope ?: return
        s.launch {
            val result = a.evaluateNow(
                screen = currentGeometry(),
                config = detectionConfig,
                accessibilityActive = accessibility?.isActive() ?: false,
            ) ?: return@launch
            report(toResult(result, null), result, identityChange = true)
        }
    }

    private fun report(
        result: TouchGuardResult,
        analysis: AnalysisResult,
        identityChange: Boolean = false,
    ) {
        if (!config.enableRemoteReporting) return
        if (config.privacyMode == PrivacyMode.OFF) return
        val s = scope ?: return
        val currentTransport = transport
        if (currentTransport === NoOpTransport) return
        s.launch {
            try {
                val payload = buildPayload(
                    result = result,
                    reason = analysis.reason,
                    mode = config.privacyMode,
                    signals = readings(analysis),
                    gestureTypeCounts = analysis.gestureTypes.entries
                        .associate { it.key.name to it.value },
                    contextFlags = contextFlags(analysis),
                    sessionStartedAt = sessions?.startedAtMillis,
                    isIdentityChange = identityChange,
                )
                // A payload names the identity that was in force when it was built. If the user has
                // signed in or out since then, sending it now would tell the server the device
                // belongs to whoever it used to belong to — and the server believes the newest
                // report it receives. Drop it instead.
                if (payload.userId != synchronized(lock) { userId }) return@launch
                currentTransport.send(payload)
            } catch (t: Throwable) {

                Log.w("reporting failed", t)
            }
        }
    }

    /**
     * Internal rather than private so `ContextFlagsWireContractTest` can compare the key set this
     * produces against the one `telemetry.schema.json` permits. Those keys go on the wire into an
     * `additionalProperties: false` object, so one unrecognised flag is a 400 for every report the
     * app sends — worth a test that cannot be satisfied by reading the code.
     */
    internal fun contextFlags(analysis: AnalysisResult): Map<String, Boolean> {
        val flags = LinkedHashMap<String, Boolean>()
        devices?.deviceInfo()?.isEmulator?.let { flags["isEmulator"] = it }
        flags["accessibilityActive"] = analysis.accessibilityActive
        analysis.details["environment"]?.booleans()?.let { flags.putAll(it) }
        return flags
    }

    private fun readings(analysis: AnalysisResult): Map<String, SignalReading> {
        val weights = detectionConfig.signalWeights
        val s = analysis.signals
        return linkedMapOf(
            "timing" to SignalReading(s.timing.value, s.timing.availability, weights.timing),
            "repetition" to SignalReading(
                s.repetition.value, s.repetition.availability, weights.repetition,
            ),
            "trajectory" to SignalReading(
                s.trajectory.value, s.trajectory.availability, weights.trajectory,
            ),
            "coordinate" to SignalReading(
                s.coordinate.value, s.coordinate.availability, weights.coordinate,
            ),
            "environment" to SignalReading(
                s.environment.value, s.environment.availability, weights.environment,
            ),
        )
    }

    private fun currentGeometry(): ScreenGeometry {
        val size = devices?.screenSize() ?: return ScreenGeometry(0, 0)
        return ScreenGeometry(size.first, size.second)
    }

    private fun toResult(analysis: AnalysisResult, action: String?): TouchGuardResult =
        TouchGuardResult(
            classification = analysis.classification,
            automationScore = analysis.automationScore,
            confidence = analysis.confidence,
            gestureCount = analysis.gestureCount,
            totalGesturesObserved = analysis.totalGesturesObserved,
            userId = userId,
            installationId = installations?.installationId() ?: "",
            sessionId = sessions?.sessionId() ?: "",
            context = context,
            action = action,
            accessibilityActive = analysis.accessibilityActive,
            timestampMillis = clock.epochMillis(),
            device = devices?.deviceInfo() ?: DeviceInfo(),
        )

    private fun unknownResult(action: String?): TouchGuardResult = TouchGuardResult(
        classification = TouchClassification.UNKNOWN,
        automationScore = 0.0,
        confidence = 0.0,
        gestureCount = 0,
        totalGesturesObserved = (history?.totalObserved ?: 0L).toInt(),
        userId = userId,
        installationId = installations?.installationId() ?: "",
        sessionId = sessions?.sessionId() ?: "",
        context = context,
        action = action,
        accessibilityActive = accessibility?.isActive() ?: false,
        timestampMillis = clock.epochMillis(),
        device = devices?.deviceInfo() ?: DeviceInfo(),
    )

    /**
     * A heuristic nudge, not a validation.
     *
     * The SDK cannot know whether an id is personal data, but the two most common mistakes — using
     * an email address or a phone number as the user id — are cheap to spot, and shipping either
     * would put personal data into an analytics pipeline. Warn and continue; refusing the id
     * outright would break the integration over a guess.
     */
    private fun warnIfIdentifiable(id: String?) {
        if (id == null) return
        val looksLikeEmail = id.contains('@') && id.contains('.')
        val digits = id.count { it.isDigit() }
        val looksLikePhone = digits >= 10 && id.all { it.isDigit() || it in "+ -()" }
        if (looksLikeEmail || looksLikePhone) {
            Log.w(
                "setUserId received something that looks like an email address or a phone number. " +
                    "Pass an opaque internal id instead; see docs/privacy.md.",
            )
        }
    }

    /** Test seam. Replaces the clock and rebuilds nothing else; call before `initialize`. */
    internal fun setClockForTesting(clock: Clock) {
        this.clock = clock
    }

    /** Test seam. Returns the SDK to its pre-initialize state. */
    internal fun resetForTesting() {
        synchronized(lock) {
            try {
                collector?.stop()
                accessibility?.stop()
                application?.unregisterComponentCallbacks(componentCallbacks)
            } catch (t: Throwable) {
                Log.w("reset failed", t)
            }
            application = null
            installations = null
            sessions = null
            devices = null
            accessibility = null
            history = null
            analyzer = null
            collector = null
            scope = null
            transport = NoOpTransport
            userId = null
            context = TouchContext.NONE
            config = TouchGuardConfig()
            detectionConfig = DetectionConfig()
            configViolations = emptyList()
            clock = SystemClockSource
            initialized = false
            running = false
            classificationState.value = TouchClassification.UNKNOWN
        }
    }
}

/** Convenience for the common check, so callers need not import the enum. */
public fun TouchClassification.isSuspicious(): Boolean = this == TouchClassification.AUTOMATION

/** True when the reading was actually computed, rather than absent. */
public fun Availability.isPresent(): Boolean = this == Availability.AVAILABLE

/** Human-readable reason, for a debug UI. */
public fun ClassificationReason.describe(): String = when (this) {
    ClassificationReason.INSUFFICIENT_DATA -> "not enough gestures yet"
    ClassificationReason.NO_SIGNALS -> "no signal could be computed"
    ClassificationReason.LOW_CONFIDENCE -> "evidence too weak to commit"
    ClassificationReason.INDETERMINATE -> "score between the thresholds"
    ClassificationReason.SCORE_HUMAN -> "behavior consistent with a person"
    ClassificationReason.SCORE_AUTOMATION -> "corroborated automation pattern"
}
