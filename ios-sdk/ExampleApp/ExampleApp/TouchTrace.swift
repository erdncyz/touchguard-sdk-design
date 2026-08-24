import Foundation
import SwiftUI
import UIKit

/// A raw-sample recorder that exists only to answer a measurement question.
///
/// The SDK deliberately does not log coordinates, force or contact radius (`Log.swift`), and it
/// should not: the unified log is readable to anyone with the device attached. But deciding whether
/// injected input is distinguishable from a finger by *contact shape* requires knowing what UIKit
/// actually reports for each, and that cannot be guessed — spec §5.5 forbids adding a signal on a
/// hunch. So the measurement lives here, in the example app, behind a screen you have to open.
///
/// It observes through the same public mechanism the SDK uses: a `UIGestureRecognizer` that never
/// assigns its own `state`, so it never recognizes, never consumes a touch, and cannot change what
/// the app underneath it sees.
final class TouchTrace: NSObject, @unchecked Sendable {

    static let shared = TouchTrace()

    struct Row {
        let pointer: Int
        let phase: String
        let t: Double
        let x: Double
        let y: Double
        let force: Double
        let maxForce: Double
        let major: Double
        let radiusTolerance: Double
    }

    private let lock = NSLock()
    private var rows: [Row] = []
    private var pointerIds: [ObjectIdentifier: Int] = [:]
    private var nextPointer = 0
    private var attached: Set<ObjectIdentifier> = []
    private var label = "unlabelled"

    // MARK: - Control

    @MainActor
    func attachIfNeeded() {
        for window in Self.windows() {
            let key = ObjectIdentifier(window)
            guard !attached.contains(key) else { continue }
            let recognizer = TraceRecognizer { [weak self] touch, phase in
                self?.record(touch, phase, in: window)
            }
            window.addGestureRecognizer(recognizer)
            attached.insert(key)
        }
    }

    func reset(label: String) {
        lock.lock()
        rows = []
        pointerIds = [:]
        nextPointer = 0
        self.label = label
        lock.unlock()
    }

