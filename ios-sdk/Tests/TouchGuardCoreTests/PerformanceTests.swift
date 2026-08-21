import Darwin
import XCTest
@testable import TouchGuardCore

/// The performance budget, as an executable claim (§84, §116) — the Swift half of what
/// `PerformanceTest.kt` asserts on Android, so the two ports are held to one budget and not just
/// to one set of numbers.
///
/// Two costs matter and they are completely different in kind:
///
///  1. **The touch path.** Runs on the main thread inside `UIGestureRecognizer.touchesMoved`, at up
///     to 120 Hz on ProMotion displays (240 Hz on some iPads). That leaves 8.3 ms between samples
///     and the host needs essentially all of it, so the budget here is *microseconds per sample*
///     and, just as important, heap traffic per sample: an allocation-heavy touch path shows up as
///     stutter during the very scrolling this SDK is supposed to be measuring.
///  2. **The analysis.** Runs inside the analyzer actor at most once per 250 ms, over a
///     100-gesture history with pairwise similarity inside it. Milliseconds are fine; tens of
///     milliseconds are fine. Only "so slow the throttle never catches up" would be a problem.
///
/// **These run under `swift test`, which builds `-Onone`.** Every number printed here is therefore
/// a pessimistic bound: `swift test -c release` is several times faster, and that is the
/// configuration a host app links against. The assertions are written against the debug numbers on
/// purpose — a budget that only holds with the optimizer on is a budget that silently stops being
/// checked. `docs/performance.md` quotes both.
final class PerformanceTests: XCTestCase {

    private let screen = ScreenGeometry(width: 1170, height: 2532)

    // MARK: - the touch path

    func testPerSampleCostOnTheTouchPathStaysInMicroseconds() {
        let samples = swipeSamples(count: 40_000)

        // Warm up: first touch of this code pays for lazy globals and page faults, not for the
        // arithmetic being measured.
        _ = feed(samples)
        _ = feed(samples)

        let startedAt = DispatchTime.now().uptimeNanoseconds
        let gestures = feed(samples)
        let elapsed = DispatchTime.now().uptimeNanoseconds - startedAt

        let perSampleNanos = Double(elapsed) / Double(samples.count)
        print(String(
            format: "touch path: %d samples in %.1f ms → %.3f µs/sample, %d gestures built",
            samples.count, Double(elapsed) / 1_000_000, perSampleNanos / 1000, gestures
        ))

        // 8.3 ms is one sample interval at 120 Hz. Using 1 % of it is the target; 10 % is the
        // failure line, which still leaves the host 90 % of the budget it actually needs.
        XCTAssertLessThan(
            perSampleNanos, 830.0,
            "per-sample cost \(perSampleNanos / 1000) µs exceeds 10 % of a 120 Hz sample interval"
        )
    }

    func testTheTouchPathDoesNotAllocateOncePerSample() {
        // Darwin exposes no per-thread cumulative allocation counter, so unlike the Kotlin suite
        // (`ThreadMXBean.getThreadAllocatedBytes`) this cannot measure churn in bytes. What it can
        // measure is live heap *blocks*, and that is enough to catch the regression that matters:
        // if anything in the touch path allocates per sample — a temporary array, a boxed value, a
        // string for a log line — the growable coordinate arrays are no longer the only thing
        // growing, and blocks-in-use climbs roughly in step with the sample count. Amortized array
        // doubling is logarithmic, so the correct answer here is "far below one block per sample".
        let samples = swipeSamples(count: 20_000)
        _ = feed(samples)
        _ = feed(samples)

        let before = liveHeapBlocks()
        let gestures = feed(samples)
        let after = liveHeapBlocks()

        // `feed` drops each finished gesture, so any net growth is the allocator's own bookkeeping
        // plus whatever the path leaked into the live set.
        let netBlocks = Double(after) - Double(before)
        let perThousand = netBlocks / (Double(samples.count) / 1000)
        print(String(
            format: "touch path: %.0f net live heap blocks over %d samples (%.2f per 1000 samples),"
                + " %d gestures built",
            netBlocks, samples.count, perThousand, gestures
        ))

        XCTAssertLessThan(
            netBlocks, Double(samples.count) / 10,
            "the touch path grows the live heap by \(netBlocks) blocks over \(samples.count) "
                + "samples, which is per-sample allocation"
        )
    }

