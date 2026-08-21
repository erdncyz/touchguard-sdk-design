package com.touchguard.internal

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** An in-memory [KeyValueStore], standing in for encrypted preferences. */
private class FakeStore : KeyValueStore {
    val map = LinkedHashMap<String, String>()
    var writes = 0

    override fun getString(key: String): String? = map[key]

    override fun putString(key: String, value: String) {
        writes++
        map[key] = value
    }

    override fun remove(key: String) {
        map.remove(key)
    }
}

/** A clock the test drives by hand, so a 30-minute timeout takes no time to verify. */
private class FakeClock(var uptime: Long = 1_000L, var epoch: Long = 1_700_000_000_000L) : Clock {
    override fun uptimeMillis(): Long = uptime
    override fun epochMillis(): Long = epoch
}

/**
 * Identity behavior — the §92 scenarios.
 *
 * These are the tests that keep the privacy claims true in code rather than only in prose: that
 * the installation id is a random value which persists, that it survives a logout, and that a
 * session rotation cannot happen without the gesture history being cleared.
 */
class IdentityTest {

    @Test
    fun `the installation id is generated once and then reused`() {
        val store = FakeStore()
        var minted = 0
        val installations = InstallationStore(store) { "id-${++minted}" }

        val first = installations.installationId()
        val second = installations.installationId()

        assertEquals(first, second)
        assertEquals("generated exactly once", 1, minted)
        assertEquals("written exactly once", 1, store.writes)
    }

    @Test
    fun `a new instance reads the persisted id rather than minting another`() {
        val store = FakeStore()
        val first = InstallationStore(store) { "generated-a" }.installationId()
        // A fresh process: new object, same storage.
        val second = InstallationStore(store) { "generated-b" }.installationId()

        assertEquals("generated-a", first)
        assertEquals("the persisted value wins over a fresh one", first, second)
    }

    @Test
    fun `the default generator produces a random UUID and nothing device-derived`() {
        val a = InstallationStore(FakeStore()).installationId()
        val b = InstallationStore(FakeStore()).installationId()

        // Shape check: a UUIDv4 string. What matters is what it cannot be — an IMEI, a MAC
        // address, a serial number or a hash of any of those, none of which look like this.
        assertTrue("expected a UUID, got $a", a.matches(Regex("^[0-9a-f-]{36}$")))
        assertEquals(4, a[14].digitToInt(16))
        assertNotEquals("two installs must not share an id", a, b)
    }

    @Test
    fun `a blank stored value is replaced rather than trusted`() {
        val store = FakeStore()
        store.putString(InstallationStore.KEY, "   ")
        val id = InstallationStore(store) { "fresh" }.installationId()
        assertEquals("fresh", id)
    }

    @Test
    fun `forgetting the installation clears both cache and storage`() {
        val store = FakeStore()
        var minted = 0
        val installations = InstallationStore(store) { "id-${++minted}" }

        assertEquals("id-1", installations.installationId())
        installations.forget()
        assertNull(store.getString(InstallationStore.KEY))
        assertEquals("id-2", installations.installationId())
    }

    @Test
    fun `the session id rotates only when asked`() {
        val clock = FakeClock()
        var rotations = 0
        val sessions = SessionManager(clock, 30 * 60_000L, onRotate = { rotations++ })

        val first = sessions.sessionId()
        assertEquals(first, sessions.sessionId())
        assertEquals("construction is not a rotation", 0, rotations)

        val second = sessions.rotate()
        assertNotEquals(first, second)
        assertEquals(1, rotations)
    }

    @Test
    fun `an idle gap past the timeout starts a new session`() {
        val clock = FakeClock()
        val sessions = SessionManager(clock, timeoutMillis = 60_000L)

        val first = sessions.sessionId()
        clock.uptime += 59_999
        assertEquals("just inside the window is the same session", first, sessions.sessionId())

        clock.uptime += 2
        val second = sessions.sessionId()
        assertNotEquals("past the window is a new session", first, second)
    }

    @Test
    fun `activity within the window keeps the session alive indefinitely`() {
        val clock = FakeClock()
        val sessions = SessionManager(clock, timeoutMillis = 60_000L)
        val first = sessions.sessionId()

        // Someone using the app for two hours, touching every 30 seconds, stays in one session.
        repeat(240) {
            clock.uptime += 30_000
            sessions.noteActivity()
        }
        assertEquals(first, sessions.sessionId())
    }

    @Test
    fun `noteActivity rotates before recording, so the touch lands in the new session`() {
        val clock = FakeClock()
        val sessions = SessionManager(clock, timeoutMillis = 60_000L)
        val first = sessions.sessionId()

        clock.uptime += 120_000
        val rotated = sessions.noteActivity()

        assertTrue("the gap should have been reported as a rotation", rotated)
        assertNotEquals(first, sessions.sessionId())
        // And the freshly-noted activity must not immediately expire again.
        assertEquals(sessions.sessionId(), sessions.sessionId())
    }

    @Test
    fun `a zero timeout disables expiry rather than expiring instantly`() {
        val clock = FakeClock()
        val sessions = SessionManager(clock, timeoutMillis = 0L)
        val first = sessions.sessionId()
        clock.uptime += 10 * 24 * 60 * 60 * 1000L
        assertEquals(first, sessions.sessionId())
    }

    @Test
    fun `every rotation path clears the history`() {
        // The load-bearing guarantee behind "person A's behavior never becomes evidence about
        // person B": there is no way to get a new session id without onRotate firing.
        val clock = FakeClock()
        var cleared = 0
        val sessions = SessionManager(clock, timeoutMillis = 60_000L, onRotate = { cleared++ })

        sessions.rotate()
        assertEquals(1, cleared)

        clock.uptime += 120_000
        sessions.sessionId() // rotation via timeout, on a read
        assertEquals(2, cleared)

        clock.uptime += 120_000
        sessions.noteActivity() // rotation via timeout, on a touch
        assertEquals(3, cleared)
    }

    @Test
    fun `session start time is wall clock and moves with each rotation`() {
        val clock = FakeClock()
        val sessions = SessionManager(clock, timeoutMillis = 60_000L)
        val firstStart = sessions.startedAtMillis
        assertEquals(clock.epoch, firstStart)

        clock.epoch += 5_000
        clock.uptime += 5_000
        sessions.rotate()
        assertEquals(firstStart + 5_000, sessions.startedAtMillis)
    }
}
