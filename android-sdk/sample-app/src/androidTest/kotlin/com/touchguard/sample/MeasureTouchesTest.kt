package com.touchguard.sample

import android.util.Log
import android.view.InputDevice
import android.view.MotionEvent
import androidx.test.ext.junit.rules.ActivityScenarioRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.Until
import com.touchguard.TouchGuard
import org.junit.Assert.assertNotNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The injected half of the measurement harness on Android — the twin of
 * `ios-sdk/ExampleApp/MeasureUITests/MeasureUITests.swift`.
 *
 * These tests measure and print. They assert almost nothing on purpose: the question they answer is
 * *what does the hardware report*, and an assertion would bake today's answer into a threshold
 * before anyone has looked at it. `docs/measurement-harness.md` explains which spec numbers depend
 * on the answers, and `tools/measure_android_touches.sh` is the one-command driver.
 *
 * ### Why UIAutomator, and why it is faithful
 *
 * Appium's Android driver is UiAutomator2, and `driver.find_element(...).click` bottoms out in
 * `UiAutomation.injectInputEvent` — the same call `UiDevice.click` and `adb shell input tap` make.
 * So the events injected here reach the app through the same path a real automation suite's do,
 * minus a WebDriver round trip; only the *intervals* differ, which is what the scripted pattern
 * exists to stand in for.
 *
 * ### Why it runs in the app's own process
 *
 * Unlike XCUITest, an instrumentation test lives in the process it is driving. That means the report
 * is read straight off [TouchTrace] and the verdict straight off `TouchGuard.debugSnapshot()` — no
 * scraping a label off the screen. It also means the trace can be reset from here, so each pattern
 * measures only its own taps.
 */
@RunWith(AndroidJUnit4::class)
class MeasureTouchesTest {

    @get:Rule
    val activity = ActivityScenarioRule(MainActivity::class.java)

    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val device: UiDevice = UiDevice.getInstance(instrumentation)

    /** Centre of the tap target, and its bounds, once Compose has laid it out. */
    private fun target(): android.graphics.Rect {
        val found = device.wait(Until.findObject(By.desc(TAP_TARGET)), 30_000)
        assertNotNull("the sample app's TAP TARGET never appeared", found)
        return found!!.visibleBounds
    }

    private fun begin(label: String) {
        target()
        TouchTrace.reset(label)
        TouchGuard.resetSession()
    }

    // ---- the four patterns ----

    /** `element.click` in Appium: same point, no explicit duration. */
    @Test
    fun twelveDefaultTaps() {
        val bounds = target()
        begin("uiautomator click x12")
        repeat(12) {
            device.click(bounds.centerX(), bounds.centerY())
            Thread.sleep(250)
        }
        emit("uiautomator click x12")
    }

    /** An explicit-duration press — `mobile: longClickGesture`, or a swipe that never moves. */
    @Test
    fun twelvePressesWithAFixedDuration() {
        val bounds = target()
        begin("uiautomator fixed-duration press x12")
        repeat(12) {
            // Start and end at the same point: DOWN, `steps` MOVEs at ~5 ms each, UP. The hold time
            // is therefore fixed by construction, which is exactly the §6.3 case.
            device.swipe(bounds.centerX(), bounds.centerY(), bounds.centerX(), bounds.centerY(), 20)
            Thread.sleep(250)
        }
        emit("uiautomator fixed-duration press x12")
    }

    /**
     * **The field case.** Every tap lands somewhere different and the intervals are driver
     * round-trip latency, so `repetition` and `coordinate` honestly read innocent and `timing` is
     * only half saturated. The one tell left is the hold time.
     */
    @Test
    fun twelveTapsAtDistinctCoordinatesWithIrregularSleeps() {
        val bounds = target()
        begin("distinct coordinates + irregular sleeps x12")
        val latency = longArrayOf(310, 144, 487, 203, 521, 179, 366, 255, 412, 198, 341, 287)
        for (i in 0 until 12) {
            val x = bounds.left + 12 + (bounds.width() - 24) * i / 11
            val y = bounds.top + 12 + (bounds.height() - 24) * (i % 3) / 2
            device.click(x, y)
            Thread.sleep(latency[i])
        }
        emit("distinct coordinates + irregular sleeps x12")
    }

    /**
     * What `adb shell input tap` produces, which is what the sample app's own playground text tells
     * people to try: a hand-built DOWN and UP injected back to back. `input` sets both event times
     * from the same `uptimeMillis` read, so the hold is as close to zero as the platform allows —
     * worth measuring separately, because a hold of exactly 0 across every tap is the degenerate end
     * of the §6.3 rule rather than a tight distribution.
     */
    @Test
    fun twelveHandBuiltTapsLikeAdbInput() {
        val bounds = target()
        begin("hand-built DOWN/UP x12 (adb input tap)")
        repeat(12) {
            val t = android.os.SystemClock.uptimeMillis()
            inject(MotionEvent.ACTION_DOWN, t, t, bounds.centerX().toFloat(), bounds.centerY().toFloat())
            inject(MotionEvent.ACTION_UP, t, t, bounds.centerX().toFloat(), bounds.centerY().toFloat())
            Thread.sleep(250)
        }
        emit("hand-built DOWN/UP x12 (adb input tap)")
    }

    private fun inject(action: Int, downTime: Long, eventTime: Long, x: Float, y: Float) {
        val event = MotionEvent.obtain(downTime, eventTime, action, x, y, 0)
        event.source = InputDevice.SOURCE_TOUCHSCREEN
        instrumentation.uiAutomation.injectInputEvent(event, true)
        event.recycle()
    }

    // ---- reporting ----

    /**
     * Prints the trace report and the SDK's verdict for it.
     *
     * To logcat under a single tag rather than to stdout: an instrumentation test's `println` does
     * not survive into `am instrument`'s output, and the driver script pulls these lines back with
     * `adb logcat`. The trace contains coordinates, which is why it is printed by this test and not
     * by the SDK — `Log.kt` keeps the SDK's own logging free of them.
     */
    private fun emit(label: String) {
        // The SDK analyses on its own throttle; give the last tap time to be folded in.
        Thread.sleep(1_000)
        val snapshot = TouchGuard.debugSnapshot()
        val lines = buildList {
            add("===== $label =====")
            addAll(TouchTrace.report().lines())
            if (snapshot == null) {
                add("verdict          (no analysis yet)")
            } else {
                add(
                    "verdict          ${snapshot.result.classification}" +
                        " score=${fmt(snapshot.result.automationScore)} raw=${fmt(snapshot.rawScore)}",
                )
                add(
                    "fixedHold        ${snapshot.decisiveFixedHold}" +
                        "   replay=${snapshot.decisiveReplay}  strong=${snapshot.strongSignalCount}",
                )
                for ((name, reading) in snapshot.signals) {
                    val value = reading.value
                    add(
                        "  " + name.padEnd(12) +
                            if (value == null) reading.availability.name.lowercase() else fmt(value),
                    )
                }
                snapshot.details["environment"]?.let { env ->
                    add("  environment detail " + env.entries.joinToString(" ") {
                        "${it.key}=${fmt(it.value)}"
                    })
                }
            }
            add("===== end $label =====")
        }
        for (line in lines) Log.i(TAG, line)
    }

    private fun fmt(v: Double): String = String.format("%.4f", v)

    private companion object {
        /** `tools/measure_android_touches.sh` greps logcat for exactly this tag. */
        const val TAG = "TGMEASURE"
    }
}
