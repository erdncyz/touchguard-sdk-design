import Foundation
import Security

/// Where an installation's ingest key comes from.
///
/// The key is minted per installation by the integrator's own backend and handed to the app at
/// runtime, so that a leaked key forges one installation's telemetry rather than the fleet's and can
/// be revoked alone (§95). Nothing in this SDK can do the minting: only the host's backend knows
/// whether the caller is a genuine logged-in install, which is exactly why this is a protocol and not
/// an implementation.
public protocol IngestKeyProvider: Sendable {

    /// The key to sign with. Called before every report, so an implementation is expected to cache;
    /// ``KeychainIngestKeyProvider`` does.
    func ingestKey(forInstallation installationId: String) async throws -> String

    /// Called when the server rejected a signature made with the key this provider returned.
    ///
    /// The contract is "forget it, so the next ``ingestKey(forInstallation:)`` fetches a fresh one".
    /// A rotation on the server has no way to notify the device, so a 401 is the only signal that a
    /// cached key has stopped being valid.
    func discardIngestKey(forInstallation installationId: String) async
}

/// Errors this module raises. A host's own fetch closure throws whatever it likes.
public enum IngestKeyError: Error, Sendable {
    /// The host's fetch closure returned an empty string. Treated as an error rather than cached,
    /// because an empty HMAC key would sign every request identically and fail every one of them.
    case emptyKey
}

/// An ``IngestKeyProvider`` that asks the host once and keeps the answer in the keychain.
///
/// The host supplies only the network call to *its own* backend. Everything else — caching, the
/// single-flight guard, discarding on 401 — is here, because every integrator would otherwise write
/// the same three bugs: re-fetching on every report, two concurrent fetches on a cold start, and a
/// key cached in `UserDefaults`.
///
/// Storage matches the SDK's own identity item: `kSecClassGenericPassword`, non-synchronizable, and
/// `AfterFirstUnlockThisDeviceOnly` so it is readable in the background after first unlock but never
/// migrated to new hardware by a backup or device transfer. A key that followed a restore onto a
/// different device would be a key for an installation that no longer exists there.
///
/// This duplicates a little of the SDK's internal `KeychainStore` rather than making that type
/// public: the alternative is widening `TouchGuard`'s public API for a detail of an optional module,
/// and the two items want different services and different lifetimes anyway.
public actor KeychainIngestKeyProvider: IngestKeyProvider {

    /// Fetches the key for one installation from the host's own authenticated backend.
    ///
    /// Called at most once per installation per cold start (and again after a 401). It is handed the
    /// installation id precisely so the host's backend can bind the key it provisions to the install
    /// that asked, rather than trusting whatever id later shows up in a header.
    public typealias Fetch = @Sendable (String) async throws -> String

    /// Keychain item service. Distinct from the SDK's identity service so erasing one is possible
    /// without touching the other.
    public static let defaultService = "com.touchguard.ingest"

    private let fetch: Fetch
    private let store: IngestKeyStore
    private let logger: TransportLog

    /// Nil unless a fetch is in flight. Actors are reentrant across `await`, so without this two
    /// reports racing on a cold start would both call the host's backend — and with a rotating
    /// endpoint the second minted key would invalidate the first, which the first request is already
    /// signing with.
    private var inFlight: Task<String, Error>?

    public init(
        service: String = KeychainIngestKeyProvider.defaultService,
        debugLogging: Bool = false,
        fetch: @escaping Fetch
    ) {
        self.init(store: KeychainIngestKeyStore(service: service), debugLogging: debugLogging, fetch: fetch)
    }

    /// Injectable store, for tests and for a host that has its own secure storage.
    public init(store: IngestKeyStore, debugLogging: Bool = false, fetch: @escaping Fetch) {
        self.store = store
        self.fetch = fetch
        self.logger = TransportLog(enabled: debugLogging)
    }

    public func ingestKey(forInstallation installationId: String) async throws -> String {
        if let cached = store.key(forInstallation: installationId), !cached.isEmpty {
            return cached
        }
        if let inFlight {
            // Someone else is already asking. Await their answer rather than starting a second fetch.
            return try await inFlight.value
        }

        let task = Task { [fetch, store, logger] () throws -> String in
            let fetched = try await fetch(installationId)
            guard !fetched.isEmpty else { throw IngestKeyError.emptyKey }
            if !store.setKey(fetched, forInstallation: installationId) {
                // Not fatal: the key works for this process, it just has to be re-fetched next
                // launch. Reported because it turns one request per install into one per launch.
                logger.warn("ingest key could not be stored; it is memory-only for this process")
            }
            return fetched
        }
        inFlight = task
        defer { inFlight = nil }
        return try await task.value
    }

    public func discardIngestKey(forInstallation installationId: String) async {
        store.removeKey(forInstallation: installationId)
        inFlight = nil
        logger.debug("discarded the stored ingest key; the next report will fetch a fresh one")
    }
}

