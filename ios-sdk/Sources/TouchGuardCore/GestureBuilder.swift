import Foundation

/// Screen geometry, and the u-space conversion that depends on it.
///
/// u-space ("diagonal units") divides both axes by the screen *diagonal*, so it is isotropic —
/// a 45° swipe has the same length whichever way it points — and device-independent, with the
/// diagonal being exactly 1.0 du. Normalized space (x/width, y/height) is anisotropic and
/// therefore useless for distances; it is used only for grid binning.
///
/// When the screen size is unknown we do **not** guess. Every spatial feature reports
/// UNAVAILABLE instead, because a pixel threshold means nothing across devices.
public struct ScreenGeometry: Sendable, Equatable {
    public let width: Int
    public let height: Int
    public let spatialOk: Bool
    public let diagonal: Double

    public init(width: Int, height: Int) {
        self.width = width
        self.height = height
        let ok = width > 0 && height > 0
        self.spatialOk = ok
        self.diagonal = ok
            ? (Double(width) * Double(width) + Double(height) * Double(height)).squareRoot()
            : 1.0
    }

    func ux(_ x: Double) -> Double { spatialOk ? x / diagonal : 0.0 }
    func uy(_ y: Double) -> Double { spatialOk ? y / diagonal : 0.0 }
}

/// Segments a stream of ``TouchSample`` into ``Gesture``s per detection-spec.md section 2.2.
///
/// Stateful and incremental so the platform layer can feed it one sample per touch callback;
/// ``buildAll(_:screen:)`` is the batch entry point used by the parity tests. Both go through the
/// same code, because a test-only shortcut path would test the shortcut rather than the engine.
public final class GestureBuilder {

    public static let stationaryDu = 0.02
    public static let longPressSeconds = 0.50
    public static let doubleTapGapSeconds = 0.30
    public static let doubleTapRadiusDu = 0.05
    public static let swipeMaxSeconds = 0.60

    private let screen: ScreenGeometry

    /// Insertion-ordered, because a set would not preserve which pointer went down first and the
    /// primary pointer is defined as the first one.
    private var activePointers: [Int] = []
    private var primaryPointer: Int?
    private var open: OpenGesture?
    private var previous: Gesture?

    public init(screen: ScreenGeometry) {
        self.screen = screen
    }

    private final class OpenGesture {
        let tStart: Double
        var xs: [Double] = []
        var ys: [Double] = []
        var times: [Double] = []
        var pressures: [Double] = []
        var majors: [Double] = []
        var tEnd: Double
        var maxPointers: Int = 1
        var cancelled: Bool = false
        var scrollTagged: Bool = false

        init(tStart: Double) {
            self.tStart = tStart
            self.tEnd = tStart
        }

        func append(_ ux: Double, _ uy: Double, _ s: TouchSample) {
            xs.append(ux)
            ys.append(uy)
            times.append(s.t)
            pressures.append(s.pressure)
            majors.append(s.major)
        }
    }

    /// Feed one sample. Returns a ``Gesture`` on the sample that closes it, else `nil`.
    @discardableResult
    public func add(_ s: TouchSample) -> Gesture? {
        let ux = screen.ux(s.x)
        let uy = screen.uy(s.y)

        if s.phase == .down {
            if activePointers.isEmpty {
                primaryPointer = s.pointerId
                open = OpenGesture(tStart: s.t)
            }
            if !activePointers.contains(s.pointerId) { activePointers.append(s.pointerId) }
            if let g = open {
                if activePointers.count > g.maxPointers { g.maxPointers = activePointers.count }
                if s.pointerId == primaryPointer { g.append(ux, uy, s) }
                if s.scroll { g.scrollTagged = true }
            }
            return nil
        }

        guard let g = open else { return nil } // stray sample with no open gesture

        if s.phase == .move {
            if s.pointerId == primaryPointer { g.append(ux, uy, s) }
            g.tEnd = s.t
            if s.scroll { g.scrollTagged = true }
            return nil
        }

        // UP or CANCEL
        if s.pointerId == primaryPointer { g.append(ux, uy, s) }
        g.tEnd = s.t
        if s.phase == .cancel { g.cancelled = true }
        activePointers.removeAll { $0 == s.pointerId }
        if !activePointers.isEmpty { return nil }

        let finished = finish(g)
        open = nil
        primaryPointer = nil
        previous = finished
        return finished
    }

    private func finish(_ g: OpenGesture) -> Gesture {
        Gesture(
            type: classify(g, previous),
            xs: g.xs,
            ys: g.ys,
            times: g.times,
            pressures: g.pressures,
            majors: g.majors,
            tStart: g.tStart,
            tEnd: g.tEnd,
            maxPointers: g.maxPointers,
            cancelled: g.cancelled
        )
    }

    private func classify(_ g: OpenGesture, _ prev: Gesture?) -> GestureType {
        let duration = g.tEnd - g.tStart
        if g.maxPointers > 1 { return .multiTouch }
        if g.scrollTagged { return .scroll }
        if !screen.spatialOk {
            // Without a screen size, displacement is unmeasurable, so tap and swipe cannot be
            // separated. Duration is still trustworthy, so a long press still resolves.
            return duration > Self.longPressSeconds ? .longPress : .unknown
        }

        let n = g.xs.count
        let displacement = n < 2 ? 0.0 : Primitives.dist(g.xs[0], g.ys[0], g.xs[n - 1], g.ys[n - 1])

        if displacement <= Self.stationaryDu {
            if duration > Self.longPressSeconds { return .longPress }
            if let prev, prev.type == .tap {
                let gap = g.tStart - prev.tEnd
                let centroidD = (prev.sampleCount > 0 && n > 0)
                    ? Primitives.dist(prev.xs[0], prev.ys[0], g.xs[0], g.ys[0])
                    : 1.0
                if gap <= Self.doubleTapGapSeconds && centroidD <= Self.doubleTapRadiusDu {
                    return .doubleTap
                }
            }
            return .tap
        }
        return duration <= Self.swipeMaxSeconds ? .swipe : .drag
    }

    /// Batch segmentation, used by the parity tests and by offline analysis.
    public static func buildAll(_ samples: [TouchSample], screen: ScreenGeometry) -> [Gesture] {
        let builder = GestureBuilder(screen: screen)
        var out: [Gesture] = []
        for s in samples {
            if let g = builder.add(s) { out.append(g) }
        }
        return out
    }
}
