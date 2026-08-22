package com.touchguard.transport

import com.touchguard.DeviceInfo
import com.touchguard.PrivacyMode
import com.touchguard.SignalReading
import com.touchguard.TelemetryPayload
import com.touchguard.TouchContext
import com.touchguard.core.Availability
import com.touchguard.core.ClassificationReason
import com.touchguard.core.TouchClassification
import java.io.IOException

/**
 * A sender that records what it was given and answers from a script.
 *
 * The script is a list rather than a single response so a test can assert the 401-then-retry
 * sequence, which is the only place this transport makes two requests for one report.
 */
internal class FakeSender(
    private val responses: MutableList<HttpResponse> = mutableListOf(HttpResponse(202)),
    private val throwOnSend: Throwable? = null,
) : HttpSender {

    val requests = mutableListOf<HttpRequest>()
    val lastRequest: HttpRequest? get() = requests.lastOrNull()
    val requestCount: Int get() = requests.size

    override suspend fun send(request: HttpRequest): HttpResponse {
        requests += request
        throwOnSend?.let { throw it }
        // The last scripted response repeats, so a test that only cares about the first answer does
        // not have to pad the list.
        return if (responses.size > 1) responses.removeAt(0) else responses.first()
    }

    companion object {
        fun answering(vararg statuses: Int): FakeSender =
            FakeSender(statuses.map { HttpResponse(it) }.toMutableList())

        fun offline(): FakeSender = FakeSender(throwOnSend = IOException("no route to host"))
    }
}

/** Hands out keys in order, and records every discard. */
internal class FakeKeyProvider(
    private val keys: MutableList<String> = mutableListOf("the-key"),
    private val throwOnFetch: Throwable? = null,
) : IngestKeyProvider {

    var discards = 0
        private set
    val handedOut = mutableListOf<String>()

    override suspend fun ingestKey(installationId: String): String {
        throwOnFetch?.let { throw it }
        val key = if (keys.size > 1) keys.removeAt(0) else keys.first()
        handedOut += key
        return key
    }

    override suspend fun discardIngestKey(installationId: String) {
        discards++
    }
}

/** A fetch lambda that counts its calls, for the caching and single-flight tests. */
internal class CountingFetch(private val key: String = "fetched-key") {
    var calls = 0
        private set

    val lambda: suspend (String) -> String = {
        calls++
        key
    }
}

internal object Payloads {

    const val INSTALLATION_ID: String = "8e3c1a5e-6f4b-4a2d-9c11-2f7b5d0e9a44"

    fun strict(): TelemetryPayload = TelemetryPayload(
        userId = null,
        installationId = INSTALLATION_ID,
        sessionId = "5b1c9d2e-1111-2222-3333-444455556666",
        device = DeviceInfo(
            manufacturer = "Samsung",
            model = "SM-G991B",
            osVersion = "14",
            appVersion = "3.2.1",
            appBuild = "412",
            screenWidth = 1080,
            screenHeight = 2400,
            screenDensity = 2.625,
            refreshRate = 120.0,
            locale = "tr-TR",
            timezone = "Europe/Istanbul",
            deviceClass = "phone",
            isEmulator = false,
        ),
        classification = TouchClassification.HUMAN,
        automationScore = 0.207,
        confidence = 0.81,
        gestureCount = 24,
        totalGesturesObserved = 24,
        classificationReason = ClassificationReason.SCORE_HUMAN,
        clientTimestamp = 1_700_000_000_000,
        sessionStartedAt = 1_699_999_000_000,
        privacyMode = PrivacyMode.STRICT,
        context = TouchContext.PAYMENT,
        action = null,
        signals = null,
        gestureTypeCounts = null,
        contextFlags = null,
    )

    fun balanced(): TelemetryPayload = strict().copy(
        userId = "usr_f298ab029",
        action = "PAYMENT_CONFIRM",
        privacyMode = PrivacyMode.BALANCED,
        signals = mapOf(
            "timing" to SignalReading(value = 0.31, availability = Availability.AVAILABLE, weight = 0.30),
            "environment" to SignalReading(value = null, availability = Availability.UNAVAILABLE, weight = 0.10),
        ),
        gestureTypeCounts = mapOf("TAP" to 18, "SWIPE" to 6),
        contextFlags = mapOf("accessibilityActive" to false),
    )
}

internal fun configuration(
    baseUrl: String = "https://risk.example.com",
    insecure: Boolean = false,
    intervalMillis: Long = 5_000,
): HttpTelemetryTransport.Configuration = HttpTelemetryTransport.Configuration(
    baseUrl = baseUrl,
    minimumReportIntervalMillis = intervalMillis,
    allowsInsecureHttp = insecure,
)
