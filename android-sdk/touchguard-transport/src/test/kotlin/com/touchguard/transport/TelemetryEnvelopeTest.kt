package com.touchguard.transport

import com.touchguard.PrivacyMode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The envelope is the one file where a typo becomes a 400 on every report an app ever sends, because
 * the schema sets `additionalProperties: false` and the backend mirrors it with `extra="forbid"`.
 * These tests are the guard for that, and for the privacy modes the body must not leak across.
 */
class TelemetryEnvelopeTest {

    /** Every key the schema requires, and the names spelled exactly as the server expects them. */
    @Test
    fun `the body carries every required field`() {
        val body = TelemetryEnvelope.body(Payloads.strict())
        for (key in listOf(
            "schemaVersion", "installationId", "sessionId", "device", "classification",
            "clientTimestamp", "privacyMode", "analysis",
        )) {
            assertTrue("missing $key", body.containsKey(key))
        }

        @Suppress("UNCHECKED_CAST")
        val analysis = body["analysis"] as Map<String, Any?>
        assertEquals(
            setOf(
                "automationScore", "confidence", "gestureCount", "totalGesturesObserved",
                "classificationReason",
            ),
            analysis.keys,
        )
    }

    /**
     * The whole top-level key set, asserted as an equality rather than a containment check: a new key
     * added by a future edit fails here, which is the point. The server would answer 400 to it, and a
     * 400 on every report is the kind of outage that gets blamed on detection code.
     */
    @Test
    fun `no key the schema does not name is ever added`() {
        val allowed = setOf(
            "schemaVersion", "userId", "installationId", "sessionId", "device", "classification",
            "analysis", "clientTimestamp", "sessionStartedAt", "privacyMode", "context", "action",
            "signals", "gestureTypeCounts", "contextFlags", "sdkVersion", "modelVersion", "specVersion",
        )
        assertTrue(allowed.containsAll(TelemetryEnvelope.body(Payloads.balanced()).keys))
        assertTrue(allowed.containsAll(TelemetryEnvelope.body(Payloads.strict()).keys))
    }

    /** STRICT is the production default, and it withholds the behavioral aggregates entirely. */
    @Test
    fun `strict mode sends no signals, gesture counts or context flags`() {
        val json = String(TelemetryEnvelope.encode(Payloads.strict()))
        assertFalse(json.contains("signals"))
        assertFalse(json.contains("gestureTypeCounts"))
        assertFalse(json.contains("contextFlags"))
        assertTrue(json.contains("\"privacyMode\":\"STRICT\""))
    }

    @Test
    fun `balanced mode sends the aggregates it opted into`() {
        val body = TelemetryEnvelope.body(Payloads.balanced())
        assertEquals(PrivacyMode.BALANCED.name, body["privacyMode"])

        @Suppress("UNCHECKED_CAST")
        val signals = body["signals"] as Map<String, Map<String, Any?>>
        assertEquals(0.31, signals.getValue("timing")["value"])
        assertEquals("AVAILABLE", signals.getValue("timing")["availability"])
    }

    /**
     * A missing value must never read as zero risk (§31) — `availability` is what carries that — so an
     * unavailable signal omits `value` rather than sending 0.
     */
    @Test
    fun `an unavailable signal omits its value instead of sending zero`() {
        @Suppress("UNCHECKED_CAST")
        val signals = TelemetryEnvelope.body(Payloads.balanced())["signals"] as Map<String, Map<String, Any?>>
        assertEquals("UNAVAILABLE", signals.getValue("environment")["availability"])
        assertNull(signals.getValue("environment")["value"])
        assertFalse(String(TelemetryEnvelope.encode(Payloads.balanced())).contains("\"value\":0.0"))
    }

    /**
     * The fusion weight is a client-side detail with no field in the schema. Sending it would be a
     * 400, and it is the kind of thing that gets added by someone reading `SignalReading` rather than
     * the schema.
     */
    @Test
    fun `a signal's fusion weight is not transmitted`() {
        assertFalse(String(TelemetryEnvelope.encode(Payloads.balanced())).contains("weight"))
    }

    /** A null is omitted, not sent as `null`: a stored row then reads honestly. */
    @Test
    fun `nulls are omitted rather than sent`() {
        val json = String(TelemetryEnvelope.encode(Payloads.strict()))
        assertFalse(json.contains("null"))
        assertFalse(json.contains("userId"))
        assertFalse(json.contains("action"))
    }

    /**
     * No coordinate, pressure, timestamp series or gesture path can appear, in any mode — there is no
     * field in [com.touchguard.TelemetryPayload] that can express one. This asserts the outcome rather
     * than trusting the type, because the type is what a future edit would change.
     */
    @Test
    fun `no raw touch data appears in any mode`() {
        for (payload in listOf(Payloads.strict(), Payloads.balanced())) {
            val json = String(TelemetryEnvelope.encode(payload)).lowercase()
            for (forbidden in listOf("\"x\"", "\"y\"", "pressure", "coordinates", "path", "samples", "touches")) {
                assertFalse("$forbidden leaked into the envelope", json.contains(forbidden))
            }
        }
    }

    /**
     * The identity-change flag tells the local transport not to throttle that one report. The schema
     * sets `additionalProperties: false`, so putting it on the wire would turn every login into a 400 —
     * the exact reports that must not be lost.
     */
    @Test
    fun `the identity change flag stays on the client side`() {
        val ordinary = String(TelemetryEnvelope.encode(Payloads.balanced()))
        val login = String(TelemetryEnvelope.encode(Payloads.balanced().copy(isIdentityChange = true)))

        assertEquals(ordinary, login)
        assertFalse(login.lowercase().contains("identity"))
    }

    /**
     * Byte-stability. The signature covers a hash of the body, so the same payload has to produce the
     * same bytes twice — otherwise a signature and its body could disagree on a device where map
     * iteration order differed.
     */
    @Test
    fun `encoding is byte-stable and sorted`() {
        val once = String(TelemetryEnvelope.encode(Payloads.balanced()))
        val twice = String(TelemetryEnvelope.encode(Payloads.balanced()))
        assertEquals(once, twice)
        assertTrue(once.startsWith("{\"action\":"))
        assertTrue(once.indexOf("\"classification\"") < once.indexOf("\"device\""))
    }

    @Test
    fun `the enum values sent are the ones the schema names`() {
        val json = String(TelemetryEnvelope.encode(Payloads.balanced()))
        assertTrue(json.contains("\"classification\":\"HUMAN\""))
        assertTrue(json.contains("\"classificationReason\":\"SCORE_HUMAN\""))
        assertTrue(json.contains("\"context\":\"PAYMENT\""))
        assertTrue(json.contains("\"privacyMode\":\"BALANCED\""))
    }
}
