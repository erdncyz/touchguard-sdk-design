package com.touchguard.core

import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min

/**
 * Fusion, confidence and classification — detection-spec.md sections 6, 7 and 8.
 *
 * Stateless and pure: same gestures in, same numbers out, on any thread, forever. No clock, no
 * randomness, no I/O. That is what makes the ±0.001 parity contract with the Swift port testable
 * at all.
 */
public object DetectionEngine {

    /**
     * @param history the gesture ring buffer, oldest first. May contain cancelled gestures;
     *   they are counted as observed but excluded from every feature.
     * @param totalGesturesObserved lifetime count for the session, including cancelled and
     *   evicted gestures. Pass -1 to derive it from [history].
     */
    public fun evaluate(
        history: List<Gesture>,
        screen: ScreenGeometry,
        config: DetectionConfig = DetectionConfig(),
        accessibilityActive: Boolean = false,
        totalGesturesObserved: Int = -1,
    ): AnalysisResult {
        val windowed = if (history.size > config.maxGestureHistory) {
            history.takeLast(config.maxGestureHistory)
        } else {
            history
        }
        val gestures = windowed.filter { !it.cancelled }
        val observed = if (totalGesturesObserved >= 0) totalGesturesObserved else windowed.size

        val types = LinkedHashMap<GestureType, Int>()
        for (g in gestures) types[g.type] = (types[g.type] ?: 0) + 1

        val details = LinkedHashMap<String, SignalDetails>()
        fun detail(name: String): SignalDetails = SignalDetails().also { details[name] = it }

        val signals = Signals(
            timing = SignalExtractor.timing(gestures, detail("timing")),
            repetition = SignalExtractor.repetition(gestures, screen.spatialOk, detail("repetition")),
            trajectory = SignalExtractor.trajectory(gestures, screen.spatialOk, detail("trajectory")),
            coordinate = SignalExtractor.coordinate(gestures, screen, detail("coordinate")),
            environment = SignalExtractor.environment(gestures, detail("environment")),
        )

        var availableWeight = 0.0
        var acc = 0.0
        val availableValues = ArrayList<Double>(5)
        for ((name, signal) in signals.inOrder()) {
            val v = signal.value
            if (signal.availability == Availability.AVAILABLE && v != null) {
                val w = config.signalWeights.of(name)
                availableWeight += w
                acc += w * v
                availableValues.add(v)
            }
        }

        val gestureCount = gestures.size
        val effectiveMinimumGestures = if (accessibilityActive) {
            config.minimumGestures * config.accessibilitySampleMultiplier
        } else {
            config.minimumGestures
        }

        if (availableWeight <= 0.0) {
            val reason = if (gestureCount < effectiveMinimumGestures) {
                ClassificationReason.INSUFFICIENT_DATA
            } else {
                ClassificationReason.NO_SIGNALS
            }
            return AnalysisResult(
                classification = TouchClassification.UNKNOWN,
                reason = reason,
                automationScore = 0.0,
                confidence = 0.0,
                rawScore = 0.0,
                gestureCount = gestureCount,
                totalGesturesObserved = observed,
                signals = signals,
                gestureTypes = types,
                details = details,
                strongSignalCount = 0,
                decisiveReplay = false,
                decisiveFixedHold = false,
                accessibilityActive = accessibilityActive,
            )
        }

        val rawScore = acc / availableWeight

        var strongCount = 0
        for (v in availableValues) if (v >= config.corroborationSignalMin) strongCount++
        var automationScore = if (strongCount >= config.corroborationRequiredSignals) {
            rawScore
        } else {
            min(rawScore, config.automationThreshold - 0.001)
        }

        val repDetail = details["repetition"]
        val repValue = signals.repetition.value
        var decisiveReplay = false
        if (signals.repetition.availability == Availability.AVAILABLE && repValue != null && repDetail != null) {
            val dupFraction = repDetail.values["dupGestureFraction"] ?: 0.0
            val pairs = repDetail.values["pairs"] ?: 0.0
            if (repValue >= config.decisiveRepetitionMin &&
                dupFraction >= config.decisiveDupGestureMin &&
                pairs >= config.decisiveMinPairs.toDouble() &&
                gestureCount >= config.decisiveMinGestures
            ) {
                decisiveReplay = true
                automationScore = max(automationScore, config.decisiveScoreFloor)
            }
        }

        // Section 6.3 -- machine-uniform tap hold time. Excluded when an assistive service is
        // active: the override's premise is that no *hand* holds this uniformly, and an assistive
        // service is a legitimate non-hand input source that measurably does
        // (fp-accessibility-user reads durationCv = 0.0000). Damping it on confidence alone would
        // still hand the host app an automationScore of 0.90 for a TalkBack user, which is a false
        // accusation whatever the classification says.
        val timingDetail = details["timing"]
        val durationCv = timingDetail?.values?.get("durationCv")
        var decisiveFixedHold = false
        if (signals.timing.availability == Availability.AVAILABLE && durationCv != null &&
            !accessibilityActive
        ) {
            val durationCount = timingDetail.values["durationCount"] ?: 0.0
            if (durationCv <= config.decisiveDurationCvMax &&
                durationCount >= config.decisiveMinTapDurations.toDouble()
            ) {
                decisiveFixedHold = true
                automationScore = max(automationScore, config.decisiveScoreFloor)
            }
        }
        automationScore = Primitives.clamp01(automationScore)

        val sampleSufficiency =
            Primitives.clamp01(gestureCount.toDouble() / config.confidenceFullSampleCount)

        val signalCoverage = Primitives.clamp01(availableWeight / config.signalWeights.sum)
        val signalAgreement = if (availableValues.size < 2) {
            0.5
        } else {

            val s = Primitives.sd(availableValues) ?: 0.0
            1.0 - 0.5 * Primitives.clamp01(s / 0.50)
        }
        val gestureDiversity = Primitives.clamp01(types.size / 2.0)

        var lnAcc = 0.0
        lnAcc += 0.40 * ln(max(sampleSufficiency, CONFIDENCE_FLOOR))
        lnAcc += 0.25 * ln(max(signalCoverage, CONFIDENCE_FLOOR))
        lnAcc += 0.20 * ln(max(signalAgreement, CONFIDENCE_FLOOR))
        lnAcc += 0.15 * ln(max(gestureDiversity, CONFIDENCE_FLOOR))
        var confidence = Primitives.clamp01(Primitives.expd(lnAcc))

        if (accessibilityActive) {
            confidence = Primitives.clamp01(confidence * config.accessibilityConfidenceFactor)
        }

        val confidenceDetail = SignalDetails()
        confidenceDetail.put("sampleSufficiency", sampleSufficiency)
        confidenceDetail.put("signalCoverage", signalCoverage)
        confidenceDetail.put("signalAgreement", signalAgreement)
        confidenceDetail.put("gestureDiversity", gestureDiversity)
        details["confidence"] = confidenceDetail

        val fusionDetail = SignalDetails()
        fusionDetail.put("rawScore", rawScore)
        fusionDetail.put("availableWeight", availableWeight)
        fusionDetail.put("strongSignals", strongCount.toDouble())
        fusionDetail.put("decisiveReplay", decisiveReplay)
        fusionDetail.put("decisiveFixedHold", decisiveFixedHold)
        details["fusion"] = fusionDetail

        val classification: TouchClassification
        val reason: ClassificationReason
        when {
            gestureCount < effectiveMinimumGestures -> {
                classification = TouchClassification.UNKNOWN
                reason = ClassificationReason.INSUFFICIENT_DATA
            }
            confidence < config.minimumConfidence -> {
                classification = TouchClassification.UNKNOWN
                reason = ClassificationReason.LOW_CONFIDENCE
            }
            automationScore >= config.automationThreshold -> {
                classification = TouchClassification.AUTOMATION
                reason = ClassificationReason.SCORE_AUTOMATION
            }
            automationScore <= config.humanThreshold -> {
                classification = TouchClassification.HUMAN
                reason = ClassificationReason.SCORE_HUMAN
            }
            else -> {
                classification = TouchClassification.UNKNOWN
                reason = ClassificationReason.INDETERMINATE
            }
        }

        return AnalysisResult(
            classification = classification,
            reason = reason,
            automationScore = automationScore,
            confidence = confidence,
            rawScore = rawScore,
            gestureCount = gestureCount,
            totalGesturesObserved = observed,
            signals = signals,
            gestureTypes = types,
            details = details,
            strongSignalCount = strongCount,
            decisiveReplay = decisiveReplay,
            decisiveFixedHold = decisiveFixedHold,
            accessibilityActive = accessibilityActive,
        )
    }

    /** Floor inside the geometric mean, so a zero component cannot produce ln(0) = −∞. */
    internal const val CONFIDENCE_FLOOR: Double = 0.01
}
