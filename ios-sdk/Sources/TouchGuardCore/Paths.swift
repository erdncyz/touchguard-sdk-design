import Foundation

/// A fixed-length resampled path. Always exactly `Paths.n` points.
struct Path32 {
    let xs: [Double]
    let ys: [Double]
}

/// Path primitives from detection-spec.md sections 3.1, 3.2 and 5.3.
enum Paths {

    static let n: Int = 32

    /// Resample to exactly 32 points at equal arc length.
    ///
    /// Fixed-length resampling is what makes two gestures comparable at all: it removes the
    /// sampling rate from the comparison, so a swipe delivered as 40 points and the same swipe
    /// delivered as 9 coalesced points produce the same shape.
    static func resample32(_ xs: [Double], _ ys: [Double]) -> Path32 {
        let count = xs.count
        if count < 2 {
            let px = count == 1 ? xs[0] : 0.0
            let py = count == 1 ? ys[0] : 0.0
            return Path32(xs: [Double](repeating: px, count: n), ys: [Double](repeating: py, count: n))
        }

        var cum = [Double](repeating: 0.0, count: count)
        for i in 0..<(count - 1) {
            cum[i + 1] = cum[i] + Primitives.dist(xs[i], ys[i], xs[i + 1], ys[i + 1])
        }
        let total = cum[count - 1]
        if total == 0.0 {
            return Path32(
                xs: [Double](repeating: xs[0], count: n),
                ys: [Double](repeating: ys[0], count: n)
            )
        }

        var outX = [Double](repeating: 0.0, count: n)
        var outY = [Double](repeating: 0.0, count: n)
        for k in 0..<n {
            let target = total * Double(k) / Double(n - 1)
            var i = 0
            while i < count - 2 && cum[i + 1] < target { i += 1 }
            let seg = cum[i + 1] - cum[i]
            let f = seg == 0.0 ? 0.0 : (target - cum[i]) / seg
            outX[k] = xs[i] + f * (xs[i + 1] - xs[i])
            outY[k] = ys[i] + f * (ys[i + 1] - ys[i])
        }
        return Path32(xs: outX, ys: outY)
    }

    /// Centre on the centroid and scale by RMS extent, so shapes compare independently of where
    /// on screen the gesture happened and how large it was. Only the *form* survives.
    static func shapeNormalize(_ p: Path32) -> Path32 {
        let count = p.xs.count
        var sx = 0.0
        var sy = 0.0
        for i in 0..<count { sx += p.xs[i] }
        for i in 0..<count { sy += p.ys[i] }
        let cx = sx / Double(count)
        let cy = sy / Double(count)

        var acc = 0.0
        for i in 0..<count {
            let dx = p.xs[i] - cx
            let dy = p.ys[i] - cy
            acc += dx * dx + dy * dy
        }
        let rms = (acc / Double(count)).squareRoot()
        if rms == 0.0 {
            return Path32(
                xs: [Double](repeating: 0.0, count: count),
                ys: [Double](repeating: 0.0, count: count)
            )
        }

        var outX = [Double](repeating: 0.0, count: count)
        var outY = [Double](repeating: 0.0, count: count)
        for i in 0..<count {
            outX[i] = (p.xs[i] - cx) / rms
            outY[i] = (p.ys[i] - cy) / rms
        }
        return Path32(xs: outX, ys: outY)
    }

    static func meanPointDistance(_ a: Path32, _ b: Path32) -> Double {
        let count = a.xs.count
        var total = 0.0
        for i in 0..<count {
            total += Primitives.dist(a.xs[i], a.ys[i], b.xs[i], b.ys[i])
        }
        return total / Double(count)
    }

    /// Mean perpendicular distance from the first→last chord, over the 32-point resampling.
    ///
    /// This measures how much the path bows. It replaces the more obvious "mean direction change
    /// per segment", which is *sampling-rate dependent in a signal-inverting way*: per-segment
    /// direction change shrinks as sampling gets finer, so a human swipe delivered as 6 coalesced
    /// points looks as straight as a scripted line. Perpendicular deviation from the chord is
    /// invariant under resampling and linear interpolation, so it measures the same physical bow
    /// however densely the OS sampled it.
    ///
    /// `nil` when the chord has zero length (a closed loop), where the measure is undefined.
    static func meanPerpDeviation(_ xs: [Double], _ ys: [Double]) -> Double? {
        let p = resample32(xs, ys)
        let count = p.xs.count
        let ax = p.xs[0]
        let ay = p.ys[0]
        let bx = p.xs[count - 1]
        let by = p.ys[count - 1]
        let chord = Primitives.dist(ax, ay, bx, by)
        if chord == 0.0 { return nil }
        let dx = bx - ax
        let dy = by - ay
        var total = 0.0
        for i in 0..<count {
            total += abs(dx * (p.ys[i] - ay) - dy * (p.xs[i] - ax)) / chord
        }
        return total / Double(count)
    }
}