    @MainActor
    private static func windows() -> [UIWindow] {
        UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows)
    }

    @MainActor
    private func record(_ touch: UITouch, _ phase: String, in window: UIWindow) {
        let key = ObjectIdentifier(touch)
        let pointer: Int
        lock.lock()
        if let existing = pointerIds[key] {
            pointer = existing
        } else {
            pointer = nextPointer
            nextPointer += 1
            pointerIds[key] = pointer
        }
        if phase == "UP" || phase == "CANCEL" { pointerIds.removeValue(forKey: key) }
        let point = touch.location(in: nil)
        rows.append(Row(
            pointer: pointer,
            phase: phase,
            t: touch.timestamp,
            x: Double(point.x),
            y: Double(point.y),
            force: Double(touch.force),
            maxForce: Double(touch.maximumPossibleForce),
            major: Double(touch.majorRadius),
            radiusTolerance: Double(touch.majorRadiusTolerance)
        ))
        lock.unlock()
    }

    // MARK: - Reporting

    /// One gesture: everything between a DOWN and its UP on the same pointer.
    private struct Contact {
        var rows: [Row] = []
        var hold: Double { (rows.last?.t ?? 0) - (rows.first?.t ?? 0) }
        var travel: Double {
            guard rows.count > 1 else { return 0 }
            var total = 0.0
            for i in 1..<rows.count {
                total += hypot(rows[i].x - rows[i - 1].x, rows[i].y - rows[i - 1].y)
            }
            return total
        }
    }

    private func contacts() -> [Contact] {
        lock.lock(); let snapshot = rows; let name = label; lock.unlock()
        _ = name
        var open: [Int: Contact] = [:]
        var done: [Contact] = []
        for row in snapshot {
            switch row.phase {
            case "DOWN":
                open[row.pointer] = Contact(rows: [row])
            case "MOVE":
                open[row.pointer]?.rows.append(row)
            default:
                if var c = open.removeValue(forKey: row.pointer) {
                    c.rows.append(row)
                    done.append(c)
                }
            }
        }
        return done
    }

    /// The whole point of the exercise. Every number here is one the detection spec either uses or
    /// was considered for use, and none of it is transmitted anywhere.
    func report() -> String {
        lock.lock(); let name = label; let total = rows.count; lock.unlock()
        let all = contacts()
        // A tap for this purpose is a contact that stayed put; a swipe's hold time is not comparable.
        let taps = all.filter { $0.travel < 12.0 }

        var out: [String] = []
        out.append("label            \(name)")
        out.append("samples          \(total)")
        out.append("contacts         \(all.count)  (taps \(taps.count))")

        let holds = taps.map(\.hold)
        if holds.count >= 2 {
            let mean = holds.reduce(0, +) / Double(holds.count)
            let variance = holds.reduce(0) { $0 + ($1 - mean) * ($1 - mean) } / Double(holds.count)
            let cv = mean > 0 ? variance.squareRoot() / mean : 0
            out.append(String(format: "hold mean        %.6f s", mean))
            out.append(String(format: "hold sd          %.6f s", variance.squareRoot()))
            out.append(String(format: "hold durationCv  %.4f   (spec 6.3 fires at <= 0.02)", cv))
            out.append("holds            " + holds.map { String(format: "%.6f", $0) }.joined(separator: " "))
            // Consecutive differences expose the reporting grid: a device that quantizes to 120 Hz
            // cannot produce a difference that is not a multiple of ~0.00833 s.
            let sorted = holds.sorted()
            var gaps: [Double] = []
            for i in 1..<sorted.count where sorted[i] - sorted[i - 1] > 1e-9 {
                gaps.append(sorted[i] - sorted[i - 1])
            }
            if let smallest = gaps.min() {
                out.append(String(format: "smallest hold Δ  %.6f s  (1/Δ = %.1f Hz)", smallest, 1.0 / smallest))
            } else {
                out.append("smallest hold Δ  0  (every hold identical to the microsecond)")
            }
        }

        let counts = taps.map { $0.rows.count }
        if !counts.isEmpty {
            out.append("samples per tap  " + counts.map(String.init).joined(separator: " "))
            out.append("taps with a MOVE \(counts.filter { $0 > 2 }.count) of \(counts.count)")
        }

        // Contact area. `majorRadius` is the candidate for an `areaCv` sub-feature that does not
        // exist yet; whether it varies within and between real finger taps is exactly the unknown.
        // A radius of 0 is UIKit's "unknown", not a measurement — the SDK turns it into NaN for
        // exactly that reason — so it must not be averaged in as if it were a small contact patch.
        let majors = all.flatMap { $0.rows.map(\.major) }.filter { $0 > 0 }
        out.append("major samples    \(majors.count) reported of "
            + "\(all.reduce(0) { $0 + $1.rows.count }) (0 = 'unknown', excluded)")
        if let lo = majors.min(), let hi = majors.max() {
            let mean = majors.reduce(0, +) / Double(majors.count)
            let variance = majors.reduce(0) { $0 + ($1 - mean) * ($1 - mean) } / Double(majors.count)
            out.append(String(format: "majorRadius      min %.3f  max %.3f  mean %.3f  cv %.4f",
                              lo, hi, mean, mean > 0 ? variance.squareRoot() / mean : 0))
            // Per tap: how many of its samples carry a radius at all. `areaFlat` needs three.
            let perTap = taps.map { c in c.rows.filter { $0.major > 0 }.count }
            out.append("radii per tap    " + perTap.map(String.init).joined(separator: " ")
                + "   (spec 5.5 areaFlat needs >= 3)")
            out.append(String(format: "radiusTolerance  %.3f",
                              all.first?.rows.first?.radiusTolerance ?? -1))
        }

        let maxForce = all.first?.rows.first?.maxForce ?? -1
        out.append(String(format: "maxPossibleForce %.3f  (0 = no force sensor, pressure is NaN)", maxForce))
        if maxForce > 0 {
            let forces = all.flatMap { $0.rows.map(\.force) }
            out.append(String(format: "force            min %.3f  max %.3f",
                              forces.min() ?? 0, forces.max() ?? 0))
        }

        return out.joined(separator: "\n")
    }
}

/// Passive in the same sense as the SDK's own recognizer: it never assigns `state`.
private final class TraceRecognizer: UIGestureRecognizer, UIGestureRecognizerDelegate {

    private let sink: @MainActor (UITouch, String) -> Void

    init(sink: @escaping @MainActor (UITouch, String) -> Void) {
        self.sink = sink
        super.init(target: nil, action: nil)
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        delegate = self
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) { emit(touches, "DOWN") }
    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) { emit(touches, "MOVE") }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) { emit(touches, "UP") }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) { emit(touches, "CANCEL") }

    private func emit(_ touches: Set<UITouch>, _ phase: String) {
        for touch in touches.sorted(by: { $0.timestamp < $1.timestamp }) { sink(touch, phase) }
    }

    func gestureRecognizer(_ g: UIGestureRecognizer,
                           shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }
    func gestureRecognizer(_ g: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool { true }
    func gestureRecognizer(_ g: UIGestureRecognizer,
                           shouldRequireFailureOf other: UIGestureRecognizer) -> Bool { false }
    func gestureRecognizer(_ g: UIGestureRecognizer,
                           shouldBeRequiredToFailBy other: UIGestureRecognizer) -> Bool { false }
}
