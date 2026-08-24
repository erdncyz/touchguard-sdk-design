package com.touchguard

import com.touchguard.core.Availability
import com.touchguard.core.ClassificationReason
import com.touchguard.core.TouchClassification
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * What is allowed to leave the device, per privacy mode.
 *
 * The stronger guarantee — that raw coordinates, pressure and gesture paths can never be
 * transmitted — is enforced by construction: [TelemetryPayload] has no field capable of carrying
 * them, and the schema rejects unknown properties. These tests cover the part that *is* a runtime
 * decision: whether the derived per-signal aggregates are included.
 */
class PrivacyModeTest {

    private val device = DeviceInfo(
        manufacturer = "Samsung",
        model = "SM-G991B",
        osVersion = "14",
        screenWidth = 1080,
        screenHeight = 2400,
        screenDensity = 2.625,
        isEmulator = false,
    )

    private fun result(): TouchGuardResult = TouchGuardResult(
        classification = TouchClassification.AUTOMATION,
        automationScore = 0.91,
        confidence = 0.83,
        gestureCount = 24,
        totalGesturesObserved = 24,
        userId = "usr_f298ab029",
        installationId = "6f9c8a1e-0000-4000-8000-000000000001",
        sessionId = "1a2b3c4d-0000-4000-8000-000000000002",
        context = TouchContext.PAYMENT,
        action = "PAYMENT_CONFIRM",
        accessibilityActive = false,
        timestampMillis = 1_700_000_000_000L,
        device = device,
    )

    private val signals = linkedMapOf(
        "timing" to SignalReading(1.0, Availability.AVAILABLE, 0.28),
        "repetition" to SignalReading(0.87, Availability.AVAILABLE, 0.28),
        "trajectory" to SignalReading(null, Availability.UNAVAILABLE, 0.22),
        "coordinate" to SignalReading(0.94, Availability.AVAILABLE, 0.12),
        "environment" to SignalReading(1.0, Availability.AVAILABLE, 0.10),
    )

    private fun payload(mode: PrivacyMode) = buildPayload(
        result = result(),
        reason = ClassificationReason.SCORE_AUTOMATION,
        mode = mode,
        signals = signals,
        gestureTypeCounts = mapOf("TAP" to 24),
        contextFlags = mapOf("isEmulator" to false, "accessibilityActive" to false),
        sessionStartedAt = 1_699_999_000_000L,
    )

    @Test
    fun `strict mode sends the verdict and withholds the behavioral aggregates`() {
        val p = payload(PrivacyMode.STRICT)

        assertEquals(TouchClassification.AUTOMATION, p.classification)
        assertEquals(0.91, p.automationScore, 0.0)
        assertEquals(0.83, p.confidence, 0.0)
        assertEquals(24, p.gestureCount)
        assertEquals("usr_f298ab029", p.userId)
        assertEquals(TouchContext.PAYMENT, p.context)
        assertEquals("PAYMENT_CONFIRM", p.action)
        assertEquals("SM-G991B", p.device.model)

        assertNull("per-signal risk is behavioral; STRICT withholds it", p.signals)
        assertNull(p.gestureTypeCounts)
        assertNull(p.contextFlags)
    }

    @Test
    fun `balanced mode adds the irreversible aggregates and nothing more`() {
        val p = payload(PrivacyMode.BALANCED)

        assertNotNull(p.signals)
        assertEquals(5, p.signals!!.size)
        assertEquals(0.87, p.signals["repetition"]!!.value!!, 0.0)

        assertEquals(Availability.UNAVAILABLE, p.signals["trajectory"]!!.availability)
        assertNull(p.signals["trajectory"]!!.value)
        assertEquals(mapOf("TAP" to 24), p.gestureTypeCounts)
        assertEquals(false, p.contextFlags!!["isEmulator"])
    }

    @Test
    fun `the payload carries versions so a server can reject what it cannot interpret`() {
        val p = payload(PrivacyMode.STRICT)
        assertEquals(1, p.schemaVersion)
        assertEquals(1, p.specVersion)
        assertEquals("1.2.0", p.modelVersion)
        assertEquals(TouchGuardConfig.SDK_VERSION, p.sdkVersion)
    }

    /**
     * The flag exists so the transport can refuse to throttle a login or a logout. Defaulting it to
     * false matters: every ambient report goes through the same builder, and one that claimed to be an
     * identity change would bypass the rate gate several times a second.
     */
    @Test
    fun `a report is not an identity change unless it says so`() {
        assertEquals(false, payload(PrivacyMode.STRICT).isIdentityChange)
        assertEquals(
            true,
            buildPayload(
                result = result(),
                reason = ClassificationReason.SCORE_AUTOMATION,
                mode = PrivacyMode.STRICT,
                signals = signals,
                gestureTypeCounts = emptyMap(),
                contextFlags = emptyMap(),
                sessionStartedAt = null,
                isIdentityChange = true,
            ).isIdentityChange,
        )
    }

    @Test
    fun `the client timestamp is carried but is not the authority`() {
        val p = payload(PrivacyMode.STRICT)

        assertEquals(1_700_000_000_000L, p.clientTimestamp)
        assertEquals(1_699_999_000_000L, p.sessionStartedAt)
    }

    @Test
    fun `the payload type cannot express raw touch data`() {

        val forbidden = listOf(
            "x", "y", "coordinate", "coordinates", "pressure", "path", "paths", "trajectoryPoints",
            "samples", "touches", "positions", "times", "timestamps", "major", "minor",
        )
        val fields = TelemetryPayload::class.java.declaredFields.map { it.name }
        val nested = SignalReading::class.java.declaredFields.map { it.name } +
            DeviceInfo::class.java.declaredFields.map { it.name }

        for (name in forbidden) {
            assertTrue(
                "TelemetryPayload must not carry a field named '$name'",
                fields.none { it.equals(name, ignoreCase = true) },
            )
            assertTrue(
                "nested payload types must not carry a field named '$name'",
                nested.none { it.equals(name, ignoreCase = true) },
            )
        }
    }

    @Test
    fun `device info cannot express any forbidden identifier`() {

        val forbidden = listOf(
            "imei", "imsi", "meid", "simSerial", "iccid", "macAddress", "mac", "ssid", "bssid",
            "bluetoothAddress", "phoneNumber", "msisdn", "advertisingId", "gaid", "idfa", "aaid",
            "androidId", "serial", "serialNumber", "hardwareId", "deviceId", "fingerprint",
            "latitude", "longitude", "location",
        )
        val fields = DeviceInfo::class.java.declaredFields.map { it.name }
        for (name in forbidden) {
            assertTrue(
                "DeviceInfo must not carry '$name' — see docs/privacy.md",
                fields.none { it.equals(name, ignoreCase = true) },
            )
        }
    }
}
