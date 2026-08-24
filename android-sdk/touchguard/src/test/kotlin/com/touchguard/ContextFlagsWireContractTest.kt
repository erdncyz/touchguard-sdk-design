package com.touchguard

import com.touchguard.core.DetectionEngine
import com.touchguard.core.Gesture
import com.touchguard.core.GestureBuilder
import com.touchguard.core.ScreenGeometry
import com.touchguard.core.TouchPhase
import com.touchguard.core.TouchSample
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * `contextFlags` is the one transmitted field whose *keys* are chosen by the detection engine.
 *
 * Every other field on the payload is a named property of a Kotlin type, so a typo is a compile
 * error. `contextFlags` is assembled by copying whatever booleans the `environment` signal put in
 * its detail map, and `telemetry.schema.json` declares that object `additionalProperties: false`
 * with `extra="forbid"` mirrored in the backend model. So a sub-feature flag added to the engine
 * and not to the schema does not degrade one field — it 400s *every report from every install* on
 * both platforms. That is exactly what `areaResolved` did when it landed in model version 1.3.0,
 * and the outage was invisible from either side in isolation: the SDK logged a delivery failure,
 * the server logged a malformed body, and neither knew which key.
 *
 * This test is the only thing that can see both halves at once. The Swift port asserts the same
 * contract in `ContextFlagsWireContractTests`.
 */
class ContextFlagsWireContractTest {

    private val screen = ScreenGeometry(1080, 2400)

    // ---- the schema half ----

    /**
     * The shared schema, found by walking up from the Gradle working directory. Not a fixed
     * relative path, so the test survives being run from the module or from the root.
     */
    private fun schemaFile(): File? {
        var dir: File? = File("").absoluteFile
        repeat(8) {
            val candidate = File(dir, "shared/schemas/telemetry.schema.json")
            if (candidate.isFile) return candidate
            dir = dir?.parentFile
        }
        return null
    }

    /**
     * The property names one level inside the object that starts at the first `{` after [from].
     *
     * Hand-rolled rather than pulled from a JSON library: the unit-test classpath has none, and
     * `org.json` in the mockable `android.jar` returns defaults instead of parsing. Depth tracking
     * is what makes it correct — a plain regex would also collect the nested `"type"` keys. Escaped
     * quotes inside a key would break it; the schema has none, and a key that needed one would be
     * a much larger problem than this test.
     */
    private fun propertyNames(json: String, from: Int): Set<String> {
        val keys = LinkedHashSet<String>()
        var depth = 0
        var i = json.indexOf('{', from)
        if (i < 0) return keys
        while (i < json.length) {
            when (json[i]) {
                '{' -> depth++
                '}' -> {
                    depth--
                    if (depth == 0) return keys
                }
                '"' -> {
                    val end = json.indexOf('"', i + 1)
                    if (end < 0) return keys
                    val name = json.substring(i + 1, end)
                    var j = end + 1
                    while (j < json.length && json[j].isWhitespace()) j++
                    if (depth == 1 && j < json.length && json[j] == ':') keys.add(name)
                    i = end
                }
            }
            i++
        }
        return keys
    }

    private fun allowedKeys(): Set<String> {
        val file = schemaFile()
        assumeTrue("shared/schemas/telemetry.schema.json not found above ${File("").absolutePath}",
            file != null)
        val text = file!!.readText()
        val at = text.indexOf("\"contextFlags\"")
        assertTrue("the schema no longer declares contextFlags at all", at >= 0)
        val flagsObject = text.substring(at, text.indexOf("\"\$defs\"", at).coerceAtLeast(at + 1))
        assertTrue(
            "if the schema ever starts accepting unknown flags this test is pointless, but so is " +
                "the wire contract — the strictness is the guarantee",
            flagsObject.contains("\"additionalProperties\": false"),
        )
        return propertyNames(text, text.indexOf("\"properties\"", at))
    }

    // ---- the SDK half ----

