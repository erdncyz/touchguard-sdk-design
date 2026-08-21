import Foundation
import TouchGuardCore

/// The three things the facade needs from the platform, behind protocols.
///
/// This exists so the facade — session rotation, identity, privacy-mode enforcement, throttling,
/// the classification state machine — compiles and is unit-testable on macOS, where there is no
/// `UITouch` to feed it. The UIKit implementations sit behind `#if canImport(UIKit)` and are the
/// only part of the SDK that cannot be exercised by `swift test`.
///
/// It is also the seam that keeps §14 auditable: everything that reads a device API is one of these
/// three types, so reviewing the privacy claim means reviewing three files.

protocol DeviceInfoProviding: AnyObject, Sendable {
    func deviceInfo() -> DeviceInfo
    /// Points, or nil when unobtainable. Screen geometry for the engine comes from here.
    func screenSize() -> (width: Int, height: Int)?
    /// Called when the trait environment changes and dimensions can genuinely differ.
    func invalidate()
}

protocol AccessibilityProbing: AnyObject, Sendable {
    func start()
    func stop()
    func isActive() -> Bool
}

/// Receives platform-neutral samples. Implementations call ``onSample`` on the main thread.
protocol TouchObserving: AnyObject {
    /// Assigned before `start()`. Invoked once per touch update, on the main thread.
    var onSample: ((TouchSample) -> Void)? { get set }
    func start()
    func stop()
}

// MARK: - Inert defaults

/// Used on macOS and by the test suite. Reports only what is knowable without UIKit.
///
/// `screenSize()` returns nil, which the engine models as "spatial features UNAVAILABLE" — the
/// signals that need a diagonal report UNAVAILABLE rather than guessing, and per §31 that does not
/// raise risk.
final class StaticDeviceInfoProvider: DeviceInfoProviding {

    private let info: DeviceInfo
    private let size: (width: Int, height: Int)?

    init(info: DeviceInfo? = nil, size: (width: Int, height: Int)? = nil) {
        self.info = info ?? DeviceInfo(
            platform: "ios",
            manufacturer: "Apple",
            osVersion: nil,
            locale: Locale.current.identifier,
            timezone: TimeZone.current.identifier
        )
        self.size = size
    }

    func deviceInfo() -> DeviceInfo { info }
    func screenSize() -> (width: Int, height: Int)? { size }
    func invalidate() {}
}

/// Reports "no assistive service", which is the fail-safe direction: claiming one were active would
/// raise the gesture requirement for every user.
final class InertAccessibilityProbe: AccessibilityProbing {
    private let active: Bool
    init(active: Bool = false) { self.active = active }
    func start() {}
    func stop() {}
    func isActive() -> Bool { active }
}

/// Observes nothing. The facade is fully functional with it; samples simply have to be pushed in
/// manually, which is exactly what the tests do.
final class InertTouchObserver: TouchObserving {
    var onSample: ((TouchSample) -> Void)?
    init() {}
    func start() {}
    func stop() {}
}
