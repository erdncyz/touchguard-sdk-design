import CryptoKit
import XCTest
@testable import TouchGuard
@testable import TouchGuardTransport

final class HTTPTelemetryTransportTests: XCTestCase {

    /// A fixed vector produced by the *backend's* `app.security.sign`, not by this implementation.
    ///
    /// Two ports of one format agreeing with each other proves nothing if both were written from the
    /// same misreading. This value came out of the Python side, so a change to either implementation's
    /// signing string breaks this test rather than breaking ingest in production.
    func testSignatureMatchesTheBackendsVector() {
        let signature = HTTPTelemetryTransport.sign(
            body: Data(#"{"a":1}"#.utf8),
            timestamp: 1_700_000_000_000,
            nonce: "fixed-nonce",
            key: "0123456789abcdef"
        )
        XCTAssertEqual(signature, "74371ff1f3070986e347d333fc716deb3ca514fc284140014a35c4a88812b7a0")
    }

    func testSignatureCoversTheExactBytesSent() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test(), keyProvider: FakeKeyProvider(keys: ["the-key"]), sender: sender
        )

        let reported = await transport.send(Payloads.balanced())
        XCTAssertTrue(reported)

        let last = await sender.lastRequest
        let request = try XCTUnwrap(last)
        let timestamp = try XCTUnwrap(Int64(try XCTUnwrap(request.headers["X-TG-Timestamp"])))
        let nonce = try XCTUnwrap(request.headers["X-TG-Nonce"])

