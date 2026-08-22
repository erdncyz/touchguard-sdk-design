package com.touchguard.transport

import com.touchguard.TelemetryPayload
import com.touchguard.TelemetryTransport
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.net.URI
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Signs one report and POSTs it to `POST /v1/results`.
 *
 * The signature is `HMAC-SHA256(key, "$timestamp.$nonce.${sha256(body)}")` in lowercase hex, matching
 * `backend/app/security.py`. The body is bound in by hash rather than by re-serialization, so the
 * bytes that are signed are exactly the bytes that are sent — key order and whitespace cannot drift
 * between signer and verifier.
 *
 * ## What it does about each answer
 *
 * | Status | Meaning | This transport |
 * |---|---|---|
 * | 202 | accepted | done |
 * | 401 | the key is not accepted | discard it, re-fetch, retry **once** |
 * | 429 | rate limited | honour `Retry-After` before the next attempt |
 * | 400 | schema violation | give up; a retry sends the same bytes and fails the same way |
 * | 409 | replayed nonce | give up; the next report gets a fresh nonce anyway |
 * | 413/503/5xx | server-side | give up; the next analysis produces a newer report |
 *
 * Nothing is queued and nothing is persisted for retry. That is a deliberate product decision, not an
 * unfinished one: a report describes *now*, a queue of stale verdicts is worth less than the freshest
 * one, and a disk-backed outbox of behavioral aggregates is a privacy liability the local analysis
 * does not need. A reporting failure is not a detection failure — `TouchGuard` keeps classifying
 * locally either way (§53).
 */
