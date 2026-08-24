package com.touchguard.core

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.File
import kotlin.math.abs
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The parity contract (detection-spec.md Appendix A).
 *
 * Every vector in `shared/test-vectors/` is fed through the real gesture builder and the real
 * engine — no test-only shortcut path, because a shortcut would test the shortcut. Expected
 * values were computed by an independent transcription of the spec (`shared/tools/`), so a
 * disagreement here means this port deviates from the specification, not that the numbers were
 * guessed differently.
 *
 * The Swift port runs the same files against the same tolerance. That is the whole mechanism
 * keeping two native implementations honest.
 */
class VectorParityTest {

    private val vectorDir: File by lazy {
        val override = System.getProperty("touchguard.vectors")
        val dir = if (override != null) File(override) else File("../../shared/test-vectors")
        assertTrue("vector directory not found: ${dir.absolutePath}", dir.isDirectory)
        dir
    }

    /**
     * The vector list comes from `index.json`, not from a directory listing.
     *
     * A glob would pick up any JSON that happens to sit in that directory — the backend's
     * `payload-example.json` did exactly that — and fail with a parse error instead of a useful
     * message. The manifest is the authoritative list on all three implementations (here, the Swift
     * port, `shared/tools/validate.py`), so a vector that is added to the directory but not to the
     * index is not silently half-registered.
     */
    private fun vectors(): List<File> {
        val index = JsonParser.parseString(File(vectorDir, "index.json").readText()).asJsonObject
        return index["vectors"].asJsonArray.map { entry ->
            val name = entry.asJsonObject["name"].asString
            val file = File(vectorDir, "$name.json")
            assertTrue("index.json lists $name but ${file.name} is missing", file.isFile)
            file
        }.sortedBy { it.name }
    }

    @Test
    fun `all vectors are present`() {
        assertEquals("vector count changed; regenerate or update the suite", 21, vectors().size)
    }

    @Test
    fun `every vector matches the specification`() {
        val failures = mutableListOf<String>()
        var checked = 0

        for (file in vectors()) {
            val v = JsonParser.parseString(file.readText()).asJsonObject
            val name = v["name"].asString
            val tolerance = v["tolerance"].asDouble
            val screen = v["screen"].asJsonObject
            val geometry = ScreenGeometry(screen["width"].asInt, screen["height"].asInt)
            val accessibility = v["flags"]?.asJsonObject
                ?.get("accessibilityActive")?.asBoolean ?: false

            val samples = parseSamples(v["samples"].asJsonArray)
            val gestures = GestureBuilder.buildAll(samples, geometry)
            val result = DetectionEngine.evaluate(
                history = gestures,
                screen = geometry,
                config = DetectionConfig(),
                accessibilityActive = accessibility,
            )

            val expected = v["expected"].asJsonObject
            val problems = mutableListOf<String>()

            check(problems, "classification",
                expected["classification"].asString, result.classification.name)
            check(problems, "classificationReason",
                expected["classificationReason"].asString, result.reason.name)
            check(problems, "gestureCount",
                expected["gestureCount"].asInt, result.gestureCount)

            val expectedTypes = expected["gestureTypes"].asJsonObject
            val actualTypes = result.gestureTypes.entries
                .associate { it.key.name to it.value }
            check(problems, "gestureTypes",
                expectedTypes.keySet().associateWith { expectedTypes[it].asInt },
                actualTypes)

            val expectedSignals = expected["signals"].asJsonObject
            for ((signalName, actual) in result.signals.inOrder()) {
                val e = expectedSignals[signalName].asJsonObject
                check(problems, "$signalName.availability",
                    e["availability"].asString, actual.availability.name)
                val ev = e["value"]
                if (ev != null && !ev.isJsonNull) {
                    checkNumber(problems, "$signalName.value", ev, actual.value, tolerance)
                }
            }

            checkNumber(problems, "automationScore",
                expected["automationScore"], result.automationScore, tolerance)
            checkNumber(problems, "confidence",
                expected["confidence"], result.confidence, tolerance)

            // The release gate: a false-positive guard vector must never yield AUTOMATION,
            // regardless of how the numbers move under recalibration.
            if (expected["notAutomation"]?.asBoolean == true &&
                result.classification == TouchClassification.AUTOMATION
            ) {
                problems += "FALSE-POSITIVE GATE VIOLATED: classified as AUTOMATION"
            }

            checked++
            if (problems.isNotEmpty()) {
                failures += "$name:\n  " + problems.joinToString("\n  ")
            }
        }

        assertTrue(
            "$checked vectors checked, ${failures.size} failed:\n\n" + failures.joinToString("\n\n"),
            failures.isEmpty(),
        )
    }

