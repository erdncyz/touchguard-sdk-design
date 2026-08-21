import Foundation
import os

/// Logging, off unless the integrator turns it on.
///
/// Two rules hold everywhere in the SDK: nothing is logged at all unless `debugLogging` is enabled,
/// and no log line ever contains a coordinate, a force value or a gesture path. The unified log is
/// readable to anyone with the device attached; behavioral detail does not belong there. Warnings
/// from failed internal operations are the one exception — they are always emitted, because a silent
/// failure in an SDK is worse than a noisy one — and they carry no behavioral data.
enum Log {

    static let subsystem = "com.touchguard"

    private static let logger = Logger(subsystem: subsystem, category: "sdk")

    /// Guarded rather than a bare `nonisolated(unsafe)` var: it is written from `initialize` on
    /// whatever thread the host chose and read from the analysis queue.
    private static let flag = Flag()

    static var verbose: Bool {
        get { flag.value }
        set { flag.value = newValue }
    }

    static func d(_ message: String) {
        guard flag.value else { return }
        // Explicitly `public` interpolation: these strings are constructed by the SDK and contain
        // no behavioral data, so redacting them would only make debugging harder.
        logger.debug("\(message, privacy: .public)")
    }

    static func w(_ message: String, _ error: Error? = nil) {
        if let error {
            logger.warning("\(message, privacy: .public): \(String(describing: error), privacy: .public)")
        } else {
            logger.warning("\(message, privacy: .public)")
        }
    }

    private final class Flag: @unchecked Sendable {
        private let lock = NSLock()
        private var stored = false
        var value: Bool {
            get { lock.lock(); defer { lock.unlock() }; return stored }
            set { lock.lock(); stored = newValue; lock.unlock() }
        }
    }
}
