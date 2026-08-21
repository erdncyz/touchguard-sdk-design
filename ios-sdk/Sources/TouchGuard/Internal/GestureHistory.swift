import Foundation
import TouchGuardCore

/// The bounded, in-memory gesture buffer. This is where raw touch data lives, and the only place.
///
/// Three properties matter and all three are structural rather than promised:
///  - **Bounded.** Oldest entries are evicted past ``capacity``, so memory cannot grow with session
///    length however long someone scrolls.
///  - **Memory only.** There is no `Codable` conformance on this class and nothing writes it
///    anywhere. A process death takes the raw data with it, which is the intended lifetime.
///  - **Thread-confined by lock.** Gestures are appended from the main thread and read by the
///    analysis queue, so ``snapshot()`` copies under the lock; the analyzer then works on an
///    immutable array and cannot observe a torn buffer.
final class GestureHistory: @unchecked Sendable {

    private let lock = NSLock()
    /// An array with `removeFirst()` rather than a ring: capacity is ~100, so the memmove is
    /// cheaper than the index arithmetic is to get right, and this runs off the main thread.
    private var buffer: [Gesture] = []
    private var observed: Int64 = 0
    private var samples: Int64 = 0
    private var cap: Int

    init(capacity: Int) {
        self.cap = capacity
    }

    var capacity: Int {
        get { lock.lock(); defer { lock.unlock() }; return cap }
        set {
            lock.lock()
            cap = newValue
            trimLocked()
            lock.unlock()
        }
    }

    /// Lifetime gesture count for the session, including gestures already evicted.
    var totalObserved: Int64 {
        lock.lock(); defer { lock.unlock() }
        return observed
    }

    /// Lifetime touch-sample count. Diagnostic only.
    var totalSamples: Int64 {
        lock.lock(); defer { lock.unlock() }
        return samples
    }

    var count: Int {
        lock.lock(); defer { lock.unlock() }
        return buffer.count
    }

    func add(_ gesture: Gesture) {
        lock.lock()
        buffer.append(gesture)
        observed += 1
        // Samples are counted in noteSample() as they arrive, including those belonging to a
        // gesture that is still open, so they are deliberately not counted again here.
        trimLocked()
        lock.unlock()
    }

    func noteSample() {
        lock.lock(); samples += 1; lock.unlock()
    }

    /// Oldest first, matching the order the engine expects.
    func snapshot() -> [Gesture] {
        lock.lock(); defer { lock.unlock() }
        return buffer
    }

    /// Drop everything, including the counters.
    ///
    /// Called on every session rotation. This is what keeps person A's behavior from being
    /// attributed to person B after a logout: the evidence does not merely stop counting, it stops
    /// existing.
    func clear() {
        lock.lock()
        buffer.removeAll(keepingCapacity: false)
        observed = 0
        samples = 0
        lock.unlock()
    }

    private func trimLocked() {
        let max = cap > 0 ? cap : 1
        if buffer.count > max {
            buffer.removeFirst(buffer.count - max)
        }
    }
}
