import Foundation

/// Touch phase, as reported by the platform collector.
public enum TouchPhase: String, Sendable, CaseIterable {
    case down = "DOWN"
    case move = "MOVE"
    case up = "UP"
    case cancel = "CANCEL"
}

/// Input tool. Mapped approximately across platforms; see detection-spec.md section 10.
public enum ToolType: String, Sendable, CaseIterable {
    case finger = "FINGER"
    case stylus = "STYLUS"
    case mouse = "MOUSE"
    case unknown = "UNKNOWN"
}

/// Platform-neutral touch sample — the only thing a collector is allowed to hand the engine.
///
/// `t` is **seconds on a monotonic clock**, relative to session start. Wall-clock time is not
/// monotonic and is attacker-settable, so collectors must use `SystemClock.uptimeMillis` on
/// Android and `UITouch.timestamp` on iOS.
///
/// `x`/`y` are device pixels; the engine converts to u-space itself. Absent platform values are
/// `Double.nan`, never a substituted default — the difference between "no pressure sensor" and
/// "pressure was 1.0" is load-bearing (see detection-spec.md section 5.5).
public struct TouchSample: Sendable {
    public let pointerId: Int
    public let phase: TouchPhase
    public let t: Double
    public let x: Double
    public let y: Double
    public let pressure: Double
    public let size: Double
    public let major: Double
    public let minor: Double
    public let toolType: ToolType
    public let scroll: Bool

    public init(
        pointerId: Int,
        phase: TouchPhase,
        t: Double,
        x: Double,
        y: Double,
        pressure: Double = .nan,
        size: Double = .nan,
        major: Double = .nan,
        minor: Double = .nan,
        toolType: ToolType = .finger,
        scroll: Bool = false
    ) {
        self.pointerId = pointerId
        self.phase = phase
        self.t = t
        self.x = x
        self.y = y
        self.pressure = pressure
        self.size = size
        self.major = major
        self.minor = minor
        self.toolType = toolType
        self.scroll = scroll
    }
}

/// Gesture type per detection-spec.md section 2.2.
public enum GestureType: String, Sendable, CaseIterable {
    case tap = "TAP"
    case doubleTap = "DOUBLE_TAP"
    case longPress = "LONG_PRESS"
    case swipe = "SWIPE"
    case drag = "DRAG"
    case scroll = "SCROLL"
    case multiTouch = "MULTI_TOUCH"
    case unknown = "UNKNOWN"

    /// Path gestures are the only ones with meaningful trajectory and shape features.
    public var isPath: Bool { self == .swipe || self == .drag || self == .scroll }
}

/// A completed gesture. Holds the primary pointer's path in **u-space** (screen diagonal = 1.0).
///
/// Raw samples live only here, inside the bounded in-memory history buffer. They are never
/// written to disk and never transmitted.
public struct Gesture: Sendable {
    public let type: GestureType
    let xs: [Double]
    let ys: [Double]
    let times: [Double]
    let pressures: [Double]
    let majors: [Double]
    public let tStart: Double
    public let tEnd: Double
    public let maxPointers: Int
    public let cancelled: Bool

    init(
        type: GestureType,
        xs: [Double],
        ys: [Double],
        times: [Double],
        pressures: [Double],
        majors: [Double],
        tStart: Double,
        tEnd: Double,
        maxPointers: Int,
        cancelled: Bool
    ) {
        self.type = type
        self.xs = xs
        self.ys = ys
        self.times = times
        self.pressures = pressures
        self.majors = majors
        self.tStart = tStart
        self.tEnd = tEnd
        self.maxPointers = maxPointers
        self.cancelled = cancelled
    }

    public var sampleCount: Int { xs.count }

    public var duration: Double { tEnd - tStart }

    public var pathLength: Double {
        var total = 0.0
        guard xs.count > 1 else { return 0.0 }
        for i in 0..<(xs.count - 1) {
            total += Primitives.dist(xs[i], ys[i], xs[i + 1], ys[i + 1])
        }
        return total
    }

    public var straightDistance: Double {
        if xs.count < 2 { return 0.0 }
        return Primitives.dist(xs[0], ys[0], xs[xs.count - 1], ys[ys.count - 1])
    }
}

