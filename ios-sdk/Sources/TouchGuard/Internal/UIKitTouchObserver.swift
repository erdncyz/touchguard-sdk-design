#if canImport(UIKit) && !os(watchOS)
import Foundation
import UIKit
import TouchGuardCore

/// Observes every touch in the app without taking part in it.
///
/// The mechanism is a `UIGestureRecognizer` subclass attached to each window, and the reason it is
/// that rather than the obvious alternatives is worth stating:
///
///  - **Not swizzling `UIWindow.sendEvent(_:)`.** It works, and it is what most SDKs do. It is also
///    a runtime modification of a UIKit class that every other SDK in the process may also be
///    swizzling, with no defined ordering. §30 rules out private API; swizzling a public method is
///    not private API but it carries the same class of risk, and a crash in the host app's event
///    delivery would be attributable to us.
///  - **Not `UIApplication` subclassing.** It requires the host to change its `@main`, which breaks
///    the "add the dependency and call `initialize`" integration promise.
///
/// A recognizer, by contrast, is the documented way to observe touches. This one is passive in a
/// specific, testable sense: it **never assigns `state`**, so it never recognizes and never fails,
/// which means it never sends an action, never cancels touches in the view, and never enters the
/// exclusion relationships that make recognizers interfere with each other. Combined with
/// `cancelsTouchesInView = false` and both `delaysTouches*` flags off, the host's own gesture
/// handling is bit-for-bit unaffected.
///
/// `@unchecked Sendable` with a real justification: every stored property is only ever touched
/// inside a `@MainActor` method, and every entry point from the facade hops to the main thread
/// first. The compiler cannot see that invariant through `MainThread.async`, so it is asserted here
/// and enforced by the `@MainActor` annotations below.
final class UIKitTouchObserver: NSObject, TouchObserving, @unchecked Sendable {

    var onSample: ((TouchSample) -> Void)?

    /// Windows are tracked weakly: a presented-then-dismissed window must be able to deallocate,
    /// and holding it would leak the host's view hierarchy.
    private var attached: [ObjectIdentifier: WeakWindow] = [:]
    private var observers: [NSObjectProtocol] = []
    private var running = false

    /// `UITouch` identity is the only stable pointer identifier UIKit offers — there is no index or
    /// id on the object — so pointer ids are assigned here and released on UP/CANCEL. Small integers
    /// rather than hashes because the engine only ever compares them for equality.
    private var pointerIds: [ObjectIdentifier: Int] = [:]
    private var nextPointerId = 0

    override init() { super.init() }

    private final class WeakWindow {
        weak var window: UIWindow?
        let recognizer: PassiveTouchRecognizer
        init(window: UIWindow, recognizer: PassiveTouchRecognizer) {
            self.window = window
            self.recognizer = recognizer
        }
    }

    // MARK: - Lifecycle

    func start() {
        MainThread.async { [weak self] in
            guard let self, !self.running else { return }
            self.running = true
            self.attachToVisibleWindows()
            self.observeNewWindows()
        }
    }

    func stop() {
        MainThread.async { [weak self] in
            guard let self else { return }
            self.running = false
            for token in self.observers { NotificationCenter.default.removeObserver(token) }
            self.observers = []
            for entry in self.attached.values {
                entry.window?.removeGestureRecognizer(entry.recognizer)
            }
            self.attached = [:]
            self.pointerIds = [:]
            self.nextPointerId = 0
        }
    }

