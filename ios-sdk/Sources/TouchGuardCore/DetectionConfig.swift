import Foundation

/// Per-signal fusion weights. Configuration, not constants (detection-spec.md section 9).
public struct SignalWeights: Sendable, Equatable {
    public var timing: Double
    public var repetition: Double
    public var trajectory: Double
    public var coordinate: Double
    public var environment: Double

    public init(
        timing: Double = 0.28,
        repetition: Double = 0.28,
        trajectory: Double = 0.22,
        coordinate: Double = 0.12,
        environment: Double = 0.10
    ) {
        self.timing = timing
        self.repetition = repetition
        self.trajectory = trajectory
        self.coordinate = coordinate
        self.environment = environment
    }

    /// Lookup by the spec's signal name, so a caller iterating ``Signals/inOrder()`` can pair each
    /// reading with its weight without restating the mapping.
    public func of(_ name: String) -> Double {
        switch name {
        case "timing": return timing
        case "repetition": return repetition
        case "trajectory": return trajectory
        case "coordinate": return coordinate
        case "environment": return environment
        default: return 0.0
        }
    }

    var sum: Double { timing + repetition + trajectory + coordinate + environment }
}

/// Every threshold the engine uses. Nothing in the engine is hardcoded.
///
/// These defaults are *documented starting values* derived from published behavioral-biometrics
/// ranges, not from field data. Integrators with production traffic should recalibrate;
/// `shared/tools/probe.py` exists so the effect of a change on every scenario is visible before
/// it ships.
///
/// The values are identical to the Kotlin `DetectionConfig` by contract, not by coincidence: the
/// parity vectors are evaluated with the defaults, so any drift here fails the test suite.
public struct DetectionConfig: Sendable, Equatable {
    public var minimumGestures: Int
    public var humanThreshold: Double
    public var automationThreshold: Double
    public var minimumConfidence: Double
    public var maxGestureHistory: Int
    public var corroborationSignalMin: Double
    public var corroborationRequiredSignals: Int
    public var decisiveRepetitionMin: Double
    public var decisiveDupGestureMin: Double
    public var decisiveMinPairs: Int
    public var decisiveMinGestures: Int
    public var decisiveDurationCvMax: Double
    public var decisiveMinTapDurations: Int
    public var decisiveScoreFloor: Double
    public var confidenceFullSampleCount: Int
    public var accessibilitySampleMultiplier: Int
    public var accessibilityConfidenceFactor: Double
    public var signalWeights: SignalWeights

    public init(
        minimumGestures: Int = 3,
        humanThreshold: Double = 0.30,
        automationThreshold: Double = 0.75,
        minimumConfidence: Double = 0.50,
        maxGestureHistory: Int = 100,
        corroborationSignalMin: Double = 0.70,
        corroborationRequiredSignals: Int = 2,
        decisiveRepetitionMin: Double = 0.95,
        decisiveDupGestureMin: Double = 0.60,
        decisiveMinPairs: Int = 12,
        decisiveMinGestures: Int = 8,
        decisiveDurationCvMax: Double = 0.02,
        decisiveMinTapDurations: Int = 8,
        decisiveScoreFloor: Double = 0.90,
        confidenceFullSampleCount: Int = 8,
        accessibilitySampleMultiplier: Int = 3,
        accessibilityConfidenceFactor: Double = 0.50,
        signalWeights: SignalWeights = SignalWeights()
    ) {
        self.minimumGestures = minimumGestures
        self.humanThreshold = humanThreshold
        self.automationThreshold = automationThreshold
        self.minimumConfidence = minimumConfidence
        self.maxGestureHistory = maxGestureHistory
        self.corroborationSignalMin = corroborationSignalMin
        self.corroborationRequiredSignals = corroborationRequiredSignals
        self.decisiveRepetitionMin = decisiveRepetitionMin
        self.decisiveDupGestureMin = decisiveDupGestureMin
        self.decisiveMinPairs = decisiveMinPairs
        self.decisiveMinGestures = decisiveMinGestures
        self.decisiveDurationCvMax = decisiveDurationCvMax
        self.decisiveMinTapDurations = decisiveMinTapDurations
        self.decisiveScoreFloor = decisiveScoreFloor
        self.confidenceFullSampleCount = confidenceFullSampleCount
        self.accessibilitySampleMultiplier = accessibilitySampleMultiplier
        self.accessibilityConfidenceFactor = accessibilityConfidenceFactor
        self.signalWeights = signalWeights
    }

