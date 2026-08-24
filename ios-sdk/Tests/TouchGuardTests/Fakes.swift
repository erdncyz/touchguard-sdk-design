import Foundation
import TouchGuardCore
@testable import TouchGuard

/// A ``KeyValueStore`` standing in for the keychain, with a write counter so a test can prove the
/// installation id was minted exactly once.
final class FakeStore: KeyValueStore, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: String] = [:]
    private var writeCount = 0
    /// Set to false to model a locked or unavailable keychain.
    var accepts = true

    init() {}

    var writes: Int {
        lock.lock(); defer { lock.unlock() }
        return writeCount
    }

    func string(forKey key: String) -> String? {
        lock.lock(); defer { lock.unlock() }
        return values[key]
    }

    @discardableResult
    func setString(_ value: String, forKey key: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        writeCount += 1
        guard accepts else { return false }
        values[key] = value
        return true
    }

    func remove(_ key: String) {
        lock.lock(); values.removeValue(forKey: key); lock.unlock()
    }
}

/// A clock the test drives by hand, so a 30-minute timeout takes no time to verify.
final class FakeClock: Clock, @unchecked Sendable {
    private let lock = NSLock()
    private var up: Int64
    private var wall: Int64

    init(uptime: Int64 = 1_000, epoch: Int64 = 1_700_000_000_000) {
        self.up = uptime
        self.wall = epoch
    }

    var uptime: Int64 {
        get { lock.lock(); defer { lock.unlock() }; return up }
        set { lock.lock(); up = newValue; lock.unlock() }
    }

    var epoch: Int64 {
        get { lock.lock(); defer { lock.unlock() }; return wall }
        set { lock.lock(); wall = newValue; lock.unlock() }
    }

    /// Advances both clocks together, which is what actually happens on a device.
    func advance(_ millis: Int64) {
        lock.lock(); up += millis; wall += millis; lock.unlock()
    }

    func uptimeMillis() -> Int64 { uptime }
    func epochMillis() -> Int64 { epoch }
}

/// Records what the SDK tried to send, so privacy-mode enforcement is observable end to end.
final class RecordingTransport: TelemetryTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var sent: [TelemetryPayload] = []

    init() {}

    var payloads: [TelemetryPayload] {
        lock.lock(); defer { lock.unlock() }
        return sent
    }

    func send(_ payload: TelemetryPayload) async -> Bool {
        record(payload)
        return true
    }

    /// Taking the lock in a synchronous method rather than inline: `NSLock.lock()` is unavailable
    /// directly in an async context, since a suspension while holding it would deadlock.
    private func record(_ payload: TelemetryPayload) {
        lock.lock(); sent.append(payload); lock.unlock()
    }
}

/// Deterministic ids, so a test can assert *which* rotation happened rather than only that one did.
final class SequentialIds: @unchecked Sendable {
    private let lock = NSLock()
    private let prefix: String
    private var n = 0

    init(prefix: String) { self.prefix = prefix }

    func next() -> String {
        lock.lock(); n += 1; let value = "\(prefix)-\(n)"; lock.unlock()
        return value
    }
}

/// Builds the sample streams the tests feed in, in pixels, at a given screen size.
enum Streams {

    static let screen = ScreenGeometry(width: 1170, height: 2532)

    /// Human-ish taps: jittered intervals, jittered positions, varying durations.
    ///
    /// Deterministic despite looking random — a fixed linear-congruential sequence — because a test
    /// that fails one run in fifty is worse than no test.
    static func humanTaps(_ count: Int, startingAt t0: Double = 0.0) -> [TouchSample] {
        var samples: [TouchSample] = []
        var t = t0
        var seed: UInt64 = 0x2545F4914F6CDD1D
        func next() -> Double {
            seed = seed &* 6364136223846793005 &+ 1442695040888963407
            return Double((seed >> 33) % 1000) / 1000.0
        }
        for _ in 0..<count {
            let x = 400.0 + next() * 300.0
            let y = 1200.0 + next() * 400.0
            let hold = 0.055 + next() * 0.09
            samples.append(TouchSample(pointerId: 0, phase: .down, t: t, x: x, y: y,
                                       pressure: 0.32 + next() * 0.35, major: 18.0 + next() * 9.0))
            samples.append(TouchSample(pointerId: 0, phase: .up, t: t + hold,
                                       x: x + next() * 2.0, y: y + next() * 2.0,
                                       pressure: 0.30 + next() * 0.35, major: 18.0 + next() * 9.0))
            t += hold + 0.28 + next() * 0.55
        }
        return samples
    }

    /// A fixed-interval, fixed-coordinate, fixed-pressure tap bot — the textbook injection pattern.
    static func botTaps(_ count: Int, startingAt t0: Double = 0.0) -> [TouchSample] {
        var samples: [TouchSample] = []
        var t = t0
        for _ in 0..<count {
            samples.append(TouchSample(pointerId: 0, phase: .down, t: t, x: 585.0, y: 1266.0,
                                       pressure: 1.0, major: 20.0))
            samples.append(TouchSample(pointerId: 0, phase: .up, t: t + 0.05, x: 585.0, y: 1266.0,
                                       pressure: 1.0, major: 20.0))
            t += 0.50
        }
        return samples
    }
}

/// A transport that keeps what the SDK actually put on the wire.
///
/// An actor rather than a lock because `send` is `async` and the SDK reports from a detached task:
/// `next()` lets a test await the report instead of sleeping and hoping.
actor CollectingTransport: TelemetryTransport {

    private typealias Predicate = @Sendable (TelemetryPayload) -> Bool

    private var sent: [TelemetryPayload] = []
    private var waiting: (matches: Predicate, continuation: CheckedContinuation<TelemetryPayload, Never>)?

    func send(_ payload: TelemetryPayload) async -> Bool {
        if let waiter = waiting, waiter.matches(payload) {
            waiting = nil
            waiter.continuation.resume(returning: payload)
        } else {
            sent.append(payload)
        }
        return true
    }

    /// The next report, awaiting one if none has arrived yet.
    func next() async -> TelemetryPayload {
        await next { _ in true }
    }

    /// The next report satisfying `matches`, skipping the ones that do not.
    ///
    /// The SDK reports on its own schedule — an identity change, an analysis, a decision point — so a
    /// test that means one of those has to say which, or it asserts against whichever arrived first.
    func next(where matches: @escaping @Sendable (TelemetryPayload) -> Bool) async -> TelemetryPayload {
        if let index = sent.firstIndex(where: matches) { return sent.remove(at: index) }
        return await withCheckedContinuation { waiting = (matches, $0) }
    }

    /// Everything delivered so far, in arrival order, without consuming it.
    func all() -> [TelemetryPayload] { sent }
}
