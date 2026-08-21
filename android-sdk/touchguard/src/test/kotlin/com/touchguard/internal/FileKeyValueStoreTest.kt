package com.touchguard.internal

import java.io.File
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * The fallback identity store — the one that runs when the keystore is broken.
 *
 * It exists because `EncryptedSharedPreferences` genuinely fails on some devices, which means this
 * code path runs exactly on the devices nobody tests on. Its directory is
 * `Context.getNoBackupFilesDir()` in production: Auto Backup and device-to-device transfer copy
 * `shared_prefs`, so a plaintext installation id kept there would survive a restore onto a new
 * device and become the cross-device identifier this project refuses to build. On the encrypted path
 * a restore is self-limiting — the Keystore master key is non-exportable, so the restored file
 * cannot be read and a fresh id is minted — but the fallback has no such protection and therefore
 * has to be placed somewhere backup never reaches.
 *
 * This test can only cover the read/write/remove contract and the sanitisation; that the directory
 * itself is excluded from backup is a property of the Android platform API being used, asserted at
 * the call site in [AndroidKeyValueStore].
 */
class FileKeyValueStoreTest {

    @get:Rule
    val temp: TemporaryFolder = TemporaryFolder()

    @Test
    fun `a value written is the value read back`() {
        val store = FileKeyValueStore(File(temp.root, "touchguard"))
        val id = UUID.randomUUID().toString()

        store.putString(InstallationStore.KEY, id)

        assertEquals(id, store.getString(InstallationStore.KEY))
    }

    @Test
    fun `the value survives a new store over the same directory`() {
        // The scenario that matters: the process restarts and the installation id must be the same
        // one, or every launch would look like a new installation.
        val dir = File(temp.root, "touchguard")
        FileKeyValueStore(dir).putString(InstallationStore.KEY, "installation-1")

        assertEquals("installation-1", FileKeyValueStore(dir).getString(InstallationStore.KEY))
    }

    @Test
    fun `the directory is created on demand`() {
        val dir = File(temp.root, "missing/nested/touchguard")
        assertFalse(dir.exists())

        FileKeyValueStore(dir).putString(InstallationStore.KEY, "installation-1")

        assertTrue(dir.isDirectory)
    }

    @Test
    fun `a missing value reads as null rather than throwing`() {
        assertNull(FileKeyValueStore(File(temp.root, "empty")).getString(InstallationStore.KEY))
    }

    @Test
    fun `an unreadable directory reads as null rather than throwing`() {
        // A file where the directory should be: every read must degrade to "no value" so that
        // InstallationStore mints a fresh id instead of the SDK failing (§85).
        val notADirectory = File(temp.root, "occupied")
        notADirectory.writeText("in the way")

        val store = FileKeyValueStore(notADirectory)

        assertNull(store.getString(InstallationStore.KEY))
        store.putString(InstallationStore.KEY, "installation-1")
        assertNull(store.getString(InstallationStore.KEY))
    }

    @Test
    fun `an empty or blank file reads as null so a fresh id is minted`() {
        val dir = temp.newFolder("touchguard")
        File(dir, InstallationStore.KEY).writeText("   \n")

        assertNull(FileKeyValueStore(dir).getString(InstallationStore.KEY))
    }

    @Test
    fun `remove deletes the value`() {
        val store = FileKeyValueStore(File(temp.root, "touchguard"))
        store.putString(InstallationStore.KEY, "installation-1")

        store.remove(InstallationStore.KEY)

        assertNull(store.getString(InstallationStore.KEY))
    }

    @Test
    fun `a key cannot escape the directory it was given`() {
        // Keys are SDK-internal constants today, so this is defence against a future edit rather
        // than against a caller: a key containing `..` must not become a write outside the store.
        val dir = File(temp.root, "touchguard")
        val store = FileKeyValueStore(dir)

        store.putString("../../escaped", "installation-1")

        assertFalse(File(temp.root.parentFile, "escaped").exists())
        assertFalse(File(temp.root, "escaped").exists())
        assertEquals(listOf("escaped"), dir.list()?.toList())
    }
}
