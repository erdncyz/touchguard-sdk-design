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

        // First-seen order, matching Android's LinkedHashMap so a debug UI on either platform
        // lists the same thing in the same order.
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

        // ---- 6. fusion over AVAILABLE signals only, in the spec's fixed order --------------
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
                accessibilityActive: accessibilityActive
            )
        }

        let rawScore = acc / availableWeight

        // ---- 6.1 corroboration gate ---------------------------------------------------------
        // The primary structural defence against false positives: no single signal, at any
        // magnitude, can produce AUTOMATION. A user who taps one pixel repeatedly, or whose
        // swipes happen to be dead straight, cannot be flagged on that alone. It references the
        // *configured* threshold so it stays coherent when an integrator retunes.
        var strongCount = 0
        for v in availableValues where v >= config.corroborationSignalMin { strongCount += 1 }
        var automationScore = strongCount >= config.corroborationRequiredSignals
            ? rawScore
            : Swift.min(rawScore, config.automationThreshold - 0.001)

        // ---- 6.2 decisive evidence override (replay) ----------------------------------------
        // A weighted mean structurally cannot express "one dimension is conclusive". A replay
        // tool reproduces *human* trajectories because it recorded a human, so trajectory and
        // timing honestly read innocent and average a saturated repetition down to ~0.47. But 20
        // gestures agreeing on shape, position, duration AND velocity is not something a hand can
        // physically produce. This is the only override in V1, and because it bypasses the gate
        // it is guarded far more tightly than the gate is.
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
        automationScore = Primitives.clamp01(automationScore)

        // ---- 7. confidence, computed independently of the score ------------------------------
        let sampleSufficiency = Primitives.clamp01(
            Double(gestureCount) / Double(config.confidenceFullSampleCount)
        )
        // Divided by the configured total rather than assumed to be 1.0, so coverage stays a
        // fraction if an integrator retunes the weights to a different sum.
        let signalCoverage = Primitives.clamp01(availableWeight / config.signalWeights.sum)
        let signalAgreement: Double
        if availableValues.count < 2 {
            signalAgreement = 0.5
        } else {
            // Bounded to [0.5, 1.0] on purpose. Disagreement between signals is a mild caution,
            // not a veto: corroboration is already enforced structurally by the gate above, and
            // an unbounded dispersion penalty combined with the geometric mean made any session
            // with one dissenting signal permanently unclassifiable — including sessions where
            // the dissent was an honest signal correctly reporting low risk.
            let s = Primitives.sd(availableValues) ?? 0.0
            signalAgreement = 1.0 - 0.5 * Primitives.clamp01(s / 0.50)
        }
        let gestureDiversity = Primitives.clamp01(Double(types.count) / 2.0)

        // Weighted *geometric* mean, so a single collapsed component drags the result down; an
        // arithmetic mean would let 30 gestures of one type with one available signal masquerade
        // as confident.
        var lnAcc = 0.0
        lnAcc += 0.40 * Foundation.log(Swift.max(sampleSufficiency, confidenceFloor))
        lnAcc += 0.25 * Foundation.log(Swift.max(signalCoverage, confidenceFloor))
        lnAcc += 0.20 * Foundation.log(Swift.max(signalAgreement, confidenceFloor))
        lnAcc += 0.15 * Foundation.log(Swift.max(gestureDiversity, confidenceFloor))
        var confidence = Primitives.clamp01(Primitives.expd(lnAcc))

        // 7.1 Accessibility damping lands on CONFIDENCE, not on the score. Suppressing the score
        // would silently relabel these sessions HUMAN — a claim the engine has not earned, since
        // assistive input genuinely is synthetic. Lowering confidence yields UNKNOWN, which is
        // the truthful statement: this input stream is not behaviorally interpretable here.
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
        details["fusion"] = fusionDetail

        // ---- 8. classification, strictly in this order ---------------------------------------
        // Note the asymmetry: AUTOMATION needs a high score AND two corroborating strong signals
        // AND sufficient confidence AND sufficient samples. HUMAN needs a low score with
        // confidence. The system fails toward UNKNOWN and HUMAN, never toward AUTOMATION.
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
            accessibilityActive: accessibilityActive
        )
    }
}