/// Tri-state feature availability (detection-spec.md section 4).
///
/// `unavailable` — the platform or this session cannot supply the input at all.
/// `unknown`     — input may exist but there is not enough of it yet.
///
/// Either way the term is dropped from the weighted mean and its weight renormalized away.
/// Absence never raises risk.
public enum Availability: String, Sendable, CaseIterable {
    case available = "AVAILABLE"
    case unavailable = "UNAVAILABLE"
    case unknown = "UNKNOWN"
}

/// A signal's risk in [0,1] together with whether it could be computed at all.
public struct SignalValue: Sendable {
    public let value: Double?
    public let availability: Availability

    public init(value: Double?, availability: Availability) {
        self.value = value
        self.availability = availability
    }

    static func available(_ value: Double) -> SignalValue {
        SignalValue(value: value, availability: .available)
    }

    static let unavailable = SignalValue(value: nil, availability: .unavailable)
    static let unknown = SignalValue(value: nil, availability: .unknown)
}

/// The five signals, in the spec's fixed fusion order.
public struct Signals: Sendable {
    public let timing: SignalValue
    public let repetition: SignalValue
    public let trajectory: SignalValue
    public let coordinate: SignalValue
    public let environment: SignalValue

    /// Spec order matters: it fixes the summation order, and therefore parity.
    public func inOrder() -> [(String, SignalValue)] {
        [
            ("timing", timing),
            ("repetition", repetition),
            ("trajectory", trajectory),
            ("coordinate", coordinate),
            ("environment", environment),
        ]
    }
}

/// The public verdict. Deliberately three-valued; `unknown` is an answer, not an error.
public enum TouchClassification: String, Sendable, CaseIterable {
    case human = "HUMAN"
    case automation = "AUTOMATION"
    case unknown = "UNKNOWN"
}

/// Why the classifier decided what it decided. Exposed on the debug snapshot only.
public enum ClassificationReason: String, Sendable, CaseIterable {
    case insufficientData = "INSUFFICIENT_DATA"
    case noSignals = "NO_SIGNALS"
    case lowConfidence = "LOW_CONFIDENCE"
    case indeterminate = "INDETERMINATE"
    case scoreHuman = "SCORE_HUMAN"
    case scoreAutomation = "SCORE_AUTOMATION"
}

/// Diagnostic sub-feature values, for the debug snapshot. Never transmitted.
///
/// Insertion order is preserved so a debug UI lists sub-features in the order the spec computes
/// them; Swift's `Dictionary` has no order of its own.
public struct SignalDetails: Sendable {
    private var numberKeys: [String] = []
    private var boolKeys: [String] = []
    private var numberValues: [String: Double] = [:]
    private var boolValues: [String: Bool] = [:]

    init() {}

    public func numbers() -> [(String, Double)] { numberKeys.map { ($0, numberValues[$0]!) } }
    public func booleans() -> [(String, Bool)] { boolKeys.map { ($0, boolValues[$0]!) } }

    public func number(_ key: String) -> Double? { numberValues[key] }
    public func boolean(_ key: String) -> Bool? { boolValues[key] }

    mutating func put(_ key: String, _ value: Double) {
        if numberValues.updateValue(value, forKey: key) == nil { numberKeys.append(key) }
    }

    mutating func put(_ key: String, _ value: Bool) {
        if boolValues.updateValue(value, forKey: key) == nil { boolKeys.append(key) }
    }
}

/// Everything the engine computed for one evaluation.
public struct AnalysisResult: Sendable {
    public let classification: TouchClassification
    public let reason: ClassificationReason
    public let automationScore: Double
    public let confidence: Double
    public let rawScore: Double
    public let gestureCount: Int
    public let totalGesturesObserved: Int
    public let signals: Signals
    /// Counts keyed by type, in first-seen order — the same order Android's LinkedHashMap yields.
    public let gestureTypes: [(GestureType, Int)]
    public let details: [String: SignalDetails]
    public let strongSignalCount: Int
    public let decisiveReplay: Bool
    /// The §6.3 override: tap hold times too uniform for a hand. Independent of `decisiveReplay`.
    public let decisiveFixedHold: Bool
    public let accessibilityActive: Bool

    /// Number of distinct gesture types, which is what the confidence model actually uses.
    public var gestureTypeCount: Int { gestureTypes.count }
}
