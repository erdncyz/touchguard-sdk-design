import Foundation
import TouchGuardCore

#if canImport(UIKit)
import UIKit
#endif

/// TouchGuard — the whole public surface.
///
/// ```swift
/// TouchGuard.shared.initialize()
/// TouchGuard.shared.setUserId("usr_f298ab029")
/// TouchGuard.shared.start()
/// let verdict = TouchGuard.shared.getClassification()   // .human | .automation | .unknown
/// ```
///
/// Three things to understand before relying on it:
///
/// **`.unknown` is an answer.** It means the evidence does not support a verdict — too few gestures,
/// damped assistive input, signals that disagree. It is returned freely and by design, and treating
/// it as "probably a bot" would defeat the entire false-positive posture.
///
/// **This is a signal, not an authority.** The client can be tampered with (see
/// docs/threat-model.md T12, T13). Combine it with server-side evidence for anything that matters;
/// do not gate a payment on it alone.
///
/// **No method here throws.** Every entry point degrades — to `.unknown`, to a no-op, to a stale
/// result. An SDK that crashes the host app has failed at something more important than detection.
///
/// A class with an `NSLock` rather than an `actor`, deliberately: the API must be callable
/// synchronously from a button handler, and an actor would force `await` on every call site — which
/// in a UIKit action handler means either a `Task` (so the answer arrives after the payment has been
/// submitted) or blocking, which actors do not offer.
public final class TouchGuard: @unchecked Sendable {

    /// The single instance. There is no public initializer: the touch observer attaches to the
    /// process's windows, so two instances would double-count every gesture.
    public static let shared = TouchGuard()

    private let lock = NSLock()

    // Configuration
    private var config = TouchGuardConfig()
    private var detectionConfig = DetectionConfig()
    private var configViolations: [DetectionConfig.Violation] = []

    // Collaborators, nil until `initialize()`
    private var clock: Clock = SystemClockSource()
    private var installations: InstallationStore?
    private var sessions: SessionManager?
    private var devices: DeviceInfoProviding?
    private var accessibility: AccessibilityProbing?
    private var history: GestureHistory?
    private var analyzer: Analyzer?
    private var collector: TouchCollector?
    private var notificationTokens: [NSObjectProtocol] = []

    private var transport: TelemetryTransport = NoOpTransport()
    private var userIdValue: String?
    private var contextValue: TouchContext = .none
    private var initialized = false
    private var running = false

    /// Serial, utility QoS: the analysis must not compete with the frames the host is rendering, and
    /// serial ordering means two overlapping gesture completions cannot interleave a stale verdict
    /// over a fresh one.
    private let analysisQueue = DispatchQueue(
        label: "com.touchguard.analysis",
        qos: .utility
    )

    private let updates = ClassificationStream()

    private init() {}

    // MARK: - Lifecycle

    /// Prepare the SDK. Idempotent — calling it twice with the same config does nothing the second
    /// time; calling it with a new config applies the new config without losing the installation id
    /// or the current session.
    ///
    /// Call it from the main thread during app launch. Nothing here does I/O beyond one keychain read.
    public func initialize(_ config: TouchGuardConfig = TouchGuardConfig()) {
        initialize(config, environment: .platform())
    }

    /// Injection point for the test suite and for hosts that want to supply their own device or
    /// accessibility sources. Not part of the supported surface; the signature may change.
    func initialize(_ incoming: TouchGuardConfig, environment: Environment) {
        lock.lock()
        applyConfigLocked(incoming)

        if initialized {
            Log.d("re-initialized with a new configuration")
            history?.capacity = detectionConfig.maxGestureHistory
            sessions?.timeoutMillis = Self.timeoutMillis(config)
            lock.unlock()
            return
        }

        clock = environment.clock
        installations = InstallationStore(store: environment.store)
        let buffer = GestureHistory(capacity: detectionConfig.maxGestureHistory)
        history = buffer
        devices = environment.devices
        accessibility = environment.accessibility
        analyzer = Analyzer(history: buffer, clock: environment.clock)

        let manager = SessionManager(
            clock: environment.clock,
            timeoutMillis: Self.timeoutMillis(config),
            onRotate: { [weak self] in self?.onSessionRotated() }
        )
        sessions = manager
        collector = TouchCollector(
            history: buffer,
            sessions: manager,
            devices: environment.devices,
            observer: environment.observer,
            onGesture: { [weak self] _ in self?.onGestureCompleted() }
        )
        initialized = true
        let store = installations
        lock.unlock()

        // Touching the installation id here rather than lazily means the one piece of persistence
        // happens during setup, not on the touch path. Outside the lock: the keychain can block.
        _ = store?.installationId()
        observeGeometryChanges()
        Log.d("initialized")
    }

