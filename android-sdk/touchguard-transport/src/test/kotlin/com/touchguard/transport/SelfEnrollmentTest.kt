package com.touchguard.transport

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Self-enrollment is the path for an integration whose whole client-side configuration is a base URL.
 * These tests pin the two properties that keep it from being worse than it has to be: it asks with no
 * credential and no body, and it stops asking when the answer will not change.
 */
class SelfEnrollmentTest {

    private fun enrolled(secret: String = "minted-secret", status: Int = 201) =
        FakeSender(mutableListOf(HttpResponse(status, """{"installationId":"x","secret":"$secret"}""".toByteArray())))

    private inline fun failure(block: () -> Unit): Throwable? =
        try {
            block()
            null
        } catch (t: Throwable) {
            t
        }

    @Test
    fun `the secret is claimed from the enroll endpoint`() = runTest {
        val sender = enrolled()
        val key = SelfEnrollment.fetch("https://risk.example.com", sender)(Payloads.INSTALLATION_ID)

        assertEquals("minted-secret", key)
        assertEquals(
            "https://risk.example.com/v1/installations/${Payloads.INSTALLATION_ID}/enroll",
            sender.lastRequest!!.url,
        )
        assertEquals("POST", sender.lastRequest!!.method)
    }

    @Test
    fun `a trailing slash on the base url does not double up`() = runTest {
        val sender = enrolled()
        SelfEnrollment.fetch("https://risk.example.com/", sender)(Payloads.INSTALLATION_ID)

        assertFalse(sender.lastRequest!!.url.contains("//v1"))
    }

    /**
     * No credential is sent, because there is none to send — that is the whole premise, and its cost.
     * No body either: the installation id is in the path, and anything more would be data the server
     * did not ask for.
     */
    @Test
    fun `the request carries no credential and no body`() = runTest {
        val sender = enrolled()
        SelfEnrollment.fetch("https://risk.example.com", sender)(Payloads.INSTALLATION_ID)

        val request = sender.lastRequest!!
        assertEquals(0, request.body.size)
        for (name in request.headers.keys) {
            assertFalse(name.lowercase().contains("authorization"))
            assertFalse(name.lowercase().contains("provisioning"))
        }
    }

    /**
     * A 409 means this installation already enrolled and its key is gone for good. The answer will not
     * change, so the SDK stops asking — otherwise it would call the endpoint every five seconds for the
     * life of the process.
     */
    @Test
    fun `a 409 latches enrollment off for the process`() = runTest {
        val sender = FakeSender.answering(409)
        val fetch = SelfEnrollment.fetch("https://risk.example.com", sender)

        assertTrue(failure { fetch(Payloads.INSTALLATION_ID) } is EnrollmentFailedException)
        assertTrue(failure { fetch(Payloads.INSTALLATION_ID) } is EnrollmentRefusedException)
        assertEquals(1, sender.requestCount)
    }

    /** A 503 means the deployment has self-enrollment switched off. Also settled. */
    @Test
    fun `a 503 latches enrollment off for the process`() = runTest {
        val sender = FakeSender.answering(503)
        val fetch = SelfEnrollment.fetch("https://risk.example.com", sender)

        failure { fetch(Payloads.INSTALLATION_ID) }
        assertTrue(failure { fetch(Payloads.INSTALLATION_ID) } is EnrollmentRefusedException)
        assertEquals(1, sender.requestCount)
    }

    /** A rate limit or a server error *does* change on a retry, so those are not latched. */
    @Test
    fun `a 429 or a 500 is retried on the next report`() = runTest {
        for (status in listOf(429, 500)) {
            val sender = FakeSender.answering(status)
            val fetch = SelfEnrollment.fetch("https://risk.example.com", sender)

            failure { fetch(Payloads.INSTALLATION_ID) }
            assertTrue(failure { fetch(Payloads.INSTALLATION_ID) } is EnrollmentFailedException)
            assertEquals("status $status should be retried", 2, sender.requestCount)
        }
    }

    /** A 2xx with nothing usable in it is a failure, not a key. */
    @Test
    fun `a success with no secret in the body fails`() = runTest {
        val sender = FakeSender(mutableListOf(HttpResponse(201, """{"installationId":"x"}""".toByteArray())))
        val error = failure { SelfEnrollment.fetch("https://risk.example.com", sender)(Payloads.INSTALLATION_ID) }

        assertTrue(error is EnrollmentFailedException)
    }

    /** Each installation enrols for itself; the id in the path is the one that was asked about. */
    @Test
    fun `the installation id in the path is the caller's own`() = runTest {
        val sender = enrolled()
        SelfEnrollment.fetch("https://risk.example.com", sender)("another-installation")

        assertTrue(sender.lastRequest!!.url.endsWith("/v1/installations/another-installation/enroll"))
    }

    /** End to end: the claimed key is what the transport then signs with, and it is cached. */
    @Test
    fun `an enrolled key signs the next report`() = runTest {
        val enrollSender = enrolled()
        val ingestSender = FakeSender()
        val transport = HttpTelemetryTransport(
            configuration(),
            CachingIngestKeyProvider(
                InMemoryIngestKeyStore(),
                SelfEnrollment.fetch("https://risk.example.com", enrollSender),
            ),
            ingestSender,
        )

        assertTrue(transport.send(Payloads.strict()))

        val request = ingestSender.lastRequest!!
        assertEquals(
            HttpTelemetryTransport.sign(
                request.body,
                request.headers["X-TG-Timestamp"]!!.toLong(),
                request.headers["X-TG-Nonce"]!!,
                "minted-secret",
            ),
            request.headers["X-TG-Signature"],
        )
        // The secret itself never goes to the collector: it authenticates by signing.
        assertFalse(String(request.body).contains("minted-secret"))
        for (value in request.headers.values) assertFalse(value.contains("minted-secret"))
    }
}
