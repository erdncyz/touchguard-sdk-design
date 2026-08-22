package com.touchguard.transport

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import android.util.Log as AndroidLog

/**
 * One HTTP round trip. The seam that lets the transport be tested without a server.
 *
 * Deliberately narrower than any HTTP client: a request in, a status and body out. The transport
 * needs nothing else, and a narrow seam is a fake a test can write in ten lines.
 *
 * It is also the extension point for a host that would rather its telemetry went through the client
 * it already tunes, pins and instruments. With OkHttp that is about fifteen lines:
 *
 * ```kotlin
 * class OkHttpSender(private val client: OkHttpClient) : HttpSender {
 *     override suspend fun send(request: HttpRequest): HttpResponse = withContext(Dispatchers.IO) {
 *         val body = request.body.toRequestBody("application/json".toMediaType())
 *         val call = Request.Builder().url(request.url).method(request.method, body)
 *             .apply { request.headers.forEach { (name, value) -> header(name, value) } }
 *             .build()
 *         client.newCall(call).execute().use { response ->
 *             HttpResponse(
 *                 status = response.code,
 *                 body = response.body?.bytes() ?: ByteArray(0),
 *                 headers = response.headers.toMultimap().mapValues { it.value.first() },
 *             )
 *         }
 *     }
 * }
 * ```
 *
 * That snippet is documentation rather than shipped code on purpose: OkHttp is not a dependency of
 * this module. An SDK that dragged an HTTP client into a host app would be handing every integrator
 * a version conflict to resolve in exchange for code they can read above.
 */
public interface HttpSender {
    /**
     * @return the response status and body, for any status the server produced.
     * @throws IOException on a transport failure — offline, DNS, TLS, timeout. Never for a status.
     */
    public suspend fun send(request: HttpRequest): HttpResponse
}

/**
 * A request, as a value type.
 *
 * Not a platform request object, so this module's contract does not change with whichever client
 * ends up delivering it.
 */
public data class HttpRequest(
    val url: String,
    val method: String = "POST",
    val headers: Map<String, String>,
    val body: ByteArray,
) {
    // A data class over a ByteArray gets reference equality for the body from the compiler, which
    // is wrong in the one place a test would use it: comparing what was sent against what was
    // signed. Overridden rather than left as a trap.
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is HttpRequest) return false
        return url == other.url &&
            method == other.method &&
            headers == other.headers &&
            body.contentEquals(other.body)
    }

    override fun hashCode(): Int {
        var result = url.hashCode()
        result = 31 * result + method.hashCode()
        result = 31 * result + headers.hashCode()
        result = 31 * result + body.contentHashCode()
        return result
    }
}

public data class HttpResponse(
    val status: Int,
    val body: ByteArray = ByteArray(0),
    val headers: Map<String, String> = emptyMap(),
) {
    /**
     * `Retry-After`, in seconds, when the server sent one. Only the delta-seconds form is parsed;
     * the HTTP-date form is legal but the backend never sends it.
     */
    public val retryAfterSeconds: Double?
        get() = headers.entries
            .firstOrNull { it.key.lowercase() == "retry-after" }
            ?.value?.trim()?.toDoubleOrNull()

    /** The body as text, for a log line about a refusal. Never called on a success path. */
    internal fun bodyText(): String =
        if (body.isEmpty()) "<no body>" else String(body, Charsets.UTF_8)

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is HttpResponse) return false
        return status == other.status && body.contentEquals(other.body) && headers == other.headers
    }

    override fun hashCode(): Int {
        var result = status
        result = 31 * result + body.contentHashCode()
        result = 31 * result + headers.hashCode()
        return result
    }
}

/**
 * The default sender: `HttpURLConnection`, on [Dispatchers.IO].
 *
 * Chosen for having no dependency rather than for being the nicest API. Two settings are not
 * defaults and matter:
 *
 * * `instanceFollowRedirects = false` — a redirect would replay the signed body at an address the
 *   integrator did not configure, and the signature would travel with it.
 * * `useCaches = false` — a report describes *now*; a cached response for a POST would be a
 *   delivered-report claim about a request that never left.
 *
 * No cookie store is touched, so the host app's session cannot be attached to a telemetry request
 * by accident. (`CookieHandler` is a process-global on Android; a host that installed one gets no
 * cookies added here because none are read or written by this code, and the SDK sends no
 * credential-bearing header other than the signature.)
 */
public class UrlConnectionHttpSender(
    private val timeoutMillis: Int = 10_000,
) : HttpSender {

    override suspend fun send(request: HttpRequest): HttpResponse = withContext(Dispatchers.IO) {
        val connection = URL(request.url).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = request.method
            connection.connectTimeout = timeoutMillis
            connection.readTimeout = timeoutMillis
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.doOutput = request.body.isNotEmpty()
            for ((name, value) in request.headers) connection.setRequestProperty(name, value)

            if (request.body.isNotEmpty()) {
                connection.setFixedLengthStreamingMode(request.body.size)
                connection.outputStream.use { it.write(request.body) }
            }

            val status = connection.responseCode
            // On a 4xx/5xx `inputStream` throws and the detail is on `errorStream` — which is where
            // the backend's explanation of a 400 or a 401 lives, i.e. the thing an integrator needs.
            val body = try {
                (if (status in 200..299) connection.inputStream else connection.errorStream)
                    ?.use { it.readBytes() } ?: ByteArray(0)
            } catch (e: IOException) {
                TransportLog.d("could not read the response body: ${e.message}")
                ByteArray(0)
            }

            val headers = buildMap {
                for ((name, values) in connection.headerFields) {
                    if (name != null && values.isNotEmpty()) put(name, values.first())
                }
            }
            HttpResponse(status = status, body = body, headers = headers)
        } finally {
            connection.disconnect()
        }
    }
}

/**
 * The same two rules as the SDK's own `Log`: nothing at all unless the integrator asked for it, and
 * no behavioral data in any line.
 *
 * Warnings are always emitted. A silent reporting failure is indistinguishable from "the SDK is not
 * working", which is precisely the confusion this module exists to remove — and an ingest key or a
 * request body never appears in one, only a status and a reason.
 */
internal object TransportLog {

    private const val TAG = "TouchGuardTransport"

    @Volatile
    var verbose: Boolean = false

    fun d(message: String) {
        if (verbose) AndroidLog.d(TAG, message)
    }

    fun w(message: String, t: Throwable? = null) {
        if (t != null) AndroidLog.w(TAG, message, t) else AndroidLog.w(TAG, message)
    }
}
