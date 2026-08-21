package com.touchguard.internal

import com.touchguard.core.Gesture
import com.touchguard.core.GestureBuilder
import com.touchguard.core.ScreenGeometry
import com.touchguard.core.TouchPhase
import com.touchguard.core.TouchSample
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The raw-touch buffer.
 *
 * Its guarantees are the privacy guarantees: bounded so memory cannot grow with session length,
 * in-memory so nothing survives the process, and safe to read from the analysis thread while the
 * UI thread writes into it.
 */
class GestureHistoryTest {

    private val screen = ScreenGeometry(1440, 3120)

    private fun taps(count: Int): List<Gesture> {
        val samples = ArrayList<TouchSample>()
        var t = 0.0
        for (i in 0 until count) {
            samples += TouchSample(0, TouchPhase.DOWN, t, 500.0 + i, 900.0)
            samples += TouchSample(0, TouchPhase.UP, t + 0.06, 500.0 + i, 900.0)
            t += 0.4
        }
        return GestureBuilder.buildAll(samples, screen)
    }

    @Test
    fun `the buffer is bounded and evicts the oldest first`() {
        val history = GestureHistory(capacity = 10)
        val gestures = taps(25)
        gestures.forEach { history.add(it) }

        assertEquals("capacity is a hard ceiling", 10, history.size)
        assertEquals("lifetime count is not capped by capacity", 25L, history.totalObserved)

        val kept = history.snapshot()
        // Oldest-first order preserved, and the retained window is the most recent one.
        assertEquals(gestures[15].tStart, kept.first().tStart, 0.0)
        assertEquals(gestures[24].tStart, kept.last().tStart, 0.0)
    }

    @Test
    fun `a capacity change takes effect on the next append`() {
        val history = GestureHistory(capacity = 50)
        taps(20).forEach { history.add(it) }
        assertEquals(20, history.size)

        history.capacity = 5
        taps(1).forEach { history.add(it) }
        assertEquals(5, history.size)
    }

    @Test
    fun `a nonsensical capacity keeps one gesture rather than dividing by zero`() {
        val history = GestureHistory(capacity = 0)
        taps(3).forEach { history.add(it) }
        assertEquals(1, history.size)
    }

    @Test
    fun `clearing drops the gestures and the counters together`() {
        val history = GestureHistory(capacity = 100)
        taps(12).forEach { history.add(it) }
        repeat(30) { history.noteSample() }

        history.clear()

        assertEquals(0, history.size)
        assertEquals("a cleared session must not report prior evidence", 0L, history.totalObserved)
        assertEquals(0L, history.totalSamples)
        assertTrue(history.snapshot().isEmpty())
    }

    @Test
    fun `snapshot is a copy, so the analyzer cannot see a torn buffer`() {
        val history = GestureHistory(capacity = 100)
        taps(3).forEach { history.add(it) }

        val snapshot = history.snapshot()
        taps(4).forEach { history.add(it) }

        assertEquals("the snapshot must not change under the reader", 3, snapshot.size)
        assertEquals(7, history.size)
    }

    @Test
    fun `concurrent appends and snapshots neither lose gestures nor throw`() {
        // Models the real threading: the UI thread appends while the analysis thread reads.
        val history = GestureHistory(capacity = 100)
        val gestures = taps(200)
        val start = CountDownLatch(1)
        val done = CountDownLatch(2)
        val failures = java.util.concurrent.CopyOnWriteArrayList<Throwable>()

        val writer = Thread {
            try {
                start.await()
                gestures.forEach { history.add(it) }
            } catch (t: Throwable) {
                failures += t
            } finally {
                done.countDown()
            }
        }
        val reader = Thread {
            try {
                start.await()
                repeat(500) {
                    val snapshot = history.snapshot()
                    // Reading every element proves the copy is not a live view of the deque.
                    snapshot.forEach { g -> g.sampleCount }
                }
            } catch (t: Throwable) {
                failures += t
            } finally {
                done.countDown()
            }
        }

        writer.start()
        reader.start()
        start.countDown()
        assertTrue("threads did not finish", done.await(10, TimeUnit.SECONDS))

        assertTrue("concurrent access threw: $failures", failures.isEmpty())
        assertEquals(200L, history.totalObserved)
        assertEquals(100, history.size)
    }
}
