package com.touchguard.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Gesture segmentation and typing — detection-spec.md section 2.2.
 *
 * The engine's inputs are only as good as this: if a scroll were typed as a swipe, the
 * repetition signal would compare shapes that are not comparable. The parity vectors pin the
 * aggregate outcome; these tests pin each classification branch individually.
 */
class GestureBuilderTest {

    private val screen = ScreenGeometry(1440, 3120)
    private val diag = screen.diagonal

    /** Builds a sample in *pixels*, since that is what the platform layer will hand over. */
    private fun sample(
        phase: TouchPhase,
        t: Double,
        x: Double,
        y: Double,
        pointerId: Int = 0,
        scroll: Boolean = false,
    ) = TouchSample(pointerId = pointerId, phase = phase, t = t, x = x, y = y, scroll = scroll)

    /** du → px, so tests can be written in the units the thresholds are stated in. */
    private fun px(du: Double) = du * diag

    private fun build(samples: List<TouchSample>) = GestureBuilder.buildAll(samples, screen)

    @Test
    fun `a brief stationary press is a tap`() {
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 1.00, 500.0, 900.0),
                sample(TouchPhase.UP, 1.08, 501.0, 902.0),
            ),
        )
        assertEquals(1, g.size)
        assertEquals(GestureType.TAP, g[0].type)
        assertEquals(0.08, g[0].duration, 1e-9)
        assertEquals(2, g[0].sampleCount)
    }

    @Test
    fun `holding past the long-press threshold changes the type`() {
        val short = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 500.0, 900.0),
                sample(TouchPhase.UP, 0.49, 500.0, 900.0),
            ),
        )
        val long = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 500.0, 900.0),
                sample(TouchPhase.UP, 0.51, 500.0, 900.0),
            ),
        )
        assertEquals(GestureType.TAP, short[0].type)
        assertEquals(GestureType.LONG_PRESS, long[0].type)
    }

    @Test
    fun `a second nearby tap within the gap is a double tap`() {
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 1.00, 500.0, 900.0),
                sample(TouchPhase.UP, 1.06, 500.0, 900.0),
                sample(TouchPhase.DOWN, 1.20, 505.0, 905.0),
                sample(TouchPhase.UP, 1.26, 505.0, 905.0),
            ),
        )
        assertEquals(listOf(GestureType.TAP, GestureType.DOUBLE_TAP), g.map { it.type })
    }

    @Test
    fun `a slow or distant second tap is not a double tap`() {
        val slow = build(
            listOf(
                sample(TouchPhase.DOWN, 1.00, 500.0, 900.0),
                sample(TouchPhase.UP, 1.06, 500.0, 900.0),
                sample(TouchPhase.DOWN, 1.50, 500.0, 900.0), // gap 0.44 > 0.30
                sample(TouchPhase.UP, 1.56, 500.0, 900.0),
            ),
        )
        assertEquals(listOf(GestureType.TAP, GestureType.TAP), slow.map { it.type })

        val far = build(
            listOf(
                sample(TouchPhase.DOWN, 1.00, 500.0, 900.0),
                sample(TouchPhase.UP, 1.06, 500.0, 900.0),
                // 0.06 du away — inside the gap, outside the radius.
                sample(TouchPhase.DOWN, 1.15, 500.0 + px(0.06), 900.0),
                sample(TouchPhase.UP, 1.21, 500.0 + px(0.06), 900.0),
            ),
        )
        assertEquals(listOf(GestureType.TAP, GestureType.TAP), far.map { it.type })
    }

    @Test
    fun `displacement separates tap from swipe, duration separates swipe from drag`() {
        fun move(duration: Double, distanceDu: Double): GestureType {
            val n = 8
            val samples = ArrayList<TouchSample>()
            samples += sample(TouchPhase.DOWN, 0.0, 300.0, 1000.0)
            for (i in 1 until n) {
                val f = i / (n - 1.0)
                samples += sample(
                    if (i == n - 1) TouchPhase.UP else TouchPhase.MOVE,
                    duration * f,
                    300.0 + px(distanceDu) * f,
                    1000.0,
                )
            }
            return build(samples)[0].type
        }
        // Under the stationary radius: still a tap, however long the finger wobbled.
        assertEquals(GestureType.TAP, move(0.10, 0.015))
        assertEquals(GestureType.SWIPE, move(0.25, 0.30))
        assertEquals(GestureType.DRAG, move(1.20, 0.30))
    }

    @Test
    fun `a scroll tag wins over geometry`() {
        // A fling reported by the platform as a scroll must not be typed as a swipe: the two are
        // not comparable inputs, and mixing them would corrupt shape similarity.
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 700.0, 2000.0, scroll = true),
                sample(TouchPhase.MOVE, 0.10, 700.0, 1700.0, scroll = true),
                sample(TouchPhase.UP, 0.20, 700.0, 1400.0),
            ),
        )
        assertEquals(GestureType.SCROLL, g[0].type)
    }

    @Test
    fun `a second pointer makes the whole gesture multi-touch`() {
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0, pointerId = 0),
                sample(TouchPhase.DOWN, 0.05, 900.0, 1000.0, pointerId = 1),
                sample(TouchPhase.MOVE, 0.10, 380.0, 1000.0, pointerId = 0),
                sample(TouchPhase.UP, 0.20, 900.0, 1000.0, pointerId = 1),
                sample(TouchPhase.UP, 0.25, 380.0, 1000.0, pointerId = 0),
            ),
        )
        // One gesture, not two: the gesture closes only when the last pointer lifts.
        assertEquals(1, g.size)
        assertEquals(GestureType.MULTI_TOUCH, g[0].type)
        assertEquals(2, g[0].maxPointers)
        assertEquals(0.25, g[0].duration, 1e-9)
    }

    @Test
    fun `only the primary pointer contributes to the path`() {
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0, pointerId = 0),
                sample(TouchPhase.DOWN, 0.02, 900.0, 1000.0, pointerId = 1),
                sample(TouchPhase.MOVE, 0.04, 900.0, 1100.0, pointerId = 1),
                sample(TouchPhase.MOVE, 0.06, 900.0, 1200.0, pointerId = 1),
                sample(TouchPhase.UP, 0.08, 900.0, 1300.0, pointerId = 1),
                sample(TouchPhase.UP, 0.10, 400.0, 1000.0, pointerId = 0),
            ),
        )
        // DOWN + UP of pointer 0 only. Mixing pointers would fabricate a jump across the screen.
        assertEquals(2, g[0].sampleCount)
    }

    @Test
    fun `cancellation is recorded rather than dropped`() {
        val g = build(
            listOf(
                sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0),
                sample(TouchPhase.MOVE, 0.05, 400.0, 1100.0),
                sample(TouchPhase.CANCEL, 0.10, 400.0, 1200.0),
            ),
        )
        assertEquals(1, g.size)
        assertTrue("a cancelled gesture must be flagged, not silently discarded", g[0].cancelled)
    }

    @Test
    fun `without a screen size only duration-based typing survives`() {
        val blind = ScreenGeometry(0, 0)
        val samples = listOf(
            sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0),
            sample(TouchPhase.MOVE, 0.10, 900.0, 1000.0),
            sample(TouchPhase.UP, 0.20, 1400.0, 1000.0),
        )
        // A swipe is unmeasurable in pixels across devices, so it is UNKNOWN, not guessed.
        assertEquals(GestureType.UNKNOWN, GestureBuilder.buildAll(samples, blind)[0].type)

        val held = listOf(
            sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0),
            sample(TouchPhase.UP, 0.80, 400.0, 1000.0),
        )
        // Duration needs no screen, so a long press still resolves.
        assertEquals(GestureType.LONG_PRESS, GestureBuilder.buildAll(held, blind)[0].type)
    }

    @Test
    fun `a stray sample with no open gesture is ignored`() {
        val g = build(
            listOf(
                // MOVE/UP arriving after the SDK started mid-gesture: no DOWN was ever seen.
                sample(TouchPhase.MOVE, 0.0, 400.0, 1000.0),
                sample(TouchPhase.UP, 0.05, 400.0, 1050.0),
                sample(TouchPhase.DOWN, 1.0, 500.0, 900.0),
                sample(TouchPhase.UP, 1.06, 500.0, 900.0),
            ),
        )
        assertEquals(1, g.size)
        assertEquals(GestureType.TAP, g[0].type)
    }

    @Test
    fun `incremental feeding matches batch segmentation`() {
        // The platform layer feeds one sample per callback; the parity tests feed batches. They
        // must be the same code path, so this pins that they are.
        val samples = ArrayList<TouchSample>()
        var t = 0.0
        for (i in 0 until 12) {
            samples += sample(TouchPhase.DOWN, t, 400.0 + i, 1000.0)
            samples += sample(TouchPhase.MOVE, t + 0.04, 420.0 + i, 1000.0)
            samples += sample(TouchPhase.UP, t + 0.09, 440.0 + i, 1000.0)
            t += 0.31
        }

        val batch = GestureBuilder.buildAll(samples, screen)
        val builder = GestureBuilder(screen)
        val incremental = ArrayList<Gesture>()
        for (s in samples) builder.add(s)?.let { incremental.add(it) }

        assertEquals(batch.size, incremental.size)
        for (i in batch.indices) {
            assertEquals(batch[i].type, incremental[i].type)
            assertEquals(batch[i].tStart, incremental[i].tStart, 0.0)
            assertEquals(batch[i].tEnd, incremental[i].tEnd, 0.0)
            assertEquals(batch[i].sampleCount, incremental[i].sampleCount)
        }
    }

    @Test
    fun `add returns a gesture only on the closing sample`() {
        val builder = GestureBuilder(screen)
        assertNull(builder.add(sample(TouchPhase.DOWN, 0.0, 400.0, 1000.0)))
        assertNull(builder.add(sample(TouchPhase.MOVE, 0.05, 400.0, 1000.0)))
        val closed = builder.add(sample(TouchPhase.UP, 0.10, 400.0, 1000.0))
        assertEquals(GestureType.TAP, closed?.type)
    }
}
