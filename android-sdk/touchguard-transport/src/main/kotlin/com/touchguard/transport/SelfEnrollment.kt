package com.touchguard.transport

import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Claims this installation's own ingest key from the collector, with no credential.
 *
 * This is the path for an integration whose entire client-side configuration is a base URL. It calls
 * `POST /v1/installations/{id}/enroll`, which the backend answers only when
 * `TG_SELF_ENROLLMENT_ENABLED=true`, and which mints a key **once** per installation id.
 *
 * ## The trade-off, stated rather than buried
 *
 * An endpoint that requires no credential cannot tell the real app from anyone who can reach the
 * address. On a deployment that enables it, an ingest signature proves that the body was not
 * tampered with or replayed and identifies which installation sent it — but it no longer proves that
 * the sender was issued its key by the operator. What still holds: per-installation revocation, the
 * replay window and nonce table, body integrity, per-IP and per-installation rate limits, and the
 * fact that no existing key can ever be read back.
 *
 * A deployment with a backend of its own should mint keys with `TG_PROVISIONING_API_KEYS` instead and
 * pass its own authenticated call as the fetch lambda. The two are alternatives, not layers. The
 * provisioning credential must never be compiled into an app — whoever holds it can mint a key for
 * any installation id.
 *
 * ## Why enrollment is once-only
 *
 * A second attempt is a `409`, which is what keeps `DELETE /v1/installations/{id}/key` meaningful:
 * if a revoked installation could simply enrol again, revocation would be a pause. No real device is
 * stranded by this, because the installation id and the key live in the same encrypted store and are
 * therefore lost together — an app that has an id it cannot sign with does not occur in practice.
 *
 * ## Wiring
 *
 * ```kotlin
 * val transport = HttpTelemetryTransport(
 *     HttpTelemetryTransport.Configuration(baseUrl = "https://risk.example.com"),
 *     keyProvider = CachingIngestKeyProvider(
 *         context,
 *         fetch = SelfEnrollment.fetch("https://risk.example.com"),
 *     ),
 * )
 * TouchGuard.setTransport(transport)
 * ```
 */
public object SelfEnrollment {

    /**
     * A fetch lambda for [CachingIngestKeyProvider] that enrols against [baseUrl].
     *
     * @param sender injectable for tests and for a host that wants its own HTTP client on this call
     *   too. Defaults to the same [UrlConnectionHttpSender] the transport uses.
     */
    public fun fetch(
        baseUrl: String,
        sender: HttpSender = UrlConnectionHttpSender(timeoutMillis = 15_000),
    ): suspend (String) -> String {
        // One latch per lambda, not per call: see [EnrollmentRefusedException].
        val refused = AtomicBoolean(false)
        return { installationId -> enroll(baseUrl, installationId, sender, refused) }
    }

    private suspend fun enroll(
        baseUrl: String,
        installationId: String,
        sender: HttpSender,
        refused: AtomicBoolean,
    ): String {
        if (refused.get()) throw EnrollmentRefusedException()

        val response = sender.send(
            HttpRequest(
                url = "${baseUrl.trimEnd('/')}/v1/installations/$installationId/enroll",
                headers = mapOf("Content-Type" to "application/json"),
                // No body. The installation id is in the path, and there is nothing else to say:
                // sending anything more would be data the server did not ask for.
                body = ByteArray(0),
            ),
        )

        if (response.status !in 200..299) {
            // 409 means this installation already enrolled and the key is gone for good; 503 means
            // the deployment has self-enrollment switched off. Neither answer changes on a retry, so
            // the latch stops the SDK from asking again every five seconds for the life of the
            // process. A 429 or a 5xx is *not* latched — those do change.
            if (response.status == 409 || response.status == 503) {
                refused.set(true)
            }
            TransportLog.w("enrollment refused with HTTP ${response.status}: ${response.bodyText()}")
            throw EnrollmentFailedException(response.status)
        }

        return Json.stringField(String(response.body, Charsets.UTF_8), "secret")
            ?: throw EnrollmentFailedException(response.status, "the response carried no secret")
    }
}

/**
 * Enrollment already failed in a way that will not change, so no further attempt was made.
 *
 * Raised for the rest of the process's life after a `409` (already enrolled) or a `503`
 * (self-enrollment disabled). Reporting stays off; detection is untouched and keeps working locally,
 * because a reporting failure is not a detection failure (§53).
 */
public class EnrollmentRefusedException : IOException(
    "self-enrollment was already refused by this collector; not asking again",
)

/** Enrollment failed. [status] is the HTTP status, or the reason when the body was unusable. */
public class EnrollmentFailedException(
    public val status: Int,
    reason: String? = null,
) : IOException("self-enrollment failed with HTTP $status" + (reason?.let { ": $it" } ?: ""))
