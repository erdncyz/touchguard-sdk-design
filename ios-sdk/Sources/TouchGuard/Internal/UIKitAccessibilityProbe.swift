#if canImport(UIKit)
import Foundation
import UIKit

/// Detects whether an assistive service is active — in order to protect that user.
///
/// VoiceOver, Switch Control, AssistiveTouch and Full Keyboard Access deliver input that is, at the
/// event level, synthetic: uniform timing, exact coordinates, no force variation, perfectly straight
/// "swipes". Every one of those is also what an input-injection bot looks like. A detector that
/// ignored this would systematically flag disabled users as automation, which is both the worst
/// possible false positive and the least excusable one.
///
/// So this probe raises no risk at all. Its only effects are to require more gestures before any
/// verdict and to damp confidence, which pushes these sessions toward UNKNOWN — the honest answer,
/// since the input stream genuinely is not behaviorally interpretable.
///
/// Note what is *not* read: nothing identifies *which* assistive tool is running beyond the flags
/// below, and nothing is reported about it except a single boolean. Whether someone uses VoiceOver
/// is disability-adjacent information and none of the SDK's business; only "assistive input is in
/// play" matters.
final class UIKitAccessibilityProbe: AccessibilityProbing, @unchecked Sendable {

    private let lock = NSLock()
    private var active = false
    private var observers: [NSObjectProtocol] = []

    init() {}

    /// Cached and refreshed on the system's own notifications rather than polled: this is read on
    /// the touch path, and the `UIAccessibility` getters are main-actor isolated.
    func isActive() -> Bool {
        lock.lock(); defer { lock.unlock() }
        return active
    }

    func start() {
        refresh()
        let center = NotificationCenter.default
        // Exactly the three services that change how touches are *delivered*. Display-only settings
        // (larger text, reduce motion, bold text) are deliberately not observed: they say something
        // about the person and nothing about the input stream.
        let names: [Notification.Name] = [
            UIAccessibility.voiceOverStatusDidChangeNotification,
            UIAccessibility.switchControlStatusDidChangeNotification,
            UIAccessibility.assistiveTouchStatusDidChangeNotification,
        ]

        var registered: [NSObjectProtocol] = []
        for name in names {
            let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                self?.refresh()
            }
            registered.append(token)
        }
        lock.lock(); observers = registered; lock.unlock()
    }

    func stop() {
        lock.lock()
        let registered = observers
        observers = []
        lock.unlock()
        for token in registered { NotificationCenter.default.removeObserver(token) }
    }

    func refresh() {
        let value = MainActor.runSync {
            UIAccessibility.isVoiceOverRunning
                || UIAccessibility.isSwitchControlRunning
                || UIAccessibility.isAssistiveTouchRunning
        }
        lock.lock(); active = value; lock.unlock()
    }
}
#endif
