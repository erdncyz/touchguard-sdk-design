import XCTest
@testable import TouchGuardCore

/// Unit tests for the primitives that the parity contract rests on.
///
/// The parity vectors already cover these transitively, but only in aggregate: if `sd` used the
/// population denominator, every score would shift slightly and the vector diff would not say
/// why. These tests pin the individual definitions so a regression names itself.
///
/// They are the same assertions as `PrimitivesTest.kt`, deliberately — a primitive that behaves
/// differently here is exactly the class of bug the ±0.001 contract exists to catch, and catching
/// it at this level says *which* primitive drifted.
final class PrimitivesTests: XCTestCase {

    private let eps = 1e-12

    func testClamp01MapsNaNToZeroRatherThanPropagatingIt() {
        // min/max propagate NaN differently across platforms, so this case is defined explicitly.
        XCTAssertEqual(Primitives.clamp01(.nan), 0.0)
        XCTAssertEqual(Primitives.clamp01(-1.5), 0.0)
        XCTAssertEqual(Primitives.clamp01(2.0), 1.0)
        XCTAssertEqual(Primitives.clamp01(0.25), 0.25)
        XCTAssertEqual(Primitives.clamp01(-.infinity), 0.0)
        XCTAssertEqual(Primitives.clamp01(.infinity), 1.0)
    }

    func testSdUsesTheSampleDenominator() throws {
        // Population sd of [2,4,4,4,5,5,7,9] is 2.0; the sample sd is sqrt(32/7).
        let v = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
        XCTAssertEqual(try XCTUnwrap(Primitives.sd(v)), (32.0 / 7.0).squareRoot(), accuracy: eps)
        XCTAssertNil(Primitives.sd([1.0]), "a single sample has no dispersion")
        XCTAssertNil(Primitives.sd([]))
        XCTAssertEqual(Primitives.sd([3.0, 3.0, 3.0]), 0.0)
    }

    func testCvIsUndefinedRatherThanInfiniteWhenTheMeanIsZero() throws {
        XCTAssertNil(Primitives.cv([-1.0, 1.0]))
        XCTAssertNil(Primitives.cv([5.0]))
        XCTAssertEqual(Primitives.cv([4.0, 4.0]), 0.0)
        // Uses |mean|, so a negative mean cannot yield a negative coefficient.
        XCTAssertGreaterThan(try XCTUnwrap(Primitives.cv([-2.0, -6.0])), 0.0)
    }

    func testLog2GoesThroughLnAndALiteralLn2() {
        XCTAssertEqual(Primitives.log2d(2.0), 1.0, accuracy: eps)
        XCTAssertEqual(Primitives.log2d(32.0), 5.0, accuracy: eps)
        XCTAssertEqual(Primitives.log2d(1.0), 0.0)
    }

    func testEntropyNormalizesByMinOfSampleCountAndBinCount() {
        // 4 samples spread over 4 of 16 bins is maximal entropy *for 4 samples*. Normalizing by
        // log2(16) would report 0.5 and invent automation risk out of a small sample.
        var counts = [Int](repeating: 0, count: 16)
        for i in 0..<4 { counts[i] = 1 }
        XCTAssertEqual(Primitives.normalizedEntropy(counts, 4, 16), 1.0, accuracy: eps)

        // All 8 samples in one bin: zero entropy, the maximally suspicious reading.
        var single = [Int](repeating: 0, count: 16)
        single[3] = 8
        XCTAssertEqual(Primitives.normalizedEntropy(single, 8, 16), 0.0, accuracy: eps)

        // A single sample cannot exhibit dispersion at all; the denominator would be log2(1)=0.
        var one = [Int](repeating: 0, count: 16)
        one[0] = 1
        XCTAssertEqual(Primitives.normalizedEntropy(one, 1, 16), 0.0)

        // Uneven spread lands strictly between.
        var uneven = [Int](repeating: 0, count: 16)
        uneven[0] = 3
        uneven[1] = 1
        let h = Primitives.normalizedEntropy(uneven, 4, 16)
        XCTAssertTrue(h > 0.0 && h < 1.0, "expected 0 < h < 1, got \(h)")
    }

    func testMedianAveragesTheMiddlePairForEvenCounts() {
        XCTAssertEqual(Primitives.median([5.0, 1.0, 3.0]), 3.0)
        XCTAssertEqual(Primitives.median([4.0, 1.0, 3.0, 2.0]), 2.5)
        XCTAssertEqual(Primitives.median([7.0]), 7.0)
    }

    func testWrapAngleFoldsIntoThePrincipalRangeFromBothDirections() {
        XCTAssertEqual(Primitives.wrapAngle(2.0 * .pi), 0.0, accuracy: eps)
        XCTAssertEqual(Primitives.wrapAngle(-2.0 * .pi), 0.0, accuracy: eps)
        XCTAssertEqual(Primitives.wrapAngle(2.0 * .pi + 0.1), 0.1, accuracy: eps)
        XCTAssertEqual(Primitives.wrapAngle(-2.0 * .pi - 0.1), -0.1, accuracy: eps)
        // A near-reversal must read as a large turn in *some* direction, never as a small one.
        XCTAssertGreaterThan(abs(Primitives.wrapAngle(.pi - 0.01)), 3.0)
    }

