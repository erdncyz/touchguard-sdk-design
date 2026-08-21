import Foundation

/// The five signals of detection-spec.md section 5.
///
/// Every constant here is a documented starting value, and every one of them lives in this one
/// place so a recalibration is a visible diff. Each function returns a ``SignalValue`` whose
/// availability is honest: when the input was too thin to measure something, the answer is
/// UNKNOWN/UNAVAILABLE, never a risk number. Absence must never look like guilt.
enum SignalExtractor {

    // ---- 5.1 timing ------------------------------------------------------------------------

    static let intervalCvRef = 0.35
    static let durationCvRef = 0.25
    static let intervalEntropyRef = 0.60
    static let quantGridsMs = [5, 10, 16, 20, 25, 32, 50, 100]
    static let idleGapMaxS = 60.0
    static let timingMinGestures = 4
    static let timingMinIntervals = 3
    static let timingMinDurations = 3
    static let entropyBins = 16

    /// Sub-feature weights are ordered by **how hard the quantity is to forge**, not by how
    /// obvious it looks. Randomising sleep durations is one line of script, so `intervalCv` —
    /// the most intuitive timing tell — is the least trustworthy. Varying the finger-down
    /// duration of an injected tap requires control the automation frameworks in the threat
    /// model do not expose, so `durationCv` carries the most weight.
    static let wIntervalCv = 0.20
    static let wQuantization = 0.30
    static let wIntervalEntropy = 0.15
    static let wDurationCv = 0.35

    static func timing(_ gestures: [Gesture], _ detail: inout SignalDetails) -> SignalValue {
        if gestures.count < timingMinGestures { return .unknown }

        var intervals: [Double] = []
        if gestures.count > 1 {
            for j in 0..<(gestures.count - 1) {
                let gap = gestures[j + 1].tStart - gestures[j].tEnd
                // Idle gaps are not behavior: a user who put the phone down for five minutes has
                // not told us anything about how they touch the screen.
                if gap >= 0.0 && gap <= idleGapMaxS { intervals.append(gap) }
            }
        }
        var durations: [Double] = []
        for g in gestures where g.type == .tap || g.type == .doubleTap {
            durations.append(g.duration)
        }

        // Term order is fixed because it fixes the summation order, and therefore parity.
        var terms: [Term] = []

        if intervals.count >= timingMinIntervals {
            if let c = Primitives.cv(intervals) {
                let risk = Primitives.clamp01(1.0 - c / intervalCvRef)
                terms.append(Term(wIntervalCv, risk))
                detail.put("intervalCv", c)
                detail.put("intervalCvRisk", risk)
            }

            var ms: [Double] = []
            for i in intervals { ms.append(Primitives.roundHalfUp(i * 1000.0)) }

            // Catches the *jittered* script that intervalCv misses: sleep(choice(100,200,300))
            // has a healthy CV, but every interval still lands on a 100 ms grid.
            var bestQ = -1.0
            for grid in quantGridsMs {
                let g = Double(grid)
                var rs: [Double] = []
                for v in ms {
                    let m = v.truncatingRemainder(dividingBy: g)
                    rs.append(Swift.min(m, g - m) / g)
                }
                let q = 1.0 - 2.0 * Primitives.mean(rs)
                if q > bestQ { bestQ = q }
            }
            let quantRisk = Primitives.clamp01((bestQ - 0.5) / 0.5)
            terms.append(Term(wQuantization, quantRisk))
            detail.put("quantization", bestQ)
            detail.put("quantizationRisk", quantRisk)

            var counts = [Int](repeating: 0, count: entropyBins)
            for v in ms { counts[intervalEntropyBin(v)] += 1 }
            let hn = Primitives.normalizedEntropy(counts, ms.count, entropyBins)
            let entRisk = Primitives.clamp01(1.0 - hn / intervalEntropyRef)
            terms.append(Term(wIntervalEntropy, entRisk))
            detail.put("intervalEntropy", hn)
            detail.put("intervalEntropyRisk", entRisk)
        }

        if durations.count >= timingMinDurations {
            if let c = Primitives.cv(durations) {
                let risk = Primitives.clamp01(1.0 - c / durationCvRef)
                terms.append(Term(wDurationCv, risk))
                detail.put("durationCv", c)
                detail.put("durationCvRisk", risk)
            }
        }

        guard let value = Primitives.weightedMean(terms) else { return .unknown }
        return .available(value)
    }

