package com.touchguard

import com.touchguard.core.DetectionConfig

/**
 * What may leave the device.
 *
 * [STRICT] is the production default and the only mode that needs no privacy review: raw touch
 * coordinates, pressure and gesture paths never leave memory in *any* mode, but STRICT also
 * withholds the derived per-signal numbers.
 */
public enum class PrivacyMode {
    /** Verdict, score, confidence, gesture count and the reviewed device fields. Nothing else. */
    STRICT,

    /**
     * Adds per-signal risk values, gesture-type counts and context booleans. These are
     * irreversible aggregates — you cannot reconstruct a gesture from "trajectory = 0.31" — but
     * they are behavioral, so opting in is a deliberate act.
     */
    BALANCED,

    /** Nothing is reported anywhere. Local-only operation. */
    OFF,
}

/**
 * Where in the app the interaction is happening. Reported as-is; it never changes the analysis.
 *
 * Its purpose is on the backend: "automation on PAYMENT" is a different business event from
 * "automation on GAME", and the risk engine, not the SDK, decides what to do about either.
 */
public enum class TouchContext {
    NONE, LOGIN, REGISTER, PAYMENT, TRANSFER, PROMO, GAME, CHECKOUT, CUSTOM
}

/**
 * SDK configuration. Every value has a documented default, so `TouchGuardConfig()` is a valid
 * production configuration.
 *
 * Detection thresholds live in [detection] rather than here, because they are the thing most
 * likely to be recalibrated against real traffic and they are shared verbatim with the iOS port.
 */
public data class TouchGuardConfig(
    /** Thresholds, weights and window sizes. See `shared/detection-spec.md` section 9. */
    val detection: DetectionConfig = DetectionConfig(),

    val privacyMode: PrivacyMode = PrivacyMode.STRICT,

    /** Idle time after which the next touch starts a new session. */
    val sessionTimeoutMinutes: Int = 30,

    /**
     * Off by default. Reporting sends data off-device, which is the host app's decision to make
     * and disclose, not the SDK's to make quietly.
     */
    val enableRemoteReporting: Boolean = false,

    /**
     * Minimum gap between two analyses. Touch callbacks arrive at up to 240 Hz; re-running the
     * signals on every one of them would burn battery to produce numbers nobody read.
     */
    val analysisMinIntervalMillis: Long = 250,

    /** Logcat diagnostics. Never enable in a release build: it prints behavioral detail. */
    val debugLogging: Boolean = false,
) {
    public companion object {
        /** Version of this SDK artifact, reported alongside every result. */
        public const val SDK_VERSION: String = "1.0.0"
    }
}
