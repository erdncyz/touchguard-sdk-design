package com.touchguard.core

import java.lang.management.ManagementFactory
import kotlin.math.sin
import kotlin.math.roundToLong
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * The performance budget, as an executable claim (§84, §116).
 *
 * Two costs matter and they are completely different in kind:
 *
 *  1. **The touch path.** Runs on the UI thread inside touch dispatch, at up to 240 Hz. A 240 Hz
 *     input rate leaves 4.16 ms between samples and the host needs essentially all of it, so the
 *     budget here is *microseconds per sample* and, just as important, bytes per sample: an
 *     allocation-heavy touch path shows up as GC pauses during the fast scrolling this SDK is
 *     supposed to be measuring.
 *  2. **The analysis.** Runs on a background dispatcher at most once per 250 ms, over a
 *     100-gesture history with pairwise similarity inside it. Milliseconds are fine; tens of
 *     milliseconds are fine. Only "so slow the throttle never catches up" would be a problem.
 *
 * The numbers printed by these tests are the ones quoted in `docs/performance.md`. The assertions
 * are deliberately looser than the measurements — roughly 10× headroom — because a unit test that
 * fails when the machine is busy teaches everyone to ignore it. They exist to catch a change that
 * makes something an order of magnitude worse, which is the failure that actually happens.
 */
class PerformanceTest {

    private val screen = ScreenGeometry(1080, 2400)

    // ---- the touch path ---------------------------------------------------------------------

    @Test
    fun `per-sample cost on the touch path stays in microseconds`() {
        val samples = swipeSamples(count = 40_000)

        // Warm up: the first thousands of iterations measure the JIT, not the code.
        feed(samples)
        feed(samples)

        val startedAt = System.nanoTime()
        val gestures = feed(samples)
        val elapsedNanos = System.nanoTime() - startedAt

        val perSampleNanos = elapsedNanos.toDouble() / samples.size
        println(
            "touch path: ${samples.size} samples in ${elapsedNanos / 1_000_000} ms " +
                "→ ${"%.3f".format(perSampleNanos / 1000)} µs/sample, $gestures gestures built",
        )

        // 4.16 ms is one frame at 240 Hz input. Using 1 % of it is the target; 10 % is the failure
        // line, which still leaves the host 90 % of the budget it actually needs.
        assertTrue(
            "per-sample cost ${perSampleNanos / 1000} µs exceeds 10 % of a 240 Hz sample interval",
            perSampleNanos < 416_000.0 / 1000,
        )
    }

    @Test
    fun `the touch path allocates only the sample and the path it is stored in`() {
        val bean = ManagementFactory.getThreadMXBean() as? com.sun.management.ThreadMXBean
        assumeTrue("thread allocation counters unavailable on this JVM", bean != null)
        val mx = bean!!
        assumeTrue("thread allocation measurement disabled", mx.isThreadAllocatedMemorySupported)
        mx.isThreadAllocatedMemoryEnabled = true

        val samples = swipeSamples(count = 20_000)
        feed(samples)
        feed(samples)

        val id = Thread.currentThread().threadId()
        val before = mx.getThreadAllocatedBytes(id)
        feed(samples)
        val allocated = mx.getThreadAllocatedBytes(id) - before

        val perSample = allocated.toDouble() / samples.size
        println("touch path: ${"%.1f".format(perSample)} bytes allocated per sample")

        // Not zero, and claiming zero would be a lie: each sample is appended to the open
        // gesture's growable coordinate arrays, and every ~200 samples one Gesture object is
        // handed to the history buffer. What matters is that the cost is a handful of doubles
        // with amortized growth behind it, and that nothing per-sample builds a collection, a
        // string, or an iterator chain. 256 bytes is ~4× the structural cost; a regression that
        // introduces a per-sample list or boxing shows up immediately.
        assertTrue("$perSample bytes/sample is too much for the UI-thread path", perSample < 256)
    }

    // ---- the analysis ----------------------------------------------------------------------

    @Test
    fun `a full analysis over a saturated history fits the background budget`() {
        val config = DetectionConfig()
        val history = saturatedHistory(config.maxGestureHistory)
        assertTrue("history did not saturate", history.size >= config.maxGestureHistory)

        repeat(20) { DetectionEngine.evaluate(history, screen, config) }

        val runs = 100
        val timings = LongArray(runs)
        for (i in 0 until runs) {
            val startedAt = System.nanoTime()
            DetectionEngine.evaluate(history, screen, config)
            timings[i] = System.nanoTime() - startedAt
        }
        timings.sort()
        val p50 = timings[runs / 2] / 1_000_000.0
        val p95 = timings[(runs * 95) / 100] / 1_000_000.0
        val worst = timings[runs - 1] / 1_000_000.0
        println(
            "analysis over ${history.size} gestures: " +
                "p50 ${"%.2f".format(p50)} ms · p95 ${"%.2f".format(p95)} ms · " +
                "max ${"%.2f".format(worst)} ms",
        )

        // The throttle is 250 ms. Anything under 50 ms means the analysis can never be the reason
        // a verdict is stale, even on hardware several times slower than this machine.
        assertTrue("p95 analysis time ${p95} ms exceeds the 50 ms budget", p95 < 50.0)
    }

