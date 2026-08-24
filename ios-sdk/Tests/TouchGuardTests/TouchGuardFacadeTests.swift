import XCTest
import TouchGuardCore
@testable import TouchGuard

/// The facade, end to end, with the platform replaced.
///
/// Everything below the public API is real — the same gesture builder, the same engine, the same
/// session manager the shipped SDK uses. Only the three platform seams are swapped: a hand-driven
/// clock, an in-memory store, and a touch observer the test feeds directly. That is exactly the split
/// §K1 was designed for, and it is why these scenarios run in `swift test` with no simulator.
final class TouchGuardFacadeTests: XCTestCase {

    private var store: FakeStore!
    private var clock: FakeClock!
    private var accessibility: InertAccessibilityProbe!

    private let screen = Streams.screen

    override func setUp() {
        super.setUp()
        TouchGuard.shared.resetForTesting()
        store = FakeStore()
        clock = FakeClock()
        accessibility = InertAccessibilityProbe(active: false)
    }

    override func tearDown() {
        TouchGuard.shared.resetForTesting()
        super.tearDown()
    }

    private func boot(
        _ config: TouchGuardConfig = TouchGuardConfig(),
        accessibilityActive: Bool = false,
        screenSize: (width: Int, height: Int)? = (1170, 2532)
    ) {
        accessibility = InertAccessibilityProbe(active: accessibilityActive)
        TouchGuard.shared.initialize(config, environment: Environment(
            clock: clock,
            store: store,
            devices: StaticDeviceInfoProvider(
                info: DeviceInfo(manufacturer: "Apple", model: "iPhone14,3", osVersion: "17.4",
                                 screenWidth: screenSize?.width, screenHeight: screenSize?.height,
                                 screenDensity: 3.0, isEmulator: false),
                size: screenSize
            ),
            accessibility: accessibility,
            observer: InertTouchObserver()
        ))
    }

    private func feed(_ samples: [TouchSample]) {
        for sample in samples { TouchGuard.shared.injectForTesting(sample) }
    }

    func testTheVerdictIsUnknownBeforeAnythingHasBeenObserved() {
        boot()
        XCTAssertEqual(TouchGuard.shared.getClassification(), .unknown)

        let result = TouchGuard.shared.getResult()
        XCTAssertEqual(result.classification, .unknown)
        XCTAssertEqual(result.gestureCount, 0)
        XCTAssertFalse(result.installationId.isEmpty, "identity exists before any analysis does")
        XCTAssertFalse(result.sessionId.isEmpty)
    }

