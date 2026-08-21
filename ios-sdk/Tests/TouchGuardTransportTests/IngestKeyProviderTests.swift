import XCTest
@testable import TouchGuardTransport

/// The provider is where the three bugs every integrator would otherwise write are supposed to be
/// fixed once: a fetch on every report, two concurrent fetches on a cold start, and a rotated key
/// that never gets replaced.
final class IngestKeyProviderTests: XCTestCase {

    /// Counts calls to the host's backend, and can be made to fail or to hand out a new key each time.
    private actor Host {
        private(set) var calls = 0
        private var keys: [String]
        private var failure: Error?

        init(keys: [String] = ["key-one"], failure: Error? = nil) {
            self.keys = keys
            self.failure = failure
        }

        func provide(_ installationId: String) async throws -> String {
            calls += 1
            if let failure { throw failure }
            return keys.count > 1 ? keys.removeFirst() : keys[0]
        }

        struct Unreachable: Error {}
    }

    private func provider(_ host: Host, store: IngestKeyStore = InMemoryIngestKeyStore())
        -> KeychainIngestKeyProvider
    {
        KeychainIngestKeyProvider(store: store) { try await host.provide($0) }
    }

    private let install = Payloads.installationId

    // --------------------------------------------------------------------------------------------
    // Caching
    // --------------------------------------------------------------------------------------------

    func testTheKeyIsFetchedOnceAndReusedAcrossReports() async throws {
        let host = Host()
        let provider = provider(host)

        for _ in 0..<5 {
            let key = try await provider.ingestKey(forInstallation: install)
            XCTAssertEqual(key, "key-one")
        }

        // Five reports, one call to the integrator's backend. Fetching per report would make every
        // report depend on a second network round trip that can fail on its own.
        let calls = await host.calls
        XCTAssertEqual(calls, 1)
    }

    func testAKeyAlreadyInStorageIsUsedWithoutAskingTheHost() async throws {
        let store = InMemoryIngestKeyStore()
        store.setKey("from-a-previous-launch", forInstallation: install)
        let host = Host()

        let key = try await provider(host, store: store).ingestKey(forInstallation: install)
        XCTAssertEqual(key, "from-a-previous-launch")
        // The point of persisting it: a relaunch costs no provisioning request.
        let calls = await host.calls
        XCTAssertEqual(calls, 0)
    }

    func testKeysAreKeptPerInstallation() async throws {
        let store = InMemoryIngestKeyStore()
        let host = Host(keys: ["key-a", "key-b"])
        let provider = provider(host, store: store)

        let first = try await provider.ingestKey(forInstallation: "install-a")
        let second = try await provider.ingestKey(forInstallation: "install-b")

        // Not a shared slot: one installation must never sign with another's key, or a revocation
        // aimed at one device would silently affect the wrong one.
        XCTAssertNotEqual(first, second)
        XCTAssertEqual(store.key(forInstallation: "install-a"), first)
        XCTAssertEqual(store.key(forInstallation: "install-b"), second)
    }

    // --------------------------------------------------------------------------------------------
    // Single flight
    // --------------------------------------------------------------------------------------------

    func testConcurrentCallersShareOneFetch() async throws {
        // A slow backend, so both callers are genuinely in flight at the same time. Without the
        // single-flight guard, actor reentrancy across `await` lets both start their own fetch — and
        // against the rotating provisioning endpoint the second minted key invalidates the first,
        // which the first request is already signing with.
        let host = Host()
        let gate = Gate()
        let provider = KeychainIngestKeyProvider(store: InMemoryIngestKeyStore()) { id in
            await gate.wait()
            return try await host.provide(id)
        }

        // A local copy: `async let` would otherwise capture `self` to read the property, which Swift 6
        // refuses across an XCTestCase.
        let installationId = install
        async let a = provider.ingestKey(forInstallation: installationId)
        async let b = provider.ingestKey(forInstallation: installationId)
        async let c = provider.ingestKey(forInstallation: installationId)
        await gate.open()

        let keys = try await [a, b, c]
        let calls = await host.calls
        XCTAssertEqual(keys, ["key-one", "key-one", "key-one"])
        XCTAssertEqual(calls, 1)
    }

    func testAFailedFetchDoesNotPoisonLaterAttempts() async throws {
        let failing = Host(failure: Host.Unreachable())
        let provider = provider(failing)

        do {
            _ = try await provider.ingestKey(forInstallation: install)
            XCTFail("an unreachable host must surface as an error, not an empty key")
        } catch is Host.Unreachable {
            // expected
        }

        // The in-flight slot has to be cleared on failure too, or one outage at launch would leave
        // the provider permanently awaiting a task that already failed.
        do {
            _ = try await provider.ingestKey(forInstallation: install)
            XCTFail("expected the second attempt to reach the host again")
        } catch is Host.Unreachable {}
        let calls = await failing.calls
        XCTAssertEqual(calls, 2)
    }

