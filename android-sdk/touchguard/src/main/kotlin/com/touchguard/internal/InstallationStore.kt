package com.touchguard.internal

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.io.File
import java.util.UUID

/** The one thing TouchGuard persists. An interface so the logic is testable without Android. */
internal interface KeyValueStore {
    fun getString(key: String): String?
    fun putString(key: String, value: String)
    fun remove(key: String)
}

/**
 * The installation identity: a random UUID, and nothing else.
 *
 * What this deliberately is **not**: IMEI, MAC address, advertising id, hardware serial,
 * `ANDROID_ID`, or any hash of those. It carries zero device information, so it cannot be joined
 * against another app's data or used to recognise the person behind it. It lives in app-scoped
 * storage, so uninstalling changes it — that is the intended property, not a shortcoming. An
 * identifier that survives uninstall is exactly the kind of tracking this project refuses to do.
 *
 * @param generate injectable so tests can assert "generated once, reused thereafter".
 */
internal class InstallationStore(
    private val store: KeyValueStore,
    private val generate: () -> String = { UUID.randomUUID().toString() },
) {
    private var cached: String? = null

    /** Read-or-create. Idempotent: the second call returns the first call's value. */
    fun installationId(): String {
        cached?.let { return it }
        synchronized(this) {
            cached?.let { return it }
            val existing = store.getString(KEY)
            if (existing != null && existing.isNotBlank()) {
                cached = existing
                return existing
            }
            val fresh = generate()
            store.putString(KEY, fresh)
            cached = fresh
            return fresh
        }
    }

    /** Not part of the public API. Exists for the identity tests and for a GDPR erasure path. */
    fun forget() {
        synchronized(this) {
            cached = null
            store.remove(KEY)
        }
    }

    companion object {
        const val KEY: String = "installation_id"
        const val FILE: String = "touchguard_identity"
    }
}

/**
 * One value per file, in a directory the caller chooses.
 *
 * Split out from [AndroidKeyValueStore] with no Android type in its signature so the fallback path
 * is unit-testable on the JVM. It is the path that runs on the devices where the keystore is broken
 * — precisely the devices nobody tests on — so leaving it uncovered would put the least reliable
 * code in the least examined place.
 */
internal class FileKeyValueStore(private val dir: File) : KeyValueStore {

    override fun getString(key: String): String? = try {
        fileFor(key).takeIf { it.isFile }?.readText()?.trim()?.takeIf { it.isNotEmpty() }
    } catch (t: Throwable) {
        Log.w("could not read $key", t)
        null
    }

    override fun putString(key: String, value: String) {
        try {
            dir.mkdirs()
            fileFor(key).writeText(value)
        } catch (t: Throwable) {
            Log.w("could not persist $key", t)
        }
    }

    override fun remove(key: String) {
        try {
            fileFor(key).delete()
        } catch (t: Throwable) {
            Log.w("could not remove $key", t)
        }
    }

    /** Keys are SDK-internal constants, but sanitised anyway so no key can escape [dir]. */
    private fun fileFor(key: String): File =
        File(dir, key.filter { it.isLetterOrDigit() || it == '_' }.ifEmpty { "value" })
}

/**
 * `EncryptedSharedPreferences`, with a no-backup-file fallback.
 *
 * The fallback exists because keystore initialisation genuinely fails on a small number of
 * devices (corrupt keystore after a bad OTA, some heavily modified ROMs), and an SDK that
 * hard-crashes the host app there would be a worse product. The tradeoff is acceptable *because
 * of what is stored*: a random UUID that reveals nothing about the device or the person. Nothing
 * secret is ever written here, so degrading to plaintext degrades no secret.
 *
 * The fallback writes to [Context.getNoBackupFilesDir] rather than to plain `SharedPreferences`,
 * and that choice is load-bearing rather than incidental. Auto Backup and device-to-device transfer
 * are enabled by default in host apps, and they copy `shared_prefs`. On the encrypted path a
 * restore is harmless: the Keystore master key is non-exportable, so the restored file cannot be
 * decrypted, the read fails, and a fresh id is minted. On a *plaintext* path the value would restore
 * intact — and an installation id that follows a person onto a new device is precisely the
 * cross-device identifier this project refuses to build (§7, §8). `noBackupFilesDir` is the
 * documented "never backed up, never restored" location, which makes the fallback match the iOS
 * store's `ThisDeviceOnly` guarantee instead of quietly being weaker than it.
 *
 * [encrypted] records which path was taken so the debug snapshot can report it honestly.
 */
internal class AndroidKeyValueStore(context: Context) : KeyValueStore {

    var encrypted: Boolean = false
        private set

    private val prefs: SharedPreferences? = openPrefs(context)

    /** Only built when [prefs] is null: the keystore was unavailable. */
    private val fallback: FileKeyValueStore? =
        if (prefs != null) {
            null
        } else {
            runCatching { FileKeyValueStore(File(context.noBackupFilesDir, DIR)) }.getOrNull()
        }

    private fun openPrefs(context: Context): SharedPreferences? {
        return try {
            val key = MasterKey.Builder(context, MASTER_KEY_ALIAS)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()
            val p = EncryptedSharedPreferences.create(
                context,
                InstallationStore.FILE,
                key,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
            encrypted = true
            p
        } catch (t: Throwable) {
            Log.w("encrypted preferences unavailable; falling back to no-backup file storage", t)
            encrypted = false
            null
        }
    }

    override fun getString(key: String): String? = try {
        val p = prefs
        if (p != null) p.getString(key, null) else fallback?.getString(key)
    } catch (t: Throwable) {
        // A decryption failure (key rotated away, storage corrupted) must read as "no value",
        // which makes the next call mint a new installation id rather than throw.
        Log.w("could not read $key", t)
        null
    }

    override fun putString(key: String, value: String) {
        try {
            val p = prefs
            if (p != null) p.edit().putString(key, value).apply() else fallback?.putString(key, value)
        } catch (t: Throwable) {
            Log.w("could not persist $key", t)
        }
    }

    override fun remove(key: String) {
        try {
            val p = prefs
            if (p != null) p.edit().remove(key).apply() else fallback?.remove(key)
        } catch (t: Throwable) {
            Log.w("could not remove $key", t)
        }
    }

    private companion object {
        const val MASTER_KEY_ALIAS = "touchguard_master_key"
        const val DIR = "touchguard"
    }
}
