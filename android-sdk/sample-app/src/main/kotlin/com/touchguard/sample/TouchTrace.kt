package com.touchguard.sample

import android.view.ActionMode
import android.view.InputDevice
import android.view.KeyEvent
import android.view.KeyboardShortcutGroup
import android.view.Menu
import android.view.MenuItem
import android.view.MotionEvent
import android.view.SearchEvent
import android.view.View
import android.view.Window
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import kotlin.math.hypot
import kotlin.math.sqrt

/**
 * A raw-sample recorder that exists only to answer a measurement question. The Kotlin twin of
 * `ios-sdk/ExampleApp/ExampleApp/TouchTrace.swift`, printing the same report lines so the two
 * platforms' numbers can be read side by side.
 *
 * The SDK deliberately does not log coordinates, pressure or contact size (`Log.kt`), and it should
 * not: logcat is readable to anyone with the device attached. But deciding whether injected input is
 * distinguishable from a finger by *contact shape* requires knowing what Android actually reports
 * for each, and that cannot be guessed — spec §5.5 forbids adding a signal on a hunch. The
 * `areaResolved` gate that shipped in model version 1.3.0 was measured on an iPhone; what this
 * records is the number that decides whether the same gate is live on Android hardware at all.
 *
 * It observes through the same public mechanism the SDK uses — a `Window.Callback` wrapper that
 * reads the event and always returns the delegate's answer — so it can neither consume a touch nor
 * change what the app underneath it sees. Nothing it records is transmitted or written to disk.
 */
object TouchTrace {

    private class Row(
        val pointer: Int,
        val phase: String,
        val t: Double,
        val x: Double,
        val y: Double,
        val pressure: Double,
        val size: Double,
        val major: Double,
        val minor: Double,
        val toolType: Int,
        val deviceId: Int,
    )

    private val lock = Any()
    private val rows = ArrayList<Row>()
    private var label = "unlabelled"
    private var attachedTo: Window? = null

    // ---- control ----

    /**
     * Wraps [window]'s callback. Called from `onCreate`, i.e. before the SDK's collector attaches on
     * resume, so the SDK ends up outermost and both see every event.
     */
    fun attach(window: Window) {
        synchronized(lock) {
            if (attachedTo === window) return
            val existing = window.callback ?: return
            window.callback = TraceCallback(existing) { event -> record(event) }
            attachedTo = window
        }
    }

    fun reset(label: String) {
        synchronized(lock) {
            rows.clear()
            this.label = label
        }
    }

    /** Every sample in the event, historical ones included — see [record]'s note. */
    private fun record(event: MotionEvent) {
        val phase = when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> "DOWN"
            MotionEvent.ACTION_MOVE -> "MOVE"
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> "UP"
            MotionEvent.ACTION_CANCEL -> "CANCEL"
            else -> return
        }

