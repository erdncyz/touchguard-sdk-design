package com.touchguard.internal

import com.touchguard.core.AnalysisResult
import com.touchguard.core.DetectionConfig
import com.touchguard.core.DetectionEngine
import com.touchguard.core.ScreenGeometry

/**
 * Runs the engine off the UI thread, at most once per configured interval.
 *
 * The throttle is not laziness. Touch samples arrive at up to 240 Hz; the signals involve pairwise
 * gesture comparison over a 20-gesture window, so evaluating on every sample would be quadratic
 * work at input rate to produce a number that changes in the third decimal place. A quarter-second
 * floor keeps the verdict fresh in human terms while leaving the CPU alone.
 *
 * [evaluateNow] exists for the moment that actually matters — the tap on "Confirm payment" — where
 * the caller wants the current answer rather than the most recent cached one.
 */
internal class Analyzer(
    private val history: GestureHistory,
    private val clock: Clock,
) {
    /**
     * Whether anything has run yet, tracked separately from [lastRunAt].
     *
     * A sentinel timestamp of 0 would not do: `uptimeMillis` is small right after boot, so
     * "0 minus lastRunAt" could read as throttled and suppress the very first analysis of a
     * session. The first run is always due.
     */
    @Volatile
    private var hasRun: Boolean = false

    @Volatile
    private var lastRunAt: Long = 0

    @Volatile
    private var lastResult: AnalysisResult? = null

    @Volatile
    private var lastDurationMillis: Long = 0

    val latest: AnalysisResult? get() = lastResult
    val lastAnalysisDurationMillis: Long get() = lastDurationMillis

    /** True when enough time has passed that a fresh run is worthwhile. */
    fun isDue(minIntervalMillis: Long): Boolean {
        if (!hasRun) return true
        return clock.uptimeMillis() - lastRunAt >= minIntervalMillis
    }

    /**
     * Evaluate unconditionally. Call from a background dispatcher.
     *
     * Any failure inside the engine yields null and leaves the previous result in place, so the
     * facade degrades to UNKNOWN rather than propagating an exception into the host app.
     */
    fun evaluateNow(
        screen: ScreenGeometry,
        config: DetectionConfig,
        accessibilityActive: Boolean,
    ): AnalysisResult? {
        val startedAt = clock.uptimeMillis()
        return try {
            val gestures = history.snapshot()
            val result = DetectionEngine.evaluate(
                history = gestures,
                screen = screen,
                config = config,
                accessibilityActive = accessibilityActive,
                totalGesturesObserved = history.totalObserved.toInt(),
            )
            lastResult = result
            lastRunAt = clock.uptimeMillis()
            hasRun = true
            lastDurationMillis = lastRunAt - startedAt
            result
        } catch (t: Throwable) {
            Log.w("analysis failed; the previous verdict stands", t)
            lastRunAt = clock.uptimeMillis()
            hasRun = true
            null
        }
    }

    fun reset() {
        lastResult = null
        lastRunAt = 0
        lastDurationMillis = 0
        // A new session's first analysis must not inherit the previous session's throttle.
        hasRun = false
    }
}
