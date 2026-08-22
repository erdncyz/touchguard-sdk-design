package com.touchguard.transport

import com.touchguard.DeviceInfo
import com.touchguard.SignalReading
import com.touchguard.TelemetryPayload

/**
 * Serializes a [TelemetryPayload] into the body described by `shared/schemas/telemetry.schema.json`.
 *
 * Two properties matter and both are asserted in `TelemetryEnvelopeTest`:
 *
 * * **Nothing is added that the schema does not name.** The schema sets `additionalProperties: false`
 *   and the backend's Pydantic models mirror that with `extra="forbid"`, so one stray key is a 400
 *   for every report the app ever sends. That is the intended behavior — a permissive parser would
 *   make the privacy guarantee advisory — but it also means this file is the single place a typo
 *   becomes a total outage.
 * * **A null is omitted, not sent as `null`.** The schema accepts either; omitting keeps "the
 *   platform did not supply this" legible at a glance in a stored row.
 *
 * The iOS port builds the same body from the same field names in
 * `ios-sdk/Sources/TouchGuardTransport/TelemetryEnvelope.swift`. The two are kept in agreement by
 * the schema, not by inspection: `shared/schemas/telemetry.schema.json` is the contract both answer to.
 */
internal object TelemetryEnvelope {

    fun encode(payload: TelemetryPayload): ByteArray = Json.write(body(payload)).toByteArray(Charsets.UTF_8)

    fun body(payload: TelemetryPayload): Map<String, Any?> = buildMap {
        put("schemaVersion", payload.schemaVersion)
        put("installationId", payload.installationId)
        put("sessionId", payload.sessionId)
        put("device", device(payload.device))
        put("classification", payload.classification.name)
        put("clientTimestamp", payload.clientTimestamp)
        put("privacyMode", payload.privacyMode.name)
        put("context", payload.context.name)
        put("sdkVersion", payload.sdkVersion)
        put("modelVersion", payload.modelVersion)
        put("specVersion", payload.specVersion)
        put(
            "analysis",
            mapOf(
                "automationScore" to payload.automationScore,
                "confidence" to payload.confidence,
                "gestureCount" to payload.gestureCount,
                "totalGesturesObserved" to payload.totalGesturesObserved,
                "classificationReason" to payload.classificationReason.name,
            ),
        )

        // Nullable: [Json] drops a null key rather than writing it, which is why these are put
        // unconditionally instead of behind an `if`.
        put("userId", payload.userId)
        put("sessionStartedAt", payload.sessionStartedAt)
        put("action", payload.action)

        // Present only in BALANCED. `buildPayload` in the SDK is what enforces that; this file must
        // not second-guess it, or the privacy mode would be decided in two places.
        payload.signals?.let { put("signals", it.mapValues { (_, reading) -> signal(reading) }) }
        payload.gestureTypeCounts?.let { put("gestureTypeCounts", it) }
        payload.contextFlags?.let { put("contextFlags", it) }
    }

    private fun signal(reading: SignalReading): Map<String, Any?> = buildMap {
        put("availability", reading.availability.name)
        // A null value must never be read as zero risk — `availability` is what carries that (§31) —
        // so the key is omitted rather than sent as 0. `weight` is deliberately not sent: it is a
        // client-side fusion detail, and the schema has no field for it.
        put("value", reading.value)
    }

    private fun device(info: DeviceInfo): Map<String, Any?> = buildMap {
        put("platform", info.platform)
        put("sdkVersion", info.sdkVersion)
        put("manufacturer", info.manufacturer)
        put("model", info.model)
        put("osVersion", info.osVersion)
        put("appVersion", info.appVersion)
        put("appBuild", info.appBuild)
        put("screenWidth", info.screenWidth)
        put("screenHeight", info.screenHeight)
        put("screenDensity", info.screenDensity)
        put("refreshRate", info.refreshRate)
        put("locale", info.locale)
        put("timezone", info.timezone)
        put("deviceClass", info.deviceClass)
        put("isEmulator", info.isEmulator)
    }
}
