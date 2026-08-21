import Foundation
import XCTest
@testable import TouchGuard
@testable import TouchGuardTransport

final class DumpEnvelopeTests: XCTestCase {
    func testDumpForBackendCheck() throws {
        for (name, payload) in [("balanced", Payloads.balanced()), ("strict", Payloads.strict())] {
            try TelemetryEnvelope.encode(payload).write(to: URL(fileURLWithPath: "/tmp/tg-\(name).json"))
        }
    }
}
