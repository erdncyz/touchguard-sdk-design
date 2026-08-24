import XCTest
import TouchGuardCore
@testable import TouchGuard

/// The analysis layer between the collector and the engine: throttling, caching, and the promise that
/// an unusable input degrades to `.unknown` instead of producing a verdict.
final class AnalyzerTests: XCTestCase {

    private let screen = ScreenGeometry(width: 1440, height: 3120)

    /// A metronomic auto-clicker: identical interval, identical position, identical duration. Built
    /// through the real gesture builder, exactly as the collector would.
    private func fixedTaps(_ count: Int) -> [Gesture] {
        var samples: [TouchSample] = []
        var t = 1.0
        for _ in 0..<count {
            samples.append(TouchSample(pointerId: 0, phase: .down, t: t, x: 720.0, y: 1600.0,
                                       pressure: 1.0, major: 5.0))
            samples.append(TouchSample(pointerId: 0, phase: .up, t: t + 0.05, x: 720.0, y: 1600.0,
                                       pressure: 1.0, major: 5.0))
            t += 0.25
        }
        return GestureBuilder.buildAll(samples, screen: screen)
    }

    /// An Appium/XCUITest-style suite: every tap lands on a different control and the intervals are
    /// WebDriver round-trip latency, so `repetition` and `coordinate` honestly read innocent and
    /// `timing` is only half-saturated. The one tell is the hold time, identical to the microsecond.
    private func scriptedTaps(_ count: Int) -> [Gesture] {
        let latency = [3.10, 1.44, 4.87, 2.03, 5.21, 1.79, 3.66, 2.55, 4.12, 1.98, 3.41, 2.87]
        var samples: [TouchSample] = []
        var t = 1.0
        for i in 0..<count {
            let x = 160.0 + Double((i * 173) % 1120)
            let y = 420.0 + Double((i * 397) % 2280)
            samples.append(TouchSample(pointerId: 0, phase: .down, t: t, x: x, y: y))
            samples.append(TouchSample(pointerId: 0, phase: .up, t: t + 0.1, x: x, y: y))
            t += 0.1 + latency[i % latency.count]
        }
        return GestureBuilder.buildAll(samples, screen: screen)
    }

    private func history(_ gestures: [Gesture]) -> GestureHistory {
        let buffer = GestureHistory(capacity: 100)
        for g in gestures { buffer.add(g) }
        return buffer
    }

    func testTheThrottleAdmitsTheFirstRunAndThenHoldsOff() {
        let clock = FakeClock(uptime: 0)
        let analyzer = Analyzer(history: GestureHistory(capacity: 100), clock: clock)

        XCTAssertTrue(analyzer.isDue(minIntervalMillis: 250), "the first analysis must not be throttled")
        analyzer.evaluateNow(screen: screen, config: DetectionConfig(), accessibilityActive: false)

        clock.uptime += 100
        XCTAssertFalse(analyzer.isDue(minIntervalMillis: 250),
                       "100 ms after a run, another run is not yet worthwhile")

        clock.uptime += 200
        XCTAssertTrue(analyzer.isDue(minIntervalMillis: 250), "past the interval, a fresh run is due")
    }

