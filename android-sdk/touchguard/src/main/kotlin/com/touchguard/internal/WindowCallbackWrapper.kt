package com.touchguard.internal

import android.view.ActionMode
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

/**
 * A `Window.Callback` that observes touch dispatch and forwards everything else untouched.
 *
 * This is how TouchGuard needs no code in the host's activities. It is also the riskiest thing in
 * the SDK, because a window callback sits on the path of every input event in the app, so the
 * rules here are absolute:
 *
 *  1. **Every method delegates.** Any method left unforwarded would silently break a host
 *     feature — a missing `onCreatePanelMenu` loses the options menu, a missing
 *     `onWindowStartingActionMode` loses text selection. That is why this class is tediously
 *     complete rather than clever.
 *  2. **The event is never consumed.** [dispatchTouchEvent] returns the delegate's answer, always.
 *     The observer's return value is discarded.
 *  3. **The observer cannot break dispatch.** It runs inside a catch-all before delegation. If the
 *     SDK throws, the touch still reaches the app.
 *  4. **The event is not mutated.** Only reads. The delegate receives the object as it arrived.
 *
 * Observing before delegating is deliberate: a delegate may offset or transform the event during
 * its own dispatch, and reading afterwards could observe a modified object.
 */
internal class WindowCallbackWrapper(
    val delegate: Window.Callback,
    private val observer: (MotionEvent) -> Unit,
) : Window.Callback {

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        try {
            observer(event)
        } catch (t: Throwable) {
            // Rule 3. An SDK defect must never turn into an unresponsive app.
            Log.w("touch observation failed; dispatch continues", t)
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

    override fun onContentChanged() {
        delegate.onContentChanged()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        delegate.onWindowFocusChanged(hasFocus)
    }

    override fun onAttachedToWindow() {
        delegate.onAttachedToWindow()
    }

    override fun onDetachedFromWindow() {
        delegate.onDetachedFromWindow()
    }

    override fun onPanelClosed(featureId: Int, menu: Menu) {
        delegate.onPanelClosed(featureId, menu)
    }

    override fun onSearchRequested(): Boolean = delegate.onSearchRequested()

    override fun onSearchRequested(searchEvent: SearchEvent?): Boolean =
        delegate.onSearchRequested(searchEvent)

    override fun onWindowStartingActionMode(callback: ActionMode.Callback?): ActionMode? =
        delegate.onWindowStartingActionMode(callback)

    override fun onWindowStartingActionMode(
        callback: ActionMode.Callback?,
        type: Int,
    ): ActionMode? = delegate.onWindowStartingActionMode(callback, type)

    override fun onActionModeStarted(mode: ActionMode?) {
        delegate.onActionModeStarted(mode)
    }

    override fun onActionModeFinished(mode: ActionMode?) {
        delegate.onActionModeFinished(mode)
    }

    override fun onProvideKeyboardShortcuts(
        data: MutableList<KeyboardShortcutGroup>?,
        menu: Menu?,
        deviceId: Int,
    ) {
        delegate.onProvideKeyboardShortcuts(data, menu, deviceId)
    }

    override fun onPointerCaptureChanged(hasCapture: Boolean) {
        // Added in API 26 as a default method. Forwarded rather than swallowed, because a host
        // that uses pointer capture (games with a mouse) would otherwise stop being notified.
        delegate.onPointerCaptureChanged(hasCapture)
    }
}