public class HttpTelemetryTransport(
    private val configuration: Configuration,
    private val keyProvider: IngestKeyProvider,
    private val sender: HttpSender = UrlConnectionHttpSender(configuration.requestTimeoutMillis),
    private val now: () -> Long = System::currentTimeMillis,
    private val nonce: () -> String = { UUID.randomUUID().toString() },
) : TelemetryTransport {

    public data class Configuration(
        /**
         * The integrator's own server. This module names no default: an SDK with a default endpoint
         * is an SDK that reports somewhere its integrator did not choose.
         */
        val baseUrl: String,

        /**
         * No report is sent more often than this, however often the SDK analyses.
         *
         * Five seconds against the SDK's 250 ms default analysis interval is a 20:1 reduction, and
         * the reason is not bandwidth: the backend rate-limits to 60 requests per minute per
         * installation, and a console row every 250 ms is unreadable. Lower it only if a server
         * actually consumes the extra resolution.
         */
        val minimumReportIntervalMillis: Long = 5_000,

        val requestTimeoutMillis: Int = 10_000,

        /**
         * Allow a plaintext `http://` base URL.
         *
         * Off by default, and the transport refuses to send rather than downgrading silently.
         * Plaintext telemetry is readable *and rewritable* in flight — an attacker on the path can
         * turn every `AUTOMATION` into `HUMAN`, which defeats the entire feature. Turn this on only
         * for a LAN test rig against a backend started with `TG_REQUIRE_HTTPS=false`, and note that
         * Android additionally needs `android:usesCleartextTraffic="true"` in a debug manifest.
         */
        val allowsInsecureHttp: Boolean = false,

        val debugLogging: Boolean = false,
    ) {
        internal val resultsUrl: String get() = "${baseUrl.trimEnd('/')}/v1/results"

        /** Null when the configuration is usable, otherwise why it is not. */
        internal val rejection: String?
            get() {
                val scheme = try {
                    URI(baseUrl).scheme?.lowercase()
                } catch (e: IllegalArgumentException) {
                    return "baseUrl is not a valid URL: ${e.message}"
                }
                return when {
                    scheme == "https" -> null
                    scheme == "http" && allowsInsecureHttp -> null
                    scheme == "http" ->
                        "baseUrl is plaintext http. Telemetry over http can be rewritten in " +
                            "flight; set allowsInsecureHttp = true only for a local test rig."
                    else -> "baseUrl must be http or https, not ${scheme ?: "nothing"}."
                }
            }
    }

    /**
     * Guards the rate gate and the one-shot warning below.
     *
     * The SDK reports from its own coroutine scope after every analysis, which is several times a
     * second while a person is touching the screen, so these are genuinely concurrent.
     */
    private val state = Mutex()

    /**
     * When the next report may be attempted. Moved forward on every attempt by
     * [Configuration.minimumReportIntervalMillis], and further by a `Retry-After`.
     */
    private var nextAttemptAt: Long? = null

    /**
     * Emitted once rather than per report: a misconfigured base URL would otherwise produce a log
     * line several times a second for the life of the process.
     */
    private var loggedRejection = false

    init {
        // Set here rather than read per call so that a host which enabled it sees the configuration
        // problem below, which is logged before the first report is even attempted.
        if (configuration.debugLogging) TransportLog.verbose = true
    }

    override suspend fun send(payload: TelemetryPayload): Boolean {
        configuration.rejection?.let { rejection ->
            state.withLock {
                if (!loggedRejection) {
                    loggedRejection = true
                    TransportLog.w("refusing to report: $rejection")
                }
            }
            return false
        }

        val attemptedAt = now()
        if (!reserveSlot(attemptedAt)) return false

        val body = try {
            TelemetryEnvelope.encode(payload)
        } catch (t: Throwable) {
            // Not retryable and not the server's fault: the same payload shape will fail again.
            TransportLog.w("could not serialize the telemetry envelope", t)
            return false
        }

        // One retry, and only for 401. Any more would mean a device with a genuinely revoked key
        // hammering the provisioning path on every analysis.
        for (attempt in 0..1) {
            val key = try {
                keyProvider.ingestKey(payload.installationId)
            } catch (t: Throwable) {
                // Includes the deliberate refusals from SelfEnrollment: nothing is reported, and
                // detection carries on locally regardless.
                TransportLog.w("no ingest key available, so nothing was reported: ${t.message}")
                return false
            }

            val response = try {
                sender.send(request(body, payload, key))
            } catch (t: Throwable) {
                // Offline, DNS, TLS, timeout. Expected on a phone and not worth more than a debug
                // line: the next analysis produces a fresher report to try with.
                TransportLog.d("report not delivered: ${t.message}")
                return false
            }

            when {
                response.status == 202 -> {
                    TransportLog.d("reported ${payload.classification.name}")
                    return true
                }

                response.status == 401 && attempt == 0 -> {
                    // Either the key was rotated on the server or this install's key was revoked.
                    // Both are answered the same way: forget it and ask for the current one. If that
                    // fails too, the second 401 falls through to the branch below.
                    TransportLog.d("ingest rejected the key; re-fetching and retrying once")
                    keyProvider.discardIngestKey(payload.installationId)
                }

                response.status == 429 -> {
                    // The server said how long to wait; a client that ignores that is the reason the
                    // limit exists. Applied on top of the interval already reserved.
                    val retryAfterMillis = response.retryAfterSeconds
                        ?.let { (it * 1000).toLong() }
                        ?: configuration.minimumReportIntervalMillis
                    state.withLock { nextAttemptAt = attemptedAt + retryAfterMillis }
                    TransportLog.d("rate limited; not reporting again for ${retryAfterMillis / 1000}s")
                    return false
                }

                else -> {
                    // Logged loudly, and this is the reason: a silent 401 or 400 here looks exactly
                    // like "the SDK isn't working", which sends an integrator hunting through
                    // detection code for a problem that is one header or one field name.
                    TransportLog.w("ingest refused ${response.status}: ${response.bodyText()}")
                    return false
                }
            }
        }
        return false
    }

    /**
     * Reserves this instant's send slot.
     *
     * The slot is spent on the *attempt*, not on success: gating only successes would let a server
     * that is down be retried on every analysis, several times a second, for as long as it is down.
     */
    private suspend fun reserveSlot(instant: Long): Boolean = state.withLock {
        val next = nextAttemptAt
        if (next != null && instant < next) return@withLock false
        nextAttemptAt = instant + configuration.minimumReportIntervalMillis
        true
    }

    private fun request(body: ByteArray, payload: TelemetryPayload, key: String): HttpRequest {
        // Fresh per attempt: reusing the nonce of a rejected attempt would earn a 409 for a replay
        // that never happened.
        val timestamp = now()
        val requestNonce = nonce()
        return HttpRequest(
            url = configuration.resultsUrl,
            headers = mapOf(
                "Content-Type" to "application/json",
                "X-TG-Installation" to payload.installationId,
                "X-TG-Timestamp" to timestamp.toString(),
                "X-TG-Nonce" to requestNonce,
                "X-TG-Signature" to sign(body, timestamp, requestNonce, key),
            ),
            body = body,
        )
    }

    public companion object {

        /**
         * `HMAC-SHA256(key, "timestamp.nonce.sha256(body)")`, lowercase hex.
         *
         * Public rather than private so the test suite can assert the signing string against the same
         * vector the backend's `test_auth_replay.py` uses. Two implementations of one format is
         * exactly the kind of agreement that has to be tested rather than assumed.
         */
        public fun sign(body: ByteArray, timestamp: Long, nonce: String, key: String): String {
            val signingString = "$timestamp.$nonce.${hex(MessageDigest.getInstance("SHA-256").digest(body))}"
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(key.toByteArray(Charsets.UTF_8), "HmacSHA256"))
            return hex(mac.doFinal(signingString.toByteArray(Charsets.UTF_8)))
        }

        private fun hex(bytes: ByteArray): String {
            val out = StringBuilder(bytes.size * 2)
            for (byte in bytes) {
                val value = byte.toInt() and 0xFF
                out.append(HEX[value ushr 4]).append(HEX[value and 0x0F])
            }
            return out.toString()
        }

        private const val HEX = "0123456789abcdef"
    }
}
