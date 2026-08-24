import XCTest
@testable import TouchGuard
@testable import TouchGuardTransport

/// The envelope against the *actual* schema file, not against a copy of it.
///
/// This matters more than it looks. `telemetry.schema.json` sets `additionalProperties: false` and the
/// backend's Pydantic models mirror that with `extra="forbid"`, so a single misspelled key is a 400
/// for every report the app will ever send — a total reporting outage that looks, from the app side,
/// exactly like "the SDK isn't working". Reading the schema here means adding a field on one side
/// without the other breaks a test instead of a deployment.
final class TelemetryEnvelopeTests: XCTestCase {

    // MARK: Schema

    /// Located relative to this file, the same way `VectorParityTests` finds the shared vectors:
    /// there is one copy of the schema and both platforms read it.
    private static var schemaURL: URL {
        if let override = ProcessInfo.processInfo.environment["TOUCHGUARD_SCHEMAS"] {
            return URL(fileURLWithPath: override, isDirectory: true)
                .appendingPathComponent("telemetry.schema.json")
        }
        // .../touchguard/ios-sdk/Tests/TouchGuardTransportTests/TelemetryEnvelopeTests.swift
        return URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // TouchGuardTransportTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // ios-sdk
            .deletingLastPathComponent()   // touchguard
            .appendingPathComponent("shared/schemas/telemetry.schema.json")
    }

    private func schema() throws -> [String: Any] {
        let data = try Data(contentsOf: Self.schemaURL)
        return try XCTUnwrap(
            JSONSerialization.jsonObject(with: data) as? [String: Any],
            "\(Self.schemaURL.path) is not a JSON object"
        )
    }

    private func declaredKeys(_ node: [String: Any]) throws -> Set<String> {
        let properties = try XCTUnwrap(node["properties"] as? [String: Any])
        return Set(properties.keys)
    }

    private func requiredKeys(_ node: [String: Any]) -> Set<String> {
        Set(node["required"] as? [String] ?? [])
    }

    private func child(_ node: [String: Any], _ name: String) throws -> [String: Any] {
        let properties = try XCTUnwrap(node["properties"] as? [String: Any])
        return try resolve(try XCTUnwrap(properties[name] as? [String: Any], "no \(name) in the schema"))
    }

    /// Follows a `$ref` into a sibling schema file.
    ///
    /// `device` is declared as `result.schema.json#/$defs/deviceInfo` rather than inline, precisely so
    /// that the ingest and read shapes cannot drift apart. Following the pointer here means this test
    /// checks the definition that the backend actually validates against.
    private func resolve(_ node: [String: Any]) throws -> [String: Any] {
        guard let ref = node["$ref"] as? String else { return node }
        let parts = ref.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false)
        let file = String(parts[0])
        let pointer = parts.count > 1 ? String(parts[1]) : ""

        var current: [String: Any] = file.isEmpty
            ? try schema()
            : try XCTUnwrap(
                JSONSerialization.jsonObject(
                    with: try Data(
                        contentsOf: Self.schemaURL.deletingLastPathComponent()
                            .appendingPathComponent(file)
                    )
                ) as? [String: Any]
            )