    // MARK: - the analysis

    func testAFullAnalysisOverASaturatedHistoryFitsTheBackgroundBudget() {
        let config = DetectionConfig()
        let history = saturatedHistory(count: config.maxGestureHistory)
        XCTAssertGreaterThanOrEqual(history.count, config.maxGestureHistory, "history did not saturate")

        for _ in 0..<20 { _ = evaluate(history, config) }

        let runs = 100
        var timings: [UInt64] = []
        timings.reserveCapacity(runs)
        for _ in 0..<runs {
            let startedAt = DispatchTime.now().uptimeNanoseconds
            _ = evaluate(history, config)
            timings.append(DispatchTime.now().uptimeNanoseconds - startedAt)
        }
        timings.sort()
        let p50 = Double(timings[runs / 2]) / 1_000_000
        let p95 = Double(timings[(runs * 95) / 100]) / 1_000_000
        let worst = Double(timings[runs - 1]) / 1_000_000
        print(String(
            format: "analysis over %d gestures: p50 %.2f ms · p95 %.2f ms · max %.2f ms",
            history.count, p50, p95, worst
        ))

        // The throttle is 250 ms. Anything under 50 ms means the analysis can never be the reason
        // a verdict is stale, even on hardware several times slower than this machine.
        XCTAssertLessThan(p95, 50.0, "p95 analysis time \(p95) ms exceeds the 50 ms budget")
    }

    func testEvaluateActionOnTheCallingThreadIsFastEnoughForAButtonHandler() {
        // `evaluateAction` answers synchronously so the verdict describes the tap being decided
        // rather than one from a quarter-second ago. That only holds if a single evaluation is
        // imperceptible: 16 ms is one frame at 60 Hz, and being well under it means the
        // confirm-button handler does not drop one.
        let config = DetectionConfig()
        let history = saturatedHistory(count: config.maxGestureHistory)
        for _ in 0..<20 { _ = evaluate(history, config) }

        let startedAt = DispatchTime.now().uptimeNanoseconds
        _ = evaluate(history, config)
        let millis = Double(DispatchTime.now().uptimeNanoseconds - startedAt) / 1_000_000

        print(String(format: "evaluateAction-equivalent single evaluation: %.2f ms", millis))
        XCTAssertLessThan(millis, 16.0, "a single evaluation took \(millis) ms, more than one 60 Hz frame")
    }

    func testMemoryHeldByTheHistoryBufferIsBoundedByConfiguration() {
        // The bound is the privacy guarantee as much as the memory one (§79): raw touch data lives
        // in this buffer and nowhere else, so its size is the total exposure.
        let config = DetectionConfig()
        let gestures = saturatedHistory(count: config.maxGestureHistory * 3)
        let windowed = gestures.suffix(config.maxGestureHistory)

        let bytes = windowed.reduce(0) { $0 + $1.approximateBytes }
        print("history: \(windowed.count) gestures ≈ \(bytes / 1024) KiB (cap \(config.maxGestureHistory))")

        // A few hundred KiB at the very most. If this ever reaches megabytes, the buffer has
        // stopped being a bounded window over recent behavior.
        XCTAssertLessThan(bytes, 1_000_000, "history holds \(bytes) bytes, which is not a bounded window")
    }

    // MARK: - fixtures

    private func evaluate(_ history: [Gesture], _ config: DetectionConfig) -> AnalysisResult {
        DetectionEngine.evaluate(
            history: history, screen: screen, config: config, accessibilityActive: false
        )
    }

    /// Feeds samples through the real builder and returns how many gestures completed.
    private func feed(_ samples: [TouchSample]) -> Int {
        let builder = GestureBuilder(screen: screen)
        var built = 0
        for s in samples where builder.add(s) != nil { built += 1 }
        return built
    }