    /// 16 log-spaced bins over [10 ms, 10 s]: `10 ms · 1000^(i/16)`.
    static func intervalEntropyBin(_ vMs: Double) -> Int {
        if vMs < 10.0 { return 0 }
        if vMs >= 10_000.0 { return entropyBins - 1 }
        let idx = Int((Foundation.log(vMs / 10.0) / Foundation.log(1000.0) * Double(entropyBins)).rounded(.down))
        if idx < 0 { return 0 }
        if idx > entropyBins - 1 { return entropyBins - 1 }
        return idx
    }

    // ---- 5.2 repetition --------------------------------------------------------------------

    static let shapeRef = 0.35
    static let positionRef = 0.05
    static let durationRelRef = 0.30
    static let velocityRelRef = 0.30
    static let dupSimilarity = 0.90
    static let dupFractionRef = 0.30
    static let repetitionMeanFloor = 0.55
    static let repetitionMeanSpan = 0.35
    static let repetitionWindow = 20
    static let repetitionMinPairs = 6

    static let wShape = 0.40
    static let wPosition = 0.25
    static let wDuration = 0.20
    static let wVelocity = 0.15

    static func repetition(
        _ gestures: [Gesture],
        _ spatialOk: Bool,
        _ detail: inout SignalDetails
    ) -> SignalValue {
        if !spatialOk { return .unavailable }

        let window = Array(gestures.suffix(repetitionWindow))

        // Grouped by type, and the groups are visited in ascending type-name order so the
        // similarity list is accumulated in a fixed sequence — again, parity.
        var byType: [GestureType: [Gesture]] = [:]
        for g in window { byType[g.type, default: []].append(g) }
        let types = byType.keys.sorted { $0.rawValue < $1.rawValue }

        var sims: [Double] = []
        var totalGestures = 0
        var duplicatedGestures = 0

        for type in types {
            let group = byType[type]!
            totalGestures += group.count
            let isPath = type.isPath
            var dupFlags = [Bool](repeating: false, count: group.count)
            let shapes: [Path32]? = isPath
                ? group.map { Paths.shapeNormalize(Paths.resample32($0.xs, $0.ys)) }
                : nil

            for i in 0..<group.count {
                var j = i + 1
                while j < group.count {
                    let a = group[i]
                    let b = group[j]
                    var terms: [Term] = []
                    let dPos: Double

                    if isPath, let shapes {
                        let dShape = Paths.meanPointDistance(shapes[i], shapes[j])
                        terms.append(Term(wShape, Primitives.clamp01(1.0 - dShape / shapeRef)))
                        let na = a.sampleCount
                        let nb = b.sampleCount
                        dPos = 0.5 * (
                            Primitives.dist(a.xs[0], a.ys[0], b.xs[0], b.ys[0])
                                + Primitives.dist(a.xs[na - 1], a.ys[na - 1], b.xs[nb - 1], b.ys[nb - 1])
                        )
                        let va = a.duration > 0.0 ? a.pathLength / a.duration : 0.0
                        let vb = b.duration > 0.0 ? b.pathLength / b.duration : 0.0
                        terms.append(Term(
                            wVelocity,
                            Primitives.clamp01(1.0 - Primitives.relDiff(va, vb) / velocityRelRef)
                        ))
                    } else {
                        dPos = (a.sampleCount > 0 && b.sampleCount > 0)
                            ? Primitives.dist(a.xs[0], a.ys[0], b.xs[0], b.ys[0])
                            : 1.0
                    }

                    terms.append(Term(wPosition, Primitives.clamp01(1.0 - dPos / positionRef)))
                    terms.append(Term(
                        wDuration,
                        Primitives.clamp01(1.0 - Primitives.relDiff(a.duration, b.duration) / durationRelRef)
                    ))

                    if let s = Primitives.weightedMean(terms) {
                        sims.append(s)
                        // Duplicate status is claimed for PATH pairs only. A tap pair offers
                        // just two comparable dimensions (position, duration), and across the
                        // hundreds of pairs a long session produces, genuine human taps
                        // coincidentally match on both often enough to flag a real user who
                        // pressed one button 32 times. A path pair must also agree on shape
                        // and velocity. Four agreeing dimensions is evidence; two is chance.
                        if isPath && s >= dupSimilarity {
                            dupFlags[i] = true
                            dupFlags[j] = true
                        }
                    }
                    j += 1
                }
            }
            for f in dupFlags where f { duplicatedGestures += 1 }
        }

        if sims.count < repetitionMinPairs { return .unknown }

        let m = Primitives.mean(sims)
        // Fraction of GESTURES with at least one near-duplicate partner — not of pairs. A replay
        // tool cycling a library of 5 recordings across 20 gestures yields only ~16% duplicate
        // *pairs*, and that figure keeps falling as the library grows, so a pair-fraction
        // threshold is defeated by simply recording more. The same session has 100% duplicated
        // *gestures*, which is invariant to library size.
        let dupGestureFraction = Double(duplicatedGestures) / Double(totalGestures)

        // max(), not a blend: a replay firing 5 identical gestures among 20 varied ones barely
        // moves the mean but saturates the duplicate fraction.
        let value = Swift.max(
            Primitives.clamp01((m - repetitionMeanFloor) / repetitionMeanSpan),
            Primitives.clamp01(dupGestureFraction / dupFractionRef)
        )
        detail.put("pairs", Double(sims.count))
        detail.put("meanSimilarity", m)
        detail.put("dupGestureFraction", dupGestureFraction)
        return .available(value)
    }

