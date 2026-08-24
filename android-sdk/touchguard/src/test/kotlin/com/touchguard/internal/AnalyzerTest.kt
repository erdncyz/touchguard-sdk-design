package com.touchguard.internal

import com.touchguard.core.DetectionConfig
import com.touchguard.core.GestureBuilder
import com.touchguard.core.ScreenGeometry
import com.touchguard.core.TouchClassification
import com.touchguard.core.TouchPhase
import com.touchguard.core.TouchSample
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private class StepClock(var uptime: Long = 0L) : Clock {
    override fun uptimeMillis(): Long = uptime
    override fun epochMillis(): Long = 1_700_000_000_000L + uptime
}

/**
 * The analysis layer between the collector and the engine: throttling, caching, and the promise
 * that an engine failure degrades instead of propagating.
 */
class AnalyzerTest {

    private val screen = ScreenGeometry(1440, 3120)

    /**
     * A metronomic auto-clicker: identical interval, identical position, identical duration.
     * Built through the real gesture builder, exactly as the collector would.
     */
    private fun fixedTaps(count: Int) = GestureBuilder.buildAll(
        buildList {
            var t = 1.0
            repeat(count) {
                add(TouchSample(0, TouchPhase.DOWN, t, 720.0, 1600.0, pressure = 1.0, major = 5.0))
                add(TouchSample(0, TouchPhase.UP, t + 0.05, 720.0, 1600.0, pressure = 1.0, major = 5.0))
                t += 0.25
            }
        },
        screen,
    )

    /**
     * An Appium/UIAutomator-style suite: every tap lands on a different control and the intervals
     * are driver round-trip latency, so `repetition` and `coordinate` honestly read innocent and
     * `timing` is only half-saturated. The one tell is the hold time, identical to the microsecond.
     */
    private fun scriptedTaps(count: Int): List<com.touchguard.core.Gesture> {
        val latency = doubleArrayOf(3.10, 1.44, 4.87, 2.03, 5.21, 1.79, 3.66, 2.55, 4.12, 1.98, 3.41, 2.87)
        return GestureBuilder.buildAll(
            buildList {
                var t = 1.0
                for (i in 0 until count) {
                    val x = 160.0 + ((i * 173) % 1120)
                    val y = 420.0 + ((i * 397) % 2280)
                    add(TouchSample(0, TouchPhase.DOWN, t, x, y))
                    add(TouchSample(0, TouchPhase.UP, t + 0.1, x, y))
                    t += 0.1 + latency[i % latency.size]
                }
            },
            screen,
        )
    }

    @Test
    fun `the throttle admits the first run and then holds off`() {
        val clock = StepClock()
        val analyzer = Analyzer(GestureHistory(100), clock)

        assertTrue("the first analysis must not be throttled", analyzer.isDue(250))
        analyzer.evaluateNow(screen, DetectionConfig(), false)

        clock.uptime += 100
        assertTrue("100 ms after a run, another run is not yet worthwhile", !analyzer.isDue(250))

        clock.uptime += 200
        assertTrue("past the interval, a fresh run is due", analyzer.isDue(250))
    }

    @Test
    fun `a fixed-interval fixed-position tapper is classified as automation`() {
        val history = GestureHistory(100)
        fixedTaps(24).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, DetectionConfig(), accessibilityActive = false)

