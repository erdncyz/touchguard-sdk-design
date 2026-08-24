package com.touchguard

import com.touchguard.core.Availability
import com.touchguard.core.ClassificationReason
import com.touchguard.core.DetectionConfig
import com.touchguard.core.TouchClassification

/**
 * One report, ready to send. Mirrors `shared/schemas/telemetry.schema.json`.
 *
 * What is absent from this type is the point of it. There is no field for a coordinate, a pressure
 * reading, a timestamp series or a gesture path, in any privacy mode — the schema declares
 * `additionalProperties: false` so a server would reject them, and the type here cannot express
 * them so no future edit adds one by accident.
 *
 * [signals] and [gestureTypeCounts] are populated only in [PrivacyMode.BALANCED]. They are
 * irreversible aggregates, but they are behavioral, so they are opt-in.
 */
public data class TelemetryPayload(
    val schemaVersion: Int = 1,
    val userId: String?,
    val installationId: String,
    val sessionId: String,
    val device: DeviceInfo,
    val classification: TouchClassification,
    val automationScore: Double,
    val confidence: Double,
    val gestureCount: Int,
    val totalGesturesObserved: Int,
    val classificationReason: ClassificationReason,
    val clientTimestamp: Long,
    val sessionStartedAt: Long?,
    val privacyMode: PrivacyMode,
    val context: TouchContext,
    val action: String?,
    val signals: Map<String, SignalReading>?,
    val gestureTypeCounts: Map<String, Int>?,
    val contextFlags: Map<String, Boolean>?,
    /**
     * True when this report exists because the user signed in or out, rather than because a gesture
     * was analyzed.
     *
     * Local to the transport and *not* part of the envelope — the schema names no such property and
     * forbids unknown ones. A transport that throttles must let these through: every other report can
     * be dropped in favor of a fresher one, but this is the only report that carries a change of
     * identity, and dropping it leaves the server attributing the device to whoever it last heard
     * about.
     */
    val isIdentityChange: Boolean = false,
    val sdkVersion: String = TouchGuardConfig.SDK_VERSION,
    val modelVersion: String = DetectionConfig.MODEL_VERSION,
    val specVersion: Int = DetectionConfig.SPEC_VERSION,
)

/**
 * How reports reach a server — if they ever do.
 *
 * There is no default implementation, no bundled HTTP client and no endpoint compiled into the
 * SDK. That is a security position, not an omission: an SDK that shipped its own authenticated
 * transport would have to ship a credential with it, and a credential in an APK is a credential
 * an attacker has. The host app already has authenticated network machinery; it injects one here
 * and keeps its secrets where secrets belong.
 *
 * Implementations must be non-blocking and must never throw: the SDK calls this from its own
 * coroutine scope and treats any failure as "not reported".
 */
public interface TelemetryTransport {
    /** @return true if the report was accepted for delivery. Retry policy is the host's call. */
    public suspend fun send(payload: TelemetryPayload): Boolean
}

/** The default. Reports nowhere, which is why the SDK works fully offline. */
public object NoOpTransport : TelemetryTransport {
    override suspend fun send(payload: TelemetryPayload): Boolean = true
}

/** Builds a payload honoring [PrivacyMode]. The single place the mode is enforced. */
internal fun buildPayload(
    result: TouchGuardResult,
    reason: ClassificationReason,
    mode: PrivacyMode,
    signals: Map<String, SignalReading>,
    gestureTypeCounts: Map<String, Int>,
    contextFlags: Map<String, Boolean>,
    sessionStartedAt: Long?,
    isIdentityChange: Boolean = false,
): TelemetryPayload = TelemetryPayload(
    userId = result.userId,
    installationId = result.installationId,
    sessionId = result.sessionId,
    device = result.device,
    classification = result.classification,
    automationScore = result.automationScore,
    confidence = result.confidence,
    gestureCount = result.gestureCount,
    totalGesturesObserved = result.totalGesturesObserved,
    classificationReason = reason,
    clientTimestamp = result.timestampMillis,
    sessionStartedAt = sessionStartedAt,
    privacyMode = mode,
    context = result.context,
    action = result.action,
    // STRICT withholds the behavioral aggregates entirely. Same code path, one branch, so there is
    // no second place where a mode could be forgotten.
    signals = if (mode == PrivacyMode.BALANCED) signals else null,
    gestureTypeCounts = if (mode == PrivacyMode.BALANCED) gestureTypeCounts else null,
    contextFlags = if (mode == PrivacyMode.BALANCED) contextFlags else null,
    isIdentityChange = isIdentityChange,
)

/** Availability travels with every signal value; a null value must not be read as zero risk. */
internal fun SignalReading.isAvailable(): Boolean = availability == Availability.AVAILABLE