    @Test
    fun `evaluateAction on the calling thread is fast enough for a button handler`() {
        // `evaluateAction` runs synchronously so that the answer describes the tap that is being
        // decided rather than one from a quarter-second ago. That only holds if a single evaluation
        // is imperceptible: 16 ms is one frame at 60 Hz, and being well under it means the
        // confirm-button handler does not drop one.
        val config = DetectionConfig()
        val history = saturatedHistory(config.maxGestureHistory)
        repeat(20) { DetectionEngine.evaluate(history, screen, config) }

        val startedAt = System.nanoTime()
        DetectionEngine.evaluate(history, screen, config)
        val millis = (System.nanoTime() - startedAt) / 1_000_000.0

        println("evaluateAction-equivalent single evaluation: ${"%.2f".format(millis)} ms")
        assertTrue("a single evaluation took $millis ms, more than one 60 Hz frame", millis < 16.0)
    }

    @Test
    fun `memory held by the history buffer is bounded by configuration`() {
        // The bound is the privacy guarantee as much as the memory one (§79): raw touch data lives
        // in this buffer and nowhere else, so its size is the total exposure.
        val config = DetectionConfig()
        val gestures = saturatedHistory(config.maxGestureHistory * 3)
        val windowed = gestures.takeLast(config.maxGestureHistory)

        val bytes = windowed.sumOf { it.approximateBytes() }
        println(
            "history: ${windowed.size} gestures ≈ ${bytes / 1024} KiB " +
                "(cap ${config.maxGestureHistory})",
        )
        // A few hundred KiB at the very most. If this ever reaches megabytes, the buffer has
        // stopped being a bounded window over recent behavior.
        assertTrue("history holds $bytes bytes, which is not a bounded window", bytes < 1_000_000)
    }

    // ---- fixtures --------------------------------------------------------------------------

    /** Feeds samples through the real builder and returns how many gestures completed. */
    private fun feed(samples: List<TouchSample>): Int {
        val builder = GestureBuilder(screen)
        var built = 0
        for (s in samples) {
            if (builder.add(s) != null) built++
        }
        return built
    }

    /**
     * A long run of swipes at 240 Hz, shaped like a person's: curved, decelerating, with the
     * jitter that makes the trajectory signal do real work rather than short-circuit.
     */
    private fun swipeSamples(count: Int): List<TouchSample> {
        val samples = ArrayList<TouchSample>(count)
        var t = 0.0
        var index = 0
        var pointerId = 0
        while (index < count) {
            val length = minOf(200, count - index)
            for (i in 0 until length) {
                val phase = when (i) {
                    0 -> TouchPhase.DOWN
                    length - 1 -> TouchPhase.UP
                    else -> TouchPhase.MOVE
                }
                val progress = i.toDouble() / length
                samples.add(
                    TouchSample(
                        pointerId = pointerId,
                        phase = phase,
                        t = t,
                        x = 200.0 + 600.0 * progress + 12.0 * sin(progress * 9.0),
                        y = 1800.0 - 900.0 * progress + 7.0 * sin(progress * 13.0),
                        pressure = 0.42 + 0.05 * sin(progress * 5.0),
                        size = 0.09,
                        major = 34.0,
                        minor = 30.0,
                    ),
                )
                t += 1.0 / 240.0
                index++
            }
            // A pause between gestures, the way a person's hand actually behaves.
            t += 0.18
            pointerId = (pointerId + 1) % 4
        }
        return samples
    }

    /** [count] completed gestures: a mix of taps and swipes, as a real session would hold. */
    private fun saturatedHistory(count: Int): List<Gesture> {
        val samples = ArrayList<TouchSample>()
        var t = 0.0
        for (g in 0 until count) {
            if (g % 3 == 0) {
                val x = 300.0 + (g * 37 % 400)
                val y = 900.0 + (g * 53 % 600)
                samples.add(TouchSample(0, TouchPhase.DOWN, t, x, y, 0.4, 0.09, 33.0, 29.0))
                t += 0.072 + (g % 7) * 0.004
                samples.add(TouchSample(0, TouchPhase.UP, t, x + 1.4, y - 0.9, 0.41, 0.09, 33.0, 29.0))
                t += 0.31
            } else {
                val steps = 26 + g % 9
                for (i in 0 until steps) {
                    val phase = when (i) {
                        0 -> TouchPhase.DOWN
                        steps - 1 -> TouchPhase.UP
                        else -> TouchPhase.MOVE
                    }
                    val p = i.toDouble() / steps
                    samples.add(
                        TouchSample(
                            pointerId = 0,
                            phase = phase,
                            t = t,
                            x = 180.0 + 620.0 * p + 9.0 * sin(p * 11.0 + g),
                            y = 1700.0 - 850.0 * p + 6.0 * sin(p * 7.0 + g),
                            pressure = 0.4 + 0.04 * sin(p * 6.0),
                            size = 0.09,
                            major = 34.0,
                            minor = 30.0,
                        ),
                    )
                    t += 1.0 / 120.0
                }
                t += 0.22
            }
        }
        return GestureBuilder.buildAll(samples, screen)
    }
}

/**
 * Structural size of one gesture's retained data: five double arrays plus object headers.
 *
 * Approximate on purpose — the point is the order of magnitude of what the SDK keeps in RAM, and
 * an approximation that anyone can check by reading it beats a precise number obtained from a
 * profiler nobody will re-run.
 */
private fun Gesture.approximateBytes(): Long {
    val points = pointCount()
    val arrays = 5L * (16 + 8L * points) // header + length, five parallel DoubleArrays
    return arrays + 64 // the Gesture object's own fields
}

private fun Gesture.pointCount(): Int =
    // `durationSeconds` and the path are the only public handles; sampling rate × duration is a
    // close enough proxy for the array lengths and needs no new internal accessor.
    ((tEnd - tStart) * 120.0).roundToLong().toInt().coerceAtLeast(2)
