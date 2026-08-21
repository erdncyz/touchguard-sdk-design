package com.touchguard.internal

import java.util.UUID

/**
 * Session identity and lifetime.
 *
 * A session is the unit a verdict belongs to. It must end whenever the behavioral evidence stops
 * being about the same continuous stretch of use, which is why it rotates on all of: an idle gap
 * longer than the timeout, an explicit `resetSession()`, a change of user, and a fresh `start()`.
 *
 * Rotation is not just a new id — it *must* clear the gesture history, or evidence from person A
 * would be attributed to person B after a logout. [onRotate] is how that is enforced: there is no
 * code path that produces a new session id without firing it.
 */
internal class SessionManager(
    private val clock: Clock,
    timeoutMillis: Long,
    private val generate: () -> String = { UUID.randomUUID().toString() },
    private val onRotate: () -> Unit = {},
) {
    @Volatile
    var timeoutMillis: Long = timeoutMillis

    private val lock = Any()
    private var id: String = generate()
    private var startedAtWall: Long = clock.epochMillis()
    private var lastActivity: Long = clock.uptimeMillis()

    /** Wall-clock start, for correlation on the backend. */
    val startedAtMillis: Long get() = synchronized(lock) { startedAtWall }

    /**
     * The current session id, rotating first if the app has been idle past the timeout.
     *
     * Evaluated lazily on access rather than on a timer: a background alarm to expire a session
     * would keep the process awake to accomplish nothing observable.
     */
    fun sessionId(): String = synchronized(lock) {
        if (isExpiredLocked()) rotateLocked()
        id
    }

    /**
     * Record that a touch happened. Rotates first if the gap since the previous touch exceeded
     * the timeout, so the new gesture lands in the *new* session rather than closing out the old.
     */
    fun noteActivity(): Boolean = synchronized(lock) {
        val rotated = if (isExpiredLocked()) {
            rotateLocked()
            true
        } else {
            false
        }
        lastActivity = clock.uptimeMillis()
        rotated
    }

    /** Explicit rotation: `start()`, `resetSession()`, `setUserId` with a different user. */
    fun rotate(): String = synchronized(lock) {
        rotateLocked()
        id
    }

    private fun isExpiredLocked(): Boolean {
        if (timeoutMillis <= 0L) return false
        val now = clock.uptimeMillis()
        // A negative elapsed value would mean the monotonic clock went backwards, which it does
        // not; treating it as "not expired" is the fail-safe direction either way.
        return now - lastActivity >= timeoutMillis
    }

    private fun rotateLocked() {
        id = generate()
        startedAtWall = clock.epochMillis()
        lastActivity = clock.uptimeMillis()
        onRotate()
    }
}
