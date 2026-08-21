package com.touchguard.core

import kotlin.math.PI
import kotlin.math.abs
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Unit tests for the primitives that the parity contract rests on.
 *
 * The parity vectors already cover these transitively, but only in aggregate: if `sd` used the
 * population denominator, every score would shift slightly and the vector diff would not say
 * why. These tests pin the individual definitions so a regression names itself.
 */
class PrimitivesTest {

    private val eps = 1e-12

    @Test
    fun `clamp01 maps NaN to zero rather than propagating it`() {
        // min/max propagate NaN differently across platforms, so this case is defined explicitly.
        assertEquals(0.0, Primitives.clamp01(Double.NaN), 0.0)
        assertEquals(0.0, Primitives.clamp01(-1.5), 0.0)
        assertEquals(1.0, Primitives.clamp01(2.0), 0.0)
        assertEquals(0.25, Primitives.clamp01(0.25), 0.0)
        assertEquals(0.0, Primitives.clamp01(Double.NEGATIVE_INFINITY), 0.0)
        assertEquals(1.0, Primitives.clamp01(Double.POSITIVE_INFINITY), 0.0)
    }

    @Test
    fun `sd uses the sample denominator`() {
        // Population sd of [2,4,4,4,5,5,7,9] is 2.0; the sample sd is sqrt(32/7).
        val v = listOf(2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0)
        assertEquals(kotlin.math.sqrt(32.0 / 7.0), Primitives.sd(v)!!, eps)
        assertNull("a single sample has no dispersion", Primitives.sd(listOf(1.0)))
        assertNull(Primitives.sd(emptyList()))
        assertEquals(0.0, Primitives.sd(listOf(3.0, 3.0, 3.0))!!, 0.0)
    }

    @Test
    fun `cv is undefined rather than infinite when the mean is zero`() {
        assertNull(Primitives.cv(listOf(-1.0, 1.0)))
        assertNull(Primitives.cv(listOf(5.0)))
        assertEquals(0.0, Primitives.cv(listOf(4.0, 4.0))!!, 0.0)
        // Uses |mean|, so a negative mean cannot yield a negative coefficient.
        assertTrue(Primitives.cv(listOf(-2.0, -6.0))!! > 0.0)
    }

    @Test
    fun `log2 goes through ln and a literal ln2`() {
        assertEquals(1.0, Primitives.log2(2.0), eps)
        assertEquals(5.0, Primitives.log2(32.0), eps)
        assertEquals(0.0, Primitives.log2(1.0), 0.0)
    }

    @Test
    fun `entropy normalizes by min of sample count and bin count`() {
        // 4 samples spread over 4 of 16 bins is maximal entropy *for 4 samples*. Normalizing by
        // log2(16) would report 0.5 and invent automation risk out of a small sample.
        val counts = IntArray(16)
        for (i in 0 until 4) counts[i] = 1
        assertEquals(1.0, Primitives.normalizedEntropy(counts, 4, 16), eps)

        // All 8 samples in one bin: zero entropy, the maximally suspicious reading.
        val single = IntArray(16)
        single[3] = 8
        assertEquals(0.0, Primitives.normalizedEntropy(single, 8, 16), eps)

        // A single sample cannot exhibit dispersion at all; the denominator would be log2(1)=0.
        val one = IntArray(16)
        one[0] = 1
        assertEquals(0.0, Primitives.normalizedEntropy(one, 1, 16), 0.0)

        // Uneven spread lands strictly between.
        val uneven = IntArray(16)
        uneven[0] = 3
        uneven[1] = 1
        val h = Primitives.normalizedEntropy(uneven, 4, 16)
        assertTrue("expected 0 < h < 1, got $h", h > 0.0 && h < 1.0)
    }

    @Test
    fun `median averages the middle pair for even counts`() {
        assertEquals(3.0, Primitives.median(listOf(5.0, 1.0, 3.0)), 0.0)
        assertEquals(2.5, Primitives.median(listOf(4.0, 1.0, 3.0, 2.0)), 0.0)
        assertEquals(7.0, Primitives.median(listOf(7.0)), 0.0)
    }

    @Test
    fun `wrapAngle folds into the principal range from both directions`() {
        assertEquals(0.0, Primitives.wrapAngle(2.0 * PI), eps)
        assertEquals(0.0, Primitives.wrapAngle(-2.0 * PI), eps)
        assertEquals(0.1, Primitives.wrapAngle(2.0 * PI + 0.1), eps)
        assertEquals(-0.1, Primitives.wrapAngle(-2.0 * PI - 0.1), eps)
        // A near-reversal must read as a large turn in *some* direction, never as a small one.
        assertTrue(abs(Primitives.wrapAngle(PI - 0.01)) > 3.0)
    }

