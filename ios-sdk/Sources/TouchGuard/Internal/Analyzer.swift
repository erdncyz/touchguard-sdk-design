import Foundation
import TouchGuardCore

/// Runs the engine off the main thread, at most once per configured interval.
///
/// The throttle is not laziness. Touch samples arrive at up to 120 Hz; the signals involve pairwise
/// gesture comparison over a 20-gesture window, so evaluating on every sample would be quadratic
/// work at input rate to produce a number that changes in the third decimal place. A quarter-second
/// floor keeps the verdict fresh in human terms while leaving the CPU alone.
///
/// ``evaluateNow`` exists for the moment that actually matters — the tap on "Confirm payment" —
/// where the caller wants the current answer rather than the most recent cached one.
final class Analyzer: @unchecked Sendable {

    private let history: GestureHistory
    private let clock: Clock
    private let lock = NSLock()

    /// Whether anything has run yet, tracked separately from `lastRunAt`.
    ///
    /// A sentinel timestamp of 0 would not do: uptime is small right after boot, so "now minus
    /// lastRunAt" could read as throttled and suppress the very first analysis of a session. The
    /// first run is always due.
    private var hasRun = false
    private var lastRunAt: Int64 = 0
    private var lastResult: AnalysisResult?
    private var lastDuration: Int64 = 0

    init(history: GestureHistory, clock: Clock) {
        self.history = history
        self.clock = clock
    }

    var latest: AnalysisResult? {
        lock.lock(); defer { lock.unlock() }
        return lastResult
    }

    var lastAnalysisDurationMillis: Int64 {
        lock.lock(); defer { lock.unlock() }
        return lastDuration
    }

    /// True when enough time has passed that a fresh run is worthwhile.
    func isDue(minIntervalMillis: Int64) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard hasRun else { return true }
        return clock.uptimeMillis() - lastRunAt >= minIntervalMillis
    }

    /// Evaluate unconditionally. Call from a background queue.
    ///
    /// The engine itself is total — it has no throwing paths and no unchecked arithmetic — so there
    /// is nothing to catch here, unlike the Kotlin port where the JVM can raise at any point. The
    /// facade still converts a nil result into UNKNOWN.
    @discardableResult
    func evaluateNow(
        screen: ScreenGeometry,
        config: DetectionConfig,
        accessibilityActive: Bool
    ) -> AnalysisResult {
        let startedAt = clock.uptimeMillis()
        let gestures = history.snapshot()
        let observed = history.totalObserved

        let result = DetectionEngine.evaluate(
            history: gestures,
            screen: screen,
            config: config,
            accessibilityActive: accessibilityActive,
            totalGesturesObserved: Int(clamping: observed)
        )

        lock.lock()
        lastResult = result
        lastRunAt = clock.uptimeMillis()
        hasRun = true
        lastDuration = lastRunAt - startedAt
        lock.unlock()

        return result
    }

    func reset() {
        lock.lock()
        lastResult = nil
        lastRunAt = 0
        lastDuration = 0
        // A new session's first analysis must not inherit the previous session's throttle.
        hasRun = false
        lock.unlock()
    }
}