    /// Begin observing touches. Starts a fresh session; safe to call more than once.
    public func start() {
        lock.lock()
        guard initialized else {
            lock.unlock()
            Log.w("start() before initialize(); ignored")
            return
        }
        guard !running else {
            lock.unlock()
            return
        }
        running = true
        let probe = accessibility
        let manager = sessions
        let touches = collector
        lock.unlock()

        probe?.start()
        // A new run is a new session: evidence from before the SDK was watching is not evidence
        // about now.
        manager?.rotate()
        MainThread.async { touches?.start() }
    }

    /// Stop observing. The installation id survives; the gesture history does not.
    public func stop() {
        lock.lock()
        guard running else {
            lock.unlock()
            return
        }
        running = false
        let probe = accessibility
        let touches = collector
        history?.clear()
        analyzer?.reset()
        lock.unlock()

        MainThread.async { touches?.stop() }
        probe?.stop()
        updates.publish(.unknown)
    }

    // MARK: - Identity

    /// Attach a host-owned identifier to subsequent results.
    ///
    /// Must be an opaque internal id (`usr_f298ab029`) — not an email address, a phone number or a
    /// name. The SDK cannot verify that, and it never derives an identity of its own, so the only
    /// personal data present here is data the caller chose to put in.
    ///
    /// Changing to a different user rotates the session and clears history: person A's behavior must
    /// never become evidence about person B.
    ///
    /// It also reports immediately, if reporting is enabled. A login is not something the server can
    /// infer from behavior, and the next ordinary report may be a long way off — the history was just
    /// cleared, so it waits on a gesture that a person who signs in and then reads a screen never
    /// makes. Without this the device stays attributed to whoever the last report named.
    public func setUserId(_ userId: String?) {
        let trimmed = userId?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = (trimmed?.isEmpty ?? true) ? nil : trimmed
        warnIfIdentifiable(normalized)

        lock.lock()
        guard userIdValue != normalized else {
            lock.unlock()
            return
        }
        userIdValue = normalized
        let manager = sessions
        lock.unlock()

        manager?.rotate()
        reportIdentityChange()
    }

    /// Log out. Clears the user, rotates the session, keeps the installation id.
    public func clearUser() {
        setUserId(nil)
    }

    /// New session id, empty history, same installation.
    public func resetSession() {
        lock.lock()
        let manager = sessions
        lock.unlock()
        manager?.rotate()
    }

    /// Where the user is in the app. Reported with results; never affects the analysis.
    public func setContext(_ context: TouchContext) {
        lock.lock(); contextValue = context; lock.unlock()
    }

    /// Inject the host's authenticated network path. Nothing is sent until one is set.
    public func setTransport(_ transport: TelemetryTransport) {
        lock.lock(); self.transport = transport; lock.unlock()
    }

    /// The host-provided user id currently in effect.
    public var userId: String? {
        lock.lock(); defer { lock.unlock() }
        return userIdValue
    }

    /// The stable per-install identifier, or nil before `initialize()`.
    public func installationId() -> String? {
        lock.lock()
        let store = installations
        lock.unlock()
        return store?.installationId()
    }

    /// The current session id, rotating first if the app has been idle past the timeout.
    public func sessionId() -> String? {
        lock.lock()
        let manager = sessions
        lock.unlock()
        return manager?.sessionId()
    }

    // MARK: - Results

    /// The most recent verdict. Cheap: returns the cached value, never computes.
    public func getClassification() -> TouchClassification {
        lock.lock()
        let engine = analyzer
        lock.unlock()
        return engine?.latest?.classification ?? .unknown
    }

