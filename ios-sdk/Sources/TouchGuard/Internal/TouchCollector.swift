import Foundation
import TouchGuardCore

/// Turns observed samples into gestures, and nothing more.
///
/// What happens on the main thread is deliberately tiny: rebase the timestamp, feed the gesture
/// builder (array appends, O(1) per sample), and hand completed gestures to the history buffer.
/// Signal computation — resampling, pairwise similarity, entropy — happens on a background queue,
/// because doing it here would drop frames during exactly the fast scrolling the SDK is meant to
/// measure.
///
/// The builder is confined to the main thread, which is where all touch delivery arrives, so it
/// needs no lock of its own; only the history buffer it writes into is synchronized.
final class TouchCollector: @unchecked Sendable {

    private let history: GestureHistory
    private let sessions: SessionManager
    private let devices: DeviceInfoProviding
    private let observer: TouchObserving
    private let onGesture: (Gesture) -> Void

    /// Main-thread confined. Reachable from `start`/`stop`/`onSessionRotated`, all of which hop to
    /// the main thread before touching it.
    private var builder: GestureBuilder

    /// Session-relative time origin in seconds. `UITouch.timestamp` is seconds since boot, which
    /// after a week of uptime is ~600 000 — large enough that differences of a few milliseconds
    /// start losing precision in the low bits. Rebasing keeps the numbers small, keeps them
    /// comparable with the Android port, and matches what the vectors contain.
    private var timeOrigin: Double?

    private var running = false

    init(
        history: GestureHistory,
        sessions: SessionManager,
        devices: DeviceInfoProviding,
        observer: TouchObserving,
        onGesture: @escaping (Gesture) -> Void
    ) {
        self.history = history
        self.sessions = sessions
        self.devices = devices
        self.observer = observer
        self.onGesture = onGesture
        self.builder = GestureBuilder(screen: Self.geometry(devices))

        observer.onSample = { [weak self] sample in self?.observe(sample) }
    }

    func start() {
        guard !running else { return }
        running = true
        // Screen dimensions can change between runs (rotation, split screen, Stage Manager), so
        // geometry and the time origin are both re-read here rather than assumed from construction.
        devices.invalidate()
        builder = GestureBuilder(screen: Self.geometry(devices))
        timeOrigin = nil
        observer.start()
        Log.d("collector started")
    }

    func stop() {
        guard running else { return }
        running = false
        observer.stop()
        Log.d("collector stopped")
    }

    /// Called on session rotation: rebuild the segmenter and restart the clock.
    ///
    /// A half-open gesture from the previous session is dropped rather than carried across, since
    /// attributing part of one person's gesture to the next session's evidence would be wrong.
    func onSessionRotated() {
        builder = GestureBuilder(screen: Self.geometry(devices))
        timeOrigin = nil
    }

    /// Re-read geometry after a trait change; u-space depends on the screen diagonal.
    func onGeometryChanged() {
        devices.invalidate()
        builder = GestureBuilder(screen: Self.geometry(devices))
    }

    private static func geometry(_ devices: DeviceInfoProviding) -> ScreenGeometry {
        // Zero means "unknown", and the engine then reports the spatial signals UNAVAILABLE rather
        // than inventing a diagonal. Absence must never look like guilt (§31).
        guard let size = devices.screenSize() else { return ScreenGeometry(width: 0, height: 0) }
        return ScreenGeometry(width: size.width, height: size.height)
    }

    /// Main thread. Keep this cheap.
    func observe(_ sample: TouchSample) {
        guard running else { return }

        // Rotate the session *before* the samples land, so a touch after a long idle gap opens the
        // new session rather than closing out the stale one. If this rotates, the manager's
        // `onRotate` callback has already reached `onSessionRotated()` and reset the origin below,
        // so the first sample of the new session becomes t = 0.
        sessions.noteActivity()

        if timeOrigin == nil { timeOrigin = sample.t }
        let origin = timeOrigin ?? sample.t

        let rebased = TouchSample(
            pointerId: sample.pointerId,
            phase: sample.phase,
            t: sample.t - origin,
            x: sample.x,
            y: sample.y,
            pressure: sample.pressure,
            size: sample.size,
            major: sample.major,
            minor: sample.minor,
            toolType: sample.toolType,
            scroll: sample.scroll
        )

        history.noteSample()
        if let gesture = builder.add(rebased) {
            history.add(gesture)
            onGesture(gesture)
        }
    }
}
