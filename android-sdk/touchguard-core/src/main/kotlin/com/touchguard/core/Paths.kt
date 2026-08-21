package com.touchguard.core

import kotlin.math.abs
import kotlin.math.sqrt

/** A fixed-length resampled path. Always exactly [Paths.N] points. */
internal class Path32(val xs: DoubleArray, val ys: DoubleArray)

/** Path primitives from detection-spec.md sections 3.1, 3.2 and 5.3. */
internal object Paths {

    const val N: Int = 32

    /**
     * Resample to exactly 32 points at equal arc length.
     *
     * Fixed-length resampling is what makes two gestures comparable at all: it removes the
     * sampling rate from the comparison, so a swipe delivered as 40 points and the same swipe
     * delivered as 9 coalesced points produce the same shape.
     */
    fun resample32(xs: DoubleArray, ys: DoubleArray): Path32 {
        val n = xs.size
        val outX = DoubleArray(N)
        val outY = DoubleArray(N)
        if (n < 2) {
            val px = if (n == 1) xs[0] else 0.0
            val py = if (n == 1) ys[0] else 0.0
            outX.fill(px)
            outY.fill(py)
            return Path32(outX, outY)
        }

        val cum = DoubleArray(n)
        for (i in 0 until n - 1) {
            cum[i + 1] = cum[i] + Primitives.dist(xs[i], ys[i], xs[i + 1], ys[i + 1])
        }
        val total = cum[n - 1]
        if (total == 0.0) {
            outX.fill(xs[0])
            outY.fill(ys[0])
            return Path32(outX, outY)
        }

        for (k in 0 until N) {
            val target = total * k / (N - 1)
            var i = 0
            while (i < n - 2 && cum[i + 1] < target) i++
            val seg = cum[i + 1] - cum[i]
            val f = if (seg == 0.0) 0.0 else (target - cum[i]) / seg
            outX[k] = xs[i] + f * (xs[i + 1] - xs[i])
            outY[k] = ys[i] + f * (ys[i + 1] - ys[i])
        }
        return Path32(outX, outY)
    }

    /**
     * Centre on the centroid and scale by RMS extent, so shapes compare independently of where
     * on screen the gesture happened and how large it was. Only the *form* survives.
     */
    fun shapeNormalize(p: Path32): Path32 {
        val n = p.xs.size
        var sx = 0.0
        var sy = 0.0
        for (i in 0 until n) { sx += p.xs[i] }
        for (i in 0 until n) { sy += p.ys[i] }
        val cx = sx / n
        val cy = sy / n

        var acc = 0.0
        for (i in 0 until n) {
            val dx = p.xs[i] - cx
            val dy = p.ys[i] - cy
            acc += dx * dx + dy * dy
        }
        val rms = sqrt(acc / n)
        if (rms == 0.0) return Path32(DoubleArray(n), DoubleArray(n))

        val outX = DoubleArray(n)
        val outY = DoubleArray(n)
        for (i in 0 until n) {
            outX[i] = (p.xs[i] - cx) / rms
            outY[i] = (p.ys[i] - cy) / rms
        }
        return Path32(outX, outY)
    }

    fun meanPointDistance(a: Path32, b: Path32): Double {
        val n = a.xs.size
        var total = 0.0
        for (i in 0 until n) {
            total += Primitives.dist(a.xs[i], a.ys[i], b.xs[i], b.ys[i])
        }
        return total / n
    }

    /**
     * Mean perpendicular distance from the first→last chord, over the 32-point resampling.
     *
     * This measures how much the path bows. It replaces the more obvious "mean direction change
     * per segment", which is *sampling-rate dependent in a signal-inverting way*: per-segment
     * direction change shrinks as sampling gets finer, so a human swipe delivered as 6 coalesced
     * points looks as straight as a scripted line. Perpendicular deviation from the chord is
     * invariant under resampling and linear interpolation, so it measures the same physical bow
     * however densely the OS sampled it.
     *
     * `null` when the chord has zero length (a closed loop), where the measure is undefined.
     */
    fun meanPerpDeviation(xs: DoubleArray, ys: DoubleArray): Double? {
        val p = resample32(xs, ys)
        val n = p.xs.size
        val ax = p.xs[0]
        val ay = p.ys[0]
        val bx = p.xs[n - 1]
        val by = p.ys[n - 1]
        val chord = Primitives.dist(ax, ay, bx, by)
        if (chord == 0.0) return null
        val dx = bx - ax
        val dy = by - ay
        var total = 0.0
        for (i in 0 until n) {
            total += abs(dx * (p.ys[i] - ay) - dy * (p.xs[i] - ax)) / chord
        }
        return total / n
    }
}
