import Foundation

/// Session identity and lifetime.
///
/// A session is the unit a verdict belongs to. It must end whenever the behavioral evidence stops
/// being about the same continuous stretch of use, which is why it rotates on all of: an idle gap
/// longer than the timeout, an explicit `resetSession()`, a change of user, and a fresh `start()`.
///
/// Rotation is not just a new id — it *must* clear the gesture history, or evidence from person A
/// would be attributed to person B after a logout. ``onRotate`` is how that is enforced: there is no
/// code path that produces a new session id without firing it.
final class SessionManager: @unchecked Sendable {

    private let clock: Clock
    private let generate: @Sendable () -> String
    private let onRotate: @Sendable () -> Void

    private let lock = NSLock()
    private var id: String
    private var startedAtWall: Int64
    private var lastActivity: Int64
    private var timeout: Int64

    init(
        clock: Clock,
        timeoutMillis: Int64,
        generate: @escaping @Sendable () -> String = { UUID().uuidString },
        onRotate: @escaping @Sendable () -> Void = {}
    ) {
        self.clock = clock
        self.generate = generate
        self.onRotate = onRotate
        self.timeout = timeoutMillis
        self.id = generate()
        self.startedAtWall = clock.epochMillis()
        self.lastActivity = clock.uptimeMillis()
    }

    var timeoutMillis: Int64 {
        get { lock.lock(); defer { lock.unlock() }; return timeout }
        set { lock.lock(); timeout = newValue; lock.unlock() }
    }

    /// Wall-clock start, for correlation on the backend.
    var startedAtMillis: Int64 {
        lock.lock(); defer { lock.unlock() }
        return startedAtWall
    }

    /// The current session id, rotating first if the app has been idle past the timeout.
    ///
    /// Evaluated lazily on access rather than on a timer: a background timer to expire a session
    /// would keep the process awake to accomplish nothing observable.
    func sessionId() -> String {
        lock.lock()
        let rotated = isExpiredLocked()
        if rotated { rotateLocked() }
        let current = id
        lock.unlock()
        if rotated { onRotate() }
        return current
    }

    /// Record that a touch happened. Rotates first if the gap since the previous touch exceeded the
    /// timeout, so the new gesture lands in the *new* session rather than closing out the old.
    @discardableResult
    func noteActivity() -> Bool {
        lock.lock()
        let rotated = isExpiredLocked()
        if rotated { rotateLocked() }
        lastActivity = clock.uptimeMillis()
        lock.unlock()
        // Fired outside the lock: the callback clears the gesture history, which takes its own lock.
        if rotated { onRotate() }
        return rotated
    }

    /// Explicit rotation: `start()`, `resetSession()`, `setUserId` with a different user.
    @discardableResult
    func rotate() -> String {
        lock.lock()
        rotateLocked()
        let current = id
        lock.unlock()
        onRotate()
        return current
    }

    private func isExpiredLocked() -> Bool {
        guard timeout > 0 else { return false }
        // A negative elapsed value would mean the monotonic clock went backwards, which it does
        // not; treating it as "not expired" is the fail-safe direction either way.
        return clock.uptimeMillis() - lastActivity >= timeout
    }

    private func rotateLocked() {
        id = generate()
        startedAtWall = clock.epochMillis()
        lastActivity = clock.uptimeMillis()
    }
}
