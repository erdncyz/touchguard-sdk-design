package com.touchguard.transport

/**
 * Just enough JSON for one envelope out and one field in.
 *
 * Hand-written rather than `org.json` or a serialization library, for three reasons that all point
 * the same way:
 *
 * * **Byte-stability.** The signature covers a hash of the body, so the bytes that are signed must
 *   be exactly the bytes that are sent. Keys are emitted in sorted order here, which makes the
 *   output of a given payload identical on every device and every OS version — `org.json` promises
 *   no ordering at all, and a reordering between signing and sending would be a 401 nobody could
 *   reproduce.
 * * **Testability.** `org.json` is a stub in the unit-test `android.jar`. Using it would make the
 *   envelope — the one file where a typo becomes a 400 on every report the app ever sends — the one
 *   file a unit test could not check.
 * * **No dependency.** A telemetry module is not a good reason to put a second JSON library into a
 *   host app's dependency graph.
 *
 * Scope is deliberately tiny: this writes the shapes `telemetry.schema.json` describes (string,
 * number, boolean, and nested maps of those) and nothing else. It is not a general JSON library and
 * must not grow into one.
 */
internal object Json {

    /** Serializes [value] with every object's keys in sorted order. */
    fun write(value: Map<String, Any?>): String = StringBuilder().also { writeObject(value, it) }.toString()

    private fun writeObject(map: Map<String, Any?>, out: StringBuilder) {
        out.append('{')
        var first = true
        // sortedBy, not the map's iteration order: see the byte-stability note above.
        for (key in map.keys.sorted()) {
            // A null is *omitted*, never written as `null`. The schema accepts either; omitting keeps
            // "the platform did not supply this" legible at a glance in a stored row.
            val entry = map[key] ?: continue
            if (!first) out.append(',')
            first = false
            writeString(key, out)
            out.append(':')
            writeValue(entry, out)
        }
        out.append('}')
    }

    private fun writeValue(value: Any, out: StringBuilder) {
        when (value) {
            is String -> writeString(value, out)
            is Boolean -> out.append(if (value) "true" else "false")
            is Int, is Long -> out.append(value.toString())
            is Double -> writeDouble(value, out)
            is Map<*, *> -> {
                @Suppress("UNCHECKED_CAST")
                writeObject(value as Map<String, Any?>, out)
            }
            // Reached only by a future edit that added a type this writer does not know. Failing
            // loudly here is better than emitting `[object]` and getting a 400 forever.
            else -> throw IllegalArgumentException("no JSON encoding for ${value.javaClass.name}")
        }
    }

    /**
     * A non-finite double cannot be expressed in JSON, and `Double.toString` would emit `NaN`, which
     * every parser rejects. It should be unreachable — the engine clamps its scores to [0,1] — so it
     * is a thrown error rather than a silent zero, which would report "no risk" for a bug.
     */
    private fun writeDouble(value: Double, out: StringBuilder) {
        require(value.isFinite()) { "cannot encode a non-finite number" }
        // A whole number prints as `1.0` rather than `1`, which the schema's `number` accepts and
        // which keeps the output identical to the iOS side's for the same value.
        out.append(value.toString())
    }

    private fun writeString(value: String, out: StringBuilder) {
        out.append('"')
        for (character in value) {
            when (character) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                '\b' -> out.append("\\b")
                '\u000C' -> out.append("\\f")
                else ->
                    // Everything below 0x20 must be escaped; above it, raw UTF-8 is valid JSON and
                    // keeps a Turkish or Japanese `appVersion` readable in a log rather than as \uXXXX.
                    if (character < ' ') {
                        out.append("\\u").append(character.code.toString(16).padStart(4, '0'))
                    } else {
                        out.append(character)
                    }
            }
        }
        out.append('"')
    }

    /**
     * The value of a top-level string field, or null if it is absent or empty.
     *
     * Used for exactly one thing: pulling `secret` out of an enrollment or provisioning response.
     * A scanner rather than a parser because the alternative is a JSON library for one field, and a
     * regex over a body that may contain escaped braces is worse than either.
     */
    fun stringField(json: String, name: String): String? {
        val needle = "\"$name\""
        var index = 0
        while (true) {
            val at = json.indexOf(needle, index)
            if (at < 0) return null
            index = at + needle.length
            // Skip whitespace to the colon; `"secret"` appearing as a *value* elsewhere has no colon
            // after it and is correctly passed over.
            var cursor = index
            while (cursor < json.length && json[cursor].isWhitespace()) cursor++
            if (cursor >= json.length || json[cursor] != ':') continue
            cursor++
            while (cursor < json.length && json[cursor].isWhitespace()) cursor++
            if (cursor >= json.length || json[cursor] != '"') continue
            return readString(json, cursor + 1)?.takeIf { it.isNotEmpty() }
        }
    }

    /** Reads a JSON string body starting at [start], the character after the opening quote. */
    private fun readString(json: String, start: Int): String? {
        val out = StringBuilder()
        var cursor = start
        while (cursor < json.length) {
            when (val character = json[cursor]) {
                '"' -> return out.toString()
                '\\' -> {
                    cursor++
                    if (cursor >= json.length) return null
                    when (val escape = json[cursor]) {
                        '"', '\\', '/' -> out.append(escape)
                        'n' -> out.append('\n')
                        'r' -> out.append('\r')
                        't' -> out.append('\t')
                        'b' -> out.append('\b')
                        'f' -> out.append('\u000C')
                        'u' -> {
                            if (cursor + 4 >= json.length) return null
                            val code = json.substring(cursor + 1, cursor + 5).toIntOrNull(16) ?: return null
                            out.append(code.toChar())
                            cursor += 4
                        }
                        else -> return null
                    }
                }
                else -> out.append(character)
            }
            cursor++
        }
        // Unterminated: the response was truncated. Null, so the caller treats it as "no secret"
        // rather than signing with half a key.
        return null
    }
}
