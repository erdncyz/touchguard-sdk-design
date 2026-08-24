package com.touchguard.core

/** Per-signal fusion weights. Configuration, not constants (detection-spec.md section 9). */
public data class SignalWeights(
    val timing: Double = 0.28,
    val repetition: Double = 0.28,
    val trajectory: Double = 0.22,
    val coordinate: Double = 0.12,
    val environment: Double = 0.10,
) {
    internal fun of(name: String): Double = when (name) {
        "timing" -> timing
        "repetition" -> repetition
        "trajectory" -> trajectory
        "coordinate" -> coordinate
        "environment" -> environment
        else -> 0.0
    }

    internal val sum: Double get() = timing + repetition + trajectory + coordinate + environment
}

/**
 * Every threshold the engine uses. Nothing in the engine is hardcoded.
 *
 * These defaults are *documented starting values* derived from published behavioral-biometrics
 * ranges, not from field data. Integrators with production traffic should recalibrate;
 * `shared/tools/probe.py` exists so the effect of a change on every scenario is visible before
 * it ships.
 */
public data class DetectionConfig(
    val minimumGestures: Int = 3,
    val humanThreshold: Double = 0.30,
    val automationThreshold: Double = 0.75,
    val minimumConfidence: Double = 0.50,
    val maxGestureHistory: Int = 100,
    val corroborationSignalMin: Double = 0.70,
    val corroborationRequiredSignals: Int = 2,
    val decisiveRepetitionMin: Double = 0.95,
    val decisiveDupGestureMin: Double = 0.60,
    val decisiveMinPairs: Int = 12,
    val decisiveMinGestures: Int = 8,
    val decisiveDurationCvMax: Double = 0.02,
    val decisiveMinTapDurations: Int = 8,
    val decisiveScoreFloor: Double = 0.90,
    val confidenceFullSampleCount: Int = 8,
    val accessibilitySampleMultiplier: Int = 3,
    val accessibilityConfidenceFactor: Double = 0.50,
    val signalWeights: SignalWeights = SignalWeights(),
) {

    /** A configuration problem and what was done about it. Surfaced through the debug channel. */
    public data class Violation(val field: String, val message: String)

    /**
     * Validate, and on any problem return the default for the offending field rather than
     * throwing. An invalid config must never take the host app down (spec section 9, §85 of
     * the brief); it must degrade to something sane and say so.
     */
    public fun validated(): Pair<DetectionConfig, List<Violation>> {
        val d = DetectionConfig()
        val problems = mutableListOf<Violation>()
        var c = this

        if (minimumGestures < 1) {
            problems += Violation("minimumGestures", "must be >= 1; using ${d.minimumGestures}")
            c = c.copy(minimumGestures = d.minimumGestures)
        }
        if (maxGestureHistory < 1) {
            problems += Violation("maxGestureHistory", "must be >= 1; using ${d.maxGestureHistory}")
            c = c.copy(maxGestureHistory = d.maxGestureHistory)
        }
        if (humanThreshold !in 0.0..1.0 || automationThreshold !in 0.0..1.0) {
            problems += Violation("thresholds", "must be within [0,1]; using defaults")
            c = c.copy(humanThreshold = d.humanThreshold, automationThreshold = d.automationThreshold)
        } else if (humanThreshold > automationThreshold) {
            problems += Violation(
                "thresholds",
                "humanThreshold ($humanThreshold) > automationThreshold ($automationThreshold); using defaults",
            )
            c = c.copy(humanThreshold = d.humanThreshold, automationThreshold = d.automationThreshold)
        }
        if (minimumConfidence !in 0.0..1.0) {
            problems += Violation("minimumConfidence", "must be within [0,1]; using ${d.minimumConfidence}")
            c = c.copy(minimumConfidence = d.minimumConfidence)
        }
        if (confidenceFullSampleCount < 1) {
            problems += Violation(
                "confidenceFullSampleCount",
                "must be >= 1; using ${d.confidenceFullSampleCount}",
            )
            c = c.copy(confidenceFullSampleCount = d.confidenceFullSampleCount)
        }
        if (accessibilitySampleMultiplier < 1) {
            problems += Violation(
                "accessibilitySampleMultiplier",
                "must be >= 1; using ${d.accessibilitySampleMultiplier}",
            )
            c = c.copy(accessibilitySampleMultiplier = d.accessibilitySampleMultiplier)
        }
        if (accessibilityConfidenceFactor !in 0.0..1.0) {
            problems += Violation(
                "accessibilityConfidenceFactor",
                "must be within [0,1]; using ${d.accessibilityConfidenceFactor}",
            )
            c = c.copy(accessibilityConfidenceFactor = d.accessibilityConfidenceFactor)
        }
        if (signalWeights.sum <= 0.0 ||
            signalWeights.timing < 0.0 || signalWeights.repetition < 0.0 ||
            signalWeights.trajectory < 0.0 || signalWeights.coordinate < 0.0 ||
            signalWeights.environment < 0.0
        ) {
            problems += Violation("signalWeights", "must be non-negative and sum > 0; using defaults")
            c = c.copy(signalWeights = d.signalWeights)
        }
        if (decisiveDurationCvMax !in 0.0..1.0 || decisiveMinTapDurations < 1) {
            problems += Violation("decisiveFixedHold", "out of range; using defaults")
            c = c.copy(
                decisiveDurationCvMax = d.decisiveDurationCvMax,
                decisiveMinTapDurations = d.decisiveMinTapDurations,
            )
        }
        if (corroborationSignalMin !in 0.0..1.0 || corroborationRequiredSignals < 1) {
            problems += Violation("corroboration", "out of range; using defaults")
            c = c.copy(
                corroborationSignalMin = d.corroborationSignalMin,
                corroborationRequiredSignals = d.corroborationRequiredSignals,
            )
        }
        return c to problems
    }

    public companion object {
        public const val SPEC_VERSION: Int = 1
        public const val MODEL_VERSION: String = "1.2.0"
    }
}
