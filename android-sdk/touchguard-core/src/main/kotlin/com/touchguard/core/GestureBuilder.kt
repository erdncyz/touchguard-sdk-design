package com.touchguard.core

import kotlin.math.sqrt

/**
 * Screen geometry, and the u-space conversion that depends on it.
 *
 * u-space ("diagonal units") divides both axes by the screen *diagonal*, so it is isotropic —
 * a 45° swipe has the same length whichever way it points — and device-independent, with the
 * diagonal being exactly 1.0 du. Normalized space (x/width, y/height) is anisotropic and
 * therefore useless for distances; it is used only for grid binning.
 *
 * When the screen size is unknown we do **not** guess. Every spatial feature reports
 * UNAVAILABLE instead, because a pixel threshold means nothing across devices.
 */
public class ScreenGeometry(public val width: Int, public val height: Int) {
    public val spatialOk: Boolean = width > 0 && height > 0

    public val diagonal: Double =
        if (spatialOk) sqrt(width.toDouble() * width + height.toDouble() * height) else 1.0

    internal fun ux(x: Double): Double = if (spatialOk) x / diagonal else 0.0
    internal fun uy(y: Double): Double = if (spatialOk) y / diagonal else 0.0
}

/**
 * Segments a stream of [TouchSample] into [Gesture]s per detection-spec.md section 2.2.
 *
 * Stateful and incremental so the platform layer can feed it one sample per touch callback;
 * [buildAll] is the batch entry point used by the parity tests. Both go through the same code,
 * because a test-only shortcut path would test the shortcut rather than the engine.
 */
public class GestureBuilder(private val screen: ScreenGeometry) {

    private val activePointers = LinkedHashSet<Int>()
    private var primaryPointer: Int? = null
    private var open: OpenGesture? = null
    private var previous: Gesture? = null

    /**
     * A growable primitive buffer, because `ArrayList<Double>` boxes.
     *
     * This is on the UI thread inside touch dispatch, five values per sample at up to 240 Hz. With
     * boxing that is ~80 bytes of immediate garbage per sample — 80 KB/s of allocation during a
     * scroll, which is GC pressure created by the very act of measuring the scroll. With a
     * DoubleArray it is amortized array growth and nothing else. Swift's `[Double]` is already
     * unboxed, so this keeps the two ports structurally equivalent as well as numerically.
     */
    private class DoubleBuffer(initial: Int = 32) {
        var data: DoubleArray = DoubleArray(initial)
            private set
        var size: Int = 0
            private set

        fun add(value: Double) {
            if (size == data.size) data = data.copyOf(size * 2)
            data[size++] = value
        }

        operator fun get(index: Int): Double = data[index]

        fun toArray(): DoubleArray = data.copyOf(size)
    }

    private class OpenGesture(val tStart: Double) {
        val xs = DoubleBuffer()
        val ys = DoubleBuffer()
        val times = DoubleBuffer()
        val pressures = DoubleBuffer()
        val majors = DoubleBuffer()
        var tEnd: Double = tStart
        var maxPointers: Int = 1
        var cancelled: Boolean = false
        var scrollTagged: Boolean = false
    }

    /** Feed one sample. Returns a [Gesture] on the sample that closes it, else `null`. */
    public fun add(s: TouchSample): Gesture? {
        val ux = screen.ux(s.x)
        val uy = screen.uy(s.y)

        if (s.phase == TouchPhase.DOWN) {
            if (activePointers.isEmpty()) {
                primaryPointer = s.pointerId
                open = OpenGesture(s.t)
            }
            activePointers.add(s.pointerId)
            val g = open
            if (g != null) {
                if (activePointers.size > g.maxPointers) g.maxPointers = activePointers.size
                if (s.pointerId == primaryPointer) g.append(ux, uy, s)
                if (s.scroll) g.scrollTagged = true
            }
            return null
        }

        val g = open ?: return null // stray sample with no open gesture

        if (s.phase == TouchPhase.MOVE) {
            if (s.pointerId == primaryPointer) g.append(ux, uy, s)
            g.tEnd = s.t
            if (s.scroll) g.scrollTagged = true
            return null
        }

        // UP or CANCEL
        if (s.pointerId == primaryPointer) g.append(ux, uy, s)
        g.tEnd = s.t
        if (s.phase == TouchPhase.CANCEL) g.cancelled = true
        activePointers.remove(s.pointerId)
        if (activePointers.isNotEmpty()) return null

        val finished = finish(g)
        open = null
        primaryPointer = null
        previous = finished
        return finished
    }

    private fun OpenGesture.append(ux: Double, uy: Double, s: TouchSample) {
        xs.add(ux)
        ys.add(uy)
        times.add(s.t)
        pressures.add(s.pressure)
        majors.add(s.major)
    }

    private fun finish(g: OpenGesture): Gesture = Gesture(
        type = classify(g, previous),
        xs = g.xs.toArray(),
        ys = g.ys.toArray(),
        times = g.times.toArray(),
        pressures = g.pressures.toArray(),
        majors = g.majors.toArray(),
        tStart = g.tStart,
        tEnd = g.tEnd,
        maxPointers = g.maxPointers,
        cancelled = g.cancelled,
    )

    private fun classify(g: OpenGesture, prev: Gesture?): GestureType {
        val duration = g.tEnd - g.tStart
        if (g.maxPointers > 1) return GestureType.MULTI_TOUCH
        if (g.scrollTagged) return GestureType.SCROLL
        if (!screen.spatialOk) {
            // Without a screen size, displacement is unmeasurable, so tap and swipe cannot be
            // separated. Duration is still trustworthy, so a long press still resolves.
            return if (duration > LONG_PRESS_SECONDS) GestureType.LONG_PRESS else GestureType.UNKNOWN
        }

        val n = g.xs.size
        val displacement = if (n < 2) {
            0.0
        } else {
            Primitives.dist(g.xs[0], g.ys[0], g.xs[n - 1], g.ys[n - 1])
        }

        if (displacement <= STATIONARY_DU) {
            if (duration > LONG_PRESS_SECONDS) return GestureType.LONG_PRESS
            if (prev != null && prev.type == GestureType.TAP) {
                val gap = g.tStart - prev.tEnd
                val centroidD = if (prev.sampleCount > 0 && n > 0) {
                    Primitives.dist(prev.xs[0], prev.ys[0], g.xs[0], g.ys[0])
                } else {
                    1.0
                }
                if (gap <= DOUBLE_TAP_GAP_SECONDS && centroidD <= DOUBLE_TAP_RADIUS_DU) {
                    return GestureType.DOUBLE_TAP
                }
            }
            return GestureType.TAP
        }
        return if (duration <= SWIPE_MAX_SECONDS) GestureType.SWIPE else GestureType.DRAG
    }

    public companion object {
        internal const val STATIONARY_DU = 0.02
        internal const val LONG_PRESS_SECONDS = 0.50
        internal const val DOUBLE_TAP_GAP_SECONDS = 0.30
        internal const val DOUBLE_TAP_RADIUS_DU = 0.05
        internal const val SWIPE_MAX_SECONDS = 0.60

        /** Batch segmentation, used by the parity tests and by offline analysis. */
        public fun buildAll(samples: List<TouchSample>, screen: ScreenGeometry): List<Gesture> {
            val builder = GestureBuilder(screen)
            val out = ArrayList<Gesture>()
            for (s in samples) {
                builder.add(s)?.let { out.add(it) }
            }
            return out
        }
    }
}