    @MainActor
    private func observeNewWindows() {
        let center = NotificationCenter.default
        // A window created after `start()` — an alert, a share sheet, a second scene — must be
        // covered too, or a bot driving a modal would be invisible.
        let names: [Notification.Name] = [
            UIWindow.didBecomeVisibleNotification,
            UIWindow.didBecomeKeyNotification,
        ]
        for name in names {
            let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                // The notification's `object` is the new window, but a `Notification` cannot cross
                // into a `@MainActor` closure under strict concurrency — and rescanning is both
                // cheap (a handful of windows) and more robust, since it also picks up a window
                // that appeared without a notification we observe.
                MainActor.assumeIsolated {
                    guard let self, self.running else { return }
                    self.attachToVisibleWindows()
                }
            }
            observers.append(token)
        }
    }

    @MainActor
    private func attachToVisibleWindows() {
        for window in Self.currentWindows() { attach(to: window) }
    }

    @MainActor
    private static func currentWindows() -> [UIWindow] {
        if #available(iOS 13.0, tvOS 13.0, *) {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            if !scenes.isEmpty {
                return scenes.flatMap(\.windows)
            }
        }
        #if os(iOS)
        return UIApplication.shared.windows
        #else
        return []
        #endif
    }

    @MainActor
    private func attach(to window: UIWindow) {
        let key = ObjectIdentifier(window)
        // Prune entries whose window has gone, so the dictionary cannot grow across a long session
        // of presented-and-dismissed windows.
        attached = attached.filter { $0.value.window != nil }
        guard attached[key] == nil else { return }

        let recognizer = PassiveTouchRecognizer { [weak self] touch, phase in
            self?.record(touch, phase, in: window)
        }
        window.addGestureRecognizer(recognizer)
        attached[key] = WeakWindow(window: window, recognizer: recognizer)
        Log.d("observing a window (\(attached.count) total)")
    }

    // MARK: - Sample construction

    @MainActor
    private func record(_ touch: UITouch, _ phase: TouchPhase, in window: UIWindow) {
        guard let onSample else { return }

        let key = ObjectIdentifier(touch)
        let pointerId: Int
        if let existing = pointerIds[key] {
            pointerId = existing
        } else {
            pointerId = nextPointerId
            nextPointerId += 1
            pointerIds[key] = pointerId
        }
        if phase == .up || phase == .cancel {
            pointerIds.removeValue(forKey: key)
            // Reset the counter once no touch is down, so ids stay small over a long session.
            if pointerIds.isEmpty { nextPointerId = 0 }
        }

        // `UITouch.timestamp` is seconds since boot on a monotonic base. It is passed through
        // absolute; the collector rebases it against the session origin, exactly as the Android
        // collector rebases `MotionEvent.getEventTime`.
        let t = touch.timestamp

        // Screen coordinates in points, so they are comparable with the screen geometry the device
        // provider reports. A window's own space would shift under a split-screen presentation.
        let inWindow = touch.location(in: nil)
        let onScreen = window.convert(inWindow, to: nil as UIWindow?)

        onSample(TouchSample(
            pointerId: pointerId,
            phase: phase,
            t: t,
            x: Double(onScreen.x),
            y: Double(onScreen.y),
            pressure: Self.normalizedForce(touch),
            size: .nan,
            major: Self.majorRadius(touch),
            minor: .nan,
            toolType: Self.toolType(touch),
            scroll: Self.isInsideActiveScroll(touch)
        ))
    }

    /// Force normalized to 0…1, or NaN when the device has no force sensor.
    ///
    /// `maximumPossibleForce == 0` is exactly how UIKit reports "no 3D Touch here", and on such a
    /// device `force` is a constant 0. Substituting 0.0 would be a lie the engine would read as
    /// "perfectly constant pressure", which is one of the strongest automation indicators — so the
    /// difference between "no sensor" and "pressure was 0" must survive as NaN. See §31.
    @MainActor private static func normalizedForce(_ touch: UITouch) -> Double {
        let maximum = Double(touch.maximumPossibleForce)
        guard maximum > 0 else { return .nan }
        return Double(touch.force) / maximum
    }

    /// Contact-patch radius in points. Reported as 0 on some hardware, which is again "unknown".
    @MainActor private static func majorRadius(_ touch: UITouch) -> Double {
        let radius = Double(touch.majorRadius)
        return radius > 0 ? radius : .nan
    }

    @MainActor private static func toolType(_ touch: UITouch) -> ToolType {
        switch touch.type {
        case .direct: return .finger
        case .stylus: return .stylus
        case .indirect: return .mouse
        default:
            if #available(iOS 13.4, tvOS 13.4, *), touch.type == .indirectPointer { return .mouse }
            return .unknown
        }
    }

    /// Whether this touch is inside a scroll view that is currently moving.
    ///
    /// The distinction matters for typing, not for scoring: a fling inside a scroll view and a swipe
    /// on a card are not comparable shapes, and mixing them would corrupt the repetition signal.
    /// Walking the superview chain is cheap (a handful of pointer hops) and happens on the main
    /// thread only because that is where the touch already is.
    @MainActor private static func isInsideActiveScroll(_ touch: UITouch) -> Bool {
        var view = touch.view
        while let current = view {
            if let scroll = current as? UIScrollView, scroll.isDragging || scroll.isDecelerating {
                return true
            }
            view = current.superview
        }
        return false
    }
}

/// The recognizer itself. Deliberately tiny: everything it does is forward touches upward.
private final class PassiveTouchRecognizer: UIGestureRecognizer, UIGestureRecognizerDelegate {

    private let sink: @MainActor (UITouch, TouchPhase) -> Void

    init(sink: @escaping @MainActor (UITouch, TouchPhase) -> Void) {
        self.sink = sink
        super.init(target: nil, action: nil)
        // Never swallow anything. Without these, a host app's buttons would start missing taps.
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        delegate = self
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        emit(touches, .down)
        // `state` is intentionally not assigned, here or anywhere. A recognizer left in `.possible`
        // observes the whole sequence and then resets, without ever competing with the host's own
        // recognizers. Setting `.failed` would stop delivery; setting `.began` would cancel theirs.
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
        emit(touches, .move)
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        emit(touches, .up)
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
        emit(touches, .cancel)
    }

    private func emit(_ touches: Set<UITouch>, _ phase: TouchPhase) {
        // Sorted by timestamp so multi-touch samples reach the engine in the order they occurred,
        // rather than in `Set` iteration order, which is unspecified and would scramble intervals.
        for touch in touches.sorted(by: { $0.timestamp < $1.timestamp }) {
            sink(touch, phase)
        }
    }

    // Yield to everything. The SDK must be invisible to the host's gesture handling.
    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer
    ) -> Bool { true }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldReceive touch: UITouch
    ) -> Bool { true }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldRequireFailureOf other: UIGestureRecognizer
    ) -> Bool { false }

    func gestureRecognizer(
        _ gestureRecognizer: UIGestureRecognizer,
        shouldBeRequiredToFailBy other: UIGestureRecognizer
    ) -> Bool { false }
}
#endif