    // ---- 5.3 trajectory --------------------------------------------------------------------

    static let pathEfficiencyFloor = 0.97
    static let pathEfficiencySpan = 0.03
    static let velocityCvRef = 0.35
    static let pathDeviationRef = 0.025
    static let microTurnRad = 0.35
    static let microCountRef = 3.0
    static let jerkCvRef = 0.60
    static let trajMinSamples = 6
    static let trajMinGestures = 3
    static let jerkMinSamples = 8
    static let microMinSamples = 12

    static let wPathEfficiency = 0.30
    static let wVelocityCv = 0.30
    static let wPathDeviation = 0.20
    static let wMicroCorrection = 0.10
    static let wJerk = 0.10

    static func trajectory(
        _ gestures: [Gesture],
        _ spatialOk: Bool,
        _ detail: inout SignalDetails
    ) -> SignalValue {
        if !spatialOk { return .unavailable }

        let candidates = gestures.filter { $0.type.isPath }
        if candidates.count < trajMinGestures { return .unknown }

        let medSamples = Primitives.median(candidates.map { Double($0.sampleCount) })
        detail.put("medianSampleCount", medSamples)
        if medSamples < Double(trajMinSamples) {
            // Android coalesces MOVE events under load, and some devices deliver 2–3 points for
            // a real human swipe. Straightness and velocity variance computed on 3 points look
            // exactly like a scripted linear drag. When the sampling is too sparse to tell the
            // difference, the honest answer is "no signal" — not "looks robotic".
            return .unavailable
        }

        let participating = candidates.filter { $0.sampleCount >= trajMinSamples }
        if participating.count < trajMinGestures { return .unknown }

        var perGesture: [Double] = []
        for g in participating {
            var terms: [Term] = []
            let l = g.pathLength
            let s = g.straightDistance

            if l > 0.0 {
                terms.append(Term(
                    wPathEfficiency,
                    Primitives.clamp01((s / l - pathEfficiencyFloor) / pathEfficiencySpan)
                ))
            }

            var speeds: [Double] = []
            for i in 0..<(g.sampleCount - 1) {
                let dt = g.times[i + 1] - g.times[i]
                if dt > 0.0 {
                    speeds.append(Primitives.dist(g.xs[i], g.ys[i], g.xs[i + 1], g.ys[i + 1]) / dt)
                }
            }
            if speeds.count >= 3, let c = Primitives.cv(speeds) {
                terms.append(Term(wVelocityCv, Primitives.clamp01(1.0 - c / velocityCvRef)))
            }

            if g.sampleCount >= trajMinSamples && s > 0.0 {
                if let dev = Paths.meanPerpDeviation(g.xs, g.ys) {
                    terms.append(Term(
                        wPathDeviation,
                        Primitives.clamp01(1.0 - (dev / s) / pathDeviationRef)
                    ))
                }
            }

            // Requires >= 12 samples: "no direction reversals were observed" is only evidence of
            // machine-like motion if the sampling was dense enough to have observed one. Below
            // that the term is dropped rather than defaulting to risk 1.0.
            if g.sampleCount >= microMinSamples {
                var angles: [Double] = []
                for i in 0..<(g.sampleCount - 1) {
                    if Primitives.dist(g.xs[i], g.ys[i], g.xs[i + 1], g.ys[i + 1]) > 0.0 {
                        angles.append(Primitives.atan2d(g.ys[i + 1] - g.ys[i], g.xs[i + 1] - g.xs[i]))
                    }
                }
                if angles.count >= 2 {
                    var micro = 0
                    for i in 0..<(angles.count - 1) {
                        let d = abs(Primitives.wrapAngle(angles[i + 1] - angles[i]))
                        if d > microTurnRad { micro += 1 }
                    }
                    let risk = micro == 0
                        ? 1.0
                        : Primitives.clamp01(1.0 - Double(micro) / microCountRef)
                    terms.append(Term(wMicroCorrection, risk))
                }
            }

            if g.sampleCount >= jerkMinSamples && speeds.count >= 3 {
                var accels: [Double] = []
                for i in 0..<(speeds.count - 1) {
                    let dt = g.times[i + 2] - g.times[i + 1]
                    if dt > 0.0 { accels.append((speeds[i + 1] - speeds[i]) / dt) }
                }
                if accels.count >= 2, let c = Primitives.cv(accels) {
                    terms.append(Term(wJerk, Primitives.clamp01(1.0 - c / jerkCvRef)))
                }
            }

            if let v = Primitives.weightedMean(terms) { perGesture.append(v) }
        }

        if perGesture.count < trajMinGestures { return .unknown }
        detail.put("gestures", Double(perGesture.count))
        // Median, not mean, so one genuinely straight human flick among ten curved ones cannot
        // drag the signal up on its own.
        return .available(Primitives.median(perGesture))
    }