    /// A configuration problem and what was done about it. Surfaced through the debug channel.
    public struct Violation: Sendable, Equatable {
        public let field: String
        public let message: String
    }

    /// Validate, and on any problem return the default for the offending field rather than
    /// throwing. An invalid config must never take the host app down (spec section 9, §85 of
    /// the brief); it must degrade to something sane and say so.
    public func validated() -> (DetectionConfig, [Violation]) {
        let d = DetectionConfig()
        var problems: [Violation] = []
        var c = self

        if minimumGestures < 1 {
            problems.append(Violation(field: "minimumGestures", message: "must be >= 1; using \(d.minimumGestures)"))
            c.minimumGestures = d.minimumGestures
        }
        if maxGestureHistory < 1 {
            problems.append(Violation(field: "maxGestureHistory", message: "must be >= 1; using \(d.maxGestureHistory)"))
            c.maxGestureHistory = d.maxGestureHistory
        }
        if !inUnit(humanThreshold) || !inUnit(automationThreshold) {
            problems.append(Violation(field: "thresholds", message: "must be within [0,1]; using defaults"))
            c.humanThreshold = d.humanThreshold
            c.automationThreshold = d.automationThreshold
        } else if humanThreshold > automationThreshold {
            problems.append(Violation(
                field: "thresholds",
                message: "humanThreshold (\(humanThreshold)) > automationThreshold (\(automationThreshold)); using defaults"
            ))
            c.humanThreshold = d.humanThreshold
            c.automationThreshold = d.automationThreshold
        }
        if !inUnit(minimumConfidence) {
            problems.append(Violation(field: "minimumConfidence", message: "must be within [0,1]; using \(d.minimumConfidence)"))
            c.minimumConfidence = d.minimumConfidence
        }
        if confidenceFullSampleCount < 1 {
            problems.append(Violation(field: "confidenceFullSampleCount", message: "must be >= 1; using \(d.confidenceFullSampleCount)"))
            c.confidenceFullSampleCount = d.confidenceFullSampleCount
        }
        if accessibilitySampleMultiplier < 1 {
            problems.append(Violation(field: "accessibilitySampleMultiplier", message: "must be >= 1; using \(d.accessibilitySampleMultiplier)"))
            c.accessibilitySampleMultiplier = d.accessibilitySampleMultiplier
        }
        if !inUnit(accessibilityConfidenceFactor) {
            problems.append(Violation(field: "accessibilityConfidenceFactor", message: "must be within [0,1]; using \(d.accessibilityConfidenceFactor)"))
            c.accessibilityConfidenceFactor = d.accessibilityConfidenceFactor
        }
        if signalWeights.sum <= 0.0
            || signalWeights.timing < 0.0 || signalWeights.repetition < 0.0
            || signalWeights.trajectory < 0.0 || signalWeights.coordinate < 0.0
            || signalWeights.environment < 0.0
        {
            problems.append(Violation(field: "signalWeights", message: "must be non-negative and sum > 0; using defaults"))
            c.signalWeights = d.signalWeights
        }
        if !inUnit(decisiveDurationCvMax) || decisiveMinTapDurations < 1 {
            problems.append(Violation(field: "decisiveFixedHold", message: "out of range; using defaults"))
            c.decisiveDurationCvMax = d.decisiveDurationCvMax
            c.decisiveMinTapDurations = d.decisiveMinTapDurations
        }
        if !inUnit(corroborationSignalMin) || corroborationRequiredSignals < 1 {
            problems.append(Violation(field: "corroboration", message: "out of range; using defaults"))
            c.corroborationSignalMin = d.corroborationSignalMin
            c.corroborationRequiredSignals = d.corroborationRequiredSignals
        }
        return (c, problems)
    }

    /// NaN must fail the range check rather than pass it, which `0.0...1.0 ~= x` would not do.
    private func inUnit(_ x: Double) -> Bool { !x.isNaN && x >= 0.0 && x <= 1.0 }

    public static let specVersion: Int = 1
    public static let modelVersion: String = "1.3.0"
}
