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

        let calls = await host.calls
        XCTAssertEqual(calls, 1)
    }

    func testAKeyAlreadyInStorageIsUsedWithoutAskingTheHost() async throws {
        let store = InMemoryIngestKeyStore()
        store.setKey("from-a-previous-launch", forInstallation: install)
        let host = Host()

        let key = try await provider(host, store: store).ingestKey(forInstallation: install)
        XCTAssertEqual(key, "from-a-previous-launch")

        let calls = await host.calls
        XCTAssertEqual(calls, 0)
    }

    func testKeysAreKeptPerInstallation() async throws {
        let store = InMemoryIngestKeyStore()
        let host = Host(keys: ["key-a", "key-b"])
        let provider = provider(host, store: store)

        let first = try await provider.ingestKey(forInstallation: "install-a")
        let second = try await provider.ingestKey(forInstallation: "install-b")

        XCTAssertNotEqual(first, second)
        XCTAssertEqual(store.key(forInstallation: "install-a"), first)
        XCTAssertEqual(store.key(forInstallation: "install-b"), second)
    }

    func testConcurrentCallersShareOneFetch() async throws {

        let host = Host()
        let gate = Gate()
        let provider = KeychainIngestKeyProvider(store: InMemoryIngestKeyStore()) { id in
            await gate.wait()
            return try await host.provide(id)
        }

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

        }

        do {
            _ = try await provider.ingestKey(forInstallation: install)
            XCTFail("expected the second attempt to reach the host again")
        } catch is Host.Unreachable {}
        let calls = await failing.calls
        XCTAssertEqual(calls, 2)
    }

    func testDiscardingForcesTheNextReportToFetchAgain() async throws {
        let host = Host(keys: ["stale-key", "fresh-key"])
        let store = InMemoryIngestKeyStore()
        let provider = provider(host, store: store)

        let stale = try await provider.ingestKey(forInstallation: install)
        XCTAssertEqual(stale, "stale-key")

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

    func testAnEmptyKeyIsRejectedRatherThanCached() async throws {
        let store = InMemoryIngestKeyStore()
        let provider = KeychainIngestKeyProvider(store: store) { _ in "" }

        do {
            _ = try await provider.ingestKey(forInstallation: install)
            XCTFail("an empty key must not be accepted")
        } catch IngestKeyError.emptyKey {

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

    func testInMemoryFactoryDoesNotPersistBetweenProviders() async throws {
        let host = Host()
        let first = KeychainIngestKeyProvider.inMemory { try await host.provide($0) }
        let second = KeychainIngestKeyProvider.inMemory { try await host.provide($0) }

        _ = try await first.ingestKey(forInstallation: install)
        _ = try await second.ingestKey(forInstallation: install)

        let calls = await host.calls
        XCTAssertEqual(calls, 2)
    }

    func testTheKeychainStoreRoundTripsOnThisHost() throws {

        let store = KeychainIngestKeyStore(service: "com.touchguard.tests.\(UUID().uuidString)")
        defer { store.removeKey(forInstallation: install) }

        try XCTSkipUnless(store.setKey("round-trip", forInstallation: install),
                          "keychain unavailable in this test host")

        XCTAssertEqual(store.key(forInstallation: install), "round-trip")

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
