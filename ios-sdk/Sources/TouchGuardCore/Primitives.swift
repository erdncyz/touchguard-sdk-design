import Foundation

/// A single weighted sub-feature contribution. Only AVAILABLE terms are ever constructed.
struct Term {
    let weight: Double
    let value: Double

    init(_ weight: Double, _ value: Double) {
        self.weight = weight
        self.value = value
    }
}

/// Deterministic primitives from detection-spec.md section 3.
///
/// Cross-platform parity (±0.001 against the Kotlin port) depends on these being bit-for-bit
/// predictable, so the rules are unusual on purpose:
///  - summation is always in ascending index order, never via `reduce` with an unspecified order
///    and never compensated;
///  - `log2` goes through `log(x) / ln(2)` rather than the platform `log2` intrinsic, whose last
///    bits differ between JVM and Darwin;
///  - `clamp01(nan)` is defined as 0, because `min`/`max` propagate NaN differently.
///  - rounding to milliseconds uses `floor(x + 0.5)`, matching Java's `Math.round` rather than
///    Swift's `.toNearestOrAwayFromZero`, which disagrees on negative halves.
enum Primitives {

    static let ln2: Double = 0.6931471805599453

    static func clamp01(_ x: Double) -> Double {
        if x.isNaN { return 0.0 }
        if x < 0.0 { return 0.0 }
        if x > 1.0 { return 1.0 }
        return x
    }

    static func mean(_ v: [Double]) -> Double {
        var total = 0.0
        for value in v { total += value }
        return total / Double(v.count)
    }

    /// Sample standard deviation (n−1 denominator). `nil` when n < 2.
    static func sd(_ v: [Double]) -> Double? {
        let n = v.count
        if n < 2 { return nil }
        let m = mean(v)
        var acc = 0.0
        for value in v {
            let d = value - m
            acc += d * d
        }
        return (acc / Double(n - 1)).squareRoot()
    }

    /// Coefficient of variation. `nil` when n < 2 or the mean is exactly zero.
    static func cv(_ v: [Double]) -> Double? {
        guard let s = sd(v) else { return nil }
        let m = mean(v)
        if m == 0.0 { return nil }
        return s / abs(m)
    }

    static func log2d(_ x: Double) -> Double { Foundation.log(x) / ln2 }

    /// Normalized Shannon entropy over binned counts.
    ///
    /// The denominator is `log2(min(n, bins))`, not `log2(bins)`: with 8 samples you cannot
    /// occupy more than 8 bins, so normalizing by the bin count would report artificially low
    /// entropy for small samples and manufacture automation risk out of nothing.
    static func normalizedEntropy(_ counts: [Int], _ n: Int, _ bins: Int) -> Double {
        let denomArg = Swift.min(n, bins)
        if denomArg <= 1 { return 0.0 }
        var h = 0.0
        for c in counts where c > 0 {
            let p = Double(c) / Double(n)
            h += -p * log2d(p)
        }
        return h / log2d(Double(denomArg))
    }

    static func median(_ v: [Double]) -> Double {
        let s = v.sorted()
        let n = s.count
        return n % 2 == 1 ? s[n / 2] : (s[n / 2 - 1] + s[n / 2]) / 2.0
    }

    /// Wrap to (−π, π] with round-half-away-from-zero, matching the spec exactly.
    static func wrapAngle(_ a: Double) -> Double {
        let k = a / (2.0 * Double.pi)
        let r = (abs(k) + 0.5).rounded(.down) * (k >= 0.0 ? 1.0 : -1.0)
        return a - 2.0 * Double.pi * r
    }

    /// Weighted mean over AVAILABLE terms only, with the remaining weights renormalized.
    ///
    /// This is the mechanism behind "absence never raises risk": an unavailable term is simply
    /// never added, so its weight disappears instead of being defaulted to some value.
    static func weightedMean(_ terms: [Term]) -> Double? {
        var wsum = 0.0
        var acc = 0.0
        for t in terms {
            wsum += t.weight
            acc += t.weight * t.value
        }
        if wsum <= 0.0 { return nil }
        return acc / wsum
    }

    static func relDiff(_ p: Double, _ q: Double) -> Double {
        abs(p - q) / Swift.max(1e-9, 0.5 * (p + q))
    }

    static func dist(_ ax: Double, _ ay: Double, _ bx: Double, _ by: Double) -> Double {
        let dx = bx - ax
        let dy = by - ay
        return (dx * dx + dy * dy).squareRoot()
    }

    static func atan2d(_ dy: Double, _ dx: Double) -> Double { Foundation.atan2(dy, dx) }

    static func expd(_ x: Double) -> Double { Foundation.exp(x) }

    /// Java's `Math.round` semantics: half rounds toward positive infinity.
    static func roundHalfUp(_ x: Double) -> Double { (x + 0.5).rounded(.down) }
}
