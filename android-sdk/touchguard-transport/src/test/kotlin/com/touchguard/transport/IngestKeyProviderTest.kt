package com.touchguard.transport

import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class IngestKeyProviderTest {

    /** `assertThrows` cannot be used around a suspending call, so failures are caught by hand. */
    private inline fun failure(block: () -> Unit): Throwable? =
        try {
            block()
            null
        } catch (t: Throwable) {
            t
        }

    @Test
    fun `the key is fetched once and reused`() = runTest {
        val fetch = CountingFetch()
        val provider = CachingIngestKeyProvider(InMemoryIngestKeyStore(), fetch.lambda)

        assertEquals("fetched-key", provider.ingestKey(Payloads.INSTALLATION_ID))
        assertEquals("fetched-key", provider.ingestKey(Payloads.INSTALLATION_ID))
        assertEquals("fetched-key", provider.ingestKey(Payloads.INSTALLATION_ID))
        assertEquals(1, fetch.calls)
    }

    @Test
    fun `a stored key is used without asking the host at all`() = runTest {
        val store = InMemoryIngestKeyStore().apply { setKey(Payloads.INSTALLATION_ID, "already-here") }
        val fetch = CountingFetch()

        assertEquals(
            "already-here",
            CachingIngestKeyProvider(store, fetch.lambda).ingestKey(Payloads.INSTALLATION_ID),
        )
        assertEquals(0, fetch.calls)
    }

    /**
     * Two reports racing on a cold start must make one network call. Against a *rotating* provisioning
     * endpoint the second minted key invalidates the first — which the first request is already
     * signing with — so this is a 401 nobody could explain, not merely a wasted request.
     *
     * The fetch suspends, which is what makes the race real: without a suspension point the first
     * caller would finish before the second started and the test would pass for the wrong reason.
     */
    @Test
    fun `concurrent callers cause one fetch, not two`() = runTest {
        var calls = 0
        val provider = CachingIngestKeyProvider(InMemoryIngestKeyStore()) {
            calls++
            delay(50)
            "fetched-key"
        }

        val keys = (1..8).map { async { provider.ingestKey(Payloads.INSTALLATION_ID) } }.awaitAll()

        assertEquals(1, calls)
        assertTrue(keys.all { it == "fetched-key" })
    }

    /** Keyed by installation id, so a re-provisioned installation cannot read the previous one's key. */
    @Test
    fun `each installation gets its own key`() = runTest {
        var next = 0
        val provider = CachingIngestKeyProvider(InMemoryIngestKeyStore()) { "key-${next++}" }

        assertEquals("key-0", provider.ingestKey("install-a"))
        assertEquals("key-1", provider.ingestKey("install-b"))
        assertEquals("key-0", provider.ingestKey("install-a"))
    }

    /** An empty key would sign every request identically and fail every one of them. */
    @Test
    fun `an empty fetched key is an error, not a cached value`() = runTest {
        val store = InMemoryIngestKeyStore()
        val provider = CachingIngestKeyProvider(store) { "" }

        assertTrue(failure { provider.ingestKey(Payloads.INSTALLATION_ID) } is EmptyIngestKeyException)
        assertNull(store.key(Payloads.INSTALLATION_ID))
    }

    @Test
    fun `a discard makes the next call fetch again`() = runTest {
        val fetch = CountingFetch()
        val store = InMemoryIngestKeyStore()
        val provider = CachingIngestKeyProvider(store, fetch.lambda)

        provider.ingestKey(Payloads.INSTALLATION_ID)
        provider.discardIngestKey(Payloads.INSTALLATION_ID)

        assertNull(store.key(Payloads.INSTALLATION_ID))
        provider.ingestKey(Payloads.INSTALLATION_ID)
        assertEquals(2, fetch.calls)
    }

    @Test
    fun `a failing fetch propagates and caches nothing`() = runTest {
        val store = InMemoryIngestKeyStore()
        val provider = CachingIngestKeyProvider(store) { throw IOException("backend down") }

        assertTrue(failure { provider.ingestKey(Payloads.INSTALLATION_ID) } is IOException)
        assertNull(store.key(Payloads.INSTALLATION_ID))
    }

    /**
     * A failed fetch must not wedge the provider. The gate is released either way, so the next report
     * gets a real attempt rather than a permanently locked mutex.
     */
    @Test
    fun `a failed fetch does not block the next attempt`() = runTest {
        var attempts = 0
        val provider = CachingIngestKeyProvider(InMemoryIngestKeyStore()) {
            attempts++
            if (attempts == 1) throw IOException("transient") else "eventual-key"
        }

        assertTrue(failure { provider.ingestKey(Payloads.INSTALLATION_ID) } is IOException)
        assertEquals("eventual-key", provider.ingestKey(Payloads.INSTALLATION_ID))
    }

    /** The in-memory store reports its own lack of durability rather than claiming a write landed. */
    @Test
    fun `the in-memory store admits it is not durable`() {
        assertEquals(false, InMemoryIngestKeyStore().setKey("i", "k"))
    }
}