    func testCallsBeforeInitializeAreIgnoredRatherThanFatal() {

        TouchGuard.shared.start()
        TouchGuard.shared.setUserId("usr_1")
        TouchGuard.shared.resetSession()
        TouchGuard.shared.stop()

        XCTAssertNil(TouchGuard.shared.installationId())
        XCTAssertNil(TouchGuard.shared.sessionId())
        XCTAssertEqual(TouchGuard.shared.getClassification(), .unknown)
        XCTAssertEqual(TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM").classification, .unknown)
    }

    func testReinitializingAppliesTheNewConfigWithoutLosingIdentity() {
        boot()
        let installation = TouchGuard.shared.installationId()
        let session = TouchGuard.shared.sessionId()

        var tighter = TouchGuardConfig()
        tighter.detection = DetectionConfig(maxGestureHistory: 12)
        boot(tighter)

        XCTAssertEqual(TouchGuard.shared.installationId(), installation,
                       "reconfiguring is not a new install")
        XCTAssertEqual(TouchGuard.shared.sessionId(), session,
                       "reconfiguring is not a new session either")
    }

    func testStartingRotatesTheSessionAndStoppingClearsTheEvidence() {
        boot()
        let before = TouchGuard.shared.sessionId()

        TouchGuard.shared.start()
        let after = TouchGuard.shared.sessionId()
        XCTAssertNotEqual(after, before, "a fresh run is a fresh session")

        feed(Streams.botTaps(20))
        XCTAssertEqual(TouchGuard.shared.evaluateForTesting()?.gestureCount, 20)

        TouchGuard.shared.stop()
        XCTAssertEqual(TouchGuard.shared.getClassification(), .unknown)
        XCTAssertEqual(TouchGuard.shared.getResult().gestureCount, 0,
                       "stop() must leave no raw touch data behind")
    }

    func testLogoutDoesNotStopReporting() async {

        let transport = CollectingTransport()
        boot(TouchGuardConfig(privacyMode: .balanced, enableRemoteReporting: true))
        TouchGuard.shared.setTransport(transport)
        TouchGuard.shared.start()

        TouchGuard.shared.setUserId("usr_a")
        TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
        let identified = await transport.next { $0.action == "PAYMENT_CONFIRM" }
        XCTAssertEqual(identified.userId, "usr_a")

        TouchGuard.shared.clearUser()
        TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
        let anonymous = await transport.next { $0.action == "PAYMENT_CONFIRM" }
        XCTAssertNil(anonymous.userId, "a logged-out report carries no user, and is still sent")
        XCTAssertEqual(anonymous.installationId, identified.installationId,
                       "the same install keeps reporting — logout is not an uninstall")
        XCTAssertNotEqual(anonymous.sessionId, identified.sessionId,
                          "logout starts a new session, so behavior is not carried across users")
    }

    func testSigningInIsReportedWithoutWaitingForAnotherGesture() async {

        let transport = CollectingTransport()
        boot(TouchGuardConfig(privacyMode: .balanced, enableRemoteReporting: true))
        TouchGuard.shared.setTransport(transport)
        TouchGuard.shared.start()

        // The sequence a person actually produces: browse while logged out, sign in, and then read
        // the screen without touching it again. Nothing else will be reported, so if the login is
        // not, the server keeps attributing the device to nobody.
        feed(Streams.humanTaps(8))
        TouchGuard.shared.setUserId("usr_a")

        let login = await transport.next { $0.isIdentityChange }
        XCTAssertEqual(login.userId, "usr_a")
        XCTAssertEqual(login.gestureCount, 0,
                       "the rotation cleared the history — the identity is what this report carries")
    }

    func testAfterALoginTheLastThingTheServerHearsIsTheLogin() async {

        let transport = CollectingTransport()
        boot(TouchGuardConfig(privacyMode: .balanced, enableRemoteReporting: true))
        TouchGuard.shared.setTransport(transport)
        TouchGuard.shared.start()

        feed(Streams.humanTaps(8))
        TouchGuard.shared.setUserId("usr_a")
        await settle()

        // An anonymous report built just before the login must not land just after it: the backend
        // takes the newest report as the truth about who is on the device, so a late one would put
        // the install back to logged out and leave it there.
        let delivered = await transport.all()
        XCTAssertFalse(delivered.isEmpty, "reporting was enabled, so something should have been sent")
        XCTAssertEqual(delivered.last?.userId, "usr_a")
    }

    func testLoggingOutIsReportedAtOnceRatherThanWheneverTheNextGestureArrives() async {

        let transport = CollectingTransport()
        boot(TouchGuardConfig(privacyMode: .balanced, enableRemoteReporting: true))
        TouchGuard.shared.setTransport(transport)
        TouchGuard.shared.start()

        TouchGuard.shared.setUserId("usr_a")
        _ = await transport.next { $0.isIdentityChange }

        TouchGuard.shared.clearUser()
        let logout = await transport.next { $0.isIdentityChange }
        XCTAssertNil(logout.userId, "a logout is a report that names nobody, not the absence of one")
    }

    func testTheInstallationIdSurvivesLogoutAndSessionResetButTheSessionIdDoesNot() {
        boot()
        TouchGuard.shared.start()
        TouchGuard.shared.setUserId("usr_a")

        let installation = TouchGuard.shared.installationId()
        let firstSession = TouchGuard.shared.sessionId()
        XCTAssertEqual(TouchGuard.shared.userId, "usr_a")

        TouchGuard.shared.clearUser()
        XCTAssertNil(TouchGuard.shared.userId, "logout clears the user")
        XCTAssertEqual(TouchGuard.shared.installationId(), installation,
                       "logout is not an uninstall")
        let secondSession = TouchGuard.shared.sessionId()
        XCTAssertNotEqual(secondSession, firstSession, "logout starts a new session")

        TouchGuard.shared.resetSession()
        XCTAssertNotEqual(TouchGuard.shared.sessionId(), secondSession)
        XCTAssertEqual(TouchGuard.shared.installationId(), installation)
    }

    func testAUserChangeDiscardsThePreviousUsersEvidence() {

        boot()
        TouchGuard.shared.start()
        TouchGuard.shared.setUserId("usr_a")

        feed(Streams.botTaps(20))
        XCTAssertEqual(TouchGuard.shared.evaluateForTesting()?.gestureCount, 20)

        TouchGuard.shared.setUserId("usr_b")

        XCTAssertEqual(TouchGuard.shared.getResult().gestureCount, 0)
        XCTAssertEqual(TouchGuard.shared.getClassification(), .unknown)
        XCTAssertEqual(TouchGuard.shared.evaluateForTesting()?.totalGesturesObserved, 0,
                       "even the lifetime counter is per-session")
    }

    func testSettingTheSameUserTwiceIsNotAUserChange() {
        boot()
        TouchGuard.shared.start()
        TouchGuard.shared.setUserId("usr_a")
        let session = TouchGuard.shared.sessionId()

        feed(Streams.botTaps(20))
        TouchGuard.shared.setUserId("usr_a")

        XCTAssertEqual(TouchGuard.shared.sessionId(), session,
                       "an idempotent setUserId must not throw away the session")
        XCTAssertEqual(TouchGuard.shared.evaluateForTesting()?.gestureCount, 20)
    }

    func testAnAnonymousSessionIsFullyFunctional() {
        boot()
        TouchGuard.shared.start()
        feed(Streams.botTaps(20))

        let result = TouchGuard.shared.evaluateAction("PROMO_CLAIM")
        XCTAssertNil(result.userId, "no user id is a supported state, not an error")
        XCTAssertFalse(result.installationId.isEmpty)
        XCTAssertEqual(result.classification, .automation)
    }

    func testAnIdleGapLongerThanTheTimeoutStartsANewSessionOnTheNextTouch() {
        var config = TouchGuardConfig()
        config.sessionTimeoutMinutes = 1
        boot(config)
        TouchGuard.shared.start()

        feed(Streams.botTaps(20))
        let first = TouchGuard.shared.sessionId()
        XCTAssertEqual(TouchGuard.shared.evaluateForTesting()?.gestureCount, 20)

        clock.advance(90_000)
        feed(Streams.botTaps(2, startingAt: 200.0))

        XCTAssertNotEqual(TouchGuard.shared.sessionId(), first)
        XCTAssertLessThanOrEqual(
            TouchGuard.shared.evaluateForTesting()?.gestureCount ?? -1, 2,
            "the pre-gap gestures belong to the old session and must not be re-counted"
        )
    }

    func testAMetronomicTapperReachesAutomationThroughTheFullPipeline() {
        boot()
        TouchGuard.shared.start()
        feed(Streams.botTaps(24))

        let result = TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")

        XCTAssertEqual(result.classification, .automation)
        XCTAssertTrue(result.isAutomation)
        XCTAssertEqual(result.action, "PAYMENT_CONFIRM")
        XCTAssertEqual(result.gestureCount, 24)
        XCTAssertGreaterThanOrEqual(result.automationScore, 0.75)
    }

    func testAHumanTapperIsNeverCalledAutomation() {

        boot()
        TouchGuard.shared.start()
        feed(Streams.humanTaps(30))

        let result = TouchGuard.shared.evaluateAction("LOGIN")
        XCTAssertNotEqual(result.classification, .automation,
                          "false positive: score=\(result.automationScore), "
                              + "confidence=\(result.confidence)")
    }

    func testAssistiveInputIsNeverCalledAutomationEvenWhenItLooksSynthetic() {
        boot(accessibilityActive: true)
        TouchGuard.shared.start()
        feed(Streams.botTaps(30))

        let result = TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
        XCTAssertNotEqual(result.classification, .automation)
        XCTAssertTrue(result.accessibilityActive, "the reason must be visible in the result")
    }

    func testAnUnknownScreenSizeDoesNotProduceAnAccusation() {
        boot(screenSize: nil)
        TouchGuard.shared.start()
        feed(Streams.botTaps(24))

        let result = TouchGuard.shared.evaluateForTesting()
        XCTAssertNotNil(result)

        XCTAssertEqual(result?.gestureCount, 24)
        XCTAssertNotEqual(result?.classification, .automation)
    }

    func testTheContextIsReportedAndNeverChangesTheVerdict() {
        boot()
        TouchGuard.shared.start()
        feed(Streams.botTaps(24))

        TouchGuard.shared.setContext(.none)
        let neutral = TouchGuard.shared.evaluateAction("X")
        TouchGuard.shared.setContext(.payment)
        let payment = TouchGuard.shared.evaluateAction("X")

        XCTAssertEqual(neutral.context, TouchContext.none)
        XCTAssertEqual(payment.context, .payment)
        XCTAssertEqual(payment.automationScore, neutral.automationScore,
                       "context is metadata for the backend, not an input to detection")
        XCTAssertEqual(payment.classification, neutral.classification)
    }

    func testNothingIsSentUntilTheHostOptsInAndSuppliesATransport() async {
        var config = TouchGuardConfig()
        config.enableRemoteReporting = false
        boot(config)
        TouchGuard.shared.start()

        let transport = RecordingTransport()
        TouchGuard.shared.setTransport(transport)
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")

        await settle()
        XCTAssertTrue(transport.payloads.isEmpty, "reporting is opt-in; the default sends nothing")
    }

    func testStrictModeReportsTheVerdictWithoutTheBehavioralDetail() async {
        var config = TouchGuardConfig()
        config.enableRemoteReporting = true
        config.privacyMode = .strict
        boot(config)
        TouchGuard.shared.start()

        let transport = RecordingTransport()
        TouchGuard.shared.setTransport(transport)
        TouchGuard.shared.setUserId("usr_a")
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")

        await settle()

        guard let payload = transport.payloads.first(where: { $0.action == "PAYMENT_CONFIRM" }) else {
            return XCTFail("expected the decision point to be reported, got "
                           + "\(transport.payloads.map { $0.action ?? "-" })")
        }
        XCTAssertEqual(payload.classification, .automation)
        XCTAssertEqual(payload.userId, "usr_a")
        for sent in transport.payloads {
            XCTAssertNil(sent.signals, "STRICT withholds the per-signal aggregates")
            XCTAssertNil(sent.gestureTypeCounts)
            XCTAssertNil(sent.contextFlags)
        }
    }

    func testBalancedModeAddsTheAggregatesAndOffSendsNothing() async {
        var config = TouchGuardConfig()
        config.enableRemoteReporting = true
        config.privacyMode = .balanced
        boot(config)
        TouchGuard.shared.start()

        let transport = RecordingTransport()
        TouchGuard.shared.setTransport(transport)
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("A")

        await settle()
        XCTAssertEqual(transport.payloads.first(where: { $0.action == "A" })?.signals?.count, 5)
        let before = transport.payloads.count

        config.privacyMode = .off
        boot(config)
        TouchGuard.shared.evaluateAction("B")

        await settle()
        XCTAssertEqual(transport.payloads.count, before, "OFF must send nothing at all")
    }

    func testTheDebugSnapshotIsUnreachableUnlessDebugLoggingIsOn() {
        boot()
        TouchGuard.shared.start()
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("A")

        XCTAssertNil(TouchGuard.shared.debugSnapshot(),
                     "the sub-feature bag is behavioral detail and must not be reachable by default")

        var debug = TouchGuardConfig()
        debug.debugLogging = true
        boot(debug)
        TouchGuard.shared.evaluateAction("A")

        guard let snapshot = TouchGuard.shared.debugSnapshot() else {
            return XCTFail("expected a snapshot once debugLogging was enabled")
        }
        XCTAssertEqual(snapshot.result.classification, .automation)
        XCTAssertEqual(snapshot.signals.map(\.0),
                       ["timing", "repetition", "trajectory", "coordinate", "environment"],
                       "signals must stay in the spec's fusion order")
        XCTAssertGreaterThanOrEqual(snapshot.strongSignalCount, 2)
        XCTAssertGreaterThan(snapshot.samplesObserved, 0)
        XCTAssertNotNil(snapshot.details["timing"])
        XCTAssertTrue(snapshot.identityPersisted)
    }

    func testAnInvalidConfigurationIsRepairedAndTheRepairIsReported() {
        var config = TouchGuardConfig()
        config.debugLogging = true
        config.detection = DetectionConfig(minimumGestures: -1, minimumConfidence: 5.0)
        boot(config)
        TouchGuard.shared.start()
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("A")

        guard let snapshot = TouchGuard.shared.debugSnapshot() else {
            return XCTFail("expected a snapshot")
        }
        XCTAssertGreaterThanOrEqual(snapshot.configViolations.count, 2,
                                    "a bad config must be visible, not silently corrected")

        XCTAssertEqual(snapshot.result.classification, .automation)
    }

    func testTheClassificationStreamStartsWithTheCurrentVerdictAndConflatesRepeats() async {
        boot()
        TouchGuard.shared.start()

        var received: [TouchClassification] = []
        let stream = TouchGuard.shared.classificationUpdates
        let collector = Task {
            for await value in stream {
                received.append(value)
                if received.count == 2 { break }
            }
            return received
        }

        await settle()
        feed(Streams.botTaps(24))
        TouchGuard.shared.evaluateAction("A")
        TouchGuard.shared.evaluateAction("A")

        let values = await collector.value
        XCTAssertEqual(values.first, .unknown, "a late subscriber must not be left blank")
        XCTAssertEqual(values.last, .automation)
    }

    /// Yields long enough for the detached reporting task to run. `Task.yield()` alone is not enough
    /// on a multi-threaded executor.
    private func settle() async {
        try? await Task.sleep(nanoseconds: 50_000_000)
    }
}