    /// The most recent full result, or an `.unknown` placeholder if nothing has been analyzed.
    public func getResult() -> TouchGuardResult {
        lock.lock()
        let latest = analyzer?.latest
        lock.unlock()
        guard let latest else { return unknownResult(action: nil) }
        return toResult(latest, action: nil)
    }

    /// Evaluate right now and label the result with `action`.
    ///
    /// This is the call for the moment that matters — the tap on "Confirm payment" — so it runs the
    /// engine synchronously on the calling thread rather than returning the cached verdict from up to
    /// a quarter-second ago. The work is bounded (≤ `maxGestureHistory` gestures, pairwise comparison
    /// over a 20-gesture window) and measured in single-digit milliseconds. Use ``getResult()`` on
    /// the touch path; use this one at a decision point.
    ///
    /// The verdict is also reported, if reporting is enabled, so the backend sees the decision points
    /// and not just a stream of ambient scores.
    @discardableResult
    public func evaluateAction(_ action: String) -> TouchGuardResult {
        lock.lock()
        let engine = analyzer
        let detection = detectionConfig
        let probe = accessibility
        let deviceSource = devices
        lock.unlock()

        guard let engine else { return unknownResult(action: action) }

        let analysis = engine.evaluateNow(
            screen: Self.geometry(deviceSource),
            config: detection,
            accessibilityActive: probe?.isActive() ?? false
        )
        let result = toResult(analysis, action: action)
        updates.publish(result.classification)
        report(result, analysis)
        return result
    }

    /// Verdict changes, for a UI that wants to react.
    ///
    /// Each call returns an independent stream that starts with the current verdict, so a view that
    /// appears late is not left blank. Repeats are conflated: a stream of identical `.human` values
    /// would be noise.
    public var classificationUpdates: AsyncStream<TouchClassification> {
        updates.stream(initial: getClassification())
    }

    /// Everything the engine computed, including its sub-features.
    ///
    /// Returns nil unless `debugLogging` is enabled in the config, because this bag *is* the
    /// behavioral detail: it is never transmitted, never persisted, and should not be reachable in a
    /// release build by accident.
    public func debugSnapshot() -> DebugSnapshot? {
        lock.lock()
        let debug = config.debugLogging
        let engine = analyzer
        let buffer = history
        let violations = configViolations
        let store = installations
        lock.unlock()

        guard debug, let latest = engine?.latest else { return nil }

        var details: [String: [(String, Double)]] = [:]
        for (name, bag) in latest.details { details[name] = bag.numbers() }

        return DebugSnapshot(
            result: toResult(latest, action: nil),
            reason: latest.reason,
            rawScore: latest.rawScore,
            signals: readings(latest),
            gestureTypes: latest.gestureTypes,
            details: details,
            strongSignalCount: latest.strongSignalCount,
            decisiveReplay: latest.decisiveReplay,
            decisiveFixedHold: latest.decisiveFixedHold,
            configViolations: violations,
            samplesObserved: buffer?.totalSamples ?? 0,
            analysisDurationMillis: engine?.lastAnalysisDurationMillis ?? 0,
            identityPersisted: store?.isPersisted ?? false
        )
    }

    // MARK: - Internals

    private func applyConfigLocked(_ incoming: TouchGuardConfig) {
        let (validated, problems) = incoming.detection.validated()
        // Never throw on a bad config: fall back per field, and say exactly what was replaced.
        for problem in problems {
            Log.w("config: \(problem.field) \(problem.message)")
        }
        config = incoming
        detectionConfig = validated
        configViolations = problems
        Log.verbose = incoming.debugLogging
    }

    private static func timeoutMillis(_ c: TouchGuardConfig) -> Int64 {
        c.sessionTimeoutMinutes <= 0 ? 0 : Int64(c.sessionTimeoutMinutes) * 60_000
    }

    /// Called from ``SessionManager`` on every rotation, however it was triggered.
    private func onSessionRotated() {
        lock.lock()
        history?.clear()
        analyzer?.reset()
        let touches = collector
        lock.unlock()

        MainThread.async { touches?.onSessionRotated() }
        updates.publish(.unknown)
        Log.d("session rotated")
    }

