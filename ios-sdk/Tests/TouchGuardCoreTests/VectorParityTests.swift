import XCTest
@testable import TouchGuardCore

/// The parity contract (detection-spec.md Appendix A).
///
/// This reads the **same** `shared/test-vectors/*.json` files the Kotlin suite reads, with the same
/// tolerance, and asserts the same expectations. Nothing is copied into this package: a duplicated
/// vector set would drift, and two implementations agreeing with two different copies of the truth
/// is not parity.
///
/// Expected values were produced by an independent transcription of the spec (`shared/tools/`), so
/// a disagreement here means this port deviates from the specification — not that two ports guessed
/// differently and one guess won.
final class VectorParityTests: XCTestCase {

    /// Located relative to this source file rather than through a bundle resource, precisely so
    /// the vectors stay in one place. `TOUCHGUARD_VECTORS` overrides it for CI layouts that move
    /// the checkout around.
    private static var vectorDirectory: URL {
        if let override = ProcessInfo.processInfo.environment["TOUCHGUARD_VECTORS"] {
            return URL(fileURLWithPath: override, isDirectory: true)
        }
        // .../touchguard/ios-sdk/Tests/TouchGuardCoreTests/VectorParityTests.swift
        return URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // TouchGuardCoreTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // ios-sdk
            .deletingLastPathComponent()   // touchguard
            .appendingPathComponent("shared/test-vectors", isDirectory: true)
    }

    /// The vector list comes from `index.json`, not from a directory listing.
    ///
    /// A listing picks up any JSON that happens to live in that directory — the backend's
    /// `payload-example.json` did exactly that — and fails on a missing key instead of saying
    /// something useful. The manifest is the authoritative list in all three implementations (here,
    /// the Kotlin port, `shared/tools/validate.py`).
    private func vectorFiles() throws -> [URL] {
        let dir = Self.vectorDirectory
        let index = try load(dir.appendingPathComponent("index.json"))
        guard let entries = index["vectors"] as? [[String: Any]] else {
            throw ParityError.malformed("index.json")
        }
        return try entries.map { entry -> URL in
            guard let name = entry["name"] as? String else {
                throw ParityError.malformed("index.json")
            }
            let url = dir.appendingPathComponent("\(name).json")
            XCTAssertTrue(
                FileManager.default.fileExists(atPath: url.path),
                "index.json lists \(name) but \(name).json is missing"
            )
            return url
        }.sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    private func load(_ url: URL) throws -> [String: Any] {
        let data = try Data(contentsOf: url)
        guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ParityError.malformed(url.lastPathComponent)
        }
        return object
    }

    private enum ParityError: Error { case malformed(String) }

    func testAllVectorsArePresent() throws {
        XCTAssertEqual(
            try vectorFiles().count, 19,
            "vector count changed; regenerate or update the suite"
        )
    }

    func testEveryVectorMatchesTheSpecification() throws {
        var failures: [String] = []
        var checked = 0

        for file in try vectorFiles() {
            let v = try load(file)
            let name = v["name"] as? String ?? file.lastPathComponent
            let tolerance = double(v["tolerance"]) ?? 0.001
            let (geometry, accessibility) = try environment(v)

            let samples = parseSamples(v["samples"])
            let gestures = GestureBuilder.buildAll(samples, screen: geometry)
            let result = DetectionEngine.evaluate(
                history: gestures,
                screen: geometry,
                config: DetectionConfig(),
                accessibilityActive: accessibility
            )

            guard let expected = v["expected"] as? [String: Any] else {
                failures.append("\(name):\n  missing `expected`")
                continue
            }
            var problems: [String] = []

            check(&problems, "classification",
                  expected["classification"] as? String, result.classification.rawValue)
            check(&problems, "classificationReason",
                  expected["classificationReason"] as? String, result.reason.rawValue)
            check(&problems, "gestureCount",
                  int(expected["gestureCount"]), result.gestureCount)

            if let expectedTypes = expected["gestureTypes"] as? [String: Any] {
                var actualTypes: [String: Int] = [:]
                for (type, count) in result.gestureTypes { actualTypes[type.rawValue] = count }
                var wanted: [String: Int] = [:]
                for (key, value) in expectedTypes { wanted[key] = int(value) ?? -1 }
                check(&problems, "gestureTypes", wanted, actualTypes)
            }

            if let expectedSignals = expected["signals"] as? [String: Any] {
                for (signalName, actual) in result.signals.inOrder() {
                    guard let e = expectedSignals[signalName] as? [String: Any] else {
                        problems.append("\(signalName): missing from the vector")
                        continue
                    }
                    check(&problems, "\(signalName).availability",
                          e["availability"] as? String, actual.availability.rawValue)
                    if let ev = e["value"], !(ev is NSNull) {
                        checkNumber(&problems, "\(signalName).value", ev, actual.value, tolerance)
                    }
                }
            }

            checkNumber(&problems, "automationScore",
                        expected["automationScore"], result.automationScore, tolerance)
            checkNumber(&problems, "confidence",
                        expected["confidence"], result.confidence, tolerance)

            // The release gate: a false-positive guard vector must never yield AUTOMATION,
            // regardless of how the numbers move under recalibration.
            if expected["notAutomation"] as? Bool == true, result.classification == .automation {
                problems.append("FALSE-POSITIVE GATE VIOLATED: classified as AUTOMATION")
            }

            checked += 1
            if !problems.isEmpty {
                failures.append("\(name):\n  " + problems.joined(separator: "\n  "))
            }
        }

        XCTAssertTrue(
            failures.isEmpty,
            "\(checked) vectors checked, \(failures.count) failed:\n\n"
                + failures.joined(separator: "\n\n")
        )
    }