    /**
     * Independent restatement of the false-positive gate, asserted on its own so it fails with
     * an unmistakable message rather than as one line inside a larger diff.
     */
    @Test
    fun `no false-positive guard is ever classified as automation`() {
        var guards = 0
        for (file in vectors()) {
            val v = JsonParser.parseString(file.readText()).asJsonObject
            if (v["category"].asString != "false-positive-guard") continue
            guards++

            val screen = v["screen"].asJsonObject
            val geometry = ScreenGeometry(screen["width"].asInt, screen["height"].asInt)
            val accessibility = v["flags"]?.asJsonObject
                ?.get("accessibilityActive")?.asBoolean ?: false
            val gestures = GestureBuilder.buildAll(parseSamples(v["samples"].asJsonArray), geometry)
            val result = DetectionEngine.evaluate(
                gestures, geometry, DetectionConfig(), accessibility,
            )

            assertNotEquals(
                "${v["name"].asString} is a false-positive guard and must never be AUTOMATION " +
                    "(score=${result.automationScore}, confidence=${result.confidence})",
                TouchClassification.AUTOMATION,
                result.classification,
            )
        }
        assertTrue("expected at least 8 guard vectors, found $guards", guards >= 8)
    }

    // ---- helpers -------------------------------------------------------------------------

    private fun parseSamples(array: JsonArray): List<TouchSample> = array.map { element ->
        val o = element.asJsonObject
        TouchSample(
            pointerId = o["pointerId"].asInt,
            phase = TouchPhase.valueOf(o["phase"].asString),
            t = o["t"].asDouble,
            x = o["x"].asDouble,
            y = o["y"].asDouble,
            pressure = o.optDouble("pressure"),
            size = o.optDouble("size"),
            major = o.optDouble("major"),
            minor = o.optDouble("minor"),
            toolType = o["toolType"]?.let { ToolType.valueOf(it.asString) } ?: ToolType.FINGER,
            scroll = o["scroll"]?.asBoolean ?: false,
        )
    }

    /** Absent means "the platform did not report this", which the engine models as NaN. */
    private fun JsonObject.optDouble(key: String): Double {
        val e = get(key) ?: return Double.NaN
        return if (e.isJsonNull) Double.NaN else e.asDouble
    }

    private fun <T> check(problems: MutableList<String>, label: String, expected: T, actual: T) {
        if (expected != actual) problems += "$label: expected $expected, got $actual"
    }

    /**
     * Vectors pin an exact number where the spec determines it unambiguously, and a `{min,max}`
     * range where the value depends on a constant likely to be recalibrated. Both forms are
     * accepted here so that a recalibration does not require regenerating every vector.
     */
    private fun checkNumber(
        problems: MutableList<String>,
        label: String,
        expected: com.google.gson.JsonElement,
        actual: Double?,
        tolerance: Double,
    ) {
        if (actual == null) {
            problems += "$label: expected a value, got null"
            return
        }
        if (expected.isJsonObject) {
            val o = expected.asJsonObject
            val lo = o["min"].asDouble
            val hi = o["max"].asDouble
            if (actual < lo - tolerance || actual > hi + tolerance) {
                problems += "$label: expected within [$lo, $hi], got $actual"
            }
        } else {
            val e = expected.asDouble
            if (abs(actual - e) > tolerance) {
                problems += "$label: expected $e ± $tolerance, got $actual"
            }
        }
    }
}