    /// Main thread, once per completed gesture. Does no analysis itself.
    private func onGestureCompleted() {
        lock.lock()
        let engine = analyzer
        let interval = Int64(config.analysisMinIntervalMillis)
        let detection = detectionConfig
        let probe = accessibility
        let deviceSource = devices
        lock.unlock()

        guard let engine, engine.isDue(minIntervalMillis: interval) else { return }
        let screen = Self.geometry(deviceSource)
        let assistive = probe?.isActive() ?? false

        analysisQueue.async { [weak self] in
            guard let self else { return }
            let analysis = engine.evaluateNow(
                screen: screen,
                config: detection,
                accessibilityActive: assistive
            )
            self.updates.publish(analysis.classification)
            self.report(self.toResult(analysis, action: nil), analysis)
        }
    }

    /// Reports who is on the device now, rather than waiting for the next gesture to mention it.
    ///
    /// The rotation that precedes it has already emptied the history, so this is an honest `.unknown`
    /// with nothing behind it — the identity *is* the content. Run on the analysis queue like every
    /// other report, so a login handler on the main thread is not made to wait for the engine.
    private func reportIdentityChange() {
        lock.lock()
        let engine = analyzer
        let detection = detectionConfig
        let probe = accessibility
        let deviceSource = devices
        lock.unlock()

        guard let engine else { return }
        let screen = Self.geometry(deviceSource)
        let assistive = probe?.isActive() ?? false

        analysisQueue.async { [weak self] in
            guard let self else { return }
            let analysis = engine.evaluateNow(
                screen: screen,
                config: detection,
                accessibilityActive: assistive
            )
            self.report(self.toResult(analysis, action: nil), analysis, identityChange: true)
        }
    }

    private func report(
        _ result: TouchGuardResult,
        _ analysis: AnalysisResult,
        identityChange: Bool = false
    ) {
        lock.lock()
        let enabled = config.enableRemoteReporting
        let mode = config.privacyMode
        let currentTransport = transport
        let startedAt = sessions?.startedAtMillis
        lock.unlock()

        guard enabled, mode != .off, !(currentTransport is NoOpTransport) else { return }

        var typeCounts: [String: Int] = [:]
        for (type, count) in analysis.gestureTypes { typeCounts[type.rawValue] = count }

        let payload = buildPayload(
            result: result,
            reason: analysis.reason,
            mode: mode,
            signals: readings(analysis).reduce(into: [:]) { $0[$1.0] = $1.1 },
            gestureTypeCounts: typeCounts,
            contextFlags: contextFlags(analysis),
            sessionStartedAt: startedAt,
            isIdentityChange: identityChange
        )

        // A reporting failure is not a detection failure. Nothing is retried here; the host's

        Task.detached(priority: .utility) { [weak self] in
            // A payload names the identity that was in force when it was built, and that can change
            // while it waits its turn: a login landing between two gestures leaves an anonymous
            // report queued behind it. Delivering that one would tell the server the install went
            // anonymous *after* it signed in, and the device would sit in the console as logged out
            // until some later report happened to correct it. Drop it instead — a report describes
            // now, and this one no longer does.
            guard self?.stillDescribesTheCurrentUser(payload) ?? false else { return }
            _ = await currentTransport.send(payload)
        }
    }