        synchronized(lock) {
            if (phase == "MOVE") {
                // Android coalesces moves: one ACTION_MOVE can carry several earlier positions.
                // `MotionEventReader` reads them, so a trace that dropped them would report a
                // sampling rate the SDK never saw — and "samples per tap" is one of the numbers
                // this whole exercise exists to compare.
                for (h in 0 until event.historySize) {
                    for (p in 0 until event.pointerCount) {
                        rows.add(
                            Row(
                                pointer = event.getPointerId(p),
                                phase = "MOVE",
                                t = event.getHistoricalEventTime(h) / 1000.0,
                                x = event.getHistoricalX(p, h).toDouble(),
                                y = event.getHistoricalY(p, h).toDouble(),
                                pressure = event.getHistoricalPressure(p, h).toDouble(),
                                size = event.getHistoricalSize(p, h).toDouble(),
                                major = event.getHistoricalTouchMajor(p, h).toDouble(),
                                minor = event.getHistoricalTouchMinor(p, h).toDouble(),
                                toolType = event.getToolType(p),
                                deviceId = event.deviceId,
                            ),
                        )
                    }
                }
                for (p in 0 until event.pointerCount) rows.add(row(event, p, "MOVE"))
                return
            }
            val index = when (event.actionMasked) {
                MotionEvent.ACTION_DOWN, MotionEvent.ACTION_CANCEL -> 0
                else -> event.actionIndex
            }
            if (index < event.pointerCount) rows.add(row(event, index, phase))
        }
    }

    private fun row(event: MotionEvent, index: Int, phase: String) = Row(
        pointer = event.getPointerId(index),
        phase = phase,
        t = event.eventTime / 1000.0,
        x = event.getX(index).toDouble(),
        y = event.getY(index).toDouble(),
        pressure = event.getPressure(index).toDouble(),
        size = event.getSize(index).toDouble(),
        major = event.getTouchMajor(index).toDouble(),
        minor = event.getTouchMinor(index).toDouble(),
        toolType = event.getToolType(index),
        deviceId = event.deviceId,
    )

    // ---- reporting ----

    /** One gesture: everything between a DOWN and its UP on the same pointer. */
    private class Contact {
        val rows = ArrayList<Row>()
        val hold: Double get() = (rows.lastOrNull()?.t ?: 0.0) - (rows.firstOrNull()?.t ?: 0.0)
        val travel: Double
            get() {
                var total = 0.0
                for (i in 1 until rows.size) {
                    total += hypot(rows[i].x - rows[i - 1].x, rows[i].y - rows[i - 1].y)
                }
                return total
            }
    }

    private fun contacts(): List<Contact> {
        val snapshot = synchronized(lock) { ArrayList(rows) }
        val open = LinkedHashMap<Int, Contact>()
        val done = ArrayList<Contact>()
        for (r in snapshot) {
            when (r.phase) {
                "DOWN" -> open[r.pointer] = Contact().also { it.rows.add(r) }
                "MOVE" -> open[r.pointer]?.rows?.add(r)
                else -> open.remove(r.pointer)?.let { it.rows.add(r); done.add(it) }
            }
        }
        return done
    }

    /**
     * The whole point of the exercise. Every number here is one the detection spec either uses or
     * was considered for use, and none of it is transmitted anywhere.
     */
    fun report(): String {
        val (name, total) = synchronized(lock) { label to rows.size }
        val all = contacts()
        // A tap for this purpose is a contact that stayed put; a swipe's hold time is not comparable.
        // 12 px rather than iOS's 12 pt: this is a raw-pixel screen, and the threshold only has to
        // separate "did not move" from "dragged".
        val taps = all.filter { it.travel < 12.0 }

        val out = ArrayList<String>()
        out.add("label            $name")
        out.add("samples          $total")
        out.add("contacts         ${all.size}  (taps ${taps.size})")

        val holds = taps.map { it.hold }
        if (holds.size >= 2) {
            val mean = holds.sum() / holds.size
            val sd = sqrt(holds.sumOf { (it - mean) * (it - mean) } / holds.size)
            out.add(f("hold mean        %.6f s", mean))
            out.add(f("hold sd          %.6f s", sd))
            out.add(f("hold durationCv  %.4f   (spec 6.3 fires at <= 0.02)", if (mean > 0) sd / mean else 0.0))
            out.add("holds            " + holds.joinToString(" ") { f("%.6f", it) })
            // Consecutive differences expose the reporting grid: `eventTime` is a millisecond clock,
            // so no difference can be smaller than 0.001 s — which is itself worth seeing, because a
            // hold time quantized to 1 ms is a hold time that can read perfectly flat by accident.
            val sorted = holds.sorted()
            val gaps = (1 until sorted.size).map { sorted[it] - sorted[it - 1] }.filter { it > 1e-9 }
            val smallest = gaps.minOrNull()
            out.add(
                if (smallest == null) "smallest hold Δ  0  (every hold identical to the millisecond)"
                else f("smallest hold Δ  %.6f s  (1/Δ = %.1f Hz)", smallest, 1.0 / smallest),
            )
        }

        val counts = taps.map { it.rows.size }
        if (counts.isNotEmpty()) {
            out.add("samples per tap  " + counts.joinToString(" "))
            out.add("taps with a MOVE ${counts.count { it > 2 }} of ${counts.size}")
        }

        // Contact size. `getTouchMajor` is the Android side of the `areaCv` sub-feature and of the
        // `areaResolved` gate. A NaN or negative value is "unknown" rather than a measurement —
        // which is why `MotionEventReader.present` maps it to NaN — so it must not be averaged in as
        // if it were a tiny contact patch. Unlike UIKit, 0.0 here is a real reading on some devices,
        // so it is kept.
        val majors = all.flatMap { c -> c.rows.map { it.major } }.filter { !it.isNaN() && it >= 0.0 }
        val samples = all.sumOf { it.rows.size }
        out.add("major samples    ${majors.size} reported of $samples (NaN excluded)")
        if (majors.isNotEmpty()) {
            val mean = majors.sum() / majors.size
            val sd = sqrt(majors.sumOf { (it - mean) * (it - mean) } / majors.size)
            out.add(
                f(
                    "touchMajor       min %.3f  max %.3f  mean %.3f  cv %.4f",
                    majors.min(), majors.max(), mean, if (mean > 0) sd / mean else 0.0,
                ),
            )
            val perTap = taps.map { c -> c.rows.count { !it.major.isNaN() && it.major >= 0.0 } }
            out.add("majors per tap   " + perTap.joinToString(" ") + "   (spec 5.5 areaFlat needs >= 3)")

            // The inputs to the `areaResolved` gate, reported rather than the gate's verdict: the
            // step size the hardware actually reports on, and how many of those steps this session
            // spanned. §5.5 admits `areaFlat` as evidence only from five resolvable steps up.
            val distinct = majors.distinct().sorted()
            val quantum = (1 until distinct.size)
                .map { distinct[it] - distinct[it - 1] }.filter { it > 0.0 }.minOrNull()
            out.add("distinct majors  ${distinct.size}")
            if (quantum != null) {
                val steps = (distinct.last() - distinct.first()) / quantum
                out.add(f("major quantum    %.4f  → span %.2f steps  (5.5 needs >= 4)", quantum, steps))
            } else {
                out.add("major quantum    —  (one value all session, span 0 steps)")
            }
        }

        val pressures = all.flatMap { c -> c.rows.map { it.pressure } }.filter { !it.isNaN() }
        if (pressures.isNotEmpty()) {
            val mean = pressures.sum() / pressures.size
            val sd = sqrt(pressures.sumOf { (it - mean) * (it - mean) } / pressures.size)
            out.add(
                f(
                    "pressure         min %.4f  max %.4f  cv %.4f",
                    pressures.min(), pressures.max(), if (mean > 0) sd / mean else 0.0,
                ),
            )
        }

        // What the *hardware* claims it can report, straight off the InputDevice. `fuzz` is Android's
        // answer to `majorRadiusTolerance`, and `resolution` is the closest thing to a declared
        // quantum. A device whose pressure range is 0…1 with fuzz 0 and a constant 1.0 reading has
        // no pressure sensor at all, and §5.5 must not read that as flat pressure.
        all.firstOrNull()?.rows?.firstOrNull()?.deviceId?.let { id ->
            val input = InputDevice.getDevice(id)
            out.add("inputDevice      ${input?.name ?: "unknown"} (id $id)")
            out.add("  pressure axis  " + axis(input, MotionEvent.AXIS_PRESSURE))
            out.add("  touchMajor ax  " + axis(input, MotionEvent.AXIS_TOUCH_MAJOR))
            out.add("  size axis      " + axis(input, MotionEvent.AXIS_SIZE))
        }
        val tools = all.flatMap { c -> c.rows.map { it.toolType } }.groupingBy { it }.eachCount()
        out.add("toolType         " + tools.entries.joinToString(" ") { "${toolName(it.key)}=${it.value}" })

        return out.joinToString("\n")
    }

    private fun axis(input: InputDevice?, axis: Int): String {
        val range = input?.getMotionRange(axis) ?: return "absent (device reports no such axis)"
        return f("min %.4f  max %.4f  fuzz %.4f  resolution %.4f",
            range.min.toDouble(), range.max.toDouble(), range.fuzz.toDouble(), range.resolution.toDouble())
    }

    private fun toolName(raw: Int): String = when (raw) {
        MotionEvent.TOOL_TYPE_FINGER -> "FINGER"
        MotionEvent.TOOL_TYPE_STYLUS -> "STYLUS"
        MotionEvent.TOOL_TYPE_MOUSE -> "MOUSE"
        MotionEvent.TOOL_TYPE_ERASER -> "ERASER"
        else -> "UNKNOWN"
    }

    private fun f(format: String, vararg args: Any): String = String.format(format, *args)
}

