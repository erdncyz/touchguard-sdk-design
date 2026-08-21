package com.touchguard.internal

import android.os.Build
import android.view.MotionEvent
import com.touchguard.core.ToolType
import com.touchguard.core.TouchPhase
import com.touchguard.core.TouchSample

/**
 * Translates a `MotionEvent` into platform-neutral [TouchSample]s.
 *
 * This runs on the UI thread inside touch dispatch, so it does the minimum: read fields, emit
 * samples through a callback, allocate nothing but the sample objects themselves. No lists are
 * built, no intermediate collections, no string work. All analysis happens elsewhere.
 *
 * Design notes that are easy to get wrong:
 *  - **Screen coordinates, not view coordinates.** A window can be offset (dialogs, split screen,
 *    a translated container), and a coordinate that shifts with the view would make two identical
 *    physical gestures look different. Raw coordinates are used throughout.
 *  - **Historical samples are included.** Android coalesces moves: at 240 Hz input with a 60 Hz
 *    frame, one `ACTION_MOVE` can carry three earlier positions. Dropping them would thin every
 *    path by 3–4× and make human swipes look sparsely sampled — which is exactly what the
 *    trajectory signal reads as scripted. `getHistorical*` recovers the real sampling rate.
 *  - **Absent values stay absent.** A device with no pressure sensor reports a constant 1.0, and
 *    that constant is indistinguishable from an injected event; the difference between "no sensor"
 *    and "pressure was 1.0" is carried by NaN, never by a substituted default.
 */
internal object MotionEventReader {

    /**
     * @param onSample invoked once per (pointer, position) pair, in time order.
     */
    inline fun read(event: MotionEvent, sessionStartUptimeMillis: Long, onSample: (TouchSample) -> Unit) {
        val action = event.actionMasked
        val phase = when (action) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> TouchPhase.DOWN
            MotionEvent.ACTION_MOVE -> TouchPhase.MOVE
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> TouchPhase.UP
            MotionEvent.ACTION_CANCEL -> TouchPhase.CANCEL
            // ACTION_SCROLL, ACTION_HOVER_*, ACTION_BUTTON_* and friends are not touches on the
            // screen and carry no behavioral information about a finger. Ignored outright.
            else -> return
        }

        if (phase == TouchPhase.MOVE) {
            // Historical positions first: they happened before the current one.
            val historySize = event.historySize
            val pointerCount = event.pointerCount
            for (h in 0 until historySize) {
                val t = seconds(event.getHistoricalEventTime(h), sessionStartUptimeMillis)
                for (p in 0 until pointerCount) {
                    onSample(
                        TouchSample(
                            pointerId = event.getPointerId(p),
                            phase = TouchPhase.MOVE,
                            t = t,
                            x = rawX(event, p, event.getHistoricalX(p, h)),
                            y = rawY(event, p, event.getHistoricalY(p, h)),
                            pressure = present(event.getHistoricalPressure(p, h)),
                            size = present(event.getHistoricalSize(p, h)),
                            major = present(event.getHistoricalTouchMajor(p, h)),
                            minor = present(event.getHistoricalTouchMinor(p, h)),
                            toolType = toolType(event.getToolType(p)),
                        ),
                    )
                }
            }
            val t = seconds(event.eventTime, sessionStartUptimeMillis)
            for (p in 0 until pointerCount) {
                onSample(sampleAt(event, p, TouchPhase.MOVE, t))
            }
            return
        }

        // DOWN, UP and CANCEL concern exactly one pointer: the one named by the action index.
        // Emitting all pointers here would fabricate duplicate downs for fingers already tracked.
        val index = if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_CANCEL) {
            0
        } else {
            event.actionIndex
        }
        if (index >= event.pointerCount) return
        onSample(sampleAt(event, index, phase, seconds(event.eventTime, sessionStartUptimeMillis)))
    }

    @PublishedApi
    internal fun sampleAt(
        event: MotionEvent,
        pointerIndex: Int,
        phase: TouchPhase,
        t: Double,
    ): TouchSample = TouchSample(
        pointerId = event.getPointerId(pointerIndex),
        phase = phase,
        t = t,
        x = rawX(event, pointerIndex, event.getX(pointerIndex)),
        y = rawY(event, pointerIndex, event.getY(pointerIndex)),
        pressure = present(event.getPressure(pointerIndex)),
        size = present(event.getSize(pointerIndex)),
        major = present(event.getTouchMajor(pointerIndex)),
        minor = present(event.getTouchMinor(pointerIndex)),
        toolType = toolType(event.getToolType(pointerIndex)),
    )

    /** Monotonic seconds since session start. `eventTime` is on the `uptimeMillis` clock. */
    @PublishedApi
    internal fun seconds(eventTimeMillis: Long, sessionStartUptimeMillis: Long): Double =
        (eventTimeMillis - sessionStartUptimeMillis) / 1000.0

    /**
     * Window-local x converted to screen x.
     *
     * API 29+ exposes per-pointer raw coordinates directly. Below that, only pointer 0 has them,
     * so the window offset is derived from pointer 0 and applied to the rest — correct because
     * every pointer in one event shares the same window.
     */
    @PublishedApi
    internal fun rawX(event: MotionEvent, pointerIndex: Int, localX: Float): Double {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            event.getRawX(pointerIndex).toDouble()
        } else {
            (localX + (event.rawX - event.x)).toDouble()
        }
    }

    @PublishedApi
    internal fun rawY(event: MotionEvent, pointerIndex: Int, localY: Float): Double {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            event.getRawY(pointerIndex).toDouble()
        } else {
            (localY + (event.rawY - event.y)).toDouble()
        }
    }

    /** NaN for anything the platform could not really measure. Absence must stay visible. */
    @PublishedApi
    internal fun present(v: Float): Double {
        if (v.isNaN() || v < 0f) return Double.NaN
        return v.toDouble()
    }

    @PublishedApi
    internal fun toolType(raw: Int): ToolType = when (raw) {
        MotionEvent.TOOL_TYPE_FINGER -> ToolType.FINGER
        MotionEvent.TOOL_TYPE_STYLUS, MotionEvent.TOOL_TYPE_ERASER -> ToolType.STYLUS
        MotionEvent.TOOL_TYPE_MOUSE -> ToolType.MOUSE
        else -> ToolType.UNKNOWN
    }
}
