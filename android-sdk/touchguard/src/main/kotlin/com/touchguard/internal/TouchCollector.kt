package com.touchguard.internal

import android.app.Activity
import android.app.Application
import android.os.Bundle
import android.view.MotionEvent
import com.touchguard.core.Gesture
import com.touchguard.core.GestureBuilder
import com.touchguard.core.ScreenGeometry
import com.touchguard.core.TouchSample
import java.util.WeakHashMap

/**
 * Observes every touch in the app without the host writing a line of code.
 *
 * Mechanism: `ActivityLifecycleCallbacks` gives a handle on each activity as it is created, and
 * each activity's window callback is wrapped ([WindowCallbackWrapper]) to observe touch dispatch.
 * Nothing is consumed, nothing is mutated, and unwrapping on stop restores the original callback.
 *
 * What happens on the UI thread is deliberately tiny: convert the event to samples, feed the
 * gesture builder (list appends, O(1) per sample), and hand completed gestures to the history
 * buffer. Signal computation — resampling, pairwise similarity, entropy — happens on a background
 * dispatcher, because doing it here would drop frames during exactly the fast scrolling the SDK is
 * meant to measure.
 *
 * The builder is confined to the UI thread, which is where all touch dispatch arrives, so it needs
 * no lock; only the history buffer it writes into is synchronized.
 */
internal class TouchCollector(
    private val application: Application,
    private val history: GestureHistory,
    private val sessions: SessionManager,
    private val devices: DeviceInfoProvider,
    private val clock: Clock,
    private val onGesture: (Gesture) -> Unit,
) {

    private var builder: GestureBuilder = GestureBuilder(currentGeometry())

    /**
     * Session-relative time origin on the monotonic clock. Reset whenever the session rotates so
     * timestamps stay small and comparable across platforms; the engine only ever sees deltas.
     */
    private var timeOrigin: Long = clock.uptimeMillis()

    /** Weak, so a wrapped activity that leaks elsewhere is not held alive by the SDK. */
    private val wrapped = WeakHashMap<Activity, WindowCallbackWrapper>()

    @Volatile
    private var running = false

    private val lifecycle = object : Application.ActivityLifecycleCallbacks {
        override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {
            attach(activity)
        }

        override fun onActivityStarted(activity: Activity) {
            attach(activity)
        }

        override fun onActivityResumed(activity: Activity) {
            attach(activity)
        }

        override fun onActivityPaused(activity: Activity) = Unit

        override fun onActivityStopped(activity: Activity) = Unit

        override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit

        override fun onActivityDestroyed(activity: Activity) {
            detach(activity)
        }
    }

    fun start() {
        if (running) return
        running = true
        // Screen dimensions can change between runs (fold, rotation, split screen), so geometry
        // and the time origin are both re-read here rather than assumed from construction.
        devices.invalidate()
        builder = GestureBuilder(currentGeometry())
        timeOrigin = clock.uptimeMillis()
        application.registerActivityLifecycleCallbacks(lifecycle)
        Log.d("collector started")
    }

    fun stop() {
        if (!running) return
        running = false
        application.unregisterActivityLifecycleCallbacks(lifecycle)
        for (activity in wrapped.keys.toList()) detach(activity)
        Log.d("collector stopped")
    }

    /**
     * Called on session rotation: rebuild the segmenter and restart the clock.
     *
     * A half-open gesture from the previous session is dropped rather than carried across, since
     * attributing part of one person's gesture to the next session's evidence would be wrong.
     */
    fun onSessionRotated() {
        builder = GestureBuilder(currentGeometry())
        timeOrigin = clock.uptimeMillis()
    }

    /** Re-read geometry after a configuration change; u-space depends on the screen diagonal. */
    fun onConfigurationChanged() {
        devices.invalidate()
        builder = GestureBuilder(currentGeometry())
    }

    private fun currentGeometry(): ScreenGeometry {
        val size = devices.screenSize()
        // Zero means "unknown", and the engine then reports the spatial signals UNAVAILABLE rather
        // than inventing a diagonal. Absence must never look like guilt.
        return if (size == null) ScreenGeometry(0, 0) else ScreenGeometry(size.first, size.second)
    }

    private fun attach(activity: Activity) {
        if (!running) return
        try {
            val window = activity.window ?: return
            val existing = window.callback ?: return
            if (existing is WindowCallbackWrapper) return
            if (wrapped.containsKey(activity)) return
            val wrapper = WindowCallbackWrapper(existing) { event -> observe(event) }
            window.callback = wrapper
            wrapped[activity] = wrapper
        } catch (t: Throwable) {
            Log.w("could not observe ${activity.javaClass.simpleName}", t)
        }
    }

    private fun detach(activity: Activity) {
        try {
            val wrapper = wrapped.remove(activity) ?: return
            val window = activity.window ?: return
            // Only unwrap if we are still the outermost callback. If another library wrapped us
            // afterwards, replacing the chain would unregister that library instead.
            if (window.callback === wrapper) {
                window.callback = wrapper.delegate
            }
        } catch (t: Throwable) {
            Log.w("could not stop observing ${activity.javaClass.simpleName}", t)
        }
    }

    /** UI thread. Keep this cheap. */
    private fun observe(event: MotionEvent) {
        if (!running) return
        // Rotate the session *before* the samples land, so a touch after a long idle gap opens the
        // new session rather than closing out the stale one.
        if (sessions.noteActivity()) onSessionRotated()

        MotionEventReader.read(event, timeOrigin) { sample -> accept(sample) }
    }

    private fun accept(sample: TouchSample) {
        history.noteSample()
        val gesture = builder.add(sample)
        if (gesture != null) {
            history.add(gesture)
            onGesture(gesture)
        }
    }
}