    private func stillDescribesTheCurrentUser(_ payload: TelemetryPayload) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return payload.userId == userIdValue
    }

    /// Internal rather than private so `ContextFlagsWireContractTests` can compare the key set this
    /// produces against the one `telemetry.schema.json` permits. Those keys go on the wire into an
    /// `additionalProperties: false` object, so one unrecognised flag is a 400 for every report the
    /// app sends — worth a test that cannot be satisfied by reading the code.
    func contextFlags(_ analysis: AnalysisResult) -> [String: Bool] {
        lock.lock()
        let deviceSource = devices
        lock.unlock()

        var flags: [String: Bool] = [:]
        if let emulator = deviceSource?.deviceInfo().isEmulator { flags["isEmulator"] = emulator }
        flags["accessibilityActive"] = analysis.accessibilityActive
        if let environment = analysis.details["environment"] {
            for (key, value) in environment.booleans() { flags[key] = value }
        }
        return flags
    }

    /// Signal order is the spec's fusion order; kept as an array so it survives into the debug UI.
    private func readings(_ analysis: AnalysisResult) -> [(String, SignalReading)] {
        lock.lock()
        let weights = detectionConfig.signalWeights
        lock.unlock()

        return analysis.signals.inOrder().map { name, value in
            (name, SignalReading(
                value: value.value,
                availability: value.availability,
                weight: weights.of(name)
            ))
        }
    }

    private static func geometry(_ devices: DeviceInfoProviding?) -> ScreenGeometry {
        guard let size = devices?.screenSize() else { return ScreenGeometry(width: 0, height: 0) }
        return ScreenGeometry(width: size.width, height: size.height)
    }

    private func toResult(_ analysis: AnalysisResult, action: String?) -> TouchGuardResult {
        lock.lock()
        let user = userIdValue
        let ctx = contextValue
        let store = installations
        let manager = sessions
        let deviceSource = devices
        let now = clock.epochMillis()
        lock.unlock()

        return TouchGuardResult(
            classification: analysis.classification,
            automationScore: analysis.automationScore,
            confidence: analysis.confidence,
            gestureCount: analysis.gestureCount,
            totalGesturesObserved: analysis.totalGesturesObserved,
            userId: user,
            installationId: store?.installationId() ?? "",
            sessionId: manager?.sessionId() ?? "",
            context: ctx,
            action: action,
            accessibilityActive: analysis.accessibilityActive,
            timestampMillis: now,
            device: deviceSource?.deviceInfo() ?? DeviceInfo()
        )
    }

    private func unknownResult(action: String?) -> TouchGuardResult {
        lock.lock()
        let user = userIdValue
        let ctx = contextValue
        let store = installations
        let manager = sessions
        let deviceSource = devices
        let probe = accessibility
        let observed = history?.totalObserved ?? 0
        let now = clock.epochMillis()
        lock.unlock()

        return TouchGuardResult(
            classification: .unknown,
            automationScore: 0.0,
            confidence: 0.0,
            gestureCount: 0,
            totalGesturesObserved: Int(clamping: observed),
            userId: user,
            installationId: store?.installationId() ?? "",
            sessionId: manager?.sessionId() ?? "",
            context: ctx,
            action: action,
            accessibilityActive: probe?.isActive() ?? false,
            timestampMillis: now,
            device: deviceSource?.deviceInfo() ?? DeviceInfo()
        )
    }

    /// A heuristic nudge, not a validation.
    ///
    /// The SDK cannot know whether an id is personal data, but the two most common mistakes — using
    /// an email address or a phone number as the user id — are cheap to spot, and shipping either
    /// would put personal data into an analytics pipeline. Warn and continue; refusing the id
    /// outright would break the integration over a guess.
    private func warnIfIdentifiable(_ id: String?) {
        guard let id else { return }
        let looksLikeEmail = id.contains("@") && id.contains(".")
        let digits = id.filter(\.isNumber).count
        let phoneCharacters = Set("+ -()")
        let looksLikePhone = digits >= 10 && id.allSatisfy { $0.isNumber || phoneCharacters.contains($0) }
        if looksLikeEmail || looksLikePhone {
            Log.w(
                "setUserId received something that looks like an email address or a phone number. "
                    + "Pass an opaque internal id instead; see docs/privacy.md."
            )
        }
    }

    /// The screen diagonal defines u-space, and a rotation or a Stage Manager resize changes it.
    private func observeGeometryChanges() {
        #if canImport(UIKit) && os(iOS)
        let token = NotificationCenter.default.addObserver(
            forName: UIDevice.orientationDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.lock.lock()
                let touches = self.collector
                self.lock.unlock()
                touches?.onGeometryChanged()
            }
        }
        lock.lock(); notificationTokens.append(token); lock.unlock()
        #endif
    }

    // MARK: - Test seams

    /// Returns the SDK to its pre-initialize state. Test-only.
    func resetForTesting() {
        lock.lock()
        let touches = collector
        let probe = accessibility
        let tokens = notificationTokens
        installations = nil
        sessions = nil
        devices = nil
        accessibility = nil
        history = nil
        analyzer = nil
        collector = nil
        notificationTokens = []
        transport = NoOpTransport()
        userIdValue = nil
        contextValue = .none
        config = TouchGuardConfig()
        detectionConfig = DetectionConfig()
        configViolations = []
        clock = SystemClockSource()
        initialized = false
        running = false
        lock.unlock()

        MainThread.async { touches?.stop() }
        probe?.stop()
        for token in tokens { NotificationCenter.default.removeObserver(token) }
        updates.publish(.unknown)
    }

    /// Feeds a sample straight into the collector, bypassing the platform observer. Test-only.
    func injectForTesting(_ sample: TouchSample) {
        lock.lock()
        let touches = collector
        lock.unlock()
        touches?.observe(sample)
    }

    /// Runs the engine and returns the raw analysis. Test-only.
    @discardableResult
    func evaluateForTesting() -> AnalysisResult? {
        lock.lock()
        let engine = analyzer
        let detection = detectionConfig
        let probe = accessibility
        let deviceSource = devices
        lock.unlock()
        return engine?.evaluateNow(
            screen: Self.geometry(deviceSource),
            config: detection,
            accessibilityActive: probe?.isActive() ?? false
        )
    }
}

