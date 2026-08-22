package com.touchguard.transport

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HttpTelemetryTransportTest {

    // --------------------------------------------------------------------------------------------
    // Signing
    // --------------------------------------------------------------------------------------------

    /**
     * A fixed vector produced by the *backend's* `app.security.sign`, not by this implementation.
     *
     * Two ports of one format agreeing with each other proves nothing if both were written from the
     * same misreading. This value came out of the Python side — and the Swift port asserts the same
     * one in `HTTPTelemetryTransportTests` — so a change to any implementation's signing string
     * breaks a test rather than breaking ingest in production.
     */
    @Test
    fun `signature matches the backend's vector`() {
        val signature = HttpTelemetryTransport.sign(
            body = """{"a":1}""".toByteArray(),
            timestamp = 1_700_000_000_000,
            nonce = "fixed-nonce",
            key = "0123456789abcdef",
        )
        assertEquals("74371ff1f3070986e347d333fc716deb3ca514fc284140014a35c4a88812b7a0", signature)
    }

    @Test
    fun `signature covers the exact bytes sent`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration(), FakeKeyProvider(mutableListOf("the-key")), sender, now = { 1_700_000_000_000 },
        )

        assertTrue(transport.send(Payloads.balanced()))

        val request = sender.lastRequest!!
        val timestamp = request.headers["X-TG-Timestamp"]!!.toLong()
        val nonce = request.headers["X-TG-Nonce"]!!
        // Re-derived from the body that was actually transmitted, so a transport that signed one
        // serialization and sent another would fail here.
        assertEquals(
            HttpTelemetryTransport.sign(request.body, timestamp, nonce, "the-key"),
            request.headers["X-TG-Signature"],
        )
    }

    @Test
    fun `request carries every header ingest requires`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(configuration(), FakeKeyProvider(), sender)
        transport.send(Payloads.balanced())

        val request = sender.lastRequest!!
        assertEquals("https://risk.example.com/v1/results", request.url)
        assertEquals("POST", request.method)
        assertEquals("application/json", request.headers["Content-Type"])
        assertNotNull(request.headers["X-TG-Timestamp"])
        assertNotNull(request.headers["X-TG-Nonce"])
        // The header and the body must agree, or ingest answers 400 on the mismatch check.
        assertEquals(Payloads.INSTALLATION_ID, request.headers["X-TG-Installation"])
        assertTrue(String(request.body).contains("\"installationId\":\"${Payloads.INSTALLATION_ID}\""))
    }

    /** The credential authenticates by signing; it is never itself transmitted. */
    @Test
    fun `the key is never sent as a header or in the body`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration(), FakeKeyProvider(mutableListOf("super-secret-key")), sender,
        )
        transport.send(Payloads.balanced())

        val request = sender.lastRequest!!
        for (value in request.headers.values) assertFalse(value.contains("super-secret-key"))
        assertFalse(String(request.body).contains("super-secret-key"))
    }

    /** A fresh nonce per attempt, or a retry would earn a 409 for a replay that never happened. */
    @Test
    fun `each attempt gets its own nonce`() = runTest {
        val sender = FakeSender.answering(401, 202)
        val transport = HttpTelemetryTransport(configuration(), FakeKeyProvider(), sender)
        transport.send(Payloads.strict())

        assertEquals(2, sender.requestCount)
        assertTrue(sender.requests[0].headers["X-TG-Nonce"] != sender.requests[1].headers["X-TG-Nonce"])
    }

    // --------------------------------------------------------------------------------------------
    // Transport-level policy
    // --------------------------------------------------------------------------------------------

    @Test
    fun `plaintext http is refused by default`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration("http://192.168.1.10:8000"), FakeKeyProvider(), sender,
        )

        // Refused locally rather than sent and hoped about: telemetry over http can be rewritten in
        // flight, and an attacker rewriting AUTOMATION to HUMAN defeats the whole feature.
        assertFalse(transport.send(Payloads.strict()))
        assertEquals(0, sender.requestCount)
    }

    @Test
    fun `plaintext http is allowed when explicitly opted in`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration("http://192.168.1.10:8000", insecure = true), FakeKeyProvider(), sender,
        )

        assertTrue(transport.send(Payloads.strict()))
        assertEquals(1, sender.requestCount)
    }

    @Test
    fun `a non-http scheme is refused`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration("ftp://risk.example.com", insecure = true), FakeKeyProvider(), sender,
        )

        assertFalse(transport.send(Payloads.strict()))
        assertEquals(0, sender.requestCount)
    }

    @Test
    fun `nothing is sent when no key can be obtained`() = runTest {
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration(),
            FakeKeyProvider(throwOnFetch = EnrollmentRefusedException()),
            sender,
        )

        // Unsigned traffic is pointless — ingest would refuse it — so nothing is sent at all.
        assertFalse(transport.send(Payloads.strict()))
        assertEquals(0, sender.requestCount)
    }

    @Test
    fun `a network failure is not reported as delivered`() = runTest {
        val sender = FakeSender.offline()
        val transport = HttpTelemetryTransport(configuration(), FakeKeyProvider(), sender)

        assertFalse(transport.send(Payloads.strict()))
        assertEquals(1, sender.requestCount)
    }

    // --------------------------------------------------------------------------------------------
    // The rate gate
    // --------------------------------------------------------------------------------------------

    @Test
    fun `reports are not sent more often than the configured interval`() = runTest {
        var clock = 1_000_000L
        val sender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration(intervalMillis = 5_000), FakeKeyProvider(), sender, now = { clock },
        )

        assertTrue(transport.send(Payloads.strict()))
        assertFalse(transport.send(Payloads.strict()))
        clock += 4_999
        assertFalse(transport.send(Payloads.strict()))
        clock += 1
        assertTrue(transport.send(Payloads.strict()))
        assertEquals(2, sender.requestCount)
    }

    /**
     * The slot is spent on the attempt, not on success. Gating only successes would let a server that
     * is down be retried on every analysis — several times a second — for as long as it is down.
     */
    @Test
    fun `a failed attempt still spends the slot`() = runTest {
        var clock = 1_000_000L
        val sender = FakeSender.answering(500)
        val transport = HttpTelemetryTransport(
            configuration(intervalMillis = 5_000), FakeKeyProvider(), sender, now = { clock },
        )

        assertFalse(transport.send(Payloads.strict()))
        clock += 100
        assertFalse(transport.send(Payloads.strict()))
        assertEquals(1, sender.requestCount)
    }

    @Test
    fun `a 429 pushes the next attempt out by Retry-After`() = runTest {
        var clock = 1_000_000L
        val sender = FakeSender(mutableListOf(HttpResponse(429, headers = mapOf("Retry-After" to "60"))))
        val transport = HttpTelemetryTransport(
            configuration(intervalMillis = 5_000), FakeKeyProvider(), sender, now = { clock },
        )

        assertFalse(transport.send(Payloads.strict()))
        // Past the ordinary interval, but well inside the window the server asked for.
        clock += 30_000
        assertFalse(transport.send(Payloads.strict()))
        assertEquals(1, sender.requestCount)

        clock += 30_001
        transport.send(Payloads.strict())
        assertEquals(2, sender.requestCount)
    }

    @Test
    fun `retry-after is parsed only in the delta-seconds form`() {
        assertEquals(60.0, HttpResponse(429, headers = mapOf("Retry-After" to " 60 ")).retryAfterSeconds!!, 0.0)
        // The HTTP-date form is legal but the backend never sends it; guessing at it would be worse
        // than falling back to the configured interval.
        assertNull(HttpResponse(429, headers = mapOf("Retry-After" to "Wed, 21 Oct 2026 07:28:00 GMT")).retryAfterSeconds)
        assertNull(HttpResponse(429).retryAfterSeconds)
    }

    // --------------------------------------------------------------------------------------------
    // Key lifecycle
    // --------------------------------------------------------------------------------------------

    /**
     * A server-side rotation cannot notify the device, so a 401 is the only signal that a cached key
     * has stopped being valid.
     */
    @Test
    fun `a 401 discards the key and retries once with the fresh one`() = runTest {
        val sender = FakeSender.answering(401, 202)
        val keys = FakeKeyProvider(mutableListOf("stale-key", "fresh-key"))
        val transport = HttpTelemetryTransport(configuration(), keys, sender)

        assertTrue(transport.send(Payloads.strict()))
        assertEquals(1, keys.discards)
        assertEquals(listOf("stale-key", "fresh-key"), keys.handedOut)

        val first = sender.requests[0]
        val second = sender.requests[1]
        assertEquals(
            HttpTelemetryTransport.sign(
                first.body, first.headers["X-TG-Timestamp"]!!.toLong(), first.headers["X-TG-Nonce"]!!, "stale-key",
            ),
            first.headers["X-TG-Signature"],
        )
        assertEquals(
            HttpTelemetryTransport.sign(
                second.body, second.headers["X-TG-Timestamp"]!!.toLong(), second.headers["X-TG-Nonce"]!!, "fresh-key",
            ),
            second.headers["X-TG-Signature"],
        )
    }

    /**
     * One retry, never a loop: a device whose key was genuinely revoked would otherwise hammer the
     * provisioning path on every analysis.
     */
    @Test
    fun `a second 401 gives up`() = runTest {
        val sender = FakeSender.answering(401, 401)
        val keys = FakeKeyProvider(mutableListOf("a", "b"))
        val transport = HttpTelemetryTransport(configuration(), keys, sender)

        assertFalse(transport.send(Payloads.strict()))
        assertEquals(2, sender.requestCount)
        assertEquals(1, keys.discards)
    }

    @Test
    fun `a 400 is not retried`() = runTest {
        val sender = FakeSender.answering(400, 202)
        val keys = FakeKeyProvider()
        val transport = HttpTelemetryTransport(configuration(), keys, sender)

        // A retry would send the same bytes and fail the same way, and the key is not the problem.
        assertFalse(transport.send(Payloads.strict()))
        assertEquals(1, sender.requestCount)
        assertEquals(0, keys.discards)
    }
}
