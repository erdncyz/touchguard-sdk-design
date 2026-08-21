import Foundation
import TouchGuardCore
@testable import TouchGuard
@testable import TouchGuardTransport

// ------------------------------------------------------------------------------------------------
// HTTP
// ------------------------------------------------------------------------------------------------

/// A scripted ``HTTPSender``. Records every request, answers from a queue.
///
/// The queue's last entry repeats once exhausted, so a test that only cares about "always 202" does
/// not have to count how many requests the transport will make.
actor FakeSender: HTTPSender {

    enum Answer {
        case response(HTTPResponse)
        case failure(Error)
    }

    struct Offline: Error {}

    private var answers: [Answer]
    private(set) var requests: [HTTPRequest] = []

    init(_ answers: [Answer] = [.response(HTTPResponse(status: 202))]) {
        self.answers = answers
    }

    /// Convenience for the common case: a list of status codes.
    init(statuses: [Int], headers: [String: String] = [:]) {
        self.answers = statuses.map { .response(HTTPResponse(status: $0, headers: headers)) }
    }

    func send(_ request: HTTPRequest) async throws -> HTTPResponse {
        requests.append(request)
        let answer = answers.count > 1 ? answers.removeFirst() : (answers.first ?? .failure(Offline()))
        switch answer {
        case .response(let response): return response
        case .failure(let error): throw error
        }
    }

    var requestCount: Int { requests.count }
    var lastRequest: HTTPRequest? { requests.last }
    func request(_ index: Int) -> HTTPRequest { requests[index] }
}

// ------------------------------------------------------------------------------------------------
// Keys
// ------------------------------------------------------------------------------------------------

/// An ``IngestKeyProvider`` standing in for the host's backend, with a call counter so a test can
/// prove the key was fetched exactly once — the difference between a working cache and a request to
/// the integrator's backend on every single report.
actor FakeKeyProvider: IngestKeyProvider {

    struct Unavailable: Error {}

    private var keys: [String]
    private(set) var fetches = 0
    private(set) var discards = 0
    /// Set to throw instead of answering, modelling a host backend that is unreachable.
    var isAvailable = true

    /// - Parameter keys: handed out in order; the last one repeats. A second value models a rotation.
    init(keys: [String] = ["key-one"]) {
        self.keys = keys
    }

    func ingestKey(forInstallation installationId: String) async throws -> String {
        fetches += 1
        guard isAvailable else { throw Unavailable() }
        return keys.count > 1 ? keys.removeFirst() : keys[0]
    }

    func discardIngestKey(forInstallation installationId: String) async {
        discards += 1
    }

    func makeUnavailable() { isAvailable = false }
}

/// A clock the test drives by hand, so a five-second report interval takes no time to verify.
final class TestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var instant: Date

    init(_ start: Date = Date(timeIntervalSince1970: 1_700_000_000)) {
        self.instant = start
    }

    var nowProvider: @Sendable () -> Date {
        { [self] in
            lock.lock(); defer { lock.unlock() }
            return instant
        }
    }

    func advance(_ seconds: TimeInterval) {
        lock.lock(); instant = instant.addingTimeInterval(seconds); lock.unlock()
    }
}

/// Nonces a test can recognise, so "the retry used a fresh nonce" is assertable.
final class CountingNonce: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0

    var provider: @Sendable () -> String {
        { [self] in
            lock.lock(); defer { lock.unlock() }
            count += 1
            return "nonce-\(count)"
        }
    }
}

// ------------------------------------------------------------------------------------------------
// Payloads
// ------------------------------------------------------------------------------------------------

enum Payloads {

    static let installationId = "3F0D9C7E-0000-4000-8000-000000000001"

    /// A BALANCED payload with every optional field populated — the widest envelope the SDK can
    /// produce, so the schema assertions have the most to disagree with.
    static func balanced(
        classification: TouchClassification = .human,
        userId: String? = "uid_42",
        action: String? = "checkout"
    ) -> TelemetryPayload {
        TelemetryPayload(
            userId: userId,
            installationId: installationId,
            sessionId: "9A1B2C3D-0000-4000-8000-000000000002",
            device: DeviceInfo(
                platform: "ios",
                manufacturer: "Apple",
                model: "iPhone15,2",
                osVersion: "18.0",
                appVersion: "4.2.0",
                appBuild: "8817",
                sdkVersion: "1.0.0",
                screenWidth: 393,
                screenHeight: 852,
                screenDensity: 3.0,
                refreshRate: 60.0,
                locale: "tr-TR",
                timezone: "Europe/Istanbul",
                deviceClass: "phone",
                isEmulator: false
            ),
            classification: classification,
            automationScore: 0.123,
            confidence: 0.812,
            gestureCount: 14,
            totalGesturesObserved: 19,
            classificationReason: .scoreHuman,
            clientTimestamp: 1_700_000_000_000,
            sessionStartedAt: 1_699_999_000_000,
            privacyMode: .balanced,
            context: .checkout,
            action: action,
            signals: [
                "timing": SignalReading(value: 0.14, availability: .available, weight: 0.3),
                "environment": SignalReading(value: nil, availability: .unavailable, weight: 0.1),
            ],
            gestureTypeCounts: ["TAP": 9, "SWIPE": 5],
            contextFlags: ["isEmulator": false, "accessibilityActive": false]
        )
    }

    /// STRICT: no behavioral aggregates at all, which is the SDK's production default (§76).
    static func strict() -> TelemetryPayload {
        TelemetryPayload(
            userId: nil,
            installationId: installationId,
            sessionId: "9A1B2C3D-0000-4000-8000-000000000002",
            device: DeviceInfo(platform: "ios", sdkVersion: "1.0.0"),
            classification: .unknown,
            automationScore: 0.5,
            confidence: 0.2,
            gestureCount: 3,
            totalGesturesObserved: 3,
            classificationReason: .insufficientData,
            clientTimestamp: 1_700_000_000_000,
            sessionStartedAt: nil,
            privacyMode: .strict,
            context: .none,
            action: nil,
            signals: nil,
            gestureTypeCounts: nil,
            contextFlags: nil
        )
    }
}

// ------------------------------------------------------------------------------------------------
// Helpers
// ------------------------------------------------------------------------------------------------

extension HTTPTelemetryTransport.Configuration {
    /// https by default, so a test that means to exercise the plaintext guard has to say so.
    static func test(
        _ url: String = "https://risk.example.com",
        interval: TimeInterval = 5,
        insecure: Bool = false
    ) -> Self {
        var configuration = Self(baseURL: URL(string: url)!)
        configuration.minimumReportInterval = interval
        configuration.allowsInsecureHTTP = insecure
        return configuration
    }
}