/// The platform collaborators, bundled so the facade takes one parameter instead of five.
struct Environment {
    let clock: Clock
    let store: KeyValueStore
    let devices: DeviceInfoProviding
    let accessibility: AccessibilityProbing
    let observer: TouchObserving

    /// The real thing on iOS; inert stand-ins on macOS, where the package builds only so the core
    /// can be tested without a simulator.
    static func platform() -> Environment {
        #if canImport(UIKit) && !os(watchOS)
        return Environment(
            clock: SystemClockSource(),
            store: KeychainStore(),
            devices: UIKitDeviceInfoProvider(),
            accessibility: UIKitAccessibilityProbe(),
            observer: UIKitTouchObserver()
        )
        #else
        Log.w("TouchGuard has no touch source on this platform; it will observe nothing")
        return Environment(
            clock: SystemClockSource(),
            store: KeychainStore(),
            devices: StaticDeviceInfoProvider(),
            accessibility: InertAccessibilityProbe(),
            observer: InertTouchObserver()
        )
        #endif
    }
}

/// Fan-out for ``TouchGuard/classificationUpdates``.
///
/// Hand-rolled rather than a `Combine` subject so the SDK adds no framework dependency and so the
/// public type is `AsyncStream`, which is available on every platform the package supports.
final class ClassificationStream: @unchecked Sendable {

    private let lock = NSLock()
    private var continuations: [UUID: AsyncStream<TouchClassification>.Continuation] = [:]
    private var last: TouchClassification = .unknown

    func publish(_ value: TouchClassification) {
        lock.lock()
        // Conflate repeats: a UI does not need to be told the verdict is still `.human`.
        guard value != last else {
            lock.unlock()
            return
        }
        last = value
        let targets = Array(continuations.values)
        lock.unlock()
        for continuation in targets { continuation.yield(value) }
    }

    func stream(initial: TouchClassification) -> AsyncStream<TouchClassification> {
        AsyncStream { continuation in
            let id = UUID()
            lock.lock()
            continuations[id] = continuation
            lock.unlock()
            continuation.yield(initial)
            continuation.onTermination = { [weak self] _ in
                guard let self else { return }
                self.lock.lock()
                self.continuations.removeValue(forKey: id)
                self.lock.unlock()
            }
        }
    }
}

// MARK: - Conveniences

public extension TouchClassification {
    /// Convenience for the common check.
    var isSuspicious: Bool { self == .automation }
}

public extension Availability {
    /// True when the reading was actually computed, rather than absent.
    var isPresent: Bool { self == .available }
}

public extension ClassificationReason {
    /// Human-readable reason, for a debug UI.
    var describe: String {
        switch self {
        case .insufficientData: return "not enough gestures yet"
        case .noSignals: return "no signal could be computed"
        case .lowConfidence: return "evidence too weak to commit"
        case .indeterminate: return "score between the thresholds"
        case .scoreHuman: return "behavior consistent with a person"
        case .scoreAutomation: return "corroborated automation pattern"
        }
    }
}