    // --------------------------------------------------------------------------------------------
    // Rotation
    // --------------------------------------------------------------------------------------------

    func testDiscardingForcesTheNextReportToFetchAgain() async throws {
        let host = Host(keys: ["stale-key", "fresh-key"])
        let store = InMemoryIngestKeyStore()
        let provider = provider(host, store: store)

        let stale = try await provider.ingestKey(forInstallation: install)
        XCTAssertEqual(stale, "stale-key")

        // What the transport does on a 401: the server rotated or revoked, and neither event can be
        // pushed to the device, so the 401 is the only signal the cached key has stopped working.
        await provider.discardIngestKey(forInstallation: install)
        XCTAssertNil(store.key(forInstallation: install))

        let fresh = try await provider.ingestKey(forInstallation: install)
        let calls = await host.calls
        XCTAssertEqual(fresh, "fresh-key")
        XCTAssertEqual(calls, 2)
    }

    func testDiscardingOneInstallationLeavesOthersAlone() async throws {
        let store = InMemoryIngestKeyStore()
        store.setKey("key-a", forInstallation: "install-a")
        store.setKey("key-b", forInstallation: "install-b")
        let provider = provider(Host(), store: store)

        await provider.discardIngestKey(forInstallation: "install-a")

        XCTAssertNil(store.key(forInstallation: "install-a"))
        XCTAssertEqual(store.key(forInstallation: "install-b"), "key-b")
    }

    // --------------------------------------------------------------------------------------------
    // Bad answers from the host
    // --------------------------------------------------------------------------------------------

    func testAnEmptyKeyIsRejectedRatherThanCached() async throws {
        let store = InMemoryIngestKeyStore()
        let provider = KeychainIngestKeyProvider(store: store) { _ in "" }

        do {
            _ = try await provider.ingestKey(forInstallation: install)
            XCTFail("an empty key must not be accepted")
        } catch IngestKeyError.emptyKey {
            // An empty HMAC key is still a valid key as far as CryptoKit is concerned: it would sign
            // every request and the server would reject every one, which reads as a detection bug.
        }
        XCTAssertNil(store.key(forInstallation: install))
    }

    func testAnEmptyStoredValueIsTreatedAsAbsent() async throws {
        let store = InMemoryIngestKeyStore()
        store.setKey("", forInstallation: install)
        let host = Host()

        let key = try await provider(host, store: store).ingestKey(forInstallation: install)
        let calls = await host.calls
        XCTAssertEqual(key, "key-one")
        XCTAssertEqual(calls, 1)
    }

    // --------------------------------------------------------------------------------------------
    // Storage
    // --------------------------------------------------------------------------------------------

    func testInMemoryFactoryDoesNotPersistBetweenProviders() async throws {
        let host = Host()
        let first = KeychainIngestKeyProvider.inMemory { try await host.provide($0) }
        let second = KeychainIngestKeyProvider.inMemory { try await host.provide($0) }

        _ = try await first.ingestKey(forInstallation: install)
        _ = try await second.ingestKey(forInstallation: install)

        // Documented cost of the no-credential-on-disk option: one fetch per cold start.
        let calls = await host.calls
        XCTAssertEqual(calls, 2)
    }

    func testTheKeychainStoreRoundTripsOnThisHost() throws {
        // Guards the query dictionary — a mismatched attribute set between add and lookup silently
        // returns nil forever, which looks like "the host never provisioned a key".
        //
        // Keychain access needs an entitlement, so on a plain `swift test` process SecItemAdd fails
        // with errSecMissingEntitlement. When it does, there is nothing to assert and skipping is
        // honest; the in-memory store covers the provider's own logic either way.
        let store = KeychainIngestKeyStore(service: "com.touchguard.tests.\(UUID().uuidString)")
        defer { store.removeKey(forInstallation: install) }

        try XCTSkipUnless(store.setKey("round-trip", forInstallation: install),
                          "keychain unavailable in this test host")

        XCTAssertEqual(store.key(forInstallation: install), "round-trip")
        // Rotation overwrites in place rather than adding a second item for the same account.
        XCTAssertTrue(store.setKey("rotated", forInstallation: install))
        XCTAssertEqual(store.key(forInstallation: install), "rotated")

        store.removeKey(forInstallation: install)
        XCTAssertNil(store.key(forInstallation: install))
    }
}

/// Holds fetches open until the test lets them through.
private actor Gate {
    private var waiters: [CheckedContinuation<Void, Never>] = []
    private var isOpen = false

    func wait() async {
        if isOpen { return }
        await withCheckedContinuation { waiters.append($0) }
    }

    func open() {
        isOpen = true
        let pending = waiters
        waiters = []
        for continuation in pending { continuation.resume() }
    }
}
