package com.touchguard.internal

import android.os.SystemClock

/**
 * Time, injected.
 *
 * Two clocks, deliberately kept separate. [uptimeMillis] is monotonic and is the only thing the
 * engine ever sees: wall time is settable by the user and by any process with permission, so a
 * bot could flatten its own timing signal by moving the clock. [epochMillis] is wall time, used
 * only for the `timestamp` a result carries for correlation — and the backend always records its
 * own receive time separately rather than trusting it.
 *
 * An interface rather than direct calls so session rollover and timeouts are unit-testable
 * without waiting 30 minutes.
 */
internal interface Clock {
    fun uptimeMillis(): Long
    fun epochMillis(): Long
}

internal object SystemClockSource : Clock {
    override fun uptimeMillis(): Long = SystemClock.uptimeMillis()
    override fun epochMillis(): Long = System.currentTimeMillis()
}