        for token in pointer.split(separator: "/") where !token.isEmpty {
            current = try XCTUnwrap(
                current[String(token).replacingOccurrences(of: "~1", with: "/")] as? [String: Any],
                "\(ref) does not resolve: no \(token)"
            )
        }
        return current
    }

    // MARK: Structure

    func testTopLevelKeysAreAllDeclaredBySchema() throws {
        let schema = try schema()
        let declared = try declaredKeys(schema)

        for payload in [Payloads.balanced(), Payloads.strict()] {
            let emitted = Set(TelemetryEnvelope.body(payload).keys)
            XCTAssertTrue(
                emitted.isSubset(of: declared),
                // additionalProperties: false — an undeclared key is a 400, not a warning.
                "undeclared keys would be rejected outright: \(emitted.subtracting(declared).sorted())"
            )
        }
    }

    func testEveryRequiredKeyIsPresent() throws {
        let schema = try schema()
        let required = requiredKeys(schema)

        for payload in [Payloads.balanced(), Payloads.strict()] {
            let emitted = Set(TelemetryEnvelope.body(payload).keys)
            XCTAssertTrue(
                required.isSubset(of: emitted),
                "missing required keys: \(required.subtracting(emitted).sorted())"
            )
        }
    }

    func testDeviceAndAnalysisSubObjectsMatchSchema() throws {
        let schema = try schema()
        let body = TelemetryEnvelope.body(Payloads.balanced())

        for name in ["device", "analysis"] {
            let node = try child(schema, name)
            let emitted = Set(try XCTUnwrap(body[name] as? [String: Any]).keys)
            let declared = try declaredKeys(node)
            XCTAssertTrue(
                emitted.isSubset(of: declared),
                "\(name): undeclared \(emitted.subtracting(declared).sorted())"
            )
            XCTAssertTrue(
                requiredKeys(node).isSubset(of: emitted),
                "\(name): missing \(requiredKeys(node).subtracting(emitted).sorted())"
            )
        }
    }

    func testSignalReadingsCarryAvailabilityAndOmitAbsentValues() throws {
        let body = TelemetryEnvelope.body(Payloads.balanced())
        let signals = try XCTUnwrap(body["signals"] as? [String: [String: Any]])

        let timing = try XCTUnwrap(signals["timing"])
        XCTAssertEqual(timing["availability"] as? String, "AVAILABLE")
        XCTAssertEqual(timing["value"] as? Double, 0.14)

        // The one that matters: an unavailable signal has no `value` key at all. Sending 0 would be
        // read as "zero risk", which is a different claim from "could not be measured" (§31).
        let environment = try XCTUnwrap(signals["environment"])
        XCTAssertEqual(environment["availability"] as? String, "UNAVAILABLE")
        XCTAssertNil(environment["value"])
    }

    // MARK: Optionality

    func testNilFieldsAreOmittedRatherThanSentAsNull() throws {
        let body = TelemetryEnvelope.body(Payloads.strict())

        for absent in ["userId", "sessionStartedAt", "action", "signals", "gestureTypeCounts", "contextFlags"] {
            XCTAssertFalse(body.keys.contains(absent), "\(absent) should be omitted when nil")
        }
        // And a JSON `null` really is absent from the encoded bytes, not just from the dictionary.
        let json = try XCTUnwrap(String(data: TelemetryEnvelope.encode(Payloads.strict()), encoding: .utf8))
        XCTAssertFalse(json.contains("null"))
    }

    func testStrictModeCarriesNoBehavioralAggregates() throws {
        let body = TelemetryEnvelope.body(Payloads.strict())
        XCTAssertNil(body["signals"])
        XCTAssertNil(body["gestureTypeCounts"])
        XCTAssertNil(body["contextFlags"])
        XCTAssertEqual(body["privacyMode"] as? String, "STRICT")
    }

    // MARK: Privacy

    func testNoRawTouchDataCanAppearInAnyMode() throws {
        // The type system already makes this impossible — `TelemetryPayload` has no field for a
        // coordinate — so this asserts the *encoding* did not invent one, which is the only remaining
        // way a raw value could reach the wire.
        let forbidden = ["\"x\"", "\"y\"", "pressure", "force", "majorRadius", "path", "coordinates",
                         "timestamps", "touches", "velocity", "\"points\""]
        for payload in [Payloads.balanced(), Payloads.strict()] {
            let json = try XCTUnwrap(String(data: TelemetryEnvelope.encode(payload), encoding: .utf8))
            for needle in forbidden {
                XCTAssertFalse(json.contains(needle), "\(needle) must never be transmitted")
            }
        }
    }

    func testTheIdentityChangeFlagStaysOnTheClientSide() throws {
        // It tells the transport not to throttle this one. The schema forbids unknown properties, so
        // putting it on the wire would turn every login into a 400.
        let ordinary = try TelemetryEnvelope.encode(Payloads.balanced())
        let login = try TelemetryEnvelope.encode(Payloads.balanced(identityChange: true))

        XCTAssertEqual(ordinary, login)
        XCTAssertFalse(
            try XCTUnwrap(String(data: login, encoding: .utf8)).lowercased().contains("identity")
        )
    }

    func testEncodingIsByteStable() throws {

        let payload = Payloads.balanced()
        XCTAssertEqual(try TelemetryEnvelope.encode(payload), try TelemetryEnvelope.encode(payload))
    }
}
