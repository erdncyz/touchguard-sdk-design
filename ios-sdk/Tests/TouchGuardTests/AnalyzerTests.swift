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
        // A person driving the app with Switch Control produces exactly this event shape. The verdict
        // must retreat to `.unknown` rather than accuse them.
        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))

        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: true
        )

        XCTAssertNotEqual(result.classification, .automation)
        XCTAssertTrue(result.accessibilityActive)
    }

    func testTooFewGesturesYieldsUnknownRatherThanAGuess() {
        let analyzer = Analyzer(history: history(fixedTaps(4)), clock: FakeClock(uptime: 0))
        let result = analyzer.evaluateNow(
            screen: screen, config: DetectionConfig(), accessibilityActive: false
        )
        XCTAssertEqual(result.classification, .unknown)
        XCTAssertEqual(result.reason, .insufficientData)
    }

    func testAnUnknownScreenSizeDoesNotRaiseRisk() {
        // Absence of a feature must never look like guilt: with no geometry the spatial signals
        // report UNAVAILABLE and their weight is renormalized away.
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
        XCTAssertEqual(fixed.minimumGestures, 10)
        XCTAssertEqual(fixed.humanThreshold, 0.30)
        XCTAssertEqual(fixed.automationThreshold, 0.75)
        XCTAssertEqual(fixed.minimumConfidence, 0.60)

        // And the repaired config still runs.
        let analyzer = Analyzer(history: history(fixedTaps(24)), clock: FakeClock(uptime: 0))
        let result = analyzer.evaluateNow(screen: screen, config: fixed, accessibilityActive: false)
        XCTAssertEqual(result.classification, .automation)
    }
}
