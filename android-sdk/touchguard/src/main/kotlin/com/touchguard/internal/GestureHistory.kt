package com.touchguard.internal

import com.touchguard.core.Gesture

/**
 * The bounded, in-memory gesture buffer. This is where raw touch data lives, and the only place.
 *
 * Three properties matter and all three are structural rather than promised:
 *  - **Bounded.** Oldest entries are evicted past [capacity], so memory cannot grow with session
 *    length however long someone scrolls.
 *  - **Memory only.** There is no serialization on this class and nothing writes it anywhere. A
 *    process death takes the raw data with it, which is the intended lifetime.
 *  - **Thread-confined by lock.** Gestures are appended from the UI thread and read by the
 *    analysis coroutine, so [snapshot] copies under the lock; the analyzer then works on an
 *    immutable list and cannot observe a torn buffer.
 */
internal class GestureHistory(@Volatile var capacity: Int) {

    private val lock = Any()
    private val buffer = ArrayDeque<Gesture>()

    private var observed: Long = 0
    private var samples: Long = 0

    /** Lifetime gesture count for the session, including gestures already evicted. */
    val totalObserved: Long get() = synchronized(lock) { observed }

    /** Lifetime touch-sample count. Diagnostic only. */
    val totalSamples: Long get() = synchronized(lock) { samples }

    val size: Int get() = synchronized(lock) { buffer.size }

    fun add(gesture: Gesture) {
        synchronized(lock) {
            buffer.addLast(gesture)
            observed++
            // Samples are counted in noteSample() as they arrive, including those belonging to a
            // gesture that is still open, so they are deliberately not counted again here.
            val max = if (capacity > 0) capacity else 1
            while (buffer.size > max) buffer.removeFirst()
        }
    }

    fun noteSample() {
        synchronized(lock) { samples++ }
    }

    /** Oldest first, matching the order the engine expects. */
    fun snapshot(): List<Gesture> = synchronized(lock) { buffer.toList() }

    /**
     * Drop everything, including the counters.
     *
     * Called on every session rotation. This is what keeps person A's behavior from being
     * attributed to person B after a logout: the evidence does not merely stop counting, it stops
     * existing.
     */
    fun clear() {
        synchronized(lock) {
            buffer.clear()
            observed = 0
            samples = 0
        }
    }
}
