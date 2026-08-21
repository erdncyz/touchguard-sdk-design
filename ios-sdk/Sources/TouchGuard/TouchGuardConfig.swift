import Foundation
import TouchGuardCore

/// What may leave the device.
///
/// ``strict`` is the production default and the only mode that needs no privacy review: raw touch
/// coordinates, force and gesture paths never leave memory in *any* mode, but strict also
/// withholds the derived per-signal numbers.
public enum PrivacyMode: String, Sendable, CaseIterable {
    /// Verdict, score, confidence, gesture count and the reviewed device fields. Nothing else.
    case strict = "STRICT"

    /// Adds per-signal risk values, gesture-type counts and context booleans. These are
    /// irreversible aggregates — you cannot reconstruct a gesture from "trajectory = 0.31" — but
    /// they are behavioral, so opting in is a deliberate act.
    case balanced = "BALANCED"

    /// Nothing is reported anywhere. Local-only operation.
    case off = "OFF"
}

/// Where in the app the interaction is happening. Reported as-is; it never changes the analysis.
///
/// Its purpose is on the backend: "automation on PAYMENT" is a different business event from
/// "automation on GAME", and the risk engine, not the SDK, decides what to do about either.
public enum TouchContext: String, Sendable, CaseIterable {
    case none = "NONE"
    case login = "LOGIN"
    case register = "REGISTER"
    case payment = "PAYMENT"
    case transfer = "TRANSFER"
    case promo = "PROMO"
    case game = "GAME"
    case checkout = "CHECKOUT"
    case custom = "CUSTOM"
}

/// SDK configuration. Every value has a documented default, so `TouchGuardConfig()` is a valid
/// production configuration.
///
/// Detection thresholds live in ``detection`` rather than here, because they are the thing most
/// likely to be recalibrated against real traffic and they are shared verbatim with the Android
/// port — the parity vectors are evaluated against exactly these defaults on both platforms.
public struct TouchGuardConfig: Sendable {
    /// Thresholds, weights and window sizes. See `shared/detection-spec.md` section 9.
    public var detection: DetectionConfig

    public var privacyMode: PrivacyMode

    /// Idle time after which the next touch starts a new session.
    public var sessionTimeoutMinutes: Int

    /// Off by default. Reporting sends data off-device, which is the host app's decision to make
    /// and disclose, not the SDK's to make quietly.
    public var enableRemoteReporting: Bool

    /// Minimum gap between two analyses. Touches arrive at up to 120 Hz; re-running the signals
    /// on every one of them would burn battery to produce numbers nobody read.
    public var analysisMinIntervalMillis: Int

    /// Console diagnostics. Never enable in a release build: it prints behavioral detail.
    public var debugLogging: Bool

    public init(
        detection: DetectionConfig = DetectionConfig(),
        privacyMode: PrivacyMode = .strict,
        sessionTimeoutMinutes: Int = 30,
        enableRemoteReporting: Bool = false,
        analysisMinIntervalMillis: Int = 250,
        debugLogging: Bool = false
    ) {
        self.detection = detection
        self.privacyMode = privacyMode
        self.sessionTimeoutMinutes = sessionTimeoutMinutes
        self.enableRemoteReporting = enableRemoteReporting
        self.analysisMinIntervalMillis = analysisMinIntervalMillis
        self.debugLogging = debugLogging
    }

    /// Version of this SDK artifact, reported alongside every result.
    public static let sdkVersion: String = "1.0.0"
}
