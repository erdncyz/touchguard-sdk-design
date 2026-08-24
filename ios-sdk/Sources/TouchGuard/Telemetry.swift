import Foundation
import TouchGuardCore

/// One report, ready to send. Mirrors `shared/schemas/telemetry.schema.json`.
///
/// What is absent from this type is the point of it. There is no field for a coordinate, a force
/// reading, a timestamp series or a gesture path, in any privacy mode — the schema declares
/// `additionalProperties: false` so a server would reject them, and the type here cannot express
/// them so no future edit adds one by accident.
///
/// ``signals`` and ``gestureTypeCounts`` are populated only in ``PrivacyMode/balanced``. They are
/// irreversible aggregates, but they are behavioral, so they are opt-in.
public struct TelemetryPayload: Sendable {
    public let schemaVersion: Int
    public let userId: String?
    public let installationId: String
    public let sessionId: String
    public let device: DeviceInfo
    public let classification: TouchClassification
    public let automationScore: Double
    public let confidence: Double
    public let gestureCount: Int
    public let totalGesturesObserved: Int
    public let classificationReason: ClassificationReason
    public let clientTimestamp: Int64
    public let sessionStartedAt: Int64?
    public let privacyMode: PrivacyMode
    public let context: TouchContext
    public let action: String?
    public let signals: [String: SignalReading]?
    public let gestureTypeCounts: [String: Int]?
    public let contextFlags: [String: Bool]?
    public let sdkVersion: String
    public let modelVersion: String
    public let specVersion: Int

    /// True when this report exists because the user signed in or out, rather than because a gesture
    /// was analyzed.
    ///
    /// Local to the transport and *not* part of the envelope — the schema names no such property and
    /// forbids unknown ones. A transport that throttles must let these through: every other report
    /// can be dropped in favor of a fresher one, but this is the only report that carries a change of
    /// identity, and dropping it leaves the server attributing the device to whoever it last heard
    /// about.
    public let isIdentityChange: Bool

    init(
        schemaVersion: Int = 1,
        userId: String?,
        installationId: String,
        sessionId: String,
        device: DeviceInfo,
        classification: TouchClassification,
        automationScore: Double,
        confidence: Double,
        gestureCount: Int,
        totalGesturesObserved: Int,
        classificationReason: ClassificationReason,
        clientTimestamp: Int64,
        sessionStartedAt: Int64?,
        privacyMode: PrivacyMode,
        context: TouchContext,
        action: String?,
        signals: [String: SignalReading]?,
        gestureTypeCounts: [String: Int]?,
        contextFlags: [String: Bool]?,
        isIdentityChange: Bool = false,
        sdkVersion: String = TouchGuardConfig.sdkVersion,
        modelVersion: String = DetectionConfig.modelVersion,
        specVersion: Int = DetectionConfig.specVersion
    ) {
        self.schemaVersion = schemaVersion
        self.userId = userId
        self.installationId = installationId
        self.sessionId = sessionId
        self.device = device
        self.classification = classification
        self.automationScore = automationScore
        self.confidence = confidence
        self.gestureCount = gestureCount
        self.totalGesturesObserved = totalGesturesObserved
        self.classificationReason = classificationReason
        self.clientTimestamp = clientTimestamp
        self.sessionStartedAt = sessionStartedAt
        self.privacyMode = privacyMode
        self.context = context
        self.action = action
        self.signals = signals
        self.gestureTypeCounts = gestureTypeCounts
        self.contextFlags = contextFlags
        self.isIdentityChange = isIdentityChange
        self.sdkVersion = sdkVersion
        self.modelVersion = modelVersion
        self.specVersion = specVersion
    }
}

/// How reports reach a server — if they ever do.
///
/// There is no default implementation, no bundled HTTP client and no endpoint compiled into the
/// SDK. That is a security position, not an omission: an SDK that shipped its own authenticated
/// transport would have to ship a credential with it, and a credential in an app bundle is a
/// credential an attacker has. The host app already has authenticated network machinery; it injects
/// one here and keeps its secrets where secrets belong.
///
/// Implementations must never throw: the SDK awaits this from a detached task and treats any
/// failure as "not reported".
public protocol TelemetryTransport: Sendable {
    /// - Returns: true if the report was accepted for delivery. Retry policy is the host's call.
    func send(_ payload: TelemetryPayload) async -> Bool
}

/// The default. Reports nowhere, which is why the SDK works fully offline.
public struct NoOpTransport: TelemetryTransport {
    public init() {}
    public func send(_ payload: TelemetryPayload) async -> Bool { true }
}

/// Builds a payload honoring ``PrivacyMode``. The single place the mode is enforced.
func buildPayload(
    result: TouchGuardResult,
    reason: ClassificationReason,
    mode: PrivacyMode,
    signals: [String: SignalReading],
    gestureTypeCounts: [String: Int],
    contextFlags: [String: Bool],
    sessionStartedAt: Int64?,
    isIdentityChange: Bool = false
) -> TelemetryPayload {
    // STRICT withholds the behavioral aggregates entirely. Same code path, one branch, so there is
    // no second place where a mode could be forgotten.
    let behavioral = mode == .balanced
    return TelemetryPayload(
        userId: result.userId,
        installationId: result.installationId,
        sessionId: result.sessionId,
        device: result.device,
        classification: result.classification,
        automationScore: result.automationScore,
        confidence: result.confidence,
        gestureCount: result.gestureCount,
        totalGesturesObserved: result.totalGesturesObserved,
        classificationReason: reason,
        clientTimestamp: result.timestampMillis,
        sessionStartedAt: sessionStartedAt,
        privacyMode: mode,
        context: result.context,
        action: result.action,
        signals: behavioral ? signals : nil,
        gestureTypeCounts: behavioral ? gestureTypeCounts : nil,
        contextFlags: behavioral ? contextFlags : nil,
        isIdentityChange: isIdentityChange
    )
}

extension SignalReading {
    /// Availability travels with every signal value; a nil value must not be read as zero risk.
    var isAvailable: Bool { availability == .available }
}
