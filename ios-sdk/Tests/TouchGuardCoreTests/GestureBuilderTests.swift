import XCTest
@testable import TouchGuardCore

/// Gesture segmentation and typing — detection-spec.md section 2.2.
///
/// The engine's inputs are only as good as this: if a scroll were typed as a swipe, the
/// repetition signal would compare shapes that are not comparable. The parity vectors pin the
/// aggregate outcome; these tests pin each classification branch individually.
final class GestureBuilderTests: XCTestCase {

    private let screen = ScreenGeometry(width: 1440, height: 3120)

    /// Builds a sample in *pixels*, since that is what the platform layer will hand over.
    private func sample(
        _ phase: TouchPhase,
        _ t: Double,
        _ x: Double,
        _ y: Double,
        pointerId: Int = 0,
        scroll: Bool = false
    ) -> TouchSample {
        TouchSample(pointerId: pointerId, phase: phase, t: t, x: x, y: y, scroll: scroll)
    }

    /// du → px, so tests can be written in the units the thresholds are stated in.
    private func px(_ du: Double) -> Double { du * screen.diagonal }

    private func build(_ samples: [TouchSample]) -> [Gesture] {
        GestureBuilder.buildAll(samples, screen: screen)
    }

    func testABriefStationaryPressIsATap() {
        let g = build([
            sample(.down, 1.00, 500.0, 900.0),
            sample(.up, 1.08, 501.0, 902.0),
        ])
        XCTAssertEqual(g.count, 1)
        XCTAssertEqual(g[0].type, .tap)
        XCTAssertEqual(g[0].duration, 0.08, accuracy: 1e-9)
        XCTAssertEqual(g[0].sampleCount, 2)
    }

    func testHoldingPastTheLongPressThresholdChangesTheType() {
        let short = build([
            sample(.down, 0.0, 500.0, 900.0),
            sample(.up, 0.49, 500.0, 900.0),
        ])
        let long = build([
            sample(.down, 0.0, 500.0, 900.0),
            sample(.up, 0.51, 500.0, 900.0),
        ])
        XCTAssertEqual(short[0].type, .tap)
        XCTAssertEqual(long[0].type, .longPress)
    }

    func testASecondNearbyTapWithinTheGapIsADoubleTap() {
        let g = build([
            sample(.down, 1.00, 500.0, 900.0),
            sample(.up, 1.06, 500.0, 900.0),
            sample(.down, 1.20, 505.0, 905.0),
            sample(.up, 1.26, 505.0, 905.0),
        ])
        XCTAssertEqual(g.map(\.type), [.tap, .doubleTap])
    }

    func testASlowOrDistantSecondTapIsNotADoubleTap() {
        let slow = build([
            sample(.down, 1.00, 500.0, 900.0),
            sample(.up, 1.06, 500.0, 900.0),
            sample(.down, 1.50, 500.0, 900.0), // gap 0.44 > 0.30
            sample(.up, 1.56, 500.0, 900.0),
        ])
        XCTAssertEqual(slow.map(\.type), [.tap, .tap])

        let far = build([
            sample(.down, 1.00, 500.0, 900.0),
            sample(.up, 1.06, 500.0, 900.0),
            // 0.06 du away — inside the gap, outside the radius.
            sample(.down, 1.15, 500.0 + px(0.06), 900.0),
            sample(.up, 1.21, 500.0 + px(0.06), 900.0),
        ])
        XCTAssertEqual(far.map(\.type), [.tap, .tap])
    }

    func testDisplacementSeparatesTapFromSwipeAndDurationSeparatesSwipeFromDrag() {
        func move(_ duration: Double, _ distanceDu: Double) -> GestureType {
            let n = 8
            var samples: [TouchSample] = [sample(.down, 0.0, 300.0, 1000.0)]
            for i in 1..<n {
                let f = Double(i) / Double(n - 1)
                samples.append(sample(
                    i == n - 1 ? .up : .move,
                    duration * f,
                    300.0 + px(distanceDu) * f,
                    1000.0
                ))
            }
            return build(samples)[0].type
        }
        // Under the stationary radius: still a tap, however long the finger wobbled.
        XCTAssertEqual(move(0.10, 0.015), .tap)
        XCTAssertEqual(move(0.25, 0.30), .swipe)
        XCTAssertEqual(move(1.20, 0.30), .drag)
    }

    func testAScrollTagWinsOverGeometry() {
        // A fling reported by the platform as a scroll must not be typed as a swipe: the two are
        // not comparable inputs, and mixing them would corrupt shape similarity.
        let g = build([
            sample(.down, 0.0, 700.0, 2000.0, scroll: true),
            sample(.move, 0.10, 700.0, 1700.0, scroll: true),
            sample(.up, 0.20, 700.0, 1400.0),
        ])
        XCTAssertEqual(g[0].type, .scroll)
    }

