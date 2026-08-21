package com.touchguard.internal

import android.util.Log as AndroidLog

/**
 * Logging, off unless the integrator turns it on.
 *
 * Two rules hold everywhere in the SDK: nothing is logged at all unless `debugLogging` is
 * enabled, and no log line ever contains a coordinate, a pressure value or a gesture path. Logcat
 * is world-readable to a rooted device and to the developer over adb; behavioral detail does not
 * belong there. Warnings from failed internal operations are the one exception — they are always
 * emitted, because a silent failure in an SDK is worse than a noisy one — and they carry no
 * behavioral data.
 */
internal object Log {

    const val TAG: String = "TouchGuard"

    @Volatile
    var verbose: Boolean = false

    fun d(message: String) {
        if (verbose) AndroidLog.d(TAG, message)
    }

    fun w(message: String, t: Throwable? = null) {
        if (t != null) AndroidLog.w(TAG, message, t) else AndroidLog.w(TAG, message)
    }
}
