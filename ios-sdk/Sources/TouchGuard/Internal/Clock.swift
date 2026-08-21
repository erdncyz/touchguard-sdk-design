import Foundation

/// Time, injected.
///
/// Two clocks, deliberately kept separate. ``uptimeMillis`` is monotonic and is the only thing the
/// engine ever sees: wall time is settable by the user, so a bot could flatten its own timing
/// signal by moving the clock. ``epochMillis`` is wall time, used only for the `timestamp` a result
/// carries for correlation — and the backend always records its own receive time separately rather
/// than trusting it.
///
/// A protocol rather than direct calls so session rollover and timeouts are unit-testable without
/// waiting 30 minutes.
protocol Clock: Sendable {
    func uptimeMillis() -> Int64
    func epochMillis() -> Int64
}

struct SystemClockSource: Clock {
    /// `DispatchTime` rather than `Date`: it does not move when the user changes the clock, and
    /// unlike `ProcessInfo.systemUptime` it is documented to be the mach absolute time base.
    func uptimeMillis() -> Int64 {
        Int64(DispatchTime.now().uptimeNanoseconds / 1_000_000)
    }

    func epochMillis() -> Int64 {
        Int64((Date().timeIntervalSince1970 * 1000.0).rounded())
    }
}
