package com.touchguard.transport

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class JsonTest {

    @Test
    fun `keys are written in sorted order`() {
        assertEquals("""{"a":1,"b":2,"c":3}""", Json.write(mapOf("c" to 3, "a" to 1, "b" to 2)))
    }

    @Test
    fun `nulls are omitted`() {
        assertEquals("""{"kept":"yes"}""", Json.write(mapOf("kept" to "yes", "dropped" to null)))
    }

    @Test
    fun `nested objects are sorted too`() {
        assertEquals(
            """{"outer":{"a":true,"z":false}}""",
            Json.write(mapOf("outer" to mapOf("z" to false, "a" to true))),
        )
    }

    /** A quote or a backslash in an `appVersion` would otherwise produce a body the server rejects. */
    @Test
    fun `strings are escaped`() {
        assertEquals(
            """{"k":"a\"b\\c\nd\te"}""",
            Json.write(mapOf("k" to "a\"b\\c\nd\te")),
        )
    }

    @Test
    fun `control characters are escaped as unicode`() {
        assertEquals("""{"k":"a\u0001b"}""", Json.write(mapOf("k" to "a\u0001b")))
    }

    /** Non-ASCII stays raw UTF-8: valid JSON, and readable in a log rather than as an escape run. */
    @Test
    fun `non-ascii text is not escaped`() {
        assertEquals("""{"k":"Türkçe"}""", Json.write(mapOf("k" to "Türkçe")))
    }

    /**
     * A non-finite score is unreachable — the engine clamps to [0,1] — so it throws rather than
     * silently encoding as 0, which would report "no risk" for a bug.
     */
    @Test
    fun `a non-finite number is refused`() {
        assertThrows(IllegalArgumentException::class.java) { Json.write(mapOf("k" to Double.NaN)) }
    }

    @Test
    fun `an unencodable type is refused`() {
        assertThrows(IllegalArgumentException::class.java) { Json.write(mapOf("k" to listOf(1, 2))) }
    }

    // --------------------------------------------------------------------------------------------
    // Reading one field
    // --------------------------------------------------------------------------------------------

    @Test
    fun `the secret is read out of an enrollment response`() {
        val body = """{"installationId":"abc","secret":"s3cr3t","issuedAt":"2026-08-22T00:00:00Z"}"""
        assertEquals("s3cr3t", Json.stringField(body, "secret"))
    }

    @Test
    fun `whitespace around the colon is tolerated`() {
        assertEquals("v", Json.stringField("""{ "secret" :  "v" }""", "secret"))
    }

    @Test
    fun `escapes inside the value are decoded`() {
        assertEquals("a\"b", Json.stringField("""{"secret":"a\"b"}""", "secret"))
    }

    @Test
    fun `an absent, empty or non-string field reads as null`() {
        assertNull(Json.stringField("""{"other":"v"}""", "secret"))
        assertNull(Json.stringField("""{"secret":""}""", "secret"))
        assertNull(Json.stringField("""{"secret":null}""", "secret"))
        assertNull(Json.stringField("""{"secret":123}""", "secret"))
    }

    /** A truncated response must read as "no secret" rather than as half a key. */
    @Test
    fun `an unterminated value reads as null`() {
        assertNull(Json.stringField("""{"secret":"half""", "secret"))
    }

    /** The name appearing as someone else's *value* is not mistaken for the field. */
    @Test
    fun `the field name appearing as a value is skipped`() {
        assertEquals("real", Json.stringField("""{"field":"secret","secret":"real"}""", "secret"))
    }
}
