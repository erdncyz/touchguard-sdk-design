package com.touchguard.core

import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Deterministic primitives from detection-spec.md section 3.
 *
 * Cross-platform parity (±0.001 against the Swift port) depends on these being bit-for-bit
 * predictable, so the rules are unusual on purpose:
 *  - summation is always in ascending index order, never via a folding helper with an
 *    unspecified order and never compensated;
 *  - `log2` goes through `ln(x) / ln(2)` rather than a platform intrinsic, whose last bits
 *    differ between JVM and Darwin;
 *  - `clamp01(NaN)` is defined as 0, because `min`/`max` propagate NaN differently.
 */
internal object Primitives {

    const val LN2: Double = 0.6931471805599453

    fun clamp01(x: Double): Double {
        if (x.isNaN()) return 0.0
        if (x < 0.0) return 0.0
        if (x > 1.0) return 1.0
        return x
    }

    fun mean(v: DoubleArray): Double {
        var total = 0.0
        for (value in v) total += value
        return total / v.size
    }

    fun mean(v: List<Double>): Double {
        var total = 0.0
        for (value in v) total += value
        return total / v.size
    }

    /** Sample standard deviation (n−1 denominator). `null` when n < 2. */
    fun sd(v: List<Double>): Double? {
        val n = v.size
        if (n < 2) return null
        val m = mean(v)
        var acc = 0.0
        for (value in v) {
            val d = value - m
            acc += d * d
        }
        return sqrt(acc / (n - 1))
    }

    /** Coefficient of variation. `null` when n < 2 or the mean is exactly zero. */
    fun cv(v: List<Double>): Double? {
        val s = sd(v) ?: return null
        val m = mean(v)
        if (m == 0.0) return null
        return s / abs(m)
    }

    fun log2(x: Double): Double = ln(x) / LN2

    /**
     * Normalized Shannon entropy over binned counts.
     *
     * The denominator is `log2(min(n, bins))`, not `log2(bins)`: with 8 samples you cannot
     * occupy more than 8 bins, so normalizing by the bin count would report artificially low
     * entropy for small samples and manufacture automation risk out of nothing.
     */
    fun normalizedEntropy(counts: IntArray, n: Int, bins: Int): Double {
        val denomArg = min(n, bins)
        if (denomArg <= 1) return 0.0
        var h = 0.0
        for (c in counts) {
            if (c > 0) {
                val p = c.toDouble() / n
                h += -p * log2(p)
            }
        }
        return h / log2(denomArg.toDouble())
    }

    fun median(v: List<Double>): Double {
        val s = v.sorted()
        val n = s.size
        return if (n % 2 == 1) s[n / 2] else (s[n / 2 - 1] + s[n / 2]) / 2.0
    }

    /** Wrap to (−π, π] with round-half-away-from-zero, matching the spec exactly. */
    fun wrapAngle(a: Double): Double {
        val k = a / (2.0 * Math.PI)
        val r = floor(abs(k) + 0.5) * (if (k >= 0.0) 1.0 else -1.0)
        return a - 2.0 * Math.PI * r
    }

    /**
     * Weighted mean over AVAILABLE terms only, with the remaining weights renormalized.
     *
     * This is the mechanism behind "absence never raises risk": an unavailable term is simply
     * never added, so its weight disappears instead of being defaulted to some value.
     */
    fun weightedMean(terms: List<Term>): Double? {
        var wsum = 0.0
        var acc = 0.0
        for (t in terms) {
            wsum += t.weight
            acc += t.weight * t.value
        }
        if (wsum <= 0.0) return null
        return acc / wsum
    }

    fun relDiff(p: Double, q: Double): Double = abs(p - q) / max(1e-9, 0.5 * (p + q))

    fun dist(ax: Double, ay: Double, bx: Double, by: Double): Double {
        val dx = bx - ax
        val dy = by - ay
        return sqrt(dx * dx + dy * dy)
    }

    fun atan2d(dy: Double, dx: Double): Double = atan2(dy, dx)

    fun expd(x: Double): Double = exp(x)
}

/** A single weighted sub-feature contribution. Only AVAILABLE terms are ever constructed. */
internal data class Term(val weight: Double, val value: Double)
