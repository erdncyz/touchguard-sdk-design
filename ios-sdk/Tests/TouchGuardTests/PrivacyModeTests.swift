import XCTest
import TouchGuardCore
@testable import TouchGuard

/// What is allowed to leave the device, per privacy mode.
///
/// The stronger guarantee — that raw coordinates, force and gesture paths can never be transmitted —
/// is enforced by construction: ``TelemetryPayload`` has no field capable of carrying them, and the
/// schema rejects unknown properties. These tests cover the part that *is* a runtime decision:
/// whether the derived per-signal aggregates are included.
final class PrivacyModeTests: XCTestCase {

    private let device = DeviceInfo(
        manufacturer: "Apple",
        model: "iPhone14,3",
        osVersion: "17.4",
        screenWidth: 430,
        screenHeight: 932,
        screenDensity: 3.0,
        isEmulator: false
    )

    private func result() -> TouchGuardResult {
        TouchGuardResult(
            classification: .automation,
            automationScore: 0.91,
            confidence: 0.83,
            gestureCount: 24,
            totalGesturesObserved: 24,
            userId: "usr_f298ab029",
            installationId: "6F9C8A1E-0000-4000-8000-000000000001",
            sessionId: "1A2B3C4D-0000-4000-8000-000000000002",
            context: .payment,
            action: "PAYMENT_CONFIRM",
            accessibilityActive: false,
            timestampMillis: 1_700_000_000_000,
            device: device
        )
    }

    private let signals: [String: SignalReading] = [
        "timing": SignalReading(value: 1.0, availability: .available, weight: 0.28),
        "repetition": SignalReading(value: 0.87, availability: .available, weight: 0.28),
        "trajectory": SignalReading(value: nil, availability: .unavailable, weight: 0.22),
        "coordinate": SignalReading(value: 0.94, availability: .available, weight: 0.12),
        "environment": SignalReading(value: 1.0, availability: .available, weight: 0.10),
    ]

    private func payload(_ mode: PrivacyMode) -> TelemetryPayload {
        buildPayload(
            result: result(),
            reason: .scoreAutomation,
            mode: mode,
            signals: signals,
            gestureTypeCounts: ["TAP": 24],
            contextFlags: ["isEmulator": false, "accessibilityActive": false],
            sessionStartedAt: 1_699_999_000_000
        )
    }

    func testStrictModeSendsTheVerdictAndWithholdsTheBehavioralAggregates() {
        let p = payload(.strict)

        XCTAssertEqual(p.classification, .automation)
        XCTAssertEqual(p.automationScore, 0.91)
        XCTAssertEqual(p.confidence, 0.83)
        XCTAssertEqual(p.gestureCount, 24)
        XCTAssertEqual(p.userId, "usr_f298ab029")
        XCTAssertEqual(p.context, .payment)
        XCTAssertEqual(p.action, "PAYMENT_CONFIRM")
        XCTAssertEqual(p.device.model, "iPhone14,3")

        XCTAssertNil(p.signals, "per-signal risk is behavioral; STRICT withholds it")
        XCTAssertNil(p.gestureTypeCounts)
        XCTAssertNil(p.contextFlags)
    }

    func testBalancedModeAddsTheIrreversibleAggregatesAndNothingMore() throws {
        let p = payload(.balanced)

        let sent = try XCTUnwrap(p.signals)
        XCTAssertEqual(sent.count, 5)
        XCTAssertEqual(sent["repetition"]?.value, 0.87)

        XCTAssertEqual(sent["trajectory"]?.availability, .unavailable)
        XCTAssertNil(try XCTUnwrap(sent["trajectory"]).value)
        XCTAssertEqual(p.gestureTypeCounts, ["TAP": 24])
        XCTAssertEqual(p.contextFlags?["isEmulator"], false)
    }

    func testOffModeIsEnforcedByTheFacadeRatherThanByThePayload() {

        let p = payload(.off)
        XCTAssertNil(p.signals)
        XCTAssertEqual(p.privacyMode, .off)
    }

    func testThePayloadCarriesVersionsSoAServerCanRejectWhatItCannotInterpret() {
        let p = payload(.strict)
        XCTAssertEqual(p.schemaVersion, 1)
        XCTAssertEqual(p.specVersion, 1)
        XCTAssertEqual(p.modelVersion, "1.0.0")
        XCTAssertEqual(p.sdkVersion, TouchGuardConfig.sdkVersion)
    }

    func testTheClientTimestampIsCarriedButIsNotTheAuthority() {
        let p = payload(.strict)

        XCTAssertEqual(p.clientTimestamp, 1_700_000_000_000)
        XCTAssertEqual(p.sessionStartedAt, 1_699_999_000_000)
    }

    func testThePayloadTypeCannotExpressRawTouchData() {

        let forbidden = [
            "x", "y", "coordinate", "coordinates", "pressure", "force", "path", "paths",
            "trajectoryPoints", "samples", "touches", "positions", "times", "timestamps",
            "major", "minor", "radius",
        ]
        let fields = labels(of: payload(.balanced))
        let nested = labels(of: SignalReading(value: 1.0, availability: .available, weight: 0.1))
            .union(labels(of: device))

        for name in forbidden {
            XCTAssertFalse(
                fields.contains(name.lowercased()),
                "TelemetryPayload must not carry a field named '\(name)'"
            )
            XCTAssertFalse(
                nested.contains(name.lowercased()),
                "nested payload types must not carry a field named '\(name)'"
            )
        }
    }

    func testDeviceInfoCannotExpressAnyForbiddenIdentifier() {

        let forbidden = [
            "imei", "imsi", "meid", "simSerial", "iccid", "macAddress", "mac", "ssid", "bssid",
            "bluetoothAddress", "phoneNumber", "msisdn", "advertisingId", "gaid", "idfa", "aaid",
            "identifierForVendor", "idfv", "vendorId", "serial", "serialNumber", "hardwareId",
            "deviceId", "fingerprint", "carrier", "latitude", "longitude", "location",
        ]
        let fields = labels(of: device)
        for name in forbidden {
            XCTAssertFalse(
                fields.contains(name.lowercased()),
                "DeviceInfo must not carry '\(name)' — see docs/privacy.md"
            )
        }
    }

    /// Property names from the runtime metadata, lowercased. `Mirror` reads the actual stored
    /// properties, so this cannot be satisfied by a rename that keeps the data.
    private func labels(of value: Any) -> Set<String> {
        Set(Mirror(reflecting: value).children.compactMap { $0.label?.lowercased() })
    }
}
