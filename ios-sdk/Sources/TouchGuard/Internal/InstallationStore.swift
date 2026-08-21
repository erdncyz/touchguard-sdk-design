import Foundation
import Security

/// The one thing TouchGuard persists. A protocol so the logic is testable without the keychain.
protocol KeyValueStore: Sendable {
    func string(forKey key: String) -> String?
    /// - Returns: true if the value is now durable. False means it is memory-only for this process,
    ///   which the debug snapshot reports rather than hiding.
    @discardableResult func setString(_ value: String, forKey key: String) -> Bool
    func remove(_ key: String)
}

/// The installation identity: a random UUID, and nothing else.
///
/// What this deliberately is **not**: `identifierForVendor`, advertising identifier, serial number,
/// MAC address, or any hash of those. It carries zero device information, so it cannot be joined
/// against another app's data or used to recognise the person behind it.
///
/// One honest platform difference from Android: app-scoped preferences are removed on uninstall, so
/// the Android identity always resets. Keychain deletion on uninstall is platform-defined and iOS
/// has, in various releases, preserved keychain items across a reinstall. The item is stored
/// non-synchronizable and `ThisDeviceOnly` so it never leaves the device, but it may outlive an
/// uninstall. It remains a random UUID that reveals nothing; see docs/privacy.md.
final class InstallationStore: @unchecked Sendable {

    static let key = "installation_id"
    static let service = "com.touchguard.identity"

    private let store: KeyValueStore
    private let generate: @Sendable () -> String
    private let lock = NSLock()
    private var cached: String?
    private var persisted = true

    /// - Parameter generate: injectable so tests can assert "generated once, reused thereafter".
    init(store: KeyValueStore, generate: @escaping @Sendable () -> String = { UUID().uuidString }) {
        self.store = store
        self.generate = generate
    }

    /// False when the store refused the write and the id lives only in this process's memory.
    var isPersisted: Bool {
        lock.lock(); defer { lock.unlock() }
        return persisted
    }

    /// Read-or-create. Idempotent: the second call returns the first call's value.
    func installationId() -> String {
        lock.lock()
        defer { lock.unlock() }
        if let cached { return cached }
        if let existing = store.string(forKey: Self.key),
           !existing.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            cached = existing
            return existing
        }
        let fresh = generate()
        persisted = store.setString(fresh, forKey: Self.key)
        cached = fresh
        return fresh
    }

    /// Not part of the public API. Exists for the identity tests and for a GDPR erasure path.
    func forget() {
        lock.lock()
        cached = nil
        persisted = true
        store.remove(Self.key)
        lock.unlock()
    }
}

/// Keychain-backed store.
///
/// `kSecClassGenericPassword` with:
///  - `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` — readable in the background after the
///    first unlock (a session can start from a push-launched app), but never migrated to a new
///    device by a backup or transfer, so the identity cannot follow a person onto new hardware.
///  - `kSecAttrSynchronizable: false` — explicitly not in iCloud Keychain, so it does not become a
///    cross-device identifier.
///
/// No access group is set, so the item is confined to this app's own keychain and cannot be read by
/// a sibling app from the same vendor.
///
/// A failed write is logged and reported, not thrown: an SDK that crashed the host app because the
/// keychain was locked would be a worse product than one that runs with a per-process identity.
struct KeychainStore: KeyValueStore {

    private let service: String

    init(service: String = InstallationStore.service) {
        self.service = service
    }

    private func baseQuery(_ key: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: key,
            kSecAttrSynchronizable as String: false,
        ]
    }

    func string(forKey key: String) -> String? {
        var query = baseQuery(key)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess else {
            if status != errSecItemNotFound {
                Log.w("keychain read failed with status \(status)")
            }
            return nil
        }
        guard let data = item as? Data, let value = String(data: data, encoding: .utf8) else {
            return nil
        }
        return value
    }

    @discardableResult
    func setString(_ value: String, forKey key: String) -> Bool {
        guard let data = value.data(using: .utf8) else { return false }
        var attributes = baseQuery(key)
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

        let status = SecItemAdd(attributes as CFDictionary, nil)
        if status == errSecSuccess { return true }

        if status == errSecDuplicateItem {
            // Another thread or a previous launch won the race. Overwrite rather than fail, so the
            // caller's freshly generated id and the stored one cannot diverge.
            let update = [kSecValueData as String: data] as CFDictionary
            let updateStatus = SecItemUpdate(baseQuery(key) as CFDictionary, update)
            if updateStatus == errSecSuccess { return true }
            Log.w("keychain update failed with status \(updateStatus)")
            return false
        }

        Log.w("keychain write failed with status \(status); identity is memory-only")
        return false
    }

    func remove(_ key: String) {
        let status = SecItemDelete(baseQuery(key) as CFDictionary)
        if status != errSecSuccess && status != errSecItemNotFound {
            Log.w("keychain delete failed with status \(status)")
        }
    }
}

/// In-memory fallback, used when the keychain is unavailable and by the test suite.
final class InMemoryStore: KeyValueStore, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: String] = [:]

    init() {}

    func string(forKey key: String) -> String? {
        lock.lock(); defer { lock.unlock() }
        return values[key]
    }

    @discardableResult
    func setString(_ value: String, forKey key: String) -> Bool {
        lock.lock(); values[key] = value; lock.unlock()
        return false // memory-only: honest about not being durable
    }

    func remove(_ key: String) {
        lock.lock(); values.removeValue(forKey: key); lock.unlock()
    }
}
