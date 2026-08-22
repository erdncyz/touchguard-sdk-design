package com.touchguard.transport

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Where an installation's ingest key comes from.
 *
 * The key is minted per installation, so that a leaked key forges one installation's telemetry
 * rather than the fleet's and can be revoked alone (§95). Nothing in this SDK can decide *who* is
 * entitled to one, which is exactly why this is an interface and not an implementation: only the
 * host's backend knows whether the caller is a genuine logged-in install.
 */
public interface IngestKeyProvider {

    /**
     * The key to sign with. Called before every report, so an implementation is expected to cache;
     * [CachingIngestKeyProvider] does.
     */
    public suspend fun ingestKey(installationId: String): String

    /**
     * Called when the server rejected a signature made with the key this provider returned.
     *
     * The contract is "forget it, so the next [ingestKey] fetches a fresh one". A rotation on the
     * server has no way to notify the device, so a 401 is the only signal that a cached key has
     * stopped being valid.
     */
    public suspend fun discardIngestKey(installationId: String)
}

/** Raised when a host's fetch returned nothing usable. A host's own fetch throws whatever it likes. */
public class EmptyIngestKeyException : IllegalStateException(
    // Treated as an error rather than cached: an empty HMAC key would sign every request
    // identically and fail every one of them, which looks like a server problem and is not.
    "the ingest key fetch returned an empty string",
)

/**
 * An [IngestKeyProvider] that asks the host once and keeps the answer in encrypted storage.
 *
 * The host supplies only the network call. Everything else — caching, the single-flight guard,
 * discarding on 401 — is here, because every integrator would otherwise write the same three bugs:
 * re-fetching on every report, two concurrent fetches on a cold start, and a key cached in plain
 * `SharedPreferences`.
 *
 * @param fetch fetches the key for one installation. Called at most once per installation per cold
 *   start, and again after a 401. It is handed the installation id precisely so a backend can bind
 *   the key it provisions to the install that asked, rather than trusting whatever id later shows up
 *   in a header.
 */
public class CachingIngestKeyProvider(
    private val store: IngestKeyStore,
    private val fetch: suspend (String) -> String,
) : IngestKeyProvider {

    /**
     * The usual construction: keys at rest in [EncryptedPrefsIngestKeyStore].
     *
     * @param context any context; only the application context is retained.
     */
    public constructor(
        context: Context,
        fetch: suspend (String) -> String,
    ) : this(EncryptedPrefsIngestKeyStore(context), fetch)

    /**
     * Serializes fetches so that two reports racing on a cold start make one network call, not two.
     *
     * Not merely wasteful: against a *rotating* provisioning endpoint the second minted key
     * invalidates the first, which the first request is already signing with — so the race would
     * produce a 401 that no amount of retrying explains.
     */
    private val gate = Mutex()

    override suspend fun ingestKey(installationId: String): String {
        store.key(installationId)?.takeIf { it.isNotEmpty() }?.let { return it }

        return gate.withLock {
            // Re-checked inside the lock: whoever held it before us may have just stored the key,
            // in which case there is nothing left to fetch.
            store.key(installationId)?.takeIf { it.isNotEmpty() }?.let { return@withLock it }

            val fetched = fetch(installationId)
            if (fetched.isEmpty()) throw EmptyIngestKeyException()
            if (!store.setKey(installationId, fetched)) {
                // Not fatal: the key works for this process, it just has to be re-fetched next
                // launch. Reported because it turns one request per install into one per launch.
                TransportLog.w("ingest key could not be stored; it is memory-only for this process")
            }
            fetched
        }
    }

    override suspend fun discardIngestKey(installationId: String) {
        gate.withLock { store.removeKey(installationId) }
        TransportLog.d("discarded the stored ingest key; the next report will fetch a fresh one")
    }
}

// ------------------------------------------------------------------------------------------------
// Storage
// ------------------------------------------------------------------------------------------------

/**
 * Where a fetched key is kept between reports.
 *
 * Public because a host with its own secure storage — a hardware-backed wrapper, or a policy of
 * never writing a credential to disk — should be able to supply it, and because it is the seam the
 * tests use instead of the keystore.
 */
