package com.touchguard.core

/** Touch phase, as reported by the platform collector. */
public enum class TouchPhase { DOWN, MOVE, UP, CANCEL }

/** Input tool. Mapped approximately across platforms; see detection-spec.md section 10. */
public enum class ToolType { FINGER, STYLUS, MOUSE, UNKNOWN }

/**
 * Platform-neutral touch sample — the only thing a collector is allowed to hand the engine.
 *
 * `t` is **seconds on a monotonic clock**, relative to session start. Wall-clock time is not
 * monotonic and is attacker-settable, so collectors must use `SystemClock.uptimeMillis` on
 * Android and `UITouch.timestamp` on iOS.
 *
 * `x`/`y` are device pixels; the engine converts to u-space itself. Absent platform values are
 * `Double.NaN`, never a substituted default — the difference between "no pressure sensor" and
 * "pressure was 1.0" is load-bearing (see detection-spec.md section 5.5).
 */
public data class TouchSample(
    val pointerId: Int,
    val phase: TouchPhase,
    val t: Double,
    val x: Double,
    val y: Double,
    val pressure: Double = Double.NaN,
    val size: Double = Double.NaN,
    val major: Double = Double.NaN,
    val minor: Double = Double.NaN,
    val toolType: ToolType = ToolType.FINGER,
    val scroll: Boolean = false,
)

/** Gesture type per detection-spec.md section 2.2. */
public enum class GestureType {
    TAP, DOUBLE_TAP, LONG_PRESS, SWIPE, DRAG, SCROLL, MULTI_TOUCH, UNKNOWN;

    /** Path gestures are the only ones with meaningful trajectory and shape features. */
    public val isPath: Boolean
        get() = this == SWIPE || this == DRAG || this == SCROLL
}

/**
 * A completed gesture. Holds the primary pointer's path in **u-space** (screen diagonal = 1.0).
 *
 * Raw samples live only here, inside the bounded in-memory history buffer. They are never
 * written to disk and never transmitted.
 */
public class Gesture internal constructor(
    public val type: GestureType,
    internal val xs: DoubleArray,
    internal val ys: DoubleArray,
    internal val times: DoubleArray,
    internal val pressures: DoubleArray,
    internal val majors: DoubleArray,
    public val tStart: Double,
    public val tEnd: Double,
    public val maxPointers: Int,
    public val cancelled: Boolean,
) {
    public val sampleCount: Int get() = xs.size

    public val duration: Double get() = tEnd - tStart

    public val pathLength: Double
        get() {
            var total = 0.0
            for (i in 0 until xs.size - 1) {
                total += Primitives.dist(xs[i], ys[i], xs[i + 1], ys[i + 1])
            }
            return total
        }

    public val straightDistance: Double
        get() {
            if (xs.size < 2) return 0.0
            return Primitives.dist(xs[0], ys[0], xs[xs.size - 1], ys[ys.size - 1])
        }
}

/**
 * Tri-state feature availability (detection-spec.md section 4).
 *
 * `UNAVAILABLE` — the platform or this session cannot supply the input at all.
 * `UNKNOWN`     — input may exist but there is not enough of it yet.
 *
 * Either way the term is dropped from the weighted mean and its weight renormalized away.
 * Absence never raises risk.
 */
public enum class Availability { AVAILABLE, UNAVAILABLE, UNKNOWN }

/** A signal's risk in [0,1] together with whether it could be computed at all. */
public data class SignalValue(
    val value: Double?,
    val availability: Availability,
) {
    public companion object {
        internal fun available(value: Double): SignalValue =
            SignalValue(value, Availability.AVAILABLE)

        internal val unavailable: SignalValue = SignalValue(null, Availability.UNAVAILABLE)
        internal val unknown: SignalValue = SignalValue(null, Availability.UNKNOWN)
    }
}

/** The five signals, in the spec's fixed fusion order. */
public data class Signals(
    val timing: SignalValue,
    val repetition: SignalValue,
    val trajectory: SignalValue,
    val coordinate: SignalValue,
    val environment: SignalValue,
) {
    /** Spec order matters: it fixes the summation order, and therefore parity. */
    internal fun inOrder(): List<Pair<String, SignalValue>> = listOf(
        "timing" to timing,
        "repetition" to repetition,
        "trajectory" to trajectory,
        "coordinate" to coordinate,
        "environment" to environment,
    )
}

/** The public verdict. Deliberately three-valued; `UNKNOWN` is an answer, not an error. */
public enum class TouchClassification { HUMAN, AUTOMATION, UNKNOWN }

/** Why the classifier decided what it decided. Exposed on the debug snapshot only. */
public enum class ClassificationReason {
    INSUFFICIENT_DATA,
    NO_SIGNALS,
    LOW_CONFIDENCE,
    INDETERMINATE,
    SCORE_HUMAN,
    SCORE_AUTOMATION,
}

/** Diagnostic sub-feature values, for the debug snapshot. Never transmitted. */
public class SignalDetails internal constructor() {
    internal val values: MutableMap<String, Double> = LinkedHashMap()
    internal val flags: MutableMap<String, Boolean> = LinkedHashMap()

    public fun numbers(): Map<String, Double> = values
    public fun booleans(): Map<String, Boolean> = flags

    internal fun put(key: String, value: Double) { values[key] = value }
    internal fun put(key: String, value: Boolean) { flags[key] = value }
}

/** Everything the engine computed for one evaluation. */
public class AnalysisResult internal constructor(
    public val classification: TouchClassification,
    public val reason: ClassificationReason,
    public val automationScore: Double,
    public val confidence: Double,
    public val rawScore: Double,
    public val gestureCount: Int,
    public val totalGesturesObserved: Int,
    public val signals: Signals,
    public val gestureTypes: Map<GestureType, Int>,
    public val details: Map<String, SignalDetails>,
    public val strongSignalCount: Int,
    public val decisiveReplay: Boolean,
    /** The section 6.3 override: tap hold times too uniform for a hand. Independent of [decisiveReplay]. */
    public val decisiveFixedHold: Boolean,
    public val accessibilityActive: Boolean,
)
