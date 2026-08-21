import Foundation
import TouchGuard
import TouchGuardCore

/// Serializes a ``TelemetryPayload`` into the body described by `shared/schemas/telemetry.schema.json`.
///
/// Two properties matter and both are asserted in `TelemetryEnvelopeTests`:
///
/// * **Nothing is added that the schema does not name.** The schema sets
///   `additionalProperties: false`, and the backend's Pydantic models mirror that with
///   `extra="forbid"`, so one stray key is a 400 for every report the app ever sends. That is the
///   intended behavior — a permissive parser would make the privacy guarantee advisory — but it also
///   means this file is the single place a typo becomes a total outage.
/// * **`nil` is omitted, not sent as `null`.** The schema accepts either. Omitting keeps "the
///   platform did not supply this" legible at a glance in a stored row.
///
/// `JSONSerialization` over a dictionary rather than `Encodable`: the envelope is flat, three of its
/// members are heterogeneous nested maps, and `.sortedKeys` gives byte-stable output, which is what
/// lets the signature cover exactly the bytes that go on the wire.
enum TelemetryEnvelope {

    /// - Throws: whatever `JSONSerialization` throws. It cannot, for these types, but swallowing the
    ///   error here would turn a serialization bug into "reporting silently does nothing".
    static func encode(_ payload: TelemetryPayload) throws -> Data {
        try JSONSerialization.data(withJSONObject: body(payload), options: [.sortedKeys])
    }

    static func body(_ payload: TelemetryPayload) -> [String: Any] {
        var body: [String: Any] = [
            "schemaVersion": payload.schemaVersion,
            "installationId": payload.installationId,
            "sessionId": payload.sessionId,
            "device": device(payload.device),
            "classification": payload.classification.rawValue,
            "clientTimestamp": payload.clientTimestamp,
            "privacyMode": payload.privacyMode.rawValue,
            "context": payload.context.rawValue,
            "sdkVersion": payload.sdkVersion,
            "modelVersion": payload.modelVersion,
            "specVersion": payload.specVersion,
            "analysis": [
                "automationScore": payload.automationScore,
                "confidence": payload.confidence,
                "gestureCount": payload.gestureCount,
                "totalGesturesObserved": payload.totalGesturesObserved,
                "classificationReason": payload.classificationReason.rawValue,
            ],
        ]

        // Assigning an Optional to a dictionary subscript removes the key when it is nil, which is
        // exactly the wanted behavior — and is why these three are not in the literal above.
        body["userId"] = payload.userId
        body["sessionStartedAt"] = payload.sessionStartedAt
        body["action"] = payload.action

        // Present only in BALANCED. `buildPayload` in the SDK is what enforces that; this file must
        // not second-guess it, or the privacy mode would be decided in two places.
        if let signals = payload.signals {
            body["signals"] = signals.mapValues { reading -> [String: Any] in
                var out: [String: Any] = ["availability": reading.availability.rawValue]
                // A nil value must never be read as zero risk — `availability` is what carries that
                // (§31), so the key is omitted rather than sent as 0.
                if let value = reading.value { out["value"] = value }
                return out
            }
        }
        if let counts = payload.gestureTypeCounts { body["gestureTypeCounts"] = counts }
        if let flags = payload.contextFlags { body["contextFlags"] = flags }

        return body
    }

    private static func device(_ info: DeviceInfo) -> [String: Any] {
        var out: [String: Any] = ["platform": info.platform, "sdkVersion": info.sdkVersion]
        out["manufacturer"] = info.manufacturer
        out["model"] = info.model
        out["osVersion"] = info.osVersion
        out["appVersion"] = info.appVersion
        out["appBuild"] = info.appBuild
        out["screenWidth"] = info.screenWidth
        out["screenHeight"] = info.screenHeight
        out["screenDensity"] = info.screenDensity
        out["refreshRate"] = info.refreshRate
        out["locale"] = info.locale
        out["timezone"] = info.timezone
        out["deviceClass"] = info.deviceClass
        out["isEmulator"] = info.isEmulator
        return out
    }
}