public interface IngestKeyStore {

    public fun key(installationId: String): String?

    /**
     * @return false when the write did not become durable, which the caller reports rather than
     *   hides: the key still works for this process.
     */
    public fun setKey(installationId: String, key: String): Boolean

    public fun removeKey(installationId: String)
}

/**
 * `EncryptedSharedPreferences`, in its own file, keyed by installation id.
 *
 * Its own file rather than the SDK's identity file so that erasing one cannot take the other with
 * it, and keyed by installation id so a re-provisioned installation cannot read the previous one's
 * key.
 *
 * **When the keystore is unavailable this degrades to memory, never to plaintext.** That is the one
 * place this store deliberately differs from the SDK's `InstallationStore`, which does fall back to
 * an unencrypted file. The difference is what is being stored: an installation id is a random UUID
 * that describes neither the device nor the person, so writing it in the clear degrades no secret,
 * while an ingest key is credential material and a plaintext copy of it on disk is the thing §95
 * exists to prevent. The cost of the stricter choice is one extra fetch per launch on a device with
 * a broken keystore, which is the right trade.
 */
public class EncryptedPrefsIngestKeyStore(
    context: Context,
    fileName: String = DEFAULT_FILE,
) : IngestKeyStore {

    private val prefs: SharedPreferences? = open(context.applicationContext, fileName)

    /** Only used when [prefs] is null. Never written to disk. */
    private val memory: IngestKeyStore? = if (prefs == null) InMemoryIngestKeyStore() else null

    /** False when the keystore was unavailable and keys are memory-only for this process. */
    public val isEncrypted: Boolean get() = prefs != null

    private fun open(context: Context, fileName: String): SharedPreferences? = try {
        val masterKey = MasterKey.Builder(context, MASTER_KEY_ALIAS)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        EncryptedSharedPreferences.create(
            context,
            fileName,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    } catch (t: Throwable) {
        TransportLog.w("encrypted storage unavailable; the ingest key will be memory-only", t)
        null
    }

    override fun key(installationId: String): String? = try {
        prefs?.getString(installationId, null) ?: memory?.key(installationId)
    } catch (t: Throwable) {
        // A decryption failure (keystore rotated away, storage corrupted) must read as "no key",
        // so the next call fetches a fresh one rather than throwing on a background report.
        TransportLog.w("could not read the stored ingest key", t)
        null
    }

    override fun setKey(installationId: String, key: String): Boolean {
        val target = prefs ?: return memory?.setKey(installationId, key) ?: false
        return try {
            // commit, not apply: the caller's return value is a durability claim, and `apply` is
            // asynchronous — it would report success before the bytes existed.
            target.edit().putString(installationId, key).commit()
        } catch (t: Throwable) {
            TransportLog.w("could not persist the ingest key", t)
            false
        }
    }

    override fun removeKey(installationId: String) {
        try {
            prefs?.edit()?.remove(installationId)?.apply() ?: memory?.removeKey(installationId)
        } catch (t: Throwable) {
            TransportLog.w("could not remove the stored ingest key", t)
        }
    }

    public companion object {
        /** Distinct from `touchguard_identity`, so the two lifetimes stay independent. */
        public const val DEFAULT_FILE: String = "touchguard_ingest"
        private const val MASTER_KEY_ALIAS = "touchguard_ingest_master_key"
    }
}

/**
 * In-memory storage. Used by the tests, by the keystore-unavailable fallback above, and a reasonable
 * choice for a host that would rather re-fetch every launch than persist a credential at all.
 */
public class InMemoryIngestKeyStore : IngestKeyStore {

    private val keys = HashMap<String, String>()

    override fun key(installationId: String): String? = synchronized(keys) { keys[installationId] }

    override fun setKey(installationId: String, key: String): Boolean {
        synchronized(keys) { keys[installationId] = key }
        return false // memory-only: honest about not being durable
    }

    override fun removeKey(installationId: String) {
        synchronized(keys) { keys.remove(installationId) }
    }
}