// ------------------------------------------------------------------------------------------------
// Storage
// ------------------------------------------------------------------------------------------------

/// Where a fetched key is kept between reports.
///
/// Public because a host with its own secure storage — a hardware-backed enclave wrapper, or a policy
/// of never writing a credential to disk — should be able to supply it, and because it is the seam
/// the tests use instead of a keychain.
public protocol IngestKeyStore: Sendable {
    func key(forInstallation installationId: String) -> String?
    /// - Returns: false when the write did not become durable, which the caller reports rather than
    ///   hides: the key still works for this process.
    @discardableResult func setKey(_ key: String, forInstallation installationId: String) -> Bool
    func removeKey(forInstallation installationId: String)
}

public struct KeychainIngestKeyStore: IngestKeyStore {

    private let service: String

    public init(service: String = KeychainIngestKeyProvider.defaultService) {
        self.service = service
    }

    /// Keyed by installation id, so a re-provisioned installation cannot read the previous one's key.
    private func baseQuery(_ installationId: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: installationId,
            kSecAttrSynchronizable as String: false,
        ]
    }

    public func key(forInstallation installationId: String) -> String? {
        var query = baseQuery(installationId)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    @discardableResult
    public func setKey(_ key: String, forInstallation installationId: String) -> Bool {
        guard let data = key.data(using: .utf8) else { return false }
        var attributes = baseQuery(installationId)
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

        let status = SecItemAdd(attributes as CFDictionary, nil)
        if status == errSecSuccess { return true }
        if status == errSecDuplicateItem {
            // A rotation, or a race with another launch. Overwrite: two keys for one installation
            // cannot both be live, and the newer one is the one the server just minted.
            let update = [kSecValueData as String: data] as CFDictionary
            return SecItemUpdate(baseQuery(installationId) as CFDictionary, update) == errSecSuccess
        }
        return false
    }

    public func removeKey(forInstallation installationId: String) {
        SecItemDelete(baseQuery(installationId) as CFDictionary)
    }
}

/// In-memory storage. Used by the tests, and a reasonable choice for a host that would rather
/// re-fetch every launch than persist a credential at all.
public final class InMemoryIngestKeyStore: IngestKeyStore, @unchecked Sendable {
    private let lock = NSLock()
    private var keys: [String: String] = [:]

    public init() {}

    public func key(forInstallation installationId: String) -> String? {
        lock.lock(); defer { lock.unlock() }
        return keys[installationId]
    }

    @discardableResult
    public func setKey(_ key: String, forInstallation installationId: String) -> Bool {
        lock.lock(); keys[installationId] = key; lock.unlock()
        return false // memory-only: honest about not being durable
    }

    public func removeKey(forInstallation installationId: String) {
        lock.lock(); keys.removeValue(forKey: installationId); lock.unlock()
    }
}

extension KeychainIngestKeyProvider {
    /// A provider that keeps the fetched key in memory only, for a host that does not want a
    /// credential on disk. Costs one fetch per cold start.
    public static func inMemory(
        debugLogging: Bool = false,
        fetch: @escaping Fetch
    ) -> KeychainIngestKeyProvider {
        KeychainIngestKeyProvider(
            store: InMemoryIngestKeyStore(), debugLogging: debugLogging, fetch: fetch
        )
    }
}