/**
 * Passive in the same sense as the SDK's `WindowCallbackWrapper`: it reads the event, discards its
 * own result, and returns whatever the delegate returned. Every other method forwards untouched, so
 * nothing about the host's menus, action modes or key handling changes by being observed.
 */
private class TraceCallback(
    private val delegate: Window.Callback,
    private val observer: (MotionEvent) -> Unit,
) : Window.Callback {

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        try {
            observer(event)
        } catch (t: Throwable) {
            android.util.Log.w("TouchTrace", "trace failed; dispatch continues", t)
        }
        return delegate.dispatchTouchEvent(event)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean = delegate.dispatchKeyEvent(event)
    override fun dispatchKeyShortcutEvent(event: KeyEvent): Boolean =
        delegate.dispatchKeyShortcutEvent(event)
    override fun dispatchTrackballEvent(event: MotionEvent): Boolean =
        delegate.dispatchTrackballEvent(event)
    override fun dispatchGenericMotionEvent(event: MotionEvent): Boolean =
        delegate.dispatchGenericMotionEvent(event)
    override fun dispatchPopulateAccessibilityEvent(event: AccessibilityEvent): Boolean =
        delegate.dispatchPopulateAccessibilityEvent(event)
    override fun onCreatePanelView(featureId: Int): View? = delegate.onCreatePanelView(featureId)
    override fun onCreatePanelMenu(featureId: Int, menu: Menu): Boolean =
        delegate.onCreatePanelMenu(featureId, menu)
    override fun onPreparePanel(featureId: Int, view: View?, menu: Menu): Boolean =
        delegate.onPreparePanel(featureId, view, menu)
    override fun onMenuOpened(featureId: Int, menu: Menu): Boolean =
        delegate.onMenuOpened(featureId, menu)
    override fun onMenuItemSelected(featureId: Int, item: MenuItem): Boolean =
        delegate.onMenuItemSelected(featureId, item)
    override fun onWindowAttributesChanged(attrs: WindowManager.LayoutParams?) {
        delegate.onWindowAttributesChanged(attrs)
    }
    override fun onContentChanged() = delegate.onContentChanged()
    override fun onWindowFocusChanged(hasFocus: Boolean) = delegate.onWindowFocusChanged(hasFocus)
    override fun onAttachedToWindow() = delegate.onAttachedToWindow()
    override fun onDetachedFromWindow() = delegate.onDetachedFromWindow()
    override fun onPanelClosed(featureId: Int, menu: Menu) = delegate.onPanelClosed(featureId, menu)
    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onSearchRequested(): Boolean = delegate.onSearchRequested()
    override fun onSearchRequested(searchEvent: SearchEvent?): Boolean =
        delegate.onSearchRequested(searchEvent)
    override fun onWindowStartingActionMode(callback: ActionMode.Callback?): ActionMode? =
        delegate.onWindowStartingActionMode(callback)
    override fun onWindowStartingActionMode(
        callback: ActionMode.Callback?,
        type: Int,
    ): ActionMode? = delegate.onWindowStartingActionMode(callback, type)
    override fun onActionModeStarted(mode: ActionMode?) = delegate.onActionModeStarted(mode)
    override fun onActionModeFinished(mode: ActionMode?) = delegate.onActionModeFinished(mode)
    override fun onProvideKeyboardShortcuts(
        data: MutableList<KeyboardShortcutGroup>?,
        menu: Menu?,
        deviceId: Int,
    ) = delegate.onProvideKeyboardShortcuts(data, menu, deviceId)
    // A default method since API 26; forwarded rather than swallowed, for the same reason the SDK's
    // own wrapper forwards it.
    @Suppress("NewApi")
    override fun onPointerCaptureChanged(hasCapture: Boolean) =
        delegate.onPointerCaptureChanged(hasCapture)
}