    func testWeightedMeanRenormalizesOverTheTermsItIsGiven() throws {
        // Absence never raises risk: dropping the 1.0 term lowers the result rather than
        // defaulting it to anything.
        let both = try XCTUnwrap(Primitives.weightedMean([Term(0.3, 0.0), Term(0.7, 1.0)]))
        XCTAssertEqual(both, 0.7, accuracy: eps)
        let onlyLow = try XCTUnwrap(Primitives.weightedMean([Term(0.3, 0.0)]))
        XCTAssertEqual(onlyLow, 0.0, accuracy: eps)
        XCTAssertNil(Primitives.weightedMean([]), "no terms means no value, not zero")
    }

    func testRelDiffIsSymmetricAndBoundedAwayFromDivisionByZero() {
        XCTAssertEqual(Primitives.relDiff(2.0, 3.0), Primitives.relDiff(3.0, 2.0), accuracy: eps)
        XCTAssertEqual(Primitives.relDiff(4.0, 4.0), 0.0)
        XCTAssertTrue(Primitives.relDiff(0.0, 0.0).isFinite)
    }

    /// Java's `Math.round` rounds halves toward positive infinity; Swift's `.rounded()` rounds
    /// them away from zero. The interval quantization feature rounds to whole milliseconds, so
    /// the two must agree or every timing score drifts.
    func testRoundHalfUpMatchesJavaMathRound() {
        XCTAssertEqual(Primitives.roundHalfUp(0.5), 1.0)
        XCTAssertEqual(Primitives.roundHalfUp(1.5), 2.0)
        XCTAssertEqual(Primitives.roundHalfUp(2.5), 3.0)
        XCTAssertEqual(Primitives.roundHalfUp(-0.5), 0.0)
        XCTAssertEqual(Primitives.roundHalfUp(-1.5), -1.0)
        XCTAssertEqual(Primitives.roundHalfUp(119.9999), 120.0)
    }

    func testResample32PreservesEndpointsAndProducesEqualArcSpacingOnAStraightLine() {
        let xs = [0.0, 0.1, 0.4, 1.0]
        let ys = [0.0, 0.0, 0.0, 0.0]
        let p = Paths.resample32(xs, ys)
        XCTAssertEqual(p.xs.count, 32)
        XCTAssertEqual(p.xs[0], 0.0, accuracy: eps)
        XCTAssertEqual(p.xs[31], 1.0, accuracy: eps)
        for k in 0..<32 {
            XCTAssertEqual(p.xs[k], Double(k) / 31.0, accuracy: 1e-9, "point \(k)")
        }
    }

    func testResample32DegeneratesSafely() {
        let single = Paths.resample32([0.5], [0.25])
        XCTAssertTrue(single.xs.allSatisfy { $0 == 0.5 } && single.ys.allSatisfy { $0 == 0.25 })

        // A zero-length path (all samples identical) must not divide by total length.
        let still = Paths.resample32([Double](repeating: 0.3, count: 5), [Double](repeating: 0.7, count: 5))
        XCTAssertTrue(still.xs.allSatisfy { $0 == 0.3 } && still.ys.allSatisfy { $0 == 0.7 })

        let empty = Paths.resample32([], [])
        XCTAssertTrue(empty.xs.allSatisfy { $0 == 0.0 })
    }

    func testShapeNormalizationRemovesPositionAndScaleButKeepsForm() {
        // The same L-shape, translated and scaled 10x, must normalize to the same points.
        let ax = [0.0, 0.0, 0.0, 0.1, 0.2]
        let ay = [0.0, 0.1, 0.2, 0.2, 0.2]
        let bx = ax.map { $0 * 10.0 + 3.0 }
        let by = ay.map { $0 * 10.0 - 7.0 }

        let a = Paths.shapeNormalize(Paths.resample32(ax, ay))
        let b = Paths.shapeNormalize(Paths.resample32(bx, by))
        XCTAssertEqual(Paths.meanPointDistance(a, b), 0.0, accuracy: 1e-9)

        // A different form must not collapse onto it.
        let cx = [0.0, 0.05, 0.1, 0.15, 0.2]
        let cy = [0.0, 0.05, 0.1, 0.15, 0.2]
        let c = Paths.shapeNormalize(Paths.resample32(cx, cy))
        XCTAssertGreaterThan(Paths.meanPointDistance(a, c), 0.1)
    }

    func testMeanPerpendicularDeviationIsInvariantToSamplingDensity() throws {
        // The property that motivated choosing this measure over per-segment direction change:
        // the same physical bow must read the same whether the OS delivered 5 points or 40.
        func arc(_ n: Int) -> ([Double], [Double]) {
            let xs = (0..<n).map { Double($0) / Double(n - 1) }
            let ys = xs.map { 0.2 * $0 * (1.0 - $0) }
            return (xs, ys)
        }
        let (x5, y5) = arc(5)
        let (x40, y40) = arc(40)
        let coarse = try XCTUnwrap(Paths.meanPerpDeviation(x5, y5))
        let fine = try XCTUnwrap(Paths.meanPerpDeviation(x40, y40))
        XCTAssertEqual(fine, coarse, accuracy: 0.002, "bow measured at two densities")

        // A dead straight line bows not at all — the scripted-swipe reading.
        let straight = try XCTUnwrap(Paths.meanPerpDeviation(
            (0..<20).map { Double($0) / 19.0 },
            (0..<20).map { Double($0) / 19.0 }
        ))
        XCTAssertEqual(straight, 0.0, accuracy: 1e-12)

        // Undefined for a closed loop, where there is no chord to deviate from.
        XCTAssertNil(Paths.meanPerpDeviation([0.0, 1.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 1.0, 0.0]))
    }
}
