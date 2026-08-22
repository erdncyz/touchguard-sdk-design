import XCTest
@testable import TouchGuard

/// Identity behavior — the §92 scenarios.
///
/// These are the tests that keep the privacy claims true in code rather than only in prose: that the
/// installation id is a random value which persists, that it survives a logout, and that a session
/// rotation cannot happen without the gesture history being cleared.
final class IdentityTests: XCTestCase {

    func testTheInstallationIdIsGeneratedOnceAndThenReused() {
        let store = FakeStore()
        let ids = SequentialIds(prefix: "id")
        let installations = InstallationStore(store: store) { ids.next() }

        let first = installations.installationId()
        let second = installations.installationId()

        XCTAssertEqual(first, second)
        XCTAssertEqual(first, "id-1", "generated exactly once")
        XCTAssertEqual(store.writes, 1, "written exactly once")
    }

    func testANewInstanceReadsThePersistedIdRatherThanMintingAnother() {
        let store = FakeStore()
        let first = InstallationStore(store: store) { "generated-a" }.installationId()

        let second = InstallationStore(store: store) { "generated-b" }.installationId()

        XCTAssertEqual(first, "generated-a")
        XCTAssertEqual(second, first, "the persisted value wins over a fresh one")
    }

    func testTheDefaultGeneratorProducesARandomUUIDAndNothingDeviceDerived() throws {
        let a = InstallationStore(store: FakeStore()).installationId()
        let b = InstallationStore(store: FakeStore()).installationId()

        let parsed = try XCTUnwrap(UUID(uuidString: a))
        XCTAssertEqual(parsed.uuidString, a)
        let version = Array(a)[14]
        XCTAssertEqual(version, "4", "expected a random (v4) UUID, got version \(version)")
        XCTAssertNotEqual(a, b, "two installs must not share an id")
    }

    func testABlankStoredValueIsReplacedRatherThanTrusted() {
        let store = FakeStore()
        store.setString("   ", forKey: InstallationStore.key)
        XCTAssertEqual(InstallationStore(store: store) { "fresh" }.installationId(), "fresh")
    }

    func testForgettingTheInstallationClearsBothCacheAndStorage() {
        let store = FakeStore()
        let ids = SequentialIds(prefix: "id")
        let installations = InstallationStore(store: store) { ids.next() }

        XCTAssertEqual(installations.installationId(), "id-1")
        installations.forget()
        XCTAssertNil(store.string(forKey: InstallationStore.key))
        XCTAssertEqual(installations.installationId(), "id-2")
    }

    func testARefusedWriteIsReportedRatherThanHidden() {

        let store = FakeStore()
        store.accepts = false
        let installations = InstallationStore(store: store) { "ephemeral" }

        XCTAssertEqual(installations.installationId(), "ephemeral")
        XCTAssertFalse(installations.isPersisted)

        XCTAssertEqual(installations.installationId(), "ephemeral")
    }

    func testTheSessionIdRotatesOnlyWhenAsked() {
        let clock = FakeClock()
        let rotations = Counter()
        let sessions = SessionManager(clock: clock, timeoutMillis: 30 * 60_000,
                                      onRotate: { rotations.increment() })

        let first = sessions.sessionId()
        XCTAssertEqual(sessions.sessionId(), first)
        XCTAssertEqual(rotations.value, 0, "construction is not a rotation")

        let second = sessions.rotate()
        XCTAssertNotEqual(second, first)
        XCTAssertEqual(rotations.value, 1)
    }

    func testAnIdleGapPastTheTimeoutStartsANewSession() {
        let clock = FakeClock()
        let sessions = SessionManager(clock: clock, timeoutMillis: 60_000)

        let first = sessions.sessionId()
        clock.uptime += 59_999
        XCTAssertEqual(sessions.sessionId(), first, "just inside the window is the same session")

        clock.uptime += 2
        XCTAssertNotEqual(sessions.sessionId(), first, "past the window is a new session")
    }

    func testActivityWithinTheWindowKeepsTheSessionAliveIndefinitely() {
        let clock = FakeClock()
        let sessions = SessionManager(clock: clock, timeoutMillis: 60_000)
        let first = sessions.sessionId()

        for _ in 0..<240 {
            clock.uptime += 30_000
            sessions.noteActivity()
        }
        XCTAssertEqual(sessions.sessionId(), first)
    }

    func testNoteActivityRotatesBeforeRecordingSoTheTouchLandsInTheNewSession() {
        let clock = FakeClock()
        let sessions = SessionManager(clock: clock, timeoutMillis: 60_000)
        let first = sessions.sessionId()

        clock.uptime += 120_000
        let rotated = sessions.noteActivity()

        XCTAssertTrue(rotated, "the gap should have been reported as a rotation")
        XCTAssertNotEqual(sessions.sessionId(), first)

        XCTAssertEqual(sessions.sessionId(), sessions.sessionId())
    }

    func testAZeroTimeoutDisablesExpiryRatherThanExpiringInstantly() {
        let clock = FakeClock()
        let sessions = SessionManager(clock: clock, timeoutMillis: 0)
        let first = sessions.sessionId()
        clock.uptime += 10 * 24 * 60 * 60 * 1000
        XCTAssertEqual(sessions.sessionId(), first)
    }

    func testEveryRotationPathClearsTheHistory() {

        let clock = FakeClock()
        let cleared = Counter()
        let sessions = SessionManager(clock: clock, timeoutMillis: 60_000,
                                      onRotate: { cleared.increment() })

        sessions.rotate()
        XCTAssertEqual(cleared.value, 1)

        clock.uptime += 120_000
        _ = sessions.sessionId()
        XCTAssertEqual(cleared.value, 2)

        clock.uptime += 120_000
        sessions.noteActivity()
        XCTAssertEqual(cleared.value, 3)
    }

    func testSessionStartTimeIsWallClockAndMovesWithEachRotation() {
        let clock = FakeClock()
        let sessions = SessionManager(clock: clock, timeoutMillis: 60_000)
        let firstStart = sessions.startedAtMillis
        XCTAssertEqual(firstStart, clock.epoch)

        clock.advance(5_000)
        sessions.rotate()
        XCTAssertEqual(sessions.startedAtMillis, firstStart + 5_000)
    }
}

/// A lock-guarded counter, because `onRotate` is a `@Sendable` closure and a captured `var` is not.
final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func increment() { lock.lock(); n += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return n }
}