    // ---- 5.4 coordinate --------------------------------------------------------------------

    /// ≈1.7 px on a 1440×3120 screen: this detects bit-identical injected coordinates, not
    /// "the user pressed the same button". Human finger placement varies by far more.
    static let exactRepeatTolDu = 0.0005
    static let exactRepeatRef = 0.50
    static let spatialEntropyRef = 0.70
    static let coordMinGestures = 6
    static let gridX = 16
    static let gridY = 32

    static let wExactRepeat = 0.55
    static let wSpatialEntropy = 0.45

    static func coordinate(
        _ gestures: [Gesture],
        _ screen: ScreenGeometry,
        _ detail: inout SignalDetails
    ) -> SignalValue {
        if !screen.spatialOk { return .unavailable }

        var startsX: [Double] = []
        var startsY: [Double] = []
        for g in gestures where g.sampleCount > 0 {
            startsX.append(g.xs[0])
            startsY.append(g.ys[0])
        }
        let n = startsX.count
        if n < coordMinGestures { return .unknown }

        var repeats = 0
        for i in 0..<n {
            var j = 0
            while j < i {
                if Primitives.dist(startsX[i], startsY[i], startsX[j], startsY[j]) <= exactRepeatTolDu {
                    repeats += 1
                    break
                }
                j += 1
            }
        }
        let rate = Double(repeats) / Double(n)

        // Grid binning is the one place normalized (anisotropic) space is correct: the grid is
        // defined on the screen rectangle, not on distances.
        var counts = [Int](repeating: 0, count: gridX * gridY)
        for i in 0..<n {
            let nx = startsX[i] * screen.diagonal / Double(screen.width)
            let ny = startsY[i] * screen.diagonal / Double(screen.height)
            var bx = Int((nx * Double(gridX)).rounded(.down))
            var by = Int((ny * Double(gridY)).rounded(.down))
            if bx < 0 { bx = 0 } else if bx > gridX - 1 { bx = gridX - 1 }
            if by < 0 { by = 0 } else if by > gridY - 1 { by = gridY - 1 }
            counts[by * gridX + bx] += 1
        }
        let hn = Primitives.normalizedEntropy(counts, n, gridX * gridY)

        let value = Primitives.weightedMean([
            Term(wExactRepeat, Primitives.clamp01(rate / exactRepeatRef)),
            Term(wSpatialEntropy, Primitives.clamp01(1.0 - hn / spatialEntropyRef)),
        ])
        detail.put("exactRepeatRate", rate)
        detail.put("spatialEntropy", hn)
        guard let value else { return .unknown }
        return .available(value)
    }

