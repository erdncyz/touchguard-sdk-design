import Foundation
import XCTest
@testable import TouchGuard
@testable import TouchGuardTransport

/// The bytes the app would POST, checked here and exportable for checking against the real backend.
///
/// `TelemetryEnvelopeTests` compares the envelope to the schema; this compares it to the two
/// properties the *signature* depends on. Keys must be sorted and the encoding must be a single flat
/// line, because the signing string binds the body by hash: if `encode` could emit the same payload
/// two ways, a signature would verify only by luck.
///
/// Set `TOUCHGUARD_DUMP_ENVELOPE=<dir>` to also write the bodies out, which is how they get fed to a
/// live backend (`curl` with the headers from `tools/verify_ios_integration.py`) to confirm that real
/// Pydantic validation accepts them — a schema this repo owns agreeing with itself proves less.
final class DumpEnvelopeTests: XCTestCase {

    private static let modes = [("balanced", Payloads.balanced()), ("strict", Payloads.strict())]

    /// The encoding is already in canonical form — sorted keys, no insignificant whitespace — at every
    /// level, including nested objects.
    ///
    /// Checked by re-serializing the decoded body canonically and demanding the same bytes back, which
    /// covers what a hand-written scanner over the string would and does not have to be right about
    /// nesting to do it. A mismatch means two encodings of one payload can differ, and a body-by-hash
    /// signature over the other one fails verification.
    func testEncodingIsAlreadyInCanonicalForm() throws {
        for (mode, payload) in Self.modes {
            let encoded = try TelemetryEnvelope.encode(payload)
            let decoded = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
            let canonical = try JSONSerialization.data(withJSONObject: decoded, options: [.sortedKeys])
            XCTAssertEqual(
                encoded, canonical,
                "\(mode): not canonical — \(String(decoding: encoded, as: UTF8.self))"
            )
        }
    }

    func testEncodingIsOneLineWithNoInsignificantWhitespace() throws {
        for (mode, payload) in Self.modes {
            let json = try XCTUnwrap(String(data: TelemetryEnvelope.encode(payload), encoding: .utf8))
            XCTAssertFalse(json.contains("\n"), "\(mode): pretty-printed output would not match the backend's")
            XCTAssertFalse(json.contains(": "), "\(mode): a space after a colon changes the body hash")
        }
    }

    func testWritesTheBodiesOutWhenAskedTo() throws {
        let directory = ProcessInfo.processInfo.environment["TOUCHGUARD_DUMP_ENVELOPE"]
        try XCTSkipIf(directory == nil, "set TOUCHGUARD_DUMP_ENVELOPE=<dir> to export the bodies")

        let base = URL(fileURLWithPath: try XCTUnwrap(directory), isDirectory: true)
        for (mode, payload) in Self.modes {
            let destination = base.appendingPathComponent("tg-\(mode).json")
            try TelemetryEnvelope.encode(payload).write(to: destination)
            // Re-read rather than trust the write: this file is about to be sent to a live backend.
            let written = try Data(contentsOf: destination)
            XCTAssertEqual(written, try TelemetryEnvelope.encode(payload))
            XCTAssertNotNil(try JSONSerialization.jsonObject(with: written) as? [String: Any])
        }
    }
}