        assertNotNull(result)
        assertEquals(TouchClassification.AUTOMATION, result!!.classification)
        assertTrue("expected corroborating signals, got ${result.strongSignalCount}",
            result.strongSignalCount >= 2)
        assertEquals(24, result.gestureCount)
    }

    @Test
    fun `the same input with accessibility active is not called automation`() {

        val history = GestureHistory(100)
        fixedTaps(24).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, DetectionConfig(), accessibilityActive = true)

        assertNotNull(result)
        assertNotEquals(TouchClassification.AUTOMATION, result!!.classification)
        assertTrue(result.accessibilityActive)
    }

    /** The section 6.3 override, and the reason it exists: the weighted mean gets this case wrong. */
    @Test
    fun `machine-uniform tap hold is decisive on its own`() {
        val history = GestureHistory(100)
        scriptedTaps(12).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, DetectionConfig(), accessibilityActive = false)!!

        assertEquals(TouchClassification.AUTOMATION, result.classification)
        assertTrue(result.decisiveFixedHold)
        assertTrue(
            "the point of the override is that no signal is even strong here -- if this starts " +
                "passing the corroboration gate, the scenario has drifted and stopped testing 6.3",
            result.strongSignalCount < 2,
        )
        assertTrue(
            "and the graded score must still read human, or the override is not what caught it",
            result.rawScore < DetectionConfig().humanThreshold,
        )
    }

    /**
     * The load-bearing exclusion. An assistive service holds every tap for an identical time too --
     * `fp-accessibility-user` measures `durationCv = 0.0000` -- so the override's premise ("no hand
     * does this") is measurably false there. Damping confidence alone is not enough: the *score*
     * must not read 0.90, because host apps read `automationScore` directly.
     */
    @Test
    fun `the fixed-hold override does not fire with accessibility active`() {
        val history = GestureHistory(100)
        scriptedTaps(24).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, DetectionConfig(), accessibilityActive = true)!!

        assertTrue(!result.decisiveFixedHold)
        assertNotEquals(TouchClassification.AUTOMATION, result.classification)
        assertTrue(
            "an assistive user must not be handed a 0.90 score, whatever the classification says",
            result.automationScore < DetectionConfig().decisiveScoreFloor,
        )
    }

    /**
     * Eight is not decoration: at four taps a human can reach `durationCv = 0.035`, only 1.75x
     * above the 0.02 threshold. The count is where the human floor clears it by ~6x.
     */
    @Test
    fun `the fixed-hold override needs enough taps to rule out coincidence`() {
        val config = DetectionConfig()
        val history = GestureHistory(100)
        scriptedTaps(config.decisiveMinTapDurations - 1).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, config, accessibilityActive = false)!!

        assertTrue(!result.decisiveFixedHold)
        assertNotEquals(TouchClassification.AUTOMATION, result.classification)
    }

    @Test
    fun `too few gestures yields UNKNOWN rather than a guess`() {
        val history = GestureHistory(100)
        fixedTaps(2).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val result = analyzer.evaluateNow(screen, DetectionConfig(), false)
        assertEquals(TouchClassification.UNKNOWN, result!!.classification)
    }

    @Test
    fun `an unknown screen size does not raise risk`() {

        val history = GestureHistory(100)
        fixedTaps(24).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        val withScreen = analyzer.evaluateNow(screen, DetectionConfig(), false)!!
        val without = analyzer.evaluateNow(ScreenGeometry(0, 0), DetectionConfig(), false)!!

        assertTrue(
            "losing the screen must not increase the score " +
                "(${withScreen.automationScore} -> ${without.automationScore})",
            without.automationScore <= withScreen.automationScore + 1e-9,
        )
    }

    @Test
    fun `the latest result is cached and reset clears it`() {
        val history = GestureHistory(100)
        fixedTaps(24).forEach { history.add(it) }
        val analyzer = Analyzer(history, StepClock())

        assertNull("nothing analyzed yet", analyzer.latest)
        analyzer.evaluateNow(screen, DetectionConfig(), false)
        assertNotNull(analyzer.latest)

        analyzer.reset()
        assertNull("a session rotation must leave no cached verdict", analyzer.latest)
        assertTrue("and the throttle must not block the next session's first run", analyzer.isDue(250))
    }

    @Test
    fun `an empty history analyzes to UNKNOWN without throwing`() {
        val analyzer = Analyzer(GestureHistory(100), StepClock())
        val result = analyzer.evaluateNow(screen, DetectionConfig(), false)
        assertEquals(TouchClassification.UNKNOWN, result!!.classification)
        assertEquals(0, result.gestureCount)
    }

    @Test
    fun `an invalid configuration degrades to defaults instead of throwing`() {
        val broken = DetectionConfig(
            minimumGestures = -5,
            humanThreshold = 0.9,
            automationThreshold = 0.1,
            minimumConfidence = 42.0,
        )
        val (fixed, problems) = broken.validated()

        assertTrue("the violations must be reported, not swallowed", problems.size >= 3)
        assertEquals(3, fixed.minimumGestures)
        assertEquals(0.30, fixed.humanThreshold, 0.0)
        assertEquals(0.75, fixed.automationThreshold, 0.0)
        assertEquals(0.50, fixed.minimumConfidence, 0.0)

        val history = GestureHistory(100)
        fixedTaps(24).forEach { history.add(it) }
        val result = Analyzer(history, StepClock()).evaluateNow(screen, fixed, false)
        assertEquals(TouchClassification.AUTOMATION, result!!.classification)
    }
}