        XCTAssertEqual(
            request.headers["X-TG-Signature"],
            HTTPTelemetryTransport.sign(
                body: request.body, timestamp: timestamp, nonce: nonce, key: "the-key"
            )
        )
    }

    func testRequestCarriesEveryHeaderIngestRequires() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(.test(), keyProvider: FakeKeyProvider(), sender: sender)
        _ = await transport.send(Payloads.balanced())

        let last = await sender.lastRequest
        let request = try XCTUnwrap(last)
        XCTAssertEqual(request.url.absoluteString, "https://risk.example.com/v1/results")
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.headers["Content-Type"], "application/json")
        XCTAssertNotNil(request.headers["X-TG-Timestamp"])
        XCTAssertNotNil(request.headers["X-TG-Nonce"])

        XCTAssertEqual(request.headers["X-TG-Installation"], Payloads.installationId)
        let body = try XCTUnwrap(try JSONSerialization.jsonObject(with: request.body) as? [String: Any])
        XCTAssertEqual(body["installationId"] as? String, Payloads.installationId)
    }

    /// The credential authenticates by signing; it is never itself transmitted.
    func testTheKeyIsNeverSentAsAHeaderOrInTheBody() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test(), keyProvider: FakeKeyProvider(keys: ["super-secret-key"]), sender: sender
        )
        _ = await transport.send(Payloads.balanced())

        let last = await sender.lastRequest
        let request = try XCTUnwrap(last)
        for (_, value) in request.headers {
            XCTAssertFalse(value.contains("super-secret-key"))
        }
        let body = try XCTUnwrap(String(data: request.body, encoding: .utf8))
        XCTAssertFalse(body.contains("super-secret-key"))
    }

    func testPlaintextHTTPIsRefusedByDefault() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test("http://192.168.1.10:8000"), keyProvider: FakeKeyProvider(), sender: sender
        )

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)
        XCTAssertEqual(count, 0)
    }

    func testPlaintextHTTPIsAllowedWhenExplicitlyOptedIn() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test("http://192.168.1.10:8000", insecure: true),
            keyProvider: FakeKeyProvider(),
            sender: sender
        )

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertTrue(reported)
        XCTAssertEqual(count, 1)
    }

    func testNonHTTPSchemeIsRefused() async throws {
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test("ftp://example.com", insecure: true), keyProvider: FakeKeyProvider(), sender: sender
        )

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)
        XCTAssertEqual(count, 0)
    }

    func testReportsAreGatedByTheMinimumInterval() async throws {
        let clock = TestClock()
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test(interval: 5), keyProvider: FakeKeyProvider(), sender: sender, now: clock.nowProvider
        )

        let first = await transport.send(Payloads.balanced())
        clock.advance(1)
        let tooSoon = await transport.send(Payloads.balanced())
        clock.advance(4)
        let later = await transport.send(Payloads.balanced())
        let count = await sender.requestCount

        XCTAssertTrue(first)
        XCTAssertFalse(tooSoon)
        XCTAssertTrue(later)

        XCTAssertEqual(count, 2)
    }

    func testTheSlotIsSpentOnTheAttemptNotOnSuccess() async throws {
        let clock = TestClock()

        let sender = FakeSender([.failure(FakeSender.Offline())])
        let transport = HTTPTelemetryTransport(
            .test(interval: 5), keyProvider: FakeKeyProvider(), sender: sender, now: clock.nowProvider
        )

        let first = await transport.send(Payloads.balanced())
        clock.advance(1)
        let second = await transport.send(Payloads.balanced())
        let count = await sender.requestCount

        XCTAssertFalse(first)
        XCTAssertFalse(second)
        XCTAssertEqual(count, 1)
    }

    func testALoginIsNotHeldBackByTheGateButStillSpendsTheSlot() async throws {
        let clock = TestClock()
        let sender = FakeSender()
        let transport = HTTPTelemetryTransport(
            .test(interval: 5), keyProvider: FakeKeyProvider(), sender: sender, now: clock.nowProvider
        )

        let ambient = await transport.send(Payloads.balanced())
        clock.advance(1)
        let login = await transport.send(Payloads.balanced(userId: "uid_9", identityChange: true))
        clock.advance(1)
        let tooSoon = await transport.send(Payloads.balanced(userId: "uid_9"))
        let count = await sender.requestCount

        XCTAssertTrue(ambient)
        XCTAssertTrue(login, "a login is the only carrier of who is on the device; it cannot be dropped")
        XCTAssertFalse(tooSoon, "and it spends the slot, so no burst follows it")
        XCTAssertEqual(count, 2)
    }

    func testRetryAfterIsHonoured() async throws {
        let clock = TestClock()
        let sender = FakeSender([
            .response(HTTPResponse(status: 429, headers: ["Retry-After": "30"])),
            .response(HTTPResponse(status: 202)),
        ])
        let transport = HTTPTelemetryTransport(
            .test(interval: 5), keyProvider: FakeKeyProvider(), sender: sender, now: clock.nowProvider
        )

        let limited = await transport.send(Payloads.balanced())
        XCTAssertFalse(limited)

        clock.advance(10)
        let stillWaiting = await transport.send(Payloads.balanced())
        let countWhileWaiting = await sender.requestCount
        XCTAssertFalse(stillWaiting)
        XCTAssertEqual(countWhileWaiting, 1)

        clock.advance(21)
        let resumed = await transport.send(Payloads.balanced())
        XCTAssertTrue(resumed)
    }

    func testRetryAfterFallsBackToTheIntervalWhenAbsent() async throws {
        let clock = TestClock()
        let sender = FakeSender([
            .response(HTTPResponse(status: 429)),
            .response(HTTPResponse(status: 202)),
        ])
        let transport = HTTPTelemetryTransport(
            .test(interval: 5), keyProvider: FakeKeyProvider(), sender: sender, now: clock.nowProvider
        )

        let limited = await transport.send(Payloads.balanced())
        clock.advance(6)
        let resumed = await transport.send(Payloads.balanced())

        XCTAssertFalse(limited)
        XCTAssertTrue(resumed)
    }

    func testA401DiscardsTheKeyAndRetriesOnce() async throws {
        let nonces = CountingNonce()
        let sender = FakeSender(statuses: [401, 202])
        let keys = FakeKeyProvider(keys: ["stale-key", "fresh-key"])
        let transport = HTTPTelemetryTransport(
            .test(), keyProvider: keys, sender: sender, nonce: nonces.provider
        )

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        let discards = await keys.discards
        XCTAssertTrue(reported)
        XCTAssertEqual(count, 2)
        XCTAssertEqual(discards, 1)

        let first = await sender.request(0)
        let second = await sender.request(1)
        XCTAssertEqual(
            first.headers["X-TG-Signature"],
            HTTPTelemetryTransport.sign(
                body: first.body,
                timestamp: try XCTUnwrap(Int64(try XCTUnwrap(first.headers["X-TG-Timestamp"]))),
                nonce: try XCTUnwrap(first.headers["X-TG-Nonce"]),
                key: "stale-key"
            )
        )
        XCTAssertEqual(
            second.headers["X-TG-Signature"],
            HTTPTelemetryTransport.sign(
                body: second.body,
                timestamp: try XCTUnwrap(Int64(try XCTUnwrap(second.headers["X-TG-Timestamp"]))),
                nonce: try XCTUnwrap(second.headers["X-TG-Nonce"]),
                key: "fresh-key"
            )
        )

        XCTAssertNotEqual(first.headers["X-TG-Nonce"], second.headers["X-TG-Nonce"])

        XCTAssertEqual(first.body, second.body)
    }

    func testASecondUnauthorizedGivesUpRatherThanLooping() async throws {
        let sender = FakeSender(statuses: [401, 401])
        let transport = HTTPTelemetryTransport(
            .test(), keyProvider: FakeKeyProvider(keys: ["a", "b"]), sender: sender
        )

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)
        XCTAssertEqual(count, 2)
    }

    func testAnUnavailableKeyMeansNothingIsReported() async throws {
        let sender = FakeSender()
        let keys = FakeKeyProvider()
        await keys.makeUnavailable()
        let transport = HTTPTelemetryTransport(.test(), keyProvider: keys, sender: sender)

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)

        XCTAssertEqual(count, 0)
    }

    func testASchemaRejectionIsNotRetried() async throws {
        let sender = FakeSender(statuses: [400, 202])
        let transport = HTTPTelemetryTransport(.test(), keyProvider: FakeKeyProvider(), sender: sender)

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)
        XCTAssertEqual(count, 1)
    }

    func testAServerErrorIsNotRetried() async throws {
        let sender = FakeSender(statuses: [503, 202])
        let transport = HTTPTelemetryTransport(.test(), keyProvider: FakeKeyProvider(), sender: sender)

        let reported = await transport.send(Payloads.balanced())
        let count = await sender.requestCount
        XCTAssertFalse(reported)
        XCTAssertEqual(count, 1)
    }

    func testBeingOfflineIsNotADetectionFailure() async throws {
        let sender = FakeSender([.failure(FakeSender.Offline())])
        let transport = HTTPTelemetryTransport(.test(), keyProvider: FakeKeyProvider(), sender: sender)

        let reported = await transport.send(Payloads.balanced())
        XCTAssertFalse(reported)
    }

    func testSatisfiesTheTransportProtocolTheSDKExpects() async {

        let erased: TelemetryTransport = HTTPTelemetryTransport(
            .test(), keyProvider: FakeKeyProvider()
        )
        XCTAssertFalse(erased is NoOpTransport)
    }
}
