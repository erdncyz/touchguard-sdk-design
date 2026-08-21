package com.touchguard.internal

import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Context
import android.view.accessibility.AccessibilityManager

/**
 * Detects whether an accessibility service is active — in order to protect that user.
 *
 * TalkBack, Switch Access and similar services deliver input that is, at the event level,
 * synthetic: uniform timing, exact coordinates, no pressure variation, perfectly straight
 * "swipes". Every one of those is also what an input-injection bot looks like. A detector that
 * ignored this would systematically flag disabled users as automation, which is both the worst
 * possible false positive and the least excusable one.
 *
 * So this probe raises no risk at all. Its only effects are to require more gestures before any
 * verdict and to damp confidence, which pushes these sessions toward UNKNOWN — the honest answer,
 * since the input stream genuinely is not behaviorally interpretable.
 *
 * Note what is *not* used: no `Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES` string parsing, no
 * check of which particular service is running. Whether the user runs TalkBack or a niche
 * assistive tool is none of the SDK's business; only "assistive input is in play" matters.
 */
internal class AccessibilityProbe(context: Context) {

    private val manager: AccessibilityManager? =
        context.getSystemService(Context.ACCESSIBILITY_SERVICE) as? AccessibilityManager

    /**
     * Cached and refreshed on the system's own callbacks rather than polled: this is read on the
     * touch path, and `getEnabledAccessibilityServiceList` does a binder call.
     */
    @Volatile
    private var active: Boolean = false

    private var touchExplorationListener:
        AccessibilityManager.TouchExplorationStateChangeListener? = null
    private var stateListener: AccessibilityManager.AccessibilityStateChangeListener? = null

    fun start() {
        val m = manager ?: return
        refresh()
        try {
            val tel = AccessibilityManager.TouchExplorationStateChangeListener { refresh() }
            m.addTouchExplorationStateChangeListener(tel)
            touchExplorationListener = tel

            val sl = AccessibilityManager.AccessibilityStateChangeListener { refresh() }
            m.addAccessibilityStateChangeListener(sl)
            stateListener = sl
        } catch (t: Throwable) {
            Log.w("could not observe accessibility state; will use the value read at start", t)
        }
    }

    fun stop() {
        val m = manager ?: return
        try {
            touchExplorationListener?.let { m.removeTouchExplorationStateChangeListener(it) }
            stateListener?.let { m.removeAccessibilityStateChangeListener(it) }
        } catch (t: Throwable) {
            Log.w("could not stop observing accessibility state", t)
        }
        touchExplorationListener = null
        stateListener = null
    }

    fun isActive(): Boolean = active

    fun refresh() {
        active = try {
            val m = manager ?: return
            // Touch exploration is the strongest indicator, because it is exactly the mode that
            // rewrites how touches are delivered. The service list catches the rest: Switch
            // Access and gesture-based tools that request the ability to perform actions.
            if (m.isTouchExplorationEnabled) {
                true
            } else {
                val services = m.getEnabledAccessibilityServiceList(
                    AccessibilityServiceInfo.FEEDBACK_ALL_MASK,
                )
                !services.isNullOrEmpty()
            }
        } catch (t: Throwable) {
            // Fail toward protecting the user: if we cannot tell, assume nothing and report
            // false, because reporting true would raise the gesture requirement for everyone.
            Log.w("accessibility state unreadable", t)
            false
        }
    }
}