    @Test
    fun `weightedMean renormalizes over the terms it is given`() {
        // Absence never raises risk: dropping the 1.0 term lowers the result rather than
        // defaulting it to anything.
        val both = Primitives.weightedMean(listOf(Term(0.3, 0.0), Term(0.7, 1.0)))!!
        assertEquals(0.7, both, eps)
        val onlyLow = Primitives.weightedMean(listOf(Term(0.3, 0.0)))!!
        assertEquals(0.0, onlyLow, eps)
        assertNull("no terms means no value, not zero", Primitives.weightedMean(emptyList()))
    }

    @Test
    fun `relDiff is symmetric and bounded away from division by zero`() {
        assertEquals(Primitives.relDiff(2.0, 3.0), Primitives.relDiff(3.0, 2.0), eps)
        assertEquals(0.0, Primitives.relDiff(4.0, 4.0), 0.0)
        assertTrue(Primitives.relDiff(0.0, 0.0).isFinite())
    }

    @Test
    fun `resample32 preserves endpoints and produces equal arc spacing on a straight line`() {
        val xs = doubleArrayOf(0.0, 0.1, 0.4, 1.0)
        val ys = doubleArrayOf(0.0, 0.0, 0.0, 0.0)
        val p = Paths.resample32(xs, ys)
        assertEquals(32, p.xs.size)
        assertEquals(0.0, p.xs[0], eps)
        assertEquals(1.0, p.xs[31], eps)
        for (k in 0 until 32) {
            assertEquals("point $k", k / 31.0, p.xs[k], 1e-9)
        }
    }

    @Test
    fun `resample32 degenerates safely`() {
        val single = Paths.resample32(doubleArrayOf(0.5), doubleArrayOf(0.25))
        assertTrue(single.xs.all { it == 0.5 } && single.ys.all { it == 0.25 })

        // A zero-length path (all samples identical) must not divide by total length.
        val still = Paths.resample32(DoubleArray(5) { 0.3 }, DoubleArray(5) { 0.7 })
        assertTrue(still.xs.all { it == 0.3 } && still.ys.all { it == 0.7 })

        val empty = Paths.resample32(DoubleArray(0), DoubleArray(0))
        assertTrue(empty.xs.all { it == 0.0 })
    }

    @Test
    fun `shape normalization removes position and scale but keeps form`() {
        // The same L-shape, translated and scaled 10x, must normalize to the same points.
        val ax = doubleArrayOf(0.0, 0.0, 0.0, 0.1, 0.2)
        val ay = doubleArrayOf(0.0, 0.1, 0.2, 0.2, 0.2)
        val bx = DoubleArray(5) { ax[it] * 10.0 + 3.0 }
        val by = DoubleArray(5) { ay[it] * 10.0 - 7.0 }

        val a = Paths.shapeNormalize(Paths.resample32(ax, ay))
        val b = Paths.shapeNormalize(Paths.resample32(bx, by))
        assertEquals(0.0, Paths.meanPointDistance(a, b), 1e-9)

        // A different form must not collapse onto it.
        val cx = doubleArrayOf(0.0, 0.05, 0.1, 0.15, 0.2)
        val cy = doubleArrayOf(0.0, 0.05, 0.1, 0.15, 0.2)
        val c = Paths.shapeNormalize(Paths.resample32(cx, cy))
        assertTrue(Paths.meanPointDistance(a, c) > 0.1)
    }

    @Test
    fun `mean perpendicular deviation is invariant to sampling density`() {
        // The property that motivated choosing this measure over per-segment direction change:
        // the same physical bow must read the same whether the OS delivered 5 points or 40.
        fun arc(n: Int): Pair<DoubleArray, DoubleArray> {
            val xs = DoubleArray(n) { it / (n - 1.0) }
            val ys = DoubleArray(n) { 0.2 * xs[it] * (1.0 - xs[it]) }
            return xs to ys
        }
        val (x5, y5) = arc(5)
        val (x40, y40) = arc(40)
        val coarse = Paths.meanPerpDeviation(x5, y5)!!
        val fine = Paths.meanPerpDeviation(x40, y40)!!
        assertEquals("bow measured at two densities", fine, coarse, 0.002)

        // A dead straight line bows not at all — the scripted-swipe reading.
        val straight = Paths.meanPerpDeviation(
            DoubleArray(20) { it / 19.0 },
            DoubleArray(20) { it / 19.0 },
        )!!
        assertEquals(0.0, straight, 1e-12)

        // Undefined for a closed loop, where there is no chord to deviate from.
        assertNull(
            Paths.meanPerpDeviation(
                doubleArrayOf(0.0, 1.0, 1.0, 0.0, 0.0),
                doubleArrayOf(0.0, 0.0, 1.0, 1.0, 0.0),
            ),
        )
    }
}