    /// Independent restatement of the false-positive gate, asserted on its own so it fails with
    /// an unmistakable message rather than as one line inside a larger diff.
    func testNoFalsePositiveGuardIsEverClassifiedAsAutomation() throws {
        var guards = 0
        for file in try vectorFiles() {
            let v = try load(file)
            guard v["category"] as? String == "false-positive-guard" else { continue }
            guards += 1

            let (geometry, accessibility) = try environment(v)
            let gestures = GestureBuilder.buildAll(parseSamples(v["samples"]), screen: geometry)
            let result = DetectionEngine.evaluate(
                history: gestures,
                screen: geometry,
                config: DetectionConfig(),
                accessibilityActive: accessibility
            )

            XCTAssertNotEqual(
                result.classification, .automation,
                "\(v["name"] as? String ?? file.lastPathComponent) is a false-positive guard and "
                    + "must never be AUTOMATION (score=\(result.automationScore), "
                    + "confidence=\(result.confidence))"
            )
        }
        XCTAssertGreaterThanOrEqual(guards, 8, "expected at least 8 guard vectors, found \(guards)")
    }

    // ---- helpers -------------------------------------------------------------------------

    private func environment(_ v: [String: Any]) throws -> (ScreenGeometry, Bool) {
        let screen = v["screen"] as? [String: Any] ?? [:]
        let geometry = ScreenGeometry(
            width: int(screen["width"]) ?? 0,
            height: int(screen["height"]) ?? 0
        )
        let flags = v["flags"] as? [String: Any]
        let accessibility = flags?["accessibilityActive"] as? Bool ?? false
        return (geometry, accessibility)
    }

    private func parseSamples(_ raw: Any?) -> [TouchSample] {
        guard let array = raw as? [[String: Any]] else { return [] }
        return array.map { o in
            TouchSample(
                pointerId: int(o["pointerId"]) ?? 0,
                phase: TouchPhase(rawValue: o["phase"] as? String ?? "") ?? .down,
                t: double(o["t"]) ?? 0.0,
                x: double(o["x"]) ?? 0.0,
                y: double(o["y"]) ?? 0.0,
                pressure: present(o["pressure"]),
                size: present(o["size"]),
                major: present(o["major"]),
                minor: present(o["minor"]),
                toolType: ToolType(rawValue: o["toolType"] as? String ?? "") ?? .finger,
                scroll: o["scroll"] as? Bool ?? false
            )
        }
    }

    /// Absent means "the platform did not report this", which the engine models as NaN.
    private func present(_ value: Any?) -> Double {
        guard let value, !(value is NSNull), let d = double(value) else { return .nan }
        return d
    }

    private func double(_ value: Any?) -> Double? { (value as? NSNumber)?.doubleValue }
    private func int(_ value: Any?) -> Int? { (value as? NSNumber)?.intValue }

    private func check<T: Equatable>(
        _ problems: inout [String],
        _ label: String,
        _ expected: T?,
        _ actual: T
    ) {
        if expected != actual {
            problems.append("\(label): expected \(expected.map { "\($0)" } ?? "nil"), got \(actual)")
        }
    }

    /// Vectors pin an exact number where the spec determines it unambiguously, and a `{min,max}`
    /// range where the value depends on a constant likely to be recalibrated. Both forms are
    /// accepted here so that a recalibration does not require regenerating every vector.
    private func checkNumber(
        _ problems: inout [String],
        _ label: String,
        _ expected: Any?,
        _ actual: Double?,
        _ tolerance: Double
    ) {
        guard let actual else {
            problems.append("\(label): expected a value, got nil")
            return
        }
        if let range = expected as? [String: Any] {
            let lo = double(range["min"]) ?? 0.0
            let hi = double(range["max"]) ?? 1.0
            if actual < lo - tolerance || actual > hi + tolerance {
                problems.append("\(label): expected within [\(lo), \(hi)], got \(actual)")
            }
        } else if let e = double(expected) {
            if abs(actual - e) > tolerance {
                problems.append("\(label): expected \(e) ± \(tolerance), got \(actual)")
            }
        } else {
            problems.append("\(label): vector value is neither a number nor a {min,max} range")
        }
    }
}
