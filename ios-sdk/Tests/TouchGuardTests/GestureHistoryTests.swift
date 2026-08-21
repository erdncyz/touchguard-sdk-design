import XCTest
import TouchGuardCore
@testable import TouchGuard

/// The raw-touch buffer.
///
/// Its guarantees are the privacy guarantees: bounded so memory cannot grow with session length,
/// in-memory so nothing survives the process, and safe to read from the analysis queue while the
/// main thread writes into it.
final class GestureHistoryTests: XCTestCase {

    private let screen = ScreenGeometry(width: 1440, height: 3120)

    private func taps(_ count: Int) -> [Gesture] {
        var samples: [TouchSample] = []
        var t = 0.0
        for i in 0..<count {
            samples.append(TouchSample(pointerId: 0, phase: .down, t: t, x: 500.0 + Double(i), y: 900.0))
            samples.append(TouchSample(pointerId: 0, phase: .up, t: t + 0.06, x: 500.0 + Double(i), y: 900.0))
            t += 0.4
        }
        return GestureBuilder.buildAll(samples, screen: screen)
    }

    func testTheBufferIsBoundedAndEvictsTheOldestFirst() {
        let history = GestureHistory(capacity: 10)
        let gestures = taps(25)
        for g in gestures { history.add(g) }

        XCTAssertEqual(history.count, 10, "capacity is a hard ceiling")
        XCTAssertEqual(history.totalObserved, 25, "lifetime count is not capped by capacity")

        let kept = history.snapshot()
        // Oldest-first order preserved, and the retained window is the most recent one.
        XCTAssertEqual(kept.first?.tStart, gestures[15].tStart)
        XCTAssertEqual(kept.last?.tStart, gestures[24].tStart)
    }

    func testACapacityChangeTakesEffectImmediately() {
        let history = GestureHistory(capacity: 50)
        for g in taps(20) { history.add(g) }
        XCTAssertEqual(history.count, 20)

        // Trimmed on assignment rather than on the next append: a config change that lowers the
        // bound should shrink the footprint now, not whenever the user next touches the screen.
        history.capacity = 5
        XCTAssertEqual(history.count, 5)
    }

    func testANonsensicalCapacityKeepsOneGestureRatherThanDividingByZero() {
        let history = GestureHistory(capacity: 0)
        for g in taps(3) { history.add(g) }
        XCTAssertEqual(history.count, 1)
    }

    func testClearingDropsTheGesturesAndTheCountersTogether() {
        let history = GestureHistory(capacity: 100)
        for g in taps(12) { history.add(g) }
        for _ in 0..<30 { history.noteSample() }

        history.clear()

        XCTAssertEqual(history.count, 0)
        XCTAssertEqual(history.totalObserved, 0, "a cleared session must not report prior evidence")
        XCTAssertEqual(history.totalSamples, 0)
        XCTAssertTrue(history.snapshot().isEmpty)
    }

    func testSnapshotIsACopySoTheAnalyzerCannotSeeATornBuffer() {
        let history = GestureHistory(capacity: 100)
        for g in taps(3) { history.add(g) }

        let snapshot = history.snapshot()
        for g in taps(4) { history.add(g) }

        XCTAssertEqual(snapshot.count, 3, "the snapshot must not change under the reader")
        XCTAssertEqual(history.count, 7)
    }

    func testConcurrentAppendsAndSnapshotsNeitherLoseGesturesNorCrash() {
        // Models the real threading: the main thread appends while the analysis queue reads.
        let history = GestureHistory(capacity: 100)
        let gestures = taps(200)
        let done = expectation(description: "both threads finished")
        done.expectedFulfillmentCount = 2

        DispatchQueue.global(qos: .userInitiated).async {
            for g in gestures { history.add(g) }
            done.fulfill()
        }
        DispatchQueue.global(qos: .utility).async {
            for _ in 0..<500 {
                // Reading every element proves the copy is not a live view of the buffer.
                for g in history.snapshot() { _ = g.sampleCount }
            }
            done.fulfill()
        }

        wait(for: [done], timeout: 10.0)
        XCTAssertEqual(history.totalObserved, 200)
        XCTAssertEqual(history.count, 100)
    }
}
