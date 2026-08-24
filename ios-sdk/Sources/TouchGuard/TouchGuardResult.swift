import Foundation
import TouchGuardCore

/// The reviewed device fields, and only those.
///
/// Every field here is low-entropy by construction: "Apple iPhone14,3, iOS 17.4, 430×932 @ 3.0"
/// describes tens of millions of devices. They are present because detection needs them — a
/// threshold like "the swipe covered 0.4 screen diagonals" is meaningless without the screen —
/// not because anyone wants to know which device this is.
///
/// What is *not* here is the point: no `identifierForVendor`, no advertising identifier, no serial
/// number, no carrier, no Wi-Fi or Bluetooth identity, no location. See docs/privacy.md.
///
/// `nil`s are honest: a field the platform did not supply stays nil rather than being guessed.
public struct DeviceInfo: Sendable, Equatable {
    public let platform: String
    public let manufacturer: String?
    public let model: String?
    public let osVersion: String?
    public let appVersion: String?
    public let appBuild: String?
    public let sdkVersion: String
    /// Points, not pixels — the same unit the touch coordinates arrive in, so u-space is coherent.
    public let screenWidth: Int?
    public let screenHeight: Int?
    public let screenDensity: Double?
    public let refreshRate: Double?
    public let locale: String?
    public let timezone: String?
    public let deviceClass: String?
    /// Environment context only. Never contributes to automation risk.
    public let isEmulator: Bool?

    public init(
        platform: String = "ios",
        manufacturer: String? = nil,
        model: String? = nil,
        osVersion: String? = nil,
        appVersion: String? = nil,
        appBuild: String? = nil,
        sdkVersion: String = TouchGuardConfig.sdkVersion,
        screenWidth: Int? = nil,
        screenHeight: Int? = nil,
        screenDensity: Double? = nil,
        refreshRate: Double? = nil,
        locale: String? = nil,
        timezone: String? = nil,
        deviceClass: String? = nil,
        isEmulator: Bool? = nil
    ) {
        self.platform = platform
        self.manufacturer = manufacturer
        self.model = model
        self.osVersion = osVersion
        self.appVersion = appVersion
        self.appBuild = appBuild
        self.sdkVersion = sdkVersion
        self.screenWidth = screenWidth
        self.screenHeight = screenHeight
        self.screenDensity = screenDensity
        self.refreshRate = refreshRate
        self.locale = locale
        self.timezone = timezone
        self.deviceClass = deviceClass
        self.isEmulator = isEmulator
    }
}

/// The answer, together with the identities it belongs to.
///
/// This is deliberately an *extra signal*, not an authority. The client can be tampered with; a
/// high-security decision should combine this with server-side evidence (see docs/threat-model.md,
/// T12 and T13). `.unknown` is a real answer meaning "not enough evidence", not an error.
public struct TouchGuardResult: Sendable {
    public let classification: TouchClassification
    public let automationScore: Double
    public let confidence: Double
    public let gestureCount: Int
    public let totalGesturesObserved: Int
    /// Whatever the host passed to `setUserId`. Nil while anonymous.
    public let userId: String?
    public let installationId: String
    public let sessionId: String
    public let context: TouchContext
    /// Set by `evaluateAction`; nil otherwise.
    public let action: String?
    /// True when an assistive service was driving input. Such sessions are damped toward
    /// `.unknown` on purpose: assistive input is genuinely synthetic, and a person using VoiceOver
    /// is not a bot.
    public let accessibilityActive: Bool
    /// Wall clock, milliseconds. For correlation only; the engine uses a monotonic clock.
    public let timestampMillis: Int64
    public let device: DeviceInfo
    public let specVersion: Int
    public let modelVersion: String
    public let sdkVersion: String

    init(
        classification: TouchClassification,
        automationScore: Double,
        confidence: Double,
        gestureCount: Int,
        totalGesturesObserved: Int,
        userId: String?,
        installationId: String,
        sessionId: String,
        context: TouchContext,
        action: String?,
        accessibilityActive: Bool,
        timestampMillis: Int64,
        device: DeviceInfo,
        specVersion: Int = DetectionConfig.specVersion,
        modelVersion: String = DetectionConfig.modelVersion,
        sdkVersion: String = TouchGuardConfig.sdkVersion
    ) {
        self.classification = classification
        self.automationScore = automationScore
        self.confidence = confidence
        self.gestureCount = gestureCount
        self.totalGesturesObserved = totalGesturesObserved
        self.userId = userId
        self.installationId = installationId
        self.sessionId = sessionId
        self.context = context
        self.action = action
        self.accessibilityActive = accessibilityActive
        self.timestampMillis = timestampMillis
        self.device = device
        self.specVersion = specVersion
        self.modelVersion = modelVersion
        self.sdkVersion = sdkVersion
    }

    public var isHuman: Bool { classification == .human }
    public var isAutomation: Bool { classification == .automation }
}

extension TouchGuardResult: CustomStringConvertible {
    public var description: String {
        "TouchGuardResult(classification: \(classification.rawValue), "
            + "score: \(format(automationScore)), confidence: \(format(confidence)), "
            + "gestures: \(gestureCount))"
    }

    private func format(_ v: Double) -> String {
        String(Double(Int(v * 1000)) / 1000.0)
    }
}

/// One signal's reading, with its availability preserved.
public struct SignalReading: Sendable, Equatable {
    public let value: Double?
    public let availability: Availability
    public let weight: Double
}

/// Everything the engine computed, including the values it used to get there.
///
/// Debug-only by design: the sub-feature bag *is* behavioral detail, so it is never transmitted and
/// never persisted. Available regardless of build configuration, because the host may need it in a
/// staging build — but ``TouchGuard/debugSnapshot()`` returns it only when `debugLogging` is on.
public struct DebugSnapshot: Sendable {
    public let result: TouchGuardResult
    public let reason: ClassificationReason
    /// Score before the corroboration gate and before the replay override.
    public let rawScore: Double
    /// In the spec's fusion order, which is also the order the engine computed them in.
    public let signals: [(String, SignalReading)]
    public let gestureTypes: [(GestureType, Int)]
    /// Sub-feature values per signal, plus the `fusion` and `confidence` bags.
    public let details: [String: [(String, Double)]]
    public let strongSignalCount: Int
    public let decisiveReplay: Bool
    /// The §6.3 override: tap hold times too uniform for a hand.
    public let decisiveFixedHold: Bool
    public let configViolations: [DetectionConfig.Violation]
    public let samplesObserved: Int64
    public let analysisDurationMillis: Int64
    /// False when the keychain refused to store the installation id and it is memory-only for
    /// this process. Reported rather than hidden: it changes what a repeat visit looks like.
    public let identityPersisted: Bool
}
