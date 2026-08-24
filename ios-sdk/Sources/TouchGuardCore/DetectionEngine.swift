import Foundation

/// Fusion, confidence and classification — detection-spec.md sections 6, 7 and 8.
///
/// Stateless and pure: same gestures in, same numbers out, on any thread, forever. No clock, no
/// randomness, no I/O. That is what makes the ±0.001 parity contract with the Kotlin port testable
/// at all.
public enum DetectionEngine {

    /// Floor inside the geometric mean, so a zero component cannot produce ln(0) = −∞.
    static let confidenceFloor: Double = 0.01

    /// - Parameters:
    ///   - history: the gesture ring buffer, oldest first. May contain cancelled gestures;
    ///     they are counted as observed but excluded from every feature.
    ///   - totalGesturesObserved: lifetime count for the session, including cancelled and
    ///     evicted gestures. Pass -1 to derive it from `history`.
    public static func evaluate(
        history: [Gesture],
        screen: ScreenGeometry,
        config: DetectionConfig = DetectionConfig(),
        accessibilityActive: Bool = false,
        totalGesturesObserved: Int = -1
    ) -> AnalysisResult {
        let windowed = history.count > config.maxGestureHistory
            ? Array(history.suffix(config.maxGestureHistory))
            : history
        let gestures = windowed.filter { !$0.cancelled }
        let observed = totalGesturesObserved >= 0 ? totalGesturesObserved : windowed.count

        var typeOrder: [GestureType] = []
        var typeCounts: [GestureType: Int] = [:]
        for g in gestures {
            if typeCounts[g.type] == nil { typeOrder.append(g.type) }
            typeCounts[g.type, default: 0] += 1
        }
        let types = typeOrder.map { ($0, typeCounts[$0]!) }

        var details: [String: SignalDetails] = [:]

        var timingDetail = SignalDetails()
        let timing = SignalExtractor.timing(gestures, &timingDetail)
        details["timing"] = timingDetail

        var repetitionDetail = SignalDetails()
        let repetition = SignalExtractor.repetition(gestures, screen.spatialOk, &repetitionDetail)
        details["repetition"] = repetitionDetail

        var trajectoryDetail = SignalDetails()
        let trajectory = SignalExtractor.trajectory(gestures, screen.spatialOk, &trajectoryDetail)
        details["trajectory"] = trajectoryDetail

        var coordinateDetail = SignalDetails()
        let coordinate = SignalExtractor.coordinate(gestures, screen, &coordinateDetail)
        details["coordinate"] = coordinateDetail

        var environmentDetail = SignalDetails()
        let environment = SignalExtractor.environment(gestures, &environmentDetail)
        details["environment"] = environmentDetail

        let signals = Signals(
            timing: timing,
            repetition: repetition,
            trajectory: trajectory,
            coordinate: coordinate,
            environment: environment
        )

        var availableWeight = 0.0
        var acc = 0.0
        var availableValues: [Double] = []
        for (name, signal) in signals.inOrder() {
            if signal.availability == .available, let v = signal.value {
                let w = config.signalWeights.of(name)
                availableWeight += w
                acc += w * v
                availableValues.append(v)
            }
        }

        let gestureCount = gestures.count
        let effectiveMinimumGestures = accessibilityActive
            ? config.minimumGestures * config.accessibilitySampleMultiplier
            : config.minimumGestures

        if availableWeight <= 0.0 {
            let reason: ClassificationReason = gestureCount < effectiveMinimumGestures
                ? .insufficientData
                : .noSignals
            return AnalysisResult(
                classification: .unknown,
                reason: reason,
                automationScore: 0.0,
                confidence: 0.0,
                rawScore: 0.0,
                gestureCount: gestureCount,
                totalGesturesObserved: observed,
                signals: signals,
                gestureTypes: types,
                details: details,
                strongSignalCount: 0,
                decisiveReplay: false,
                decisiveFixedHold: false,
                accessibilityActive: accessibilityActive
            )
        }

        let rawScore = acc / availableWeight

        var strongCount = 0
        for v in availableValues where v >= config.corroborationSignalMin { strongCount += 1 }
        var automationScore = strongCount >= config.corroborationRequiredSignals
            ? rawScore
            : Swift.min(rawScore, config.automationThreshold - 0.001)

        var decisiveReplay = false
        if signals.repetition.availability == .available,
           let repValue = signals.repetition.value,
           let repDetail = details["repetition"]
        {
            let dupFraction = repDetail.number("dupGestureFraction") ?? 0.0
            let pairs = repDetail.number("pairs") ?? 0.0
            if repValue >= config.decisiveRepetitionMin
                && dupFraction >= config.decisiveDupGestureMin
                && pairs >= Double(config.decisiveMinPairs)
                && gestureCount >= config.decisiveMinGestures
            {
                decisiveReplay = true
                automationScore = Swift.max(automationScore, config.decisiveScoreFloor)
            }
        }

        // §6.3 — machine-uniform tap hold time. Excluded when an assistive service is active:
        // the override's premise is that no *hand* holds this uniformly, and an assistive service
        // is a legitimate non-hand input source that measurably does (fp-accessibility-user reads
        // durationCv = 0.0000). Damping it on confidence alone would still hand the host app an
        // `automationScore` of 0.90 for a VoiceOver user, which is a false accusation whatever the
        // classification says.
        var decisiveFixedHold = false
        if signals.timing.availability == .available,
           let timingDetail = details["timing"],
           let durationCv = timingDetail.number("durationCv"),
           !accessibilityActive
        {
            let durationCount = timingDetail.number("durationCount") ?? 0.0
            if durationCv <= config.decisiveDurationCvMax
                && durationCount >= Double(config.decisiveMinTapDurations)
            {
                decisiveFixedHold = true
                automationScore = Swift.max(automationScore, config.decisiveScoreFloor)
            }
        }
        automationScore = Primitives.clamp01(automationScore)

        let sampleSufficiency = Primitives.clamp01(
            Double(gestureCount) / Double(config.confidenceFullSampleCount)
        )

        let signalCoverage = Primitives.clamp01(availableWeight / config.signalWeights.sum)
        let signalAgreement: Double
        if availableValues.count < 2 {
            signalAgreement = 0.5
        } else {

            let s = Primitives.sd(availableValues) ?? 0.0
            signalAgreement = 1.0 - 0.5 * Primitives.clamp01(s / 0.50)
        }
        let gestureDiversity = Primitives.clamp01(Double(types.count) / 2.0)

        var lnAcc = 0.0
        lnAcc += 0.40 * Foundation.log(Swift.max(sampleSufficiency, confidenceFloor))
        lnAcc += 0.25 * Foundation.log(Swift.max(signalCoverage, confidenceFloor))
        lnAcc += 0.20 * Foundation.log(Swift.max(signalAgreement, confidenceFloor))
        lnAcc += 0.15 * Foundation.log(Swift.max(gestureDiversity, confidenceFloor))
        var confidence = Primitives.clamp01(Primitives.expd(lnAcc))

        if accessibilityActive {
            confidence = Primitives.clamp01(confidence * config.accessibilityConfidenceFactor)
        }

        var confidenceDetail = SignalDetails()
        confidenceDetail.put("sampleSufficiency", sampleSufficiency)
        confidenceDetail.put("signalCoverage", signalCoverage)
        confidenceDetail.put("signalAgreement", signalAgreement)
        confidenceDetail.put("gestureDiversity", gestureDiversity)
        details["confidence"] = confidenceDetail

        var fusionDetail = SignalDetails()
        fusionDetail.put("rawScore", rawScore)
        fusionDetail.put("availableWeight", availableWeight)
        fusionDetail.put("strongSignals", Double(strongCount))
        fusionDetail.put("decisiveReplay", decisiveReplay)
        fusionDetail.put("decisiveFixedHold", decisiveFixedHold)
        details["fusion"] = fusionDetail

        let classification: TouchClassification
        let reason: ClassificationReason
        if gestureCount < effectiveMinimumGestures {
            classification = .unknown
            reason = .insufficientData
        } else if confidence < config.minimumConfidence {
            classification = .unknown
            reason = .lowConfidence
        } else if automationScore >= config.automationThreshold {
            classification = .automation
            reason = .scoreAutomation
        } else if automationScore <= config.humanThreshold {
            classification = .human
            reason = .scoreHuman
        } else {
            classification = .unknown
            reason = .indeterminate
        }

        return AnalysisResult(
            classification: classification,
            reason: reason,
            automationScore: automationScore,
            confidence: confidence,
            rawScore: rawScore,
            gestureCount: gestureCount,
            totalGesturesObserved: observed,
            signals: signals,
            gestureTypes: types,
            details: details,
            strongSignalCount: strongCount,
            decisiveReplay: decisiveReplay,
            decisiveFixedHold: decisiveFixedHold,
            accessibilityActive: accessibilityActive
        )
    }
}
