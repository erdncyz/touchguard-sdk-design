package com.touchguard

import com.touchguard.core.Availability
import com.touchguard.core.ClassificationReason
import com.touchguard.core.DetectionConfig
import com.touchguard.core.GestureType
import com.touchguard.core.TouchClassification

/**
 * The reviewed device fields, and only those.
 *
 * Every field here is low-entropy by construction: "Samsung SM-G991B, Android 14, 1080×2400 @
 * 2.625" describes tens of millions of devices. They are present because detection needs them —
 * a threshold like "the swipe covered 0.4 screen diagonals" is meaningless without the screen —
 * not because anyone wants to know which device this is.
 *
 * Nulls are honest: a field the platform did not supply stays null rather than being guessed.
 */
public data class DeviceInfo(
    val platform: String = "android",
    val manufacturer: String? = null,
    val model: String? = null,
    val osVersion: String? = null,
    val appVersion: String? = null,
    val appBuild: String? = null,
    val sdkVersion: String = TouchGuardConfig.SDK_VERSION,
    val screenWidth: Int? = null,
    val screenHeight: Int? = null,
    val screenDensity: Double? = null,
    val refreshRate: Double? = null,
    val locale: String? = null,
    val timezone: String? = null,
    val deviceClass: String? = null,
    /** Environment context only. Never contributes to automation risk. */
    val isEmulator: Boolean? = null,
)

/**
 * The answer, together with the identities it belongs to.
 *
 * This is deliberately an *extra signal*, not an authority. The client can be tampered with; a
 * high-security decision should combine this with server-side evidence (see docs/threat-model.md,
 * T12 and T13). `UNKNOWN` is a real answer meaning "not enough evidence", not an error.
 */
public class TouchGuardResult internal constructor(
    public val classification: TouchClassification,
    public val automationScore: Double,
    public val confidence: Double,
    public val gestureCount: Int,
    public val totalGesturesObserved: Int,
    /** Whatever the host passed to `setUserId`. Null while anonymous. */
    public val userId: String?,
    public val installationId: String,
    public val sessionId: String,
    public val context: TouchContext,
    /** Set by `evaluateAction`; null otherwise. */
    public val action: String?,
    /**
     * True when an accessibility service was driving input. Such sessions are damped toward
     * UNKNOWN on purpose: assistive input is genuinely synthetic, and a person using TalkBack is
     * not a bot.
     */
    public val accessibilityActive: Boolean,
    /** Wall clock, milliseconds. For correlation only; the engine uses a monotonic clock. */
    public val timestampMillis: Long,
    public val device: DeviceInfo,
    public val specVersion: Int = DetectionConfig.SPEC_VERSION,
    public val modelVersion: String = DetectionConfig.MODEL_VERSION,
    public val sdkVersion: String = TouchGuardConfig.SDK_VERSION,
) {
    public val isHuman: Boolean get() = classification == TouchClassification.HUMAN
    public val isAutomation: Boolean get() = classification == TouchClassification.AUTOMATION

    override fun toString(): String =
        "TouchGuardResult(classification=$classification, score=" +
            "${format(automationScore)}, confidence=${format(confidence)}, gestures=$gestureCount)"

    private fun format(v: Double): String = ((v * 1000).toInt() / 1000.0).toString()
}

/**
 * Everything the engine computed, including the values it used to get there.
 *
 * Debug-only by design: the sub-feature bag is behavioral detail, so it is never transmitted and
 * never persisted. Available regardless of build type, because the host may need it in a staging
 * build — but [TouchGuard.debugSnapshot] returns it only when `debugLogging` is enabled.
 */
public class DebugSnapshot internal constructor(
    public val result: TouchGuardResult,
    public val reason: ClassificationReason,
    /** Score before the corroboration gate and before the replay override. */
    public val rawScore: Double,
    public val signals: Map<String, SignalReading>,
    public val gestureTypes: Map<GestureType, Int>,
    /** Sub-feature values per signal, plus the `fusion` and `confidence` bags. */
    public val details: Map<String, Map<String, Double>>,
    public val strongSignalCount: Int,
    public val decisiveReplay: Boolean,
    /** The section 6.3 override: tap hold times too uniform for a hand. */
    public val decisiveFixedHold: Boolean,
    public val configViolations: List<DetectionConfig.Violation>,
    public val samplesObserved: Long,
    public val analysisDurationMillis: Long,
)

/** One signal's reading, with its availability preserved. */
public data class SignalReading(
    val value: Double?,
    val availability: Availability,
    val weight: Double,
)