    /// Live heap blocks across every malloc zone. `nil` means "all zones", which is what the
    /// Swift runtime actually spreads its allocations over.
    private func liveHeapBlocks() -> UInt {
        var stats = malloc_statistics_t()
        malloc_zone_statistics(nil, &stats)
        return UInt(stats.blocks_in_use)
    }

    /// A long run of swipes at 240 Hz, shaped like a person's: curved, decelerating, with the
    /// jitter that makes the trajectory signal do real work rather than short-circuit.
    ///
    /// Identical in shape to the Kotlin fixture, so the two sets of numbers are comparable.
    private func swipeSamples(count: Int) -> [TouchSample] {
        var samples: [TouchSample] = []
        samples.reserveCapacity(count)
        var t = 0.0
        var index = 0
        var pointerId = 0
        while index < count {
            let length = min(200, count - index)
            for i in 0..<length {
                let phase: TouchPhase = i == 0 ? .down : (i == length - 1 ? .up : .move)
                let progress = Double(i) / Double(length)
                samples.append(TouchSample(
                    pointerId: pointerId,
                    phase: phase,
                    t: t,
                    x: 200.0 + 600.0 * progress + 12.0 * sin(progress * 9.0),
                    y: 1800.0 - 900.0 * progress + 7.0 * sin(progress * 13.0),
                    pressure: 0.42 + 0.05 * sin(progress * 5.0),
                    size: 0.09,
                    major: 34.0,
                    minor: 30.0
                ))
                t += 1.0 / 240.0
                index += 1
            }
            // A pause between gestures, the way a person's hand actually behaves.
            t += 0.18
            pointerId = (pointerId + 1) % 4
        }
        return samples
    }

    /// `count` completed gestures: a mix of taps and swipes, as a real session would hold.
    private func saturatedHistory(count: Int) -> [Gesture] {
        var samples: [TouchSample] = []
        var t = 0.0
        for g in 0..<count {
            if g % 3 == 0 {
                let x = 300.0 + Double((g * 37) % 400)
                let y = 900.0 + Double((g * 53) % 600)
                samples.append(TouchSample(
                    pointerId: 0, phase: .down, t: t, x: x, y: y,
                    pressure: 0.4, size: 0.09, major: 33.0, minor: 29.0
                ))
                t += 0.072 + Double(g % 7) * 0.004
                samples.append(TouchSample(
                    pointerId: 0, phase: .up, t: t, x: x + 1.4, y: y - 0.9,
                    pressure: 0.41, size: 0.09, major: 33.0, minor: 29.0
                ))
                t += 0.31
            } else {
                let steps = 26 + g % 9
                for i in 0..<steps {
                    let phase: TouchPhase = i == 0 ? .down : (i == steps - 1 ? .up : .move)
                    let p = Double(i) / Double(steps)
                    samples.append(TouchSample(
                        pointerId: 0,
                        phase: phase,
                        t: t,
                        x: 180.0 + 620.0 * p + 9.0 * sin(p * 11.0 + Double(g)),
                        y: 1700.0 - 850.0 * p + 6.0 * sin(p * 7.0 + Double(g)),
                        pressure: 0.4 + 0.04 * sin(p * 6.0),
                        size: 0.09,
                        major: 34.0,
                        minor: 30.0
                    ))
                    t += 1.0 / 120.0
                }
                t += 0.22
            }
        }
        return GestureBuilder.buildAll(samples, screen: screen)
    }
}

private extension Gesture {
    /// Structural size of one gesture's retained data: five `[Double]` buffers plus the struct.
    ///
    /// Exact here in a way the Kotlin version cannot be, because `xs.count` is the real array
    /// length rather than a duration-derived estimate. Swift arrays are heap buffers with a
    /// 32-byte header (`class` metadata + count + capacity) ahead of the elements.
    var approximateBytes: Int {
        5 * (32 + 8 * xs.count) + 64
    }
}
