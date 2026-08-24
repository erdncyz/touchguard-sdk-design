import XCTest
import TouchGuardCore
@testable import TouchGuard

/// `contextFlags` is the one transmitted field whose *keys* are chosen by the detection engine.
///
/// Every other field on the payload is a named property of a Swift type, so a typo is a compile
/// error. `contextFlags` is assembled by copying whatever booleans the `environment` signal put in
/// its detail map, and `telemetry.schema.json` declares that object `additionalProperties: false`
/// with `extra="forbid"` mirrored in the backend model. So a sub-feature flag added to the engine
/// and not to the schema does not degrade one field — it 400s *every report from every install* on
/// both platforms. That is exactly what `areaResolved` did when it landed in model version 1.3.0,
/// and the outage was invisible from either side in isolation: the SDK logged a delivery failure,
/// the server logged a malformed body, and neither knew which key.
///
/// This test is the only thing that can see both halves at once. The Kotlin port asserts the same
/// contract in `ContextFlagsWireContractTest`.
final class ContextFlagsWireContractTests: XCTestCase {

    // MARK: the schema half

    /// The repository root, found by walking up from this source file until the schema is under
    /// foot. Not derived from the working directory, which `swift test` does not promise.
    private static func repoRoot() throws -> URL {
        var dir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<8 {
            let candidate = dir.appendingPathComponent("shared/schemas/telemetry.schema.json")
            if FileManager.default.fileExists(atPath: candidate.path) { return dir }
            dir = dir.deletingLastPathComponent()
        }
        throw XCTSkip("shared/schemas/telemetry.schema.json not found above \(#filePath)")
    }

    private func allowedKeys() throws -> Set<String> {
        let url = try Self.repoRoot().appendingPathComponent("shared/schemas/telemetry.schema.json")
        let root = try JSONSerialization.jsonObject(with: try Data(contentsOf: url))
        let properties = try XCTUnwrap((root as? [String: Any])?["properties"] as? [String: Any])
        let contextFlags = try XCTUnwrap(properties["contextFlags"] as? [String: Any])
        XCTAssertEqual(contextFlags["additionalProperties"] as? Bool, false,
                       "if the schema ever starts accepting unknown flags this test is pointless, "
                       + "but so is the wire contract — the strictness is the guarantee")
        let flags = try XCTUnwrap(contextFlags["properties"] as? [String: Any])
        return Set(flags.keys)
    }

    // MARK: the SDK half

    /// A hand: pressure and contact radius both vary, so `environment` reaches every branch that
    /// records a flag.
    private func fingerish() -> [Gesture] {
        GestureBuilder.buildAll(Streams.humanTaps(14), screen: Streams.screen)
    }

    /// Injected input: constant pressure and one contact radius, which is the case that produced
    /// `areaResolved` in the first place.
    private func injected() -> [Gesture] {
        GestureBuilder.buildAll(Streams.botTaps(14), screen: Streams.screen)
    }

    /// Every key the SDK can put in `contextFlags`, over both kinds of session.
    ///
    /// Goes through the facade's own `contextFlags(_:)` rather than reading the detail map directly:
    /// the bug was in the *copy*, and a test that skips the copy would have passed through it.
    private func emittedKeys() -> Set<String> {
        var keys: Set<String> = []
        for gestures in [fingerish(), injected()] {
            let analysis = DetectionEngine.evaluate(history: gestures, screen: Streams.screen)
            keys.formUnion(TouchGuard.shared.contextFlags(analysis).keys)
        }
        return keys
    }

    // MARK: the contract

    func testEveryFlagTheSdkEmitsIsAFlagTheSchemaAccepts() throws {
        let allowed = try allowedKeys()
        let emitted = emittedKeys()

        let unknown = emitted.subtracting(allowed).sorted()
        XCTAssertTrue(unknown.isEmpty,
                      "these flags would make the ingest endpoint reject every report: "
                      + "\(unknown.joined(separator: ", ")). Add them to contextFlags.properties in "
                      + "shared/schemas/telemetry.schema.json and to ContextFlagsIn in "
                      + "backend/app/schemas.py, or stop emitting them.")
    }

    /// Proves the test above actually reached the flag-producing code. Without this, deleting the
    /// `environment` detail entirely would leave the subset assertion passing on an empty set.
    func testTheFlagsTheEngineIsExpectedToProduceAreAllPresent() {
        let emitted = emittedKeys()
        for expected in ["accessibilityActive", "pressureCapable", "areaCapable", "areaResolved"] {
            XCTAssertTrue(emitted.contains(expected),
                          "\(expected) is no longer emitted; if that is deliberate the schema and "
                          + "the spec's §12 listing have to say so too")
        }
    }

    /// `isEmulator` is the one flag that comes from the device provider rather than the engine, so
    /// it is absent above — an uninitialized facade has no provider. Assert its place in the
    /// contract directly, since nothing else in this file would notice it being dropped.
    func testTheDeviceProvidedFlagIsPartOfTheContract() throws {
        XCTAssertTrue(try allowedKeys().contains("isEmulator"))
    }
}