    /**
     * A hand: pressure and contact radius both vary, so `environment` reaches every branch that
     * records a flag. Deterministic despite looking jittered — a fixed linear-congruential
     * sequence — because a test that fails one run in fifty is worse than no test.
     */
    private fun fingerish(count: Int): List<Gesture> {
        var seed = 0x2545F4914F6CDD1DuL
        fun next(): Double {
            seed = seed * 6364136223846793005uL + 1442695040888963407uL
            return ((seed shr 33) % 1000uL).toDouble() / 1000.0
        }
        return GestureBuilder.buildAll(
            buildList {
                var t = 1.0
                repeat(count) {
                    val x = 400.0 + next() * 300.0
                    val y = 1200.0 + next() * 400.0
                    val hold = 0.055 + next() * 0.09
                    add(
                        TouchSample(
                            0, TouchPhase.DOWN, t, x, y,
                            pressure = 0.32 + next() * 0.35, major = 18.0 + next() * 9.0,
                        ),
                    )
                    add(
                        TouchSample(
                            0, TouchPhase.UP, t + hold, x + next() * 2.0, y + next() * 2.0,
                            pressure = 0.30 + next() * 0.35, major = 18.0 + next() * 9.0,
                        ),
                    )
                    t += hold + 0.28 + next() * 0.55
                }
            },
            screen,
        )
    }

    /**
     * Injected input: constant pressure and one contact radius, which is the case that produced
     * `areaResolved` in the first place.
     */
    private fun injected(count: Int): List<Gesture> = GestureBuilder.buildAll(
        buildList {
            var t = 1.0
            repeat(count) {
                add(TouchSample(0, TouchPhase.DOWN, t, 540.0, 1200.0, pressure = 1.0, major = 20.0))
                add(
                    TouchSample(
                        0, TouchPhase.UP, t + 0.05, 540.0, 1200.0, pressure = 1.0, major = 20.0,
                    ),
                )
                t += 0.50
            }
        },
        screen,
    )

    /**
     * Every key the SDK can put in `contextFlags`, over both kinds of session.
     *
     * Goes through the facade's own `contextFlags` rather than reading the detail map directly: the
     * bug was in the *copy*, and a test that skips the copy would have passed through it.
     */
    private fun emittedKeys(): Set<String> {
        val keys = LinkedHashSet<String>()
        for (gestures in listOf(fingerish(14), injected(14))) {
            val analysis = DetectionEngine.evaluate(gestures, screen)
            keys.addAll(TouchGuard.contextFlags(analysis).keys)
        }
        return keys
    }

    // ---- the contract ----

    @Test
    fun `every flag the sdk emits is a flag the schema accepts`() {
        val unknown = (emittedKeys() - allowedKeys()).sorted()
        assertEquals(
            "these flags would make the ingest endpoint reject every report. Add them to " +
                "contextFlags.properties in shared/schemas/telemetry.schema.json and to " +
                "ContextFlagsIn in backend/app/schemas.py, or stop emitting them.",
            emptyList<String>(),
            unknown,
        )
    }

    /**
     * Proves the test above actually reached the flag-producing code. Without this, deleting the
     * `environment` detail entirely would leave the subset assertion passing on an empty set.
     */
    @Test
    fun `the flags the engine is expected to produce are all present`() {
        val emitted = emittedKeys()
        for (expected in
            listOf("accessibilityActive", "pressureCapable", "areaCapable", "areaResolved")
        ) {
            assertTrue(
                "$expected is no longer emitted; if that is deliberate the schema and the spec's " +
                    "§12 listing have to say so too",
                emitted.contains(expected),
            )
        }
    }

    /**
     * `isEmulator` is the one flag that comes from the device provider rather than the engine, so it
     * is absent above — an uninitialized facade has no provider, and this module's unit tests have
     * no `Context` to give it one. Assert its place in the contract directly, since nothing else in
     * this file would notice it being dropped.
     */
    @Test
    fun `the device-provided flag is part of the contract`() {
        assertTrue(allowedKeys().contains("isEmulator"))
    }
}