    // ---- 5.5 environment (capability-gated) ------------------------------------------------

    static let pressureCvRef = 0.23
    static let flatFractionRef = 0.50
    static let envWindow = 20

    static let wPressureFlat = 0.50
    static let wPressureCv = 0.30
    static let wAreaFlat = 0.20

    /// Flat pressure and zero contact area indicate injected input — but only if the device can
    /// report otherwise. Many real devices report a constant pressure of exactly 1.0 and a size
    /// of 0 for every genuine touch, simply because they have no sensing. "Constant pressure"
    /// alone cannot distinguish *injected event* from *device without a pressure sensor*, and
    /// penalising the latter is forbidden.
    ///
    /// So the signal is gated on the device proving, in this session, that it can measure the
    /// thing. If it never proves it, the signal is UNAVAILABLE and its weight renormalizes away.
    static func environment(_ gestures: [Gesture], _ detail: inout SignalDetails) -> SignalValue {
        var pressureCapable = false
        var areaCapable = false
        for g in gestures {
            let ps = collectPresent(g.pressures)
            if ps.count >= 2, let s = Primitives.sd(ps), s > 0.0 { pressureCapable = true }
            for m in g.majors where !m.isNaN && m > 0.0 {
                areaCapable = true
                break
            }
        }
        detail.put("pressureCapable", pressureCapable)
        detail.put("areaCapable", areaCapable)

        if !pressureCapable && !areaCapable { return .unavailable }

        let window = Array(gestures.suffix(envWindow))
        var terms: [Term] = []

        if pressureCapable {
            var flat = 0
            var considered = 0
            var allPressures: [Double] = []
            for g in window {
                let ps = collectPresent(g.pressures)
                allPressures.append(contentsOf: ps)
                if ps.count >= 3 {
                    considered += 1
                    if let s = Primitives.sd(ps), s == 0.0 { flat += 1 }
                }
            }
            if considered > 0 {
                let frac = Double(flat) / Double(considered)
                terms.append(Term(wPressureFlat, Primitives.clamp01(frac / flatFractionRef)))
                detail.put("pressureFlatFraction", frac)
            }
            if let c = Primitives.cv(allPressures) {
                terms.append(Term(wPressureCv, Primitives.clamp01(1.0 - c / pressureCvRef)))
                detail.put("pressureCv", c)
            }
        }

        if areaCapable {
            var flat = 0
            var considered = 0
            for g in window {
                let ms = collectPresent(g.majors)
                if ms.count >= 3 {
                    considered += 1
                    if let s = Primitives.sd(ms), s == 0.0 { flat += 1 }
                }
            }
            if considered > 0 {
                let frac = Double(flat) / Double(considered)
                terms.append(Term(wAreaFlat, Primitives.clamp01(frac / flatFractionRef)))
                detail.put("areaFlatFraction", frac)
            }
        }

        guard let value = Primitives.weightedMean(terms) else { return .unavailable }
        return .available(value)
    }

    /// NaN means "the platform did not report this", which is not the same as zero.
    private static func collectPresent(_ values: [Double]) -> [Double] {
        var out: [Double] = []
        for v in values where !v.isNaN { out.append(v) }
        return out
    }
}