    func testASecondPointerMakesTheWholeGestureMultiTouch() {
        let g = build([
            sample(.down, 0.0, 400.0, 1000.0, pointerId: 0),
            sample(.down, 0.05, 900.0, 1000.0, pointerId: 1),
            sample(.move, 0.10, 380.0, 1000.0, pointerId: 0),
            sample(.up, 0.20, 900.0, 1000.0, pointerId: 1),
            sample(.up, 0.25, 380.0, 1000.0, pointerId: 0),
        ])
        // One gesture, not two: the gesture closes only when the last pointer lifts.
        XCTAssertEqual(g.count, 1)
        XCTAssertEqual(g[0].type, .multiTouch)
        XCTAssertEqual(g[0].maxPointers, 2)
        XCTAssertEqual(g[0].duration, 0.25, accuracy: 1e-9)
    }

    func testOnlyThePrimaryPointerContributesToThePath() {
        let g = build([
            sample(.down, 0.0, 400.0, 1000.0, pointerId: 0),
            sample(.down, 0.02, 900.0, 1000.0, pointerId: 1),
            sample(.move, 0.04, 900.0, 1100.0, pointerId: 1),
            sample(.move, 0.06, 900.0, 1200.0, pointerId: 1),
            sample(.up, 0.08, 900.0, 1300.0, pointerId: 1),
            sample(.up, 0.10, 400.0, 1000.0, pointerId: 0),
        ])
        // DOWN + UP of pointer 0 only. Mixing pointers would fabricate a jump across the screen.
        XCTAssertEqual(g[0].sampleCount, 2)
    }

    func testCancellationIsRecordedRatherThanDropped() {
        let g = build([
            sample(.down, 0.0, 400.0, 1000.0),
            sample(.move, 0.05, 400.0, 1100.0),
            sample(.cancel, 0.10, 400.0, 1200.0),
        ])
        XCTAssertEqual(g.count, 1)
        XCTAssertTrue(g[0].cancelled, "a cancelled gesture must be flagged, not silently discarded")
    }

    func testWithoutAScreenSizeOnlyDurationBasedTypingSurvives() {
        let blind = ScreenGeometry(width: 0, height: 0)
        let samples = [
            sample(.down, 0.0, 400.0, 1000.0),
            sample(.move, 0.10, 900.0, 1000.0),
            sample(.up, 0.20, 1400.0, 1000.0),
        ]
        // A swipe is unmeasurable in pixels across devices, so it is UNKNOWN, not guessed.
        XCTAssertEqual(GestureBuilder.buildAll(samples, screen: blind)[0].type, .unknown)

        let held = [
            sample(.down, 0.0, 400.0, 1000.0),
            sample(.up, 0.80, 400.0, 1000.0),
        ]
        // Duration needs no screen, so a long press still resolves.
        XCTAssertEqual(GestureBuilder.buildAll(held, screen: blind)[0].type, .longPress)
    }

    func testAStraySampleWithNoOpenGestureIsIgnored() {
        let g = build([
            // MOVE/UP arriving after the SDK started mid-gesture: no DOWN was ever seen.
            sample(.move, 0.0, 400.0, 1000.0),
            sample(.up, 0.05, 400.0, 1050.0),
            sample(.down, 1.0, 500.0, 900.0),
            sample(.up, 1.06, 500.0, 900.0),
        ])
        XCTAssertEqual(g.count, 1)
        XCTAssertEqual(g[0].type, .tap)
    }

    func testIncrementalFeedingMatchesBatchSegmentation() {
        // The platform layer feeds one sample per callback; the parity tests feed batches. They
        // must be the same code path, so this pins that they are.
        var samples: [TouchSample] = []
        var t = 0.0
        for i in 0..<12 {
            samples.append(sample(.down, t, 400.0 + Double(i), 1000.0))
            samples.append(sample(.move, t + 0.04, 420.0 + Double(i), 1000.0))
            samples.append(sample(.up, t + 0.09, 440.0 + Double(i), 1000.0))
            t += 0.31
        }

        let batch = GestureBuilder.buildAll(samples, screen: screen)
        let builder = GestureBuilder(screen: screen)
        var incremental: [Gesture] = []
        for s in samples {
            if let g = builder.add(s) { incremental.append(g) }
        }

        XCTAssertEqual(batch.count, incremental.count)
        for i in batch.indices {
            XCTAssertEqual(batch[i].type, incremental[i].type)
            XCTAssertEqual(batch[i].tStart, incremental[i].tStart)
            XCTAssertEqual(batch[i].tEnd, incremental[i].tEnd)
            XCTAssertEqual(batch[i].sampleCount, incremental[i].sampleCount)
        }
    }

    func testAddReturnsAGestureOnlyOnTheClosingSample() {
        let builder = GestureBuilder(screen: screen)
        XCTAssertNil(builder.add(sample(.down, 0.0, 400.0, 1000.0)))
        XCTAssertNil(builder.add(sample(.move, 0.05, 400.0, 1000.0)))
        let closed = builder.add(sample(.up, 0.10, 400.0, 1000.0))
        XCTAssertEqual(closed?.type, .tap)
    }
}