    func testAFixedIntervalFixedPositionTapperIsClassifiedAsAutomation() {
        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))

        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )

        XCTAssertEqual(result.classification, .automation)
        XCTAssertGreaterThanOrEqual(
            result.strongSignalCount, 2,
            "expected corroborating signals, got \(result.strongSignalCount)"
        )
        XCTAssertEqual(result.gestureCount, 24)
    }

    func testTheSameInputWithAccessibilityActiveIsNotCalledAutomation() {

        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))

        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: true
        )

        XCTAssertNotEqual(result.classification, .automation)
        XCTAssertTrue(result.accessibilityActive)
    }

    /// The §6.3 override, and the reason it exists: the weighted mean gets this case wrong.
    func testMachineUniformTapHoldIsDecisiveOnItsOwn() {
        let analyzer = Analyzer(history: history(scriptedTaps(12)), clock: FakeClock(uptime: 0))

        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )

        XCTAssertEqual(result.classification, .automation)
        XCTAssertTrue(result.decisiveFixedHold)
        XCTAssertLessThan(
            result.strongSignalCount, 2,
            "the point of the override is that no signal is even strong here — if this starts "
                + "passing the corroboration gate, the scenario has drifted and stopped testing §6.3"
        )
        XCTAssertLessThan(
            result.rawScore, DetectionConfig().humanThreshold,
            "and the graded score must still read human, or the override is not what caught it"
        )
    }

    /// The load-bearing exclusion. An assistive service holds every tap for an identical time too —
    /// `fp-accessibility-user` measures `durationCv = 0.0000` — so the override's premise ("no hand
    /// does this") is measurably false there. Damping confidence alone is not enough: the *score*
    /// must not read 0.90, because host apps read `automationScore` directly.
    func testTheFixedHoldOverrideDoesNotFireWithAccessibilityActive() {
        let analyzer = Analyzer(history: history(scriptedTaps(24)), clock: FakeClock(uptime: 0))

        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: true
        )

        XCTAssertFalse(result.decisiveFixedHold)
        XCTAssertNotEqual(result.classification, .automation)
        XCTAssertLessThan(
            result.automationScore, DetectionConfig().decisiveScoreFloor,
            "an assistive user must not be handed a 0.90 score, whatever the classification says"
        )
    }

    /// Eight is not decoration: at four taps a human can reach `durationCv = 0.035`, only 1.75×
    /// above the 0.02 threshold. The count is where the human floor clears it by ~6×.
    func testTheFixedHoldOverrideNeedsEnoughTapsToRuleOutCoincidence() {
        let config = DetectionConfig()
        let analyzer = Analyzer(
            history: history(scriptedTaps(config.decisiveMinTapDurations - 1)),
            clock: FakeClock(uptime: 0)
        )

        let result = analyzer.evaluateNow(
            screen: screen, config: config, accessibilityActive: false
        )

        XCTAssertFalse(result.decisiveFixedHold)
        XCTAssertNotEqual(result.classification, .automation)
    }

    func testTooFewGesturesYieldsUnknownRatherThanAGuess() {
        let analyzer = Analyzer(history: history(fixedTaps(2)), clock: FakeClock(uptime: 0))
        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )
        XCTAssertEqual(result.classification, .unknown)
        XCTAssertEqual(result.reason, .insufficientData)
    }

    func testAnUnknownScreenSizeDoesNotRaiseRisk() {

        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))

        let withScreen = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )
        let without = analyzer.evaluateNow(
            screen: ScreenGeometry(width: 0, height: 0),
            config: DetectionConfig(),
            accessibilityActive: false
        )

        XCTAssertLessThanOrEqual(
            without.automationScore, withScreen.automationScore + 1e-9,
            "losing the screen must not increase the score "
                + "(\(withScreen.automationScore) -> \(without.automationScore))"
        )
    }

    func testTheLatestResultIsCachedAndResetClearsIt() {
        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))

        XCTAssertNil(analyzer.latest, "nothing analyzed yet")
        analyzer.evaluateNow(screen: screen, config: DetectionConfig(), accessibilityActive: false)
        XCTAssertNotNil(analyzer.latest)

        analyzer.reset()
        XCTAssertNil(analyzer.latest, "a session rotation must leave no cached verdict")
        XCTAssertTrue(analyzer.isDue(minIntervalMillis: 250),
                      "and the throttle must not block the next session's first run")
    }

    func testAnEmptyHistoryAnalyzesToUnknownWithoutCrashing() {
        let analyzer = Analyzer(history: GestureHistory(capacity: 100), clock: FakeClock(uptime: 0))
        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )
        XCTAssertEqual(result.classification, .unknown)
        XCTAssertEqual(result.gestureCount, 0)
    }

    func testAnInvalidConfigurationDegradesToDefaultsInsteadOfThrowing() {
        let broken = DetectionConfig(
            minimumGestures: -5,
            humanThreshold: 0.9,
            automationThreshold: 0.1,
            minimumConfidence: 42.0
        )
        let (fixed, problems) = broken.validated()

        XCTAssertGreaterThanOrEqual(problems.count, 3, "the violations must be reported, not swallowed")
        XCTAssertEqual(fixed.minimumGestures, 3)
        XCTAssertEqual(fixed.humanThreshold, 0.30)
        XCTAssertEqual(fixed.automationThreshold, 0.75)
        XCTAssertEqual(fixed.minimumConfidence, 0.50)

        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))
        let result = analyzer.evaluateNow(screen: screen, config: fixed, accessibilityActive: false)
        XCTAssertEqual(result.classification, .automation)
    }
}
